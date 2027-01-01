"""Read-only Android A/B OTA manifest and local full-image extraction.

Wire fields follow AOSP update_metadata.proto (platform/system/update_engine).
Only requests for complete, independent partitions can create local files.
"""
from __future__ import annotations

import bz2
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import lzma
import os
from pathlib import Path
import re
import secrets
import shutil
import struct
import tempfile
import zipfile
import zlib

from . import zip_index
from .firmware import check, stamp, pretty

LIMIT = 16 << 20
MAX_IMAGE = 96 << 30
MAX_TOTAL = 256 << 30
MAX_OPS = 150_000
MAX_EXTENTS = 300_000
BLOCK = 512 << 10
REPLACE, BZIP, ZERO, DISCARD, XZ = 0, 1, 6, 7, 8
LABELS = {REPLACE: "RAW", BZIP: "BZ2", ZERO: "ZERO", DISCARD: "DISCARD", XZ: "XZ"}
DELTA = {2, 3, 4, 5, 9, 10, 11, 12, 13}
BAD = "Повреждён манифест payload.bin."
CHANGED = "Файл прошивки изменился. Откройте его заново."
NO_SOURCE = "Нужна исходная прошивка"
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}")
RESERVED = re.compile(r"(?i)(?:aux|nul|prn|con|com[0-9]|lpt[0-9])(?:\.|$)")


@dataclass(frozen=True, slots=True)
class Operation:
    kind: int
    offset: int
    length: int
    spans: tuple[tuple[int, int], ...]
    digest: bytes


@dataclass(frozen=True, slots=True)
class Partition:
    name: str
    size: int
    digest: bytes
    operations: tuple[Operation, ...]
    reason: str

    @property
    def methods(self):
        return " · ".join(LABELS.get(k, f"OP {k}") for k in sorted({op.kind for op in self.operations}))

    @property
    def packed(self):
        return sum(op.length for op in self.operations)


@dataclass(frozen=True, slots=True)
class Manifest:
    data_start: int
    digest: str
    block_size: int
    minor: int
    partitions: tuple[Partition, ...]
    entry: zip_index.Member | None = None
    member_offset: int | None = None  # For ZIP_STORED, check member CRC during the file hash.

    @property
    def summary(self):
        count = sum(not p.reason for p in self.partitions)
        kind = "Инкрементальный OTA" if any(p.reason == NO_SOURCE for p in self.partitions) else "Android OTA"
        return f"{kind}   ·   Доступно {count} из {len(self.partitions)}"


def _varint(raw, at):
    value = 0
    for shift in range(0, 64, 7):
        check(at < len(raw), BAD)
        byte = raw[at]
        at += 1
        check(shift < 63 or byte <= 1, BAD)
        value |= (byte & 127) << shift
        if byte < 128:
            return value, at
    raise ValueError(BAD)


def _fields(raw, maximum):
    """Bounded, non-recursive protobuf wire reader. Unknown scalar fields are skipped."""
    at = n = 0
    while at < len(raw):
        n += 1
        check(n <= maximum, BAD)
        tag, at = _varint(raw, at)
        field, wire = tag >> 3, tag & 7
        check(0 < field < (1 << 29) and wire in (0, 1, 2, 5), BAD)
        if wire == 0:
            value, at = _varint(raw, at)
        elif wire == 2:
            length, at = _varint(raw, at)
            check(length <= len(raw)-at, BAD)
            value = raw[at:at+length]
            at += length
        else:
            at += 8 if wire == 1 else 4
            check(at <= len(raw), BAD)
            value = None
        yield field, value


def _parse(raw, scalars, blobs, repeated=0, maximum=128):
    result, many = {}, []
    for field, value in _fields(raw, maximum):
        if field in scalars:
            check(field not in result and type(value) is int, BAD)
        elif field == repeated or field in blobs:
            check(isinstance(value, memoryview), BAD)
            if field == repeated:
                many.append(value)
                continue
            check(field not in result, BAD)
        else:
            continue
        result[field] = value
    return result, many


def _hash(value):
    check(len(value) in (0, 32), "Манифест содержит неверную длину SHA-256.")
    return bytes(value)


