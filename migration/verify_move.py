"""Verify an encrypted GSMXAR migration offline. No live service or network calls."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import sqlite3
import subprocess
import tarfile
import tempfile


ROOT = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "GSMXAR-Migration"
EXE = r"C:\Program Files\Git\usr\bin\openssl.exe" if os.name == "nt" else "openssl"
KEYS = ROOT / "pc-private"
UPLOADS = ROOT / "public-20261214-211747/api/uploads"


def require(condition, msg):
    if not condition:
        raise ValueError(msg)


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def database(path):
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    try:
        db.execute("pragma trusted_schema=off")
        require(db.execute("pragma integrity_check").fetchall() == [("ok",)], "Integrity check failed")
        tables = {r[0] for r in db.execute("select name from sqlite_master where type='table'")}
        return {name: db.execute(f'select count(*) from "{name}"').fetchone()[0]
                for name in ("reviews", "orders", "users", "wallets", "offenders", "whitelist")
                if name in tables}
    finally:
        db.close()


def relpath(label):
    rel = PurePosixPath(label)
    require(not rel.is_absolute() and ".." not in rel.parts and str(rel) == label and
            ":" not in label and "\\" not in label and len(rel.parts) >= 2 and
            rel.parts[0] in ("site", "guard", "guard-state", "legacy", "etc"), "Invalid archive path")
    return Path(*rel.parts)


def verify(archive, expected, root=ROOT, keys=KEYS, uploads=UPLOADS, stage=None):
    expected = "".join(expected.split()).lower()
    require(sha(archive) == expected, "Wrong SHA-256, compare with VPS")
    if stage is not None:
        require(os.name == "posix" and stage.is_absolute() and not os.path.lexists(stage),
                "Staging needs a new, absolute path on Linux")
    with tempfile.TemporaryDirectory(dir=root if stage is None else stage.parent) as tmp:
        tmp = Path(tmp)
        plain, files = tmp / "move.tgz", tmp / "restore"
        files.mkdir(mode=0o700)
        subprocess.run([EXE, "cms", "-decrypt", "-binary", "-inform", "DER", "-in", str(archive),
                        "-inkey", str(keys / "pc.key"), "-recip", str(keys / "pc.crt"),
                        "-out", str(plain)], check=True, capture_output=True)
        with tarfile.open(plain, "r:gz") as tar:
            entries = tar.getmembers()
            require(len(entries) == len({t.name for t in entries}) and all(t.isfile() for t in entries),
                    "Duplicate or non-file member")
            report = json.load(tar.extractfile("migration.json"))
            require(report["format"] == 1, "Unknown format")
            members = report["sha256"]
            require(set(members) | {"migration.json"} == {t.name for t in entries}, "Incomplete manifest")
            for name, digest in members.items():
                target = files / relpath(name)
                target.parent.mkdir(parents=True, exist_ok=True)
                with tar.extractfile(name) as src, target.open("xb") as dest:
                    shutil.copyfileobj(src, dest)
                require(sha(target) == digest, "Changed archive member")
        for name, digest in report["on_pc"].items():
            path = relpath(name)
            require(len(path.parts) == 3 and path.parts[:2] == ("site", "uploads"),
                    "Unexpected upload path")
            src = uploads / path.name
            require(sha(src) == digest, "Local upload does not match")
            if stage is not None:
                target = files / path
                target.parent.mkdir(parents=True, exist_ok=True)
                with src.open("rb") as f, target.open("xb") as dest:
                    shutil.copyfileobj(f, dest)
                require(sha(target) == digest, "Upload copy mismatch")
        for name, counts in report["databases"].items():
            require(name in members and database(files / relpath(name)) == counts, "Database mismatch")
        missing = list(report["missing"])
        for key, fields in {"site/.env": ("ADMIN_TOKEN", "TG_BOT_TOKEN"),
                            "guard/.env": ("MTKGUARD_BOT_TOKEN", "MTKGUARD_CHAT_ID")}.items():
            if key not in members:
                continue
            names = set()
            for row in (files / key).read_text(encoding="utf-8-sig").splitlines():
                name, _, value = row.partition("=")
                if value.strip().strip("\"'"):
                    names.add(name.strip().removeprefix("export "))
            missing.extend(key + " " + field for field in fields if field not in names)
        if stage is not None:
            require(not missing, "Incomplete migration. Check the report before staging.")
            (files / "migration.json").write_text(json.dumps(report, indent=2))
            files.rename(stage)
        return {"sha256": expected, "verified_files": len(members), "local_uploads": len(report["on_pc"]),
                "databases": report["databases"], "missing": missing,
                "links_recorded": len(report["symlinks"])}


if __name__ == "__main__":
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("archive", type=Path)
    cli.add_argument("sha256")
    cli.add_argument("--keys", type=Path, default=KEYS)
    cli.add_argument("--uploads", type=Path, default=UPLOADS)
    cli.add_argument("--stage", type=Path, help="Optional offline Linux staging directory")
    args = cli.parse_args()
    result = verify(args.archive, args.sha256, keys=args.keys, uploads=args.uploads, stage=args.stage)
    print(json.dumps(result, indent=2))
    if result["missing"]:
        raise SystemExit(2)
