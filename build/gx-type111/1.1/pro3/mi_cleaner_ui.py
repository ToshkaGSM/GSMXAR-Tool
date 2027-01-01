"""MI Cleaner review, explicit confirmation and verified per-user changes."""
import threading

from PyQt6.QtCore import Qt, QSignalBlocker
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (QAbstractItemView, QDialog, QFrame, QHBoxLayout, QHeaderView, QLineEdit,
                             QScrollArea, QSizePolicy, QStackedWidget, QTableWidget, QTableWidgetItem,
                             QVBoxLayout, QWidget)

from pro_ui import ACCENT, MINT, Button, FitLabel, dark_caption, glyph, icon, label, pane, rule
from . import mi_cleaner as mi
from .panels import combo, narrow, notice
from .work import Interrupted, Task

DETAIL = {
    mi.DISABLE: "Android отключит приложения в этом профиле. Данные останутся. Для возврата выберите «Восстановить».",
    mi.REMOVE: "Android уберёт приложения только из выбранного профиля с запросом сохранить данные. Системные APK останутся. Возможность возврата зависит от прошивки.",
    mi.RESTORE: "Android включит отключённые приложения или заново подключит встроенные APK к профилю. Могут вернуться уведомления и реклама.",
}
TINT = {mi.ACTIVE: "#69d7b1", mi.DISABLED: "#a6bafa", mi.ABSENT: "#f0b879"}


class Review(QDialog):
    def __init__(self, parent, plan):
        super().__init__(parent)
        self.setWindowTitle("MI Cleaner  ·  Проверка")
        dark_caption(self)
        available = self.screen().availableGeometry()
        self.resize(min(675, available.width()-42), min(550, 234 + len(plan.entries) * 112, available.height()-72))
        root = QVBoxLayout(self)
        root.setContentsMargins(20,18,20,18)
        root.setSpacing(12)
        top = QHBoxLayout()
        top.addWidget(glyph("package", ACCENT, 21, "#39271e", 40))
        target = plan.identity
        details = QVBoxLayout()
        details.addWidget(label(mi.ACTIONS[plan.action] + f"   ·   {len(plan.entries)}", "headline"))
        details.addWidget(label(f"{target.model}    /    {target.device.serial}    /    Профиль Android {target.user}",
                                "muted", True))
        top.addLayout(details, 1)
        root.addLayout(top)
        root.addWidget(label(DETAIL[plan.action], "warning" if plan.action == mi.REMOVE else "note", True))
        view = QScrollArea()
        view.setWidgetResizable(True)
        view.setFrameShape(QFrame.Shape.NoFrame)
        view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        canvas = QWidget()
        items = QVBoxLayout(canvas)
        items.setContentsMargins(0,0,6,0)
        items.setSpacing(6)
        for entry in plan.entries:
            panel, col = pane(margin=12, spacing=4)
            names = QHBoxLayout()
            names.addWidget(label(entry.app.name, "strong"))
            names.addStretch()
            names.addWidget(label(mi.STATUS[entry.state]))
            col.addLayout(names)
            col.addWidget(label(entry.package, "mono"))
            if plan.action == mi.RESTORE:
                desc = ("Включить приложение" if entry.state == mi.DISABLED
                        else "Подключить встроенный APK к профилю")
            else:
                desc = entry.app.effect
            col.addWidget(label(desc, "note", True))
            items.addWidget(panel)
        items.addStretch()
        view.setWidget(canvas)
        root.addWidget(view, 1)
        row = QHBoxLayout()
        row.addWidget(label("Проверьте устройство и весь список.", "muted", True), 1)
        self.cancel = Button("Отмена")
        self.cancel.setDefault(True)
        self.cancel.clicked.connect(self.reject)
        self.accept_action = Button(" " + mi.ACTIONS[plan.action], "danger" if plan.action == mi.REMOVE else "primary",
                                    symbol="restore" if plan.action == mi.RESTORE else "check")
        self.accept_action.clicked.connect(self.accept)
        for b in (self.cancel, self.accept_action):
            b.setFixedHeight(38)
            row.addWidget(b)
        row.setSpacing(8)
        root.addLayout(row)
        self.cancel.setFocus()


