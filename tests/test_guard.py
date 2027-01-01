"""Local Guard integration tests. Run with python -m unittest discover -s tests."""
import os
import re
import tempfile
import threading
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QDialog

import auth_guard as auth
from pro_ui import setup_theme
from server.guard_protocol import Challenge, TTL, public_bytes, parse_request, response_code
from server.offline_bot import OfflineBot

with patch.dict(os.environ, MTKGUARD_DB=":memory:", MTKGUARD_FAKE_TG="1",
                MTKGUARD_ADMINS="operator", MTKGUARD_CHAT_ID="-10042",
                MTKGUARD_OFFLINE_ADMIN_IDS="", MTKGUARD_BOT_TOKEN=""):
    from server import mtkguard_server as guard

PC = dict(hwid="TEST-MACHINE-01", pc_name="TEST-PC", username="Demo", os_info="Windows", cpu="Test")
DEVICE = "f1" * 32
ADMIN = {"id": 111, "username": "operator"}
CHAT = {"id": guard.ADMIN_CHAT_ID, "type": "supergroup"}


def wait_for(predicate, seconds=3):
    deadline = time.monotonic() + seconds
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("Qt condition timed out")
        QTest.qWait(20)


def challenge():
    return Challenge(PC["hwid"], DEVICE, PUBLIC)


KEY = X25519PrivateKey.generate()
PUBLIC = public_bytes(KEY)


class GuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        setup_theme(cls.app)
        cls.http = guard.ThreadingHTTPServer(("127.0.0.1", 0), guard.Handler)
        threading.Thread(target=cls.http.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown()
        cls.http.server_close()
        if guard.DB_PATH == ":memory:":
            guard.db.close()

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        for table in ("offline_requests", "whitelist", "requests", "sessions"):
            guard.q(f"DELETE FROM {table}", commit=True)
        guard.FAKE_SENT.clear()
        path = Path(stack.enter_context(tempfile.TemporaryDirectory())) / "test.key"
        path.write_bytes(KEY.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                          serialization.NoEncryption()))
        bot = OfflineBot(guard.q, guard.tg, guard.ADMIN_CHAT_ID, guard.is_admin, path, PUBLIC)
        bot.admin_ids = set()
        bot.bot_name = "test_bot"
        stack.enter_context(patch.object(guard, "offline", bot))
        stack.enter_context(patch.object(auth, "GUARD_URL", "http://127.0.0.1:%s/mtkguard" % self.http.server_port))
        stack.enter_context(patch.object(auth, "get_device_key", return_value=DEVICE))
        stack.enter_context(patch.object(auth, "get_pc_fingerprint", side_effect=lambda: dict(PC)))
        stack.enter_context(patch.object(auth, "Challenge", side_effect=lambda *_: challenge()))
        self.daemon = stack.enter_context(patch.object(auth, "start_background_daemon"))

    def dialog(self):
        dialog = auth.AuthGateDialog()
        dialog.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        dialog.show()
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.reject)
        return dialog

    def send(self, body, chat=CHAT):
        guard.handle_message({"chat": chat, "text": body, "message_id": 88, "from": {"id": 22}})

    def click(self, data, user=ADMIN, chat=CHAT, message_id=1):
        guard.handle_callback({"id": "test", "from": user, "data": data,
                               "message": {"chat": chat, "message_id": message_id}})

    def edits(self):
        return [v["text"] for k, v in guard.FAKE_SENT if k == "editMessageText"]

    def test_entire_offline_flow(self):
        d = self.dialog()
        d.offline_tab.click()
        self.assertFalse(d.poll.isActive())
        self.assertIsNone(d.transport.active)
        self.assertNotIn(PC["hwid"], d.command())
        self.assertNotIn(DEVICE, d.command())
        self.assertFalse(d.qr.pixmap().isNull())
        self.send(d.command())
        card = guard.FAKE_SENT[0][1]
        self.assertIn(d.challenge.request.label, card["text"])
        callback = card["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
        self.click(callback, user={"id": 22, "username": "other"})
        self.click(callback, chat={"id": 1})
        self.click(callback, message_id=2)
        self.assertFalse(self.edits())
        self.click(callback)
        code = re.findall("<code>(.*?)</code>", self.edits()[0])[-1]
        self.assertEqual(len(code), 19)
        self.assertFalse(challenge().consume(code))
        d.input_code.setText(code.lower().replace("-", " "))
        d.submit.click()
        self.assertEqual(d.result(), QDialog.DialogCode.Accepted)
        self.assertFalse(d.challenge.consume(code))
        self.click(callback)
        self.assertEqual(len(self.edits()), 1)
        self.assertFalse(guard.q("SELECT * FROM whitelist"))
        self.assertFalse(guard.q("SELECT * FROM sessions"))
        self.daemon.assert_not_called()

    def test_denial_and_duplicate(self):
        blob = challenge().request.blob
        self.send(blob)
        self.send("/offline@test_bot " + blob)
        self.assertEqual(len(guard.q("SELECT * FROM offline_requests")), 1)
        buttons = guard.FAKE_SENT[0][1]["reply_markup"]["inline_keyboard"][0]
        self.click(buttons[1]["callback_data"])
        self.click(buttons[0]["callback_data"])
        self.assertEqual(len(self.edits()), 1)
        self.assertIn("отклонён", self.edits()[0])

    def test_invalid_requests(self):
        blob = challenge().request.blob
        self.send("/offline " + blob, {"id": 100})
        self.send("/offline@some_other_bot " + blob)
        self.assertEqual(guard.FAKE_SENT, [])
        self.send("/offline")
        self.send("/offline MTK1.bad")
        self.send(blob[:-2] + "!!")
        self.send(Challenge("test", DEVICE).request.blob)
        guard.offline.key_path.unlink()
        self.send(blob)
        self.assertFalse(guard.q("SELECT * FROM offline_requests"))
        self.assertTrue(all("reply_markup" not in p for _, p in guard.FAKE_SENT))

    def test_admin_id_has_priority(self):
        guard.offline.admin_ids = {"222"}
        r = challenge().request
        self.send("/offline@test_bot " + r.blob)
        self.click("of_ok:" + r.id)
        self.assertFalse(self.edits())
        self.click("of_ok:" + r.id, {"id": 222})
        self.assertEqual(len(self.edits()), 1)

    def test_expiry(self):
        c = challenge()
        self.send(c.request.blob)
        code = response_code(KEY, c.request.ephemeral, c.request, PUBLIC)
        with patch("time.time", return_value=c.request.created + TTL):
            self.click("of_ok:" + c.request.id)
            self.assertIn("истекло", self.edits()[0])
            self.assertFalse(c.consume(code))
        other = challenge()
        with patch("time.monotonic", return_value=time.monotonic() + TTL + 1):
            self.assertEqual(other.remaining, 0)
        with patch("time.time", return_value=other.request.created + TTL + 1):
            self.send(other.request.blob)
        self.assertEqual(len(guard.q("SELECT * FROM offline_requests")), 1)

    def test_tampering_and_attempts(self):
        c = challenge()
        req = c.request
        altered = req.blob[:22] + ("A" if req.blob[22] != "A" else "B") + req.blob[23:]
        with self.assertRaises(ValueError):
            parse_request(altered, PUBLIC)
        code = response_code(KEY, req.ephemeral, req, PUBLIC)
        wrong = ("0" if code[0] != "0" else "1") + code[1:]
        for _ in range(5):
            self.assertFalse(c.consume(wrong))
        self.assertFalse(c.consume(code))

    def test_switch_renew_and_stale_reply(self):
        d = self.dialog()
        d.poll.stop()
        d.send_online()
        d.open_offline()
        d.receive({"status": "approved", "token": "late"})
        self.daemon.assert_not_called()
        self.assertFalse(d.complete)
        old = d.challenge
        d.renew.click()
        self.assertFalse(old.remaining)
        self.assertNotEqual(d.challenge.request.id, old.request.id)
        curr = d.challenge
        d.online_tab.click()
        self.assertFalse(curr.remaining)
        d.poll.stop()
        d.receive({"status": "approved"})
        self.assertFalse(d.complete)
        self.assertTrue(d.btn_retry.isVisible())

    def test_local_http_online_approval(self):
        d = self.dialog()
        wait_for(d.btn_retry.isVisible)
        self.assertEqual(guard.FAKE_SENT, [])
        d.btn_retry.click()
        wait_for(lambda: d.req_id and guard.FAKE_SENT)
        self.click("ok:" + d.req_id)
        d.poll.start(1)
        wait_for(lambda: d.complete)
        self.assertEqual(d.result(), QDialog.DialogCode.Accepted)
        self.daemon.assert_called_once()
        token = self.daemon.call_args.args[0]
        self.assertEqual(guard.api_heartbeat({"token": token, "hwid": PC["hwid"]}, "local")["action"], "ok")

    def test_whitelist_and_legacy_requests(self):
        body = dict(PC, device_key=DEVICE)
        res = guard.api_auth_request(body, "legacy")
        self.assertEqual(res["status"], "pending")
        wait_for(lambda: guard.FAKE_SENT)
        self.click("wl:" + res["req_id"])
        d = self.dialog()
        wait_for(lambda: d.complete)
        self.daemon.assert_called_once()
        self.assertEqual(len(guard.q("SELECT * FROM requests")), 1)

    def test_lost_connection(self):
        with patch.object(auth, "GUARD_URL", "http://127.0.0.1:1"):
            d = self.dialog()
            # Trigger the deadline deterministically, without waiting for OS retries.
            wait_for(lambda: d.transport.active is not None)
            d.transport.timeout.start(1)
            wait_for(lambda: "Нет связи" in d.title.text())
            d.open_offline()
            self.assertFalse(d.poll.isActive())
            self.assertTrue(d.challenge.remaining)

    def test_direct_offline_launch(self):
        d = auth.AuthGateDialog(offline=True)
        self.addCleanup(d.reject)
        self.assertFalse(d.poll.isActive())
        self.assertIsNone(d.transport.active)
        code = response_code(KEY, d.challenge.request.ephemeral, d.challenge.request, PUBLIC)
        QTest.keyClicks(d.input_code, code.replace("-", "").lower())
        self.assertEqual(d.input_code.text(), code)
        QTest.keyClick(d.input_code, Qt.Key.Key_Return)
        self.assertEqual(d.result(), QDialog.DialogCode.Accepted)
