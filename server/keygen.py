"""Provision the server key OUTSIDE the project, and emit the client public pin."""
import argparse
import os
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    folder = parser.parse_args().directory.resolve()
    root = Path(__file__).resolve().parents[1]
    if root == folder or root in folder.parents:
        parser.error("Choose a private directory outside the client project")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = folder / "offline.key"
    if path.exists():
        key = X25519PrivateKey.from_private_bytes(path.read_bytes())
    else:
        key = X25519PrivateKey.generate()
        raw = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                serialization.NoEncryption())
        with os.fdopen(os.open(path, os.O_CREAT | os.O_WRONLY | os.O_EXCL | getattr(os, "O_BINARY", 0),
                               0o600), "wb") as stream:
            stream.write(raw)
    public = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    pin = root / "server" / "guard_public.py"
    source = f'# Public X25519 pin. Generated with server/keygen.py.\nSERVER_PUBLIC = bytes.fromhex("{public.hex()}")\n'
    if pin.exists() and pin.read_text(encoding="utf-8") != source:
        parser.error("A different client pin already exists. Archive it before rotating the key.")
    pin.write_text(source, encoding="utf-8")
    print(f"Server key: {path}\nClient pin: {pin}")


if __name__ == "__main__":
    main()
