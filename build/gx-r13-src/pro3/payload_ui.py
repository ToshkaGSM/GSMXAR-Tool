"""Local Android OTA partition picker. No connection to the ADB / MTK writers."""
from PyQt6.QtCore import QSignalBlocker, Qt, QUrl
from PyQt6.QtGui import QColor, QDesktopServices, QKeySequence
from PyQt6.QtWidgets import (QAbstractItemView, QHeaderView, QHBoxLayout, QLineEdit,
                             QSizePolicy, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from pro_ui import Button, FitLabel, icon, label
from .firmware import pretty
from .panels import narrow, small

FLAG, STATE = Qt.ItemFlag, Qt.CheckState


class PartitionTable(QTableWidget):
    def __init__(self, panel):
        super().__init__(0, 5, panel)
        self.panel = panel

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.StandardKey.SelectAll):
            self.panel.mark(True)
        elif event.key() == Qt.Key.Key_Space and not event.modifiers():
            index = self.currentRow()
            if index >= 0 and not self.isRowHidden(index) and not event.isAutoRepeat():
                item = self.item(index, 0)
                if item.flags() & FLAG.ItemIsUserCheckable:
                    item.setCheckState(STATE.Unchecked if item.checkState() == STATE.Checked else STATE.Checked)
        else:
            super().keyPressEvent(event)


