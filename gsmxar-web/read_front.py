from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import json, hashlib, urllib.request, shutil
r=Path("baseline")
front=Path("site")
cfg=json.loads(Path('baseline.json').read_text('utf8'))
def hashgit(b):return hashlib.sha1(('blob %s\0'%len(b)).encode()+b).hexdigest()
def get(path):
    dest=r/path
    orig=Path(r'C:/Users/ToshkaGenne/AppData/Local/GSMXAR-Migration/GSMXAR-source')/path
    try:
        if orig.is_file() and hashgit(orig.read_bytes())==cfg[path]:data=orig.read_bytes()
        elif path.startswith('tests/') or path.startswith('README'): return print("GITHUB",path)
        else:
            url="https://www.gsmxar.ru/"+("" if path=="index.html" else path)
            with urllib.request.urlopen(url,timeout=22) as req:data=req.read(1<<20)
        if hashgit(data)!=cfg[path]:return print("GITHUB",path,len(data))
        dest.parent.mkdir(parents=True,exist_ok=True)
        dest.write_bytes(data)
        if path not in ['package.json','README.md'] and not (front/path).exists():
            (front/path).parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(dest,front/path)
        print("OK",path)
    except Exception as e: print('GITHUB',path,str(e)[:80])
def api():
    for path in ('data','reviews'):
        try:
            u="https://gsmxar.online/api/"+path
            with urllib.request.urlopen(u,timeout=18) as req:d=json.load(req)
            if path=="data":
                print('api shape',[(k,len(v) if type(v) in (str,list,dict) else type(v).__name__) for k,v in d.items()])
            else: print(path,type(d).__name__,len(d))
            Path(path+".json").write_text(json.dumps(d,ensure_ascii=False,indent=2),encoding='utf8')
        except Exception as e: print('API',path,str(e)[:100])
with ThreadPoolExecutor(5) as pool:
    p=pool.submit(api)
    list(pool.map(get,cfg))
    p.result()
