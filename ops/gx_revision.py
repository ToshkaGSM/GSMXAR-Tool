"""One-off rollout, pinned to the GSMXAR Tool 1.0 and 1.0.1 artifacts.
Run as root, in the private staging folder. No service changes, keys or client sessions.
"""
from pathlib import Path
import fcntl
import os
import contextlib
import json
import sqlite3
import subprocess
import sys
import uuid

STAGE = Path(__file__).resolve().parent
if STAGE != Path("/root/gsmxar-1.0.1-1798816118520") or STAGE.stat().st_mode & 0o077:
    raise RuntimeError("Not the private release directory")
os.umask(0o077)
sys.path.insert(0,str(STAGE))
import v3_promote as promote
import gx_site as site
from pro3.trust import sha, require, verify, validate_file, write_atomic
from pro3_channel import ROOT, metadata, audit

OLD = "5a5986c5cf9b57b009853b5d25a24d42a3c1e2b2857199c03bce40f07e09ae7f"
NEW = "632053eb6df5468efd9168d3e92968f9e4cbf0d7e29a0f649655a8a15fa6eb91"
OLD_BLOB = "94ff4d24949552310d0a8364760b22911d95feb7bd1225b6fb954c84f7139907"
NEW_BLOB = "ee8d6403b66860dec22721b97de69a0fd65b2ee4c93d4646121a3f83a5d030bf"
CATALOG = "9fed3320bd9d18acc01ccb8778d73a9a1c2dd0bcc5e3d148349bd865564e25b4"
BACKUP = STAGE/"before-site"
HISTORICAL = ROOT/"history/release-before-1798816118520.json"
LIVE = ROOT/"release.json"
UPLOADS = site.SITE/"uploads"



def listing(desc, updated):
    return (site.IDENT,"GSMXAR Tool "+("1.0.1" if updated else "1.0")+".exe",
            f'{desc["size"]/1048576:.1f} MB',site.BASE+site.CURRENT)


def revise(folder, channel, backup, *, forward):
    upload = folder/"uploads"
    live, alias = upload/site.CURRENT, upload/site.LEGACY
    db = folder/"gsmxar.db"
    require(backup.is_absolute() and backup.resolve()==backup and STAGE in backup.parents)
    require(folder==site.SITE or STAGE in folder.parents)
    require(db.is_file() and all(path.resolve()==path for path in (db,live,alias)))
    require(live.is_file() and live.samefile(alias) and upload.stat().st_dev==folder.stat().st_dev)
    before, after = (OLD,NEW) if forward else (NEW,OLD)
    original = site.descriptor(live)
    require(original["sha256"]==before)
    validate_file(live,original,exe=True)
    release = metadata(channel,"release")[0]
    require(release["version"]=="4.0.1" and release["file"]["sha256"]==NEW)
    if forward:
        target = release["file"]
        src = channel/"files"/NEW
    else:
        snapshot=json.loads((backup/"row.json").read_bytes())
        target=snapshot["file"]
        require(snapshot["replaced_by"]==before and tuple(snapshot["row"])==listing(target,False))
        src=backup/site.CURRENT
    require(target["sha256"]==after)
    validate_file(src,target,exe=True)
    oldrow, newrow=listing(original,not forward),listing(target,forward)
    temp = [folder/(".gx-install-"+uuid.uuid4().hex) for _ in range(4)]
    first, second, undo1, undo2 = temp
    with contextlib.closing(sqlite3.connect(db.as_uri()+"?mode=rw",uri=True,timeout=10,isolation_level=None)) as con:
        require(site.rows(con)==[oldrow],"Unexpected download entry")
        if forward:
            backup.mkdir(mode=0o700,parents=False,exist_ok=False)
            site.copy(live,backup/site.CURRENT,original)
            write_atomic(backup/"row.json",json.dumps(
                {"row":oldrow,"file":original,"replaced_by":after},ensure_ascii=False).encode())
            site.sync(backup)
            site.sync(backup.parent)
        recovering=False
        try:
            site.copy(src,first,target)
            os.link(first,second)
            os.link(live,undo1)
            os.link(alias,undo2)
            require(undo1.samefile(undo2))
            validate_file(undo1,original,exe=True)
            con.execute("BEGIN IMMEDIATE")
            try:
                require(site.rows(con)==[oldrow] and live.samefile(undo1) and alias.samefile(undo2))
                modified=con.execute("UPDATE files SET name=?,size=? WHERE id=? AND name=? AND size=? AND url=?",
                                     (*newrow[1:3],*oldrow))
                require(modified.rowcount==1 and site.rows(con)==[newrow])
                os.replace(first,live)
                os.replace(second,alias)
                require(alias.samefile(live))
                site.sync(upload)
                site.sync(folder)
                con.execute("COMMIT")
            except BaseException:
                if con.in_transaction:
                    recovering=True
                    try:
                        if not live.samefile(undo1):
                            os.replace(undo1,live)
                        if not alias.samefile(undo2):
                            os.replace(undo2,alias)
                        site.sync(upload)
                        site.sync(folder)
                        recovering=False
                    finally:
                        con.execute("ROLLBACK")
                raise
            validate_file(live,target,exe=True)
            require(site.rows(con)==[newrow] and live.samefile(alias))
            print("Published" if forward else "Restored",newrow,after,flush=True)
        finally:
            if not recovering:
                for path in temp:
                    path.unlink(missing_ok=True)


