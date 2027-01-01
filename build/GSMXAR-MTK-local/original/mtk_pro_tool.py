import os
import sys
import multiprocessing
from pathlib import Path

multiprocessing.freeze_support()

if __name__ == "__main__" and sys.argv[1:] == ["--verify-installation"]:
    from pro3.validate_install import run
    sys.exit(run())

if __name__ == "__main__" and sys.argv[1:] == ["--pro-stock"]:
    from pro3.stock import run_worker
    sys.exit(run_worker())

if __name__ == "__main__" and sys.argv[1:2] == ["--finish-update"]:
    from pro3.update import finish_update
    sys.exit(finish_update(sys.argv[2:]))

import serial
import serial.tools.list_ports

try:
    import winsound
except ImportError:
    winsound = None

import ctypes
ERROR_ALREADY_EXISTS = 183
if __name__ == "__main__":
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    mutex_handle = kernel32.CreateMutexW(None, False, "MTKClient_Pro_SingleInstance_Mutex_v1")
    if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        sys.exit(0)

import re
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QLineEdit, QFileDialog,
    QGroupBox, QCheckBox, QMessageBox, QSplitter, QStackedWidget,
    QFrame, QScrollArea, QSizePolicy
)
from PyQt6.QtCore import (
    Qt, QProcess, QTimer
)
from PyQt6.QtGui import QIcon, QDesktopServices
from PyQt6.QtCore import QUrl
from pro3 import drivers
from pro_ui import (Button, FitLabel, StatusCard, LogView, VERSION, label, MINT,
                    ACCENT, icon, create_application, setup_theme)

from fastboot_tools import (
    FastbootCenterWidget, CyberScannerBar,
    LogSyntaxHighlighter, NoWheelComboBox, save_log_to_file,
    append_smart_log, usb_driver_hint, usbdk_service_running
)
from spft_tools import SPFTCenterWidget


# ========================================================
# БАЗА ДАННЫХ ПРОЦЕССОРОВ MEDIATEK
# ========================================================
from chipset_db import detect_soc_from_text


