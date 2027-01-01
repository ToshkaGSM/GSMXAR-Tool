"""History and local program preferences."""
from pathlib import Path
import subprocess
import sys
import tempfile

from PyQt6.QtCore import Qt, QSignalBlocker, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (QAbstractItemView, QCheckBox, QHBoxLayout, QHeaderView, QLineEdit,
                             QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from pro_ui import ACCENT, MINT, VERSION, Button, glyph, icon, label, pane, rule
from .analyzer import export_text
from .graphics import BrandMark, TransferBar, motion, set_motion
from .panels import combo, notice
from .records import MODULES, ACTIONS, RESULTS, COLORS
from .shell import GLYPHS
from .work import Task


class History(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.journal = owner.journal
        col = QVBoxLayout(self)
        col.setContentsMargins(0,0,0,0)
        col.setSpacing(12)
        top, controls = pane(margin=16)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.search = QLineEdit()
        self.search.addAction(icon("search"), QLineEdit.ActionPosition.LeadingPosition)
        self.search.setPlaceholderText("Найти операцию")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedHeight(34)
        row.addWidget(self.search, 5)
        self.module = combo("Фильтр по модулю", 145)
        self.module.addItem("Все модули")
        for i in (0,1,2,3,4,5,6,8):
            self.module.addItem(MODULES[i], i)
        row.addWidget(self.module, 3)
        self.state = combo("Результат", 150)
        self.state.addItem("Все результаты")
        for key, name in RESULTS.items():
            self.state.addItem(name, key)
        row.addWidget(self.state, 3)
        self.export = Button(" Отчёт", symbol="report")
        self.export.setFixedHeight(34)
        self.export.setToolTip("Сохранить отфильтрованный список")
        self.export.clicked.connect(self.save)
        row.addWidget(self.export)
        self.clear = Button(" Очистить", "danger", symbol="trash")
        self.clear.setFixedHeight(34)
        self.clear.clicked.connect(self.clear_all)
        row.addWidget(self.clear)
        controls.addLayout(row)
        col.addWidget(top)
        self.stack = QStackedWidget()
        self.table = QTableWidget(0,4)
        self.table.setHorizontalHeaderLabels(("Дата и время", "Модуль", "Операция", "Результат"))
        head = self.table.horizontalHeader()
        head.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        for i, size in ((0, 174), (1, 202), (3, 134)):
            head.setSectionResizeMode(i, QHeaderView.ResizeMode.Fixed)
            self.table.setColumnWidth(i, size)
        head.setSectionResizeMode(2,QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(40)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.stack.addWidget(self.table)
        self.empty, empty = pane()
        empty.addStretch()
        empty.addWidget(glyph("history", ACCENT, 34, "#39271e", 66), 0, Qt.AlignmentFlag.AlignCenter)
        self.title = label("", "headline")
        self.detail = label("", "note")
        for widget in (self.title, self.detail):
            empty.addWidget(widget, 0, Qt.AlignmentFlag.AlignCenter)
        self.reset = Button("", symbol="right")
        self.reset.clicked.connect(self.reset_or_open)
        empty.addWidget(self.reset, 0, Qt.AlignmentFlag.AlignCenter)
        empty.addStretch()
        self.stack.addWidget(self.empty)
        col.addWidget(self.stack, 1)
        footer = QHBoxLayout()
        self.note = label("")
        footer.addWidget(self.note)
        footer.addStretch()
        self.total = label("", "micro")
        footer.addWidget(self.total)
        col.addLayout(footer)
        self.search.textChanged.connect(self.refresh)
        self.state.currentIndexChanged.connect(self.refresh)
        self.module.currentIndexChanged.connect(self.refresh)
        self.journal.changed.connect(self.refresh)
        self.refresh()

    def reset_or_open(self):
        if not self.journal.enabled:
            self.owner.switch_mode(8)
        elif not self.journal.items:
            self.owner.switch_mode(4)
        else:
            self.search.clear()
            self.module.setCurrentIndex(0)
            self.state.setCurrentIndex(0)

    def clear_all(self):
        if notice(self, "Очистить локальную историю?", "Будут удалены записи операций и список недавних файлов. "
                  "Сами файлы останутся на диске.", True, action="Очистить"):
            self.journal.clear()

    def refresh(self, *_):
        self.rows = []
        self.table.setUpdatesEnabled(False)
        self.table.setRowCount(0)
        for date, index, action, result in self.journal.items:
            if self.module.currentData() not in (index, None) or self.state.currentData() not in (result, None):
                continue
            row = (date, MODULES[index], ACTIONS[action], RESULTS[result])
            if not all(q in " ".join(row).casefold() for q in self.search.text().casefold().split()):
                continue
            i = len(self.rows)
            self.rows.append(row)
            self.table.insertRow(i)
            for k, value in enumerate(row):
                cell = QTableWidgetItem("  " + value)
                if k == 1:
                    cell.setIcon(icon(GLYPHS[index], "#aeb3be"))
                if k in (0,3):
                    cell.setForeground(QColor(COLORS[result] if k else "#a5a9b5"))
                self.table.setItem(i,k,cell)
        self.table.setUpdatesEnabled(True)
        self.stack.setCurrentIndex(0 if self.rows else 1)
        self.total.setText(f"{len(self.rows)} / {len(self.journal.items)}")
        self.note.setText(self.journal.error or "Последние 100 операций на этом ПК. Серийные номера и команды не сохраняются.")
        self.export.setEnabled(bool(self.rows))
        self.clear.setEnabled(bool(self.journal.items or self.journal.files))
        if not self.journal.enabled:
            title, detail, action = "История отключена", "Включить её можно в настройках программы.", "Настройки"
        elif not self.journal.items:
            title, detail, action = "Пока нет операций", "Здесь появятся результаты диагностики и прошивки.", "Перейти к обзору"
        else:
            title, detail, action = "Нет совпадений", "Попробуйте другие условия отбора.", "Сбросить фильтры"
        self.title.setText(title)
        self.detail.setText(detail)
        self.reset.setText(" " + action)

    def save(self):
        lines = ["GSMXAR Tool  /  История операций", ""]
        lines.extend("   ·   ".join(row) for row in self.rows)
        export_text(self, "GSMXAR-history.txt", "\n".join(lines)+"\n")


def installation_check(_):
    args = [sys.executable]
    if not getattr(sys, "frozen", False):
        args.append(str(Path(__file__).resolve().parents[1] / "mtk_pro_tool.py"))
    args.append("--verify-installation")
    with tempfile.TemporaryDirectory(prefix="gx-check-") as directory:
        proc = subprocess.run(args, cwd=directory, input=b"", capture_output=True, timeout=100,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if proc.returncode or b"GSMXAR Tool" not in proc.stdout or b"USB OFF" not in proc.stdout:
        raise ValueError("Проверка комплекта не пройдена. Используйте полную сборку программы.")
    return True


class Settings(QWidget):
    busyChanged = pyqtSignal(bool)

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.busy = False
        self.col = col = QVBoxLayout(self)
        col.setContentsMargins(0,0,0,0)
        col.setSpacing(14)
        top, content = pane("source", 18, 12)
        header = QHBoxLayout()
        header.setSpacing(12)
        header.addWidget(BrandMark(41))
        titles = QVBoxLayout()
        titles.setSpacing(2)
        titles.addWidget(label("GSMXAR Tool " + VERSION, "headline"))
        titles.addWidget(label("Офлайн-ключ на один запуск" if owner.offline else "Доступ через Guard", "muted"))
        header.addLayout(titles, 1)
        self.update_btn = Button(" Проверить обновления", "primary", symbol="update")
        self.update_btn.clicked.connect(owner.check_updates)
        self.update_btn.setFixedHeight(37)
        header.addWidget(self.update_btn)
        content.addLayout(header)
        col.addWidget(top)
        body = QHBoxLayout()
        body.setSpacing(14)
        self.options, left = pane(margin=20, spacing=12)
        left.addWidget(label("Рабочее место", "section"))
        left.addWidget(rule())
        self.animation = self.option(left, "Анимации", "3D-модель, переходы и индикаторы прогресса.", motion())
        self.animation.toggled.connect(lambda checked: set_motion(checked))
        self.keep = self.option(left, "История операций", "Хранить на этом ПК до 100 результатов.", owner.journal.enabled)
        self.paths = self.option(left, "Запоминать пути к файлам", "После перезапуска показывать до 8 недавних файлов.", owner.journal.remember)
        self.paths.setEnabled(self.keep.isChecked())
        self.keep.toggled.connect(self.configure)
        self.paths.toggled.connect(self.configure)
        self.hint = label("", "warning", True)
        self.hint.setVisible(bool(owner.journal.error))
        self.hint.setText(owner.journal.error)
        owner.journal.changed.connect(self.journal_change)
        left.addWidget(self.hint)
        left.addStretch()
        left.addWidget(rule())
        left.addWidget(label("Горячие клавиши", "strong"))
        for key, title in (("Ctrl + K", "Поиск действий"), ("Ctrl + O", "Открыть файл"), ("Ctrl + R", "Найти устройство"),
                           ("Ctrl + 0", "Вернуться к обзору")):
            row = QHBoxLayout()
            row.addWidget(label(title, "note"))
            row.addStretch()
            row.addWidget(label(key, "key"))
            left.addLayout(row)
        body.addWidget(self.options, 1)
        self.tools, right = pane(margin=20, spacing=12)
        right.addWidget(label("Компоненты", "section"))
        right.addWidget(rule())
        self.status = []
        for symbol, title in (("layers","Профили DA"), ("usb","Драйвер UsbDk"), ("chip","Библиотека libusb"),
                              ("android","ADB и Fastboot"), ("sprd","Модуль UNISOC")):
            row = QHBoxLayout()
            row.setSpacing(9)
            row.addWidget(glyph(symbol, "#b0b4bf"))
            row.addWidget(label(title, "note"))
            row.addStretch()
            status = label("—")
            row.addWidget(status)
            self.status.append(status)
            right.addLayout(row)
        self.drivers = Button(" Управление драйверами", symbol="settings")
        self.drivers.clicked.connect(self.open_drivers)
        right.addWidget(self.drivers)
        right.addStretch()
        right.addWidget(rule())
        right.addWidget(label("Самопроверка", "strong"))
        self.info = label("Проверить файлы, загрузчики и интерфейс без подключения телефона и сети.", "muted", True)
        right.addWidget(self.info)
        self.check_btn = Button(" Проверить комплект", symbol="shield")
        self.check_btn.clicked.connect(self.check)
        right.addWidget(self.check_btn)
        self.bar = TransferBar()
        self.bar.setFixedHeight(6)
        self.bar.hide()
        right.addWidget(self.bar)
        body.addWidget(self.tools, 1)
        col.addLayout(body, 1)
        self.panels = (self.options, self.tools, top)

    def option(self, layout, title, subtitle, state):
        check = QCheckBox(title)
        check.setChecked(state)
        check.setCursor(Qt.CursorShape.PointingHandCursor)
        check.setStyleSheet("font-weight:700; font-size:13px")
        group = QVBoxLayout()
        group.setSpacing(3)
        group.addWidget(check)
        note = label(subtitle, "muted", True)
        note.setContentsMargins(25,0,0,0)
        group.addWidget(note)
        layout.addLayout(group)
        return check

    def journal_change(self):
        self.hint.setText(self.owner.journal.error)
        self.hint.setVisible(bool(self.owner.journal.error))

    def configure(self):
        if not self.keep.isChecked() and (self.owner.journal.items or self.owner.journal.files):
            if not notice(self, "Отключить историю?", "Сохранённые результаты и список недавних файлов будут удалены.",
                          True, action="Отключить и очистить"):
                with QSignalBlocker(self.keep):
                    self.keep.setChecked(True)
                return
        with QSignalBlocker(self.paths):
            self.paths.setEnabled(self.keep.isChecked())
            if not self.keep.isChecked():
                self.paths.setChecked(False)
        self.owner.journal.configure(self.keep.isChecked(), self.paths.isChecked())

    def open_drivers(self):
        if self.owner.available():
            self.owner.switch_mode(0)
            self.owner.drivers.setChecked(True)
            self.owner.left_scroll.verticalScrollBar().setValue(0)

    def refresh(self):
        from .catalog import resources
        from .pac import native_helper
        root = resources()
        flags = self.owner.status_flags
        try:
            native_helper()
            sprd = True
        except (OSError, ValueError):
            sprd = False
        count = len(self.owner.spft_page.models)
        state = [(count>0, str(count)), (flags["usbdk"] and not self.owner.usbdk_stopped, "Активен"),
                 (flags["libusb"], "Есть"), (all((root / n).is_file() for n in
                 ("adb.exe","fastboot.exe","AdbWinApi.dll","AdbWinUsbApi.dll")), "Есть"), (sprd, "Есть")]
        for label_, (ok, text) in zip(self.status, state):
            label_.setText(text if ok else "Проверить")
            label_.setStyleSheet("color:" + (MINT if ok else "#ffb471"))

    def check(self):
        if not self.owner.available():
            return
        self.busy = True
        self.info.setText("Проверяем комплект…")
        self.info.setStyleSheet("")
        for b in (self.drivers, self.update_btn, self.check_btn):
            b.setEnabled(False)
        self.bar.show()
        self.bar.set_active(True)
        self.busyChanged.emit(True)
        self.task = Task(self, installation_check, lambda _: self.done(True), lambda e: self.done(False, str(e)))

    def done(self, ok, reason=""):
        self.info.setText("Проверка пройдена. Файлы программы на месте." if ok else reason[:170])
        self.info.setStyleSheet("color:" + (MINT if ok else "#ffae85"))
        self.bar.hide()
        self.bar.set_active(False)
        for b in (self.drivers, self.update_btn, self.check_btn):
            b.setEnabled(True)
        self.owner.journal.event(8, "install", "ok" if ok else "failed")
        self.owner.run_full_diagnostics()
        self.refresh()
        self.busy = False
        self.busyChanged.emit(False)

    def showEvent(self, e):
        super().showEvent(e)
        if hasattr(self.owner, "usbdk_stopped"):
            self.refresh()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        small = self.height() < 630
        self.col.setSpacing(10 if small else 14)
        for p in self.panels:
            m = 13 if small else 20
            p.layout().setContentsMargins(m, m, m, m)
            p.layout().setSpacing(8 if small else 13)
