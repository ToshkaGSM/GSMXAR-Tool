"""Read-only local Android diagnostics. No arbitrary commands or implicit device targets."""
from dataclasses import dataclass
from datetime import datetime
import os
import re
import subprocess

from .catalog import resources
from .firmware import pretty

SERIAL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,126}")
STATES = {
    "device": "Доступ разрешён", "offline": "Нет ответа",
    "unauthorized": "Подтвердите доступ", "recovery": "Recovery",
    "sideload": "Sideload", "bootloader": "Bootloader", "rescue": "Rescue",
    "no": "Нет разрешения", "authorizing": "Ожидает подтверждения",
}
PROPS = {
    "brand": "ro.product.manufacturer", "model": "ro.product.model",
    "device": "ro.product.device", "release": "ro.build.version.release",
    "sdk": "ro.build.version.sdk", "patch": "ro.build.version.security_patch",
    "platform": "ro.board.platform", "abi": "ro.product.cpu.abi",
    "build": "ro.build.display.id", "slot": "ro.boot.slot_suffix",
}
EXTRA = {
    "battery": ("dumpsys", "battery"), "memory": ("cat", "/proc/meminfo"),
    "data": ("df", "-k", "/data"), "screen": ("wm", "size"),
}
COMMANDS = {k: ("getprop", v) for k, v in PROPS.items()} | EXTRA


@dataclass(frozen=True)
class Device:
    serial: str
    state: str
    model: str = ""

    @property
    def title(self):
        return self.model or "Android"

    @property
    def status(self):
        return STATES.get(self.state, "Недоступно")


def clean(raw, limit=96):
    return " ".join("".join(c for c in raw if c.isprintable()).split())[:limit]


def parse_adb(raw):
    found, seen = [], set()
    for line in raw.splitlines():
        p = line.split()
        if len(p) < 2 or not SERIAL.fullmatch(p[0]) or p[1] not in STATES:
            continue
        if p[0] in seen:
            raise ValueError("Повторяется серийный номер ADB. Оставьте одно устройство.")
        seen.add(p[0])
        model = next((v[6:] for v in p[2:] if v.startswith("model:")), "")
        found.append(Device(p[0], p[1], clean(model.replace("_", " "), 48)))
    return tuple(found)


def parse_fastboot(raw):
    return tuple(dict.fromkeys(cols[0] for cols in map(str.split, raw.splitlines())
                               if len(cols) >= 2 and cols[1] == "fastboot" and SERIAL.fullmatch(cols[0])))


