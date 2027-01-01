"""Atomically replace the single existing site download, preserving its URL and file id.
Run as root: python3 -I -B v3_site.py publish /root/<private-backup> <expected-old-sha> <expected-new-sha>
Rollback:   python3 -I -B v3_site.py restore /root/<private-backup> <expected-new-sha> <expected-old-sha>
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import uuid

sys.path.insert(0,"/opt/mtkclient-channel")
from pro3_channel import ROOT, metadata
from pro3.trust import descriptor, validate_file, write_atomic, require

SITE = Path("/root/gsmxar_backend")
NAME = "MTKClientPro.exe"
URL = "https://gsmxar.online/api/uploads/" + NAME
IDENT = "fi_2d18c49c"


def rows(con):
    return con.execute("SELECT id,name,size,url FROM files WHERE id=? OR url=?", (IDENT,URL)).fetchall()


def copy(src, dest, desc):
    with src.open("rb") as f, dest.open("xb") as out:
        shutil.copyfileobj(f,out,1<<20)
        out.flush()
        os.fsync(out.fileno())
    dest.chmod(0o600)
    validate_file(dest,desc,exe=True)


def sync(path):
    fd = os.open(path, os.O_DIRECTORY|os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def publish(action, backup, before, after):
    require(action in ("publish","restore") and before != after)
    require(all(re.fullmatch(r"[a-f0-9]{64}", digest) for digest in (before,after)))
    require(backup.is_absolute() and backup.resolve()==backup and Path("/root") in backup.parents)
    require(SITE not in backup.parents and SITE != backup)
    db = SITE/"gsmxar.db"
    live = SITE/"uploads"/NAME
    require(db.is_file() and db.resolve()==db and live.is_file() and live.resolve()==live)
    previous = descriptor(live)
    require(previous["sha256"] == before)
    validate_file(live,previous,exe=True)
    if action=="publish":
        release,_ = metadata(ROOT,"release")
        info=release["file"]
        src=ROOT/"files"/after
        label=f'{info["size"]/1048576:.1f} MB'
    else:
        snapshot=json.loads((backup/"row.json").read_bytes())
        src=backup/NAME
        info=snapshot["file"]
        require(snapshot["replaced_by"]==before and snapshot["row"][0]==IDENT)
        label=snapshot["row"][2]
    require(info["sha256"]==after)
    validate_file(src,info,exe=True)
    tmp=SITE/(".mtkclient-"+uuid.uuid4().hex)
    revert=SITE/(".mtkclient-previous-"+uuid.uuid4().hex)
    with contextlib.closing(sqlite3.connect(db.as_uri()+"?mode=rw",uri=True,timeout=10,isolation_level=None)) as con:
        result=rows(con)
        require(len(result)==1)
        row=result[0]
        require((row[0],row[1],row[3]) == (IDENT,NAME,URL))
        require(row[2] == f'{previous["size"]/1048576:.1f} MB')
        if action=="publish":
            backup.mkdir(mode=0o700,parents=False,exist_ok=False)
            copy(live,backup/NAME,previous)
            write_atomic(backup/"row.json",json.dumps(
                {"row":row,"file":previous,"replaced_by":after},ensure_ascii=False).encode())
            sync(backup)
        try:
            copy(src,tmp,info)
            os.link(live,revert)
            validate_file(revert,previous,exe=True)
            con.execute("BEGIN IMMEDIATE")
            try:
                require(rows(con)==result and os.path.samefile(live,revert))
                modified=con.execute("UPDATE files SET size=? WHERE id=? AND url=? AND size=?",
                                     (label,IDENT,URL,row[2]))
                require(modified.rowcount == 1 and rows(con)==[(IDENT,NAME,label,URL)])
                os.replace(tmp,live)
                sync(live.parent)
                con.execute("COMMIT")
            except BaseException:
                if con.in_transaction:
                    if not tmp.exists() and not os.path.samefile(live,revert):
                        os.replace(revert,live)
                        sync(live.parent)
                    con.execute("ROLLBACK")
                raise
            validate_file(live,info,exe=True)
            require(rows(con)==[(IDENT,NAME,label,URL)])
            print(action,NAME,label,after,"backup",backup)
        finally:
            tmp.unlink(missing_ok=True)
            # If recovering from a failed filesystem rollback, retain the previous inode.
            if revert.exists() and (os.path.samefile(live,revert) or rows(con)==[(IDENT,NAME,label,URL)]):
                revert.unlink()


if __name__ == "__main__":
    os.umask(0o077)
    with (ROOT/".publisher.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        publish(sys.argv[1],Path(sys.argv[2]),sys.argv[3],sys.argv[4])
