"""Download verified GSMXAR backups to the operator's private folder. No password on disk."""
import datetime
import getpass
import gzip
import hashlib
import json
import os
from pathlib import Path
import socket
import sqlite3
import sys
import tarfile
import tempfile

import paramiko

SOURCE = "179.253.167.235"
ROOT = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "GSMXAR-Migration"
EXPORT = Path(__file__).with_name("export_site.py").read_bytes().replace(b"\r\n", b"\n")


def check_db(path):
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    try:
        if conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError(f"{path.name}: integrity check failed")
        tables = [t[0] for t in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        counts = {}
        for table in tables:
            ident = '"' + table.replace('"', '""') + '"'
            counts[table] = conn.execute(f"SELECT COUNT(*) FROM {ident}").fetchone()[0]
        return counts
    finally:
        conn.close()


def check_tar(path):
    files = 0
    dbs = {}
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        with tarfile.open(path, "r|gz") as archive:
            for item in archive:
                files += 1
                if item.isfile() and item.size and item.name.endswith((".db", ".sqlite", ".sqlite3")):
                    tmp = Path(temp) / "check.db"
                    with archive.extractfile(item) as src, tmp.open("wb") as dst:
                        while data := src.read(1024 * 1024):
                            dst.write(data)
                    dbs[item.name] = check_db(tmp)
    if not any(n.endswith("/gsmxar.db") and n != "root/pre20/gsmxar.db" for n in dbs):
        raise ValueError("No current gsmxar.db found in the archive")
    with gzip.open(path, "rb") as f:
        while f.read(1024 * 1024):
            pass
    return {"entries": files, "databases": dbs}


def transfer(client, phase, folder):
    if phase not in {"list", "gsmxar.db", "moderation.db", "mtkguard.sqlite3", "files"}:
        raise ValueError("Invalid phase")
    stdin, stdout, stderr = client.exec_command("python3 -B - " + phase, timeout=360)
    stdin.write(EXPORT)
    stdin.channel.shutdown_write()
    if phase == "list":
        inventory = stdout.read().decode("utf-8", "replace")
        if stdout.channel.recv_exit_status():
            raise RuntimeError(stderr.read(2000).decode(errors="replace"))
        print(inventory)
        (folder / "inventory.txt").write_text(inventory, encoding="utf-8")
        return inventory

    target = folder / ("gsmxar-site.tar.gz" if phase == "files" else phase)
    partial = target.with_name(target.name + ".part")
    if target.exists() or partial.exists():
        raise FileExistsError(target)
    expected = None
    if phase != "files":
        header = stdout.readline(4096)
        if not header:
            raise RuntimeError(stderr.read(2000).decode(errors="replace"))
        expected = json.loads(header)
    digest = hashlib.sha256()
    with partial.open("xb") as f:
        while data := stdout.read(1024 * 1024):
            digest.update(data)
            f.write(data)
    err = stderr.read().decode("utf-8", "replace").strip()
    if stdout.channel.recv_exit_status() != 0:
        raise RuntimeError(err[:2000])
    sha = digest.hexdigest()
    if phase == "files":
        if err != sha:
            raise ValueError("Archive SHA-256 mismatch")
        report = check_tar(partial)
    else:
        if expected["size"] != partial.stat().st_size or expected["sha256"] != sha:
            raise ValueError(f"{phase}: transfer verification failed")
        report = {"source": expected["source"], "tables": check_db(partial)}
    partial.rename(target)
    report.update(size=target.stat().st_size, sha256=sha)
    (folder / (target.name + ".json")).write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print("Verified", target.name, target.stat().st_size, "bytes", flush=True)


def main():
    if not ROOT.is_dir():
        sys.exit("Create a private output directory before running this tool.")
    with socket.create_connection((SOURCE, 22), timeout=12) as sock:
        host_keys = paramiko.HostKeys(str(Path.home() / ".ssh" / "known_hosts"))
        with paramiko.Transport(sock) as transport:
            transport.start_client(timeout=15)
            if not host_keys.check(SOURCE, transport.get_remote_server_key()):
                sys.exit("Unexpected SSH server key. No credentials sent.")
            transport.auth_password("root", getpass.getpass("SSH password for root (hidden): "), fallback=False)
            transport.set_keepalive(20)
            folder = ROOT / datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
            folder.mkdir(mode=0o700)
            print("Saving to", folder, flush=True)

            class Session:
                def exec_command(self, command, timeout):
                    channel = transport.open_session(timeout=20)
                    channel.settimeout(timeout)
                    channel.exec_command(command)
                    return (channel.makefile_stdin("wb"), channel.makefile("rb"), channel.makefile_stderr("rb"))

            session = Session()
            inventory = transfer(session, "list", folder)
            failures = []
            if "mtkguard.sqlite3" not in inventory:
                print("Guard DB not found in standard paths. Check the service's configured MTKGUARD_DB location.")
            for phase in ("gsmxar.db", "moderation.db", "mtkguard.sqlite3", "files"):
                if phase in ("moderation.db", "mtkguard.sqlite3") and phase not in inventory:
                    continue
                try:
                    transfer(session, phase, folder)
                except Exception as error:
                    failures.append(phase)
                    print(phase, type(error).__name__, str(error)[:600])
            if failures:
                sys.exit("Not fully verified: " + ", ".join(failures))


if __name__ == "__main__":
    main()
