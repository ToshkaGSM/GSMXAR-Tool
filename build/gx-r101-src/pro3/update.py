"""Signed desktop releases and a two-process Windows handoff.

The release metadata can describe bytes and a version only. The installer cannot
take an arbitrary destination. Only a sibling, byte-identical to the running
copy of the installer and still owned by the initiating process, is eligible.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import time
import uuid

from . import RELEASE, trust
from .catalog import _serial, app_data, remember

require = trust.require
PREFIX = ".mtk-update-"
NONCE = re.compile("[0-9a-f]{32}")
STAGE_FILES = frozenset({"release.json", "payload.bin", "apply.exe", "armed", "commit", "opened", "failed.bin"})
LEGACY = {
    "970429948fb1fda3c1175e0c8aca03b392db3347e074a4e3e7729586ece83931": 89142726,
    # Existing website distribution and its subsequent offline-Guard build.
    "005408ccf13cb12d1acf9eff74fb29e6eaebedd2152554745e2fa887fe16f8a6": 83308205,
    "5c7729c28f1abbf2918126c2691f46998fa53e3fc97e9aa94fcf585ef499a14c": 89665641,
}


def regular(file):
    s = file.lstat()
    require(stat.S_ISREG(s.st_mode) and not getattr(s, "st_file_attributes", 0) & 0x400
            and s.st_nlink == 1, "Недопустимый тип файла обновления.")


def location(file):
    file = Path(file).absolute()
    require(file.is_absolute() and not str(file).startswith("\\\\") and file.suffix.lower() == ".exe"
            and not file.name.startswith(("-", ".")) and ":" not in file.name
            and ".." not in file.parts, "Укажите локальный EXE на диске.")
    reason = "Автообновление не поддерживает ссылки на папки или сетевые диски."
    if os.name == "nt":
        # A Windows shortcut name such as USERNA~1 can be supplied by TEMP,
        # a shell picker or the bootloader. Expand it without accepting links.
        dll = ctypes.WinDLL("kernel32", use_last_error=True)
        drive = dll.GetDriveTypeW
        drive.argtypes, drive.restype = [wintypes.LPCWSTR], wintypes.UINT
        require(drive(file.anchor) in (2,3,6), reason)
        expand = dll.GetLongPathNameW
        expand.argtypes = [wintypes.LPCWSTR,wintypes.LPWSTR,wintypes.DWORD]
        expand.restype = wintypes.DWORD
        result = ctypes.create_unicode_buffer(32768)
        require(0 < expand(str(file),result,len(result)) < len(result), reason)
        file = Path(result.value)
        require(not file.name.startswith(("-", ".")) and file.suffix.lower()==".exe" and
                not any(p.lstat().st_file_attributes & 0x400 for p in file.parents), reason)
    regular(file)
    require(file.resolve(strict=True) == file, reason)
    return file


def stage_for(target, nonce):
    require(NONCE.fullmatch(nonce), "Неверная сессия обновления.")
    directory = target.parent / (PREFIX + nonce)
    require(directory.resolve() == directory and directory.is_dir() and not directory.is_symlink()
            and not getattr(directory.lstat(), "st_file_attributes", 0) & 0x400)
    return directory


def newer(signed):
    payload = trust.verify(signed, "release", floor=_serial("release"))
    require(trust.version(payload["version"]) > RELEASE, "Эта версия уже установлена.")
    return payload


def check(session):
    require(session, "Для проверки обновлений войдите в Guard через интернет.")
    payload, data = trust.get_metadata("release", session, _serial("release"))
    remember("release", payload)
    return payload, data


def startup(command):
    env = os.environ.copy()
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return subprocess.Popen([str(x) for x in command], cwd=Path(command[0]).parent, env=env, close_fds=True,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _replace(target, replacement, backup=None):
    """Single-volume Windows replacement, preserving the old executable."""
    if os.name == "nt":
        win = ctypes.WinDLL("kernel32", use_last_error=True)
        fn = win.ReplaceFileW
        fn.argtypes = [wintypes.LPCWSTR]*3 + [wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p]
        fn.restype = wintypes.BOOL
        if not fn(str(target), str(replacement), str(backup) if backup else None, 0, None, None):
            raise ctypes.WinError(ctypes.get_last_error())
    else:  # Tests on other build hosts.
        if backup:
            shutil.copyfile(target, backup)
        os.replace(replacement, target)


def swap(target, payload, old, timeout=40):
    until = time.monotonic() + timeout
    while True:
        try:
            _replace(target, payload, old)
            return
        except OSError as exc:
            # Onefile's bootloader can finish deleting its temp dir after the
            # application process has exited. Retry only transient sharing failures.
            if (getattr(exc, "winerror", 0) not in (5, 32, 33) or not target.exists() or old.exists()
                    or time.monotonic() >= until):
                raise
            time.sleep(.25)


def cleanup(target, nonce):
    """No recursion and no deletion outside this handoff's private staging directory."""
    try:
        folder = stage_for(Path(target), nonce)
        entries = list(folder.iterdir())
        for file in entries:
            require(file.name in STAGE_FILES)
            regular(file)
        for file in sorted(entries, key=lambda x: x.name != "apply.exe"):
            file.unlink()
        folder.rmdir()
    except (OSError, ValueError):
        return False
    return True


