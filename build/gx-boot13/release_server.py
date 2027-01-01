"""Deploy only the already verified 1.3 workstation binary, public label and signed update."""
from pathlib import Path
import base64, hashlib, os, sys, stat
import paramiko

root = Path.cwd()
sys.path.insert(0,str(root))
from pro3 import VERSION, RELEASE, trust

host = "82.23.248.90"
fingerprint = "dl0Kdm8qTiwQlu1DpBC3w77WIxjSPG0BhQJs2D/RW0o"
pins = Path(os.environ["LOCALAPPDATA"])/"GSMXAR-Migration/hostkey-20261230/new.known"
stage = "/root/gsmxar-1.3-1798840477603"
channel = "/srv/mtkclient-v3"
site = "/root/gsmxar_backend/uploads"
local = root/"build/gx-channel-1.3"
old = "d2a12ff18fab46da3aaddbe34e28bf85ccebacdccdacdf8449698d543032fb8c"
new = "a1251eb7e78e4b9fb70a27b3dbfe8cd73cf1611b4835eed208e53ddfeccace3e"
prior = "ab90931625ae03633535a2dd8980e1119d7223f0ab4e6e439ef2fe16982aeca2"
manifest = "9464edbe840b9728aa932b3169712b6aa3e4e132c3e6bdc1a065923be36aa4c7"
catalog = "9fed3320bd9d18acc01ccb8778d73a9a1c2dd0bcc5e3d148349bd865564e25b4"
files = {
    "gx_revision.py": (root/"build/gx-deploy-1.3/gx_revision.py", "2de34e0c71e14b12005359a0704415e9e2910c6a2008ea9b378a93862c9b572b"),
    "gx_site.py": (root/"ops/gx_site.py", "bf4e5b2b2e787f565a15551c9064179f358f10f0978a2a95cc576f9162246b65"),
    "v3_server_check.py": (root/"ops/v3_server_check.py", "b7da9a65994a7d98c3b12d7d9f55d55a8bdd3ff8fc208d0429ee49f570cc49a3"),
    "v3_promote.py": (root/"ops/v3_promote.py", "5a25da5fc3ef621c1d785b7f9f755f1ca39f2d2a6b777d06adb0a42fc23e4ef4"),
    "release.json": (local/"release.json", manifest),
    "files/"+new: (local/"files"/new, new),
}
require = trust.require


def local_checks():
    require(VERSION == "1.3" and RELEASE == (4,3,0))
    for file, digest in files.values():
        require(file.is_file() and not file.is_symlink() and trust.sha(file) == digest, file.name)
    data = trust.verify((local/"release.json").read_bytes(),"release")
    require(data["version"] == "4.3.0" and data["serial"] == 1798840477603 and data["file"]["sha256"] == new)
    trust.validate_file(root/"dist/GSMXAR-1.3/GSMXARTool.exe",data["file"],exe=True)
    require(trust.sha(root/"dist/GSMXAR-1.2/GSMXARTool.exe") == old)
    require(trust.sha(local/"catalog.json") == catalog)
    log=root/"build/gx-boot13"
    for filename, marker in [("final-all","Ran 253 tests"), ("final-all","OK"),
                             ("verify13","Original 4.2.0 accepted signed update 4.3.0"),
                             ("webpreview","mobile PASS search"), ("isolated","Rebuilt in isolation")]:
        require(marker in (log/(filename+".log")).read_text("utf8"),filename)

    for version in ("1.2","1.1.1","1.1","1.0.1","1.0","v3"):
        transfer=(log/("handoff-"+version+".log")).read_text("utf8")
        require("Verified update and .old" in transfer and "Verified automatic rollback" in transfer,version)
    require(trust.sha(root/"build/gx-channel-1.2/release.json")==prior)
    require(trust.sha(root/"ops/gx_revision_test.py")=="65944fcb554b3737fa2c2fd44e03a6dfc3a8e611b48190229e737c2e4abd594f")
    print("Local delivery checks passed",flush=True)


def run(ssh, command, source=None, show=False):
    stdin, stdout, stderr = ssh.exec_command(command,timeout=360)
    if source:
        stdin.write(source)
        stdin.flush()
    stdin.channel.shutdown_write()
    out, err = stdout.read().decode("utf8","replace"), stderr.read().decode("utf8","replace")
    rc = stdout.channel.recv_exit_status()
    if show:
        print(out.strip()[-1800:], flush=True)
    if rc:
        print("Remote check error", rc,err.strip()[-1200:],flush=True)
        raise RuntimeError("Stopped on remote check")
    return out


