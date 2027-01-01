"""Produce a local, self-contained desktop source bundle. No secrets, firmware or server code."""
import os
import hashlib
from pathlib import Path
import re
import zipfile
import importlib.metadata as md
from pro3 import PRODUCT_VERSION, RELEASE, VERSION

from pro3.drivers import FILES, VCOM, verified, vcom_dir, verified_vcom
from pro3.trust import verify, validate_file, sha

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/"dist"/("GSMXAR-"+VERSION)
CLIENT=ROOT/"build/v3-ship/src"
ENGINE=ROOT/"build/v3-engine"
TARGET=OUT/f"GSMXARTool-{VERSION}-source.zip"
INSTRUCTIONS=f"""# GSMXAR Tool {VERSION} — Windows x64

This archive contains the selected desktop source used to make the executable.
There are no private signing identities, customer data or server implementations.
Only the public protocol and verification keys needed by the client are included.

1. Extract to a clean directory. Use Python 3.13 x64 and a virtual environment.
2. Run python -m pip install -r build-versions.txt
3. Use Visual Studio 2022 with the C++ desktop workload and Git. Run
   powershell -File native/sprd/build.ps1
   The script checks out the pinned Apache-2.0 UniFlash-Core revision and compiles
   sprd-stock.exe and pac-check.dll. Its CMake project generates the Windows SDK
   compatibility edit without changing the dependency checkout.
4. Run python -B -m unittest discover -s tests
   All Android responses in this test suite are simulated.
5. Run python -B mtk_pro_tool.py --verify-installation
6. Run python -B -m PyInstaller --distpath dist/GSMXAR-{VERSION} GSMXARTool.spec

The profile list is a signed snapshot. The product version is {".".join(map(str,PRODUCT_VERSION))}.
The compatible OTA release number is {".".join(map(str,RELEASE))}.
Rebuilt files have different hashes and are not authorized for the official
update channel. See LICENSE and THIRD_PARTY-GSMXAR.txt. USB drivers in the build
folder are pinned vendor packages. They are never installed by these steps.
"""

