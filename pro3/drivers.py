"""Only the explicitly selected, pinned vendor installers are supported."""
from pathlib import Path
import sys
from . import trust

MSI = "UsbDk_1.0.22_x64.msi"
FILTER = "libusb-win32-devel-filter-1.5.0.0.exe"
FILES = {
    MSI: {"size": 6348800, "sha256":"91f6f695e1e13c656024e6d3b55620bf08d8835ef05ee0496935ba6bb62466a5"},
    FILTER: {"size": 2233216, "sha256":"effa11e21a80f26c71bd8929c3507bb1d3c8068b58c89a6547bad5483c70c71d"},
}
VCOM = {
    "sprdvcom.inf": (47776,"572bc8a8e7ff28523465d571e4be175f4b49730b15e4a9bfa5a06f80729fe449"),
    "sprdvcom.cat": (42340,"a1d2e975c3e8b9937a741ca9824fffcd77c1f4d36abf4cfe93fb552cff04d1ad"),
    "amd64/sprdvcom.sys": (45632,"c27ab0ec77caf2fc6dc941706dbb9f61883a57dccb99d7d2579b4f2724e84862"),
    "amd64/WdfCoInstaller01009.dll": (1730880,"d9e6d8b356b5a291a5c0fdbe319e8d91be7b5aeeab76e07eb321ef4c8269501b"),
    "i386/sprdvcom.sys": (41024,"59c3cdcf4f99a789e97ac37cebd194a810a2d51d042efa35586ab4a2d9dab061"),
    "i386/WdfCoInstaller01009.dll": (1471296,"0a7070963eb516c0c9e80c8bda9a2e226af4d6bec76b6c69db1bdf727db91808"),
}


def directory():
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "drivers"
    return Path(__file__).resolve().parents[1] / "build/v3-drivers"


def verified(name):
    trust.require(name in FILES, "Неизвестный установщик драйвера.")
    path = directory() / name
    trust.require(path.resolve() == directory().resolve() / name and not path.is_symlink(),
                  "Неожиданный путь к установщику.")
    return trust.validate_file(path, FILES[name])


def vcom_dir():
    if getattr(sys, "frozen", False):
        return directory() / "unisoc"
    return directory() / "umidigi/Driver_R4.20.1601/DriversForWin10/Drivers"


def verified_vcom():
    folder = vcom_dir()
    trust.require(folder.resolve().is_relative_to(directory().resolve()), "Неверная папка драйвера.")
    for name, (size, sha) in VCOM.items():
        path = folder / name
        trust.require(path.resolve() == folder.resolve()/name)
        trust.validate_file(path, {"size":size,"sha256":sha})
    return folder / "sprdvcom.inf"


def install_vcom():
    return _install_inf(verified_vcom().resolve())


def _install_inf(path):
    """Run Windows' own installer for this one fixed, signed INF, on explicit request.

    Never invoke a shell or a downloaded bootstrapper. Windows makes its own
    driver ranking, signature and elevation decisions. No automatic reboot.
    """
    import ctypes as c
    from ctypes import wintypes as w
    import subprocess
    trust.require(path.is_absolute() and path.name in ("sprdvcom.inf", "cdc-acm.inf") and
                  not path.is_symlink() and path.resolve() == path, "Неверный путь драйвера.")
    class Execute(c.Structure):
        _fields_ = [
            ("cbSize",w.DWORD),("fMask",w.DWORD),("hwnd",w.HWND),("lpVerb",w.LPCWSTR),
            ("lpFile",w.LPCWSTR),("lpParameters",w.LPCWSTR),("lpDirectory",w.LPCWSTR),
            ("nShow",c.c_int),("hInstApp",w.HINSTANCE),("lpIDList",c.c_void_p),
            ("lpClass",w.LPCWSTR),("hkeyClass",w.HKEY),("dwHotKey",w.DWORD),
            ("hIcon",w.HANDLE),("hProcess",w.HANDLE)]
    kernel = c.WinDLL("kernel32",use_last_error=True)
    shell = c.WinDLL("shell32",use_last_error=True)
    system = c.create_unicode_buffer(32768)
    kernel.GetSystemDirectoryW.argtypes = [w.LPWSTR,w.UINT]
    kernel.GetSystemDirectoryW.restype = w.UINT
    if not 0 < kernel.GetSystemDirectoryW(system,len(system)) < len(system):
        raise c.WinError(c.get_last_error())
    install = Execute(cbSize=c.sizeof(Execute),fMask=0x40|0x100|0x400,lpVerb="runas",
                      lpFile=str(Path(system.value)/"pnputil.exe"),lpDirectory=system.value,
                      lpParameters=subprocess.list2cmdline(["/add-driver",str(path),"/install"]),nShow=0)
    shell.ShellExecuteExW.argtypes = [c.POINTER(Execute)]
    shell.ShellExecuteExW.restype = w.BOOL
    kernel.WaitForSingleObject.argtypes = [w.HANDLE,w.DWORD]
    kernel.WaitForSingleObject.restype = w.DWORD
    kernel.GetExitCodeProcess.argtypes = [w.HANDLE,c.POINTER(w.DWORD)]
    kernel.CloseHandle.argtypes = [w.HANDLE]
    if not shell.ShellExecuteExW(c.byref(install)):
        raise c.WinError(c.get_last_error())
    trust.require(install.hProcess, "Windows не вернула состояние установки.")
    try:
        result = w.DWORD()
        if kernel.WaitForSingleObject(install.hProcess,0xffffffff) != 0 or not kernel.GetExitCodeProcess(
                install.hProcess,c.byref(result)):
            raise c.WinError(c.get_last_error())
        if result.value == 259 and path.name == "cdc-acm.inf":
            # No matching active device or an existing package outranks this one.
            return result.value
        trust.require(result.value in (0,3010),f"PnPUtil вернул код {result.value}. Проверьте setupapi.dev.log.")
        return result.value
    finally:
        kernel.CloseHandle(install.hProcess)
