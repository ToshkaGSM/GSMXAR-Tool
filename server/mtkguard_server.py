#!/usr/bin/env python3
"""
MTK Guard Server — единственный владелец Telegram-бота и белого списка ПК
для MTKClient Pro. Для офлайн-ключей требуется python3-cryptography.

ЗАЧЕМ
-----
Telegram отдаёт getUpdates только ОДНОМУ процессу на токен. Когда бот жил
внутри каждой копии программы, копии воровали друг у друга нажатия кнопок и
команду /wl (отсюда «авторизация висит» и «/wl не работает»). Теперь бота
опрашивает только этот сервер, а программы ходят к нему по HTTPS.
Токен бота в клиент больше НЕ вшивается.

ЗАПУСК
------
  python3 mtkguard_server.py              (слушает 127.0.0.1:8710, наружу — через nginx)

НАСТРОЙКА — файл .env рядом со скриптом:
  MTKGUARD_BOT_TOKEN=123:ABC       токен ОТДЕЛЬНОГО бота (не того, что у сайта)
  MTKGUARD_CHAT_ID=-100...         id группы «GSMXAR | Заказы» (узнать: /id в группе)
  MTKGUARD_ADMINS=antoshkagsm,gsm_x_already
  MTKGUARD_LISTEN=127.0.0.1:8710   (необязательно)
  MTKGUARD_DB=/opt/mtkguard/mtkguard.sqlite3   (необязательно)

API (всё POST, JSON):
  /api/auth/request   {hwid, device_key, pc_name, username, os_info, cpu, app_version}
                      -> {status: approved, token} | {status: pending, req_id}
  /api/auth/status    {req_id, device_key} -> {status: pending|approved|denied|expired, token?}
  /api/heartbeat      {token, hwid} -> {action: ok|kill|unknown}
  GET /api/health     -> {ok: true}
"""

import hashlib
import hmac
import html
import json
import logging
import os
import re
import secrets
import socket
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import defaultdict, deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

if __package__:
    from .offline_bot import OfflineBot
else:
    from offline_bot import OfflineBot

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


# ================================================================ конфиг
def _load_dotenv(path):
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv(os.path.join(BASE_DIR, ".env"))

BOT_TOKEN = os.environ.get("MTKGUARD_BOT_TOKEN", "")
ADMIN_CHAT_ID = int(os.environ.get("MTKGUARD_CHAT_ID", "0") or 0)
ADMINS = {
    u.strip().lower().lstrip("@")
    for u in os.environ.get("MTKGUARD_ADMINS", "").split(",")
    if u.strip()
}
LISTEN = os.environ.get("MTKGUARD_LISTEN", "127.0.0.1:8710")
DB_PATH = os.environ.get("MTKGUARD_DB", os.path.join(BASE_DIR, "mtkguard.sqlite3"))
# Тестовый режим без Telegram (для самопроверки): MTKGUARD_FAKE_TG=1
FAKE_TG = os.environ.get("MTKGUARD_FAKE_TG") == "1"

REQUEST_TTL = 15 * 60       # сколько живёт запрос без ответа админа
ONLINE_WINDOW = 120         # «в сети», если heartbeat был за последние 2 минуты
RATE_LIMIT_PER_MIN = 6      # новых запросов на запуск с одного IP в минуту
MAX_BODY = 8 * 1024

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("mtkguard")

HWID_RE = re.compile(r"^[A-Za-z0-9\-]{8,48}$")


def now() -> int:
    return int(time.time())


def esc(s) -> str:
    return html.escape(str(s if s is not None else ""), quote=False)


def key_hash(device_key: str) -> str:
    return hashlib.sha256(device_key.encode("utf-8")).hexdigest()


# ================================================================ база
_db_lock = threading.RLock()
db = sqlite3.connect(DB_PATH, check_same_thread=False)
db.row_factory = sqlite3.Row
db.executescript("""
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS whitelist(
    hwid TEXT PRIMARY KEY, key_hash TEXT NOT NULL,
    pc_name TEXT, username TEXT, os_info TEXT,
    added_at INTEGER, added_by TEXT
);
CREATE TABLE IF NOT EXISTS requests(
    req_id TEXT PRIMARY KEY, hwid TEXT, key_hash TEXT, info TEXT, ip TEXT,
    status TEXT, msg_id INTEGER, card TEXT, created_at INTEGER,
    decided_by TEXT, token TEXT
);
CREATE TABLE IF NOT EXISTS sessions(
    token TEXT PRIMARY KEY, hwid TEXT, pc_name TEXT, username TEXT, ip TEXT,
    via TEXT, created_at INTEGER, last_seen INTEGER,
    kill INTEGER DEFAULT 0, kill_reason TEXT
);
CREATE INDEX IF NOT EXISTS idx_sessions_hwid ON sessions(hwid);
CREATE INDEX IF NOT EXISTS idx_requests_hwid ON requests(hwid, status);
""")
db.commit()


