"""ADB console requests. No system shell, implicit device, or pasted command chains."""
from dataclasses import dataclass
import re

from . import diagnostics as adb
from .firmware import pretty


@dataclass(frozen=True)
class Shortcut:
    name: str
    icon: str
    command: str


QUICK = {
    "Диагностика": (
        Shortcut("Хранилище /data", "drive", "shell df -k /data"),
        Shortcut("Аккумулятор", "battery", "shell dumpsys battery"),
        Shortcut("Оперативная память", "ram", "shell free -m"),
        Shortcut("Разрешение экрана", "phone", "shell wm size"),
        Shortcut("Плотность экрана", "grid", "shell wm density"),
        Shortcut("Дата и время", "clock", "shell date"),
        Shortcut("Время работы", "history", "shell uptime"),
        Shortcut("Состояние ADB", "usb", "get-state"),
    ),
    "Система": (
        Shortcut("Модель", "phone", "shell getprop ro.product.model"),
        Shortcut("Кодовое имя", "chip", "shell getprop ro.product.device"),
        Shortcut("Версия Android", "android", "shell getprop ro.build.version.release"),
        Shortcut("Сборка", "layers", "shell getprop ro.build.display.id"),
        Shortcut("Патч безопасности", "shield", "shell getprop ro.build.version.security_patch"),
        Shortcut("Активный слот", "drive", "shell getprop ro.boot.slot_suffix"),
        Shortcut("Системные пакеты", "package", "shell pm list packages -s"),
        Shortcut("Версия ADB", "info", "version"),
    ),
    "Действия": (
        Shortcut("Настройки", "settings", "shell am start -a android.settings.SETTINGS"),
        Shortcut("Приложения", "package", "shell am start -a android.settings.MANAGE_APPLICATIONS_SETTINGS"),
        Shortcut("Память телефона", "drive", "shell am start -a android.settings.INTERNAL_STORAGE_SETTINGS"),
        Shortcut("Для разработчиков", "usb", "shell am start -a android.settings.APPLICATION_DEVELOPMENT_SETTINGS"),
        Shortcut("Перезагрузка", "refresh", "reboot"),
        Shortcut("В Recovery", "restore", "reboot recovery"),
        Shortcut("В Bootloader", "bolt", "reboot bootloader"),
        Shortcut("В fastbootd", "layers", "reboot fastboot"),
    ),
    "Загрузчик": (
        Shortcut("Состояние блокировки", "lock", "shell getprop ro.boot.flash.locked"),
        Shortcut("Поддержка OEM Unlock", "unlock", "shell getprop ro.oem_unlock_supported"),
        Shortcut("Verified Boot", "shield", "shell getprop ro.boot.verifiedbootstate"),
        Shortcut("Состояние VBMeta", "info", "shell getprop ro.boot.vbmeta.device_state"),
        Shortcut("Версия загрузчика", "layers", "shell getprop ro.bootloader"),
        Shortcut("Режим загрузки", "power", "shell getprop ro.bootmode"),
        Shortcut("Обновления A/B", "refresh", "shell getprop ro.build.ab_update"),
        Shortcut("Виртуальные слоты", "drive", "shell getprop ro.virtual_ab.enabled"),
    ),
}

LOCAL = (("devices",), ("devices", "-l"), ("version",), ("help",))
SIMPLE = {tuple(shortcut.command.split()) for group in QUICK.values() for shortcut in group}
SIMPLE.update(tuple(cmd.split()) for cmd in (
    "features", "get-devpath", "shell getprop", "shell free", "shell free -h",
    "shell cat /proc/meminfo", "shell cat /proc/cpuinfo", "shell cat /proc/version",
    "shell cat /proc/uptime", "shell uname -a", "shell uname -r", "shell id",
    "shell am get-current-user", "shell dumpsys cpuinfo", "shell dumpsys meminfo",
    "shell dumpsys thermalservice", "shell pm list features", "shell pm list libraries",
))
USAGE = """Команды можно вводить с префиксом adb или без него.
Устройство выбирается сверху. ↑ и ↓ возвращают команды этого сеанса.

  devices -l                 подключённые телефоны
  version                    версия ADB
  get-state                  статус соединения
  shell getprop ro.product.model
  shell df -k /data          объём, занято и доступно
  shell dumpsys battery      данные аккумулятора
  shell pm list packages -s  системные приложения
  shell pm path com.android.settings
  shell wm size              разрешение
  shell date                 время телефона
  reboot recovery            перезагрузка с подтверждением

Также доступны getprop, uptime, uname -a, free -m, id, wm density и быстрые команды.
Для ZIP, Sideload и TWRP есть вкладка «Рекавери». Для приложений Xiaomi откройте MI Cleaner.
Скрипты и цепочки команд не выполняются."""
REBOOTS = {"": "Android", "recovery": "Recovery", "bootloader": "Bootloader", "fastboot": "fastbootd"}


