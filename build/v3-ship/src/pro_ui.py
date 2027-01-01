"""Shared Qt components for GSMXAR Tool."""
import os
import sys

from PyQt6.QtCore import Qt, QSize, QEvent
from PyQt6.QtGui import QColor, QIcon, QPainter, QPalette, QPixmap
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
                             QSizePolicy, QPlainTextEdit, QWidget)

from pro3 import VERSION
from pro3.graphics import BrandMark, ChipScene, set_motion
from PyQt6.QtCore import QSettings
from pathlib import Path
from PyQt6.QtGui import QFont, QFontDatabase, QTextCursor, QTextDocument, QShortcut, QKeySequence
from PyQt6.QtWidgets import QLineEdit
from pro3.skin import THEME as STYLE

ACCENT = "#ff8148"
MINT = "#62dcb0"
ICONS = {
    "home": "M3 3h7v8H3z M14 3h7v5h-7z M3 15h7v6H3z M14 12h7v9h-7z",
    "phone": "M7 2h10q2 0 2 2v16q0 2-2 2H7q-2 0-2-2V4q0-2 2-2z M10 18h4M11 5h2",
    "scan": "M3 9V5q0-2 2-2h4M15 3h4q2 0 2 2v4M21 15v4q0 2-2 2h-4M9 21H5q-2 0-2-2v-4M2 12h20",
    "history": "M3 11a9 9 0 1 1 2 7M3 5v6h6M12 7v5l3 2",
    "android": "M3 17q0-9 9-9t9 9H3zM8 9L5 4M16 9l3-5M8 13h.2M16 13h.2",
    "right": "M5 12h14M13 6l6 6-6 6",
    "up": "M12 20V4m-7 7 7-7 7 7",
    "launch": "M6 18L18 6M7 6h11v11",
    "grid": "M4 3h16v18H4z M4 8h16M4 14h16M10 8v13",
    "chev": "M9 5l7 7-7 7",
    "hash": "M10 3L6 21M18 3l-4 18M4 9h17M3 15h17",
    "report": "M14 3H5v18h14V8zM14 3v5h5M8 17v-2m4 2v-6m4 6v-4",
    "battery": "M2 7h17v10H2zM22 10v4M5 10v4M8 10v4M11 10v4",
    "ram": "M2 5h20v13H2z M6 18v2M10 18v2M14 18v2M18 18v2M6 9v4M10 9v4M14 9v4M18 9v4",
    "drive": "M3 14L6 5h12l3 9v5H3zM3 14h18M16 16.5h2",
    "info": "M3 12a9 9 0 1 0 18 0 9 9 0 1 0-18 0M12 16v-5m0-4v.4",
    "help": "M2 12a10 10 0 1 0 20 0 10 10 0 1 0-20 0M9 9a3 3 0 1 1 4.65 2.5Q12 12.5 12 14M12 17v.2",
    "open": "M2 17V5h7l3 3h8v3 M2 19l4-8h16l-4 8H2z",
    "package": "M3 7l9-5 9 5v10l-9 5-9-5z M3 7l9 5 9-5M12 12v10M8 4.5l9 5",
    "cmd": "M9 9H6a3 3 0 1 1 3-3v12a3 3 0 1 1-3-3h12a3 3 0 1 1-3 3V6a3 3 0 1 1 3 3z",
    "inspect": "M9 21H4V3h10l5 5v2M14 3v6h5M19 16a4 4 0 1 1-8 0 4 4 0 0 1 8 0M18 19l3 3",
    "cube": "M2 7l10-5 10 5v10l-10 5-10-5z M2 7l10 5 10-5M12 12v10",
    "connect": "M5 4h14v9a7 7 0 0 1-14 0zM9 4V1M15 4V1M12 20v3M5 10h14",
    "radio_dot": "M12 9a3 3 0 1 0 .1 0M3 12a9 9 0 1 0 .1 0",
    "keyboard": "M2 5h20v14H2z M5 9h.1m3 0h.1m3 0h.1m3 0h.1m3 0h.1M5 12h.1m3 0h.1m3 0h.1m3 0h.1m3 0h.1M8 15h8",
    "sprd": "M2 12h4l2-7 4 14 3-10 2 6 2-3h3",
    "folder": "M2 6h7l3 3h10v11H2z M2 6V4h8l2 2h8v3",
    "clock": "M12 3a9 9 0 1 0 .1 0M12 7v5l3 2",
    "arrow": "M5 8l7 7 7-7",
    "update": "M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4",
    "spark": "M10 3l2 6 6 2-6 2-2 6-2-6-6-2 6-2z M19 2v5m-2.5-2.5h5M19 16v5m-2.5-2.5h5",
    "search": "M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0zM15 15l6 6",
    "usb": "M12 3v17M9 6l3-3 3 3M5 9v4l7 4M19 8v3l-7 4M4 8h2v2H4zM18 7h2v2h-2zM10 20a2 2 0 1 0 4 0 2 2 0 1 0-4 0",
    "close": "M5 5l14 14M19 5L5 19",
    "filter": "M3 5h18l-7 8v5l-4 2v-7z",
    "trash": "M4 7h16M9 7V4h6v3m-9 0 1 14h10l1-14m-8 3v7m4-7v7",
    "radio": "M10 12a2 2 0 1 1 4 0 2 2 0 1 1-4 0 M7 7a7 7 0 0 0 0 10 M17 7a7 7 0 0 1 0 10 M4 4a11 11 0 0 0 0 16 M20 4a11 11 0 0 1 0 16",
    "file": "M5 3h9l5 5v13H5z M13 3v6h6M9 13h6m-6 4h4",
    "chip": "M5 5h14v14H5z M9 9h6v6H9z M9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3m14-6h3m-3 6h3",
    "bolt": "M13 2L4 14h7l-1 8 10-13h-8z",
    "layers": "M2 7l10-5 10 5-10 5z M2 12l10 5 10-5M2 17l10 5 10-5",
    "check": "M4 13l5 5L20 6",
    "alert": "M12 5v9m0 4v1",
    "minus": "M5 12h14",
    "copy": "M9 9h12v12H9z M15 5V3H3v12h2",
    "refresh": "M3 11a9 9 0 0 1 16-5l2 3m0-6v6h-6M21 13a9 9 0 0 1-16 5l-2-3m0 6v-6h6",
    "shield": "M12 2l9 4v6q-1 7-9 10Q4 19 3 12V6z M8 12l3 3 5-6",
    "qr": "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h3v3h4m-7 4h3m4 0h.1M21 14h.1",
    "telegram": "M2 11l20-8-4 18-7-6-4 3v-4z M7 14L18 7l-7 8",
    "play": "M6 3l14 9-14 9z",
    "stop": "M5 5h14v14H5z",
    "save": "M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4",
    "restore": "M12 16V4m-5 5 5-5 5 5M4 16v4h16v-4",
    "console": "M3 5h18v14H3z M7 9l3 3-3 3m6 0h4",
    "pc": "M2 4h20v13H2z M12 17v4m-5 0h10",
    "settings": "M2 7h3m6 0h11M2 17h11m6 0h3M5 7a3 3 0 1 0 6 0 3 3 0 1 0-6 0m8 10a3 3 0 1 0 6 0 3 3 0 1 0-6 0",
    "lock": "M5 10h14v11H5z M8 10V7a4 4 0 0 1 8 0v3 M12 14v3",
    "unlock": "M5 10h14v11H5z M8 10V7a4 4 0 0 1 8 0 M12 14v3",
    "download": "M12 3v12M7 10l5 5 5-5M4 16v4h16v-4",
    "power": "M12 2v10M6.5 5a9 9 0 1 0 11 0",
}


