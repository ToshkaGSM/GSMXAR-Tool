import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from pro3 import agents,preloaders,catalog,trust
from collections import Counter
from pathlib import Path
from mtkclient.config.brom_config import hwconfig
from pro3.bootloader import FASTBOOT_SHA
import zipfile,hashlib
rows=catalog.local()
ct=Counter()
for p in preloaders.profiles():
    if p.limitation:
        ct['reference']+=1
        continue
    h=agents.Hint.from_memory(p)
    match=agents.recommend(rows,h)
    ct[match.scope]+=1
    if match.profile:
        assert not h.platform or match.profile["platform"]==h.platform
        if match.scope=='project':
            assert h.project.casefold() in {v.casefold() for v in match.profile["projects"]}
        assert agents.selected_options('auto',rows,h)['profile']==match.profile
    if h.platform:
        assert agents.recommend(rows,h,("MT9999",)).scope=="conflict"
print("All DRAM profiles",sum(ct.values()),ct)
assert sum(ct.values())==1820
with zipfile.ZipFile("dist/GSMXAR-1.3/GSMXARTool-1.3-source.zip") as z:
    assert hashlib.sha256(z.read("fastboot.exe")).hexdigest()==FASTBOOT_SHA
    files=[f for f in z.namelist() if f.startswith('mtkclient/Loader/')]
    assert len(files)==3
    for p in rows:
        path="mtkclient/Loader/"+p['bundled']
        assert hashlib.sha256(z.read(path)).hexdigest()==p['da']['sha256']
    print("Release agent file hashes OK for",len(rows),"entries")
out=Path('dist/GSMXAR-1.3')
for ln in (out/"SHA256SUMS.txt").read_text("utf8").splitlines():
    digest,name=ln.split("  ",1)
    assert trust.sha(out/name)==digest,name
print("Release hashes confirmed")
