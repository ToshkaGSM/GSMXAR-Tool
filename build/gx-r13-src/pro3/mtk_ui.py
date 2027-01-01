"""GSMXAR Tool / SP Flash Tool desktop workflow."""
from __future__ import annotations

import json
from pathlib import Path
import sys

from PyQt6.QtCore import QTimer, pyqtSignal
from PyQt6.QtWidgets import (QCheckBox, QFileDialog, QHBoxLayout, QStackedWidget,
                             QProgressBar, QVBoxLayout, QWidget)

from pro_ui import Button, label, FitLabel
from . import catalog
from .agent_ui import AgentControls
from .firmware import DESTRUCTIVE, check, pretty
from .panels import FlashPage, Grid, narrow, notice, combo, panel, picker
from .preflight import inspect_set, prepare_job
from .receipts import Receipt
from .work import Task


class Health(QWidget):
    def __init__(self):
        super().__init__()
        col = QVBoxLayout(self)
        col.setContentsMargins(0,0,0,0)
        box, lay = panel()
        col.addWidget(box)
        self.head = narrow(label("Состояние eMMC / UFS", "section"))
        lay.addWidget(self.head)
        self.sizes = narrow(label("Подключите телефон для чтения таблицы GPT"))
        lay.addWidget(self.sizes)
        self.eol = narrow(label("Pre-EOL   ·   Нет данных", "warning"))
        lay.addWidget(self.eol)
        self.bars = []
        for name in ("A", "B"):
            row = QHBoxLayout()
            row.addWidget(label("Ресурс типа " + name))
            b = QProgressBar()
            b.setFixedHeight(21)
            b.setRange(0, 100)
            b.setValue(0)
            b.setFormat("Нет данных")
            b.setStyleSheet("QProgressBar::chunk{background:#237f70}")
            self.bars.append(b)
            row.addWidget(b, 1)
            lay.addLayout(row)
        self.detail = label("Диагностика читает разметку и доступные регистры ресурса памяти.", "muted", True)
        lay.addWidget(self.detail)
        lay.addStretch()

    def reset(self):
        self.head.setText("Ожидание устройства")
        self.sizes.setText("Запрос размеров областей памяти…")
        self.eol.setText("Pre-EOL   ·   Нет данных")
        self.detail.setText("Ожидание ответа DA")
        for b in self.bars:
            b.setValue(0)
            b.setFormat("Нет данных")

    def render(self, data, storage):
        self.head.setText(f"{storage}    ·    GPT прочитана    ·    {data['count']} разделов")
        self.sizes.setText("   /   ".join(f"{n}   {pretty(v)}" for n, v in
                            zip(("User", "Boot 1", "Boot 2", "RPMB"), data["sizes"]) if v))
        self.sizes.setToolTip(self.sizes.text())
        raw = data["life"]
        self.detail.setText("Данные об износе не получены. Оценить остаточный ресурс по размеру памяти нельзя.")
        if type(raw) is int and 0 < raw < 1 << 32:
            _, eol, a, b = raw.to_bytes(4, "little")
            status = {1:"Штатный резерв", 2:"Резерв сокращён", 3:"Критическое состояние"}.get(eol, "Нет данных")
            self.eol.setText(f"Pre-EOL    ·    {status}   ({eol})")
            for bar, n in zip(self.bars, (a, b)):
                if 1 <= n <= 11:
                    bar.setValue(min(100, n * 10))
                    bar.setFormat(f"Израсходовано {(n-1)*10}–{n*10} %" if n <= 10 else "Ресурс превышен")
            self.detail.setText(f"Ответ DA   {raw:#010x}   ·   Оценка по группам EXT_CSD. "
                                "Порядок полей зависит от версии агента.")


