"""Offline MediaTek memory profiles. Never expose a selected table as a flash image."""
from __future__ import annotations

from base64 import b64decode
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import json
import re
import struct
import zlib

from .catalog import resources
from .firmware import check, gfh_length

PACK_NAME = "pro3/assets/preloaders.gxz"
PACK_SHA = "8e936a726de3eeb84e3cb44f10f55bfabc47f0ceba630af90d803288e4bd7af1"
MAGIC = b"MTK_BLOADER_INFO_v"
GFH = b"MMM\x018\0\0\0"
ENTRY_SIZES = frozenset((84, 140, 144, 160, 168, 176, 184, 188))
MAX_EMI = 64 << 10
INVALID = "Повреждён каталог профилей DRAM. Проверьте комплект программы."


def _u32(data, offset):
    check(0 <= offset <= len(data)-4, "Обрезан заголовок прелоудера.")
    return struct.unpack_from("<I", data, offset)[0]


def table_info(data):
    check(112 < len(data) <= MAX_EMI and data.startswith(MAGIC)
          and data[18:20].isdigit() and data[88:92] == b"V116" and data[100:108] == b"MTK_BIN\0",
          "Нет поддерживаемой таблицы инициализации DRAM.")
    check(GFH not in data, "В таблице памяти найдены посторонние данные.")
    project = data[27:88].split(b"\0", 1)[0].decode("ascii", "replace").strip()
    check(re.fullmatch(r"preloader_[a-zA-Z0-9._ -]+\.bin", project), "Неизвестный проект в таблице DRAM.")
    count = _u32(data, 108)
    check(0 < count <= 512 and (len(data)-112) % count == 0 and
          (len(data)-112) // count in ENTRY_SIZES, "Неполная или неподдерживаемая таблица DRAM.")
    return project[10:-4].strip(), int(data[18:20]), count


def table_bytes(data):
    """Select the bounded, non-executable MTK_BIN table from an OEM image or a raw table."""
    check(0 < len(data) <= 4 << 20, "Проверьте размер прелоудера.")
    if not data.startswith(MAGIC):
        if data.startswith(GFH):
            offset = 0
        else:
            check(data.startswith((b"EMMC_BOOT\0", b"COMBO_BOOT", b"UFS_BOOT\0")), "Неизвестный формат прелоудера.")
            offset = data.find(GFH, 512, 16_384+8)
            check(offset >= 512 and offset % 512 == 0, "Нет выровненного заголовка FILE_INFO.")
        image = data[offset:]
        length = gfh_length(image)
        end = length - _u32(image, 44)
        size = _u32(image, end-4)
        if not size:
            end -= 2048
            size = _u32(image, end-4)
        check(112 < size <= MAX_EMI and size+4 <= end-_u32(image, 40),
              "В образе не найдена таблица DRAM поддерживаемого формата.")
        data = image[end-4-size:end-4]
    table_info(data)
    return data


@dataclass(frozen=True, slots=True)
class Profile:
    uid: str
    title: str
    code: str
    brand: str
    build: str
    source: str
    variant: str
    chip: str
    names: tuple[str, ...]
    aliases: tuple[str, ...]
    digest: str
    project: str
    version: int
    count: int

    @property
    def label(self):
        key = self.build or self.digest[:8].upper()
        return f"{self.title}  ·  {self.code}  ·  {key}"

    @property
    def search(self):
        return " ".join((self.title, self.code, self.project, self.brand, self.source, self.build, self.variant,
                         self.chip, *self.names, *self.aliases, f"v{self.version:02}")).casefold()

    @property
    def stock(self):
        return self.source == "Xiaomi OTA"

    @property
    def limitation(self):
        return unavailable(self.chip)


@lru_cache(maxsize=128)
def unavailable(chip):
    if not chip:
        return ""
    from mtkclient.config.brom_config import DAmodes, hwconfig
    modes = {v.damode for v in hwconfig.values() if
             chip in {name.split(" ")[0].upper() for name in (v.name or "").split("/")}}
    if DAmodes.XFLASH not in modes:
        return f"{chip}   ·   Для этой платформы в программе нет XFlash. Профиль приведён для справки."
    return ""


def row_id(row):
    return hashlib.sha256(json.dumps(row, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()[:24]


def decode(raw):
    check(len(raw) <= 4 << 20 and hashlib.sha256(raw).hexdigest() == PACK_SHA, INVALID)
    try:
        parser = zlib.decompressobj()
        doc = parser.decompress(raw, 12 << 20)
        check(parser.eof and not parser.unused_data, INVALID)
        content = json.loads(doc)
        check(content["format"] == 1, INVALID)
        rows, tables, metadata = {}, {}, {}
        for sha, encoded in content["tables"].items():
            value = b64decode(encoded, validate=True)
            check(hashlib.sha256(value).hexdigest() == sha, INVALID)
            metadata[sha] = table_info(value)
            tables[sha] = value
        for item in content["profiles"]:
            key = row_id(item)
            check(key not in rows, INVALID)
            project, version, count = metadata[item["digest"]]
            rows[key] = Profile(uid=key, project=project, version=version, count=count,
                                **{k: tuple(v) if k in ("names", "aliases") else v for k, v in item.items()})
        check(rows and set(tables) == {r.digest for r in rows.values()}, INVALID)
        return rows, tables
    except (ValueError, KeyError, TypeError, zlib.error, AttributeError) as exc:
        raise ValueError(INVALID) from exc


@lru_cache(maxsize=1)
def _load():
    path = resources()/PACK_NAME
    try:
        check(path.is_file() and path.stat().st_size <= 4 << 20, INVALID)
        return decode(path.read_bytes())
    except OSError as exc:
        raise ValueError(INVALID) from exc


def profiles():
    return tuple(_load()[0].values())


def lookup(key):
    check(isinstance(key, str), INVALID)
    profile = _load()[0].get(key)
    check(profile is not None, "Профиль DRAM отсутствует в этой версии программы.")
    return profile


def selected(spec):
    """Resolve in the worker by pinned identifier. A JSON job may never supply bytes."""
    check(spec.get("action") == "service" and not spec.get("emi") and not spec.get("scatter") and
          not spec.get("boot_confirm"), "Профиль DRAM нельзя использовать для записи загрузчика.")
    row = lookup(spec["emi_profile"])
    check(not row.limitation, row.limitation)
    data = _load()[1][row.digest]
    check(row.digest == spec.get("emi_sha") == hashlib.sha256(data).hexdigest(), INVALID)
    return data


def verify_platform(profile, platforms):
    # Reject known mismatches. Never infer hardware compatibility from a partial marketing name.
    if profile.chip:
        check(profile.chip in platforms,
              f"В профиле указана платформа {profile.chip}. Проверьте модель и ревизию телефона.")
