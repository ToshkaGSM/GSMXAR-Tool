"""Read plain, stock UNISOC PAC archives without importing or running their contents.

On-disk record layout is interoperable with UniFlash-Core PacArchive (Apache-2.0).
Only a normal, named image in the matching product scheme can be written. The
rest is listed for inspection. XML actions (erase, repartition, NV) are never run.
"""
from __future__ import annotations

import ctypes
from dataclasses import dataclass, replace
from functools import lru_cache
import hashlib
import os
from pathlib import Path
import re
import struct
import sys
import shutil
from typing import Callable

from defusedxml import ElementTree as XML

HEADER, RECORD = 2124, 2580
MAX_FILES, MAX_XML = 4096, 8 << 20
BASIC = frozenset("""boot recovery init_boot vendor_boot vendor_kernel_boot dtbo dtb logo boot_logo
super system system_ext vendor odm product vendor_dlkm system_dlkm odm_dlkm vbmeta vbmeta_vendor
vbmeta_system vbmeta_product vbmeta_odm cache userdata l_modem l_dsp l_gdsp l_ldsp l_agdsp
wcnmodem gnssmodem modem""".split())
DEFAULT_OFF = {"userdata", "cache"}
NORMAL_TYPES = {"CODE", "CODE2", "CODE2_64", "YAFFS_IMG2", "YAFFS_IMG2_64"}
NAME = re.compile(r"[a-z0-9][a-z0-9_]{0,47}")
PORT = re.compile(r"COM[1-9][0-9]{0,3}")


class PacError(ValueError):
    pass


def resource(name):
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "sprd" / name
    return Path(__file__).resolve().parents[1] / "build/v3-engine/out/Release" / name


def native_helper():
    path = resource("sprd-stock.exe")
    if not path.is_file():
        raise PacError("Модуль SPRD не собран. Открытие PAC и просмотр состава доступны.")
    return path


@lru_cache(maxsize=1)
def _crc_backend():
    dll = resource("pac-check.dll")
    if sys.platform == "win32" and dll.is_file():
        fn = ctypes.CDLL(str(dll)).pac_crc
        fn.argtypes = [ctypes.c_uint16, ctypes.c_char_p, ctypes.c_size_t]
        fn.restype = ctypes.c_uint16
        return lambda initial, data: fn(initial, data, len(data))
    table = []
    for value in range(256):
        for _ in range(8):
            value = (value >> 1) ^ (0xA001 if value & 1 else 0)
        table.append(value)

    def generic(crc, data):
        for byte in data:
            crc = (crc >> 8) ^ table[(crc ^ byte) & 255]
        return crc
    return generic


def crc16(data, value=0):
    return _crc_backend()(value, data)


def _string(raw):
    try:
        s = raw.decode("utf-16le", "surrogatepass").partition("\0")[0]
        s.encode("utf-8")
    except UnicodeError as e:
        raise PacError("Некорректная строка UTF-16 в PAC.") from e
    if any(ord(c) < 32 or c in "\u202e\u202d\u2066\u2067\u2068\u2069" for c in s):
        raise PacError("Недопустимый символ в заголовке PAC.")
    return s.strip()


def _number(raw, default=None):
    if raw is None:
        return default
    raw = raw.strip()
    if not re.fullmatch(r"(?:0[xX][a-fA-F0-9]{1,16}|[0-9]{1,20})", raw):
        return default
    return int(raw, 16 if raw.lower().startswith("0x") else 10)


