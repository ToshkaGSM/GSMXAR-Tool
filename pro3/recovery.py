"""Mode-specific recovery console. Only an explicit switch can change boot mode."""
from __future__ import annotations

from dataclasses import dataclass
import re
import time

from . import diagnostics as adb
from .adb_commands import Shortcut

STATES = ("device", "recovery", "sideload")
READ = ("device", "recovery")
FOLDERS = ("/sdcard", "/external_sd", "/sdcard1", "/usb_otg", "/usb-otg")
QUICK = {
    "Устройство": (
        Shortcut("Сведения о рекавери", "info", "info"),
        Shortcut("Кодовое имя", "chip", "shell getprop ro.product.device"),
        Shortcut("Модель", "phone", "shell getprop ro.product.model"),
        Shortcut("Активный слот", "layers", "shell getprop ro.boot.slot_suffix"),
        Shortcut("Версия TWRP", "restore", "shell getprop ro.twrp.version"),
        Shortcut("Версия OrangeFox", "restore", "shell getprop ro.orangefox.version"),
        Shortcut("Заряд, %", "battery", "shell cat /sys/class/power_supply/battery/capacity"),
        Shortcut("Версия ядра", "console", "shell uname -r"),
        Shortcut("Время на телефоне", "clock", "shell date"),
        Shortcut("Подключения ADB", "usb", "devices -l"),
    ),
    "Память": (
        Shortcut("Свободное место", "drive", "shell df -h"),
        Shortcut("Память /data", "drive", "shell df -k /data"),
        Shortcut("Память /sdcard", "drive", "shell df -k /sdcard"),
        Shortcut("Имена разделов", "grid", "shell ls -l /dev/block/by-name"),
        Shortcut("Логические разделы", "layers", "shell ls -l /dev/block/mapper"),
        Shortcut("Таблица разделов", "grid", "shell cat /proc/partitions"),
        Shortcut("Точки монтирования", "folder", "shell cat /proc/mounts"),
        Shortcut("Файловые системы", "report", "shell cat /proc/filesystems"),
        Shortcut("Занятая ОЗУ", "ram", "shell free -m"),
    ),
    "Журналы": (
        Shortcut("Рекавери · 120 строк", "history", "log"),
        Shortcut("Рекавери · до 256 КБ", "report", "shell tail -c 262144 /tmp/recovery.log"),
        Shortcut("Предыдущий запуск", "history", "shell tail -n 120 /cache/recovery/last_log"),
        Shortcut("Последняя установка", "report", "shell tail -n 120 /cache/recovery/last_install"),
    ),
    "Перезагрузка": (
        Shortcut("В систему", "android", "reboot"),
        Shortcut("В рекавери", "restore", "reboot recovery"),
        Shortcut("В Sideload", "usb", "reboot sideload"),
        Shortcut("В загрузчик", "bolt", "reboot bootloader"),
        Shortcut("В fastbootd", "layers", "reboot fastboot"),
    ),
}
TWRP_SIDE = ("shell", "twrp", "sideload")
LOG = ("shell", "tail", "-n", "120", "/tmp/recovery.log")
LOCAL = (("help",), ("version",), ("devices",), ("devices", "-l"))
REBOOTS = {("reboot",): "Android", ("reboot", "recovery"): "рекавери",
           ("reboot", "sideload"): "Sideload", ("reboot", "bootloader"): "загрузчик",
           ("reboot", "fastboot"): "fastbootd", TWRP_SIDE: "Sideload"}
SIMPLE = {tuple(s.command.split()) for items in QUICK.values() for s in items}
SIMPLE.update((TWRP_SIDE, LOG, ("get-state",), ("shell", "uptime"), ("shell", "uname", "-a"),
               ("shell", "cat", "/proc/meminfo"), ("shell", "cat", "/proc/version"),
               ("shell", "ls", "-l", "/dev/block/bootdevice/by-name"),
               ("shell", "getprop", "ro.bootmode")))
USAGE = """Выберите телефон сверху. Префикс adb необязателен.
  info                       режим, версия, слот и заряд
  devices -l                 обновить список подключений
  getprop ro.product.device  кодовое имя
  df -h                      свободное место
  cat /proc/partitions       список разделов
  log                        последние 120 строк recovery.log
  twrp sideload              запросить Sideload в TWRP
  reboot recovery            перезагрузить в рекавери
  reboot                     перезагрузить в Android

Установку и копирование запускайте слева. Файлы можно перетащить в окно.
В Sideload доступны только передача ZIP, info и локальные команды.
↑ ↓ возвращают команды текущего сеанса. Ctrl+F открывает поиск."""