def create_application(argv):
    # Select the Windows rasterizer before Qt initializes its font database.
    # Keep explicit platform choices (notably offscreen) and child processes intact.
    if sys.platform == "win32" and not os.environ.get("QT_QPA_PLATFORM") and "-platform" not in argv:
        argv = [*argv, "-platform", "windows:fontengine=freetype"]
    app = QApplication(argv)
    setup_theme(app)
    return app


def setup_theme(app):
    app.setStyle("Fusion")
    if not getattr(app, "_gx_fonts", False):
        for font in ("Manrope.ttf", "JetBrainsMono.ttf"):
            QFontDatabase.addApplicationFont(str(Path(__file__).parent / "pro3" / "assets" / "fonts" / font))
        app._gx_fonts = True
    font = QFont("Manrope")
    font.setPixelSize(13)
    font.setWeight(QFont.Weight.Medium)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias | QFont.StyleStrategy.NoSubpixelAntialias)
    font.setHintingPreference(QFont.HintingPreference.PreferVerticalHinting)
    app.setFont(font)
    app.setApplicationDisplayName("GSMXAR Tool " + VERSION)
    set_motion(QSettings("GSMXAR", "MTKClientPro").value("motion", True, type=bool), False)
    palette = app.palette()
    for role, color in {
        "Window": "#0f1013", "WindowText": "#e3e5e9", "Button": "#25272e",
        "ButtonText": "#e4e6eb", "Base": "#101115", "Text": "#e4e6eb",
        "Highlight": "#77422e", "HighlightedText": "#ffffff", "Accent": ACCENT,
        "PlaceholderText": "#858997", "AlternateBase": "#18191f",
    }.items():
        if hasattr(QPalette.ColorRole, role):
            palette.setColor(getattr(QPalette.ColorRole, role), QColor(color))
    app.setPalette(palette)
    app.setStyleSheet(STYLE)


