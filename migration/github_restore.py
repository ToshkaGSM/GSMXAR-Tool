"""Local Windows preparation and verification of encrypted GSMXAR database copies."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tarfile
import tempfile


ROOT = Path(os.environ["LOCALAPPDATA"]) / "GSMXAR-Migration"
EXE = Path(r"C:\Program Files\Git\usr\bin\openssl.exe")
KEYS = ROOT / "pc-private"
DBS = {"gsmxar.db", "moderation.db"}


def prepare(keys=KEYS):
    key, cert = keys / "pc.key", keys / "pc.crt"
    if not keys.exists():
        keys.mkdir()
        subprocess.run([str(EXE), "req", "-newkey", "rsa:3072", "-x509", "-nodes",
                        "-subj", "/CN=GSMXAR SQLite migration", "-days", "3650",
                        "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
    if not key.is_file() or not cert.is_file():
        raise RuntimeError("Missing key or certificate. Do not overwrite the originals.")
    pub = subprocess.check_output([str(EXE), "pkey", "-in", str(key), "-pubout"])
    if pub != subprocess.check_output([str(EXE), "x509", "-in", str(cert), "-pubkey", "-noout"]):
        raise RuntimeError("Mismatched key and certificate")
    return cert.read_text(encoding="ascii")


def inspect(path):
    with path.open("rb") as f:
        if f.read(16) != b"SQLite format 3\0":
            raise ValueError("Invalid SQLite file")
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    try:
        db.execute("pragma trusted_schema=off")
        if db.execute("pragma integrity_check").fetchall() != [("ok",)]:
            raise ValueError("Integrity check failed: " + path.name)
        names = {r[0] for r in db.execute("select name from sqlite_master where type='table'")}
        counts = {name: db.execute(f'select count(*) from "{name}"').fetchone()[0]
                  for name in ("reviews", "users", "orders") if name in names}
        if not names or (path.name == "gsmxar.db" and not counts.get("reviews")):
            raise ValueError("Unexpected empty database " + path.name)
        return counts
    finally:
        db.close()


def restore(source, expected, root=ROOT, keys=KEYS):
    with source.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    if digest != "".join(expected.split()).lower():
        raise ValueError("SHA-256 mismatch. Compare the entire checksum with VNC.")
    output = root / ("SQLite-" + digest[:16])
    if output.exists():
        raise FileExistsError(output)
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        dbdir = Path(tmp) / "snapshots"
        dbdir.mkdir()
        archive = Path(tmp) / "db.tgz"
        subprocess.run([str(EXE), "cms", "-decrypt", "-binary", "-inform", "DER",
                        "-recip", str(keys / "pc.crt"), "-inkey", str(keys / "pc.key"),
                        "-in", str(source), "-out", str(archive)], check=True, capture_output=True)
        checks = {}
        pending = DBS | {"uploads.json"}
        with tarfile.open(archive, "r:gz") as tar:
            for entry in tar:
                if not entry.isfile() or entry.name not in pending:
                    raise ValueError("Unexpected archive member")
                pending.remove(entry.name)
                path = dbdir / entry.name
                with tar.extractfile(entry) as src, path.open("xb") as dst:
                    shutil.copyfileobj(src, dst)
                if entry.name in DBS:
                    checks[entry.name] = inspect(path)
        if pending:
            raise ValueError("Missing database or uploads manifest")
        info = {"sha256": digest, "integrity_check": "ok", "tables": checks}
        (dbdir / "checks.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
        dbdir.rename(output)
        return output, info


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("file", type=Path)
    cli.add_argument("sha256", nargs="?")
    args = cli.parse_args()
    folder, result = restore(args.file, args.sha256 or input("SHA-256 from VNC > "))
    print(folder)
    print(json.dumps(result, indent=2))
