import os
import sys
import re
import math
import shutil
import datetime
import subprocess
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QComboBox, QLineEdit, QFileDialog, QPlainTextEdit, QGroupBox,
    QCheckBox, QMessageBox, QSplitter, QFrame, QScrollArea, QListView
)
from PyQt6.QtCore import (
    Qt, QProcess, QTimer, QVariantAnimation, QEasingCurve, QRectF
)
from PyQt6.QtGui import (
    QFont, QTextCursor, QPainter, QColor, QPen, QBrush,
    QLinearGradient, QSyntaxHighlighter, QTextCharFormat
)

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
    for folder in (RES_DIR, APP_DIR, r"C:\platform-tools", r"C:\adb"):
        cand = os.path.join(folder, filename)
        if os.path.exists(cand):
            return cand
    in_path = shutil.which(filename)
    if in_path:
        return in_path
    return os.path.join(APP_DIR, filename)


def strip_ansi_codes(text):
    return re.sub(r'\x1b\[[0-9;]*[a-zA-Z]', '', text)


def lerp_color(c1: QColor, c2: QColor, t: float) -> QColor:
    t = max(0.0, min(1.0, t))
    return QColor(
        int(c1.red() + (c2.red() - c1.red()) * t),
        int(c1.green() + (c2.green() - c1.green()) * t),
        int(c1.blue() + (c2.blue() - c1.blue()) * t),
        int(c1.alpha() + (c2.alpha() - c1.alpha()) * t)
    )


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
        res = subprocess.run(["sc", "query", "UsbDk"], capture_output=True, text=True,
                             timeout=4, creationflags=CREATE_NO_WINDOW)
        out = (res.stdout or "") + (res.stderr or "")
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
    def __init__(self, parent=None, accent_hex="#38bdf8"):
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
    """Анимированная полоса прогресса и лазерного сканирования USB (60 FPS)"""
    def __init__(self, accent_hex="#f97316", parent=None):
        super().__init__(parent)
        self.setFixedHeight(22)
        self.accent_color = QColor(accent_hex)
        self.mode = "idle"
        self.phase = 0.0
        self.target_progress = 0.0
        self.display_progress = 0.0
        self.status_label = "Готов к работе"

        self.timer = QTimer(self)
        self.timer.setInterval(16)
        self.timer.timeout.connect(self._on_tick)

    def start_scanning(self, text="Сканирование шины USB..."):
        self.mode = "scan"
        self.status_label = text
        self.display_progress = 0.0
        self.target_progress = 0.0
        if not self.timer.isActive():
            self.timer.start()
        self.update()

    def set_progress(self, percent: float, text="Выполнение операции"):
        self.mode = "progress"
        self.target_progress = max(0.0, min(100.0, percent))
        self.status_label = f"{text}: {self.target_progress:.1f}%"
        if not self.timer.isActive():
            self.timer.start()
        self.update()

    def set_idle(self, text="Готов к работе"):
        self.mode = "idle"
        self.status_label = text
        self.timer.stop()
        self.update()

    def _on_tick(self):
        self.phase += 0.065
        if self.mode == "progress":
            diff = self.target_progress - self.display_progress
            self.display_progress += diff * 0.25
            if abs(diff) < 0.05:
                self.display_progress = self.target_progress
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()

        track_rect = QRectF(1, 1, w - 2, h - 2)
        painter.setPen(QPen(QColor("#262934"), 1))
        painter.setBrush(QColor("#0d0f14"))
        painter.drawRoundedRect(track_rect, 9, 9)

        if self.mode == "scan":
            pos = (math.sin(self.phase) + 1.0) / 2.0
            beam_w = max(90.0, w * 0.28)
            x = pos * (w - beam_w)
            grad = QLinearGradient(x, 0, x + beam_w, 0)
            c_trans = QColor(self.accent_color)
            c_trans.setAlpha(0)
            c_mid = QColor(self.accent_color)
            c_mid.setAlpha(210)
            grad.setColorAt(0.0, c_trans)
            grad.setColorAt(0.5, c_mid)
            grad.setColorAt(1.0, c_trans)

            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(grad)
            painter.drawRoundedRect(QRectF(2, 2, w - 4, h - 4), 8, 8)

        elif self.mode == "progress":
            fill_w = max(0.0, (w - 4) * (self.display_progress / 100.0))
            if fill_w > 2:
                grad = QLinearGradient(0, 0, fill_w, 0)
                grad.setColorAt(0.0, self.accent_color.darker(125))
                grad.setColorAt(1.0, self.accent_color.lighter(115))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(grad)
                painter.drawRoundedRect(QRectF(2, 2, fill_w, h - 4), 8, 8)

        painter.setPen(QColor("#f8fafc") if self.mode != "idle" else QColor("#64748b"))
        font = QFont("Segoe UI", 8, QFont.Weight.Bold)
        painter.setFont(font)
        painter.drawText(track_rect, Qt.AlignmentFlag.AlignCenter, self.status_label)


