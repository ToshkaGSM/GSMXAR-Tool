"""Explicit, searchable DRAM profile selection. A lookup never launches a device job."""
from __future__ import annotations

import re
from PyQt6.QtCore import QAbstractTableModel, QModelIndex, Qt, QSignalBlocker, pyqtSignal
from PyQt6.QtGui import QColor, QKeySequence, QShortcut
from PyQt6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QHeaderView,
                             QHBoxLayout, QLineEdit, QSizePolicy, QTableView, QVBoxLayout)

from pro_ui import ACCENT, Button, FitLabel, dark_caption, glyph, icon, label, pane
from . import preloaders
from .panels import narrow, notice

ROLE = Qt.ItemDataRole
TINT = "#72dbc0"
REGIONS = frozenset("china global eea india indonesia japan korea russia taiwan turkey".split())


def normalized(text):
    text = re.sub(r"[\W_]+", "", text.casefold())
    return re.sub(r"(?<=\d)а", "a", text)


def matches(row, original, compact, words):
    for word in words:
        if row.stock and word in REGIONS:
            if not row.title.casefold().endswith(" " + word):
                return False
        elif row.stock and re.fullmatch(r"[0-9]{1,3}[a-z]{0,2}", word):
            # A short retail model such as 9A also occurs inside unrelated hardware IDs.
            if not re.search(r"(?<!\d)" + word, row.title.casefold()):
                return False
        elif word not in original and word not in compact and not (len(word) >= 8 and word in row.digest):
            return False
    return True


class Results(QAbstractTableModel):
    HEAD = ("Модель или плата", "Код", "Сборка / ID", "Источник")

    def __init__(self, parent):
        super().__init__(parent)
        self.rows = ()
        self.symbols = (icon("chip", "#afa0ff", 17), icon("package", TINT, 17))

    def set_rows(self, rows):
        self.beginResetModel()
        self.rows = tuple(rows)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.HEAD)

    def headerData(self, section, orientation, role):
        if role == ROLE.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.HEAD[section]

    def data(self, index, role):
        if not index.isValid():
            return None
        row = self.rows[index.row()]
        col = index.column()
        if role == ROLE.DisplayRole:
            return (row.title, row.code, row.build or row.variant, "Справочно" if row.limitation else row.source)[col]
        if role == ROLE.ForegroundRole and row.limitation:
            return QColor("#ffba78" if col == 3 else "#959aa7")
        if role == ROLE.ForegroundRole and col == 3:
            return QColor(TINT if row.stock else "#c1b6ff")
        if role == ROLE.DecorationRole and col == 0:
            return self.symbols[row.stock]
        if role == ROLE.ToolTipRole:
            return (row.label + "\n" + "\n".join(row.names) + "\nSHA-256 EMI    " + row.digest +
                    ("\n"+row.limitation if row.limitation else ""))