def _partition(raw, block, available, budget, tick):
    info, rows = _parse(raw, (), (1, 6, 7, 11, 15), 8, MAX_OPS + 20000)
    check(1 in info and len(info[1]) <= 64, BAD)
    name = bytes(info[1]).decode("ascii", "replace")
    check(NAME.fullmatch(name) and not RESERVED.match(name) and not name.endswith("."), "Недопустимое имя раздела OTA.")
    meta, _ = _parse(info.get(7, b""), (1,), (2,))
    size, digest = meta.get(1, 0), _hash(meta.get(2, b""))
    check(size <= MAX_IMAGE, f"Размер раздела {name} превышает 96 ГБ.")
    budget[0] += len(rows)
    check(budget[0] <= MAX_OPS, "Слишком много операций в OTA.")
    operations, ranges = [], []
    reason = "" if size and rows else "Нет полного образа"
    if 11 in info or 15 in info:
        reason = "Требуется построение дерева проверки"
    for i, row in enumerate(rows):
        if not i % 256:
            tick()
        values, extents = _parse(row, (1, 2, 3, 7), (8,), 6, MAX_EXTENTS + 100)
        check(1 in values, BAD)
        kind, offset, length = values[1], values.get(2, 0), values.get(3, 0)
        data_hash = _hash(values.get(8, b""))
        check(offset+length <= available, "Операция OTA выходит за конец файла.")
        budget[1] += len(extents)
        check(budget[1] <= MAX_EXTENTS, "Слишком много диапазонов OTA.")
        spans = []
        for j, extent in enumerate(extents):
            if j and not j % 1024:
                tick()
            pair, _ = _parse(extent, (1, 2), ())
            start, blocks = pair.get(1, 0), pair.get(2, 0)
            pos, amount = start*block, blocks*block
            check(blocks and pos+amount <= size, f"Диапазон {name} выходит за границы раздела.")
            spans.append((pos, amount))
            ranges.append((pos, pos+amount))
        if kind in DELTA:
            reason = NO_SOURCE
        elif kind not in LABELS:
            reason = f"Неизвестный тип операции {kind}"
        elif kind == DISCARD and not digest:
            reason = "DISCARD без итоговой суммы"
        elif kind in (ZERO, DISCARD):
            check(length == 0, BAD)
        else:
            check(length > 0, BAD)
        if kind in LABELS:
            count = sum(span[1] for span in spans)
            check(count and values.get(7, count) == count, BAD)
            if kind == REPLACE:
                check(length == count, BAD)
        operations.append(Operation(kind, offset, length, tuple(spans), data_hash))
    end = 0
    for start, stop in sorted(ranges):
        check(start >= end, f"Диапазоны {name} пересекаются.")
        if start != end and not reason:
            reason = "Пропуски в карте раздела"
        end = stop
    if end != size and not reason:
        reason = "Неполная карта раздела"
    return Partition(name, size, digest, tuple(operations), reason)


def _read(stream, n):
    raw = stream.read(n)
    check(len(raw) == n, "Файл payload.bin обрезан.")
    return raw


def read(stream, size, tick=lambda: None, entry=None):
    """Stream positioned at CrAU. Offsets in the returned manifest are relative to that byte."""
    check(size >= 24, "Заголовок payload.bin обрезан.")
    start = stream.tell()
    header = _read(stream, 24)
    magic, version, length, signature = struct.unpack(">4sQQI", header)
    check(magic == b"CrAU", "Заголовок payload.bin не найден.")
    check(version == 2, "Поддерживается формат Android OTA с заголовком CrAU версии 2.")
    data_start = 24 + length + signature
    check(0 < length <= LIMIT and signature <= 1 << 20 and data_start <= size, "Неверная длина манифеста OTA.")
    tick()
    manifest = _read(stream, length)
    attributes, raw_parts = _parse(memoryview(manifest), (3, 4, 5, 12), (), 13, 4096)
    block = attributes.get(3, 4096)
    check(512 <= block <= 65536 and not block & (block-1), "Некорректный размер блока OTA.")
    check(0 < len(raw_parts) <= 1024, "Манифест OTA не содержит поддерживаемого списка разделов.")
    available = size - data_start
    if 4 in attributes or 5 in attributes:
        check(4 in attributes and 5 in attributes and attributes[4]+attributes[5] <= available, BAD)
        available = attributes[4]
    names, partitions, budget = set(), [], [0, 0]
    for part in raw_parts:
        tick()
        row = _partition(part, block, available, budget, tick)
        check(row.name.lower() not in names, "Повторяется имя раздела OTA.")
        names.add(row.name.lower())
        partitions.append(row)
    check(sum(p.size for p in partitions) <= MAX_TOTAL, "Общий размер образов OTA превышает ограничение.")
    return Manifest(data_start, hashlib.sha256(header+manifest).hexdigest(),
                    block, attributes.get(12, 0), tuple(partitions), entry,
                    start if entry and entry.method == zipfile.ZIP_STORED else None)