class AnimatedPillButton(QPushButton):
    """Кнопка с плавной 60fps интерполяцией свечения и физикой нажатия"""
    PALETTES = {
        "primary":      ("#1d4ed8", "#2563eb", "#3b82f6", "#60a5fa", "#ffffff"),
        "secondary":    ("#1b1f29", "#252b3b", "#2e3646", "#3b82f6", "#e2e8f0"),
        "danger":       ("#7f1d1d", "#991b1b", "#b91c1c", "#f87171", "#fecaca"),
        "danger_act":   ("#b91c1c", "#dc2626", "#ef4444", "#fca5a5", "#ffffff"),
        "success":      ("#15803d", "#16a34a", "#22c55e", "#4ade80", "#ffffff"),
        "locked":       ("#15171e", "#181b22", "#7f1d1d", "#991b1b", "#ef4444"),
        "running":      ("#1e3a8a", "#1d4ed8", "#3b82f6", "#93c5fd", "#bfdbfe"),
        "muted":        ("#14171f", "#181b24", "#222734", "#2e3446", "#64748b"),
        "nv_backup":    ("#0c4a6e", "#0369a1", "#0284c7", "#38bdf8", "#e0f2fe"),
        "nv_restore":   ("#064e3b", "#047857", "#059669", "#34d399", "#d1fae5"),
        "fb_primary":   ("#c2410c", "#ea580c", "#f97316", "#fb923c", "#ffffff"),
        "fb_sec":       ("#221b17", "#2e231c", "#3d2d22", "#f97316", "#fed7aa"),
        "spft_primary": ("#6d28d9", "#7c3aed", "#8b5cf6", "#a78bfa", "#ffffff"),
        "spft_sec":     ("#1d1829", "#282038", "#362b4c", "#8b5cf6", "#ddd6fe"),
        "nav_blue":     ("#1d4ed8", "#2563eb", "#3b82f6", "#93c5fd", "#ffffff"),
        "nav_orange":   ("#c2410c", "#ea580c", "#f97316", "#fdba74", "#ffffff"),
        "nav_spft":     ("#6d28d9", "#7c3aed", "#8b5cf6", "#c4b5fd", "#ffffff"),
        "nav_idle":     ("#161922", "#1e222d", "#282e3d", "#475569", "#94a3b8"),
    }

    def __init__(self, text="", role="secondary", parent=None):
        super().__init__(text, parent)
        self.role = role
        self._hover_t = 0.0
        self._press_t = 0.0
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self.anim = QVariantAnimation(self)
        self.anim.setDuration(180)
        self.anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.anim.valueChanged.connect(self._on_anim)

    def set_role(self, role: str):
        if self.role != role:
            self.role = role
            self.update()

    def _on_anim(self, val):
        self._hover_t = float(val)
        self.update()

    def enterEvent(self, event):
        if self.isEnabled():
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

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_t = 1.0
            self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        self._press_t = 0.0
        self.update()
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        w, h = self.width(), self.height()
        pad = 1.5 + (self._press_t * 1.2)
        rect = QRectF(pad, pad, w - pad * 2, h - pad * 2)
        radius = min(rect.height() / 2.0, 18.0)

        if not self.isEnabled() and self.role not in ("locked", "running", "muted"):
            bg = QColor("#14161c")
            border = QColor("#1f232d")
            fg = QColor("#475569")
        else:
            pal = self.PALETTES.get(self.role, self.PALETTES["secondary"])
            bg_idle = QColor(pal[0])
            bg_hover = QColor(pal[1])
            bd_idle = QColor(pal[2])
            bd_hover = QColor(pal[3])
            fg = QColor(pal[4])

            t = self._hover_t if self.isEnabled() else 0.0
            bg = lerp_color(bg_idle, bg_hover, t)
            border = lerp_color(bd_idle, bd_hover, t)

        grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        grad.setColorAt(0.0, bg.lighter(114))
        grad.setColorAt(1.0, bg.darker(108))

        painter.setBrush(QBrush(grad))
        pen = QPen(border, 1.3 if self._hover_t > 0.1 else 1.0)
        if self.role == "locked":
            pen.setStyle(Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.drawRoundedRect(rect, radius, radius)

        painter.setPen(fg)
        font = self.font()
        font.setFamily("Segoe UI")
        font.setBold(True)
        if font.pointSize() <= 0:
            font.setPixelSize(12)
        painter.setFont(font)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self.text())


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


