"""Model profiles combine a DA with *its own* optional Auth. Never mix revisions."""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import struct
import sys

from . import trust


def app_data():
    base = os.environ.get("LOCALAPPDATA")
    return (Path(base) if base else Path.home() / ".local/share") / "MTKClientPro" / "v3"


def resources():
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))


def cache():
    return app_data() / "catalog.json"


def da_codes(path):
    # MTK DA directory; a matching ID means "candidate", never a guarantee.
    with Path(path).open("rb") as f:
        start = f.read(0x146)
        trust.require(len(start) == 0x146 and start.startswith(b"MTK_DOWNLOAD_AGENT"),
                      "Файл не является контейнером MediaTek DA.")
        count = struct.unpack_from("<I", start, 0x68)[0]
        stride = 0xD8 if start[0x144:0x146] == b"\xda\xda" else 0xDC
        trust.require(0 < count <= 1024 and 0x6C + count * stride <= os.fstat(f.fileno()).st_size,
                      "Таблица DA обрезана.")
        codes = set()
        for i in range(count):
            f.seek(0x6C + i*stride)
            magic, code = struct.unpack("<HH", f.read(4))
            trust.require(magic == 0xDADA, "Неверная запись DA.")
            if code:
                codes.add(code)
    return codes


def platform_codes(platform):
    """Map a scatter platform name to the DA codes in this exact build."""
    from mtkclient.config.brom_config import hwconfig
    return {c.dacode for c in hwconfig.values() if c.dacode and
            platform in {n.split(" ")[0].upper() for n in (c.name or "").split("/")}}


@dataclass(frozen=True)
class PackageAgent:
    da: Path
    auth: Path | None
    digest: str
    auth_digest: str

    def paths(self):
        trust.require(not self.da.is_symlink() and self.da.is_file() and
                      self.da.stat().st_size <= 128 << 20 and trust.sha(self.da) == self.digest,
                      "DA из пакета изменился. Откройте Scatter заново.")
        if self.auth:
            trust.require(not self.auth.is_symlink() and self.auth.is_file() and
                          self.auth.stat().st_size <= 8 << 20 and trust.sha(self.auth) == self.auth_digest,
                          "Auth из пакета изменился. Откройте Scatter заново.")
        return str(self.da), str(self.auth or "")


def package_agents(scatter):
    """Suggest local candidates, never activate them or import them into the server catalogue.

    The user must explicitly select a package candidate. Never guess which of
    several agents and auth files belong together or follow a reparse point.
    """
    codes = platform_codes(scatter.platform)
    if not codes:
        return ()
    found = []
    root = scatter.path.parent.resolve()
    dirs = [root]
    for sub in ("DA", "Auth", "Download_Agent"):
        folder = root / sub
        if folder.is_dir() and not folder.is_symlink() and folder.resolve() == folder:
            dirs.append(folder)
    for folder in dirs:
        candidates, auth = [], []
        try:
            for i, p in enumerate(folder.iterdir()):
                if i > 2048:
                    candidates.clear()
                    break
                if p.suffix.lower() not in (".bin", ".da", ".auth"):
                    continue
                if not p.is_file() or p.is_symlink() or p.resolve() != p:
                    continue
                if p.suffix.lower() == ".auth":
                    auth.append(p)
                elif p.suffix.lower() == ".da" or re.search(r"(?:^|[_\-.])da(?:\d|[_\-.]|$)|download[_-]?agent", p.name, re.I):
                    candidates.append(p)
            if not candidates or len(candidates) > 12 or len(auth) > 1 or (auth and len(candidates) != 1):
                continue
            if auth and not 0 < auth[0].stat().st_size <= 8 << 20:
                continue
            for da in sorted(candidates):
                try:
                    if da.stat().st_size <= 128 << 20 and codes.intersection(da_codes(da)):
                        found.append(PackageAgent(da, auth[0] if auth else None, trust.sha(da),
                                                  trust.sha(auth[0]) if auth else ""))
                except (ValueError, OSError, struct.error):
                    continue
        except OSError:
            continue
    return tuple(found)


def _serial(role):
    try:
        return int((app_data() / (role + ".serial")).read_text("ascii"))
    except (OSError, ValueError):
        return 0


def remember(role, payload):
    trust.require(role in ("release", "catalog"))
    if payload["serial"] > _serial(role):
        trust.write_atomic(app_data() / (role + ".serial"), str(payload["serial"]).encode("ascii"))


def local():
    # The included list covers stock agents only. A server outage must not
    # disable the bundled fallback or expose downloaded credentials offline.
    payload = trust.verify((resources() / "pro3/catalog.json").read_bytes(), "catalog")
    return [p for p in payload["models"] if p["bundled"] and not p["auth"]]


def refresh(session):
    trust.require(session, "Для сетевого каталога войдите в Guard.")
    payload, data = trust.get_metadata("catalog", session, _serial("catalog"))
    remember("catalog", payload)
    # Store only metadata, never Auth files, in the persistent cache.
    trust.write_atomic(cache(), data)
    return payload["models"]


def source_title(profile):
    if profile["tested"]:
        return "Проверен на модели"
    if profile["bundled"]:
        return "По чипу"
    return "Проверены файлы"


def matches(profile, scatter):
    if not scatter:
        return True
    if profile["platform"] != scatter.platform:
        return False
    projects = profile["projects"]
    if not projects:
        # Display model shortcuts without a reliable project only in the full
        # directory. A foreign model sharing the SoC is not an exact match.
        return not profile.get("bundled") or profile["id"] == profile["platform"].lower()
    return scatter.project.casefold() in {item.casefold() for item in projects}


def resolve(profile, dest, session=None, progress=None):
    """Both descriptor checks must pass before changing either UI path."""
    trust.validate_profile(profile)
    root = Path(dest)
    da, auth = None, None
    if profile["bundled"]:
        path = resources() / "mtkclient" / "Loader" / profile["bundled"]
        if path.is_file():
            da = trust.validate_file(path, profile["da"])
    if da is None:
        da = trust.download(profile["da"], root / "DA.bin", session, progress)
    da_codes(da)
    if profile["auth"]:
        auth = trust.download(profile["auth"], root / "OEM.auth", session, progress)
    return str(da), str(auth or "")
