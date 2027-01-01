import os
import sys
import re
import math
from pathlib import Path
import datetime
import subprocess
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QComboBox, QLineEdit, QFileDialog, QPlainTextEdit, QGroupBox,
    QMessageBox, QSplitter, QFrame, QScrollArea, QListView
)
from PyQt6.QtCore import (
    Qt, QProcess, QTimer, QRectF, pyqtSignal
)
from PyQt6.QtGui import (
    QFont, QTextCursor, QPainter, QColor,
    QLinearGradient, QSyntaxHighlighter, QTextCharFormat
)

from pro_ui import Button, StatusCard, LogView, label, MINT, ACCENT
from pro3.graphics import motion
from pro3.panels import notice
from pro3.work import Task, Interrupted
from pro3 import xiaomi

CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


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
    # Never resolve an executable from a firmware folder or an unknown PATH.
    return os.path.join(RES_DIR, filename)

def strip_ansi_codes(text):
    return re.sub(r'\x1b\[[0-9;]*[a-zA-Z]', '', text)


# ---------------------------------------------------------------------------
# Распознавание проблем USB-драйвера в логе mtkclient.
# «Operation not supported or unimplemented on this platform» = LIBUSB_ERROR_NOT_SUPPORTED:
# телефон занят драйвером COM-порта (usb2ser.sys / MediaTek VCOM), а libusb не
# может его открыть, потому что UsbDk не установлен / не запущен (нужен ребут)
# или на устройство не поставлен WinUSB.
# ---------------------------------------------------------------------------
_USB_DRIVER_MARKERS = (
    "Operation not supported or unimplemented on this platform",
    "LIBUSB_ERROR_NOT_SUPPORTED",
    "NoBackendError",
    "No backend available",
    "LIBUSB_ERROR_ACCESS",
    "Access denied (insufficient permissions)",
)

USB_DRIVER_HINT = (
    "\n[СИСТЕМА] ✖ Проблема USB-драйвера: libusb не может открыть телефон.\n"
    "  Телефон сейчас занят драйвером COM-порта (MediaTek VCOM / usb2ser.sys).\n"
    "  👉 1. Установите UsbDk 1.0.22 x64 (кнопка «UsbDk» на вкладке MTK) и ОБЯЗАТЕЛЬНО перезагрузите ПК.\n"
    "  👉 2. Если не помогло — Zadig → Options → List All Devices → «MediaTek PreLoader USB VCOM»\n"
    "        или «MT65xx Preloader» (VID 0E8D) → драйвер WinUSB → Replace Driver.\n"
    "        Устройство видно всего пару секунд после подключения — ловите момент.\n"
    "  👉 3. Если стоит фильтр LibUSB-Win32 на этом устройстве — снимите его (конфликтует с UsbDk).\n"
    "  ℹ️  Окно «Невозможно загрузить драйвер usb2ser.sys» (Целостность памяти) для mtkclient\n"
    "      не важно — этот драйвер ему не нужен.\n"
)

_usb_hint_last = {}


def usb_driver_hint(text: str, owner=None):
    """Возвращает текст подсказки, если в выводе есть ошибка USB-драйвера.
    Для одного владельца (виджета) — не чаще раза в 2 минуты, чтобы не спамить
    лог (mtkclient повторяет эту ошибку на каждой попытке)."""
    if not text or not any(m in text for m in _USB_DRIVER_MARKERS):
        return None
    import time as _t
    key = id(owner)
    now = _t.monotonic()
    if now - _usb_hint_last.get(key, -1e9) < 120:
        return None
    _usb_hint_last[key] = now
    return USB_DRIVER_HINT


def usbdk_service_running():
    """True/False — запущена ли служба UsbDk; None — не удалось проверить.
    После установки UsbDk без перезагрузки служба часто не работает — и
    тогда как раз вылезает «Operation not supported»."""
    if sys.platform != "win32":
        return None
    try:
        res = subprocess.run(["sc.exe", "query", "UsbDk"], capture_output=True,
                             timeout=4, creationflags=CREATE_NO_WINDOW)
        # sc.exe uses the OEM code page. The state names and error codes are ASCII.
        out = (res.stdout + res.stderr).decode("ascii", errors="ignore")
        if "RUNNING" in out.upper():
            return True
        if res.returncode == 1060 or "1060" in out:  # служба не существует
            return False
        if "STOPPED" in out.upper():
            return False
        return None
    except Exception:
        return None


_PROG_BAR_RE = re.compile(r"\|[^|]*\|")


def _is_progress_line(s: str) -> bool:
    """Строка-полоса прогресса mtkclient: есть |бар| и проценты."""
    return ("%" in s) and bool(_PROG_BAR_RE.search(s))


def _asl_last_block_text(edit_widget: QPlainTextEdit) -> str:
    cursor = edit_widget.textCursor()
    cursor.movePosition(QTextCursor.MoveOperation.End)
    cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock, QTextCursor.MoveMode.KeepAnchor)
    return cursor.selectedText()


def _asl_replace_last_block(edit_widget: QPlainTextEdit, text: str):
    cursor = edit_widget.textCursor()
    cursor.movePosition(QTextCursor.MoveOperation.End)
    cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock, QTextCursor.MoveMode.KeepAnchor)
    cursor.removeSelectedText()
    cursor.insertText(text)


def _asl_append_block(edit_widget: QPlainTextEdit, text: str):
    cursor = edit_widget.textCursor()
    cursor.movePosition(QTextCursor.MoveOperation.End)
    if edit_widget.document().characterCount() > 1:
        cursor.insertText("\n" + text)
    else:
        cursor.insertText(text)