def _zip_info(z, entry):
    check(0 <= entry.index < len(z.infolist()) and not entry.warning and not entry.folder, CHANGED)
    info = z.infolist()[entry.index]
    check(not info.flag_bits & 1 and info.compress_type in (0, 8) and info.file_size <= MAX_TOTAL,
          "Нужен незашифрованный payload.bin без сжатия или с Deflate.")
    check((info.filename, info.file_size, info.compress_size, info.compress_type, f"{info.CRC:08X}") ==
          (entry.path, entry.size, entry.packed, entry.method, entry.crc), CHANGED)
    return info


@contextmanager
def source(stream, size, entry, *, scratch=None, tick=lambda *_: None):
    """Fast random access in normal (stored) OTA ZIPs. No temp copy while browsing."""
    stream.seek(0)
    if entry is None:
        yield stream, 0, size
        return
    try:
        zip_index.bounds(stream, size)
        with zipfile.ZipFile(stream, "r") as z:
            info = _zip_info(z, entry)
            with z.open(info) as member:
                if info.compress_type == zipfile.ZIP_STORED:
                    # ZipFile.open has validated the local filename and overlapping members.
                    stream.seek(info.header_offset)
                    header = _read(stream, 30)
                    offset = info.header_offset + 30 + sum(struct.unpack_from("<HH", header, 26))
                    check(info.file_size == info.compress_size and offset+entry.size <= z.start_dir, CHANGED)
                    stream.seek(offset)
                    yield stream, offset, entry.size
                elif scratch is None:
                    yield member, 0, entry.size
                else:
                    with tempfile.TemporaryFile(dir=scratch) as temp:
                        tick("phase", "Читаем сжатый payload.bin из ZIP…")
                        total = 0
                        while chunk := member.read(BLOCK):
                            total += len(chunk)
                            check(total <= entry.size and temp.write(chunk) == len(chunk), BAD)
                            tick(total, entry.size)
                        check(total == entry.size, BAD)
                        temp.seek(0)
                        yield temp, 0, total
    except (zipfile.BadZipFile, EOFError, zlib.error, NotImplementedError, struct.error) as exc:
        raise ValueError("Не удалось прочитать payload.bin из ZIP. Проверьте архив.") from exc


def inspect(stream, size, entry=None, tick=lambda: None):
    with source(stream, size, entry) as (f, _, n):
        return read(f, n, tick, entry)


def _bytes(stream, operation, total, tick):
    if operation.kind in (ZERO, DISCARD):
        while total:
            chunk = min(BLOCK, total)
            yield bytes(chunk)
            total -= chunk
        return
    if operation.kind == XZ:
        decoder = lzma.LZMADecompressor(format=lzma.FORMAT_XZ, memlimit=128 << 20)
    elif operation.kind == BZIP:
        decoder = bz2.BZ2Decompressor()
    else:
        check(operation.kind == REPLACE, "Эта операция OTA не поддерживается.")
        decoder = None
    left = operation.length
    sha = hashlib.sha256()
    while left:
        tick()
        raw = _read(stream, min(left, BLOCK))
        left -= len(raw)
        sha.update(raw)
        if decoder is None:
            yield raw
            continue
        while True:
            try:
                data = decoder.decompress(raw, max_length=BLOCK)
            except (OSError, EOFError, lzma.LZMAError) as exc:
                raise ValueError("Повреждён сжатый блок OTA.") from exc
            if data:
                yield data
            if decoder.eof:
                check(not decoder.unused_data and not left, "За сжатым блоком OTA есть лишние данные.")
                break
            if decoder.needs_input:
                break
            raw = b""
    check(decoder is None or decoder.eof, "Сжатый блок OTA обрезан.")
    if operation.digest:
        check(sha.digest() == operation.digest, "Не совпала SHA-256 блока payload.bin.")


