"""Stock, authorized MTK service session. No CLI command strings or raw scatter writes.

The worker only writes to a partition after it has compared the actual GPT
against the signed-off plan. Boot media require a separate confirmation,
a durable backup and exact readback. A failure is fatal to the whole queue.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path
import re
import struct
import sys
import time
import uuid

from .firmware import (ImageError, aligned, boot_replacement, check, inspect_preloader,
                       make_plan, pretty, read_scatter)
from . import agents, catalog, preloaders

STEPS = {"safe": 512, "auto": 16384, "fast": 65536}


class UserStop(Exception):
    pass


def output(event, **details):
    print("\n@MTK3 " + json.dumps({"kind": event, **details}, ensure_ascii=True, separators=(",", ":")), flush=True)


def demand_oem(*args, **kwargs):
    raise ImageError("Телефон запросил авторизацию производителя. Нужен штатный сервис OEM.")


def check_cancelled():
    if Path("cancel.request").exists():
        raise UserStop()


def check_connect_wait(deadline):
    check_cancelled()
    check(time.monotonic() < deadline, "Устройство MediaTek не ответило за 90 с. Проверьте драйвер, кабель и режим подключения.")


def identity(path, limit):
    p = Path(path)
    check(p.is_file() and 0 < p.stat().st_size <= limit, f"Неверный размер или путь к {p.name}.")
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def validate_files(spec):
    check(spec["speed"] in STEPS, "Неверный режим USB.")
    if "emi_profile" in spec:
        preloaders.selected(spec)
    for name in ("da", "auth"):
        path = spec.get(name) or ""
        if path:
            limit = (128 if name == "da" else 8) << 20
            check(identity(path, limit) == spec.get(name + "_sha"), f"Файл {name.upper()} изменился.")
    pre = spec.get("emi")
    if pre:
        check(identity(pre, 4 << 20) == spec.get("emi_sha"), "Образ инициализации памяти изменился.")
        if spec.get("action") == "service":
            service_table(spec)
        else:
            inspect_preloader(Path(pre).read_bytes())


def service_table(spec):
    """Only this data-only path may read a memory profile in a MediaTek service job."""
    check(spec.get("action") == "service" and not spec.get("scatter") and not spec.get("boot_confirm"),
          "Профили DRAM доступны только в разделе MediaTek.")
    if "emi_profile" in spec:
        return preloaders.selected(spec)
    with Path(spec["emi"]).open("rb") as src:
        data = src.read((4 << 20)+1)
    check(hashlib.sha256(data).hexdigest() == spec.get("emi_sha"), "Прелоудер изменился.")
    return preloaders.table_bytes(data)


def validate_inputs(spec):
    check("emi_profile" not in spec and spec.get("action") != "service",
          "Для Scatter нужен заводской образ из комплекта прошивки.")
    scatter = read_scatter(spec["scatter"])
    check(scatter.digest == spec["digest"], "Scatter изменился после подтверждения.")
    validate_files(spec)
    check(re.fullmatch(r"MT[0-9]{4,5}[A-Z]?", scatter.platform), "В Scatter не указана платформа MTK.")
    check(scatter.storage in ("EMMC", "UFS"), "Не удалось определить тип памяти.")
    plan = make_plan(scatter, spec["selection"])
    for part, image in plan:
        check(list(image.identity) == spec["stamps"].get(part.name),
              f"{part.name} изменился после подтверждения.")
    pre = spec.get("emi")
    for part, image in plan:
        if part.key == "preloader":
            check(spec.get("boot_confirm") is True and pre and Path(pre).resolve() == image.path and
                  scatter.storage == "EMMC" and bool(scatter.project), "BOOT1 не подтверждён для этой прошивки.")
    return scatter, plan


class StockTransfer:
    """Combine USB requests only *inside* the DA's own frame, never retry uncertain writes."""
    def __init__(self, endpoint, speed, progress, stop):
        self.endpoint = endpoint
        self.limit = STEPS[speed]
        self.progress, self.stop = progress, stop

    def send(self, data):
        view = memoryview(data)
        for start in range(0, len(view), self.limit):
            chunk = view[start:start+self.limit]
            # pyusb takes a contiguous bytes-like object and owns packetization.
            done = self.endpoint.write(chunk.tobytes())
            if done != len(chunk):
                raise OSError(f"USB передал {done} из {len(chunk)} байт. Повтор исключён.")

    def acknowledged(self, size):
        self.progress(size)
        # Cancel only at a packet acknowledgement, never halfway through a frame.
        self.stop()