def services():
    rows = subprocess.check_output(["systemctl","is-active","gsmxar","nginx","mtkguard","mtkclient-channel"],text=True)
    require(rows.split()==["active"]*4)
    require(sha(ROOT/"catalog.json")==CATALOG)


def channel_test():
    path = STAGE/"v3_server_check.py"
    require(sha(path)=="b7da9a65994a7d98c3b12d7d9f55d55a8bdd3ff8fc208d0429ee49f570cc49a3")
    subprocess.run(["runuser","-u","mtkguard","--","python3","-B","-s","-"],
                   cwd="/opt/mtkclient-channel",input=path.read_bytes(),timeout=130,check=True)
    services()


def restore_channel():
    require(sha(LIVE)==NEW_BLOB and sha(HISTORICAL)==OLD_BLOB)
    old = verify(HISTORICAL.read_bytes(),"release",current=(0,0,0))
    require(old["version"]=="4.0.0" and old["file"]["sha256"]==OLD)
    validate_file(ROOT/"files"/OLD,old["file"],exe=True)
    temp=ROOT/(".restore-"+uuid.uuid4().hex)
    write_atomic(temp,HISTORICAL.read_bytes())
    promote.owner(temp)
    os.replace(temp,LIVE)
    site.sync(ROOT)
    require(sha(LIVE)==OLD_BLOB)
    print("1.0 server announcement restored. Client version checks unchanged.",flush=True)


def preflight():
    services()
    for path, digest in [(STAGE/"gx_site.py","bf4e5b2b2e787f565a15551c9064179f358f10f0978a2a95cc576f9162246b65"),
                         (STAGE/"v3_promote.py","5a25da5fc3ef621c1d785b7f9f755f1ca39f2d2a6b777d06adb0a42fc23e4ef4"),
                         (STAGE/"v3_server_check.py","b7da9a65994a7d98c3b12d7d9f55d55a8bdd3ff8fc208d0429ee49f570cc49a3"),
                         (STAGE/"release.json",NEW_BLOB),(LIVE,OLD_BLOB)]:
        require(path.resolve()==path and sha(path)==digest)
    require(not BACKUP.exists() and not HISTORICAL.exists())
    require((UPLOADS/site.CURRENT).samefile(UPLOADS/site.LEGACY))
    original=metadata(ROOT,"release")[0]["file"]
    release=metadata(STAGE,"release")[0]
    require(release["file"]["sha256"]==NEW and release["version"]=="4.0.1")
    require(original["sha256"]==OLD and release["serial"]==1798816118520)
    validate_file(UPLOADS/site.LEGACY,original,exe=True)
    validate_file(ROOT/"files"/OLD,original,exe=True)
    validate_file(STAGE/"files"/NEW,release["file"],exe=True)
    db=sqlite3.connect((site.SITE/"gsmxar.db").as_uri()+"?mode=ro",uri=True)
    try:
        require(site.rows(db)==[listing(original,False)])
    finally:
        db.close()
    print("Ready",release["version"],release["file"],flush=True)


def activate():
    preflight()
    try:
        promote.activate("release",STAGE)
        require(sha(LIVE)==NEW_BLOB and sha(HISTORICAL)==OLD_BLOB)
        site.sync(ROOT/"history")
        site.sync(ROOT)
        channel_test()
        revise(site.SITE, ROOT, BACKUP, forward=True)
    except BaseException:
        if sha(LIVE)==NEW_BLOB and sha(UPLOADS/site.CURRENT)==OLD and sha(UPLOADS/site.LEGACY)==OLD:
            restore_channel()
        raise
    require(sha(BACKUP/site.CURRENT)==OLD and sha(UPLOADS/site.CURRENT)==NEW)
    services()
    print("GSMXAR 1.0.1 LIVE",audit(ROOT,release=True),flush=True)


def restore():
    require(sha(LIVE)==NEW_BLOB and sha(HISTORICAL)==OLD_BLOB)
    require(sha(BACKUP/site.CURRENT)==OLD)
    require(verify(HISTORICAL.read_bytes(),"release",current=(0,0,0))["file"]["sha256"]==OLD)
    revise(site.SITE, ROOT, BACKUP, forward=False)
    restore_channel()
    channel_test()


if __name__=="__main__":
    with (ROOT/".publisher.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        {"check":preflight, "publish":activate, "restore":restore}[sys.argv[1]]()