def append_smart_log(edit_widget: QPlainTextEdit, raw_text: str):
    """Умный лог для прошивки MTK/Fastboot.

    Все транзиентные полосы прогресса (`Done |…| NN%`, `Progress: |…| NN%`)
    схлопываются в ОДНУ живую строку, которая обновляется на месте.
    Постоянные строки (`DaHandler - Writing offset…`, `Wrote … to offset…`,
    `[SPFT]`, `[DONE]` и т.п.) остаются в логе навсегда.
    Когда полоса доходит до 100% и несёт хвост `Wrote …`, живая строка
    заменяется этим подтверждением — так лог не засоряется барами."""
    if not raw_text:
        return

    # Сохранение прокрутки: если пользователь листает вверх колёсиком, НЕ дёргаем
    # лог вниз. Автопрокрутка к низу — только когда он и так был внизу (следит
    # за хвостом). Порог 4px — чтобы «почти внизу» считалось внизу.
    sb = edit_widget.verticalScrollBar()
    following = sb.value() >= sb.maximum() - 4
    prev_val = sb.value()

    # Бьём на сегменты, сохраняя разделители \r (перерисовка) и \n (новая строка).
    tokens = re.split(r"(\r\n|\r|\n)", raw_text)
    segments = [t for t in tokens if t not in ("", "\r", "\n", "\r\n")]

    for seg in segments:
        # Заменять последнюю строку можно, только если она РЕАЛЬНО полоса
        # прогресса (самопроверка: защищает от прямых appendPlainText между вызовами).
        can_replace = _is_progress_line(_asl_last_block_text(edit_widget))

        if _is_progress_line(seg):
            wrote = re.search(r"(Wrote .+?\.)\s*$", seg)
            if wrote:
                # завершение раздела: заменяем живую полосу чистым "Wrote …"
                perm = wrote.group(1)
                if can_replace:
                    _asl_replace_last_block(edit_widget, perm)
                else:
                    _asl_append_block(edit_widget, perm)
            else:
                # обычное обновление полосы — перерисовываем на той же строке
                bar = re.sub(r"\|[^|]{14,}\|", lambda m: m.group(0)[:16] + "|", seg)
                if can_replace:
                    _asl_replace_last_block(edit_widget, bar)
                else:
                    _asl_append_block(edit_widget, bar)
        else:
            # постоянная строка: если сверху висит живая полоса — заменяем её,
            # иначе добавляем новой строкой
            if can_replace:
                _asl_replace_last_block(edit_widget, seg)
            else:
                _asl_append_block(edit_widget, seg)

    # Возвращаем прокрутку: вниз — только если следили за хвостом, иначе
    # оставляем ровно там, куда пользователь отлистал.
    if following:
        sb.setValue(sb.maximum())
    else:
        sb.setValue(prev_val)


class LogSyntaxHighlighter(QSyntaxHighlighter):
    """Автоматическая подсветка синтаксиса в терминале"""
    def __init__(self, parent=None, accent_hex="#ff8246"):
        super().__init__(parent)
        self.rules = []

        def make_fmt(color_hex, bold=False):
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(color_hex))
            if bold:
                fmt.setFontWeight(QFont.Weight.Bold)
            return fmt

        self.rules.append((re.compile(r"\[(EXEC|NV GUARD|GPT|FASTBOOT|ADB|XIAOMI|SPFT|HEALTH|AUTOREBOOT|ОЧЕРЕДЬ|СИСТЕМА)\]"), make_fmt(accent_hex, True)))
        self.rules.append((re.compile(r"(\[DONE\]|OKAY|FINISHED|Successfully|succeeded|✔|100(?:\.0)?%|Normal)", re.IGNORECASE), make_fmt("#34d399", True)))
        self.rules.append((re.compile(r"(\[STOP\]|\[ОШИБКА\]|\[FATAL.*?\]|ERROR|FAILED|FAIL|Urgent|✖)", re.IGNORECASE), make_fmt("#f87171", True)))
        self.rules.append((re.compile(r"(⏳.*|👉.*|▶.*|< waiting for any device >|Warning)"), make_fmt("#fbbf24", True)))
        self.rules.append((re.compile(r"\b0x[0-9a-fA-F]+\b|\b\d+(?:\.\d+)?%"), make_fmt("#c084fc", False)))

    def highlightBlock(self, text):
        for pattern, fmt in self.rules:
            for match in pattern.finditer(text):
                start, end = match.span()
                self.setFormat(start, end - start, fmt)


class CyberScannerBar(QWidget):
    """Draw measured progress only and stop the shimmer while hidden."""
    def __init__(self, accent_hex="#f97316", parent=None):
        super().__init__(parent)
        self.setFixedHeight(28)
        self.accent_color = QColor(accent_hex)
        self.mode = "idle"
        self.phase = 0.0
        self.target_progress = 0.0
        self.display_progress = 0.0
        self.status_label = "Готов к работе"

        self.timer = QTimer(self)
        self.timer.setInterval(32)
        self.timer.timeout.connect(self._on_tick)

    def start_scanning(self, text="Сканирование шины USB..."):
        self.mode = "scan"
        self.status_label = text
        self.display_progress = 0.0
        self.target_progress = 0.0
        self.gx_motion(motion())

    def set_progress(self, percent: float, text="Выполнение операции"):
        self.mode = "progress"
        self.target_progress = max(0.0, min(100.0, percent))
        self.status_label = f"{text}: {self.target_progress:.1f}%"
        self.gx_motion(motion())

    def gx_motion(self, enabled):
        if enabled and self.isVisible() and self.mode != "idle":
            if not self.timer.isActive():
                self.timer.start()
        else:
            self.timer.stop()
            self.display_progress = self.target_progress
        self.setToolTip(self.status_label)
        self.update()

    def hideEvent(self, e):
        self.timer.stop()
        super().hideEvent(e)

    def showEvent(self, e):
        super().showEvent(e)
        self.gx_motion(motion())

    def set_idle(self, text="Готов к работе"):
        self.mode = "idle"
        self.status_label = text
        self.setToolTip(text)
        self.timer.stop()
        self.update()

    def _on_tick(self):
        self.phase += 0.103
        if self.mode == "progress":
            diff = self.target_progress - self.display_progress
            self.display_progress += diff * 0.25
            if abs(diff) < 0.05:
                self.display_progress = self.target_progress
                self.timer.stop()
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()

        # Keep the text above the progress line, including during a scan.
        painter.setPen(QColor("#b8bdc7") if self.mode == "idle" else self.accent_color)
        painter.drawText(QRectF(1, 0, w - 2, h - 6), Qt.AlignmentFlag.AlignVCenter,
                         self.fontMetrics().elidedText(self.status_label, Qt.TextElideMode.ElideRight, w - 4))
        painter.fillRect(0, h - 3, w, 3, QColor("#30333b"))
        if self.mode == "scan":
            pos = (math.sin(self.phase) + 1.0) / 2.0
            x = pos * w
            grad = QLinearGradient(x - w * 0.3, 0, x + w * 0.3, 0)
            grad.setColorAt(0, QColor("#30333b"))
            grad.setColorAt(0.5, self.accent_color)
            grad.setColorAt(1, QColor("#30333b"))
            painter.fillRect(0, h - 3, w, 3, grad)
        elif self.mode == "progress":
            painter.fillRect(0, h - 3, int(w * self.display_progress / 100), 3, self.accent_color)


