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


def zip_summary(f, size):
    """Read only the bounded end-of-directory record. Never expand ZIP members."""
    f.seek(max(0, size - 65557))
    tail = f.read(65557)
    at = tail.rfind(b"PK\x05\x06")
    if at < 0 or len(tail) < at + 22:
        return "Конец каталога не найден. Проверьте, все ли части ZIP скачаны."
    disk, start, here, count, length, offset, comment = struct.unpack_from("<4H2IH", tail, at + 4)
    if at + 22 + comment != len(tail):
        return "Не удалось прочитать каталог ZIP."
    if count == 65535 or offset == 0xffffffff or length == 0xffffffff:
        return "ZIP64. Содержимое не распаковывалось."
    if disk or start or count != here:
        return "Многотомный архив. Проверяется только выбранный файл."
    if offset + length > size - 22 - comment:
        return "Размер каталога ZIP выходит за границы файла."
    return f"Записей в каталоге ZIP — {count}. Содержимое не распаковывалось."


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
        return "ZIP", zip_summary(f, size), None, None, None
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
        return (f"GSMXAR Tool  /  {self.measured}\n{self.path.name}\n{self.kind}\n{self.note}\n"
                f"{self.identity[2]} Б\nSHA-256    {self.sha}\nCRC32      {self.crc}\n")


def analyze(value, tick=lambda *args: None):
    path = local_path(value)
    initial = stamp(path.stat())
    size = initial[2]
    error = "Файл изменился во время проверки. Повторите анализ."
    tick(0, size)
    with path.open("rb") as f:
        if stamp(os.fstat(f.fileno())) != initial:
            raise ValueError(error)
        kind, note, route, pac, image = identify(path, f, size, tick)
        if image:
            image.verify_crc(lambda: tick())
        f.seek(0)
        sha, crc, payload, pos = hashlib.sha256(), 0, 0, 0
        while pos < size:
            data = f.read(min(4 << 20, size - pos))
            if not data:
                raise ValueError(error)
            sha.update(data)
            crc = zlib.crc32(data, crc)
            if pac:
                payload = crc16(data[max(0, HEADER - pos):], payload)
            pos += len(data)
            tick(pos, size)
        if stamp(os.fstat(f.fileno())) != initial or stamp(path.stat()) != initial:
            raise ValueError(error)
        if pac:
            if pac.payload_crc != payload:
                raise ValueError("CRC содержимого PAC не совпала. Загрузите пакет заново.")
            note += "  ·  CRC заголовка и данных совпала"
    return Analysis(path, initial, kind, note, route, sha.hexdigest(), f"{crc:08X}",
                    datetime.now().strftime("%d.%m.%Y  %H:%M:%S"))