def q(sql, args=(), one=False, commit=False):
    with _db_lock:
        cur = db.execute(sql, args)
        rows = cur.fetchall()
        if commit:
            db.commit()
        return (rows[0] if rows else None) if one else rows


def new_session(hwid: str, info: dict, ip: str, via: str) -> str:
    token = secrets.token_urlsafe(32)
    q("INSERT INTO sessions(token, hwid, pc_name, username, ip, via, created_at, last_seen)"
      " VALUES(?,?,?,?,?,?,?,?)",
      (token, hwid, info.get("pc_name"), info.get("username"), ip, via, now(), now()),
      commit=True)
    return token


# ================================================================ Telegram
FAKE_SENT = []  # в тестовом режиме сюда складываются «отправленные» сообщения


def tg(method: str, payload: dict = None, timeout: float = 15) -> dict:
    """Вызов Bot API. Telegram отвечает JSON и на ошибки (400/403/409) — разбираем всегда."""
    payload = payload or {}
    if FAKE_TG:
        FAKE_SENT.append((method, payload))
        if method == "sendMessage":
            return {"ok": True, "result": {"message_id": len(FAKE_SENT)}}
        if method == "getUpdates":
            time.sleep(1)
            return {"ok": True, "result": []}
        return {"ok": True, "result": {}}

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            data = json.loads(e.read().decode("utf-8"))
        except Exception:
            data = {"ok": False, "error_code": e.code, "description": str(e)}
    if not data.get("ok") and method != "getUpdates":
        log.warning("Telegram %s: %s", method, data.get("description"))
    return data


def is_admin(username) -> bool:
    return bool(username) and username.lower() in ADMINS


offline = OfflineBot(q, tg, ADMIN_CHAT_ID, is_admin,
                     os.getenv("MTKGUARD_OFFLINE_KEY", os.path.join(BASE_DIR, "offline.key")))


def build_card(req_id: str, info: dict, ip: str, warn: str = "") -> str:
    lines = [
        f"🔐 <b>Запрос запуска MTKClient Pro {esc(info.get('app_version'))}</b>",
        "",
        f"💻 <b>Компьютер:</b> <code>{esc(info.get('pc_name'))} ({esc(info.get('username'))})</code>",
        f"🖥 <b>Система:</b> <code>{esc(info.get('os_info'))}</code>",
        f"⚙️ <b>Процессор:</b> <code>{esc(info.get('cpu'))}</code>",
        f"🌐 <b>IP-адрес:</b> <code>{esc(ip)}</code>",
        f"🔑 <b>HWID:</b> <code>{esc(info.get('hwid'))}</code>",
        f"🆔 <b>Запрос:</b> #{esc(req_id)}",
    ]
    if warn:
        lines += ["", warn]
    return "\n".join(lines)


def card_keyboard(req_id: str) -> dict:
    return {"inline_keyboard": [
        [{"text": "✅ Разрешить (1 раз)", "callback_data": f"ok:{req_id}"},
         {"text": "❌ Отклонить", "callback_data": f"no:{req_id}"}],
        [{"text": "⭐ В белый список (навсегда)", "callback_data": f"wl:{req_id}"}],
    ]}


def send_whitelist(chat_id: int):
    rows = q("SELECT * FROM whitelist ORDER BY added_at")
    if not rows:
        tg("sendMessage", {"chat_id": chat_id, "text": "📋 <b>Белый список пуст.</b>",
                           "parse_mode": "HTML"})
        return
    lines = [f"⭐ <b>Белый список MTKClient Pro ({len(rows)}):</b>\n"]
    kb = []
    for r in rows[:40]:
        pc = f"{r['pc_name']} ({r['username']})"
        added = time.strftime("%d.%m.%Y %H:%M", time.localtime(r["added_at"] or 0))
        lines.append(f"• <b>{esc(pc)}</b>\n  🔑 <code>{esc(r['hwid'])}</code>\n"
                     f"  🕒 {added}, добавил @{esc(r['added_by'])}")
        kb.append([
            {"text": f"🗑 Убрать: {pc}"[:60], "callback_data": f"delwl:{r['hwid']}"},
            {"text": "🔒 Убрать + закрыть", "callback_data": f"kill:{r['hwid']}"},
        ])
    tg("sendMessage", {"chat_id": chat_id, "text": "\n".join(lines), "parse_mode": "HTML",
                       "reply_markup": {"inline_keyboard": kb}})


