from stock_data import Remote, entries, zipfile, struct, payload
from pathlib import Path
import tempfile, hashlib


def check(code):
    record = next(r for r in entries() if r["codename"]==code)
    stream=Remote(record['link'])
    stream.limit=48<<20
    with zipfile.ZipFile(stream) as z:
        info=z.getinfo('payload.bin')
        assert info.compress_type==zipfile.ZIP_STORED
        with z.open(info):
            stream.seek(info.header_offset)
            head=stream.read(30)
            start=info.header_offset+30+sum(struct.unpack_from('<HH',head,26))
            stream.seek(start)
            desc=payload.read(stream,info.file_size)
            data=start+desc.data_start
            print("Verified metadata",code,record["version"],len(desc.partitions),flush=True)
            with tempfile.TemporaryDirectory() as work:
                count = 0
                for p in desc.partitions:
                    if p.name not in ("boot","dtbo","preloader_raw","preloader","vbmeta") or not p.digest:
                        continue
                    assert not p.reason
                    a=min(op.offset for op in p.operations if op.length)
                    b=max(op.offset+op.length for op in p.operations if op.length)
                    assert 0 < b-a <= 40<<20
                    # Fetch only the requested extents from the unmodified vendor release.
                    if b-a>4096:
                        raw=b"".join(stream.request(data+x, data+min(x+(8<<20),b)-1) for x in range(a,b,8<<20))
                        stream.cache.append((data+a,raw))
                    path=Path(work)/(p.name+".img")
                    with path.open("x+b") as output:
                        digest=payload.write_image(stream,data,p,output)
                    with path.open("rb") as verify:
                        assert digest==p.digest.hex()==hashlib.file_digest(verify, "sha256").hexdigest()
                    print(p.name,p.size, p.methods, "SHA-256 OK",digest,flush=True)
                    count += 1
                assert count>=3
    print("Read bytes",stream.received,"of",stream.size,flush=True)


if __name__=="__main__":
    for code in ("ice_global","fleur_global","rosemary_global"):check(code)