def write_image(stream, offset, part, output, progress=lambda *_: None):
    """Write destination extents in declared order to a new, empty seekable local file."""
    check(not part.reason and part.size, part.reason or BAD)
    for op in part.operations:
        stream.seek(offset + op.offset)
        left = sum(size for _, size in op.spans)
        spans = iter(op.spans)
        remaining = 0
        for data in _bytes(stream, op, left, progress):
            check(len(data) <= left, "Распакованный блок OTA длиннее указанного.")
            pos = 0
            while pos < len(data):
                if not remaining:
                    target, remaining = next(spans)
                    output.seek(target)
                amount = min(len(data)-pos, remaining)
                check(output.write(data[pos:pos+amount]) == amount, "Не удалось записать образ целиком.")
                remaining -= amount
                pos += amount
            left -= len(data)
            progress(len(data))
        check(not left, "Распакованный блок OTA короче указанного.")
    output.flush()
    check(output.seek(0, 2) == part.size, "Не совпал итоговый размер образа.")
    output.seek(0)
    sha = hashlib.sha256()
    while data := output.read(BLOCK):
        sha.update(data)
        progress(len(data))
    if part.digest:
        check(sha.digest() == part.digest, f"Не совпала SHA-256 образа {part.name}. Проверьте прошивку.")
    return sha.hexdigest()


@dataclass(frozen=True)
class Result:
    folder: Path
    hashes: dict[str, str]
    verified: int


def extract(path, identity, manifest, selected, parent, tick=lambda *_: None):
    """Re-check the source and stage all requested partitions before exposing any of them."""
    names = set(selected)
    wanted = [part for part in manifest.partitions if part.name in names]
    check(names and len(wanted) == len(names) and not any(p.reason for p in wanted),
          "Отметьте доступные для извлечения разделы.")
    dest = Path(parent)
    check(dest.is_absolute() and not str(dest).startswith(("\\\\", "//")) and dest.is_dir(),
          "Выберите локальную папку для образов.")
    dest = dest.resolve(strict=True)
    check(not str(dest).startswith(("\\\\", "//")), "Нужна локальная папка для образов.")
    total = sum(p.size for p in wanted)
    entry = manifest.entry
    scratch_space = entry.size if entry and entry.method != 0 else 0
    needed = total + scratch_space + (16 << 20)
    check(shutil.disk_usage(dest).free >= needed, "Для извлечения с запасом нужно " + pretty(needed) + ".")
    check(stamp(path.stat()) == identity, CHANGED)
    target = dest/("GSMXAR_Payload_"+secrets.token_hex(5))
    check(not target.exists(), "Выберите другую папку назначения.")
    hashes = {}
    tick("phase", "Сверяем манифест и список разделов…")
    with tempfile.TemporaryDirectory(dir=dest, prefix=".gx-payload-") as work:
        folder = Path(work)/"images"
        folder.mkdir()
        done = 0

        def progress(advance=0):
            nonlocal done
            done += advance
            if advance:
                tick(done, total * 2)
            else:
                tick()

        with path.open("rb") as original:
            check(stamp(os.fstat(original.fileno())) == identity, CHANGED)
            with source(original, identity[2], entry, scratch=work, tick=tick) as (src, start, size):
                now = read(src, size, lambda: tick(), entry)
                check(now.digest == manifest.digest and now.partitions == manifest.partitions, CHANGED)
                for i, part in enumerate(wanted):
                    tick("phase", f"Извлекаем и проверяем {part.name}.img   ·   {i+1} из {len(wanted)}")
                    with (folder/(part.name+".img")).open("x+b") as output:
                        hashes[part.name] = write_image(src, start+now.data_start, part, output, progress)
                        os.fsync(output.fileno())
            check(stamp(os.fstat(original.fileno())) == identity and stamp(path.stat()) == identity, CHANGED)
        check(done == total * 2, BAD)
        with (folder/"SHA256SUMS.txt").open("x", encoding="ascii", newline="\n") as checksums:
            for name, digest in hashes.items():
                checksums.write(f"{digest}  {name}.img\n")
        tick()
        folder.rename(target)
    return Result(target, hashes, sum(bool(p.digest) for p in wanted))
