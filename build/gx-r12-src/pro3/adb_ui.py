"""One device selector and operation lock for Android and recovery tools."""
from PyQt6.QtCore import QEvent, Qt, QRectF, QSignalBlocker, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPen
from PyQt6.QtWidgets import (QApplication, QFrame, QGridLayout, QHBoxLayout, QSizePolicy,
                             QStackedWidget, QVBoxLayout, QWidget)

from pro_ui import ACCENT, MINT, Button, FitLabel, glyph, label, pane, rule
from . import diagnostics
from .analyzer import export_text
from .graphics import Deck, fade, motion, TransferBar
from .adb_console import Console
from .mi_cleaner_ui import Cleaner
from .recovery_ui import Recovery, INDEX as RECOVERY
from .panels import combo
from .work import Interrupted, Task


class Meter(QWidget):
    def __init__(self, tint):
        super().__init__()
        self.tint = tint
        self.setFixedSize(72, 72)
        self.value = None
        self.display = 0
        self.anim = fade(self, 670)
        self.anim.valueChanged.connect(self.render_value)

    def set_value(self, value):
        self.anim.stop()
        self.value = value
        self.setAccessibleName("Нет данных" if value is None else f"{value}%")
        if motion() and value is not None:
            self.anim.start()
        else:
            self.render_value(1)

    def gx_motion(self, enabled):
        if not enabled:
            self.anim.stop()
            self.render_value(1)

    def render_value(self, fraction):
        self.display = round((self.value or 0) * fraction)
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(5, 5, -5, -5)
        p.setPen(QPen(QColor("#30323a"), 6))
        p.drawEllipse(r)
        p.setPen(QPen(QColor(self.tint), 6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(r, 90*16, -round(57.6*self.display))
        font = self.font()
        font.setFamilies(["JetBrains Mono", "Consolas"])
        font.setPixelSize(14)
        font.setWeight(QFont.Weight.Bold)
        p.setFont(font)
        p.setPen(QColor("#f8f8fb"))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, "—" if self.value is None else f"{self.display}%")
        p.end()


class AdbPage(QWidget):
    busyChanged = pyqtSignal(bool)

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.busy = False
        self.report = None
        self.devices = ()
        self.col = col = QVBoxLayout(self)
        col.setContentsMargins(0,0,0,0)
        col.setSpacing(14)
        self.source, top = pane("source", 18, 12)
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(glyph("android", MINT, 25, "#1a372f", 41))
        self.select = combo("Устройство ADB", 128)
        self.select.setFixedHeight(38)
        self.select.currentIndexChanged.connect(self.selection)
        row.addWidget(self.select, 1)
        self.search = Button(" Найти", "secondary", symbol="scan")
        self.search.setToolTip("Обновить список ADB")
        self.search.clicked.connect(self.discover)
        self.read = Button(" Диагностика", "primary", symbol="radio")
        self.read.clicked.connect(self.run)
        self.stop = Button(" Остановить", "danger", symbol="stop")
        self.stop.clicked.connect(self.cancel)
        self.stop.hide()
        self.scan_mi = Button(" Сканировать", "primary", symbol="inspect")
        self.scan_mi.clicked.connect(lambda: self.cleaner.scan())
        self.examples = Button(" Примеры", symbol="help")
        self.examples.clicked.connect(lambda: self.console.run("help", quick=True))
        self.detect = Button(" Определить", symbol="radio")
        self.detect.setToolTip("Определить рекавери, слот и заряд телефона")
        self.detect.clicked.connect(lambda: self.recovery.run("info", quick=True))
        for button in (self.search, self.read, self.scan_mi, self.examples, self.detect, self.stop):
            button.setFixedHeight(38)
            row.addWidget(button)
        top.addLayout(row)
        tools = QHBoxLayout()
        tools.setSpacing(14)
        tabs = QFrame()
        tabs.setObjectName("segments")
        strip = QHBoxLayout(tabs)
        strip.setContentsMargins(3,3,3,3)
        strip.setSpacing(2)
        self.tabs = []
        for i,(name, image) in enumerate((("Сводка","report"), ("Команды","console"), ("MI Cleaner","spark"),
                                         ("Рекавери","restore"))):
            button = Button(" " + name, "active" if i == 0 else "tab", symbol=image)
            button.setFixedHeight(32)
            button.setCheckable(True)
            button.setAccessibleName(name)
            button.clicked.connect(lambda _, index=i: self.open_tool(index))
            self.tabs.append(button)
            strip.addWidget(button)
        tools.addWidget(tabs)
        self.state = label("", "muted", True)
        self.state.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        tools.addWidget(self.state, 1)
        top.addLayout(tools)
        self.bar = TransferBar()
        self.bar.setRange(0,100)
        self.bar.setFixedHeight(4)
        self.bar.hide()
        top.addWidget(self.bar)
        col.addWidget(self.source)
        self.tools = Deck()
        col.addWidget(self.tools, 1)
        self.stack = QStackedWidget()
        self.tools.addWidget(self.stack)
        self.empty, wait = pane(margin=22, spacing=12)
        wait.addStretch()
        wait.addWidget(glyph("phone", ACCENT, 37, "#3b2822", 68), 0, Qt.AlignmentFlag.AlignCenter)
        wait.addWidget(label("Диагностика по USB", "headline"), 0, Qt.AlignmentFlag.AlignCenter)
        wait.addWidget(label("Версия Android, заряд, температура, память и свободное место", "note"),
                       0, Qt.AlignmentFlag.AlignCenter)
        wait.addStretch()
        steps = QHBoxLayout()
        steps.setSpacing(12)
        for i, (title, hint) in enumerate((
                ("Подключите телефон", "Загрузите Android и подключите кабель с передачей данных."),
                ("Разрешите отладку", "Включите «Отладку по USB» в настройках разработчика."),
                ("Запустите поиск", "Нажмите «Найти». Подтвердите доступ на телефоне, затем повторите поиск."))):
            card, detail = pane("inset", 17, 7)
            detail.addWidget(label(f"0{i+1}", "overline"))
            detail.addWidget(label(title, "strong"))
            detail.addWidget(label(hint, "muted", True))
            detail.addStretch()
            steps.addWidget(card, 1)
        wait.addLayout(steps)
        wait.addStretch()
        self.stack.addWidget(self.empty)
        filled = QWidget()
        fill = QVBoxLayout(filled)
        fill.setContentsMargins(0,0,0,0)
        fill.setSpacing(12)
        metrics = QHBoxLayout()
        metrics.setSpacing(12)
        self.meters = []
        for tint in (MINT, "#8caeff", "#ff8e5e"):
            block = QFrame()
            block.setObjectName("panel")
            line = QHBoxLayout(block)
            line.setContentsMargins(15, 13, 15, 13)
            line.setSpacing(13)
            meter = Meter(tint)
            line.addWidget(meter)
            col_info = QVBoxLayout()
            col_info.setSpacing(3)
            col_info.addStretch()
            title, value = label("", "strong"), label("", "muted", True)
            col_info.addWidget(title)
            col_info.addWidget(value)
            col_info.addStretch()
            line.addLayout(col_info, 1)
            self.meters.append((meter, title, value))
            metrics.addWidget(block, 1)
        fill.addLayout(metrics)
        self.data, detail = pane(margin=18, spacing=12)
        title = QHBoxLayout()
        self.model = FitLabel("", "section")
        self.model.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.measured = label("", "micro")
        title.addWidget(self.model, 1)
        title.addWidget(self.measured)
        detail.addLayout(title)
        detail.addWidget(rule())
        self.fields = QGridLayout()
        self.fields.setHorizontalSpacing(14)
        self.fields.setVerticalSpacing(9)
        self.cells = []
        for i in range(12):
            field, value = label("", "muted"), FitLabel("", "note", middle=True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            value.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            self.fields.addWidget(field, i//2, 2*(i%2))
            self.fields.addWidget(value, i//2, 2*(i%2)+1)
            self.cells.append((field, value))
        self.fields.setColumnStretch(1, 1)
        self.fields.setColumnStretch(3, 1)
        detail.addLayout(self.fields, 1)
        detail.addWidget(rule())
        actions = QHBoxLayout()
        self.hint = label("Отчёт без серийного номера")
        actions.addWidget(self.hint)
        actions.addStretch()
        self.copy = Button(" Скопировать", symbol="copy")
        self.copy.clicked.connect(self.copy_report)
        actions.addWidget(self.copy)
        self.save = Button(" Сохранить отчёт", symbol="report")
        self.save.clicked.connect(self.export)
        actions.addWidget(self.save)
        detail.addLayout(actions)
        fill.addWidget(self.data, 1)
        self.stack.addWidget(filled)
        self.console = Console(self)
        self.cleaner = Cleaner(self)
        self.recovery = Recovery(self)
        self.select.installEventFilter(self)
        self.cleaner.action.installEventFilter(self)
        self.tools.addWidget(self.console)
        self.tools.addWidget(self.cleaner)
        self.tools.addWidget(self.recovery)
        self.auto_recovery = False
        self.cancel_request = None
        self.last_device = None
        self.tabs[0].setChecked(True)
        self.set_devices(())

    def eventFilter(self, obj, event):
        # A stray scroll must not switch phones or turn Disable into Remove.
        if event.type() == QEvent.Type.Wheel and not obj.view().isVisible():
            event.ignore()
            return True
        return super().eventFilter(obj, event)

    def current(self):
        return self.select.currentData()

    def open_tool(self, index, prefill=None):
        if self.busy or not 0 <= index < len(self.tabs):
            return
        self.tools.setCurrentIndex(index)
        for i, button in enumerate(self.tabs):
            button.setChecked(i == index)
            button.set_role("active" if i == index else "tab")
        self.controls()
        self.describe()
        if index == 1:
            if prefill is not None:
                self.console.edit.setText(prefill)
            self.console.edit.setFocus()

    def status(self, text, tone=""):
        tint = {"ok": "#62dcb0", "cancel": "#ffb674", "warn": "#ffb674", "failed": "#ff9a97"}.get(tone)
        self.state.setStyleSheet("color:" + tint if tint else "")
        self.state.setText(text[:220])
        self.state.setToolTip(text)

    def describe(self):
        device, index = self.current(), self.tools.currentIndex()
        if index == RECOVERY:
            message = self.recovery.describe()
        elif not device:
            message = ("Выберите одно устройство из списка." if self.devices else
                       "Нажмите «Найти» и подтвердите отладку по USB на телефоне.")
        elif device.state == "device":
            if index == 0:
                message = ("Показан последний отчёт. Для обновления повторите диагностику." if self.report else
                           "Нажмите «Диагностика», чтобы прочитать параметры Android.")
            elif index == 1:
                message = "Вводите команды с префиксом adb или без него. Выбранный телефон подставляется автоматически."
            else:
                message = ("Проверьте выбранное действие и список приложений." if self.cleaner.snapshot else
                           "Сканирование читает список системных приложений текущего профиля Android.")
        elif device.state in ("recovery", "sideload"):
            message = "Откройте «Рекавери» для работы с ZIP и командами."
        elif device.state in ("unauthorized", "authorizing"):
            message = "Разблокируйте экран, подтвердите отладку по USB и повторите поиск."
        else:
            message = "Нет доступа к Android. Загрузите систему, проверьте кабель и повторите поиск."
        self.status(message)

    def controls(self):
        mode = self.tools.currentIndex()
        device = self.current()
        ready = bool(device and device.state == "device")
        self.select.setEnabled(not self.busy)
        self.read.setEnabled(ready and not self.busy)
        self.scan_mi.setEnabled(ready and not self.busy)
        self.detect.setEnabled(not self.busy and bool(device and device.state in ("device", "recovery", "sideload")))
        for tab in self.tabs:
            tab.setEnabled(not self.busy)
        self.search.setVisible(not self.busy)
        for i, btn in enumerate((self.read, self.examples, self.scan_mi, self.detect)):
            btn.setVisible(not self.busy and i == mode)
        self.console.refresh_controls()
        self.cleaner.refresh_controls()
        self.recovery.refresh_controls()

    def set_devices(self, devices, searched=False):
        prior = self.current()
        self.devices = tuple(devices)
        with QSignalBlocker(self.select):
            self.select.clear()
            if not self.devices:
                self.select.addItem("Устройство не выбрано")
            if len(self.devices) > 1:
                self.select.addItem("Выберите устройство")
            for dev in self.devices:
                self.select.addItem(f"{dev.title}   ·   {dev.serial}   ·   {dev.status}", dev)
                if dev == prior:
                    self.select.setCurrentIndex(self.select.count()-1)
        self.selection()
        if (searched and self.tools.currentIndex() == 0 and self.current() and
                self.current().state in ("recovery", "sideload")):
            if self.busy:
                self.auto_recovery = True
            else:
                self.open_tool(RECOVERY)
        if searched and not self.devices:
            self.status("Устройства ADB не найдены. Проверьте драйвер, кабель и режим отладки.", "warn")

    def selection(self, *_):
        self.report = None
        self.stack.setCurrentIndex(0)
        self.cleaner.reset()
        device = self.current()
        if self.last_device != device:
            draft = self.console.edit.text() if self.last_device is None else ""
            self.console.reset()
            self.console.edit.setText(draft)
        self.last_device = device
        self.recovery.selection(device)
        self.controls()
        self.describe()
        if hasattr(self.owner, "adb_page") and self.owner.stacked_widget.currentIndex() == 5:
            self.owner._port_status()

    def begin(self, text, *, cancellable=True, cancel_request=None):
        self.busy = True
        self.cancel_request = cancel_request
        self.status(text)
        self.controls()
        self.stop.setEnabled(cancellable)
        self.stop.setVisible(cancellable)
        self.bar.setValue(0)
        self.bar.show()
        self.bar.set_active(True)
        self.busyChanged.emit(True)

    def discover(self):
        if self.busy or not self.owner.available():
            return
        self.begin("Поиск устройств ADB…")
        self.task = Task(self, lambda _: diagnostics.list_adb(), lambda ds: self.set_devices(ds, True),
                         self.failed, cleanup=self.finish)

    def run(self):
        device = self.current()
        if self.busy or not device or device.state != "device" or not self.owner.available():
            return
        self.begin("Читаем параметры Android…")

        def failed(exc):
            self.owner.journal.event(5, "report", "cancel" if isinstance(exc, Interrupted) else "failed")
            self.failed(exc)
        self.task = Task(self, lambda tick: diagnostics.diagnose(device, tick),
                         self.show_report, failed, self.progress, self.finish)

    def progress(self, n, total):
        if total:
            self.bar.setValue(round(n/total*100))
            if self.cancel_request:
                self.status(f"MI Cleaner   ·   Подтверждено {n} из {total}. Дождитесь окончания проверки.")

    def show_report(self, report):
        self.report = report
        self.status("Параметры прочитаны. Для обновления повторите диагностику.", "ok")
        self.model.setText(report.title)
        self.measured.setText(("Android   " + report.phone_time) if report.phone_time else ("ПК   " + report.measured))
        self.measured.setToolTip("Время диагностики по часам компьютера   ·   " + report.measured)
        self.hint.setText("Отчёт без серийного номера")
        if not report.storage_source:
            self.status("Часть данных недоступна. Android не сообщил объём /data.", "warn")
        elif report.storage_source == "dumpsys":
            self.status("Для /data занятое место включает системный резерв.", "warn")
        for (field, value), (name, data) in zip(self.cells, report.fields):
            field.setText(name)
            value.setText(data)
        self.stack.setCurrentIndex(1)
        for (meter, title, value), (name, percent, note) in zip(self.meters, report.metrics):
            title.setText(name)
            value.setText(note or "Нет данных")
            meter.set_value(percent)
        self.meters[-1][0].setToolTip({"df":"df /data", "stat":"stat -f /data",
                                       "dumpsys":"Android diskstats · Занято с учётом резерва"}.get(
                                           report.storage_source, "Не удалось получить размер /data"))
        self.owner.journal.event(5, "report", "ok")

    def failed(self, exc):
        if not isinstance(exc, Interrupted):
            self.set_devices(())
        self.status(str(exc) or "Ошибка ADB", "cancel" if isinstance(exc, Interrupted) else "failed")

    def cancel(self):
        if self.busy and self.stop.isEnabled():
            if self.recovery.control is not None:
                self.recovery.stop_transfer()
                return
            if self.cancel_request:
                self.cancel_request()
            else:
                self.task.cancel()
            self.stop.setEnabled(False)
            self.status("Остановимся после проверки текущего запроса…", "warn")

    def finish(self):
        self.busy = False
        self.cancel_request = None
        self.stop.hide()
        self.stop.setText(" Остановить")
        self.bar.hide()
        self.bar.set_active(False)
        if self.auto_recovery:
            self.auto_recovery = False
            self.open_tool(RECOVERY)
        self.controls()
        if self.tools.currentIndex() == 1:
            self.console.edit.setFocus()
        self.busyChanged.emit(False)

    def copy_report(self):
        if self.report:
            QApplication.clipboard().setText(self.report.text())
            self.hint.setText("Отчёт скопирован")

    def export(self):
        if self.report and export_text(self, "GSMXAR-ADB.txt", self.report.text()):
            self.hint.setText("Отчёт сохранён")

    def resizeEvent(self, e):
        super().resizeEvent(e)
        tight = self.height() < 610
        self.col.setSpacing(9 if tight else 14)
        for panel in (self.source, self.data, self.empty):
            m = (10 if tight else 14) if panel is self.source else (11 if tight else 19)
            panel.layout().setContentsMargins(m, m, m, m)
            panel.layout().setSpacing(6 if tight else 12)
        for meter, _, _ in self.meters:
            meter.setFixedSize(*((61,61) if tight else (74,74)))
        self.fields.setVerticalSpacing(4 if tight else 9)