@dataclass(frozen=True)
class Pending:
    target: Path
    nonce: str
    helper: object

    def commit(self):
        require(self.helper.poll() is None, "Модуль обновления закрылся.")
        file = stage_for(self.target, self.nonce) / "commit"
        with file.open("xb") as f:
            f.write(b"commit")


def stage(target, signed, session, tick):
    target = location(target)
    manifest = newer(signed)
    desc = manifest["file"]
    cached = app_data() / "updates" / (desc["sha256"] + ".verified")
    cached.parent.mkdir(parents=True, exist_ok=True)
    require(shutil.disk_usage(target.parent).free > desc["size"] + target.stat().st_size + (64 << 20),
            "Недостаточно места рядом с программой.")
    tick(0, desc["size"])
    trust.download(desc, cached, session, tick, exe=True)
    tick(desc["size"], desc["size"])
    nonce = uuid.uuid4().hex
    folder = target.parent / (PREFIX + nonce)
    folder.mkdir(mode=0o700)
    try:
        stage_for(target, nonce)
        for source, name in ((cached, "payload.bin"), (target, "apply.exe")):
            with source.open("rb") as src, (folder / name).open("xb") as out:
                shutil.copyfileobj(src, out, length=1 << 20)
                out.flush()
                os.fsync(out.fileno())
        trust.validate_file(folder / "payload.bin", desc, exe=True)
        require(trust.sha(folder / "apply.exe") == trust.sha(target), "Ошибка копирования текущей версии.")
        trust.write_atomic(folder / "release.json", signed)
        tick(1, 0)
        return folder
    except Exception:
        cleanup(target, nonce)
        raise


def prepare(target, signed, session, tick):
    require(os.name == "nt" and getattr(sys, "frozen", False), "Установка доступна в Windows-сборке.")
    target = location(target)
    require(target == Path(sys.executable).absolute())
    folder = stage(target, signed, session, tick)
    nonce = folder.name[len(PREFIX):]
    try:
        helper = startup([folder / "apply.exe", "--finish-update", str(os.getpid()), target.name])
        deadline = time.monotonic()+80
        while not (folder / "armed").is_file():
            require(helper.poll() is None, "Модуль установки не запустился. Текущая версия сохранена.")
            require(time.monotonic() < deadline, "Не удалось запустить обновление вовремя.")
            time.sleep(.15)
        return Pending(target, nonce, helper)
    except Exception:
        cleanup(target, nonce)
        raise


def parent_wait(pid, target, folder):
    """Verify the initiating image and keep its process handle until it exits."""
    dll = ctypes.WinDLL("kernel32", use_last_error=True)
    open_process = dll.OpenProcess
    open_process.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    open_process.restype = wintypes.HANDLE
    query = dll.QueryFullProcessImageNameW
    query.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
    query.restype = wintypes.BOOL
    wait = dll.WaitForSingleObject
    wait.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    wait.restype = wintypes.DWORD
    dll.CloseHandle.argtypes = (wintypes.HANDLE,)
    proc = open_process(0x00100000 | 0x1000, False, pid)
    require(proc, "Предыдущая копия больше не работает.")
    try:
        size = wintypes.DWORD(32768)
        path = ctypes.create_unicode_buffer(size.value)
        require(query(proc, 0, path, ctypes.byref(size)) and Path(path.value).resolve() == target,
                "Запрос получен от другой программы.")
        (folder / "armed").touch(exist_ok=False)
        require(wait(proc, 100000) == 0, "Предыдущая копия не закрылась.")
        regular(folder / "commit")
        require((folder / "commit").read_bytes() == b"commit")
    finally:
        dll.CloseHandle(proc)


def inspect_handoff(exe, name):
    exe = location(exe)
    require(exe.name == "apply.exe" and exe.parent.name.startswith(PREFIX))
    require(name and Path(name).name == name and not any(c in name for c in "/\\:") and name.endswith((".exe", ".EXE", ".Exe")))
    target = location(exe.parent.parent / name)
    folder = stage_for(target, exe.parent.name[len(PREFIX):])
    require(folder == exe.parent and trust.sha(exe) == trust.sha(target), "Исходная копия программы изменилась.")
    regular(folder / "release.json")
    require((folder / "release.json").stat().st_size <= trust.META_LIMIT)
    payload = newer((folder / "release.json").read_bytes())
    regular(folder / "payload.bin")
    trust.validate_file(folder / "payload.bin", payload["file"], exe=True)
    return target, folder, payload


