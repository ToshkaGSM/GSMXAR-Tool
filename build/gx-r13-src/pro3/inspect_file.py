"""Local read-only format identification and streaming checksums for firmware files."""
from dataclasses import dataclass
from datetime import datetime
import hashlib
import os
from pathlib import Path
import re
import struct
import zlib

from .firmware import inspect_image, read_scatter, pretty, stamp, SPARSE
from .pac import read_pac, crc16, HEADER
from . import payload, zip_index

FORMATS = "Файлы прошивок (*.pac *.txt *.xml *.img *.bin *.zip *.elf *.mbn *.bat *.gz *.tgz *.tar *.dat *.payload *.md5 *.ofp *.ozip *.7z);;Все файлы (*)"
EXT = (".txt", ".xml")
MAGIC = (
    (b"ANDROID!", "Android Boot / Recovery"), (b"VNDRBOOT", "Android Vendor Boot"),
    (b"AVB0", "Android Verified Boot"), (b"CrAU", "Android OTA Payload"),
    (b"\x7fELF", "ELF"), (b"\x1f\x8b", "GZip"), (b"7z\xbc\xaf\x27\x1c", "7-Zip"),
    (b"\xfd7zXZ\x00", "XZ"), (b"\x28\xb5\x2f\xfd", "Zstandard"),
    (b"\x04\x22\x4d\x18", "LZ4"), (b"Rar!\x1a\x07", "RAR"),
    (b"EMMC_BOOT", "MediaTek eMMC Boot"), (b"UFS_BOOT", "MediaTek UFS Boot"),
)


def local_path(value):
    p = Path(value)
    if not p.is_absolute() or str(p).startswith(("\\\\", "//")) or ":" in str(p)[len(p.drive):]:
        raise ValueError("Выберите локальный файл на компьютере.")
    if not p.is_file():
        raise ValueError("Файл недоступен. Проверьте путь и подключение диска.")
    return p


def destination(path):
    p = Path(path)
    ext = p.suffix.lower()
    if ext == ".pac":
        return 3
    if ext in EXT and "scatter" in p.name.casefold():
        return 2
    if p.name.lower() in ("flash_all.bat", "flash_all_except_storage.bat"):
        return 1
    return 6


def checksum(value):
    value = value.strip().casefold()
    if not value:
        return None
    if not re.fullmatch(r"[a-f0-9]{64}|[a-f0-9]{8}", value):
        raise ValueError("Для SHA-256 нужно 64 знака, для CRC32 — 8. Допустимы цифры и буквы A–F.")
    return value


def identify(path, f, size, tick):
    raw = f.read(8192)
    ext = path.suffix.casefold()
    if ext == ".pac":
        pac = read_pac(path)
        return ("UNISOC  /  PAC", f"{pac.product}  ·  {pac.version}  ·  {len(pac.entries)} записей",
                3, pac, None)
    if ext in EXT and ("scatter" in path.name.casefold() or
                       (b"partition_name" in raw and b"physical_start_addr" in raw)):
        sc = read_scatter(path)
        return ("MediaTek  /  Scatter", f"{sc.platform}  ·  {sc.storage}  ·  {len(sc.entries)} разделов",
                2, None, None)
    if raw.startswith(b"MTK_DOWNLOAD_AGENT"):
        from .catalog import da_codes
        codes = da_codes(path)
        message = f"Таблица DA прочитана. Уникальных кодов чипов — {len(codes)}. Совместимость с телефоном требует проверки."
        return "MediaTek  /  Download Agent", message, None, None, None
    if raw[:4] == struct.pack("<I", SPARSE):
        image = inspect_image(path)
        detail = f"После развёртывания — {pretty(image.logical)}  ·  {len(image.spans)} областей данных"
        if image.checksums:
            detail += "  ·  CRC образа совпала"
        return "Android Sparse", detail, None, None, image
    if raw.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        return "ZIP", "", 5 if ext == ".zip" else None, None, None
    if raw.startswith(b"CrAU"):
        return "Android OTA Payload", "", None, None, None
    if raw[1080:1082] == b"\x53\xef":
        kind = "Файловая система ext"
    elif raw[1024:1028] == b"\xe2\xe1\xf5\xe0":
        kind = "EROFS"
    elif raw[1024:1028] == b"\x10\x20\xf5\xf2":
        kind = "F2FS"
    elif raw[257:262] == b"ustar":
        kind = "TAR"
    else:
        kind = next((name for sig, name in MAGIC if raw.startswith(sig)), None)
    if kind:
        return kind, "Формат определён по сигнатуре", None, None, None
    if destination(path) == 1:
        return "Сценарий Fastboot", "Программа не запускала сценарий.", 1, None, None
    return ("Двоичный файл" if size else "Пустой файл",
            "Нет известной сигнатуры. Для проверки сравните контрольную сумму.", None, None, None)