def send_online(chat_id: int):
    rows = q("SELECT hwid, pc_name, username, ip, via, MAX(last_seen) AS ls FROM sessions"
             " WHERE kill=0 AND last_seen>=? GROUP BY hwid ORDER BY ls DESC",
             (now() - ONLINE_WINDOW,))
    if not rows:
        tg("sendMessage", {"chat_id": chat_id, "text": "📴 Сейчас никто не запущен."})
        return
    lines = [f"🟢 <b>Сейчас запущено ({len(rows)}):</b>\n"]
    kb = []
    for r in rows:
        pc = f"{r['pc_name']} ({r['username']})"
        via = "белый список" if r["via"] == "whitelist" else "разовый допуск"
        lines.append(f"• <b>{esc(pc)}</b> — {esc(r['ip'])}, {via}\n  🔑 <code>{esc(r['hwid'])}</code>")
        kb.append([{"text": f"🔒 Закрыть: {pc}"[:60], "callback_data": f"kill:{r['hwid']}"}])
    tg("sendMessage", {"chat_id": chat_id, "text": "\n".join(lines), "parse_mode": "HTML",
                       "reply_markup": {"inline_keyboard": kb}})


HELP_TEXT = (
    "🛡️ <b>MTKClient Pro Guard работает</b>\n\n"
    "/wl — белый список ПК (убрать / убрать и закрыть)\n"
    "/online — кто сейчас запущен\n"
    "/offline MTK1.… — запросить ключ на один запуск\n"
    "/id — id этого чата"
)


def handle_message(msg: dict):
    if offline.message(msg):
        return
    chat = msg.get("chat", {})
    cid = chat.get("id")
    uname = (msg.get("from", {}).get("username") or "").lower()
    text = (msg.get("text") or "").strip()
    if not text.startswith("/"):
        return
    cmd = text.split()[0].split("@")[0].lower()

    if cmd == "/id" and is_admin(uname):  # помогает при первой настройке
        tg("sendMessage", {"chat_id": cid, "text": f"id чата: <code>{cid}</code>",
                           "parse_mode": "HTML"})
        return

    allowed = (cid == ADMIN_CHAT_ID) or (chat.get("type") == "private" and is_admin(uname))
    if not allowed:
        return
    if cmd in ("/wl", "/whitelist"):
        send_whitelist(cid)
    elif cmd == "/online":
        send_online(cid)
    elif cmd in ("/start", "/help"):
        tg("sendMessage", {"chat_id": cid, "text": HELP_TEXT, "parse_mode": "HTML"})


