"""Integration tests with isolated SQLite and Telegram."""
import os
import sqlite3
import sys
import tempfile
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
GUEST = dict(guest_id="guest_ABC123", guest_key="a"*32)
ADMIN = {"X-Admin-Token": "test-token"}
EMAIL = "test@example.org"
TG = "@example"


def order(auth=GUEST, **kwargs):
    payload = dict(auth, service_ids=["a", "b", "c"], request_id=uuid.uuid4().hex,
                   expected_kopecks=500000, description="Диагностика", tg_user=TG)
    return {**payload, **kwargs}


class Checkout(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.addClassCleanup(os.chdir, os.getcwd())
        os.chdir(tmp.name)
        env = patch.dict(os.environ, ADMIN_TOKEN="test-token", TG_BOT_TOKEN="", TELEGRAM_LOGIN_ENABLED="", GOOGLE_CLIENT_ID="", PYTHON_DOTENV_DISABLED="1")
        env.start()
        cls.addClassCleanup(env.stop)
        with closing(sqlite3.connect("gsmxar.db")) as db:
            db.executescript("""
                CREATE TABLE users(email VARCHAR PRIMARY KEY, tg VARCHAR, password VARCHAR, spent FLOAT);
                INSERT INTO users VALUES ('test@example.org','@example','legacy',0);
                CREATE TABLE services(id VARCHAR PRIMARY KEY, name VARCHAR, category_id VARCHAR, price VARCHAR, img VARCHAR);
                INSERT INTO services VALUES ('a','A','c','1500 ₽',NULL),('b','B','c','1 500 ₽',NULL),
                  ('c','C','c','2 000 ₽',NULL), ('d','D','c','по запросу',NULL),
                  ('e','E','c','300₽ | 5$',NULL), ('f','F','c','500₽ | 7$',NULL);
            """)
        global app
        import main as app
        cls.addClassCleanup(app.engine.dispose)
        cls.client = TestClient(app.app)
        cls.client.__enter__()
        cls.addClassCleanup(cls.client.__exit__, None, None, None)
        app.migrate_checkout()

    def setUp(self):
        with app.SessionLocal() as db:
            db.query(app.DBOrder).delete()
            db.query(app.DBWallet).delete()
            db.query(app.DBChipLog).delete()
            u = db.get(app.DBUser, EMAIL)
            u.spent = 0
            u.last_order_timestamp = None
            db.commit()
            self.auth = dict(email=EMAIL, session=app.session_for(u))
            self.wallet = "u:" + EMAIL

    def post(self, url, data, status=200):
        res = self.client.post("/api/" + url, json=data)
        self.assertEqual(res.status_code, status, res.text)
        return res.json()

    def test_legacy_user_migrates_without_password_login(self):
        with app.SessionLocal() as db:
            self.assertTrue(db.get(app.DBUser, EMAIL).password.startswith("$argon2id$"))
        self.post("users/login", dict(email=EMAIL, password="legacy"), 404)
        self.post("users/register/init", dict(email=EMAIL, password="test"), 404)
        self.post("users/reset/init", dict(email=EMAIL, password="test"), 404)
        self.assertFalse(self.client.get("/api/users/social/config").json()["email_signup"])
        self.assertEqual(self.post("admin/login", dict(email="gsmxaradm", password="test-token"))["status"], "ok")

    def test_ruble_and_dollar_labels(self):
        for label in ("1 500₽ | 20$", "1 500 ₽|20 $", "1500 руб. | 20.50$"):
            self.assertEqual(app.price_rub(label), 1500)
        for label in ("от 300₽ | 5$", "300₽ | 500₽", "300₽ | 5$ | 7$", "5$", "300 | 5$"):
            self.assertIsNone(app.price_rub(label))
        with app.SessionLocal() as db:
            item = db.get(app.DBService, "e")
            self.assertEqual((item.price, item.price_rub), ("300₽ | 5$", 300))
        payload = order(service_ids=["e", "f"], expected_kopecks=80000)
        self.assertEqual(self.post("orders", payload)["total"], 800)

    def test_price_and_concurrent_retry(self):
        payload = order()
        with patch.object(app, "post_order") as notify, ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: self.post("orders", payload), range(2)))
            self.assertEqual(results[0]["id"], results[1]["id"])
            self.assertEqual(results[0]["total"], 5000)
            notify.assert_called_once()
        self.post("orders", order(expected_kopecks=200000), 409)
        self.post("orders", order(service_ids=["d"]), 409)
        self.post("orders", order(service_ids=["a"]*6), 400)
        self.assertEqual(len(self.post("orders/mine", GUEST)), 1)

    def test_history_and_refund(self):
        self.post("wallet", GUEST)
        with app.SessionLocal() as db:
            app.add_chips(db, "g:" + GUEST["guest_id"], 10, "review")
        payload = order(chips=10, expected_kopecks=499500)
        created = self.post("orders", payload)
        self.assertEqual(created["chips"], 0)
        self.assertEqual(self.post("orders", payload)["total"], 4995)
        self.assertEqual(self.post("orders/mine", self.auth), [])
        self.assertEqual(self.client.get("/api/orders/" + TG).status_code, 403)
        self.assertEqual(len(self.client.get("/api/orders/" + TG, headers=ADMIN).json()), 1)
        path = "/api/orders/" + created["id"]
        self.assertEqual(self.client.request("DELETE", path, json=self.auth).status_code, 404)
        for _ in range(2):
            self.assertEqual(self.client.request("DELETE", path, json=GUEST).status_code, 200)
        state = self.post("wallet", GUEST)
        self.assertEqual(state["chips"], 10)
        self.assertEqual([x["delta"] for x in state["history"]], [10, -10, 10])

    def test_legacy_history_is_preserved(self):
        with app.SessionLocal() as db:
            db.add(app.DBOrder(id="old", tg_user=TG, is_registered=1))
            db.commit()
        self.assertEqual(self.post("orders/mine", self.auth), [])
        self.assertEqual(self.client.get("/api/orders/" + TG, headers=ADMIN).json()[0]["id"], "old")

    def test_guest_merge_and_new_account(self):
        self.post("wallet", GUEST)
        with app.SessionLocal() as db:
            app.add_chips(db, "g:" + GUEST["guest_id"], 10, "review")
            app.merge_guest_wallet(db, db.get(app.DBUser, EMAIL), **GUEST)
        self.assertEqual(self.post("wallet", GUEST)["chips"], 0)
        self.assertEqual(self.post("wallet", self.auth)["chips"], 10)
        self.assertEqual(self.client.delete("/api/admin/users/" + EMAIL, headers=ADMIN).status_code, 200)
        with app.SessionLocal() as db:
            db.add(app.DBUser(email=EMAIL, password=app.passwords.hash("legacy"), tg=TG))
            db.commit()
            new_user = app.user_payload(db.get(app.DBUser, EMAIL), db)
        self.post("wallet", self.auth, 403)
        self.assertEqual(self.post("wallet", new_user)["chips"], 0)

    def test_loyalty_once_on_completion(self):
        oid = self.post("orders", order(self.auth))["id"]
        self.assertEqual(self.post("wallet", self.auth)["spent"], 0)
        for action in ["acc", "done", "done"]:
            with app.SessionLocal() as db:
                app.handle_callback({"id":"test", "data": action + ":" + oid,
                                     "message":{"message_id":1, "chat":{"id":app.ORDERS_CHAT}}}, db)
        self.assertEqual(self.post("wallet", self.auth)["spent"], 5000)
        self.assertEqual(self.post("orders", order(self.auth, expected_kopecks=425000))["total"], 4250)
        with app.SessionLocal() as db:
            db.get(app.DBUser, EMAIL).last_order_timestamp = time.time() - 31 * 86400
            db.commit()
        self.assertEqual(self.post("wallet", self.auth)["spent"], 0)
