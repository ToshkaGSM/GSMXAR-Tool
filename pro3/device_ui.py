"""MTK maintenance tab: only explicit structured operations enter the USB worker."""
from __future__ import annotations

import json
from pathlib import Path
import re
import sys
import tempfile
import time
from typing import NamedTuple

from PyQt6.QtCore import QObject, QProcess, QTimer
from PyQt6.QtWidgets import QFileDialog

from pro_ui import ACCENT, MINT
from . import agents
from .firmware import check, pretty
from .operations import CALIBRATION, DATA_AREAS
from .panels import notice
from .receipts import Receipt
from .stock import identity
from .work import Task


class ServiceOption(NamedTuple):
    label: str
    title: str
    launch: str
    symbol: str
    color: str
    hint: str


# The selection, preview and USB request share one ID. NV has its own buttons.
PICKER = {
    "layout": ServiceOption("Прочитать таблицу разделов GPT", "Чтение разметки GPT", "Прочитать GPT", "grid", MINT,
                            "Покажет список разделов, их адреса и размеры. Данные не изменятся."),
    "read": ServiceOption("Сохранить разделы", "Копирование разделов", "Сохранить разделы", "save", "#8fb9ff",
                          "Сохранит копию выбранного раздела на компьютере. Существующие файлы сохранятся."),
    "write": ServiceOption("Записать образ", "Запись и сверка", "Проверить и записать", "restore", ACCENT,
                           "Запись заменит содержимое выбранного раздела. Проверьте образ и слот."),
    "erase": ServiceOption("Очистить разделы данных", "Очистка данных", "Проверить и очистить", "trash", "#ff8e86",
                           "Доступна очистка userdata, metadata, data и cache. Данные будут удалены."),
    "dump": ServiceOption("Сохранить полный дамп", "Дамп пользовательской области", "Сохранить дамп", "drive", "#afa1ff",
                          "Проверьте свободное место на диске для полной копии памяти."),
    "reboot": ServiceOption("Перезагрузить устройство", "Перезагрузка", "Перезагрузить", "refresh", "#c5c7d0",
                            "Устройство перезагрузится. Дождитесь окончания других операций."),
}
TITLES = {key: item.title for key, item in PICKER.items()}
TITLES.update(nv_backup="Копирование NV", nv_restore="Восстановление NV")


def options(ui):
    op = ui.combo_op.currentData()
    check(op in PICKER, "Выберите операцию MediaTek.")
    if op not in ("read", "write", "erase"):
        return op, []
    keys = [ui._eff_part().lower()]
    if ui.chk_chain.isChecked() and op in ("read","erase"):
        keys = []
        for box in (ui.combo_chain_1,ui.combo_chain_2,ui.combo_chain_3):
            key = box.currentText().strip().lower()
            if key and key!="(пусто)" and key not in keys:
                keys.append(key)
    return op, keys


