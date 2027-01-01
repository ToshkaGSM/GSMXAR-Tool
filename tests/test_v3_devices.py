"""Real transport classes with recorded boundaries and in-memory sectors."""
import hashlib
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace
import zlib

from pro3 import stock, operations, gpt
from pro3.firmware import ImageError
from test_v3_firmware import Disk


def records(sector=512, count=3, overlap=False):
    data = bytearray(sector*128)
    table = bytearray(128*count)
    for i in range(count):
        off = i*128
        table[off:off+32] = bytes([i+1])*32
        first = 8 if overlap else i*8+8
        struct.pack_into("<QQ",table,off+32,first,first+7)
        name=("part"+str(i)).encode("utf-16le")
        table[off+56:off+56+len(name)]=name
    data[2*sector:2*sector+len(table)]=table
    struct.pack_into("<8sIIII4Q16sQIII",data,sector,b"EFI PART",0x10000,92,0,0,1,127,8,119,
                     bytes(range(16)),2,count,128,zlib.crc32(table))
    struct.pack_into("<I",data,sector+16,zlib.crc32(data[sector:sector+92]))
    return data


class DeviceTests(unittest.TestCase):
    def test_strict_usb_rejects_repeated_headers_and_empty_reads(self):
        from mtkclient.Library.Connection.usblib import UsbClass
        from mtkclient.Library.DA.xflash.xflash_lib import DAXFlash
        import queue
        ep=Mock()
        ep.wMaxPacketSize=512
        ep.write.return_value=4
        dev=SimpleNamespace(pro_stock_strict=True,EP_OUT=ep,EP_IN=ep,fast=False,loglevel=20,queue=queue.Queue(),buffer=bytearray())
        with self.assertRaises(OSError):
            UsbClass.write(dev,bytes(12))
        self.assertEqual(ep.write.call_count,1)
        ep.read.return_value=b""
        with self.assertRaises(OSError):
            UsbClass.usbread(dev,12)
        self.assertEqual(ep.read.call_count,3)
        x=Mock()
        x.config.pro_stock_transfer=object()
        pkt=struct.pack("<III",0xFEEEEEEF,1,4)
        x.usbread.side_effect=[b"",pkt,b"\0",pkt,struct.pack("<I",0xFEEEEEEF),pkt,bytes(4)]
        self.assertEqual(DAXFlash.xread(x),-1)
        self.assertEqual(DAXFlash.xread(x),-1)
        self.assertNotEqual(DAXFlash.status(x),0)
        self.assertEqual(DAXFlash.status(x),0)

    def test_stock_xml_short_reply_and_zero_packet(self):
        from mtkclient.Library.DA.xmlflash.xml_lib import DAXML, DwnFile
        for size, requested, sent, ok in [(0,512,True,False),(256,256,True,False),(256,512,False,False),(256,512,True,True)]:
            x=Mock()
            x.config.stock=True
            x.mtk.config.guiprogress=None
            x.get_response.return_value="OK"
            x.xsend.return_value=sent
            x.get_command_result.side_effect=[("CMD:END","OK"),("CMD:START","START")]
            packet = DwnFile("","",f"MEM://0x0:{requested:#x}",size)
            self.assertEqual(DAXML.upload(x,packet,bytes(512),display=False,raw=True),ok)
            if not size or requested!=512:
                x.xsend.assert_not_called()
            elif ok:
                self.assertEqual(x.xsend.call_count,2)

    def test_abort_while_waiting_does_not_open_usb(self):
        from mtkclient.Library.Port import Port
        probe = Mock()
        cfg = SimpleNamespace(check_connect_wait=Mock(side_effect=stock.UserStop))
        fake = SimpleNamespace(config=cfg, cdc=SimpleNamespace(connected=False, connect=probe))
        with self.assertRaises(stock.UserStop):
            Port.handshake(fake)
        probe.assert_not_called()
        with self.assertRaises(ImageError):
            stock.check_connect_wait(0)

    def test_primary_gpt(self):
        for size in (512,4096):
            def read(area,addr,n):
                self.assertEqual(area,"user")
                return data[addr:addr+n]
            data = records(size)
            p = gpt.layout(read,size,len(data))
            self.assertEqual(p["part1"],(16*size,8*size))
            for idx in (size+56,size*2+8):
                data[idx] ^= 0x10
                with self.assertRaises(ImageError):
                    gpt.layout(read,size,len(data))
                data[idx] ^= 0x10
            data = records(size,overlap=True)
            with self.assertRaises(ImageError):
                gpt.layout(read,size,len(data))
            data=records(size)
            with self.assertRaises(ImageError):
                gpt.layout(read,size,len(data)-size)

    def test_read_requires_final_ack(self):
        from mtkclient.Library.DA.xflash.xflash_lib import DAXFlash
        pkt=lambda n: struct.pack("<III",0xFEEEEEEF,1,n)
        for expected, response in ((True,[pkt(512),b"A"*512,pkt(4),bytes(4)]),
                                   (False,[pkt(512),b"A"*512,b""]),
                                   (False,[pkt(512),b"A"*512,pkt(4),b"E"*4]),
                                   (False,[pkt(512),b"A"*512,pkt(4),b""]),
                                   (False,[pkt(1024)]),
                                   (False,[pkt(4),bytes(4)]),
                                   (False,[pkt(512),None])):
            x=Mock()
            x.daconfig.storage.get_storage.return_value=(1,2,512)
            x.cmd_read_data.return_value=True
            x.ack.return_value=True
            x.mtk.config.guiprogress=None
            x.get_packet_length.return_value=SimpleNamespace(read_packet_length=0x10000)
            x.usbread.side_effect=response
            self.assertEqual(DAXFlash.readflash(x,0,512,"","user",False),b"A"*512 if expected else b"")
        x.cmd_read_data.return_value=False
        self.assertEqual(DAXFlash.readflash(x,0,512,"","user",False),b"")

    def test_real_xflash_frames_and_short_writes(self):
        from mtkclient.Library.DA.xflash.xflash_lib import DAXFlash
        payload=b"A"*131072
        for mode, failed in (("fast",False),("auto",False),("safe",False),("fast",True)):
            x=Mock()
            x.mtk.config.guiprogress=None
            x.config.stock=True
            x.mtk.daloader.patch=False
            x.daconfig.storage.get_storage.return_value=(1,2,len(payload))
            x.get_packet_length.return_value=SimpleNamespace(write_packet_length=65536)
            x.cmd_write_data.return_value=True
            x.cmd.MAGIC=0xFEEEEEEF
            x.data_type.DT_PROTOCOL_FLOW=1
            x.usbwrite.return_value=True
            x.status.return_value=0
            x.send_param=lambda *a,**kw:DAXFlash.send_param(x,*a,**kw)
            ep=Mock()
            ep.write.side_effect=lambda data:len(data)-int(failed)
            progress=[]
            x.config.pro_stock_transfer=stock.StockTransfer(ep,mode,progress.append,lambda:None)
            result=DAXFlash.writeflash(x,512,len(payload),wdata=payload,parttype="user",display=False)
            self.assertEqual(result,not failed)
            if failed:
                self.assertEqual(ep.write.call_count,1)
                self.assertFalse(progress)
            else:
                self.assertEqual(ep.write.call_count,len(payload)//stock.STEPS[mode])
                self.assertEqual(progress,[65536,65536])

    def test_dump_never_overwrites_or_publishes_partial(self):
        disk=Disk()
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/"boot.bin"
            sha=operations.read_to(disk,0,512,path,lambda:None,lambda *_:None)
            self.assertEqual(sha["sha256"],hashlib.sha256(path.read_bytes()).hexdigest())
            with self.assertRaises(ImageError):
                operations.read_to(disk,0,512,path,lambda:None,lambda *_:None)
            fail=Path(temp)/"short.bin"
            with self.assertRaises(ImageError):
                operations.read_to(disk,99999,512,fail,lambda:None,lambda *_:None)
            self.assertEqual(list(path.parent.iterdir()),[path])

    def test_device_binding_and_restore_verification(self):
        disk=Disk()
        disk.storage=SimpleNamespace(flashtype="emmc",emmc=SimpleNamespace(cid=bytes(range(16))))
        disk.mtk=SimpleNamespace(config=SimpleNamespace(hwcode=0x766))
        disk.map={"nvram":(512,512),"nvdata":(1024,512)}
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)/"nv"
            operations.backup(disk,disk.map,out,lambda:None,Mock())
            with patch.object(stock,"request_write",side_effect=stock.UserStop):
                with self.assertRaises(stock.UserStop):
                    operations.restore(disk,disk.map,out,lambda:None,Mock())
            self.assertFalse(disk.calls)
            with patch.object(stock,"request_write") as grant:
                operations.restore(disk,disk.map,out,lambda:None,Mock())
                self.assertEqual(grant.call_count,1)
            disk.storage.emmc.cid=b"other-device-id"
            with self.assertRaises(ImageError):
                operations.restore(disk,disk.map,out,lambda:None,Mock())
            disk.storage.emmc.cid=bytes(range(16))
            (out/"nvram.bin").write_bytes(b"X"*512)
            with self.assertRaises(ValueError):
                operations.restore(disk,disk.map,out,lambda:None,Mock())
            self.assertEqual(len(disk.calls),2)
