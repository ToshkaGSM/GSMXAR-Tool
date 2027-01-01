"""Offline test of the actual scatter data stream and native PAC planner, no USB."""
import argparse
import hashlib
from pathlib import Path
import struct
import subprocess
import tempfile

from pro3 import stock
from pro3.firmware import make_plan, pretty
from pro3.preflight import inspect_set
from pro3.pac import native_helper, read_pac
from pro3.receipts import Receipt


class TestMedium:
    """Bounded loopback, not a physical speed benchmark or a flash driver."""
    sector = 512

    def __init__(self, plan, inject=None):
        self.map = {p.key:(p.offset,p.size) for p,_ in plan if p.key != "preloader"}
        self.boot = bytearray(4 << 20)
        self.boot[:10] = b"EMMC_BOOT\0"
        self.boot[512:518] = b"BRLYT\0"
        struct.pack_into("<6I",self.boot,524,2048,524288,0x42424242,0x10005,2048,524288)
        self.inject = inject
        self.last = None
        self.count = 0
        self.amount = 0
        self.touched_boot = False
        self.digest = hashlib.sha256()

    def layout(self):
        return self.map

    def boot_size(self):
        return len(self.boot)

    def write(self, area, address, data, progress, stop):
        if self.inject and area == "user" and address == self.map[self.inject][0]:
            raise OSError("USBError(5, 'Input/Output Error')")
        assert address % self.sector == len(data) % self.sector == 0 and data
        self.amount += len(data)
        self.count += 1
        self.digest.update(struct.pack("<QQ",address,len(data)))
        self.digest.update(data)
        if area == "user":
            assert not self.touched_boot and self.last is None
            self.last = (address,bytes(data))
        else:
            assert area == "boot1" and not self.touched_boot
            self.touched_boot = True
            self.boot[address:address+len(data)] = data
        progress(len(data))
        stop()

    def read(self, area, address, size):
        if area == "boot1":
            return bytes(self.boot[address:address+size])
        addr, block = self.last
        assert area == "user" and addr == address and size == len(block)
        self.last = None
        return block


def scatter_case(src):
    f = inspect_set(src)
    plan = make_plan(f.scatter,f.paths)
    names = tuple(p.name for p,_ in plan)
    for _,img in plan:
        img.verify_crc()
    print(f.scatter.platform, f.scatter.project, len(f.rows), names,flush=True)
    for fail in ([None,"userdata"] if "userdata" in names else [None]):
        medium = TestMedium(plan,fail)
        result = Receipt(names)
        def receive(k, **fields):
            if k == "begin":
                result.begin(fields["name"])
            if k == "ack":
                result.acknowledge(fields["name"])
            if k == "complete":
                result.finish(fields["count"])
        def grant(actual):
            assert tuple(actual) == names
        with tempfile.TemporaryDirectory() as work:
            try:
                stock.execute(medium,plan,work,True,False,report=receive,grant=grant)
            except OSError as exc:
                if not fail or not str(exc).startswith("USBError"):
                    raise
                result.reject(str(exc))
            ok, summary = result.result(0,True)
            if fail:
                assert not ok and result.current == fail and not medium.touched_boot
            else:
                assert ok and medium.last is None and medium.touched_boot == ("preloader" in names)
            print("simulated",fail or "OK",medium.count,pretty(medium.amount),medium.digest.hexdigest(),summary,flush=True)


def pac_case(src):
    p=read_pac(src)
    print(p.product,p.firmware,len(p.entries),p.check_integrity(),flush=True)
    with tempfile.TemporaryDirectory() as temp:
        p.prepare_info(temp)
        assert sorted(f.name for f in Path(temp).iterdir())==["fdl1.bin","fdl2.bin"]
    with tempfile.TemporaryDirectory() as temp:
        ids=[e.index for e in p.entries if e.writable and e.capacity]
        p.prepare(temp,ids)
        args=p.arguments("COM23",0x4d00,ids)
        assert args[0]=="--run"
        out=subprocess.run([native_helper(),"--check",*args[1:]],cwd=temp,
                            stdin=subprocess.DEVNULL,capture_output=True,timeout=420,check=True)
        print(out.stdout.decode("utf8","replace"))
        assert ("@SPRD CHECKED "+str(len(ids))).encode() in out.stdout


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--scatter",type=Path)
    parser.add_argument("--pac",type=Path)
    a=parser.parse_args()
    if a.scatter:
        scatter_case(a.scatter)
    if a.pac:
        pac_case(a.pac)
