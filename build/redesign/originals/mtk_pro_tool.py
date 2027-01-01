import os
import sys
import time
import math
import builtins
import multiprocessing

multiprocessing.freeze_support()

import logging
import logging.config
import logging.handlers
import argparse
import struct
import hashlib
import hmac
import binascii
import json
import tempfile
import shutil
import glob
import zipfile
import datetime
import serial
import serial.tools.list_ports
import usb.core
import usb.util
import usb.backend.libusb0
import usb.backend.libusb1
import Cryptodome
import Cryptodome.PublicKey.RSA
import Cryptodome.Cipher.AES
import Cryptodome.Cipher.PKCS1_OAEP
import Cryptodome.Hash.SHA256
import Cryptodome.Hash.SHA1
import Cryptodome.Hash.MD5
import Cryptodome.Signature.pkcs1_15
import Cryptodome.Util.Padding
import colorama
import capstone

try:
    import winsound
except ImportError:
    winsound = None

# Перехват кастомных флагов до того, как их увидит argparse внутри mtk.py
CLI_AUTOREBOOT = False
CLI_HEALTH_CHECK = False
CLI_HIGH_SPEED = False

for custom_flag, attr_name in [
    ("--autoreboot", "CLI_AUTOREBOOT"),
    ("--health-check", "CLI_HEALTH_CHECK"),
    ("--high-speed", "CLI_HIGH_SPEED"),
]:
    while custom_flag in sys.argv:
        sys.argv.remove(custom_flag)
        globals()[attr_name] = True


# ========================================================
# ПАТЧ ЯДРА MTKCLIENT: ТОЧНЫЙ ДЕТЕКТ РАЗДЕЛА ПО ФАЙЛУ + HIGH-SPEED БУФЕРЫ
# ========================================================
_last_mtk_instance = None
_extras_triggered = False
_file_to_part_map = {}
_announced_parts = set()


def _setup_file_partition_tracker():
    """Сопоставляет пути прошиваемых/читаемых файлов с именами разделов и перехватывает builtins.open"""
    global _file_to_part_map
    try:
        for i, arg in enumerate(sys.argv):
            if arg in ("w", "r") and i + 2 < len(sys.argv):
                parts = [p.strip() for p in sys.argv[i + 1].split(",") if p.strip()]
                files = [f.strip().strip('"') for f in sys.argv[i + 2].split(",") if f.strip()]
                for p, f in zip(parts, files):
                    norm_f = os.path.normcase(os.path.abspath(f))
                    _file_to_part_map[norm_f] = p
                    _file_to_part_map[os.path.normcase(os.path.basename(f))] = p
    except Exception:
        pass

    if not _file_to_part_map:
        return

    orig_open = builtins.open

    def tracked_open(file, mode='r', buffering=-1, *args, **kwargs):
        if isinstance(file, str) and ('r' in mode or 'w' in mode or 'b' in mode):
            try:
                norm_p = os.path.normcase(os.path.abspath(file))
                base_p = os.path.normcase(os.path.basename(file))
                pname = _file_to_part_map.get(norm_p) or _file_to_part_map.get(base_p)
                if pname and pname not in _announced_parts:
                    _announced_parts.add(pname)
                    print(f"\n[SPFT] ▶ Активный раздел: {pname} ({os.path.basename(file)})", flush=True)
                    print(f"[SPFT_PART] {pname}", flush=True)
            except Exception:
                pass
            # В режиме High-Speed используем буфер чтения диска 16 МБ
            if CLI_HIGH_SPEED and 'b' in mode and buffering == -1:
                buffering = 16 * 1024 * 1024
        return orig_open(file, mode, buffering, *args, **kwargs)

    builtins.open = tracked_open


def _install_high_speed_boost():
    """Ускоряет обмен данными в mtkclient: снижает частоту сброса текста Progress: и расширяет USB-пакеты"""
    if not CLI_HIGH_SPEED:
        return

    orig_stdout = sys.stdout

    class FastProgressStdout:
        def __init__(self, wrapped):
            self._wrapped = wrapped
            self._last_prog_t = 0.0

        def write(self, s):
            if "Progress:" in s and "100.0%" not in s and "100%" not in s:
                now = time.monotonic()
                if now - self._last_prog_t < 0.35:
                    return len(s)
                self._last_prog_t = now
            return self._wrapped.write(s)

        def flush(self):
            return self._wrapped.flush()

        def __getattr__(self, name):
            return getattr(self._wrapped, name)

    sys.stdout = FastProgressStdout(orig_stdout)


def _trigger_da_extras(mtk_obj=None):
    """Выполняет чтение регистров здоровья памяти и авторебут внутри открытой DA-сессии"""
    global _extras_triggered
    if _extras_triggered:
        return
    _extras_triggered = True

    mtk_inst = mtk_obj or _last_mtk_instance
    if hasattr(mtk_inst, "mtk"):
        mtk_inst = getattr(mtk_inst, "mtk")

    if CLI_HEALTH_CHECK:
        try:
            dal = getattr(mtk_inst, "daloader", None) if mtk_inst else None
            daconfig = getattr(dal, "daconfig", None) if dal else None
            fl = getattr(daconfig, "flashtype", "emmc") if daconfig else "emmc"
            print(f"\n[HEALTH] STORAGE_TYPE={str(fl).upper()}")
            xf = getattr(dal, "da", None) if dal else None

            # 1) Реальные размеры областей накопителя (не выдуманные).
            info = None
            if xf is not None and hasattr(xf, "get_emmc_info"):
                try:
                    info = xf.get_emmc_info(display=False)
                except Exception:
                    info = getattr(xf, "emmc", None)
            else:
                info = getattr(xf, "emmc", None) if xf else None

            if info is not None:
                for attr, label in (("user_size", "EMMC USER Size"),
                                    ("boot1_size", "EMMC BOOT1 Size"),
                                    ("boot2_size", "EMMC BOOT2 Size"),
                                    ("rpmb_size", "EMMC RPMB Size")):
                    val = getattr(info, attr, None)
                    if isinstance(val, int) and val > 0:
                        print(f"[HEALTH] {label}:  {hex(val)}")
                cid = getattr(info, "cid", None)
                if cid:
                    try:
                        cid_hex = binascii.hexlify(bytes(cid)).decode("utf-8").upper()
                        print(f"[HEALTH] CID_NAME={cid_hex[:16]}")
                    except Exception:
                        pass

            # 2) Реальный ресурс памяти из EXT_CSD (DA_STOR_LIFE_CYCLE_CHECK).
            #    Порядок байтов зависит от DA/модели — выводим и сырое значение,
            #    чтобы можно было сверить. Если команда недоступна — НЕ печатаем
            #    строку PRE_EOL вовсе, тогда GUI честно покажет «нет данных».
            raw = None
            if xf is not None and hasattr(xf, "get_da_stor_life_check"):
                try:
                    raw = xf.get_da_stor_life_check()
                except Exception:
                    raw = None
            if isinstance(raw, int) and raw != 0:
                b = raw.to_bytes(4, "little")
                pre_eol, life_a, life_b = b[1], b[2], b[3]
                print(f"[HEALTH] RAW_LIFE={hex(raw)}")
                print(f"[HEALTH] PRE_EOL={pre_eol} LIFE_A={life_a} LIFE_B={life_b}", flush=True)
            else:
                print("[HEALTH] EXT_CSD life registers unavailable on this DA/model", flush=True)
        except Exception as e:
            print(f"[HEALTH] Инфо: {e}", flush=True)

    if CLI_AUTOREBOOT and mtk_inst:
        try:
            print("\n[AUTOREBOOT] Отправка сигнала перезагрузки в систему (DA Shutdown)...", flush=True)
            dal = getattr(mtk_inst, "daloader", None)
            if dal and hasattr(dal, "shutdown"):
                dal.shutdown()
                print("[AUTOREBOOT] Устройство успешно отправлено в перезагрузку! ✔", flush=True)
        except Exception as e:
            print(f"[AUTOREBOOT] Завершение сессии: {e}", flush=True)