def get_resource_dir():
    if getattr(sys, 'frozen', False):
        return getattr(sys, '_MEIPASS', os.path.dirname(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def get_app_dir():
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


RES_DIR = get_resource_dir()
APP_DIR = get_app_dir()


def locate_resource(filename):
    p1 = os.path.join(RES_DIR, filename)
    if os.path.exists(p1):
        return p1
    p2 = os.path.join(APP_DIR, filename)
    if os.path.exists(p2):
        return p2
    return p1


ICON_FILE = locate_resource("GSMXARTool.ico")
REQ_FILE = os.path.join(RES_DIR, "requirements-pro.txt")

CORE_FILES = [
    os.path.join("mtkclient", "Loader", "MTK_DA_V5.bin"),
    os.path.join("mtkclient", "Loader", "MTK_DA_V6.bin"),
    os.path.join("mtkclient", "Windows", "libusb-1.0.dll"),
    os.path.join("pro3", "catalog.json")
]

DEFAULT_PARTITIONS = [
    "boot", "boot_a", "boot_b", "init_boot", "init_boot_a", "init_boot_b",
    "recovery", "super", "userdata", "vbmeta", "vbmeta_a", "vbmeta_b",
    "vbmeta_system", "vbmeta_vendor", "vendor_boot", "vendor_boot_a", "vendor_boot_b",
    "dtbo", "dtbo_a", "dtbo_b", "persist", "md1img", "nvram", "nvdata", "misc", "para"
]

NV_CRITICAL_PARTITIONS = {
    "nvram", "nvdata", "nvcfg", "proinfo", "protect1", "protect2", "protect_f", "protect_s", "sec1"
}

SYSTEM_PYTHON_PACKAGES = {"setuptools", "pip", "wheel", "distutils"}


def play_success_tone():
    if winsound:
        try:
            winsound.MessageBeep(winsound.MB_ICONASTERISK)
        except Exception:
            pass


def setup_windows_app_id():
    try:
        myappid = 'GSMXAR.Tool.Desktop.1'
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(myappid)
    except Exception:
        pass


def strip_ansi_codes(text):
    return re.sub(r'\x1b\[[0-9;]*[a-zA-Z]', '', text)


class MTKToolWindow(QMainWindow):
    def __init__(self, offline=False):
        super().__init__()
        self.offline = offline
        self.setWindowTitle("GSMXAR Tool " + VERSION)
        self.setMinimumSize(740, 410)
        screen = QApplication.primaryScreen().availableGeometry()
        self.resize(min(1360, screen.width() - 24), min(840, screen.height() - 52))
        self.move(screen.center() - self.rect().center())

        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))

        self.process = QProcess(self)
        self.process.readyReadStandardOutput.connect(self.handle_stdout)
        self.process.readyReadStandardError.connect(self.handle_stderr)
        self.process.finished.connect(self.process_finished)
        self.process.errorOccurred.connect(self.driver_error)
        from pro3.device_ui import Controller
        self.service = Controller(self, APP_DIR)

        self.queue = []
        self.current_queue_type = None
        self.current_backup_dir = None
        self.current_active_part = ""
        self.stdout_buffer = ""
        self.discovered_partitions = list(DEFAULT_PARTITIONS)
        self.custom_dump_path = ""

        self.status_flags = {
            "core": False,
            "python": False,
            "usbdk": False,
            "libusb": False
        }

        self.init_ui()
        from pro_ui import dark_caption
        dark_caption(self)
        self.run_full_diagnostics()

        self.port_timer = QTimer(self)
        self.port_timer.setInterval(800)
        self.port_timer.timeout.connect(self.poll_com_ports)
        self.port_timer.start()
        self.poll_com_ports()

    def devices_busy(self):
        return bool(getattr(self,"device_dialog", None) is not None or
                    self.home.scanning or self.analyzer.busy or self.adb_page.busy or self.settings_page.busy or
                    self.service.busy or self.spft_page.busy or self.sprd_page.busy or self.queue or self.fb_page.busy or
                    self.fb_page.fb_queue or
                    any(p.state() != QProcess.ProcessState.NotRunning for p in (self.process, self.fb_page.process)))

    def sync_lock(self, *_):
        locked = self.devices_busy() or self.updating
        for i, tab in enumerate(self.tabs):
            tab.setEnabled(not locked or i == self.stacked_widget.currentIndex())
        self.shell.search.setEnabled(not locked)
        self.shell.help_button.setEnabled(not locked)
        version_job = getattr(self, "version_task", None)
        self.shell.rail.update_button.setEnabled(not locked and not (version_job and version_job.running))
        self.stacked_widget.setEnabled(not self.updating)

    def closeEvent(self, event):
        if self.devices_busy() or self.updating:
            event.ignore()
            QMessageBox.information(self, "Идёт операция",
                                    "Дождитесь окончания операции перед закрытием программы.")
            return
        self.closing = True
        self.port_timer.stop()
        self.fb_page.cancel_probe()
        for task in (self.port_check, self.spft_page.catalog_task, getattr(self, "version_task", None)):
            if task is not None and task.running:
                task.cancel()
        super().closeEvent(event)

    def init_ui(self):
        from pro3.shell import Shell
        from pro3.sprd_ui import SPRDCenterWidget
        from auth_guard import channel_session

        self.session = None if self.offline else channel_session()
        self.port_check = None
        self.ports = []
        self.updating = self.closing = False
        from pro3.records import Journal
        from pro3.home import Home
        from pro3.adb_ui import AdbPage
        from pro3.analyzer import Analyzer
        from pro3.workspace import History, Settings
        self.journal = Journal(self)
        self.shell = Shell(self)
        # A scaled Windows desktop can have fewer than 600 logical pixels.
        # Keep every control reachable, including the bottom confirmation bar.
        self.shell.setMinimumSize(980, 600)
        viewport = QScrollArea()
        viewport.setFrameShape(QFrame.Shape.NoFrame)
        viewport.setWidgetResizable(True)
        viewport.setWidget(self.shell)
        self.setCentralWidget(viewport)
        self.mtk_page = QWidget()
        self.setup_mtk_page(self.mtk_page)
        self.fb_page = FastbootCenterWidget()
        self.fb_page.txt_log.art.caption = "FB"
        self.spft_page = SPFTCenterWidget(session=self.session)
        self.spft_page.driverRequested.connect(self.open_brom)
        self.spft_page.catalogChanged.connect(self.mtk_agents.sync)
        self.mtk_agents.sync()
        self.sprd_page = SPRDCenterWidget()
        self.home = Home(self)
        self.adb_page = AdbPage(self)
        self.fb_page.adbRequested.connect(lambda text: self.open_adb(1, text))
        self.fb_page.bootRequested.connect(self.open_bootloader)
        self.analyzer = Analyzer(self)
        self.history_page = History(self)
        self.settings_page = Settings(self)
        for page in (self.mtk_page, self.fb_page, self.spft_page, self.sprd_page, self.home,
                     self.adb_page, self.analyzer, self.history_page, self.settings_page):
            self.stacked_widget.addWidget(page)
            if hasattr(page, "busyChanged"):
                page.busyChanged.connect(self.sync_lock)
        self.switch_mode(4)
        for process in (self.process, self.fb_page.process):
            process.stateChanged.connect(self.sync_lock)
            process.finished.connect(lambda *_: QTimer.singleShot(0, self.sync_lock))
        if self.session and getattr(sys, "frozen", False):
            QTimer.singleShot(1900, lambda: self.check_updates(auto=True))

    def check_updates(self, checked=False, auto=False):
        if self.closing or self.devices_busy() or self.updating:
            return
        from pro3.ota import check_updates
        check_updates(self, auto)

    def available(self):
        return not (self.closing or self.updating or self.devices_busy())

    def show_device_dialog(self, dialog):
        self.fb_page.cancel_probe()
        self.device_dialog = dialog
        self.sync_lock()

        def closed(*_):
            self.device_dialog = None
            self.sync_lock()
            dialog.deleteLater()

        dialog.finished.connect(closed)
        dialog.open()

    def open_bootloader(self, mode="info"):
        if not self.available():
            return
        from pro3.bootloader_ui import BootloaderDialog
        dialog = BootloaderDialog(self, mode)
        self.show_device_dialog(dialog)
        dialog.finished.connect(lambda *_: self.fb_page.show_snapshot(dialog.snapshot))
        dialog.scan()

    def open_brom(self):
        if self.available():
            from pro3.brom_ui import DriverDialog
            self.show_device_dialog(DriverDialog(self))

    def open_agents(self):
        if not self.available():
            return
        if self.stacked_widget.currentIndex() == 2:
            target = self.spft_page.agent
        else:
            self.switch_mode(0)
            if self.combo_op.currentData() in ("unlock", "lock", "info"):
                self.combo_op.setCurrentIndex(0)
            target = self.mtk_agents.agent
            self.left_scroll.ensureWidgetVisible(target, 8, 24)
        target.setFocus()
        QTimer.singleShot(0, target.showPopup)

    def open_file(self, *_):
        from pro3.inspect_file import FORMATS
        if not self.available():
            return
        if self.stacked_widget.currentIndex() == 5 and self.adb_page.tools.currentWidget() is self.adb_page.recovery:
            self.adb_page.recovery.pick()
            return
        path, _ = QFileDialog.getOpenFileName(self, "Открыть файл прошивки", "", FORMATS)
        if path:
            self.dispatch_file(path)

    def can_drop(self, event):
        urls = event.mimeData().urls()
        return self.available() and len(urls) == 1 and urls[0].isLocalFile()

    def dispatch_file(self, path, index=None):
        """Route local selections to a preview. This entry point never starts a write."""
        from pro3.inspect_file import destination, local_path
        from pro3.panels import notice
        if not self.available():
            return
        try:
            path = local_path(path)
        except (OSError, ValueError) as exc:
            if [str(path), index] in self.journal.files:
                self.journal.forget(path, index)
            notice(self, "Не удалось открыть файл", str(exc))
            return
        index = destination(path) if index is None else index
        if index == 5 and path.suffix.casefold() == ".zip":
            self.open_adb(3)
            self.adb_page.recovery.add_files((path,))
            return
        if index not in (1, 2, 3, 6):
            return
        if index == 1 and destination(path) != 1:
            index = 6
        self.switch_mode(index)
        if self.stacked_widget.currentIndex() != index:
            return
        if index == 3:
            self.sprd_page.open_package(str(path))
        elif index == 2:
            self.spft_page.load_scatter_file(str(path))
        elif index == 1:
            self.fb_page.edit_mi_bat.setText(str(path))
            self.journal.recent(path, 1)
        else:
            self.analyzer.open(path)

    def open_adb(self, tool=0, prefill=None):
        if self.available():
            self.switch_mode(5)
            self.adb_page.open_tool(tool, prefill)

    def search_devices(self, *_):
        if self.available() and self.stacked_widget.currentIndex() == 5:
            self.adb_page.discover()
        elif self.available():
            self.switch_mode(4)
            self.home.scan()

    def serial_devices(self):
        found = []
        for port in self.ports:
            if (getattr(port, "vid", None) == 0x0E8D or
                    "VID:PID=0E8D:" in (getattr(port, "hwid", "") or "").upper()):
                family = {3: "BROM", 0x2000: "Preloader", 0x2001: "DA VCOM"}.get(getattr(port, "pid", None))
                if family:
                    found.append((0, "MediaTek  /  " + family, f"{port.device}   ·   Обнаружен порт MediaTek. "
                                  "Для прошивки по Scatter откройте SP Flash Tool."))
        for port, _, _ in self.sprd_page.ports:
            found.append((3, "UNISOC  /  " + port, "Найден порт загрузки. Откройте SPRD Flasher и выберите пакет PAC."))
        return found

    def poll_com_ports(self):
        from pro3.work import Task
        if self.closing or (self.port_check and self.port_check.running):
            return
        self.port_check = Task(self, lambda _: list(serial.tools.list_ports.comports()), self._ports_ready,
                               lambda _: self._ports_ready([]))

    def _ports_ready(self, ports):
        if self.closing:
            return
        self.ports = ports
        self.sprd_page.set_ports(ports)
        self._port_status()

    def _port_status(self):
        which = self.stacked_widget.currentIndex()
        connected = False
        serials = self.serial_devices()
        self.home.report(serials)
        if which in (4, 5, 6, 7, 8):
            connected = bool(serials)
            if self.home.scanning:
                status = "Поиск устройств…"
            elif which == 5:
                status = "ADB   ·   " + (self.adb_page.current().status if self.adb_page.current() else "Ожидание")
                connected = bool(self.adb_page.current() and self.adb_page.current().state in ("device", "recovery", "sideload"))
            elif serials:
                status = f"Портов USB   ·   {len(serials)}"
            elif self.home.discovered:
                status = f"Найдено   ·   {len(self.home.discovered)}"
                connected = True
            else:
                status = "USB   ·   Ожидание"
        elif which == 3:
            ports = self.sprd_page.ports
            connected = bool(ports)
            status = ("UNISOC  ·  " + (ports[0][0] if len(ports)==1 else str(len(ports)) + " USB")
                      if connected else "UNISOC не подключён")
        elif which == 1 or (which == 0 and self.combo_op.currentData() in ("unlock", "lock", "info")):
            serial_id = self.fb_page.current_serial
            connected = bool(serial_id)
            status = "Fastboot  ·  " + str(serial_id)[:20] if connected else "Fastboot не подключён"
        else:
            p = next((p for p in self.ports if getattr(p, "vid", None)==0x0E8D or
                      "VID:PID=0E8D:" in (getattr(p, "hwid", "") or "").upper()), None)
            connected = bool(p)
            if p:
                family = {3:"BROM", 0x2000:"Preloader", 0x2001:"DA VCOM"}.get(p.pid, "MTK")
                status = f"{family}   ·   {p.device}"
            else:
                status = "MTK не подключён"
        if not connected and self.devices_busy():
            status = "Операция в процессе"
        if self.lbl_port_text.text() != status:
            self.lbl_port_dot.setStyleSheet("color:#62dcb0" if connected else "color:#90949e")
            self.lbl_port_text.setText(status)
            self.lbl_port_text.setStyleSheet("color:#62dcb0" if connected else "color:#bec2cb")
            self.port_badge.setToolTip("Порты COM обновляются автоматически. Для поиска ADB и Fastboot нажмите Ctrl+R.")

    def switch_mode(self, index):
        if (self.stacked_widget.currentIndex() == index or not self.available()
                or not 0 <= index < len(self.tabs)):
            return
        if index != 1:
            self.fb_page.cancel_probe()
        self.stacked_widget.setCurrentIndex(index)
        self.shell.switch(index)
        self._port_status()
        if index == 1:
            self.fb_page.check_device(manual=False)
        elif index in (0, 2) and self.session and not self.spft_page.catalog_checked:
            self.spft_page.fetch_profiles(auto=True)

    def setup_mtk_page(self, parent_widget):
        main_layout = QVBoxLayout(parent_widget)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(10)

        self.dashboard_box = QWidget()
        dash_layout = QVBoxLayout(self.dashboard_box)
        dash_layout.setContentsMargins(0, 0, 0, 0)
        dash_layout.setSpacing(10)
        cards_row = QHBoxLayout()
        cards_row.setSpacing(10)

        self.card_core = StatusCard("Файлы ядра", "mtkclient и модули")
        self.card_python = StatusCard("Модули Python", "Криптография и шины")
        self.card_usbdk = StatusCard("Драйвер UsbDk", "Шина BROM")
        self.card_libusb = StatusCard("Библиотека USB", "libusb 1.0")

        cards_row.addWidget(self.card_core)
        cards_row.addWidget(self.card_python)
        cards_row.addWidget(self.card_usbdk)
        cards_row.addWidget(self.card_libusb)
        dash_layout.addLayout(cards_row)

        self.driver_actions = QWidget()
        actions_bar = QHBoxLayout(self.driver_actions)
        actions_bar.setContentsMargins(0, 0, 0, 0)
        actions_bar.setSpacing(8)

        self.btn_install_all = Button("Установить всё", role="primary")
        self.btn_install_all.setFixedSize(175, 32)
        self.btn_install_all.clicked.connect(self.start_install_queue)
        actions_bar.addWidget(self.btn_install_all)

        self.btn_install_deps = Button("Модули Python", role="secondary")
        self.btn_install_deps.setFixedHeight(32)
        self.btn_install_deps.clicked.connect(self.install_python_dependencies)
        actions_bar.addWidget(self.btn_install_deps)

        self.btn_install_usbdk = Button("UsbDk", role="secondary")
        self.btn_install_usbdk.setFixedSize(85, 32)
        self.btn_install_usbdk.clicked.connect(self.install_usbdk)
        actions_bar.addWidget(self.btn_install_usbdk)

        self.btn_install_libusb = Button("Фильтр LibUSB", role="secondary")
        self.btn_install_libusb.setFixedSize(132, 32)
        self.btn_install_libusb.setToolTip("Дополнительный драйвер для совместимости. Не требуется при работающем UsbDk.")
        self.btn_install_libusb.clicked.connect(self.install_libusb)
        actions_bar.addWidget(self.btn_install_libusb)

        actions_bar.addStretch()

        self.btn_recheck = Button("Проверить", symbol="refresh")
        self.btn_recheck.setFixedSize(140, 32)
        self.btn_recheck.clicked.connect(self.run_full_diagnostics)
        actions_bar.addWidget(self.btn_recheck)

        self.btn_uninstall_all = Button("Приложения", role="secondary")
        self.btn_uninstall_all.setToolTip("Открыть управление установленными программами Windows")
        self.btn_uninstall_all.setFixedSize(140, 32)
        self.btn_uninstall_all.clicked.connect(self.start_uninstall_queue)
        actions_bar.addWidget(self.btn_uninstall_all)

        dash_layout.addWidget(self.driver_actions)
        self.driver_actions.hide()
        main_layout.addWidget(self.dashboard_box)
        toolbar = QHBoxLayout()
        toolbar.addWidget(label("Операции с устройством", "section"))
        toolbar.addStretch()
        self.readiness = label("")
        toolbar.addWidget(self.readiness)
        self.btn_brom = Button(" Драйвер BROM", symbol="usb")
        self.btn_brom.setToolTip("Установить MediaTek USB Port для BROM, PreLoader и DA VCOM")
        self.btn_brom.clicked.connect(self.open_brom)
        toolbar.addWidget(self.btn_brom)
        self.drivers = Button(" Драйверы и модули", symbol="settings")
        self.drivers.setCheckable(True)
        self.drivers.toggled.connect(self.driver_actions.setVisible)
        self.drivers.toggled.connect(lambda show: self.drivers.set_role("active" if show else "secondary"))
        toolbar.addWidget(self.drivers)
        main_layout.addLayout(toolbar)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        left_panel = QWidget()
        pane = QVBoxLayout(left_panel)
        pane.setContentsMargins(0, 0, 8, 0)
        pane.setSpacing(10)
        self.left_scroll = QScrollArea()
        self.left_scroll.setWidgetResizable(True)
        self.left_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.left_scroll.setObjectName("cleanScroll")
        self.left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        self.left_content = QWidget()
        left_layout = QVBoxLayout(self.left_content)
        left_layout.setContentsMargins(0, 0, 2, 0)
        left_layout.setSpacing(10)

        # 1. КОНСТРУКТОР MTK
        self.op_box = QGroupBox("Операция")
        op_layout = QVBoxLayout(self.op_box)
        op_layout.setSpacing(8)

        op_row = QHBoxLayout()
        self.combo_op = NoWheelComboBox()
        for title, symbol, tint in (
                ("Прочитать таблицу разделов GPT", "grid", MINT),
                ("Сохранить разделы", "save", "#8fb9ff"),
                ("Записать образ", "restore", ACCENT),
                ("Очистить разделы данных", "trash", "#ff8e86"),
                ("Сохранить полный дамп", "drive", "#afa1ff"),
                ("Перезагрузить устройство", "refresh", "#c5c7d0")):
            self.combo_op.addItem(icon(symbol, tint), " " + title)
        for title, symbol, mode in (("Разблокировка загрузчика", "unlock", "unlock"),
                                    ("Блокировка загрузчика", "lock", "lock"),
                                    ("Состояние загрузчика и слоты", "shield", "info")):
            self.combo_op.addItem(icon(symbol, "#82b6ff" if mode == "info" else "#ffb376"), " " + title, mode)
        self.combo_op.setMaxVisibleItems(12)
        self.combo_op.setFixedHeight(39)
        self.combo_op.currentIndexChanged.connect(self.on_operation_changed)
        op_row.addWidget(self.combo_op, stretch=1)
        op_layout.addLayout(op_row)
        self.operation_hint = label("", "muted", True)
        op_layout.addWidget(self.operation_hint)

        self.part_row_widget = QWidget()
        self.part_row = QHBoxLayout(self.part_row_widget)
        self.part_row.setContentsMargins(0, 0, 0, 0)
        self.lbl_part = QLabel("Раздел:")
        self.combo_part = NoWheelComboBox()
        self.combo_part.setEditable(True)
        self.combo_part.addItems(self.discovered_partitions)
        self.combo_part.currentTextChanged.connect(self.on_partition_changed)
        self.part_row.addWidget(self.lbl_part)
        self.part_row.addWidget(self.combo_part, stretch=1)

        # Переключатель слота A/B (как в Fastboot). В mtkclient нет флага --slot:
        # слот = суффикс к имени раздела (boot -> boot_b). "авто" — как введено.
        self.part_row.addWidget(QLabel("Слот:"))
        self.combo_mtk_slot = NoWheelComboBox()
        self.combo_mtk_slot.addItems(["авто", "a", "b"])
        self.combo_mtk_slot.setFixedWidth(78)
        self.combo_mtk_slot.setToolTip(
            "Слот для раздела на A/B-устройстве.\n"
            "a/b — к имени добавится _a/_b (boot -> boot_b). «авто» — без изменений."
        )
        self.combo_mtk_slot.currentIndexChanged.connect(self.on_partition_changed)
        self.part_row.addWidget(self.combo_mtk_slot)
        op_layout.addWidget(self.part_row_widget)

        self.chain_box_widget = QWidget()
        chain_box_layout = QVBoxLayout(self.chain_box_widget)
        chain_box_layout.setContentsMargins(0, 2, 0, 2)
        chain_box_layout.setSpacing(6)

        chain_head_row = QHBoxLayout()
        self.chk_chain = QCheckBox("Цепочка разделов (мульти-дамп)")
        self.chk_chain.setStyleSheet("font-weight: 700; color: #ff8a55;")
        self.chk_chain.toggled.connect(self.toggle_chain_mode)
        chain_head_row.addWidget(self.chk_chain)
        chain_head_row.addStretch()
        chain_box_layout.addLayout(chain_head_row)

        self.chain_selectors_widget = QWidget()
        chain_selectors_layout = QHBoxLayout(self.chain_selectors_widget)
        chain_selectors_layout.setContentsMargins(0, 0, 0, 0)
        chain_selectors_layout.setSpacing(6)

        self.combo_chain_1 = NoWheelComboBox()
        self.combo_chain_1.setEditable(True)
        self.combo_chain_1.addItems(self.discovered_partitions)
        self.combo_chain_1.currentTextChanged.connect(self.update_command_preview)

        self.combo_chain_2 = NoWheelComboBox()
        self.combo_chain_2.setEditable(True)
        self.combo_chain_2.addItems(["(пусто)"] + self.discovered_partitions)
        self.combo_chain_2.currentTextChanged.connect(self.update_command_preview)

        self.combo_chain_3 = NoWheelComboBox()
        self.combo_chain_3.setEditable(True)
        self.combo_chain_3.addItems(["(пусто)"] + self.discovered_partitions)
        self.combo_chain_3.currentTextChanged.connect(self.update_command_preview)

        chain_selectors_layout.addWidget(QLabel("1:"))
        chain_selectors_layout.addWidget(self.combo_chain_1, stretch=1)
        chain_selectors_layout.addWidget(QLabel("2:"))
        chain_selectors_layout.addWidget(self.combo_chain_2, stretch=1)
        chain_selectors_layout.addWidget(QLabel("3:"))
        chain_selectors_layout.addWidget(self.combo_chain_3, stretch=1)

        chain_box_layout.addWidget(self.chain_selectors_widget)
        op_layout.addWidget(self.chain_box_widget)

        self.dump_dest_widget = QWidget()
        dump_dest_layout = QHBoxLayout(self.dump_dest_widget)
        dump_dest_layout.setContentsMargins(0, 0, 0, 0)
        self.lbl_dump_dest = FitLabel("Сохранение: Текущая папка (boot.bin)", middle=True)
        self.lbl_dump_dest.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.btn_change_dump_loc = Button("Папка...", role="secondary")
        self.btn_change_dump_loc.setFixedSize(85, 28)
        self.btn_change_dump_loc.clicked.connect(self.prompt_dump_destination_dialog)
        dump_dest_layout.addWidget(self.lbl_dump_dest, stretch=1)
        dump_dest_layout.addWidget(self.btn_change_dump_loc)
        op_layout.addWidget(self.dump_dest_widget)

        self.file_row_widget = QWidget()
        self.file_row = QHBoxLayout(self.file_row_widget)
        self.file_row.setContentsMargins(0, 0, 0, 0)
        self.lbl_file = QLabel("Образ:")
        self.edit_file = QLineEdit()
        self.edit_file.setPlaceholderText("Файл для прошивки (.img / .bin)")
        self.edit_file.textChanged.connect(self.update_command_preview)
        self.btn_browse_file = Button("Обзор...", role="secondary")
        self.btn_browse_file.setFixedSize(85, 30)
        self.btn_browse_file.clicked.connect(self.browse_payload_file)
        self.file_row.addWidget(self.lbl_file)
        self.file_row.addWidget(self.edit_file, stretch=1)
        self.file_row.addWidget(self.btn_browse_file)
        self.inspect_payload = Button("", symbol="inspect")
        self.inspect_payload.setFixedSize(34, 31)
        self.inspect_payload.setToolTip("Проверить образ в анализаторе")
        self.inspect_payload.setAccessibleName("Анализ образа")
        self.inspect_payload.setEnabled(False)
        self.edit_file.textChanged.connect(lambda text: self.inspect_payload.setEnabled(bool(text.strip())))
        self.inspect_payload.clicked.connect(lambda: self.dispatch_file(self.edit_file.text().strip(), 6))
        self.file_row.addWidget(self.inspect_payload)
        op_layout.addWidget(self.file_row_widget)

        left_layout.addWidget(self.op_box)

        # 2. ПАНЕЛЬ NV GUARD
        self.nv_box = nv_box = QGroupBox("Калибровки устройства")
        nv_layout = QVBoxLayout(nv_box)
        nv_bar = QHBoxLayout()
        nv_bar.setSpacing(8)

        self.btn_nv_backup = Button("Сохранить NV", symbol="save")
        self.btn_nv_backup.setFixedHeight(36)
        self.btn_nv_backup.clicked.connect(self.start_nv_backup_routine)

        self.btn_nv_restore = Button("Восстановить NV", symbol="restore")
        self.btn_nv_restore.setFixedHeight(36)
        self.btn_nv_restore.clicked.connect(self.start_nv_restore_routine)

        nv_bar.addWidget(self.btn_nv_backup, stretch=1)
        nv_bar.addWidget(self.btn_nv_restore, stretch=1)
        nv_layout.addLayout(nv_bar)
        nv_layout.addWidget(label("Сохраните NV перед прошивкой. Для восстановления нужна копия с того же устройства.", "muted", True))

        # 3. АППАРАТНЫЕ ОВЕРРАЙДЫ + HIGH-SPEED + АВТОРЕБУТ
        self.flags_box = QGroupBox("Загрузчики и журнал")
        flags_layout = QVBoxLayout(self.flags_box)
        flags_layout.setSpacing(6)

        from pro3.preloader_ui import PreloaderPicker
        preloader_row = QHBoxLayout()
        self.chk_preloader = QCheckBox("Preloader")
        self.chk_preloader.toggled.connect(self.toggle_preloader)
        self.chk_preloader.clicked.connect(self.open_preloader_picker)
        self.edit_preloader = QLineEdit()
        self.edit_preloader.setPlaceholderText("Каталог DRAM или свой файл")
        self.edit_preloader.setEnabled(False)
        self.preloader_picker = PreloaderPicker(self.flags_box)
        self.preloader_picker.manualRequested.connect(self.browse_preloader)
        self.preloader_picker.changed.connect(self.preloader_changed)
        self.preloader_picker.hide()
        self.edit_preloader.textChanged.connect(self.manual_preloader)
        self.btn_browse_preloader = Button(" Файл…", role="secondary", symbol="open")
        self.btn_browse_preloader.setFixedSize(95, 32)
        self.btn_browse_preloader.setToolTip("Выбрать штатный preloader.bin или .img на компьютере")
        self.btn_browse_preloader.setEnabled(False)
        self.btn_browse_preloader.clicked.connect(self.browse_preloader)
        preloader_row.addWidget(self.chk_preloader)
        preloader_row.addWidget(self.edit_preloader, stretch=1)
        preloader_row.addWidget(self.preloader_picker, stretch=1)
        preloader_row.addWidget(self.btn_browse_preloader)
        flags_layout.addLayout(preloader_row)

        from pro3.agent_ui import ServiceAgents
        self.mtk_agents = ServiceAgents(self)
        self.mtk_agents.changed.connect(self.update_command_preview)
        flags_layout.insertWidget(0, self.mtk_agents)

        extra_row = QHBoxLayout()
        # ВНИМАНИЕ: в mtkclient 2.1.4 нет флага --force, а debug называется
        # --debugmode. Старые --force/--debug ломали запуск (argparse error).
        self.chk_debug = QCheckBox("Подробный журнал")
        self.chk_debug.toggled.connect(self.update_command_preview)

        extra_row.addWidget(self.chk_debug)
        extra_row.addStretch()
        flags_layout.addLayout(extra_row)
        self.preloader_note = FitLabel("Профиль DRAM только для инициализации памяти.", "muted")
        self.preloader_note.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        flags_layout.addWidget(self.preloader_note)
        left_layout.addWidget(self.flags_box)
        left_layout.addWidget(nv_box)
        self.boot_box = QGroupBox("Подключение по Fastboot")
        boot_lay = QVBoxLayout(self.boot_box)
        boot_lay.setSpacing(9)
        boot_lay.addWidget(label("Используйте режим Bootloader. Параметры DA, Preloader и драйвер BROM здесь не нужны.",
                                 "note", True))
        self.boot_adb = Button(" Подготовить переход из ADB", symbol="android")
        self.boot_adb.clicked.connect(lambda: self.open_adb(1, "reboot bootloader"))
        boot_lay.addWidget(self.boot_adb)
        boot_lay.addWidget(label("Команда появится в ADB. Для перезагрузки потребуется ваше подтверждение.",
                                 "muted", True))
        left_layout.addWidget(self.boot_box)

        # 4. ИТОГОВАЯ КОМАНДА
        self.preview_box = QGroupBox("План операции")
        preview_layout = QVBoxLayout(self.preview_box)
        self.edit_preview = QLineEdit()
        self.edit_preview.setObjectName("command")
        self.edit_preview.setReadOnly(True)
        preview_layout.addWidget(self.edit_preview)
        left_layout.addWidget(self.preview_box)

        # 5. КНОПКИ СТАРТ / ОСТАНОВИТЬ
        action_row = QHBoxLayout()
        self.btn_run = Button("Запустить", role="locked", symbol="play")
        self.btn_run.setToolTip("Выполнить операцию из плана")
        self.btn_run.setFixedHeight(44)
        self.btn_run.setEnabled(False)
        self.btn_run.clicked.connect(self.execute_command)

        self.btn_stop = Button("Остановить", symbol="stop")
        self.btn_stop.setFixedHeight(44)
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self.stop_process)

        action_row.addWidget(self.btn_run, stretch=2)
        action_row.addWidget(self.btn_stop, stretch=1)
        left_layout.addStretch()
        self.left_scroll.setWidget(self.left_content)
        pane.addWidget(self.left_scroll, 1)
        pane.addLayout(action_row)

        # ПРАВАЯ ПАНЕЛЬ: ТЕРМИНАЛ MTK + ДЕТЕКТОР SOC + ЛАЗЕРНЫЙ СКАНЕР
        self.mtk_log_panel = right_panel = QFrame()
        right_panel.setObjectName("panel")
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(12, 11, 12, 12)
        right_layout.setSpacing(6)

        log_top_row = QHBoxLayout()
        lbl_console = label("Журнал MTK", "strong")

        self.btn_save_log = Button("", symbol="save")
        self.btn_save_log.setToolTip("Сохранить журнал")
        self.btn_save_log.setAccessibleName("Сохранить журнал")
        self.btn_save_log.setFixedSize(33, 32)
        self.btn_save_log.clicked.connect(lambda: save_log_to_file(self, self.txt_log.toPlainText(), "mtk_log"))

        self.btn_clear_log = Button("", symbol="trash")
        self.btn_clear_log.setToolTip("Очистить журнал")
        self.btn_clear_log.setAccessibleName("Очистить журнал")
        self.btn_clear_log.setFixedSize(33, 32)
        self.btn_clear_log.clicked.connect(self.clear_log_and_soc)

        log_top_row.addWidget(lbl_console)
        log_top_row.addStretch()
        log_top_row.addWidget(self.btn_save_log)
        log_top_row.addWidget(self.btn_clear_log)
        right_layout.addLayout(log_top_row)
        self.txt_log = LogView("Выберите операцию и нажмите кнопку запуска. Затем подключите выключенный телефон по USB.")
        self.txt_log.find_panel(log_top_row, right_layout)

        self.soc_bar = QFrame()
        self.soc_bar.setObjectName("socBar")
        soc_layout = QHBoxLayout(self.soc_bar)
        soc_layout.setContentsMargins(10, 5, 10, 5)
        self.lbl_soc_dot = label("●")
        self.lbl_soc_dot.setStyleSheet("color: #ff8a55;")
        self.lbl_soc_title = label("Чипсет")
        self.lbl_soc_val = FitLabel("Ожидание подключения", middle=True)
        self.lbl_soc_val.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.lbl_soc_val.setStyleSheet("color: #ff8a55; font-weight: 700;")
        soc_layout.addWidget(self.lbl_soc_dot)
        soc_layout.addWidget(self.lbl_soc_title)
        soc_layout.addWidget(self.lbl_soc_val, 1)
        right_layout.addWidget(self.soc_bar)

        self.scanner_bar = CyberScannerBar(accent_hex=ACCENT)
        right_layout.addWidget(self.scanner_bar)

        self.highlighter = LogSyntaxHighlighter(self.txt_log.document(), accent_hex=MINT)
        right_layout.addWidget(self.txt_log)

        splitter.addWidget(left_panel)
        self.mtk_right = QStackedWidget()
        self.mtk_right.addWidget(right_panel)
        from pro_ui import pane as make_pane, glyph
        boot_panel, right = make_pane(margin=19, spacing=12)
        right.addStretch()
        right.addWidget(glyph("shield", ACCENT, 27, "#39271e", 50))
        right.addWidget(label("Сначала проверка", "headline"))
        right.addWidget(label("Оставьте подключённым один телефон. Программа проверит режим, активный слот "
                              "и разрешение производителя на разблокировку.", "note", True))
        right.addWidget(label("Unlock и Lock могут удалить все данные. Для блокировки нужна неизменённая "
                              "заводская прошивка именно вашей модели.", "warning", True))
        right.addStretch()
        self.mtk_right.addWidget(boot_panel)
        splitter.addWidget(self.mtk_right)
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 6)
        splitter.setChildrenCollapsible(False)
        splitter.setSizes([550, 690])   # левая не должна захватывать всю ширину
        left_panel.setMinimumWidth(415)
        main_layout.addWidget(splitter, 1)

        self.on_operation_changed()

    def clear_log_and_soc(self):
        self.txt_log.clear()
        self.lbl_soc_dot.setStyleSheet("color: #ff8a55;")
        self.lbl_soc_val.setText("Ожидание подключения")
        self.lbl_soc_val.setStyleSheet("color: #ff8a55; font-weight: 700;")
        self.scanner_bar.set_idle("Готов к работе")

    def run_full_diagnostics(self):
        missing_files = []
        for p in CORE_FILES:
            full_p = os.path.join(RES_DIR, p)
            if not os.path.exists(full_p):
                missing_files.append(p)

        self.status_flags["core"] = (len(missing_files) == 0)
        self.card_core.set_status(self.status_flags["core"], "На месте" if not missing_files else "Нет файлов")

        is_frozen = getattr(sys, 'frozen', False)
        missing_mods = self.check_python_modules()

        if not missing_mods:
            self.status_flags["python"] = True
            desc = "Встроены в EXE" if is_frozen else "Установлены"
            self.card_python.set_status(True, custom_text=desc)
            self.btn_install_deps.setEnabled(False)
            if is_frozen:
                self.btn_install_deps.setText("Вшиты в .exe")
        else:
            self.status_flags["python"] = False
            self.card_python.set_status(False)
            self.btn_install_deps.setEnabled(not is_frozen)

        self.status_flags["usbdk"] = self.is_usbdk_installed()
        self.usbdk_stopped = self.status_flags["usbdk"] and usbdk_service_running() is False
        if self.usbdk_stopped:
            # установлен, но служба не запущена — почти всегда нужен ребут ПК;
            # именно в этом состоянии mtkclient пишет «Operation not supported».
            self.card_usbdk.set_status(False, custom_text="Служба остановлена")
        else:
            self.card_usbdk.set_status(self.status_flags["usbdk"], "Установлен" if self.status_flags["usbdk"] else "Не установлен")
        self.btn_install_usbdk.setEnabled(not self.status_flags["usbdk"])

        self.status_flags["libusb"] = self.is_libusb_installed()
        self.card_libusb.set_status(self.status_flags["libusb"], "Встроена" if self.status_flags["libusb"] else "Не найдена")

        self.update_start_button_state()
        if self.usbdk_stopped or not all(self.status_flags.values()):
            self.drivers.setChecked(True)

    def check_python_modules(self):
        from importlib import import_module
        missing = []
        try:
            import_module("Cryptodome")
        except ImportError:
            try:
                import_module("Crypto")
            except ImportError:
                missing.append('pycryptodomex')
        try:
            import_module("usb.core")
        except ImportError:
            missing.append('pyusb')
        try:
            import_module("colorama")
        except ImportError:
            missing.append('colorama')
        return missing

    def is_usbdk_installed(self):
        prog_dirs = [
            os.environ.get("ProgramFiles", "C:\\Program Files"),
            os.environ.get("ProgramFiles(x86)", "C:\\Program Files (x86)")
        ]
        for p in prog_dirs:
            if os.path.exists(os.path.join(p, "UsbDk Runtime Library", "UsbDkController.exe")):
                return True
        return False

    def is_libusb_installed(self):
        # The optional libusb-win32 filter is a different product. Detect
        # the same libusb-1.0 runtime the packaged USB transport uses.
        runtime = os.path.join(RES_DIR, "mtkclient", "Windows", "libusb-1.0.dll")
        try:
            return os.path.isfile(runtime) and bool(ctypes.CDLL(runtime).libusb_init)
        except (OSError, AttributeError):
            return False

    def refresh_launch_caption(self):
        if not self.btn_run.isEnabled() or self.service.busy:
            return
        i = self.combo_op.currentIndex()
        if self.combo_op.currentData() in ("unlock", "lock", "info"):
            self.btn_run.setText(" Проверить устройство")
            self.btn_run.symbol = "shield"
            self.btn_run.set_role("primary")
            return
        self.btn_run.setText((" Прочитать GPT", " Сохранить разделы", " Проверить и записать",
                             " Проверить и очистить", " Сохранить дамп", " Перезагрузить")[i])
        self.btn_run.symbol = ("grid", "save", "restore", "trash", "drive", "refresh")[i]
        self.btn_run.set_role("danger" if i == 3 else "primary")

    def update_start_button_state(self):
        if self.combo_op.currentData() in ("unlock", "lock", "info"):
            ready = os.path.isfile(os.path.join(RES_DIR, "fastboot.exe"))
            self.readiness.setText("Fastboot USB" if ready else "Нужен fastboot.exe")
            self.readiness.setStyleSheet("color: #62dcb0" if ready else "color: #ffc27d")
            self.btn_run.setEnabled(ready and not self.service.busy)
            if ready:
                self.refresh_launch_caption()
            else:
                self.btn_run.setText("Нет Fastboot")
                self.btn_run.set_role("locked")
            return
        all_ready = (
            self.status_flags["core"] and
            self.status_flags["python"] and
            self.status_flags["usbdk"] and
            self.status_flags["libusb"]
        )

        if all_ready:
            self.readiness.setText("Для UsbDk перезагрузите ПК" if self.usbdk_stopped else "Система готова")
            self.readiness.setStyleSheet("color: #ffc27d" if self.usbdk_stopped else "color: #62dcb0")
            self.btn_run.setEnabled(True)
            self.btn_nv_backup.setEnabled(True)
            self.btn_nv_restore.setEnabled(True)
            self.refresh_launch_caption()

            self.btn_install_all.setEnabled(False)
            self.btn_install_all.setText("Установлено")
            self.btn_install_all.set_role("muted")
        else:
            self.btn_run.setEnabled(False)
            self.btn_nv_backup.setEnabled(False)
            self.btn_nv_restore.setEnabled(False)
            missing = []
            if not self.status_flags["core"]: missing.append("Файлы")
            if not self.status_flags["python"]: missing.append("Python")
            if not self.status_flags["usbdk"]: missing.append("UsbDk")
            if not self.status_flags["libusb"]: missing.append("LibUSB")

            self.btn_run.setText("Запуск недоступен")
            self.readiness.setText("Нужны " + ", ".join(missing))
            self.readiness.setStyleSheet("color: #ffc27d")
            self.btn_run.set_role("locked")
            self.btn_install_all.setEnabled(True)
            self.btn_install_all.setText("Подготовить ПК")
            self.btn_install_all.set_role("primary")

    def set_execution_lock(self, is_running):
        self.dashboard_box.setEnabled(not is_running)
        self.btn_brom.setEnabled(not is_running)
        self.btn_clear_log.setEnabled(not is_running)
        self.drivers.setEnabled(not is_running)
        self.op_box.setEnabled(not is_running)
        self.flags_box.setEnabled(not is_running)
        self.preview_box.setEnabled(not is_running)
        self.btn_run.setEnabled(not is_running)
        self.btn_nv_backup.setEnabled(not is_running)
        self.btn_nv_restore.setEnabled(not is_running)

        self.btn_stop.setEnabled(is_running)
        if is_running:
            self.btn_run.setText("Выполняется…")
            self.btn_run.set_role("running")
            self.btn_stop.set_role("danger_act")
        else:
            self.btn_stop.set_role("secondary")
            self.update_start_button_state()

    def start_nv_backup_routine(self):
        self.service.request("nv_backup")

    def start_nv_restore_routine(self):
        self.service.request("nv_restore")

    def start_install_queue(self):
        if not getattr(sys, 'frozen', False) and not self.status_flags["python"]:
            self.install_python_dependencies()
        elif not self.status_flags["usbdk"]:
            self.install_usbdk()
        elif not self.status_flags["core"] or not self.status_flags["libusb"]:
            QMessageBox.warning(self, "Файлы программы", "Встроенные файлы отсутствуют или не загрузились. "
                                "Проверьте целостность EXE и скачайте полную версию заново.")
        else:
            self.run_full_diagnostics()

    def start_uninstall_queue(self):
        if not QDesktopServices.openUrl(QUrl("ms-settings:appsfeatures")):
            QMessageBox.information(self, "Драйверы", "Откройте раздел «Приложения» в параметрах Windows.")

    def run_next_queue_task(self):
        if not self.queue:
            self.current_queue_type = None
            self.set_execution_lock(False)
            self.scanner_bar.set_idle("Установщик завершил работу")
            self.run_full_diagnostics()
            self.log("Состояние компонентов обновлено. Если драйвер ожидает перезагрузки, сохраните файлы и перезапустите Windows.")
            return

        task = self.queue.pop(0)
        self.log(f"[ОЧЕРЕДЬ] Запуск: {task['title']}...")
        self.txt_log.appendPlainText(f"[EXEC] {task['cmd']} {' '.join(task['args'])}\n")
        self.set_execution_lock(True)
        self.scanner_bar.start_scanning(task['title'])
        self.process.setWorkingDirectory(APP_DIR)
        self.process.start(task['cmd'], task['args'])

    def install_python_dependencies(self):
        if getattr(sys, 'frozen', False):
            QMessageBox.information(self, "Информация", "В автономной версии все необходимые модули уже вшиты в программу.")
            return
        self.queue.clear()
        self.current_queue_type = "install"
        args = ["-m", "pip", "install", "--no-cache-dir"]
        if os.path.exists(REQ_FILE):
            args.extend(["-r", REQ_FILE])
        else:
            args.extend(["pycryptodomex", "pycryptodome", "pyusb", "colorama", "capstone", "pyserial"])
        self.queue.append({
            "title": "Установка библиотек Python",
            "cmd": sys.executable,
            "args": args
        })
        self.set_execution_lock(True)
        self.run_next_queue_task()

    def setup_driver(self, name):
        from pro3.panels import notice
        if self.devices_busy() or self.updating:
            return
        try:
            installer = str(drivers.verified(name))
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self, "Установщик отклонён", str(exc))
            return
        msi = name == drivers.MSI
        title = "UsbDk 1.0.22" if msi else "LibUSB-Win32 1.5.0.0"
        recommendation = ("Для подключения устройств MediaTek. Убедитесь, что установлен штатный драйвер порта."
                          if msi else "Дополнительный фильтр USB. При работающем UsbDk его установка не требуется. "
                          "Установка фильтра для неподходящего устройства может нарушить его работу.")
        if not notice(self, "Открыть установщик " + title + "?", recommendation +
                      "\n\nУстановка изменяет драйверы Windows. Завершите операции с USB-устройствами до продолжения.",
                      True, drivers.FILES[name]["sha256"], "Открыть установщик"):
            return
        if self.devices_busy() or self.updating:
            return
        self.queue.clear()
        self.current_queue_type = "install"
        self.queue.append({"title": "Установка " + title,
                           "cmd": os.path.join(os.environ['SystemRoot'], "System32", "msiexec.exe") if msi else installer,
                           "args": ["/i", installer, "/norestart"] if msi else []})
        self.set_execution_lock(True)
        self.run_next_queue_task()

    def install_usbdk(self):
        self.setup_driver(drivers.MSI)

    def install_libusb(self):
        self.setup_driver(drivers.FILTER)

    def prompt_dump_destination_dialog(self):
        op = self.combo_op.currentIndex()
        is_single_dump = op == 1
        is_chain = self.chk_chain.isChecked()

        if is_single_dump and is_chain:
            folder = QFileDialog.getExistingDirectory(
                self, "Выберите папку для сохранения дампов цепочки разделов...", APP_DIR
            )
            if folder:
                self.custom_dump_path = folder
                self.lbl_dump_dest.setText(f"Сохранение дампов: {os.path.basename(folder)}")
                self.update_command_preview()
                return True
            return False

        part = self._eff_part() or "dump"
        default_filename = f"{part}.bin" if is_single_dump else "full_dump.bin"

        msg = QMessageBox(self)
        msg.setWindowTitle("Место сохранения дампа")
        msg.setText(
            f"Куда сохранить дамп ({default_filename})?\n\n"
            "Вы можете сохранить файл в рабочую папку программы "
            "или указать расположение через Проводник Windows."
        )
        msg.setIcon(QMessageBox.Icon.Question)

        btn_current = msg.addButton("В текущую папку", QMessageBox.ButtonRole.ActionRole)
        btn_browse = msg.addButton("Выбрать расположение...", QMessageBox.ButtonRole.ActionRole)
        msg.addButton("Отмена", QMessageBox.ButtonRole.RejectRole)
        msg.setDefaultButton(btn_current)
        msg.exec()

        clicked = msg.clickedButton()
        if clicked == btn_current:
            self.custom_dump_path = os.path.join(APP_DIR, default_filename)
            self.lbl_dump_dest.setText(f"Сохранение: Текущая папка ({default_filename})")
            self.update_command_preview()
            return True
        elif clicked == btn_browse:
            path, _ = QFileDialog.getSaveFileName(
                self, "Сохранить дамп в...",
                os.path.join(APP_DIR, default_filename),
                "Binary Dump (*.bin *.img);;All Files (*.*)"
            )
            if path:
                self.custom_dump_path = path
                self.lbl_dump_dest.setText(f"Сохранение: {os.path.basename(path)}")
                self.update_command_preview()
                return True
            return False
        return False

    def toggle_chain_mode(self, checked):
        self.chain_selectors_widget.setVisible(checked)
        self.part_row_widget.setVisible(not checked)
        if self.combo_op.currentIndex() == 1:
            self.custom_dump_path = APP_DIR if checked else os.path.join(APP_DIR, (self._eff_part() or "boot")+".bin")
            self.lbl_dump_dest.setText("В папку программы")
        self.update_command_preview()

    def on_partition_changed(self):
        part = self._eff_part() or "boot"
        if self.combo_op.currentIndex() == 1 and not self.chk_chain.isChecked():
            self.custom_dump_path = os.path.join(APP_DIR, f"{part}.bin")
            self.lbl_dump_dest.setText(f"В папку программы   ·   {part}.bin")
        self.update_command_preview()

    def on_operation_changed(self):
        op = self.combo_op.currentIndex()
        boot = self.combo_op.currentData() in ("unlock", "lock", "info")
        for item in (self.nv_box, self.flags_box, self.btn_stop, self.btn_brom, self.drivers, self.dashboard_box):
            item.setVisible(not boot)
        self.mtk_right.setCurrentIndex(1 if boot else 0)
        self.boot_box.setVisible(boot)
        if hasattr(self, "home"):
            self._port_status()
        self.left_scroll.verticalScrollBar().setValue(0)
        if hasattr(self, "usbdk_stopped"):
            self.update_start_button_state()
        is_single_dump = op == 1
        is_full_dump = op == 4
        is_write = op == 2
        is_erase = op == 3
        self.refresh_launch_caption()
        is_chain_op = (is_single_dump or is_erase)

        hints = (
            "Покажет список разделов, их адреса и размеры. Данные не изменятся.",
            "Сохранит копию выбранного раздела на компьютере. Существующие файлы сохранятся.",
            "Запись заменит содержимое выбранного раздела. Проверьте образ и слот.",
            "Доступна очистка userdata, metadata, data и cache. Данные будут удалены.",
            "Проверьте свободное место на диске для полной копии памяти.",
            "Устройство перезагрузится. Дождитесь окончания других операций.",
            "Unlock через Fastboot. Потребуется разрешение OEM и подтверждение операции.",
            "Lock через Fastboot. Изменённая прошивка может помешать загрузке телефона.",
            "Статус, разрешение OEM, слоты A/B и размеры разделов. Без записи.",
        )
        self.operation_hint.setText(hints[self.combo_op.currentIndex()])
        self.operation_hint.setStyleSheet("color: #ffc27d" if op in (2, 3, 6, 7) else "")
        self.dump_dest_widget.setVisible(is_single_dump or is_full_dump)
        if is_single_dump or is_full_dump:
            part = self._eff_part() or "boot"
            fname = f"{part}.bin" if is_single_dump else "full_dump.bin"
            self.custom_dump_path = os.path.join(APP_DIR, fname)
            self.lbl_dump_dest.setText(f"Сохранение: Текущая папка ({fname})")

        self.part_row_widget.setVisible(is_single_dump or is_write)

        self.chain_box_widget.setVisible(is_chain_op)
        if is_chain_op:
            self.chk_chain.setText("Цепочка разделов (мульти-дамп)" if is_single_dump else "Цепочка разделов (мульти-стирание)")
            self.part_row_widget.setVisible(not self.chk_chain.isChecked())
            self.chain_selectors_widget.setVisible(self.chk_chain.isChecked())
        else:
            self.chk_chain.setChecked(False)
            self.part_row_widget.setVisible(is_write)

        self.file_row_widget.setVisible(is_write)
        self.update_command_preview()

    def _eff_part(self, base=None):
        """Имя раздела с учётом выбранного слота A/B (boot -> boot_b).
        В mtkclient нет --slot, поэтому слот = суффикс к имени раздела."""
        part = base if base is not None else self.combo_part.currentText().strip()
        slot = ""
        if hasattr(self, "combo_mtk_slot"):
            slot = self.combo_mtk_slot.currentText().strip().lower()
        if slot in ("a", "b") and part and not part.lower().endswith(("_a", "_b")):
            part = f"{part}_{slot}"
        return part

    def update_command_preview(self):
        if not hasattr(self, "edit_preview"):
            return
        boot = self.combo_op.currentData()
        if boot in ("unlock", "lock", "info"):
            preview = "Fastboot   ·   " + {"unlock": "Проверка перед Unlock", "lock": "Проверка перед Lock",
                                         "info": "Чтение параметров загрузчика"}[boot]
            self.edit_preview.setText(preview)
            self.edit_preview.setToolTip(preview)
            self.edit_preview.setCursorPosition(0)
            return
        from pro3.device_ui import options
        from pro3.operations import ACTIONS
        from pro3.device_ui import TITLES
        op, keys = options(self)
        parts = [TITLES[ACTIONS.index(op)]]
        if op in ("read", "erase", "write"):
            parts.append(", ".join(keys))
        if op=="write":
            parts.append(os.path.basename(self.edit_file.text().strip()) or "нужен образ")
        elif op in ("read","dump") and self.custom_dump_path:
            parts.append(self.custom_dump_path)
        if self.chk_preloader.isChecked():
            profile = self.preloader_picker.profile
            parts.append("DRAM · " + profile.code if profile else "DRAM из файла" if self.edit_preloader.text()
                         else "нужен профиль DRAM")
        parts.append(self.mtk_agents.agent.currentText())
        title = "   ·   ".join(parts)
        self.edit_preview.setText(title)
        self.edit_preview.setToolTip(title + ("\n" + self.preloader_picker.profile.label
                                    if self.chk_preloader.isChecked() and self.preloader_picker.profile else ""))
        self.edit_preview.setCursorPosition(0)

    def toggle_preloader(self, checked):
        self.edit_preloader.setVisible(not checked)
        self.preloader_picker.setVisible(checked)
        self.btn_browse_preloader.setEnabled(checked)
        if not checked:
            self.preloader_picker.hidePopup()
            self.edit_preloader.clear()
            self.preloader_picker.select()
        self.preloader_changed()

    def open_preloader_picker(self, checked):
        if checked and not self.preloader_picker.profile and not self.edit_preloader.text():
            self.preloader_picker.showPopup()

    def manual_preloader(self, path):
        if path:
            self.preloader_picker.select(path=Path(path))
        elif not self.preloader_picker.profile:
            self.preloader_picker.select()

    def preloader_changed(self):
        profile = self.preloader_picker.profile
        if profile:
            self.edit_preloader.clear()
            text = f"{profile.code}  ·  {profile.build or profile.variant}  ·  EMI v{profile.version:02}"
        elif self.edit_preloader.text():
            text = self.edit_preloader.text()
        else:
            text = "Профиль DRAM только для инициализации памяти."
        self.preloader_note.setText(text)
        self.mtk_agents.forget_detection()
        self.mtk_agents._list()
        self.update_command_preview()

    def browse_preloader(self):
        path, _ = QFileDialog.getOpenFileName(self, "Выберите Preloader", APP_DIR, "Preloader (*.bin *.img);;Все файлы (*)")
        if path:
            self.edit_preloader.setText(path)

    def browse_payload_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Выберите образ для прошивки", APP_DIR, "Raw Image (*.img *.bin);;All Files (*.*)")
        if path:
            self.edit_file.setText(path)

    def execute_command(self):
        self.service.request()

    def stop_process(self):
        if self.service.busy:
            self.service.cancel()
        elif self.process.state() != QProcess.ProcessState.NotRunning:
            self.queue.clear()
            self.log("Текущая установка будет завершена. Остаток очереди отменён.")
            self.current_queue_type = "cancelled"
            self.btn_stop.setEnabled(False)

    def _update_live_progress_from_text(self, text):
        m_part = re.findall(r"\[SPFT_PART\]\s*([a-zA-Z0-9_\-]+)", text)
        if m_part:
            self.current_active_part = m_part[-1].strip()

        matches = re.findall(r"(\d+(?:\.\d+)?)%", text)
        if matches:
            try:
                pct = float(matches[-1])
                m_spd = re.findall(r"(\d+(?:\.\d+)?\s*(?:MB/s|KB/s))", text)
                spd_suffix = f" ({m_spd[-1]})" if m_spd else ""
                part_lbl = f" [{self.current_active_part}]" if self.current_active_part else ""
                self.scanner_bar.set_progress(pct, f"Обмен данными{part_lbl}{spd_suffix}")
            except Exception:
                pass

    def handle_stdout(self):
        raw = self.process.readAllStandardOutput().data().decode("utf-8", errors="replace")
        data = strip_ansi_codes(raw)
        self._update_live_progress_from_text(data)
        self.stdout_buffer += data.replace('\r\n', '\n').replace('\r', '\n')
        if "\n" in self.stdout_buffer:
            lines = self.stdout_buffer.split("\n")
            complete_text = "\n".join(lines[:-1])
            self.stdout_buffer = lines[-1]
            self.parse_gpt_partitions(complete_text)
            self.detect_soc_model(complete_text)

        append_smart_log(self.txt_log, data)
        self._maybe_usb_hint(data)

    def handle_stderr(self):
        raw = self.process.readAllStandardError().data().decode("utf-8", errors="replace")
        data = strip_ansi_codes(raw)
        self._update_live_progress_from_text(data)
        append_smart_log(self.txt_log, data)
        self._maybe_usb_hint(data)

    def _maybe_usb_hint(self, data):
        hint = usb_driver_hint(data, owner=self)
        if hint:
            self.txt_log.appendPlainText(hint)
            self.scanner_bar.set_idle("Проблема USB-драйвера — см. подсказку в логе")

    def driver_error(self, code):
        if code == QProcess.ProcessError.FailedToStart:
            self.log("Ошибка запуска установщика. " + self.process.errorString())
            self.process_finished(-1, QProcess.ExitStatus.CrashExit)

    def process_finished(self, exit_code, exit_status):
        self.handle_stdout()
        self.handle_stderr()
        if (exit_code not in (0, 1641, 3010) or exit_status != QProcess.ExitStatus.NormalExit
                or self.current_queue_type == "cancelled"):
            self.queue.clear()
            self.current_queue_type = None
            self.set_execution_lock(False)
            self.log(f"Очередь остановлена. Код {exit_code}.")
            self.scanner_bar.set_idle("Проверьте состояние драйверов")
            self.run_full_diagnostics()
            self.sync_lock()
            return
        self.log(f"Установщик завершил операцию. Код {exit_code}.")
        self.run_next_queue_task()

    def detect_soc_model(self, text):
        # Общий детектор чипсета (chipset_db) — тот же, что и в SPFT.
        exact_soc, hw_str = detect_soc_from_text(text)
        if exact_soc and hw_str:
            self.lbl_soc_val.setText(f"{exact_soc} | HW: {hw_str}")
        elif exact_soc:
            self.lbl_soc_val.setText(exact_soc)
        elif hw_str:
            self.lbl_soc_val.setText(f"Неизвестный MTK | HW: {hw_str}")
        else:
            return
        self.lbl_soc_dot.setStyleSheet("color: #62dcb0;")
        self.lbl_soc_val.setStyleSheet("color: #62dcb0; font-weight: 700;")

    def parse_gpt_partitions(self, text):
        lines = text.splitlines()
        found_any = False

        regex_list = [
            re.compile(r"^\s*([A-Za-z0-9_\-\.]+):\s+Offset\s+0x[0-9a-fA-F]+", re.IGNORECASE),
            re.compile(r"Partition\s+[\"']?([A-Za-z0-9_\-\.]+)[\"']?\s*:", re.IGNORECASE),
            re.compile(r"Partition\s+[\"']?([A-Za-z0-9_\-\.]+)[\"']?\s+Offset", re.IGNORECASE),
            re.compile(r"^\s*\d+\s+([A-Za-z0-9_\-\.]+)\s+0x[0-9a-fA-F]+", re.IGNORECASE)
        ]

        stopwords = {
            "gpt", "table", "port", "preloader", "device", "status", "hint",
            "partition", "offset", "length", "flags", "uuid", "type", "error"
        }

        for line in lines:
            line_str = line.strip()
            pname = None
            for rgx in regex_list:
                m = rgx.search(line_str)
                if m:
                    pname = m.group(1).strip()
                    break

            if pname and (pname.lower() not in stopwords) and len(pname) > 1:
                if pname not in self.discovered_partitions:
                    self.discovered_partitions.append(pname)
                    found_any = True

        if found_any:
            curr_main = self.combo_part.currentText()
            self.combo_part.clear()
            self.combo_part.addItems(self.discovered_partitions)
            if curr_main in self.discovered_partitions:
                self.combo_part.setCurrentText(curr_main)

            for cb in [self.combo_chain_1, self.combo_chain_2, self.combo_chain_3]:
                curr_c = cb.currentText()
                cb.clear()
                cb.addItems(["(пусто)"] + self.discovered_partitions if cb != self.combo_chain_1 else self.discovered_partitions)
                if curr_c:
                    cb.setCurrentText(curr_c)

            self.log(f"[GPT] Обновлен список разделов! Всего доступно: {len(self.discovered_partitions)}")

    def log(self, message):
        self.txt_log.appendPlainText(f"{message}")

