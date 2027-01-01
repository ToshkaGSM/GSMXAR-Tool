"""Read-only GSMXAR export over an authenticated SSH connection.

Run on the source with python3 - <phase> . Output is a binary stream to stdout.
Only the supplied site and MTK Guard locations are included.
"""
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tarfile
import tempfile
import time
from pathlib import Path


def snapshot(src, dest):
    """SQLite online backup includes committed WAL data without stopping the site."""
    with src.open("rb") as f:
        if f.read(16) != b"SQLite format 3\0":
            raise ValueError(f"{src} is not a SQLite database")
    db = sqlite3.connect(src.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)
    out = sqlite3.connect(dest)
    end = time.monotonic() + 300

    def progress(status, left, total):
        if time.monotonic() > end:
            raise TimeoutError("Database backup timed out")

    try:
        db.backup(out, pages=512, progress=progress)
        out.execute("PRAGMA journal_mode=DELETE")
        check = out.execute("PRAGMA integrity_check").fetchall()
        if check != [("ok",)]:
            raise ValueError("Database integrity check failed for " + str(src))
    finally:
        out.close()
        db.close()


def db_export(path, stream):
    with tempfile.TemporaryDirectory(prefix="gsmxar-sqlite-") as work:
        result = Path(work) / path.name
        snapshot(path, result)
        digest = hashlib.sha256()
        with result.open("rb") as reader:
            for chunk in iter(lambda: reader.read(1024 * 1024), b""):
                digest.update(chunk)
            reader.seek(0)
            meta = {"source": str(path), "sha256": digest.hexdigest(), "size": result.stat().st_size}
            stream.write(json.dumps(meta).encode() + b"\n")
            shutil.copyfileobj(reader, stream, 1024 * 1024)


def site_paths():
    homes = [Path(p) for p in ("/root", "/opt", "/srv", "/var/www", "/home")]
    homes.extend(p for p in Path("/home").glob("*") if p.is_dir() and not p.is_symlink())
    paths = []
    for home in homes:
        for folder in ("gsmxar_backend", "gsmxar_online", "gsmxar", "mtkguard", "GSMXAR-main"):
            path = home / folder
            if path.is_dir():
                paths.append(path)
    for folder in ("/root/pre20", "/var/www/html", "/etc/nginx/sites-available", "/etc/nginx/sites-enabled", "/etc/nginx/conf.d",
                   "/etc/nginx/nginx.conf", "/etc/nginx/snippets"):
        if Path(folder).exists():
            paths.append(Path(folder))
    for mask in ("*gsmxar*", "*mtkguard*"):
        for folder in ("/etc/systemd/system", "/etc/cron.d", "/etc/default"):
            paths.extend(Path(folder).glob(mask))
    return sorted(set(paths))


def export_files(paths, stream):
    class CheckedWriter:
        def __init__(self):
            self.digest = hashlib.sha256()

        def write(self, data):
            self.digest.update(data)
            return stream.write(data)

    writer = CheckedWriter()
    with tempfile.TemporaryDirectory(prefix="gsmxar-export-") as work:
        with tarfile.open(fileobj=writer, mode="w|gz", compresslevel=3) as archive:
            def add(path):
                name = str(path).lstrip("/")
                if path.is_symlink():
                    archive.add(str(path), arcname=name, recursive=False)
                elif path.is_dir():
                    archive.add(str(path), arcname=name, recursive=False)
                    for item in sorted(path.iterdir()):
                        add(item)
                elif path.is_file():
                    if path.name.endswith(("-wal", "-shm", "-journal")):
                        db = path.with_name(path.name.rsplit("-", 1)[0])
                        if db.suffix.lower() in (".db", ".sqlite", ".sqlite3"):
                            return
                    if path.suffix.lower() in (".db", ".sqlite", ".sqlite3") and path.stat().st_size:
                        dest = Path(work) / "copy.db"
                        snapshot(path, dest)
                        info = archive.gettarinfo(str(path), arcname=name)
                        info.size = dest.stat().st_size
                        info.mode &= 0o770
                        with dest.open("rb") as reader:
                            archive.addfile(info, reader)
                        dest.unlink()
                    else:
                        archive.add(str(path), arcname=name, recursive=False)
            for path in paths:
                add(path)
    return writer.digest.hexdigest()


def main():
    os.umask(0o077)
    phase = sys.argv[1]
    paths = site_paths()
    if phase == "list":
        for path in paths:
            print(path)
            if path.is_dir() and not path.is_symlink():
                for mask in ("*.db", "*.sqlite", "*.sqlite3"):
                    for db in path.glob(mask):
                        print("  ", db.name, db.stat().st_size)
        return
    if phase in ("gsmxar.db", "moderation.db", "mtkguard.sqlite3"):
        options = [d / phase for d in paths if d.name != "pre20" and (d / phase).is_file()]
        if len(options) != 1:
            raise RuntimeError(f"Expected exactly one live {phase}, found {len(options)}")
        db_export(options[0], sys.stdout.buffer)
    elif phase == "files":
        if not any((p / "gsmxar.db").is_file() and p.name != "pre20" for p in paths):
            raise RuntimeError("No current gsmxar.db in the target directories")
        print(export_files(paths, sys.stdout.buffer), file=sys.stderr)
    else:
        raise ValueError("Unknown export phase")


if __name__ == "__main__":
    main()