def hashes(ssh, pairs):
    rows = run(ssh,"sha256sum -- "+" ".join(pairs)).splitlines()
    require(len(rows) == len(pairs))
    for row,(path,digest) in zip(rows,pairs.items()):
        require(row == digest+"  "+path, "Digest mismatch for "+path)


def verify(ssh, published):
    state = run(ssh, "systemctl is-active gsmxar nginx mtkguard mtkclient-channel")
    require(state.split()==["active"]*4, "Expected four running services")
    run(ssh,f"test {site}/GSMXARTool.exe -ef {site}/MTKClientPro.exe")
    expected = new if published else old
    wanted = {channel+"/catalog.json":catalog, channel+"/release.json":manifest if published else prior,
              site+"/GSMXARTool.exe":expected, site+"/MTKClientPro.exe":expected,
              channel+"/files/"+expected:expected}
    if published:
        wanted.update({stage+"/before-site/GSMXARTool.exe":old,
                       channel+"/history/release-before-1798840477603.json":prior, channel+"/files/"+old:old})
    hashes(ssh,wanted)
    print("Verified 4 services, aliases, executable, channel, catalog, version", "1.3 + 1.2 backups" if published else "1.2",flush=True)


def ship(ssh):
    free = int(run(ssh, "df -B1 --output=avail /root | tail -1").strip())
    require(free > (2<<30), "Space for rehearsal and rollback")
    print("Free disk",round(free/(1<<30),1),"GiB",flush=True)
    with ssh.open_sftp() as sf:
        sf.get_channel().settimeout(90)
        for folder in (stage,stage+"/files"):
            try:
                meta = sf.lstat(folder)
            except FileNotFoundError:
                sf.mkdir(folder,mode=0o700)
                meta = sf.lstat(folder)
            require(stat.S_ISDIR(meta.st_mode) and meta.st_uid == 0 and not meta.st_mode & 0o077)
        for name,(path,digest) in files.items():
            dest=stage+"/"+name
            try:
                meta = sf.lstat(dest)
            except FileNotFoundError:
                tmp = dest+".partial-"+os.urandom(4).hex()
                last = 0
                print("Private upload",name[:18],path.stat().st_size,flush=True)
                def progress(sent,total):
                    nonlocal last
                    if sent-last>=20*1048576:
                        last=sent
                        print("Sent", round(sent/1048576,1), "MiB",flush=True)
                sf.put(str(path),tmp,callback=progress,confirm=True)
                sf.chmod(tmp,0o600)
                hashes(ssh, {tmp:digest})
                sf.rename(tmp,dest)
                meta=sf.lstat(dest)
            require(stat.S_ISREG(meta.st_mode) and meta.st_uid==0 and meta.st_size==path.stat().st_size and not meta.st_mode & 0o077)
        hashes(ssh, {stage+"/"+name:entry[1] for name,entry in files.items()})
    print("All 6 artifacts verified in private folder",flush=True)


def main():
    local_checks()
    mode=sys.argv[1]
    require(mode in ("preflight","deploy","verify"))
    with paramiko.SSHClient() as ssh:
        ssh.load_host_keys(str(pins))
        ssh.set_missing_host_key_policy(paramiko.RejectPolicy())
        k = ssh.get_host_keys()[host]["ssh-ed25519"]
        require(base64.b64encode(hashlib.sha256(k.asbytes()).digest()).decode().rstrip("=")==fingerprint)
        password = sys.stdin.readline().rstrip("\r\n")
        require(bool(password))
        try:
            ssh.connect(host,username="root",password=password,allow_agent=False,look_for_keys=False,
                        timeout=15,auth_timeout=15,banner_timeout=15)
        finally:
            del password
        ssh.get_transport().set_keepalive(15)
        print("Verified SSH host and session",flush=True)
        verify(ssh,mode=="verify")
        if mode!="deploy":
            return
        ship(ssh)
        cd = "cd "+stage+" && python3 -I -B "
        run(ssh,cd+"gx_revision.py check",show=True)
        trial = run(ssh,cd+"-",source=(root/"ops/gx_revision_test.py").read_bytes(),show=True)
        require("PASSED private update and restore 4.3.0" in trial)
        require(trial.count("Rollback after interrupted alias update")==2)
        verify(ssh,False)
        print("Rehearsal passed. Activating 1.3",flush=True)
        published = run(ssh,cd+"gx_revision.py publish",show=True)
        require("GSMXAR 1.3 LIVE" in published)
        verify(ssh,True)
        print("Release 1.3 verified. Previous 1.2 retained.",flush=True)


if __name__=="__main__":
    main()