def patch_mtk_comma_ops():
    _setup_file_partition_tracker()
    _install_high_speed_boost()

    try:
        from mtkclient.Library.DA.mtk_da_handler import DaHandler

        # 1) Вешаем extras (health/autoreboot) на handle_da_cmds — он ТОЧНО
        #    вызывается после успешной команды, в отличие от close(), который
        #    срабатывает только на путях ошибок/выхода.
        if hasattr(DaHandler, "handle_da_cmds"):
            _orig_handle = DaHandler.handle_da_cmds

            def _patched_handle(self, mtk, cmd, args):
                global _last_mtk_instance
                _last_mtk_instance = getattr(self, "mtk", self)
                # reset: перехватываем и делаем РЕБУТ В СИСТЕМУ (bootmode=1),
                # а не выключение (bootmode=0). Иначе телефон после прошивки
                # просто гаснет ("Disconnect usb cable to power off") и кажется,
                # что он "не перезагружается".
                if cmd == "reset":
                    try:
                        statef = os.path.join(mtk.config.hwparam_path, ".state")
                        if os.path.exists(statef):
                            os.remove(statef)
                    except Exception:
                        pass
                    try:
                        mtk.daloader.shutdown(bootmode=1)  # HOME_SCREEN = ребут в систему
                        print("[REBOOT] Команда перезагрузки в систему отправлена.", flush=True)
                    except Exception as e:
                        print(f"[REBOOT] Не удалось перезагрузить: {e}", flush=True)
                    return
                result = _orig_handle(self, mtk, cmd, args)
                if cmd in ("printgpt", "w", "wo", "wl", "wf"):
                    _trigger_da_extras(_last_mtk_instance)
                return result

            DaHandler.handle_da_cmds = _patched_handle

        # 2) Корректная обёртка close(): в mtkclient это @staticmethod без
        #    аргументов. Достаём оригинал через __dict__, иначе прежний код
        #    падал с TypeError (передавал self в функцию без параметров).
        raw_close = DaHandler.__dict__.get("close")
        if raw_close is not None:
            orig_close_func = raw_close.__func__ if isinstance(raw_close, staticmethod) else raw_close

            def _patched_close(*args, **kwargs):
                _trigger_da_extras(_last_mtk_instance)
                return orig_close_func()

            DaHandler.close = staticmethod(_patched_close)
    except Exception:
        pass


patch_mtk_comma_ops()

# Автономный шлюз выполнения mtk.py
if len(sys.argv) > 1 and sys.argv[1] == "--mtk-cli":
    import runpy
    script_path = sys.argv[2]
    res_dir = getattr(sys, '_MEIPASS', os.path.dirname(os.path.abspath(script_path)))
    if res_dir not in sys.path:
        sys.path.insert(0, res_dir)

    sys.argv = [script_path] + sys.argv[3:]
    _setup_file_partition_tracker()
    exit_c = 0
    try:
        runpy.run_path(script_path, run_name="__main__")
    except SystemExit as e:
        exit_c = e.code if e.code is not None else 0
    except Exception as e:
        print(f"[FATAL CLI ERROR] {e}", file=sys.stderr)
        exit_c = 1
    finally:
        if exit_c == 0:
            _trigger_da_extras()
    sys.exit(exit_c)

if len(sys.argv) > 1 and sys.argv[1] in ("-c", "-m"):
    sys.exit(0)

import ctypes
ERROR_ALREADY_EXISTS = 183
kernel32 = ctypes.windll.kernel32
mutex_handle = kernel32.CreateMutexW(None, False, "MTKClient_Pro_SingleInstance_Mutex_v1")
if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
    sys.exit(0)

import re
import subprocess
import winreg
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QComboBox, QLineEdit, QFileDialog,
    QPlainTextEdit, QGroupBox, QCheckBox, QMessageBox, QSplitter,
    QFrame, QScrollArea, QListView, QStackedWidget, QGraphicsOpacityEffect
)
from PyQt6.QtCore import (
    Qt, QProcess, QTimer, QVariantAnimation, QPropertyAnimation,
    QEasingCurve, QRectF
)
from PyQt6.QtGui import (
    QFont, QTextCursor, QIcon, QPainter, QColor, QPen, QBrush, QLinearGradient
)

from fastboot_tools import (
    FastbootCenterWidget, AnimatedPillButton, CyberScannerBar,
    LogSyntaxHighlighter, NoWheelComboBox, lerp_color, save_log_to_file,
    append_smart_log, usb_driver_hint, usbdk_service_running
)
from spft_tools import SPFTCenterWidget


# ========================================================
# БАЗА ДАННЫХ ПРОЦЕССОРОВ MEDIATEK
# ========================================================
from chipset_db import (
    MTK_HW_DATABASE, MTK_NAME_DATABASE, detect_soc_from_text
)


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


ICON_FILE = locate_resource("MTK_ClientPro.ico")
USBDK_MSI = locate_resource("UsbDk_1.0.22_x64.msi")
LIBUSB_EXE = locate_resource("libusb-win32-devel-filter-1.4.0.2.exe")
MTK_SCRIPT = locate_resource("mtk.py")
REQ_FILE = locate_resource("requirements.txt")

CORE_FILES = [
    "mtk.py",
    os.path.join("mtkclient", "__init__.py"),
    os.path.join("mtkclient", "Library", "mtk_main.py"),
    os.path.join("mtkclient", "Library", "Hardware", "hwcrypto.py")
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
        myappid = 'mtkclient.pro.toolkit.v2'
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(myappid)
    except Exception:
        pass


def strip_ansi_codes(text):
    return re.sub(r'\x1b\[[0-9;]*[a-zA-Z]', '', text)


def reboot_windows_system():
    try:
        subprocess.Popen(["shutdown", "/r", "/t", "0", "/f"])
    except Exception:
        subprocess.Popen(["cmd.exe", "/c", "shutdown /r /t 0"])


def get_uninstall_info(keyword):
    roots = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", winreg.KEY_WOW64_64KEY),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", winreg.KEY_WOW64_32KEY),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", 0)
    ]
    for hroot, subkey_path, flags in roots:
        try:
            with winreg.OpenKey(hroot, subkey_path, 0, winreg.KEY_READ | flags) as root_key:
                num_keys, _, _ = winreg.QueryInfoKey(root_key)
                for i in range(num_keys):
                    try:
                        kname = winreg.EnumKey(root_key, i)
                        with winreg.OpenKey(root_key, kname) as app_key:
                            try:
                                dname, _ = winreg.QueryValueEx(app_key, "DisplayName")
                                if keyword.lower() in str(dname).lower():
                                    ustr, _ = winreg.QueryValueEx(app_key, "UninstallString")
                                    return str(dname), str(ustr)
                            except OSError:
                                pass
                    except OSError:
                        pass
        except OSError:
            pass
    return None


def get_libusb_uninstaller():
    info = get_uninstall_info("libusb")
    if info and info[1]:
        raw = info[1].strip()
        if raw.startswith('"') and '"' in raw[1:]:
            cand = raw[1:raw.index('"', 1)]
        else:
            cand = raw.split(' ')[0]
        if os.path.exists(cand):
            return cand

    prog_dirs = [
        os.environ.get("ProgramFiles", "C:\\Program Files"),
        os.environ.get("ProgramFiles(x86)", "C:\\Program Files (x86)")
    ]
    for p in prog_dirs:
        cand = os.path.join(p, "LibUSB-Win32", "unins000.exe")
        if os.path.exists(cand):
            return cand
    return None


