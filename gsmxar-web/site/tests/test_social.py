"""Exercise the API on a throwaway database. Supply local RSA keys instead of fetching JWKS."""
import gzip
from io import BytesIO
import importlib.util
import json
import os
import sys
import tempfile
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import jwt
import requests
from urllib3.response import HTTPResponse
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
ORIGIN = "https://www.gsmxar.ru"
TG_ID = "123456789"
GOOGLE_ID = "1234-test.apps.googleusercontent.com"
GUEST = dict(guest_id="guest_ABCD", guest_key="x"*32)


def local_api():
    spec = importlib.util.spec_from_file_location('test_login_main', ROOT / 'backend/main.py')
    app = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(app)
    return app


class Login(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.addClassCleanup(os.chdir, os.getcwd())
        os.chdir(tmp.name)
        env = patch.dict(os.environ, ADMIN_TOKEN="test-admin", TG_BOT_TOKEN=TG_ID+":test",
                         TELEGRAM_LOGIN_ENABLED="1", GOOGLE_CLIENT_ID=GOOGLE_ID, PYTHON_DOTENV_DISABLED="1")
        env.start()
        cls.addClassCleanup(env.stop)
        global app
        app = local_api()
        cls.addClassCleanup(app.engine.dispose)
        for func in ["setup_tg_webhook", "post_order"]:
            stub = patch.object(app, func)
            setattr(cls, func, stub.start())
            cls.addClassCleanup(stub.stop)
        cls.keys = {}
        for provider in app.SOCIAL_CLIENTS:
            key = cls.keys[provider] = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            jwk = jwt.PyJWK.from_json(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
            fake = patch.object(app.social.KEYS[provider], "get_signing_key", return_value=jwk)
            fake.start()
            cls.addClassCleanup(fake.stop)
        cls.client = TestClient(app.app, headers={"origin": ORIGIN})
        cls.client.__enter__()
        cls.addClassCleanup(cls.client.__exit__, None, None, None)
        cls.password = app.passwords.hash("old-pass")

    def setUp(self):
        with app.SessionLocal() as db:
            for model in [app.DBIdentity, app.DBUsedNonce, app.DBUser, app.DBChipLog, app.DBWallet,
                          app.DBOrder, app.DBService]:
                db.query(model).delete()
            db.add(app.DBUser(email="old@example.org", tg="@former", spent=420, password=self.password))
            db.add(app.DBService(id="s", name="Service", price_rub=100))
            db.commit()

    def post(self, url, data, status=200):
        r = self.client.post("/api/" + url, json=data)
        self.assertEqual(status, r.status_code, r.text)
        return r.json()

    def start(self, provider="telegram", user=None, status=200):
        data = {"action": "link" if user else "login", "provider":provider}
        if user:
            data.update(email=user["email"], session=user["session"])
        c = self.post("users/social/start", data, status)
        if status == 200:
            return dict(data, proof=c["proof"]), c["nonce"]

    def token(self, provider, expected, **values):
        now = int(time.time())
        claims = dict(iss=app.social.ISSUERS[provider][0], aud=app.SOCIAL_CLIENTS[provider],
                      iat=now, exp=now+120, sub="1234", nonce=expected, name="Алексей")
        return jwt.encode({**claims, **values}, self.keys[provider], algorithm="RS256", headers={"kid":"local"})

    def payload(self, provider="telegram", user=None, **claims):
        data, nonce = self.start(provider, user)
        return dict(data, credential=self.token(provider, nonce, **claims))

    def finish(self, payload, status=200):
        return self.post("users/social/finish", payload, status)

    def test_gzipped_keys_are_decoded_and_cached(self):
        key = jwt.algorithms.RSAAlgorithm.to_jwk(self.keys["telegram"].public_key(), as_dict=True)
        body = json.dumps({"keys":[dict(key, kid="zip-test", alg="RS256")]}).encode()
        response = requests.Response()
        response.status_code = 200
        response.raw = HTTPResponse(body=BytesIO(gzip.compress(body)), preload_content=False,
                                    headers={"Content-Encoding":"gzip"})
        client = app.social.ProviderKeys("https://example.invalid/keys", timeout=5)
        with patch.object(requests.adapters.HTTPAdapter, "send", return_value=response) as send:
            for _ in range(2):
                self.assertEqual(client.get_signing_key("zip-test").key_id, "zip-test")
            send.assert_called_once()

    def test_feature_gate_and_no_mail(self):
        res = self.client.get("/api/users/social/config").json()
        self.assertEqual(res, {"providers":{"telegram":TG_ID,"google":GOOGLE_ID}, "email_signup":False})
        for path in ["login", "register/init", "register/confirm", "reset/init", "reset/confirm"]:
            self.post("users/"+path, {"email":"old@example.org","password":"old-pass","code":"a"}, 404)
        with patch.dict(os.environ, GOOGLE_CLIENT_ID=""):
            self.assertEqual(app.social.clients(), {"telegram":TG_ID})
        with patch.dict(app.SOCIAL_CLIENTS, {}, clear=True):
            self.assertFalse(app.login_config()["email_signup"])
            self.start(status=404)

    def existing_session(self):
        with app.SessionLocal() as db:
            return app.user_payload(db.get(app.DBUser, "old@example.org"), db)

    def test_link_preserves_account_and_both_providers(self):
        old = self.existing_session()
        self.start(user=dict(old, session="wrong"), status=401)
        self.finish(self.payload("google", email="OLD@example.org", email_verified=True), 409)
        first = self.finish(self.payload("telegram", old, preferred_username="new_name"))
        self.assertEqual(first["providers"], ["telegram"])
        self.assertEqual(first["tg"], "@former")
        self.finish(self.payload("google", first))
        for user in [self.finish(self.payload("telegram")), self.finish(self.payload("google"))]:
            self.assertEqual(user["session"], old["session"])
            self.assertEqual(user["spent"], 420)
            self.assertEqual(user["providers"], ["google", "telegram"])
        self.finish(self.payload("telegram", old, sub="another"), 409)

    def test_signup_and_guest_chips(self):
        with app.SessionLocal() as db:
            w = app.get_wallet(db, app.WalletAuth(**GUEST))
            w.balance = 12
            db.commit()
        first = self.finish(dict(self.payload(preferred_username="former"), **GUEST))
        self.assertNotEqual(first["email"], "old@example.org")
        self.assertEqual(first["chips"], 12)
        self.assertEqual(first["display_name"], "Алексей")
        second = self.finish(dict(self.payload(preferred_username="new_name"), **GUEST))
        self.assertEqual(second["session"], first["session"])
        self.assertEqual(second["chips"], 12)
        self.assertEqual(self.post("wallet", GUEST)["chips"], 0)
        self.post("users/login", dict(email=first["email"],password=""), 404)

    def test_google_order_without_telegram_profile(self):
        who = self.finish(self.payload("google"))
        self.assertFalse(who["tg"])
        auth = {k:who[k] for k in ("email","session")}
        order = dict(auth, service_ids=["s"], expected_kopecks=10000, description="Phone model",
                     tg_user="", request_id=uuid.uuid4().hex)
        self.post("orders", order, 400)
        self.post("orders", dict(order, tg_user="@contact"))
        self.assertEqual(len(self.post("orders/mine", auth)), 1)
        headers = {"X-Admin-Token":"test-admin"}
        users = self.client.get("/api/admin/users", headers=headers).json()
        ref = next(x["order_account"] for x in users if x["email"] == who["email"])
        url = "/api/admin/users/" + ref + "/orders"
        self.assertEqual(self.client.get(url).status_code,403)
        self.assertEqual(len(self.client.get(url, headers=headers).json()),1)
        self.assertEqual(self.post("orders/mine", self.finish(self.payload())), [])

    def test_wrong_signature_claims_and_origin(self):
        self.assertEqual(self.client.post("/api/users/social/start", headers={"origin":"https://other.invalid"},
                         json={"provider":"telegram","action":"login"}).status_code, 403)
        for change in (dict(iss="other"), dict(aud="other"), dict(azp="other"), dict(exp=1),
                       dict(iat=1), dict(sub=""), dict(sub=1), dict(nonce=None)):
            data, nonce = self.start()
            self.finish(dict(data, credential=self.token("telegram", nonce, **change)), 401)
        data, nonce = self.start()
        wrong = self.token("google", nonce, iss=app.social.ISSUERS["telegram"][0], aud=TG_ID)
        self.finish(dict(data, credential=wrong), 401)
        self.finish(dict(data, credential=self.token("telegram","wrong")), 401)
        with app.SessionLocal() as db:
            self.assertEqual(db.query(app.DBIdentity).count(), 0)

    def test_replay_and_account_conflicts(self):
        data = self.payload()
        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(lambda _:self.client.post("/api/users/social/finish", json=data).status_code, range(2)))
        self.assertEqual(sorted(outcomes), [200,401])
        old = self.existing_session()
        self.finish(self.payload(user=old),409)
        request = self.payload("google", old)
        self.finish(dict(request,action="login",email="",session=""),401)
        self.finish(dict(request,session="invalid"),401)
        other = self.finish(self.payload())
        self.finish(dict(request,session=other["session"],email=other["email"]),401)
        with patch.object(app.social.time, "time",return_value=time.time()+620):
            self.finish(request,401)

    def test_deletion_does_not_restore_history(self):
        user = self.finish(self.payload())
        r = self.client.delete("/api/admin/users/"+user["email"], headers={"X-Admin-Token":"test-admin"})
        self.assertEqual(r.status_code, 200)
        self.assertNotEqual(self.finish(self.payload())["email"], user["email"])


if __name__ == "__main__":
    unittest.main()