def dark_caption(window):
    """Use a native resizable caption, with the system default on older Windows."""
    import sys
    if sys.platform == 'win32' and window.screen() and window.screen().name():
        import ctypes as c
        try:
            for attr, value in ((20, 1), (35, 0x171513)):
                c.windll.dwmapi.DwmSetWindowAttribute(c.c_void_p(int(window.winId())), attr,
                                                       c.byref(c.c_uint(value)), 4)
        except (AttributeError, OSError):
            pass


def glyph(name, color="#b4b8c2", size=18, bg=None, box=None):
    item = label("")
    item.setFixedSize(box or size, box or size)
    item.setAlignment(Qt.AlignmentFlag.AlignCenter)
    item.setPixmap(icon(name, color, size).pixmap(QSize(size, size), item.devicePixelRatioF()))
    if bg:
        item.setStyleSheet(f"background:{bg}; border-radius:{max(5, (box or size)//4)}px")
    return item


def pane(name="panel", margin=18, spacing=12):
    widget = QFrame()
    widget.setObjectName(name)
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(margin, margin, margin, margin)
    layout.setSpacing(spacing)
    return widget, layout


def rule():
    line = QFrame()
    line.setObjectName("rule")
    line.setFixedHeight(1)
    return line



def icon(name, color="#bfc3cc", size=18):
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
           f'<path d="{ICONS[name]}" stroke="{color}" stroke-width="1.8" '
           'stroke-linecap="round" stroke-linejoin="round" fill="none"/></svg>')
    pix = QPixmap(size * 3, size * 3)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    QSvgRenderer(svg.encode()).render(painter)
    painter.end()
    pix.setDevicePixelRatio(3)
    return QIcon(pix)


class FitLabel(QLabel):
    """Keep long identifiers readable on a narrow panel and available on hover."""

    def __init__(self, value="", name="muted", *, middle=False):
        super().__init__()
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setObjectName(name)
        self._mode = Qt.TextElideMode.ElideMiddle if middle else Qt.TextElideMode.ElideRight
        self.setText(value)

    def setText(self, value):
        self._source = value
        self.setAccessibleName(value)
        self.setToolTip(value)
        self._fit()

    def clear(self):
        self.setText("")

    def _fit(self):
        shown = self.fontMetrics().elidedText(self._source, self._mode, max(1,self.contentsRect().width()-2))
        if super().text() != shown:
            super().setText(shown)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange and hasattr(self, "_source"):
            self._fit()


def label(text, name="muted", wrap=False):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setObjectName(name)
    widget.setWordWrap(wrap)
    return widget


def brand():
    box = QWidget()
    row = QHBoxLayout(box)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(8)
    mark = BrandMark()
    row.addWidget(mark)
    row.addWidget(label("GSMXAR Tool", "brand"))
    row.addWidget(label(VERSION, "pro"))
    return box


