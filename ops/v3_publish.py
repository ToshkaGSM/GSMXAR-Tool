"""Build signed content on the publisher PC. This module never ships to clients."""
from __future__ import annotations

import argparse
import base64
import json
from pathlib import Path
import shutil
import time

from mtkclient.config.brom_config import hwconfig
from pro3 import RELEASE, trust
from pro3.catalog import da_codes
from ops.v3_keys import key, pub

ROOT = Path(__file__).resolve().parents[1]

# Human-readable shortcuts for known platforms. These are always labelled
# "По чипу" in the UI and never promoted to a tested DA/Auth pair.
MODELS = [
    ("redmi-9a", "Xiaomi Redmi 9A", "MT6765", ["dandelion"]),
    ("redmi-9c", "Xiaomi Redmi 9C", "MT6765", ["angelica", "angelican"]),
    ("redmi-note-9", "Xiaomi Redmi Note 9", "MT6768", ["merlin", "merlinx"]),
    ("redmi-9", "Xiaomi Redmi 9", "MT6768", ["lancelot"]),
    ("honor-8a", "Honor 8A", "MT6765", []),
    # BoardConfig.mk in LineageOS/android_device_<vendor>_<project> and
    # lineage_wiki/_data/devices. A shared board is one search result.
    ("redmi-note-8-pro", "Xiaomi Redmi Note 8 Pro", "MT6785", ["begonia"]),
    ("redmi-note-10s", "Redmi Note 10S / POCO M5s", "MT6785", ["rosemary"]),
    ("redmi-12c", "Redmi 12C / POCO C55", "MT6768", ["earth"]),
    ("redmi-13c", "Redmi 13C 4G / POCO C65", "MT6768", ["gale"]),
    ("xiaomi-12t", "Xiaomi 12T", "MT6895", ["plato"]),
    ("poco-x4-gt", "POCO X4 GT / Note 11T Pro / K50i", "MT6895", ["xaga"]),
    ("moto-g-pure", "Motorola Moto G Pure", "MT6765", ["ellis"]),
    ("moto-g15", "Motorola Moto G15 / G15 Power / G05", "MT6768", ["lamu"]),
    ("moto-edge-40", "Motorola Edge 40", "MT6893", ["lyriq"]),
    ("amazon-fire-8", "Amazon Fire HD 8 / 8 Plus (2020)", "MT8168", ["onix"]),
    ("amazon-fire-7", "Amazon Fire 7 (2022)", "MT8168", ["quartz"]),
    ("daylight-dc1", "Daylight DC-1", "MT6789", ["jagar"]),
    # Xiaomi's fleur-s-oss board is based on mt6781.
    ("redmi-note-11s", "Redmi Note 11S / POCO M4 Pro 4G", "MT6781", ["fleur"]),
]
LOADER = ROOT / "mtkclient/Loader"


def signed(role, payload, days=180):
    signer = key(role)
    if pub(signer) != trust.PUBLIC[role]:
        raise RuntimeError("The signing account does not match the client public key.")
    now = int(time.time())
    p = {**payload, "kind": role, "schema": 1, "serial": time.time_ns() // 1000000,
         "issued": now, "expires": now + days * 86400}
    sig = base64.b64encode(signer.sign(trust.message(role, p))).decode("ascii")
    result = trust.canonical({"payload": p, "signature": sig})
    trust.verify(result, role)
    return result


def builtins():
    sources = {}
    seen = {}
    for filename in ("MTK_DA_V5.bin", "MTK_DA_V6.bin", "MTK_AllInOne_DA_mt6590.bin"):
        path = LOADER / filename
        codes = da_codes(path)
        v = 6 if filename == "MTK_DA_V6.bin" else 5
        obj = trust.descriptor(path)
        sources[obj["sha256"]] = path
        for c in hwconfig.values():
            if c.damode != v or c.dacode not in codes:
                continue
            # Match DAconfig's actual 65xx loader selection as well as the
            # container directory. A chip id alone is insufficient.
            if bool(c.dacode & 0xFF00 == 0x6500 and c.dacode != 0x6580) != ("mt6590" in filename):
                continue
            for raw in c.name.split("/"):
                platform = raw.split(" ")[0].upper()
                if not trust.PLATFORM.fullmatch(platform):
                    continue
                seen[platform] = (filename, obj)
    profiles = []
    for ident, model, platform, projects in MODELS + [
            (plat.lower(), "MediaTek " + plat, plat, []) for plat in sorted(seen)]:
        filename, obj = seen[platform]
        profiles.append(dict(id=ident, model=model, platform=platform, projects=projects, da=obj, auth=None,
                             bundled=filename, origin="mtkclient / "+filename, tested=False))
    return profiles, sources


def add_oem(source, profiles, sources):
    for subdir in sorted(source.iterdir()):
        if not subdir.is_dir():
            continue
        row = json.loads((subdir / "profile.json").read_text("utf-8-sig"))
        row.update(id=subdir.name, bundled="", auth=None)
        for name, file in (("da", "DA.bin"), ("auth", "OEM.auth")):
            path = subdir / file
            if name == "auth" and not path.exists():
                continue
            if path.is_symlink() or source.resolve() not in path.resolve().parents:
                raise ValueError(f"Unexpected path {path.name}")
            if name == "da":
                codes = da_codes(path)
                matches = [c for c in hwconfig.values() if row["platform"] in
                           {n.split(" ")[0].upper() for n in (c.name or "").split("/")}]
                if not any(c.dacode in codes for c in matches):
                    raise ValueError(f"No matching DA record for {row['platform']}")
            obj = trust.descriptor(path)
            row[name] = obj
            sources[obj["sha256"]] = path
        trust.validate_profile(row)
        profiles.append(row)


def copy_to(src, target, info):
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        shutil.copyfile(src, target)
    trust.validate_file(target, info)


def build_catalog(directory, oem=None, embed=False):
    profiles, sources = builtins()
    if embed:
        trust.write_atomic(ROOT / "pro3/catalog.json", signed("catalog", {"models": profiles}, 365))
    if oem:
        add_oem(oem, profiles, sources)
    manifest = signed("catalog", {"models": profiles}, 365)
    for row in profiles:
        for name in ("da", "auth"):
            if d := row[name]:
                digest = d["sha256"]
                copy_to(sources[digest], directory / "files" / digest, d)
        trust.write_atomic(directory / "auth" / row["id"] / "profile.json", trust.canonical(row))
    trust.write_atomic(directory / "catalog.json", manifest)
    print(f"Catalog OK: {len(profiles)} profiles, {len(sources)} unique files.")


def build_release(directory, exe, notes):
    trust.check_pe(exe)
    info = trust.descriptor(exe)
    payload = {"version": ".".join(map(str, RELEASE)), "notes": notes, "file": info}
    data = signed("release", payload, 365)
    copy_to(exe, directory / "files" / info["sha256"], info)
    trust.write_atomic(directory / "release.json", data)
    print(f"Release OK: {payload['version']} / {info['sha256']}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=ROOT / "build/v3-channel")
    parser.add_argument("--catalog", action="store_true")
    parser.add_argument("--embed", action="store_true")
    parser.add_argument("--oem", type=Path)
    parser.add_argument("--release", type=Path)
    parser.add_argument("--notes")
    ns = parser.parse_args()
    if ns.catalog:
        build_catalog(ns.out, ns.oem, ns.embed)
    if ns.release:
        if not ns.notes:
            parser.error("--notes is required with --release")
        build_release(ns.out, ns.release, ns.notes)
    if not ns.release and not ns.catalog:
        parser.error("Choose --catalog or --release")


if __name__ == "__main__":
    main()
