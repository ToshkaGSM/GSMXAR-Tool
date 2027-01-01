"""One-off rollout, pinned to the tested V3 and GSMXAR Tool 1.0 artifacts.
Run as root, in the private staging folder. No service changes, keys or client sessions.
"""
from pathlib import Path
import fcntl
import os
import sqlite3
import subprocess
import sys
import uuid

STAGE = Path(__file__).resolve().parent
if STAGE != Path("/root/gsmxar-1.0-1798815233971") or STAGE.stat().st_mode & 0o077:
    raise RuntimeError("Not the private release directory")
os.umask(0o077)
sys.path.insert(0,str(STAGE))
import v3_promote as promote
import gx_site as site
from pro3.trust import sha, require, verify, validate_file, write_atomic
from pro3_channel import ROOT, metadata, audit

NEW = "5a5986c5cf9b57b009853b5d25a24d42a3c1e2b2857199c03bce40f07e09ae7f"
OLD_BLOB = "aafebe1a4965d515c3d57b16de49be8b57edc539d653f48f83eadf154798553a"
NEW_BLOB = "94ff4d24949552310d0a8364760b22911d95feb7bd1225b6fb954c84f7139907"
CATALOG = "9fed3320bd9d18acc01ccb8778d73a9a1c2dd0bcc5e3d148349bd865564e25b4"
BACKUP = STAGE/"before-site"
HISTORICAL = ROOT/"history/release-before-1798815233971.json"
LIVE = ROOT/"release.json"
UPLOADS = site.SITE/"uploads"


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
    require(old["version"]=="3.0.0" and old["file"]["sha256"]==site.V3)
    validate_file(ROOT/"files"/site.V3,old["file"],exe=True)
    temp=ROOT/(".restore-"+uuid.uuid4().hex)
    write_atomic(temp,HISTORICAL.read_bytes())
    promote.owner(temp)
    os.replace(temp,LIVE)
    site.sync(ROOT)
    require(sha(LIVE)==OLD_BLOB)
    print("V3 server announcement restored. Client version checks unchanged.",flush=True)


def preflight():
    services()
    for path, digest in [(STAGE/"gx_site.py","bf4e5b2b2e787f565a15551c9064179f358f10f0978a2a95cc576f9162246b65"),
                         (STAGE/"v3_promote.py","5a25da5fc3ef621c1d785b7f9f755f1ca39f2d2a6b777d06adb0a42fc23e4ef4"),
                         (STAGE/"v3_server_check.py","b7da9a65994a7d98c3b12d7d9f55d55a8bdd3ff8fc208d0429ee49f570cc49a3"),
                         (STAGE/"release.json",NEW_BLOB),(LIVE,OLD_BLOB)]:
        require(path.resolve()==path and sha(path)==digest)
    require(not BACKUP.exists() and not HISTORICAL.exists())
    require(not (UPLOADS/site.CURRENT).exists() and not (UPLOADS/site.CURRENT).is_symlink())
    original=metadata(ROOT,"release")[0]["file"]
    release=metadata(STAGE,"release")[0]
    require(release["file"]["sha256"]==NEW and release["version"]=="4.0.0")
    require(original["sha256"]==site.V3 and release["serial"]==1798815233971)
    validate_file(UPLOADS/site.LEGACY,original,exe=True)
    validate_file(ROOT/"files"/site.V3,original,exe=True)
    validate_file(STAGE/"files"/NEW,release["file"],exe=True)
    db=sqlite3.connect((site.SITE/"gsmxar.db").as_uri()+"?mode=ro",uri=True)
    try:
        require(site.rows(db)==[site.listing(original,False)])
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
        site.publish("publish",BACKUP,site.V3,NEW)
    except BaseException:
        if sha(LIVE)==NEW_BLOB and not (UPLOADS/site.CURRENT).exists():
            restore_channel()
        raise
    require(sha(BACKUP/site.LEGACY)==site.V3 and sha(UPLOADS/site.CURRENT)==NEW)
    services()
    print("GSMXAR 1.0 LIVE",audit(ROOT,release=True),flush=True)


def restore():
    require(sha(LIVE)==NEW_BLOB and sha(HISTORICAL)==OLD_BLOB)
    require(sha(BACKUP/site.LEGACY)==site.V3)
    require(verify(HISTORICAL.read_bytes(),"release",current=(0,0,0))["file"]["sha256"]==site.V3)
    site.publish("restore",BACKUP,NEW,site.V3)
    restore_channel()
    channel_test()


if __name__=="__main__":
    with (ROOT/".publisher.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        {"check":preflight, "publish":activate, "restore":restore}[sys.argv[1]]()