class Button(QPushButton):
    def __init__(self, text, role="secondary", parent=None, symbol=None):
        super().__init__(text, parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAutoDefault(False)
        self.symbol = symbol
        self.setIconSize(QSize(16, 16))
        self.set_role(role)

    def set_role(self, role):
        self.role = role
        variant = {
            "success": "primary", "danger_act": "danger",
        }.get(role, role)
        self.setProperty("variant", variant)
        if self.symbol:
            tint = {"primary": "#211008", "active": ACCENT, "danger": "#ff968c"}.get(variant, "#b8bdc7")
            self.setIcon(icon(self.symbol, tint))
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()


class StatusCard(QFrame):
    def __init__(self, title, subtitle):
        super().__init__()
        self.setObjectName("statusCard")
        self.setFixedHeight(64)
        self.setToolTip(subtitle)
        row = QHBoxLayout(self)
        row.setContentsMargins(13, 9, 12, 9)
        row.setSpacing(10)
        self.mark = label("")
        self.mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.mark.setFixedSize(30, 30)
        row.addWidget(self.mark)
        col = QVBoxLayout()
        col.setSpacing(1)
        col.addWidget(label(title, "eyebrow"))
        self.value = label("", "cardValue")
        self.value.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        col.addWidget(self.value)
        row.addLayout(col, 1)
        self.set_disconnected()

    def _render(self, text, glyph, bg, fg):
        self.mark.setStyleSheet(f"background:{bg}; border-radius: 9px")
        self.mark.setPixmap(icon(glyph, fg).pixmap(18, 18))
        self.value.setText(text)
        self.value.setToolTip(text)

    def set_status(self, is_ok, custom_text=None):
        if is_ok:
            self._render(custom_text or "Установлено", "check", "#1b362f", MINT)
        else:
            self._render(custom_text or "Не установлено", "alert", "#382a21", "#ffc27d")

    def set_connected(self, text):
        self.set_status(True, text)

    def set_disconnected(self):
        self._render("Нет данных", "minus", "#282b32", "#9ea4b0")


class LogView(QPlainTextEdit):
    """Empty-state hint belongs to the viewport, never to the saved log."""
    def __init__(self, hint):
        super().__init__()
        self.setReadOnly(True)
        self.setMaximumBlockCount(4000)
        self.empty = QWidget(self.viewport())
        self.empty.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        col = QVBoxLayout(self.empty)
        col.setAlignment(Qt.AlignmentFlag.AlignCenter)
        col.setSpacing(8)
        self.art = ChipScene()
        col.addWidget(self.art)
        self.empty_title = label("Ожидание устройства", "emptyTitle")
        for item in (self.empty_title, label(hint, "muted", True)):
            item.setAlignment(Qt.AlignmentFlag.AlignCenter)
            item.setMinimumWidth(210)
            item.setMaximumWidth(360)
            col.addWidget(item)
        self.document().contentsChanged.connect(self._visibility)
        self.bar = None

    def find_panel(self, row, layout):
        """Mount a find bar outside the scrolling log, never in the saved document."""
        self.bar = QFrame()
        fields = QHBoxLayout(self.bar)
        fields.setContentsMargins(0,0,0,0)
        fields.setSpacing(5)
        self.query = QLineEdit()
        self.query.setMinimumWidth(55)
        self.query.setPlaceholderText("Найти в журнале")
        self.query.setClearButtonEnabled(True)
        self.query.installEventFilter(self)
        self.query.textChanged.connect(lambda: self.seek(restart=True))
        self.query.returnPressed.connect(self.seek)
        fields.addWidget(self.query, 1)
        for target, name, tip, fn in [
                (row, "search", "Найти в журнале   ·   Ctrl+F", self.show_query),
                (fields, "arrow", "Следующее   ·   Enter", self.seek),
                (fields, "close", "Закрыть   ·   Esc", self.hide_query)]:
            btn = Button("", "secondary", symbol=name)
            btn.setFixedSize(33, 32)
            btn.setAccessibleName(tip)
            btn.setToolTip(tip)
            btn.clicked.connect(fn)
            target.addWidget(btn)
        self.bar.hide()
        layout.addWidget(self.bar)
        self.quick_find = QShortcut(QKeySequence.StandardKey.Find, self)
        self.quick_find.activated.connect(self.show_query)
        self.next_match = QShortcut(QKeySequence(Qt.Key.Key_F3), self)
        self.next_match.activated.connect(self.seek)

    def eventFilter(self, obj, e):
        if e.type() == QEvent.Type.KeyPress and obj is getattr(self, "query", None):
            if e.key() == Qt.Key.Key_Escape:
                self.hide_query()
                return True
            if (e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                    and e.modifiers() & Qt.KeyboardModifier.ShiftModifier):
                self.seek(backward=True)
                return True
        return super().eventFilter(obj,e)

    def show_query(self):
        self.bar.show()
        self.query.setFocus()
        self.query.selectAll()

    def hide_query(self):
        self.query.clear()
        self.bar.hide()
        self.setFocus()

    def seek(self, *_args, restart=False, backward=False):
        if self.bar.isHidden():
            self.show_query()
        target = self.query.text()
        self.query.setStyleSheet("")
        cursor = self.textCursor()
        if not target:
            cursor.clearSelection()
            self.setTextCursor(cursor)
            return
        flags = QTextDocument.FindFlag.FindBackward if backward else QTextDocument.FindFlag(0)
        start = QTextCursor.MoveOperation.End if backward else QTextCursor.MoveOperation.Start
        if not restart and self.find(target, flags):
            return
        self.moveCursor(start)
        if not self.find(target, flags):
            self.setTextCursor(cursor)
            self.query.setStyleSheet("border-color:#e58174")

    def _visibility(self):
        self.art.setVisible(self.viewport().height() >= 250)
        self.art.setFixedHeight(min(184,max(108,self.viewport().height()-110)))
        self.empty.setVisible(self.document().isEmpty() and self.viewport().height() >= 120)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.empty.setGeometry(self.viewport().rect())
        self._visibility()