class Controller(QObject):
    def __init__(self, owner, app_dir):
        super().__init__(owner)
        self.ui, self.base = owner, Path(app_dir).resolve()
        self.process = QProcess(self)
        self.process.readyReadStandardOutput.connect(self.out)
        self.process.readyReadStandardError.connect(self.err)
        self.process.finished.connect(self.finished)
        self.process.errorOccurred.connect(self.process_error)
        self.busy = False
        self.temp = self.task = None

    def request(self, mode=None):
        w = self.ui
        if w.devices_busy() or w.updating:
            return
        if mode is None and w.combo_op.currentData() not in PICKER:
            return
        if mode is not None and mode not in ("nv_backup", "nv_restore", "layout", "reboot", "detect"):
            return
        op, keys = (mode, []) if mode else options(w)
        ui = w.mtk_agents
        ui.forget_detection()
        profile = selection = None
        packages, platform = (), ""
        if op == "detect":
            spec = {"action": "detect"}
        else:
            if ui.busy_catalog:
                notice(w, "Идёт обновление каталога", "Дождитесь проверки списка агентов.")
                return
            selection = ui.selection()
            if selection is None:
                return
            spec = dict(action="service", op=op, keys=keys, speed="auto",
                        emi=w.edit_preloader.text().strip() if w.chk_preloader.isChecked() else "")
            if ui.fw:
                packages, platform = ui.fw.agents, ui.fw.scatter.platform
            profile = w.preloader_picker.profile if w.chk_preloader.isChecked() else None
            if profile:
                spec.update(emi_profile=profile.uid, emi_sha=profile.digest)
            if w.chk_preloader.isChecked() and not (profile or spec["emi"]):
                notice(w, "Не выбран прелоудер", "Выберите профиль DRAM из каталога или укажите свой файл.")
                return
        if op == "nv_backup":
            folder = QFileDialog.getExistingDirectory(w, "Куда сохранить калибровки устройства", str(self.base))
            if not folder:
                return
            spec["folder"] = str(Path(folder)/time.strftime("NV_Backup_%Y%m%d_%H%M%S"))
        elif op == "nv_restore":
            folder = QFileDialog.getExistingDirectory(w, "Папка NV с backup.json", str(self.base))
            if not folder:
                return
            if not (Path(folder)/"backup.json").is_file():
                notice(w, "Нет описания копии", "Восстановление NV доступно для проверяемых копий GSMXAR Tool или Pro 3 с того же телефона.")
                return
            spec["folder"] = folder
        elif op in ("dump", "read"):
            if not w.custom_dump_path and not w.prompt_dump_destination_dialog():
                return
            dest = Path(w.custom_dump_path)
            if op=="dump":
                spec["paths"] = {"user":str(dest)}
            elif w.chk_chain.isChecked():
                folder = dest if dest.is_dir() else dest.parent
                spec["paths"] = {k:str(folder/(k+".bin")) for k in keys}
            else:
                spec["paths"] = {keys[0]:str(dest)}
            if any(Path(p).exists() for p in spec["paths"].values()):
                notice(w, "Копия уже существует", "Выберите другое имя или пустую папку. Старый файл сохранён.")
                return
        elif op == "write":
            source = w.edit_file.text().strip()
            if not Path(source).is_file():
                notice(w, "Нет образа", "Выберите файл для записи.")
                return
            spec["source"] = str(Path(source).resolve())
        elif op=="erase" and not set(keys)<=DATA_AREAS:
            notice(w, "Проверьте разделы", "Доступна очистка userdata, metadata, data или cache.")
            return
        try:
            self.temp = tempfile.TemporaryDirectory(prefix="mtk-service-", ignore_cleanup_errors=True)
        except OSError as exc:
            notice(w,"Папка недоступна", str(exc))
            return
        self.mode = op
        self.detect_result = None
        self.granted = self.done = self.cancelled = False
        self.device = self.issue = self.saved = ""
        self.gpt = {}
        self.buffer = b""
        self.spec = spec
        self.receipt = None
        if op in ("write","read","erase","dump"):
            self.receipt = Receipt(tuple(spec["paths"]) if "paths" in spec else tuple(keys))
        self.busy = True
        self.verbose = w.chk_debug.isChecked()
        w.set_execution_lock(True)
        w.sync_lock()
        w.scanner_bar.start_scanning("Проверка файлов…")
        if op == "detect":
            w.log("\nОпределение DA   ·   Запись не выполняется.")
            self.task = None
            self._launch(spec)
            return
        w.log("\n" + TITLES[op])
        w.log(ui.agent.currentText())
        folder, session = self.temp.name, w.session
        if profile:
            w.log(f"DRAM   ·   {profile.label}   ·   {profile.source}   ·   EMI {profile.digest[:12]}")

        def inspect(tick):
            spec.update(agents.prepare_agent(selection, folder, session, tick,
                                             packages=packages, package_platform=platform))
            tick()
            if spec["emi"]:
                spec["emi_sha"] = identity(spec["emi"],4<<20)
            if profile:
                from .preloaders import selected
                selected(spec)
            return spec

        self.task = Task(self,inspect,self._launch,lambda exc:self.end(False,str(exc)))

    def _launch(self, spec):
        if self.cancelled:
            self.end(False, "Операция отменена.")
            return
        if spec.get("da_sha"):
            self.ui.log("SHA-256 DA   " + spec["da_sha"])
        if spec.get("auth"):
            self.ui.log("Связанный Auth готов.")
        args = [] if getattr(sys,"frozen",False) else [str(Path(__file__).resolve().parents[1]/"mtk_pro_tool.py")]
        self.process.setWorkingDirectory(self.temp.name)
        self.process.start(sys.executable,args+["--pro-stock"])
        self.process.write(json.dumps(spec, ensure_ascii=True).encode("ascii")+b"\n")

    def process_error(self, code):
        if code==QProcess.ProcessError.FailedToStart:
            self.end(False,self.process.errorString())

    def _confirm(self, names):
        if not self.busy or self.cancelled:
            return
        if self.mode == "nv_restore" and set(names) <= set(CALIBRATION) and "nvram" in names and "nvdata" in names:
            self.receipt=Receipt(tuple(names))
        if (not self.receipt or self.receipt.expected != tuple(names) or not self.device or self.issue
                or self.granted or self.mode not in ("write","erase","nv_restore")):
            self.issue = self.issue or "Получен неожиданный план записи."
            self.process.write(b"cancel\n")
            return
        text = f"{self.device}\n{', '.join(names)}\n" + self.spec.get("source",self.spec.get("folder",""))
        text += "\nТекущие данные на указанных разделах будут потеряны. Проверьте копию и модель устройства."
        ok = notice(self.ui,TITLES[self.mode]+"?",text,True,action="Подтвердить")
        if not self.busy or self.cancelled:
            return
        if ok and not self.issue:
            self.granted = True
            self.process.write(b"write\n")
        else:
            self.cancel()

    def cancel(self):
        if not self.busy or self.cancelled:
            return
        if self.granted and not notice(self.ui, "Остановить запись?", "Текущий раздел может быть записан частично.",
                                       True, action="Остановить"):
            return
        self.cancelled=True
        self.ui.btn_stop.setEnabled(False)
        self.ui.scanner_bar.start_scanning("Остановка…")
        if self.task and self.task.running:
            self.task.cancel()
            return
        try:
            (Path(self.temp.name)/"cancel.request").touch()
        except OSError as exc:
            self.ui.log(exc)
        self.process.write(b"cancel\n")
        # A frozen process may have a separate bootloader. The worker polls
        # cancel.request on every connect retry, so both processes exit together.

    def line(self, line):
        w = self.ui
        if not line.startswith("@MTK3 "):
            if self.verbose and line:
                w.log(line[:1024])
            if re.search(r"USBError\s*\(|Failed to write|unpack requires a buffer|Traceback \(most recent",line,re.I):
                self.issue = self.issue or line[:250]
            return
        try:
            v = json.loads(line[6:])
            k = v["kind"]
            if k=="checking":
                w.scanner_bar.start_scanning("Проверка комплекта…")
            elif k=="waiting":
                w.scanner_bar.start_scanning("Ожидание устройства MediaTek…")
                w.log("Подключите выключенный телефон в режиме загрузки.")
            elif k == "detected" and self.mode == "detect" and not self.detect_result:
                self.detect_result = v["name"], v["hw"]
                self.done = True
            elif k == "agent" and self.mode != "detect":
                w.log(("Автоподбор" if v["mode"] == "auto" else "Выбранный DA") + "   ·   " +
                      v["title"] + ("   ·   " + v["name"] if v["name"] not in v["title"] else ""))
            elif k=="device" and self.mode != "detect":
                self.device=f"{v['name']}  ·  {v['hw']}"
                w.lbl_soc_val.setText(self.device)
                w.lbl_soc_dot.setStyleSheet("color:#6be3bd")
                w.log(self.device)
            elif k=="connected":
                w.log(f"{v['agent']}   ·   {v['storage']}   ·   {v['protocol']}")
            elif k=="partition":
                self.gpt[v["name"]]=(v["address"],v["size"])
                if self.mode=="layout" or self.verbose:
                    w.log(f"{v['name']:<20}   {v['address']:#x}   ·   {pretty(v['size'])}")
            elif k=="confirm":
                QTimer.singleShot(0,lambda:self._confirm(v["names"]))
            elif k=="begin":
                if self.mode=="nv_backup" and not self.receipt:
                    self.receipt=Receipt(tuple(n for n in CALIBRATION if n in self.gpt))
                check(self.receipt and self.receipt.begin(v["name"]), "Непредвиденный порядок операций.")
                w.log(f"{v['name']}   ·   {pretty(v['amount'])}")
                w.scanner_bar.start_scanning(v["name"])
            elif k=="saved":
                self.saved = v["path"]
                w.log("Сохранено   " + self.saved)
                if v.get("sha"):
                    w.log("SHA-256   " + v["sha"])
            elif k=="progress":
                w.scanner_bar.set_progress(100*v["done"]/max(1,v["total"]),
                    f"{v['name']}   ·   {pretty(v['done'])}  /  {pretty(v['total'])}   ·   {pretty(v['rate'])}/с")
            elif k=="ack":
                check(self.receipt and self.receipt.acknowledge(v["name"]), "Неожиданное подтверждение.")
                w.log("Подтверждено   " + v["name"])
            elif k=="complete":
                if self.receipt:
                    self.receipt.finish(v["count"])
                    self.done=self.receipt.completed
                elif self.mode=="layout":
                    self.done=bool(self.gpt) and v["count"]==len(self.gpt)
                elif self.mode=="reboot":
                    self.done=bool(self.device) and v["count"]==0
            elif k=="error":
                self.issue = self.issue or v["reason"]
            elif k=="cancelled":
                self.cancelled = True
            elif k!="ready":
                self.issue = self.issue or "Неизвестный ответ."
        except (ValueError,TypeError,KeyError,AttributeError,IndexError) as exc:
            self.issue = self.issue or "Ошибка ответа MTK. " + str(exc)
            if not self.granted:
                self.process.write(b"cancel\n")

    def out(self):
        data = self.buffer+bytes(self.process.readAllStandardOutput())
        *lines,self.buffer = data.split(b"\n")
        for raw in lines:
            self.line(raw.decode("utf-8","replace").strip())
        self.buffer = self.buffer[-65536:]

    def err(self):
        data = bytes(self.process.readAllStandardError()).decode("utf-8","replace").strip()
        if data:
            self.ui.log(data[-1800:])
            self.ui._maybe_usb_hint(data)
            if "USBError" in data or "Traceback" in data:
                self.issue=self.issue or data[-250:]

    def finished(self,code,status):
        if not self.busy:
            return
        self.out()
        self.err()
        if self.buffer:
            self.line(self.buffer.decode("utf-8","replace").strip())
        ok = self.done and code==0 and status==QProcess.ExitStatus.NormalExit and not self.cancelled and not self.issue
        if self.receipt:
            if self.issue:
                self.receipt.reject(self.issue)
            success,text=self.receipt.result(code,status==QProcess.ExitStatus.NormalExit,self.cancelled)
            ok=ok and success
        else:
            text=self.issue or ("Операция подтверждена" if ok else "Операция не подтверждена.")
        if self.mode == "detect" and ok:
            self.ui.lbl_soc_val.setText("   ·   ".join(self.detect_result))
            self.ui.lbl_soc_dot.setStyleSheet("color:#6be3bd")
            result = self.ui.mtk_agents.detected(*self.detect_result)
            text = "Определён DA   ·   " + result.label if result.profile else "Проверьте выбор DA"
        if self.gpt:
            w = self.ui
            w.discovered_partitions=list(self.gpt)
            for i,cb in enumerate((w.combo_part,w.combo_chain_1,w.combo_chain_2,w.combo_chain_3)):
                old=cb.currentText()
                cb.clear()
                cb.addItems((["(пусто)"] if i>1 else [])+w.discovered_partitions)
                if old in w.discovered_partitions:
                    cb.setCurrentText(old)
        self.end(ok,text)

    def end(self, ok, reason):
        if self.busy:
            from .records import record
            record(self.ui, 0, self.mode, "ok" if ok else "cancel" if self.cancelled else "failed")
        self.busy=False
        w=self.ui
        if self.temp:
            self.temp.cleanup()
            self.temp=None
        w.set_execution_lock(False)
        w.mtk_agents._agent_status()
        w.sync_lock()
        head = "Готово" if ok else "Отменено" if self.cancelled else "Операция не завершена"
        w.scanner_bar.set_idle(head)
        w.log(head + "   ·   " + reason)
        if not ok and not self.cancelled:
            notice(w,head,reason)
