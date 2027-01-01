"""Read-only Windows QA for a signed release, with temporary local fixture DB and no USB."""
from __future__ import annotations

import argparse
import zipfile
import sys
import contextlib
import os
import secrets
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
from unittest.mock import patch
import urllib.request

from pro3 import RELEASE, VERSION, trust, update
from server import pro3_channel

ROOT=Path(__file__).resolve().parents[1]
CHANNEL=ROOT/"build"/("gx-channel" if VERSION=="1.0" else "gx-channel-"+VERSION)
URL="https://gsmxar.online/api/uploads/GSMXARTool.exe"


def startup(file, folder, count):
    run=subprocess.run([file,"--verify-installation"],capture_output=True,timeout=100,cwd=folder,input=b"",
        env={**os.environ,"PYINSTALLER_RESET_ENVIRONMENT":"1","QT_QPA_PLATFORM":"offscreen"})
    if run.returncode or f"{count} profiles".encode("ascii") not in run.stdout:
        raise RuntimeError(run.stdout[-800:],run.stderr[-800:])
    if b"GSMXAR Tool" not in run.stdout or b"NETWORK OFF" not in run.stdout:
        raise RuntimeError("Missing new desktop summary")
    if RELEASE >= (4,1,0) and b"MI Cleaner and empty selection OK" not in run.stdout:
        raise RuntimeError("Missing ADB and MI Cleaner smoke check")
    if RELEASE >= (4,2,0) and b"ZIP, SHA-256, modes and commands OK" not in run.stdout:
        raise RuntimeError("Missing recovery smoke check")
    if RELEASE >= (4,2,0) and b"ZIP browser" not in run.stdout:
        raise RuntimeError("Missing ZIP browser smoke check")
    if RELEASE >= (4,2,0) and not all(s in run.stdout for s in (b"unpacked raw and ZIP", b"verified DRAM catalog")):
        raise RuntimeError("Missing payload and DRAM smoke checks")
    if RELEASE >= (4,3,0) and b"Bootloader review, partitions, BROM driver and DA selection OK" not in run.stdout:
        raise RuntimeError("Missing bootloader and DA checks")
    print("Desktop self-test OK",file.name,flush=True)

def prior_acceptance(root, release, version, archive):
    import cryptography
    # Run the actual historical client validator with the original public key.
    folder = root/("prior-"+version)
    package = folder/"pro3"
    package.mkdir(parents=True)
    with zipfile.ZipFile(ROOT/archive) as original:
        for name in ("__init__", "public", "trust", "catalog", "update"):
            target = package/(name+".py")
            target.write_bytes(original.read(f"pro3/{name}.py"))
    code = """
import sys
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
sys.path.insert(1,sys.argv[3])
from pro3 import update, RELEASE
assert ".".join(map(str,RELEASE))==sys.argv[4]
manifest=update.newer(Path(sys.argv[1]).read_bytes())
assert manifest["file"]["sha256"] == sys.argv[2]
print("Original",sys.argv[4],"accepted signed update", manifest["version"])
"""
    subprocess.run([sys.executable,"-I","-B","-X","utf8","-c",code,str(CHANNEL/"release.json"), release["sha256"],
                    str(Path(cryptography.__file__).resolve().parents[1]),version],
               env={**os.environ,"LOCALAPPDATA":str(folder/"AppData")},cwd=folder,check=True,timeout=40)


