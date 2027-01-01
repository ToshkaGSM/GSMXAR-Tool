"""Read the public official ROM archive ranges needed for stock DRAM metadata. No USB."""
from pathlib import Path
import concurrent.futures
import sys, time, io, re, json, struct, hashlib, zipfile, urllib.request as u, urllib.parse
sys.path.insert(0,str(Path.cwd()))
from pro3 import payload
from pro3 import firmware
HERE=Path(__file__).parent.resolve()
DEST=HERE/"factory"
DEST.mkdir(exist_ok=True)
SOURCE=HERE/"miui_latest.yml"


def entries():
    pieces=SOURCE.read_text("utf8").split("- android:")
    return [dict(re.findall(r"^  ([a-z0-9_]+): ([^\r\n]+)",text,flags=re.M)) for text in pieces
            if 'method: Recovery' in text and 'branch: Stable\n' in text]


def valid(url):
    address=urllib.parse.urlsplit(url)
    return address.scheme=="https" and address.hostname and address.hostname.endswith((".d.miui.com",".xiaomi.com",".mi.com",".miui.com")) and not address.username and not address.port


class Redirect(u.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,url):
        if not valid(url):
            raise ValueError("Unexpected redirected host")
        return super().redirect_request(req,fp,code,msg,headers,url)


class Remote:
    limit = 24 << 20
    def __init__(self,url):
        if not valid(url):
            raise ValueError("Unexpected stock origin")
        self.url=url
        self.opener=u.build_opener(Redirect())
        self.pos=self.size=self.received=0
        self.cache=[]
        self.etag=None
        self.request(0,40)
        self.request(max(0,self.size-65557),self.size-1)

    def request(self,start,end):
        if start<0 or end<start or end-start>12<<20 or self.received>self.limit:
            raise ValueError("Range budget")
        headers={"Range":f"bytes={start}-{end}", "Accept-Encoding":"identity","User-Agent":"GSMXAR-Tool/1.2"}
        if self.etag: headers["If-Match"]=self.etag
        with self.opener.open(u.Request(self.url,headers=headers),timeout=50) as r:
            if r.status!=206: raise ValueError("Server does not support ranges")
            cr=r.headers.get('Content-Range','')
            match=re.fullmatch(rf'bytes {start}-{end}/(\d+)',cr)
            if not match or self.size and self.size!=int(match[1]):
                raise ValueError("Unexpected Content-Range")
            self.size=int(match[1])
            tag=r.headers.get("ETag")
            if self.etag and self.etag!=tag: raise ValueError("New revision")
            self.etag=tag if tag and not tag.startswith("W/") else None
            b=r.read(end-start+2)
            if len(b)!=end-start+1:
                raise ValueError("Short read")
            self.cache.append((start,b))
            self.received+=len(b)
            return b

    def seekable(self):return True

    def tell(self): return self.pos

    def seek(self,at,how=0):
        self.pos=at+[0,self.pos,self.size][how]
        if self.pos<0: raise ValueError("negative position")
        return self.pos

    def read(self,n=-1):
        start=self.pos
        n=self.size-start if n<0 else min(n,self.size-start)
        if n<=0:return b""
        self.pos+=n
        for offset,block in reversed(self.cache):
            if offset<=start and start+n<=offset+len(block):
                return block[start-offset:start-offset+n]
        return self.request(start,min(self.size-1,start+max(8192,n)-1))[:n]


def fetch(row):
    code,version=row["codename"],row["version"]
    if not re.fullmatch(r'[A-Za-z0-9_]+',code) or not re.fullmatch(r'[A-Za-z0-9_.-]+',version):
        return "Bad name"
    folder=DEST / f"{code}--{version}"
    marker=folder/"info.json"
    if marker.is_file():
        return "cached"
    folder.mkdir(exist_ok=True)
    stream=Remote(row["link"])
    records=[]
    def save(name,data,member,origin):
        if not re.fullmatch(r"[a-z0-9_.-]{1,72}",name) or len(data)>4<<20:
            raise ValueError("Unexpected image")
        digest=hashlib.sha256(data).hexdigest()
        try:
            kind=firmware.inspect_preloader(data)
        except ValueError:
            kind="other"
        if b"MTK_BLOADER_INFO_v" not in data:
            kind="no-emi"
        out=folder/name
        if not out.exists():out.write_bytes(data)
        assert hashlib.sha256(out.read_bytes()).hexdigest()==digest
        records.append(dict(name=name,member=member,origin=origin,length=len(data),sha256=digest,kind=kind))
    total=0
    with zipfile.ZipFile(stream) as z:
        for info in z.infolist():
            if info.file_size < 4096 or info.file_size>4<<20 or info.compress_size>4<<20:
                continue
            base=info.filename.rpartition('/')[2].lower()
            if re.fullmatch(r'preloader(?:_[a-z0-9_-]+)?\.(?:bin|img)',base):
                data=z.read(info)
                save(base,data,info.filename,"zip-crc")
        if "payload.bin" in z.namelist():
            m=z.getinfo("payload.bin")
            if m.compress_type!=0: raise ValueError("compressed OTA")
            with z.open(m):
                stream.seek(m.header_offset)
                head=stream.read(30)
                start=m.header_offset+30+sum(struct.unpack_from('<HH',head,26))
                stream.seek(start)
                desc=payload.read(stream,m.file_size)
                total=len(desc.partitions)
                for part in desc.partitions:
                    if not re.fullmatch(r'preloader(?:_[a-z0-9_-]+)?',part.name):
                        continue
                    if part.reason or not part.digest or part.size>4<<20 or part.packed>4<<20:
                        raise ValueError("Unverifiable partition")
                    out=io.BytesIO()
                    actual=payload.write_image(stream,start+desc.data_start,part,out)
                    assert actual==part.digest.hex()
                    save(part.name+".img",out.getvalue(),part.name,"payload-sha256")
    marker.write_text(json.dumps({**row,"actual_size":stream.size,"received":stream.received,"partitions":total,"files":records},ensure_ascii=False,indent=2),"utf8")
    return " ".join(f"{r['name']}:{r['kind']}" for r in records) or "absent"


def process(row):
    try:
        result=fetch(row)
    except Exception as e:
        result=f"error {type(e).__name__} {str(e).split('?')[0][:140]}"
    if result!="cached":
        print(row["codename"], result,flush=True)
    return result


def group_code(name):return name.partition('_')[0]


def run(mode):
    rows=entries()
    groups={}
    for row in rows:
        code=group_code(row['codename'])
        groups.setdefault(code,[]).append(row)
    queue=[]
    for group,options in groups.items():
        first=sorted(options,key=lambda row:(row['codename']!=group+'_global',row['codename']!=group,
                                             row['codename']!=group+'_in_global'))[0]
        if mode=="others":
            # Some sub-variants change SoC. Also check regional variants where the
            # worldwide package didn't include the partition. Don't poll previous 404s.
            if group != "laurel":
                queue.extend(options)
        elif mode=="first":
            queue.append(first)
        elif mode=="remaining":
            infos=[json.loads(p.read_bytes()) for p in DEST.glob(group+"*/info.json") if group_code(p.parent.name.partition("--")[0])==group]
            if any(info["files"] for info in infos) or not infos:
                queue.extend(options)
        elif group in mode.split(","):
            queue.append(first)
    print("Inspecting",len(queue), "official packages",flush=True)
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        results=list(pool.map(process,queue))
    print("Finished",len(results),"Errors",sum(x.startswith("error") for x in results),flush=True)


if __name__=="__main__":
    run(sys.argv[1])
