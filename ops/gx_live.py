"""Read-only public HTTPS checks for the current download. No account or real session is used."""
import json
import urllib.request
import urllib.error
import argparse
from datetime import datetime,timezone

from .gx_verify import CHANNEL, ROOT, URL, public
from pro3 import trust, VERSION, RELEASE

ORIGIN = "https://www.gsmxar.ru"
API = "https://gsmxar.online/api"
OTA = "https://gsmxar.online/mtkguard/v3"
PREVIOUS = API+"/uploads/MTKClientPro.exe"
require = trust.require


def get(path, status, *, method="GET", span=None):
    headers = {"Accept-Encoding":"identity", "Cache-Control":"no-cache", "Origin": ORIGIN}
    if span:
        headers["Range"] = span
    req = urllib.request.Request(path, headers=headers, method=method)
    try:
        result = urllib.request.build_opener(trust.NoRedirect).open(req, timeout=30)
    except urllib.error.HTTPError as error:
        result = error
    require(result.status == status, f"Unexpected response {result.status} for {path}")
    return result


def check(whole):
    manifest = trust.verify((CHANNEL/"release.json").read_bytes(),"release")
    require(trust.version(manifest["version"])==RELEASE)
    file = manifest["file"]
    local = trust.validate_file(ROOT/f"dist/GSMXAR-{VERSION}/GSMXARTool.exe",file,exe=True)
    print(datetime.now(timezone.utc).isoformat(),flush=True)
    with get(ORIGIN+"/",200) as r:
        html = r.read(2 << 20).decode()
        require(API in html and "file-folders-container" in html and "data.files" in html)
    with get(API+"/data",200) as r:
        require(r.headers.get("Access-Control-Allow-Origin") in (ORIGIN,"*"))
        folders = json.load(r)["files"]
        visible = [(folder["name"],item["id"],item["name"],item["size"],item["url"]) for folder in folders
                   for item in folder["items"] if item.get("id")=="fi_2d18c49c" or item.get("url") in (URL,PREVIOUS)]
        print("Site catalog",visible,flush=True)
        require(visible==[("Утилиты","fi_2d18c49c",f"GSMXAR Tool {VERSION}.exe",f'{file["size"]/1048576:.1f} MB',URL)])
    for path in (URL, PREVIOUS):
        with get(path,200,method="HEAD") as r:
            require(int(r.headers["Content-Length"])==file["size"])
        with local.open("rb") as f:
            for start in [0, file["size"]//2,file["size"]-4096]:
                end = start+4095
                with get(path,206,span=f"bytes={start}-{end}") as r:
                    require(r.headers["Content-Range"]==f'bytes {start}-{end}/{file["size"]}')
                    f.seek(start)
                    require(f.read(4096)==r.read(4097))
        print("HEAD + 3 ranges matched",path,flush=True)
    for endpoint, status in (("health",204),("release.json",401),("catalog.json",401),("files/"+file["sha256"],401)):
        with get(OTA+"/"+endpoint,status) as r:
            require("no-store" in r.headers.get("Cache-Control",""))
            print("Private channel",endpoint[:12],status,flush=True)
    if whole:
        public(file)
    print("GSMXAR Tool",VERSION,"public checks OK",flush=True)


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--full",action="store_true")
    check(cli.parse_args().full)
