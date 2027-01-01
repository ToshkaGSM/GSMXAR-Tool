"""Offline staging on a clean Linux host. No installs, network or service actions."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile

from verify_move import verify, require, sha


SOURCE = Path(__file__).resolve().parent
GUARD_FILES = {
    "guard_protocol.py", "guard_public.py", "offline_bot.py", "mtkguard_server.py",
    "offline.key", "update.sh", "selftest.py",
}


def unpack_guard(archive, expected, keys, tmp, destination):
    require(sha(archive) == expected, "Guard package SHA-256 mismatch")
    plain = tmp / "guard21.tgz"
    subprocess.run(["openssl", "cms", "-decrypt", "-binary", "-inform", "DER",
                    "-inkey", str(keys / "pc.key"), "-recip", str(keys / "pc.crt"),
                    "-in", str(archive), "-out", str(plain)], check=True, capture_output=True)
    destination.mkdir(mode=0o700)
    with tarfile.open(plain, "r:gz") as tar:
        names = tar.getnames()
        require(len(names) == len(GUARD_FILES) and set(names) == GUARD_FILES,
                "Unexpected contents in Guard 2.1 package")
        for item in tar:
            require(item.isfile(), "Unsupported entry in Guard 2.1 package")
            with tar.extractfile(item) as src, (destination / item.name).open("xb") as dst:
                shutil.copyfileobj(src, dst)
    require((destination / "offline.key").stat().st_size == 32, "Invalid Guard key size")


def stage(folder, keys):
    os.umask(0o077)
    require(os.name == "posix" and folder.is_absolute() and not os.path.lexists(folder),
            "Choose a new absolute Linux path. Existing paths are never replaced.")
    require(keys.is_dir() and not keys.is_symlink() and (keys / "pc.key").is_file(),
            "Missing pc-private directory or key")
    require(not (keys / "pc.key").is_symlink() and not (keys / "pc.key").stat().st_mode & 0o077,
            "Provide the private key in a restricted file, mode 600")
    manifest = json.loads((SOURCE / "package.json").read_text())
    with tempfile.TemporaryDirectory(dir=folder.parent) as temp:
        tmp = Path(temp)
        out = tmp / "stage"
        report = verify(SOURCE / "server.cms", manifest["server"], keys=keys,
                        uploads=SOURCE / "uploads", stage=out)
        require(not report["missing"], "Missing server data")
        unpack_guard(SOURCE / "guard-2.1.cms", manifest["guard21"], keys, tmp, out / "guard-2.1")
        for name, digest in manifest["uploads"].items():
            require(Path(name).name == name and sha(out / "site" / "uploads" / name) == digest,
                    "Upload mismatch")
        require((out / "guard/.env").is_file() and (out / "guard/mtkguard.sqlite3").is_file(),
                "Guard is incomplete")
        require(sha(out / "site/backup_db.sh.new") == manifest["new_backup_script"],
                "Unexpected backup tool")
        (out / "checks.json").write_text(json.dumps(report, indent=2))
        require(not os.path.lexists(folder), "Staging path appeared during verification")
        out.rename(folder)
    print("Verified staging directory", folder)
    print("Site", report["databases"]["site/gsmxar.db"])
    print("Guard", report["databases"]["guard/mtkguard.sqlite3"])
    print("No services started. Review migration.json and nginx symlinks before deployment.")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--keys", type=Path, required=True, help="Directory holding pc.crt and pc.key")
    cli.add_argument("--out", type=Path, required=True, help="New, empty staging location")
    args = cli.parse_args()
    stage(args.out, args.keys)
