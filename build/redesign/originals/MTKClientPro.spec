# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_submodules
from PyInstaller.utils.hooks import collect_all

datas = [('mtkclient', 'mtkclient'), ('mtk.py', '.'), ('MTK_ClientPro.ico', '.'), ('adb.exe', '.'), ('fastboot.exe', '.'), ('AdbWinApi.dll', '.'), ('AdbWinUsbApi.dll', '.')]
binaries = []
hiddenimports = ['usb.backend.libusb1', 'usb.backend.libusb0', 'usb.backend.openusb', 'serial.tools.list_ports', 'auth_guard', 'spft_tools', 'fastboot_tools', 'spft_flash_fix', 'chipset_db']
hiddenimports += collect_submodules('usb')
tmp_ret = collect_all('Cryptodome')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('capstone')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]


a = Analysis(
    ['mtk_pro_tool.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='MTKClientPro',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['MTK_ClientPro.ico'],
)
