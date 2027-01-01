"""Re-encrypt only new databases from a verified last-minute export on the owner PC."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import subprocess
import tarfile
import zipfile

from adminvps_pack import TARGET, BUNDLE, DIGEST, decrypt, require, sha
from compare_cutover import DATABASES, inspect


def build(cipher):
    require(sha(BUNDLE) == DIGEST, "Baseline bundle changed")
    with zipfile.ZipFile(BUNDLE) as z:
        original = z.read("server.cms")
    before, after = inspect(original), inspect(cipher)
    changed = {k for k in set(before) | set(after) if before.get(k) != after.get(k)}
    require(changed.issubset(DATABASES), "Other files changed. Check uploads and configuration first.")
    if not changed:
        return None
    with tarfile.open(fileobj=io.BytesIO(decrypt(original)), mode="r:gz") as t:
        baseline = json.load(t.extractfile("migration.json"))["sha256"]
    files = {"apply.py": Path(__file__).with_name("adminvps_refresh.py").read_bytes()}
    changes = {}
    with tarfile.open(fileobj=io.BytesIO(decrypt(cipher)), mode="r:gz") as t:
        for key in sorted(changed):
            db = t.extractfile(key).read()
            files[Path(key).name] = db
            changes[key] = [baseline[key], hashlib.sha256(db).hexdigest()]
            print("Updated:", key)
    files["changes.json"] = json.dumps(changes).encode()
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as out:
        for name, data in files.items():
            item = tarfile.TarInfo(name)
            item.mode, item.size = 0o600, len(data)
            out.addfile(item, io.BytesIO(data))
    return buf.getvalue()


def main(path, checksum):
    cipher = path.read_bytes()
    require(hashlib.sha256(cipher).hexdigest() == checksum.lower(), "Check SHA256 on old VPS")
    data = build(cipher)
    if data is None:
        print("No changes to synchronize")
        return
    # The same recipient already decrypted the initial snapshot on this VPS.
    dest = "age1a4x43scq6hav4hwr3xyp33zvn5uvs0ewc3263yjpyfcjaqjk05yqk4g6ed"
    res = subprocess.run(["wsl.exe", "-e", "./age-bin/usr/bin/age", "-r", dest],
                         cwd=TARGET, input=data, capture_output=True, check=True)
    require(res.stdout.startswith(b"age-encryption.org/v1"), "Encryption failed")
    digest = hashlib.sha256(res.stdout).hexdigest()
    name = "sync-" + digest[:16] + ".age"
    with (TARGET / name).open("xb") as f:
        f.write(res.stdout)
    print(name, digest)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("cms", type=Path)
    cli.add_argument("sha256")
    args = cli.parse_args()
    main(args.cms, args.sha256)