def handle_callback(cb: dict):
    if offline.callback(cb):
        return
    data = cb.get("data", "")
    uname = (cb.get("from", {}).get("username") or "").lower()
    msg = cb.get("message", {})
    chat_id = msg.get("chat", {}).get("id")
    msg_id = msg.get("message_id")

    if not is_admin(uname):
        tg("answerCallbackQuery", {"callback_query_id": cb["id"],
                                   "text": "⛔ Нет прав администратора", "show_alert": True})
        return

    action, _, arg = data.partition(":")

    if action in ("ok", "no", "wl"):
        with _db_lock:
            req = q("SELECT * FROM requests WHERE req_id=?", (arg,), one=True)
            if not req or req["status"] != "pending":
                tg("answerCallbackQuery", {"callback_query_id": cb["id"],
                                           "text": "Запрос уже обработан или истёк"})
                return
            info = json.loads(req["info"])
            if action == "no":
                status, suffix, note = "denied", f"🔴 <b>ОТКЛОНЕНО</b> — @{esc(uname)}", "❌ Отклонено"
            elif action == "ok":
                status, suffix, note = ("approved", f"🟢 <b>РАЗРЕШЕНО (1 запуск)</b> — @{esc(uname)}",
                                        "✅ Разрешено")
            else:
                q("INSERT OR REPLACE INTO whitelist(hwid, key_hash, pc_name, username, os_info,"
                  " added_at, added_by) VALUES(?,?,?,?,?,?,?)",
                  (req["hwid"], req["key_hash"], info.get("pc_name"), info.get("username"),
                   info.get("os_info"), now(), uname))
                status, suffix, note = ("approved", f"⭐ <b>ДОБАВЛЕН В БЕЛЫЙ СПИСОК</b> — @{esc(uname)}",
                                        "⭐ В белом списке")
            q("UPDATE requests SET status=?, decided_by=? WHERE req_id=?", (status, uname, arg),
              commit=True)
        tg("editMessageText", {"chat_id": chat_id, "message_id": msg_id,
                               "text": f"{req['card']}\n\n{suffix}", "parse_mode": "HTML"})
        tg("answerCallbackQuery", {"callback_query_id": cb["id"], "text": note})
        return

    if action in ("delwl", "kill"):
        hwid = arg
        row = q("SELECT pc_name, username FROM whitelist WHERE hwid=?", (hwid,), one=True) or \
            q("SELECT pc_name, username FROM sessions WHERE hwid=? ORDER BY last_seen DESC",
              (hwid,), one=True)
        pc = f"{row['pc_name']} ({row['username']})" if row else hwid
        q("DELETE FROM whitelist WHERE hwid=?", (hwid,))
        if action == "kill":
            q("UPDATE sessions SET kill=1, kill_reason=? WHERE hwid=? AND kill=0",
              (f"доступ отозван администратором @{uname}", hwid), commit=True)
            text = (f"🔒 <b>{esc(pc)}</b> убран из белого списка, программа будет закрыта "
                    f"(после окончания текущей прошивки) — @{esc(uname)}")
            note = "Будет закрыто"
        else:
            with _db_lock:
                db.commit()
            text = (f"🗑 <b>{esc(pc)}</b> убран из белого списка — @{esc(uname)}.\n"
                    "При следующем запуске снова понадобится подтверждение.")
            note = "Убрано"
        tg("sendMessage", {"chat_id": chat_id, "text": text, "parse_mode": "HTML"})
        tg("answerCallbackQuery", {"callback_query_id": cb["id"], "text": note})
        return

    tg("answerCallbackQuery", {"callback_query_id": cb["id"]})


def bot_loop():
    wh = tg("getWebhookInfo")
    if (wh.get("result") or {}).get("url"):
        log.error("На этом токене висит webhook (%s) — getUpdates работать не будет. "
                  "Сделай для Guard отдельного бота.", wh["result"]["url"])
    me = tg("getMe")
    offline.bot_name = ((me.get("result") or {}).get("username") or "").lower()
    log.info("Бот: @%s", (me.get("result") or {}).get("username"))

    offset = None
    while True:
        try:
            # urlopen timeout (35) ОБЯЗАТЕЛЬНО больше long-poll timeout (25)
            res = tg("getUpdates", {"offset": offset, "timeout": 25,
                                    "allowed_updates": ["message", "callback_query"]}, timeout=35)
        except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as e:
            log.warning("getUpdates: сеть (%s), повтор через 3с", e)
            time.sleep(3)
            continue

        if not res.get("ok"):
            if res.get("error_code") == 409:
                log.error("409 Conflict: этот токен опрашивает кто-то ещё (старая версия "
                          "программы или webhook). Выпусти новый токен в @BotFather.")
            else:
                log.warning("getUpdates: %s", res.get("description"))
            time.sleep(5)
            continue

        for upd in res.get("result", []):
            offset = upd["update_id"] + 1
            try:
                if "callback_query" in upd:
                    handle_callback(upd["callback_query"])
                elif "message" in upd:
                    handle_message(upd["message"])
            except Exception:
                log.exception("Ошибка обработки апдейта %s", upd.get("update_id"))


def expire_loop():
    """Помечает старые запросы истёкшими (снимает с них кнопки) и чистит старые сессии."""
    while True:
        time.sleep(60)
        try:
            rows = q("SELECT * FROM requests WHERE status='pending' AND created_at<?",
                     (now() - REQUEST_TTL,))
            for r in rows:
                q("UPDATE requests SET status='expired' WHERE req_id=?", (r["req_id"],), commit=True)
                if r["msg_id"]:
                    tg("editMessageText", {"chat_id": ADMIN_CHAT_ID, "message_id": r["msg_id"],
                                           "text": f"{r['card']}\n\n⌛ <b>Истёк без ответа</b>",
                                           "parse_mode": "HTML"})
            q("DELETE FROM sessions WHERE last_seen<?", (now() - 30 * 86400,))
            q("DELETE FROM requests WHERE created_at<?", (now() - 30 * 86400,), commit=True)
        except Exception:
            log.exception("expire_loop")


