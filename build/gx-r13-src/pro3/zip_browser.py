"""Virtual ZIP table. Never interpret an archive label as a host path or a command."""
from __future__ import annotations

from PyQt6.QtCore import QAbstractTableModel, QModelIndex, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QKeySequence
from PyQt6.QtWidgets import (QAbstractItemView, QApplication, QDialog, QHeaderView, QHBoxLayout,
                             QLineEdit, QPlainTextEdit, QSizePolicy, QTableView, QVBoxLayout, QWidget)

from pro_ui import ACCENT, Button, FitLabel, dark_caption, glyph, icon, label
from . import zip_index
from .firmware import pretty
from .panels import narrow, small
from .work import Task

Role = Qt.ItemDataRole
ALIGN = Qt.AlignmentFlag


class Members(QAbstractTableModel):
    HEAD = ("Имя", "Размер", "В архиве", "Сжатие", "CRC32 ZIP")
    KEYS = (lambda e: e.path.casefold(), lambda e: e.size, lambda e: e.packed,
            lambda e: e.compression, lambda e: e.crc)

    def __init__(self, parent):
        super().__init__(parent)
        self.rows = []
        self.column = 0
        self.desc = False
        self.searching = False
        self.icons = {key: icon(key, tint, 17) for key, tint in (
            ("folder", ACCENT), ("drive", "#92b9ff"), ("file", "#b3b7c1"),
            ("report", "#74dab9"), ("alert", "#ffae6f"), ("package", "#bfa9ff"))}
        self.mono = QFont("JetBrains Mono")
        self.mono.setPixelSize(12)

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.HEAD)

    def headerData(self, section, orientation, role):
        if orientation == Qt.Orientation.Horizontal and 0 <= section < len(self.HEAD):
            if role == Role.DisplayRole:
                return "Путь" if not section and self.searching else self.HEAD[section]
            if role == Role.ToolTipRole and section == 4:
                return "CRC32 из каталога ZIP. Проверка содержимого файлов выполняется в «Рекавери»."
            if role == Role.TextAlignmentRole:
                return (ALIGN.AlignVCenter | (ALIGN.AlignLeft if not section else ALIGN.AlignCenter)).value
        return None

    def data(self, index, role):
        if not index.isValid() or index.row() >= len(self.rows):
            return None
        entry = self.rows[index.row()]
        col = index.column()
        if role == Role.DisplayRole:
            if not col:
                return entry.path if self.searching or entry.warning else entry.name
            if col < 3:
                return pretty(entry.size if col == 1 else entry.packed)
            return entry.compression if col == 3 else entry.crc or "—"
        if role == Role.ToolTipRole:
            # Leading text prevents Qt from interpreting names as rich text.
            return f"ZIP / {entry.path}\n{entry.size:,} Б" + (
                "\n" + entry.warning if entry.warning else "\nОткрыть папку" if entry.folder else
                "\nОткрыть текст" if entry.can_read else "")
        if role == Role.TextAlignmentRole:
            return (ALIGN.AlignVCenter | (ALIGN.AlignLeft if not col else ALIGN.AlignCenter)).value
        if role == Role.FontRole and col == 4:
            return self.mono
        if role == Role.ForegroundRole:
            if entry.warning:
                return QColor("#ffba7d")
            if col in (3, 4):
                return QColor("#adb3c1")
        if role == Role.DecorationRole and not col:
            kind = ("alert" if entry.warning else "folder" if entry.folder else "report" if entry.can_read
                    else "drive" if entry.name.lower().endswith((".img", ".bin", ".dat", ".br", ".mbn"))
                    else "package" if entry.name.lower().endswith((".zip", ".gz", ".xz")) else "file")
            return self.icons[kind]
        return None

    def set_rows(self, rows, searching=False):
        self.beginResetModel()
        self.rows = list(rows)
        self.searching = searching
        self._order()
        self.endResetModel()

    def _order(self):
        self.rows.sort(key=self.KEYS[self.column], reverse=self.desc)
        if not self.searching:
            self.rows.sort(key=lambda e: not e.folder)

    def sort(self, column, order=Qt.SortOrder.AscendingOrder):
        if 0 <= column < len(self.HEAD):
            self.column, self.desc = column, order == Qt.SortOrder.DescendingOrder
            self.beginResetModel()
            self._order()
            self.endResetModel()


