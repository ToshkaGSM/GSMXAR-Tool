"""Inspect recovery ZIPs locally. Never extract files or run an installer on the PC."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import struct
import zipfile
import zlib

from .firmware import stamp
from .inspect_file import local_path
from .zip_index import bounds

META = "META-INF/com/android/metadata"
INSTALLER = "META-INF/com/google/android/update-binary"
CHUNK = 2 << 20
MAX_FILES = 32_000
MAX_DIRECTORY = 12 << 20
MAX_EXPANDED = 96 << 30
MAX_ZIPS = 16
CHANGED = "Архив изменился или был заменён. Добавьте ZIP заново."
BAD_ZIP = "Не удалось проверить ZIP. Проверьте целостность архива и загрузите его заново."


@dataclass(frozen=True)
class Package:
    path: Path
    identity: tuple
    sha256: str
    kind: str
    targets: tuple[str, ...]
    entries: int
    wipe: bool = False
    incremental: bool = False

    @property
    def size(self):
        return self.identity[2]

    @property
    def installable(self):
        return self.kind in ("OTA A/B", "Recovery ZIP")

    def unchanged(self):
        try:
            return stamp(self.path.stat()) == self.identity
        except OSError:
            return False

    def compare(self, expected):
        value = expected.strip().lower()
        if value:
            if not re.fullmatch(r"[a-f0-9]{64}", value):
                raise ValueError("Для SHA-256 нужны 64 шестнадцатеричных знака.")
            if self.sha256 != value:
                raise ValueError("SHA-256 не совпадает. Проверьте источник архива.")


def _path(value):
    path = local_path(value)
    if path.suffix.lower() != ".zip" or not str(path).isprintable():
        raise ValueError("Выберите локальный ZIP с обычным именем файла.")
    # Resolve links before constructing or showing a plan. Do not follow a link to a share.
    return local_path(path.resolve(strict=True))


def _bounds(stream, size):
    if stream.read(4) != b"PK\x03\x04":
        raise ValueError("Выберите непустой ZIP без исполняемой оболочки.")
    count, _ = bounds(stream, size, MAX_FILES, MAX_DIRECTORY)
    if not count:
        raise ValueError("Архив пуст.")
    return count


def _check_entries(entries, count):
    if len(entries) != count:
        raise ValueError(BAD_ZIP)
    seen, expanded = set(), 0
    for item in entries:
        name = item.filename
        if (not name or name != item.orig_filename or "\\" in name or name.startswith("/") or
                ":" in name or ".." in name.split("/") or name in seen or not name.isprintable()):
            raise ValueError("В ZIP есть повторяющиеся или недопустимые пути.")
        if item.flag_bits & 1:
            raise ValueError("Зашифрованный ZIP нельзя установить через рекавери.")
        if item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise ValueError("Неподдерживаемый метод сжатия. Нужен ZIP со сжатием Deflate или без сжатия.")
        if item.is_dir() and item.file_size:
            raise ValueError(BAD_ZIP)
        if name == META and item.file_size > 128 * 1024:
            raise ValueError("Слишком большой файл метаданных OTA.")
        expanded += item.file_size
        seen.add(name)
    if expanded > MAX_EXPANDED:
        raise ValueError("После распаковки объём ZIP превысил бы 96 ГБ.")
    if not expanded:
        raise ValueError("Архив пуст.")
    return expanded


def _verify_members(archive, entries, tick, work):
    """Stream decompressed bytes through ZipExtFile for CRC verification, with bounded buffers."""
    raw, payload, binary, done = bytearray(), None, False, 0
    for item in entries:
        name = item.filename
        if name == INSTALLER:
            binary = item.file_size > 0
        with archive.open(item) as src:
            read = 0
            while chunk := src.read(CHUNK):
                if name == META:
                    raw.extend(chunk)
                if name == "payload.bin" and read == 0:
                    payload = chunk[:4]
                read += len(chunk)
                done += len(chunk)
                tick(done, work)
            if read != item.file_size:
                raise ValueError(BAD_ZIP)
    meta = {}
    for row in raw.decode("utf-8", "replace").splitlines():
        key, sep, value = row.strip().partition("=")
        if sep and key in ("pre-device", "ota-wipe", "pre-build", "pre-build-incremental"):
            if key in meta and meta[key] != value:
                raise ValueError("Противоречивые метаданные OTA.")
            meta[key] = value
    targets = tuple(dict.fromkeys(meta.get("pre-device", "").split("|"))) if meta.get("pre-device") else ()
    if len(targets) > 48 or any(not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", n) for n in targets):
        raise ValueError("Неверное обозначение устройства в метаданных OTA.")
    kind = "OTA A/B" if payload == b"CrAU" else "Recovery ZIP" if binary else "Обычный ZIP"
    wipe = meta.get("ota-wipe", "").lower() in ("yes", "true", "1")
    return kind, targets, wipe, bool(meta.get("pre-build") or meta.get("pre-build-incremental"))


def _digest(stream, size, tick, offset=0):
    stream.seek(0)
    sha = hashlib.sha256()
    position = 0
    while position < size:
        block = stream.read(min(CHUNK, size-position))
        if not block:
            raise ValueError(CHANGED)
        position += len(block)
        sha.update(block)
        tick(offset+position, offset+size)
    return sha.hexdigest()


def inspect(value, tick=lambda *_: None):
    path = _path(value)
    identity = stamp(path.stat())
    size = identity[2]
    tick(0, 0)
    try:
        # A writer must not change the installer between reading metadata and hashing.
        with _readonly(path) as stream:
            if stamp(os.fstat(stream.fileno())) != identity:
                raise ValueError(CHANGED)
            count = _bounds(stream, size)
            with zipfile.ZipFile(stream) as archive:
                entries = archive.infolist()
                expanded = _check_entries(entries, count)
                kind, targets, wipe, incremental = _verify_members(archive, entries, tick, expanded+size)
            digest = _digest(stream, size, tick, expanded)
            if stamp(os.fstat(stream.fileno())) != identity or stamp(path.stat()) != identity:
                raise ValueError(CHANGED)
    except (zipfile.BadZipFile, NotImplementedError, zlib.error, EOFError, struct.error, UnicodeError) as exc:
        raise ValueError(BAD_ZIP) from exc
    return Package(path, identity, digest, kind, targets, count, wipe, incremental)


def _readonly(path):
    if os.name != "nt":
        return path.open("rb")
    # Keep the exact verified object read-only while the ADB client opens the path itself.
    import ctypes
    from ctypes import wintypes
    import msvcrt
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    create.restype = wintypes.HANDLE
    handle = create(str(path), 0x80000000, 1, None, 3, 0x08000000, None)
    if handle == wintypes.HANDLE(-1).value:
        raise OSError("Не удалось открыть ZIP только для чтения. Закройте программы, изменяющие файл.")
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        kernel.CloseHandle(wintypes.HANDLE(handle))
        raise
    return os.fdopen(fd, "rb")


@contextmanager
def verified(package, tick):
    if not package.unchanged() or _path(package.path) != package.path:
        raise ValueError(CHANGED)
    with _readonly(package.path) as stream:
        if (stamp(os.fstat(stream.fileno())) != package.identity or
                _digest(stream, package.size, tick) != package.sha256 or not package.unchanged()):
            raise ValueError(CHANGED)
        yield
        if not package.unchanged():
            raise ValueError("ZIP изменён при передаче. Проверьте результат на телефоне.")