# ================================================================ HTTP API
class ApiError(Exception):
    def __init__(self, code: int, msg: str):
        super().__init__(msg)
        self.code = code
        self.msg = msg


_rate = defaultdict(deque)
_rate_lock = threading.Lock()


def check_rate(ip: str):
    with _rate_lock:
        dq = _rate[ip]
        t = time.monotonic()
        while dq and t - dq[0] > 60:
            dq.popleft()
        if len(dq) >= RATE_LIMIT_PER_MIN:
            raise ApiError(429, "Слишком много запросов, подождите минуту")
        dq.append(t)


def _str(body: dict, key: str, lo: int, hi: int, required=True) -> str:
    v = body.get(key, "")
    if not isinstance(v, str):
        v = str(v)
    v = v.strip()
    if required and len(v) < lo:
        raise ApiError(400, f"Поле {key} обязательно")
    return v[:hi]


def api_auth_request(body: dict, ip: str) -> dict:
    hwid = _str(body, "hwid", 8, 48).upper()
    if not HWID_RE.match(hwid):
        raise ApiError(400, "Некорректный HWID")
    device_key = _str(body, "device_key", 32, 128)
    info = {
        "hwid": hwid,
        "pc_name": _str(body, "pc_name", 0, 64, False),
        "username": _str(body, "username", 0, 64, False),
        "os_info": _str(body, "os_info", 0, 160, False),
        "cpu": _str(body, "cpu", 0, 160, False),
        "app_version": _str(body, "app_version", 0, 32, False),
    }
    kh = key_hash(device_key)

    warn = ""
    wl = q("SELECT key_hash FROM whitelist WHERE hwid=?", (hwid,), one=True)
    if wl:
        if hmac.compare_digest(wl["key_hash"], kh):
            return {"status": "approved", "token": new_session(hwid, info, ip, "whitelist"),
                    "via": "whitelist"}
        warn = ("⚠️ <b>Этот HWID есть в белом списке, но ключ устройства не совпал.</b>\n"
                "Это подмена HWID или переустановка Windows / сброс реестра.")

    # не плодим карточки: если по этому ПК уже висит живой запрос — возвращаем его
    pend = q("SELECT req_id FROM requests WHERE hwid=? AND key_hash=? AND status='pending'"
             " AND created_at>=?", (hwid, kh, now() - REQUEST_TTL), one=True)
    if pend:
        return {"status": "pending", "req_id": pend["req_id"]}

    # New clients let users choose offline mode before creating a Telegram card.
    # Older clients omit check_only and continue to request approval immediately.
    if body.get("check_only") is True:
        return {"status": "ready"}

    if not ADMIN_CHAT_ID:
        raise ApiError(503, "Сервер Guard ещё не настроен (нет id группы)")
    check_rate(ip)
    req_id = secrets.token_hex(4)
    card = build_card(req_id, info, ip, warn)
    # Сначала сохраняем запрос и СРАЗУ отвечаем программе, а карточку в Telegram
    # шлём в фоне. Раньше ответ ждал sendMessage: если до api.telegram.org было
    # медленно, программа ловила таймаут и запускалась только с N-й попытки.
    q("INSERT INTO requests(req_id, hwid, key_hash, info, ip, status, msg_id, card, created_at)"
      " VALUES(?,?,?,?,?,'pending',NULL,?,?)",
      (req_id, hwid, kh, json.dumps(info, ensure_ascii=False), ip, card, now()), commit=True)
    threading.Thread(target=send_card, args=(req_id, card), daemon=True).start()
    log.info("Новый запрос #%s от %s (%s)", req_id, info["pc_name"], ip)
    return {"status": "pending", "req_id": req_id}


def send_card(req_id: str, card: str):
    """Отправляет карточку запроса в группу, повторяя попытки, пока запрос жив."""
    deadline = time.time() + REQUEST_TTL
    attempt = 0
    while time.time() < deadline:
        attempt += 1
        t0 = time.time()
        try:
            res = tg("sendMessage", {"chat_id": ADMIN_CHAT_ID, "text": card, "parse_mode": "HTML",
                                     "reply_markup": card_keyboard(req_id)}, timeout=20)
        except Exception as e:
            res = {"ok": False, "description": str(e)}
        took = time.time() - t0
        if res.get("ok"):
            q("UPDATE requests SET msg_id=? WHERE req_id=?",
              (res["result"]["message_id"], req_id), commit=True)
            if took > 5 or attempt > 1:
                log.warning("Карточка #%s ушла в Telegram за %.1fс (попытка %d) — "
                            "медленная связь VPS → Telegram", req_id, took, attempt)
            return
        log.warning("Карточка #%s не отправлена (попытка %d, %.1fс): %s",
                    req_id, attempt, took, res.get("description"))
        time.sleep(10)


