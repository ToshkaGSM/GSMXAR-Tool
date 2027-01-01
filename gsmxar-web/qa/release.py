"""Front-end-only allowlist. No API snapshots, customer data, build products or music."""
import hashlib, json, zipfile, re
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
original="e9a1f7735952bb6687e92824d6331127a1beae8f"
oldtree="e20856318f322dbdbbe0931ae34c646bc35c8896"
before=dict([["assets/NOTICE.txt","53c5483e071b52266740a8c102684c83d0471077"],["assets/checkout.js","439652e890caeaf42d8173739693db95f99e97fb"],["assets/player.js","df9c1719072c0ca0afdd720cac734f737f011a3d"],["index.html","f62f48a32e1219a0e4bb80106cd5e55765f3d6a3"],["tests/browser_checkout.py","33b94acad46b9c9ec719280524f0835e414d8dd8"],["tests/browser_player.py","a8184f5eafc4ac4b3ea54e2ee540313163c5297b"]])
whitelist=["index.html","assets/checkout.js","assets/controls.css","assets/gsmxar.css","assets/gsmxar.svg","assets/LICENSE-Manrope.txt","assets/manrope.woff2","assets/NOTICE.txt","assets/player.js","assets/showroom.js","assets/workspace.css","assets/x3-board.webp","assets/x3-board-s.webp","assets/x3-frame.webp","assets/x3-frame-s.webp","assets/x3-lid.webp","assets/x3-lid-s.webp","assets/x3-shield.webp","assets/x3-shield-s.webp","tests/browser_checkout.py","tests/browser_player.py","tests/browser_showroom.py"]
def get_sha(data):
    return hashlib.sha1(b'blob '+str(len(data)).encode()+bytes([0])+data).hexdigest()
archive=ROOT/'rollback'
archive.mkdir(exist_ok=True)
manifest={}
actual=[]
for folder in ('assets','tests'):
    for path in (ROOT/'site'/folder).iterdir():
        if not path.is_file():continue
        rel=path.relative_to(ROOT/'site').as_posix()
        old=ROOT/'baseline'/rel
        if not old.exists() or path.read_bytes()!=old.read_bytes():actual.append(rel)
assert set(actual+['index.html'])==set(whitelist),set(actual+['index.html'])^set(whitelist)
for rel in whitelist:
    f=ROOT/'site'/rel
    data=f.read_bytes()
    if rel in before:
        assert get_sha((ROOT/'baseline'/rel).read_bytes())==before[rel],rel
        assert get_sha(data)!=before[rel],rel
    if f.suffix not in ['.webp','.woff2']:
        s=data.decode('utf8')
        assert not re.search(r'(?i)gh[pousr]_[a-z0-9]{20,}|github_pat_|BEGIN .*PRIVATE KEY|AGE-SECRET-KEY-|\b\d{7,15}:A[A-Za-z0-9_-]{30,}|C:\\\\Users|example\.invalid|previewMemory|\btmp-[a-f0-9]{7}\b',s),rel
        if f.suffix in ['.css','.js','.html']:
            for asset in re.findall(r'/assets/([a-zA-Z0-9.-]+)',s):
                assert (ROOT/'site/assets'/asset).is_file() or asset.startswith('provider.'), (rel,asset)
    if f.suffix in ['.webp','.woff2','.css','.js','.svg']:
        assert data==(ROOT/'site/public'/rel).read_bytes(), 'rebuild '+rel
    manifest[rel]={'sha':get_sha(data),'size':len(data),'sha256':hashlib.sha256(data).hexdigest()}
base=archive/('before-'+original[:10]+'.zip')
if not base.exists():
    with zipfile.ZipFile(base,'x',zipfile.ZIP_DEFLATED) as z:
        z.writestr('revision.json',json.dumps({'repository':'ToshkaGSM/GSMXAR','commit':original,'tree':oldtree,'existing':before,'introduced':sorted(set(whitelist)-set(before))},indent=2))
        for rel in before:z.write(ROOT/'baseline'/rel,rel)
with zipfile.ZipFile(base) as z:
    assert z.testzip() is None
    for rel,sha in before.items():assert get_sha(z.read(rel))==sha
(ROOT/'qa/release.json').write_text(json.dumps(manifest,indent=2),'utf8')
print(base.name,len(before),'previous files validated, new deployment',len(manifest),'files',sum(e["size"] for e in manifest.values()),'bytes')
