"""Overview, device discovery and launchers for all installed phone workflows."""
from pathlib import Path
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (QHBoxLayout, QVBoxLayout, QWidget, QSizePolicy,
                             QMenu)

from pro_ui import ACCENT, Button, FitLabel, glyph, icon, label, pane
from .scene import Scene
from .graphics import fade, motion
from .records import MODULES
from .shell import GLYPHS, ADB, INSPECT, HISTORY
from .work import Task, Interrupted
from . import diagnostics

MODULE_DESCRIPTIONS = (
    "Разделы и бэкапы", "Образы и слоты", "Прошивка по Scatter", "Пакеты PAC",
)
TINTS = (("#ff8c56", "#3b2822"), ("#79b3ff", "#1f2c42"), ("#aa99ff", "#2c2844"),
         ("#54d4bd", "#193632"))


def transparent_children(button):
    for w in button.findChildren(QWidget):
        w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)


class Launcher(Button):
    def __init__(self, owner, i):
        super().__init__("")
        self.setObjectName("tile")
        self.setAccessibleName(MODULES[i])
        self.setToolTip(MODULES[i] + "   ·   Ctrl+" + str(i+1))
        self.setMinimumWidth(140)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.clicked.connect(lambda: owner.switch_mode(i))
        self.col = col = QVBoxLayout(self)
        col.setContentsMargins(17, 15, 17, 15)
        col.setSpacing(2)
        fg, bg = TINTS[i]
        self.symbol = glyph(GLYPHS[i], fg, 22, bg, 38)
        col.addWidget(self.symbol)
        col.addStretch(1)
        col.addWidget(label(MODULES[i], "section"))
        col.addWidget(label(MODULE_DESCRIPTIONS[i]))
        self.arrow = glyph("launch", "#9297a1", 17)
        self.arrow.setParent(self)
        self.anim = fade(self, 200)
        self.anim.valueChanged.connect(self._step)
        self.distance = 0
        self.fg = fg
        transparent_children(self)

    def set_short(self, short):
        p = 11 if short else 17
        q = 9 if short else 15
        self.col.setContentsMargins(p, q, p, q)
        self.symbol.setFixedSize(*((32, 32) if short else (38, 38)))

    def enterEvent(self, e):
        self._hover(True)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover(False)
        super().leaveEvent(e)

    def _hover(self, active):
        self.arrow.setPixmap(icon("launch", self.fg if active else "#9297a1", 17).pixmap(17, 17))
        self.anim.stop()
        self.anim.setStartValue(float(self.distance))
        self.anim.setEndValue(4.0 if active else 0.0)
        if motion():
            self.anim.start()
        else:
            self._step(0)

    def _step(self, distance):
        self.distance = round(distance)
        self.arrow.move(self.width()-33+self.distance, 15-self.distance)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._step(self.distance)


class QuickRow(Button):
    def __init__(self, title, symbol, slot, suffix="", color="#b4b8c2"):
        super().__init__("")
        self.setObjectName("shortcut")
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.setMinimumHeight(30)
        self.setAccessibleName(title)
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 2, 8, 2)
        row.setSpacing(11)
        self.symbol = glyph(symbol, color, 18)
        row.addWidget(self.symbol)
        self.caption = FitLabel(title, "note", middle=True)
        self.caption.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        row.addWidget(self.caption, 1)
        self.tail = label(suffix, "micro")
        row.addWidget(self.tail)
        row.addWidget(glyph("chev", "#858995", 14))
        self.clicked.connect(slot)
        transparent_children(self)


