"""No USB operations. Nominal, mismatched and interrupted stock transfers."""
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import Mock
import zlib

from pro3 import firmware as fw
from pro3 import stock


def sparse(raw=b"X"*4096, corrupt=False):
    chunks = [(fw.RAW, 1, raw), (fw.HOLE, 2, b""), (fw.FILL, 1, b"DATA")]
    expected = raw + bytes(8192) + b"DATA"*1024
    crc = zlib.crc32(expected)
    chunks.append((fw.CRC, 0, struct.pack("<I", crc + int(corrupt))))
    header = struct.pack("<I4H4I", fw.SPARSE, 1, 0, 28, 12, 4096, 4, len(chunks), crc)
    return header + b"".join(struct.pack("<HHII", k, 0, n, len(d)+12) + d for k, n, d in chunks)


def gfh():
    body = bytearray(b"F"*1024)
    body[:20] = b"MMM\x01\x38\x00\x00\x00FILE_INFO\0\0\0"
    struct.pack_into("<4I", body, 32, len(body), 8192, 128, 128)
    return bytes(body)


def boot():
    original = bytearray(16384)
    original[:10] = b"EMMC_BOOT\0"
    original[512:518] = b"BRLYT\0"
    struct.pack_into("<6I", original, 524, 2048, 8192, 0x42424242, 0x10005, 2048, 8192)
    return bytes(original)


def sample_scatter(directory):
    p = Path(directory)
    table = "- general: MTK_PLATFORM_CFG\n  platform: MT6768\n  project: merlin\n  storage: EMMC\n"
    for i, (name, filename, data) in enumerate((
            ("preloader", "preloader.bin", gfh()), ("boot", "boot.img", b"ANDROID!"*128),
            ("userdata", "userdata.img", sparse()), ("nvram", "nvram.bin", b"N"*512))):
        (p / filename).write_bytes(data)
        region = "EMMC_USER" if i else "EMMC_BOOT1_BOOT2"
        table += (f"- partition_index: SYS{i}\n  partition_name: {name}\n  file_name: {filename}\n"
                  f"  is_download: true\n  physical_start_addr: {i*32768:#x}\n  partition_size: 0x4000\n"
                  f"  region: {region}\n")
    path = p / "тест scatter.txt"
    path.write_text(table, encoding="utf-8")
    return fw.read_scatter(path)


class Disk:
    sector = 512

    def __init__(self):
        self.map = {"boot": (32768, 16384), "userdata": (65536, 16384)}
        self.data = {"user": bytearray([77]*100000), "boot1": bytearray(boot())}
        self.calls = []
        self.restart = False

    def layout(self):
        return self.map

    def boot_size(self):
        return len(self.data["boot1"])

    def read(self, area, address, length):
        return bytes(self.data[area][address:address+length])

    def write(self, area, address, block, progress, stop):
        self.calls.append((area, address, len(block)))
        self.data[area][address:address+len(block)] = block
        progress(len(block))

    def reboot(self):
        self.restart = True
        return True


class FirmwareTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.scatter = sample_scatter(self.root)
        self.files = {e.name: e.local_path(self.root) for e in self.scatter.entries}
        self.disk = Disk()
        self.messages = []

    def queue(self, *parts):
        plan = fw.make_plan(self.scatter, {k: self.files[k] for k in parts})
        stock.execute(self.disk, plan, self.root / "backup", True, True,
                      lambda ev, **kw: self.messages.append((ev, kw)))

    def test_sparse_skip_and_boot_last(self):
        img = fw.inspect_image(self.files["userdata"])
        img.verify_crc()
        self.assertEqual((img.logical, img.transfer), (16384, 8192))
        self.queue("preloader", "userdata", "boot")
        self.assertEqual(self.disk.calls, [("user", 32768, 1024), ("user", 65536, 4096),
                                           ("user", 65536+12288, 4096), ("boot1", 2048, 1024)])
        self.assertEqual(self.disk.read("user", 65536+4096, 8192), bytes([77]*8192))
        self.assertEqual(self.disk.read("user", 65536+12288, 4096), b"DATA"*1024)
        self.assertEqual(next((self.root / "backup").glob("*.bin")).read_bytes(), boot())
        self.assertEqual(self.disk.read("boot1", 2048, 1024), gfh())
        self.assertTrue(self.disk.restart)
        self.assertEqual(self.messages[-1][0], "complete")

    def test_erase_and_calibration_not_default(self):
        self.assertEqual([p.key for p in self.scatter.entries if p.standard], ["boot"])
        with self.assertRaises(fw.ImageError):
            self.queue("nvram")

    def test_reject_oversized_truncated_and_broken_crc(self):
        p = self.files["userdata"]
        with self.assertRaises(fw.ImageError):
            fw.inspect_image(p, 8192)
        p.write_bytes(sparse()[:-1])
        with self.assertRaises(fw.ImageError):
            fw.inspect_image(p)
        p.write_bytes(sparse(corrupt=True))
        with self.assertRaises(fw.ImageError):
            fw.inspect_image(p).verify_crc()

    def test_fail_before_first_write_when_layout_missing_or_mismatch(self):
        for table in ({"boot": (32768, 16384)}, {"boot": (32768, 16384), "userdata": (66048, 16384)}):
            self.disk.map = table
            with self.assertRaises(fw.ImageError):
                self.queue("boot", "preloader", "userdata")
            self.assertFalse(self.disk.calls)
            self.assertFalse(self.disk.restart)

    def test_broken_boot_header_without_oem_image_stops(self):
        self.disk.data["boot1"] = bytearray(16384)
        with self.assertRaisesRegex(fw.ImageError, "EMMC_BOOT"):
            self.queue("boot", "preloader")
        self.assertFalse(self.disk.calls)

    def test_no_reset_or_success_after_interruption(self):
        old = self.disk.write
        def fail(area, addr, data, progress, stop):
            if addr == 65536:
                raise OSError("USBError(5, 'Input/Output Error')")
            old(area, addr, data, progress, stop)
        self.disk.write = fail
        with self.assertRaisesRegex(OSError, "USBError"):
            self.queue("boot", "preloader", "userdata")
        self.assertEqual(len(self.disk.calls), 1)
        self.assertEqual([k["name"] for e, k in self.messages if e == "ack"], ["boot"])
        self.assertFalse(any(ev == "complete" for ev, _ in self.messages))
        self.assertFalse(self.disk.restart)

    def test_no_success_when_readback_differs(self):
        self.disk.read = lambda a, b, n: bytes(n)
        with self.assertRaises(fw.ImageError):
            self.queue("boot")
        self.assertFalse(self.disk.restart)

    def test_usb_combines_frames_and_fails_short_without_retry(self):
        b = bytes(range(256))*257
        for speed, count in (("fast", 2), ("auto", 5), ("safe", 129)):
            sent = []
            ep = Mock()
            ep.write.side_effect = lambda v: sent.append(v) or len(v)
            t = stock.StockTransfer(ep, speed, lambda _: None, lambda: None)
            t.send(b)
            self.assertEqual(len(sent), count)
            self.assertEqual(b"".join(sent), b)
        ep.write.side_effect = lambda _: 0
        with self.assertRaises(OSError):
            t.send(b)
        self.assertEqual(ep.write.call_count, count+1)

    def test_invalid_scatter_and_unsafe_paths(self):
        old = self.scatter.path.read_text("utf8")
        self.scatter.path.write_text(old.replace("boot.img", "../boot.img").replace("0x8000", "xyz"), "utf8")
        entry = fw.read_scatter(self.scatter.path).entries[1]
        self.assertIsNone(entry.local_path(self.root))
        self.assertTrue(entry.reason)
        self.scatter.path.write_text(old.replace("partition_name: boot", "partition_name: userdata"), "utf8")
        with self.assertRaises(fw.ImageError):
            fw.read_scatter(self.scatter.path)

    def test_scatter_xml(self):
        self.scatter.path.write_text('<config><platform>MT6768</platform><storage>EMMC</storage>'
            '<partition_index name="SYS0"><partition_name>boot</partition_name><file_name>boot.img</file_name>'
            '<region>EMMC_USER</region><partition_size>0x8000</partition_size>'
            '<physical_start_addr>0x1000</physical_start_addr></partition_index></config>', "utf8")
        s = fw.read_scatter(self.scatter.path)
        self.assertEqual((s.platform, s.entries[0].offset, s.entries[0].standard), ("MT6768", 4096, True))

    def test_unchanged_files_only(self):
        img = fw.inspect_image(self.files["boot"])
        self.files["boot"].write_bytes(b"x")
        with self.assertRaises(fw.ImageError):
            list(img.blocks())

    def test_usb_short_status(self):
        from mtkclient.Library.DA.xflash.xflash_lib import DAXFlash
        device = Mock()
        device.usbread.return_value = b"X"
        self.assertEqual(DAXFlash.status(device), -1)
        device.usbwrite.return_value = False
        device.cmd.MAGIC = 0x10
        device.data_type.DT_PROTOCOL_FLOW = 1
        self.assertFalse(DAXFlash.send_param(device, b"x"*2048))
        device.status.assert_not_called()
