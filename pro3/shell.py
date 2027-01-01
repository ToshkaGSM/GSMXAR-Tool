"""Responsive workstation shell. Numeric IDs 0–3 are stable across releases."""
from PyQt6.QtCore import QEvent, Qt, QTimer, QSize
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (QSizePolicy, QDialog, QFrame, QHBoxLayout, QLineEdit, QListWidget,
                             QListWidgetItem, QVBoxLayout, QWidget)

from pro_ui import Button, label, ACCENT, MINT, VERSION, icon, glyph, rule, dark_caption, FitLabel
from .graphics import BrandMark, Deck, fade, motion
from .records import MODULES

HOME, ADB, INSPECT, HISTORY, SETTINGS = 4, 5, 6, 7, 8
GLYPHS = ("chip", "bolt", "layers", "sprd", "home", "android", "inspect", "history", "settings")
KEYS = ("1", "2", "3", "4", "0", "5", "6", "7", ",")
DETAILS = (
    "BROM  /  разделы и резервные копии", "Android Bootloader  /  fastbootd",
    "MediaTek  /  прошивка по Scatter", "UNISOC  /  прошивка из PAC",
    "", "Android и кастомные рекавери", "Архивы и контрольные суммы",
    "События на этом компьютере", "Интерфейс и обслуживание",
)
KEYWORDS = (
    "mtk backup дамп gpt nv чтение восстановление preloader прелоудер emi dram каталог память",
    "xiaomi bootloader flash_all bat img",
    "spft DA auth загрузчик прошить память",
    "spreadtrum fdl spd пакеты пак разделы извлечь", "домой главная home", "батарея заряд озу отчёт хранилище",
    "crc sha256 хеш zip zip64 архив содержимое папки образ sparse контрольная сумма payload.bin извлечь разделы ota распаковать",
    "журнал результаты отчёты", "параметры анимации клавиши guard версия драйверы",
)


