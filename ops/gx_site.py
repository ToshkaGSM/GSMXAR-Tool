"""Switch website listing and both download paths for the GSMXAR Tool 1.0 rebrand.
publish <private-backup-directory> <V3-digest> <GSMXAR-digest>
restore <private-backup-directory> <GSMXAR-digest> <V3-digest>
The listing is modified only if the previous id, name, size and URL all match.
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

sys.path.insert(0, "/opt/mtkclient-channel")
from pro3_channel import ROOT, metadata
from pro3.trust import descriptor, validate_file, write_atomic, require

SITE = Path("/root/gsmxar_backend")
LEGACY = "MTKClientPro.exe"
CURRENT = "GSMXARTool.exe"
LABEL = "GSMXAR Tool 1.0.exe"
BASE = "https://gsmxar.online/api/uploads/"
IDENT = "fi_2d18c49c"
V3 = "970429948fb1fda3c1175e0c8aca03b392db3347e074a4e3e7729586ece83931"


def rows(con):
    return con.execute("SELECT id,name,size,url FROM files WHERE id=? OR url IN (?,?)",
                       (IDENT, BASE+LEGACY, BASE+CURRENT)).fetchall()


def listing(d, branded):
    return (IDENT, LABEL if branded else LEGACY, f'{d["size"]/1048576:.1f} MB',
            BASE+(CURRENT if branded else LEGACY))


def copy(src, dest, desc):
    with src.open("rb") as f, dest.open("xb") as out:
        shutil.copyfileobj(f, out, 1 << 20)
        out.flush()
        os.fsync(out.fileno())
    dest.chmod(0o600)
    validate_file(dest, desc, exe=True)


def sync(path):
    fd = os.open(path, os.O_DIRECTORY|os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def publish(action, backup, before, after):
    require(action in ("publish", "restore") and before != after)
    forward = action == "publish"
    require(all(re.fullmatch(r"[a-f0-9]{64}", digest) for digest in (before, after)))
    require((before if forward else after) == V3)
    require(backup.is_absolute() and backup.resolve() == backup and Path("/root") in backup.parents)
    require(SITE not in backup.parents and SITE != backup)
    db = SITE/"gsmxar.db"
    uploads = SITE/"uploads"
    live, branded = uploads/LEGACY, uploads/CURRENT
    require(db.is_file() and db.resolve() == db and live.is_file() and live.resolve() == live)
    require(branded.resolve() == branded and uploads.stat().st_dev == SITE.stat().st_dev)
    previous = descriptor(live)
    require(previous["sha256"] == before)
    validate_file(live, previous, exe=True)
    oldrow = listing(previous, not forward)
    if forward:
        require(not branded.exists() and not branded.is_symlink())
        release, _ = metadata(ROOT, "release")
        require(release["version"] == "4.0.0")
        info = release["file"]
        src = ROOT/"files"/after
    else:
        snapshot = json.loads((backup/"row.json").read_bytes())
        src = backup/LEGACY
        info = snapshot["file"]
        require(snapshot["replaced_by"] == before and list(listing(info, False)) == snapshot["row"])
        require(branded.is_file() and branded.samefile(live))
        validate_file(branded, previous, exe=True)
    require(info["sha256"] == after)
    validate_file(src, info, exe=True)
    newrow = listing(info, forward)
    tmp = SITE/(".tool-next-"+uuid.uuid4().hex)
    revert = SITE/(".tool-previous-"+uuid.uuid4().hex)
    with contextlib.closing(sqlite3.connect(db.as_uri()+"?mode=rw", uri=True, timeout=10,
                                           isolation_level=None)) as con:
        require(rows(con) == [oldrow], "Unexpected site listing")
        if forward:
            backup.mkdir(mode=0o700, parents=False, exist_ok=False)
            copy(live, backup/LEGACY, previous)
            write_atomic(backup/"row.json", json.dumps(
                {"row": oldrow, "file": previous, "replaced_by": after}, ensure_ascii=False).encode())
            sync(backup)
            sync(backup.parent)
        keep_revert = False
        try:
            copy(src, tmp, info)
            os.link(live, revert)
            validate_file(revert, previous, exe=True)
            con.execute("BEGIN IMMEDIATE")
            switched = new_link = unlinked = False
            try:
                require(rows(con) == [oldrow] and live.samefile(revert))
                modified = con.execute("UPDATE files SET name=?,size=?,url=? "
                                       "WHERE id=? AND name=? AND size=? AND url=?", (*newrow[1:], *oldrow))
                require(modified.rowcount == 1 and rows(con) == [newrow])
                if forward:
                    os.link(tmp, branded)  # Atomic, fails if someone else created the destination.
                    new_link = True
                else:
                    require(branded.samefile(revert))
                os.replace(tmp, live)
                switched = True
                if not forward:
                    branded.unlink()
                    unlinked = True
                sync(uploads)
                sync(SITE)
                con.execute("COMMIT")
            except BaseException:
                if con.in_transaction:
                    keep_revert = True
                    try:
                        if unlinked:
                            os.link(revert, branded)
                        if new_link:
                            require(branded.samefile(live if switched else tmp))
                            branded.unlink()
                        if switched:
                            os.replace(revert, live)
                        sync(uploads)
                        sync(SITE)
                        keep_revert = False
                    finally:
                        con.execute("ROLLBACK")
                raise
            validate_file(live, info, exe=True)
            require(rows(con) == [newrow])
            require(branded.samefile(live) if forward else not branded.exists())
            print(action, newrow, after, "backup", backup)
        finally:
            tmp.unlink(missing_ok=True)
            if not keep_revert:
                revert.unlink(missing_ok=True)


if __name__ == "__main__":
    os.umask(0o077)
    with (ROOT/".publisher.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        publish(sys.argv[1], Path(sys.argv[2]), sys.argv[3], sys.argv[4])
