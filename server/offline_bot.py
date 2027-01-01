"""Offline approval in the existing Guard polling loop. No additional HTTP route."""
import os
import time
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

if __package__:
    from .guard_protocol import PREFIX, SERVER_PUBLIC, TTL, parse_request, public_bytes, response_code
else:
    from guard_protocol import PREFIX, SERVER_PUBLIC, TTL, parse_request, public_bytes, response_code


class OfflineBot:
    def __init__(self, query, tg, chat_id, is_admin, key_path, public_key=SERVER_PUBLIC):
        self.q, self.tg, self.chat_id, self.is_admin = query, tg, chat_id, is_admin
        self.public_key = public_key
        self.key_path = Path(key_path)
        self.bot_name = ""
        self.admin_ids = {i.strip() for i in os.getenv("MTKGUARD_OFFLINE_ADMIN_IDS", "").split(",") if i.strip()}
        self.q("""CREATE TABLE IF NOT EXISTS offline_requests(
            id TEXT PRIMARY KEY, blob TEXT NOT NULL, expires INTEGER NOT NULL,
            msg_id INTEGER, status TEXT NOT NULL, decided_by INTEGER)""", commit=True)

    def _allowed(self, user):
        if not user.get("id") or user.get("is_bot"):
            return False
        if self.admin_ids:
            return str(user["id"]) in self.admin_ids
        return self.is_admin((user.get("username") or "").lower())

    def _key(self):
        try:
            key = X25519PrivateKey.from_private_bytes(self.key_path.read_bytes())
            if public_bytes(key) == self.public_key:
                return key
        except (ValueError, OSError):
            pass
        raise ValueError("Офлайн-вход не настроен. Проверьте ключ сервера Guard.")

    def _code(self, request):
        key = self._key()
        try:
            return response_code(key, request.ephemeral, request, self.public_key)
        except ValueError:
            raise ValueError("Повреждён запрос MTK1. Создайте новый.")

    def _card(self, request):
        return (f"🔐 <b>Офлайн-вход · #{request.label}</b>\n"
                f"Метка ПК  <code>{request.machine}</code>\n"
                "Один запуск без удалённого управления.")

    def message(self, msg):
        text = (msg.get("text") or "").strip()
        head, *rest = text.split(maxsplit=1) or [""]
        cmd, _, target = head.lower().partition("@")
        explicit = cmd == "/offline"
        if not explicit and not text.startswith(PREFIX):
            return False
        if (not self.chat_id or msg.get("chat", {}).get("id") != self.chat_id
                or (explicit and target and target != self.bot_name)
                or msg.get("from", {}).get("is_bot")):
            return True

        def send(body, **extra):
            payload = {"chat_id": self.chat_id, "text": body, "parse_mode": "HTML", **extra}
            if msg.get("message_thread_id") and msg.get("is_topic_message"):
                payload["message_thread_id"] = msg["message_thread_id"]
            if msg.get("message_id"):
                payload["reply_parameters"] = {"message_id": msg["message_id"], "allow_sending_without_reply": True}
            return self.tg("sendMessage", payload)

        if explicit and not rest:
            send("В окне входа выберите «Без интернета» и пришлите <code>/offline MTK1.…</code>.")
            return True
        now = int(time.time())
        try:
            request = parse_request(rest[0] if explicit else text, self.public_key)
            if request.created > now + 120 or request.created + TTL <= now:
                raise ValueError("Запрос истёк или часы ПК сбиты. Проверьте время и создайте новый запрос.")
            self._key()
        except ValueError as exc:
            send(str(exc))
            return True

        self.q("DELETE FROM offline_requests WHERE expires < ?", (now - 86400,), commit=True)
        existing = self.q("SELECT status FROM offline_requests WHERE id=?", (request.id,), one=True)
        if existing:
            send(f"Запрос #{request.label} уже в группе. Используйте исходную карточку или создайте новый запрос.")
            return True
        # Both messages and callbacks are serialized by the one Guard bot_loop.
        result = send(self._card(request), reply_markup={"inline_keyboard": [[
            {"text": "Выдать ключ", "callback_data": f"of_ok:{request.id}"},
            {"text": "Отклонить", "callback_data": f"of_no:{request.id}"}
        ]]})
        if result.get("ok"):
            self.q("INSERT INTO offline_requests(id, blob, expires, msg_id, status) VALUES(?,?,?,?,'pending')",
                   (request.id, request.blob, request.created + TTL, result["result"]["message_id"]), commit=True)
        return True

    def callback(self, cb):
        action, _, rid = cb.get("data", "").partition(":")
        if action not in ("of_ok", "of_no"):
            return False

        def answer(text):
            self.tg("answerCallbackQuery", {"callback_query_id": cb["id"], "text": text})
            return True

        user = cb.get("from", {})
        msg = cb.get("message", {})
        if not self.chat_id or msg.get("chat", {}).get("id") != self.chat_id or not self._allowed(user):
            return answer("Только для администратора группы Guard.")
        row = self.q("SELECT * FROM offline_requests WHERE id=?", (rid,), one=True)
        if not row or row["msg_id"] != msg.get("message_id") or row["status"] != "pending":
            return answer("Запрос уже обработан или истёк.")
        request = parse_request(row["blob"], self.public_key)
        if row["expires"] <= time.time():
            state, suffix = "expired", "Время истекло. Создайте новый запрос."
        elif action == "of_no":
            state, suffix = "denied", "Запуск отклонён."
        else:
            try:
                code = self._code(request)
            except ValueError as exc:
                return answer(str(exc))
            state, suffix = "approved", f"Ключ на один запуск\n<code>{code}</code>"
        # Edit the original message. A network retry cannot produce a different key.
        result = self.tg("editMessageText", {"chat_id": self.chat_id, "message_id": row["msg_id"],
                                             "text": self._card(request) + "\n\n" + suffix,
                                             "parse_mode": "HTML", "reply_markup": {"inline_keyboard": []}})
        if not result.get("ok"):
            return answer("Не удалось обновить карточку. Повторите попытку.")
        self.q("UPDATE offline_requests SET status=?, decided_by=? WHERE id=? AND status='pending'",
               (state, user["id"], rid), commit=True)
        return answer("Ключ выдан." if state == "approved" else suffix)