class ProfileDialog(QDialog):
    def __init__(self, parent, active=None):
        super().__init__(parent)
        self.setWindowTitle("Прелоудеры   /   Профиль DRAM")
        dark_caption(self)
        self.active = active
        self.chosen = None
        self.manual = False
        self.rows = tuple((row, row.search, normalized(row.search)) for row in preloaders.profiles())
        bounds = self.screen().availableGeometry()
        self.setMinimumSize(576, 402)
        self.resize(min(942, bounds.width()-50), min(648, bounds.height()-72))
        body = QVBoxLayout(self)
        body.setContentsMargins(18, 18, 18, 16)
        body.setSpacing(12)
        top = QHBoxLayout()
        top.setSpacing(12)
        top.addWidget(glyph("chip", ACCENT, 23, "#39271e", 42))
        title = QVBoxLayout()
        title.setSpacing(2)
        title.addWidget(label("Прелоудеры", "headline"))
        title.addWidget(label("MediaTek   /   Инициализация памяти в XFlash", "note"))
        top.addLayout(title, 1)
        self.stats = label("", "mono")
        top.addWidget(self.stats)
        body.addLayout(top)
        controls = QHBoxLayout()
        controls.setSpacing(8)
        self.search = QLineEdit()
        self.search.setAccessibleName("Поиск по модели, сборке или проекту DRAM")
        self.search.setMaxLength(100)
        self.search.setPlaceholderText("Модель, код, сборка или проект")
        self.search.addAction(icon("search"), QLineEdit.ActionPosition.LeadingPosition)
        self.search.setClearButtonEnabled(True)
        self.search.setFixedHeight(36)
        controls.addWidget(self.search, 1)
        self.brand = QComboBox()
        self.brand.setAccessibleName("Производитель или группа")
        self.brand.addItem("Все марки", "")
        for brand in sorted({p.brand for p, *_ in self.rows}, key=str.casefold):
            self.brand.addItem(brand if brand != "Платы" else "Другие платы", brand)
        self.brand.setFixedSize(144, 36)
        controls.addWidget(self.brand)
        self.source = QComboBox()
        self.source.setAccessibleName("Источник профиля")
        self.source.addItem("Все источники", "")
        self.source.addItem("Xiaomi OTA", "Xiaomi OTA")
        self.source.addItem("mtkclient", "mtkclient")
        self.source.setFixedSize(160, 36)
        controls.addWidget(self.source)
        body.addLayout(controls)

        self.table = t = QTableView()
        t.setObjectName("zipFiles")
        t.setAccessibleName("Список доступных прелоудеров")
        t.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        t.setMinimumHeight(72)
        self.model = Results(t)
        t.setModel(self.model)
        t.setAlternatingRowColors(True)
        t.setShowGrid(False)
        t.setWordWrap(False)
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        t.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        t.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        t.verticalHeader().hide()
        t.verticalHeader().setDefaultSectionSize(35)
        header = t.horizontalHeader()
        header.setHighlightSections(False)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        t.setColumnWidth(1, 142)
        t.setColumnWidth(2, 175)
        t.setColumnWidth(3, 124)
        body.addWidget(t, 1)
        self.empty = label("Совпадений нет. Измените фильтры или выберите штатный файл с ПК.", "muted", True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        body.addWidget(self.empty, 1)
        self.detail, info = pane(margin=12, spacing=4)
        self.name = narrow(FitLabel("", "strong"), 0)
        self.project = narrow(FitLabel("", "note"), 0)
        self.files = narrow(FitLabel("", "note"), 0)
        for obj in (self.name, self.project, self.files):
            obj.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            info.addWidget(obj)
        body.addWidget(self.detail)
        foot = QHBoxLayout()
        foot.setSpacing(8)
        self.file = Button(" Файл с ПК", symbol="open")
        self.file.clicked.connect(self.use_file)
        foot.addWidget(self.file)
        foot.addStretch()
        back = Button("Отмена", "tab")
        back.clicked.connect(self.reject)
        foot.addWidget(back)
        self.choose = Button(" Выбрать профиль", "primary", symbol="check")
        self.choose.clicked.connect(self.accept)
        foot.addWidget(self.choose)
        for button in (self.file, back, self.choose):
            button.setFixedHeight(36)
        body.addLayout(foot)
        self.shortcut = QShortcut(QKeySequence.StandardKey.Find, self)
        self.shortcut.activated.connect(self.focus_search)
        self.brand.currentIndexChanged.connect(self.filter)
        self.source.currentIndexChanged.connect(self.filter)
        self.search.textChanged.connect(self.filter)
        self.search.returnPressed.connect(self.first)
        self.table.selectionModel().currentChanged.connect(self.describe)
        self.table.activated.connect(self.accept)
        self.filter()
        self.focus_search()

    def focus_search(self):
        self.search.setFocus()
        self.search.selectAll()

    def filter(self, *_):
        words = [normalized(word) for word in self.search.text().split()]
        brand, source = self.brand.currentData(), self.source.currentData()
        rows = [p for p, original, compact in self.rows if
                (not source or p.source == source) and
                (not brand or p.brand == brand or p.stock and brand in ("Redmi", "POCO", "Xiaomi")
                 and (brand.casefold() in p.title.casefold() or brand == "Xiaomi")) and
                matches(p, original, compact, words)]
        self.model.set_rows(rows)
        self.stats.setText(f"{len(rows)} из {len(self.rows)}")
        self.table.setVisible(bool(rows))
        self.empty.setVisible(not rows)
        self.table.scrollToTop()
        # A match is a suggestion, never a choice. Restore only an explicit previous choice.
        if self.active:
            for i, p in enumerate(rows):
                if p.uid == self.active:
                    self.table.setCurrentIndex(self.model.index(i, 0))
                    self.table.scrollTo(self.table.currentIndex())
                    break
        self.describe()

    def first(self):
        if self.model.rows:
            self.table.setCurrentIndex(self.model.index(0, 0))
            self.table.setFocus()

    def current(self):
        index = self.table.currentIndex()
        if index.isValid() and index.row() < len(self.model.rows):
            return self.model.rows[index.row()]
        return None

    def describe(self, *_):
        row = self.current()
        self.project.setStyleSheet("")
        self.choose.setEnabled(row is not None and not row.limitation)
        if row is None:
            self.name.setText("Сверьте модель, плату и ревизию памяти")
            self.project.setText("Профиль передаёт DA только параметры DRAM. Загрузчик на телефоне не перезаписывается.")
            self.files.setText("Xiaomi OTA — из прошивки производителя. Для mtkclient ориентируйтесь на код платы.")
            self.files.setToolTip("")
            return
        self.name.setText(row.label)
        meta = f"Плата  {row.project}   ·   EMI v{row.version:02}   ·   Записей {row.count}"
        if row.chip:
            meta += "   ·   "+row.chip
        self.project.setText(row.limitation or meta+"   ·   Сверьте ревизию памяти")
        if row.limitation:
            self.project.setStyleSheet("color:#ffba78")
        self.files.setText(f"{row.source}   ·   {', '.join(row.names)}   ·   SHA-256 EMI  {row.digest[:12]}")
        aliases = ("\nОбозначения   " + ", ".join(row.aliases)) if row.aliases else ""
        self.files.setToolTip("\n".join(row.names) + aliases + "\nSHA-256 EMI    " + row.digest)

    def accept(self, *_):
        self.chosen = self.current()
        if self.chosen is not None and not self.chosen.limitation:
            super().accept()

    def use_file(self):
        self.manual = True
        super().accept()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if hasattr(self, "table"):
            self.table.setColumnHidden(3, self.width() < 770)
            self.table.setColumnWidth(1, 114 if self.width() < 700 else 142)
            self.table.verticalHeader().setDefaultSectionSize(31 if self.height() < 515 else 35)
            self.layout().setSpacing(7 if self.height() < 515 else 12)


class PreloaderPicker(QComboBox):
    changed = pyqtSignal()
    manualRequested = pyqtSignal()

    def __init__(self, parent):
        super().__init__(parent)
        narrow(self, 110)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(4)
        self.setFixedHeight(32)
        self.setAccessibleName("Прелоудер для DRAM")
        self.setPlaceholderText("Выбрать модель…")
        self.profile = self.dialog = None
        self.setToolTip("Выбрать профиль DRAM для XFlash по модели, проекту или сборке")

    def select(self, row=None, path=None):
        with QSignalBlocker(self):
            self.clear()
            self.profile = row
            if row:
                self.addItem(row.title, row.uid)
                self.setToolTip(row.label + "\n" + row.project + "   ·   " + row.source)
            elif path:
                self.addItem(path.name)
                self.setToolTip(str(path))
            else:
                self.setToolTip("Выбрать профиль DRAM по модели, проекту или сборке")
            self.setCurrentIndex(0 if self.count() else -1)
        self.changed.emit()

    def showPopup(self):
        if not self.isEnabled() or not self.isVisible() or self.dialog:
            return
        try:
            self.dialog = ProfileDialog(self.window(), self.profile.uid if self.profile else None)
        except (ValueError, OSError) as exc:
            notice(self, "Каталог недоступен", str(exc))
            return
        self.dialog.finished.connect(self.finished)
        self.dialog.open()

    def hidePopup(self):
        if self.dialog is not None:
            self.dialog.reject()
        super().hidePopup()

    def finished(self, status):
        dialog, self.dialog = self.dialog, None
        super().hidePopup()
        dialog.deleteLater()
        if status == QDialog.DialogCode.Accepted:
            if dialog.manual:
                self.manualRequested.emit()
            elif dialog.chosen:
                self.select(dialog.chosen)

    def wheelEvent(self, event):
        event.ignore()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Enter, Qt.Key.Key_Return, Qt.Key.Key_F4,
                           Qt.Key.Key_Down, Qt.Key.Key_Up):
            self.showPopup()
        else:
            super().keyPressEvent(event)
