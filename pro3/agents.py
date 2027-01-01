"""Shared MediaTek and SP Flash Tool agent selection. No USB or GUI dependencies."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re

from . import catalog, trust
from .firmware import check


def platforms(name):
    """Preserve the device's list of aliases without treating them as model names."""
    return tuple(dict.fromkeys(p for item in name.split("/")
                               if re.fullmatch(r"MT[0-9]{4,5}[A-Z]?", p := item.strip().split(" ")[0].upper())))


@dataclass(frozen=True)
class Hint:
    platform: str = ""
    project: str = ""
    source: str = ""

    @classmethod
    def from_scatter(cls, sc):
        return cls(sc.platform, sc.project or "", "Scatter") if sc else cls()

    @classmethod
    def from_memory(cls, profile):
        return cls(profile.chip, profile.code or profile.project, "DRAM") if profile else cls()


@dataclass(frozen=True)
class Match:
    profile: dict | None
    scope: str
    candidates: tuple = ()
    reason: str = ""

    @property
    def label(self):
        if not self.profile:
            return self.reason or "При подключении"
        p = self.profile
        return p["model"] if self.scope == "project" else p["platform"]

    def require(self):
        check(self.scope not in ("ambiguous", "conflict", "missing"), self.reason)
        return self.profile


def same_files(p):
    return p["da"]["sha256"], p["auth"]["sha256"] if p["auth"] else ""


def recommend(models, hint=Hint(), hardware=()):
    """Exact known project first. Otherwise only use a shared platform agent.

    An alias of the SoC cannot identify a retail handset. Several shortcuts are
    harmless if they point to the exact same bytes. Different DA/Auth pairs
    must never be ranked by list order or by a partial name.
    """
    if hardware and hint.platform and hint.platform not in hardware:
        return Match(None, "conflict", (), f"Чип устройства не совпадает с {hint.source or 'профилем'} ({hint.platform}).")
    chips = (hint.platform,) if hint.platform else tuple(hardware)
    project = hint.project.strip().casefold()
    rows = [p for p in models if not chips or p["platform"] in chips]
    exact = [p for p in rows if project and any(project == v.casefold() for v in p["projects"])]
    if not chips and not exact:
        return Match(None, "pending")
    pool = exact or [p for p in rows if not p["projects"] and
                     (p["id"] == p["platform"].lower() or not p["bundled"])]
    if not pool:
        if rows:
            return Match(None, "ambiguous", tuple(rows), "Уточните модель и выберите DA вручную.")
        return Match(None, "missing", (), "Для этого чипа нет профиля. Выберите DA вручную.")
    ambiguous = (len({same_files(p) for p in (exact or rows)}) > 1 or
                 (not chips and len({p["platform"] for p in pool}) > 1))
    if ambiguous:
        return Match(None, "ambiguous", tuple(exact or rows), "Есть разные комплекты DA. Уточните модель и выберите вручную.")
    # Network-only packages require a project or a deliberate manual choice.
    if not exact and any(p["auth"] or not p["bundled"] for p in pool):
        return Match(None, "ambiguous", tuple(pool), "Нужен точный проект. Выберите DA вручную.")
    pool.sort(key=lambda p: (chips.index(p["platform"]) if chips else 0, not p["tested"], p["id"]))
    return Match(pool[0], "project" if exact else "chip", tuple(pool))


def selected_options(selection, models, hint, manual_da="", manual_auth=""):
    """Build an immutable-in-practice selection before the background job starts.

    Never bind an upcoming operation to an earlier phone. An empty hint is
    resolved after the next device handshake by the stock worker.
    """
    auto = selection == "auto"
    match = recommend(models, hint) if auto else None
    profile = match.require() if auto else selection if isinstance(selection, dict) else None
    candidate = selection if isinstance(selection, catalog.PackageAgent) else None
    check(auto or profile or candidate or selection in ("manual", "universal"),
          "Выберите агент заново. Каталог изменился.")
    if selection == "manual":
        check(manual_da, "Выберите свой DA.")
    if profile:
        check(not hint.platform or profile["platform"] == hint.platform,
              "Платформа выбранного DA отличается от прошивки или профиля памяти.")
        if profile["projects"] and hint.project:
            check(hint.project.casefold() in {v.casefold() for v in profile["projects"]},
                  "Профиль DA относится к другому проекту.")
        if profile["auth"]:
            check(hint.project and hint.project.casefold() in {v.casefold() for v in profile["projects"]},
                  "Для пары DA и Auth выберите точный проект в Scatter или каталоге DRAM.")
    blocked, allowed = (), {}
    if auto and not profile:
        # A newer signed directory can mark a previously generic chip as
        # model-specific. Never let the offline worker silently override that.
        current = {c: recommend(models, Hint(c)).profile for c in {p["platform"] for p in models}}
        blocked = tuple(sorted(c for c, p in current.items() if not p))
        allowed = {c: p["da"]["sha256"] for c, p in current.items() if p}
        check(allowed or blocked, "Нет подписанного каталога. Обновите список или выберите DA вручную.")
    return dict(profile=profile, package_agent=candidate, da=manual_da if selection == "manual" else "",
                auth=manual_auth if selection == "manual" else "", agent_mode="auto" if auto else "profile"
                if profile else "package" if candidate else selection, blocked_chips=blocked,
                allowed_agents=allowed, scope=match.scope if match else "", hint=hint)


