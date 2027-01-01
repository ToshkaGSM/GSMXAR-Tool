"""Shared file picker, partition grid and transfer console for the desktop."""
from __future__ import annotations

import re
import tempfile
from pathlib import Path

from PyQt6.QtCore import Qt, QProcess, QTimer, pyqtSignal, QSignalBlocker
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (QAbstractItemView, QComboBox, QFileDialog, QFrame, QHBoxLayout,
    QHeaderView, QLineEdit, QMessageBox, QSizePolicy, QSplitter, QStackedWidget,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from pro_ui import ACCENT, Button, FitLabel, LogView, MINT, glyph, icon, label
from .firmware import pretty
from .graphics import TransferBar
from .work import Interrupted


def notice(parent, title, body, ask=False, details=None, action="Продолжить"):
    box = QMessageBox(parent)
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setWindowTitle("GSMXAR Tool")
    box.setText(title)
    box.setInformativeText(body)
    if details:
        box.setDetailedText(details)
    if ask:
        box.setIcon(QMessageBox.Icon.Warning)
        yes = box.addButton(action, QMessageBox.ButtonRole.AcceptRole)
        no = box.addButton("Отмена", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(no)
        box.setEscapeButton(no)
        box.exec()
        return box.clickedButton() is yes
    box.setStandardButtons(QMessageBox.StandardButton.Ok)
    box.exec()
    return False


def narrow(widget, minimum=40):
    widget.setMinimumWidth(minimum)
    widget.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    return widget


def small(symbol, tip, slot):
    b = Button("", "secondary", symbol=symbol)
    b.setFixedSize(34, 33)
    b.setToolTip(tip)
    b.setAccessibleName(tip)
    b.clicked.connect(slot)
    return b


def picker(placeholder):
    entry = narrow(QLineEdit())
    entry.setReadOnly(True)
    entry.setPlaceholderText(placeholder)
    entry.setFixedHeight(34)
    entry.textChanged.connect(entry.setToolTip)
    return entry


def combo(title, minimum=95):
    c = narrow(QComboBox(), minimum)
    c.setFixedHeight(34)
    c.setAccessibleName(title)
    c.setMaxVisibleItems(14)
    c.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    c.setMinimumContentsLength(4)
    c.setToolTip(title)
    return c


def panel(name="panel", margin=13, spacing=8, horizontal=False):
    box = QFrame()
    box.setObjectName(name)
    lay = QHBoxLayout(box) if horizontal else QVBoxLayout(box)
    lay.setContentsMargins(margin, margin, margin, margin)
    lay.setSpacing(spacing)
    return box, lay


class Grid(QFrame):
    changed = pyqtSignal()

    def __init__(self, hint, fmt, slot):
        super().__init__()
        self.setObjectName("panel")
        self.blocked = False
        self.fmt = fmt
        self.risks = []
        self.defaults, self.sizes, self.names, self.keys, self.matches = [], [], [], [], []
        col = QVBoxLayout(self)
        col.setContentsMargins(12, 11, 12, 11)
        col.setSpacing(9)
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(label("Разделы", "section"))
        self.info = narrow(label(""), 40)
        top.addWidget(self.info, 1)
        self.search = narrow(QLineEdit(), 78)
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(195)
        self.search.setPlaceholderText("Найти раздел")
        self.search.addAction(icon("search"), QLineEdit.ActionPosition.LeadingPosition)
        self.search.textChanged.connect(self.filter)
        top.addWidget(self.search, 1)
        self.mode = combo("Какие строки показывать", 108)
        self.mode.setMaximumWidth(140)
        self.mode.addItems(["Все", "Доступные", "Выбранные", "Недоступные", "С риском"])
        self.mode.currentIndexChanged.connect(self.filter)
        top.addWidget(self.mode, 1)
        col.addLayout(top)
        self.stack = QStackedWidget()
        self.empty = QFrame()
        self.empty.setObjectName("gridEmpty")
        body = QVBoxLayout(self.empty)
        body.setAlignment(Qt.AlignmentFlag.AlignCenter)
        body.setSpacing(10)
        body.setContentsMargins(8, 6, 8, 6)
        g = glyph("package" if fmt == "PAC" else "layers", ACCENT, 27, "#38261e", 46)
        self.empty_icon = g
        body.addWidget(g, 0, Qt.AlignmentFlag.AlignCenter)
        self.empty_title = label("Откройте " + fmt, "emptyTitle")
        self.empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        body.addWidget(self.empty_title)
        h = label(hint, "muted", True)
        h.setAlignment(Qt.AlignmentFlag.AlignCenter)
        h.setMaximumWidth(400)
        self.empty_note = h
        body.addWidget(h, 0, Qt.AlignmentFlag.AlignHCenter)
        self.browse = Button(" Выбрать файл", symbol="open")
        self.browse.clicked.connect(slot)
        body.addWidget(self.browse, 0, Qt.AlignmentFlag.AlignHCenter)
        self.stack.addWidget(self.empty)
        self.table = t = QTableWidget(0, 4)
        t.setHorizontalHeaderLabels(["Раздел", "Размер", "Образ", "Статус"])
        t.setAlternatingRowColors(True)
        t.setShowGrid(False)
        t.verticalHeader().hide()
        t.verticalHeader().setDefaultSectionSize(32)
        t.verticalHeader().setMinimumSectionSize(28)
        t.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        t.horizontalHeader().setMinimumSectionSize(44)
        t.setColumnWidth(0, 136)
        t.setColumnWidth(1, 84)
        t.setColumnWidth(3, 137)
        t.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        t.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        t.itemChanged.connect(self._change)
        self.stack.addWidget(t)
        col.addWidget(self.stack, 1)
        bottom = QHBoxLayout()
        bottom.setSpacing(5)
        self.standard = Button("Основные", "tab", symbol="check")
        self.standard.setToolTip("Выбрать стандартные образы без пользовательских данных и загрузчика")
        self.clear = Button("Снять все", "tab")
        self.standard.clicked.connect(lambda: self.mark(True))
        self.clear.clicked.connect(lambda: self.mark(False))
        bottom.addWidget(self.standard)
        bottom.addWidget(self.clear)
        self.plan = Button(" План", "secondary", symbol="grid")
        self.plan.setToolTip("Полный список выбранных разделов, включая скрытые фильтром")
        self.plan.clicked.connect(self.view_plan)
        bottom.addWidget(self.plan)
        self.total = narrow(label("", "ready"), 56)
        self.total.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        bottom.addWidget(self.total, 1)
        col.addLayout(bottom)
        self.replace([])

    def resizeEvent(self, event):
        super().resizeEvent(event)
        small = self.height() < 298
        self.empty.layout().setSpacing(6 if small else 10)
        width = min(400, max(120, self.width() - 65))
        self.empty_note.setFixedWidth(width)
        # Reserve the actual wrapped text height before showing the decorative icon.
        available = self.height() - self.empty_note.heightForWidth(width)
        self.empty_icon.setVisible(available >= 246)
        self.empty_note.setVisible(available >= 198)

    def plan_rows(self):
        from .plan_ui import Row
        return [Row(self.names[i], self.table.item(i, 2).text(), self.sizes[i],
                    "Запись BOOT1" if self.names[i].casefold() == "preloader" else
                    "Замена данных" if self.risks[i] else "Запись", self.risks[i]) for i in self.selected()]

    def view_plan(self):
        from .plan_ui import PlanDialog
        if not self.plan.isEnabled():
            return
        rows = self.plan_rows()
        if rows:
            window = PlanDialog(self, "Выбранные разделы", self.fmt + "   /   Все отмеченные строки", rows)
            window.exec()
            window.deleteLater()

    def set_locked(self, locked):
        self.blocked = locked
        self.plan.setEnabled(not locked and bool(self.selected()))
        for w in (self.clear, self.standard, self.browse):
            w.setEnabled(not locked and (w is self.browse or bool(self.keys)))
        # Retain row colours and allow scrolling throughout the operation.
        with QSignalBlocker(self.table):
            for i, key in enumerate(self.keys):
                if key is not None:
                    item = self.table.item(i, 0)
                    if locked:
                        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
                    else:
                        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)

    def _change(self, item):
        if item.column() == 0:
            self.summary()
            self.filter()

    def replace(self, rows, keep=None):
        """rows: key or None, name, byte size, file, status, default, tooltip, risk."""
        t = self.table
        self.keys, self.defaults, self.sizes, self.names, self.matches = [], [], [], [], []
        self.risks = []
        with QSignalBlocker(t):
            t.clearContents()
            t.setRowCount(len(rows))
            for i, (key, name, size, file, reason, default, hint, risk) in enumerate(rows):
                self.keys.append(key)
                self.risks.append(risk)
                self.defaults.append(default)
                self.sizes.append(size)
                self.names.append(name)
                self.matches.append(" ".join((name, file, reason)).casefold())
                on = default if keep is None else key in keep
                for j, text in enumerate((name, pretty(size) if size else "—", file or "—", reason)):
                    it = QTableWidgetItem(text)
                    it.setToolTip(hint or text)
                    it.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                    if j == 0 and key is not None:
                        it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                        it.setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
                    if key is None:
                        it.setForeground(QColor("#9095a1"))
                    elif (j == 0 and risk) or j == 3:
                        it.setForeground(QColor("#ffbc76" if risk else MINT))
                    t.setItem(i, j, it)
        self.set_locked(self.blocked)
        self.stack.setCurrentIndex(int(bool(rows)))
        self.mode.setEnabled(bool(rows))
        self.search.setEnabled(bool(rows))
        self.search.clear()
        self.mode.setCurrentIndex(0)
        self.filter()
        self.summary()

    def selected(self):
        return [i for i, key in enumerate(self.keys) if key is not None and
                self.table.item(i, 0).checkState() == Qt.CheckState.Checked]

    def selection(self):
        return [self.keys[i] for i in self.selected()]

    def summary(self):
        ids = self.selected()
        self.plan.setEnabled(bool(ids) and not self.blocked)
        self.plan.setVisible(bool(self.keys))
        self._selection_info(ids)
        self.changed.emit()

    def _selection_info(self, ids):
        hidden = sum(self.table.isRowHidden(i) for i in ids)
        total = pretty(sum(self.sizes[i] for i in ids))
        self.total.setStyleSheet("color:#ffc076" if hidden or any(self.risks[i] for i in ids) else "")
        self.total.setText(f"{len(ids)} выбр.   ·   скрыто {hidden}" if hidden else
                           f"Выбрано {len(ids)}   ·   {total}" if self.keys else "")
        self.total.setToolTip(f"Выбрано {len(ids)}   ·   {total}. Фильтр скрыл выбранных строк — {hidden}. "
                              "Они остаются в плане операции.")

    def filter(self):
        query, mode = self.search.text().strip().casefold(), self.mode.currentIndex()
        checked = set(self.selected())
        count = 0
        for i, key in enumerate(self.keys):
            visible = (query in self.matches[i] and (mode != 1 or key is not None)
                       and (mode != 2 or i in checked) and (mode != 3 or key is None)
                       and (mode != 4 or (key is not None and self.risks[i])))
            self.table.setRowHidden(i, not visible)
            count += int(visible)
        self._selection_info(checked)
        self.info.setText((f"{count} из {len(self.keys)}" if count != len(self.keys) else str(count)) if self.keys else "")

    def mark(self, defaults):
        if self.blocked:
            return
        with QSignalBlocker(self.table):
            for i, key in enumerate(self.keys):
                if key is not None:
                    state = Qt.CheckState.Checked if defaults and self.defaults[i] else Qt.CheckState.Unchecked
                    self.table.item(i, 0).setCheckState(state)
        self.summary()
        self.filter()

    def status(self, name, text, color=MINT):
        if name in self.names:
            i = self.names.index(name)
            it = self.table.item(i, 3)
            it.setForeground(QColor(color))
            it.setText(text)
            if not self.table.isRowHidden(i):
                self.table.scrollToItem(it)


class FlashPage(QWidget):
    busyChanged = pyqtSignal(bool)
    file_ext = ()
    stream_tag = ""
    mode = ""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.busy = self.stopping = self.active = False
        self.task = self.temp = self.receipt = None
        self.process = QProcess(self)
        self.process.readyReadStandardOutput.connect(self._stdout)
        self.process.readyReadStandardError.connect(self._stderr)
        self.process.finished.connect(self._finish)
        self.process.errorOccurred.connect(self._proc_error)
        self.buffer = b""
        self.last_error = ""
        self._phase = ""
        self._allow_terminate = False
        self.root = QVBoxLayout(self)
        self.root.setContentsMargins(0, 0, 0, 0)
        self.root.setSpacing(10)
        self.controls = []

    def split(self, grid, caption, help_text, custom_left=None):
        self.grid = grid
        self.table = grid.table
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setHandleWidth(7)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(custom_left or grid)
        logs, col = panel()
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(label("Журнал", "section"))
        self.device = narrow(FitLabel(middle=True), 45)
        row.addWidget(self.device, 1)
        row.addWidget(small("save", "Сохранить журнал", self.save_log))
        self.clear_btn = small("trash", "Очистить журнал", self.clear_log)
        row.addWidget(self.clear_btn)
        col.addLayout(row)
        self.txt_log = LogView(help_text)
        self.txt_log.find_panel(row, col)
        self.txt_log.art.caption = caption
        self.txt_log.setMinimumHeight(80)
        col.addWidget(self.txt_log, 1)
        self.splitter.addWidget(logs)
        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 2)
        self.splitter.setSizes([650, 400])
        self.splitter.setMinimumHeight(190)
        self.root.addWidget(self.splitter, 1)
        footer, col = panel(margin=12)
        top = QHBoxLayout()
        self.state = narrow(label("Готово к работе", "strong"), 92)
        self.stats = label("", "mono")
        self.percent = label("", "ready")
        top.addWidget(self.state, 1)
        top.addWidget(self.stats)
        top.addWidget(self.percent)
        col.addLayout(top)
        self.bar = TransferBar()
        self.bar.setTextVisible(False)
        self.bar.setRange(0, 1000)
        self.bar.setFixedHeight(6)
        self.bar.setValue(0)
        col.addWidget(self.bar)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(7)
        self.stop_btn = Button("Стоп", "danger", symbol="stop")
        self.stop_btn.clicked.connect(self.stop_process)
        self.stop_btn.setFixedHeight(37)
        self.stop_btn.setEnabled(False)
        col.addLayout(self.actions)
        self.root.addWidget(footer)
        self.grid.changed.connect(self.refresh)

    def set_device(self, text):
        self.device.setText(text)
        self.device.setToolTip(text)

    def clear_log(self):
        self.txt_log.clear()

    def save_log(self):
        path, _ = QFileDialog.getSaveFileName(self, "Журнал", f"{self.mode}.txt", "Текст (*.txt)")
        if path:
            try:
                Path(path).write_text(self.txt_log.toPlainText(), "utf-8-sig")
            except OSError as exc:
                notice(self, "Не удалось сохранить журнал", str(exc))

    def log(self, text):
        self.txt_log.appendPlainText(str(text).strip())

    def stage(self, text, color="", reset=False):
        self._phase = text
        self.state.setText(text)
        self.state.setToolTip(text)
        self.state.setStyleSheet("color:" + color if color else "")
        if reset:
            self.bar.setValue(0)
            self.stats.clear()
            self.percent.clear()

    def progress(self, n, total, rate=None):
        if self.stopping or not total:
            return
        self.bar.setValue(min(1000, int(1000*n/total)))
        self.percent.setText(f"{100*n/total:.1f} %")
        stat = f"{pretty(n)} / {pretty(total)}"
        if rate and rate > 0:
            eta = int(max(total-n, 0) / rate)
            stat += f"   ·   {pretty(rate)}/с   ·   {eta//60:02}:{eta%60:02}"
        self.stats.setText(stat)

    def set_busy(self, busy):
        if busy == self.busy:
            return
        self.busy = busy
        self.bar.set_active(busy)
        self.stopping = False
        self._allow_terminate = False
        for w in self.controls:
            w.setEnabled(not busy)
        self.clear_btn.setEnabled(not busy)
        self.grid.set_locked(busy)
        self.stop_btn.setEnabled(busy)
        self.refresh()
        self.busyChanged.emit(busy)

    def begin(self, text, temporary=False, *, event=None):
        self.journal_event = event
        self.receipt = None
        self.task = None
        self.last_error = ""
        self.stage(text, reset=True)
        self.set_busy(True)
        if temporary:
            try:
                self.temp = tempfile.TemporaryDirectory(prefix="mtkpro3-", ignore_cleanup_errors=True)
            except OSError as exc:
                self.failed(exc)
                return False
        return True

    def stop_process(self):
        if not self.busy or self.stopping:
            return
        if self.receipt and self.receipt.current:
            if not notice(self, "Остановить запись?",
                          "Текущий раздел может остаться незавершённым. Не отсоединяйте кабель до остановки.",
                          ask=True, action="Остановить"):
                return
        self.stopping = True
        self.stop_btn.setEnabled(False)
        self.stage("Остановка после текущего действия…", "#ffbe7d")
        if self.task and self.task.running:
            self.task.cancel()
        if self.active:
            if self.temp:
                try:
                    (Path(self.temp.name) / "cancel.request").touch()
                except OSError as exc:
                    self.log(exc)
            if self.process.isWritable():
                self.process.write(b"cancel\n")
            # Only helpers that require an explicit write grant may be
            # interrupted while waiting for an initial connection.
            if self._allow_terminate and "--pro-stock" not in self.process.arguments():
                QTimer.singleShot(1700, self._stop_wait)

    def _stop_wait(self):
        if self.stopping and self.active and self._allow_terminate and "--pro-stock" not in self.process.arguments():
            self.process.kill()

    def end(self, text, color=MINT, *, result="ok", recent=None):
        if getattr(self, "journal_event", None):
            from .records import record
            record(self, *self.journal_event, result, recent)
            self.journal_event = None
        self.stage(text, color)
        self.active = False
        self.task = None
        if self.temp:
            self.temp.cleanup()
            self.temp = None
        self.set_busy(False)

    def failed(self, exc):
        cancel = self.stopping or isinstance(exc, Interrupted)
        message = "Операция отменена" if cancel else str(exc) or type(exc).__name__
        self.log(message)
        self.end("Остановлено" if cancel else "Ошибка. Проверьте журнал", "#ffbc76" if cancel else "#ff9c99",
                 result="cancel" if cancel else "failed")
        if not cancel:
            notice(self, "Не удалось продолжить", message)

    def spawn(self, binary, args, data=None):
        self.buffer = b""
        self.active = True
        self._allow_terminate = True
        self.process.setWorkingDirectory(self.temp.name)
        self.process.start(str(binary), list(args))
        if data:
            self.process.write(data)

    def _proc_error(self, code):
        if self.active and code == QProcess.ProcessError.FailedToStart:
            self.failed("Не удалось запустить модуль. " + self.process.errorString())

    def _stdout(self):
        raw = self.buffer + bytes(self.process.readAllStandardOutput())
        *lines, self.buffer = raw.split(b"\n")
        if len(self.buffer) > 65536:
            self.buffer = self.buffer[-65536:]
        for line in lines:
            self._parse(line)

    def _stderr(self):
        text = bytes(self.process.readAllStandardError()).decode("utf-8", "replace")
        if text.strip():
            self.trace(text)

    def trace(self, text):
        text = re.sub(r"\x1b\[[\d;]*[a-zA-Z]", "", text)
        self.log(text[-3500:])
        if self.receipt and re.search(r"USBError\s*\(|Failed to write|unpack requires a buffer|Traceback \(most recent|"
                                      r"Short USB (?:reply|status)|Incomplete USB reply|USB Overflow|Device disconnected", text, re.I):
            self.receipt.reject(text.strip()[:360])

    def _parse(self, raw):
        text = raw.decode("utf-8", "replace").strip()
        if text.startswith(self.stream_tag + " "):
            try:
                self.event_line(text[len(self.stream_tag)+1:])
            except (ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
                self.last_error = "Некорректный ответ модуля. " + str(exc)[:155]
                if self.receipt:
                    self.receipt.reject(self.last_error)
                self.log(self.last_error)
                if self._allow_terminate and self.process.isWritable():
                    self.process.write(b"cancel\n")
        elif text:
            self.trace(text)

    def _finish(self, code, status):
        if not self.active:
            return
        self._stdout()
        self._stderr()
        if self.buffer:
            self._parse(self.buffer)
            self.buffer = b""
        self.active = False
        self.on_exit(code, status == QProcess.ExitStatus.NormalExit)

    def finalize_transfer(self, code, normal):
        if self.last_error:
            self.receipt.reject(self.last_error)
        ok, summary = self.receipt.result(code, normal, self.stopping)
        if self.receipt.current:
            self.grid.status(self.receipt.current, "Без ответа", "#ff9999")
        if ok:
            self.progress(1, 1)
            self.stats.setText(summary)
        self.log(summary)
        title = "Запись завершена" if ok else "Запись не завершена"
        self.end(title, MINT if ok else "#ff9c99", result="ok" if ok else "cancel" if self.stopping else "failed")
        notice(self, title, summary)

    def _drop_path(self, e):
        urls = e.mimeData().urls()
        if not self.busy and len(urls) == 1 and urls[0].isLocalFile():
            path = Path(urls[0].toLocalFile())
            if path.suffix.casefold() in self.file_ext:
                return path
        return None

    def dragEnterEvent(self, e):
        if self._drop_path(e):
            e.acceptProposedAction()

    def dropEvent(self, e):
        path = self._drop_path(e)
        if path:
            e.acceptProposedAction()
            self.open_package(path)
