"""Access control for GSMXAR Tool. Telegram and issuance keys stay on Guard."""
import os
import sys
import json
import socket
import getpass
from functools import lru_cache
import secrets
import platform
import urllib.request
import urllib.error

try:
    import winreg
except ImportError:  # не Windows (тест/разработка)
    winreg = None

from PyQt6.QtWidgets import (
    QApplication, QDialog, QVBoxLayout, QHBoxLayout, QLineEdit, QFrame, QMessageBox
)
from PyQt6.QtCore import Qt, QTimer, QProcess, QUrl
from PyQt6.QtGui import QIcon, QPixmap, QPainter, QColor
from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkRequest, QNetworkReply
import segno

from pro_ui import brand, Button, label, VERSION, MINT
from server.guard_protocol import Challenge, normalize_code

# ================= КОНФИГУРАЦИЯ GUARD =================
# Local test servers are supported in source builds only.
GUARD_URL = "https://gsmxar.online/mtkguard"
if not getattr(sys, "frozen", False):
    GUARD_URL = os.getenv("MTKGUARD_URL", GUARD_URL).rstrip("/")
APP_VERSION = "GSMXAR Tool " + VERSION
HEARTBEAT_SEC = 20
# ======================================================

REG_PATH = r"Software\MTKClientPro\Security"
_bg_daemon_instance = None
_session_token = None
_pc_info_cache = None


# ------------------------------------------------------------------ ПК и ключ
def _get_machine_guid() -> str:
    if winreg is None:  # не Windows — стабильный id из имени хоста
        import hashlib
        return "DEV-" + hashlib.sha256(socket.gethostname().encode()).hexdigest()[:32].upper()
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            guid, _ = winreg.QueryValueEx(key, "MachineGuid")
            return str(guid).upper()
    except Exception:
        return "UNKNOWN-HWID"


@lru_cache(maxsize=1)
def get_device_key() -> str:
    """Секрет этого ПК. Создаётся один раз и лежит в HKCU. На сервер уходит
    сам ключ, а хранится там только его SHA-256."""
    if winreg is None:
        path = os.path.join(os.path.expanduser("~"), ".mtkclientpro_device_key")
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                k = f.read().strip()
                if len(k) >= 32:
                    return k
        k = secrets.token_hex(32)
        with open(path, "w", encoding="utf-8") as f:
            f.write(k)
        return k

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_PATH, 0, winreg.KEY_READ) as key:
            k, _ = winreg.QueryValueEx(key, "DeviceKey")
            if isinstance(k, str) and len(k) >= 32:
                return k
    except OSError:
        pass
    k = secrets.token_hex(32)
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, REG_PATH) as key:
            winreg.SetValueEx(key, "DeviceKey", 0, winreg.REG_SZ, k)
    except OSError:
        pass
    return k


def get_pc_fingerprint() -> dict:
    """Данные о ПК. Внешний IP больше не узнаём через ipify — его видит сервер."""
    global _pc_info_cache
    if _pc_info_cache is None:
        _pc_info_cache = {
            "hwid": _get_machine_guid(),
            "pc_name": socket.gethostname(),
            "username": getpass.getuser(),
            "os_info": f"{platform.system()} {platform.release()} ({platform.version()})",
            "cpu": platform.processor() or platform.machine(),
            "app_version": APP_VERSION,
        }
    return dict(_pc_info_cache)


# ------------------------------------------------------------------ HTTP
class GuardError(Exception):
    """Ошибка связи с сервером Guard. .network=True — сервер недоступен вообще."""
    def __init__(self, msg: str, network: bool = False, code: int = 0):
        super().__init__(msg)
        self.network = network
        self.code = code


def api_post(path: str, payload: dict, timeout: float = 12) -> dict:
    url = f"{GUARD_URL}{path}"
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={
        "Content-Type": "application/json",
        "User-Agent": f"GSMXARTool/{VERSION}",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode("utf-8")).get("error") or str(e)
        except Exception:
            msg = f"HTTP {e.code}"
        raise GuardError(msg, code=e.code)
    except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, OSError) as e:
        reason = getattr(e, "reason", e)
        raise GuardError(f"нет связи с сервером ({reason})", network=True)
    except ValueError:
        raise GuardError("сервер вернул некорректный ответ")