class Palette(QDialog):
    """Only non-destructive navigation, pickers and discovery belong in quick search."""
    def __init__(self, owner):
        super().__init__(owner)
        self.setWindowTitle("Быстрый переход")
        self.setFixedSize(560, 444)
        dark_caption(self)
        self.action = None
        self.actions = [
            (MODULES[i], GLYPHS[i], "Ctrl+" + KEYS[i], DETAILS[i] + " " + KEYWORDS[i],
             lambda index=i: owner.switch_mode(index))
            for i in (4, 0, 1, 2, 3, 5, 6, 7, 8)
        ]
        self.actions += [
            ("Fastboot · Загрузчик и слоты", "shield", "", "bootloader разделы oem статус", lambda: owner.open_bootloader()),
            ("Fastboot · Блокировка загрузчика", "lock", "", "bootloader lock relock заблокировать", lambda: owner.open_bootloader("lock")),
            ("Fastboot · Разблокировка загрузчика", "unlock", "", "bootloader unlock анлок разблокировать", lambda: owner.open_bootloader("unlock")),
            ("Драйвер BROM", "usb", "", "MediaTek PreLoader DA VCOM Windows USB порт установка драйверы", lambda: owner.open_brom()),
            ("Агенты DA · Выбрать модель", "chip", "", "MediaTek SPFT DA Auth каталог чип процессор автоопределение автоподбор", lambda: owner.open_agents()),
            ("Команды ADB", "console", "", "терминал adb консоль ввод быстрые перезагрузка shell", lambda: owner.open_adb(1)),
            ("MI Cleaner", "spark", "", "xiaomi redmi poco miui hyperos реклама отключить очистка приложения", lambda: owner.open_adb(2)),
            ("Рекавери · ADB", "restore", "", "recovery рекавери прошивка прошить установка zip архив sideload twrp orangefox копирование логи", lambda: owner.open_adb(3)),
            ("Открыть файл прошивки", "open", "Ctrl+O", "pac scatter образ bat", owner.open_file),
            ("Найти устройство", "scan", "Ctrl+R", "телефон поиск usb adb", owner.search_devices),
            ("Проверить обновления", "update", "", "обновить ota", owner.check_updates),
            ("Справка раздела", "help", "F1", "помощь инструкция советы help", owner.shell.show_help),
        ]
        col = QVBoxLayout(self)
        col.setContentsMargins(17, 18, 17, 14)
        col.setSpacing(12)
        self.edit = QLineEdit()
        self.edit.setClearButtonEnabled(True)
        self.edit.setFixedHeight(42)
        self.edit.setPlaceholderText("Название модуля, формат или действие")
        self.edit.addAction(icon("search", ACCENT), QLineEdit.ActionPosition.LeadingPosition)
        col.addWidget(self.edit)
        self.list = QListWidget()
        self.list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setIconSize(QSize(18, 18))
        self.list.setSpacing(1)
        col.addWidget(self.list, 1)
        self.hint = label("")
        col.addWidget(self.hint)
        self.edit.textChanged.connect(self.search)
        self.edit.installEventFilter(self)
        self.list.itemClicked.connect(self.choose)
        self.edit.returnPressed.connect(self.choose)
        self.search("")
        self.edit.setFocus()

    def search(self, text):
        self.list.clear()
        query = text.casefold().replace("ё", "е").split()
        for i, (name, symbol, key, words, _) in enumerate(self.actions):
            lower = (name + " " + key + " " + words).casefold().replace("ё", "е")
            # "lock" and "блокировка" are also substrings of the opposite actions.
            if all(word in lower.split() if word in ("lock", "блокировка") else word in lower for word in query):
                item = QListWidgetItem(icon(symbol, ACCENT), "  " + name + ("      ·      " + key if key else ""))
                item.setData(Qt.ItemDataRole.UserRole, i)
                item.setSizeHint(QSize(0, 38))
                self.list.addItem(item)
        self.list.setCurrentRow(0)
        self.hint.setText("↑ ↓     Выбрать         Enter     Открыть         Esc     Закрыть"
                          if self.list.count() else "Ничего не найдено. Попробуйте другое слово.")

    def eventFilter(self, obj, e):
        if obj is self.edit and e.type() == QEvent.Type.KeyPress and e.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up):
            if self.list.count():
                delta = 1 if e.key() == Qt.Key.Key_Down else -1
                self.list.setCurrentRow((self.list.currentRow() + delta) % self.list.count())
            return True
        return super().eventFilter(obj, e)

    def choose(self, *_):
        selected = self.list.currentItem()
        if selected:
            self.action = self.actions[selected.data(Qt.ItemDataRole.UserRole)][-1]
            self.accept()


