"""MI Cleaner. Only catalogued system packages on a selected Xiaomi Android user.

All four package-manager views are queried from the phone. No inventory, serials
or personal data are saved. A second scan is sufficient to offer restoration.
"""
from dataclasses import dataclass
import re
from types import MappingProxyType

from . import diagnostics as adb
from .work import Interrupted


@dataclass(frozen=True)
class App:
    package: str
    name: str
    group: str
    effect: str
    can_remove: bool = True


ADVERTS = "Реклама"
USAGE = "Аналитика"
OFFERS = "Рекомендации"
EXTRAS = "Приложения"
PARTNERS = "Партнёры"
GROUPS = (ADVERTS, USAGE, OFFERS, EXTRAS, PARTNERS)
APPS = (
    App("com.miui.msa.global", "MSA", ADVERTS, "Остановит часть рекламных запросов системных приложений."),
    App("com.miui.systemAdSolution", "System Ad Solution", ADVERTS, "Отключит сервис рекламных объявлений Xiaomi."),
    App("com.miui.analytics", "Xiaomi Analytics", USAGE, "Остановит этот компонент сбора статистики использования."),
    App("com.miui.android.fashiongallery", "Карусель обоев", OFFERS, "Пропадут подборки обоев и лента экрана блокировки."),
    App("com.xiaomi.mipicks", "GetApps", OFFERS, "Пропадут магазин и его рекомендации. Обновления из GetApps прекратятся.", False),
    App("com.miui.hybrid", "Quick Apps", OFFERS, "Мини-приложения Xiaomi и ссылки на них могут перестать открываться.", False),
    App("com.miui.hybrid.accessory", "Quick Apps Service", OFFERS, "Перестанут работать дополнительные функции мини-приложений.", False),
    App("com.xiaomi.glgm", "Игры Xiaomi", OFFERS, "Станут недоступны каталог и рекомендации игр."),
    App("com.xiaomi.gamecenter", "Игровой центр", OFFERS, "В играх могут пропасть вход и сервисы игрового центра.", False),
    App("com.miui.videoplayer", "Mi Видео", EXTRAS, "Для открытия видео может понадобиться другой проигрыватель."),
    App("com.miui.player", "Mi Музыка", EXTRAS, "Для музыки может понадобиться другой проигрыватель."),
    App("com.xiaomi.midrop", "ShareMe", EXTRAS, "Передача файлов через ShareMe станет недоступна."),
    App("com.duokan.phone.remotecontroller", "Mi Пульт", EXTRAS, "Пульт для управления бытовой техникой перестанет работать."),
    App("com.mi.global.bbs", "Xiaomi Community", EXTRAS, "Приложение сообщества и его уведомления станут недоступны."),
    App("com.facebook.appmanager", "Meta App Manager", PARTNERS, "Могут прекратиться фоновые обновления приложений Meta."),
    App("com.facebook.services", "Meta Services", PARTNERS, "Могут пропасть встроенные службы приложений Meta."),
    App("com.facebook.system", "Meta App Installer", PARTNERS, "Отключится служба установки и обновления приложений Meta."),
    App("com.netflix.partner.activation", "Активация Netflix", PARTNERS, "Станет недоступна партнёрская активация сервиса."),
)
CATALOG = MappingProxyType({app.package: app for app in APPS})
ACTIVE, DISABLED, ABSENT = "active", "disabled", "absent"
STATUS = {ACTIVE: "Включено", DISABLED: "Отключено", ABSENT: "Не установлено"}
DISABLE, REMOVE, RESTORE = "disable", "remove", "restore"
ACTIONS = {DISABLE: "Отключить", REMOVE: "Убрать из профиля", RESTORE: "Восстановить"}


@dataclass(frozen=True)
class Identity:
    device: adb.Device
    manufacturer: str
    model: str
    user: int
    build: str


@dataclass(frozen=True)
class Entry:
    package: str
    state: str

    @property
    def app(self):
        return CATALOG[self.package]

    def accepts(self, action):
        if self.package not in CATALOG:
            return False
        if action == RESTORE:
            return self.state in (DISABLED, ABSENT)
        return self.state == ACTIVE and (action == DISABLE or (action == REMOVE and self.app.can_remove))


@dataclass(frozen=True)
class Snapshot:
    identity: Identity
    entries: tuple


@dataclass(frozen=True)
class Plan:
    identity: Identity
    action: str
    entries: tuple


@dataclass(frozen=True)
class Outcome:
    status: str
    completed: tuple
    message: str
    snapshot: Snapshot | None


def _read(device, *args):
    return adb._invoke("adb.exe", (*adb.target(device), "shell", *args), timeout=12).strip()


def _identity(device):
    adb.present(device)
    maker = _read(device, "getprop", "ro.product.manufacturer")
    if maker.casefold() not in ("xiaomi", "redmi", "poco"):
        raise ValueError("MI Cleaner доступен для Xiaomi, Redmi и POCO. Проверьте выбранное устройство.")
    model = _read(device, "getprop", "ro.product.model")
    build = _read(device, "getprop", "ro.build.fingerprint")
    user = _read(device, "am", "get-current-user")
    if not model or not build or not re.fullmatch(r"0|[1-9][0-9]{0,5}", user):
        raise ValueError("Не удалось определить устройство и текущий профиль Android. Повторите поиск.")
    return Identity(device, maker, adb.clean(model, 64), int(user), build)


