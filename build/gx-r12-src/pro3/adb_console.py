"""ADB quick actions and a session-local command line."""
from datetime import datetime
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QFont, QKeySequence, QShortcut, QSyntaxHighlighter, QTextCharFormat
from PyQt6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLineEdit, QScrollArea, QSizePolicy, QVBoxLayout, QWidget

from pro_ui import ACCENT, Button, FitLabel, LogView, glyph, label, pane
from . import adb_commands as commands
from .analyzer import export_text
from .panels import combo, notice, small
from .work import Interrupted, Task


class ConsoleSyntax(QSyntaxHighlighter):
    def __init__(self, doc):
        super().__init__(doc)
        self.style = {}
        for key, color in (("time", "#969ba8"), ("prompt", "#ff8c56"), ("cmd", "#f0f2f6"),
                           ("status", "#66deb3"), ("error", "#ff908a")):
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(color))
            if key in ("prompt", "cmd"):
                fmt.setFontWeight(QFont.Weight.Bold)
            self.style[key] = fmt

    def highlightBlock(self, text):
        if text.startswith("[") and text[9:17] == "]   adb ":
            self.setFormat(0, 10, self.style["time"])
            self.setFormat(13, 3, self.style["prompt"])
            self.setFormat(17, len(text)-17, self.style["cmd"])
        elif text.startswith(("Доступно ", "Команда перезагрузки отправлена")):
            self.setFormat(0, len(text), self.style["status"])
        elif text.startswith("[Ошибка]"):
            self.setFormat(0, len(text), self.style["error"])


class CommandLine(QLineEdit):
    def __init__(self):
        super().__init__()
        self.setObjectName("command")
        self.setMaxLength(2048)
        self.setPlaceholderText("shell getprop ro.product.model")
        self.setAccessibleName("Команда ADB")
        self.setClearButtonEnabled(True)
        self.history = []
        self.position = 0
        self.draft = ""

    def remember(self, text):
        if not self.history or self.history[-1] != text:
            self.history = (self.history + [text])[-50:]
        self.position = len(self.history)
        self.draft = ""
        self.clear()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down) and self.history:
            if self.position == len(self.history):
                self.draft = self.text()
            step = 1 if e.key() == Qt.Key.Key_Down else -1
            self.position = max(0, min(len(self.history), self.position + step))
            self.setText(self.history[self.position] if self.position < len(self.history) else self.draft)
            return
        super().keyPressEvent(e)


