"""Read-only checks on the already deployed application. No audio, account or order requests."""
from pathlib import Path
import json,re,hashlib,sys
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse
from urllib.request import urlopen,Request
ROOT=Path(__file__).resolve().parents[1]
ASSETS=json.loads((ROOT/'qa/release.json').read_text('utf8'))
ORIGIN='https://www.gsmxar.ru'
PAGES=['/','/services','/files','/orders','/loyalty','/reviews']
def read(url):
    req=Request(url,headers={'User-Agent':'GSMXAR-Web-QA/1.0','Cache-Control':'no-cache','Accept-Encoding':'identity'})
    with urlopen(req,timeout=22) as r:
        assert r.status==200 and urlparse(r.url).hostname in ['gsmxar.ru','www.gsmxar.ru']
        return r.read(),r.url
def asset(rel):
    data,_=read(ORIGIN+'/'+rel)
    if hashlib.sha256(data).hexdigest()!=ASSETS[rel]['sha256']:
        raise RuntimeError('Different asset '+rel)
    return len(data)
def page(rel):
    body,href=read(ORIGIN+rel)
    text=body.decode('utf8')
    assert all(k in text for k in ['id="mode-board"','<script src="/assets/showroom.js"','class="admin-strip ','class="wrap hero"','class="pin"','id="board-screen"'])
    assert '<!--PLAYLIST-->' not in text and 'previewMemory' not in text
    assert urlparse(href).path==rel
    playlist=re.search(r'<script type="application/json" id="musicManifest">(.*?)</script>',text,flags=re.S)
    count=len(json.loads(playlist.group(1)))
    return (href,len(body),count)
def check():
    print('Domain',read('https://gsmxar.ru/')[1],flush=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        html=list(pool.map(page,PAGES))
        print(html,flush=True)
        a=list(pool.map(asset,[p for p in ASSETS if p.startswith('assets/')]))
        print('Asset SHA-256 verified',len(a),sum(a),flush=True)
if __name__=='__main__':check()