def get_cleanable_requirements():
    pkgs = []
    if os.path.exists(REQ_FILE):
        try:
            with open(REQ_FILE, "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    m = re.match(r"^([a-zA-Z0-9_\-]+)", line)
                    if m:
                        pkg_name = m.group(1).lower()
                        if pkg_name not in SYSTEM_PYTHON_PACKAGES:
                            pkgs.append(m.group(1))
        except Exception:
            pass
    return pkgs


class CircleStatusCard(QFrame):
    """Анимированная карточка статуса с плавной подсветкой контура при наведении"""
    def __init__(self, title, subtitle):
        super().__init__()
        self.setMinimumHeight(135)
        self._hover_t = 0.0
        self._is_ok = False

        self.anim = QVariantAnimation(self)
        self.anim.setDuration(220)
        self.anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.anim.valueChanged.connect(self._on_anim)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 14, 12, 14)
        layout.setSpacing(4)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.lbl_title = QLabel(title)
        self.lbl_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_title.setStyleSheet("font-size: 13px; font-weight: 700; color: #f8fafc; background: transparent;")

        self.lbl_sub = QLabel(subtitle)
        self.lbl_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_sub.setStyleSheet("font-size: 11px; color: #94a3b8; background: transparent;")

        self.lbl_circle = QLabel("●")
        self.lbl_circle.setFixedSize(54, 54)
        self.lbl_circle.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.lbl_status_text = QLabel("Проверка...")
        self.lbl_status_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_status_text.setStyleSheet("font-size: 12px; font-weight: 700; color: #94a3b8; background: transparent;")

        layout.addWidget(self.lbl_title)
        layout.addWidget(self.lbl_sub)
        layout.addSpacing(8)
        layout.addWidget(self.lbl_circle, alignment=Qt.AlignmentFlag.AlignCenter)
        layout.addSpacing(4)
        layout.addWidget(self.lbl_status_text, alignment=Qt.AlignmentFlag.AlignCenter)

    def _on_anim(self, val):
        self._hover_t = float(val)
        self.update()

    def enterEvent(self, event):
        self.anim.stop()
        self.anim.setStartValue(self._hover_t)
        self.anim.setEndValue(1.0)
        self.anim.start()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.anim.stop()
        self.anim.setStartValue(self._hover_t)
        self.anim.setEndValue(0.0)
        self.anim.start()
        super().leaveEvent(event)

    def set_status(self, is_ok, custom_text=None):
        self._is_ok = is_ok
        if is_ok:
            self.lbl_circle.setText("✔")
            self.lbl_circle.setStyleSheet("""
                background-color: rgba(16, 185, 129, 0.16);
                border: 2px solid #10b981;
                border-radius: 27px;
                color: #34d399;
                font-size: 25px;
                font-weight: bold;
            """)
            self.lbl_status_text.setText(custom_text if custom_text else "Установлено")
            self.lbl_status_text.setStyleSheet("color: #34d399; font-size: 12px; font-weight: 700; background: transparent;")
        else:
            self.lbl_circle.setText("✖")
            self.lbl_circle.setStyleSheet("""
                background-color: rgba(239, 68, 68, 0.16);
                border: 2px solid #ef4444;
                border-radius: 27px;
                color: #f87171;
                font-size: 21px;
                font-weight: bold;
            """)
            self.lbl_status_text.setText(custom_text if custom_text else "Не установлено")
            self.lbl_status_text.setStyleSheet("color: #f87171; font-size: 12px; font-weight: 700; background: transparent;")
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(1.5, 1.5, self.width() - 3, self.height() - 3)

        bg_top = lerp_color(QColor("#181c26"), QColor("#1f2637"), self._hover_t)
        bg_bot = QColor("#12151c")
        grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        grad.setColorAt(0.0, bg_top)
        grad.setColorAt(1.0, bg_bot)

        glow_target = QColor("#3b82f6") if self._is_ok else QColor("#ef4444")
        border_col = lerp_color(QColor("#262c3a"), glow_target, self._hover_t)

        painter.setBrush(grad)
        painter.setPen(QPen(border_col, 1.4 if self._hover_t > 0.1 else 1.0))
        painter.drawRoundedRect(rect, 16, 16)


class MTKToolWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("MTKClient Pro")
        self.resize(1320, 840)
        self.setMinimumSize(1000, 640)
        # Открываемся по центру доступной области экрана
        try:
            scr = QApplication.primaryScreen().availableGeometry()
            self.move(scr.center().x() - 1320 // 2, max(scr.top(), scr.center().y() - 840 // 2))
        except Exception:
            pass

        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))

        self.process = QProcess(self)
        self.process.readyReadStandardOutput.connect(self.handle_stdout)
        self.process.readyReadStandardError.connect(self.handle_stderr)
        self.process.finished.connect(self.process_finished)

        self.queue = []
        self.current_queue_type = None
        self.current_backup_dir = None
        self.current_active_part = ""
        self.stdout_buffer = ""
        self.discovered_partitions = list(DEFAULT_PARTITIONS)
        self.custom_dump_path = ""
        self._page_anim = None

        self.status_flags = {
            "core": False,
            "python": False,
            "usbdk": False,
            "libusb": False
        }

        self.init_ui()
        self.apply_pills_theme()
        self.run_full_diagnostics()

        self.port_timer = QTimer(self)
        self.port_timer.setInterval(800)
        self.port_timer.timeout.connect(self.poll_com_ports)
        self.port_timer.start()
        self.poll_com_ports()

    def init_ui(self):
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        root_layout = QVBoxLayout(central_widget)
        root_layout.setContentsMargins(12, 12, 12, 12)
        root_layout.setSpacing(10)

        # ШАПКА: 3 ВКЛАДКИ РЕЖИМОВ + ЖИВОЙ ИНДИКАТОР COM-ПОРТА
        nav_header = QHBoxLayout()
        nav_header.setSpacing(10)

        self.btn_tab_mtk = AnimatedPillButton("⚡ MTK BROM Режим", role="nav_blue")
        self.btn_tab_mtk.setFixedSize(190, 36)
        self.btn_tab_mtk.clicked.connect(lambda: self.switch_mode(0))

        self.btn_tab_fb = AnimatedPillButton("🚀 Fastboot Центр", role="nav_idle")
        self.btn_tab_fb.setFixedSize(190, 36)
        self.btn_tab_fb.clicked.connect(lambda: self.switch_mode(1))

        self.btn_tab_spft = AnimatedPillButton("🔥 SP Flash Tool (BP)", role="nav_idle")
        self.btn_tab_spft.setFixedSize(200, 36)
        self.btn_tab_spft.clicked.connect(lambda: self.switch_mode(2))

        nav_header.addWidget(self.btn_tab_mtk)
        nav_header.addWidget(self.btn_tab_fb)
        nav_header.addWidget(self.btn_tab_spft)
        nav_header.addStretch()

        self.port_badge = QFrame()
        self.port_badge.setObjectName("portBadge")
        p_layout = QHBoxLayout(self.port_badge)
        p_layout.setContentsMargins(12, 5, 12, 5)
        p_layout.setSpacing(6)

        self.lbl_port_dot = QLabel("●")
        self.lbl_port_dot.setStyleSheet("color: #64748b; font-size: 13px;")
        self.lbl_port_text = QLabel("Порт: Ожидание USB (COM)...")
        self.lbl_port_text.setStyleSheet("color: #94a3b8; font-size: 12px; font-weight: 700;")

        p_layout.addWidget(self.lbl_port_dot)
        p_layout.addWidget(self.lbl_port_text)
        nav_header.addWidget(self.port_badge)

        root_layout.addLayout(nav_header)

        self.stacked_widget = QStackedWidget()

        self.mtk_page = QWidget()
        self.setup_mtk_page(self.mtk_page)
        self.stacked_widget.addWidget(self.mtk_page)

        self.fb_page = FastbootCenterWidget()
        self.stacked_widget.addWidget(self.fb_page)

        self.spft_page = SPFTCenterWidget()
        self.stacked_widget.addWidget(self.spft_page)

        root_layout.addWidget(self.stacked_widget)

    def poll_com_ports(self):
        """Детект MTK-устройства по РЕАЛЬНОМУ VID 0x0E8D (MediaTek).

        Раньше любой посторонний COM (напр. 'Последовательный порт (COM1)')
        подсвечивался синим как будто это телефон — это и было «не алё».
        Теперь зелёный только для настоящего MediaTek, остальное — нейтрально.

        Важно: в режиме BROM/Preloader телефон виден как COM-порт лишь
        несколько секунд, затем DA забирает USB как bulk-устройство (libusb) —
        и из списка COM он ПРОПАДАЕТ. Это нормально: при самой прошивке
        индикатор гаснет, а статус показывает лог mtkclient. Поэтому «нет
        COM» во время заливки — не ошибка."""
        MTK_VID = 0x0E8D
        try:
            ports = list(serial.tools.list_ports.comports())
            mtk_port = None
            mtk_mode = ""
            for p in ports:
                vid = getattr(p, "vid", None)
                pid = getattr(p, "pid", None)
                hwid = (getattr(p, "hwid", "") or "").upper()
                is_mtk = (vid == MTK_VID) or ("VID:PID=0E8D" in hwid) \
                    or any(k in hwid for k in ("MEDIATEK", "PRELOADER USB VCOM", "USB VCOM"))
                if is_mtk:
                    mtk_port = p
                    if pid in (0x0003,):
                        mtk_mode = "BROM"
                    elif pid in (0x2000, 0x2001):
                        mtk_mode = "Preloader"
                    else:
                        mtk_mode = "MTK"
                    break

            if mtk_port:
                self.lbl_port_dot.setStyleSheet("color: #34d399; font-size: 14px;")
                self.lbl_port_text.setText(f"🔌 MTK {mtk_mode}: {mtk_port.device}")
                self.lbl_port_text.setStyleSheet("color: #34d399; font-size: 12px; font-weight: 700;")
            else:
                # Нет MTK. Показываем нейтрально, НЕ выдавая чужой COM за телефон.
                n = len(ports)
                self.lbl_port_dot.setStyleSheet("color: #64748b; font-size: 13px;")
                extra = f" (COM-портов в системе: {n})" if n else ""
                self.lbl_port_text.setText(f"Ожидание MTK-устройства{extra}...")
                self.lbl_port_text.setStyleSheet("color: #94a3b8; font-size: 12px; font-weight: 700;")
        except Exception:
            pass

    def switch_mode(self, index):
        if self.stacked_widget.currentIndex() == index:
            return

        target_widget = self.stacked_widget.widget(index)
        self.stacked_widget.setCurrentIndex(index)

        effect = QGraphicsOpacityEffect(target_widget)
        target_widget.setGraphicsEffect(effect)
        self._page_anim = QPropertyAnimation(effect, b"opacity", self)
        self._page_anim.setDuration(220)
        self._page_anim.setStartValue(0.15)
        self._page_anim.setEndValue(1.0)
        self._page_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._page_anim.finished.connect(lambda: target_widget.setGraphicsEffect(None))
        self._page_anim.start()

        self.btn_tab_mtk.set_role("nav_blue" if index == 0 else "nav_idle")
        self.btn_tab_fb.set_role("nav_orange" if index == 1 else "nav_idle")
        self.btn_tab_spft.set_role("nav_spft" if index == 2 else "nav_idle")

        if index == 1:
            self.fb_page.check_device(manual=False)

    def setup_mtk_page(self, parent_widget):
        main_layout = QVBoxLayout(parent_widget)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(10)

        self.dashboard_box = QGroupBox("Диагностика окружения и драйверов")
        dash_layout = QVBoxLayout(self.dashboard_box)
        dash_layout.setContentsMargins(12, 14, 12, 12)
        dash_layout.setSpacing(10)

        cards_row = QHBoxLayout()
        cards_row.setSpacing(10)

        self.card_core = CircleStatusCard("Файлы ядра", "mtkclient и модули")
        self.card_python = CircleStatusCard("Модули Python", "Криптография и шины")
        self.card_usbdk = CircleStatusCard("Драйвер UsbDk", "Шина BROM")
        self.card_libusb = CircleStatusCard("Фильтр LibUSB", "Драйвер libusb-win32")

        cards_row.addWidget(self.card_core)
        cards_row.addWidget(self.card_python)
        cards_row.addWidget(self.card_usbdk)
        cards_row.addWidget(self.card_libusb)
        dash_layout.addLayout(cards_row)

        actions_bar = QHBoxLayout()
        actions_bar.setSpacing(8)

        self.btn_install_all = AnimatedPillButton("⚡ Автоустановка всего", role="primary")
        self.btn_install_all.setFixedSize(175, 32)
        self.btn_install_all.clicked.connect(self.start_install_queue)
        actions_bar.addWidget(self.btn_install_all)

        self.btn_install_deps = AnimatedPillButton("Python модули", role="secondary")
        self.btn_install_deps.setFixedSize(115, 32)
        self.btn_install_deps.clicked.connect(self.install_python_dependencies)
        actions_bar.addWidget(self.btn_install_deps)

        self.btn_install_usbdk = AnimatedPillButton("UsbDk", role="secondary")
        self.btn_install_usbdk.setFixedSize(85, 32)
        self.btn_install_usbdk.clicked.connect(self.install_usbdk)
        actions_bar.addWidget(self.btn_install_usbdk)

        self.btn_install_libusb = AnimatedPillButton("LibUSB", role="secondary")
        self.btn_install_libusb.setFixedSize(85, 32)
        self.btn_install_libusb.clicked.connect(self.install_libusb)
        actions_bar.addWidget(self.btn_install_libusb)

        actions_bar.addStretch()

        self.btn_recheck = AnimatedPillButton("🔄 Перепроверить", role="secondary")
        self.btn_recheck.setFixedSize(140, 32)
        self.btn_recheck.clicked.connect(self.run_full_diagnostics)
        actions_bar.addWidget(self.btn_recheck)

        self.btn_uninstall_all = AnimatedPillButton("🗑️ Полный сброс", role="danger")
        self.btn_uninstall_all.setFixedSize(140, 32)
        self.btn_uninstall_all.clicked.connect(self.start_uninstall_queue)
        actions_bar.addWidget(self.btn_uninstall_all)

        dash_layout.addLayout(actions_bar)
        main_layout.addWidget(self.dashboard_box)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        self.left_scroll = QScrollArea()
        self.left_scroll.setWidgetResizable(True)
        self.left_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.left_scroll.setObjectName("cleanScroll")
        self.left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        self.left_content = QWidget()
        left_layout = QVBoxLayout(self.left_content)
        left_layout.setContentsMargins(0, 0, 8, 0)
        left_layout.setSpacing(10)

        # 1. КОНСТРУКТОР MTK
        self.op_box = QGroupBox("Конструктор команд MTK")
        op_layout = QVBoxLayout(self.op_box)
        op_layout.setSpacing(8)

        op_row = QHBoxLayout()
        op_row.addWidget(QLabel("Команда:"))
        self.combo_op = NoWheelComboBox()
        self.combo_op.addItems([
            "Чтение разметки (printgpt)",
            "Дамп раздела (r)",
            "Запись раздела (w)",
            "Стирание раздела (e)",
            "Полный дамп памяти (rf)",
            "Разблокировка загрузчика (da seccfg unlock)",
            "Блокировка загрузчика (da seccfg lock)",
            "Перезагрузка устройства (reset)"
        ])
        self.combo_op.currentIndexChanged.connect(self.on_operation_changed)
        op_row.addWidget(self.combo_op, stretch=1)
        op_layout.addLayout(op_row)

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
        self.combo_mtk_slot.currentIndexChanged.connect(self.update_command_preview)
        self.part_row.addWidget(self.combo_mtk_slot)
        op_layout.addWidget(self.part_row_widget)

        self.chain_box_widget = QWidget()
        chain_box_layout = QVBoxLayout(self.chain_box_widget)
        chain_box_layout.setContentsMargins(0, 2, 0, 2)
        chain_box_layout.setSpacing(6)

        chain_head_row = QHBoxLayout()
        self.chk_chain = QCheckBox("Цепочка разделов (мульти-дамп)")
        self.chk_chain.setStyleSheet("font-weight: 700; color: #38bdf8;")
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
        self.lbl_dump_dest = QLabel("Сохранение: Текущая папка (boot.bin)")
        self.lbl_dump_dest.setStyleSheet("color: #94a3b8; font-size: 11px;")
        self.btn_change_dump_loc = AnimatedPillButton("Папка...", role="secondary")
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
        self.btn_browse_file = AnimatedPillButton("Обзор...", role="secondary")
        self.btn_browse_file.setFixedSize(85, 30)
        self.btn_browse_file.clicked.connect(self.browse_payload_file)
        self.file_row.addWidget(self.lbl_file)
        self.file_row.addWidget(self.edit_file, stretch=1)
        self.file_row.addWidget(self.btn_browse_file)
        op_layout.addWidget(self.file_row_widget)

        left_layout.addWidget(self.op_box)

        # 2. ПАНЕЛЬ NV GUARD
        nv_bar = QHBoxLayout()
        nv_bar.setSpacing(8)

        self.btn_nv_backup = AnimatedPillButton("🛡️ Бэкап сети (NV)", role="nv_backup")
        self.btn_nv_backup.setFixedHeight(36)
        self.btn_nv_backup.clicked.connect(self.start_nv_backup_routine)

        self.btn_nv_restore = AnimatedPillButton("♻️ Восстановить NV", role="nv_restore")
        self.btn_nv_restore.setFixedHeight(36)
        self.btn_nv_restore.clicked.connect(self.start_nv_restore_routine)

        nv_bar.addWidget(self.btn_nv_backup, stretch=1)
        nv_bar.addWidget(self.btn_nv_restore, stretch=1)
        left_layout.addLayout(nv_bar)

        # 3. АППАРАТНЫЕ ОВЕРРАЙДЫ + HIGH-SPEED + АВТОРЕБУТ
        self.flags_box = QGroupBox("Аппаратные оверрайды и режимы")
        flags_layout = QVBoxLayout(self.flags_box)
        flags_layout.setSpacing(6)

        preloader_row = QHBoxLayout()
        self.chk_preloader = QCheckBox("--preloader")
        self.chk_preloader.toggled.connect(self.toggle_preloader)
        self.edit_preloader = QLineEdit()
        self.edit_preloader.setPlaceholderText("preloader_*.bin")
        self.edit_preloader.setEnabled(False)
        self.edit_preloader.textChanged.connect(self.update_command_preview)
        self.btn_browse_preloader = AnimatedPillButton("Выбрать...", role="secondary")
        self.btn_browse_preloader.setFixedSize(95, 28)
        self.btn_browse_preloader.setEnabled(False)
        self.btn_browse_preloader.clicked.connect(self.browse_preloader)
        preloader_row.addWidget(self.chk_preloader)
        preloader_row.addWidget(self.edit_preloader, stretch=1)
        preloader_row.addWidget(self.btn_browse_preloader)
        flags_layout.addLayout(preloader_row)

        da_row = QHBoxLayout()
        self.chk_da = QCheckBox("--loader (DA)")
        self.chk_da.toggled.connect(self.toggle_da)
        self.edit_da = QLineEdit()
        self.edit_da.setPlaceholderText("Кастомный DA (DA.bin)")
        self.edit_da.setEnabled(False)
        self.edit_da.textChanged.connect(self.update_command_preview)
        self.btn_browse_da = AnimatedPillButton("Выбрать...", role="secondary")
        self.btn_browse_da.setFixedSize(95, 28)
        self.btn_browse_da.setEnabled(False)
        self.btn_browse_da.clicked.connect(self.browse_da)
        da_row.addWidget(self.chk_da)
        da_row.addWidget(self.edit_da, stretch=1)
        da_row.addWidget(self.btn_browse_da)
        flags_layout.addLayout(da_row)

        extra_row = QHBoxLayout()
        # ВНИМАНИЕ: в mtkclient 2.1.4 нет флага --force, а debug называется
        # --debugmode. Старые --force/--debug ломали запуск (argparse error).
        self.chk_force = QCheckBox("Краш в BROM (--crash)")
        self.chk_force.setToolTip("Принудительный вход в BROM, если телефон уходит в preloader (--crash)")
        self.chk_force.toggled.connect(self.update_command_preview)
        self.chk_debug = QCheckBox("Подробный лог (--debugmode)")
        self.chk_debug.toggled.connect(self.update_command_preview)

        extra_row.addWidget(self.chk_force)
        extra_row.addWidget(self.chk_debug)
        extra_row.addStretch()
        flags_layout.addLayout(extra_row)
        left_layout.addWidget(self.flags_box)

        # 4. ИТОГОВАЯ КОМАНДА
        self.preview_box = QGroupBox("Итоговая команда к выполнению")
        preview_layout = QVBoxLayout(self.preview_box)
        self.edit_preview = QLineEdit()
        preview_layout.addWidget(self.edit_preview)
        left_layout.addWidget(self.preview_box)

        # 5. КНОПКИ СТАРТ / ОСТАНОВИТЬ
        action_row = QHBoxLayout()
        self.btn_run = AnimatedPillButton("⛔ Старт (Ожидание готовности)", role="locked")
        self.btn_run.setFixedHeight(44)
        self.btn_run.setEnabled(False)
        self.btn_run.clicked.connect(self.execute_command)

        self.btn_stop = AnimatedPillButton("Остановить", role="secondary")
        self.btn_stop.setFixedHeight(44)
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self.stop_process)

        action_row.addWidget(self.btn_run, stretch=2)
        action_row.addWidget(self.btn_stop, stretch=1)
        left_layout.addLayout(action_row)

        bottom_ver_row = QHBoxLayout()
        self.lbl_version = QLabel("v2.0")
        self.lbl_version.setStyleSheet("""
            color: #64748b;
            font-size: 11px;
            font-weight: 700;
            padding-left: 8px;
            padding-top: 4px;
        """)
        bottom_ver_row.addWidget(self.lbl_version)
        bottom_ver_row.addStretch()
        left_layout.addLayout(bottom_ver_row)

        left_layout.addStretch()
        self.left_scroll.setWidget(self.left_content)

        # ПРАВАЯ ПАНЕЛЬ: ТЕРМИНАЛ MTK + ДЕТЕКТОР SOC + ЛАЗЕРНЫЙ СКАНЕР
        right_panel = QWidget()
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(6, 0, 0, 0)
        right_layout.setSpacing(6)

        log_top_row = QHBoxLayout()
        lbl_console = QLabel("Терминал MTK Client")
        lbl_console.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))

        self.btn_save_log = AnimatedPillButton("💾 Сохранить", role="secondary")
        self.btn_save_log.setFixedSize(110, 28)
        self.btn_save_log.clicked.connect(lambda: save_log_to_file(self, self.txt_log.toPlainText(), "mtk_log"))

        self.btn_clear_log = AnimatedPillButton("Очистить", role="secondary")
        self.btn_clear_log.setFixedSize(90, 28)
        self.btn_clear_log.clicked.connect(self.clear_log_and_soc)

        log_top_row.addWidget(lbl_console)
        log_top_row.addStretch()
        log_top_row.addWidget(self.btn_save_log)
        log_top_row.addWidget(self.btn_clear_log)
        right_layout.addLayout(log_top_row)

        self.soc_bar = QFrame()
        self.soc_bar.setObjectName("socBar")
        soc_layout = QHBoxLayout(self.soc_bar)
        soc_layout.setContentsMargins(10, 5, 10, 5)
        self.lbl_soc_dot = QLabel("●")
        self.lbl_soc_dot.setStyleSheet("color: #38bdf8; font-size: 13px;")
        self.lbl_soc_title = QLabel("Чипсет:")
        self.lbl_soc_title.setStyleSheet("color: #94a3b8; font-size: 11px; font-weight: 700;")
        self.lbl_soc_val = QLabel("Ожидание подключения...")
        self.lbl_soc_val.setStyleSheet("color: #38bdf8; font-size: 12px; font-weight: 700;")
        soc_layout.addWidget(self.lbl_soc_dot)
        soc_layout.addWidget(self.lbl_soc_title)
        soc_layout.addWidget(self.lbl_soc_val)
        soc_layout.addStretch()
        right_layout.addWidget(self.soc_bar)

        self.scanner_bar = CyberScannerBar(accent_hex="#3b82f6")
        right_layout.addWidget(self.scanner_bar)

        self.txt_log = QPlainTextEdit()
        self.txt_log.setReadOnly(True)
        self.txt_log.setFont(QFont("Consolas", 10))
        self.highlighter = LogSyntaxHighlighter(self.txt_log.document(), accent_hex="#38bdf8")
        right_layout.addWidget(self.txt_log)

        splitter.addWidget(self.left_scroll)
        splitter.addWidget(right_panel)
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 6)
        splitter.setChildrenCollapsible(False)
        splitter.setSizes([560, 760])   # левая не должна захватывать всю ширину
        self.left_scroll.setMinimumWidth(380)
        main_layout.addWidget(splitter)

        self.on_operation_changed()

    def clear_log_and_soc(self):
        self.txt_log.clear()
        self.lbl_soc_dot.setStyleSheet("color: #38bdf8; font-size: 13px;")
        self.lbl_soc_val.setText("Ожидание подключения...")
        self.lbl_soc_val.setStyleSheet("color: #38bdf8; font-size: 12px; font-weight: 700;")
        self.scanner_bar.set_idle("Готов к работе")

    def run_full_diagnostics(self):
        missing_files = []
        for p in CORE_FILES:
            full_p = os.path.join(RES_DIR, p)
            if not os.path.exists(full_p):
                missing_files.append(p)

        self.status_flags["core"] = (len(missing_files) == 0)
        self.card_core.set_status(self.status_flags["core"])

        is_frozen = getattr(sys, 'frozen', False)
        missing_mods = self.check_python_modules()

        if not missing_mods:
            self.status_flags["python"] = True
            desc = "Вшиты в .exe" if is_frozen else "Установлено"
            self.card_python.set_status(True, custom_text=desc)
            self.btn_install_deps.setEnabled(False)
            if is_frozen:
                self.btn_install_deps.setText("Вшиты в .exe")
        else:
            self.status_flags["python"] = False
            self.card_python.set_status(False)
            self.btn_install_deps.setEnabled(not is_frozen)

        self.status_flags["usbdk"] = self.is_usbdk_installed()
        if self.status_flags["usbdk"] and usbdk_service_running() is False:
            # установлен, но служба не запущена — почти всегда нужен ребут ПК;
            # именно в этом состоянии mtkclient пишет «Operation not supported».
            self.card_usbdk.set_status(False, custom_text="Не запущен (ребут ПК)")
        else:
            self.card_usbdk.set_status(self.status_flags["usbdk"])
        self.btn_install_usbdk.setEnabled(not self.status_flags["usbdk"])

        self.status_flags["libusb"] = self.is_libusb_installed()
        self.card_libusb.set_status(self.status_flags["libusb"])
        self.btn_install_libusb.setEnabled(not self.status_flags["libusb"])

        self.update_start_button_state()

    def check_python_modules(self):
        missing = []
        try:
            import Cryptodome
        except ImportError:
            try:
                import Crypto
            except ImportError:
                missing.append('pycryptodomex')
        try:
            import usb.core
        except ImportError:
            missing.append('pyusb')
        try:
            import colorama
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
        if get_libusb_uninstaller():
            return True
        prog_dirs = [
            os.environ.get("ProgramFiles", "C:\\Program Files"),
            os.environ.get("ProgramFiles(x86)", "C:\\Program Files (x86)")
        ]
        for p in prog_dirs:
            if os.path.exists(os.path.join(p, "LibUSB-Win32")):
                return True
        return False

    def update_start_button_state(self):
        all_ready = (
            self.status_flags["core"] and
            self.status_flags["python"] and
            self.status_flags["usbdk"] and
            self.status_flags["libusb"]
        )

        if all_ready:
            self.btn_run.setEnabled(True)
            self.btn_nv_backup.setEnabled(True)
            self.btn_nv_restore.setEnabled(True)
            self.btn_run.setText("▶ Старт")
            self.btn_run.set_role("success")

            self.btn_install_all.setEnabled(False)
            self.btn_install_all.setText("✔ Система готова")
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

            self.btn_run.setText(f"⛔ Блокировка (Не хватает: {', '.join(missing)})")
            self.btn_run.set_role("locked")
            self.btn_install_all.setEnabled(True)
            self.btn_install_all.setText("⚡ Автоустановка всего")
            self.btn_install_all.set_role("primary")

    def set_execution_lock(self, is_running):
        self.dashboard_box.setEnabled(not is_running)
        self.op_box.setEnabled(not is_running)
        self.flags_box.setEnabled(not is_running)
        self.preview_box.setEnabled(not is_running)
        self.btn_run.setEnabled(not is_running)
        self.btn_nv_backup.setEnabled(not is_running)
        self.btn_nv_restore.setEnabled(not is_running)

        self.btn_stop.setEnabled(is_running)
        if is_running:
            self.btn_run.setText("⏳ Выполнение...")
            self.btn_run.set_role("running")
            self.btn_stop.set_role("danger_act")
        else:
            self.btn_stop.set_role("secondary")
            self.update_start_button_state()

    def _build_cli_invocation(self, mtk_sub_args: list):
        exec_bin = sys.executable
        if getattr(sys, 'frozen', False):
            full_args = ["--mtk-cli", MTK_SCRIPT] + mtk_sub_args
        else:
            full_args = [os.path.abspath(__file__), "--mtk-cli", MTK_SCRIPT] + mtk_sub_args
        return exec_bin, full_args

    def start_nv_backup_routine(self):
        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_folder = os.path.join(APP_DIR, f"NV_Backup_{timestamp}")
        os.makedirs(backup_folder, exist_ok=True)
        self.current_backup_dir = backup_folder

        nv_parts = ["nvram", "nvdata", "nvcfg", "proinfo"]
        if "protect_f" in self.discovered_partitions:
            nv_parts.extend(["protect_f", "protect_s"])
        else:
            nv_parts.extend(["protect1", "protect2"])

        part_arg = ",".join(nv_parts)
        file_arg = ",".join([os.path.join(backup_folder, f"{p}.bin") for p in nv_parts])

        self.queue.clear()
        self.current_queue_type = "nv_backup"
        self.current_active_part = "nvram"

        sub_args = ["r", part_arg, file_arg]
        if self.chk_preloader.isChecked() and self.edit_preloader.text().strip():
            sub_args.extend(["--preloader", self.edit_preloader.text().strip()])
        if self.chk_da.isChecked() and self.edit_da.text().strip():
            sub_args.extend(["--loader", self.edit_da.text().strip()])
        if self.chk_force.isChecked():
            sub_args.append("--crash")
        if self.chk_debug.isChecked():
            sub_args.append("--debugmode")

        exec_bin, full_args = self._build_cli_invocation(sub_args)

        self.txt_log.appendPlainText(
            f"\n[NV GUARD] Инициализация монолитного бэкапа сети (один вход)...\n"
            f"[NV GUARD] Разделы: {', '.join(nv_parts)}\n"
            f"[NV GUARD] Папка сохранения: {backup_folder}\n"
            "⏳ Ожидание подключения устройства...\n"
            "👉 Подключите телефон полностью выключенным с зажатыми кнопками громкости (Vol+ и Vol-).\n"
        )

        self.set_execution_lock(True)
        self.scanner_bar.start_scanning("NV Guard: Ожидание подключения телефона в BROM...")
        self.process.setWorkingDirectory(APP_DIR)
        self.process.start(exec_bin, full_args)

    def start_nv_restore_routine(self):
        folder = QFileDialog.getExistingDirectory(
            self, "Выберите папку с бэкапом NV (NV_Backup_...)", APP_DIR
        )
        if not folder:
            return

        candidates = ["nvram", "nvdata", "nvcfg", "proinfo", "protect1", "protect2", "protect_f", "protect_s"]
        found_parts = []
        found_files = []

        for p in candidates:
            cand_file = os.path.join(folder, f"{p}.bin")
            if os.path.exists(cand_file) and os.path.getsize(cand_file) > 0:
                found_parts.append(p)
                found_files.append(cand_file)

        if not found_parts:
            QMessageBox.warning(
                self, "Восстановление NV",
                "В выбранной папке не найдены файлы дампов калибровок (*.bin)!"
            )
            return

        msg = QMessageBox(self)
        msg.setWindowTitle("Подтверждение восстановления сети")
        msg.setText(
            f"Будет выполнена запись {len(found_parts)} разделов сети:\n"
            f"({', '.join(found_parts)})\n\n"
            f"Папка источника: {os.path.basename(folder)}\n\n"
            "Внимание: запись чужого бэкапа может привести к нарушению работы связи.\n"
            "Вы уверены, что хотите восстановить калибровки сети?"
        )
        msg.setIcon(QMessageBox.Icon.Warning)
        btn_ok = msg.addButton("Записать NV", QMessageBox.ButtonRole.AcceptRole)
        btn_cancel = msg.addButton("Отмена", QMessageBox.ButtonRole.RejectRole)
        msg.setDefaultButton(btn_cancel)
        msg.exec()

        if msg.clickedButton() != btn_ok:
            return

        part_arg = ",".join(found_parts)
        file_arg = ",".join(found_files)

        self.queue.clear()
        self.current_queue_type = "nv_restore"
        self.current_active_part = found_parts[0]

        sub_args = ["w", part_arg, file_arg]
        if self.chk_preloader.isChecked() and self.edit_preloader.text().strip():
            sub_args.extend(["--preloader", self.edit_preloader.text().strip()])
        if self.chk_da.isChecked() and self.edit_da.text().strip():
            sub_args.extend(["--loader", self.edit_da.text().strip()])
        if self.chk_force.isChecked():
            sub_args.append("--crash")
        if self.chk_debug.isChecked():
            sub_args.append("--debugmode")

        exec_bin, full_args = self._build_cli_invocation(sub_args)

        self.txt_log.appendPlainText(
            f"\n[NV GUARD] Инициализация восстановления калибровок сети...\n"
            f"[NV GUARD] Разделы: {', '.join(found_parts)}\n"
            "⏳ Ожидание подключения устройства...\n"
            "👉 Подключите телефон полностью выключенным с зажатыми кнопками громкости (Vol+ и Vol-).\n"
        )

        self.set_execution_lock(True)
        self.scanner_bar.start_scanning("NV Restore: Ожидание подключения телефона...")
        self.process.setWorkingDirectory(APP_DIR)
        self.process.start(exec_bin, full_args)

    def start_install_queue(self):
        self.queue.clear()
        self.current_queue_type = "install"
        is_frozen = getattr(sys, 'frozen', False)

        if not is_frozen and not self.status_flags["python"]:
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

        if not self.status_flags["usbdk"] and os.path.exists(USBDK_MSI):
            self.queue.append({
                "title": "Установка UsbDk (Ожидание закрытия окна)",
                "cmd": "msiexec.exe",
                "args": ["/i", USBDK_MSI]
            })

        if not self.status_flags["libusb"] and os.path.exists(LIBUSB_EXE):
            self.queue.append({
                "title": "Установка LibUSB-Win32 (Ожидание закрытия окна)",
                "cmd": LIBUSB_EXE,
                "args": []
            })

        if not self.queue:
            self.log("[СИСТЕМА] Все компоненты уже установлены!")
            return

        self.set_execution_lock(True)
        self.run_next_queue_task()

    def start_uninstall_queue(self):
        is_frozen = getattr(sys, 'frozen', False)
        desc_text = (
            "Будет выполнено удаление драйверов UsbDk и LibUSB-Win32 для проверки с чистого листа.\n\n"
            "После удаления появится запрос на перезагрузку ПК. Начать?"
            if is_frozen else
            "Будет выполнена полная очистка окружения:\n\n"
            "1. Зачистка модулей из requirements.txt\n"
            "2. Очистка кэша pip\n"
            "3. Удаление драйвера UsbDk\n"
            "4. Удаление драйвера LibUSB-Win32\n\n"
            "После удаления появится запрос на перезагрузку ПК. Начать?"
        )

        msg = QMessageBox(self)
        msg.setWindowTitle("Деинсталляция и сброс")
        msg.setText(desc_text)
        msg.setIcon(QMessageBox.Icon.Warning)
        btn_yes = msg.addButton("Да", QMessageBox.ButtonRole.YesRole)
        btn_no = msg.addButton("Нет", QMessageBox.ButtonRole.NoRole)
        msg.setDefaultButton(btn_no)
        msg.exec()

        if msg.clickedButton() != btn_yes:
            return

        self.queue.clear()
        self.current_queue_type = "uninstall"

        if not is_frozen:
            safe_pkgs = get_cleanable_requirements()
            if safe_pkgs:
                self.queue.append({
                    "title": f"Удаление пакетов MTK ({len(safe_pkgs)} шт.)",
                    "cmd": sys.executable,
                    "args": ["-m", "pip", "uninstall", "-y"] + safe_pkgs
                })
            self.queue.append({
                "title": "Зачистка криптографии и USB библиотек",
                "cmd": sys.executable,
                "args": ["-m", "pip", "uninstall", "-y", "pycryptodomex", "pycryptodome", "pyusb", "colorama", "capstone", "pyserial"]
            })
            self.queue.append({
                "title": "Очистка кэша pip",
                "cmd": sys.executable,
                "args": ["-m", "pip", "cache", "purge"]
            })

        if self.is_usbdk_installed():
            if os.path.exists(USBDK_MSI):
                self.queue.append({
                    "title": "Деинсталляция UsbDk",
                    "cmd": "msiexec.exe",
                    "args": ["/x", USBDK_MSI, "/passive", "/norestart"]
                })
            else:
                entry = get_uninstall_info("usbdk")
                if entry and "{" in entry[1]:
                    guid = entry[1][entry[1].find("{"):entry[1].find("}")+1]
                    self.queue.append({
                        "title": "Деинсталляция UsbDk (GUID)",
                        "cmd": "msiexec.exe",
                        "args": ["/x", guid, "/passive", "/norestart"]
                    })

        libusb_uninst = get_libusb_uninstaller()
        if libusb_uninst and os.path.exists(libusb_uninst):
            self.queue.append({
                "title": "Деинсталляция LibUSB-Win32",
                "cmd": libusb_uninst,
                "args": ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]
            })

        self.set_execution_lock(True)
        self.run_next_queue_task()

    def run_next_queue_task(self):
        if not self.queue:
            self.set_execution_lock(False)
            self.scanner_bar.set_idle("Очередь задач завершена")
            task_type = self.current_queue_type
            self.current_queue_type = None

            action_desc = "Деинсталляция завершена" if task_type == "uninstall" else "Установка завершена"
            msg = QMessageBox(self)
            msg.setWindowTitle("Перезагрузка Windows")
            msg.setText(
                f"{action_desc}!\n\n"
                "Для применения изменений драйверов в ядре Windows рекомендуется выполнить перезагрузку.\n\n"
                "Перезагрузить компьютер сейчас?"
            )
            msg.setIcon(QMessageBox.Icon.Question)
            btn_reboot = msg.addButton("Да (Перезагрузить)", QMessageBox.ButtonRole.YesRole)
            btn_later = msg.addButton("Нет (Позже)", QMessageBox.ButtonRole.NoRole)
            msg.setDefaultButton(btn_reboot)
            msg.exec()

            if msg.clickedButton() == btn_reboot:
                self.log("[СИСТЕМА] Запуск перезагрузки Windows...")
                reboot_windows_system()
            else:
                self.run_full_diagnostics()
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

    def install_usbdk(self):
        if not os.path.exists(USBDK_MSI):
            QMessageBox.critical(self, "Ошибка", f"Файл не найден:\n{USBDK_MSI}")
            return
        self.queue.clear()
        self.current_queue_type = "install"
        self.queue.append({
            "title": "Установка UsbDk",
            "cmd": "msiexec.exe",
            "args": ["/i", USBDK_MSI]
        })
        self.set_execution_lock(True)
        self.run_next_queue_task()

    def install_libusb(self):
        if not os.path.exists(LIBUSB_EXE):
            QMessageBox.critical(self, "Ошибка", f"Файл не найден:\n{LIBUSB_EXE}")
            return
        self.queue.clear()
        self.current_queue_type = "install"
        self.queue.append({
            "title": "Установка LibUSB-Win32",
            "cmd": LIBUSB_EXE,
            "args": []
        })
        self.set_execution_lock(True)
        self.run_next_queue_task()

    def prompt_dump_destination_dialog(self):
        op = self.combo_op.currentText()
        is_single_dump = ("Дамп раздела (r)" in op)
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
        btn_cancel = msg.addButton("Отмена", QMessageBox.ButtonRole.RejectRole)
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
        self.update_command_preview()

    def on_partition_changed(self):
        part = self._eff_part() or "boot"
        self.custom_dump_path = os.path.join(APP_DIR, f"{part}.bin")
        self.lbl_dump_dest.setText(f"Сохранение: Текущая папка ({part}.bin)")
        self.update_command_preview()

    def on_operation_changed(self):
        op = self.combo_op.currentText()
        is_single_dump = ("Дамп раздела (r)" in op)
        is_full_dump = ("Полный дамп" in op)
        is_write = ("Запись раздела" in op)
        is_erase = ("Стирание раздела" in op)
        is_chain_op = (is_single_dump or is_erase)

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
        op = self.combo_op.currentText()
        part = self._eff_part() or "boot"
        filename = self.edit_file.text().strip()

        args = []
        if "printgpt" in op:
            args.append("printgpt")
        elif "Дамп раздела" in op:
            if self.chk_chain.isChecked():
                selected = []
                for cb in [self.combo_chain_1, self.combo_chain_2, self.combo_chain_3]:
                    val = cb.currentText().strip()
                    if val and val != "(пусто)" and val not in selected:
                        selected.append(val)
                part_arg = ",".join(selected) if selected else part
                save_dir = self.custom_dump_path if (self.custom_dump_path and os.path.isdir(self.custom_dump_path)) else APP_DIR
                files = [os.path.join(save_dir, f"{p}.bin") for p in (selected if selected else [part])]
                file_arg = ",".join(files)
                args.extend(["r", part_arg, file_arg])
            else:
                target_path = self.custom_dump_path if self.custom_dump_path else os.path.join(APP_DIR, f"{part}.bin")
                args.extend(["r", part, f'"{target_path}"' if " " in target_path else target_path])
        elif "Полный дамп" in op:
            target_path = self.custom_dump_path if self.custom_dump_path else os.path.join(APP_DIR, "full_dump.bin")
            args.extend(["rf", f'"{target_path}"' if " " in target_path else target_path])
        elif "Запись раздела" in op:
            target_img = filename if filename else f"{part}.bin"
            args.extend(["w", part, f'"{target_img}"' if " " in target_img else target_img])
        elif "Стирание раздела" in op:
            if self.chk_chain.isChecked():
                selected = []
                for cb in [self.combo_chain_1, self.combo_chain_2, self.combo_chain_3]:
                    val = cb.currentText().strip()
                    if val and val != "(пусто)" and val not in selected:
                        selected.append(val)
                chain_str = ",".join(selected) if selected else part
                args.extend(["e", chain_str])
            else:
                args.extend(["e", part])
        elif "Разблокировка" in op:
            args.extend(["da", "seccfg", "unlock"])
        elif "Блокировка" in op:
            args.extend(["da", "seccfg", "lock"])
        elif "reset" in op:
            args.append("reset")

        if self.chk_preloader.isChecked() and self.edit_preloader.text().strip():
            args.extend(["--preloader", f'"{self.edit_preloader.text().strip()}"'])

        if self.chk_da.isChecked() and self.edit_da.text().strip():
            args.extend(["--loader", f'"{self.edit_da.text().strip()}"'])

        if self.chk_force.isChecked():
            args.append("--crash")

        if self.chk_debug.isChecked():
            args.append("--debugmode")


        cmd_str = f"python mtk.py {' '.join(args)}"
        self.edit_preview.setText(cmd_str)

    def toggle_preloader(self, checked):
        self.edit_preloader.setEnabled(checked)
        self.btn_browse_preloader.setEnabled(checked)
        self.update_command_preview()

    def toggle_da(self, checked):
        self.edit_da.setEnabled(checked)
        self.btn_browse_da.setEnabled(checked)
        self.update_command_preview()

    def browse_preloader(self):
        path, _ = QFileDialog.getOpenFileName(self, "Выберите Preloader", APP_DIR, "Preloader (*.bin);;All Files (*.*)")
        if path:
            self.edit_preloader.setText(path)

    def browse_da(self):
        path, _ = QFileDialog.getOpenFileName(self, "Выберите DA", APP_DIR, "DA (*.bin);;All Files (*.*)")
        if path:
            self.edit_da.setText(path)

    def browse_payload_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Выберите образ для прошивки", APP_DIR, "Raw Image (*.img *.bin);;All Files (*.*)")
        if path:
            self.edit_file.setText(path)

    def execute_command(self):
        op = self.combo_op.currentText()
        is_write = ("Запись раздела" in op)
        is_erase = ("Стирание раздела" in op)

        if is_write or is_erase:
            affected_nv = []
            if is_erase and self.chk_chain.isChecked():
                for cb in [self.combo_chain_1, self.combo_chain_2, self.combo_chain_3]:
                    val = cb.currentText().strip().lower()
                    if val in NV_CRITICAL_PARTITIONS:
                        affected_nv.append(val)
            else:
                current_p = self.combo_part.currentText().strip().lower()
                if current_p in NV_CRITICAL_PARTITIONS:
                    affected_nv.append(current_p)

            if affected_nv:
                msg = QMessageBox(self)
                msg.setWindowTitle("Предупреждение о защите сети")
                msg.setText(
                    f"Внимание: в выбранной операции обнаружены критические разделы сети "
                    f"({', '.join(set(affected_nv))}).\n\n"
                    "Стирание или некорректная запись этих данных могут привести к потере IMEI, "
                    "MAC-адресов и невозможности подключения к сотовой сети.\n\n"
                    "Рекомендуется предварительно нажать «Бэкап сети (NV)».\n\n"
                    "Вы уверены, что хотите продолжить выполнение?"
                )
                msg.setIcon(QMessageBox.Icon.Warning)
                btn_continue = msg.addButton("Продолжить", QMessageBox.ButtonRole.AcceptRole)
                btn_cancel = msg.addButton("Отмена", QMessageBox.ButtonRole.RejectRole)
                msg.setDefaultButton(btn_cancel)
                msg.exec()

                if msg.clickedButton() != btn_continue:
                    return

        if ("Дамп раздела" in op or "Полный дамп" in op) and not self.custom_dump_path:
            if not self.prompt_dump_destination_dialog():
                return

        cmd_line = self.edit_preview.text().strip()
        import shlex
        try:
            tokens = [t.strip('"') for t in shlex.split(cmd_line, posix=False)]
        except Exception:
            tokens = cmd_line.split(" ")

        if len(tokens) < 2:
            return

        self.stdout_buffer = ""
        self.current_active_part = self.combo_part.currentText().strip()
        mtk_args = tokens[2:]

        exec_bin, full_args = self._build_cli_invocation(mtk_args)

        self.txt_log.appendPlainText(
            f"\n[EXEC] Запуск MTK: {' '.join(mtk_args)}\n"
            "⏳ Ожидание подключения устройства...\n"
            "👉 Подключите телефон полностью выключенным с зажатыми кнопками громкости (Vol+ и Vol-).\n"
        )

        self.set_execution_lock(True)
        self.scanner_bar.start_scanning("Ожидание подключения устройства в BROM...")
        self.process.setWorkingDirectory(APP_DIR)
        self.process.start(exec_bin, full_args)

    def stop_process(self):
        if self.process.state() == QProcess.ProcessState.Running:
            self.process.kill()
        self.queue.clear()
        self.current_queue_type = None
        self.set_execution_lock(False)
        self.scanner_bar.set_idle("Процесс остановлен пользователем")
        self.txt_log.appendPlainText("\n[STOP] Процесс прерван пользователем.\n")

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

    def process_finished(self, exit_code, exit_status):
        self.btn_stop.setEnabled(False)
        self.txt_log.appendPlainText(f"\n[DONE] Процесс завершен (код: {exit_code})\n")

        if self.stdout_buffer:
            self.parse_gpt_partitions(self.stdout_buffer)
            self.detect_soc_model(self.stdout_buffer)
            self.stdout_buffer = ""

        if self.current_queue_type == "nv_backup":
            self.current_queue_type = None
            self.set_execution_lock(False)
            saved_files = []
            if self.current_backup_dir and os.path.exists(self.current_backup_dir):
                saved_files = [
                    f for f in os.listdir(self.current_backup_dir)
                    if f.endswith(".bin") and os.path.getsize(os.path.join(self.current_backup_dir, f)) > 0
                ]

            if exit_code == 0 and len(saved_files) >= 4:
                self.scanner_bar.set_idle(f"Бэкап NV завершён ({len(saved_files)} файлов)")
                play_success_tone()
                QMessageBox.information(
                    self, "NV Guard",
                    f"Калибровки сети успешно сохранены ({len(saved_files)} разделов) в папку:\n{self.current_backup_dir}"
                )
                try:
                    os.startfile(self.current_backup_dir)
                except Exception:
                    pass
            else:
                self.scanner_bar.set_idle("Ошибка при создании бэкапа NV")
                QMessageBox.warning(
                    self, "NV Guard",
                    f"Бэкап не завершён (сохранено файлов: {len(saved_files)}, код: {exit_code}).\n"
                    "Проверьте вывод терминала на наличие ошибок."
                )
            self.run_full_diagnostics()
            return

        if self.current_queue_type == "nv_restore":
            self.current_queue_type = None
            self.set_execution_lock(False)
            self.scanner_bar.set_idle("Восстановление NV завершено")
            play_success_tone()
            if exit_code == 0:
                QMessageBox.information(
                    self, "NV Guard",
                    "Калибровки сети успешно восстановлены в устройство!"
                )
            else:
                QMessageBox.warning(
                    self, "NV Guard",
                    f"Восстановление завершилось с ошибкой (код: {exit_code}).\n"
                    "Проверьте вывод терминала."
                )
            self.run_full_diagnostics()
            return

        if self.current_queue_type:
            self.run_next_queue_task()
            return

        self.scanner_bar.set_idle(f"Готов к работе (последний код: {exit_code})")
        play_success_tone()
        self.set_execution_lock(False)
        self.run_full_diagnostics()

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
        self.lbl_soc_dot.setStyleSheet("color: #34d399; font-size: 13px;")
        self.lbl_soc_val.setStyleSheet("color: #34d399; font-size: 12px; font-weight: 700;")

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

    def apply_pills_theme(self):
        style = """
            QMainWindow, QWidget {
                background-color: #0e1015;
                color: #f1f5f9;
                font-family: 'Segoe UI', Tahoma, sans-serif;
            }
            #cleanScroll {
                background-color: transparent;
                border: none;
            }
            #portBadge {
                background-color: #131720;
                border: 1px solid #222938;
                border-radius: 16px;
            }
            QGroupBox {
                border: 1px solid #1e2330;
                border-radius: 14px;
                margin-top: 10px;
                font-weight: 700;
                padding-top: 14px;
                background-color: #131720;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 14px;
                padding: 0 6px;
                color: #3b82f6;
            }
            #socBar {
                background-color: #131720;
                border: 1px solid #1f2533;
                border-radius: 8px;
            }
            QLineEdit, QComboBox {
                combobox-popup: 0;
                background-color: #0a0c10;
                border: 1px solid #222836;
                border-radius: 10px;
                padding: 5px 10px;
                color: #f8fafc;
                selection-background-color: #2563eb;
            }
            QLineEdit:focus, QComboBox:focus {
                border-color: #3b82f6;
            }
            QComboBox QFrame {
                background: transparent;
                border: none;
            }
            QComboBox QAbstractItemView {
                background-color: #141821;
                border: 1px solid #3b82f6;
                border-radius: 8px;
                padding: 4px;
                color: #f8fafc;
                selection-background-color: #2563eb;
                selection-color: #ffffff;
                outline: none;
            }
            QPlainTextEdit {
                background-color: #090a0e;
                border: 1px solid #1c202b;
                border-radius: 12px;
                color: #cbd5e1;
                padding: 10px;
            }
            QCheckBox {
                spacing: 8px;
            }
            QCheckBox::indicator {
                width: 16px;
                height: 16px;
                border-radius: 4px;
                border: 1px solid #3b82f6;
                background-color: #0a0c10;
            }
            QCheckBox::indicator:checked {
                background-color: #2563eb;
            }
        """
        self.setStyleSheet(style)


if __name__ == "__main__":
    setup_windows_app_id()
    app = QApplication(sys.argv)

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
        from auth_guard import check_instant_whitelist, AuthGateDialog
    except Exception as e:
        QMessageBox.critical(None, "MTKClient Pro",
                             f"Модуль защиты доступа не загружен:\n{e}\n\nПрограмма будет закрыта.")
        sys.exit(1)

    is_wl, init_res = check_instant_whitelist()
    if not is_wl:
        auth_dlg = AuthGateDialog(icon_path=ICON_FILE, initial_res=init_res)
        if auth_dlg.exec() != AuthGateDialog.DialogCode.Accepted:
            sys.exit(0)

    window = MTKToolWindow()
    window.show()
    sys.exit(app.exec())
