# -*- mode: python ; coding: utf-8 -*-
"""Build a onefile Windows desktop release from an explicit client tree."""
import sys
import os
from pathlib import Path
import runpy

root = Path(SPECPATH).resolve()
builder = runpy.run_path(str(root/'ops/stock_tree.py'))
builder["make"]()
app = builder["OUT"]
sys.path.insert(0,str(app))
native=root/'build/v3-engine/out/Release'
loaders = ('MTK_DA_V5.bin','MTK_DA_V6.bin','MTK_AllInOne_DA_mt6590.bin')
datas = [(str(root/'mtkclient/Loader'/name),'mtkclient/Loader') for name in loaders]
from pro3.drivers import FILES as driver_files, VCOM
from pro3.trust import validate_file
for name, desc in driver_files.items():
    datas.append((str(validate_file(root/"build/v3-drivers"/name,desc)), "drivers"))
vcom = root/"build/v3-drivers/umidigi/Driver_R4.20.1601/DriversForWin10/Drivers"
for name,(size,digest) in VCOM.items():
    file=validate_file(vcom/name,{"size":size,"sha256":digest})
    datas.append((str(file),str(Path("drivers/unisoc")/Path(name).parent)))
datas.append((str(root/'build/v3-drivers/UsbDk-LICENSE'), 'licenses/UsbDk'))
datas.append((str(root/'THIRD_PARTY-GSMXAR.txt'), 'licenses'))
for group, pattern, count in (("fonts", "*.ttf", 2), ("fonts", "*-OFL.txt", 2), ("device", "gx-*.webp", 24)):
    items = sorted((root / "pro3/assets" / group).glob(pattern))
    if len(items) != count:
        raise RuntimeError(f"Missing desktop assets {group} / {pattern}")
    for p in items:
        datas.append((str(p), "pro3/assets/" + group))
datas += [(str(root/'pro3/assets/preloaders.gxz'),'pro3/assets'),
          (str(root/'pro3/catalog.json'),'pro3'), (str(root/'pro3/icons'/'*.svg'),'pro3/icons'),
          (str(root/'GSMXARTool.ico'),'.'),(str(root/'LICENSE'),'licenses/mtkclient'),
          (str(root/'build/v3-engine/src/LICENSE'),'licenses/UniFlash-Core')]
binaries = [(str(root/f),'.') for f in ('adb.exe','fastboot.exe','AdbWinApi.dll','AdbWinUsbApi.dll')]
binaries += [(str(native/f),'sprd') for f in ('pac-check.dll','sprd-stock.exe')]
binaries += [(str(root/'mtkclient/Windows/libusb-1.0.dll'),'mtkclient/Windows')]
hiddenimports = ['colorama','usb.core','usb.backend.libusb1','usb.backend.libusb0','serial.tools.list_ports_windows','auth_guard',
                 'spft_tools','fastboot_tools','chipset_db','pro_ui','segno','defusedxml.ElementTree',
                 'server.guard_protocol','server.guard_public','Cryptodome','PyQt6.QtNetwork','PyQt6.QtSvg']
excludes = ['ops','server.keygen','server.offline_bot','server.mtkguard_server','server.pro3_channel',
            'mtkclient.Library.Exploit','mtkclient.Library.Auth','mtkclient.Library.Hardware',
            'mtkclient.Library.mtk_main','mtkclient.Library.pltools','PySide6','PyQt5','matplotlib','IPython',
            'setuptools','tkinter','numpy','pytest']
a = Analysis([str(app/'mtk_pro_tool.py')], pathex=[str(app)], binaries=binaries, datas=datas,
    hiddenimports=hiddenimports, hookspath=[], hooksconfig={}, runtime_hooks=[], excludes=excludes,
    noarchive=False, optimize=0)
for name, path, _ in a.pure:
    if name.startswith(('mtkclient.','pro3.','server.')) or name in ('spft_tools','auth_guard','fastboot_tools','pro_ui'):
        if not Path(path).resolve().is_relative_to(app):
            raise RuntimeError(f"Incorrect client module {name}: {path}")
    if name.startswith('server.') and name not in ("server.guard_protocol", "server.guard_public"):
        raise RuntimeError(f"Unexpected server module: {name}")
for name, path, _ in a.datas + a.binaries:
    if any(t in name.lower() for t in ('.dpapi','.auth','.db','.sqlite','.pem','.key','.pac','.private','.pfx','.env','keygen.py')):
        raise RuntimeError("Unexpected client artifact "+name)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name="GSMXARTool", debug=False,
          bootloader_ignore_signals=False, strip=False, upx=False, runtime_tmpdir=None, console=False,
          disable_windowed_traceback=False, argv_emulation=False, target_arch=None, codesign_identity=None,
          entitlements_file=None, version=str(root/'ops/gx_version.txt'), icon=[str(root/'GSMXARTool.ico')])
