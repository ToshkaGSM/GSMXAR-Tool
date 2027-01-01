"""Read-only ADB diagnostics. Refresh is explicit and each report is timestamped."""
from PyQt6.QtCore import Qt, QRectF, QSignalBlocker, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPen
from PyQt6.QtWidgets import (QApplication, QFrame, QGridLayout, QHBoxLayout, QSizePolicy,
                             QStackedWidget, QVBoxLayout, QWidget)

from pro_ui import ACCENT, MINT, Button, FitLabel, glyph, label, pane, rule
from . import diagnostics
from .analyzer import export_text
from .graphics import fade, motion, TransferBar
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
        font = QFont("JetBrains Mono")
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
        self.select = combo("Телефон для диагностики", 128)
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
        for button in (self.search, self.read, self.stop):
            button.setFixedHeight(38)
            row.addWidget(button)
        top.addLayout(row)
        self.state = label("", "note", True)
        top.addWidget(self.state)
        self.bar = TransferBar()
        self.bar.setRange(0,100)
        self.bar.setFixedHeight(5)
        self.bar.hide()
        top.addWidget(self.bar)
        col.addWidget(self.source)
        self.stack = QStackedWidget()
        col.addWidget(self.stack, 1)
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
        self.set_devices(())

    def current(self):
        return self.select.currentData()

    def set_devices(self, devices, searched=False):
        prior = self.current()
        self.devices = tuple(devices)
        with QSignalBlocker(self.select):
            self.select.clear()
            if not devices:
                self.select.addItem("Устройство не выбрано")
            if len(devices) > 1:
                self.select.addItem("Выберите устройство")
            for dev in devices:
                self.select.addItem(f"{dev.title}   ·   {dev.serial}   ·   {dev.status}", dev)
                if dev == prior:
                    self.select.setCurrentIndex(self.select.count()-1)
        self.selection()
        if searched and not self.devices:
            self.state.setText("Устройства ADB не найдены. Проверьте драйвер, кабель и режим отладки.")

    def selection(self, *_):
        self.report = None
        self.stack.setCurrentIndex(0)
        device = self.current()
        self.read.setEnabled(bool(device and device.state == "device") and not self.busy)
        if not device:
            message = ("Выберите одно устройство из списка." if self.devices else
                       "Нажмите «Найти» для поиска по ADB. Диагностика доступна только с разрешения телефона.")
        elif device.state == "device":
            message = "Доступ разрешён. Нажмите «Диагностика», чтобы прочитать параметры Android."
        elif device.state in ("unauthorized", "authorizing"):
            message = "Разблокируйте экран, подтвердите отладку по USB и повторите поиск."
        else:
            message = "Нет доступа к Android. Загрузите систему, проверьте кабель и повторите поиск."
        self.state.setStyleSheet("")
        self.state.setText(message)

    def _begin(self, text):
        self.busy = True
        self.report = None
        self.stack.setCurrentIndex(0)
        self.select.setEnabled(False)
        self.state.setStyleSheet("")
        self.state.setText(text)
        self.read.hide()
        self.search.hide()
        self.stop.setEnabled(True)
        self.stop.show()
        self.bar.setValue(0)
        self.bar.show()
        self.bar.set_active(True)
        self.busyChanged.emit(True)

    def discover(self):
        if not self.owner.available():
            return
        self._begin("Поиск устройств ADB…")
        self.task = Task(self, lambda _: diagnostics.list_adb(), lambda ds: self.set_devices(ds, True),
                         self.failed, cleanup=self.finish)

    def run(self):
        device = self.current()
        if not device or device.state != "device" or not self.owner.available():
            return
        self._begin("Читаем параметры Android…")
        def failed(exc):
            self.owner.journal.event(5, "report", "cancel" if isinstance(exc, Interrupted) else "failed")
            self.failed(exc)
        self.task = Task(self, lambda tick: diagnostics.diagnose(device, tick),
                         self.show_report, failed, self.progress, self.finish)

    def progress(self, n, total):
        if total:
            self.bar.setValue(round(n/total*100))

    def show_report(self, report):
        self.report = report
        self.state.setStyleSheet("color:#62dcb0")
        self.state.setText("Параметры прочитаны. Для обновления данных повторите диагностику.")
        self.model.setText(report.title)
        self.measured.setText(report.measured)
        self.hint.setText("Отчёт без серийного номера")
        for (field, value), (name, data) in zip(self.cells, report.fields):
            field.setText(name)
            value.setText(data)
        self.stack.setCurrentIndex(1)
        for (meter, title, value), (name, percent, note) in zip(self.meters, report.metrics):
            title.setText(name)
            value.setText(note or "Нет данных")
            meter.set_value(percent)
        self.owner.journal.event(5, "report", "ok")

    def failed(self, exc):
        self.set_devices(())
        self.state.setStyleSheet("color:#ffb674" if isinstance(exc, Interrupted) else "color:#ff9a97")
        self.state.setText(str(exc)[:180] or "Ошибка ADB")

    def cancel(self):
        if self.busy:
            self.task.cancel()
            self.stop.setEnabled(False)
            self.state.setText("Отмена после текущего запроса…")

    def finish(self):
        self.busy = False
        self.stop.hide()
        self.bar.hide()
        self.bar.set_active(False)
        self.select.setEnabled(True)
        self.search.show()
        self.read.show()
        self.read.setEnabled(bool(self.current() and self.current().state == "device"))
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
            m = 11 if tight else 19
            panel.layout().setContentsMargins(m, m, m, m)
            panel.layout().setSpacing(6 if tight else 12)
        for meter, _, _ in self.meters:
            meter.setFixedSize(*((61,61) if tight else (74,74)))
        self.fields.setVerticalSpacing(4 if tight else 9)
