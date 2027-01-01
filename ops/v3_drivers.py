"""Fetch only official installers pinned by size and SHA. Never launch them."""
import json
import urllib.request
from pro3.drivers import FILES, MSI, FILTER, directory, verified, VCOM, vcom_dir, verified_vcom
from pro3.trust import write_atomic


def unisoc():
    import subprocess
    import hashlib
    import shutil
    from pathlib import Path
    url = ("https://projects.umidigi.com/fileservice/android/download/"
           "95fec272557a4fb58ff9131f8f753763/16014099095752718/SPD_Driver_R4.20.0201.rar")
    archive = directory()/"SPD_Driver_R4.20.0201.rar"
    if not archive.exists():
        with urllib.request.urlopen(url,timeout=120) as source:
            data = source.read(15337825)
    else:
        data = archive.read_bytes()
    if hashlib.sha256(data).hexdigest() != "5c157f6671c8fbebf57efaef0010169207d83552b37e0304aa36b8c84d08490e":
        raise RuntimeError("Unknown SPD driver archive")
    if not archive.exists():
        write_atomic(archive,data)
    exe = Path(shutil.which("7z.exe") or "C:/Program Files/7-Zip/7z.exe")
    for name in VCOM:
        dest = vcom_dir()/name
        if not dest.exists():
            path = str(dest.relative_to(directory()/"umidigi"))
            raw = subprocess.check_output([exe,"x","-so",archive,path])
            if hashlib.sha256(raw).hexdigest()!=VCOM[name][1]:
                raise RuntimeError("Unexpected VCOM package member")
            dest.parent.mkdir(exist_ok=True,parents=True)
            write_atomic(dest,raw)
    print(verified_vcom())

def main():
    directory().mkdir(exist_ok=True, parents=True)
    for name, repo, tag in ((MSI,"daynix/UsbDk","v1.00-22"),
                              (FILTER,"mcuee/libusb-win32","release_1.5.0.0")):
        path = directory() / name
        if not path.exists():
            import hashlib
            with urllib.request.urlopen(f"https://api.github.com/repos/{repo}/releases/tags/{tag}",timeout=30) as f:
                info = json.load(f)
            asset, = [a for a in info["assets"] if a["name"] == name]
            if asset["size"] != FILES[name]["size"] or not asset["browser_download_url"].startswith("https://github.com/"):
                raise RuntimeError("Unexpected installer")
            with urllib.request.urlopen(asset["browser_download_url"],timeout=60) as f:
                data = f.read(asset["size"]+1)
            if hashlib.sha256(data).hexdigest() != FILES[name]["sha256"]:
                raise RuntimeError("Unexpected installer digest")
            write_atomic(path,data)
        print(verified(name))
    license = directory()/"UsbDk-LICENSE"
    if not license.exists():
        with urllib.request.urlopen("https://raw.githubusercontent.com/daynix/UsbDk/v1.00-22/LICENSE",timeout=30) as f:
            data=f.read(20000)
        if b"Apache License" not in data:
            raise RuntimeError("Unexpected license")
        write_atomic(license, data)
    unisoc()

if __name__=="__main__":
    main()
