"""Verify the restored applications in isolation. No DNS, firewall or service changes."""
import hashlib
import http.client
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from urllib.parse import quote


ROOT = Path(__file__).resolve().parent
SITE = ROOT / "site"
GUARD = ROOT / "guard"


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def fetch_uploads(entries):
    dst = SITE / "uploads"
    dst.mkdir(mode=0o700, exist_ok=True)
    for name, digest in entries.items():
        check(name in ("MTKClientPro.exe", "usb_drivers.zip"), "Unknown upload")
        target = dst / name
        if not target.exists():
            conn = http.client.HTTPSConnection("gsmxar.online", timeout=120)
            try:
                conn.request("GET", "/api/uploads/" + quote(name, safe=""))
                response = conn.getresponse()
                check(response.status == 200, f"Upload HTTP {response.status} for {name}")
                with tempfile.TemporaryDirectory(dir=ROOT) as td:
                    tmp = Path(td) / "download"
                    with tmp.open("xb") as out:
                        shutil.copyfileobj(response, out)
                    check(sha(tmp) == digest, f"SHA-256 mismatch for {name}")
                    os.link(tmp, target)
            finally:
                conn.close()
        check(not target.is_symlink() and sha(target) == digest, f"Check local file {name}")
        print("OK", name, flush=True)


def dbcheck(items):
    for name, expected in items.items():
        check(name in ("site/gsmxar.db", "site/moderation.db", "guard/mtkguard.sqlite3"), "Invalid path")
        db = sqlite3.connect((ROOT / name).as_uri() + "?mode=ro&immutable=1", uri=True)
        try:
            db.execute("pragma trusted_schema=off")
            check(db.execute("pragma integrity_check").fetchall() == [("ok",)], "Database integrity check failed")
            check(not db.execute("pragma foreign_key_check").fetchall(), "Broken database reference")
            for table, count in expected.items():
                check(table in ("orders", "reviews", "users", "wallets", "offenders", "whitelist"), "Invalid table")
                check(db.execute(f'select count(*) from "{table}"').fetchone()[0] == count, "Record count mismatch")
        finally:
            db.close()
        print("OK", name, expected, flush=True)


def application_tests(python):
    # Test the upgrade against a disposable copy. No webhook registration or live bots.
    with tempfile.TemporaryDirectory(dir=ROOT) as td:
        tmp = Path(td)
        shutil.copytree(SITE, tmp / "site", ignore=shutil.ignore_patterns("venv", "uploads", ".env"))
        shutil.copytree(GUARD, tmp / "guard", ignore=shutil.ignore_patterns(".env"))
        variables = dict(os.environ, ADMIN_TOKEN="test-only", TG_BOT_TOKEN="", SMTP_PASSWORD="",
                         MTKGUARD_FAKE_TG="1", MTKGUARD_BOT_TOKEN="", MTKGUARD_CHAT_ID="-1001",
                         MTKGUARD_ADMINS="testadmin", MTKGUARD_DB=str(tmp / "guard/mtkguard.sqlite3"))
        site_test = (
            "import main; main.migrate_checkout(); db=main.SessionLocal(); "
            "data=main.get_all_data(db); reviews=main.get_reviews(None,db); "
            "assert len(reviews)>0 and data['prices']; print('API OK, reviews',len(reviews)); db.close()"
        )
        subprocess.run([str(python), "-B", "-c", site_test], env=variables, cwd=tmp / "site", check=True)
        subprocess.run([sys.executable, "-B", "selftest.py"], env=variables, cwd=tmp / "guard", check=True)
        subprocess.run([sys.executable, "-B", "-c",
                        "import mtkguard_server as g; assert g.FAKE_TG; "
                        "print('Guard whitelist OK',g.db.execute('select count(*) from whitelist').fetchone()[0]); "
                        "g.db.close()"], env=variables, cwd=tmp / "guard", check=True)


def main():
    os.umask(0o077)
    os.chdir(ROOT)
    meta = json.loads((ROOT / "checks.json").read_text())
    for name, digest in meta["hashes"].items():
        path = ROOT / name
        check(path.resolve().is_relative_to(ROOT) and not path.is_symlink() and sha(path) == digest,
              "Check transfer files")
    dbcheck(meta["tables"])
    fetch_uploads(meta["uploads"])
    python = ROOT / "venv/bin/python"
    if not python.is_file():
        subprocess.run([sys.executable, "-m", "venv", "venv"], check=True)
    subprocess.run([str(python), "-m", "pip", "--disable-pip-version-check", "install", "-q",
                    "-r", str(SITE / "requirements.txt")], check=True)
    application_tests(python)
    print("STAGE OK. No site or bot started.")


if __name__ == "__main__":
    main()