class Console(QWidget):
    def __init__(self, page):
        super().__init__()
        self.page = page
        root = QHBoxLayout(self)
        root.setContentsMargins(0,0,0,0)
        root.setSpacing(12)
        self.actions, side = pane(margin=14, spacing=10)
        self.actions.setFixedWidth(248)
        title = QHBoxLayout()
        title.addWidget(glyph("bolt", ACCENT, 18))
        title.addWidget(label("Быстрые команды", "strong"), 1)
        side.addLayout(title)
        self.group = combo("Группа быстрых команд")
        self.group.addItems(commands.QUICK)
        side.addWidget(self.group)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        canvas = QWidget()
        self.buttons = QVBoxLayout(canvas)
        self.buttons.setContentsMargins(0,0,0,0)
        self.buttons.setSpacing(6)
        self.buttons.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.quick = []
        for i in range(max(map(len, commands.QUICK.values()))):
            b = Button("")
            b.setObjectName("adbCommand")
            b.clicked.connect(lambda _, index=i: self.run(self.shortcuts[index].command, quick=True))
            b.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            b.customContextMenuRequested.connect(lambda _, index=i: self.insert_example(index))
            self.buttons.addWidget(b)
            self.quick.append(b)
        scroll.setWidget(canvas)
        side.addWidget(scroll, 1)
        self.group.currentTextChanged.connect(self.update_group)
        self.update_group(self.group.currentText())
        root.addWidget(self.actions)

        self.panel, col = pane(margin=15, spacing=10)
        top = QHBoxLayout()
        top.setSpacing(7)
        top.addWidget(glyph("console", ACCENT, 19))
        top.addWidget(label("Консоль ADB", "section"))
        self.info = FitLabel()
        self.info.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        top.addWidget(self.info, 1)
        self.copy = small("copy", "Скопировать вывод", self.copy_log)
        self.save = small("save", "Сохранить журнал", self.export_log)
        self.clear = small("trash", "Очистить консоль и историю ввода   ·   Ctrl+L", self.clear_log)
        col.addLayout(top)
        self.log = LogView("Выберите быструю команду или введите свою в строке ниже. Введите help для примеров.")
        self.colors = ConsoleSyntax(self.log.document())
        self.log.empty_title.setText("Готово к вводу")
        self.log.art.caption = "ADB"
        self.log.find_panel(top, col)
        for btn in (self.copy, self.save, self.clear):
            top.addWidget(btn)
        self.log.textChanged.connect(self.refresh_controls)
        col.addWidget(self.log, 1)
        entry = QHBoxLayout()
        entry.setSpacing(8)
        entry.addWidget(label("adb ›", "overline"))
        self.edit = CommandLine()
        self.edit.setFixedHeight(38)
        self.edit.returnPressed.connect(self.submit)
        entry.addWidget(self.edit, 1)
        self.send = Button(" Выполнить", "primary", symbol="right")
        self.send.setFixedHeight(38)
        self.send.setToolTip("Выполнить команду   ·   Enter")
        self.send.clicked.connect(self.submit)
        entry.addWidget(self.send)
        col.addLayout(entry)
        bottom = QHBoxLayout()
        bottom.addWidget(label("↑ ↓   История ввода", "muted"))
        bottom.addStretch()
        bottom.addWidget(label("Enter   Выполнить     ·     Ctrl+L   Очистить", "muted"))
        col.addLayout(bottom)
        root.addWidget(self.panel, 1)
        clear = QShortcut(QKeySequence("Ctrl+L"), self)
        clear.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        clear.activated.connect(self.clear_log)
        self.refresh_controls()

    def update_group(self, name):
        self.shortcuts = commands.QUICK[name]
        for i, button in enumerate(self.quick):
            if i >= len(self.shortcuts):
                button.hide()
                continue
            shortcut = self.shortcuts[i]
            button.setText("  " + shortcut.name)
            button.symbol = shortcut.icon
            button.set_role("secondary")
            button.setToolTip("adb " + shortcut.command + "\nПравая кнопка мыши — вставить в строку")
            button.setAccessibleName(shortcut.name)
            button.show()
        self.refresh_controls()

    def insert_example(self, index):
        if not self.page.busy:
            self.edit.setText(self.shortcuts[index].command)
            self.edit.setFocus()

    def refresh_controls(self):
        empty = self.log.document().isEmpty() if hasattr(self, "log") else True
        busy = self.page.busy
        device = self.page.current()
        for b, shortcut in zip(self.quick, self.shortcuts):
            b.setEnabled(not busy and (commands.parse(shortcut.command).local or
                                       bool(device and device.state == "device")))
        self.group.setEnabled(not busy)
        if hasattr(self, "send"):
            self.edit.setEnabled(not busy)
            self.send.setEnabled(not busy)
            self.clear.setEnabled(not busy and (not empty or bool(self.edit.history)))
            self.copy.setEnabled(not empty)
            self.save.setEnabled(not empty)

    def clear_log(self):
        if self.page.busy:
            return
        self.reset()
        self.edit.setFocus()

    def reset(self):
        self.edit.history.clear()
        self.edit.draft = ""
        self.edit.position = 0
        self.edit.clear()
        self.log.hide_query()
        self.log.clear()
        self.info.clear()
        self.refresh_controls()

    def copy_log(self):
        QApplication.clipboard().setText(self.log.toPlainText())
        self.info.setText("Вывод скопирован")

    def export_log(self):
        if export_text(self, "GSMXAR-ADB-log.txt", self.log.toPlainText()):
            self.info.setText("Журнал сохранён")

    def submit(self):
        self.run(self.edit.text())

    def run(self, text, quick=False):
        page, device = self.page, self.page.current()
        if page.busy or not page.owner.available():
            return
        try:
            cmd = commands.parse(text, device)
            if not cmd.local and device and device.state in ("recovery", "sideload"):
                raise ValueError("Телефон в рекавери. Откройте вкладку «Рекавери» в ADB.")
            if not cmd.local and (not device or device.state != "device"):
                raise ValueError("Выберите телефон и подтвердите отладку. Для поиска введите devices.")
        except ValueError as exc:
            page.status(str(exc), "warn")
            self.edit.setFocus()
            return
        if cmd.confirmation:
            if not notice(self, "Подтвердите действие ADB", f"{device.title}   ·   {device.serial}\n\n{cmd.confirmation}",
                          True, action="Перезагрузить" if cmd.reboot else "Открыть"):
                return
            if device != page.current() or not page.owner.available():
                return
        draft = self.edit.text() if quick else ""
        self.edit.remember(cmd.text)
        self.edit.setText(draft)
        self.info.setText("Выполнение…")
        self.log.appendPlainText(f"[{datetime.now():%H:%M:%S}]   adb {cmd.text}")
        page.begin("Выполняем команду ADB…", cancellable=not cmd.confirmation)

        def finish(result, message):
            page.owner.journal.event(5, "adb", result)
            self.info.setText({"ok":"Готово", "failed":"Ошибка", "cancel":"Отменено"}[result])
            self.log.appendPlainText(("[Ошибка] " if result == "failed" else "") + message + "\n")
            page.status("Команда выполнена." if result == "ok" else message, result)

        def done(response):
            if response.devices is not None:
                page.set_devices(response.devices, True)
            finish("ok", response.output)
            if cmd.reboot:
                page.status("Перезагрузка запрошена. После загрузки снова нажмите «Найти».", "ok")
            elif response.devices is not None:
                page.describe()

        def failed(exc):
            if isinstance(exc, Interrupted):
                finish("cancel", str(exc))
            else:
                finish("failed", str(exc) or "Не удалось выполнить команду ADB.")
                if not cmd.local:
                    page.cleaner.reset()

        page.task = Task(page, lambda tick: commands.execute(cmd, device, tick, confirmed=bool(cmd.confirmation)),
                         done, failed, cleanup=page.finish)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        short = self.height() < 450
        self.actions.setFixedWidth(228 if self.width() < 940 else 250)
        height = max(32, min(49, (self.height() - (129 if short else 156)) // 8))
        for button in self.quick:
            button.setFixedHeight(height)
        self.buttons.setSpacing(4 if short else 6)
        for box in (self.actions, self.panel):
            pad = 11 if short else 16
            box.layout().setContentsMargins(pad,pad,pad,pad)
            box.layout().setSpacing(7 if short else 11)
