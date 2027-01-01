"""One-off export for the owner of GSMXAR. Does not install or restart anything.

Run as root, next to the verified backup_db.sh.new. Only the encrypted CMS
file goes to the private migration directory. No timer, pruning or bot calls.
"""
import base64
import datetime
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time


SITE = Path("/root/gsmxar_backend")
GUARD = Path("/opt/mtkguard")
STATE = Path("/var/lib/mtkguard")
ETC = Path("/etc")
HOME = Path("/root")
REPO = "ToshkaGSM/GSMXAR-backup"
SIGNED_OFF = "31bb73cf7acd8dfb4116d1cd69a5cd9012e0da765c64b97cfe22b43bc1dfd719"
# These two uploads have already been downloaded and checked on the receiving PC.
ON_PC = {
    "MTKClientPro.exe": "005408ccf13cb12d1acf9eff74fb29e6eaebedd2152554745e2fa887fe16f8a6",
    "usb_drivers.zip": "ccb28d8e2651f6c573329cc72a691e3f712c858738aab109e5f1bafa29985fdc",
}


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda: f.read(1024 * 1024), b""):
            h.update(b)
    return h.hexdigest()


def certificate():
    for name in ("backup_db.sh.new", "backup_db.sh"):
        path = SITE / name
        if path.is_file() and sha(path) == SIGNED_OFF:
            return re.search(br"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----",
                             path.read_bytes(), re.S).group(0) + b"\n"
    raise RuntimeError("Need the original verified backup_db.sh.new beside move.py.new")


def snapshot(path, tmp):
    source = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=15)
    try:
        dst = sqlite3.connect(tmp)
        try:
            end = time.monotonic() + 180
            def progress(*_):
                require(time.monotonic() < end, "SQLite snapshot timed out")
            source.backup(dst, pages=512, progress=progress)
            dst.execute("pragma trusted_schema=off")
            dst.execute("pragma journal_mode=delete")
            require(dst.execute("pragma integrity_check").fetchall() == [("ok",)], "SQLite check failed")
            tables = {r[0] for r in dst.execute("select name from sqlite_master where type='table'")}
            return {t: dst.execute(f'select count(*) from "{t}"').fetchone()[0]
                    for t in ("reviews", "orders", "users", "wallets", "offenders", "whitelist")
                    if t in tables}
        finally:
            dst.close()
    finally:
        source.close()


def pack(work):
    cert = work / "pc.crt"
    cert.write_bytes(certificate())
    hashes, databases, links, reused = {}, {}, {}, {}
    warnings = []
    require((SITE / "gsmxar.db").is_file(), "Site database missing")
    plain = work / "migration.tgz"
    with tarfile.open(plain, "w:gz", compresslevel=4) as tar:
        def put(path, name, app=False):
            if name in hashes:
                return
            if path.is_symlink():
                links[name] = os.readlink(path)
                return
            if not path.is_file():
                return
            is_app_data = app and not name.startswith("site/uploads/")
            if is_app_data and path.name.endswith(("-wal", "-shm", "-journal")):
                return
            if is_app_data:
                with path.open("rb") as f:
                    sqlite = f.read(16) == b"SQLite format 3\0"
                if sqlite:
                    tmp = work / ("db-" + str(len(databases)))
                    databases[name] = snapshot(path, tmp)
                    path = tmp
            # Never include files already verified on the PC unless their content changed.
            digest = sha(path)
            if name.startswith("site/uploads/") and ON_PC.get(name.removeprefix("site/uploads/")) == digest:
                reused[name] = digest
                return
            hashes[name] = digest
            info = tarfile.TarInfo(name)
            info.size = path.stat().st_size
            info.mode = 0o600
            info.mtime = int(path.stat().st_mtime)
            with path.open("rb") as f:
                tar.addfile(info, f)
            require(digest == sha(path), "A file changed during export. Retry once.")

        def tree(folder, prefix, app=False):
            if folder.is_symlink():
                links[prefix] = os.readlink(folder)
                return
            if not folder.is_dir():
                return
            for path in sorted(folder.iterdir()):
                if path.name in (".git", ".ssh", "venv", ".venv", "__pycache__", "node_modules",
                                 ".gh_token", ".gh_backup_token", ".gsmxar-restore.key",
                                 ".gsmxar_backup.key", ".bash_history", "move.py.new"):
                    continue
                if path.name.endswith((".pyc", ".pyo", ".part", ".log")):
                    continue
                name = prefix + "/" + path.name
                if path.is_dir() and not path.is_symlink():
                    tree(path, name, app)
                else:
                    put(path, name, app)

        tree(SITE, "site", True)
        tree(GUARD, "guard", True)
        for extra in ("gsmxar_online", "pre20"):
            tree(HOME / extra, "legacy/" + extra, True)
        # A custom Guard database may live in the service's data directory.
        tree(STATE, "guard-state", True)
        for dirname in ("systemd/system", "default", "cron.d"):
            for pattern in ("*gsmxar*", "*mtkguard*"):
                for path in sorted((ETC / dirname).glob(pattern)):
                    name = "etc/" + dirname + "/" + path.name
                    if path.is_dir() and not path.is_symlink():
                        tree(path, name)
                    else:
                        put(path, name)
        nginx = ETC / "nginx"
        for dirname in ("sites-available", "sites-enabled", "snippets", "conf.d"):
            tree(nginx / dirname, "etc/nginx/" + dirname)
        for path in sorted(nginx.glob("*.conf")):
            put(path, "etc/nginx/" + path.name)
        for name in ("mime.types", "proxy_params", "fastcgi_params"):
            put(nginx / name, "etc/nginx/" + name)
        put(ETC / "letsencrypt/options-ssl-nginx.conf", "etc/letsencrypt/options-ssl-nginx.conf")
        for name in ("site/gsmxar.db", "site/moderation.db"):
            require(name in databases, "Missing valid " + name)
        for name in ("site/.env", "site/main.py", "guard/.env", "guard/mtkguard_server.py",
                     "etc/systemd/system/gsmxar.service", "etc/systemd/system/mtkguard.service",
                     "etc/nginx/nginx.conf"):
            if name not in hashes:
                warnings.append(name)
        if not any(n.startswith(("guard/", "guard-state/")) and "whitelist" in counts
                   for n, counts in databases.items()):
            warnings.append("Guard whitelist database")
        if not any(n.startswith(("etc/nginx/sites-enabled/", "etc/nginx/conf.d/"))
                   for n in list(hashes) + list(links)):
            warnings.append("nginx site")
        report = {"format": 1, "sha256": hashes, "databases": databases,
                  "symlinks": links, "on_pc": reused, "missing": warnings}
        data = json.dumps(report, indent=2, ensure_ascii=False).encode()
        info = tarfile.TarInfo("migration.json")
        info.size, info.mode = len(data), 0o600
        tar.addfile(info, io.BytesIO(data))
    out = work / "move.cms"
    subprocess.run(["openssl", "cms", "-encrypt", "-binary", "-aes-256-gcm", "-outform", "DER",
                    "-in", str(plain), "-out", str(out), "-recip", str(cert), "-keyopt",
                    "rsa_padding_mode:oaep", "-keyopt", "rsa_oaep_md:sha256"], check=True)
    print("Site", databases["site/gsmxar.db"])
    print("Guard PCs", sum(t.get("whitelist", 0) for n, t in databases.items()
                           if n.startswith(("guard/", "guard-state/"))))
    print("Files", len(hashes), "Already on PC", len(reused))
    if warnings:
        print("PARTIAL. Check:", ", ".join(warnings))
    return out, warnings


