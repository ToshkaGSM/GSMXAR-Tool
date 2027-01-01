"""
auth_guard.py — клиент защиты доступа MTKClient Pro (v2, через сервер).

Что поменялось по сравнению со старой версией:
  * В программе БОЛЬШЕ НЕТ токена Telegram-бота. Бота держит только сервер
    MTK Guard на VPS, программа общается с ним по HTTPS. Раньше каждая копия
    сама опрашивала Telegram (getUpdates), копии воровали друг у друга
    нажатия кнопок и /wl — отсюда «авторизация висит» и «/wl не работает».
  * Белый список хранится на сервере, а не в реестре пользователя, поэтому
    его нельзя «прописать себе» руками.
  * У каждого ПК есть свой секретный ключ устройства (HKCU, генерируется один
    раз). Сервер пускает по белому списку только пару HWID + этот ключ —
    просто переписать чужой HWID не получится.
  * «Закрыть программу» из бота закрывает ИМЕННО тот ПК, и только после
    окончания текущей прошивки (чтобы не убить телефон посреди записи).

Внешний интерфейс прежний: check_instant_whitelist(), AuthGateDialog,
start_background_daemon() — mtk_pro_tool.py менять почти не нужно.
"""

import os
import sys
import json
import socket
import getpass
import secrets
import platform
import urllib.request
import urllib.error

try:
    import winreg
except ImportError:  # не Windows (тест/разработка)
    winreg = None

from PyQt6.QtWidgets import (
    QApplication, QDialog, QVBoxLayout, QHBoxLayout, QLabel, QFrame, QMessageBox
)
from PyQt6.QtCore import Qt, QThread, pyqtSignal, QTimer, QProcess
from PyQt6.QtGui import QIcon

from fastboot_tools import AnimatedPillButton, CyberScannerBar

# ================= КОНФИГУРАЦИЯ GUARD =================
# Адрес сервера MTK Guard. Можно переопределить переменной окружения MTKGUARD_URL
# (удобно для теста: set MTKGUARD_URL=http://127.0.0.1:8710).
GUARD_URL = os.environ.get("MTKGUARD_URL", "https://gsmxar.online/mtkguard").rstrip("/")
APP_VERSION = "v2.0"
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
        "User-Agent": f"MTKClientPro/{APP_VERSION}",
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


class HeartbeatDaemon(QThread):
    """Раз в HEARTBEAT_SEC сообщает серверу «я жив» и узнаёт, не отозван ли доступ.
    Проблемы со связью игнорирует — работа не прерывается из-за плохого интернета."""
    kill_signal = pyqtSignal(str)

    def __init__(self, token: str, parent=None):
        super().__init__(parent)
        self.token = token
        self.hwid = get_pc_fingerprint()["hwid"]
        self._running = True

    def stop(self):
        self._running = False

    def run(self):
        while self._running:
            try:
                res = api_post("/api/heartbeat", {"token": self.token, "hwid": self.hwid}, timeout=10)
                if res.get("action") == "kill":
                    self.kill_signal.emit(res.get("reason") or "доступ отозван администратором")
                    return
            except GuardError:
                pass
            for _ in range(HEARTBEAT_SEC * 10):
                if not self._running:
                    return
                self.msleep(100)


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
    QMessageBox.critical(None, "MTKClient Pro — доступ отозван",
                         f"{reason[:1].upper()}{reason[1:]}.\nПрограмма будет закрыта.")
    app.quit()


def start_background_daemon(token: str = None):
    """Запускает heartbeat для текущей сессии. Без токена (старый вызов) использует сохранённый."""
    global _bg_daemon_instance, _session_token
    if token:
        _session_token = token
    app = QApplication.instance()
    if _bg_daemon_instance is not None or app is None or not _session_token:
        return
    _bg_daemon_instance = HeartbeatDaemon(_session_token, app)
    _bg_daemon_instance.kill_signal.connect(_safe_force_quit)
    _bg_daemon_instance.start()
    app.aboutToQuit.connect(_bg_daemon_instance.stop)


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


