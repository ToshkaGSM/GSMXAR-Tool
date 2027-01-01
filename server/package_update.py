"""Build a private update next to offline.key, never under dist/ or the repository."""
import io
import os
from pathlib import Path
import subprocess
import sys
import tarfile


def main():
    src = Path(__file__).resolve().parent
    if len(sys.argv) != 2:
        sys.exit("Pass the private key directory as the sole argument.")
    folder = Path(sys.argv[1]).resolve()
    if src.parent == folder or src.parent in folder.parents:
        sys.exit("Keep the server secret outside the project.")
    key = folder / "offline.key"
    subprocess.run([sys.executable, "-B", str(src / "selftest.py"), str(key)], check=True)
    bundle = folder / "Guard-2.1-PRIVATE.tar.gz"
    files = ("mtkguard_server.py", "offline_bot.py", "guard_protocol.py", "guard_public.py",
             "selftest.py", "update.sh")
    tmp = bundle.with_suffix(".tmp")
    with os.fdopen(os.open(tmp, os.O_CREAT | os.O_WRONLY | os.O_EXCL | getattr(os, "O_BINARY", 0),
                           0o600), "wb") as stream:
        with tarfile.open(fileobj=stream, mode="w:gz") as archive:
            for path in [src / f for f in files] + [key]:
                data = path.read_bytes()
                if path.suffix != ".key":
                    data = data.replace(b"\r\n", b"\n")
                info = tarfile.TarInfo(path.name)
                info.mode = 0o700 if path.suffix == ".sh" else 0o600
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
    tmp.replace(bundle)
    print("PRIVATE server update:", bundle)


if __name__ == "__main__":
    main()
