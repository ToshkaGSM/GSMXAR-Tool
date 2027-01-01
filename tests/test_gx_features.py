"""GSMXAR 1.0, local fixtures only. No process or USB is started by these tests."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import hashlib
import json
import zipfile
import zlib

from PyQt6.QtCore import QSettings
from pro3 import diagnostics as d, inspect_file as f, display_version, RELEASE, VERSION
from pro3.records import Journal
from pro3.work import Interrupted
from test_v3_pac import make_pac
from test_v3_firmware import sample_scatter, sparse


class AdbFixture(unittest.TestCase):
    def test_device_states_and_ambiguity(self):
        found = d.parse_adb("List of devices attached\nA1 device product:x model:Pixel_7 transport_id:5\n"
                            "B unauthorized\nC offline\n** daemon started **\n-not-trusted device\n")
        self.assertEqual(len(found), 3)
        self.assertEqual(found[0].model, "Pixel 7")
        self.assertIn("Подтвердите", found[1].status)
        self.assertEqual(d.parse_fastboot("A1\tfastboot\nA1 fastboot\nERROR\n"), ("A1",))
        with self.assertRaises(ValueError):
            d.parse_adb("A1 device\nA1 unauthorized\n")

    def test_no_requests_to_unavailable_targets(self):
        with patch.object(d, "_invoke") as invoke:
            for dev in (d.Device("TEST", "offline"), d.Device("TEST", "unauthorized"), d.Device("-foo","device")):
                with self.assertRaises(ValueError):
                    d.diagnose(dev, lambda *_:None)
            invoke.assert_not_called()

    def test_recheck_serial_before_and_after(self):
        commands = []
        def fixture(binary, args):
            self.assertEqual(binary, "adb.exe")
            commands.append(args)
            if args[0] == "devices":
                return "TEST_012345 device\nB offline\n"
            self.assertEqual(args[:3], ("-s", "TEST_012345", "shell"))
            self.assertIn(args[3:], d.COMMANDS.values())
            return {
                ("getprop","ro.product.model"): "Phone", ("getprop","ro.product.manufacturer"): "Test",
                ("cat","/proc/meminfo"): "MemTotal: 1024000 kB\nMemAvailable: 256000 kB",
                ("df","-k","/data"): "Filesystem 1K-blocks Used Available Use% Mounted on\n"
                                    "/dev/dm-1 8192 4096 3900 53% /data",
                ("dumpsys","battery"): "level: 4\nscale: 5\ntemperature: 315\nstatus: 2\nvoltage: 4100\n",
                ("wm","size"): "Physical size: 1080x2340",
            }.get(args[3:], "")
        with patch.object(d, "_invoke", side_effect=fixture):
            rep = d.diagnose(d.Device("TEST_012345","device"), lambda *_:None)
        self.assertEqual(commands[0],("devices","-l"))
        self.assertEqual(commands[-1],commands[0])
        self.assertEqual(rep.title,"Test Phone")
        self.assertEqual([x[1] for x in rep.metrics],[80,75,50])
        self.assertEqual(dict(rep.fields)["Доступно /data"], d.pretty(3900*1024))
        self.assertIn("31.5 °C",rep.text())
        self.assertIn("1080 × 2340",rep.text())
        self.assertNotIn("TEST_012345", rep.text())
        self.assertNotIn("/dev/dm",rep.text())

    def test_removed_at_finish_and_partial_access(self):
        dev = d.Device("A1","device")
        with patch.object(d,"list_adb",side_effect=[(dev,), ()]), patch.object(d,"_invoke",return_value="test"):
            with self.assertRaisesRegex(ValueError, "отключено"):
                d.diagnose(dev,lambda *_:None)
        with patch.object(d,"list_adb",return_value=(dev,)),patch.object(d,"_invoke",side_effect=OSError):
            with self.assertRaises(RuntimeError):
                d.diagnose(dev,lambda *_:None)

    def test_partial_values_and_malformed_telemetry(self):
        self.assertEqual(d.battery_info("level: 200\nvoltage: 99999\nscale: 0"),(None,""))
        self.assertIsNone(d.memory_info("MemFree: 445 kB"))
        self.assertIsNone(d.storage_info("foo 9999 1 8000 25% /vendor"))
        self.assertIsNone(d.storage_info("foo 99 1000 8 25% /data"))
        self.assertEqual(d.memory_info("MemTotal: 256 kB\nMemAvailable: 0 kB"),(262144,262144))
        self.assertEqual(d.make_report({}).title,"Android")

    def test_scan_resilient_to_one_missing_tool(self):
        with patch.object(d,"_invoke",side_effect=[FileNotFoundError("missing"),"T1 fastboot\n"]):
            android,fastboot,errors = d.scan(lambda *_:None)
            self.assertFalse(android)
            self.assertEqual(fastboot,("T1",))
            self.assertEqual(errors,["missing"])


class Files(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.file = self.root / "файл 01.img"

    def test_offline_version_shares_monotonic_channel(self):
        self.assertGreater(RELEASE, (3,0,0))
        self.assertEqual(display_version(".".join(map(str, RELEASE))), VERSION)
        self.assertEqual(display_version("3.0.0"),"3.0.0")
        self.assertEqual(display_version("4.1.2"),"1.1.2")

    def test_simple_formats_and_checksum(self):
        for sig, kind in [(b"ANDROID!", "Android Boot"),(b"AVB0", "Verified Boot"),
                          (b"CrAU","OTA"),(b"VNDRBOOT","Vendor"),(b"\x7fELF","ELF"),
                          (bytes(1080)+b"\x53\xef","ext")]:
            raw = sig + b"sample" * 10
            self.file.write_bytes(raw)
            a = f.analyze(self.file)
            self.assertIn(kind,a.kind)
            self.assertEqual(a.sha,hashlib.sha256(raw).hexdigest())
            self.assertTrue(a.matches(a.sha.upper()))
            self.assertTrue(a.matches(f"{zlib.crc32(raw):08x}"))
            self.assertFalse(a.matches("0"*64))
            self.assertIsNone(a.matches(""))
            self.assertNotIn(str(self.root), a.text())
        with self.assertRaises(ValueError):
            a.matches("G"*64)
        self.file.write_bytes(b"")
        self.assertFalse(a.unchanged())
        self.assertEqual(f.analyze(self.file).crc,"00000000")

    def test_da_index_and_truncation(self):
        raw = bytearray(0x6C + 2 * 0xD8)
        raw[:18] = b"MTK_DOWNLOAD_AGENT"
        raw[0x68] = 2
        for offset in (0x6C, 0x144):
            raw[offset:offset+4] = bytes.fromhex("da da 68 67")
        self.file.write_bytes(raw)
        info = f.analyze(self.file)
        self.assertIn("Download Agent", info.kind)
        self.assertIn("— 1.", info.note)
        self.assertIsNone(info.route)
        self.file.write_bytes(raw[:-1])
        with self.assertRaisesRegex(ValueError, "обрезана"):
            f.analyze(self.file)

    def test_whole_pac_crc_and_damage(self):
        pac = make_pac(self.file.with_suffix(".pac"))
        a = f.analyze(pac)
        self.assertEqual(a.route, 3)
        self.assertEqual(a.sha,hashlib.sha256(pac.read_bytes()).hexdigest())
        self.assertEqual(a.crc,f"{zlib.crc32(pac.read_bytes()):08X}")
        self.assertIn("T610_test",a.note)
        raw = pac.read_bytes()
        pac.write_bytes(raw.replace(b"C"*50,b"F"*50,1))
        with self.assertRaisesRegex(ValueError,"CRC"):
            f.analyze(pac)

    def test_sparse_and_scatter_validation(self):
        sc = sample_scatter(self.root)
        a = f.analyze(sc.path)
        self.assertEqual(a.route,2)
        self.assertIn("MT6768",a.note)
        self.file.write_bytes(sparse())
        self.assertIn("Sparse",f.analyze(self.file).kind)
        self.file.write_bytes(sparse(corrupt=True))
        with self.assertRaisesRegex(ValueError,"CRC"):
            f.analyze(self.file)

    def test_never_extract_or_execute(self):
        with zipfile.ZipFile(self.file,"w") as archive:
            archive.writestr("../unsafe.exe", b"sample")
            archive.writestr("boot.img",b"data")
        a=f.analyze(self.file)
        self.assertIn("2",a.note)
        self.assertEqual(len(list(self.root.iterdir())),1)
        self.assertEqual(f.destination("firmware.PAC"),3)
        self.assertEqual(f.destination("META/MT_Android_Scatter.xml"),2)
        self.assertEqual(f.destination("flash_all.bat"),1)
        self.assertEqual(f.destination("flash_all_lock.bat"),6)
        self.assertEqual(f.destination("custom.cmd"),6)
        for path in (r"\\example.invalid\test\a.pac", r"\\.\COM1", "relative/path.img"):
            with self.assertRaises(ValueError):
                f.local_path(path)

    def test_stop_and_file_replaced(self):
        self.file.write_bytes(b"x"*((5<<20)+2))
        def cancel(n,total):
            if n:
                raise Interrupted()
        with self.assertRaises(Interrupted):
            f.analyze(self.file,cancel)
        def change(n,total):
            if n==total:
                with self.file.open("ab") as out:
                    out.write(b"y")
        with self.assertRaisesRegex(ValueError,"изменился"):
            f.analyze(self.file,change)

    def journal(self):
        return Journal(path=self.root/"data.json",settings=QSettings(str(self.root/"prefs.ini"),QSettings.Format.IniFormat))

    def test_journal_never_stores_query_or_results_from_phone(self):
        history=self.journal()
        history.event(5,"report","ok")
        history.event(5,"raw_HWID","ok")
        history.event(0,"write","raw_SECRET")
        history.recent(self.file,6)
        self.assertEqual(len(history.files),1)
        data = history.path.read_text("utf8")
        self.assertNotIn(str(self.root.name),data)
        self.assertNotIn("raw_",data)
        self.assertFalse(self.journal().files)
        history.configure(True,True)
        self.assertEqual(len(self.journal().files),1)
        history.configure(True,False)
        self.assertFalse(self.journal().files)
        history.configure(False,False)
        history.event(0,"write","ok")
        self.assertFalse(history.path.exists())
        self.assertFalse(self.journal().enabled)

    def test_journal_limits_invalid_data_and_opt_out(self):
        h=self.journal()
        h.path.write_bytes(b"{")
        h=self.journal()
        self.assertTrue(h.error)
        h.event(2,"test","ok")
        h.path.write_text(json.dumps({"items":[h.items[0]]*139,"files":[["https://example.invalid",2]]}))
        h=self.journal()
        self.assertEqual(len(h.items),100)
        self.assertEqual(h.files,[])
        h.clear()
        self.assertFalse(h.path.exists())
