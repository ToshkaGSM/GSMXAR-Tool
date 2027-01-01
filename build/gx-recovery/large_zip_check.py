from pathlib import Path
import tempfile, hashlib, zipfile, time, sys, os, gc
sys.path.insert(0,str(Path.cwd()))
from pro3.inspect_file import analyze
from pro3 import recovery_zip as rc, zip_index as zi
from pro3 import payload
import struct
sys.path.insert(0,str(Path.cwd()/"tests"))
from test_gx_payload import partition, op

def write_large_payload(out, length):
    blob = bytes(range(256))*16
    expected = hashlib.sha256(blob).digest()
    offset = length - len(blob)
    for i in range(5):
        manifest=partition("boot",len(blob),op(0,data=blob,offset=offset),expected)
        header=struct.pack(">4sQQI",b"CrAU",2,len(manifest),0)+manifest
        if len(header)+offset+len(blob)==length:break
        offset=length-len(header)-len(blob)
    assert len(header)+offset+len(blob)==length
    print("boot offset",offset,flush=True)
    out.write(header)
    chunk=bytes(1<<20)
    while offset:
        part=chunk[:min(offset,len(chunk))]
        out.write(part)
        offset-=len(part)
    out.write(blob)
    return blob
with tempfile.TemporaryDirectory(dir="build/gx-recovery") as root:
    root = Path(root).resolve()
    for amount in (3891, 4192):
        f = root / 'Проверка ZIP64 - тестовая прошивка.zip'
        with zipfile.ZipFile(f,'w',allowZip64=True) as z:
            z.writestr(zi.TEXT_NAMES and "META-INF/com/android/metadata",b"pre-device=demo")
            with z.open("payload.bin", "w", force_zip64=True) as out:
                data = write_large_payload(out, amount << 20)
            z.writestr("payload_properties.txt","DEMO_ONLY")
        print("Size",f.stat().st_size,"bytes, payload",amount, "MiB",flush=True)
        t = time.monotonic()
        def early(d, identity):
            assert d.members[1].size == amount << 20
            assert d.members[0].name == "metadata"
            assert d.zip64
            print("Index", d.kind, round(time.monotonic()-t,4), "seconds", d.summary,flush=True)
        result = analyze(f,on_directory=early)
        assert result.directory.zip64
        assert result.ota and not result.ota_issue and result.route == 5
        target=payload.extract(f,result.identity,result.ota,["boot"],root)
        assert target.verified==1 and (target.folder/"boot.img").read_bytes()==data
        print("Verified boot from last 4096 bytes of payload in ZIP64", flush=True)
        print("File digests in",round(time.monotonic()-t,3),"seconds",flush=True)
        assert zi.preview(f,result.identity,result.directory.members[-1])=="DEMO_ONLY"
        package=rc.inspect(f)
        assert package.sha256==result.sha and package.targets==("demo",) and package.installable
        print("Verified ZIP64",amount,"MiB with both readers + SHA256 + all member CRCs in",round(time.monotonic()-t,3),flush=True)
        f.unlink()
    many = root/"many.zip"
    with zipfile.ZipFile(many,"w") as z:
        for i in range(66000):
            z.writestr("folder%02d/file%06d.txt"%(i%100, i),"1")
    t=time.monotonic()
    listing=analyze(many)
    assert listing.directory.zip64 and len(listing.directory.members)==66000
    assert len(listing.directory.children)==101
    print("Index + hash with 66000 files in",round(time.monotonic()-t,3),"seconds",flush=True)