def _invoke(program, args):
    path = resources() / program
    if not path.is_file():
        raise FileNotFoundError(f"В комплекте нет {program}. Проверьте установку.")
    try:
        # Keep adb on the local server, including on PCs with SDK environment overrides.
        env = {k: v for k, v in os.environ.items() if k.upper() not in
               {"ANDROID_SERIAL", "ADB_SERVER_SOCKET", "ANDROID_ADB_SERVER_ADDRESS", "ANDROID_ADB_SERVER_PORT"}}
        process = subprocess.run([str(path), *args], cwd=path.parent, env=env, shell=False,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                 timeout=7, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError(f"{program} не ответил за 7 секунд.") from exc
    if process.returncode:
        raise OSError(f"{program} завершился с кодом {process.returncode}.")
    return process.stdout[:256 * 1024].decode("utf-8", "replace")


def list_adb():
    return parse_adb(_invoke("adb.exe", ("devices", "-l")))


def scan(tick):
    errors = []
    tick()
    try:
        android = list_adb()
    except (ValueError, OSError) as exc:
        android = ()
        errors.append(str(exc))
    tick()
    try:
        fastboot = parse_fastboot(_invoke("fastboot.exe", ("devices",)))
    except OSError as exc:
        fastboot = ()
        errors.append(str(exc))
    tick()
    return android, fastboot, errors


def _integer(raw, lower, upper):
    if re.fullmatch(r"-?\d{1,15}", raw or ""):
        value = int(raw)
        if lower <= value <= upper:
            return value


def battery_info(raw):
    data = {}
    for line in raw.splitlines():
        key, _, val = line.strip().partition(":")
        data[key] = val.strip()
    level = _integer(data.get("level"), 0, 100000)
    scale = _integer(data.get("scale", "100"), 1, 100000)
    temp = _integer(data.get("temperature"), -700, 1500)
    voltage = _integer(data.get("voltage"), 1, 20000)
    state = {"2": "Заряжается", "3": "Разряжается", "4": "Без зарядки", "5": "Заряжен"}.get(data.get("status"), "")
    return (round(100 * level / scale) if scale and level is not None and level <= scale else None,
            "  ·  ".join(s for s in (state, f"{temp/10:g} °C" if temp is not None else "",
                                      f"{voltage/1000:.2f} В" if voltage else "") if s))


def memory_info(raw):
    values = {k: int(v) * 1024 for k, v in re.findall(
        r"(?m)^(MemTotal|MemAvailable):\s+(\d{1,14})\s+kB\b", raw)}
    total, avail = values.get("MemTotal"), values.get("MemAvailable")
    if total and avail is not None and avail <= total:
        return total - avail, total
    return None


def storage_info(raw):
    for line in raw.splitlines():
        fields = line.split()
        if len(fields) >= 6 and fields[-1] in ("/data", "/data/"):
            size, used, avail = (_integer(v, 0, 10**14) for v in fields[-5:-2])
            if size and used is not None and avail is not None and used + avail <= size + 1 and max(used, avail) <= size:
                return used * 1024, size * 1024, avail * 1024
    return None


def _metric(pair):
    return (round(100 * pair[0] / pair[1]), f"{pretty(pair[0])} из {pretty(pair[1])}") if pair else (None, "")


@dataclass(frozen=True)
class Report:
    title: str
    measured: str
    fields: tuple
    metrics: tuple

    def text(self):
        lines = ["GSMXAR Tool  /  ADB", self.measured, self.title, ""]
        for name, percent, note in self.metrics:
            lines.append("  ·  ".join(s for s in (name, f"{percent}%" if percent is not None else "", note) if s))
        lines.append("")
        lines.extend(f"{name}    {value}" for name, value in self.fields)
        return "\n".join(lines) + "\n"


def make_report(raw, fallback="Android"):
    values = {k: clean(raw.get(k, "")) for k in PROPS}
    values = {k: "" if v.lower().startswith(("error:", "permission denied", "getprop:")) else v
              for k, v in values.items()}
    brand, model = values["brand"], values["model"] or fallback
    screen = re.search(r"\b(\d{3,5})x(\d{3,5})\b", raw.get("screen", ""))
    storage = storage_info(raw.get("data", ""))
    fields = (("Производитель", brand), ("Модель", model),
              ("Кодовое имя", values["device"]), ("Платформа", values["platform"]),
              ("Android", values["release"]), ("Уровень API", values["sdk"]),
              ("Архитектура", values["abi"]), ("Экран", " × ".join(screen.groups()) if screen else ""),
              ("Обновление безопасности", values["patch"]), ("Активный слот", values["slot"].lstrip("_")),
              ("Сборка", values["build"]), ("Доступно /data", pretty(storage[2]) if storage else ""))
    metrics = (("Аккумулятор", *battery_info(raw.get("battery", ""))),
               ("Занято ОЗУ", *_metric(memory_info(raw.get("memory", "")))),
               ("Занято /data", *_metric(storage)))
    title = model if model.casefold().startswith(brand.casefold()) else f"{brand} {model}"
    return Report(title, datetime.now().strftime("%d.%m.%Y  %H:%M:%S"),
                  tuple((k, v or "—") for k, v in fields), metrics)


def diagnose(device, tick):
    if device.state != "device" or not SERIAL.fullmatch(device.serial):
        raise ValueError("Подтвердите отладку по USB на телефоне и обновите список.")

    def present():
        tick()
        if not any(d.serial == device.serial and d.state == "device" for d in list_adb()):
            raise ValueError("Устройство отключено или разрешение отозвано. Обновите список.")

    present()
    results = {}
    for i, (name, args) in enumerate(COMMANDS.items()):
        tick(i, len(COMMANDS))
        try:
            results[name] = _invoke("adb.exe", ("-s", device.serial, "shell", *args))
        except TimeoutError:
            raise
        except OSError:
            # Android versions vary in supported commands. Abort if authorization changed.
            present()
    present()
    if not any(results.values()):
        raise RuntimeError("Устройство не предоставило диагностические данные.")
    tick(len(COMMANDS), len(COMMANDS))
    return make_report(results, device.title)
