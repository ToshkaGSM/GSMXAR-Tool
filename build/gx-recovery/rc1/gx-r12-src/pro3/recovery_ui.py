"""ADB → Recovery. An explicit selection and a fresh review for each ZIP."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (QApplication, QDialog, QFileDialog, QHBoxLayout, QListWidget,
                             QListWidgetItem, QMenu, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget)

from pro_ui import ACCENT, MINT, Button, FitLabel, LogView, glyph, icon, label, pane, rule
from . import recovery as rc
from . import recovery_flash as flash
from . import recovery_io as transport
from . import recovery_zip as archive
from .adb_console import CommandLine, ConsoleSyntax
from .analyzer import export_text
from .firmware import pretty
from .panels import combo, narrow, notice, small
from .recovery_review import Review
from .work import Interrupted, Task

INDEX = 3
COLOR = {"ok": MINT, "warn": "#f8bc79", "failed": "#ff908a", "cancel": "#adb3c1"}


class PackageRow(QWidget):
    def __init__(self, package):
        super().__init__()
        self.package = package
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        row = QHBoxLayout(self)
        row.setContentsMargins(5, 3, 5, 3)
        row.setSpacing(10)
        row.addWidget(glyph("package", ACCENT, 19, "#3b2822", 34))
        column = QVBoxLayout()
        column.setSpacing(3)
        column.addWidget(narrow(FitLabel(package.path.name, "strong", middle=True)))
        detail = f"{pretty(package.size)}   ·   {package.kind}"
        if package.targets:
            detail += "   ·   " + ", ".join(package.targets)
        if package.wipe:
            detail = "Очистка данных   ·   " + detail
        column.addWidget(narrow(FitLabel(detail, "warning" if package.wipe else "muted")))
        row.addLayout(column, 1)
        self.mark = label("")
        row.addWidget(self.mark)

    def result(self, text, tone):
        self.mark.setText(text)
        self.mark.setStyleSheet("color:" + COLOR[tone])


class Recovery(QWidget):
    def __init__(self, page):
        super().__init__()
        self.page = page
        self.profile = None
        self.control = None
        self.session_serial = None
        self.phase = ""
        self.setAcceptDrops(True)
        self.root = QHBoxLayout(self)
        self.root.setContentsMargins(0, 0, 0, 0)
        self.root.setSpacing(12)
        self._files()
        self._console()
        self.shortcut = QShortcut(QKeySequence("Ctrl+L"), self)
        self.shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.shortcut.activated.connect(self.clear_log)
        self.mode.currentIndexChanged.connect(self.refresh_controls)
        self.files.currentRowChanged.connect(self.refresh_controls)
        self.log.textChanged.connect(self.log_controls)
        for obj in (self.mode, self.folder):
            obj.installEventFilter(page)
        self.refresh_controls()

    def _files(self):
        self.left, col = pane(margin=16, spacing=11)
        self.left.setMinimumWidth(344)
        self.left.setMaximumWidth(540)
        self.root.addWidget(self.left, 41)
        row = QHBoxLayout()
        row.setSpacing(9)
        row.addWidget(glyph("package", ACCENT, 19))
        row.addWidget(label("Архивы ZIP", "section"))
        self.count = label("0", "key")
        row.addWidget(self.count)
        row.addStretch()
        self.browse = Button(" Добавить", symbol="open")
        self.browse.setFixedHeight(34)
        self.browse.setToolTip("Выбрать один или несколько ZIP   ·   Ctrl+O")
        self.browse.clicked.connect(self.pick)
        row.addWidget(self.browse)
        col.addLayout(row)
        self.list_stack = QStackedWidget()
        self.empty, hint = pane("gridEmpty", 10, 7)
        hint.addStretch()
        self.art = glyph("restore", ACCENT, 26, "#38261f", 52)
        hint.addWidget(self.art, 0, Qt.AlignmentFlag.AlignCenter)
        hint.addWidget(label("Перетащите ZIP сюда", "strong"), 0, Qt.AlignmentFlag.AlignCenter)
        prompt = label("Можно выбрать несколько архивов.\nУстановка — по одному.", "muted", True)
        prompt.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint.addWidget(prompt)
        hint.addStretch()
        self.list_stack.addWidget(self.empty)
        self.files = QListWidget()
        self.files.setObjectName("recoveryFiles")
        self.files.setAccessibleName("Архивы ZIP с компьютера")
        self.files.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.files.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.files.setSpacing(2)
        self.files.setAcceptDrops(False)
        self.list_stack.addWidget(self.files)
        # A scrolling list's preferred 192 px is not a minimum for the entire desktop.
        self.list_stack.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Ignored)
        self.list_stack.setMinimumHeight(84)
        col.addWidget(self.list_stack, 1)
        self.detail = QWidget()
        summary = QHBoxLayout(self.detail)
        summary.setContentsMargins(0, 0, 0, 0)
        summary.setSpacing(8)
        summary.addWidget(label("SHA-256", "muted"))
        self.hash = narrow(FitLabel("", "mono", middle=True))
        summary.addWidget(self.hash, 1)
        self.copy_hash = small("copy", "Скопировать SHA-256", self.copy_digest)
        self.remove = small("trash", "Убрать выбранный архив из списка", self.remove_file)
        summary.addWidget(self.copy_hash)
        summary.addWidget(self.remove)
        col.addWidget(self.detail)
        col.addWidget(rule())
        self.mode = combo("Способ передачи ZIP")
        for value, name in flash.METHODS.items():
            self.mode.addItem(name, value)
        self.folder = combo("Папка на телефоне")
        self.folder.addItems(rc.FOLDERS)
        for ctrl, name in ((self.mode, "Способ"), (self.folder, "Папка")):
            block = QWidget()
            line = QHBoxLayout(block)
            line.setContentsMargins(0, 0, 0, 0)
            field = label(name)
            field.setFixedWidth(67)
            line.addWidget(field)
            line.addWidget(ctrl, 1)
            col.addWidget(block)
            if ctrl is self.folder:
                self.folder_row = block
        self.hint = label("", "note", True)
        self.hint.setMinimumHeight(36)
        col.addWidget(self.hint)
        self.start = Button(" Установить ZIP", "primary", symbol="play")
        self.start.setFixedHeight(40)
        self.start.clicked.connect(self.start_action)
        col.addWidget(self.start)

    def _console(self):
        self.right, col = pane(margin=16, spacing=11)
        self.root.addWidget(self.right, 59)
        row = QHBoxLayout()
        row.setSpacing(7)
        row.addWidget(glyph("console", ACCENT, 19))
        row.addWidget(label("Консоль рекавери", "section"))
        self.info = narrow(FitLabel(""), 0)
        row.addWidget(self.info, 1)
        col.addLayout(row)
        self.log = LogView("Выберите быструю команду сверху или введите help. Для прошивки выберите ZIP слева.")
        self.log.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        self.log.setMinimumHeight(90)
        self.log.setAcceptDrops(False)
        self.log.setAccessibleName("Журнал рекавери")
        self.log.empty_title.setText("Команды и ход установки")
        self.log.art.caption = "ZIP"
        self.syntax = ConsoleSyntax(self.log.document())
        self.copy = small("copy", "Скопировать вывод", self.copy_log)
        self.save = small("save", "Сохранить журнал", self.save_log)
        self.clear = small("trash", "Очистить журнал и историю ввода   ·   Ctrl+L", self.clear_log)
        self.log.find_panel(row, col)
        for button in (self.copy, self.save, self.clear):
            row.addWidget(button)
        commands = QHBoxLayout()
        commands.setSpacing(6)
        self.quick, self.groups = {}, []
        for title, entries in rc.QUICK.items():
            button = Button(title)
            button.setObjectName("recoveryQuick")
            button.setFixedHeight(34)
            button.setAccessibleName("Быстрые команды · " + title)
            menu = QMenu(button)
            menu.setToolTipsVisible(True)
            for item in entries:
                action = menu.addAction(icon(item.icon, ACCENT), item.name)
                action.setToolTip("adb " + item.command if item.command not in ("info", "log") else item.name)
                action.triggered.connect(lambda _, cmd=item.command: self.run(cmd, quick=True))
                self.quick[item.command] = action
            button.setMenu(menu)
            self.groups.append(button)
            commands.addWidget(button)
        commands.addStretch()
        col.addLayout(commands)
        col.addWidget(self.log, 1)
        line = QHBoxLayout()
        line.setSpacing(8)
        line.addWidget(label("adb ›", "overline"))
        self.edit = CommandLine()
        self.edit.setAcceptDrops(False)
        self.edit.setPlaceholderText("info, log, df -h или help")
        self.edit.setAccessibleName("Команда рекавери")
        self.edit.setFixedHeight(38)
        self.edit.returnPressed.connect(self.submit)
        line.addWidget(self.edit, 1)
        self.send = Button(" Выполнить", symbol="right")
        self.send.setToolTip("Выполнить команду   ·   Enter")
        self.send.setFixedHeight(38)
        self.send.clicked.connect(self.submit)
        line.addWidget(self.send)
        col.addLayout(line)
        self.footer = QWidget()
        foot = QHBoxLayout(self.footer)
        foot.setContentsMargins(0, 0, 0, 0)
        foot.addWidget(label("↑ ↓   История ввода"))
        foot.addStretch()
        self.help = Button(" Примеры", "tab", symbol="help")
        self.help.clicked.connect(lambda: self.run("help", quick=True))
        foot.addWidget(self.help)
        col.addWidget(self.footer)

    def selected(self):
        item = self.files.currentItem()
        return self.files.itemWidget(item).package if item and self.files.itemWidget(item) else None

    def method(self):
        return self.mode.currentData()

    def pick(self):
        if not self.page.owner.available():
            return
        files, _ = QFileDialog.getOpenFileNames(self, "Выберите архивы для рекавери", "", "ZIP (*.zip *.ZIP)")
        self.add_files(files)

    def add_files(self, paths):
        if self.page.busy or not paths or not self.page.owner.available():
            return
        if len(paths) + self.files.count() > archive.MAX_ZIPS:
            self.page.status(f"В списке помещается до {archive.MAX_ZIPS} архивов.", "warn")
            return
        paths = tuple(paths)
        self.page.begin("Проверяем ZIP на ПК…")

        def verify(tick):
            found, errors = [], []
            for i, path in enumerate(paths):
                previous = -1

                def progress(n, total):
                    nonlocal previous
                    pc = int(n*100/total) if total else 0
                    if pc != previous:
                        tick(i+1, pc)
                        previous = pc
                    else:
                        tick()
                try:
                    found.append(archive.inspect(path, progress))
                except (OSError, ValueError) as exc:
                    errors.append(f"{Path(path).name}   ·   {exc}")
            return found, errors

        def progress(i, pc):
            self.page.bar.setValue(round(((i-1)*100+pc)/len(paths)))
            self.page.status(f"CRC и SHA-256   ·   Архив {i} из {len(paths)}   ·   {pc} %")

        def ready(result):
            found, errors = result
            first = None
            for package in found:
                index = self._add(package)
                if first is None:
                    first = index
            if first is not None:
                self.files.setCurrentRow(first)
            elif errors:
                # Never leave a previous ZIP armed after a failed replacement.
                self.files.setCurrentRow(-1)
            for message in errors:
                self.log.appendPlainText("[Ошибка] " + message)
            message = (f"Проверено архивов — {len(found)}. Выберите способ передачи." if not errors else
                       f"Проверено {len(found)} из {len(paths)}. Подробности в журнале.")
            self.page.status(message, "ok" if not errors else "warn")
            self.page.owner.journal.event(5, "zip_check", "warn" if errors else "ok")

        self.page.task = Task(self.page, verify, ready, lambda e: self.failed(e, "zip_check"),
                              progress, self.page.finish)

    def _add(self, package):
        for i in range(self.files.count()):
            item = self.files.item(i)
            row = self.files.itemWidget(item)
            if row.package.path == package.path:
                if row.package != package:
                    self._bind(item, package)
                return i
        item = QListWidgetItem()
        item.setSizeHint(QSize(0, 58))
        self.files.addItem(item)
        self._bind(item, package)
        return self.files.count()-1

    def _bind(self, item, package):
        item.setData(Qt.ItemDataRole.AccessibleTextRole, package.path.name + " " + package.kind)
        item.setToolTip(str(package.path) + "\n" + package.kind + "   ·   " + pretty(package.size))
        self.files.setItemWidget(item, PackageRow(package))

    def remove_file(self):
        if not self.page.busy and self.files.currentRow() >= 0:
            self.files.takeItem(self.files.currentRow())
            self.refresh_controls()

    def copy_digest(self):
        package = self.selected()
        if package:
            QApplication.clipboard().setText(package.sha256)
            self.page.status("SHA-256 скопирован.", "ok")

    def selection(self, device):
        if not self.profile or self.profile.device != device:
            self.profile = None
        if device and self.session_serial and device.serial != self.session_serial:
            self.reset()
            for i in range(self.files.count()):
                self.files.itemWidget(self.files.item(i)).result("", "ok")
        if device:
            self.session_serial = device.serial
            if device.state == "sideload":
                self.mode.setCurrentIndex(self.mode.findData(flash.SIDE))

    def describe(self):
        device = self.page.current()
        if not device:
            return ("Выберите устройство сверху." if self.page.devices else
                    "Подключите телефон по USB и нажмите «Найти».")
        if device.state == "sideload":
            return "Sideload активен. Для команд выйдите из этого режима."
        if self.profile:
            return "   ·   ".join(v for v in (self.profile.title, self.profile.codename,
                                  "Слот " + self.profile.slot if self.profile.slot else "",
                                  self.profile.battery) if v)
        if device.state == "recovery":
            return "Рекавери подключено. «Определить» покажет версию и слот."
        if device.state == "device":
            return "Загружен Android. Если открыто рекавери, нажмите «Определить»."
        if device.state in ("unauthorized", "authorizing"):
            return "Разрешите отладку по USB на телефоне и повторите поиск."
        return "Проверьте кабель и нажмите «Найти»."

    def _next(self):
        device = self.page.current()
        state = device.state if device else ""
        method = self.method()
        package = self.selected()
        recovery = rc.in_recovery(device, self.profile)
        if not device or state not in rc.STATES:
            return None, "Выберите телефон и нужный способ передачи. ZIP можно проверить без подключения."
        if state == "sideload" and method != flash.SIDE:
            return None, "Для копирования выйдите из Sideload и повторите поиск."
        if method != flash.COPY and package and not package.installable:
            if state == "sideload":
                return None, "В ZIP нет установщика. Для копирования выйдите из Sideload и повторите поиск."
            return None, "Установщик не найден. Для этого ZIP выберите «Только копирование»."
        if method == flash.SIDE and state != "sideload":
            if recovery:
                if self.profile and not self.profile.cli:
                    return None, "Включите ADB Sideload в меню рекавери и нажмите «Найти»."
                return "twrp sideload", "Включите Sideload на телефоне или через TWRP кнопкой ниже. ZIP сам не запустится."
            return "reboot sideload", "Телефон перезагрузится в Sideload, если прошивка поддерживает этот режим."
        if state == "device" and not recovery:
            return "reboot recovery", "Для работы с памятью перейдите в рекавери. Проверьте доступ к файлам на телефоне."
        if method == flash.INSTALL and self.profile and not self.profile.cli:
            return None, "Команда twrp не найдена. Выберите Sideload или копирование."
        if not package:
            if self.files.count():
                return None, "Выберите архив в списке. Проверьте имя и SHA-256 перед передачей."
            return None, "Добавьте ZIP с компьютера. Сначала программа проверит архив."
        if method == flash.SIDE:
            return "review", "Рекавери получит ZIP по USB и запустит установку после вашего подтверждения."
        if method == flash.COPY:
            return "review", "Копия останется в отдельной папке. Установку можно запустить на телефоне."
        return "review", "Копируем ZIP, сверяем SHA-256 и запускаем twrp install. Копия останется в памяти."

    def refresh_controls(self, *_):
        busy = self.page.busy
        device = self.page.current()
        current = self.selected()
        self.count.setText(str(self.files.count()))
        self.list_stack.setCurrentIndex(int(bool(self.files.count())))
        self.detail.setVisible(bool(current))
        self.hash.setText(current.sha256 if current else "")
        self.folder_row.setVisible(self.method() != flash.SIDE)
        action, hint = self._next()
        self.hint.setText(hint)
        name = {"twrp sideload": "Включить Sideload", "reboot sideload": "Перейти в Sideload",
                "reboot recovery": "Перейти в рекавери"}.get(action, flash.BUTTONS[self.method()])
        symbol = "usb" if action and action != "review" else "restore" if self.method() == flash.COPY else "play"
        if self.start.symbol != symbol:
            self.start.symbol = symbol
            self.start.set_role("primary")
        self.start.setText(" " + name)
        self.start.setToolTip(hint)
        self.start.setEnabled(not busy and bool(action))
        for obj in (self.files, self.browse, self.remove, self.edit, self.send, self.help, self.folder):
            obj.setEnabled(not busy)
        self.mode.setEnabled(not busy and not (device and device.state == "sideload"))
        for command, item in self.quick.items():
            item.setEnabled(not busy and rc.allowed(rc.parse(command), device, self.profile))
        for group in self.groups:
            group.setEnabled(any(a.isEnabled() for a in group.menu().actions()))
        self.log_controls()

    def log_controls(self):
        empty = self.log.document().isEmpty()
        self.clear.setEnabled(not self.page.busy and (not empty or bool(self.edit.history)))
        self.copy.setEnabled(not empty)
        self.save.setEnabled(not empty and not self.page.busy)

    def reset(self):
        self.edit.history.clear()
        self.edit.position = 0
        self.edit.draft = ""
        self.edit.clear()
        self.log.hide_query()
        self.log.clear()
        self.info.clear()

    def clear_log(self):
        if not self.page.busy:
            self.reset()
            self.edit.setFocus()

    def copy_log(self):
        QApplication.clipboard().setText(self.log.toPlainText())
        self.info.setText("Скопировано")

    def save_log(self):
        if export_text(self, "GSMXAR-Recovery.txt", self.log.toPlainText()):
            self.info.setText("Сохранено")

    def _record(self, text):
        self.log.appendPlainText(f"[{datetime.now():%H:%M:%S}]   {text}")

    def _result(self, action, tone, message):
        self.page.owner.journal.event(5, action, tone)
        title = {"ok": "Готово", "warn": "Проверьте", "failed": "Ошибка", "cancel": "Отменено"}[tone]
        self.info.setText(title)
        self.info.setStyleSheet("color:" + COLOR[tone])
        self.log.appendPlainText((f"[{title}] " if tone != "ok" else "") + message + "\n")
        self.page.status(message if len(message) < 100 and "\n" not in message else
                         title + ". Подробности в журнале рекавери.", tone)

    def failed(self, exc, action):
        tone = ("cancel" if isinstance(exc, Interrupted) else
                "warn" if isinstance(exc, transport.Uncertain) else "failed")
        text = str(exc) or "Не удалось выполнить операцию. Проверьте подключение."
        if action in flash.METHODS and self.control and self.control.writing:
            self._mark("Проверить" if tone == "warn" else "Ошибка", tone)
            if action == flash.SIDE:
                self.page.set_devices(())
        if action == "recovery_switch":
            self.page.set_devices(())
            if tone == "cancel":
                text = "Ожидание остановлено. Смена режима уже запрошена. Нажмите «Найти» после подключения."
        self._result(action, tone, text)

    def _mark(self, message, tone):
        item = self.files.currentItem()
        if item:
            self.files.itemWidget(item).result(message, tone)

    def progress(self, kind, value):
        if kind == "waiting":
            # Cancelling here stops polling only. The reboot itself has already been sent.
            self.page.stop.setText(" Не ждать")
            self.page.stop.setEnabled(True)
            self.page.stop.show()
        elif kind == "line":
            self.log.appendPlainText(str(value))
        elif kind == "phase":
            self.phase = value
            self.page.bar.setValue(0)
            self.page.status(value)
            self._record(value)
            self.info.setText("Выполнение…")
            if self.control and self.control.writing:
                self.page.stop.setText(" Прервать ADB")
        elif kind == "percent":
            self.page.bar.setValue(max(0, min(100, value)))
            self.info.setText(f"{value} %")
            self.page.status(f"{self.phase}   ·   {value} %")

    def submit(self):
        self.run(self.edit.text())

    def run(self, text, quick=False):
        page, device, profile = self.page, self.page.current(), self.profile
        if page.busy or not page.owner.available():
            return
        try:
            args = rc.parse(text, device)
            if not rc.allowed(args, device, profile):
                if device and device.state == "sideload":
                    raise ValueError("В Sideload команды shell недоступны. Выйдите из режима и повторите поиск.")
                raise ValueError("Выберите телефон в рекавери и нажмите «Определить».")
        except ValueError as exc:
            page.status(str(exc), "warn")
            self.edit.setFocus()
            return
        change = args in rc.REBOOTS
        if change:
            title = ("Включить ADB Sideload?" if args == rc.TWRP_SIDE else
                     f"Перезагрузить в {rc.REBOOTS[args]}?")
            detail = ("Связь ADB прервётся. Установка ZIP не запускается. Не меняйте режим во время записи." if
                      args == rc.TWRP_SIDE else "Сохраните данные и убедитесь, что на телефоне не идёт установка. "
                      "После перезагрузки подключение ADB изменится.")
            if not notice(self, title, f"{device.title}   ·   {device.serial}\n\n{detail}", True,
                          action="Включить" if args == rc.TWRP_SIDE else "Перезагрузить"):
                return
            if page.current() != device or not page.owner.available():
                return
        draft = self.edit.text() if quick else ""
        self.edit.remember(text.strip())
        self.edit.setText(draft)
        action = "recovery_switch" if change else "recovery_cmd"
        self._record(("adb " if args not in (("info",), ("help",)) else "") + " ".join(args))
        self.info.setStyleSheet("")
        self.info.setText("Выполнение…")
        page.begin("Меняем режим телефона…" if change else "Выполняем запрос…", cancellable=not change)

        def done(reply):
            if reply.devices is not None:
                page.set_devices(reply.devices, True)
                if change and page.current() is None:
                    for i in range(page.select.count()):
                        item = page.select.itemData(i)
                        if item and item.serial == device.serial:
                            page.select.setCurrentIndex(i)
                            break
            if reply.profile:
                self.profile = reply.profile
            self._result(action, reply.tone, reply.output)
            if not change and reply.tone == "ok":
                page.describe()

        page.task = Task(page, lambda tick: rc.execute(args, device, tick, confirmed=change,
                             profile=profile, wait=25), done, lambda exc: self.failed(exc, action),
                         self.progress, page.finish)

    def start_action(self):
        page = self.page
        if page.busy or not page.owner.available():
            return
        action, reason = self._next()
        if not action:
            page.status(reason, "warn")
            return
        if action != "review":
            self.run(action, quick=True)
            return
        device, package, method = page.current(), self.selected(), self.method()
        folder = "" if method == flash.SIDE else self.folder.currentText()
        self.info.setStyleSheet("")
        self.info.setText("Проверка…")
        page.begin("Проверяем телефон перед подтверждением…")

        def failed(exc):
            self.failed(exc, method)
            page.finish()

        page.task = Task(page, lambda tick: flash.prepare(package, device, method, folder, tick),
                         self._review, failed)

    def _review(self, plan):
        page = self.page
        self.profile = plan.profile
        page.stop.hide()
        page.bar.hide()
        page.status("Сверьте устройство, архив и способ передачи.")
        self.info.setText("Подтверждение")
        dialog = Review(self, plan)
        try:
            approved = dialog.exec() == QDialog.DialogCode.Accepted
            expected = dialog.expected.text()
            wipe = dialog.wipe.isChecked()
        finally:
            dialog.deleteLater()
        folder = "" if self.method() == flash.SIDE else self.folder.currentText()
        if (not approved or self.selected() != plan.package or page.current() != plan.device or
                self.method() != plan.method or plan.folder != folder):
            self._result(plan.method, "cancel", "Передача ZIP отменена до запуска.")
            page.finish()
            return

        self._record(f"{flash.METHODS[plan.method]}   ·   {plan.package.path.name}")
        self.control = control = transport.Transfer()
        page.status("Подготовка ZIP…")
        page.bar.setValue(0)
        page.bar.show()
        page.stop.setEnabled(True)
        page.stop.show()

        def done(result):
            mark = "Проверить" if result.tone != "ok" else {
                flash.SIDE: "Передан", flash.COPY: "Копия", flash.INSTALL: "TWRP"}[plan.method]
            self._mark(mark, result.tone)
            if plan.method == flash.SIDE:
                page.set_devices(())
            self._result(plan.method, result.tone, result.message)

        def finish():
            self.control = None
            page.finish()

        page.task = Task(page, lambda tick: flash.execute(plan, control, tick, confirmed=True,
                             expected=expected, wipe_confirmed=wipe), done,
                         lambda exc: self.failed(exc, plan.method), self.progress, finish)

    def stop_transfer(self):
        control = self.control
        if not control:
            return
        if not control.stop():
            if not notice(self, "Прервать клиент ADB?",
                          "Установка на телефоне может продолжаться. Обрыв передачи может повредить систему. "
                          "Если ADB показывает 47 %, это само по себе не означает сбой.",
                          True, action="Прервать ADB"):
                return
            if self.control is not control:
                return
            control.stop(force=True)
        self.page.stop.setEnabled(False)
        self.page.status("Останавливаем клиент ADB. Дождитесь сообщения в журнале.", "warn")

    def _drop_ok(self, event):
        urls = event.mimeData().urls()
        return (not self.page.busy and self.page.owner.available() and bool(urls) and
                all(url.isLocalFile() and url.toLocalFile().lower().endswith(".zip") for url in urls))

    def _drop_style(self, on):
        for obj in (self.empty, self.files):
            obj.setProperty("drop", on)
            obj.style().unpolish(obj)
            obj.style().polish(obj)
            obj.update()

    def dragEnterEvent(self, event):
        if self._drop_ok(event):
            self._drop_style(True)
            event.acceptProposedAction()

    def dragLeaveEvent(self, event):
        self._drop_style(False)

    def dropEvent(self, event):
        self._drop_style(False)
        if self._drop_ok(event):
            event.acceptProposedAction()
            self.add_files([url.toLocalFile() for url in event.mimeData().urls()])

    def resizeEvent(self, event):
        super().resizeEvent(event)
        short = self.height() < 470
        self.art.setVisible(not short)
        self.footer.setVisible(not short)
        for obj in (self.left, self.right):
            margin = 11 if short else 16
            obj.layout().setContentsMargins(margin, margin, margin, margin)
            obj.layout().setSpacing(7 if short else 11)
