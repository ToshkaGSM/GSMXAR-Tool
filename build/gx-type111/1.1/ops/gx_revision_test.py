"""Private rehearsal of the site/OTA maintenance release with two download paths."""
from pathlib import Path
import tempfile
import sqlite3
import sys
import os
import shutil
from unittest.mock import patch

sys.path.insert(0,str(Path.cwd().resolve()))
import gx_revision as r
import v3_server_check as server_checks
from pro3.trust import sha, require

r.preflight()
old = r.metadata(r.ROOT,"release")[0]["file"]
release = r.metadata(r.STAGE,"release")[0]
with tempfile.TemporaryDirectory(dir=r.STAGE) as sandbox:
    dest = Path(sandbox)
    channel = dest/"channel"
    channel.mkdir()
    (channel/"files").mkdir()
    for role in ("release","catalog"):
        shutil.copyfile(r.ROOT/(role+".json"),channel/(role+".json"))
    from pro3_channel import advertised
    for digest in {d["sha256"] for d in advertised(r.ROOT)}:
        shutil.copyfile(r.ROOT/"files"/digest,channel/"files"/digest)
    r.promote.ROOT = server_checks.ROOT = channel
    r.promote.activate("release",r.STAGE)
    require(sha(channel/"release.json")==r.NEW_BLOB)
    require(sha(channel/"history"/r.HISTORICAL.name)==r.OLD_BLOB)
    require(sha(channel/"catalog.json")==r.CATALOG)
    server_checks.test()
    folder = dest/"fixture"
    uploads = folder/"uploads"
    uploads.mkdir(parents=True)
    live, alias = uploads/r.site.CURRENT, uploads/r.site.LEGACY
    os.link(channel/"files"/r.OLD, live)
    os.link(live,alias)
    db = sqlite3.connect(folder/"gsmxar.db",isolation_level=None)
    db.execute("CREATE TABLE files (id TEXT PRIMARY KEY, name TEXT, size TEXT, url TEXT, folder_id TEXT DEFAULT 'zzz',img TEXT DEFAULT 'x')")
    db.execute("INSERT INTO files(id,name,size,url) VALUES(?,?,?,?)",r.listing(old,False))
    db.execute("INSERT INTO files(id,name,size,url) VALUES('keep','keep','keep','keep')")
    def state(updated=False):
        require(r.site.rows(db)==[r.listing(release["file"] if updated else old,updated)])
        require(db.execute("SELECT id,name,size,url FROM files WHERE id='keep'").fetchall()==[("keep",)*4])
        require(db.execute("SELECT folder_id,img FROM files WHERE id=?", (r.site.IDENT,)).fetchall()==[("zzz","x")])
        require(live.samefile(alias) and sha(live)==(r.NEW if updated else r.OLD))
        require(not list(folder.glob(".gx-install-*")))
    state()
    def inject(saved,forward):
        faults=[False]
        replace=os.replace
        def flaky(src,target):
            if target==alias and not faults[0]:
                faults[0]=True
                raise OSError("QA interrupted alias update")
            replace(src,target)
        with patch.object(os,"replace",flaky):
            try:
                r.revise(folder,channel,saved,forward=forward)
            except OSError as e:
                require(faults[0] and str(e)=="QA interrupted alias update")
            else:
                raise RuntimeError("Missing I/O failure")
        print("Rollback after interrupted alias update",forward)
    inject(dest/"fail",True)
    state()
    r.revise(folder,channel,dest/"before",forward=True)
    state(True)
    inject(dest/"before",False)
    state(True)
    r.revise(folder,channel,dest/"before",forward=False)
    state()
    db.close()
    require(sha(r.LIVE)==r.OLD_BLOB and sha(r.UPLOADS/r.site.CURRENT)==r.OLD)
    print("PASSED private update and restore", release["version"])