class NoWheelComboBox(QComboBox):
    """Выпадающий список без случайной прокрутки колёсиком мыши и без DWM-артефактов"""
    def __init__(self, parent=None):
        super().__init__(parent)
        view = QListView(self)
        view.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.setView(view)

    def showPopup(self):
        popup = self.view().window()
        popup.setWindowFlags(
            Qt.WindowType.Popup |
            Qt.WindowType.FramelessWindowHint |
            Qt.WindowType.NoDropShadowWindowHint
        )
        popup.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        super().showPopup()

    def wheelEvent(self, e):
        e.ignore()


def save_log_to_file(parent_widget, log_text: str, prefix: str = "mtk_log"):
    content = log_text.strip()
    if not content:
        QMessageBox.information(parent_widget, "Сохранение лога", "Лог терминала пока пуст.")
        return

    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    default_name = os.path.join(APP_DIR, f"{prefix}_{ts}.txt")
    path, _ = QFileDialog.getSaveFileName(
        parent_widget,
        "Сохранить лог в файл",
        default_name,
        "Текстовый лог (*.txt *.log);;Все файлы (*.*)"
    )
    if path:
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(content + "\n")
            QMessageBox.information(parent_widget, "Сохранение лога", f"Лог успешно сохранён:\n{path}")
        except Exception as e:
            QMessageBox.critical(parent_widget, "Ошибка", f"Не удалось сохранить лог:\n{e}")


