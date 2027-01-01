"""Read-only Android diagnostics and the shared, explicitly targeted ADB transport."""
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
    "clock": ("date", "+%Y-%m-%dT%H:%M:%S%z"),
}
COMMANDS = {k: ("getprop", v) for k, v in PROPS.items()} | EXTRA
STORAGE_PROBES = (
    ("stat", "-f", "-c", "%S:%b:%f:%a", "/data"),
    ("stat", "-f", "-c", "%S:%b:%f:%a", "/data/local/tmp"),
    ("dumpsys", "diskstats"),
)


@dataclass(frozen=True)
class Device:
    serial: str
    state: str
    model: str = ""
    transport: str = ""
    codename: str = ""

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
        transport = next((v[13:] for v in p[2:] if re.fullmatch(r"transport_id:[1-9][0-9]{0,9}", v)), "")
        code = next((v[7:] for v in p[2:] if re.fullmatch(r"device:[a-zA-Z0-9._-]{1,80}", v)), "")
        found.append(Device(p[0], p[1], clean(model.replace("_", " "), 48), transport, code))
    return tuple(found)


def parse_fastboot(raw):
    return tuple(dict.fromkeys(cols[0] for cols in map(str.split, raw.splitlines())
                               if len(cols) >= 2 and cols[1] == "fastboot" and SERIAL.fullmatch(cols[0])))


def process_options(program):
    """Same pinned tools and local server for short queries and streamed transfers."""
    path = resources() / program
    if not path.is_file():
        raise FileNotFoundError(f"В комплекте нет {program}. Проверьте установку.")
    env = {k: v for k, v in os.environ.items() if k.upper() not in
           {"ANDROID_SERIAL", "ADB_SERVER_SOCKET", "ANDROID_ADB_SERVER_ADDRESS", "ANDROID_ADB_SERVER_PORT"}}
    return str(path), dict(cwd=path.parent, env=env, shell=False, stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _invoke(program, args, *, timeout=7, limit=256 * 1024):
    path, options = process_options(program)
    try:
        process = subprocess.run([path, *args], stderr=subprocess.PIPE, timeout=timeout, **options)
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError(f"{program} не ответил за {timeout} секунд.") from exc
    if process.returncode or re.search(br"(?im)^\s*(?:error:|failure \[|exception occurred|securityexception|permission denied)", process.stderr):
        failure = (process.stderr + process.stdout)[:4096].lower()
        if any(s in failure for s in (b"securityexception", b"permission denied", b"not allowed",
                                      b"failure [delete_failed", b"requires permission")):
            raise PermissionError("Android запретил операцию. Проверьте разрешения отладки и ограничения прошивки.")
        if not process.returncode:
            raise OSError("Android сообщил об ошибке выполнения команды.")
        raise OSError(f"{program} завершился с кодом {process.returncode}.")
    if len(process.stdout) > limit:
        raise ValueError(f"{program} вернул слишком большой ответ. Уточните запрос.")
    return process.stdout.decode("utf-8", "replace")


def list_adb():
    return parse_adb(_invoke("adb.exe", ("devices", "-l")))


def target(device, *, states=("device",)):
    """Prefer a connection id; it expires on reconnect. Older adb only offers serials."""
    if not device or device.state not in states or not SERIAL.fullmatch(device.serial):
        raise ValueError("Подтвердите отладку по USB на телефоне и обновите список.")
    if device.transport:
        if not re.fullmatch(r"[1-9][0-9]{0,9}", device.transport):
            raise ValueError("Некорректное подключение ADB. Повторите поиск.")
        return "-t", device.transport
    return "-s", device.serial


def present(device):
    target(device)
    if not any(d.serial == device.serial and d.state == "device" and
               (not device.transport or d.transport == device.transport) and
               (not device.model or not d.model or d.model == device.model) for d in list_adb()):
        raise ValueError("Устройство отключено, подключение изменилось или разрешение отозвано. Повторите поиск.")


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
    except (OSError, ValueError) as exc:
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


def _capacity(size, used, avail, rounding=0):
    # Reserved blocks can make used + available smaller than total.
    if (0 < size <= 2**56 and 0 <= used <= size and 0 <= avail <= size
            and used + avail <= size + rounding):
        return used, size, avail


def _bytes(text, unit):
    m = re.fullmatch(r"([0-9]{1,15})(?:[.,]([0-9]{1,3}))?([KMGTPE]?)(?:i?B)?", text, re.I)
    if not m:
        return None
    integral, fraction, suffix = m.groups()
    if suffix:
        unit = 1024 ** ("KMGTPE".index(suffix.upper()) + 1)
    elif text.upper().endswith("B"):
        unit = 1
    elif fraction:
        return None
    digits = fraction or ""
    return int(integral + digits) * unit // (10 ** len(digits))


def storage_info(raw):
    """Return bytes used, total, available. Never infer /data from another volume."""
    unit = 1024
    for line in raw.splitlines():
        fields = line.strip().split()
        if not fields:
            continue
        if fields[0].lower() == "filesystem" and len(fields) > 1:
            heading = fields[1].lower().split("-")[0]
            unit = {"512": 512, "1m": 1024**2, "bytes": 1}.get(heading, 1024)
            continue
        # Older Android toolbox: /data: 123K total, 42K used, 81K available ...
        old = re.match(r"^/data/?:\s*(\S+) total,\s*(\S+) used,\s*(\S+) available\b", line.strip(), re.I)
        if old:
            numbers = old.groups()
        elif len(fields) == 5 and fields[0].rstrip("/") == "/data" and fields[4].isdigit():
            # Android toolbox: Filesystem Size Used Free Blksize
            numbers = fields[1:4]
        elif fields[-1].rstrip("/") == "/data":
            # Use the right-hand columns. df may wrap the device name onto a separate line.
            cells = fields[:-1]
            if cells and cells[-1] == "%":
                cells = cells[:-2]
            elif cells and re.fullmatch(r"(?:[0-9]{1,3}%|-)", cells[-1]):
                cells = cells[:-1]
            if len(cells) < 3:
                continue
            numbers = cells[-3:]
        else:
            continue
        amounts = [_bytes(value, unit) for value in numbers]
        if None not in amounts:
            value = _capacity(*amounts, rounding=unit)
            if value:
                return value
    return None


def stat_info(raw):
    """Toybox stat -f: fundamental block size, total, free and available blocks."""
    match = re.fullmatch(r"(\d{1,7}):(\d{1,15}):(\d{1,15}):(\d{1,15})", raw.strip(), re.ASCII)
    if match:
        unit, total, free, avail = map(int, match.groups())
        if 512 <= unit <= 1048576 and unit & (unit-1) == 0 and avail <= free <= total:
            return _capacity(total*unit, (total-free)*unit, avail*unit)


def diskstats_info(raw):
    # Android's Data-Free reports available, not f_bfree. Used includes any reserved space.
    m = re.search(r"(?mi)^[ \t]*Data-Free:\s*(\d{1,15})K\s*/\s*(\d{1,15})K\s+total\b", raw)
    if m:
        avail, total = (int(value) * 1024 for value in m.groups())
        return _capacity(total, total-avail, avail)


def data_usage(device, tick, df_result=""):
    """Read only filesystem counters. Do not retain the rest of the diskstats dump."""
    current = storage_info(df_result)
    if current:
        return current, "df"
    for probe in STORAGE_PROBES:
        tick()
        try:
            raw = _invoke("adb.exe", (*target(device), "shell", *probe))
        except (OSError, ValueError):
            present(device)
            continue
        current = stat_info(raw) if probe[0] == "stat" else diskstats_info(raw)
        if current:
            return current, probe[0]
    return None, ""


def _metric(pair):
    return (round(100 * pair[0] / pair[1]), f"{pretty(pair[0])} из {pretty(pair[1])}") if pair else (None, "")


def phone_time(raw):
    value = raw.strip()
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}[+-][0-9]{4}", value):
        try:
            stamp = datetime.strptime(value, "%Y-%m-%dT%H:%M:%S%z")
            return stamp.strftime("%d.%m.%Y  %H:%M:%S  %z")
        except ValueError:
            pass
    return ""