def request_launch() -> dict:
    payload = get_pc_fingerprint()
    payload["device_key"] = get_device_key()
    return api_post("/api/auth/request", payload)


def poll_status(req_id: str) -> dict:
    return api_post("/api/auth/status", {"req_id": req_id, "device_key": get_device_key()})


# ------------------------------------------------------------------ heartbeat + kill
def _busy_processes():
    """Все QProcess приложения, которые сейчас что-то делают (прошивка, дамп...)."""
    app = QApplication.instance()
    if app is None:
        return []
    busy = []
    for w in app.topLevelWidgets():
        for p in w.findChildren(QProcess):
            if p.state() != QProcess.ProcessState.NotRunning:
                busy.append(p)
    return busy


class GuardTransport:
    """One cancellable Qt request at a time. No blocking waits on the GUI thread."""
    def __init__(self, parent):
        self.manager = QNetworkAccessManager(parent)
        self.active = None
        self.timeout = QTimer(parent)
        self.timeout.setSingleShot(True)
        self.timeout.timeout.connect(self._abort)

    def _abort(self):
        if self.active is not None:
            self.active.abort()

    def cancel(self):
        self.timeout.stop()
        reply, self.active = self.active, None
        if reply is not None:
            reply.abort()

    def post(self, path, body, callback):
        self.cancel()
        request = QNetworkRequest(QUrl(GUARD_URL + path))
        request.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, "application/json")
        request.setRawHeader(b"User-Agent", f"GSMXARTool/{VERSION}".encode())
        request.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                             QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
        reply = self.manager.post(request, json.dumps(body).encode())
        self.active = reply
        self.timeout.start(12000)

        def finished():
            reply.deleteLater()
            if reply is not self.active:
                return
            self.active = None
            self.timeout.stop()
            status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute) or 0
            if not status:
                callback({"network": True})
                return
            try:
                result = json.loads(bytes(reply.readAll()))
            except (ValueError, UnicodeError):
                result = None
            if status != 200 or reply.error() != QNetworkReply.NetworkError.NoError:
                detail = result.get("error") if isinstance(result, dict) else None
                result = {"error": detail or f"Ошибка Guard (HTTP {status})."}
            if not isinstance(result, dict):
                result = {"error": "Некорректный ответ Guard."}
            callback(result)

        reply.finished.connect(finished)


class HeartbeatDaemon:
    def __init__(self, token, app):
        self.payload = {"token": token, "hwid": get_pc_fingerprint()["hwid"]}
        self.transport = GuardTransport(app)
        self.timer = QTimer(app)
        self.timer.timeout.connect(self.beat)
        self.timer.start(HEARTBEAT_SEC * 1000)
        app.aboutToQuit.connect(self.stop)
        self.beat()

    def stop(self):
        self.timer.stop()
        self.transport.cancel()

    def beat(self):
        self.transport.post("/api/heartbeat", self.payload, self.receive)

    def receive(self, result):
        if result.get("action") == "kill":
            self.stop()
            _safe_force_quit(result.get("reason") or "доступ отозван администратором")


def _safe_force_quit(reason: str):
    """Закрывает программу по команде администратора, но НЕ посреди прошивки:
    если идёт запись — ждём её окончания и проверяем снова каждые 5 секунд."""
    app = QApplication.instance()
    if app is None:
        return
    if _busy_processes():
        if not getattr(app, "_guard_kill_pending", False):
            app._guard_kill_pending = True
            for w in app.topLevelWidgets():
                log = getattr(w, "txt_log", None)
                if log is not None:
                    log.appendPlainText(
                        f"\n[СИСТЕМА] ⚠️ {reason}. Программа закроется после завершения текущей операции.\n")
        QTimer.singleShot(5000, lambda: _safe_force_quit(reason))
        return

    QTimer.singleShot(15000, app.quit)  # если окно никто не закроет — выходим сами
    QMessageBox.critical(None, "GSMXAR Tool — доступ отозван",
                         f"{reason[:1].upper()}{reason[1:]}.\nПрограмма будет закрыта.")
    app.quit()


def channel_session():
    """The V3 file service accepts only a current online Guard session."""
    if not _session_token:
        return None
    return (_session_token, get_pc_fingerprint()["hwid"])


