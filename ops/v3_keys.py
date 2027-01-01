"""Publisher only. Independent Ed25519 keys kept outside the workspace by Windows DPAPI."""
import base64
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import sys

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def protect(data, decrypt=False):
    if sys.platform != "win32":
        raise RuntimeError("The publisher runs under its Windows owner account.")
    class Blob(ctypes.Structure):
        _fields_ = [("length", wintypes.DWORD), ("data", ctypes.c_void_p)]
    buf = ctypes.create_string_buffer(data)
    before = Blob(len(data), ctypes.addressof(buf))
    after = Blob()
    api = ctypes.WinDLL("crypt32", use_last_error=True)
    fn = api.CryptUnprotectData if decrypt else api.CryptProtectData
    fn.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                   ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    fn.restype = wintypes.BOOL
    release = ctypes.WinDLL("kernel32").LocalFree
    release.argtypes = [ctypes.c_void_p]
    release.restype = ctypes.c_void_p
    if not fn(ctypes.byref(before), None, None, None, None, 1, ctypes.byref(after)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(after.data, after.length)
    finally:
        ctypes.memset(after.data, 0, after.length)
        release(after.data)


def key(role, create=False):
    if role not in ("release", "catalog"):
        raise ValueError(role)
    path = Path(os.environ["LOCALAPPDATA"]) / "GSMXAR" / "Pro3-Signing" / (role+".dpapi")
    if create and not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        wrapped = protect(Ed25519PrivateKey.generate().private_bytes_raw())
        with path.open("xb") as f:
            f.write(wrapped)
            f.flush()
            os.fsync(f.fileno())
    return Ed25519PrivateKey.from_private_bytes(protect(path.read_bytes(), decrypt=True))


def pub(private):
    return base64.b64encode(private.public_key().public_bytes_raw()).decode("ascii")


if __name__ == "__main__":
    public = Path(__file__).resolve().parents[1] / "pro3" / "public.py"
    if public.exists():
        raise SystemExit("Public keys already exist. Use the original signing account.")
    keys = {role: pub(key(role, True)) for role in ("release", "catalog")}
    with public.open("x", encoding="utf-8") as f:
        f.write("# Verification only. Do not copy publisher keys into the product.\nPUBLIC = " + repr(keys) + "\n")
    print("Both public keys written and DPAPI readback verified.")