def exercise(root,release,signed,exe,originals):
    manifest=trust.verify(signed,"release")
    assert manifest["file"]==release and trust.version(manifest["version"])==RELEASE
    prior_acceptance(root, release, "3.0.0", "build/gx-v3-original/v3-20270101.zip")
    if RELEASE>(4,0,0):
        prior_acceptance(root, release, "4.0.0", "dist/GSMXAR-1.0/GSMXARTool-1.0-source.zip")
    if RELEASE>(4,0,1):
        prior_acceptance(root, release, "4.0.1", "dist/GSMXAR-1.0.1/GSMXARTool-1.0.1-source.zip")
    if RELEASE>(4,1,0):
        prior_acceptance(root, release, "4.1.0", "dist/GSMXAR-1.1/GSMXARTool-1.1-source.zip")
    if RELEASE>(4,1,1):
        prior_acceptance(root, release, "4.1.1", "dist/GSMXAR-1.1.1/GSMXARTool-1.1.1-source.zip")
    if RELEASE>(4,2,0):
        prior_acceptance(root, release, "4.2.0", "dist/GSMXAR-1.2/GSMXARTool-1.2-source.zip")
    db=root/"test.sqlite"
    session=(secrets.token_urlsafe(32),"VERIFY-MTKPRO")
    with contextlib.closing(sqlite3.connect(db,isolation_level=None)) as con, pro3_channel.channel(CHANNEL,db,0) as srv:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("CREATE TABLE sessions (token TEXT, hwid TEXT, kill INTEGER, last_seen INTEGER)")
        con.execute("INSERT INTO sessions VALUES (?,?,0,?)",(*session,int(time.time())))
        thread=threading.Thread(target=srv.serve_forever,daemon=True)
        thread.start()
        try:
            with patch.object(trust,"SERVER",f"http://127.0.0.1:{srv.server_port}"), patch.dict(
                    os.environ,{"LOCALAPPDATA":str(root/"AppData"),"NO_PROXY":"127.0.0.1","no_proxy":"127.0.0.1"}):
                # Query the same two APIs and use the exact updater as the GUI.
                assert update.check(session)==(manifest,signed)
                catalog,_=trust.get_metadata("catalog",session)
                files={p["da"]["sha256"]:p["da"] for p in catalog["models"] if p["bundled"]}
                for digest,info in files.items():
                    trust.validate_file(ROOT/"mtkclient/Loader"/next(
                        p["bundled"] for p in catalog["models"] if p["da"]==info and p["bundled"]),info)
                count=len(trust.verify((ROOT/"pro3/catalog.json").read_bytes(),"catalog")["models"])
                out=root/"Программа с сервера.exe"
                part=root/(release["sha256"]+".partial")
                def interrupted(received,total):
                    if received>=total//3:
                        raise InterruptedError()
                try:
                    trust.download(release,out,session,interrupted,exe=True)
                except InterruptedError:
                    pass
                else:
                    raise RuntimeError("The test did not interrupt the download")
                assert not out.exists() and 0<part.stat().st_size<release["size"]
                offset=part.stat().st_size
                checkpoints=[]
                trust.download(release,out,session,lambda n,total:checkpoints.append(n),exe=True)
                assert not part.exists() and checkpoints[0]>=offset and checkpoints[-1]==release["size"]
                print("Verified resumed client download at",offset,"of",release["size"],flush=True)
                trust.validate_file(out,release,exe=True)
                startup(out,root,count)
                for i,source in enumerate(originals):
                    original=trust.sha(source)
                    assert update.LEGACY.get(original)==source.stat().st_size
                    target=root/f"Сервисная программа {i}.exe"
                    shutil.copyfile(source,target)
                    backup=update.migrate_legacy(target,exe,signed)
                    assert backup.samefile(target.with_name(target.name+".old")) and trust.sha(backup)==original==trust.sha(source)
                    trust.validate_file(target,release,exe=True)
                    startup(target,root,count)
                    print("Prior build retained",source,original[:12],flush=True)
        finally:
            srv.shutdown()
            thread.join(3)


def public(release):
    # No access tokens are used to verify the public site URL.
    req=urllib.request.Request(URL,headers={"Cache-Control":"no-cache","Accept-Encoding":"identity"})
    with urllib.request.build_opener(trust.NoRedirect).open(req,timeout=75) as r:
        trust.require(r.status==200 and int(r.headers["Content-Length"])==release["size"])
        import hashlib
        digest=hashlib.sha256()
        total=0
        while buf:=r.read(1048576):
            digest.update(buf)
            total+=len(buf)
            trust.require(total<=release["size"])
        trust.require(total==release["size"] and digest.hexdigest()==release["sha256"])
    print("GSMXAR site matches release",release["sha256"])


if __name__=="__main__":
    if not __debug__:
        raise RuntimeError("Use a non-optimized Python for QA.")
    cli=argparse.ArgumentParser()
    cli.add_argument("exe",type=Path)
    cli.add_argument("--old",action="append",type=Path,default=[])
    cli.add_argument("--site",action="store_true")
    args=cli.parse_args()
    pro3_channel.audit(CHANNEL,release=True)
    data=(CHANNEL/"release.json").read_bytes()
    desc=trust.verify(data,"release")["file"]
    trust.validate_file(args.exe,desc,exe=True)
    with tempfile.TemporaryDirectory(prefix="GSMXAR проверка ") as folder:
        exercise(Path(folder),desc,data,args.exe.resolve(),args.old)
    if args.site:
        public(desc)