class TextPreview(QDialog):
    def __init__(self, parent, path, identity, item):
        super().__init__(parent)
        self.setWindowTitle("Просмотр файла в ZIP")
        dark_caption(self)
        rect = self.screen().availableGeometry()
        self.resize(min(800, rect.width()-40), min(545, rect.height()-72))
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 17)
        root.setSpacing(12)
        top = QHBoxLayout()
        top.addWidget(glyph("report", "#63ddb1", 19, "#19352e", 39))
        detail = QVBoxLayout()
        detail.addWidget(narrow(FitLabel(item.name, "section", middle=True)))
        detail.addWidget(narrow(FitLabel("ZIP / " + item.path, middle=True)))
        top.addLayout(detail, 1)
        top.addWidget(label(pretty(item.size), "key"), 0, ALIGN.AlignVCenter)
        root.addLayout(top)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.text.setAccessibleName("Текст из архива")
        self.text.setPlaceholderText("Чтение текста…")
        root.addWidget(self.text, 1)
        bottom = QHBoxLayout()
        self.status = narrow(FitLabel("Только чтение"))
        bottom.addWidget(self.status, 1)
        self.copy = Button(" Копировать", symbol="copy")
        self.copy.setEnabled(False)
        self.copy.clicked.connect(self.copy_all)
        bottom.addWidget(self.copy)
        close = Button("Закрыть")
        close.clicked.connect(self.accept)
        bottom.addWidget(close)
        root.addLayout(bottom)
        self.job = Task(self, lambda _: zip_index.preview(path, identity, item),
                        self.display, self.failed)

    def display(self, text):
        self.text.setPlainText(text)
        self.text.setPlaceholderText("Пустой файл")
        self.copy.setEnabled(bool(text))
        self.status.setText("Только чтение   ·   Файл на диск не извлекался")

    def failed(self, exc):
        self.text.setPlaceholderText(str(exc) or "Не удалось показать файл.")
        self.status.setText("Просмотр недоступен")
        self.status.setStyleSheet("color:#ffba7d")

    def copy_all(self):
        QApplication.clipboard().setText(self.text.toPlainText())
        self.status.setText("Текст скопирован")


class ZipTable(QTableView):
    def __init__(self, browser):
        super().__init__(browser)
        self.browser = browser

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Backspace and not event.modifiers():
            self.browser.parent_folder()
        elif event.matches(QKeySequence.StandardKey.Copy):
            self.browser.copy_path()
        else:
            super().keyPressEvent(event)