def start_background_daemon(token: str = None):
    """Запускает heartbeat для текущей сессии. Без токена (старый вызов) использует сохранённый."""
    global _bg_daemon_instance, _session_token
    if token:
        _session_token = token
    app = QApplication.instance()
    if _bg_daemon_instance is not None or app is None or not _session_token:
        return
    _bg_daemon_instance = HeartbeatDaemon(_session_token, app)


def check_instant_whitelist():
    """Быстрая проверка на старте.
    Возвращает (True, None), если ПК в белом списке на сервере;
    иначе (False, initial_res) — его надо передать в AuthGateDialog, чтобы
    не отправлять в группу вторую карточку."""
    try:
        res = request_launch()
    except GuardError as e:
        return False, {"error": str(e), "network": e.network}
    if res.get("status") == "approved" and res.get("token"):
        start_background_daemon(res["token"])
        return True, None
    return False, res


def qr_pixmap(command):
    qr = segno.make_qr(command, error="m")
    rows = list(qr.matrix_iter(border=4))
    scale = 200 // len(rows)
    dimension = len(rows) * scale
    pixmap = QPixmap(dimension, dimension)
    pixmap.fill(Qt.GlobalColor.white)
    painter = QPainter(pixmap)
    dark = QColor("#081223")
    for y, row in enumerate(rows):
        for x, bit in enumerate(row):
            if bit:
                painter.fillRect(x * scale, y * scale, scale, scale, dark)
    painter.end()
    return pixmap


