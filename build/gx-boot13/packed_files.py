import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from pathlib import Path
import hashlib, json
from PyInstaller.archive.readers import CArchiveReader
from pro3 import trust,catalog,bootloader,drivers
root=Path('dist/GSMXAR-1.3')
exe=root/'GSMXARTool.exe'
manifest=trust.verify(Path("build/gx-channel-1.3/release.json").read_bytes(),"release")
trust.validate_file(exe,manifest['file'],exe=True)
reader=CArchiveReader(str(exe))
toc=reader.toc
def packed(path):
    name=str(Path(path))
    assert name in toc,name
    return reader.extract(name)
def verify(path,h):
    b=packed(path)
    assert hashlib.sha256(b).hexdigest()==h,path
    return len(b)
assert packed("pro3/catalog.json")==Path("pro3/catalog.json").read_bytes()
bundled=trust.verify(packed('pro3/catalog.json'),'catalog')
server=trust.verify(Path("build/gx-channel-1.3/catalog.json").read_bytes(),'catalog')
assert server["serial"]>=bundled["serial"] and {**bundled,'serial':server['serial']}==server
print('Independently signed bundle and server metadata, identical except for increasing serial',bundled['serial'],server['serial'])
rows=trust.verify(packed('pro3/catalog.json'),'catalog')['models']
assert len(rows)==79
objects={p['bundled']:p['da']['sha256'] for p in rows}
assert len(objects)==3
for key,sha in objects.items():verify('mtkclient/Loader/'+key,sha)
print('79 profiles match the channel, 3 signed DA file hashes match the shipped bytes')
verify('fastboot.exe',bootloader.FASTBOOT_SHA)
verify('adb.exe',trust.sha("adb.exe"))
for name, desc in drivers.FILES.items():verify('drivers/'+name,desc['sha256'])
for name, (_,h) in drivers.VCOM.items():verify('drivers/unisoc/'+name,h)
print('Packed ADB, Fastboot, UsbDk, filter and UNISOC VCOM file hashes match')
assert not any(k.lower().endswith(('.db','.sqlite3','.cms','.dpapi','.env','.age','.agekey','.key','.pfx','.auth','.cab')) for k in toc)
pyz=reader.open_embedded_archive(next(k for k in toc if k.endswith(".pyz")))
for mod in ("bootloader","bootloader_ui","brom","brom_ui","agents","agent_ui","agent_picker","stock","preflight","validate_install"):
    assert 'pro3.'+mod in pyz.toc,mod
print("New client modules confirmed in the release image", len(toc))
