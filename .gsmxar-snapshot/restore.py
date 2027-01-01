"""Restore a private directory snapshot into a new directory, without overwriting an existing tree."""
import argparse
import hashlib
import json
import lzma
import os
from pathlib import Path, PurePosixPath
import sys

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
BUF = 2 ** 20


def safe(root, rel):
    path = PurePosixPath(rel)
    if not path.parts or path.is_absolute() or ".." in path.parts or "\\" in rel or ":" in rel:
        raise ValueError(f"Invalid path {rel!r}")
    item = root.joinpath(*path.parts)
    if not item.resolve().is_relative_to(root):
        raise ValueError(f"Path outside the snapshot {rel!r}")
    return item


def blocks(rel, item, aes):
    if "enc" in item:
        data = safe(REPO, item["enc"]).read_bytes()
        yield aes.decrypt(data[:12], data[12:], rel.encode())
    elif "xz" in item:
        packed = meta["files"][item["xz"]]
        reader = lzma.LZMADecompressor()
        for data in blocks(item["xz"], packed, aes):
            while True:
                yield reader.decompress(data, max_length=BUF)
                if reader.eof or reader.needs_input:
                    break
                data = b""
        if not reader.eof or reader.unused_data:
            raise ValueError("Invalid XZ stream")
    else:
        for name in item.get("parts", [item.get("stored", rel)]):
            with safe(REPO, name).open("rb") as f:
                while data := f.read(BUF):
                    yield data


def restore_file(rel, item, aes, out):
    size = 0
    digest = hashlib.sha256()
    for data in blocks(rel, item, aes):
        size += len(data)
        if size > item["size"]:
            raise ValueError(f"Unexpected size of {rel}")
        digest.update(data)
        if out is not None:
            out.write(data)
    if size != item["size"] or digest.hexdigest() != item["sha256"]:
        raise ValueError(f"Verification failed for {rel}")
    return size


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--key", type=Path, required=True, help="Local 32-byte recovery key, outside Git")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--output", type=Path, help="New directory for all restored files")
    target.add_argument("--check", action="store_true", help="Verify without writing files")
    args = parser.parse_args()
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    aes = AESGCM(args.key.read_bytes())
    # Fail before creating any files if the supplied key is wrong.
    for rel, item in meta["files"].items():
        if "enc" in item:
            restore_file(rel, item, aes, None)
    root = args.output.resolve() if args.output else None
    if root:
        if root.is_relative_to(REPO) or root.exists():
            parser.error("Choose a new directory outside the clone.")
        root.mkdir(parents=True)
        for folder in meta["dirs"]:
            safe(root, folder).mkdir(parents=True, exist_ok=True)
    total = 0
    for i, (rel, item) in enumerate(meta["files"].items(), 1):
        if root:
            with safe(root, rel).open("xb") as out:
                total += restore_file(rel, item, aes, out)
        else:
            total += restore_file(rel, item, aes, None)
        if not i % 5000:
            print("Verified", i, flush=True)
    if root:
        for name, info in meta["links"].items():
            link, dest = safe(root, name), safe(root, info["target"])
            if not dest.exists() or dest.is_dir() != info["dir"]:
                raise ValueError(f"Invalid link target for {name}")
            try:
                link.symlink_to(os.path.relpath(dest, link.parent), target_is_directory=info["dir"])
            except OSError as exc:
                if sys.platform != "win32" or not info["dir"] or exc.winerror != 1314:
                    raise
                import _winapi
                _winapi.CreateJunction(str(dest), str(link))
    print("Verified", len(meta["files"]), "files,", total, "bytes,", len(meta["links"]), "links in manifest.")


if __name__ == "__main__":
    meta = json.loads((HERE / "manifest.json").read_text(encoding="utf-8"))
    if meta["version"] != 1:
        raise SystemExit("Unsupported manifest version")
    main()