class AuthGateDialog(QDialog):
    def __init__(self, icon_path=None, initial_res=None, offline=False):
        super().__init__()
        self.setWindowTitle("GSMXAR Tool " + VERSION + "  ·  Вход")
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.WindowCloseButtonHint)
        if icon_path and os.path.exists(icon_path):
            self.setWindowIcon(QIcon(icon_path))
        self.pc_info = get_pc_fingerprint()
        self.req_id = (initial_res or {}).get("req_id")
        self.check_only = not bool(self.req_id)
        self.transport = GuardTransport(self)
        self.poll = QTimer(self)
        self.poll.setSingleShot(True)
        self.poll.timeout.connect(self.send_online)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.challenge = None
        self.offline = False
        self.complete = False
        self.init_ui()
        if offline:
            self.open_offline()
        else:
            self.start_auth()

    def init_ui(self):
        from PyQt6.QtWidgets import QSizePolicy, QWidget, QScrollArea
        from pro_ui import FitLabel, glyph, rule, dark_caption
        from pro3.scene import Scene
        dark_caption(self)
        geometry = self.screen().availableGeometry()
        compact = geometry.height() < 700
        two = geometry.width() >= 855
        self.setFixedWidth(min(934, geometry.width() - 34) if two else min(542, geometry.width() - 24))
        self.base_height = 445 if compact else 476
        self.body = self
        self.viewport = None
        if geometry.height() < 610:
            self.body = QWidget()
            self.body.setObjectName("root")
            self.viewport = QScrollArea()
            self.viewport.setFrameShape(QFrame.Shape.NoFrame)
            self.viewport.setWidgetResizable(True)
            self.viewport.setWidget(self.body)
            frame = QVBoxLayout(self)
            frame.setContentsMargins(0, 0, 0, 0)
            frame.addWidget(self.viewport)
        self.body.setMinimumHeight(self.base_height)
        outer = QHBoxLayout(self.body)
        outer.setContentsMargins(15, 15, 19, 15)
        outer.setSpacing(22)
        self.guard_art = Scene(portrait=True, interactive=False)
        self.guard_art.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.guard_art.setVisible(two)
        art = QVBoxLayout(self.guard_art)
        art.setContentsMargins(22, 23, 22, 22)
        art.setSpacing(5)
        art.addWidget(brand(), 0, Qt.AlignmentFlag.AlignLeft)
        art.addStretch()
        art.addWidget(label("ПОДДЕРЖИВАЕМЫЕ ПЛАТФОРМЫ", "overline"))
        art.addWidget(label("MediaTek   /   UNISOC   /   Fastboot", "note"))
        outer.addWidget(self.guard_art, 9)
        layout = QVBoxLayout()
        layout.setContentsMargins(0, 5 if compact else 10, 4, 5 if compact else 10)
        layout.setSpacing(9 if compact else 14)
        outer.addLayout(layout, 12)
        top = QHBoxLayout()
        top.setSpacing(12)
        if not two:
            top.addWidget(brand())
        else:
            top.addWidget(label("Подтверждение входа", "headline"))
        top.addStretch()
        top.addWidget(glyph("shield", MINT, 18))
        top.addWidget(label("Guard", "strong"))
        layout.addLayout(top)
        segments = QFrame()
        segments.setObjectName("segments")
        tabs = QHBoxLayout(segments)
        tabs.setContentsMargins(4, 4, 4, 4)
        self.online_tab = Button(" Через интернет", "active", symbol="shield")
        self.offline_tab = Button(" Без интернета", "tab", symbol="qr")
        self.online_tab.clicked.connect(self.start_auth)
        self.offline_tab.clicked.connect(self.open_offline)
        for tab in (self.online_tab, self.offline_tab):
            tab.setFixedHeight(36)
            tabs.addWidget(tab, 1)
        layout.addWidget(segments)

        self.online_page = QFrame()
        self.online_page.setObjectName("guardBox")
        panel = QVBoxLayout(self.online_page)
        panel.setContentsMargins(20, 19, 20, 19)
        panel.setSpacing(10)
        pc = QHBoxLayout()
        pc.setSpacing(12)
        pc.addWidget(glyph("pc", "#b0baff", 23, "#2a2b41", 44))
        names = QVBoxLayout()
        names.setSpacing(3)
        pc_name = FitLabel(f"{self.pc_info['pc_name']}  ·  {self.pc_info['username']}", "strong")
        os_name = FitLabel(self.pc_info["os_info"])
        for name in (pc_name, os_name):
            name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            names.addWidget(name)
        pc.addLayout(names, 1)
        panel.addLayout(pc)
        hwid = FitLabel("HWID   " + self.pc_info["hwid"], "mono", middle=True)
        hwid.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        hwid.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        panel.addWidget(hwid)
        panel.addSpacing(5)
        panel.addWidget(rule())
        panel.addSpacing(5)
        self.title = label("", "strong", True)
        panel.addWidget(self.title)
        self.lbl_status = label("", "note", True)
        self.lbl_status.setMinimumHeight(54)
        panel.addWidget(self.lbl_status)
        panel.addStretch(1)
        layout.addWidget(self.online_page, 1)

        self.offline_page = QFrame()
        self.offline_page.setObjectName("guardBox")
        off = QVBoxLayout(self.offline_page)
        off.setContentsMargins(13, 13, 13, 13)
        off.setSpacing(6 if compact else 10)
        row = QHBoxLayout()
        row.setSpacing(13)
        self.qr = label("")
        self.qr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.qr.setFixedSize(200, 200)
        self.qr.setAccessibleName("QR-код команды для Telegram")
        row.addWidget(self.qr)
        steps = QVBoxLayout()
        steps.setSpacing(8)
        self.ref = label("", "strong")
        steps.addWidget(self.ref)
        steps.addWidget(label("1. Сканируйте QR-код телефоном или скопируйте команду.", "muted", True))
        steps.addWidget(label("2. Отправьте её в Telegram в группу «GSMXAR | Заказы».", "muted", True))
        self.copy_btn = Button("Скопировать команду", symbol="copy")
        self.copy_btn.clicked.connect(self.copy_command)
        self.copy_btn.setFixedHeight(34)
        steps.addWidget(self.copy_btn)
        steps.addStretch()
        row.addLayout(steps, 1)
        off.addLayout(row)
        key_row = QHBoxLayout()
        key_row.addWidget(label("3. Введите ключ от бота", "strong"))
        key_row.addStretch()
        self.countdown = label("", "tag")
        key_row.addWidget(self.countdown)
        off.addLayout(key_row)
        self.input_code = QLineEdit()
        self.input_code.setObjectName("code")
        self.input_code.setAccessibleName("Одноразовый ключ")
        self.input_code.setPlaceholderText("XXXX-XXXX-XXXX-XXXX")
        self.input_code.setMaxLength(64)
        self.input_code.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.input_code.returnPressed.connect(self.verify)
        self.input_code.textEdited.connect(self.format_code)
        self.input_code.textChanged.connect(self.code_changed)
        off.addWidget(self.input_code)
        self.feedback = label("", "muted", True)
        self.feedback.setMinimumHeight(19)
        off.addWidget(self.feedback)
        layout.addWidget(self.offline_page, 1)

        bottom = QHBoxLayout()
        self.btn_exit = Button("Отмена")
        self.btn_exit.clicked.connect(self.reject)
        self.btn_retry = Button("Повторить запрос", "primary", symbol="telegram")
        self.btn_retry.clicked.connect(self.request_access)
        self.renew = Button("Новый запрос", symbol="refresh")
        self.renew.clicked.connect(self.new_challenge)
        self.submit = Button("Войти", "primary", symbol="shield")
        self.submit.clicked.connect(self.verify)
        self.submit.setMinimumWidth(114)
        for btn in (self.btn_exit, self.btn_retry, self.renew, self.submit):
            btn.setFixedHeight(38)
            bottom.addWidget(btn)
            if btn is self.btn_exit:
                bottom.addStretch()
        layout.addLayout(bottom)

    def set_mode(self, offline):
        self.offline = offline
        self.poll.stop()
        self.transport.cancel()
        self.online_tab.set_role("tab" if offline else "active")
        self.offline_tab.set_role("active" if offline else "tab")
        self.online_page.setVisible(not offline)
        for widget in (self.offline_page, self.renew, self.submit):
            widget.setVisible(offline)
        self.btn_retry.hide()
        QTimer.singleShot(0, self.fit_screen)

    def fit_screen(self):
        bounds = self.screen().availableGeometry().adjusted(0, 0, 0, -6)
        center = self.frameGeometry().center()
        self.body.layout().activate()
        target = max(self.base_height, self.body.layout().sizeHint().height())
        if self.viewport is not None:
            self.body.setMinimumHeight(target)
            target = min(target, bounds.height() - 46)
            self.viewport.verticalScrollBar().setValue(0)
        self.resize(self.width(), target)
        frame = self.frameGeometry()
        frame.moveCenter(center)
        frame.moveTop(max(bounds.top(), min(frame.top(), bounds.bottom() - frame.height())))
        frame.moveLeft(max(bounds.left(), min(frame.left(), bounds.right() - frame.width())))
        self.move(frame.topLeft())

    def request_access(self):
        self.check_only = False
        self.start_auth()

    def start_auth(self):
        if self.complete or (not self.offline and (self.poll.isActive() or self.transport.active)):
            return
        self.set_mode(False)
        self.timer.stop()
        if self.challenge:
            self.challenge.cancel()
            self.challenge = None
            self.input_code.clear()
            self.qr.clear()
        self.title.setText("Проверяем доступ…")
        self.title.setStyleSheet("color: #70deb8")
        self.lbl_status.setText("Для входа без сети на этом ПК выберите «Без интернета». Понадобится телефон с Telegram.")
        self.poll.start(200)

    def send_online(self):
        if self.offline or self.complete:
            return
        if self.req_id:
            path, data = "status", {"req_id": self.req_id}
        else:
            path, data = "request", dict(self.pc_info)
            if self.check_only:
                data["check_only"] = True
        data["device_key"] = get_device_key()
        self.transport.post("/api/auth/" + path, data, self.receive)

    def receive(self, result):
        if self.offline or self.complete:
            return
        status = result.get("status")
        if not isinstance(status, str):
            status = ""
        token = result.get("token")
        if result.get("network"):
            self.title.setText("Нет связи с Guard")
            self.title.setStyleSheet("color: #ffc27d")
            self.lbl_status.setText("Повторим через 5 секунд. Можно войти без интернета на ПК через Telegram на телефоне.")
            self.poll.start(5000)
            return
        if status == "approved" and isinstance(token, str) and token.strip():
            start_background_daemon(token)
            self.accept()
            return
        if status == "ready" and self.check_only:
            self.title.setText("Нужно разрешение администратора")
            self.title.setStyleSheet("color:#ff945e")
            self.lbl_status.setText("Отправьте запрос в «GSMXAR | Заказы» или выберите «Без интернета» для входа с телефона.")
            self.btn_retry.setText("Отправить запрос")
            self.btn_retry.show()
            self.fit_screen()
            return
        if status == "pending":
            self.req_id = result.get("req_id") or self.req_id
            if isinstance(self.req_id, str) and self.req_id:
                self.title.setText(f"Ждём подтверждения   ·   #{self.req_id[:32]}")
                self.title.setStyleSheet("color: #70deb8")
                self.lbl_status.setText("Запрос передан в «GSMXAR | Заказы». После подтверждения администратором программа откроется автоматически.")
                self.poll.start(2000)
                return
        self.req_id = None
        self.btn_retry.setText("Повторить запрос")
        self.title.setStyleSheet("color: #ffa090")
        self.title.setText({"denied": "Запуск отклонён", "expired": "Запрос истёк"}.get(status, "Ошибка входа"))
        self.lbl_status.setText(str(result.get("error") or "Отправьте новый запрос или обратитесь к администратору.")[:180])
        self.btn_retry.show()
        self.fit_screen()

    def open_offline(self):
        if self.complete or self.offline:
            return
        self.set_mode(True)
        self.new_challenge()

    def new_challenge(self):
        if not self.offline or self.complete:
            return
        if self.challenge:
            self.challenge.cancel()
        self.challenge = Challenge(self.pc_info["hwid"], get_device_key())
        self.ref.setText("Запрос  #" + self.challenge.request.label)
        self.qr.setPixmap(qr_pixmap(self.command()))
        self.copy_btn.setEnabled(True)
        self.copy_btn.setText("Скопировать команду")
        self.input_code.setEnabled(True)
        self.input_code.clear()
        self.input_code.setFocus()
        self.code_changed()
        self.tick()
        self.timer.start(500)

    def command(self):
        return "/offline " + self.challenge.request.blob

    def copy_command(self):
        if self.challenge and self.challenge.remaining:
            QApplication.clipboard().setText(self.command())
            self.copy_btn.setText("Команда скопирована")
            QTimer.singleShot(2000, lambda: self.copy_btn.setText("Скопировать команду"))

    def format_code(self, text):
        cursor = self.input_code.cursorPosition()
        offset = len(normalize_code(text[:cursor]))
        code = normalize_code(text)
        if code.isascii() and code.isalnum() and len(code) <= 16:
            formatted = "-".join(code[i:i + 4] for i in range(0, len(code), 4))
            if text != formatted:
                self.input_code.setText(formatted)
                self.input_code.setCursorPosition(offset + max(0, offset - 1) // 4)

    def code_changed(self):
        code = normalize_code(self.input_code.text())
        valid = all(ch in "0123456789ABCDEFGHJKMNPQRSTVWXYZ" for ch in code)
        self.submit.setEnabled(bool(self.challenge and self.challenge.remaining and valid and len(code) == 16))
        if not valid:
            self.feedback.setStyleSheet("color: #ffc27d")
            self.feedback.setText("Проверьте раскладку и символы ключа. Используйте латиницу и цифры.")
            return
        self.feedback.setStyleSheet("")
        self.feedback.setText("Ключ действует один раз и только для этого запроса." if not code
                              else f"Введено символов  {len(code)} / 16")

    def tick(self):
        if not self.challenge:
            return
        seconds = self.challenge.remaining
        self.countdown.setText(f"Осталось  {seconds // 60:02d}:{seconds % 60:02d}")
        if seconds == 0:
            self.timer.stop()
            self.challenge.cancel()
            self.submit.setEnabled(False)
            self.copy_btn.setEnabled(False)
            self.input_code.setEnabled(False)
            self.qr.clear()
            self.qr.setText("Запрос закрыт")
            self.feedback.setStyleSheet("color: #ffc27d")
            self.feedback.setText("Запрос истёк. Создайте новый." if self.challenge.attempts
                                  else "Попытки закончились. Создайте новый запрос.")

    def verify(self):
        if not self.offline or self.complete or not self.challenge:
            return
        if not self.submit.isEnabled():
            return
        if self.challenge.consume(self.input_code.text()):
            self.accept()
            return
        self.input_code.selectAll()
        self.feedback.setStyleSheet("color: #ffa090")
        self.feedback.setText(f"Ключ не подошёл. Сверьте номер запроса. Осталось попыток: {self.challenge.attempts}.")
        self.tick()

    def done(self, result):
        self.complete = True
        self.timer.stop()
        self.poll.stop()
        self.transport.cancel()
        if self.challenge:
            self.challenge.cancel()
        super().done(result)