def _packages(identity, *flags):
    # -s excludes user-installed APKs even if their package name matches the catalog.
    raw = _read(identity.device, "pm", "list", "packages", "-s", *flags, "--user", str(identity.user))
    found = set()
    for line in raw.splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r"package:([a-zA-Z][a-zA-Z0-9_.]*)", line.strip())
        if not match:
            raise ValueError("Android вернул неполный список системных приложений. Повторите сканирование.")
        package = match.group(1)
        if package in CATALOG or package == "android":
            found.add(package)
    return found


def _inventory(identity, progress):
    known = _packages(identity, "-u")
    progress(2)
    installed = _packages(identity)
    progress(3)
    enabled = _packages(identity, "-e")
    progress(4)
    disabled = _packages(identity, "-d")
    progress(5)
    if ("android" not in enabled or not installed <= known or enabled & disabled
            or enabled | disabled != installed):
        raise ValueError("Списки приложений не совпали. Повторите сканирование MI Cleaner.")
    return tuple(Entry(app.package, ACTIVE if app.package in enabled else
                       DISABLED if app.package in disabled else ABSENT)
                 for app in APPS if app.package in known)


def scan(device, tick):
    tick(0, 6)
    identity = _identity(device)
    tick(1, 6)
    entries = _inventory(identity, lambda n: tick(n, 6))
    _check_target(identity)
    tick(6, 6)
    return Snapshot(identity, entries)


def _check_target(identity):
    adb.present(identity.device)
    if _read(identity.device, "am", "get-current-user") != str(identity.user):
        raise ValueError("На телефоне сменился профиль Android. Повторите сканирование.")


def make_plan(snapshot, action, packages):
    selected = tuple(packages)
    if not selected or len(selected) != len(set(selected)) or action not in ACTIONS:
        raise ValueError("Проверьте выбранные приложения и действие.")
    entries = tuple(row for row in snapshot.entries if row.package in selected)
    if (len(entries) != len(selected) or set(selected) != {row.package for row in entries}
            or not all(row.accepts(action) for row in entries)):
        raise ValueError("Выбранные приложения не подходят для этого действия. Обновите список.")
    return Plan(snapshot.identity, action, entries)


def _operation(plan, entry):
    if not entry.accepts(plan.action):
        raise ValueError("Недопустимая операция MI Cleaner.")
    target = ("--user", str(plan.identity.user), entry.package)
    if plan.action == DISABLE:
        return ("pm", "disable-user", *target), DISABLED
    if plan.action == REMOVE:
        return ("pm", "uninstall", "-k", *target), ABSENT
    if entry.state == ABSENT:
        return ("cmd", "package", "install-existing", *target), ACTIVE
    return ("pm", "enable", *target), ACTIVE


def apply(plan, tick):
    """Stop at the first discrepancy. Never resend an unconfirmed phone mutation."""
    done = []
    current = None
    pending = ""
    try:
        if not plan.entries or plan.action not in ACTIONS:
            raise ValueError("Список действий пуст.")
        tick(0, len(plan.entries))
        device = plan.identity.device
        current = scan(device, lambda *_: tick())
        check = make_plan(current, plan.action, (e.package for e in plan.entries))
        if check != plan:
            raise ValueError("Изменились телефон, прошивка, профиль или приложения. Повторите сканирование.")
        for entry in plan.entries:
            tick(len(done), len(plan.entries))
            args, expected = _operation(plan, entry)
            if entry not in current.entries or _identity(device) != plan.identity:
                raise ValueError("Изменилось устройство или состояние пакета. Повторите сканирование.")
            tick()
            pending = entry.app.name
            current = None
            raw = adb._invoke("adb.exe", (*adb.target(device), "shell", *args), timeout=35)
            # Even a successful exit code can mask an OEM refusal. Verify the actual state.
            refused = re.search(r"(?im)^\s*(?:failure|error|exception|securityexception|java\.lang\.|permission denied)", raw)
            current = scan(device, lambda *_: None)
            if current.identity != plan.identity:
                current = None
                raise ValueError("После команды сменилось устройство или профиль Android.")
            if refused or Entry(entry.package, expected) not in current.entries:
                raise ValueError("Android не подтвердил изменение. Проверьте состояние в списке.")
            done.append(entry.package)
            pending = ""
        return Outcome("ok", tuple(done), "Изменения проверены на телефоне.", current)
    except Interrupted:
        return Outcome("cancel", tuple(done), "Остальные приложения оставлены без изменений.", current)
    except (OSError, ValueError, RuntimeError) as exc:
        hint = f"{pending} — результат не подтверждён. " if pending else ""
        return Outcome("failed", tuple(done), hint + str(exc), current)
