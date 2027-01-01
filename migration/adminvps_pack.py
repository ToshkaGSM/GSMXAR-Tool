"""Re-encrypt the checked application snapshot to the destination's age key.

Runs on the owner's PC. The site and Guard secrets are handled in memory only.
The host-specific CMS private key, SSH credentials and GitHub tokens are excluded.
"""
import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import tarfile
import zipfile
from verify_move import ROOT, EXE, KEYS, require, sha


BUNDLE = ROOT / "GSMXAR-transfer-20261214-225908-MSK.zip"
TARGET = ROOT / "deploy-adminvps"
DIGEST = "dcbe7f81c652de7ae3ba0e86f86c5541bf1c98178f86c68e3823925dac3bc743"


def decrypt(cipher):
    return subprocess.run([EXE, "cms", "-decrypt", "-binary", "-inform", "DER",
                           "-recip", str(KEYS / "pc.crt"), "-inkey", str(KEYS / "pc.key")],
                          input=cipher, capture_output=True, check=True).stdout


def collect():
    require(sha(BUNDLE) == DIGEST, "Transfer kit has changed")
    with zipfile.ZipFile(BUNDLE) as z:
        db_tar = decrypt(z.read("server.cms"))
        update = decrypt(z.read("guard-2.1.cms"))
        manifest = json.loads(z.read("package.json"))
    files = {}
    with tarfile.open(fileobj=io.BytesIO(db_tar), mode="r:gz") as t:
        report = json.load(t.extractfile("migration.json"))
        require(not report["missing"], "Incomplete snapshot")
        for path in ["site/.env", "site/gsmxar.db", "site/moderation.db", "site/requirements.txt",
                     "site/main.py", "site/moderation.py", "site/watermark.py", "site/wm_logo.png",
                     "site/backup_db.sh.new", "guard/.env", "guard/mtkguard.sqlite3",
                     "etc/systemd/system/gsmxar.service", "etc/systemd/system/mtkguard.service",
                     "etc/nginx/sites-available/gsmxar"]:
            raw = t.extractfile(path).read()
            require(hashlib.sha256(raw).hexdigest() == report["sha256"][path], "Source file mismatch")
            files[path.removesuffix(".new")] = raw
    with tarfile.open(fileobj=io.BytesIO(update), mode="r:gz") as t:
        for name in ("mtkguard_server.py", "guard_public.py", "guard_protocol.py",
                     "offline_bot.py", "offline.key", "selftest.py"):
            files["guard/" + name] = t.extractfile(name).read()
    files["prepare.py"] = Path(__file__).with_name("adminvps_prepare.py").read_bytes()
    info = {"uploads": manifest["uploads"], "snapshot": manifest["time_msk"],
            "tables": {n: v for n, v in report["databases"].items() if n.startswith(("site/", "guard/"))},
            "hashes": {name: hashlib.sha256(b).hexdigest() for name, b in files.items()}}
    files["checks.json"] = json.dumps(info, indent=2).encode()
    return files


def pack(recipient):
    require(re.fullmatch(r"age1[023456789acdefghjklmnpqrstuvwxyz]{58}", recipient), "Invalid age recipient")
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as t:
        for name, raw in collect().items():
            member = tarfile.TarInfo(name)
            member.mode = 0o600
            member.size = len(raw)
            t.addfile(member, io.BytesIO(raw))
    result = subprocess.run(["wsl.exe", "-e", "./age-bin/usr/bin/age", "-r", recipient],
                            cwd=TARGET, input=out.getvalue(), capture_output=True, check=True)
    require(result.stdout.startswith(b"age-encryption.org/v1\n"), "No age archive")
    name = "gsmxar-" + hashlib.sha256(result.stdout).hexdigest()[:16] + ".age"
    with (TARGET / name).open("xb") as f:
        f.write(result.stdout)
    print(name, len(result.stdout), sha(TARGET / name))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("public_key")
    pack(cli.parse_args().public_key)