class Rail(QFrame):
    def __init__(self, owner):
        super().__init__()
        self.setObjectName("rail")
        self.compact, self.short = None, None
        self.owner = owner
        self.tabs = [None] * len(MODULES)
        self.line = QFrame(self)
        self.line.setFixedSize(3, 23)
        self.line.setStyleSheet("border:none; border-radius:1px; background:#ff773b")
        self.highlight = fade(self, 245)
        self.highlight.valueChanged.connect(self._step)
        self.col = col = QVBoxLayout(self)
        col.setContentsMargins(12, 19, 12, 14)
        col.setSpacing(4)
        self.logo = logo = QHBoxLayout()
        logo.setSpacing(9)
        logo.setContentsMargins(6, 0, 0, 0)
        logo.addWidget(BrandMark(36))
        self.logo_name = label("GSMXAR Tool", "brand")
        logo.addWidget(self.logo_name)
        logo.addStretch()
        col.addLayout(logo)
        self.gap = QWidget()
        col.addWidget(self.gap)
        self.sections = []
        self._add(HOME)
        self._section("УСТРОЙСТВА")
        for idx in (0, 1, 2, 3):
            self._add(idx)
        self._section("ИНСТРУМЕНТЫ")
        for idx in (ADB, INSPECT, HISTORY):
            self._add(idx)
        col.addStretch(1)
        self.update_button = self._button("Обновления", "update")
        self.update_button.clicked.connect(owner.check_updates)
        self._add(SETTINGS)
        col.addSpacing(2)
        col.addWidget(rule())
        self.session = QFrame()
        content = QHBoxLayout(self.session)
        content.setContentsMargins(8, 8, 8, 4)
        content.setSpacing(10)
        state = "Офлайн-ключ" if owner.offline else "Доступ активен"
        content.addWidget(glyph("shield", MINT, 18, "#1a322b", 34))
        lines = QVBoxLayout()
        lines.setSpacing(0)
        heading = QHBoxLayout()
        heading.setSpacing(6)
        heading.addWidget(label("Guard", "strong"))
        heading.addStretch()
        heading.addWidget(label("v" + VERSION, "micro"))
        lines.addLayout(heading)
        lines.addWidget(label(state))
        content.addLayout(lines, 1)
        col.addWidget(self.session)
        self.session_mini = glyph("shield", MINT, 19)
        self.session_mini.setToolTip("Guard   ·   " + state)
        col.addWidget(self.session_mini, 0, Qt.AlignmentFlag.AlignCenter)
        self.set_compact(False, False)
        QTimer.singleShot(0, self.sync_marker)

    def _section(self, text):
        title = label("  " + text, "navVersion")
        self.sections.append(title)
        self.col.addWidget(title)

    def _button(self, name, symbol):
        b = Button("  " + name, "tab", symbol=symbol)
        b.setObjectName("navButton")
        b.setIconSize(QSize(18, 18))
        b.setAccessibleName(name)
        b.setToolTip(name)
        self.col.addWidget(b)
        return b

    def _add(self, i):
        b = self._button(MODULES[i], GLYPHS[i])
        b.setToolTip(f"{MODULES[i]}   ·   Ctrl+{KEYS[i]}")
        b.clicked.connect(lambda checked=False, idx=i: self.owner.switch_mode(idx))
        self.tabs[i] = b

    def set_compact(self, compact, short):
        if (self.compact, self.short) == (compact, short):
            return
        self.compact, self.short = compact, short
        self.setFixedWidth(69 if compact else 216)
        self.col.setContentsMargins(10 if compact else 13, 12 if short else 22, 10 if compact else 13, 9 if short else 16)
        self.col.setSpacing(3 if short else 5)
        self.logo.setContentsMargins(6, 0, 0, 0)
        self.gap.setFixedHeight(5 if short else 17)
        for w in (self.logo_name, self.session):
            w.setVisible(not compact)
        for title in self.sections:
            title.setVisible(not compact)
            title.setFixedHeight(24 if short else 34)
            title.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom)
            title.setContentsMargins(6, 0, 0, 4)
        self.session_mini.setVisible(compact)
        for b in self.tabs + [self.update_button]:
            b.setFixedHeight(36 if short else 41)
            b.setProperty("compact", compact)
            b.setText("" if compact else "  " + b.accessibleName())
            b.set_role(b.role)
        QTimer.singleShot(0, self.sync_marker)

    def position(self, i):
        b = self.tabs[i]
        return b.y() + (b.height()-self.line.height())//2

    def sync_marker(self):
        if not hasattr(self.owner, "stacked_widget"):
            return
        self.highlight.stop()
        i = max(0, self.owner.stacked_widget.currentIndex())
        self.line.move(0, self.position(i))
        self.line.raise_()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if hasattr(self, "highlight"):
            self.sync_marker()

    def gx_motion(self, enabled):
        if not enabled:
            self.sync_marker()

    def _step(self, f):
        self.line.move(0, round(self.old_y + (self.new_y-self.old_y)*f))

    def select(self, index):
        self.highlight.stop()
        for i, b in enumerate(self.tabs):
            role = "active" if i == index else "tab"
            if role != b.role:
                b.set_role(role)
        self.old_y, self.new_y = self.line.y(), self.position(index)
        if motion() and self.isVisible():
            self.highlight.start()
        else:
            self._step(1)


