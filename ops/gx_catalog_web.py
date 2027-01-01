"""Check home, search and download links on offline desktop and mobile clients.
Only read-only requests for the public UI and catalog leave the PC. No account or media requests.
"""
import argparse
import json
from playwright.sync_api import sync_playwright
from ops.gx_live import API, ORIGIN, URL, VERSION, get
from ops.gx_verify import CHANNEL, trust
LABEL=f"GSMXAR Tool {VERSION}.exe"
SIZE=trust.verify((CHANNEL/"release.json").read_bytes(),"release")["file"]["size"]
cli=argparse.ArgumentParser()
cli.add_argument("--preview",action="store_true",help="Rehearse the upcoming display name in memory only")
args=cli.parse_args()
def snapshot(url,limit):
 with get(url,200) as r:
  data=r.read(limit+1)
  assert len(data)<=limit
  return data,r.headers.get("Content-Type","")
pages={ORIGIN+path:snapshot(ORIGIN+path,1<<20) for path in ("/","/files")}
pages[API+"/data"]=snapshot(API+"/data",2<<20)
for name in ["login.js","player.js","checkout.js","showroom.js","controls.css","drive.css","gsmxar.css","workspace.css"]:
 u=ORIGIN+"/assets/"+name
 pages[u]=snapshot(u,1<<20)
raw,mime=pages[API+"/data"]
catalog=json.loads(raw)
item,=[row for folder in catalog["files"] for row in folder["items"] if row["url"]==URL]
assert item["id"]=="fi_2d18c49c"
if args.preview:
 print("Preview only, replacing local label", item["name"])
 item.update(name=LABEL,size=f"{SIZE/1048576:.1f} MB")
 pages[API+"/data"]=(json.dumps(catalog).encode(),mime)
assert item["name"]==LABEL and item["size"]==f"{SIZE/1048576:.1f} MB"
def route(r):
 req=r.request
 u=req.url.partition("?")[0]
 if req.method=='GET' and u in pages:
  data,mime=pages[u]
  r.fulfill(status=200,body=data,content_type=mime,headers={'Access-Control-Allow-Origin':ORIGIN})
 elif req.method=="OPTIONS" and u==API+"/data":
  r.fulfill(status=204,headers={"Access-Control-Allow-Origin":ORIGIN,"Access-Control-Allow-Headers":"*","Access-Control-Allow-Methods":"GET"})
 else:r.abort()
with sync_playwright() as pw:
 b=pw.chromium.launch(headless=True)
 for name,w,h in [("desktop",1440,880),("mobile",390,835)]:
  ctx=b.new_context(viewport={"width":w,"height":h},locale="ru-RU",service_workers="block",offline=True,accept_downloads=False)
  ctx.route('**/*',route)
  page=ctx.new_page()
  page.set_default_timeout(5100)
  page.goto(ORIGIN+"/",wait_until="domcontentloaded")
  home=page.locator("#tool-direct")
  home.wait_for(state="visible")
  assert home.get_attribute("href")==URL
  assert page.locator("#tool-release").inner_text()==VERSION
  home.click(trial=True)
  print(name,"PASS home version",VERSION,"and Windows download")
  page.goto(ORIGIN+"/files",wait_until="domcontentloaded")
  element=page.locator("#file-search")
  element.wait_for(state="visible")
  element.fill("GSMXAR Tool")
  item=page.locator("#files-container .list-item").filter(has_text=LABEL)
  item.wait_for(state="visible")
  link=item.get_by_role("link",name="Скачать "+LABEL)
  assert link.count()==1 and link.is_visible() and link.get_attribute("href")==URL
  assert f"{SIZE/1048576:.1f} MB" in item.inner_text()
  link.click(trial=True)
  assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
  print(name, "PASS search + visible title, size and download URL",link.get_attribute('href'))
  ctx.close()
 b.close()
