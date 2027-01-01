"""Read-only, bounded ZIP/ZIP64 directory. Archive paths are labels, never filesystem paths."""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import struct
import zipfile
import zlib

from .firmware import pretty, stamp

MAX_FILES = 150_000
MAX_DIRECTORY = 32 << 20
MAX_NODES = 200_000
MAX_DEPTH = 64
MAX_PATHS = 32 << 20
MAX_TEXT = 256 << 10
TEXT_NAMES = {"metadata", "updater-script", "payload_properties.txt", "android-info.txt",
              "readme", "license", "changelog", "notice", "build.prop", "default.prop"}
TEXT_TYPES = (".txt", ".xml", ".prop", ".json", ".ini", ".cfg", ".md", ".conf", ".fstab", ".list", ".csv")
METHODS = {0: "Без сжатия", 8: "Deflate", 9: "Deflate64", 12: "BZIP2", 14: "LZMA", 93: "Zstd", 99: "AES"}
CANNOT_READ = "Не удалось прочитать каталог ZIP. Проверьте, все ли части архива скачаны."
CHANGED = "Архив изменился. Повторите анализ."


@dataclass(frozen=True, slots=True)
class Member:
    path: str
    size: int = 0
    packed: int = 0
    method: int = 0
    crc: str = ""
    index: int = -1
    warning: str = ""

    @property
    def folder(self):
        return self.index < 0

    @property
    def name(self):
        return self.path.rstrip("/").rsplit("/", 1)[-1]

    @property
    def compression(self):
        return "Папка" if self.folder else METHODS.get(self.method, f"Метод {self.method}")

    @property
    def can_read(self):
        low = self.name.casefold()
        return (not self.folder and not self.warning and self.method in (0, 8)
                and self.size <= MAX_TEXT and self.packed <= MAX_TEXT + 4096
                and (low in TEXT_NAMES or low.endswith(TEXT_TYPES)))


@dataclass(frozen=True, slots=True)
class Directory:
    zip64: bool
    members: tuple[Member, ...]
    children: dict[str, tuple[Member, ...]]
    size: int
    warnings: int

    @property
    def kind(self):
        return "ZIP64" if self.zip64 else "ZIP"

    @property
    def summary(self):
        text = f"Файлов — {len(self.members)}   ·   Папок — {len(self.children)-1}   ·   Без сжатия — {pretty(self.size)}"
        if self.warnings:
            text += f"   ·   Предупреждений — {self.warnings}"
        return text

    def listing(self):
        return "\n".join(f"{e.path}\t{e.size}\t{e.packed}\t{e.crc}\t{e.compression}\t{e.warning}"
                         for e in self.members)


def bounds(stream, size, max_files=MAX_FILES, max_directory=MAX_DIRECTORY):
    # CPython 3.13 uses this ZIP64-aware reader in ZipFile as well. Limit the allocation
    # before opening the central directory and check the actual count against the header.
    end = zipfile._EndRecData(stream)
    if not end:
        raise ValueError(CANNOT_READ)
    signature, disk, first, here, count, length, offset, comment, _, at = end
    wide = signature == b"PK\x06\x06"
    if disk or first or count != here:
        raise ValueError("Многотомный ZIP. Для просмотра нужен один полный архив.")
    if at + 22 + comment != size or offset + length + (76 if wide else 0) != at:
        raise ValueError(CANNOT_READ)
    if count > max_files or length > max_directory or length < 46 * count:
        raise ValueError("Слишком большой или повреждённый каталог ZIP.")
    stream.seek(offset)
    catalog = stream.read(length)
    pos = 0
    for _ in range(count):
        if pos + 46 > len(catalog) or catalog[pos:pos+4] != b"PK\x01\x02":
            raise ValueError(CANNOT_READ)
        pos += 46 + sum(struct.unpack_from("<3H", catalog, pos + 28))
    if pos != length:
        raise ValueError(CANNOT_READ)
    return count, wide


