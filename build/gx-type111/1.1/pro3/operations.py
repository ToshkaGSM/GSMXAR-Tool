"""Named maintenance operations for a normal, authorized MediaTek session."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import time
import uuid

from . import stock, trust
from .firmware import BUF, NAME, PROTECTED, Partition, check, inspect_image, pretty

CALIBRATION = ("nvram", "nvdata", "nvcfg", "proinfo", "protect_f", "protect_s", "protect1", "protect2")
ACTIONS = ("layout", "read", "write", "erase", "dump", "reboot", "nv_backup", "nv_restore")
DATA_AREAS = {"userdata", "data", "cache", "metadata"}


def named(keys, live):
    check(type(keys) is list and 0 < len(keys) <= 8 and all(type(k) is str and NAME.fullmatch(k) for k in keys),
          "Укажите названия разделов.")
    check(len(set(keys)) == len(keys), "Раздел выбран дважды.")
    for key in keys:
        check(key in live, f"Раздел {key} отсутствует в GPT этого телефона.")
    return keys


def _binding(device):
    cfg = device.mtk.config
    media = getattr(device.storage, device.storage.flashtype)
    cid = getattr(media, "cid", None) or getattr(cfg, "meid", None)
    if type(cid) is str:
        cid = cid.encode("ascii")
    check(isinstance(cid, (bytes, bytearray)) and len(cid) >= 8 and len(set(cid)) > 1,
          "Нет идентификатора для привязки копии к устройству. Операция с NV отменена.")
    return hashlib.sha256(b"MTKClientPro same device:\0" + str(cfg.hwcode).encode() + b":" + bytes(cid)).hexdigest()


def read_to(device, address, size, path, stop, update):
    """Stream into a new partial file, then publish only a complete read."""
    path = Path(path)
    check(path.is_absolute() and path.parent.is_dir(), "Папка для резервной копии не найдена.")
    check(not path.exists() and not path.is_symlink(), f"Файл {path.name} уже существует. Выберите новое имя.")
    check(shutil.disk_usage(path.parent).free > size + (16 << 20), f"Требуется {pretty(size)} свободного места.")
    tmp = path.with_name(f".mtk-read-{uuid.uuid4().hex}.partial")
    digest = hashlib.sha256()
    pos = 0
    started, last = time.monotonic(), 0.0
    try:
        with tmp.open("xb") as stream:
            while pos < size:
                stop()
                amount = min(BUF, size-pos)
                data = device.read("user", address+pos, amount)
                check(len(data) == amount and stream.write(data) == amount, "Неполное чтение или ошибка диска.")
                digest.update(data)
                pos += len(data)
                now = time.monotonic()
                if now-last >= .14 or pos == size:
                    update(pos, size, int(pos / max(.05, now-started)))
                    last = now
            stream.flush()
            os.fsync(stream.fileno())
        check(tmp.stat().st_size==size, "Итоговый размер файла не совпадает с запрошенным.")
        stop()
        # rename never replaces an existing destination on Windows.
        check(not path.exists(), "Файл назначения занят.")
        tmp.rename(path)
    finally:
        tmp.unlink(missing_ok=True)
    return dict(sha256=digest.hexdigest(), size=size)


def backup(device, live, folder, stop, report):
    folder = Path(folder)
    check(folder.is_absolute() and folder.parent.is_dir(), "Неверная папка.")
    keys = [k for k in CALIBRATION if k in live]
    check("nvram" in keys and "nvdata" in keys, "В таблице нет полного набора калибровок.")
    check(all(0 < live[k][1] <= 256 << 20 for k in keys), "Неверный размер области калибровок.")
    meta = {"schema":1,"device":_binding(device),"files":{}}
    folder.mkdir(exist_ok=False)
    for k in keys:
        report("begin", name=k, amount=live[k][1])
        file = folder / (k+".bin")
        desc = read_to(device, *live[k], file, stop, lambda n,t,r: report("progress", name=k, done=n,total=t,rate=r))
        trust.validate_file(file, desc)
        meta["files"][k] = desc
        report("ack", name=k, verified=True)
    trust.write_atomic(folder/"backup.json", trust.canonical(meta))
    report("saved", path=str(folder))
    report("complete", count=len(keys))


def write_plan(device, live, paths, stop, report, nv=None):
    plan = []
    for key in named(list(paths), live):
        address, size = live[key]
        base = re.sub("_[ab]$", "", key)
        if nv is None:
            check(base not in PROTECTED and base not in CALIBRATION and
                  not base.startswith(("preloader","protect","nvram","nvdata","seccfg")),
                  "Служебные области недоступны для ручной записи.")
        else:
            check(key in CALIBRATION, "В копии есть посторонний раздел.")
            trust.validate_file(paths[key], nv[key])
        part = Partition(key, Path(paths[key]).name, address, size, "USER", True, "")
        img = inspect_image(paths[key], size)
        if nv is not None:
            check(not img.sparse and img.logical == size, "Размер копии калибровок отличается от оригинала.")
        img.verify_crc(stop)
        plan.append((part,img))
    stock.execute(device,plan,None,True,False,report,stop,stock.request_write)


def restore(device, live, folder, stop, report):
    folder = Path(folder)
    m = folder/"backup.json"
    check(m.is_file() and not m.is_symlink() and m.stat().st_size < 32768,
          "Для восстановления нужна полная копия GSMXAR Tool или Pro 3 с backup.json.")
    source = json.loads(m.read_bytes())
    check(source.get("schema")==1 and source.get("device")==_binding(device),
          "Копия создана на другом устройстве или в устаревшем формате.")
    files = source.get("files")
    keys = [k for k in CALIBRATION if k in live]
    check(type(files) is dict and "nvram" in files and "nvdata" in files and set(files) == set(keys),
          "Копия калибровок неполна.")
    paths = {k:folder/(k+".bin") for k in keys}
    write_plan(device, live, paths, stop, report, nv=files)


def service(spec, stop, report=stock.output):
    op = spec["op"]
    check(op in ACTIONS, "Операция недоступна.")
    stock.validate_files(spec)
    stop()
    device = stock.connect(None, spec)
    stop()
    if op == "reboot":
        check(device.reboot() is True, "Перезагрузка не подтверждена.")
        report("complete", count=0)
        return
    live = device.layout()
    stock.check_gpt(live)
    check(all(k == k.lower() and NAME.fullmatch(k) and not a % device.sector and not s % device.sector
              for k,(a,s) in live.items()), "Неподдерживаемая разметка GPT.")
    for key, (address,size) in live.items():
        report("partition", name=key, address=address, size=size)
    if op == "layout":
        report("complete", count=len(live))
        return
    if op == "nv_backup":
        return backup(device, live, spec["folder"], stop, report)
    if op == "nv_restore":
        return restore(device, live, spec["folder"], stop, report)
    if op == "dump":
        length = device.user_size()
        check(length and max(a+s for a,s in live.values()) <= length < 1<<44,
              "Размер пользовательской области не подтверждён.")
        keys, live = ["user"], {"user":(0,length)}
    else:
        keys = named(spec["keys"], live)
    if op == "write":
        check(len(keys)==1, "Ручная запись доступна для одного раздела.")
        return write_plan(device,live,{keys[0]:spec["source"]},stop,report)
    if op == "erase":
        check(set(keys) <= DATA_AREAS, "Очистка разрешена для разделов данных, metadata и cache.")
        stock.request_write(keys)
    for key in keys:
        stop()
        a,s = live[key]
        report("begin", name=key, amount=s)
        if op == "erase":
            check(device.loader.formatflash(a,s,key,"user",False) is True, f"Очистка {key} не подтверждена.")
        else:
            path=Path(spec["paths"][key])
            check(path.suffix.lower() in (".img",".bin",".raw"), "Выберите файл .bin, .img или .raw.")
            desc=read_to(device,a,s,path,stop,
                         lambda n,t,r:report("progress",name=key,done=n,total=t,rate=r))
            report("saved",path=str(path),sha=desc["sha256"])
        report("ack",name=key,verified=False)
    report("complete",count=len(keys))