def detect():
    """Short identification. Do not initialize memory or upload an agent."""
    from mtkclient.config.mtk_config import MtkConfig
    from mtkclient.config.brom_config import hwconfig
    from mtkclient.Library.mtk_class import Mtk
    from mtkclient.Library.Partitions.gpt import GptSettings

    cfg = MtkConfig(loglevel=logging.ERROR, gui=None, guiprogress=None)
    cfg.gpt_settings = GptSettings(0, 0, 0)
    cfg.stock, cfg.generatekeys, cfg.internal_flash = True, False, False
    cfg.loader = cfg.auth = None
    mtk = Mtk(config=cfg, loglevel=logging.ERROR)
    deadline = time.monotonic() + 90
    cfg.check_connect_wait = lambda: check_connect_wait(deadline)
    try:
        check_cancelled()
        output("waiting")
        check(mtk.port.handshake(), "Нет ответа MediaTek. Проверьте драйвер, кабель и подключите телефон заново.")
        check_cancelled()
        try:
            hw, _ = mtk.preloader.get_hwcode()
        except (IndexError, TypeError, ValueError, struct.error) as exc:
            raise ImageError("Телефон вернул неполный код чипа. Подключите устройство заново.") from exc
        chip = hwconfig.get(hw)
        check(chip and chip.name, f"Неизвестный контроллер MediaTek ({hw:#x}).")
        check_cancelled()
        output("detected", name=chip.name, hw=hex(hw))
    finally:
        mtk.port.close()


def verify_chip(cfg, spec):
    chips = agents.platforms(cfg.chipconfig.name or "")
    if spec.get("platform"):
        check(spec["platform"] in chips, "Профиль DA не соответствует платформе устройства.")
    if spec.get("da"):
        check(cfg.chipconfig.dacode in catalog.da_codes(spec["da"]),
              "Агент не содержит код подключённого чипа. Проверьте модель и ревизию.")
    if "emi_profile" in spec:
        preloaders.verify_platform(preloaders.lookup(spec["emi_profile"]), set(chips))
    return chips