def github(token, method, suffix="", payload=None, raw=False):
    conn = http.client.HTTPSConnection("api.github.com", timeout=150)
    try:
        headers = {"Authorization": "Bearer " + token, "User-Agent": "GSMXAR-Migration",
                   "Content-Type": "application/json",
                   "Accept": "application/vnd.github.raw+json" if raw else "application/vnd.github+json"}
        body = json.dumps(payload).encode() if payload is not None else None
        conn.request(method, "/repos/" + REPO + suffix, body, headers)
        r = conn.getresponse()
        require(r.status in (200, 201), f"GitHub HTTP {r.status} on {method}")
        data = r.read(49 * 1024 * 1024)
        return data if raw else json.loads(data)
    finally:
        conn.close()


def publish(file):
    path = HOME / ".gh_backup_token"
    require(path.is_file() and not path.is_symlink() and not path.stat().st_mode & 0o077,
            "Check .gh_backup_token")
    token = path.read_text().strip()
    require(re.fullmatch(r"[a-zA-Z0-9._-]+", token), "Invalid token format")
    meta = github(token, "GET")
    require(meta.get("private") is True and meta.get("full_name") == REPO,
            "Private backup repository not confirmed")
    require(file.stat().st_size <= 48 * 1024**2, "Over 48 MiB. Keep the local CMS for transfer.")
    data = file.read_bytes()
    key = "Migration/" + file.name
    result = github(token, "PUT", "/contents/" + key, {
        "message": "Encrypted one-time GSMXAR migration", "branch": "main",
        "content": base64.b64encode(data).decode()})
    expected = hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()
    require(result["content"]["sha"] == expected, "GitHub SHA mismatch")
    require(github(token, "GET", "/contents/" + key + "?ref=main", raw=True) == data,
            "Download check failed")
    print("SAVED", REPO, key)


def main():
    require(sys.argv[1:] in ([], ["--local"]), "Use python3 -I move.py.new [--local]")
    os.umask(0o077)
    with tempfile.TemporaryDirectory(dir=HOME) as tmp:
        encrypted, warnings = pack(Path(tmp))
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%SZ")
        output = HOME / f"move-{stamp}-{secrets.token_hex(4)}.cms"
        os.link(encrypted, output)
    print("LOCAL", output)
    print("SHA256", sha(output), flush=True)
    if not sys.argv[1:]:
        publish(output)
    if warnings:
        print("PARTIAL. Keep old VPS until checked.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("STOP", str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__)
        raise SystemExit(1)