@dataclass(frozen=True)
class Profile:
    device: adb.Device
    recovery: bool = False
    cli: bool = False
    codename: str = ""
    model: str = ""
    twrp: str = ""
    fox: str = ""
    slot: str = ""
    battery: str = ""

    @property
    def title(self):
        if self.device.state == "sideload":
            return "ADB Sideload"
        if not self.recovery:
            return "Android"
        if self.fox:
            return "OrangeFox " + self.fox
        return ("TWRP " + self.twrp).strip() if self.twrp or self.cli else "Рекавери"

    def summary(self):
        rows = [self.title]
        for name, value in (("Модель", self.model), ("Кодовое имя", self.codename),
                            ("Слот", self.slot), ("Заряд", self.battery)):
            if value:
                rows.append(f"{name:<15} {value}")
        if self.device.state == "sideload":
            rows.append("Выберите ZIP. Консоль заработает после выхода из Sideload.")
        elif self.recovery:
            rows.append("Команда twrp доступна." if self.cli else
                        "Команда twrp не найдена. Используйте Sideload или копирование.")
        else:
            rows.append("Для установки ZIP перейдите в рекавери или Sideload.")
        return "\n".join(rows)


@dataclass(frozen=True)
class Reply:
    output: str
    devices: tuple | None = None
    profile: Profile | None = None
    tone: str = "ok"


def target(device, states=STATES):
    if not device or device.state not in states:
        raise ValueError("Обновите список ADB и выберите телефон в нужном режиме.")
    return adb.target(device, states=states)


def current(device, states=STATES):
    """Never use the new default device after a disconnect or a mode change."""
    args = target(device, states)
    matches = [d for d in adb.list_adb() if d.serial == device.serial]
    if len(matches) != 1 or matches[0] != device:
        raise ValueError("Подключение или режим телефона изменились. Нажмите «Найти» и сверьте устройство.")
    return args


def _shell(device, *cmd):
    return adb._invoke("adb.exe", (*target(device, READ), "shell", *cmd), timeout=12, limit=512*1024)


def _optional(device, *cmd):
    try:
        text = _shell(device, *cmd)
    except (OSError, ValueError):
        return ""
    if not text or ":" in text or "\n" in text.strip() or "not found" in text.lower():
        return ""
    return adb.clean(text, 80)


def probe(device, tick):
    tick()
    current(device)
    if device.state == "sideload":
        return Profile(device, codename=device.codename, model=device.model)

    def prop(key):
        tick()
        return _optional(device, "getprop", "ro." + key)

    boot = prop("bootmode")
    twrp, fox = prop("twrp.version"), prop("orangefox.version")
    recovery = device.state == "recovery" or boot == "recovery"
    cli = False
    if recovery or twrp or fox:
        tick()
        exe = _optional(device, "command", "-v", "twrp")
        cli = bool(re.fullmatch(r"/[a-zA-Z0-9._/-]+/twrp", exe))
        recovery = recovery or bool(cli and (twrp or fox))
    code = prop("product.device") or device.codename
    model = prop("product.model") or device.model
    slot = prop("boot.slot_suffix").lstrip("_")
    tick()
    battery = _optional(device, "cat", "/sys/class/power_supply/battery/capacity")
    battery = battery + " %" if re.fullmatch(r"(?:[0-9]{1,2}|100)", battery) else ""
    current(device)
    return Profile(device, recovery, cli, code, model, twrp, fox, slot, battery)


def parse(text, device=None):
    if len(text) > 1024 or any(not c.isprintable() and c != "\t" for c in text):
        raise ValueError("Введите одну команду в одну строку.")
    args = tuple(text.strip().split())
    if args and args[0].lower() in ("adb", "adb.exe"):
        args = args[1:]
    if args and args[0] == "-s":
        if not device or len(args) < 3 or args[1] != device.serial:
            raise ValueError("Серийный номер не совпадает с выбранным телефоном.")
        args = args[2:]
    if not args:
        raise ValueError("Введите команду или откройте меню быстрых действий.")
    if args[0] in ("twrp", "getprop", "df", "cat", "ls", "tail", "date", "free", "uptime", "uname"):
        args = ("shell", *args)
    if args in (("?",), ("--help",), ("-h",)):
        args = ("help",)
    if args == ("log",):
        args = LOG
    if args == ("reboot", "system"):
        args = ("reboot",)
    if args[0] in ("sideload", "push") or args[:3] == ("shell", "twrp", "install"):
        raise ValueError("Для установки или копирования выберите ZIP слева и проверьте действие.")
    if args in SIMPLE or args in LOCAL:
        return args
    if args[:2] == ("shell", "getprop") and len(args) == 3 and re.fullmatch(
            r"(?:ro|twrp|orangefox)\.[A-Za-z0-9_.-]{1,100}", args[2]):
        return args
    if args[:2] == ("shell", "df"):
        tail = args[2:]
        if tail and tail[0] in ("-h", "-k"):
            tail = tail[1:]
        if not tail or len(tail) == 1 and tail[0] in (*FOLDERS, "/data", "/system", "/vendor", "/cache", "/tmp", "/"):
            return args
    raise ValueError("Рекавери не поддерживает эту команду в консоли. Введите help для примеров.")


