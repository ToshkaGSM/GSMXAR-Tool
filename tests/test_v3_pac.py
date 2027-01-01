"""Synthetic archives only. No phone, private data, network or flash operations."""
from pathlib import Path
import hashlib
import struct
import subprocess
import tempfile
import unittest
from types import SimpleNamespace

from pro3.pac import (HEADER, RECORD, PacError, crc16, read_pac, resource, unisoc_ports)
from pro3.receipts import Receipt


def _text(dest, offset, string):
    b = string.encode("utf-16le")
    dest[offset:offset+len(b)] = b


def make_pac(path, xml=None, duplicate=False):
    scheme = '''<BMAConfig><ProductList><Product name="T610_test"><SchemeName>Regular</SchemeName>
    <Partitions><Partition id="boot" size="1"/><Partition id="userdata" size="4294967295"/>
    <Partition id="prodnv" size="1"/></Partitions></Product></ProductList>
    <SchemeList><Scheme name="Regular">
    <File><ID>FDL</ID><Type>FDL</Type><Block><Base>0x5000</Base></Block></File>
    <File><ID>FDL2</ID><Type>FDL</Type><Block><Base>0x80000000</Base></Block></File>
    <File><ID>BOOT</ID><Type>CODE</Type><Block id="boot"><Base>0</Base></Block></File>
    <File><ID>NV</ID><Type>CODE</Type><Block id="prodnv"><Base>0</Base></Block></File>
    <File><ID>USER</ID><Type>YAFFS_IMG2</Type><Block id="userdata"><Base>0</Base></Block></File>
    </Scheme></SchemeList></BMAConfig>'''
    files = [("FDL","first.bin",1,b"A"*32),("FDL2","second.bin",257,b"B"*32),
             ("BOOT","../../bad.img",1,b"C"*2048),
             ("nv" if not duplicate else "bOot","nv.img",1,b"N"*64),
             ("user","userdata.img",1,b"D"*1024),
             ("ERASE","",0,b""),("","layout.xml",2,(scheme if xml is None else xml).encode())]
    h = bytearray(HEADER)
    _text(h,0,"BP_R1.0.0")
    _text(h,52,"T610_test")
    _text(h,564,"v1")
    struct.pack_into("<II", h, 1076,len(files),HEADER)
    info = bytearray(RECORD*len(files))
    payload = bytearray()
    for i, (name, filename, kind, b) in enumerate(files):
        pos = i * RECORD
        struct.pack_into("<I",info,pos,RECORD)
        _text(info,pos+4,name)
        _text(info,pos+516,filename)
        struct.pack_into("<6I",info,pos+1532,0,0,len(b),kind,1,HEADER+len(info)+len(payload))
        payload.extend(b)
    struct.pack_into("<II", h,44,0,HEADER+len(info)+len(payload))
    struct.pack_into("<I",h,2116,0xFFFAFFFA)
    struct.pack_into("<HH",h,2120,crc16(bytes(h[:2120])),crc16(bytes(info+payload)))
    path.write_bytes(h+info+payload)
    return path


class PacTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = make_pac(self.root/"sample.pac")
        self.out = self.root/"folder"
        self.out.mkdir()

    def test_header_and_options(self):
        self.assertEqual(crc16(b"123456789"),0xbb3d)
        p = read_pac(self.path)
        self.assertFalse(p.issue)
        self.assertEqual(p.loaders[2].address,0x80000000)
        self.assertEqual([r.target for r in p.entries if r.ordinary],["boot"])
        self.assertEqual([r.target for r in p.selection([4,2])],["boot","userdata"])
        self.assertEqual(p.arguments("COM41",0x4d00,[2])[-2:], ["boot","1048576"])
        self.assertEqual(p.check_integrity(),hashlib.sha256(self.path.read_bytes()).hexdigest())

    def test_bad_indices_protected_and_ports(self):
        p = read_pac(self.path)
        for bad in ([2,2],[True],[1],[3],[5],[6],[-1],[8],[]):
            with self.assertRaises(PacError):
                p.selection(bad)
        with self.assertRaises(PacError):
            p.arguments("COM4 /x",0x4d00,[2])
        ports = [SimpleNamespace(vid=v,pid=0x4d00,device=name,description="serial")
                 for v,name in ((0x1782,"com10"), (0xe8d,"COM6"), (0x1782,"COM2"), (0x1782,"/dev/tty0"))]
        self.assertEqual([p[0] for p in unisoc_ports(ports)],["COM2","COM10"])
        def usb(pid, interface):
            return SimpleNamespace(vid=0x1782,pid=pid,device="COM3",description="serial",
                                   hwid=f"USB\\VID_1782&PID_{pid:04X}&MI_{interface}")
        self.assertEqual(unisoc_ports([usb(0x0009,"00"),usb(0x3D02,"01"),usb(0x5d29,"01")]),[])
        for pid in (0x4d02,0x5d29):
            self.assertEqual(unisoc_ports([usb(pid,"00")]),[("COM3",pid,"serial")])

    def test_extract_only_chosen_and_no_path_following(self):
        p = read_pac(self.path)
        p.prepare(self.out,[2])
        self.assertEqual(sorted(f.name for f in self.out.iterdir()),["0.img","fdl1.bin","fdl2.bin"])
        self.assertEqual((self.out/"0.img").read_bytes(),b"C"*2048)
        self.assertFalse((self.root/"bad.img").exists())
        with self.assertRaises(PacError):
            p.prepare(self.out,[2])

    def test_duplicate_invalid_layout_and_no_dtd(self):
        with self.assertRaises(PacError):
            read_pac(make_pac(self.path,duplicate=True))
        for xml in ('<Unknown/>','<bad>', '<!DOCTYPE BMAConfig><BMAConfig/>'):
            p = read_pac(make_pac(self.path,xml=xml))
            self.assertTrue(p.issue)
            with self.assertRaises(PacError):
                p.selection([2])

    def test_invalid_length_crc_overlap_and_truncation(self):
        base = self.path.read_bytes()
        for b in (base[:100],base[:-1],bytes([base[0]^1])+base[1:]):
            self.path.write_bytes(b)
            with self.assertRaises(PacError):
                read_pac(self.path)
        changed = bytearray(base)
        changed[HEADER+RECORD+1552:HEADER+RECORD+1556] = changed[HEADER+1552:HEADER+1556]
        self.path.write_bytes(changed)
        with self.assertRaises(PacError):
            read_pac(self.path)
        changed = bytearray(base)
        changed[HEADER+7*RECORD+120] ^= 0x40
        self.path.write_bytes(changed)
        p = read_pac(self.path)
        with self.assertRaises(PacError):
            p.check_integrity()
        with self.assertRaises(PacError):
            p.prepare(self.out,[2])

    def test_changed_after_open(self):
        p=read_pac(self.path)
        self.path.write_bytes(self.path.read_bytes()+b".")
        with self.assertRaises(PacError):
            p.prepare(self.out,[2])

    @unittest.skipUnless(resource("sprd-stock.exe").is_file(), "native component not built")
    def test_native_preflight_without_hardware(self):
        read_pac(self.path).prepare(self.out,[2])
        def run(name, cap):
            r = subprocess.run([resource("sprd-stock.exe"),"--check","-","0","0","0",name,str(cap)],
                               cwd=self.out,capture_output=True,timeout=10)
            return r.returncode,r.stdout
        code,output = run("boot",1 << 20)
        self.assertEqual(code,0,output)
        self.assertIn(b"@SPRD CHECKED 1",output)
        self.assertNotEqual(run("boot",1024)[0],0)
        self.assertNotEqual(run("prodnv",1<<20)[0],0)


class TransferTests(unittest.TestCase):
    def test_user_photo_no_false_complete_even_if_zero(self):
        receipt = Receipt(tuple([f"part-{i}" for i in range(20)]+["userdata"]))
        for p in receipt.expected[:-1]:
            receipt.begin(p)
            receipt.acknowledge(p)
        receipt.begin("userdata")
        receipt.reject("USBError(5, 'Input/Output Error')")
        receipt.finish(21)
        ok, reason = receipt.result(0,True)
        self.assertFalse(ok)
        self.assertIn("20 из 21",reason)
        self.assertIn("userdata",reason)
        self.assertIn("USBError",reason)

    def test_need_final_exit_and_all_ack_once_in_order(self):
        for fault in ("missing","order","duplicate","cancel","status","exit",""):
            receipt = Receipt(("boot","recovery"))
            for name in (receipt.expected if fault != "order" else reversed(receipt.expected)):
                receipt.begin(name)
                receipt.acknowledge(name)
            if fault == "duplicate":
                receipt.acknowledge("recovery")
            if fault != "missing":
                receipt.finish(2)
            result = receipt.result(1 if fault == "exit" else 0, fault != "status", fault=="cancel")
            self.assertEqual(result[0],not fault)
