"""Loopback smoke test. Run in /opt/mtkclient-channel as mtkguard, e.g. python3 -B -s - < check.py.
Production data is read-only. Every test uses a new private SQLite fixture and an ephemeral TCP port.
"""
import contextlib
import hashlib
from pathlib import Path
import secrets
import sqlite3
import tempfile
import threading
import time
import urllib.request
import urllib.error

from pro3_channel import channel, ROOT, advertised, audit
from pro3.trust import verify, require


def test():
    groups = audit(ROOT,release=True)
    with tempfile.TemporaryDirectory() as testdir:
        db=Path(testdir)/"test.sqlite"
        with contextlib.closing(sqlite3.connect(db,isolation_level=None)) as con, channel(ROOT,db,0) as srv:
            require(srv.server_address[0]=="127.0.0.1")
            con.execute("PRAGMA journal_mode=WAL")
            token=secrets.token_urlsafe(32)
            headers={"Authorization":"Bearer "+token,"X-MTK-Hwid":"TEST-FIXTURE"}
            con.execute("CREATE TABLE sessions (token TEXT, hwid TEXT, kill INTEGER, last_seen INTEGER)")
            con.execute("INSERT INTO sessions VALUES (?,?,0,?)",(token,headers["X-MTK-Hwid"],int(time.time())))
            thread=threading.Thread(target=srv.serve_forever,daemon=True)
            thread.start()
            base="http://127.0.0.1:"+str(srv.server_address[1])+"/"
            opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
            def request(path, status=200, h=headers):
                target=urllib.request.Request(base+path,headers=h)
                try:
                    r=opener.open(target,timeout=20)
                except urllib.error.HTTPError as error:
                    r=error
                require(r.status==status and 'no-store' in r.headers.get('Cache-Control',''))
                return r
            try:
                request("health",204,{}).close()
                request("release.json",401,{}).close()
                request("catalog.json",401,{**headers,"X-MTK-Hwid":"WRONG-HWID"}).close()
                request("auth/redmi-9a/DA.bin",404).close()
                for role in ("release","catalog"):
                    with request(role+".json") as r:
                        data=verify(r.read(),role,current=(0,0,0))
                        print("Verified",role,data.get('version') or len(data['models']))
                for digest,desc in {d["sha256"]:d for d in advertised(ROOT)}.items():
                    path="files/"+digest
                    request(path,401,{}).close()
                    request(path,416,{**headers,"Range":"bytes="+str(desc["size"])+"-"}).close()
                    with request(path,206,{**headers,"Range":"bytes=0-63"}) as start:
                        require(start.headers["Content-Range"]==f'bytes 0-63/{desc["size"]}')
                        first=start.read()
                        require(len(first)==64)
                    sha=hashlib.sha256(first)
                    with request(path,206,{**headers,"Range":"bytes=64-"}) as rest:
                        require(rest.headers["ETag"] == '"'+digest+'"')
                        require(int(rest.headers["Content-Length"]) == desc["size"]-64)
                        while chunk:=rest.read(512<<10):
                            sha.update(chunk)
                    require(sha.hexdigest()==digest)
                    print("Resume + SHA-256",digest[:12],desc["size"])
                con.execute("UPDATE sessions SET kill=1")
                request("catalog.json",401).close()
                request("release.json",401).close()
                con.execute("UPDATE sessions SET kill=0,last_seen=0")
                request("release.json",401).close()
                print("Revocation and expiration OK",groups)
            finally:
                srv.shutdown()
                thread.join(3)


if __name__=="__main__":
    test()
