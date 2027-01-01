"""Assemble the owner's private local collection. Never included in the public executable."""
from __future__ import annotations
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys
import urllib.parse
from pro3 import preloaders

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "build/gx-library"
OWNER = ROOT / "Preloaders-1.2"


def sha(p):
    with p.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def generate(test=False):
    out = DATA if test else OWNER
    assert out.resolve() == out and out.is_relative_to(ROOT)
    out.mkdir(exist_ok=True)
    records = []
    package_hashes = []
    with (DATA/"Stock.csv").open("r", encoding="utf-8-sig", newline="") as stream:
        csv_rows = list(csv.reader(stream, delimiter=";"))[1:]
    profiles = preloaders.profiles()
    tables = {p.digest:p for p in profiles if p.stock}
    aliases = {(p.code, p.build, p.digest, p.title):p.aliases for p in profiles if p.stock}
    from .gx_preloader_library import local_labels
    for row in csv_rows:
        title, code, version, date, path, length, digest, how, emi, url = row
        assert urllib.parse.urlsplit(url).hostname == "cdnorg.d.miui.com" and url.startswith("https://")
        item = Path(path)
        assert not item.is_absolute() and len(item.parts) == 3 and item.parts[0] == "factory"
        assert all(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", s) for s in item.parts)
        assert item.suffix.lower() in (".img", ".bin")
        source = DATA / item
        target = out / item
        assert source.resolve() == source and target.resolve() == target
        assert source.stat().st_size == int(length) and sha(source) == digest
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            with source.open("rb") as s, target.open("xb") as t:
                shutil.copyfileobj(s, t)
        assert sha(target) == digest
        package_hashes.append((digest, item.as_posix()))
        if emi:
            data = preloaders.table_bytes(target.read_bytes())
            assert hashlib.sha256(data).hexdigest()==emi and emi in tables
            project, revision, _ = preloaders.table_info(data)
        else:
            project, revision = "", 0
        row[4] = item.as_posix()
        words = aliases.get((code, version, emi, title), local_labels(title))
        records.append(row+[project, f"{revision:02}", " ".join(words)])
    assert len(records)==len({r[4] for r in records})
    assert {r[8] for r in records if r[8]} == set(tables)
    records.sort(key=lambda r:r[3],reverse=True)
    records.sort(key=lambda r:r[0].lower())
    data=json.dumps(records,ensure_ascii=False,separators=(",",":")).replace("<","\\u003c").replace(">","\\u003e").replace("&","\\u0026")
    page=(ROOT/"ops/gx_library.html").read_text("utf8").replace("__DATA__", data)
    (out/"index.html").write_text(page, encoding="utf8",newline="\n")
    for filename in ("Stock.csv","Profiles.csv"):
        if not test:
            shutil.copyfile(DATA/filename, out/filename)
    if not test:
        for name in ("Stock.csv","Profiles.csv","index.html"):
            package_hashes.append((sha(out/name),name))
        (out/"SHA256SUMS.txt").write_text("".join(f"{h}  {p}\n" for h,p in sorted(package_hashes)),encoding="utf-8",newline="\n")
        assert len(list((out/"factory").glob("*/*"))) == len(records)
    print("Local original files",len(records),"bytes",sum(int(x[5]) for x in records),"unique",len({x[6] for x in records}))
    print("Per source",Counter(x[7] for x in records),"codes",len({x[1] for x in records}), "distinct packages",len({x[9] for x in records}))
    print("DRAM",len(profiles),"selectable",sum(not x.limitation for x in profiles),"unique tables",len({x.digest for x in profiles}))
    print("Archive",out)


if __name__=="__main__":
    generate("--test" in sys.argv)