def api_auth_status(body: dict, ip: str) -> dict:
    req_id = _str(body, "req_id", 4, 32)
    device_key = _str(body, "device_key", 32, 128)
    with _db_lock:
        req = q("SELECT * FROM requests WHERE req_id=?", (req_id,), one=True)
        if not req or not hmac.compare_digest(req["key_hash"], key_hash(device_key)):
            raise ApiError(404, "Запрос не найден")
        status = req["status"]
        if status == "pending" and req["created_at"] < now() - REQUEST_TTL:
            status = "expired"
        if status != "approved":
            return {"status": status, "by": req["decided_by"]}
        token = req["token"]
        if not token:
            via = "whitelist" if q("SELECT 1 FROM whitelist WHERE hwid=?", (req["hwid"],),
                                   one=True) else "once"
            token = new_session(req["hwid"], json.loads(req["info"]), ip, via)
            q("UPDATE requests SET token=? WHERE req_id=?", (token, req_id), commit=True)
    return {"status": "approved", "token": token, "by": req["decided_by"]}


def api_heartbeat(body: dict, ip: str) -> dict:
    token = _str(body, "token", 16, 128)
    hwid = _str(body, "hwid", 8, 48).upper()
    s = q("SELECT * FROM sessions WHERE token=?", (token,), one=True)
    if not s or s["hwid"] != hwid:
        return {"action": "unknown"}
    if s["kill"]:
        return {"action": "kill", "reason": s["kill_reason"] or "доступ отозван"}
    q("UPDATE sessions SET last_seen=?, ip=? WHERE token=?", (now(), ip, token), commit=True)
    return {"action": "ok"}


ROUTES = {
    "/api/auth/request": api_auth_request,
    "/api/auth/status": api_auth_status,
    "/api/heartbeat": api_heartbeat,
}


class Handler(BaseHTTPRequestHandler):
    server_version = "MTKGuard/1.0"

    def log_message(self, fmt, *args):  # не засоряем журнал каждым heartbeat
        pass

    def _ip(self) -> str:
        peer = self.client_address[0]
        if peer in ("127.0.0.1", "::1"):  # за nginx — доверяем его заголовкам
            fwd = self.headers.get("X-Real-IP") or self.headers.get("X-Forwarded-For", "")
            if fwd:
                return fwd.split(",")[0].strip()
        return peer

    def _send(self, code: int, obj: dict):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _route(self):
        path = self.path.split("?", 1)[0]
        # поддержка префикса location (/mtkguard/api/... за nginx без rewrite)
        idx = path.find("/api/")
        return path[idx:] if idx >= 0 else path

    def do_GET(self):
        if self._route() == "/api/health":
            self._send(200, {"ok": True})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        fn = ROUTES.get(self._route())
        if not fn:
            self._send(404, {"error": "not found"})
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > MAX_BODY:
                raise ApiError(400, "Пустой или слишком большой запрос")
            body = json.loads(self.rfile.read(n).decode("utf-8"))
            if not isinstance(body, dict):
                raise ApiError(400, "Ожидался JSON-объект")
            self._send(200, fn(body, self._ip()))
        except ApiError as e:
            self._send(e.code, {"error": e.msg})
        except json.JSONDecodeError:
            self._send(400, {"error": "Некорректный JSON"})
        except Exception:
            log.exception("API %s", self.path)
            self._send(500, {"error": "Внутренняя ошибка сервера"})


def main():
    if not FAKE_TG and (not BOT_TOKEN or not ADMINS):
        sys.exit("Заполни MTKGUARD_BOT_TOKEN и MTKGUARD_ADMINS в .env")
    if not ADMIN_CHAT_ID:
        log.warning("MTKGUARD_CHAT_ID не задан — режим настройки: напиши /id в группе, "
                    "впиши id в .env и перезапусти сервис.")
    host, _, port = LISTEN.rpartition(":")
    threading.Thread(target=bot_loop, daemon=True, name="bot").start()
    threading.Thread(target=expire_loop, daemon=True, name="expire").start()
    srv = ThreadingHTTPServer((host or "127.0.0.1", int(port)), Handler)
    log.info("MTK Guard слушает http://%s", LISTEN)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
