"""Optional Windows port driver, obtained directly from the Microsoft Update Catalog.

Windows ranks driver packages and makes the final signature / policy decision.
No detection by opening USB, no filter replacements and no automatic restart.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import urllib.request

from . import catalog, drivers, trust

URL = ("https://catalog.s.download.windowsupdate.com/d/msdownload/update/driver/drvs/2016/07/"
       "20896845_fdc6bb5aa9a9bac99adf85d931d6c21d1130a96e.cab")
CATALOG = "https://www.catalog.update.microsoft.com/ScopedViewInline.aspx?updateid=a8ad4484-f192-4ea7-9b50-777734349a00"
VERSION = "3.0.1504.0"
SIZE = 129336
SHA = "ce72e97c07582ad41debfaeee6f6284ecd28285df5f9caa05193653fb236561f"
PACKAGE = {
    "cdc-acm.cat": (19221, "725bc4a97b6803cdc8219fa0a29cfaa6476e32fb60a50d800824de6af33b9005"),
    "cdc-acm.inf": (16116, "8ccaee1496ec84b9c6bf51f6c39b2ec5fd72779039a034c1ce73ccf46ecd7b5d"),
    "x64/usb2ser.sys": (151184, "67aeb01b5d4e6ca8c669efb12a7876a378cea4cae2810dd790d2dac5f07d6e52"),
    "x86/usb2ser.sys": (119952, "3ba628e15bbfa7a1de69b347410b9e2c03b3f521f486f77edb3ae7750e7ad4d1"),
}
PORTS = {"0003": "BROM", "2000": "PreLoader", "2001": "DA VCOM"}


def cache():
    return catalog.app_data() / "drivers" / ("MediaTek-" + VERSION + ".cab")


def system_dir():
    import ctypes as c
    from ctypes import wintypes as w
    kernel = c.WinDLL("kernel32", use_last_error=True)
    buf = c.create_unicode_buffer(32768)
    kernel.GetSystemDirectoryW.argtypes = [w.LPWSTR, w.UINT]
    kernel.GetSystemDirectoryW.restype = w.UINT
    if not 0 < kernel.GetSystemDirectoryW(buf, len(buf)) < len(buf):
        raise c.WinError(c.get_last_error())
    return Path(buf.value)


def supported():
    if os.name != "nt" or sys.getwindowsversion().build < 14393:
        return False
    import ctypes as c
    # Native processor architecture, not that of an x64 app emulated on ARM.
    info = c.create_string_buffer(64)
    c.windll.kernel32.GetNativeSystemInfo(c.byref(info))
    return int.from_bytes(info.raw[:2], "little") == 9  # PROCESSOR_ARCHITECTURE_AMD64


def staged():
    """Only report this exact package in the store, not an active device."""
    if not supported():
        return False
    size, digest = PACKAGE["cdc-acm.inf"]
    folder = system_dir() / "DriverStore" / "FileRepository"
    try:
        for directory in folder.glob("cdc-acm.inf_amd64_*"):
            inf = directory / "cdc-acm.inf"
            if inf.is_file() and inf.stat().st_size == size and trust.sha(inf) == digest:
                return True
    except OSError:
        pass
    return False


def checked(data):
    trust.require(len(data) == SIZE and hashlib.sha256(data).hexdigest() == SHA,
                  "Неверный пакет MediaTek. Нужен оригинальный CAB версии " + VERSION + " из каталога Microsoft.")
    return data


def local(path):
    p = Path(path)
    trust.require(p.is_file() and not p.is_symlink() and p.stat().st_size == SIZE,
                  "Нужен оригинальный CAB MediaTek размером 129 336 байт.")
    with p.open("rb") as f:
        return checked(f.read(SIZE + 1))


def cached():
    try:
        local(cache())
        return True
    except (OSError, ValueError):
        return False


class _Direct(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("Каталог Microsoft вернул перенаправление. Откройте проверенный CAB с диска.")


def fetch():
    try:
        req = urllib.request.Request(URL, headers={"Accept-Encoding": "identity"})
        with urllib.request.build_opener(_Direct).open(req, timeout=16) as response:
            trust.require(response.status == 200 and response.geturl() == URL, "Неожиданный ответ каталога Microsoft.")
            data = response.read(SIZE + 1)
    except OSError:
        raise ValueError("Нет доступа к каталогу Microsoft. Проверьте сеть или откройте оригинальный CAB с диска.") from None
    return checked(data)


def acquire(path=None):
    data = fetch() if path is None else local(path)
    dest = cache()
    trust.require(not dest.is_symlink() and dest.parent.resolve() == catalog.app_data().resolve() / "drivers",
                  "Папка драйверов перенаправлена. Выберите локальную папку приложения.")
    trust.write_atomic(dest, checked(data))
    return local(dest)


def verify_tree(root):
    root = Path(root).resolve()
    for name, (size, digest) in PACKAGE.items():
        path = root / name
        trust.require(path.resolve() == path and not path.is_symlink(), "Неверное расположение драйвера.")
        trust.validate_file(path, {"size": size, "sha256": digest})
    inf = root / "cdc-acm.inf"
    raw = inf.read_bytes().lower()
    trust.require(all(("usb\\vid_0e8d&pid_" + pid).encode() in raw for pid in PORTS),
                  "В INF отсутствуют порты MediaTek.")
    return inf


def extract(data, root):
    root = Path(root).resolve()
    path = root / "MediaTek.cab"
    with path.open("xb") as f:
        f.write(checked(data))
    folder = root / "driver"
    folder.mkdir()
    expand = system_dir() / "expand.exe"
    res = subprocess.run([str(expand), str(path), "-F:*", str(folder)], cwd=expand.parent,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=subprocess.CREATE_NO_WINDOW, shell=False, timeout=30)
    trust.require(res.returncode == 0, "Windows не смогла извлечь пакет MediaTek.")
    return verify_tree(folder)


def install():
    """Called after explicit consent. PnPUtil checks the Microsoft catalog on import."""
    trust.require(supported(), "Драйвер доступен для Windows 10 (1607+) и 11 на x64.")
    data = local(cache())
    with tempfile.TemporaryDirectory(prefix="GSMXAR-MTK-", ignore_cleanup_errors=True) as temp:
        path = extract(data, temp)
        return drivers._install_inf(path)