class ArchiveBrowser(QWidget):
    def __init__(self, analyzer):
        super().__init__()
        self.analyzer = analyzer
        self.directory = self.identity = None
        self.folder = ""
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(10)
        bar = QHBoxLayout()
        bar.setSpacing(7)
        self.up = small("up", "На уровень выше   ·   Backspace", self.parent_folder)
        bar.addWidget(self.up)
        self.root = Button(" Архив", "tab", symbol="package")
        self.root.setFixedHeight(34)
        self.root.setToolTip("К началу архива")
        self.root.clicked.connect(lambda: self.navigate(""))
        bar.addWidget(self.root)
        self.trail = narrow(FitLabel(""), 0)
        bar.addWidget(self.trail, 4)
        self.query = QLineEdit()
        self.query.setFixedHeight(35)
        self.query.setClearButtonEnabled(True)
        self.query.setMaxLength(320)
        self.query.setMinimumWidth(212)
        self.query.setMaximumWidth(360)
        self.query.addAction(icon("search"), QLineEdit.ActionPosition.LeadingPosition)
        self.query.setPlaceholderText("Поиск по всему ZIP   ·   Ctrl+F")
        self.query.setAccessibleName("Поиск по пути файла в архиве")
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(110)
        self.timer.timeout.connect(self.refresh)
        self.query.textChanged.connect(lambda _: self.timer.start())
        self.query.returnPressed.connect(self.first_match)
        bar.addWidget(self.query, 3)
        col.addLayout(bar)

        self.table = ZipTable(self)
        self.table.setObjectName("zipFiles")
        self.table.setAccessibleName("Содержимое архива")
        self.table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        self.table.setMinimumHeight(78)
        self.model = Members(self.table)
        self.table.setModel(self.model)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(35)
        header = self.table.horizontalHeader()
        header.setHighlightSections(False)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for i, size in enumerate((106, 116, 113, 109), 1):
            self.table.setColumnWidth(i, size)
        header.setSortIndicator(0, Qt.SortOrder.AscendingOrder)
        self.table.setSortingEnabled(True)
        self.table.activated.connect(self.activate)
        self.table.selectionModel().currentChanged.connect(self.controls)
        self.model.modelReset.connect(self.controls)
        self.empty = label("", "note", True)
        self.empty.setAlignment(ALIGN.AlignCenter)
        col.addWidget(self.table, 1)
        col.addWidget(self.empty, 1)
        bottom = QHBoxLayout()
        bottom.setSpacing(7)
        self.detail = narrow(FitLabel("", "muted", middle=True), 0)
        bottom.addWidget(self.detail, 1)
        self.copy = small("copy", "Скопировать путь в ZIP   ·   Ctrl+C", self.copy_path)
        bottom.addWidget(self.copy)
        self.open = Button(" Открыть", symbol="open")
        self.open.setFixedHeight(34)
        self.open.clicked.connect(lambda: self.activate(self.table.currentIndex()))
        bottom.addWidget(self.open)
        self.save = Button(" Сохранить список", symbol="report")
        self.save.setFixedHeight(34)
        self.save.clicked.connect(analyzer.export_files)
        self.save.setToolTip("Сохранить перечень файлов из всего ZIP в TXT")
        bottom.addWidget(self.save)
        col.addLayout(bottom)
        self.set_directory(None, None)

    def set_directory(self, directory, identity):
        self.directory, self.identity = directory, identity
        self.save.setEnabled(False)
        self.navigate("")

    def navigate(self, folder):
        if folder and (not self.directory or folder not in self.directory.children):
            return
        self.folder = folder
        self.query.clear()
        self.refresh()

    def parent_folder(self):
        if self.query.text():
            self.query.clear()
            self.refresh()
        elif self.folder:
            previous = self.folder
            folder = previous.rstrip("/").rpartition("/")[0]
            self.navigate(folder + "/" if folder else "")
            index = next((i for i, row in enumerate(self.model.rows) if row.path == previous), None)
            if index is not None:
                self.table.setCurrentIndex(self.model.index(index, 0))

    def focus_search(self):
        self.query.setFocus()
        self.query.selectAll()

    def first_match(self):
        self.refresh()
        if self.model.rows:
            self.table.setCurrentIndex(self.model.index(0, 0))
            self.table.setFocus()

    def refresh(self):
        self.timer.stop()
        text = self.query.text().strip().casefold()
        rows = ()
        if self.directory:
            if text:
                rows = (m for m in self.directory.members if text in m.path.casefold())
            else:
                rows = self.directory.children[self.folder]
        self.model.set_rows(rows, bool(text))
        self.table.scrollToTop()
        self.up.setEnabled(bool(self.folder or text))
        self.trail.setText(" /   Результаты поиска" if text else " /   " + self.folder.rstrip("/").replace("/", "   /   ")
                           if self.folder else " /")
        self.empty.setText("Совпадений нет. Измените запрос." if text else
                           "Здесь нет файлов." if self.folder else "В архиве нет файлов.")
        self.empty.setVisible(not self.model.rows)
        self.table.setVisible(bool(self.model.rows))
        self.controls()

    def current(self):
        ix = self.table.currentIndex()
        return self.model.rows[ix.row()] if ix.isValid() and ix.row() < len(self.model.rows) else None

    def controls(self, *_):
        item = self.current()
        ota = getattr(self.analyzer, "ota", None)
        inside = item and ota and ota.manifest and ota.manifest.entry == item
        self.open.setEnabled(bool(item and (item.folder or item.can_read or inside)))
        self.copy.setEnabled(bool(item))
        self.open.setText(" Разделы" if inside else " Открыть текст" if item and item.can_read else " Открыть")
        self.open.setToolTip("Открыть разделы payload.bin" if inside else "Открыть папку или просмотреть текст до 256 КБ   ·   Enter")
        n = len(self.model.rows)
        if item:
            prefix = item.warning or f"{item.size:,} Б".replace(",", " ")
            text = prefix + "   ·   " + item.path
        elif self.model.searching:
            text = f"Найдено файлов — {n}"
        else:
            text = f"В папке — {n}   ·   Двойной щелчок открывает папки и текст"
        self.detail.setText(text)

    def activate(self, index):
        if not index.isValid() or index.row() >= len(self.model.rows):
            return
        item = self.model.rows[index.row()]
        if item.folder:
            self.navigate(item.path)
        elif self.analyzer.ota.manifest and self.analyzer.ota.manifest.entry == item:
            self.analyzer.show_files(2)
        elif item.name.lower() == "payload.bin":
            self.detail.setText(self.analyzer.result.ota_issue if self.analyzer.result else "Проверяем payload.bin…")
        elif item.can_read:
            dialog = TextPreview(self, self.analyzer.path, self.identity, item)
            try:
                dialog.exec()
            finally:
                dialog.deleteLater()
        else:
            self.detail.setText(item.warning or "Доступен просмотр текста до 256 КБ. Этот файл не открывается.")

    def copy_path(self):
        item = self.current()
        if item:
            QApplication.clipboard().setText(item.path)
            self.detail.setText("Путь скопирован   ·   " + item.path)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.table.setColumnHidden(3, self.width() < 710)
        self.table.setColumnHidden(4, self.width() < 545)
        self.table.setColumnHidden(2, self.width() < 450)
        self.table.verticalHeader().setDefaultSectionSize(31 if self.height() < 260 else 36)
