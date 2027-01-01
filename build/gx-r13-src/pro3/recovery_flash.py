"""A reviewed, single-package operation bound to one observed ADB connection."""
from __future__ import annotations

from dataclasses import dataclass
import re
import secrets

from . import diagnostics as adb
from . import recovery as rc
from . import recovery_io as io
from . import recovery_zip as archive
from .firmware import pretty
from .work import Interrupted

SIDE, INSTALL, COPY = "sideload", "twrp_install", "zip_push"
METHODS = {SIDE: "ADB Sideload", INSTALL: "Установка через TWRP", COPY: "Только копирование"}
BUTTONS = {SIDE: "Установить ZIP", INSTALL: "Установить ZIP", COPY: "Копировать ZIP"}
SPACE_MARGIN = 16 << 20


@dataclass(frozen=True)
class Plan:
    package: archive.Package
    profile: rc.Profile
    method: str
    folder: str
    token: str
    available: int | None

    @property
    def device(self):
        return self.profile.device

    @property
    def directory(self):
        return self.folder + "/GSMXAR-" + self.token

    @property
    def remote(self):
        # ADB's remote shell does not preserve argv boundaries. Keep paths single, safe words.
        name = self.package.path.name
        if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,135}\.[zZ][iI][pP]", name):
            name = "update-" + self.package.sha256[:12] + ".zip"
        return self.directory + "/" + name


@dataclass(frozen=True)
class Result:
    message: str
    tone: str = "ok"


def space(text):
    """Use only the volume requested with df -k. Never push to a ramdisk mount stub."""
    for line in text.splitlines()[::-1]:
        fields = line.split()
        if len(fields) < 5 or not fields[-1].startswith("/"):
            continue
        if fields[-1] in ("/", "/tmp", "/sbin") or fields[0] in ("tmpfs", "rootfs", "ramfs"):
            break
        if not re.fullmatch(r"\d{1,3}%", fields[-2]):
            continue
        cells = fields[-5:-2]
        if all(re.fullmatch(r"[0-9]{1,16}", cell) for cell in cells):
            total, used, available = map(int, cells)
            if total > 0 and used <= total and available <= total:
                return available * 1024
    raise ValueError("Хранилище недоступно. Проверьте монтирование и разблокировку памяти на телефоне или используйте Sideload.")


def _storage(device, folder, size):
    try:
        free = space(rc._shell(device, "df", "-k", folder))
    except OSError as exc:
        raise ValueError("Не удалось прочитать объём " + folder + ". Выберите смонтированную папку или Sideload.") from exc
    if free < size + SPACE_MARGIN:
        raise ValueError(f"В {folder} доступно {pretty(free)}. Для копии с запасом нужно {pretty(size + SPACE_MARGIN)}.")
    return free


def _validate(package, device, method, folder):
    destinations = ("",) if method == SIDE else rc.FOLDERS
    if method not in METHODS or folder not in destinations:
        raise ValueError("Выберите способ передачи и папку из списка.")
    rc.target(device, ("sideload",) if method == SIDE else rc.READ)
    if method != COPY and not package.installable:
        raise ValueError("Установщик ZIP не найден. Доступно только копирование.")
    if not package.unchanged():
        raise ValueError(archive.CHANGED)


def _match(package, profile, method):
    if method != SIDE:
        if not profile.recovery:
            raise ValueError("Для копирования ZIP нужен обычный режим рекавери с доступом ADB.")
        if method == INSTALL and not profile.cli:
            raise ValueError("Команда twrp не найдена. Выберите Sideload или скопируйте ZIP для ручной установки.")
    if method != COPY and package.targets and known_code(profile):
        if profile.codename.casefold() not in {v.casefold() for v in package.targets}:
            raise ValueError(f"ZIP предназначен для {', '.join(package.targets)[:120]}. "
                             f"Телефон сообщает {profile.codename}. Установка остановлена.")


def known_code(profile):
    return profile.codename.casefold() not in ("", "unknown", "generic", "recovery", "sideload", "android")


def prepare(package, device, method, folder, tick):
    """The review step only queries the target. No directories, transfers or installs."""
    _validate(package, device, method, folder)
    profile = rc.probe(device, tick)
    _match(package, profile, method)
    tick()
    free = None if method == SIDE else _storage(device, folder, package.size)
    rc.current(device)
    return Plan(package, profile, method, folder, secrets.token_hex(5), free)


def _remote_hash(plan, control, tick):
    tick("phase", "Сверяем SHA-256 копии на телефоне…")
    for program in (("sha256sum",), ("toybox", "sha256sum"), ("busybox", "sha256sum")):
        control.check()
        args = rc.current(plan.device, rc.READ)
        result = io.stream((*args, "shell", *program, plan.remote), control, tick, echo=False)
        if result.code or result.error:
            continue
        match = re.fullmatch(r"([0-9a-fA-F]{64})\s+\*?(\S+)", result.text.strip())
        if match and match[2] == plan.remote:
            if match[1].lower() != plan.package.sha256:
                raise ValueError("SHA-256 копии отличается. Не устанавливайте этот файл. Установка не запускалась.")
            tick("line", "SHA-256 на ПК и телефоне совпадают.")
            return True
    return False