def connect(scatter, spec):
    from mtkclient.config.mtk_config import MtkConfig
    from mtkclient.config.brom_config import DAmodes
    from mtkclient.Library.mtk_class import Mtk
    from mtkclient.Library.Partitions.gpt import GptSettings

    cfg = MtkConfig(loglevel=logging.INFO, gui=None, guiprogress=None)
    cfg.gpt_settings = GptSettings(0, 0, 0)
    cfg.stock = True
    cfg.generatekeys = False
    cfg.internal_flash = False
    cfg.loader, cfg.auth = spec.get("da") or None, spec.get("auth") or None
    cfg.preloader_filename = spec.get("emi") or None
    memory = None
    if "emi_profile" in spec or (spec.get("action") == "service" and cfg.preloader_filename):
        check(scatter is None, "Каталог DRAM не используется для Scatter.")
        memory = service_table(spec)
        cfg.preloader_filename = None
        cfg.preloader = memory
    elif cfg.preloader_filename:
        cfg.preloader = Path(cfg.preloader_filename).read_bytes()
    mtk = Mtk(config=cfg, loglevel=logging.INFO)
    mtk.preloader.handle_sla = demand_oem
    send_auth = mtk.preloader.send_auth

    def required_auth(data):
        verify_chip(cfg, spec)
        check(spec.get("auth_sha") and hashlib.sha256(data).hexdigest() == spec["auth_sha"],
              "Файл Auth изменился после проверки.")
        if not send_auth(data):
            raise ImageError("Устройство не подтвердило Auth. Проверьте комплект DA/Auth.")
        return True

    mtk.preloader.send_auth = required_auth
    deadline = time.monotonic() + 90
    cfg.check_connect_wait = lambda: check_connect_wait(deadline)
    check_cancelled()
    output("waiting")
    check(mtk.preloader.init(directory=os.getcwd()) and cfg.target_config is not None, "Не удалось определить устройство.")
    cfg.check_connect_wait = check_cancelled
    check_cancelled()
    check(cfg.chipconfig.name, "Неизвестный контроллер MediaTek.")
    platforms = verify_chip(cfg, spec)
    output("device", name=cfg.chipconfig.name, hw=hex(cfg.hwcode))
    if scatter:
        check(scatter.platform in platforms, f"У телефона {cfg.chipconfig.name}, в Scatter {scatter.platform}.")
    if cfg.target_config.get("sla"):
        demand_oem()
    if cfg.target_config.get("daa") and cfg.is_brom and not cfg.auth:
        raise ImageError("Устройство требует оригинальный Auth производителя.")
    check_cancelled()
    if spec.get("da"):
        check(identity(spec["da"], 128 << 20) == spec["da_sha"], "DA изменился за время ожидания.")
    title = agents.bind_hardware(cfg, mtk, spec, platforms)
    loader = mtk.daloader
    loader.patch = False
    check(loader.daconfig.setup() is not None, "Для этой ревизии чипа нет подходящего DA.")
    if spec.get("agent_mode"):
        name = Path(loader.daconfig.loader).name
        output("agent", name=name, title=title or name, mode=spec["agent_mode"])
    loader.daconfig.extract_emi(cfg.preloader)
    loader.set_da()
    if memory is not None:
        check(loader.flashmode == DAmodes.XFLASH,
              "Выбранный профиль DRAM поддерживается только в XFlash. Проверьте штатный комплект производителя.")
        check(loader.daconfig.emi == memory, "Не удалось передать выбранную таблицу DRAM агенту.")
    check(loader.flashmode in (DAmodes.XFLASH, DAmodes.XML), "Нужен заводской инструмент для этого поколения DA.")
    check(not loader.patch and cfg.stock, "Этот комплект нельзя использовать в штатном режиме.")
    loader.da.handle_sla = demand_oem
    if loader.flashmode == DAmodes.XML:
        stock_status = loader.da.check_sla

        def check_status():
            status = stock_status()
            if status is not False:
                demand_oem()
            return status
        loader.da.check_sla = check_status
    check_cancelled()
    check(loader.da.upload_da(), "DA не запущен. Проверьте ревизию, Auth и образ для DRAM.")
    check_cancelled()
    check(not loader.patch and cfg.stock, "Нештатная сессия DA. Запись запрещена.")
    mtk.port.cdc.pro_stock_strict = True
    actual = loader.daconfig.storage.flashtype.upper()
    check(actual in ("EMMC", "UFS"), "Неподдерживаемый тип накопителя.")
    if scatter:
        check(scatter.storage == actual, f"В телефоне {actual}, в прошивке {scatter.storage}.")
    name = Path(loader.daconfig.loader).name
    output("connected", storage=actual, agent=name,
           protocol="XFlash" if loader.flashmode == DAmodes.XFLASH else "XML")
    return Device(mtk, spec["speed"], loader.flashmode == DAmodes.XFLASH)


class Device:
    def __init__(self, mtk, speed, xflash):
        self.mtk, self.speed, self.xflash = mtk, speed, xflash
        self.loader = mtk.daloader
        self.storage = self.loader.daconfig.storage
        self.sector = mtk.config.pagesize
        check(self.sector in (512, 4096), "Неизвестный размер сектора.")

    def layout(self):
        from .gpt import layout
        return layout(self.read,self.sector,self.user_size())

    def boot_size(self):
        check(self.storage.flashtype == "emmc" and self.sector == 512, "Для восстановления требуется eMMC.")
        return self.storage.emmc.boot1_size

    def user_size(self):
        if self.storage.flashtype == "emmc":
            return self.storage.emmc.user_size
        if self.storage.flashtype == "ufs":
            return self.storage.ufs.lu0_size if self.xflash else self.storage.ufs.lu2_size
        return 0

    def read(self, area, address, length):
        blob = self.loader.readflash(addr=address, length=length, filename="", parttype=area, display=False)
        check(isinstance(blob, (bytes, bytearray)) and len(blob) == length,
              f"Ошибка контрольного чтения {area} на {address:#x}.")
        return blob

    def write(self, area, address, block, progress, stop):
        cfg = self.mtk.config
        check(cfg.stock and not self.loader.patch, "Ожидается штатная сессия DA.")
        check(not address % self.sector and not len(block) % self.sector and len(block), "Неверная граница записи.")
        if self.xflash:
            cfg.pro_stock_transfer = StockTransfer(self.mtk.port.cdc.EP_OUT, self.speed, progress, stop)
        try:
            ok = self.loader.writeflash(addr=address, length=len(block), filename="", parttype=area,
                                        wdata=block, display=False)
        finally:
            cfg.pro_stock_transfer = None
        stop()
        check(ok is True, f"DA не подтвердил запись {area} на {address:#x}.")
        if not self.xflash:
            progress(len(block))

    def reboot(self):
        return self.loader.shutdown(bootmode=1)