# ------------------------------------------------------------------ диалог
class AuthWorkerThread(QThread):
    status_changed = pyqtSignal(str, str)   # pending | approved | denied | expired | error
    approved = pyqtSignal(str)              # токен сессии

    POLL_MS = 2000

    def __init__(self, req_id: str = None):
        super().__init__()
        self.req_id = req_id
        self._running = True

    def stop(self):
        self._running = False

    def _sleep(self, ms: int):
        for _ in range(ms // 100):
            if not self._running:
                return
            self.msleep(100)

    def run(self):
        # 1. Отправляем запрос (если его ещё нет)
        while self._running and not self.req_id:
            try:
                res = request_launch()
            except GuardError as e:
                if e.network:
                    self.status_changed.emit("pending", f"Нет связи с сервером Guard, повтор... ({e})")
                    self._sleep(5000)
                    continue
                self.status_changed.emit("error", f"Сервер отклонил запрос: {e}")
                return
            if res.get("status") == "approved" and res.get("token"):
                self.status_changed.emit("approved", "ПК в белом списке — доступ открыт.")
                self.approved.emit(res["token"])
                return
            self.req_id = res.get("req_id")

        if not self._running:
            return
        self.status_changed.emit(
            "pending", f"Запрос #{self.req_id} отправлен в «GSMXAR | Заказы». Ждём подтверждения...")

        # 2. Ждём решения администратора
        net_fails = 0
        while self._running:
            try:
                res = poll_status(self.req_id)
                net_fails = 0
            except GuardError as e:
                if e.network:
                    net_fails += 1
                    if net_fails == 3:
                        self.status_changed.emit("pending", "Связь с сервером пропала, продолжаю ждать...")
                    self._sleep(self.POLL_MS * 2)
                    continue
                self.status_changed.emit("error", f"Ошибка сервера: {e}")
                return

            st = res.get("status")
            by = res.get("by") or "admin"
            if st == "approved" and res.get("token"):
                self.status_changed.emit("approved", f"Доступ разрешил @{by}!")
                self.approved.emit(res["token"])
                return
            if st == "denied":
                self.status_changed.emit("denied", f"Администратор @{by} отклонил запуск.")
                return
            if st == "expired":
                self.status_changed.emit("expired", "Запрос истёк без ответа. Отправьте его повторно.")
                return
            self._sleep(self.POLL_MS)


class AuthGateDialog(QDialog):
    def __init__(self, icon_path=None, initial_res=None):
        super().__init__()
        self.setWindowTitle("MTKClient Pro — Защита доступа")
        self.setFixedSize(500, 300)
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.WindowCloseButtonHint)
        if icon_path and os.path.exists(icon_path):
            self.setWindowIcon(QIcon(icon_path))

        self.pc_info = get_pc_fingerprint()
        self.worker = None
        self._initial_req = (initial_res or {}).get("req_id")
        self._initial_err = (initial_res or {}).get("error")

        self.init_ui()
        self.start_auth(first=True)

    def init_ui(self):
        self.setStyleSheet("""
            QDialog {
                background-color: #0e1015;
                color: #f1f5f9;
                font-family: 'Segoe UI', sans-serif;
            }
            #infoCard {
                background-color: #131720;
                border: 1px solid #1e2433;
                border-radius: 14px;
            }
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)

        lbl_title = QLabel("🛡️ Контроль доступа MTKClient Pro")
        lbl_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_title.setStyleSheet("font-size: 16px; font-weight: 700; color: #f8fafc;")
        layout.addWidget(lbl_title)

        card = QFrame()
        card.setObjectName("infoCard")
        c_layout = QVBoxLayout(card)
        c_layout.setContentsMargins(14, 12, 14, 12)
        c_layout.setSpacing(5)

        lbl_pc = QLabel(f"💻 Компьютер:  {self.pc_info['pc_name']} ({self.pc_info['username']})")
        lbl_pc.setStyleSheet("color: #cbd5e1; font-size: 12px; font-weight: 600;")
        lbl_os = QLabel(f"🖥 Система:      {self.pc_info['os_info']}")
        lbl_os.setStyleSheet("color: #94a3b8; font-size: 11px;")
        lbl_hwid = QLabel(f"🔑 HWID:          {self.pc_info['hwid']}")
        lbl_hwid.setStyleSheet("color: #38bdf8; font-size: 11px; font-family: 'Consolas'; font-weight: 700;")
        lbl_hwid.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        c_layout.addWidget(lbl_pc)
        c_layout.addWidget(lbl_os)
        c_layout.addWidget(lbl_hwid)
        layout.addWidget(card)

        self.scanner = CyberScannerBar(accent_hex="#3b82f6")
        layout.addWidget(self.scanner)

        self.lbl_status = QLabel("Подключение к серверу Guard...")
        self.lbl_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setStyleSheet("color: #94a3b8; font-size: 12px; font-weight: 600;")
        layout.addWidget(self.lbl_status)

        btn_row = QHBoxLayout()
        self.btn_retry = AnimatedPillButton("🔄 Отправить запрос повторно", role="primary")
        self.btn_retry.setFixedHeight(34)
        self.btn_retry.setVisible(False)
        self.btn_retry.clicked.connect(lambda: self.start_auth(first=False))

        self.btn_exit = AnimatedPillButton("Отмена / Выход", role="secondary")
        self.btn_exit.setFixedHeight(34)
        self.btn_exit.clicked.connect(self.reject)

        btn_row.addWidget(self.btn_retry)
        btn_row.addWidget(self.btn_exit)
        layout.addLayout(btn_row)

    def _stop_worker(self):
        if self.worker and self.worker.isRunning():
            self.worker.stop()
            self.worker.wait(3000)

    def start_auth(self, first=False):
        self.btn_retry.setVisible(False)
        self.scanner.start_scanning("Ожидание подтверждения в Telegram...")
        self.lbl_status.setStyleSheet("color: #38bdf8; font-size: 12px; font-weight: 600;")
        self._stop_worker()

        # при первом показе продолжаем уже отправленный на старте запрос
        req_id = self._initial_req if first else None
        if first and self._initial_err:
            self.lbl_status.setText(f"Сервер Guard недоступен: {self._initial_err}. Пробую снова...")
        else:
            self.lbl_status.setText("Отправка запроса в «GSMXAR | Заказы»...")

        self.worker = AuthWorkerThread(req_id)
        self.worker.status_changed.connect(self.on_status_changed)
        self.worker.approved.connect(self.on_approved)
        self.worker.start()

    def on_approved(self, token: str):
        self.scanner.set_progress(100.0, "Доступ разрешён")
        self.lbl_status.setStyleSheet("color: #34d399; font-size: 12px; font-weight: 700;")
        start_background_daemon(token)
        QTimer.singleShot(400, self.accept)

    def on_status_changed(self, status, message):
        self.lbl_status.setText(message)
        if status == "pending":
            self.scanner.start_scanning("Подтвердите запуск в группе «GSMXAR | Заказы»...")
        elif status in ("denied", "expired"):
            self.scanner.set_idle("В доступе отказано" if status == "denied" else "Запрос истёк")
            self.lbl_status.setStyleSheet("color: #f87171; font-size: 12px; font-weight: 700;")
            self.btn_retry.setVisible(True)
        elif status == "error":
            self.scanner.set_idle("Ошибка сервера")
            self.lbl_status.setStyleSheet("color: #fbbf24; font-size: 12px; font-weight: 600;")
            self.btn_retry.setVisible(True)

    def closeEvent(self, event):
        self._stop_worker()
        super().closeEvent(event)

    def reject(self):
        self._stop_worker()
        super().reject()
