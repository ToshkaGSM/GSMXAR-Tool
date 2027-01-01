"""Install the checked AdminVPS snapshot without starting either application."""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import pwd
import shutil
import socket
import subprocess
import sys


SOURCE = Path("/root/gsmstage/restore")
MANIFEST = "8b762a4f4939ada6a303640844762ed06294f09d07f38c93a7b9a414aaa6d985"
UNITS = ("gsmxar.service", "mtkguard.service")


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def checked_files(source):
    manifest = source / "checks.json"
    require(digest(manifest) == MANIFEST, "Unexpected snapshot, check checks.json")
    meta = json.loads(manifest.read_bytes())
    items = dict(meta["hashes"])
    items.update({"site/uploads/" + name: sha for name, sha in meta["uploads"].items()})
    for name, expected in items.items():
        src = source / name
        require(src.resolve() == src and digest(src) == expected, "File changed: " + name)
    return items


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def guard_account():
    try:
        acct = pwd.getpwnam("mtkguard")
    except KeyError:
        run("useradd", "--system", "--user-group", "--no-create-home", "--home-dir",
            "/opt/mtkguard", "--shell", "/usr/sbin/nologin", "mtkguard")
        acct = pwd.getpwnam("mtkguard")
    require(acct.pw_dir == "/opt/mtkguard" and acct.pw_shell == "/usr/sbin/nologin"
            and acct.pw_uid > 0 and acct.pw_gid > 0, "Unexpected mtkguard account")
    return acct.pw_uid, acct.pw_gid


def preflight():
    for unit in UNITS:
        state = run("systemctl", "show", "-p", "LoadState", "--value", unit,
                    capture_output=True, text=True).stdout.strip()
        require(state == "not-found", "Service already present: " + unit)
    for port in (8000, 8710):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", port))


def install(source, base, on_server):
    items = checked_files(source)
    site, guard = base / "root/gsmxar_backend", base / "opt/mtkguard"
    state, units = base / "var/lib/mtkguard", base / "etc/systemd/system"
    for p in (site, guard, state, *(units / u for u in UNITS)):
        require(not os.path.lexists(p), f"Will not overwrite {p}")
    if on_server:
        preflight()
    with ExitStack() as cleanup:
        for folder in (site, guard, state):
            folder.mkdir(mode=0o700)
            cleanup.callback(shutil.rmtree, folder)
        for name, expected in items.items():
            folder, _, part = name.partition("/")
            if folder not in ("site", "guard"):
                continue
            target = (site if folder == "site" else guard) / part
            if name == "guard/mtkguard.sqlite3":
                target = state / part
            target.parent.mkdir(mode=0o700, exist_ok=True)
            shutil.copyfile(source / name, target)
            target.chmod(0o600)
            require(digest(target) == expected, "Copy failed: " + name)

        # A fresh venv keeps all entry points independent of the staging directory.
        venv = site / "venv"
        run(sys.executable, "-m", "venv", "--without-pip", venv)
        run(source / "venv/bin/python", "-m", "pip", "--disable-pip-version-check",
            "--python", venv / "bin/python", "install", "-q", "-r", site / "requirements.txt")
        run(venv / "bin/python", "-I", "-B", "-c",
            "import uvicorn,fastapi,sqlalchemy,multipart,PIL,argon2,cryptography,dotenv,requests")
        require((venv / "bin/uvicorn").is_file(), "Missing uvicorn entry point")
        uid, gid = guard_account() if on_server else (os.getuid(), os.getgid())
        for path in guard.iterdir():
            os.chown(path, -1, gid)
            path.chmod(0o640)
        os.chown(guard, -1, gid)
        guard.chmod(0o750)
        os.chown(state / "mtkguard.sqlite3", uid, gid)
        os.chown(state, uid, gid)
        cmd = ["runuser", "-u", "mtkguard", "--"] if on_server else []
        run(*cmd, sys.executable, "-B", "selftest.py", cwd=guard)
        for unit in UNITS:
            data = (source / "etc/systemd/system" / unit).read_text()
            if unit == "mtkguard.service":
                old = "ReadWritePaths=/opt/mtkguard"
                require(data.count(old) == 1, "Guard unit does not match")
                data = data.replace(old, "ReadWritePaths=/var/lib/mtkguard\n"
                                    "Environment=MTKGUARD_DB=/var/lib/mtkguard/mtkguard.sqlite3\n"
                                    "Environment=PYTHONDONTWRITEBYTECODE=1\nUMask=0077")
            else:
                data = data.replace("[Service]\n", "[Service]\nUMask=0077\n")
            path = units / unit
            with path.open("x") as f:
                cleanup.callback(path.unlink)
                f.write(data)
            path.chmod(0o644)
        if on_server:
            run("systemd-analyze", "verify", *(units / u for u in UNITS))
        cleanup.pop_all()
    if on_server:
        run("systemctl", "daemon-reload")
    print("INSTALL OK. Both services are stopped and disabled.")


if __name__ == "__main__":
    os.umask(0o077)
    require(os.geteuid() == 0, "Run from root console")
    install(SOURCE, Path("/"), True)