class SPFTCenterWidget(FlashPage, AgentControls):
    catalogChanged = pyqtSignal()
    driverRequested = pyqtSignal()
    mode = "SPFT"
    stream_tag = "@MTK3"
    file_ext = (".txt", ".xml")

    def __init__(self, parent=None, session=None):
        super().__init__(parent)
        self.session = session
        self.fw = None
        self.overrides = {}
        self.catalog_task = None
        self.catalog_checked = False
        self.models = []
        self.device_name = ""
        self.is_health = False
        self.busy_catalog = False
        self.catalog_note = ""
        self.options = {}
        try:
            self.models = catalog.local()
        except (ValueError, OSError) as exc:
            self.catalog_note = str(exc)
        source, lay = panel("source", margin=12, spacing=7)
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(label("Scatter", "tag"))
        self.edit_scatter = picker("Перетащите Scatter в формате TXT или XML")
        top.addWidget(self.edit_scatter,1)
        self.btn_scatter = Button("Открыть", symbol="folder")
        self.btn_scatter.clicked.connect(self.browse_scatter_file)
        top.addWidget(self.btn_scatter)
        self.btn_brom = Button("BROM", symbol="usb")
        self.btn_brom.setToolTip("Установить драйвер MediaTek USB Port")
        self.btn_brom.clicked.connect(self.driverRequested.emit)
        top.addWidget(self.btn_brom)
        self.btn_sub_flash = Button("Прошивка", "active", symbol="layers")
        self.btn_sub_health = Button("Память", "tab", symbol="chip")
        self.btn_sub_flash.clicked.connect(lambda: self.switch_sub_view(0))
        self.btn_sub_health.clicked.connect(lambda: self.switch_sub_view(1))
        top.addSpacing(5)
        top.addWidget(self.btn_sub_flash)
        top.addWidget(self.btn_sub_health)
        lay.addLayout(top)
        row = QHBoxLayout()
        row.setSpacing(7)
        row.addWidget(label("Агент DA", "strong"))
        self.init_agents()
        row.addWidget(self.agent, 4)
        for widget in (self.update_catalog, self.detect_da, self.choose_da, self.choose_auth):
            row.addWidget(widget)
        self.speed = combo("Размер USB-запроса внутри пакета XFlash", 122)
        for text, value in (("USB  ·  Авто", "auto"), ("USB  ·  Быстро", "fast"), ("USB  ·  Совместимость", "safe")):
            self.speed.addItem(text, value)
        self.speed.setMaximumWidth(195)
        self.speed.setToolTip("XFlash   ·   Авто 16 КБ, быстро 64 КБ, совместимость 512 Б.\n"
                              "Формат кадров и контрольные суммы определяет DA. В режиме XML работает драйвер агента.")
        row.addWidget(self.speed, 2)
        lay.addLayout(row)
        meta = QHBoxLayout()
        meta.addWidget(self.detail, 1)
        self.emi = QCheckBox("DRAM из preloader")
        self.emi.setToolTip("Инициализация памяти из файла прошивки. Для записи в BOOT1 нужно также отметить строку preloader.")
        self.emi.setEnabled(False)
        meta.addWidget(self.emi)
        self.verify_box = QCheckBox("Сверить запись")
        self.verify_box.setToolTip("Прочитать записанное с телефона и сравнить с образом. BOOT1 сверяется всегда.")
        meta.addWidget(self.verify_box)
        self.reboot = QCheckBox("Перезагрузка")
        self.reboot.setToolTip("Запросить перезагрузку только после успешной записи всех разделов")
        meta.addWidget(self.reboot)
        lay.addLayout(meta)
        self.root.addWidget(source)
        grid = Grid("Появятся образы, размеры и подходящие профили DA. Двойной щелчок по строке меняет файл.",
                    "Scatter", self.browse_scatter_file)
        self.sub_stack = QStackedWidget()
        self.sub_stack.addWidget(grid)
        self.health = Health()
        self.sub_stack.addWidget(self.health)
        self.split(grid, "DA", "Выберите прошивку или откройте «Память», чтобы проверить устройство.", self.sub_stack)
        self.table.cellDoubleClicked.connect(self.on_table_double_clicked)
        self.check_btn = Button("Проверить", symbol="shield")
        self.check_btn.setToolTip("Проверить план и образы без USB")
        self.check_btn.clicked.connect(lambda: self.start_action("check"))
        self.actions.addWidget(self.check_btn)
        self.btn_wipe_data = Button("Очистить data", "danger", symbol="trash")
        self.btn_wipe_data.clicked.connect(lambda: self.start_action("wipe"))
        self.actions.addWidget(self.btn_wipe_data)
        self.aux = narrow(FitLabel(), 50)
        self.actions.addWidget(self.aux, 1)
        self.btn_start_flash = Button("Прошить", "primary", symbol="play")
        self.btn_start_flash.setFixedHeight(37)
        self.btn_start_flash.setMinimumWidth(149)
        self.btn_start_flash.clicked.connect(self.execute_scatter_flash)
        self.actions.addWidget(self.btn_start_flash)
        self.actions.addWidget(self.stop_btn)
        self.controls += [self.btn_scatter, self.btn_brom, self.edit_scatter, self.agent, self.choose_da, self.detect_da, self.speed,
                          self.verify_box, self.reboot, self.btn_sub_flash, self.btn_sub_health]
        self._list()
        self.refresh()

    def switch_sub_view(self, idx):
        if self.busy:
            return
        self.is_health = idx == 1
        self.btn_sub_flash.set_role("tab" if idx else "active")
        self.btn_sub_health.set_role("active" if idx else "tab")
        self.sub_stack.setCurrentIndex(idx)
        for w in (self.verify_box, self.reboot, self.btn_wipe_data, self.check_btn):
            w.setVisible(not self.is_health)
        self.btn_start_flash.setText("Диагностика" if idx else "Прошить")
        self.refresh()

    def _list(self):
        super()._list()
        self.catalogChanged.emit()

    def identify(self):
        if self.busy or self.busy_catalog:
            return
        self.forget_detection()
        if not self.begin("Поиск чипа MediaTek…", True, event=(2, "detect")):
            return
        self.action = "detect"
        self.granted = self.got_health = False
        self.detect_result = None
        self.device_name = self.media = ""
        self.log("Определение DA   ·   Подключите выключенный телефон по USB. Запись не выполняется.")
        self._start_worker({"action": "detect"})

    def fetch_profiles(self, auto=False, *, reporter=None):
        log = reporter or self.log
        if self.busy_catalog or self.busy:
            return
        self.catalog_checked = True
        if not self.session:
            if not auto:
                notice(self, "Офлайн-каталог", "Встроенные агенты доступны. Для обновления войдите в Guard через интернет.")
            return
        self.busy_catalog = True
        self._agent_status()
        self.catalogChanged.emit()

        def apply(rows):
            self.models = rows
            self.catalog_note = f"Каталог обновлён   ·   {len(rows)} профилей"
            if not auto:
                log(self.catalog_note)

        def failed(exc):
            self.catalog_note = "Соединение с каталогом не установлено. " + str(exc)
            if not auto:
                log(self.catalog_note)

        def complete():
            # A Scatter inspection can start while this request is in flight.
            # Notify both pickers even if that inspection subsequently fails.
            self.busy_catalog = False
            self._list()

        self.catalog_task = Task(self, lambda _: catalog.refresh(self.session), apply, failed, cleanup=complete)

    def browse_scatter_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Файл Scatter", "", "Scatter (*.txt *.xml)")
        if path:
            self.load_scatter_file(path)

    def open_package(self, path):
        self.load_scatter_file(path)

    def load_scatter_file(self, path, overrides=None, keep=None):
        if self.busy:
            return
        self.begin("Проверка Scatter и размеров образов…", event=(2, "scatter") if overrides is None else None)
        if overrides is None:
            self.clear_log()
            self.overrides = {}
            self.preferred = 'auto'
            self.last_chip = ()
            self.custom_da = self.custom_auth = ""
            self.fw = None
            self.edit_scatter.clear()
            self.grid.replace([])
            self.emi.setChecked(False)
            self._list()

        def apply(fw):
            self.fw, self.overrides = fw, overrides or {}
            sc = fw.scatter
            self.edit_scatter.setText(str(sc.path))
            self.grid.replace(fw.rows, keep)
            if fw.agents:
                self.log("В списке DA доступны файлы из папки прошивки. Выберите их вручную, если доверяете источнику.")
            self.emi.setChecked(bool(fw.emi) and (keep is None or self.emi.isChecked()))
            self._list()
            self.log(f"{sc.platform}   ·   {sc.project}   ·   {sc.storage}\n{len(sc.entries)} разделов, найдено образов {len(fw.paths)}")
            for key, name, size, file, status, default, tip, risk in fw.rows:
                if status == "Ошибка образа":
                    self.log(f"{name}   ·   {tip.splitlines()[-1]}")
            if fw.emi:
                self.log("DRAM   ·   " + Path(fw.emi).name + "\nДля записи preloader отдельно отметьте BOOT1.")
            self.stage("Scatter открыт", reset=True)
            self.end(f"{sc.platform}   ·   {sc.project or 'Scatter'}   ·   {sc.storage}", recent=sc.path)
            self.switch_sub_view(0)

        self.task = Task(self, lambda tick: inspect_set(path, overrides, tick), apply, self.failed)

    def on_table_double_clicked(self, row, col):
        if self.busy or not self.fw or col == 0:
            return
        p = self.fw.scatter.entries[row]
        if p.reason or p.key == "preloader":
            notice(self, p.name, p.reason or "Для BOOT1 допускается только оригинальный файл рядом со Scatter.")
            return
        path, _ = QFileDialog.getOpenFileName(self, f"Образ для {p.name}", "", "Образы (*.img *.bin);;Все файлы (*)")
        if path:
            self.load_scatter_file(self.fw.scatter.path, {**self.overrides, p.name: Path(path)},
                                   set(self.grid.selection()) | {p.name})

    def refresh(self):
        if not hasattr(self, "btn_start_flash"):
            return
        ready = not self.busy and not self.busy_catalog
        if self.agent.currentData() == "manual" and not self.custom_da:
            ready = False
        selected = self.grid.selection()
        self.update_catalog.setEnabled(not self.busy and not self.busy_catalog)
        self.detect_da.setEnabled(not self.busy and not self.busy_catalog)
        self.btn_wipe_data.setEnabled(ready)
        self.btn_start_flash.setEnabled(ready and (self.is_health or bool(selected)))
        self.check_btn.setEnabled(ready and bool(selected))
        self.emi.setEnabled(bool(self.fw and self.fw.emi and not self.busy))
        self.choose_auth.setEnabled(not self.busy and self.agent.currentData()=="manual" and bool(self.custom_da))
        risks = [n for n in selected if n.lower() in DESTRUCTIVE | {"preloader"}]
        text = "Только чтение" if self.is_health else ("Внимание   ·   " + ", ".join(risks)
                    if risks else "Двойной щелчок по образу меняет файл" if self.fw else "")
        self.aux.setText(text)
        self.aux.setStyleSheet("color:#ffc480" if risks and not self.is_health else "")
        self.aux.setToolTip(text)

    def execute_scatter_flash(self):
        self.start_action("health" if self.is_health else "flash")

    def start_action(self, action):
        if self.busy or self.busy_catalog:
            return
        self.forget_detection()
        selection = self.selection(check_only=action == "check")
        if selection is None:
            return
        self.options = dict(**selection, speed=self.speed.currentData(), emi=self.emi.isChecked(),
                            reboot=self.reboot.isChecked(), verify=self.verify_box.isChecked())
        ids = tuple(self.grid.selection())
        if action == "wipe" and not notice(self, "Подготовить удаление всех данных?",
                        "Разделы userdata и metadata будут очищены после проверки разметки и повторного подтверждения. "
                        "Сначала сделайте резервную копию.", True, action="Проверить устройство"):
            return
        if not self.begin("Подготовка DA и проверка файлов…", True,
                          event=(2, {"flash": "write", "check": "test"}.get(action, action))):
            return
        self.action = action
        self.granted = False
        self.got_health = False
        self.device_name = self.media = ""
        if action == "health":
            self.health.reset()
        folder, session, fw, opts = self.temp.name, self.session, self.fw, self.options
        self.task = Task(self, lambda tick: prepare_job(action, fw, ids, opts, folder, session, tick),
                         self._prepared, self.failed, self._preparation_progress)

    def _preparation_progress(self, count, total):
        if total and self.fw and total == len(self.grid.selection()):
            if self.stopping:
                return
            self.bar.setValue(int(1000*count/total))
            self.stats.setText(f"Проверено   {count} / {total}")
            self.percent.clear()
        else:
            self.progress(count, total)

    def _prepared(self, result):
        spec, plan = result
        self.spec = spec
        self.log("\n" + self.agent.currentText())
        if spec["da"]:
            self.log("SHA-256 DA   " + spec["da_sha"])
        if spec["auth"]:
            self.log("Связанный Auth готов.")
        if plan:
            self.receipt = Receipt(tuple(p.name for p, _ in plan))
            self.description = "\n".join(f"{p.name}   ·   {pretty(img.transfer)}   ·   {img.path.name}" for p,img in plan)
            self.log(f"Образов   {len(plan)}   ·   передача {pretty(sum(i.transfer for _,i in plan))}")
            if self.action == "check":
                self.log(self.description + "\nПроверены файлы на ПК. Совместимость с телефоном проверяется при подключении.")
                self.end("Проверка файлов пройдена")
                self.stats.clear()
                return
            if any(p.key == "preloader" for p, _ in plan):
                if not notice(self, "Восстановить загрузочную область BOOT1?",
                              f"{self.fw.scatter.project}   ·   {Path(spec['emi']).name}\n"
                              "Несовместимый загрузчик может сделать аппарат неработоспособным. "
                              "Проверьте точную модель и ревизию платы. Запись будет последней, "
                              "с копией BOOT1 на ПК и обратным чтением. BOOT2 останется без изменений.",
                              True, action="Включить BOOT1"):
                    self.end("Запись отменена", "#ffe4a3", result="cancel")
                    return
                spec["boot_confirm"] = True
        self.log("Подключите выключенный телефон в штатном режиме загрузки.")
        self.stage("Ожидание устройства MediaTek…", reset=True)
        self._start_worker(spec)

    def _start_worker(self, spec):
        args = [] if getattr(sys, "frozen", False) else [str(Path(__file__).resolve().parents[1] / "mtk_pro_tool.py")]
        self.spawn(sys.executable, args + ["--pro-stock"],
                   json.dumps(spec, ensure_ascii=True, separators=(",",":")).encode("ascii") + b"\n")

    def _confirm(self, names):
        if not self.active or self.stopping:
            return
        if not self.device_name or not self.media or self.granted or self.last_error:
            self.process.write(b"cancel\n")
            return
        wipe = self.action == "wipe"
        if wipe and names in (["userdata"], ["userdata","metadata"]):
            self.receipt = Receipt(tuple(names))
        if not self.receipt or tuple(names) != self.receipt.expected or self.receipt.error:
            self.last_error = self.last_error or "План записи изменился. Операция отменена."
            self.process.write(b"cancel\n")
            return
        if wipe:
            head = "Удалить все данные пользователя?"
            body = "Фотографии, приложения и файлы будут безвозвратно удалены."
            details = None
        else:
            head = f"Записать выбранные разделы ({len(names)})?"
            body = (self.fw.scatter.project + "\nСверьте модель и ревизию устройства. "
                    "Содержимое выбранных разделов будет заменено.")
            if any(n.lower() in DESTRUCTIVE for n in names):
                body += "\nВнимание! В план включены пользовательские данные."
            if "preloader" in {n.lower() for n in names}:
                body += "\nЗагрузочная область BOOT1 будет изменена последней."
            details = self.description
        key_names = ", ".join(names)
        if len(key_names)>240:
            key_names = key_names[:240] + "…"
        body = self.device_name + "   ·   " + self.media + "\n" + body + "\n\n" + key_names
        ok = notice(self, head, body, True, details, "Удалить данные" if wipe else "Прошить")
        if not self.active or self.stopping:
            return
        if ok and not self.last_error and not self.receipt.error:
            self.granted = True
            self._allow_terminate = False
            self.process.write(b"write\n")
        else:
            self.stopping = True
            self.process.write(b"cancel\n")

    def event_line(self, text):
        v = json.loads(text)
        k = v["kind"]
        if k == "checking":
            self.stage("Проверка комплекта прошивки…")
        elif k == "waiting":
            self.stage("Подключите выключенный телефон…")
        elif k == "detected" and self.action == "detect" and not self.detect_result:
            self.detect_result = v["name"], v["hw"]
        elif k == "agent":
            self.log(("Автоподбор" if v["mode"] == "auto" else "Выбранный DA") + "   ·   " +
                     v["title"] + ("   ·   " + v["name"] if v["name"] not in v["title"] else ""))
        elif k == "device" and self.action != "detect":
            self.device_name = f"{v['name']}  ·  {v['hw']}"
            self.set_device(self.device_name)
            self.log("Устройство   " + self.device_name)
            self.stage("Запуск DA  ·  " + self.device_name)
        elif k == "connected":
            self.media = v["storage"]
            self.log(f"{self.media}   ·   {v['agent']}   ·   {v['protocol']}")
            self.stage("Проверка разметки устройства…")
        elif k == "backup":
            self.log(f"Копия BOOT1   {v['path']}\nSHA-256   {v['sha']}")
        elif k == "health" and self.action == "health":
            self.health.render(v, self.media)
            self.got_health = bool(self.device_name and self.media and v["count"] > 0)
            self.log(f"GPT   ·   {v['count']} разделов\n{self.health.sizes.text()}\n{self.health.detail.text()}")
        elif k == "ready" and self.action == "flash":
            check(v["partitions"] == len(self.receipt.expected) and v["bytes"] > 0, "Количество разделов изменилось.")
            self.progress(0, v["bytes"])
        elif k == "confirm":
            self.stage("Проверьте устройство и выбранные разделы")
            names = v["names"]
            check(type(names) is list and all(isinstance(n, str) for n in names), "Неверный план.")
            QTimer.singleShot(0, lambda: self._confirm(names))
        elif k == "begin" and self.granted:
            name = v["name"]
            if self.receipt.begin(name):
                self.stage(("Очистка" if self.action=="wipe" else "Запись") + "   ·   " + name)
                self.log(f"{self._phase}   ·   {pretty(v['amount'])}")
                self.grid.status(name, "Запись…", "#ffe4a3")
        elif k == "progress" and self.granted:
            check(v["name"] == self.receipt.current and 0 <= v["done"] <= v["total"], "Ошибочный счётчик передачи.")
            self.progress(v["done"], v["total"], v["rate"])
        elif k == "ack" and self.granted:
            name = v["name"]
            if self.receipt.acknowledge(name):
                status = "Очищен" if self.action=="wipe" else "Сверено" if v["verified"] else "Записано"
                self.log(f"{status}   ·   {name}")
                self.grid.status(name, status)
                if "done" in v:
                    self.progress(v["done"], v["total"])
        elif k == "complete" and self.granted:
            self.receipt.finish(v["count"])
            if v.get("elapsed"):
                self.log(f"Общее время   {v['elapsed']:.1f} с   ·   средняя скорость {pretty(v['done']/v['elapsed'])}/с")
        elif k == "error":
            self.last_error = v["reason"]
            self.log(self.last_error)
        elif k == "cancelled":
            self.stopping = True
        else:
            raise ValueError("Неожиданный ответ MTK.")

    def on_exit(self, code, normal):
        if self.action == "detect":
            if normal and code == 0 and self.detect_result and not self.stopping and not self.last_error:
                self.set_device("  ·  ".join(self.detect_result))
                result = self.detected(*self.detect_result)
                self.end("Определён DA   ·   " + result.label if result.profile else "Проверьте выбор DA",
                         result="ok" if result.profile else "warn")
            else:
                self.failed(self.last_error or "Чип не определён.")
        elif self.receipt:
            self.finalize_transfer(code, normal)
        elif self.got_health and normal and code == 0 and not self.last_error and not self.stopping:
            self.end("Диагностика завершена")
        else:
            if self.action == "health":
                self.health.head.setText("Нет подтверждённого ответа")
                self.health.sizes.setText("Проверьте подключение и журнал")
                self.health.detail.setText("Диагностика не завершена.")
            self.failed(self.last_error or "Модуль не подтвердил операцию.")