class Home(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.devices = []
        self.discovered = []
        self.message = ""
        self.scanning = False
        self.fresh = QTimer(self)
        self.fresh.setSingleShot(True)
        self.fresh.timeout.connect(self.expire)
        self.col = col = QVBoxLayout(self)
        col.setContentsMargins(0,0,0,0)
        col.setSpacing(15)
        self.hero = Scene()
        self.hero.setMinimumHeight(186)
        self.hero.setMaximumHeight(386)
        self.hero.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        self.words = words = QVBoxLayout(self.hero)
        words.setContentsMargins(31, 24, 0, 24)
        words.setSpacing(0)
        words.addStretch()
        line = QHBoxLayout()
        line.setSpacing(8)
        line.addWidget(glyph("usb", ACCENT, 16))
        self.eyebrow = label("ПОДКЛЮЧЕНИЕ ПО USB", "overline")
        line.addWidget(self.eyebrow)
        line.addStretch()
        words.addLayout(line)
        self.title = label("Подключите устройство", "heroTitle")
        self.title.setMinimumHeight(42)
        words.addSpacing(8)
        words.addWidget(self.title)
        self.hint = label("", "note", True)
        self.hint.setMaximumWidth(437)
        self.hint.setMinimumHeight(41)
        words.addSpacing(5)
        words.addWidget(self.hint)
        self.hero_gap = QWidget()
        words.addWidget(self.hero_gap)
        commands = QHBoxLayout()
        commands.setSpacing(10)
        self.find = Button(" Найти устройство", "primary", symbol="scan")
        self.find.clicked.connect(self.connect_device)
        self.find.setToolTip("Определить устройство   ·   Ctrl+R")
        self.browse = Button(" Открыть файл", symbol="open")
        self.browse.clicked.connect(owner.open_file)
        self.browse.setToolTip("Открыть файл прошивки   ·   Ctrl+O")
        for b in (self.find, self.browse):
            b.setFixedHeight(40)
            b.setMinimumWidth(165 if b is self.find else 149)
            commands.addWidget(b)
        self.rescan = Button("", "secondary", symbol="refresh")
        self.rescan.setFixedSize(40,40)
        self.rescan.setAccessibleName("Повторить поиск")
        self.rescan.setToolTip("Повторить поиск   ·   Ctrl+R")
        self.rescan.clicked.connect(owner.search_devices)
        commands.addWidget(self.rescan)
        commands.addStretch()
        words.addLayout(commands)
        words.addStretch()
        col.addWidget(self.hero, 41)
        self.line = QHBoxLayout()
        self.line.setContentsMargins(1, 4, 1, 0)
        self.line.addWidget(label("Модули", "section"))
        self.line.addStretch()
        self.line.addWidget(label("Ctrl + 1 — 4", "micro"))
        col.addLayout(self.line)
        row = QHBoxLayout()
        row.setSpacing(12)
        self.tiles = []
        for i in range(4):
            card = Launcher(owner, i)
            row.addWidget(card, 1)
            self.tiles.append(card)
        self.band = QWidget()
        self.band.setMaximumHeight(174)
        self.band.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        row.setContentsMargins(0, 0, 0, 0)
        self.band.setLayout(row)
        col.addWidget(self.band, 20)
        bottom = QHBoxLayout()
        bottom.setSpacing(14)
        self.actions, left = pane(margin=16, spacing=3)
        self.actions.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        left.addWidget(label("Быстрые действия", "section"))
        left.addSpacing(6)
        for name, i, shortcut in (("Диагностика Android", ADB, "Ctrl+5"),
                                  ("Проверить файл", INSPECT, "Ctrl+6"),
                                  ("История операций", HISTORY, "Ctrl+7")):
            left.addWidget(QuickRow(name, GLYPHS[i],
                                    lambda checked, page=i: owner.open_adb() if page == ADB else owner.switch_mode(page),
                                    shortcut), 1)
        self.recent, right = pane(margin=16, spacing=3)
        self.recent.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        head = QHBoxLayout()
        head.addWidget(label("Недавние файлы", "section"))
        head.addStretch()
        self.more = Button("Все файлы", "tab", symbol="arrow")
        self.more.setFixedHeight(27)
        self.more.clicked.connect(self.show_recents)
        head.addWidget(self.more)
        right.addLayout(head)
        right.addSpacing(4)
        self.empty = Button("")
        self.empty.setObjectName("shortcut")
        self.empty.setAccessibleName("Открыть файл")
        self.empty.clicked.connect(owner.open_file)
        self.empty.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.empty.setStyleSheet("QPushButton#shortcut {border:1px dashed #3a3d45} QPushButton#shortcut:hover {border-color:#ff8c52}")
        inside = QVBoxLayout(self.empty)
        inside.setContentsMargins(4,4,4,4)
        inside.setSpacing(4)
        inside.addStretch()
        inside.addWidget(glyph("open", "#8e939e", 27), 0, Qt.AlignmentFlag.AlignCenter)
        self.empty_title = label("Перетащите файл сюда", "note")
        inside.addWidget(self.empty_title, 0, Qt.AlignmentFlag.AlignCenter)
        self.empty_tip = label("Scatter, PAC, IMG или архив")
        inside.addWidget(self.empty_tip, 0, Qt.AlignmentFlag.AlignCenter)
        inside.addStretch()
        transparent_children(self.empty)
        right.addWidget(self.empty, 1)
        self.links = []
        for i in range(3):
            link = QuickRow("", "file", lambda checked, index=i: self.open_recent(index))
            right.addWidget(link, 1)
            self.links.append(link)
        bottom.addWidget(self.actions, 5)
        bottom.addWidget(self.recent, 6)
        col.addLayout(bottom, 30)
        self.owner.journal.changed.connect(self.refresh)
        self.refresh()
        self.report([])
        self.setAcceptDrops(True)

    def refresh(self):
        journal = self.owner.journal
        self.empty.setVisible(not journal.files)
        self.empty_tip.setText("Scatter, PAC, IMG или архив" if journal.enabled else "История отключена")
        self.more.setVisible(len(journal.files) > 3)
        for i, link in enumerate(self.links):
            available = i < len(journal.files)
            link.setVisible(available)
            if available:
                path, module = journal.files[i]
                name = Path(path).name
                link.symbol.setPixmap(icon(GLYPHS[module], ACCENT).pixmap(18,18))
                link.caption.setText(name)
                link.tail.setText(MODULES[module])
                link.setToolTip(path)
                link.setAccessibleName(name)

    def open_recent(self, i):
        files = self.owner.journal.files
        if 0 <= i < len(files):
            self.owner.dispatch_file(*files[i])

    def show_recents(self):
        menu = QMenu(self)
        for i, (path, module) in enumerate(self.owner.journal.files):
            item = menu.addAction(icon(GLYPHS[module]), Path(path).name.replace("&", "&&")[:76])
            item.setToolTip(path)
            item.triggered.connect(lambda checked, index=i: self.open_recent(index))
        menu.setToolTipsVisible(True)
        menu.exec(self.more.mapToGlobal(self.more.rect().bottomLeft()))
        menu.deleteLater()

    def expire(self):
        self.discovered, self.message = [], ""
        self.report(self.owner.serial_devices())

    def report(self, serial_devices):
        self.devices = list(serial_devices) + self.discovered
        found = len(self.devices)
        self.rescan.setVisible(bool(found) and not self.scanning)
        if self.scanning:
            return
        text = " Найти устройство"
        overline = "ПОДКЛЮЧЕНИЕ ПО USB"
        title = "Подключите устройство"
        hint = "Найдите телефон по USB или перетащите файл прошивки в это окно."
        if found == 1:
            module, mode, description = self.devices[0]
            text = " Открыть " + MODULES[module]
            overline = "НАЙДЕНО УСТРОЙСТВО"
            title = mode
            hint = description
        elif found:
            overline = "РЕЗУЛЬТАТЫ ПОИСКА"
            title = "Устройств найдено — " + str(found)
            hint = "Выберите нужное подключение. Перед записью оставьте подключённым только один телефон."
            text = " Выбрать устройство"
        elif self.message:
            title, hint = "Поиск завершён", self.message
        for widget, value in ((self.title, title), (self.eyebrow, overline), (self.find, text), (self.hint, hint)):
            if widget.text() != value:
                widget.setText(value)
        self.find.setToolTip("Открыть подходящий модуль" if found else "Поиск устройств   ·   Ctrl+R")

    def connect_device(self):
        if not self.owner.available():
            return
        snapshot = list(self.devices)
        if not snapshot:
            self.owner.search_devices()
        elif len(snapshot) == 1:
            self.owner.switch_mode(snapshot[0][0])
        else:
            menu = QMenu(self)
            for i, (module, mode, description) in enumerate(snapshot):
                entry = menu.addAction(icon(GLYPHS[module]), f"{mode}    ·    {MODULES[module]}")
                entry.setToolTip(description)
                entry.triggered.connect(lambda checked, idx=module: self.owner.switch_mode(idx))
            menu.exec(self.find.mapToGlobal(self.find.rect().bottomLeft()))
            menu.deleteLater()

    def scan(self):
        if not self.owner.available():
            return
        self.fresh.stop()
        self.scanning = True
        self.owner.sync_lock()
        self.eyebrow.setText("ADB   /   FASTBOOT   /   COM")
        self.title.setText("Поиск устройства…")
        self.hint.setText("Проверяем доступные подключения. На экране телефона может появиться запрос на отладку по USB.")
        self.find.setText(" Остановить")
        self.find.setEnabled(True)
        self.find.clicked.disconnect(self.connect_device)
        self.find.clicked.connect(self.stop)
        self.browse.setEnabled(False)
        self.rescan.hide()
        self.owner.poll_com_ports()
        self.task = Task(self, diagnostics.scan, self.scanned, self.failed, cleanup=self.finish)

    def stop(self):
        if self.scanning:
            self.task.cancel()
            self.find.setEnabled(False)
            self.find.setText(" Остановка…")

    def scanned(self, data):
        android, fastboot, errors = data
        self.owner.adb_page.set_devices(android)
        if len(android) == 1 and android[0].state in ("recovery", "sideload"):
            self.owner.adb_page.open_tool(3)
        self.discovered = [(ADB, f"ADB   ·   {i + 1}" if len(android) > 1 else
                            ("Рекавери  /  ADB" if d.state in ("recovery", "sideload") else "Android  /  ADB"),
                            f"{d.title}   ·   {d.status}") for i, d in enumerate(android)]
        self.discovered += [(1, "Fastboot", "Подключение к загрузчику найдено.") for _ in fastboot]
        self.message = (" ".join(errors)[:124] if errors else
                        "Нет устройств. Проверьте кабель, режим подключения и драйверы. Для ADB включите отладку по USB.")
        self.owner.journal.event(4, "scan", "warn" if errors or not (self.discovered or self.owner.serial_devices()) else "ok")

    def failed(self, exc):
        self.discovered = []
        self.message = "Поиск остановлен." if isinstance(exc, Interrupted) else str(exc)[:124]

    def finish(self):
        self.scanning = False
        self.find.clicked.disconnect(self.stop)
        self.find.clicked.connect(self.connect_device)
        self.find.setEnabled(True)
        self.browse.setEnabled(True)
        self.owner.sync_lock()
        self.owner._port_status()
        self.fresh.start(30000)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        short = self.height() < 630
        tiny = self.height() < 555
        self.words.setContentsMargins(23 if short else 32, 10 if short else 18, 0, 10 if short else 18)
        self.hero_gap.setFixedHeight(10 if short else 20)
        self.title.setStyleSheet(f"font-size:{25 if self.width() < 940 or short else 31}px")
        self.title.setMinimumHeight(34 if short else 42)
        self.hint.setMaximumWidth(min(435, int(self.width()*.46)))
        self.col.setSpacing(9 if short else 15)
        self.band.setMinimumHeight(100 if short else 122)
        for tile in self.tiles:
            tile.set_short(short)
        self.empty_tip.setVisible(not tiny)
        for panel in (self.actions, self.recent):
            m = 10 if short else 17
            panel.layout().setContentsMargins(m, m, m, m)
            panel.setMinimumHeight(153 if short else 183)

    def dragEnterEvent(self, event):
        if self.owner.can_drop(event):
            self.hero.highlighted = True
            self.hero.update()
            event.acceptProposedAction()

    def dragLeaveEvent(self, e):
        self.hero.highlighted = False
        self.hero.update()

    def dropEvent(self, e):
        self.dragLeaveEvent(e)
        if self.owner.can_drop(e):
            e.acceptProposedAction()
            self.owner.dispatch_file(e.mimeData().urls()[0].toLocalFile())