@dataclass(frozen=True)
class Report:
    title: str
    measured: str
    fields: tuple
    metrics: tuple
    storage_source: str = ""
    phone_time: str = ""

    def text(self):
        lines = ["GSMXAR Tool  /  ADB", "Отчёт на ПК    " + self.measured]
        if self.phone_time:
            lines.append("Часы Android    " + self.phone_time)
        lines.extend((self.title, ""))
        for name, percent, note in self.metrics:
            lines.append("  ·  ".join(s for s in (name, f"{percent}%" if percent is not None else "", note) if s))
        if self.storage_source == "dumpsys":
            lines.append("Для /data занятое место включает системный резерв.")
        lines.append("")
        lines.extend(f"{name}    {value}" for name, value in self.fields)
        return "\n".join(lines) + "\n"


def make_report(raw, fallback="Android"):
    values = {k: clean(raw.get(k, "")) for k in PROPS}
    values = {k: "" if v.lower().startswith(("error:", "permission denied", "getprop:")) else v
              for k, v in values.items()}
    brand, model = values["brand"], values["model"] or fallback
    screen = re.search(r"\b(\d{3,5})x(\d{3,5})\b", raw.get("screen", ""))
    storage = raw.get("usage") or storage_info(raw.get("data", ""))
    source = raw.get("source", "df" if storage else "")
    fields = (("Производитель", brand), ("Модель", model),
              ("Кодовое имя", values["device"]), ("Платформа", values["platform"]),
              ("Android", values["release"]), ("Уровень API", values["sdk"]),
              ("Архитектура", values["abi"]), ("Экран", " × ".join(screen.groups()) if screen else ""),
              ("Обновление безопасности", values["patch"]), ("Активный слот", values["slot"].lstrip("_")),
              ("Сборка", values["build"]), ("Доступно /data", pretty(storage[2]) if storage else ""))
    metrics = (("Аккумулятор", *battery_info(raw.get("battery", ""))),
               ("Занято ОЗУ", *_metric(memory_info(raw.get("memory", "")))),
               ("Занято /data", *(_metric(storage) if storage else (None, "Android не вернул объём"))))
    title = model if model.casefold().startswith(brand.casefold()) else f"{brand} {model}"
    return Report(title, datetime.now().strftime("%d.%m.%Y  %H:%M:%S"),
                  tuple((k, v or "—") for k, v in fields), metrics, source, phone_time(raw.get("clock", "")))


def diagnose(device, tick):
    tick()
    present(device)
    results = {}
    for i, (name, args) in enumerate(COMMANDS.items()):
        tick(i, len(COMMANDS))
        try:
            results[name] = _invoke("adb.exe", (*target(device), "shell", *args))
        except (OSError, ValueError) as exc:
            if isinstance(exc, TimeoutError) and name not in ("data", "clock"):
                raise
            # A restricted Android build may reject just one query.
            present(device)
        if name == "data":
            results["usage"], results["source"] = data_usage(device, tick, results.get("data", ""))
    tick()
    present(device)
    if not any(results.values()):
        raise RuntimeError("Устройство не предоставило диагностические данные.")
    tick(len(COMMANDS), len(COMMANDS))
    return make_report(results, device.title)
