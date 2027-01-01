"""Checksum and format panel, isolated from phone I/O."""
from pathlib import Path
import time
from PyQt6.QtCore import QTimer, pyqtSignal
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (QApplication, QFileDialog, QHBoxLayout, QLineEdit,
                             QSizePolicy, QStackedWidget, QVBoxLayout, QWidget)

from pro_ui import ACCENT, Button, FitLabel, glyph, label, pane, rule
from .firmware import pretty
from .graphics import TransferBar
from .inspect_file import analyze, FORMATS
from .panels import notice, small
from . import payload
from .payload_ui import PayloadPanel
from .records import MODULES
from .trust import write_atomic
from .work import Task, Interrupted
from .zip_browser import ArchiveBrowser


def export_text(parent, name, text, avoid=()):
    path, _ = QFileDialog.getSaveFileName(parent, "Сохранить отчёт", name, "Текст (*.txt)")
    if path:
        try:
            target = Path(path)
            if target.suffix.lower() != ".txt":
                target = target.with_name(target.name + ".txt")
                if target.exists() and not notice(parent, "Заменить файл?", target.name, True, action="Заменить"):
                    return
            if target.is_symlink() or any(target.resolve() == Path(p).resolve() for p in avoid):
                raise ValueError("Для отчёта нужен отдельный файл.")
            write_atomic(target, text.encode("utf-8-sig"))
            return True
        except (OSError, ValueError) as exc:
            notice(parent, "Не удалось записать отчёт", str(exc))
    return False