@dataclass(frozen=True)
class Analysis:
    path: Path
    identity: tuple
    kind: str
    note: str
    route: int | None
    sha: str
    crc: str
    measured: str
    directory: zip_index.Directory | None = None
    ota: payload.Manifest | None = None
    ota_issue: str = ""

    def unchanged(self):
        try:
            return stamp(self.path.stat()) == self.identity
        except OSError:
            return False

    def matches(self, value):
        expected = checksum(value)
        if expected is not None:
            return expected == (self.crc.lower() if len(expected) == 8 else self.sha)

    def text(self):
        text = (f"GSMXAR Tool  /  {self.measured}\n{self.path.name}\n{self.kind}\n{self.note}\n"
                f"{self.identity[2]} Б\nSHA-256    {self.sha}\nCRC32      {self.crc}\n")
        if self.ota:
            text += (f"\npayload.bin   ·   {self.ota.summary}\n"
                     f"CrAU v2   ·   Блок {self.ota.block_size} Б   ·   minor {self.ota.minor}\n"
                     "Раздел\tРазмер (Б)\tДанные (Б)\tОперации\tSHA-256 из OTA\tДоступность\n")
            for p in self.ota.partitions:
                text += (f"{p.name}\t{p.size}\t{p.packed}\t{p.methods}\t{p.digest.hex() or '—'}\t"
                         f"{p.reason or 'Доступен'}\n")
        elif self.ota_issue:
            text += f"\npayload.bin   ·   {self.ota_issue}\n"
        return text


def analyze(value, tick=lambda *args: None, *, on_directory=None, on_ota=None):
    path = local_path(value)
    initial = stamp(path.stat())
    size = initial[2]
    error = "Файл изменился во время проверки. Повторите анализ."
    tick(0, size)
    with path.open("rb") as f:
        if stamp(os.fstat(f.fileno())) != initial:
            raise ValueError(error)
        kind, note, route, pac, image = identify(path, f, size, tick)
        directory = None
        if kind == "ZIP":
            try:
                directory = zip_index.read(f, size, lambda: tick(0, size))
            except ValueError as exc:
                # The checksum of a truncated download is useful even without its listing.
                note, route = str(exc), None
            else:
                kind, note = directory.kind, directory.summary
                if not directory.members or directory.warnings:
                    route = None
                if on_directory:
                    on_directory(directory, initial)
        ota, issue = None, ""
        members = [m for m in directory.members if m.name.lower() == "payload.bin"] if directory else []
        if members or kind == "Android OTA Payload":
            try:
                if len(members) > 1:
                    raise ValueError("Найдено несколько payload.bin. Откройте нужный файл отдельно.")
                if members and members[0].warning:
                    raise ValueError("Запись payload.bin в каталоге ZIP некорректна.")
                ota = payload.inspect(f, size, members[0] if members else None, lambda: tick(0, 0))
            except ValueError as exc:
                issue, route = str(exc), None
            else:
                if on_ota:
                    on_ota(ota, initial)
            if not directory:
                note = ota.summary if ota else issue
        if image:
            image.verify_crc(lambda: tick())
        f.seek(0)
        sha, crc, pac_crc, pos = hashlib.sha256(), 0, 0, 0
        embedded_crc = 0
        start = ota.member_offset if ota else None
        while pos < size:
            data = f.read(min(4 << 20, size - pos))
            if not data:
                raise ValueError(error)
            sha.update(data)
            crc = zlib.crc32(data, crc)
            if pac:
                pac_crc = crc16(data[max(0, HEADER - pos):], pac_crc)
            if start is not None:
                a, b = max(0, start - pos), min(len(data), start + ota.entry.size - pos)
                if a < b:
                    embedded_crc = zlib.crc32(memoryview(data)[a:b], embedded_crc)
            pos += len(data)
            tick(pos, size)
        if stamp(os.fstat(f.fileno())) != initial or stamp(path.stat()) != initial:
            raise ValueError(error)
        if start is not None and f"{embedded_crc:08X}" != ota.entry.crc:
            issue, ota, route = "Не совпала CRC32 записи payload.bin. Проверьте ZIP.", None, None
        if pac:
            if pac.payload_crc != pac_crc:
                raise ValueError("CRC содержимого PAC не совпала. Загрузите пакет заново.")
            note += "  ·  CRC заголовка и данных совпала"
    return Analysis(path, initial, kind, note, route, sha.hexdigest(), f"{crc:08X}",
                    datetime.now().strftime("%d.%m.%Y  %H:%M:%S"), directory, ota, issue)