if __name__ == "__main__":
    setup_windows_app_id()
    app = create_application(sys.argv)

    # Русская локализация стандартных элементов Qt (кнопки OK/Отмена/Да/Нет
    # в системных диалогах, меню правого клика в полях ввода и т.п.).
    try:
        from PyQt6.QtCore import QTranslator, QLocale, QLibraryInfo
        _qt_tr = QTranslator()
        _tr_path = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
        if _qt_tr.load(QLocale(QLocale.Language.Russian), "qtbase", "_", _tr_path):
            app.installTranslator(_qt_tr)
            app._ru_translator = _qt_tr  # держим ссылку, чтобы не собрал GC
    except Exception:
        pass

    if os.path.exists(ICON_FILE):
        app.setWindowIcon(QIcon(ICON_FILE))

    app.setEffectEnabled(Qt.UIEffect.UI_AnimateCombo, False)
    app.setEffectEnabled(Qt.UIEffect.UI_AnimateMenu, False)
    app.setEffectEnabled(Qt.UIEffect.UI_AnimateTooltip, False)
    app.setEffectEnabled(Qt.UIEffect.UI_FadeMenu, False)
    app.setEffectEnabled(Qt.UIEffect.UI_FadeTooltip, False)

    # Защита доступа: fail-closed. Раньше при ImportError программа молча
    # запускалась БЕЗ проверки — теперь без модуля auth_guard она не стартует.
    try:
        from auth_guard import AuthGateDialog
    except Exception as e:
        QMessageBox.critical(None, "GSMXAR Tool",
                             f"Модуль защиты доступа не загружен:\n{e}\n\nПрограмма будет закрыта.")
        sys.exit(1)

    auth_dlg = AuthGateDialog(icon_path=ICON_FILE, offline="--offline" in sys.argv[1:])
    from pro3.ota import confirm_startup
    confirm_startup(auth_dlg)
    if auth_dlg.exec() != AuthGateDialog.DialogCode.Accepted:
        sys.exit(0)

    window = MTKToolWindow(offline=auth_dlg.offline)
    auth_dlg.deleteLater()
    window.show()
    sys.exit(app.exec())
