"""Read-only Fastboot inventory and explicit, OEM-mediated lock state changes.

The only mutations here are 'flashing unlock' and 'flashing lock'. Never edit
partitions, set OEM flags, run a script, try alternate commands or retry a write.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re
import subprocess

from . import diagnostics, trust
from .firmware import check, inspect_image, pretty
from .inspect_file import local_path

FASTBOOT_SHA = "b2d9cbff4ce9ae7eb448cfc831bafc867935f50f5be38f8f81057fd7eb3b8d86"
MUTATIONS = ("unlock", "lock")
SERIAL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,80}")
PRODUCT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}")
FIELDS = ("product", "version-bootloader", "version-baseband", "secure", "unlocked", "is-userspace",
          "current-slot", "slot-count", "snapshot-update-status", "battery-soc-ok", "battery-voltage",
          "max-download-size", "logical-block-size", "super-partition-name")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
FAIL = re.compile(r"(?im)(?:\bFAILED\b|^\s*(?:fastboot:\s*)?(?:error|failure|denied)\s*[:(]|"
                  r"\b(?:not allowed|not supported|permission denied|not permitted|unknown command|"
                  r"command rejected|operation cancel(?:l)?ed|user cancel(?:l)?ed)\b)")
OK = re.compile(r"(?im)(?:^|[ \t])OKAY(?:\s*\[[^\]\r\n]{1,36}\])?\s*$")
VALUE = re.compile(r"(?i)^(?:\(bootloader\)\s*)?([a-z0-9_.-]+)(?::([a-z0-9_.-]+))?\s*:\s*([^\r\n:]{1,96})$")
ABILITY = re.compile(r"(?i)^(?:\(bootloader\)\s*)?get_unlock_ability\s*[:=]\s*([01])\s*$")
UNKNOWN = "Нет ответа"


def _number(text, maximum=1 << 50):
    if not re.fullmatch(r"(?:[0-9]{1,18}|0[xX][0-9a-fA-F]{1,16})", text):
        return None
    n = int(text, 16 if text.lower().startswith("0x") else 10)
    return n if 0 <= n <= maximum else None


def _flag(text):
    return {"yes": True, "true": True, "1": True, "no": False, "false": False, "0": False}.get(text.lower())


def yes_no(value):
    return "Да" if value is True else "Нет" if value is False else UNKNOWN


def _lines(text):
    check(len(text) <= 1024 * 1024, "Слишком большой ответ Fastboot.")
    for raw in text.splitlines():
        if 0 < len(raw) <= 280:
            yield raw.strip()


def values(text):
    """Parse only known fields. Drop device identifiers, free-form output and log lines."""
    parsed = {}
    for line in _lines(text):
        m = VALUE.fullmatch(line)
        if not m:
            continue
        key, sub, val = m[1].lower(), m[2], m[3].strip()
        if sub:
            if key in ("partition-size", "partition-type", "is-logical") and NAME.fullmatch(sub):
                key += ":" + sub
            elif key in ("slot-successful", "slot-unbootable", "slot-retry-count") and sub.lower() in ("a", "b"):
                key += ":" + sub.lower()
            else:
                continue
        elif key not in FIELDS:
            continue
        if not val or not val.isascii() or not val.isprintable():
            continue
        if key in parsed and parsed[key].lower() != val.lower():
            parsed[key] = ""  # Conflicting values must not authorize anything.
        else:
            parsed[key] = val
    return parsed


def ability(text):
    entries = {m[1] for line in _lines(text) if (m := ABILITY.fullmatch(line))}
    return _flag(entries.pop()) if len(entries) == 1 and not FAIL.search(text) else None


@dataclass(frozen=True)
class Slot:
    name: str
    successful: bool | None
    unbootable: bool | None
    retries: int | None

    @property
    def title(self):
        if self.unbootable is True:
            return "Не загружается"
        if self.successful is True:
            return "Загрузка подтверждена"
        if self.successful is False:
            return "Загрузка не подтверждена"
        return "Статус неизвестен"

    @property
    def detail(self):
        return self.title + ("  ·  Попыток " + str(self.retries) if self.retries is not None else "")


@dataclass(frozen=True)
class Partition:
    name: str
    size: int | None
    kind: str
    logical: bool | None

    @property
    def slot(self):
        return self.name[-1].upper() if self.name.endswith(("_a", "_b")) else ""

    @property
    def capacity(self):
        return pretty(self.size) if self.size is not None else "—"


@dataclass(frozen=True)
class Snapshot:
    serial: str = field(repr=False)
    product: str
    unlocked: bool | None
    userspace: bool | None
    allowed: bool | None
    secure: bool | None
    active: str
    slots: tuple[Slot, ...]
    partitions: tuple[Partition, ...]
    version: str
    update: str
    battery_ok: bool | None
    max_download: int | None

    @property
    def state(self):
        return {True: "Разблокирован", False: "Заблокирован", None: UNKNOWN}[self.unlocked]

    @property
    def mode(self):
        return {True: "fastbootd", False: "Bootloader", None: UNKNOWN}[self.userspace]

    @property
    def permission(self):
        return {True: "Разрешено", False: "Запрещено", None: UNKNOWN}[self.allowed]

    def phrase(self, action):
        check(action in MUTATIONS and PRODUCT.fullmatch(self.product), "Не определено название устройства.")
        return action.upper() + " " + self.product

    def blocked(self, action):
        if action not in MUTATIONS:
            return "Неизвестная операция."
        if self.userspace is True:
            return "Сейчас запущен fastbootd. На вкладке Fastboot нажмите «В Bootloader» и повторите проверку."
        if self.userspace is None:
            return "Телефон не подтвердил режим Bootloader. Доступна только диагностика."
        if not self.product:
            return "Телефон не сообщил product. Смена состояния недоступна."
        if self.unlocked is None:
            return "Состояние загрузчика неизвестно. Для этой модели может потребоваться утилита производителя."
        if self.unlocked == (action == "unlock"):
            return "Загрузчик уже " + self.state.lower() + "."
        if self.battery_ok is False:
            return "Телефон сообщает о низком заряде. Зарядите аккумулятор и повторите проверку."
        if self.update and self.update not in ("none", "idle", "no", "0"):
            return "Проверьте состояние обновления Android. Дождитесь его завершения и снова проверьте телефон."
        if action == "unlock":
            if self.allowed is False:
                return "Телефон запретил разблокировку. Проверьте «Заводскую разблокировку» в Android и условия производителя."
            if self.allowed is not True:
                return "Загрузчик не подтвердил разрешение OEM. Используйте официальный способ производителя."
        if action == "lock":
            current = next((s for s in self.slots if s.name == self.active), None)
            if current and (current.unbootable is True or current.successful is False):
                return "Активный слот не подтвердил загрузку. Проверьте штатную прошивку и загрузите Android перед блокировкой."
            if len(self.slots) > 1 and not current:
                return "Не удалось подтвердить активный слот. Проверьте прошивку устройства."
        return ""

    def report(self):
        lines = ["GSMXAR Tool  /  Fastboot", "Устройство   " + (self.product or UNKNOWN),
                 "Версия загрузчика   " + (self.version or UNKNOWN), "Режим   " + self.mode,
                 "Загрузчик   " + self.state, "Разрешение OEM   " + self.permission,
                 "Secure   " + yes_no(self.secure), "Достаточно заряда   " + yes_no(self.battery_ok),
                 "Обновление Android   " + (self.update or UNKNOWN),
                 "Макс. загрузка   " + (pretty(self.max_download) if self.max_download else UNKNOWN),
                 "Активный слот   " + (self.active.upper() or "—")]
        for s in self.slots:
            lines.append(f"Слот {s.name.upper()}   {s.detail}   Непригоден для загрузки   {yes_no(s.unbootable)}")
        lines.extend(("", f"Разделы Fastboot   {len(self.partitions)}", "Раздел\tБайты\tТип\tЛогический"))
        for p in self.partitions:
            lines.append(f"{p.name}\t{p.size if p.size is not None else '—'}\t{p.kind or '—'}\t{yes_no(p.logical)}")
        # A few devices return their serial as 'product'. Do not re-publish it.
        text = "\n".join(lines)
        return re.sub(re.escape(self.serial), "[скрыто]", text, flags=re.I) if self.serial else text


def snapshot(serial, raw, allowed):
    active = raw.get("current-slot", "").lower().removeprefix("_")
    active = active if active in ("a", "b") else ""
    count = _number(raw.get("slot-count", ""), 2)
    slots = []
    for i, key in enumerate(("a", "b")):
        if i < (count or 0) or key == active or any(n.startswith("slot-") and n.endswith(":" + key) for n in raw):
            slots.append(Slot(key, _flag(raw.get("slot-successful:" + key, "")),
                              _flag(raw.get("slot-unbootable:" + key, "")),
                              _number(raw.get("slot-retry-count:" + key, ""), 99)))
    names = {v.split(":", 1)[1] for v in raw if v.startswith(("partition-size:", "partition-type:", "is-logical:"))}
    check(len(names) <= 2048, "Список разделов слишком большой.")
    parts = []
    for name in sorted(names, key=str.casefold):
        kind = raw.get("partition-type:" + name, "")
        parts.append(Partition(name, _number(raw.get("partition-size:" + name, "")),
                               kind if NAME.fullmatch(kind) else "", _flag(raw.get("is-logical:" + name, ""))))
    product = raw.get("product", "")
    if not PRODUCT.fullmatch(product) or product.casefold() in ("none", "unknown", "null", "n/a"):
        product = ""
    return Snapshot(serial, product, _flag(raw.get("unlocked", "")), _flag(raw.get("is-userspace", "")),
                    allowed, _flag(raw.get("secure", "")), active, tuple(slots), tuple(parts),
                    raw.get("version-bootloader", ""), raw.get("snapshot-update-status", "").lower(),
                    _flag(raw.get("battery-soc-ok", "")), _number(raw.get("max-download-size", "")))


def _transport():
    path, options = diagnostics.process_options("fastboot.exe")
    check(trust.sha(path) == FASTBOOT_SHA, "Проверьте комплект программы. Файл fastboot.exe изменился.")
    options["env"] = {k: v for k, v in options["env"].items() if not k.upper().startswith("FASTBOOT_")}

    def run(args, timeout):
        try:
            result = subprocess.run([path, *args], timeout=timeout, stderr=subprocess.STDOUT, **options)
        except subprocess.TimeoutExpired:
            raise TimeoutError("Fastboot не ответил вовремя. Проверьте экран телефона и подключение.") from None
        check(len(result.stdout) <= 1024 * 1024, "Fastboot вернул слишком большой ответ.")
        return result.returncode, result.stdout.decode("utf-8", "replace")
    return run


def _single(run):
    code, text = run(("devices",), 5)
    check(code == 0 and not FAIL.search(text), "Не удалось опросить Fastboot. Проверьте драйвер устройства.")
    rows = [line.strip().split() for line in text.splitlines() if line.strip()]
    check(rows, "Телефон не найден. Переведите его в Bootloader и подключите по USB.")
    check(len(rows) == 1, "Оставьте подключённым только один телефон в режиме Fastboot.")
    row = rows[0]
    check(len(row) == 2 and row[1].lower() == "fastboot" and SERIAL.fullmatch(row[0])
          and row[0].lower() not in ("unknown", "none", "null"), "Не удалось однозначно определить USB-устройство.")
    return row[0]


def probe(tick=lambda *_: None, run=None, *, expected=None):
    run = run or _transport()
    tick("Поиск телефона в Fastboot…", 0)
    serial = _single(run)
    if expected is not None:
        check(serial == expected.serial, "Подключён другой телефон. Начните проверку заново.")

    def query(*args):
        tick()
        code, text = run(("-s", serial, *args), 5)
        return text if code == 0 and not FAIL.search(text) else ""

    tick("Проверка загрузчика и разделов…", 0)
    raw = values(query("getvar", "all"))
    # Request security-relevant variables directly. Never infer unlock state
    # from 'secure', Android properties, a model name or an older GUI card.
    for field_name in ("product", "is-userspace", "unlocked"):
        reply = values(query("getvar", field_name))
        before, now = raw.get(field_name), reply.get(field_name)
        if before is not None and (not before or now and now.lower() != before.lower()):
            raise ValueError("Телефон вернул противоречивые параметры. Выполните проверку заново.")
        raw[field_name] = now or ""
    # Some bootloaders only implement individual queries, or return an
    # incomplete inventory for getvar all. Keep any reported veto in force.
    for key in ("current-slot", "slot-count", "battery-soc-ok", "snapshot-update-status",
                "version-bootloader", "secure", "max-download-size"):
        if key not in raw:
            raw[key] = values(query("getvar", key)).get(key, "")
    if raw.get("slot-count") == "2" or raw.get("current-slot") in ("a", "b", "_a", "_b"):
        tick("Чтение параметров слотов A/B…", 0)
        for slot in ("a", "b"):
            for name in ("slot-successful", "slot-unbootable", "slot-retry-count"):
                key = name + ":" + slot
                if key not in raw:
                    # Some OEMs echo only the base key. A missing status is
                    # shown as unknown and is never a successful boot.
                    text = query("getvar", key)
                    v = values(text).get(key)
                    if v is not None:
                        raw[key] = v
    tick("Проверка разрешения OEM…", 0)
    allowed = None
    if _flag(raw["is-userspace"]) is False:
        allowed = ability(query("flashing", "get_unlock_ability"))
    tick()
    check(_single(run) == serial, "Подключение изменилось. Повторите проверку.")
    return snapshot(serial, raw, allowed)


@dataclass(frozen=True)
class Approval:
    action: str
    typed: str
    backup: bool
    stock: bool = False

    def validate(self, state):
        reason = state.blocked(self.action)
        check(not reason, reason)
        check(self.backup is True, "Подтвердите резервную копию данных.")
        if self.action == "lock":
            check(self.stock is True, "Подтвердите установку неизменённой заводской прошивки.")
        check(self.typed == state.phrase(self.action), "Введите подтверждение для этого телефона.")


@dataclass(frozen=True)
class Result:
    confirmed: bool
    message: str
    current: Snapshot | None = None


def change(state, approval, tick=lambda *_: None, run=None):
    approval.validate(state)
    run = run or _transport()
    fresh = probe(tick, run, expected=state)
    check(fresh == state, "Параметры устройства изменились. Снова проверьте телефон и подтвердите операцию.")
    approval.validate(fresh)
    tick("Проверьте экран телефона. Подтвердите действие кнопками устройства.", 0)
    target = approval.action == "unlock"
    unknown = ("Состояние не подтверждено. Проверьте экран устройства и повторите диагностику после подключения. "
               "Команда повторно не отправлялась.")
    try:
        # Never pass UI strings to the executable. Exactly one sending point.
        code, text = run(("-s", fresh.serial, "flashing", "unlock" if target else "lock"), 120)
        if code != 0 or FAIL.search(text):
            return Result(False, "Fastboot сообщил об ошибке или отказе. " + unknown)
        if not OK.search(text):
            return Result(False, unknown)
        tick("Проверка результата на телефоне…", 0)
        current = probe(tick, run, expected=state)
    except (OSError, ValueError):
        return Result(False, unknown)
    if current.product != state.product or current.userspace is not False:
        return Result(False, unknown)
    if current.unlocked is not target:
        return Result(False, unknown, current)
    return Result(True, "Телефон подтвердил состояние. Загрузчик " + current.state.lower() + ".", current)


def compare_image(path, partition):
    check(isinstance(partition, Partition) and partition.size, "Размер раздела неизвестен.")
    image = inspect_image(local_path(path))
    image.verify_unchanged()
    remaining = partition.size - image.logical
    return image.sparse, image.logical, remaining