def check_layout(device, plan):
    user = [(entry, img) for entry, img in plan if entry.key != "preloader"]
    if not user:
        return
    live = device.layout()
    check_gpt(live)
    for entry, img in user:
        check(entry.key in live, f"{entry.name} отсутствует в GPT этого телефона.")
        address, size = live[entry.key]
        check(address == entry.offset and entry.size <= size and aligned(img.logical, device.sector) <= size,
              f"{entry.name} — разметка телефона отличается от Scatter. "
              f"GPT {address:#x} / {pretty(size)}, Scatter {entry.offset:#x} / {pretty(entry.size)}.")
        check(all(span.start % device.sector == 0 and (not img.sparse or span.length % device.sector == 0)
                  for span in img.spans), f"{entry.name} не выровнен для сектора {device.sector} Б.")


def prepare_boot(device, plan, backup_dir, report):
    boot = next(((p, i) for p, i in plan if p.key == "preloader"), None)
    if not boot:
        return None
    entry, image = boot
    image.verify_unchanged()
    capacity = device.boot_size()
    check(entry.size <= capacity <= (32 << 20) and capacity % 512 == 0, "Не подтверждён размер BOOT1.")
    factory = image.path.read_bytes()
    original = device.read("boot1", 0, capacity)
    start, data = boot_replacement(original, factory)
    check(start + len(data) <= entry.size, "Восстановление выходит за границы загрузочной области.")
    root = Path(backup_dir)
    root.mkdir(exist_ok=True, parents=True)
    file = root / ("boot1-" + time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:8] + ".bin")
    with file.open("xb") as f:
        f.write(original)
        f.flush()
        os.fsync(f.fileno())
    digest = hashlib.sha256(original).hexdigest()
    check(identity(file, 32 << 20) == digest, "Не удалось подтвердить резервную копию BOOT1.")
    file.with_suffix(".sha256").write_text(f"{digest}  {file.name}\n", encoding="ascii")
    report("backup", path=str(file), sha=digest)
    return start, data, original


def execute(device, plan, backup_dir, verify, reboot, report=output, stop=lambda: None, grant=None):
    check_layout(device, plan)
    stop()
    boot = prepare_boot(device, plan, backup_dir, report)
    stop()
    sizes = {p.name: (len(boot[1]) if p.key == "preloader" else img.transfer) for p, img in plan}
    total = sum(sizes.values())
    done, last, started = 0, 0.0, time.monotonic()
    report("ready", bytes=total, partitions=len(plan))
    if grant:
        grant([p.name for p, _ in plan])
        started = time.monotonic()
    for part, image in plan:
        stop()
        image.verify_unchanged()
        report("begin", name=part.name, amount=sizes[part.name])
        pos = 0
        start = time.monotonic()

        def advance(count):
            nonlocal pos, last
            pos = min(sizes[part.name], pos+count)
            now = time.monotonic()
            if now-last >= 0.14:
                last = now
                report("progress", name=part.name, done=done+pos, total=total,
                       rate=int(pos / max(now-start, 0.01)), elapsed=round(now-started, 1))

        if part.key == "preloader":
            address, data, original = boot
            # Verify the original still matches the saved backup immediately before committing.
            check(device.read("boot1", 0, len(original)) == original, "Содержимое BOOT1 изменилось.")
            device.write("boot1", address, data, advance, stop)
            current = device.read("boot1", 0, len(original))
            check(current == original[:address]+data+original[address+len(data):],
                  "Контрольное чтение BOOT1 не совпало. Резервная область BOOT2 не изменялась.")
        else:
            for offset, data in image.blocks():
                stop()
                data.extend(bytes((-len(data)) % device.sector))
                target = part.offset + offset
                check(target + len(data) <= part.offset + part.size, "Запись выходит за пределы раздела.")
                device.write("user", target, data, advance, stop)
                if verify:
                    check(device.read("user", target, len(data)) == data,
                          f"Проверка {part.name} не пройдена на смещении {offset:#x}.")
        image.verify_unchanged()
        check(pos == sizes[part.name], f"{part.name} — передано меньше байт, чем ожидалось.")
        done += pos
        report("ack", name=part.name, done=done, total=total, verified=bool(verify or part.key == "preloader"))
    stop()
    if reboot:
        check(device.reboot() is True, "Разделы записаны, команда перезагрузки не подтверждена.")
    report("complete", count=len(plan), done=done, elapsed=round(time.monotonic()-started, 2))