def _failure_hint(reply):
    """Hints concern the observed error only. Never suggest an unverified retry."""
    text = (reply.error + "\n" + reply.text).casefold()
    if "e3004:" in text or "assert failed" in text or "this package is for" in text:
        return "Проверьте кодовое имя, модель телефона и требования пакета к исходной сборке."
    if "no space left" in text or "not enough space" in text:
        return "Не хватает места. Проверьте свободную память и раздел, указанный в журнале."
    if "failed to mount" in text or "unable to mount" in text:
        return "Проверьте, доступен ли указанный раздел в меню монтирования рекавери."
    if "signature verification failed" in text or "zip file is corrupt" in text or "invalid zip file" in text:
        return "Загрузите совместимый пакет из доверенного источника и сверьте SHA-256."
    return ""


def _sideload(plan, prefix, control, tick):
    tick("phase", "ADB Sideload · Оценка передачи, не процент установки")
    reply = io.stream((*prefix, "sideload", str(plan.package.path)), control, tick)
    if re.search(r"(?i)failed to read command|connection reset|unexpected eof|device offline|device disconnected",
                 reply.error + "\n" + reply.text):
        raise io.Uncertain("Связь с Sideload завершилась без подтверждения. Сверьте результат на телефоне до повтора.")
    if reply.code or reply.error:
        tip = _failure_hint(reply) or "Сверьте экран рекавери и журнал перед повтором."
        raise ValueError(f"ADB Sideload завершился с ошибкой (код {reply.code}). {tip}")
    if not re.search(r"(?im)^\s*Total xfer:\s*[\d.,]+x", reply.text):
        raise io.Uncertain("ADB закончил работу без сводки передачи. Проверьте результат установки на телефоне.")
    return Result("ZIP передан через Sideload. Проверьте итог установки на экране рекавери.")


def _push(plan, prefix, control, tick):
    tick("phase", "Создаём отдельную папку на телефоне…")
    note = adb._invoke("adb.exe", (*prefix, "shell", "mkdir", plan.directory))
    if note.strip():
        raise ValueError("Не удалось создать отдельную папку. Проверьте доступ к памяти телефона.")
    args = rc.current(plan.device, rc.READ)
    tick("line", "Путь на телефоне   " + plan.remote)
    tick("phase", "Копируем ZIP на телефон…")
    result = io.stream((*args, "push", "-Z", str(plan.package.path), plan.remote), control, tick)
    if result.code or result.error:
        tip = _failure_hint(result)
        raise ValueError(("Копирование ZIP не завершено. На телефоне могла остаться неполная копия. "
                          "Установка не запускалась. " + tip).strip())
    if not _remote_hash(plan, control, tick):
        if plan.method == COPY:
            return Result("ADB завершил копирование. SHA-256 на телефоне недоступен. Проверьте ZIP вручную.", "warn")
        raise ValueError("Не удалось проверить SHA-256 на телефоне. Копия оставлена в памяти. Установка не запускалась.")
    if plan.method == COPY:
        return Result("Копия проверена по SHA-256. Установка не запускалась.")
    control.check()
    prefix = rc.current(plan.device, rc.READ)
    tick("phase", "TWRP устанавливает ZIP. Не отключайте кабель.")
    reply = io.stream((*prefix, "shell", "twrp", "install", plan.remote), control, tick)
    if reply.code or reply.error:
        tip = _failure_hint(reply) or "Проверьте экран телефона и recovery.log."
        raise ValueError(f"TWRP сообщил об ошибке (код ADB {reply.code}). {tip}")
    # Some TWRP shells return zero even when the installer failed. Exit alone is insufficient.
    if not re.search(r"(?im)^(?:install(?:ation)? (?:complete|successful)|zip installed successfully)\b", reply.text):
        raise io.Uncertain("Команда TWRP завершилась. Успех установки не подтверждён. Сверьте экран и recovery.log.")
    return Result("TWRP сообщил о завершении установки. Сверьте результат на телефоне.")


def execute(plan, control, tick, *, confirmed=False, expected="", wipe_confirmed=False):
    if not confirmed:
        raise ValueError("Подтвердите выбранный ZIP и устройство.")
    package, device, method = plan.package, plan.device, plan.method
    if package.wipe and method != COPY and not wipe_confirmed:
        raise ValueError("Пакет запрашивает очистку данных. Требуется отдельное подтверждение.")
    if not re.fullmatch(r"[0-9a-f]{10}", plan.token):
        raise ValueError("Составьте план заново.")
    _validate(package, device, method, plan.folder)
    package.compare(expected)
    _match(package, plan.profile, method)
    control.check()
    rc.current(device)
    tick("phase", "Повторно сверяем SHA-256 исходного ZIP…")
    last = -1

    def checked(done=0, total=0):
        nonlocal last
        control.check()
        if total and (percent := done*100//total) != last:
            tick("percent", percent)
            last = percent

    with archive.verified(package, checked):
        tick("phase", "Сверяем подключение и режим телефона…")
        now = rc.probe(device, checked)
        _match(package, now, method)
        if (now.codename, now.model, now.slot, now.twrp, now.fox) != (
                plan.profile.codename, plan.profile.model, plan.profile.slot, plan.profile.twrp, plan.profile.fox):
            raise ValueError("Изменились сведения об устройстве. Проверьте телефон и выберите ZIP заново.")
        if method != SIDE:
            _storage(device, plan.folder, package.size)
        prefix = rc.current(device)
        if not package.unchanged():
            raise ValueError(archive.CHANGED)
        control.arm()
        try:
            if method == SIDE:
                return _sideload(plan, prefix, control, tick)
            return _push(plan, prefix, control, tick)
        except (OSError, Interrupted) as exc:
            raise io.Uncertain("Связь ADB прервана. Сверьте результат на телефоне. Автоповтора нет.") from exc
