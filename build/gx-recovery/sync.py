from pathlib import Path
import socketserver,threading,struct,subprocess,tempfile,os,zipfile
class Service(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(3)
        for _ in range(10):
            data=self.rfile.read(4)
            if not data: break
            message=self.rfile.read(int(data,16)).decode()
            print("request:",message,flush=True)
            if message=="host:version":
                self.wfile.write(b"OKAY00040029");break
            elif message.endswith(":features"):
                self.wfile.write(b"OKAY0000")
                break
            elif message.startswith("shell:"):
                self.wfile.write(b"OKAYrecovery\n")
                break
            elif message.startswith("sync:"):
                self.wfile.write(b"OKAY")
                uploaded=b""
                while True:
                    name,length=struct.unpack("<4sI", self.rfile.read(8))
                    print(name,length, flush=True)
                    if name==b"DONE":
                        assert source==uploaded
                        self.wfile.write(b"OKAY"+b"\0"*4)
                        continue
                    if name==b"QUIT":break
                    line=self.rfile.read(length)
                    if name==b"DATA":
                        uploaded+=line
                    else:print(line)
                    if name==b"STAT":self.wfile.write(b"STAT"+b"\0"*12)
                break
            elif message=="host:devices-l":
                content=b"DEMO\tsideload transport_id:58\n"
                self.wfile.write(b"OKAY%04x"%len(content)+content)
                break
            elif message.startswith("host:transport-id:"):
                self.wfile.write(b"OKAY")
            elif message.startswith("host:tport:"):
                self.wfile.write(b"OKAY"+struct.pack("<Q",58))
            elif message.startswith("sideload-host:"):
                size,block=map(int,message.split(":")[1:])
                assert size==len(source)
                self.wfile.write(b"OKAY")
                for i in range((size+block-1)//block):
                    self.wfile.write(b"%08d"%i)
                    expect=source[block*i:block*(i+1)]
                    data=self.rfile.read(len(expect))
                    assert data==expect
                self.wfile.write(b"DONEDONE")
                break
            else:
                self.wfile.write(b"FAIL0004demo")
                break
class Server(socketserver.ThreadingTCPServer):
    daemon_threads=True
with tempfile.TemporaryDirectory() as folder, Server(("127.0.0.1",0),Service) as srv:
    file=Path(folder)/"Проверка с пробелами.zip"
    with zipfile.ZipFile(file,'w') as f:
        f.writestr('META-INF/com/google/android/update-binary',b'DEMO ONLY'*15555)
    source=file.read_bytes()
    thread=threading.Thread(target=srv.serve_forever,daemon=True)
    thread.start()
    try:
        for args in (["-t","58","shell","getprop","ro.bootmode"],["-t","58","push","-Z",str(file),"/sdcard/GSMXAR/upload.zip"]):
            p=subprocess.run([str(Path("adb.exe").absolute()),"-H","127.0.0.1","-P",str(srv.server_address[1]),*args],stdin=subprocess.DEVNULL, capture_output=True,timeout=8, creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            print(p.returncode,p.stdout,p.stderr)
    finally:
        srv.shutdown()
        thread.join(3)
