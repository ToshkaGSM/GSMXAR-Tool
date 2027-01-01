"""Read the declarative subset of a factory flash_all*.bat. Never run a shell.

Treat unsupported conditions as an incompatible package rather than guessing
what they meant or dropping a device check. Use the actual fastboot binary
from the application for every call, pinned to a single connected serial.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
import re
import subprocess

from .firmware import PROTECTED, check, inspect_image, stamp

SERIAL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,80}")
PART = re.compile(r"[a-z0-9][a-z0-9_.-]{0,62}")
FAST = re.compile(r"@?fastboot(?:\.exe)?\s+(?:%\*\s+)?(.+)",re.I)
PRODUCT = re.compile(r'getvar\s+product\s+2>&1\s*\|\s*findstr(?:\s+/r)?\s+/c:"\^product:\s*\*?([a-z0-9_-]+)\*?\$?"',re.I)
ANTI = re.compile(r"set\s+CURRENT_ANTI_VER\s*=\s*(\d{1,9})",re.I)
CHECK_VERSION = re.compile(r"\bgetvar\s+(rollback_ver|anti)\b",re.I)
DANGEROUS = {"data","userdata","cache","metadata"}
IMG_TARGETS = set("""boot init_boot recovery super vbmeta vbmeta_system vbmeta_vendor vbmeta_odm
system product vendor odm vendor_boot vendor_kernel_boot vbmeta_product dtbo dtb splash preloader
logo md1img md1dsp spmfw tee1 tee2 tee scp1 scp2 scp sspm_1 sspm_2 sspm lk lk2
exaid cust crclist sparsecrclist gz1 gz2 gz pi_img dpm_1 dpm_2 dpm mcupm mcupm_1 mcupm_2
audio_dsp1 audio_dsp2 cam_vpu1 cam_vpu2 cam_vpu3 cam_vpu4 odm_dlkm vendor_dlkm system_dlkm
system_ext dsp bluetooth modem abl imagefv uefisecapp hyp devcfg storsec keymaster xbl xbl_config
qupfw aop tz cmnlib cmnlib64 featenabler shrm multiimgoem cpucp xbl_ramdump""".split()) | DANGEROUS


@dataclass(frozen=True)
class Step:
    operation: str
    name: str
    file: Path | None = None
    original: tuple = ()

    def args(self):
        if self.operation == "reboot":
            return ["reboot"]
        if self.operation == "erase":
            return ["erase",self.name]
        check(self.file and self.file.resolve() == self.file and stamp(self.file.stat()) == self.original,
              f"Изменился файл {self.name}. Запись остановлена.")
        return ["flash",self.name,str(self.file)]

    @property
    def title(self):
        if self.operation == "reboot":
            return "Перезагрузка"
        return ("Очистка " if self.operation=="erase" else "Запись ") + self.name


@dataclass(frozen=True)
class Plan:
    product: str
    counter: str
    minimum_version: int | None
    steps: tuple[Step, ...]

    @property
    def data_loss(self):
        return any(s.name in DANGEROUS for s in self.steps)


def _image(root, raw):
    raw = raw.strip()
    if raw.startswith('"') and raw.endswith('"'):
        raw = raw[1:-1]
    check(raw.lower().startswith("%~dp0"), "Путь к образу должен начинаться с каталога пакета.")
    member = raw[5:].replace("/","\\").removeprefix("\\")
    name = PureWindowsPath(member)
    check(not name.drive and not name.root and len(name.parts) >= 2 and name.parts[0].lower()=="images"
          and all(re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_ .-]{0,99}",s) and not s.endswith((" ", "."))
                  for s in name.parts), "Неверное имя образа в сценарии.")
    file = root.joinpath(*name.parts)
    check(file.resolve(strict=True)==file and file.is_file() and 0<file.stat().st_size<=1<<41,
          "Образ не найден или за пределами каталога images.")
    return file


def script(path, tick=lambda: None):
    path = Path(path)
    check(not str(path).startswith("\\\\") and path.is_file() and path.suffix.casefold()==".bat"
          and "lock" not in path.stem.casefold() and path.stat().st_size<1<<20,
          "Выберите локальный штатный flash_all.bat без смены блокировки загрузчика.")
    root = path.resolve().parent
    product, counter, limit, guard = "", "", None, False
    tasks = []
    destinations = set()
    for i, raw in enumerate(path.read_text(encoding="utf-8-sig").splitlines(),1):
        tick()
        line = raw.strip()
        if not line or line.lower().startswith(("::","rem ","@echo ","echo ")):
            continue
        error = f"Строка {i} не поддерживается. Используйте штатную утилиту производителя."
        if m := ANTI.fullmatch(line):
            check(limit is None and not tasks,error)
            limit = int(m[1])
            continue
        if line.casefold().startswith("for /f ") and (m := CHECK_VERSION.search(line)):
            check(not counter and not tasks,error)
            counter = m[1].lower()
            continue
        if re.fullmatch(r"if\s+\[%version%\]\s+equ\s+\[\]\s+set\s+version=0",line,re.I):
            continue
        if re.fullmatch(r"if\s+%version%\s+gtr\s+%current_anti_ver%\s*\(",line,re.I):
            check(not tasks and counter and limit is not None,error)
            guard=True
            continue
        if not tasks and (line == ")" or re.fullmatch(r"exit\s+/b\s+1",line,re.I)):
            continue
        fb = FAST.fullmatch(line)
        check(fb and len(tasks)<180 and (not tasks or tasks[-1].operation!="reboot"),error)
        head, sep, tail = fb[1].partition("||")
        check(not sep or re.fullmatch(r'\s*@?echo\s+[^|&<>]*\s*&&\s*exit\s+/B\s+1(?:\s+error"\s*&&\s*exit\s+/B\s+1)?\s*',tail,re.I), error)
        head = head.strip()
        if m := PRODUCT.fullmatch(head):
            check(not tasks and not product,error)
            product=m[1].casefold()
            continue
        check(product, "Нет однозначной проверки модели до записи.")
        if head.lower()=="reboot":
            tasks.append(Step("reboot",""))
            continue
        if m := re.fullmatch(r"erase\s+(boot(?:_[ab])?|userdata|cache|metadata)",head,re.I):
            tasks.append(Step("erase",m[1].lower()))
            continue
        m=re.fullmatch(r"flash\s+(\S+)\s+(.+)",head,re.I)
        check(m,error)
        target = m[1].lower()
        check(PART.fullmatch(target) and re.sub("_[ab]$","",target) in IMG_TARGETS
              and target not in PROTECTED and target not in destinations,error)
        source = _image(root,m[2])
        info=inspect_image(source,1<<41)
        if info.sparse:
            info.verify_crc(tick)
        destinations.add(target)
        tasks.append(Step("flash",target,source,info.identity))
    check(destinations and all(s.name in destinations for s in tasks if s.operation=="erase"
                               and s.name.startswith("boot")), "План записи пуст или не содержит загрузочного образа.")
    check(guard or (not counter and limit is None), "Не удалось разобрать проверку версии пакета.")
    return Plan(product,counter,limit,tuple(tasks))


def detect(run, plan=None):
    devices = [line.split()[0] for line in run(["devices"]).splitlines()
               if re.fullmatch(r"\S+\s+fastboot\s*",line)]
    check(len(devices)==1 and SERIAL.fullmatch(devices[0]), "Подключите ровно одно устройство Fastboot.")
    serial = devices[0]
    def var(which):
        text = run(["-s",serial,"getvar",which])
        matches = re.findall(r"(?im)^\s*(?:\(bootloader\)\s*)?" + re.escape(which)
                             + r":\s*([A-Za-z0-9_.-]+)[ \t]*\r?$",text)
        check(len(matches)==1,"Устройство не подтвердило "+which+".")
        return matches[0]
    model=var("product")
    if plan:
        check(model.casefold()==plan.product, f"У телефона {model}, в прошивке {plan.product}.")
        if plan.counter:
            version=var(plan.counter)
            check(version.isdecimal() and int(version)<=plan.minimum_version,
                  "Устройство не подтвердило допустимую версию прошивки.")
    return serial,model


def probe(binary, tick, plan=None):
    def run(args):
        tick()
        proc = subprocess.run([binary,*args],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                              timeout=7,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        text = proc.stdout.decode("utf8","replace")
        check(proc.returncode==0 and not re.search(r"(?i)\bFAILED\b|fastboot: error:",text),
              "Fastboot не подтвердил параметры. Проверьте драйвер, модель и подключение.")
        return text
    return detect(run,plan)