class Shell(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.setObjectName("root")
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.rail = Rail(owner)
        outer.addWidget(self.rail)
        self.content = QVBoxLayout()
        self.content.setContentsMargins(24, 19, 24, 22)
        self.content.setSpacing(16)
        row = QHBoxLayout()
        row.setSpacing(12)
        self.name = label(MODULES[HOME], "pageTitle")
        self.description = FitLabel()
        self.description.setMinimumWidth(20)
        self.description.setSizePolicy(QSizePolicy.Policy.Ignored,
                                       QSizePolicy.Policy.Preferred)
        row.addWidget(self.name)
        row.addWidget(self.description, 1)
        self.search = Button("  Поиск действий", "tab", symbol="search")
        self.search.setObjectName("searchButton")
        self.search.setToolTip("Быстрый переход   ·   Ctrl+K")
        self.search.setAccessibleName("Поиск действий")
        self.search.setFixedSize(231, 36)
        hint = label("Ctrl K", "key")
        hint.setParent(self.search)
        hint.setGeometry(159, 7, 62, 22)
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.search.clicked.connect(self.show_palette)
        row.addWidget(self.search)
        owner.port_badge = QFrame()
        owner.port_badge.setObjectName("portBadge")
        owner.port_badge.setFixedHeight(36)
        port = QHBoxLayout(owner.port_badge)
        port.setContentsMargins(12, 0, 12, 0)
        port.setSpacing(7)
        owner.lbl_port_dot = label("●")
        owner.lbl_port_text = label("USB  ·  Ожидание")
        port.addWidget(owner.lbl_port_dot)
        port.addWidget(owner.lbl_port_text)
        row.addWidget(owner.port_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        self.help_button = Button("", "tab", symbol="help")
        self.help_button.setFixedSize(36, 36)
        self.help_button.setIconSize(QSize(19, 19))
        self.help_button.setStyleSheet("padding:0")
        self.help_button.setToolTip("Справка раздела   ·   F1")
        self.help_button.setAccessibleName("Справка раздела")
        self.help_button.clicked.connect(self.show_help)
        row.addWidget(self.help_button)
        self.content.addLayout(row)
        owner.stacked_widget = Deck()
        owner.tabs = self.rail.tabs
        self.content.addWidget(owner.stacked_widget, 1)
        outer.addLayout(self.content, 1)
        self.bindings = []
        for i, key in enumerate(KEYS):
            self.bind("Ctrl+" + key, lambda index=i: owner.switch_mode(index))
        self.bind("Ctrl+K", self.show_palette)
        self.bind("Ctrl+O", owner.open_file)
        self.bind("Ctrl+R", owner.search_devices)
        self.bind("F1", self.show_help)

    def show_help(self):
        if not self.owner.available():
            return
        from .help_ui import Guide
        dialog = Guide(self.owner)
        dialog.exec()
        dialog.deleteLater()

    def bind(self, key, slot):
        shortcut = QShortcut(QKeySequence(key), self)
        shortcut.setAutoRepeat(False)
        shortcut.activated.connect(slot)
        self.bindings.append(shortcut)

    def show_palette(self):
        if not self.owner.available():
            return
        dialog = Palette(self.owner)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.action:
            dialog.action()
        dialog.deleteLater()

    def switch(self, index):
        self.rail.select(index)
        self.name.setText(MODULES[index])
        self.description.setText(DETAILS[index])

    def resizeEvent(self, e):
        super().resizeEvent(e)
        compact = self.width() < 1180
        short = self.height() < 712
        self.rail.set_compact(compact, short)
        x = 14 if compact else 24
        self.content.setContentsMargins(x, 10 if short else 18, x, 12 if short else 20)
        self.content.setSpacing(10 if short else 17)
