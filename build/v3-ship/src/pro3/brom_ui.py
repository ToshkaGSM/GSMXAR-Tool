"""Interactive BROM driver setup. Opening the page only checks local files."""
from pathlib import Path

from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QDialog, QFileDialog, QFrame, QHBoxLayout, QScrollArea, QVBoxLayout, QWidget

from pro_ui import ACCENT, MINT, Button, dark_caption, glyph, label, pane
from . import brom, records
from .panels import notice, small
from .work import Task


class DriverDialog(QDialog):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner, self.busy, self.task = owner, False, None
        self.setWindowTitle("GSMXAR Tool  ·  Драйвер BROM")
        dark_caption(self)
        available = self.screen().availableGeometry()
        self.resize(min(630, available.width()-30), min(535, available.height()-60))
        self.setMinimumSize(452, 320)
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 15)
        root.setSpacing(12)
        top = QHBoxLayout()
        top.setSpacing(12)
        top.addWidget(glyph("usb", ACCENT, 23, "#39271e", 42))
        title = QVBoxLayout()
        title.setSpacing(2)
        title.addWidget(label("Драйвер MediaTek USB", "headline"))
        title.addWidget(label("Windows 10 / 11  ·  x64    /    MediaTek Inc.  " + brom.VERSION))
        top.addLayout(title, 1)
        top.addWidget(small("help", "Открыть описание пакета в каталоге Microsoft",
                            lambda: QDesktopServices.openUrl(QUrl(brom.CATALOG))))
        root.addLayout(top)
        view = QScrollArea()
        view.setWidgetResizable(True)
        view.setFrameShape(QFrame.Shape.NoFrame)
        view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget()
        content = QVBoxLayout(inner)
        content.setContentsMargins(0, 0, 4, 0)
        content.setSpacing(11)
        box, lay = pane(margin=14, spacing=8)
        row = QHBoxLayout()
        for pid, name in brom.PORTS.items():
            col = QVBoxLayout()
            col.addWidget(label(name, "strong"))
            col.addWidget(label("0E8D  ·  " + pid, "mono"))
            row.addLayout(col, 1)
        lay.addLayout(row)
        self.store = label("", "note", True)
        lay.addWidget(self.store)
        content.addWidget(box)
        content.addWidget(label("Windows подберёт драйвер для совместимых портов при подключении. "
                                "Если устройство уже определяется, переустановка обычно не требуется. "
                                "Для работы программы с MediaTek также нужен UsbDk.", "note", True))
        box, lay = pane(margin=13, spacing=9)
        lay.addWidget(label("Пакет из каталога Microsoft", "strong"))
        self.local = label("", "muted", True)
        lay.addWidget(self.local)
        row = QHBoxLayout()
        self.get = Button("Скачать", symbol="download")
        self.get.clicked.connect(lambda: self.prepare())
        self.browse = Button("Открыть CAB", symbol="folder")
        self.browse.clicked.connect(self.pick)
        self.save = small("save", "Сохранить проверенный CAB для другого ПК", self.save_cab)
        for widget in (self.get, self.browse, self.save):
            row.addWidget(widget)
        lay.addLayout(row)
        content.addWidget(box)
        self.status = label("", "note", True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        content.addWidget(self.status)
        content.addStretch()
        view.setWidget(inner)
        root.addWidget(view, 1)
        footer = QHBoxLayout()
        self.close_btn = Button("Закрыть")
        self.close_btn.clicked.connect(self.reject)
        self.install_btn = Button("Установить драйвер", "primary", symbol="shield")
        self.install_btn.clicked.connect(self.install)
        footer.addWidget(self.close_btn)
        footer.addStretch()
        footer.addWidget(self.install_btn)
        root.addLayout(footer)
        self.refresh()
        self.message("Для установки потребуется подтверждение Windows. Телефон можно подключить позже."
                     if brom.supported() else "Для установки нужна Windows 10 версии 1607 или новее на x64.")

    def refresh(self):
        present = brom.cached()
        self.store.setText("Этот пакет уже есть в хранилище драйверов Windows." if brom.staged() else
                           "Эта версия в хранилище Windows не обнаружена.")
        self.local.setText("CAB на компьютере   ·   SHA-256 совпадает   ·   Можно установить без сети."
                           if present else "126 КБ   ·   Загрузите один раз или откройте оригинальный файл с диска.")
        self.local.setToolTip(brom.SHA)
        self.get.setText("Загрузить снова" if present else "Скачать")
        self.get.set_role("secondary" if present else "primary")
        self.save.setEnabled(present)
        self.install_btn.setEnabled(present and brom.supported())

    def message(self, text, color="#b4bbc8"):
        self.status.setText(text)
        self.status.setStyleSheet("color:" + color)

    def start(self, action, callback, title, install=False):
        if self.busy:
            return
        self.busy = True
        self.message(title)
        controls = (self.close_btn, self.save, self.install_btn, self.browse, self.get)
        for widget in controls:
            widget.setEnabled(False)

        def failed(exc):
            cancel = getattr(exc, "winerror", None) == 1223
            if install:
                records.record(self.owner, 0, "brom", "cancel" if cancel else "failed")
            self.message("Установка отменена в Windows." if cancel else str(exc) +
                         (" Если Windows заблокировала драйвер, используйте драйвер производителя телефона."
                          if install else ""), "#ffc480")

        def done():
            self.busy = False
            for widget in controls:
                widget.setEnabled(True)
            self.refresh()

        self.task = Task(self, lambda _: action(), callback, failed, cleanup=done, committed=True)

    def prepare(self, path=None):
        self.start(lambda: brom.acquire(path),
                   lambda _: self.message("Пакет проверен. Теперь его можно установить или сохранить для другого ПК.", MINT),
                   "Проверка CAB…" if path else "Загрузка с сервера Microsoft и проверка SHA-256…")

    def pick(self):
        path, _ = QFileDialog.getOpenFileName(self, "Оригинальный пакет MediaTek", "", "Microsoft Cabinet (*.cab)")
        if path:
            self.prepare(path)

    def save_cab(self):
        path, _ = QFileDialog.getSaveFileName(self, "Сохранить драйвер BROM", brom.cache().name,
                                               "Microsoft Cabinet (*.cab)")
        if not path:
            return
        try:
            if Path(path).suffix.lower() != ".cab":
                raise ValueError("Укажите расширение .cab.")
            from .trust import write_atomic
            write_atomic(path, brom.local(brom.cache()))
            self.message("Готово. На другом ПК нажмите «Открыть CAB» и укажите сохранённый файл.", MINT)
        except (OSError, ValueError) as exc:
            self.message(str(exc), "#ffc480")

    def install(self):
        if self.busy or not brom.supported() or not brom.cached():
            self.refresh()
            return
        if not notice(self, "Установить MediaTek USB Port в Windows?",
                      "Завершите операции с USB-устройствами. Windows добавит пакет в хранилище и применит "
                      "его к подходящим портам MediaTek, если выберет этот драйвер. "
                      "Автоматической перезагрузки не будет.",
                      True, "MediaTek Inc. " + brom.VERSION + "\ncdc-acm.inf\nSHA-256 CAB\n" + brom.SHA,
                      "Установить"):
            return

        def installed(code):
            if code == 259:
                records.record(self.owner, 0, "brom", "warn")
                self.message("Windows не нашла подключённый порт или выбрала более подходящий драйвер. "
                             "Проверьте наличие пакета в хранилище выше и подключите телефон заново.", "#ffc480")
                return
            records.record(self.owner, 0, "brom", "ok")
            self.message("Windows приняла пакет. Сохраните работу и перезагрузите ПК." if code == 3010 else
                         "Windows приняла пакет. Подключите телефон заново и нажмите «Определить».", MINT)

        self.start(brom.install, installed, "Проверка файлов и установка через Windows PnPUtil…", True)

    def reject(self):
        if not self.busy:
            super().reject()

    def closeEvent(self, event):
        if self.busy:
            event.ignore()
        else:
            super().closeEvent(event)
