"""Run in the private staging directory on Linux. Only artificial site records are writable."""
import os
import sqlite3
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path.cwd().resolve()))
import gx_site as s

os.umask(0o077)
stage = Path.cwd().resolve()
assert stage.parent == Path("/root") and stage.name.startswith("gsmxar-1.0-")
original = s.SITE / "uploads" / s.LEGACY
old = s.descriptor(original)
assert old["sha256"] == s.V3
new = s.metadata(stage, "release")[0]["file"]
s.validate_file(stage/"files"/new["sha256"], new, exe=True)

with tempfile.TemporaryDirectory(dir=stage) as sandbox:
    s.ROOT = stage
    here = Path(sandbox)
    s.SITE = here/"fixture"
    uploads = s.SITE/"uploads"
    uploads.mkdir(parents=True)
    live, branded = uploads/s.LEGACY, uploads/s.CURRENT
    s.copy(original, live, old)
    db = sqlite3.connect(s.SITE/"gsmxar.db", isolation_level=None)
    db.execute("CREATE TABLE files (id TEXT PRIMARY KEY, name TEXT, size TEXT, url TEXT, folder_id TEXT DEFAULT 'abc', img TEXT DEFAULT 'x')")
    db.execute("INSERT INTO files(id,name,size,url) VALUES(?,?,?,?)", s.listing(old,False))
    db.execute("INSERT INTO files(id,name,size,url) VALUES('keep','keep','keep','keep')")
    def state(forward=False):
        assert s.rows(db) == [s.listing(new if forward else old,forward)]
        assert db.execute("SELECT id,name,size,url FROM files WHERE id='keep'").fetchall() == [("keep",)*4]
        assert db.execute("SELECT folder_id,img FROM files WHERE id=?", (s.IDENT,)).fetchall() == [("abc","x")]
        assert s.descriptor(live) == (new if forward else old)
        assert branded.samefile(live) if forward else not branded.exists()
    oldhash, digest = old["sha256"], new["sha256"]
    state()
    # Existing unrelated uploads must not be overwritten.
    branded.write_bytes(b"untouched")
    try:
        s.publish("publish",here/"bad",oldhash,digest)
    except ValueError:
        pass
    else:
        raise AssertionError("Unexpected overwrite")
    assert branded.read_bytes() == b"untouched" and not (here/"bad").exists()
    branded.unlink()
    real_sync = s.sync
    def fail(action, saved, before, after):
        faults = [False]
        def unreliable(path):
            if path == uploads and not faults[0]:
                faults[0] = True
                raise OSError("QA forced sync failure")
            real_sync(path)
        with patch.object(s, "sync", unreliable):
            try:
                s.publish(action,saved,before,after)
            except OSError as e:
                assert str(e) == "QA forced sync failure" and faults[0]
            else:
                raise AssertionError("Missing I/O failure")
        print(action,"rolled back on injected I/O failure")
    fail("publish", here/"failed", oldhash, digest)
    state()
    s.publish("publish", here/"backup", oldhash, digest)
    state(True)
    fail("restore", here/"backup", digest, oldhash)
    state(True)
    s.publish("restore", here/"backup", digest, oldhash)
    state()
    assert not list(s.SITE.glob(".tool-*"))
    assert s.descriptor(original) == old
    db.close()
    print("PASSED private website publish, restore, alias, conflicts and rollback")
