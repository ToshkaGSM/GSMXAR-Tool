"""SPRD Flasher: browse, check and export a PAC, detect a device and write selected targets."""
from __future__ import annotations

import re
from pathlib import Path
import tempfile
from time import monotonic

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QHBoxLayout, QFileDialog

from pro_ui import Button, MINT, label, FitLabel
from . import drivers
from .firmware import pretty
from .pac import PacError, native_helper, read_pac, unisoc_ports
from .panels import FlashPage, Grid, combo, narrow, notice, panel, picker
from .receipts import Receipt
from .work import Task

ERRORS = {
    "wrong-port": "Порт исчез или сменился. Переподключите устройство в режиме загрузки.",
    "usb-list": "Не удалось получить список USB. Проверьте драйвер UNISOC.",
    "connect": "Нет ответа от устройства. Проверьте драйвер, порт и режим загрузки.",
    "reconnect-in-download-mode": "Подключите выключенное устройство в поддерживаемом режиме BootROM.",
    "FDL1": "Устройство не приняло FDL1 из PAC.",
    "FDL2": "Устройство не приняло FDL2 из PAC.",
    "partition-not-found": "На устройстве нет одного из выбранных разделов.",
    "partition-table": "Не удалось прочитать таблицу разделов устройства.",
    "layout-mismatch": "Размеры разделов PAC и устройства различаются. Запись запрещена.",
    "unsafe-partition": "Раздел недоступен для обычной записи.",
    "invalid-size": "Образ не помещается в раздел устройства.",
}


