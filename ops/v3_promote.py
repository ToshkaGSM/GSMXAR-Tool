"""Activate an owner-signed catalogue or Windows release on the existing channel.
Run as root, e.g. python3 -I -B v3_promote.py catalog /root/fresh-bundle.
The folder contains <role>.json and files/<hash> for previously unknown files.
"""
from pathlib import Path
import fcntl
import grp
import json
import os
import shutil
import sys
import uuid

sys.path.insert(0,"/opt/mtkclient-channel")
from pro3_channel import ROOT, metadata, audit
from pro3.trust import validate_file, write_atomic, require, version, verify, META_LIMIT


def owner(item):
    os.chown(item,0,grp.getgrnam("mtkguard").gr_gid)
    item.chmod(0o750 if item.is_dir() else 0o640)
    return item


def activate(role, folder):
    require(role in {"release","catalog"})
    os.umask(0o027)
    snapshot, blob = metadata(folder,role)
    target=ROOT/(role+".json")
    if target.exists():
        # A publisher must be able to renew a previously expired snapshot.
        # Verify the historical signature at its issue time only for comparing
        # serials. Clients and the new snapshot still enforce real time.
        require(not target.is_symlink() and target.is_file() and target.stat().st_size <= META_LIMIT)
        before = target.read_bytes()
        issued = json.loads(before)["payload"]["issued"]
        previous = verify(before, role, current=(0,0,0), now=issued)
        if before == blob:
            print("Already active",audit(ROOT))
            return
        require(snapshot["serial"] > previous["serial"])
        if role=="release":
            require(version(snapshot["version"])>version(previous["version"]) or
                    (snapshot["version"]==previous["version"] and snapshot["file"]==previous["file"]))
    batch = []
    if role=="catalog":
        for row in snapshot["models"]:
            batch += [row["da"]]+([row["auth"]] if row["auth"] else [])
    else:
        batch.append(snapshot["file"])
    for digest,desc in {d["sha256"]:d for d in batch}.items():
        dest=ROOT/"files"/digest
        if not dest.exists():
            src=validate_file(folder/"files"/digest, desc, exe=role=="release")
            tmp=dest.with_name(".pending-"+uuid.uuid4().hex)
            with src.open("rb") as f, tmp.open("xb") as out:
                shutil.copyfileobj(f,out)
                out.flush()
                os.fsync(out.fileno())
            owner(tmp)
            validate_file(tmp,desc,exe=role=="release")
            tmp.rename(dest)
        validate_file(dest,desc,exe=role=="release")
    tag=str(snapshot["serial"])
    hist=ROOT/"history"
    hist.mkdir(mode=0o700,exist_ok=True)
    require(not hist.is_symlink() and hist.resolve()==hist)
    if target.exists():
        os.link(target,hist/(role+"-before-"+tag+".json"))
    if role=="catalog":
        # These links are for the server owner. The service never routes /auth.
        pending=ROOT/(".auth-"+tag)
        pending.mkdir()
        owner(pending)
        for row in snapshot["models"]:
            part=pending/row["id"]
            part.mkdir()
            owner(part)
            info=part/"profile.json"
            info.write_text(json.dumps(row,ensure_ascii=False,indent=2),"utf-8")
            owner(info)
            for attr,filename in (("da","DA.bin"),("auth","OEM.auth")):
                if row[attr]:
                    os.link(ROOT/"files"/row[attr]["sha256"],part/filename)
        old=ROOT/"auth"
        prior=hist/("auth-before-"+tag)
        old.rename(prior)
        try:
            pending.rename(old)
        except Exception:
            prior.rename(old)
            raise
    tmp=ROOT/("."+role+"-"+tag)
    write_atomic(tmp,blob)
    owner(tmp)
    os.replace(tmp,target)
    print("Activated",role,snapshot.get("version",tag),audit(ROOT,release=role=="release"))


if __name__=="__main__":
    with (ROOT/".publisher.lock").open("a") as lock:
        os.chmod(lock.name,0o600)
        fcntl.flock(lock,fcntl.LOCK_EX)
        activate(sys.argv[1],Path(sys.argv[2]).resolve(strict=True))
