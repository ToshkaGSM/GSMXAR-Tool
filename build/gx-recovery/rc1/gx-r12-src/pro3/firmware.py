"""Host-side validation and streaming for OEM scatter and Android sparse images.

This module never connects to USB. Values from files are untrusted. A scatter
address is a constraint on the live GPT, not permission to write a raw offset.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
import os
import re
import struct
import zlib

from defusedxml import ElementTree as XML

SPARSE = 0xED26FF3A
RAW, FILL, HOLE, CRC = 0xCAC1, 0xCAC2, 0xCAC3, 0xCAC4
MAX_IMAGE = 1 << 41
MAX_CHUNKS = 262144
BUF = 8 << 20
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}")
PROTECTED = frozenset("""nvram nvdata nvcfg protect1 protect2 protect_f protect_s proinfo persist persistbak
sec1 seccfg otp bmtpool pgpt sgpt gpt ppt frp rpmb devinfo flashinfo para boot_para proinfo_backup
md_udc expdb keystore efuse flashinfo vbmeta_backup oeminfo devinfo rrecord bootfail_info
log modemst1 modemst2 fsg fsc keystore carrier protect_s protect_f""".split())
DESTRUCTIVE = {"userdata", "metadata", "data"}
PL_REGIONS = {"EMMC_BOOT1", "EMMC_BOOT1_BOOT2"}
USER_REGIONS = {"EMMC_USER": "EMMC", "UFS_LU2": "UFS", "UFS_LUA2": "UFS"}


class ImageError(ValueError):
    pass


def check(ok, message):
    if not ok:
        raise ImageError(message)


def stamp(st):
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


def integer(value, fallback=-1):
    raw = str(value).strip()
    if not re.fullmatch(r"(?:[0-9]{1,20}|0[xX][A-Fa-f0-9]{1,16})", raw):
        return fallback
    return int(raw, 16 if raw.lower().startswith("0x") else 10)


def aligned(size, sector=512):
    return (size + sector - 1) // sector * sector


def pretty(size):
    for unit in ("Б", "КБ", "МБ", "ГБ", "ТБ"):
        if size < 1024 or unit == "ТБ":
            return f"{size:.1f} {unit}" if unit != "Б" else f"{int(size)} Б"
        size /= 1024


def _read(stream, n):
    b = stream.read(n)
    check(len(b) == n, "Образ обрезан или произошла ошибка чтения.")
    return b


@dataclass(frozen=True)
class Extent:
    start: int
    length: int
    filepos: int
    fill: bytes = b""


@dataclass(frozen=True)
class Image:
    path: Path
    identity: tuple
    sparse: bool
    logical: int
    spans: tuple[Extent, ...]
    checksums: tuple = ()

    @property
    def encoded(self):
        return self.identity[2]

    @property
    def transfer(self):
        return sum(span.length for span in self.spans)

    def verify_unchanged(self):
        check(stamp(self.path.stat()) == self.identity, f"{self.path.name} изменился. Откройте прошивку заново.")

    def blocks(self, chunk=BUF):
        """Consecutive bounded writes. Never materialize holes or a multi-GB image."""
        check(chunk >= 4096 and chunk % 4096 == 0, "Некратный размер буфера.")
        with self.path.open("rb") as source:
            check(stamp(os.fstat(source.fileno())) == self.identity, "Образ изменился перед записью.")
            buffer = bytearray()
            base = 0
            for span in self.spans:
                if buffer and span.start != base + len(buffer):
                    yield base, buffer
                    buffer = bytearray()
                if not buffer:
                    base = span.start
                if not span.fill:
                    source.seek(span.filepos)
                left = span.length
                while left:
                    count = min(left, chunk - len(buffer))
                    data = span.fill * (count // 4) if span.fill else _read(source, count)
                    buffer.extend(data)
                    left -= count
                    if len(buffer) == chunk:
                        yield base, buffer
                        base += len(buffer)
                        buffer = bytearray()
            if buffer:
                yield base, buffer
            check(stamp(os.fstat(source.fileno())) == self.identity, "Образ изменился во время чтения.")

    def verify_crc(self, tick=None):
        if not self.checksums:
            return
        crc, pos, zero = 0, 0, bytes(1 << 20)
        pending = iter(self.checksums)
        goal = next(pending, None)

        def feed(buf):
            nonlocal pos, crc, goal
            if tick:
                tick()
            data = memoryview(buf)
            while goal and pos + len(data) >= goal[0]:
                cut = goal[0] - pos
                crc = zlib.crc32(data[:cut], crc)
                check(crc == goal[1], f"{self.path.name} повреждён. Ошибка CRC32 на {goal[0]:#x}.")
                pos += cut
                data = data[cut:]
                goal = next(pending, None)
            crc = zlib.crc32(data, crc)
            pos += len(data)

        for start, data in self.blocks():
            while pos < start:
                feed(zero[:min(start - pos, len(zero))])
            feed(data)
        while pos < self.logical:
            feed(zero[:min(self.logical - pos, len(zero))])
        feed(b"")
        check(not goal, "Не удалось проверить CRC образа.")


def inspect_image(path, capacity=MAX_IMAGE):
    p = Path(path).resolve(strict=True)
    check(p.is_file(), f"{p.name} не является файлом.")
    with p.open("rb") as f:
        ident = stamp(os.fstat(f.fileno()))
        length = ident[2]
        check(0 < length <= MAX_IMAGE, f"{p.name} пуст или слишком велик.")
        header = f.read(28)
        if header[:4] != struct.pack("<I", SPARSE):
            check(aligned(length) <= capacity, f"{p.name} больше раздела ({pretty(length)}).")
            return Image(p, ident, False, length, (Extent(0, length, 0),))
        check(len(header) == 28, "Неполный заголовок Android Sparse.")
        _, major, minor, hs, cs, block, blocks, count, final_crc = struct.unpack("<I4H4I", header)
        check(major == 1 and minor == 0 and 28 <= hs <= 4096 and 12 <= cs <= 4096,
              f"{p.name} имеет неподдерживаемый заголовок Sparse.")
        check(0 < block <= (1 << 20) and not block % 512 and 0 < count <= MAX_CHUNKS and hs+count*cs <= length,
              f"Некорректная таблица Sparse в {p.name}.")
        logical = block * blocks
        check(0 < logical <= min(MAX_IMAGE, capacity),
              f"{p.name} после развёртывания занимает {pretty(logical)}, раздел вмещает {pretty(capacity)}.")
        f.seek(hs)
        pos, spans, checksums = 0, [], []
        for _ in range(count):
            kind, _, n, total = struct.unpack_from("<HHII", _read(f, cs))
            logical_size = n * block
            check(pos + logical_size <= logical and total >= cs and f.tell() + total - cs <= length,
                  f"Блок Sparse за границей {p.name}.")
            expected = {RAW: logical_size, FILL: 4, HOLE: 0, CRC: 4}
            check(expected.get(kind) == total - cs and (n == 0) == (kind == CRC),
                  f"Неверное описание блока Sparse {kind:#x}.")
            if kind == RAW:
                spans.append(Extent(pos, logical_size, f.tell()))
                f.seek(logical_size, 1)
            elif kind == FILL:
                spans.append(Extent(pos, logical_size, -1, _read(f, 4)))
            elif kind == CRC:
                checksums.append((pos, int.from_bytes(_read(f, 4), "little")))
            pos += logical_size
        check(f.tell() == length and pos == logical and spans, f"Неполный или пустой Sparse {p.name}.")
        if final_crc:
            checksums.append((pos, final_crc))
        return Image(p, ident, True, logical, tuple(spans), tuple(checksums))


def _field_map(text):
    result = {}
    for line in text.splitlines():
        m = re.match(r"\s*-?\s*([a-zA-Z_]+)\s*:\s*([^#\r\n]*)", line)
        if m:
            key, value = m[1].lower(), m[2].strip().strip('"\'')
            if key in result and result[key] != value and key in (
                "partition_name", "file_name", "region", "physical_start_addr", "linear_start_addr",
                "partition_size", "platform", "project", "storage", "is_download"
            ):
                raise ImageError(f"В Scatter повторяется поле {key}.")
            result[key] = value
    return result


def _parse_document(text):
    if text.lstrip().startswith("<"):
        root = XML.fromstring(text, forbid_dtd=True)
        meta = {k.lower(): v for k, v in root.attrib.items()}
        records = []
        for el in root.iter():
            tag = el.tag.rsplit("}", 1)[-1].lower()
            if tag in {"platform", "project", "storage"} and (el.text or "").strip():
                meta.setdefault(tag, el.text.strip())
            if tag not in {"partition", "partition_index", "entry"}:
                continue
            fields = {k.lower(): v for k, v in el.attrib.items()}
            for node in el:
                key = node.tag.rsplit("}", 1)[-1].lower()
                check(key not in fields, f"В XML повторяется поле {key}.")
                fields[key] = (node.text or "").strip()
            if fields.get("partition_name") or fields.get("name"):
                records.append(fields)
        return meta, records
    blocks = re.split(r"(?mi)^\s*-\s*partition_index\s*:", text)
    return _field_map(blocks[0]), [_field_map(b) for b in blocks[1:]]


@dataclass(frozen=True)
class Partition:
    name: str
    filename: str
    offset: int
    size: int
    region: str
    download: bool
    reason: str

    @property
    def key(self):
        return self.name.casefold()

    @property
    def standard(self):
        return not self.reason and self.download and self.key not in DESTRUCTIVE | {"preloader"}

    def local_path(self, folder):
        if not self.filename or self.filename.upper() in {"NONE", "NULL"}:
            return None
        w = PureWindowsPath(self.filename)
        if w.drive or w.root or ".." in w.parts or ":" in self.filename:
            return None
        base = Path(folder).resolve()
        target = base.joinpath(*w.parts).resolve()
        return target if target.is_relative_to(base) and target.is_file() else None


@dataclass(frozen=True)
class Scatter:
    path: Path
    platform: str
    project: str
    storage: str
    entries: tuple[Partition, ...]
    digest: str


def read_scatter(path):
    import hashlib
    p = Path(path).resolve(strict=True)
    check(p.is_file() and p.stat().st_size <= 8 << 20, "Некорректный размер Scatter.")
    raw = p.read_bytes()
    text = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")
    meta, table = _parse_document(text)
    check(0 < len(table) <= 1024, "В Scatter нет разделов или их слишком много.")
    platform = str(meta.get("platform") or "").upper()
    if not platform:
        match = re.search(r"(?i)\b(MT\d{4,5}[A-Z]?)", p.name)
        platform = match[1].upper() if match else ""
    project = str(meta.get("project") or "")[:100]
    storage = str(meta.get("storage") or "").upper().removeprefix("HW_STORAGE_")
    rows, seen = [], set()
    for entry in table:
        get = entry.get
        name = get("partition_name", get("name", "")).strip()
        key = name.casefold()
        check(NAME.fullmatch(name) and key not in seen, f"Повтор или неверное имя раздела «{name[:48]}».")
        seen.add(key)
        filename = get("file_name", get("file", "")).strip()
        region = get("region", "").upper()
        physical = integer(get("physical_start_addr"))
        linear = integer(get("linear_start_addr", get("offset")))
        offset = physical if "physical_start_addr" in entry else linear
        size = integer(get("partition_size", get("size")))
        media = get("storage", "").upper().removeprefix("HW_STORAGE_") or USER_REGIONS.get(region, "")
        if not storage and media in ("EMMC", "UFS"):
            storage = media
        reason = ""
        if key in PROTECTED or key.startswith(("preloader_", "nvram_", "nvdata_", "protect_")):
            reason = "Защищённый раздел, запись из Scatter отключена"
        elif not (0 <= offset < MAX_IMAGE and offset != 0xFFFFFFFF and 0 < size <= MAX_IMAGE and offset % 512 == 0):
            reason = "Некорректный адрес или размер"
        elif key == "preloader":
            if storage != "EMMC" or region not in PL_REGIONS or offset != 0:
                reason = "Нужен заводской eMMC Scatter с явно заданной областью BOOT1"
        elif region not in USER_REGIONS or USER_REGIONS[region] != storage or (media and media != storage):
            reason = "Нет однозначной пользовательской области хранения"
        elif offset == 0 or get("is_reserved", "").lower() == "true":
            reason = "Зарезервированный диапазон"
        elif get("operation_type", "").upper() in {"ERASE", "FORMAT", "INVISIBLE", "RESERVED"}:
            reason = "Служебное действие, доступен только просмотр"
        rows.append(Partition(name, filename, offset, size, region,
                              get("is_download", "true").lower() in {"true", "1"}, reason))
    return Scatter(p, platform, project, storage, tuple(rows), hashlib.sha256(raw).hexdigest())


def make_plan(scatter, selection):
    """selection maps partition names to paths. Never silently omit a failed row."""
    check(selection and len(selection) <= 1024, "Отметьте хотя бы один раздел.")
    plan = []
    used = set()
    for entry in scatter.entries:
        if entry.name not in selection:
            continue
        check(not entry.reason, f"{entry.name} — {entry.reason}")
        path = selection[entry.name]
        check(path and Path(path).is_file(), f"{entry.name} — не найден образ.")
        image = inspect_image(path, entry.size)
        if entry.key == "preloader":
            original = entry.local_path(scatter.path.parent)
            check(original == image.path and not image.sparse and image.encoded <= 4 << 20,
                  "Для BOOT1 выберите оригинальный preloader из этой прошивки.")
            inspect_preloader(image.path.read_bytes())
        plan.append((entry, image))
        used.add(entry.name)
    check(used == set(selection), "Таблица не совпадает с текущим Scatter.")
    others = sorted((p.offset, p.offset + p.size, p.name) for p, _ in plan if p.key != "preloader")
    for previous, current in zip(others, others[1:]):
        check(previous[1] <= current[0], f"Пересекаются {previous[2]} и {current[2]}.")
    # Keep the existing boot area untouched until all ordinary writes have succeeded.
    return sorted(plan, key=lambda pair: pair[0].key == "preloader")


def gfh_length(data):
    check(len(data) >= 56 and data[:8] == b"MMM\x01\x38\x00\x00\x00" and data[8:17] == b"FILE_INFO",
          "Отсутствует заголовок FILE_INFO в preloader.")
    total, maximum, header, signature = struct.unpack_from("<4I", data, 32)
    check(56 <= header < total <= len(data) and total <= maximum and signature <= total-header,
          "Образ preloader обрезан или имеет неверную длину.")
    return total


def emmc_header(data):
    """Only inspect the existing OEM eMMC layout. Never synthesize a header."""
    check(data.startswith(b"EMMC_BOOT\0"), "Не найден заголовок EMMC_BOOT. Нужен заводской образ BOOT1 целиком.")
    at = data.find(b"BRLYT\0", 0x100, min(0x1000, len(data)))
    check(at >= 0 and len(data) >= at+40, "Область BRLYT повреждена. Нужен полный образ BOOT1.")
    size, total, magic, kind, size2, total2 = struct.unpack_from("<6I", data, at + 12)
    check(magic == 0x42424242 and kind == 0x10005 and size == size2 and total == total2 and
          at + 40 <= size <= 16384 and size % 512 == 0 and size < total <= 4 << 20,
          "Разметка BRLYT неизвестна. Перезапись загрузчика заблокирована.")
    return size, total


def inspect_preloader(data):
    check(0 < len(data) <= (4 << 20), "Неожиданный размер preloader.")
    if data.startswith(b"EMMC_BOOT\0"):
        start, total = emmc_header(data)
        check(total <= len(data) and start + gfh_length(data[start:]) <= total, "Некорректный размер BOOT1.")
        return "full"
    total = gfh_length(data)
    check(not data[total:].strip(b"\0\xff"), "Лишние байты в preloader. Проверьте происхождение файла.")
    return "gfh"


def boot_replacement(original, factory):
    """Return only the bytes authorized by a factory image and the existing layout."""
    if inspect_preloader(factory) == "full":
        start = 0
    else:
        start, end = emmc_header(original)
        check(start + len(factory) <= end and end <= len(original),
              "Размер preloader не совпадает с областью в BOOT1. Нужен полный заводской образ.")
    stop = start + len(factory)
    check(aligned(stop) <= len(original), "Preloader выходит за размер резервной копии.")
    return start, factory + original[stop:aligned(stop)]