def in_recovery(device, profile=None):
    return bool(device and (device.state == "recovery" or
                            profile and profile.device == device and profile.recovery))


def allowed(args, device, profile=None):
    if args in LOCAL:
        return True
    if not device or device.state not in STATES:
        return False
    if args == ("info",):
        return True
    if device.state == "sideload":
        return False
    if args == TWRP_SIDE:
        return in_recovery(device, profile) and not (profile and profile.device == device and not profile.cli)
    if args in REBOOTS or args == ("get-state",):
        return True
    return in_recovery(device, profile)


def _switch(device, args, tick, *, wait):
    prefix = current(device, READ)
    if args == TWRP_SIDE:
        profile = probe(device, tick)
        if not profile.recovery or not profile.cli:
            raise ValueError("Команда twrp недоступна. Включите ADB Sideload на телефоне.")
        prefix = current(device, READ)
    tick()
    error = None
    try:
        out = adb._invoke("adb.exe", (*prefix, *args), timeout=12)
        if re.search(r"(?im)^(?:error|failed|unable|E:|.*not found)", out):
            error = "Телефон отклонил смену режима."
    except (OSError, ValueError) as exc:
        # twrp sideload can tear down the old adbd before the host receives an exit code.
        error = str(exc)
    expected = "sideload" if args[-1] == "sideload" else "recovery" if args[-1] == "recovery" else None
    if expected and wait:
        tick("phase", "Ждём повторного подключения. ZIP автоматически не запустится.")
        tick("waiting", expected)
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            tick()
            try:
                found = adb.list_adb()
            except OSError:
                found = ()
            if any(d.serial == device.serial and d.state == expected and d != device for d in found):
                return Reply("Режим " + adb.STATES[expected] + " обнаружен. Сверьте устройство и выберите действие.", found)
            time.sleep(.8)
    if error or expected and wait:
        return Reply((error + "\n" if error else "") +
                     "Проверьте режим на телефоне и нажмите «Найти». ZIP не передавался.", (), tone="warn")
    return Reply("Команда отправлена. После смены режима нажмите «Найти».", ())


def execute(args, device, tick, *, confirmed=False, profile=None, wait=0):
    if not isinstance(args, tuple) or parse(" ".join(args), device) != args:
        raise ValueError("Неизвестный запрос рекавери.")
    if not allowed(args, device, profile):
        if device and device.state == "sideload":
            raise ValueError("В Sideload команды shell недоступны. Выйдите из режима и повторите поиск.")
        raise ValueError("Выберите телефон в рекавери. Если ADB показывает Android, нажмите «Определить».")
    tick()
    if args == ("help",):
        return Reply(USAGE)
    if args[0] == "devices":
        devices = adb.list_adb()
        return Reply("\n".join(f"{d.title}   ·   {d.status}" for d in devices) or "Устройства не найдены.", devices)
    if args == ("version",):
        return Reply(adb._invoke("adb.exe", args).strip())
    if args == ("info",):
        info = probe(device, tick)
        return Reply(info.summary(), profile=info)
    if args in REBOOTS:
        if not confirmed:
            raise ValueError("Подтвердите смену режима.")
        return _switch(device, args, tick, wait=wait)
    prefix = current(device, READ)
    if device.state != "recovery" and args != ("get-state",) and not probe(device, tick).recovery:
        raise ValueError("Рекавери не обнаружено. Повторите поиск.")
    tick()
    text = adb._invoke("adb.exe", (*prefix, *args), timeout=20, limit=512*1024)
    current(device, READ)
    if args[:2] != ("shell", "tail") and re.search(
            r"(?im)^(?:error:|permission denied|.*: (?:not found|no such file or directory))", text):
        raise ValueError("Команда или путь недоступны в этом рекавери.")
    clean = "".join(c for c in text if c.isprintable() or c in "\n\t").strip()
    return Reply(clean or "Телефон не вернул значение.")
