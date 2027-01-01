"""Replace only unchanged, inactive databases. Retain the previous files for recovery."""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile


FILES = {"site/gsmxar.db": "root/gsmxar_backend/gsmxar.db",
         "site/moderation.db": "root/gsmxar_backend/moderation.db",
         "guard/mtkguard.sqlite3": "var/lib/mtkguard/mtkguard.sqlite3"}


def verify(ok, msg):
    if not ok:
        raise RuntimeError(msg)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def stopped():
    for service in ("gsmxar.service", "mtkguard.service"):
        output = subprocess.check_output(["systemctl", "show", "-p", "ActiveState",
                                          "--value", service], text=True)
        verify(output.strip() == "inactive", f"Check service before sync: {service}")


def current(path, expected):
    verify(path.resolve() == path and path.is_file() and digest(path) == expected,
           f"Destination is not the original database: {path.name}")
    for suffix in ("-shm", "-wal", "-journal"):
        verify(not os.path.lexists(str(path) + suffix), "Check pending SQLite writes")


def refresh(source, base, check_services):
    check_services()
    changes = json.loads((source / "changes.json").read_bytes())
    verify(changes and set(changes) <= FILES.keys(), "Unknown changes")
    backups = source / "before-sync"
    backups.mkdir(mode=0o700)
    staged = []
    with ExitStack() as tasks:
        for key, (old, new) in changes.items():
            path = base / FILES[key]
            current(path, old)
            private = Path(tasks.enter_context(tempfile.TemporaryDirectory(dir=path.parent)))
            backup = backups / path.name
            shutil.copyfile(path, backup)
            verify(digest(backup) == old, "Could not save previous database")
            incoming = private / "new"
            shutil.copyfile(source / path.name, incoming)
            verify(digest(incoming) == new, "New database checksum mismatch")
            db = sqlite3.connect(incoming.as_uri() + "?mode=ro&immutable=1", uri=True)
            try:
                db.execute("pragma trusted_schema=off")
                verify(db.execute("pragma integrity_check").fetchall() == [("ok",)], "Integrity check failed")
                verify(not db.execute("pragma foreign_key_check").fetchall(), "Foreign key check failed")
            finally:
                db.close()
            info = path.stat()
            os.chown(incoming, info.st_uid, info.st_gid)
            incoming.chmod(0o600)
            staged.append((path, incoming, private / "old", old, new))
        check_services()
        with ExitStack() as rollback:
            for path, incoming, previous, old, new in staged:
                current(path, old)
                os.link(path, previous)
                os.replace(incoming, path)
                rollback.callback(os.replace, previous, path)
                verify(digest(path) == new, "Installed file does not match")
            rollback.pop_all()
    print("SYNC OK. Services still stopped. Updated", len(staged))


if __name__ == "__main__":
    os.umask(0o077)
    verify(os.geteuid() == 0, "Run from root console")
    refresh(Path(__file__).resolve().parent, Path("/"), stopped)