class PayloadPanel(QWidget):
    def __init__(self, analyzer):
        super().__init__()
        self.analyzer = analyzer
        self.manifest = self.folder = None
        self.allowed = False
        self.locked = False
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(10)
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.query = QLineEdit()
        self.query.setFixedHeight(35)
        self.query.setClearButtonEnabled(True)
        self.query.setMaxLength(64)
        self.query.setMinimumWidth(140)
        self.query.setMaximumWidth(360)
        self.query.addAction(icon("search"), QLineEdit.ActionPosition.LeadingPosition)
        self.query.setAccessibleName("Поиск по именам разделов payload.bin")
        self.query.setPlaceholderText("Найти раздел   ·   Ctrl+F")
        self.query.textChanged.connect(self.filter)
        bar.addWidget(self.query, 3)
        self.stats = narrow(FitLabel("", "muted"), 0)
        bar.addWidget(self.stats, 2)
        self.all = Button("Выбрать все", "tab")
        self.all.clicked.connect(lambda: self.mark(True))
        self.clear = Button("Снять выбор", "tab")
        self.clear.clicked.connect(lambda: self.mark(False))
        for button in (self.all, self.clear):
            button.setFixedHeight(34)
            bar.addWidget(button)
        col.addLayout(bar)

        self.table = t = PartitionTable(self)
        t.setObjectName("zipFiles")
        t.setAccessibleName("Разделы payload.bin")
        t.setHorizontalHeaderLabels(("Раздел", "Образ", "В OTA", "Операции", "Извлечение"))
        t.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        t.setMinimumHeight(78)
        t.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        t.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        t.setAlternatingRowColors(True)
        t.setShowGrid(False)
        t.setWordWrap(False)
        t.verticalHeader().hide()
        t.verticalHeader().setDefaultSectionSize(35)
        h = t.horizontalHeader()
        h.setHighlightSections(False)
        h.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        h.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for pos, width in enumerate((106, 106, 166, 218), 1):
            t.setColumnWidth(pos, width)
        t.itemChanged.connect(self.changed)
        self.all.setToolTip("Выбрать все доступные разделы в текущем списке   ·   Ctrl+A")
        self.clear.setToolTip("Снять все отметки, в том числе скрытые поиском")
        col.addWidget(t, 1)
        self.empty = label("Такого раздела нет в этом обновлении.", "note")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        col.addWidget(self.empty, 1)

        foot = QHBoxLayout()
        foot.setSpacing(8)
        self.hint = narrow(FitLabel("", "muted"), 0)
        foot.addWidget(self.hint, 1)
        self.report = small("report", "Сохранить список разделов и суммы в TXT", analyzer.export)
        foot.addWidget(self.report)
        self.show_folder = Button(" Открыть папку", symbol="folder")
        self.show_folder.setFixedHeight(36)
        self.show_folder.clicked.connect(self.open_folder)
        foot.addWidget(self.show_folder)
        self.extract = Button(" Извлечь .img", "primary", symbol="save")
        self.extract.setFixedHeight(36)
        self.extract.setToolTip("Выбрать папку на компьютере для отмеченных образов")
        self.extract.clicked.connect(analyzer.pick_export)
        foot.addWidget(self.extract)
        col.addLayout(foot)
        self.set_manifest(None)

    def set_manifest(self, manifest):
        self.manifest = manifest
        self.folder = None
        self.allowed = False
        self.show_folder.hide()
        self.rows = manifest.partitions if manifest else ()
        with QSignalBlocker(self.query):
            self.query.clear()
        with QSignalBlocker(self.table):
            self.table.setRowCount(0)
            self.table.setRowCount(len(self.rows))
            for i, part in enumerate(self.rows):
                status = part.reason or ("С проверкой SHA-256" if part.digest else "Без эталонной суммы")
                tip = (f"{part.name}.img   ·   {part.size:,} Б\n{part.methods}   ·   Операций — {len(part.operations)}"
                       f"\n{status}\n{part.digest.hex()}").replace(",", " ").rstrip()
                for j, text in enumerate((part.name, pretty(part.size), pretty(part.packed), part.methods, status)):
                    cell = QTableWidgetItem(text)
                    flags = FLAG.ItemIsEnabled | FLAG.ItemIsSelectable
                    if j == 0 and not part.reason:
                        flags |= FLAG.ItemIsUserCheckable
                        cell.setCheckState(STATE.Unchecked)
                    cell.setFlags(flags)
                    if j in (1, 2):
                        cell.setTextAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight)
                    if j == 4:
                        cell.setForeground(QColor("#ffb67e" if part.reason or not part.digest else "#6cddbb"))
                    elif part.reason or j in (2, 3):
                        cell.setForeground(QColor("#aeb3c0"))
                    cell.setToolTip(tip)
                    self.table.setItem(i, j, cell)
        self.table.scrollToTop()
        self.filter()

    def focus_search(self):
        self.query.setFocus()
        self.query.selectAll()

    def filter(self):
        word = self.query.text().casefold().strip()
        n = 0
        for i, row in enumerate(self.rows):
            name = row.name.casefold()
            hidden = word != name + ".img" if word.endswith(".img") else word not in name
            self.table.setRowHidden(i, hidden)
            n += not hidden
        self.stats.setText(f"Найдено — {n} из {len(self.rows)}" if word else
                           f"payload.bin   ·   Блок {pretty(self.manifest.block_size)}" if self.manifest else "")
        self.table.setVisible(bool(n))
        self.empty.setVisible(not n)
        self.all.setText("Все найденные" if word else "Выбрать все")
        self.changed()

    def mark(self, yes):
        with QSignalBlocker(self.table):
            for i, row in enumerate(self.rows):
                if not row.reason and (not yes or not self.table.isRowHidden(i)):
                    self.table.item(i, 0).setCheckState(STATE.Checked if yes else STATE.Unchecked)
        self.changed()

    def selected(self):
        return [r for i, r in enumerate(self.rows)
                if not r.reason and self.table.item(i, 0).checkState() == STATE.Checked]

    def set_locked(self, locked):
        self.locked = locked
        self.table.setEnabled(not locked)
        self.query.setEnabled(not locked)
        self.changed()

    def changed(self, *_):
        chosen = self.selected()
        self.extract.setEnabled(bool(chosen and self.allowed and not self.locked))
        self.clear.setEnabled(bool(chosen and not self.locked))
        self.all.setEnabled(not self.locked and any(not p.reason and not self.table.isRowHidden(i)
            and self.table.item(i, 0).checkState() != STATE.Checked for i, p in enumerate(self.rows)))
        self.report.setEnabled(self.analyzer.result is not None and not self.locked)
        if self.locked:
            text = "Идёт запись образов на ПК. Телефон не используется."
        elif not self.analyzer.result:
            text = "Можно отметить разделы. Извлечение станет доступно после анализа."
        elif not self.allowed:
            text = "Проверьте контрольную сумму на вкладке «Суммы»."
        elif chosen:
            text = f"Выбрано — {len(chosen)}   ·   {pretty(sum(p.size for p in chosen))}"
            hidden = sum(self.table.isRowHidden(i) and self.table.item(i, 0).checkState() == STATE.Checked
                         for i in range(len(self.rows)))
            if hidden:
                text += f"   ·   Скрыто фильтром — {hidden}"
            if self.manifest.entry and self.manifest.entry.method:
                text += "   ·   Временно ещё " + pretty(self.manifest.entry.size)
            if any(not p.digest for p in chosen):
                text += "   ·   Есть образы без эталона"
        elif not any(not p.reason for p in self.rows):
            text = "Нет самостоятельных образов. Проверьте столбец «Извлечение»."
        else:
            text = "Отметьте разделы для сохранения на ПК."
        self.hint.setText(text)

    def completed(self, result):
        self.folder = result.folder
        self.show_folder.setToolTip(str(result.folder))
        self.show_folder.show()

    def open_folder(self):
        if not (self.folder and self.folder.is_dir() and not self.folder.is_symlink()
                and self.folder.resolve() == self.folder
                and QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.folder)))):
            self.hint.setText("Не удалось открыть папку. " + str(self.folder))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.table.setColumnHidden(2, self.width() < 810)
        self.table.setColumnHidden(3, self.width() < 680)
        self.table.setColumnWidth(4, 195 if self.width() < 650 else 218)
        self.table.verticalHeader().setDefaultSectionSize(31 if self.height() < 260 else 36)
