"""Fastboot bootloader overview, partition inventory and deliberate confirmation."""
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QDialog, QFileDialog, QFrame,
                             QGridLayout, QHBoxLayout, QHeaderView, QLineEdit, QScrollArea, QStackedWidget,
                             QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from pro_ui import ACCENT, MINT, Button, FitLabel, dark_caption, glyph, icon, label, pane, rule
from . import bootloader as boot, records
from .analyzer import export_text
from .firmware import pretty
from .panels import narrow, small
from .work import Task

WARN = "#ffc17c"
MUTED = "#b5bac5"
TITLE = {"unlock": "Разблокировка", "lock": "Блокировка", "info": "Состояние загрузчика"}


def _scroll():
    view = QScrollArea()
    view.setWidgetResizable(True)
    view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    view.setFrameShape(QFrame.Shape.NoFrame)
    canvas = QWidget()
    box = QVBoxLayout(canvas)
    box.setContentsMargins(0, 0, 5, 0)
    box.setSpacing(11)
    view.setWidget(canvas)
    return view, box


class BootloaderDialog(QDialog):
    def __init__(self, owner, mode="info"):
        super().__init__(owner)
        self.owner, self.mode = owner, mode if mode in TITLE else "info"
        self.operation = None
        self.snapshot = self.task = None
        self.busy = False
        self.setWindowTitle("GSMXAR Tool  ·  Загрузчик")
        dark_caption(self)
        available = self.screen().availableGeometry()
        self.resize(min(836, available.width()-30), min(592, available.height()-60))
        self.setMinimumSize(568, 375)
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 17, 18, 15)
        root.setSpacing(12)
        top = QHBoxLayout()
        top.setSpacing(11)
        top.addWidget(glyph("lock", ACCENT, 23, "#39271e", 42))
        title = QVBoxLayout()
        title.setSpacing(2)
        self.heading = label("Загрузчик", "headline")
        self.target = narrow(FitLabel("Fastboot  /  USB"))
        title.addWidget(self.heading)
        title.addWidget(self.target)
        top.addLayout(title, 1)
        self.scan_btn = Button("Проверить", symbol="refresh")
        self.scan_btn.clicked.connect(self.scan)
        top.addWidget(self.scan_btn)
        self.copy_btn = small("copy", "Скопировать отчёт без серийного номера", self.copy)
        self.save_btn = small("save", "Сохранить отчёт без серийного номера", self.save)
        top.addWidget(self.copy_btn)
        top.addWidget(self.save_btn)
        root.addLayout(top)
        tabs = QHBoxLayout()
        self.summary_btn = Button("Сводка", "active", symbol="grid")
        self.parts_btn = Button("Слоты и разделы", "tab", symbol="layers")
        self.summary_btn.clicked.connect(lambda: self.switch(0))
        self.parts_btn.clicked.connect(lambda: self.switch(1))
        tabs.addWidget(self.summary_btn)
        tabs.addWidget(self.parts_btn)
        tabs.addStretch(1)
        self.intent = label("Fastboot USB", "muted")
        tabs.addWidget(self.intent)
        root.addLayout(tabs)
        self.pages = QStackedWidget()
        self.build_summary()
        self.build_parts()
        self.build_review()
        root.addWidget(self.pages, 1)
        self.status = label("", "note", True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        root.addWidget(self.status)
        root.addWidget(rule())
        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.close_btn = Button("Закрыть")
        self.close_btn.clicked.connect(self.reject)
        self.adb_btn = Button("Перейти в ADB", symbol="android")
        self.adb_btn.setToolTip("Открыть команду reboot bootloader в ADB. Запуск потребует отдельного подтверждения.")
        self.adb_btn.clicked.connect(self.adb)
        self.back_btn = Button("Назад")
        self.back_btn.clicked.connect(self.back)
        self.unlock_btn = Button("Разблокировать…", symbol="unlock")
        self.lock_btn = Button("Заблокировать…", symbol="lock")
        self.unlock_btn.clicked.connect(lambda: self.review("unlock"))
        self.lock_btn.clicked.connect(lambda: self.review("lock"))
        self.send_btn = Button("Отправить команду", "danger", symbol="shield")
        self.send_btn.clicked.connect(self.send)
        for widget in (self.close_btn, self.back_btn, self.adb_btn):
            footer.addWidget(widget)
        footer.addStretch(1)
        for widget in (self.unlock_btn, self.lock_btn, self.send_btn):
            footer.addWidget(widget)
        root.addLayout(footer)
        self.shortcut = QShortcut(QKeySequence.StandardKey.Find, self)
        self.shortcut.activated.connect(self.focus_search)
        self.reset()
        self.message("Для начала подключите один телефон в режиме Bootloader.")

    def build_summary(self):
        view, content = _scroll()
        cards = QHBoxLayout()
        cards.setSpacing(9)
        self.cards = []
        for symbol, title in (("usb", "Режим"), ("lock", "Загрузчик"), ("shield", "Разрешение OEM")):
            box, lay = pane(margin=13, spacing=9)
            line = QHBoxLayout()
            line.addWidget(glyph(symbol, ACCENT, 16))
            line.addWidget(label(title, "muted"), 1)
            lay.addLayout(line)
            value = narrow(FitLabel("—", "section"))
            lay.addWidget(value)
            cards.addWidget(box, 1)
            self.cards.append(value)
        content.addLayout(cards)
        box, lay = pane(margin=15, spacing=9)
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(10)
        self.facts = []
        for i, title in enumerate(("Продукт", "Активный слот", "Загрузчик", "Разделы", "Обновление", "Заряд достаточен")):
            row, col = divmod(i, 2)
            grid.addWidget(label(title), row, col * 2)
            value = narrow(FitLabel("—", "strong"), 35)
            grid.addWidget(value, row, col * 2 + 1)
            self.facts.append(value)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        lay.addLayout(grid)
        content.addWidget(box)
        self.guide = label("", "note", True)
        content.addWidget(self.guide)
        self.caution = label("Unlock и Lock могут стереть все данные. Блокировка с изменённой прошивкой "
                             "может помешать загрузке телефона.", "warning", True)
        content.addWidget(self.caution)
        content.addStretch()
        self.pages.addWidget(view)

    def build_parts(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.slot_info = label("", "note", True)
        lay.addWidget(self.slot_info)
        row = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setFixedHeight(34)
        self.query.addAction(icon("search"), QLineEdit.ActionPosition.LeadingPosition)
        self.query.setPlaceholderText("Раздел или тип    ·    Ctrl+F")
        self.query.setAccessibleName("Поиск по разделам Fastboot")
        self.query.setClearButtonEnabled(True)
        self.query.textChanged.connect(self.filter)
        row.addWidget(self.query, 1)
        self.count = label("", "ready")
        row.addWidget(self.count)
        self.compare_btn = Button("Сравнить с образом", symbol="folder")
        self.compare_btn.clicked.connect(self.compare)
        row.addWidget(self.compare_btn)
        lay.addLayout(row)
        self.table = QTableWidget(0, 5)
        self.table.setObjectName("zipFiles")
        self.table.setHorizontalHeaderLabels(("Раздел", "Слот", "Размер", "Тип", "Логический"))
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setShowGrid(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(32)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for i, width in enumerate((62, 115, 93, 120), 1):
            self.table.setColumnWidth(i, width)
        self.table.itemSelectionChanged.connect(self.selection)
        lay.addWidget(self.table, 1)
        self.fit = label("", "note", True)
        lay.addWidget(self.fit)
        self.pages.addWidget(page)

    def build_review(self):
        view, content = _scroll()
        box, lay = pane(margin=15, spacing=10)
        self.review_title = label("", "section", True)
        self.review_warning = label("", "warning", True)
        self.instruction = label("", "note", True)
        for item in (self.review_title, self.review_warning, self.instruction):
            lay.addWidget(item)
        content.addWidget(box)
        self.backup = QCheckBox("Я сделал копию и согласен на удаление данных")
        self.original = QCheckBox("Установлена заводская прошивка именно для этой модели")
        for item in (self.backup, self.original):
            item.toggled.connect(self.validate)
            content.addWidget(item)
        self.challenge = label("", "strong", True)
        self.challenge.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        content.addWidget(self.challenge)
        self.typed = QLineEdit()
        self.typed.setMaxLength(80)
        self.typed.setFixedHeight(38)
        self.typed.setPlaceholderText("Подтверждение с учётом регистра")
        self.typed.setAccessibleName("Подтвердите операцию и код телефона")
        self.typed.textChanged.connect(self.validate)
        content.addWidget(self.typed)
        content.addStretch()
        self.pages.addWidget(view)

    def message(self, text, color=MUTED):
        self.status.setText(text)
        self.status.setStyleSheet("color:" + color)

    def switch(self, index):
        if self.busy or self.operation or (index == 1 and not self.snapshot):
            return
        self.pages.setCurrentIndex(index)
        self.summary_btn.set_role("active" if index == 0 else "tab")
        self.parts_btn.set_role("active" if index == 1 else "tab")
        self.controls()

    def controls(self):
        ready = bool(self.snapshot)
        review = bool(self.operation)
        self.close_btn.setVisible(not review)
        self.close_btn.setEnabled(not self.busy)
        self.back_btn.setVisible(review)
        self.back_btn.setEnabled(not self.busy)
        self.adb_btn.setVisible(not ready and not self.busy)
        self.scan_btn.setEnabled(not self.busy and not review)
        self.pages.setEnabled(not self.busy)
        self.summary_btn.setEnabled(not self.busy and not review)
        for widget in (self.copy_btn, self.save_btn, self.parts_btn):
            widget.setEnabled(not self.busy and ready and not review)
        self.send_btn.setVisible(review)
        self.send_btn.setEnabled(False)
        for action, button in (("unlock", self.unlock_btn), ("lock", self.lock_btn)):
            visible = self.mode in ("info", action) and not review and ready and self.pages.currentIndex() == 0
            button.setVisible(visible)
            reason = self.snapshot.blocked(action) if ready else "Сначала проверьте устройство."
            button.setEnabled(visible and not self.busy and not reason)
            button.setToolTip(reason or "Показать условия и запросить подтверждение")
            button.set_role("active" if not reason else "secondary")
        self.intent.setText("Подтверждение" if review else TITLE[self.mode] if self.mode != "info" else "Fastboot USB")
        self.heading.setText(TITLE[self.operation] if review else "Загрузчик")
        self.validate()

    def clear_review(self):
        self.operation = None
        self.typed.clear()
        self.backup.setChecked(False)
        self.original.setChecked(False)

    def reset(self):
        self.snapshot = None
        self.clear_review()
        self.target.setText("Fastboot  /  USB")
        self.query.clear()
        self.table.setRowCount(0)
        for value in self.cards + self.facts:
            value.setText("—")
        self.guide.setText("Нужен режим Bootloader. Если Android работает, в ADB можно подготовить команду "
                           "перехода в загрузчик. Для её запуска потребуется отдельное подтверждение.")
        self.pages.setCurrentIndex(0)
        self.switch(0)
        self.controls()

    def render(self, state):
        self.snapshot = state
        self.target.setText((state.product or "Устройство Fastboot") + "   /   " + state.mode +
                            ("   /   Слот " + state.active.upper() if state.active else ""))
        for card, text, value in zip(self.cards, (state.mode, state.state, state.permission),
                                     (state.userspace, state.unlocked, state.allowed)):
            card.setText(text)
            card.setStyleSheet("color:" + (MUTED if value is None else WARN if value is True and card is self.cards[0]
                                            or value is False and card is self.cards[2] else MINT))
        for value, text in zip(self.facts, (state.product, state.active.upper(), state.version,
                                            str(len(state.partitions)) if state.partitions else "",
                                            {"none": "Нет", "idle": "Нет", "merging": "Применяется",
                                             "snapshotted": "Подготовлено"}.get(state.update, state.update),
                                            boot.yes_no(state.battery_ok))):
            value.setText(text or "—")
        action = self.mode if self.mode != "info" else "lock" if state.unlocked else "unlock"
        self.guide.setText(state.blocked(action) or
                           ("Проверьте точную модель и оригинальность всех загрузочных образов перед блокировкой."
                            if action == "lock" else
                            "Телефон разрешил запрос на разблокировку. Окончательное решение принимает загрузчик."))
        self.slot_info.setText("\n".join(f"Слот {v.name.upper()} " +
                               (" ·  активный" if v.name == state.active else "") + "   /   " + v.detail
                               for v in state.slots) or "Телефон не сообщил параметры A/B.")
        self.query.clear()
        self.table.setUpdatesEnabled(False)
        try:
            self.table.clearSelection()
            self.table.setRowCount(len(state.partitions))
            for i, part in enumerate(state.partitions):
                for j, text in enumerate((part.name, part.slot, part.capacity, part.kind, boot.yes_no(part.logical))):
                    item = QTableWidgetItem(text or "—")
                    item.setToolTip(f"{part.size:,} байт".replace(",", " ") if j == 2 and part.size is not None else text)
                    self.table.setItem(i, j, item)
        finally:
            self.table.setUpdatesEnabled(True)
        self.filter()
        self.switch(0)

    def selection(self):
        self.compare_btn.setEnabled(bool(self.chosen() and self.chosen().size))
        self.fit.setText("Сравнение учитывает размер развёрнутого Sparse. На телефон ничего не записывается."
                         if self.table.rowCount() else "Загрузчик не передал таблицу разделов через getvar all.")
        self.fit.setStyleSheet("")

    def chosen(self):
        rows = self.table.selectionModel().selectedRows()
        if self.snapshot and rows and not self.table.isRowHidden(rows[0].row()) and rows[0].row() < len(self.snapshot.partitions):
            return self.snapshot.partitions[rows[0].row()]

    def filter(self):
        parts = self.snapshot.partitions if self.snapshot else ()
        query = self.query.text().casefold().split()
        count = 0
        first = None
        for i, p in enumerate(parts):
            show = all(v in (p.name + " " + p.kind).casefold() for v in query)
            self.table.setRowHidden(i, not show)
            if show:
                count += 1
                if first is None:
                    first = i
        self.count.setText(f"{count} / {len(parts)}")
        if first is not None and not self.chosen():
            self.table.selectRow(first)
        self.selection()

    def focus_search(self):
        if self.snapshot and not self.busy and not self.operation:
            self.switch(1)
            self.query.setFocus()
            self.query.selectAll()

    def copy(self):
        if self.snapshot and not self.busy:
            QApplication.clipboard().setText(self.snapshot.report())
            self.message("Отчёт скопирован без серийного номера.", MINT)

    def save(self):
        if self.snapshot and not self.busy and export_text(self, "GSMXAR-Fastboot.txt", self.snapshot.report()):
            self.message("Отчёт сохранён без серийного номера.", MINT)

    def compare(self):
        part = self.chosen()
        if self.busy or not part or not part.size:
            return
        path, _ = QFileDialog.getOpenFileName(self, "Сравнить размер с " + part.name, "",
                                               "Образ раздела (*.img *.bin *.raw *.sparse)")
        if not path:
            return

        def done(result):
            sparse, size, remaining = result
            self.fit.setText(f"{part.name}   /   {'Sparse' if sparse else 'RAW'}   /   {pretty(size)}   ·   " +
                             ("Больше раздела на " + pretty(-remaining) if remaining < 0 else
                              "Помещается. Запас " + pretty(remaining) if remaining else "Размеры совпадают."))
            self.fit.setStyleSheet("color:" + (WARN if remaining < 0 else MINT))
            self.message("Проверен только размер. Совместимость образа с моделью нужно проверить отдельно.")

        self.run(lambda _: boot.compare_image(path, part), done, "Чтение структуры образа…")

    def run(self, work, success, text, event=None):
        if self.busy:
            return
        self.busy = True
        self.controls()
        self.message(text)

        def finish(value):
            self.busy = False
            success(value)
            self.controls()

        def failed(exc):
            self.busy = False
            if event:
                records.record(self.owner, 1, event, "failed")
                self.reset()
            self.controls()
            self.message(str(exc) or "Не удалось выполнить проверку.", WARN)

        self.task = Task(self, work, finish, failed, lambda msg, _: self.message(msg), committed=True)

    def scan(self):
        if self.busy or self.operation:
            return
        self.reset()

        def ready(state):
            self.render(state)
            records.record(self.owner, 1, "boot_probe", "ok")
            self.message("Проверка завершена. На телефоне ничего не изменено.", MINT)

        self.run(boot.probe, ready, "Поиск телефона…", "boot_probe")

    def review(self, action):
        state = self.snapshot
        if self.busy or self.operation or not state or state.blocked(action):
            return
        self.clear_review()
        self.operation = action
        lock = action == "lock"
        self.review_title.setText(f"{TITLE[action]}   /   {state.product}   /   {state.state}")
        self.review_warning.setText("Телефон может удалить все приложения, фото, учётные записи и другие данные. " +
            ("С изменёнными разделами, root или чужой прошивкой телефон может перестать загружаться. "
             "Программа не может подтвердить подлинность установленной системы."
             if lock else "После разблокировки защита загрузки изменится. Некоторые приложения могут перестать работать."))
        self.instruction.setText("Команда fastboot flashing " + action +
                                 " будет отправлена один раз. Подтвердите её на телефоне, если он запросит решение.")
        self.original.setVisible(lock)
        self.challenge.setText("Введите   " + state.phrase(action))
        self.send_btn.setText("Заблокировать" if lock else "Разблокировать")
        self.pages.setCurrentIndex(2)
        self.pages.currentWidget().verticalScrollBar().setValue(0)
        self.message("Если не уверены в модели или прошивке, нажмите «Назад».", WARN)
        self.controls()
        self.back_btn.setFocus()

    def approval(self):
        return boot.Approval(self.operation, self.typed.text(), self.backup.isChecked(), self.original.isChecked())

    def validate(self):
        if not hasattr(self, "send_btn"):
            return
        ok = bool(self.snapshot and self.operation and not self.busy)
        if ok:
            try:
                self.approval().validate(self.snapshot)
            except ValueError:
                ok = False
        self.send_btn.setEnabled(ok)

    def send(self):
        if self.busy or not self.operation or not self.send_btn.isEnabled():
            return
        state, approval = self.snapshot, self.approval()
        approval.validate(state)
        event = "boot_" + approval.action
        self.send_btn.setEnabled(False)

        def done(result):
            self.reset()
            self.mode = "info"
            if result.current:
                self.render(result.current)
            records.record(self.owner, 1, event, "ok" if result.confirmed else "warn")
            self.message(result.message, MINT if result.confirmed else WARN)

        self.run(lambda tick: boot.change(state, approval, tick), done, "Повторная проверка устройства…", event)

    def back(self):
        if not self.busy:
            self.clear_review()
            self.switch(0)
            self.message("Изменения отменены. Команда не отправлена.")

    def adb(self):
        if not self.busy and not self.snapshot:
            owner = self.owner
            self.reject()
            QTimer.singleShot(0, lambda: owner.open_adb(1, "reboot bootloader"))

    def reject(self):
        if not self.busy:
            if self.operation:
                self.back()
            else:
                super().reject()

    def closeEvent(self, event):
        if self.busy:
            event.ignore()
        else:
            super().closeEvent(event)
