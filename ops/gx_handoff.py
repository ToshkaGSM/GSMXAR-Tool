"""Build two temporary Windows onefile fixtures with a disposable trust root.
No user install, production keys, URLs, download or USB access.
"""
from pathlib import Path
import base64
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pro3 import trust, RELEASE

FIXTURE = r'''
from pathlib import Path
import sys, time
from pro3 import update
from pro3 import RELEASE
from pro3.catalog import app_data
exe = Path(sys.executable)
root = exe.parent
if sys.argv[1:2] == ["--finish-update"]:
    sys.exit(update.finish_update(sys.argv[2:]))
elif sys.argv[1:2] in (["--installed"],["--restored"]):
    if (root/"fail").exists() and sys.argv[1]=="--installed":
        sys.exit(71)
    try:
        update.acknowledge(exe, sys.argv[2], sys.argv[1]=="--restored")
    except Exception as exc:
        (root / "fixture_error").write_text(str(exc),"utf-8")
        sys.exit(72)
    (root/"result").write_text(sys.argv[1]+str(RELEASE), "ascii")
    for _ in range(100):
        time.sleep(.2)
        if update.cleanup(exe,sys.argv[2]):
            break
else:
    try:
        job = update.prepare(exe, (root / "signed").read_bytes(), ("unused", "unused"), lambda *_:None)
        job.commit()
    except Exception as exc:
        (root / "fixture_error").write_text(str(exc),"utf-8")
        sys.exit(73)
'''

def run():
    assert sys.platform == "win32"
    base = Path(__file__).resolve().parents[1]
    previous, archive = ((4,0,0),base/"dist/GSMXAR-1.0/GSMXARTool-1.0-source.zip") if "--from-1.0" in sys.argv else (
                         (3,0,0),base/"build/gx-v3-original/v3-20270101.zip")
    if "--from-1.0.1" in sys.argv:
        previous,archive = (4,0,1),base/"dist/GSMXAR-1.0.1/GSMXARTool-1.0.1-source.zip"
    if "--from-1.1" in sys.argv:
        previous,archive = (4,1,0),base/"dist/GSMXAR-1.1/GSMXARTool-1.1-source.zip"
    if "--from-1.1.1" in sys.argv:
        previous,archive = (4,1,1),base/"dist/GSMXAR-1.1.1/GSMXARTool-1.1.1-source.zip"
    if "--from-1.2" in sys.argv:
        previous,archive = (4,2,0),base/"dist/GSMXAR-1.2/GSMXARTool-1.2-source.zip"
    print("Testing handoff",previous,RELEASE,flush=True)
    with tempfile.TemporaryDirectory(prefix="gx-handoff-", dir=base/"build", ignore_cleanup_errors=True) as temp:
        sandbox = Path(temp)
        env = os.environ.copy()
        env.pop("PYTHONPATH",None)
        env.update(LOCALAPPDATA=str(sandbox/"localappdata"), PYINSTALLER_RESET_ENVIRONMENT="1")
        key = Ed25519PrivateKey.generate()
        pub = base64.b64encode(key.public_key().public_bytes_raw()).decode()
        installs = []
        for n in (0,1):
            folder = sandbox / f"src-{n}"
            package = folder / "pro3"
            package.mkdir(parents=True)
            for mod in ("trust","catalog","update"):
                if n == 0:
                    with zipfile.ZipFile(archive) as original:
                        (package/(mod+".py")).write_bytes(original.read(f"pro3/{mod}.py"))
                else:
                    shutil.copyfile(base/"pro3"/(mod+".py"), package/(mod+".py"))
            (package/"public.py").write_text("PUBLIC={'release':"+repr(pub)+"}\n","ascii")
            (package/"__init__.py").write_text(f"RELEASE={RELEASE if n else previous}\nSERVER='https://invalid.invalid/'\n","ascii")
            (folder/"fixture.py").write_text(FIXTURE,"utf-8")
            cmd=[sys.executable,"-m","PyInstaller","--noconfirm","--onefile","--windowed","--log-level","ERROR",
                 "--exclude-module","PyQt6","--exclude-module","PySide6","--exclude-module","tkinter","fixture.py"]
            subprocess.run(cmd, cwd=folder,env=env,check=True,timeout=240)
            installs.append(folder/"dist"/"fixture.exe")
            print("Built", n, installs[-1].stat().st_size, flush=True)
        old,new=installs
        desc = trust.descriptor(new)
        data = Path(env["LOCALAPPDATA"])/"MTKClientPro"/"v3"/"updates"
        data.mkdir(parents=True)
        shutil.copyfile(new,data/(desc["sha256"]+".verified"))
        now=int(time.time())
        payload=dict(schema=1,kind="release",version=".".join(map(str,RELEASE)),notes="Test",serial=1,issued=now,expires=now+7200,file=desc)
        sig=base64.b64encode(key.sign(trust.message("release",payload))).decode()
        for fail in (False,True):
            root=sandbox/("обновление 2" if fail else "обновление 1")
            root.mkdir()
            exe=root/"MTKClientPro.exe"
            shutil.copyfile(old,exe)
            (root/"signed").write_bytes(trust.canonical(dict(payload=payload,signature=sig)))
            if fail:
                (root/"fail").touch()
            proc=subprocess.Popen([exe], cwd=root, env=env)
            deadline = time.monotonic()+180
            while time.monotonic()<deadline:
                err=next((x for x in (root/"fixture_error",data.parent/"last-update-error.txt") if x.is_file()),None)
                if err:
                    raise RuntimeError(err.read_text("utf-8")[:500])
                if (root/"result").is_file() and not list(root.glob(".mtk-update-*")):
                    break
                time.sleep(.3)
            assert proc.wait(10)==0
            assert (root/"result").read_text("ascii")==("--restored"+str(previous) if fail else "--installed"+str(RELEASE))
            assert trust.sha(exe)==trust.sha(old if fail else new)
            if not fail:
                assert trust.sha(root/"MTKClientPro.exe.old")==trust.sha(old)
            assert not list(root.glob(".mtk-update-*"))
            print("Verified", "automatic rollback" if fail else "update and .old", flush=True)
            time.sleep(.7)

if __name__=="__main__":
    run()