def make():
    signed=ROOT/"build"/("gx-channel" if VERSION=="1.0" else "gx-channel-"+VERSION)/"release.json"
    manifest=verify(signed.read_bytes(),"release")
    validate_file(OUT/"GSMXARTool.exe",manifest["file"],exe=True)
    catalog=verify((ROOT/"pro3/catalog.json").read_bytes(),"catalog")
    entries={}
    def add(name,data=None):
        name=Path(name).as_posix()
        if data is None:
            data=ROOT/name
        if isinstance(data,Path):
            if data.is_symlink() or not data.resolve().is_relative_to(ROOT):
                raise ValueError(name)
            data=data.read_bytes()
        if isinstance(data,str):
            data=data.encode("utf8")
        if (name in entries or name.startswith("/") or ".." in name.split("/") or
            re.search(r"\.(?:auth|key|crt|pem|pfx|db|sqlite3?|dpapi|cms|env|age|pac|pyc)$",name,re.I)):
            raise ValueError(name)
        if name.startswith("server/") and name not in ("server/__init__.py","server/guard_protocol.py","server/guard_public.py"):
            raise ValueError(name)
        if name.endswith((".py",".txt",".md",".cpp",".spec")) and re.search(
            rb"-----BEGIN [^\n]*PRIVATE KEY|github_pat_[A-Za-z0-9_]{20}|ghp_[A-Za-z0-9]{20}|[0-9]{9,12}:[\w-]{34}",data):
            raise ValueError("Unexpected credential-like content in "+name)
        entries[name]=data
    for p in sorted(CLIENT.rglob("*.py")):
        add(p.relative_to(CLIENT),p)
    add("tests/test_gx_adb.py")
    add("tests/test_gx_agents.py")
    add("tests/test_gx_bootloader.py")
    add("tests/test_gx_fastboot_wire.py")
    add("tests/test_gx_brom.py")
    add("tests/test_gx_13_ui.py")
    add("tests/test_gx_recovery.py")
    add("tests/test_gx_recovery_ui.py")
    add("tests/test_gx_recovery_wire.py")
    add("tests/test_gx_zip.py")
    add("tests/test_gx_payload.py")
    add("tests/test_gx_preloader.py")
    add("pro3/assets/preloaders.gxz")
    add("tests/test_gx_typography.py")
    for name in ("THIRD_PARTY-GSMXAR.txt","LICENSE","GSMXARTool.ico","requirements-pro.txt",
                 "pro3/catalog.json","ops/gx_version.txt","native/sprd/sprd_stock.cpp","native/sprd/pac_check.cpp",
                 "native/sprd/build.ps1","native/sprd/CMakeLists.txt","adb.exe","fastboot.exe","AdbWinApi.dll",
                 "AdbWinUsbApi.dll","mtkclient/Windows/libusb-1.0.dll","build/v3-drivers/UsbDk-LICENSE"):
        add(name)
    for p in sorted((ROOT/"pro3/icons").glob("*.svg")):
        add(p.relative_to(ROOT))
    for group,pattern in (("fonts","*.ttf"),("fonts","*-OFL.txt"),("device","gx-*.webp")):
        for p in sorted((ROOT/"pro3/assets"/group).glob(pattern)):
            add(p.relative_to(ROOT))
    for name in ("ops/gx_art.py","ops/gx_icon.py",f"GSMXAR-Tool-{VERSION}.md"):
        add(name)
    for name in FILES:
        add(verified(name).relative_to(ROOT))
    verified_vcom()
    for name in VCOM:
        add((vcom_dir()/name).relative_to(ROOT))
    for name in sorted({p["bundled"] for p in catalog["models"]}):
        profile=next(p for p in catalog["models"] if p["bundled"]==name)
        path=validate_file(ROOT/"mtkclient/Loader"/name,profile["da"])
        add(path.relative_to(ROOT))
    spec=(ROOT/"GSMXARTool.spec").read_text("utf8")
    spec=spec[:spec.index("builder = ")]+"app = root\n"+spec[spec.index("sys.path.insert("):]
    add("GSMXARTool.spec",spec)
    add("README.md",INSTRUCTIONS)
    add("licenses/UniFlash-Core/LICENSE",ENGINE/"src/LICENSE")
    pinned=["PyQt6","PyQt6-Qt6","PyQt6-sip","segno","cryptography","defusedxml","pycryptodomex",
            "pycryptodome","pyusb","colorama","capstone","pyserial","pyinstaller","pyinstaller-hooks-contrib"]
    add("build-versions.txt","".join(f"{p}=={md.version(p)}\n" for p in pinned))
    for dist in pinned:
        for f in md.files(dist) or ():
            if ".dist-info/" in str(f) and f.name.lower().startswith(("license","copying","notice")):
                path=Path(f.locate())
                if path.is_file() and path.stat().st_size < 500000:
                    dest="licenses/"+dist+"/"+f.name
                    if dest not in entries:
                        add(dest,path.read_bytes())
    add("SHA256SUMS.txt","".join(hashlib.sha256(v).hexdigest()+"  "+k+"\n" for k,v in sorted(entries.items())))
    temp=TARGET.with_suffix(".tmp")
    with zipfile.ZipFile(temp,"x",compression=zipfile.ZIP_DEFLATED,compresslevel=5) as z:
        for name,value in sorted(entries.items()):
            z.writestr(name,value)
    with zipfile.ZipFile(temp) as z:
        if z.testzip() is not None or len(z.namelist())!=len(entries):
            raise ValueError("Archive check failed")
    os.replace(temp,TARGET)
    print(TARGET.name,len(entries),TARGET.stat().st_size,sha(TARGET))


if __name__=="__main__":
    make()