class Cleaner(QStackedWidget):
    def __init__(self, page):
        super().__init__()
        self.page = page
        self.snapshot = None
        self.selected = set()
        self.empty, wait = pane(margin=21, spacing=12)
        wait.addStretch()
        wait.addWidget(glyph("spark", ACCENT, 33, "#3b2822", 62), 0, Qt.AlignmentFlag.AlignCenter)
        wait.addWidget(label("MI Cleaner", "headline"), 0, Qt.AlignmentFlag.AlignCenter)
        wait.addWidget(label("Xiaomi    /    Redmi    /    POCO", "overline"), 0, Qt.AlignmentFlag.AlignCenter)
        intro = label("Нажмите «Сканировать», чтобы найти рекламные службы и встроенные приложения.", "note", True)
        intro.setAlignment(Qt.AlignmentFlag.AlignCenter)
        wait.addWidget(intro)
        wait.addStretch()
        steps = QHBoxLayout()
        steps.setSpacing(10)
        for symbol, title, text in (
                ("inspect", "Проверьте список", "Покажем только известные системные пакеты. Все отметки ставите вы."),
                ("minus", "Отключите лишнее", "Начните с отключения. Приложение перестанет работать, его данные сохранятся."),
                ("history", "Верните нужное", "Повторите сканирование и выберите «Восстановить» для отключённых приложений.")):
            item, card = pane("inset", 14, 6)
            heading = QHBoxLayout()
            heading.addWidget(glyph(symbol, ACCENT, 17))
            heading.addWidget(label(title, "strong"), 1)
            card.addLayout(heading)
            card.addWidget(label(text, "muted", True))
            card.addStretch()
            steps.addWidget(item, 1)
        wait.addLayout(steps)
        wait.addStretch()
        footer = label("Сканирование ничего не меняет. Часть рекламы внутри приложений может остаться.", "muted", True)
        footer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        wait.addWidget(footer)
        self.addWidget(self.empty)
        self.panel, col = pane(margin=16, spacing=11)
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(glyph("spark", ACCENT, 21))
        top.addWidget(label("MI Cleaner", "section"))
        self.device_label = FitLabel()
        self.device_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        top.addWidget(self.device_label, 1)
        top.addWidget(label("Действие"))
        self.action = combo("Действие MI Cleaner", 190)
        self.action.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.action.setFixedWidth(212)
        for action, title in mi.ACTIONS.items():
            self.action.addItem(title, action)
        self.action.currentIndexChanged.connect(self.change_action)
        top.addWidget(self.action)
        col.addLayout(top)
        search = QHBoxLayout()
        search.setSpacing(8)
        self.query = narrow(QLineEdit(), 120)
        self.query.setFixedHeight(34)
        self.query.setPlaceholderText("Название или имя пакета")
        self.query.setClearButtonEnabled(True)
        self.query.addAction(icon("search"), QLineEdit.ActionPosition.LeadingPosition)
        self.query.textChanged.connect(self.filter)
        search.addWidget(self.query, 1)
        self.group = combo("Категория приложений", 180)
        self.group.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.group.setFixedWidth(186)
        self.group.addItem("Все категории", "")
        for group in mi.GROUPS:
            self.group.addItem(group, group)
        self.group.currentIndexChanged.connect(self.filter)
        search.addWidget(self.group)
        self.ads = Button(" Только рекламу", symbol="check")
        self.ads.setToolTip("Выбрать только включённые рекламные службы. Фильтры и прежние отметки сбросятся.")
        self.ads.setFixedHeight(34)
        self.ads.clicked.connect(self.select_ads)
        search.addWidget(self.ads)
        col.addLayout(search)
        self.table = table = QTableWidget(0, 5)
        table.setHorizontalHeaderLabels(("", "Приложение", "Пакет Android", "Категория", "Состояние"))
        table.verticalHeader().hide()
        table.setAlternatingRowColors(True)
        table.setShowGrid(False)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        table.horizontalHeader().setSectionResizeMode(2,QHeaderView.ResizeMode.Stretch)
        table.setColumnWidth(0, 38)
        table.setColumnWidth(1, 200)
        table.setColumnWidth(3, 144)
        table.setColumnWidth(4, 146)
        table.setMinimumHeight(98)
        table.itemChanged.connect(self.toggle)
        table.currentCellChanged.connect(self.select_entry)
        table.cellClicked.connect(self.click_row)
        col.addWidget(table, 1)
        self.empty_filter = label("Совпадений нет. Измените поиск или категорию.", "muted")
        self.empty_filter.setAlignment(Qt.AlignmentFlag.AlignCenter)
        col.addWidget(self.empty_filter, 1)
        self.effect = label("", "note", True)
        self.effect.setMinimumHeight(32)
        col.addWidget(self.effect)
        col.addWidget(rule())
        bottom = QHBoxLayout()
        bottom.setSpacing(10)
        self.count = FitLabel("", "note")
        self.count.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        bottom.addWidget(self.count, 1)
        self.reset_choice = Button("Снять отметки")
        self.reset_choice.clicked.connect(self.deselect)
        self.review = Button(" Проверить выбор", "primary", symbol="right")
        self.review.clicked.connect(self.confirm)
        for b in (self.reset_choice, self.review):
            b.setFixedHeight(36)
            bottom.addWidget(b)
        col.addLayout(bottom)
        self.addWidget(self.panel)
        self.reset()

    def reset(self):
        self.snapshot = None
        self.selected.clear()
        self.table.setRowCount(0)
        self.setCurrentIndex(0)
        self.query.clear()
        self.group.setCurrentIndex(0)
        self.action.setCurrentIndex(0)
        self.refresh_controls()

    def current_action(self):
        return self.action.currentData()

    def display(self, snapshot, *, keep_mode=False):
        if not keep_mode:
            self.reset()
        self.snapshot = snapshot
        self.selected.clear()
        n = len(snapshot.entries)
        self.device_label.setText(f"Профиль {snapshot.identity.user}    ·    Найдено {n}")
        self.setCurrentIndex(1)
        self.populate()

    def change_action(self, *_):
        self.selected.clear()
        if self.snapshot:
            self.populate()

    def populate(self):
        action = self.current_action()
        with QSignalBlocker(self.table):
            self.table.clearContents()
            self.table.setRowCount(len(self.snapshot.entries))
            for i, entry in enumerate(self.snapshot.entries):
                app, can_check = entry.app, entry.accepts(action)
                for j, text in enumerate(("", app.name, app.package, app.group, mi.STATUS[entry.state])):
                    item = QTableWidgetItem(text)
                    item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                    if j == 0 and can_check:
                        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                        item.setCheckState(Qt.CheckState.Checked if app.package in self.selected else Qt.CheckState.Unchecked)
                        item.setData(Qt.ItemDataRole.AccessibleTextRole, app.name)
                    elif j == 0:
                        item.setText("—")
                        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    if j == 4:
                        item.setForeground(QColor(TINT[entry.state]))
                    elif j in (2,3) or not can_check:
                        item.setForeground(QColor("#9da4b2" if can_check else "#828998"))
                    item.setToolTip(f"{app.name}   ·   {app.package}\n{app.effect}")
                    self.table.setItem(i,j,item)
        self.filter()
        self.refresh_controls()

    def filter(self, *_):
        if not self.snapshot:
            return
        word, group = self.query.text().casefold().strip(), self.group.currentData()
        first = None
        for i, entry in enumerate(self.snapshot.entries):
            app = entry.app
            show = ((not group or group == app.group) and word in (app.name+" "+app.package).casefold()
                    and (self.current_action() != mi.RESTORE or entry.accepts(mi.RESTORE)))
            self.table.setRowHidden(i, not show)
            if show and first is None:
                first = i
        self.empty_filter.setVisible(first is None)
        self.table.setVisible(first is not None)
        if first is None:
            self.empty_filter.setText("Совпадений нет. Измените поиск или категорию." if self.snapshot.entries
                                      else "На телефоне нет системных приложений из каталога MI Cleaner.")
            if self.current_action() == mi.RESTORE and not group and not word:
                self.empty_filter.setText("Все найденные приложения уже включены.")
            self.effect.setText(DETAIL[self.current_action()])
        else:
            self.table.setCurrentCell(first, 1)
            self.select_entry(first)
        self.refresh_controls()

    def select_entry(self, index, *_):
        if not self.snapshot or not 0 <= index < len(self.snapshot.entries):
            return
        row = self.snapshot.entries[index]
        if not row.accepts(self.current_action()):
            if row.state != mi.ACTIVE:
                info = "Для возврата выберите действие «Восстановить»."
            elif self.current_action() == mi.REMOVE:
                info = "Для этого приложения доступно только отключение."
            else:
                info = "Уже включено."
        elif self.current_action() == mi.RESTORE:
            info = ("Приложение снова станет активным." if row.state == mi.DISABLED else
                    "Встроенное приложение появится в этом профиле. Убедитесь, что оно вам нужно.")
        else:
            info = row.app.effect
        self.effect.setText(row.app.name + "   ·   " + info)

    def toggle(self, item):
        if not self.snapshot or item.column() != 0:
            return
        entry = self.snapshot.entries[item.row()]
        if item.checkState() == Qt.CheckState.Checked and entry.accepts(self.current_action()):
            self.selected.add(entry.package)
        else:
            self.selected.discard(entry.package)
        self.select_entry(item.row())
        self.refresh_controls()

    def click_row(self, i, column):
        if not self.snapshot or not column or self.page.busy:
            return
        box = self.table.item(i,0)
        if box.flags() & Qt.ItemFlag.ItemIsUserCheckable:
            box.setCheckState(Qt.CheckState.Unchecked if box.checkState() == Qt.CheckState.Checked
                              else Qt.CheckState.Checked)

    def refresh_controls(self):
        busy = self.page.busy
        for control in (self.table, self.action, self.group, self.query):
            control.setEnabled(not busy)
        self.review.setEnabled(bool(self.selected) and not busy)
        self.reset_choice.setEnabled(bool(self.selected) and not busy)
        rows = self.snapshot.entries if self.snapshot else ()
        self.ads.setEnabled(not busy and self.current_action() != mi.RESTORE and
                            any(row.app.group == mi.ADVERTS and row.accepts(self.current_action()) for row in rows))
        hidden = sum(row.package in self.selected and self.table.isRowHidden(i) for i,row in enumerate(rows))
        count = sum(row.accepts(self.current_action()) for row in rows)
        text = f"Выбрано {len(self.selected)} из {count} доступных"
        self.count.setText(text + (f"   ·   Скрыто {hidden}" if hidden else ""))
        self.count.setStyleSheet("color:#ffb674" if hidden else "")

    def deselect(self):
        if self.snapshot and not self.page.busy:
            self.selected.clear()
            self.populate()

    def select_ads(self):
        if self.snapshot and not self.page.busy and self.current_action() != mi.RESTORE:
            self.query.clear()
            self.group.setCurrentIndex(0)
            self.selected = {row.package for row in self.snapshot.entries
                             if row.app.group == mi.ADVERTS and row.accepts(self.current_action())}
            self.populate()

    def scan(self):
        page, device = self.page, self.page.current()
        if page.busy or not page.owner.available() or not device or device.state != "device":
            return
        page.begin("Проверяем системные пакеты Xiaomi…")
        self.reset()

        def done(snapshot):
            self.display(snapshot)
            page.status("Список обновлён. Отметьте нужные приложения." if snapshot.entries else
                        "Подходящих приложений не найдено.", "ok")
            page.owner.journal.event(5, "mi_scan", "ok")

        def failed(exc):
            result = "cancel" if isinstance(exc, Interrupted) else "failed"
            page.owner.journal.event(5, "mi_scan", result)
            page.status(str(exc), result)

        page.task = Task(page, lambda tick: mi.scan(device, tick), done, failed, page.progress, page.finish)

    def confirm(self):
        page = self.page
        if not self.snapshot or not self.selected or not page.owner.available() or page.busy:
            return
        plan = mi.make_plan(self.snapshot, self.current_action(), self.selected)
        dialog = Review(self, plan)
        approved = dialog.exec() == QDialog.DialogCode.Accepted
        dialog.deleteLater()
        if not approved or not page.owner.available() or page.current() != plan.identity.device:
            return
        # A committed command must always finish verification, including after Stop.
        stop = threading.Event()
        page.begin("Сверяем профиль и состояние каждого пакета…", cancel_request=stop.set)

        def work(tick):
            def checkpoint(n=0, total=0):
                if stop.is_set():
                    raise Interrupted("Остановка запрошена.")
                tick(n, total)
            return mi.apply(plan, checkpoint)

        def done(outcome):
            total = len(plan.entries)
            ok = len(outcome.completed)
            if outcome.snapshot and outcome.snapshot.identity == plan.identity:
                self.display(outcome.snapshot, keep_mode=True)
            else:
                self.reset()
            op = {mi.DISABLE: "mi_disable", mi.REMOVE: "mi_remove", mi.RESTORE: "mi_restore"}[plan.action]
            page.owner.journal.event(5, op, outcome.status)
            text = f"Подтверждено {ok} из {total}. " + outcome.message
            page.status(text, outcome.status)
            if outcome.status != "ok":
                completed = "\n".join(mi.CATALOG[name].name for name in outcome.completed) or "Нет"
                pending = "\n".join(e.app.name for e in plan.entries if e.package not in outcome.completed)
                notice(self, "MI Cleaner  ·  Операция остановлена", text,
                       details=f"Подтверждено\n{completed}\n\nБез подтверждения\n{pending}")

        def failed(exc):
            self.reset()
            page.status("Результат не подтверждён. Повторите сканирование. " + str(exc), "failed")
            page.owner.journal.event(5, "mi_change", "failed")

        page.task = Task(page, work, done, failed, page.progress, page.finish)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        tight = self.height() < 460
        for box in (self.panel, self.empty):
            m = 11 if tight else 18
            box.layout().setContentsMargins(m,m,m,m)
            box.layout().setSpacing(6 if tight else 11)
        narrow_mode = self.width() < 940
        self.table.setColumnWidth(1,175 if narrow_mode else 202)
        self.table.setColumnWidth(3,126 if narrow_mode else 147)
        self.table.setColumnWidth(4,132 if narrow_mode else 146)
        self.table.verticalHeader().setDefaultSectionSize(32 if tight else 41)