def _check_path(info):
    raw = info.orig_filename
    if (not raw or not raw.isprintable() or raw != info.filename or "\\" in raw or ":" in raw
            or any(part in ("", ".", "..") for part in raw.removesuffix("/").split("/"))):
        return "Недопустимый путь"
    return ""


def _index(entries, wide, tick):
    members, children, sizes, seen = [], {"": []}, {}, set()
    total = warnings = path_bytes = 0
    for n, info in enumerate(entries):
        if n % 512 == 0:
            tick()
        name = info.orig_filename
        if name.count("/") > MAX_DEPTH or len(name) > 4096:
            raise ValueError("Слишком длинные пути в ZIP.")
        warning = _check_path(info)
        if warning:
            name = "".join(c if c.isprintable() else "�" for c in name) or "?"
        elif name in seen:
            warning = "Повторяющееся имя"
        seen.add(name)
        directory = ""
        if not warning:
            for part in name.split("/")[:-1]:
                parent, directory = directory, directory + part + "/"
                if directory not in children:
                    path_bytes += len(directory)
                    if len(children) + len(entries) > MAX_NODES or path_bytes > MAX_PATHS:
                        raise ValueError("Слишком много вложенных папок в ZIP.")
                    children[directory] = []
                    sizes[directory] = [0, 0]
                    children[parent].append(directory)
                sizes[directory][0] += info.file_size
                sizes[directory][1] += info.compress_size
            if info.is_dir():
                continue
        if info.flag_bits & 1 and not warning:
            warning = "Зашифрованный файл"
        entry = Member(name, info.file_size, info.compress_size, info.compress_type,
                       f"{info.CRC:08X}", n, warning)
        members.append(entry)
        children[directory].append(entry)
        total += info.file_size
        warnings += int(bool(warning))
    folders = {key: tuple(Member(e, *sizes[e]) if isinstance(e, str) else e for e in entries)
               for key, entries in children.items()}
    return Directory(wide, tuple(members), folders, total, warnings)


def read(stream, size, tick=lambda: None):
    try:
        count, wide = bounds(stream, size)
        tick()
        with zipfile.ZipFile(stream, "r") as z:
            entries = z.infolist()
            if len(entries) != count:
                raise ValueError(CANNOT_READ)
            return _index(entries, wide, tick)
    except (zipfile.BadZipFile, EOFError, UnicodeError, struct.error, NotImplementedError, OverflowError) as exc:
        raise ValueError(CANNOT_READ) from exc


def preview(path: Path, identity: tuple, member: Member):
    """Only on user request. Decode a small text member in memory, never launch or extract."""
    if not member.can_read:
        raise ValueError("Можно просматривать только незашифрованный текст до 256 КБ.")
    try:
        with path.open("rb") as stream:
            if stamp(os.fstat(stream.fileno())) != identity:
                raise ValueError(CHANGED)
            count, _ = bounds(stream, identity[2])
            with zipfile.ZipFile(stream, "r") as z:
                if not 0 <= member.index < count or len(z.infolist()) != count:
                    raise ValueError(CHANGED)
                info = z.infolist()[member.index]
                if (_check_path(info) or info.flag_bits & 1 or info.filename != member.path or
                        (info.file_size, info.compress_size, info.compress_type, f"{info.CRC:08X}") !=
                        (member.size, member.packed, member.method, member.crc)):
                    raise ValueError(CHANGED)
                with z.open(info) as src:
                    data = src.read(MAX_TEXT + 1)
            if (len(data) != member.size or stamp(os.fstat(stream.fileno())) != identity
                    or stamp(path.stat()) != identity):
                raise ValueError(CHANGED)
        encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        text = data.decode(encoding)
        if any(not c.isprintable() and c not in "\t\r\n" and not c.isspace() for c in text):
            raise ValueError("Файл содержит двоичные или управляющие символы.")
        return text
    except (zipfile.BadZipFile, EOFError, UnicodeError, zlib.error, NotImplementedError, struct.error,
            OverflowError) as exc:
        raise ValueError("Не удалось прочитать текст. Проверьте целостность ZIP и кодировку файла.") from exc