class Analyzer(QWidget):
    busyChanged = pyqtSignal(bool)

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.busy = False
        self.extracting = False
        self.result = None
        self.path = None
        self.setAcceptDrops(True)
        self.col = col = QVBoxLayout(self)
        col.setContentsMargins(0,0,0,0)
        col.setSpacing(14)
        self.source, top = pane("source", 20, 12)
        row = QHBoxLayout()
        row.setSpacing(15)
        row.addWidget(glyph("inspect", ACCENT, 27, "#3b2822", 54))
        file = QVBoxLayout()
        file.setSpacing(3)
        self.title = FitLabel("Перетащите файл в это окно", "section", middle=True)
        self.subtitle = FitLabel("ZIP, payload.bin, образ раздела, PAC, Scatter или другой файл", "note", middle=True)
        for obj in (self.title, self.subtitle):
            obj.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            file.addWidget(obj)
        row.addLayout(file, 1)
        self.cancel = Button(" Остановить", "danger", symbol="stop")
        self.cancel.clicked.connect(self.cancel_task)
        self.cancel.hide()
        self.repeat = Button(" Повторить", symbol="refresh")
        self.repeat.clicked.connect(lambda: self.open(self.path))
        self.repeat.hide()
        self.browse = Button(" Выбрать файл", "primary", symbol="open")
        self.browse.clicked.connect(self.pick)
        for button in (self.cancel, self.repeat, self.browse):
            button.setFixedHeight(38)
            row.addWidget(button)
        top.addLayout(row)
        self.bar = TransferBar()
        self.bar.setRange(0, 1000)
        self.bar.setFixedHeight(6)
        top.addWidget(self.bar)
        line = QHBoxLayout()
        self.state = FitLabel("Анализ выполняется на компьютере. Подключать телефон не нужно.")
        self.state.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        line.addWidget(self.state, 1)
        self.count = label("0 %", "mono")
        line.addWidget(self.count)
        top.addLayout(line)
        col.addWidget(self.source)
        self.body, body = pane(margin=22, spacing=13)
        details = QHBoxLayout()
        details.setSpacing(12)
        details.addWidget(glyph("package", "#b2a1ff", 22, "#302b43", 42))
        info = QVBoxLayout()
        info.setSpacing(4)
        self.form = FitLabel("Сведения о файле", "section")
        self.more = FitLabel("После чтения здесь появятся формат и размер.")
        for w in (self.form, self.more):
            w.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            info.addWidget(w)
        details.addLayout(info, 1)
        self.files_tab = Button(" Содержимое", "active", symbol="folder")
        self.ota_tab = Button(" Разделы", "tab", symbol="layers")
        self.ota_tab.setToolTip("Выбрать образы для извлечения из payload.bin")
        self.ota_tab.clicked.connect(lambda: self.show_files(2))
        self.hash_tab = Button(" Суммы", "tab", symbol="hash")
        self.hash_tab.setToolTip("Сверить SHA-256 и CRC32 архива")
        self.files_tab.clicked.connect(lambda: self.show_files(True))
        self.hash_tab.clicked.connect(lambda: self.show_files(False))
        for button in (self.files_tab, self.ota_tab, self.hash_tab):
            button.setFixedHeight(35)
            details.addWidget(button)
        self.route = Button("", "secondary", symbol="launch")
        self.route.clicked.connect(self.go)
        self.route.hide()
        details.addWidget(self.route)
        body.addLayout(details)
        body.addWidget(rule())
        self.pages = QStackedWidget()
        body.addWidget(self.pages, 1)
        self.digest_page = QWidget()
        self.pages.addWidget(self.digest_page)
        self.browser = ArchiveBrowser(self)
        self.pages.addWidget(self.browser)
        self.ota = PayloadPanel(self)
        self.pages.addWidget(self.ota)
        self.find = QShortcut(QKeySequence.StandardKey.Find, self)
        self.find.activated.connect(self.focus_search)
        body = QVBoxLayout(self.digest_page)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(13)
        self.hashes, self.buttons = [], []
        for i, key in enumerate(("SHA-256", "CRC32")):
            r = QHBoxLayout()
            title = label(key, "mono")
            title.setFixedWidth(72)
            r.addWidget(title)
            edit = QLineEdit()
            edit.setObjectName("hash")
            edit.setReadOnly(True)
            edit.setAccessibleName(key)
            edit.setPlaceholderText("Ожидание файла")
            edit.setMinimumHeight(35)
            edit.setMinimumWidth(140)
            self.hashes.append(edit)
            r.addWidget(edit, 1)
            btn = small("copy", "Скопировать " + key, lambda checked, idx=i: self.copy(idx))
            self.buttons.append(btn)
            r.addWidget(btn)
            body.addLayout(r)
        body.addStretch(1)
        body.addWidget(label("Сверка с оригиналом", "strong"))
        self.expected = QLineEdit()
        self.expected.setObjectName("hash")
        self.expected.setAccessibleName("Контрольная сумма из источника")
        self.expected.setMinimumHeight(38)
        self.expected.setPlaceholderText("Вставьте SHA-256 или CRC32 от поставщика прошивки")
        self.expected.setMaxLength(1024)
        self.expected.setClearButtonEnabled(True)
        self.expected.textChanged.connect(self.compare)
        body.addWidget(self.expected)
        self.match = label("", "note", True)
        self.match.setMinimumHeight(23)
        body.addWidget(self.match)
        body.addStretch(1)
        actions = QHBoxLayout()
        self.feedback = label("", "ready")
        self.clear = QTimer(self)
        self.clear.setSingleShot(True)
        self.clear.timeout.connect(self.feedback.clear)
        actions.addWidget(self.feedback)
        actions.addStretch()
        self.save = Button(" Сохранить отчёт", symbol="report")
        self.save.clicked.connect(self.export)
        actions.addWidget(self.save)
        body.addLayout(actions)
        col.addWidget(self.body, 1)
        self.reset()
        self.watch = QTimer(self)
        self.watch.setInterval(1750)
        self.watch.timeout.connect(self.verify_current)

    def reset(self):
        self.result = None
        self.clear_directory()
        self.route.hide()
        self.save.setEnabled(False)
        self.feedback.clear()
        for edit, btn in zip(self.hashes, self.buttons):
            edit.clear()
            edit.setToolTip("")
            btn.setEnabled(False)
        self.compare()

    def clear_directory(self):
        self.show_files(False)
        self.files_tab.hide()
        self.ota_tab.hide()
        self.ota.set_manifest(None)
        self.hash_tab.hide()
        self.find.setEnabled(False)
        self.browser.set_directory(None, None)

    def show_files(self, visible):
        index = int(visible)
        self.pages.setCurrentIndex(index)
        for i, button in enumerate((self.hash_tab, self.files_tab, self.ota_tab)):
            button.set_role("active" if i == index else "tab")
        if self.ota.manifest and index == 2:
            self.more.setText(self.ota.manifest.summary)
        elif self.browser.directory:
            self.more.setText(self.browser.directory.summary)

    def focus_search(self):
        if self.ota.manifest and (self.pages.currentIndex() == 2 or not self.browser.directory):
            self.show_files(2)
            self.ota.focus_search()
        elif self.browser.directory:
            self.show_files(True)
            self.browser.focus_search()

    def display_directory(self, directory, identity):
        # Show the list as soon as the worker reads it, even during a multi-GB checksum.
        if self.browser.directory is directory:
            return
        self.form.setText(f"{directory.kind}   ·   {pretty(identity[2])}")
        self.more.setText(directory.summary)
        self.browser.set_directory(directory, identity)
        self.files_tab.show()
        self.hash_tab.show()
        self.find.setEnabled(True)
        self.show_files(True)

    def display_ota(self, manifest, identity):
        if self.ota.manifest is manifest:
            return
        self.ota.set_manifest(manifest)
        self.ota_tab.show()
        self.hash_tab.show()
        self.find.setEnabled(True)
        if manifest.entry is None:
            self.form.setText(f"Android OTA Payload   ·   {pretty(identity[2])}")
            self.show_files(2)
        else:
            self.browser.controls()

    def pick(self):
        path, _ = QFileDialog.getOpenFileName(self, "Выберите файл для анализа", "", FORMATS)
        if path:
            self.open(path)

    def open(self, path):
        if not path or self.busy or not self.owner.available():
            return
        if self.path:
            self.expected.clear()
        self.path = Path(path)
        self.reset()
        self.title.setText(self.path.name)
        self.subtitle.setText(str(self.path.parent))
        self.form.setText("Определяем формат…")
        self.more.setText("Чтение файла и проверка структуры")
        self.state.setStyleSheet("")
        self.state.setText("Анализ файла…")
        self.count.setText("0 %")
        self.last = self.start = time.monotonic()
        self.busy = True
        self.bar.setValue(0)
        self.bar.set_active(True)
        self.repeat.hide()
        self.browse.hide()
        self.cancel.setEnabled(True)
        self.cancel.show()
        self.busyChanged.emit(True)
        def work(tick):
            return analyze(path, tick, on_directory=lambda d, identity: tick("directory", (d, identity)),
                           on_ota=lambda m, identity: tick("ota", (m, identity)))

        self.task = Task(self, work, self.success, self.failure, self.progress, self.finish)

    def cancel_task(self):
        if self.busy:
            self.cancel.setEnabled(False)
            self.state.setText("Отменяем извлечение…" if self.extracting else "Останавливаем чтение…")
            self.task.cancel()

    def progress(self, n, total):
        if n == "directory":
            self.display_directory(*total)
            return
        if n == "ota":
            self.display_ota(*total)
            return
        if n == "phase":
            self.state.setText(total)
            return
        now = time.monotonic()
        if total and (now - self.last >= .09 or n == total):
            self.last = now
            self.bar.setValue(round(n/total*1000))
            self.count.setText(f"{100*n/total:.0f} %")
            if not self.extracting:
                self.state.setText(f"Прочитано {pretty(n)} из {pretty(total)}   ·   {pretty(n/max(.01, now-self.start))}/с")

    def success(self, result):
        self.result = result
        if result.directory:
            self.display_directory(result.directory, result.identity)
            self.browser.save.setEnabled(True)
        if result.ota:
            self.display_ota(result.ota, result.identity)
        elif self.ota.manifest:
            self.ota_tab.hide()
            self.ota.set_manifest(None)
            self.show_files(bool(result.directory))
            self.browser.controls()
        self.bar.setValue(1000)
        self.count.setText("100 %")
        self.state.setStyleSheet("color:#62dcb0")
        self.state.setText(f"Файл прочитан за {time.monotonic()-self.start:.1f} с   ·   {result.measured}")
        self.form.setText(f"{result.kind}   ·   {pretty(result.identity[2])}")
        self.more.setText(result.ota.summary if result.ota and self.pages.currentIndex() == 2 else result.note)
        if result.ota_issue:
            self.state.setStyleSheet("color:#ffbf78")
            self.state.setText("Разделы payload.bin недоступны. " + result.ota_issue)
        if result.kind == "ZIP" and result.directory is None:
            self.state.setStyleSheet("color:#ffbf78")
            self.state.setText("Суммы рассчитаны, но каталог ZIP недоступен. " + result.note)
        if result.route is not None:
            self.route.setText(" В рекавери" if result.route == 5 else " Открыть в " + MODULES[result.route])
            self.route.show()
        for value, edit, btn in zip((result.sha, result.crc), self.hashes, self.buttons):
            edit.setText(value)
            edit.setCursorPosition(0)
            edit.setToolTip(value)
            btn.setEnabled(True)
        self.save.setEnabled(True)
        self.owner.journal.recent(result.path, 6)
        self.owner.journal.event(6, "hash", "ok")
        self.compare()
        if self.isVisible():
            self.watch.start()

    def failure(self, exc):
        self.clear_directory()
        cancel = isinstance(exc, Interrupted)
        self.form.setText("Анализ остановлен" if cancel else "Не удалось проверить файл")
        self.more.setText("Можно выбрать другой файл или повторить проверку.")
        self.state.setText(str(exc) or "Ошибка чтения файла")
        self.state.setStyleSheet("color:#ffbf78" if cancel else "color:#ff9999")
        self.owner.journal.event(6, "hash", "cancel" if cancel else "failed")

    def finish(self):
        self.busy = False
        self.bar.set_active(False)
        self.repeat.show()
        self.browse.show()
        self.cancel.hide()
        self.busyChanged.emit(False)

    def compare(self, *_):
        self.route.setEnabled(False)
        self.ota.allowed = False
        color = "#a8acb7"
        if not self.result:
            message = "Для сравнения нужна исходная сумма и выбранный файл."
        else:
            try:
                status = self.result.matches(self.expected.text())
                self.route.setEnabled(not self.extracting and self.result.route is not None and status is not False)
                self.ota.allowed = self.result.ota is not None and status is not False
                if status is None:
                    message = "Для проверки подлинности сравните сумму с опубликованной производителем."
                elif status:
                    message = "Контрольные суммы совпадают."
                    color = "#62dcb0"
                else:
                    message = "Суммы различаются. Проверьте источник и загрузите файл заново."
                    color = "#ff9292"
            except ValueError as exc:
                message, color = str(exc), "#ffba76"
        self.match.setText(message)
        self.match.setStyleSheet("color:" + color)
        self.ota.changed()

    def pick_export(self):
        if self.busy or not self.ota.extract.isEnabled() or not self.verify_current():
            return
        folder = QFileDialog.getExistingDirectory(self, "Куда сохранить образы .img", str(self.path.parent))
        if folder:
            self.extract(folder)

    def extract(self, folder):
        if (self.busy or not self.owner.available() or not self.verify_current() or
                not self.ota.extract.isEnabled() or not self.result.ota):
            return
        checked = self.result
        names = {p.name for p in self.ota.selected()}
        self.watch.stop()
        self.show_files(2)
        self.busy = self.extracting = True
        self.ota.set_locked(True)
        self.ota.show_folder.hide()
        self.route.setEnabled(False)
        self.hash_tab.setEnabled(False)
        self.files_tab.setEnabled(False)
        self.browse.hide()
        self.repeat.hide()
        self.cancel.setEnabled(True)
        self.cancel.show()
        self.state.setStyleSheet("")
        self.state.setText("Проверяем свободное место…")
        self.count.setText("0 %")
        self.bar.setValue(0)
        self.bar.set_active(True)
        self.last = self.start = time.monotonic()
        self.busyChanged.emit(True)

        def work(tick):
            last = 0.0
            def notify(n=0, total=0):
                nonlocal last
                if not n and not total:
                    tick()
                    return
                now = time.monotonic()
                if isinstance(n, str) or n == total or now - last >= .06:
                    tick(n, total)
                    last = now
                else:
                    tick()
            return payload.extract(checked.path, checked.identity, checked.ota, names, folder, notify)

        self.task = Task(self, work, self.extracted, self.extract_failed, self.progress,
                         self.extract_finished, committed=True)

    def extracted(self, result):
        self.ota.completed(result)
        n = len(result.hashes)
        self.bar.setValue(1000)
        self.count.setText("100 %")
        ok = n == result.verified
        self.state.setStyleSheet("color:" + ("#62dcb0" if ok else "#ffbf78"))
        detail = "SHA-256 совпали" if ok else f"Сверено по OTA — {result.verified} из {n}"
        self.state.setText(f"Извлечено — {n}   ·   {detail}   ·   {result.folder}")
        self.owner.journal.event(6, "payload_export", "ok" if ok else "warn")

    def extract_failed(self, exc):
        self.bar.setValue(0)
        self.count.setText("—")
        cancel = isinstance(exc, Interrupted)
        self.state.setStyleSheet("color:#ffbf78" if cancel else "color:#ff9999")
        self.state.setText("Извлечение отменено." if cancel else str(exc) or "Не удалось сохранить образы.")
        self.owner.journal.event(6, "payload_export", "cancel" if cancel else "failed")

    def extract_finished(self):
        self.extracting = False
        self.ota.set_locked(False)
        self.hash_tab.setEnabled(True)
        self.files_tab.setEnabled(True)
        self.finish()
        if self.verify_current():
            self.compare()
            if self.isVisible():
                self.watch.start()

    def verify_current(self):
        if self.result and not self.result.unchanged():
            self.watch.stop()
            self.reset()
            self.form.setText("Данные устарели")
            self.more.setText("Файл изменён или перемещён.")
            self.state.setText("Повторите анализ, чтобы получить новые контрольные суммы.")
            self.state.setStyleSheet("color:#ffba76")
            self.bar.setValue(0)
            self.count.setText("—")
        return self.result is not None

    def go(self):
        if self.verify_current() and self.route.isEnabled() and self.result.route is not None:
            self.owner.dispatch_file(self.result.path, self.result.route)

    def copy(self, i):
        if self.verify_current():
            QApplication.clipboard().setText(self.hashes[i].text())
            self.feedback.setText(("SHA-256" if not i else "CRC32") + " скопирован")
            self.clear.start(2800)

    def export(self):
        if self.verify_current() and export_text(self, "GSMXAR-file.txt", self.result.text(), [self.result.path]):
            self.feedback.setText("Отчёт сохранён")
            self.clear.start(2800)

    def export_files(self):
        if self.verify_current() and self.result.directory:
            rows = "Путь\tРазмер (Б)\tВ архиве (Б)\tCRC32 из ZIP\tМетод\tЗамечание\n"
            report = self.result.text() + "\n" + rows + self.result.directory.listing() + "\n"
            if export_text(self, "GSMXAR-ZIP.txt", report, [self.result.path]):
                self.browser.detail.setText("Список файлов сохранён")

    def showEvent(self, e):
        super().showEvent(e)
        if not self.busy and self.verify_current():
            self.watch.start()

    def hideEvent(self, e):
        self.watch.stop()
        super().hideEvent(e)

    def dragEnterEvent(self, e):
        if self.owner.can_drop(e):
            e.acceptProposedAction()
            self._drop_style(True)

    def _drop_style(self, on):
        self.source.setProperty("drop", on)
        self.source.style().unpolish(self.source)
        self.source.style().polish(self.source)

    def dragLeaveEvent(self, e):
        self._drop_style(False)

    def dropEvent(self, e):
        self._drop_style(False)
        if self.owner.can_drop(e):
            e.acceptProposedAction()
            self.open(e.mimeData().urls()[0].toLocalFile())

    def resizeEvent(self, e):
        super().resizeEvent(e)
        tight = self.height() < 610
        self.digest_page.layout().setSpacing(8 if tight else 13)
        for layout in (self.source.layout(), self.body.layout()):
            m = 14 if tight else 21
            layout.setContentsMargins(m, m, m, m)
            layout.setSpacing(8 if tight else 14)