@dataclass(frozen=True)
class Command:
    args: tuple

    @property
    def text(self):
        return " ".join(self.args)

    @property
    def local(self):
        return self.args in LOCAL

    @property
    def reboot(self):
        return self.args[0] == "reboot"

    @property
    def confirmation(self):
        if self.reboot:
            mode = REBOOTS[self.args[1] if len(self.args) == 2 else ""]
            return f"Перезагрузить телефон в {mode}? Несохранённые данные могут быть потеряны. Связь ADB прервётся."
        if self.args[:3] == ("shell", "am", "start"):
            title = next(s.name for s in QUICK["Действия"] if self.text == s.command)
            return f"Открыть на экране телефона раздел «{title}»?"
        return ""


@dataclass(frozen=True)
class Response:
    output: str
    devices: tuple | None = None


def _permitted(args):
    if args in SIMPLE or args in LOCAL:
        return True
    if args[:2] == ("shell", "getprop"):
        return len(args) == 3 and re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,126}", args[2])
    if args[:2] == ("shell", "df"):
        rest = args[2:]
        if rest and rest[0] in ("-h", "-k", "-P"):
            rest = rest[1:]
        return not rest or (len(rest) == 1 and rest[0] in (
            "/data", "/data/", "/system", "/vendor", "/sdcard", "/storage/emulated/0", "/"))
    if args[:3] == ("shell", "pm", "path"):
        return len(args) == 4 and re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_.]{0,159}", args[3])
    if args[:4] == ("shell", "pm", "list", "packages"):
        tail = args[4:]
        if tail and not tail[-1].startswith("-"):
            if not re.fullmatch(r"[a-zA-Z0-9_.]{1,160}", tail[-1]):
                return False
            tail = tail[:-1]
        return len(tail) <= 6 and all(opt in ("-3", "-s", "-e", "-d", "-u", "-f", "-i", "-U") for opt in tail)
    return False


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
        raise ValueError("Введите команду или выберите её слева.")
    if args == ("--version",):
        args = ("version",)
    if args in (("-h",), ("--help",), ("?",)):
        args = ("help",)
    if args[0] in ("getprop", "dumpsys", "wm", "df", "pm", "am", "date", "free", "uptime", "uname", "cat", "id"):
        args = ("shell", *args)
    if not _permitted(args):
        if args[0] in ("push", "sideload", "twrp") or args[:2] in (("shell", "twrp"), ("reboot", "sideload")):
            raise ValueError("Для Sideload, ZIP и команд TWRP откройте «Рекавери» в ADB.")
        if args[:2] in (("shell", "pm"), ("shell", "cmd")) or args[0] == "uninstall":
            raise ValueError("Для управления приложениями Xiaomi используйте MI Cleaner. Для списка команд введите help.")
        raise ValueError("Команда не поддерживается консолью ADB. Введите help для примеров.")
    return Command(args)


def _data_command(device, tick):
    try:
        df = adb._invoke("adb.exe", (*adb.target(device), "shell", *adb.EXTRA["data"]))
    except (OSError, ValueError):
        adb.present(device)
        df = ""
    info, source = adb.data_usage(device, tick, df)
    if not info:
        raise ValueError("Android не вернул объём /data. Проверьте доступ и повторите диагностику.")
    used, total, avail = info
    result = (f"/data   ·   {source}\nВсего       {pretty(total)}\n"
              f"Занято      {pretty(used)}  ({round(used * 100 / total)}%)\nДоступно    {pretty(avail)}")
    if source == "dumpsys":
        result += "\nВ занятое место входит системный резерв."
    if source == "df":
        result += "\n\n" + df.strip()
    return result


def execute(command, device, tick, *, confirmed=False):
    if not command.args or not _permitted(command.args):
        raise ValueError("Неизвестная команда.")
    if command.confirmation and not confirmed:
        raise ValueError("Подтвердите действие на выбранном телефоне.")
    tick()
    args = command.args
    if args[0] == "help":
        return Response(USAGE)
    if args[0] == "devices":
        devices = adb.list_adb()
        return Response("\n".join(f"{d.title}   ·   {d.status}" for d in devices)
                        or "Подключённых устройств нет.", devices)
    if args == ("version",):
        return Response(adb._invoke("adb.exe", args).strip())
    adb.present(device)
    tick()
    if args == ("shell", *adb.EXTRA["data"]):
        output = _data_command(device, tick)
    else:
        output = adb._invoke("adb.exe", (*adb.target(device), *args), timeout=15, limit=1024*1024)
    if re.search(r"(?im)^\s*(?:failure\b|error:|exception\b|securityexception|permission denied|java\.lang\.)", output):
        raise ValueError("Android отклонил запрос. Проверьте разрешения и поддержку команды.")
    if command.reboot:
        return Response("Команда перезагрузки отправлена. После загрузки повторите поиск.", ())
    tick()
    adb.present(device)
    plain = "".join(c for c in output if c in "\n\t" or c.isprintable()).strip()
    return Response(plain or "Команда выполнена. Телефон не вернул текст.")