def _stamp(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def _check(ok, message):
    if not ok:
        raise PacError(message)


def _one(parent, key):
    if parent is None:
        return None
    nodes = parent.findall(key)
    _check(len(nodes) <= 1, f"Дублируется поле {key} в схеме PAC.")
    return nodes[0] if nodes else None


def _value(node, name):
    item = _one(node, name)
    return (item.text or "").strip() if item is not None else ""


def _read(f, size):
    b = f.read(size)
    _check(len(b) == size, "Архив обрезан или файл занят другой программой.")
    return b


@dataclass(frozen=True)
class Entry:
    index: int
    ident: str
    filename: str
    offset: int
    size: int
    flag: int
    selected: bool
    target: str = ""
    capacity: int = 0
    loader: int = 0
    address: int = 0
    reason: str = "Только просмотр"

    @property
    def writable(self):
        return self.reason == "" and bool(self.target)

    @property
    def ordinary(self):
        return self.writable and re.sub("_[ab]$", "", self.target) not in DEFAULT_OFF


@dataclass(frozen=True)
class Package:
    path: Path
    stamp: tuple
    version: str
    product: str
    firmware: str
    entries: tuple[Entry, ...]
    payload_crc: int
    metadata: bytes
    issue: str = ""

    @property
    def loaders(self):
        return {r.loader: r for r in self.entries if r.loader}

    def selection(self, indices):
        _check(not self.issue, self.issue)
        _check(set(self.loaders) == {1, 2}, "В PAC нет полной пары FDL1 и FDL2 с адресами производителя.")
        ids = list(indices)
        _check(0 < len(ids) <= 64 and len(set(ids)) == len(ids), "Выберите от 1 до 64 разных разделов.")
        _check(all(type(i) == int and 0 <= i < len(self.entries) for i in ids), "Неизвестный раздел.")
        rows = [r for r in self.entries if r.index in ids]
        _check(all(r.writable for r in rows), "Выбрана служебная операция или недоступный раздел.")
        _check(len({r.target for r in rows}) == len(rows), "Два образа назначены на один раздел.")
        return tuple(rows)

    def check_integrity(self, progress=None):
        """Read the entire container, including unused entries, before any USB I/O."""
        with self.path.open("rb") as f:
            _check(_stamp(os.fstat(f.fileno())) == self.stamp, "Файл изменился. Откройте PAC заново.")
            h = _read(f, HEADER)
            _check(hashlib.sha256(h).digest() == self.metadata, "Заголовок PAC изменился.")
            crc, size, pos = 0, self.stamp[2], HEADER
            sha = hashlib.sha256(h)
            while pos < size:
                b = _read(f, min(size - pos, 4 << 20))
                crc = crc16(b, crc)
                sha.update(b)
                pos += len(b)
                if progress:
                    progress(pos, size)
            _check(crc == self.payload_crc, "CRC данных PAC не совпала. Скачайте прошивку заново.")
            _check(_stamp(os.fstat(f.fileno())) == self.stamp, "Файл изменился во время проверки.")
        return sha.hexdigest()

    def prepare(self, dest, indices, progress: Callable | None = None):
        """Extract only the user selection and two FDLs, while verifying the exact same bytes."""
        rows = self.selection(indices)
        return self._extract(dest, rows, progress)

    def prepare_info(self, dest, progress: Callable | None = None):
        """RAM diagnostics never need a partition image in the helper directory."""
        _check(not self.issue and set(self.loaders)=={1, 2}, "В пакете не найдена штатная пара FDL.")
        return self._extract(dest, (), progress)

    def _extract(self, dest, rows, progress):
        dest = Path(dest)
        _check(dest.is_dir() and not any(dest.iterdir()), "Нужна новая пустая папка для подготовки PAC.")
        files = [(self.loaders[i], f"fdl{i}.bin") for i in (1, 2)]
        files += [(r, f"{i}.img") for i, r in enumerate(rows)]
        required = sum(r.size for r, _ in files)
        _check(shutil.disk_usage(dest).free >= required + (32 << 20), "Недостаточно места для выбранных образов.")
        # Re-read the table and scheme before extraction. No path is taken from the archive.
        _check(read_pac(self.path) == self, "Состав пакета изменился. Выберите его заново.")
        with self.path.open("rb") as f:
            _check(_stamp(os.fstat(f.fileno())) == self.stamp, "Файл изменился.")
            header = _read(f, HEADER)
            _check(hashlib.sha256(header).digest() == self.metadata, "Заголовок PAC изменился.")
            crc, total = 0, self.stamp[2]

            def transfer(end, output=None):
                nonlocal crc
                while f.tell() < end:
                    data = _read(f, min(end - f.tell(), 4 << 20))
                    crc = crc16(data, crc)
                    if output is not None:
                        output.write(data)
                    if progress:
                        progress(f.tell(), total)

            for entry, name in sorted(files, key=lambda it: it[0].offset):
                transfer(entry.offset)
                with (dest / name).open("xb") as out:
                    transfer(entry.offset + entry.size, out)
            transfer(total)
            _check(crc == self.payload_crc, "Проверка CRC не пройдена. Запись отменена.")
            _check(_stamp(os.fstat(f.fileno())) == self.stamp, "PAC изменился во время распаковки.")
        return rows

    def arguments(self, port, pid, indices):
        rows = self.selection(indices)
        _check(PORT.fullmatch(port) and type(pid) == int and 0 < pid <= 65535, "Выберите порт UNISOC.")
        args = ["--run", port, str(pid), str(self.loaders[1].address), str(self.loaders[2].address)]
        for row in rows:
            args.extend((row.target, str(row.capacity)))
        return args

    def info_arguments(self, port, pid):
        _check(PORT.fullmatch(port) and type(pid) == int and 0 < pid <= 65535, "Выберите порт UNISOC.")
        _check(not self.issue and set(self.loaders)=={1, 2}, "Нет штатной пары FDL для диагностики.")
        return ["--info", port, str(pid), str(self.loaders[1].address), str(self.loaders[2].address)]


def _map_scheme(blob, product, rows):
    root = XML.fromstring(blob, forbid_dtd=True)
    _check(root.tag == "BMAConfig", "Неизвестная схема XML. Доступен просмотр состава.")
    prod = [p for p in root.findall("./ProductList/Product") if p.get("name") == product]
    _check(len(prod) == 1, "Не найдена однозначная конфигурация продукта.")
    scheme_name = _value(prod[0], "SchemeName")
    schemes = [s for s in root.findall("./SchemeList/Scheme") if s.get("name") == scheme_name]
    _check(bool(scheme_name) and len(schemes) == 1, "Схема записи не определена.")
    specs, capacity = {}, {}
    for p in prod[0].findall("./Partitions/Partition"):
        name = p.get("id", "")
        _check(name not in capacity, "Повтор раздела в XML.")
        size = _number(p.get("size"))
        capacity[name] = (size << 20) if size and size < 0xFFFFFFFF else 0
    for node in schemes[0].findall("File"):
        ident = _value(node, "ID").upper()
        _check(ident and ident not in specs, "Повтор ID в схеме PAC.")
        specs[ident] = node
    result, targets, loaders = [], set(), set()
    for r in rows:
        ident = r.ident.upper()
        spec = specs.get(ident)
        if spec is None or not r.size or r.flag not in (1, 257):
            result.append(replace(r, reason="Служебная запись" if not r.size else "Нет назначения в XML"))
            continue
        block = _one(spec, "Block")
        kind = _value(spec, "Type").upper()
        base = _number(_value(block, "Base"))
        target = block.get("id", "") if block is not None else ""
        if kind in {"FDL", "NAND_FDL"} and ident in {"FDL", "FDL1", "FDL2"}:
            n = 2 if ident == "FDL2" else 1
            _check(n not in loaders and base and base + r.size <= 1 << 32 and 8 <= r.size <= 16 << 20,
                   "Некорректный адрес или размер FDL в схеме.")
            loaders.add(n)
            result.append(replace(r, loader=n, address=base, reason="Загрузчик в ОЗУ"))
            continue
        ordinary = NAME.fullmatch(target) and re.sub("_[ab]$", "", target) in BASIC
        if kind not in NORMAL_TYPES or base != 0 or not ordinary or (capacity and target not in capacity):
            reason = "Защищённый или служебный раздел"
        else:
            _check(target not in targets, "Несколько образов назначены на один раздел.")
            targets.add(target)
            reason = ""
        result.append(replace(r, target=target if NAME.fullmatch(target) else "",
                              capacity=capacity.get(target, 0), reason=reason))
    return tuple(result)


def read_pac(path):
    path = Path(path).resolve(strict=True)
    _check(path.is_file() and path.suffix.lower() == ".pac", "Выберите файл .pac.")
    with path.open("rb") as f:
        stamp = _stamp(os.fstat(f.fileno()))
        h = _read(f, HEADER)
        version, product, fw = _string(h[:44]), _string(h[52:564]), _string(h[564:1076])
        magic, header_crc, data_crc = struct.unpack_from("<IHH", h, 2116)
        _check(magic == 0xFFFAFFFA and version and product, "Неизвестный формат заголовка PAC.")
        _check(crc16(h[:2120]) == header_crc, "Ошибка CRC заголовка PAC.")
        high, low = struct.unpack_from("<II", h, 44)
        _check((high << 32 | low) == stamp[2], "Размер файла не совпадает с заголовком PAC.")
        _check(not int.from_bytes(h[1316:1318], "little"), "Закрытая таблица PAC. Нужен штатный инструмент производителя.")
        count, start = struct.unpack_from("<II", h, 1076)
        end = start + count * RECORD
        _check(0 < count <= MAX_FILES and HEADER <= start and end <= stamp[2], "Ошибочная таблица PAC.")
        f.seek(start)
        entries, ids, spans, xml = [], set(), [], []
        for i in range(count):
            b = _read(f, RECORD)
            _check(int.from_bytes(b[:4], "little") == RECORD, "Неподдерживаемый размер записи в PAC.")
            name, filename = _string(b[4:516]), _string(b[516:1028])
            len_hi, off_hi, lo, kind, select, offset = struct.unpack_from("<6I", b, 1532)
            size = len_hi << 32 | lo
            offset |= off_hi << 32
            if size:
                _check(end <= offset and offset + size <= stamp[2], f"Образ №{i+1} выходит за границы PAC.")
                spans.append((offset, offset + size))
            if filename.lower().endswith(".xml") and kind == 2:
                _check(0 < size <= MAX_XML, "Некорректный XML в PAC.")
                xml.append((offset, size))
            elif name:
                _check(name.casefold() not in ids, f"Повторяющийся ID в PAC ({name}).")
                ids.add(name.casefold())
            entries.append(Entry(i, name, filename, offset, size, kind, select == 1))
        spans.sort()
        _check(all(a[1] <= b[0] for a, b in zip(spans, spans[1:])), "Образы в PAC пересекаются.")
        issue = ""
        try:
            _check(len(xml) == 1, "Нет единственной схемы XML. Доступен просмотр состава.")
            f.seek(xml[0][0])
            entries = _map_scheme(_read(f, xml[0][1]), product, entries)
            _check({e.loader for e in entries if e.loader} == {1, 2}, "Не найдены оба штатных FDL с адресами.")
        except (ValueError, XML.ParseError, LookupError) as exc:
            issue = str(exc)[:155]
        _check(stamp == _stamp(os.fstat(f.fileno())), "PAC изменился во время чтения.")
        return Package(path, stamp, version, product, fw, tuple(entries), data_crc, hashlib.sha256(h).digest(), issue)


DOWNLOAD_PIDS = frozenset({0x4D00, 0x4D02, 0x5D29})


def unisoc_ports(ports):
    """Only show the USBCOMM_DL endpoints from the shipped sprdvcom.inf."""
    result = []
    for p in ports:
        port = (getattr(p, "device", "") or "").upper()
        if getattr(p, "vid", None) != 0x1782 or not PORT.fullmatch(port):
            continue
        if getattr(p, "pid", None) not in DOWNLOAD_PIDS:
            continue
        # pyserial on Windows does not always include the interface number.
        # If present, 5D29 uses only interface 00 for downloads.
        if p.pid == 0x5D29:
            hwid = getattr(p, "hwid", "") or ""
            interface = re.search(r"&MI_([A-Fa-f0-9]{2})", hwid, re.I)
            if interface and interface[1] != "00":
                continue
        result.append((port, p.pid, (getattr(p, "description", None) or "UNISOC").strip()))
    return sorted(result, key=lambda port: int(port[0][3:]))