def request_write(names):
    """No USB write before the controller acknowledges the *live* device and exact names."""
    output("confirm", names=names)
    if sys.stdin.buffer.readline(16).strip() != b"write":
        raise UserStop()


def check_gpt(live):
    check(live, "Таблица разделов пуста.")
    ordered = []
    for key, (address, size) in live.items():
        check(address > 0 and size > 0 and address + size < 1 << 44, f"Неверный диапазон {key} в GPT.")
        ordered.append((address, address + size))
    ordered.sort()
    check(all(a[1] <= b[0] for a, b in zip(ordered, ordered[1:])), "Диапазоны в GPT пересекаются.")


def health(device, live):
    storage = device.storage
    if storage.flashtype == "emmc":
        media = storage.emmc
        sizes = [getattr(media, k, 0) for k in ("user_size", "boot1_size", "boot2_size", "rpmb_size")]
    else:
        media = storage.ufs
        sizes = [getattr(media, f"lu{i}_size", 0) for i in ((0, 1, 2) if device.xflash else (2, 0, 1))] + [0]
    life = None
    if device.xflash and storage.flashtype == "emmc":
        try:
            data = device.loader.da.get_da_stor_life_check()
            if isinstance(data, int) and 0 < data < 1 << 32:
                life = data
        except Exception:
            pass
    output("health", sizes=sizes, count=len(live), life=life)


def wipe(device, live, stop):
    keys = [k for k in ("userdata", "metadata") if k in live]
    check("userdata" in keys, "В таблице нет раздела userdata.")
    request_write(keys)
    for key in keys:
        stop()
        address, size = live[key]
        output("begin", name=key, amount=size)
        check(device.loader.formatflash(address, size, key, "user", False) is True,
              f"Очистка {key} не подтверждена.")
        output("ack", name=key, verified=False)
    output("complete", count=len(keys))


def worker(spec):
    stop = check_cancelled

    output("checking")
    action = spec.get("action", "flash")
    if action == "detect":
        check(set(spec) == {"action"}, "Лишние параметры поиска MediaTek.")
        detect()
        return
    if action == "service":
        from .operations import service
        service(spec,stop)
        return
    if action in ("health", "wipe"):
        validate_files(spec)
        stop()
        device = connect(None, spec)
        live = device.layout()
        check_gpt(live)
        stop()
        if action == "health":
            health(device, live)
        else:
            wipe(device, live, stop)
        return
    check(action == "flash", "Неизвестный режим.")
    scatter, plan = validate_inputs(spec)
    for _, img in plan:
        img.verify_crc(stop)
    stop()
    device = connect(scatter, spec)
    execute(device, plan, spec["backup_dir"], spec.get("verify") is True, spec.get("reboot") is True,
            stop=stop, grant=request_write)


def run_worker():
    try:
        # A windowed PyInstaller build can expose None even when its parent
        # provided QProcess pipes. The worker must not lose final acknowledgements.
        from .worker_io import connect_pipes
        connect_pipes()
        line = sys.stdin.buffer.readline((2 << 20) + 1)
        check(0 < len(line) <= 2 << 20, "Пустой или слишком большой план.")
        worker(json.loads(line))
        return 0
    except UserStop:
        output("cancelled")
        return 130
    except (Exception, SystemExit) as exc:
        if Path("cancel.request").exists():
            output("cancelled")
            return 130
        message = str(exc) if not isinstance(exc, SystemExit) else "DA закрыл сессию до завершения записи."
        output("error", reason=(message or type(exc).__name__)[:360])
        return 2