class FastbootPillCard(QFrame):
    """Анимированная карточка статуса Fastboot с оранжевым неоновым свечением"""
    def __init__(self, title, subtitle):
        super().__init__()
        self.setMinimumHeight(130)
        self._hover_t = 0.0
        self._is_connected = False

        self.anim = QVariantAnimation(self)
        self.anim.setDuration(220)
        self.anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.anim.valueChanged.connect(self._on_anim)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 12, 10, 12)
        layout.setSpacing(4)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.lbl_title = QLabel(title)
        self.lbl_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_title.setStyleSheet("font-size: 13px; font-weight: 700; color: #f8fafc; background: transparent;")

        self.lbl_sub = QLabel(subtitle)
        self.lbl_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_sub.setStyleSheet("font-size: 11px; color: #94a3b8; background: transparent;")

        self.lbl_circle = QLabel("✖")
        self.lbl_circle.setFixedSize(50, 50)
        self.lbl_circle.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.lbl_status_text = QLabel("Не обнаружен")
        self.lbl_status_text.setAlignment(Qt.AlignmentFlag.AlignCenter)

        layout.addWidget(self.lbl_title)
        layout.addWidget(self.lbl_sub)
        layout.addSpacing(6)
        layout.addWidget(self.lbl_circle, alignment=Qt.AlignmentFlag.AlignCenter)
        layout.addSpacing(4)
        layout.addWidget(self.lbl_status_text, alignment=Qt.AlignmentFlag.AlignCenter)

        self.set_disconnected()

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

    def set_connected(self, text):
        self._is_connected = True
        self.lbl_circle.setText("✔")
        self.lbl_circle.setStyleSheet("""
            background-color: rgba(249, 115, 22, 0.18);
            border: 2px solid #f97316;
            border-radius: 25px;
            color: #fb923c;
            font-size: 22px;
            font-weight: bold;
        """)
        self.lbl_status_text.setText(text)
        self.lbl_status_text.setStyleSheet("color: #fb923c; font-size: 12px; font-weight: 700; background: transparent;")
        self.update()

    def set_disconnected(self):
        self._is_connected = False
        self.lbl_circle.setText("✖")
        self.lbl_circle.setStyleSheet("""
            background-color: rgba(239, 68, 68, 0.14);
            border: 2px solid #ef4444;
            border-radius: 25px;
            color: #f87171;
            font-size: 19px;
            font-weight: bold;
        """)
        self.lbl_status_text.setText("Не обнаружен")
        self.lbl_status_text.setStyleSheet("color: #f87171; font-size: 12px; font-weight: 700; background: transparent;")
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(1.5, 1.5, self.width() - 3, self.height() - 3)

        bg_top = lerp_color(QColor("#1c1714"), QColor("#261d17"), self._hover_t)
        bg_bot = QColor("#14110f")
        grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        grad.setColorAt(0.0, bg_top)
        grad.setColorAt(1.0, bg_bot)

        accent = QColor("#f97316") if self._is_connected else QColor("#ea580c")
        border_col = lerp_color(QColor("#33251a"), accent, self._hover_t)

        painter.setBrush(grad)
        painter.setPen(QPen(border_col, 1.4 if self._hover_t > 0.1 else 1.0))
        painter.drawRoundedRect(rect, 16, 16)


class FastbootCenterWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.process = QProcess(self)
        self.process.readyReadStandardOutput.connect(self.handle_stdout)
        self.process.readyReadStandardError.connect(self.handle_stderr)
        self.process.finished.connect(self.process_finished)
        self.process.errorOccurred.connect(self.process_error)

        self.current_serial = None
        self.fb_queue = []
        self.fb_total_steps = 0
        self.fb_current_part = ""

        self.init_ui()
        self.apply_orange_theme()
        self.check_device(manual=False)

    def find_fastboot_binary(self):
        return locate_resource("fastboot.exe")

    def find_adb_binary(self):
        return locate_resource("adb.exe")

    def init_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(10)

        # 1. ДАШБОРД СТАТУСА
        dash_box = QGroupBox("Состояние Fastboot соединения")
        dash_layout = QVBoxLayout(dash_box)
        dash_layout.setContentsMargins(12, 12, 12, 10)
        dash_layout.setSpacing(8)

        cards_row = QHBoxLayout()
        cards_row.setSpacing(10)

        self.card_device = FastbootPillCard("Устройство", "Fastboot режим")
        self.card_lock = FastbootPillCard("Загрузчик", "Статус блокировки")
        self.card_slot = FastbootPillCard("Слот A/B", "Активный слот")
        self.card_mode = FastbootPillCard("Режим", "Bootloader / FastbootD")

        cards_row.addWidget(self.card_device)
        cards_row.addWidget(self.card_lock)
        cards_row.addWidget(self.card_slot)
        cards_row.addWidget(self.card_mode)
        dash_layout.addLayout(cards_row)

        actions_bar = QHBoxLayout()
        actions_bar.setSpacing(8)

        self.btn_check_dev = AnimatedPillButton("🔄 Найти устройство", role="fb_primary")
        self.btn_check_dev.setFixedHeight(32)
        self.btn_check_dev.clicked.connect(lambda: self.check_device(manual=True))
        actions_bar.addWidget(self.btn_check_dev)

        self.btn_getvar_all = AnimatedPillButton("Параметры (getvar all)", role="fb_sec")
        self.btn_getvar_all.setFixedHeight(32)
        self.btn_getvar_all.clicked.connect(lambda: self.run_fastboot_cmd(["getvar", "all"]))
        actions_bar.addWidget(self.btn_getvar_all)

        self.btn_reboot_sys = AnimatedPillButton("В систему", role="fb_sec")
        self.btn_reboot_sys.setFixedHeight(32)
        self.btn_reboot_sys.clicked.connect(lambda: self.run_fastboot_cmd(["reboot"]))
        actions_bar.addWidget(self.btn_reboot_sys)

        self.btn_reboot_rec = AnimatedPillButton("В Recovery", role="fb_sec")
        self.btn_reboot_rec.setFixedHeight(32)
        self.btn_reboot_rec.clicked.connect(lambda: self.run_fastboot_cmd(["reboot", "recovery"]))
        actions_bar.addWidget(self.btn_reboot_rec)

        self.btn_reboot_fbd = AnimatedPillButton("В FastbootD", role="fb_sec")
        self.btn_reboot_fbd.setFixedHeight(32)
        self.btn_reboot_fbd.clicked.connect(lambda: self.run_fastboot_cmd(["reboot", "fastboot"]))
        actions_bar.addWidget(self.btn_reboot_fbd)

        self.btn_reboot_bl = AnimatedPillButton("В Bootloader", role="fb_sec")
        self.btn_reboot_bl.setFixedHeight(32)
        self.btn_reboot_bl.clicked.connect(lambda: self.run_fastboot_cmd(["reboot", "bootloader"]))
        actions_bar.addWidget(self.btn_reboot_bl)

        actions_bar.addStretch()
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

        # XIAOMI FLASH (.BAT) + ОБХОД CRC И МИШУРЫ
        mi_box = QGroupBox("Прошивка Xiaomi (.bat скрипты)")
        mi_layout = QVBoxLayout(mi_box)
        mi_layout.setSpacing(8)

        mi_path_row = QHBoxLayout()
        self.edit_mi_bat = QLineEdit()
        self.edit_mi_bat.setPlaceholderText("Выберите flash_all.bat / flash_all_except_storage.bat")
        self.btn_browse_bat = AnimatedPillButton("Выбрать .bat...", role="fb_sec")
        self.btn_browse_bat.setFixedSize(115, 30)
        self.btn_browse_bat.clicked.connect(self.browse_xiaomi_bat)
        mi_path_row.addWidget(self.edit_mi_bat, stretch=1)
        mi_path_row.addWidget(self.btn_browse_bat)
        mi_layout.addLayout(mi_path_row)

        self.chk_bypass_xiaomi_crc = QCheckBox(
            "🛡️ Обход CRC и мишуры Xiaomi (Шить только разделы без crclist / sparsecrclist)"
        )
        self.chk_bypass_xiaomi_crc.setChecked(True)
        self.chk_bypass_xiaomi_crc.setStyleSheet("color: #34d399; font-weight: 700; font-size: 11px;")
        mi_layout.addWidget(self.chk_bypass_xiaomi_crc)

        self.btn_run_xiaomi = AnimatedPillButton("🚀 Запустить прошивку Xiaomi", role="fb_primary")
        self.btn_run_xiaomi.setFixedHeight(38)
        self.btn_run_xiaomi.clicked.connect(self.execute_xiaomi_script)
        mi_layout.addWidget(self.btn_run_xiaomi)
        left_layout.addWidget(mi_box)

        # СЕРВИСНАЯ ПРОШИВКА РАЗДЕЛОВ
        flash_box = QGroupBox("Сервисная прошивка разделов")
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
        self.combo_slot.setFixedWidth(80)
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
        self.btn_browse_img = AnimatedPillButton("Обзор...", role="fb_sec")
        self.btn_browse_img.setFixedSize(85, 30)
        self.btn_browse_img.clicked.connect(self.browse_partition_img)
        img_row.addWidget(self.edit_img, stretch=1)
        img_row.addWidget(self.btn_browse_img)
        flash_layout.addLayout(img_row)

        opts_row = QHBoxLayout()
        self.chk_verity = QCheckBox("Отключить проверку Verity (--disable-verity)")
        self.chk_verity.setStyleSheet("color: #fb923c; font-weight: 600; font-size: 11px;")
        opts_row.addWidget(self.chk_verity)
        opts_row.addStretch()
        flash_layout.addLayout(opts_row)

        self.btn_flash_part = AnimatedPillButton("⚡ Прошить выбранный раздел", role="fb_primary")
        self.btn_flash_part.setFixedHeight(38)
        self.btn_flash_part.clicked.connect(self.execute_partition_flash)
        flash_layout.addWidget(self.btn_flash_part)
        left_layout.addWidget(flash_box)

        # ПЕРЕКЛЮЧЕНИЕ СЛОТА
        slot_box = QGroupBox("Переключение слота A/B")
        slot_layout = QHBoxLayout(slot_box)
        self.btn_slot_a = AnimatedPillButton("Активировать слот A", role="fb_sec")
        self.btn_slot_a.setFixedHeight(32)
        self.btn_slot_a.clicked.connect(lambda: self.run_fastboot_cmd(["--set-active=a"]))
        self.btn_slot_b = AnimatedPillButton("Активировать слот B", role="fb_sec")
        self.btn_slot_b.setFixedHeight(32)
        self.btn_slot_b.clicked.connect(lambda: self.run_fastboot_cmd(["--set-active=b"]))
        slot_layout.addWidget(self.btn_slot_a)
        slot_layout.addWidget(self.btn_slot_b)
        left_layout.addWidget(slot_box)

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
        scroll_area.setWidget(content_widget)

        # ТЕРМИНАЛ FASTBOOT + ВЫБОР КОНСОЛИ (FASTBOOT / ADB)
        right_panel = QWidget()
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(6, 0, 0, 0)
        right_layout.setSpacing(6)

        log_top_row = QHBoxLayout()
        lbl_console = QLabel("Терминал Fastboot / ADB")
        lbl_console.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))

        self.btn_stop = AnimatedPillButton("Остановить", role="danger")
        self.btn_stop.setFixedSize(95, 28)
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self.stop_process)

        self.btn_save_log = AnimatedPillButton("💾 Сохранить", role="fb_sec")
        self.btn_save_log.setFixedSize(105, 28)
        self.btn_save_log.clicked.connect(lambda: save_log_to_file(self, self.txt_log.toPlainText(), "fastboot_log"))

        self.btn_clear_log = AnimatedPillButton("Очистить", role="fb_sec")
        self.btn_clear_log.setFixedSize(90, 28)
        self.btn_clear_log.clicked.connect(lambda: self.txt_log.clear())

        log_top_row.addWidget(lbl_console)
        log_top_row.addStretch()
        log_top_row.addWidget(self.btn_stop)
        log_top_row.addWidget(self.btn_save_log)
        log_top_row.addWidget(self.btn_clear_log)
        right_layout.addLayout(log_top_row)

        self.scanner_bar = CyberScannerBar(accent_hex="#f97316")
        right_layout.addWidget(self.scanner_bar)

        self.txt_log = QPlainTextEdit()
        self.txt_log.setReadOnly(True)
        self.txt_log.setFont(QFont("Consolas", 10))
        self.highlighter = LogSyntaxHighlighter(self.txt_log.document(), accent_hex="#fb923c")
        right_layout.addWidget(self.txt_log)

        console_bar = QFrame()
        console_bar.setObjectName("fbConsoleFrame")
        console_layout = QHBoxLayout(console_bar)
        console_layout.setContentsMargins(8, 6, 8, 6)
        console_layout.setSpacing(8)

        self.combo_cli_mode = NoWheelComboBox()
        self.combo_cli_mode.addItems(["fastboot >", "adb >"])
        self.combo_cli_mode.setFixedWidth(115)
        self.combo_cli_mode.setStyleSheet("""
            QComboBox {
                background-color: #241a14;
                border: 1px solid #f97316;
                border-radius: 10px;
                color: #fb923c;
                font-family: 'Consolas';
                font-size: 13px;
                font-weight: 700;
                padding: 4px 8px;
            }
        """)
        self.combo_cli_mode.currentIndexChanged.connect(self.on_cli_mode_changed)

        self.edit_console_input = QLineEdit()
        self.edit_console_input.setPlaceholderText("Свободный ввод Fastboot (например: oem device-info, erase frp, getvar all) + Enter")
        self.edit_console_input.setFont(QFont("Consolas", 10))
        self.edit_console_input.returnPressed.connect(self.execute_custom_console_cmd)

        self.btn_send_cmd = AnimatedPillButton("Выполнить ▶", role="fb_primary")
        self.btn_send_cmd.setFixedSize(115, 30)
        self.btn_send_cmd.clicked.connect(self.execute_custom_console_cmd)

        console_layout.addWidget(self.combo_cli_mode)
        console_layout.addWidget(self.edit_console_input, stretch=1)
        console_layout.addWidget(self.btn_send_cmd)
        right_layout.addWidget(console_bar)

        splitter.addWidget(scroll_area)
        splitter.addWidget(right_panel)
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 6)
        main_layout.addWidget(splitter)

    def on_cli_mode_changed(self, idx: int):
        if idx == 0:
            self.edit_console_input.setPlaceholderText(
                "Свободный ввод Fastboot (например: oem device-info, erase frp, getvar all) + Enter"
            )
        else:
            self.edit_console_input.setPlaceholderText(
                "Свободный ввод ADB (например: devices, reboot bootloader, reboot recovery) + Enter"
            )

    def execute_custom_console_cmd(self):
        raw_cmd = self.edit_console_input.text().strip()
        if not raw_cmd:
            return
        if self.process.state() == QProcess.ProcessState.Running:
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

        selected_mode = "adb" if self.combo_cli_mode.currentIndex() == 1 else "fastboot"
        first = tokens[0].lower()

        if first in ("adb", "adb.exe"):
            selected_mode = "adb"
            args = tokens[1:]
        elif first in ("fastboot", "fastboot.exe"):
            selected_mode = "fastboot"
            args = tokens[1:]
        else:
            args = tokens

        self.fb_queue.clear()
        if selected_mode == "adb":
            bin_path = self.find_adb_binary()
            if not os.path.exists(bin_path):
                self.log(f"[ОШИБКА] Файл adb.exe не найден по пути: {bin_path}")
                return
            self.log(f"\n[ADB] {bin_path} {' '.join(args)}")
            self.set_busy(True)
            self.scanner_bar.start_scanning(f"ADB: {' '.join(args[:2])}...")
            self.process.start(bin_path, args)
        else:
            self.run_fastboot_cmd(args)

    def check_device(self, manual=False):
        fb_path = self.find_fastboot_binary()
        if not os.path.exists(fb_path):
            self.card_device.set_disconnected()
            if manual:
                self.log(f"[ОШИБКА] Файл fastboot.exe не найден ({fb_path})!\n"
                         "Запустите python upgrade_to_v2.py — он автоматически скачает fastboot.exe и adb.exe в папку.")
            return

        try:
            res = subprocess.run(
                [fb_path, "devices"],
                capture_output=True, text=True, timeout=3,
                creationflags=CREATE_NO_WINDOW
            )
            out_all = (res.stdout + "\n" + res.stderr).strip()
            lines = [ln.strip() for ln in out_all.splitlines() if ln.strip()]
            if lines:
                parts = lines[0].split()
                serial = parts[0]
                if self.current_serial != serial or manual:
                    self.log(f"[FASTBOOT] Устройство обнаружено: {serial} ({os.path.basename(fb_path)})")
                self.current_serial = serial
                self.card_device.set_connected(f"В сети: {serial}")
                self.scanner_bar.set_idle(f"Fastboot подключен: {serial}")
                self.probe_device_vars()
            else:
                if self.current_serial is not None or manual:
                    self.log("[FASTBOOT] Устройство в режиме Fastboot не обнаружено.")
                self.current_serial = None
                self.card_device.set_disconnected()
                self.card_lock.set_disconnected()
                self.card_slot.set_disconnected()
                self.card_mode.set_disconnected()
                self.scanner_bar.set_idle("Ожидание Fastboot устройства")
        except Exception as e:
            if manual:
                self.log(f"[ОШИБКА] Не удалось опросить fastboot: {e}")
            self.current_serial = None
            self.card_device.set_disconnected()

    def probe_device_vars(self):
        fb_path = self.find_fastboot_binary()
        try:
            res = subprocess.run(
                [fb_path, "getvar", "current-slot"],
                capture_output=True, text=True, timeout=2,
                creationflags=CREATE_NO_WINDOW
            )
            out = res.stderr + res.stdout
            m = re.search(r"current-slot:\s*([a-zA-Z0-9]+)", out)
            if m:
                self.card_slot.set_connected(f"Слот {m.group(1).upper()}")
            else:
                self.card_slot.set_connected("Один слот")

            res = subprocess.run(
                [fb_path, "getvar", "unlocked"],
                capture_output=True, text=True, timeout=2,
                creationflags=CREATE_NO_WINDOW
            )
            out = res.stderr + res.stdout
            if "unlocked: yes" in out.lower():
                self.card_lock.set_connected("Разблокирован")
            elif "unlocked: no" in out.lower():
                self.card_lock.set_disconnected()

            res = subprocess.run(
                [fb_path, "getvar", "is-userspace"],
                capture_output=True, text=True, timeout=2,
                creationflags=CREATE_NO_WINDOW
            )
            out = res.stderr + res.stdout
            if "is-userspace: yes" in out.lower():
                self.card_mode.set_connected("FastbootD")
            else:
                self.card_mode.set_connected("Bootloader")
        except Exception:
            pass

    def run_fastboot_cmd(self, args):
        fb_path = self.find_fastboot_binary()
        if not os.path.exists(fb_path):
            self.log(f"[ОШИБКА] Файл fastboot.exe не найден по пути: {fb_path}\n"
                     "Запустите python upgrade_to_v2.py для автозагрузки fastboot.exe и adb.exe.")
            return

        self.fb_queue.clear()
        if args and args[0] == "flash":
            # пропускаем флаги (--slot=a, --disable-verity...), берём имя раздела
            real = [a for a in args[1:] if not a.startswith("-")]
            self.fb_current_part = real[0] if real else args[0]
        else:
            self.fb_current_part = args[0] if args else ""
        cmd = [fb_path] + args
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

    def parse_clean_xiaomi_bat(self, bat_path: str):
        """Разбирает .bat скрипт Xiaomi и возвращает только чистые команды разделов без crclist / sparsecrclist / getvar"""
        bat_dir = os.path.dirname(os.path.abspath(bat_path))
        clean_tasks = []
        skipped_bloat = []

        with open(bat_path, "r", encoding="utf-8", errors="ignore") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line or line.startswith("::") or line.lower().startswith("rem ") or line.startswith("@echo"):
                    continue

                if "fastboot" not in line.lower():
                    continue

                cmd_part = line.split("||")[0].split("&&")[0].split("|")[0].strip()
                cmd_part = re.sub(r"%~dp0\\?", bat_dir.replace("\\", "/") + "/", cmd_part, flags=re.IGNORECASE)
                cmd_part = re.sub(r"%\*", "", cmd_part).strip()

                import shlex
                try:
                    tokens = [t.strip('"') for t in shlex.split(cmd_part, posix=False)]
                except Exception:
                    tokens = cmd_part.split()

                fb_idx = -1
                for i, t in enumerate(tokens):
                    if "fastboot" in t.lower():
                        fb_idx = i
                        break
                if fb_idx == -1 or fb_idx + 1 >= len(tokens):
                    continue

                fb_args = tokens[fb_idx + 1:]
                action = fb_args[0].lower()

                if action == "getvar":
                    skipped_bloat.append(" ".join(fb_args))
                    continue

                if action == "flash" and len(fb_args) >= 2:
                    target_part = fb_args[1].lower()
                    if target_part in ("crclist", "sparsecrclist"):
                        skipped_bloat.append(f"flash {target_part} (Xiaomi CRC Check)")
                        continue
                    if len(fb_args) >= 3:
                        img_p = os.path.normpath(fb_args[2])
                        fb_args[2] = img_p
                    clean_tasks.append((f"Запись [{fb_args[1]}]", fb_args))

                elif action in ("erase", "set_active", "reboot") or action.startswith("--set-active"):
                    label = f"Очистка [{fb_args[1]}]" if action == "erase" and len(fb_args) > 1 else f"Команда {action}"
                    clean_tasks.append((label, fb_args))
                elif action == "oem":
                    skipped_bloat.append(" ".join(fb_args))
                    continue

        return clean_tasks, skipped_bloat

    def execute_xiaomi_script(self):
        fb_path = self.find_fastboot_binary()
        if not os.path.exists(fb_path):
            QMessageBox.critical(self, "Ошибка", f"Не найден fastboot.exe:\n{fb_path}")
            return

        bat_path = self.edit_mi_bat.text().strip()
        if not os.path.exists(bat_path):
            QMessageBox.critical(self, "Ошибка", "Указанный .bat файл не найден!")
            return

        bat_dir = os.path.dirname(os.path.abspath(bat_path))

        if self.chk_bypass_xiaomi_crc.isChecked():
            clean_tasks, skipped = self.parse_clean_xiaomi_bat(bat_path)
            if not clean_tasks:
                QMessageBox.warning(self, "Xiaomi Runner", "В выбранном .bat файле не найдено команд прошивки разделов.")
                return

            self.log(f"\n[XIAOMI] Прямая прошивка по скрипту: {os.path.basename(bat_path)}")
            if skipped:
                self.log(f"[XIAOMI] 🛡️ Пропущено проверок и CRC-мишуры Xiaomi: {len(skipped)} шт. ({', '.join(skipped[:4])}...)")
            self.log(f"[XIAOMI] Всего чистых операций с разделами: {len(clean_tasks)}\n")

            self.fb_queue = list(clean_tasks)
            self.fb_total_steps = len(clean_tasks)
            self.set_busy(True)
            self.run_next_fb_queue_step()
            return

        if "flash_all_lock" in os.path.basename(bat_path).lower():
            msg = QMessageBox(self)
            msg.setWindowTitle("Внимание: Блокировка загрузчика!")
            msg.setIcon(QMessageBox.Icon.Warning)
            msg.setText(
                "Вы выбрали скрипт с блокировкой загрузчика (flash_all_lock)!\n"
                "Продолжить выполнение?"
            )
            btn_yes = msg.addButton("Продолжить", QMessageBox.ButtonRole.AcceptRole)
            msg.addButton("Отмена", QMessageBox.ButtonRole.RejectRole)
            msg.setDefaultButton(msg.buttons()[-1])
            msg.exec()
            if msg.clickedButton() != btn_yes:
                return

        self.fb_queue.clear()
        self.log(f"\n[XIAOMI] Запуск стандартного скрипта: {bat_path}\n")
        self.set_busy(True)
        self.scanner_bar.start_scanning("Прошивка Xiaomi Batch (.bat)...")
        self.process.setWorkingDirectory(bat_dir)
        self.process.start("cmd.exe", ["/c", bat_path])

    def run_next_fb_queue_step(self):
        if not self.fb_queue:
            self.set_busy(False)
            self.scanner_bar.set_idle("Прошивка Xiaomi успешно завершена!")
            self.log("\n[DONE] Все разделы прошивки Xiaomi успешно записаны! ✔\n")
            QMessageBox.information(self, "Xiaomi Fastboot", "Прошивка всех разделов успешно завершена!")
            self.check_device(manual=False)
            return

        step_idx = self.fb_total_steps - len(self.fb_queue) + 1
        label, fb_args = self.fb_queue.pop(0)
        self.fb_current_part = fb_args[1] if len(fb_args) > 1 else fb_args[0]

        pct = ((step_idx - 1) / max(1, self.fb_total_steps)) * 100.0
        self.scanner_bar.set_progress(pct, f"[{step_idx}/{self.fb_total_steps}] {label}")
        self.log(f"▶ [{step_idx}/{self.fb_total_steps}] fastboot {' '.join(fb_args)}")

        fb_bin = self.find_fastboot_binary()
        self.process.setWorkingDirectory(APP_DIR)
        self.process.start(fb_bin, fb_args)

    def browse_partition_img(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Выберите образ", "", "Partition Images (*.img *.bin);;All Files (*.*)"
        )
        if path:
            self.edit_img.setText(path)

    def execute_partition_flash(self):
        part = self.combo_part.currentText().strip()
        img = self.edit_img.text().strip()
        if not part:
            QMessageBox.critical(self, "Ошибка", "Не указан раздел для прошивки!")
            return
        if not os.path.exists(img):
            QMessageBox.critical(self, "Ошибка", "Файл образа не найден!")
            return

        args = ["flash"]

        # Слот A/B. Если имя раздела уже содержит _a/_b — слот не навязываем
        # (fastboot сам поймёт точное имя). Иначе, при выборе a/b, добавляем
        # --slot, и fastboot сам допишет суффикс к boot/vendor_boot/dtbo и т.п.
        slot = self.combo_slot.currentText().strip().lower()
        has_explicit_slot = part.lower().endswith(("_a", "_b"))
        if slot in ("a", "b") and not has_explicit_slot:
            args.append(f"--slot={slot}")

        if self.chk_verity.isChecked() and "vbmeta" in part.lower():
            args.extend(["--disable-verity", "--disable-verification"])

        args.extend([part, img])
        self.run_fastboot_cmd(args)

    def stop_process(self):
        self.fb_queue.clear()
        if self.process.state() == QProcess.ProcessState.Running:
            self.process.kill()
        self.set_busy(False)
        self.log("\n[STOP] Процесс принудительно остановлен.\n")
        self.scanner_bar.set_idle("Остановлено пользователем")

    def process_error(self, error):
        self.fb_queue.clear()
        self.set_busy(False)
        self.scanner_bar.set_idle("Ошибка запуска процесса")
        self.log(f"\n[ОШИБКА] Не удалось запустить процесс Fastboot/ADB (код: {error}). Проверьте наличие fastboot.exe.\n")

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
        data = strip_ansi_codes(raw)
        self._parse_sparse_progress(data)
        append_smart_log(self.txt_log, data)

    def handle_stderr(self):
        raw = self.process.readAllStandardError().data().decode("utf-8", errors="replace")
        data = strip_ansi_codes(raw)
        self._parse_sparse_progress(data)
        append_smart_log(self.txt_log, data)

    def process_finished(self, exit_code, exit_status):
        if self.fb_queue:
            if exit_code != 0:
                self.fb_queue.clear()
                self.set_busy(False)
                self.log(f"\n[ОШИБКА] Остановка очереди Fastboot (код ошибки: {exit_code})\n")
                self.scanner_bar.set_idle(f"Ошибка на разделе [{self.fb_current_part}]")
                return
            self.run_next_fb_queue_step()
            return

        self.set_busy(False)
        self.log(f"\n[DONE] Команда завершена (код: {exit_code})\n")
        self.scanner_bar.set_idle(f"Завершено (код: {exit_code})")
        self.check_device(manual=False)

    def set_busy(self, is_busy):
        self.btn_run_xiaomi.setEnabled(not is_busy)
        self.btn_flash_part.setEnabled(not is_busy)
        self.btn_check_dev.setEnabled(not is_busy)
        self.btn_getvar_all.setEnabled(not is_busy)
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

    def apply_orange_theme(self):
        style = """
            QGroupBox {
                border: 1px solid #2a221b;
                border-radius: 14px;
                margin-top: 10px;
                font-weight: 700;
                padding-top: 14px;
                background-color: #161311;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 14px;
                padding: 0 6px;
                color: #f97316;
            }
            #fbConsoleFrame {
                background-color: #14110f;
                border: 1px solid #33251a;
                border-radius: 12px;
            }
            QLineEdit, QComboBox {
                combobox-popup: 0;
                background-color: #0d0b0a;
                border: 1px solid #2d241c;
                border-radius: 10px;
                padding: 5px 10px;
                color: #f8fafc;
                selection-background-color: #ea580c;
            }
            QLineEdit:focus, QComboBox:focus {
                border-color: #f97316;
            }
            QComboBox QFrame {
                background: transparent;
                border: none;
            }
            QComboBox QAbstractItemView {
                background-color: #171513;
                border: 1px solid #f97316;
                border-radius: 8px;
                padding: 4px;
                color: #f8fafc;
                selection-background-color: #ea580c;
                selection-color: #ffffff;
                outline: none;
            }
            QPlainTextEdit {
                background-color: #090a0d;
                border: 1px solid #282019;
                border-radius: 12px;
                color: #fed7aa;
                padding: 10px;
            }
        """
        self.setStyleSheet(style)