def prepare_agent(options, folder, session, tick, *, packages=(), package_platform=""):
    from .stock import identity

    profile, candidate = options.get("profile"), options.get("package_agent")
    hint = options.get("hint", Hint())
    da, auth = options.get("da", ""), options.get("auth", "")
    mode = options.get("agent_mode", "profile" if profile else "package" if candidate else
                       "manual" if da else "universal")
    platform = hint.platform
    check(sum(map(bool, (profile, candidate, da or auth))) <= 1, "Используйте DA и Auth из одного комплекта.")
    tick()
    if candidate is not None:
        check(candidate in packages and package_platform, "Файлы из прошивки изменились. Откройте Scatter заново.")
        check(not platform or platform == package_platform, "DA из пакета относится к другой платформе.")
        platform = package_platform
        da, auth = candidate.paths()
    elif profile:
        check(not platform or platform == profile["platform"], "Агент не соответствует платформе.")
        if profile["auth"]:
            check(hint.project and hint.project.casefold() in {v.casefold() for v in profile["projects"]},
                  "Для комплекта с Auth требуется точное совпадение проекта.")
        platform = profile["platform"]
        da, auth = catalog.resolve(profile, folder, session, tick)
    check(not auth or da, "Сначала укажите подходящий DA для этого Auth.")
    check(da or mode in ("auto", "universal"), "Укажите агент загрузки.")
    spec = dict(da=da, auth=auth, platform=platform, agent_mode=mode,
                blocked_chips=options.get("blocked_chips", ()),
                agent_title=(profile["model"] if profile and options.get("scope") != "chip" else
                             platform if profile else Path(da).name if da else ""))
    if options.get("allowed_agents"):
        spec["allowed_agents"] = options["allowed_agents"]
    if da:
        codes = catalog.da_codes(da)
        if platform:
            available = catalog.platform_codes(platform)
            check(not available or codes.intersection(available),
                  "Таблица DA не содержит платформу " + platform + ".")
    for name, limit in (("da", 128), ("auth", 8)):
        tick()
        if spec[name]:
            digest = identity(spec[name], limit << 20)
            if profile:
                check(profile[name]["sha256"] == digest, f"Файл {name.upper()} изменился после загрузки.")
            if candidate:
                check(digest == (candidate.digest if name == "da" else candidate.auth_digest),
                      "Комплект из папки прошивки изменился.")
            spec[name + "_sha"] = digest
    return spec


def bind_hardware(cfg, mtk, spec, chips):
    """Bind the exact file to the already connected transport, before DA setup."""
    if spec.get("agent_mode") != "auto" or spec.get("da"):
        return spec.get("agent_title", "")
    check(chips, "Не удалось определить платформу. Выберите DA вручную.")
    check(not set(chips).intersection(spec.get("blocked_chips", ())),
          "Нужен точный проект. Выберите подходящий DA вручную.")
    match = recommend(catalog.local(), hardware=chips)
    profile = match.require()
    check(profile and profile["bundled"] and not profile["auth"], "Выберите точную модель и её комплект DA.")
    if "allowed_agents" in spec:
        current = {spec["allowed_agents"][c] for c in chips if c in spec["allowed_agents"]}
        check(current == {profile["da"]["sha256"]},
              "Актуальный каталог отличается от встроенного. Выберите DA по модели вручную.")
    # No network or untrusted package discovery while holding a USB session.
    agent = catalog.resources() / "mtkclient" / "Loader" / profile["bundled"]
    trust.validate_file(agent, profile["da"])
    check(cfg.chipconfig.dacode in catalog.da_codes(agent), "В агенте нет кода подключённого чипа.")
    from mtkclient.Library.DA.daconfig import DAconfig
    cfg.loader = mtk.loader = str(agent)
    mtk.daloader.daconfig = DAconfig(mtk=mtk, loader=cfg.loader, preloader=cfg.preloader)
    return " / ".join(chips) + "   ·   " + agent.name