class FastbootCenterWidget(QWidget):
    busyChanged = pyqtSignal(bool)
    adbRequested = pyqtSignal(str)
    bootRequested = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.process = QProcess(self)
        self.process.readyReadStandardOutput.connect(self.handle_stdout)
        self.process.readyReadStandardError.connect(self.handle_stderr)
        self.process.finished.connect(self.process_finished)
        self.process.errorOccurred.connect(self.process_error)

        self.current_serial = None
        self._probe = None
        self.fb_queue = []
        self.fb_total_steps = 0
        self.fb_current_part = ""
        self.busy = False
        self.batch = self.stopping = self.writing = False
        self.serial = self.output = ""
        self.prepare_task = None

        self.init_ui()

    def find_fastboot_binary(self):
        return locate_resource("fastboot.exe")

    def init_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(10)

        # 1. ДАШБОРД СТАТУСА
        dash_box = QWidget()
        dash_layout = QVBoxLayout(dash_box)
        dash_layout.setContentsMargins(0, 0, 0, 0)
        dash_layout.setSpacing(12)

        cards_row = QHBoxLayout()
        cards_row.setSpacing(10)

        self.card_device = StatusCard("Устройство", "Fastboot режим")
        self.card_lock = StatusCard("Загрузчик", "Статус блокировки")
        self.card_slot = StatusCard("Слот A/B", "Активный слот")
        self.card_mode = StatusCard("Режим", "Bootloader / FastbootD")

        cards_row.addWidget(self.card_device)
        cards_row.addWidget(self.card_lock)
        cards_row.addWidget(self.card_slot)
        cards_row.addWidget(self.card_mode)
        dash_layout.addLayout(cards_row)

        actions_bar = QHBoxLayout()
        actions_bar.setSpacing(8)

        self.btn_check_dev = Button(" Найти устройство", role="secondary", symbol="scan")
        self.btn_check_dev.setFixedHeight(32)
        self.btn_check_dev.clicked.connect(lambda: self.check_device(manual=True))
        actions_bar.addWidget(self.btn_check_dev)

        self.btn_getvar_all = Button(" Параметры", symbol="info")
        self.btn_getvar_all.setFixedHeight(32)
        self.btn_getvar_all.clicked.connect(lambda: self.run_fastboot_cmd(["getvar", "all"]))
        actions_bar.addWidget(self.btn_getvar_all)
        self.btn_boot = Button(" Загрузчик", symbol="lock")
        self.btn_boot.setToolTip("Состояние, слоты, разделы, Unlock и Lock через штатный Fastboot")
        self.btn_boot.setFixedHeight(32)
        self.btn_boot.clicked.connect(lambda: self.bootRequested.emit("info"))
        actions_bar.addWidget(self.btn_boot)

        self.btn_reboot_sys = Button("В систему", role="secondary")
        self.btn_reboot_sys.setFixedHeight(32)
        self.btn_reboot_sys.clicked.connect(lambda: self.run_fastboot_cmd(["reboot"]))
        actions_bar.addWidget(self.btn_reboot_sys)

        self.btn_reboot_rec = Button("В Recovery", role="secondary")
        self.btn_reboot_rec.setFixedHeight(32)
        self.btn_reboot_rec.clicked.connect(lambda: self.run_fastboot_cmd(["reboot", "recovery"]))
        actions_bar.addWidget(self.btn_reboot_rec)

        self.btn_reboot_fbd = Button("В FastbootD", role="secondary")
        self.btn_reboot_fbd.setFixedHeight(32)
        self.btn_reboot_fbd.clicked.connect(lambda: self.run_fastboot_cmd(["reboot", "fastboot"]))
        actions_bar.addWidget(self.btn_reboot_fbd)

        self.btn_reboot_bl = Button("В Bootloader", role="secondary")
        self.btn_reboot_bl.setFixedHeight(32)
        self.btn_reboot_bl.clicked.connect(lambda: self.run_fastboot_cmd(["reboot", "bootloader"]))
        actions_bar.addWidget(self.btn_reboot_bl)

        actions_bar.insertStretch(3)
        dash_layout.addLayout(actions_bar)
        main_layout.addWidget(dash_box)

        # 2. СПЛИТТЕР
        splitter = QSplitter(Qt.Orientation.Horizontal)

        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        scroll_area.setObjectName("cleanScroll")
        scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        content_widget = QWidget()
        left_layout = QVBoxLayout(content_widget)
        left_layout.setContentsMargins(0, 0, 8, 0)
        left_layout.setSpacing(10)

        # A factory script is a source of a validated plan, never a command shell.
        mi_box = QGroupBox("Прошивка Xiaomi")
        mi_layout = QVBoxLayout(mi_box)
        mi_layout.setSpacing(8)

        mi_path_row = QHBoxLayout()
        self.edit_mi_bat = QLineEdit()
        self.edit_mi_bat.setPlaceholderText("Заводской flash_all.bat")
        self.btn_browse_bat = Button(" Открыть", symbol="open")
        self.btn_browse_bat.setFixedSize(115, 30)
        self.btn_browse_bat.clicked.connect(self.browse_xiaomi_bat)
        mi_path_row.addWidget(self.edit_mi_bat, stretch=1)
        mi_path_row.addWidget(self.btn_browse_bat)
        mi_layout.addLayout(mi_path_row)

        mi_layout.addWidget(label("Посмотрите список действий без подключения телефона. Перед записью проверим модель и файлы ещё раз.", "muted", True))
        self.btn_run_xiaomi = Button("Проверить и прошить", role="primary", symbol="shield")
        self.btn_run_xiaomi.setFixedHeight(38)
        self.btn_run_xiaomi.clicked.connect(self.execute_xiaomi_script)
        mi_commands = QHBoxLayout()
        self.plan_button = Button(" План", symbol="grid")
        self.plan_button.setToolTip("План операций и проверка образов без обращения к телефону")
        self.plan_button.setFixedHeight(38)
        self.plan_button.clicked.connect(self.preview_xiaomi)
        mi_commands.addWidget(self.plan_button)
        mi_commands.addWidget(self.btn_run_xiaomi, 1)
        mi_layout.addLayout(mi_commands)
        left_layout.addWidget(mi_box)

        # СЕРВИСНАЯ ПРОШИВКА РАЗДЕЛОВ
        flash_box = QGroupBox("Запись раздела")
        flash_layout = QVBoxLayout(flash_box)
        flash_layout.setSpacing(8)

        part_row = QHBoxLayout()
        part_row.addWidget(QLabel("Раздел:"))
        self.combo_part = NoWheelComboBox()
        self.combo_part.setEditable(True)
        self.combo_part.addItems([
            "boot", "init_boot", "recovery", "vbmeta", "vbmeta_system",
            "vendor_boot", "dtbo", "super",
            "boot_a", "boot_b", "init_boot_a", "init_boot_b",
            "vendor_boot_a", "vendor_boot_b", "dtbo_a", "dtbo_b",
            "vbmeta_a", "vbmeta_b"
        ])
        part_row.addWidget(self.combo_part, stretch=1)

        part_row.addWidget(QLabel("Слот:"))
        self.combo_slot = NoWheelComboBox()
        self.combo_slot.addItems(["авто", "a", "b"])
        self.combo_slot.setFixedWidth(92)
        self.combo_slot.setToolTip(
            "Куда писать на A/B-устройстве:\n"
            "авто — активный слот (или как указано в имени раздела);\n"
            "a / b — принудительно в этот слот (fastboot --slot)."
        )
        part_row.addWidget(self.combo_slot)
        flash_layout.addLayout(part_row)

        img_row = QHBoxLayout()
        img_row.addWidget(QLabel("Образ:"))
        self.edit_img = QLineEdit()
        self.edit_img.setPlaceholderText("Файл образа (.img)")
        self.btn_browse_img = Button("Обзор...", role="secondary")
        self.btn_browse_img.setFixedSize(85, 30)
        self.btn_browse_img.clicked.connect(self.browse_partition_img)
        img_row.addWidget(self.edit_img, stretch=1)
        img_row.addWidget(self.btn_browse_img)
        flash_layout.addLayout(img_row)

        flash_layout.addWidget(label("Укажите заводской образ для выбранной модели.", "muted", True))

        self.btn_flash_part = Button(" Записать образ", role="primary", symbol="restore")
        self.btn_flash_part.setFixedHeight(38)
        self.btn_flash_part.clicked.connect(self.execute_partition_flash)
        img_actions = QHBoxLayout()
        self.inspect_button = Button(" Анализ", symbol="inspect")
        self.inspect_button.setToolTip("Проверить формат и контрольную сумму образа")
        self.inspect_button.setFixedHeight(38)
        self.inspect_button.clicked.connect(self.inspect_selected)
        img_actions.addWidget(self.inspect_button)
        img_actions.addWidget(self.btn_flash_part, 1)
        flash_layout.addLayout(img_actions)
        self.edit_img.textChanged.connect(self.review_paths)
        self.edit_mi_bat.textChanged.connect(self.review_paths)
        self.review_paths()
        left_layout.addWidget(flash_box)

        # ПЕРЕКЛЮЧЕНИЕ СЛОТА
        slot_box = QGroupBox("Переключение слота A/B")
        slot_layout = QHBoxLayout(slot_box)
        self.btn_slot_a = Button("Активировать слот A", role="secondary")
        self.btn_slot_a.setFixedHeight(32)
        self.btn_slot_a.clicked.connect(lambda: self.select_slot("a"))
        self.btn_slot_b = Button("Активировать слот B", role="secondary")
        self.btn_slot_b.setFixedHeight(32)
        self.btn_slot_b.clicked.connect(lambda: self.select_slot("b"))
        slot_layout.addWidget(self.btn_slot_a)
        slot_layout.addWidget(self.btn_slot_b)
        left_layout.addWidget(slot_box)

        left_layout.addStretch()
        scroll_area.setWidget(content_widget)

        # Только Fastboot. Команды ADB открываются как черновик в отдельном модуле.
        right_panel = QFrame()
        right_panel.setObjectName("panel")
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(12, 11, 12, 12)
        right_layout.setSpacing(6)

        log_top_row = QHBoxLayout()
        lbl_console = label("Журнал Fastboot", "strong")

        self.btn_stop = Button("Остановить", role="danger")
        self.btn_stop.setFixedHeight(32)
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self.stop_process)

        self.btn_save_log = Button("", symbol="save")
        self.btn_save_log.setAccessibleName("Сохранить журнал")
        self.btn_save_log.setToolTip("Сохранить журнал")
        self.btn_save_log.setFixedSize(33, 32)
        self.btn_save_log.clicked.connect(lambda: save_log_to_file(self, self.txt_log.toPlainText(), "fastboot_log"))

        self.btn_clear_log = Button("", symbol="trash")
        self.btn_clear_log.setAccessibleName("Очистить журнал")
        self.btn_clear_log.setToolTip("Очистить журнал")
        self.btn_clear_log.setFixedSize(33, 32)
        self.btn_clear_log.clicked.connect(lambda: self.txt_log.clear())

        log_top_row.addWidget(lbl_console)
        log_top_row.addStretch()
        log_top_row.addWidget(self.btn_stop)
        log_top_row.addWidget(self.btn_save_log)
        log_top_row.addWidget(self.btn_clear_log)
        right_layout.addLayout(log_top_row)

        self.txt_log = LogView("Подключите телефон в режиме Fastboot и нажмите «Найти устройство».")
        self.txt_log.find_panel(log_top_row, right_layout)
        self.scanner_bar = CyberScannerBar(accent_hex=ACCENT)
        right_layout.addWidget(self.scanner_bar)
        self.highlighter = LogSyntaxHighlighter(self.txt_log.document(), accent_hex=MINT)
        right_layout.addWidget(self.txt_log)

        console_bar = QFrame()
        console_bar.setObjectName("fbConsoleFrame")
        console_layout = QHBoxLayout(console_bar)
        console_layout.setContentsMargins(8, 6, 8, 6)
        console_layout.setSpacing(8)

        self.edit_console_input = QLineEdit()
        self.edit_console_input.setPlaceholderText("Команда Fastboot")
        self.edit_console_input.setObjectName("command")
        self.edit_console_input.returnPressed.connect(self.execute_custom_console_cmd)

        self.btn_send_cmd = Button("", symbol="right")
        self.btn_send_cmd.setAccessibleName("Выполнить команду")
        self.btn_send_cmd.setToolTip("Выполнить команду   ·   Enter")
        self.btn_send_cmd.setFixedSize(36, 32)
        self.btn_send_cmd.clicked.connect(self.execute_custom_console_cmd)

        console_layout.addWidget(label("fastboot ›", "overline"))
        console_layout.addWidget(self.edit_console_input, stretch=1)
        console_layout.addWidget(self.btn_send_cmd)
        right_layout.addWidget(console_bar)

        splitter.addWidget(scroll_area)
        splitter.addWidget(right_panel)
        splitter.setChildrenCollapsible(False)
        splitter.setSizes([545, 700])
        scroll_area.setMinimumWidth(405)
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 6)
        main_layout.addWidget(splitter, 1)

    def review_paths(self, *_):
        script = bool(self.edit_mi_bat.text().strip()) and not self.busy
        image = bool(self.edit_img.text().strip()) and not self.busy
        self.plan_button.setEnabled(script)
        self.btn_run_xiaomi.setEnabled(script)
        self.btn_flash_part.setEnabled(image)
        self.inspect_button.setEnabled(image and hasattr(self.window(), "dispatch_file"))

    def select_slot(self, slot):
        if not self.busy and notice(self, f"Активировать слот {slot.upper()}?",
                                    "После перезагрузки телефон попытается запуститься из указанного слота. "
                                    "Убедитесь, что в нём есть рабочая система.", True, action="Активировать"):
            self.run_fastboot_cmd(["--set-active=" + slot])

    def inspect_selected(self):
        if not self.busy and hasattr(self.window(), "dispatch_file"):
            self.window().dispatch_file(self.edit_img.text().strip(), 6)

    def preview_xiaomi(self):
        if self.busy:
            return
        from pro3.plan_ui import PlanDialog, Row
        from pro3.records import record
        path = self.edit_mi_bat.text().strip()
        self.set_busy(True)
        self.scanner_bar.start_scanning("Проверяем файлы на компьютере…")

        def ready(plan):
            rows = []
            for step in plan.steps:
                name = step.name
                rows.append(Row(name, step.file.name if step.file else "",
                                step.original[2] if step.original else 0,
                                {"erase": "Очистка", "flash": "Запись", "reboot": "Перезагрузка"}[step.operation],
                                step.operation == "erase" or name in xiaomi.DANGEROUS or name.startswith("preloader")))
            self.set_busy(False)
            record(self, 1, "test", "ok", path)
            self.scanner_bar.set_idle("План прочитан   ·   " + plan.product)
            self.log(f"Локальная проверка   ·   {plan.product}   ·   действий {len(rows)}")
            dialog = PlanDialog(self, "План Fastboot", f"Xiaomi   /   {plan.product}   /   {Path(path).name}", rows)
            dialog.exec()
            dialog.deleteLater()

        def failed(exc):
            self.set_busy(False)
            cancel = isinstance(exc, Interrupted)
            record(self, 1, "test", "cancel" if cancel else "failed")
            self.scanner_bar.set_idle("Отменено" if cancel else "Не удалось прочитать план")
            self.log(str(exc))
            if not cancel:
                notice(self,"Проверка Fastboot не пройдена", str(exc))

        self.prepare_task = Task(self, lambda tick: xiaomi.script(path, tick), ready, failed)

    def execute_custom_console_cmd(self):
        raw_cmd = self.edit_console_input.text().strip()
        if not raw_cmd:
            return
        if self.busy or self.process.state() != QProcess.ProcessState.NotRunning:
            QMessageBox.warning(self, "Занято", "Дождитесь завершения текущей команды или нажмите 'Остановить'.")
            return

        self.edit_console_input.clear()
        import shlex
        try:
            tokens = shlex.split(raw_cmd, posix=False)
        except Exception:
            tokens = raw_cmd.split()

        if not tokens:
            return

        first = tokens[0].lower()
        if first in ("adb", "adb.exe"):
            self.adbRequested.emit(raw_cmd[len(tokens[0]):].strip())
            return
        args = tokens[1:] if first in ("fastboot", "fastboot.exe") else tokens
        if args:
            self.fb_queue.clear()
            self.run_fastboot_cmd(args)

    def check_device(self, manual=False):
        if self.busy or self.process.state() != QProcess.ProcessState.NotRunning or self._probe:
            return
        if not os.path.isfile(self.find_fastboot_binary()):
            self._reset_cards()
            self.scanner_bar.set_idle("Файл fastboot.exe не найден")
            return
        self._manual_probe = manual
        self.btn_check_dev.setEnabled(False)
        self.scanner_bar.start_scanning("Поиск устройства Fastboot…")
        self._probe_step("devices")

    def _reset_cards(self):
        self.current_serial = None
        for card in (self.card_device, self.card_lock, self.card_slot, self.card_mode):
            card.set_disconnected()

    def cancel_probe(self):
        process, self._probe = self._probe, None
        if process is not None:
            process.kill()
            self.btn_check_dev.setEnabled(not self.busy)
            self.scanner_bar.set_idle("Поиск остановлен")

    def show_snapshot(self, state):
        self._reset_cards()
        if state is None:
            self.scanner_bar.set_idle("Нажмите «Найти устройство» для проверки")
            return
        self.current_serial = state.serial
        self.card_device.set_connected(state.product or state.serial)
        if state.active:
            self.card_slot.set_connected("Слот " + state.active.upper())
        if state.unlocked is not None:
            self.card_lock.set_connected(state.state)
        if state.userspace is not None:
            self.card_mode.set_connected(state.mode)
        self.scanner_bar.set_idle("Параметры Fastboot прочитаны")

    def _probe_step(self, field):
        # Only the read-only status check is asynchronous. A user command takes priority.
        process = QProcess(self)
        self._probe = process
        timeout = QTimer(process)
        timeout.setSingleShot(True)
        timeout.timeout.connect(process.kill)
        process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)

        def finish(code, *_):
            timeout.stop()
            process.deleteLater()
            if self._probe is not process:
                return
            self._probe = None
            output = bytes(process.readAllStandardOutput()).decode("utf-8", "replace") if code == 0 else ""
            if field == "devices":
                matches = re.findall(r"(?m)^(\S+)\s+fastboot\b", output)
                old = self.current_serial
                self._reset_cards()
                if len(matches) != 1 or not xiaomi.SERIAL.fullmatch(matches[0]):
                    msg = "Устройство Fastboot не найдено" if code == 0 else "Не удалось опросить Fastboot"
                    if len(matches) > 1:
                        msg = "Обнаружено несколько устройств. Оставьте одно."
                    if old or self._manual_probe:
                        self.log("[FASTBOOT] " + msg)
                    self.btn_check_dev.setEnabled(True)
                    self.scanner_bar.set_idle(msg)
                    return
                self.current_serial = matches[0]
                self.card_device.set_connected(self.current_serial)
                if old != self.current_serial or self._manual_probe:
                    self.log(f"[FASTBOOT] Устройство обнаружено: {self.current_serial}")
                self._probe_step("current-slot")
            elif field == "current-slot":
                match = re.search(r"current-slot:\s*([a-zA-Z0-9]+)", output)
                if match:
                    self.card_slot.set_connected("Слот " + match[1].upper())
                self._probe_step("unlocked")
            elif field == "unlocked":
                if "unlocked: yes" in output.lower():
                    self.card_lock.set_connected("Разблокирован")
                elif "unlocked: no" in output.lower():
                    self.card_lock.set_connected("Заблокирован")
                self._probe_step("is-userspace")
            else:
                if "is-userspace: yes" in output.lower():
                    self.card_mode.set_connected("FastbootD")
                elif "is-userspace: no" in output.lower():
                    self.card_mode.set_connected("Bootloader")
                self.btn_check_dev.setEnabled(True)
                self.scanner_bar.set_idle(f"Fastboot подключён · {self.current_serial}")

        process.finished.connect(finish)
        process.errorOccurred.connect(lambda err: finish(-1) if err == QProcess.ProcessError.FailedToStart else None)
        timeout.start(3000 if field == "devices" else 2000)
        process.start(self.find_fastboot_binary(), ["devices"] if field == "devices" else ["-s", self.current_serial,"getvar", field])

    def run_fastboot_cmd(self, args):
        if self.busy or not args:
            return
        # Typed changes go through the same review. Never pass a lock/unlock
        # through a chained command, custom transport, or an OEM variant.
        tokens = [arg.strip("'\"").lower() for arg in args]
        if tokens in (["flashing", "unlock"], ["flashing", "lock"]):
            self.bootRequested.emit(tokens[1])
            return
        if any(re.search(r"(?:^|[\s:_-])(?:unlock|lock|relock)(?:$|[\s:_-])", token)
               and token != "get_unlock_ability" for token in tokens):
            self.log("Для изменения состояния используйте кнопку «Загрузчик». Поддерживаются штатные Unlock и Lock.")
            return
        self.cancel_probe()
        fb_path = self.find_fastboot_binary()
        if not os.path.exists(fb_path):
            self.log(f"Файл fastboot.exe отсутствует в комплекте. Проверьте копию программы. {fb_path}")
            return

        self.fb_queue.clear()
        if args and args[0] == "flash":
            # The slot option can precede the partition.
            real = [a for a in args[1:] if not a.startswith("-")]
            self.fb_current_part = real[0] if real else args[0]
        else:
            self.fb_current_part = args[0] if args else ""
        cmd = [fb_path] + args
        self.writing = any(v in ("flash","erase","update","flashall","format") for v in args)
        self.log(f"\n[EXEC] {' '.join(cmd)}")
        self.set_busy(True)
        self.scanner_bar.start_scanning(f"Fastboot: {' '.join(args[:2])}...")
        self.process.start(cmd[0], cmd[1:])

    def browse_xiaomi_bat(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Выберите скрипт Xiaomi", "", "Xiaomi Scripts (*.bat);;All Files (*.*)"
        )
        if path:
            self.edit_mi_bat.setText(path)

    def execute_xiaomi_script(self):
        path = self.edit_mi_bat.text().strip()
        if not path or not Path(path).is_file():
            notice(self,"Откройте сценарий Xiaomi","Выберите flash_all.bat в каталоге с заводской прошивкой.")
            return
        self._prepare(path=path)

    def _prepare(self, path=None, single=None, slot=""):
        if self.busy:
            return
        executable = self.find_fastboot_binary()
        self.set_busy(True)
        self._preparing = True
        self.scanner_bar.start_scanning("Проверка образов и модели…")
        def check_device(tick):
            plan = xiaomi.script(path,tick) if path else None
            if single:
                single.args()
                xiaomi.inspect_image(single.file,1<<41).verify_crc(tick)
            serial, product = xiaomi.probe(executable,tick,plan)
            return serial,product,plan
        def confirm(value):
            serial,product,plan = value
            steps = plan.steps if plan else (single,)
            text = f"Устройство   {product}   ·   {serial}\n"
            images = [s.name for s in steps if s.operation=="flash"]
            text += f"Образов   {len(images)}\n" + ", ".join(images)
            if slot:
                text += "\nСлот   " + slot.upper()
            if any(s.name in xiaomi.DANGEROUS for s in steps):
                text += "\n\nБудут удалены данные пользователя. Проверьте резервную копию."
            if any(s.operation == "erase" for s in steps):
                text += "\nСценарий включает очистку разделов."
            if any(s.name.startswith("preloader") for s in steps):
                text += "\nСодержится preloader. Сверьте точную ревизию платы."
            text += "\n\nСодержимое выбранных разделов будет заменено."
            details = "\n".join(s.title + ("   ·   " + str(s.file) if s.file else "") for s in steps)
            if not notice(self,"Начать запись через Fastboot?",text,True,details,"Прошить"):
                self._end("Отменено до записи", "cancel")
                return
            self.serial,self.slot = serial,slot
            self.batch = True
            self.fb_total_steps = len(steps)
            self.fb_queue = list(steps)
            self.log("Модель подтверждена   ·   " + product + "   ·   " + serial)
            self.run_next_fb_queue_step()
        def failed(exc):
            self._end("Подготовка отменена" if isinstance(exc,Interrupted) else "Запись не начата",
                      "cancel" if isinstance(exc, Interrupted) else "failed")
            if not isinstance(exc,Interrupted):
                self.log(str(exc))
                notice(self,"Проверка Fastboot не пройдена", str(exc))
        self.prepare_task = Task(self,check_device,confirm,failed)

    def _end(self, message, result="failed"):
        if self.busy:
            from pro3.records import record
            record(self, 1, "write" if self.batch or self.writing or getattr(self, "_preparing", False) else "command",
                   "cancel" if self.stopping and result != "ok" else result)
        self._preparing = False
        self.fb_queue.clear()
        self.batch = self.writing = False
        self.set_busy(False)
        self.log(message)
        self.scanner_bar.set_idle(message)

    def run_next_fb_queue_step(self):
        if self.stopping:
            self._end("Остановлено после текущего действия")
            return
        if not self.fb_queue:
            self._end("Все команды Fastboot подтверждены", "ok")
            return
        i = self.fb_total_steps-len(self.fb_queue)+1
        step = self.fb_queue.pop(0)
        try:
            args = ["-s",self.serial] + (["--slot="+self.slot] if self.slot else []) + step.args()
        except (ValueError,OSError) as exc:
            self._end(str(exc))
            return
        self.fb_current_part = step.name or step.title
        self.output = ""
        self.writing = step.operation in {"flash","erase"}
        phase = f"{i} / {self.fb_total_steps}   ·   {step.title}"
        self.scanner_bar.set_progress((i-1)*100/self.fb_total_steps, phase)
        self.log(phase)
        self.process.setWorkingDirectory(RES_DIR)
        self.process.start(self.find_fastboot_binary(),args)

    def browse_partition_img(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Выберите образ", "", "Partition Images (*.img *.bin);;All Files (*.*)"
        )
        if path:
            self.edit_img.setText(path)

    def execute_partition_flash(self):
        part = self.combo_part.currentText().strip().lower()
        img = Path(self.edit_img.text().strip())
        try:
            if not xiaomi.PART.fullmatch(part) or re.sub("_[ab]$","",part) not in xiaomi.IMG_TARGETS:
                raise ValueError("Раздел не поддерживает одиночную запись в этом режиме.")
            if part in {"preloader","preloader_a","preloader_b"}:
                raise ValueError("Для восстановления preloader используйте проверку BOOT1 в SP Flash Tool.")
            if str(img).startswith("\\\\") or not img.is_file() or img.is_symlink() or img.stat().st_size==0:
                raise ValueError("Выберите непустой локальный образ.")
            img = img.resolve(strict=True)
            step = xiaomi.Step("flash",part,img,xiaomi.stamp(img.stat()))
        except (OSError,ValueError) as exc:
            notice(self, "Проверьте образ", str(exc))
            return
        slot = self.combo_slot.currentText().strip().lower()
        if part.endswith(("_a","_b")) and slot in ("a","b") and part[-1]!=slot:
            notice(self,"Слот не совпадает с именем раздела",part)
            return
        self._prepare(single=step, slot=slot if slot in ("a","b") and not part.endswith(("_a","_b")) else "")

    def stop_process(self):
        if not self.busy:
            return
        self.stopping = True
        self.btn_stop.setEnabled(False)
        if self.prepare_task is not None and self.prepare_task.running:
            self.prepare_task.cancel()
            return
        if self.batch or self.writing:
            self.log("Остановка после текущей команды. Оставьте устройство подключённым.")
            return
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.kill()

    def process_error(self, error):
        if error==QProcess.ProcessError.FailedToStart:
            self._end("Не удалось запустить Fastboot. " + self.process.errorString())
        elif not self.stopping:
            self.output += "\nFAILED   " + self.process.errorString()

    def _parse_sparse_progress(self, text: str):
        m = re.search(r"Sending\s+sparse\s+'([^']+)'\s+(\d+)/(\d+)", text, re.IGNORECASE)
        if m:
            pname = m.group(1)
            cur_chunk = int(m.group(2))
            tot_chunk = max(1, int(m.group(3)))
            pct = (cur_chunk / tot_chunk) * 100.0
            self.scanner_bar.set_progress(pct, f"Запись [{pname}] ({cur_chunk}/{tot_chunk})")
            return

        m_send = re.search(r"Sending\s+'([^']+)'", text, re.IGNORECASE)
        if m_send:
            pname = m_send.group(1)
            self.scanner_bar.start_scanning(f"Отправка раздела [{pname}]...")

        m_write = re.search(r"Writing\s+'([^']+)'", text, re.IGNORECASE)
        if m_write:
            pname = m_write.group(1)
            self.scanner_bar.start_scanning(f"Запись во флеш [{pname}]...")

    def handle_stdout(self):
        raw = self.process.readAllStandardOutput().data().decode("utf-8", errors="replace")
        if not raw:
            return
        data = strip_ansi_codes(raw)
        self.output = (self.output+data)[-65536:]
        self._parse_sparse_progress(data)
        append_smart_log(self.txt_log, data)

    def handle_stderr(self):
        raw = self.process.readAllStandardError().data().decode("utf-8", errors="replace")
        if not raw:
            return
        data = strip_ansi_codes(raw)
        self.output = (self.output+data)[-65536:]
        self._parse_sparse_progress(data)
        append_smart_log(self.txt_log, data)

    def process_finished(self, exit_code, exit_status):
        if not self.busy:
            return
        self.handle_stdout()
        self.handle_stderr()
        failure = (exit_code!=0 or exit_status!=QProcess.ExitStatus.NormalExit or
                   re.search(r"(?i)\bFAILED\b|fastboot: error:",self.output))
        if self.batch and self.writing and not re.search(r"\bOKAY\b",self.output):
            failure=True
        if failure:
            self._end("Остановлено пользователем" if self.stopping and not self.batch else
                      f"Команда не подтверждена   ·   {self.fb_current_part}   ·   код {exit_code}")
            return
        if self.batch:
            self.run_next_fb_queue_step()
            return
        self._end("Команда завершена", "ok")
        self.check_device(manual=False)

    def set_busy(self, is_busy):
        if is_busy:
            self.cancel_probe()
            self.output = ""
            self.stopping = False
        self.busy = is_busy
        self.busyChanged.emit(is_busy)
        for obj in (self.edit_mi_bat,self.btn_browse_bat,self.combo_part,self.combo_slot,
                    self.edit_img,self.btn_browse_img,self.edit_console_input):
            obj.setEnabled(not is_busy)

        self.review_paths()
        self.btn_clear_log.setEnabled(not is_busy)
        self.btn_check_dev.setEnabled(not is_busy)
        self.btn_getvar_all.setEnabled(not is_busy)
        self.btn_boot.setEnabled(not is_busy)
        self.btn_reboot_sys.setEnabled(not is_busy)
        self.btn_reboot_rec.setEnabled(not is_busy)
        self.btn_reboot_fbd.setEnabled(not is_busy)
        self.btn_reboot_bl.setEnabled(not is_busy)
        self.btn_slot_a.setEnabled(not is_busy)
        self.btn_slot_b.setEnabled(not is_busy)
        self.btn_send_cmd.setEnabled(not is_busy)
        self.btn_stop.setEnabled(is_busy)
        self.btn_stop.set_role("danger_act" if is_busy else "danger")

    def log(self, text):
        self.txt_log.appendPlainText(text)
