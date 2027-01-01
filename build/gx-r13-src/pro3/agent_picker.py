"""A searchable DA dropdown. Typing filters the list, never changes the active DA."""
from PyQt6.QtCore import QEvent, QPoint, QSize, Qt, QSignalBlocker
from PyQt6.QtWidgets import (QAbstractItemView, QComboBox, QFrame, QHBoxLayout, QLineEdit,
                             QListWidget, QListWidgetItem, QVBoxLayout)
from pro_ui import icon, label
from .panels import narrow


class AgentPicker(QComboBox):
    def __init__(self):
        super().__init__()
        narrow(self, 179)
        self.setFixedHeight(34)
        self.setAccessibleName("Выбор DA по модели и процессору")
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(4)
        self.popup = QFrame(self, Qt.WindowType.Popup)
        self.popup.setObjectName("agents")
        self.popup.setStyleSheet("""
            QFrame#agents {background:#191a20; border:1px solid #41434b; border-radius:11px;}
            QListWidget {background:#191a20; outline:none; border:none; font-size:13px;}
            QListWidget::item {border-radius:7px; padding-left:6px; color:#dddfe6;}
            QListWidget::item:hover {background:#272932;}
            QListWidget::item:selected {background:#40291e; color:#ff9e65;}
        """)
        box = QVBoxLayout(self.popup)
        box.setContentsMargins(10,10,10,9)
        box.setSpacing(6)
        self.query = QLineEdit()
        self.query.setPlaceholderText("Модель, кодовое имя или процессор")
        self.query.setAccessibleName("Поиск агента")
        self.query.setClearButtonEnabled(True)
        self.query.setFixedHeight(34)
        self.query.addAction(icon("search"), QLineEdit.ActionPosition.LeadingPosition)
        box.addWidget(self.query)
        self.results = QListWidget()
        self.results.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.results.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.results.setMouseTracking(True)
        self.results.setIconSize(QSize(16,16))
        box.addWidget(self.results,1)
        bottom = QHBoxLayout()
        self.stats = label("", "ready")
        bottom.addWidget(self.stats)
        bottom.addStretch(1)
        bottom.addWidget(label("Enter    Выбрать     ·     Esc    Закрыть"))
        box.addLayout(bottom)
        self.query.textChanged.connect(self.rebuild)
        self.results.itemClicked.connect(self.pick)
        for obj in (self.query, self.results, self.popup):
            obj.installEventFilter(self)

    def rebuild(self):
        query = self.query.text().casefold().split()
        self.results.clear()
        pos = -1
        for i in range(self.count()):
            text, data = self.itemText(i), self.itemData(i)
            keywords, symbol, tint = text, "chip", "#abb3c6"
            if isinstance(data, dict):
                keywords += " " + " ".join(data["projects"]) + " " + data["id"] + " " + data["bundled"]
                if data["tested"]:
                    symbol, tint = "shield", "#64e2c4"
            elif data == "auto":
                symbol, tint = "scan", "#62dcb0"
                keywords += " auto detect определение автоподбор"
            elif data == "universal":
                symbol, tint = "layers", "#b7adfb"
            else:
                symbol = "folder"
            if not all(token in keywords.casefold() for token in query):
                continue
            row = QListWidgetItem(icon(symbol, tint, 16), text)
            row.setSizeHint(QSize(0,34))
            row.setData(Qt.ItemDataRole.UserRole, i)
            row.setToolTip(keywords.strip())
            if i == self.currentIndex():
                pos = self.results.count()
            self.results.addItem(row)
        count = self.results.count()
        if count:
            self.results.setCurrentRow(pos if pos >= 0 and not query else 0)
            if query or pos < 0:
                self.results.scrollToTop()
        self.stats.setText(f"Найдено   {count}" if count else "Совпадений нет")

    def showPopup(self):
        if not self.isEnabled() or self.popup.isVisible():
            return
        with QSignalBlocker(self.query):
            self.query.clear()
        self.rebuild()
        screen = self.screen().availableGeometry()
        a = self.mapToGlobal(QPoint(0,0))
        below = screen.bottom() - a.y() - self.height() - 7
        above = a.y() - screen.top() - 7
        width = min(max(self.width(), 472), screen.width()-8)
        height = min(90 + min(9, max(2, self.count()))*34, max(above, below))
        x = max(screen.left(), min(a.x(), screen.right()-width))
        y = a.y()+self.height()+4 if below >= height else a.y()-height-4
        self.popup.setGeometry(x,y,width,height)
        self.popup.show()
        self.query.setFocus()
        if self.results.currentItem() and self.currentData() != "universal":
            self.results.scrollToItem(self.results.currentItem())
        else:
            self.results.scrollToTop()

    def hidePopup(self):
        self.popup.hide()
        super().hidePopup()

    def pick(self, item):
        if item is None:
            return
        row = item.data(Qt.ItemDataRole.UserRole)
        if 0 <= row < self.count() and self.itemText(row) == item.text():
            self.hidePopup()
            self.setCurrentIndex(row)
            self.activated.emit(row)

    def wheelEvent(self, e):
        # A stray wheel movement over a closed combo must never change the DA.
        e.ignore()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space,
                           Qt.Key.Key_Down, Qt.Key.Key_Up, Qt.Key.Key_F4):
            self.showPopup()
            return
        if event.text().isprintable() and event.text().strip() and not event.modifiers() & (
                Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier):
            self.showPopup()
            self.query.setText(event.text())
            return
        if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Home, Qt.Key.Key_End,
                           Qt.Key.Key_PageDown, Qt.Key.Key_PageUp):
            event.ignore()
            return
        super().keyPressEvent(event)

    def eventFilter(self, obj, e):
        if e.type() == QEvent.Type.KeyPress:
            key = e.key()
            if key == Qt.Key.Key_Escape:
                self.hidePopup()
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.pick(self.results.currentItem())
                return True
            if obj is self.query and key in (Qt.Key.Key_Down, Qt.Key.Key_Up):
                step = 1 if key == Qt.Key.Key_Down else -1
                self.results.setCurrentRow(max(0,min(self.results.count()-1,self.results.currentRow()+step)))
                return True
        return super().eventFilter(obj,e)
