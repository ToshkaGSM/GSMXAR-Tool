"""Compare a final one-time CMS export against the deployed snapshot on the PC.

The original files stay encrypted on disk. No row contents are printed.
"""
import argparse
import hashlib
import io
import json
import sqlite3
import tarfile
import zipfile
from pathlib import Path

from adminvps_pack import BUNDLE, DIGEST, decrypt, require, sha


DATABASES = ("site/gsmxar.db", "site/moderation.db", "guard/mtkguard.sqlite3")


def describe(data):
    database = sqlite3.connect(":memory:")
    try:
        database.deserialize(data)
        database.execute("pragma trusted_schema=off")
        database.execute("pragma query_only=on")
        require(database.execute("pragma integrity_check").fetchall() == [("ok",)], "Corrupt SQLite file")
        require(not database.execute("pragma foreign_key_check").fetchall(), "Broken references")
        # Compare SQL content rather than physical pages or SQLite change counters.
        hasher = hashlib.sha256()
        for line in database.iterdump():
            buf = line.encode()
            hasher.update(len(buf).to_bytes(8, "big") + buf)
        return hasher.digest()
    finally:
        database.close()


def inspect(cipher):
    with tarfile.open(fileobj=io.BytesIO(decrypt(cipher)), mode="r:gz") as records:
        report = json.load(records.extractfile("migration.json"))
        require(not report["missing"], "Export is incomplete")
        entries = dict(report["on_pc"])
        for name, checksum in report["sha256"].items():
            if not name.startswith(("site/", "guard/", "guard-state/")):
                continue
            data = records.extractfile(name).read()
            require(hashlib.sha256(data).hexdigest() == checksum, "Checksum mismatch inside archive")
            entries[name] = describe(data) if name in DATABASES else checksum
        require(all(name in entries for name in DATABASES), "Required database missing")
        return entries


def compare(file, checksum):
    require(sha(BUNDLE) == DIGEST, "Baseline snapshot changed")
    require(sha(file) == checksum.lower(), "Final export SHA256 mismatch")
    with zipfile.ZipFile(BUNDLE) as z:
        original = inspect(z.read("server.cms"))
    final = inspect(file.read_bytes())
    altered = {name for name in set(original) | set(final) if original.get(name) != final.get(name)}
    for db in DATABASES:
        print("CHANGED" if db in altered else "MATCH", db)
    print("Other modified files:", len(altered.difference(DATABASES)))
    if altered:
        raise SystemExit("Changes detected. Synchronize before enabling writes.")
    print("Site files, uploads and Guard match the original snapshot.")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("cms", type=Path)
    cli.add_argument("sha256", help="Digest displayed by move.py on the old VPS")
    args = cli.parse_args()
    compare(args.cms, args.sha256)
