"""Build the exact plan shown to the operator without connecting to a phone."""
from dataclasses import dataclass
from pathlib import Path

from . import catalog
from .firmware import DESTRUCTIVE, check, inspect_preloader, inspect_image, make_plan, pretty, read_scatter
from .stock import STEPS, identity


@dataclass(frozen=True)
class FirmwareSet:
    scatter: object
    paths: dict
    rows: tuple
    emi: str
    sizes: dict
    agents: tuple = ()


def inspect_set(filename, overrides=None, tick=None):
    scatter = read_scatter(filename)
    paths, sizes, rows, emi = {}, {}, [], ""
    for i, p in enumerate(scatter.entries):
        if tick:
            tick(i+1, len(scatter.entries))
        key = None
        note = p.reason
        path = (overrides or {}).get(p.name) or p.local_path(scatter.path.parent)
        risk = p.key == "preloader" or p.key in DESTRUCTIVE
        size = 0
        if note:
            status = "Защищён" if "Защищён" in note else "Недоступен"
        elif not path:
            status = "Нет файла"
            note = "Для выбора образа дважды нажмите на строку."
        else:
            try:
                image = inspect_image(path, p.size)
                if p.key == "preloader":
                    check(p.local_path(scatter.path.parent) == image.path and not image.sparse and image.encoded <= 4 << 20,
                          "Нужен оригинальный preloader из этой прошивки.")
                    inspect_preloader(image.path.read_bytes())
                    emi = str(image.path)
                key = p.name
                size = image.transfer
                paths[key] = str(image.path)
                sizes[key] = tuple(image.identity)
                status = ("BOOT1" if p.key == "preloader" else "Сотрёт данные" if risk
                          else "Sparse" if image.sparse else "Готов")
                note = f"{path}\nРазмер после распаковки   {pretty(image.logical)}"
            except (OSError, ValueError) as exc:
                status, note = "Ошибка образа", str(exc)
        tip = f"{p.name}   ·   {p.region}\n{p.offset:#x}   ·   {pretty(p.size)}\n{note}"
        rows.append((key, p.name, size or max(0, p.size), Path(path).name if path else p.filename,
                     status, p.standard and bool(key), tip, risk))
    return FirmwareSet(scatter, paths, tuple(rows), emi, sizes, catalog.package_agents(scatter))


def prepare_job(action, fw, selected, options, folder, session, tick):
    check(action in ("check", "health", "flash", "wipe"), "Неизвестная операция.")
    profile = options.get("profile")
    candidate = options.get("package_agent")
    da, auth = options.get("da", ""), options.get("auth", "")
    if candidate is not None:
        check(fw and candidate in fw.agents and not (profile or da or auth),
              "Агент и Auth должны быть из одного комплекта.")
        da, auth = candidate.paths()
    if profile:
        check(catalog.matches(profile, fw.scatter if fw else None), "Выбранный DA не соответствует прошивке.")
        if profile["auth"]:
            check(fw and fw.scatter.project, "Для комплекта с Auth требуется идентификатор проекта в Scatter.")
        da, auth = catalog.resolve(profile, folder, session, tick)
    if da:
        codes = catalog.da_codes(da)
        if fw:
            available = catalog.platform_codes(fw.scatter.platform)
            check(not available or codes.intersection(available),
                  "Таблица DA не содержит платформу " + fw.scatter.platform + ".")
    check(not auth or da, "Сначала укажите подходящий DA для этого Auth.")
    emi = fw.emi if fw and options.get("emi") else ""
    speed = options["speed"]
    check(speed in STEPS, "Неверный профиль USB.")
    spec = dict(action=action, speed=speed, da=da, auth=auth, emi=emi,
                platform=profile["platform"] if profile else fw.scatter.platform if fw else "",
                verify=bool(options.get("verify")),
                reboot=bool(options.get("reboot")), backup_dir=str(catalog.app_data() / "Boot-backups"))
    for name, limit in (("da", 128), ("auth", 8), ("emi", 4)):
        tick()
        if spec[name]:
            spec[name + "_sha"] = identity(spec[name], limit << 20)
    if action in ("health", "wipe"):
        return spec, ()
    check(fw, "Выберите Scatter.")
    scatter = fw.scatter
    check(scatter.digest == read_scatter(scatter.path).digest, "Изменился Scatter. Откройте прошивку заново.")
    check(all(n in fw.paths for n in selected), "В списке есть недоступный раздел.")
    selection = {n: fw.paths[n] for n in selected}
    plan = make_plan(scatter, selection)
    spec.update(scatter=str(scatter.path), digest=scatter.digest, selection=selection,
                stamps={p.name: list(img.identity) for p, img in plan})
    for i, (part, img) in enumerate(plan):
        check(img.identity == fw.sizes[part.name], f"Изменился {part.name}. Откройте прошивку заново.")
        tick(i, len(plan))
        if part.key == "preloader":
            check(emi, "Для восстановления BOOT1 включите инициализацию DRAM через preloader.")
            check(scatter.project, "В Scatter нет идентификатора модели для восстановления BOOT1.")
        if action == "check":
            img.verify_crc(tick)
            img.verify_unchanged()
    tick(len(plan), len(plan))
    return spec, plan