class SPRDCenterWidget(FlashPage):
    mode = "SPRD"
    stream_tag = "@SPRD"
    file_ext = (".pac",)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.package = None
        self.ports = []
        self.pending = None
        self.timer = QTimer(self)
        self.timer.setInterval(260)
        self.timer.timeout.connect(self._attempt)
        self.product_hash = ""
        self.last_device = ""
        self.operation = ""
        self.capacities = {}
        self.scan_result = ""
        self.chip = ""
        source, col = panel("source")
        top = QHBoxLayout()
        top.setSpacing(9)
        top.addWidget(label("PAC", "tag"))
        self.path = picker("Перетащите файл прошивки .pac")
        top.addWidget(self.path, 1)
        self.btn_pac = Button("Открыть PAC", symbol="folder")
        self.btn_pac.clicked.connect(self.browse)
        self.check_btn = Button("Проверить", symbol="shield")
        self.check_btn.clicked.connect(self.verify)
        self.check_btn.setToolTip("Полная проверка CRC и расчёт SHA-256 без подключения телефона")
        top.addWidget(self.btn_pac)
        top.addWidget(self.check_btn)
        self.driver = Button("Драйвер", symbol="settings")
        self.driver.setToolTip("Установить штатный драйвер COM-порта UNISOC для Windows x64")
        self.driver.clicked.connect(self.setup_driver)
        top.addWidget(self.driver)
        col.addLayout(top)
        second = QHBoxLayout()
        second.setSpacing(9)
        self.product = narrow(FitLabel("Прошивка не выбрана", "strong", middle=True), 94)
        self.fdl = label("FDL из PAC", "muted")
        self.port = combo("Порт загрузки UNISOC", 142)
        self.port.addItem("Автопоиск USB", None)
        self.port.setMaximumWidth(228)
        self.port.currentIndexChanged.connect(self._port_changed)
        self.identify = Button("Определить", symbol="usb")
        self.identify.clicked.connect(self.probe)
        self.identify.setToolTip("Определить режим и версию загрузчика без записи")
        self.inspect = Button("Сверить память", symbol="chip")
        self.inspect.setToolTip("Через FDL из PAC прочитать параметры памяти и сравнить разделы без записи")
        self.inspect.clicked.connect(self.inspect_device)
        second.addWidget(self.product, 3)
        second.addWidget(self.fdl)
        second.addSpacing(9)
        second.addWidget(self.port, 2)
        second.addWidget(self.identify)
        second.addWidget(self.inspect)
        col.addLayout(second)
        self.root.addWidget(source)
        grid = Grid("Состав прошивки и доступные для записи разделы появятся здесь.", "PAC", self.browse)
        self.split(grid, "SPRD", "Подключите выключенное устройство UNISOC в режиме загрузки и нажмите «Определить».")
        self.export = Button("Извлечь выбранные", symbol="save")
        self.export.clicked.connect(self.export_selected)
        self.actions.addWidget(self.export)
        self.hint = narrow(FitLabel("Данные и служебные разделы исключены"), 50)
        self.actions.addWidget(self.hint, 1)
        self.flash = Button("Прошить", "primary", symbol="play")
        self.flash.setFixedSize(145, 37)
        self.flash.clicked.connect(self.run_flash)
        self.actions.addWidget(self.flash)
        self.actions.addWidget(self.stop_btn)
        self.controls += [self.btn_pac, self.identify, self.port, self.path, self.driver]
        self.refresh()

    def setup_driver(self):
        if self.busy or not notice(self, "Установить драйвер порта UNISOC?",
                "Если порт уже появился в списке, устанавливать драйвер не нужно.\n\n"
                "Windows добавит подписанный пакет UNISOC 4.19.38.134 для совместимых портов. "
                "Подтвердите установку в системном окне. Автоматической перезагрузки не будет.",
                True, "sprdvcom.inf   ·   USB 1782:4D00 / 4D02 / 5D29\n"
                "Провайдер Beijing Unisoc Technologies\nКаталог Microsoft Windows Hardware Compatibility Publisher",
                "Установить"):
            return
        if not self.begin("Установка драйвера через Windows…", event=(3, "driver")):
            return
        self.stop_btn.setEnabled(False)
        def finish(code):
            message = ("Сохраните файлы и перезапустите Windows" if code else
                       "Пакет принят Windows. Переподключите устройство")
            self.log(message)
            self.end(message)
        self.task = Task(self, lambda _: drivers.install_vcom(), finish, self.failed)

    def browse(self):
        path, _ = QFileDialog.getOpenFileName(self, "Прошивка UNISOC", "", "Прошивки (*.pac)")
        if path:
            self.open_package(path)

    def refresh(self):
        p = self.package
        can = bool(not self.busy and p and not p.issue and self.grid.selection())
        self.flash.setEnabled(can)
        self.check_btn.setEnabled(bool(p and not self.busy))
        self.inspect.setEnabled(bool(p and not p.issue and not self.busy))
        self.export.setEnabled(can)
        if p:
            risks = [p.entries[i].target for i in self.grid.selection() if not p.entries[i].ordinary]
            self.hint.setText(p.issue or ("Будут перезаписаны " + ", ".join(risks) if risks else
                                         "Без форматирования и изменения разметки"))
            self.hint.setStyleSheet("color:#ffc280" if p.issue or risks else "")

    def open_package(self, path):
        if self.busy:
            return
        self.package = None
        self.product_hash = ""
        self.scan_result = ""
        self.capacities.clear()
        self.fdl.setToolTip("")
        self.fdl.setStyleSheet("")
        self.path.clear()
        self.grid.replace([])
        self.product.setText("Чтение PAC…")
        self.fdl.setText("FDL из PAC")
        self.hint.clear()
        self.clear_log()
        self.begin("Чтение заголовка и таблицы PAC…", event=(3, "pac"))
        self.task = Task(self, lambda _: read_pac(path), self._show, self._open_error)

    def _open_error(self, exc):
        self.product.setText("Прошивка не выбрана")
        self.failed(exc)

    def _show(self, p):
        self.package = p
        self.path.setText(str(p.path))
        self.path.setCursorPosition(0)
        self.product.setText(p.product + ("   ·   " + p.firmware if p.firmware else ""))
        self.fdl.setText("Только чтение" if p.issue else "FDL1  +  FDL2")
        self.fdl.setToolTip(p.issue or "\n".join(f"FDL{i}   {r.filename}   {r.address:#x}" for i, r in p.loaders.items()))
        self.fdl.setStyleSheet("color:#ffbc76" if p.issue else "color:"+MINT)
        self.log(f"{p.product}   ·   {p.version}\n{p.firmware}\n{len(p.entries)} записей  /  {pretty(p.stamp[2])}")
        items = []
        for r in p.entries:
            key = r.index if r.writable and not p.issue else None
            name = r.target or r.ident or ("XML" if r.flag == 2 else "Схема")
            label_text = r.reason or ("Только чтение" if p.issue else "Из PAC" if r.ordinary else "Сотрёт данные")
            tip = f"{r.ident}   {r.filename}\n{pretty(r.size)}   ·   {label_text}"
            label_text = {"Защищённый или служебный раздел": "Защищён",
                          "Служебная запись": "Служебный", "Нет назначения в XML": "Нет в схеме"}.get(label_text, label_text)
            if r.capacity:
                tip += "\nРаздел " + pretty(r.capacity)
            items.append((key, name, r.size, r.filename, label_text, r.ordinary and r.selected,
                          tip, not r.ordinary))
        self.grid.replace(items)
        n = sum(row[0] is not None for row in items)
        if p.issue:
            self.log(p.issue)
        else:
            for i, r in p.loaders.items():
                self.log(f"FDL{i}   {r.filename}   {r.address:#x}")
            self.log(f"Доступно для записи  ·  {n}\nCRC файла проверяется до загрузки FDL.")
        self.end("PAC открыт  ·  Выберите разделы" if n else "Состав открыт только для чтения",
                 MINT if n else "#ffc280", result="ok" if n else "warn", recent=p.path)

    def verify(self):
        if self.busy or not self.package:
            return
        self.begin("Проверка CRC и SHA-256…", event=(3, "verify"))
        self.task = Task(self, self.package.check_integrity, self._verified, self.failed, self.progress)

    def _verified(self, digest):
        self.product_hash = digest
        self.log("CRC заголовка и данных совпала\nSHA-256   " + digest)
        self.end("PAC проверен  ·  Контрольные суммы совпадают")

    def export_selected(self):
        if self.busy or not self.package:
            return
        base = QFileDialog.getExistingDirectory(self, "Куда извлечь выбранные разделы")
        if not base:
            return
        pkg, ids = self.package, tuple(self.grid.selection())
        self.begin("Извлечение образов и проверка CRC…", event=(3, "export"))

        def extract(tick):
            # Commit the whole folder only after the CRC check. The original filenames
            # never reach the filesystem. Preserve a matching pair of factory loaders.
            with tempfile.TemporaryDirectory(prefix=".pac-work-", dir=base) as work:
                tmp = Path(work) / "images"
                tmp.mkdir()
                rows = pkg.prepare(tmp, ids, tick)
                tick(pkg.stamp[2], pkg.stamp[2])
                for i, r in enumerate(rows):
                    (tmp / f"{i}.img").rename(tmp / (r.target + ".img"))
                target = Path(base) / ("PAC-" + Path(work).name.removeprefix(".pac-work-"))
                if target.exists():
                    raise PacError("Папка для извлечения уже существует.")
                tmp.rename(target)
                return target

        def done(dest):
            self.log("Извлечены выбранные образы и два FDL\n" + str(dest))
            self.end("Файлы извлечены  ·  CRC проверена")
            notice(self, "Извлечение завершено", str(dest))

        self.task = Task(self, extract, done, self.failed, self.progress)

    def _port_changed(self):
        val = self.port.currentData()
        self.port.setToolTip(next((p[2] for p in self.ports if p[:2] == val),
                                  "Автопоиск выбирает только единственное устройство UNISOC."))

    def set_ports(self, enumerated):
        ports = unisoc_ports(enumerated)
        if ports == self.ports:
            return
        self.ports = ports
        old = self.port.currentData()
        self.port.clear()
        self.port.addItem("Автопоиск USB", None)
        for port, pid, _ in ports:
            self.port.addItem(f"{port}    ·    1782:{pid:04X}", (port, pid))
            if old == (port, pid):
                self.port.setCurrentIndex(self.port.count()-1)
        if not self.busy and not ports:
            self.set_device("")
            self.last_device = ""
        elif not self.busy and len(ports) == 1:
            self.set_device(f"UNISOC  ·  {ports[0][0]}")
        self._port_changed()

    def probe(self):
        if self.busy or not self.begin("Поиск устройства UNISOC…", True, event=(3, "probe")):
            return
        self.last_device = ""
        self._wait_for_port("probe", self.port.currentData())

    def inspect_device(self):
        if self.busy or not self.package or self.package.issue:
            return
        try:
            native_helper()
        except (ValueError, OSError) as exc:
            self.failed(exc)
            return
        p = self.package
        if not notice(self, "Прочитать разметку через FDL?", p.product + "\n" + p.firmware +
                      "\n\nДва загрузчика из PAC будут выполнены в оперативной памяти телефона. "
                      "Используйте доверенный пакет для своей модели и ревизии. "
                      "Команд записи на накопитель в этой проверке нет.",
                      True, action="Сверить память"):
            return
        target = self.port.currentData()
        if not self.begin("Проверка PAC и подготовка FDL…", True, event=(3, "info")):
            return
        self.last_device = self.scan_result = self.chip = ""
        self.capacities.clear()
        folder = self.temp.name
        self.task = Task(self, lambda tick: p.prepare_info(folder, tick),
                         lambda _: self._wait_for_port("info", target), self.failed, self.progress)

    def _compare(self):
        same, unknown, warnings = 0, 0, []
        for r in self.package.entries:
            if not r.writable:
                continue
            actual = self.capacities.get(r.target)
            if not actual:
                warnings.append(r.target + "   ·   отсутствует в телефоне")
            elif not r.capacity:
                unknown += 1
            elif r.capacity != actual:
                warnings.append(f"{r.target}   ·   PAC {pretty(r.capacity)}, телефон {pretty(actual)}")
            else:
                same += 1
        if warnings:
            self.log("Расхождения с PAC\n" + "\n".join(warnings))
        if unknown:
            self.log(f"Без фиксированного размера в PAC   ·   {unknown}")
        self.log("Совпадение размеров не подтверждает модель. Для прошивки заново подключите выключенный телефон.")
        return f"Прочитано {len(self.capacities)}   ·   Совпало {same}   ·   Расхождений {len(warnings)}", bool(warnings)

    def run_flash(self):
        if self.busy or not self.package:
            return
        ids = tuple(self.grid.selection())
        try:
            rows = self.package.selection(ids)
            native_helper()
        except (ValueError, OSError) as exc:
            self.failed(exc)
            return
        body = (self.package.product + "\n" + self.package.firmware +
                "\n\nЗагрузчики FDL из этого PAC будут запущены в оперативной памяти телефона. "
                "Используйте только доверенную прошивку для точной модели и ревизии. "
                "Перед записью на накопитель будет отдельный запрос.")
        if not notice(self, "Загрузить штатные FDL из PAC?", body, ask=True, action="Проверить и загрузить"):
            return
        target = self.port.currentData()
        if not self.begin("Подготовка PAC  ·  Проверка всех данных…", True, event=(3, "write")):
            return
        self.indices = ids
        self.live = []
        self.granted = False
        self.last_device = ""
        self.chip = ""
        self.receipt = Receipt(tuple(r.target for r in rows))
        tmp, p = self.temp.name, self.package
        self.task = Task(self, lambda tick: p.prepare(tmp, ids, tick),
                         lambda _: self._wait_for_port("run", target), self.failed, self.progress)

    def _wait_for_port(self, op, target):
        self.operation = op
        self.pending = (op, target, monotonic()+60)
        self.stage("Поиск устройства…", reset=True)
        self.log("Подключите UNISOC в режиме загрузки. Ожидание до 60 секунд.")
        self.timer.start()
        self._attempt()

    def _attempt(self):
        if not self.pending:
            return
        op, target, deadline = self.pending
        candidates = [p for p in self.ports if target is None or p[:2] == target]
        if not self.stopping and not candidates and monotonic() < deadline:
            self.stage(f"Ожидание UNISOC  ·  {int(deadline-monotonic())+1} с")
            return
        self.timer.stop()
        self.pending = None
        if self.stopping or not candidates:
            self.failed("Порт UNISOC не обнаружен. Если порт отсутствует и в диспетчере устройств, "
                        "нажмите «Драйвер», затем переподключите выключенный телефон в режиме загрузки.")
            return
        if len(candidates) != 1:
            self.failed("Найдено несколько устройств. Укажите нужный COM-порт в списке.")
            return
        port, pid, description = candidates[0]
        self.stage(f"Определение устройства  ·  {port}")
        self.log(f"{description}\n{port}   USB 1782:{pid:04X}")
        try:
            if op == "probe":
                args = ["--probe", port, str(pid)]
            elif op == "info":
                args = self.package.info_arguments(port, pid)
            elif op == "run":
                args = self.package.arguments(port, pid, self.indices)
            else:
                raise PacError("Неизвестный режим SPRD.")
            self.spawn(native_helper(), args)
        except (ValueError, OSError) as exc:
            self.failed(exc)

    def _confirm(self):
        if not self.active or self.stopping or not self.receipt:
            return
        if self.last_error or self.receipt.error or not self.last_device or self.granted or (
                tuple(name for name, _, _ in self.live) != self.receipt.expected):
            self.receipt.reject("Телефон не подтвердил точный план записи.")
            self.process.write(b"cancel\n")
            return
        body = (f"Устройство   {self.last_device}\n{self.chip}\nPAC   {self.package.product}\n"
                + ", ".join(self.receipt.expected) + "\n\n"
                "Сверьте модель и ревизию. Совпадения размеров разделов недостаточно. "
                "Прежнее содержимое выбранных разделов будет утрачено.")
        if any(not self.package.entries[i].ordinary for i in self.indices):
            body += "\nВыбрано удаление данных. Убедитесь, что у вас есть копия."
        details = "\n".join(f"{n}   {pretty(s)}  /  {pretty(cap)}" for n,s,cap in self.live)
        ok = notice(self, "Устройство ответило. Записать разделы?", body, True, details, "Прошить")
        if not self.active or self.stopping:
            return
        if ok and not self.receipt.error and not self.last_error:
            self.granted = True
            self._allow_terminate = False
            self.total = sum(s for _,s,_ in self.live)
            self.already = 0
            self.started = monotonic()
            self.process.write(b"write\n")
        else:
            self.stopping = True
            self.process.write(b"cancel\n")

    def event_line(self, text):
        kind, _, data = text.partition(" ")
        vals = data.split()
        if kind == "DEVICE" and data:
            self.last_device = data
            self.set_device(data)
            self.log("Устройство   " + data)
        elif kind == "LOAD":
            self.stage("Загрузка " + data)
            self.log(self._phase)
        elif kind == "CHIP":
            chip, ram, storage = (int(t) for t in vals[:3])
            if not all(0 <= v < 1<<32 for v in (chip,ram,storage)):
                raise PacError("Некорректные данные о памяти.")
            details = [f"Чип 0x{chip:08X}" if chip else "",
                       "ОЗУ " + pretty(ram << 20) if ram else "",
                       "Накопитель " + pretty(storage << 20) if storage else "",
                       " ".join(vals[3:])]
            self.chip = "  ·  ".join(t for t in details if t) or "FDL не сообщил параметры чипа."
            self.log(self.chip)
        elif kind == "PART" and self.operation == "info" and not self.scan_result:
            name, number = vals
            if (not re.fullmatch(r"[a-zA-Z0-9._-]{1,64}",name) or name in self.capacities
                    or len(self.capacities)>=4096 or not 0 < int(number) < 1<<48):
                raise PacError("Некорректный раздел устройства.")
            self.capacities[name] = int(number)
            self.log(f"{name}   ·   {pretty(int(number))}")
        elif kind == "INFO" and self.operation == "info" and not self.scan_result:
            if not self.capacities or int(data) != len(self.capacities):
                raise PacError("Получена неполная разметка.")
            self.scan_result, self.scan_warning = self._compare()
            self.log(self.scan_result)
        elif kind == "PLAN" and self.operation == "run" and not self.granted:
            name, size, cap = vals
            if not (0 < int(size) <= int(cap)):
                raise PacError("Образ больше раздела.")
            self.live.append((name, int(size), int(cap)))
            self.log(f"{name}   {pretty(int(size))}  /  {pretty(int(cap))}")
        elif kind == "CONFIRM" and self.operation == "run":
            if int(data) != len(self.live):
                raise PacError("Получен неполный план.")
            self.stage("Проверьте устройство перед записью")
            QTimer.singleShot(0, self._confirm)
        elif kind == "BEGIN" and self.granted:
            if self.receipt.begin(data):
                self.stage("Запись  ·  " + data)
                self.grid.status(data, "Идёт запись", "#ffe4a3")
        elif kind == "WRITE" and self.granted:
            name, n, extent = vals
            if name != self.receipt.current or not (0 <= int(n) <= int(extent)) or not int(extent):
                raise PacError("Некорректный счётчик передачи.")
            sent = self.already + self.live[len(self.receipt.confirmed)][1] * int(n) // int(extent)
            self.progress(sent, self.total, sent/max(0.1, monotonic()-self.started))
        elif kind == "ACK" and self.granted:
            if self.receipt.acknowledge(data):
                self.already += self.live[len(self.receipt.confirmed)-1][1]
                self.log("Подтверждено   " + data)
                self.grid.status(data, "Записано")
        elif kind == "COMPLETE" and self.granted:
            self.receipt.finish(int(data))
        elif kind == "ERROR":
            self.last_error = ERRORS.get(vals[0], "Модуль SPRD вернул ошибку.") + "   " + data
            self.log(self.last_error)
        else:
            raise PacError("Неожиданный ответ SPRD.")

    def on_exit(self, code, normal):
        if self.receipt:
            self.finalize_transfer(code, normal)
        elif not self.stopping and code == 0 and normal and self.last_device and not self.last_error:
            if self.operation == "info":
                if self.scan_result:
                    self.end(self.scan_result, "#ffc280" if self.scan_warning else MINT,
                             result="warn" if self.scan_warning else "ok")
                else:
                    self.failed("Устройство не подтвердило завершение чтения разметки.")
            else:
                self.end("Определено  ·  " + self.last_device)
        else:
            self.failed(self.last_error or "Нет подтверждённого ответа от UNISOC.")
