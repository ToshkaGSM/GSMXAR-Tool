"""Check search and the public download button with offline desktop and mobile browsers.
The only live traffic is five read-only snapshots. The browsers cannot submit requests.
"""
from playwright.sync_api import sync_playwright
from ops.gx_live import API, ORIGIN, URL, VERSION, get
from ops.gx_verify import CHANNEL, trust
LABEL=f"GSMXAR Tool {VERSION}.exe"
SIZE=trust.verify((CHANNEL/"release.json").read_bytes(),"release")["file"]["size"]
import json
def snapshot(url,limit):
 with get(url,200) as r:
  data=r.read(limit+1)
  assert len(data)<=limit
  return data,r.headers.get("Content-Type","")
pages={ORIGIN+"/files":snapshot(ORIGIN+"/files",1<<20),API+"/data":snapshot(API+"/data",2<<20)}
for name in ["login","player","checkout"]:
 u=ORIGIN+"/assets/"+name+".js"
 pages[u]=snapshot(u,1<<20)
assert any(LABEL in str(f) for f in json.loads(pages[API+"/data"][0])["files"])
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
  print(name, "PASS search + visible title, size and download URL",link.get_attribute('href'))
  ctx.close()
 b.close()