def await_window(proc, folder, timeout=120):
    deadline = time.monotonic()+timeout
    while True:
        if (folder / "opened").is_file():
            return True
        if proc.poll() is not None:
            return (folder / "opened").is_file()
        if time.monotonic() > deadline:
            # Never roll back under a live process, it might be operating a phone.
            return None
        time.sleep(.2)


def install(exe, name, launch=startup):
    """Run after parent shutdown. No live jobs can overlap the replacement."""
    target, folder, manifest = inspect_handoff(exe, name)
    nonce = folder.name[len(PREFIX):]
    old = target.with_name(name + ".old")
    # Keep an earlier .old even on subsequent successful upgrades.
    previous = None
    if old.exists() or old.is_symlink():
        regular(old)
        previous = target.with_name(name + "." + uuid.uuid4().hex[:12] + ".old")
        old.rename(previous)
    try:
        swap(target, folder / "payload.bin", old)
    except Exception:
        if not target.exists() and old.exists() and trust.sha(old)==trust.sha(exe):
            old.rename(target)
        if previous is not None and not old.exists():
            previous.rename(old)
        raise
    try:
        trust.validate_file(target, manifest["file"], exe=True)
        require(trust.sha(old) == trust.sha(exe), "Не совпала резервная копия предыдущей версии.")
        child = launch([target, "--installed", nonce])
    except Exception:
        child = None
    opened = await_window(child, folder) if child is not None else False
    if opened is False:
        require(trust.sha(old) == trust.sha(exe), "Старая версия повреждена. Проверьте копию вручную.")
        swap(target, old, folder / "failed.bin")
        if previous:
            previous.rename(old)
        launch([target, "--restored", nonce])
        return False
    if opened is None:
        raise trust.ChannelError("Новая копия ещё работает, но не подтвердила запуск. Проверьте её окно.")
    return True


def finish_update(args):
    try:
        require(getattr(sys, "frozen", False) and os.name == "nt" and len(args)==2)
        pid, name = args
        require(pid.isdecimal() and 0 < int(pid) < 1<<32)
        exe = Path(sys.executable)
        target, folder, _ = inspect_handoff(exe, name)
        parent_wait(int(pid), target, folder)
        return 0 if install(exe, name) else 2
    except Exception as exc:
        try:
            trust.write_atomic(app_data() / "last-update-error.txt",
                               (str(exc) or type(exc).__name__).encode("utf-8")[:1800])
            if "folder" in locals() and (folder / "commit").exists() and os.name=="nt":
                ctypes.windll.user32.MessageBoxW(None, str(exc)[:360], "GSMXAR Tool", 0x10)
        except Exception:
            pass
        return 1


def acknowledge(target, nonce, restored=False):
    """Called only after creating the new login window, before authentication."""
    target = location(target)
    folder = stage_for(target, nonce)
    regular(folder / "commit")
    regular(folder / "release.json")
    if restored:
        require(trust.sha(target) == trust.sha(folder / "apply.exe"))
    else:
        manifest = trust.verify((folder / "release.json").read_bytes(), "release")
        require(trust.version(manifest["version"]) == RELEASE)
        trust.validate_file(target, manifest["file"], exe=True)
        (folder / "opened").touch(exist_ok=False)
    return True


def migrate_legacy(target, source, signed):
    """One-time, opt-in installation for a recognised pre-OTA copy.

    Run from the already-open, verified V3 application. Never launch, overwrite
    or rename any unrecognised executable, including a different old build.
    """
    payload = trust.verify(signed, "release", floor=_serial("release"))
    require(trust.version(payload["version"]) == RELEASE)
    original, source = location(target), location(source)
    require(original != source, "Укажите старую копию программы.")
    trust.validate_file(source, payload["file"],exe=True)
    require(original.stat().st_size in LEGACY.values(), "Используйте оригинальную сборку MTKClient Pro V2 или V3.")
    digest = trust.sha(original)
    require(LEGACY.get(digest)==original.stat().st_size, "Контрольная сумма старой версии неизвестна.")
    backup = original.with_name(original.name + ".old")
    require(not backup.exists() and not backup.is_symlink(), "Рядом уже есть файл .old. Перенесите его в архив.")
    tmp = original.with_name(".mtk-copy-" + uuid.uuid4().hex)
    try:
        with source.open("rb") as src, tmp.open("xb") as out:
            shutil.copyfileobj(src, out, length=1 << 20)
            out.flush()
            os.fsync(out.fileno())
        trust.validate_file(tmp,payload["file"],exe=True)
        require(trust.sha(original)==digest, "Старая программа изменилась во время установки.")
        swap(original,tmp,backup,timeout=2)
        try:
            require(trust.sha(backup)==digest)
            trust.validate_file(original,payload["file"],exe=True)
        except Exception:
            swap(original,backup,tmp)
            raise
        return backup
    finally:
        tmp.unlink(missing_ok=True)
