from pathlib import Path
import tempfile, hashlib, lzma, time, sys, shutil, os
sys.path.insert(0,str(Path.cwd()))
from tests.test_gx_payload import op, frame, partition, BLOCK
from pro3.inspect_file import analyze
from pro3 import payload
target=Path("build/gx-recovery").resolve()
assert shutil.disk_usage(target).free>10<<30
start=time.monotonic()
with tempfile.TemporaryDirectory(dir=target, prefix="Тест образа ") as td:
    dest=Path(td)
    stream=dest/"payload.bin"
    data=bytearray()
    sha=hashlib.sha256()
    ops=bytearray()
    n=2<<20
    count=2052
    raw=bytes(range(256))*(n//256)
    xz=lzma.compress(raw,preset=2)
    for i in range(count):
        content=raw if i%31 else bytes(n)
        sha.update(content)
        if i%31:
            ops.extend(op(8, i*n//BLOCK,n//BLOCK,xz,len(data)))
            data.extend(xz)
        else:
            ops.extend(op(6,i*n//BLOCK,n//BLOCK))
    img=partition("system",n*count,bytes(ops),sha.digest())
    stream.write_bytes(frame(img,bytes(data)))
    meta=analyze(stream)
    assert meta.ota and not meta.ota_issue
    del data,ops,img
    print("Stream",stream.stat().st_size,"expected image",n*count,flush=True)
    total=0
    def track(*args):
        global total
        if not args or isinstance(args[0],str): return
        assert args[1]==2*n*count and args[0]>=total
        total=args[0]
    res=payload.extract(stream,meta.identity,meta.ota,{'system'},dest,track)
    name=res.folder/"system.img"
    assert total==2*n*count and name.stat().st_size==n*count and res.verified==1
    with name.open('rb') as f:
        assert hashlib.file_digest(f,'sha256').digest()==sha.digest()
    print("Large XZ and ZERO streaming, SHA-256, 64-bit progress passed",sha.hexdigest(),round(time.monotonic()-start,1),flush=True)
    try:
        import psutil
        print("Peak RSS MiB",round(psutil.Process().memory_info().peak_wset/1048576,1))
    except ImportError:
        pass
print("Scratch removed",not dest.exists())
