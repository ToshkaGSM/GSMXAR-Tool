"""Inert protobuf v2 payloads assembled independently of the reader. No device I/O."""
import bz2
from hashlib import sha256
import io
import lzma
from pathlib import Path
import struct
import tempfile
import threading
import time
import unittest
from unittest.mock import patch, Mock
import zipfile

from PyQt6.QtCore import QSettings, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMainWindow

from pro_ui import setup_theme
from pro3 import graphics, inspect_file, payload as ota
from pro3.analyzer import Analyzer
from pro3.records import Journal
from pro3.work import Interrupted

BLOCK = 4096


def number(n):
    result = b""
    while n > 127:
        result += bytes([(n & 127) | 128])
        n >>= 7
    return result + bytes([n])


def f(index, data):
    if isinstance(data, int):
        return number(index << 3) + number(data)
    return number((index << 3) | 2) + number(len(data)) + data


def op(kind, start=0, size=1, data=b"", offset=0, extra=b"", spans=None, digest=None):
    spans = [(start, size)] if spans is None else spans
    dest = b"".join(f(6, f(1, a) + f(2, n)) for a, n in spans)
    if digest is None:
        digest = sha256(data).digest() if data else b""
    return f(8, f(1, kind) + f(2, offset) + f(3, len(data)) + dest + f(8, digest) + extra)


def partition(name, length, operations, digest=b"", extra=b""):
    return f(13, f(1, name.encode()) + f(7, f(1, length) + f(2, digest)) + operations + extra)


def frame(parts, data=b"", meta=b"", version=2, block=BLOCK):
    manifest = f(3, block) + f(4, len(data)) + f(5, 6) + parts + meta
    return struct.pack(">4sQQI", b"CrAU", version, len(manifest), 4) + manifest + b"meta" + data + b"footer"


def sample(extra=False, large=False):
    a, b = b"A" * BLOCK, b"B" * BLOCK
    c = bytes(range(256)) * (4096 if large else 16)
    d = (b"Example." * (131072 if large else 512))
    n = len(c) // BLOCK
    xz, bz = lzma.compress(c), bz2.compress(d)
    image = a + c + d + bytes(2 * BLOCK) + b
    raw = b + a
    ops = (op(0, data=raw, spans=[(2*n+3, 1), (0, 1)]) +
           op(8, 1, n, xz, len(raw)) +
           op(1, n+1, n, bz, len(raw) + len(xz)) +
           op(6, n*2+1) + op(7, n*2+2))
    parts = partition("boot", len(image), ops, sha256(image).digest())
    data = raw + xz + bz
    expected = {"boot": image}
    for i, name in enumerate(("init_boot", "vendor_boot", "dtbo", "recovery", "system", "system_ext", "vendor",
                              "product", "odm", "vbmeta", "modem", "oem", "cust", "userdata") if extra else ("vendor",)):
        content = (name.encode() + b"_") * 7
        content = content.ljust(BLOCK * (i+1), b"\0")
        expected[name] = content
        pack = lzma.compress(content)
        parts += partition(name, len(content), op(8, 0, i+1, pack, len(data)), sha256(content).digest())
        data += pack
    parts += partition("system_delta", BLOCK, op(4))
    return frame(parts, data, f(12, 6) + f(70, 5)), expected


class Data(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.path = self.root / "payload.bin"
        self.data, self.expected = sample()
        self.path.write_bytes(self.data)

    def archive(self, compression=zipfile.ZIP_STORED, extra=None):
        target = self.root / "Обновление.zip"
        with zipfile.ZipFile(target, "w", compression=compression) as z:
            z.writestr("META-INF/com/android/metadata", b"pre-device=sample")
            z.writestr("images/payload.bin", self.data)
            if extra:
                z.writestr(extra, self.data)
        self.path = target
        return target

    def export(self, selected=("boot",), tick=lambda *_: None):
        result = inspect_file.analyze(self.path)
        self.assertIsNotNone(result.ota, result.ota_issue)
        return ota.extract(result.path, result.identity, result.ota, selected, self.root, tick)

    def clean(self):
        self.assertFalse(list(self.root.glob(".gx-payload-*")))
        self.assertFalse(list(self.root.glob("GSMXAR_Payload_*")))


class Payload(Data):
    def test_header_list_and_report(self):
        calls = []
        doc = inspect_file.analyze(self.path, on_ota=lambda m, s: calls.append((m, s)))
        self.assertIsNone(doc.directory)
        self.assertIsNone(doc.route)
        self.assertEqual(calls, [(doc.ota, doc.identity)])
        self.assertEqual(doc.sha, sha256(self.data).hexdigest())
        self.assertEqual(doc.ota.minor, 6)
        self.assertEqual(doc.ota.block_size, 4096)
        self.assertEqual(doc.ota.partitions[0].name, "boot")
        self.assertEqual(doc.ota.partitions[2].reason, ota.NO_SOURCE)
        self.assertIn("system_delta", doc.text())
        self.assertIn("XZ", doc.text())
        self.assertIn("Инкрементальный", doc.note)
        self.clean()

    def test_multiple_extents_multichunk_decompression_and_footer(self):
        self.data, self.expected = sample(large=True)
        self.path.write_bytes(self.data)
        events = []
        result = self.export(("boot", "vendor"), lambda *args: events.append(args))
        self.assertEqual(result.verified, 2)
        for name, image in self.expected.items():
            self.assertEqual((result.folder / (name+".img")).read_bytes(), image)
            self.assertEqual(sha256(image).hexdigest(), result.hashes[name])
        end = sum(map(len, self.expected.values())) * 2
        self.assertIn((end, end), events)
        text = (result.folder / "SHA256SUMS.txt").read_text("ascii")
        self.assertIn(result.hashes["boot"] + "  boot.img\n", text)

    def test_zip_and_deflate_zip64(self):
        for codec in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            with patch.object(zipfile, "ZIP64_LIMIT", 20):
                self.archive(codec)
            doc = inspect_file.analyze(self.path)
            self.assertEqual(doc.kind, "ZIP64")
            self.assertEqual(doc.route, 5)
            self.assertEqual(doc.ota.entry.name, "payload.bin")
            self.assertEqual(doc.ota.member_offset is None, codec == zipfile.ZIP_DEFLATED)
            result = self.export(["vendor"])
            self.assertEqual((result.folder / "vendor.img").read_bytes(), self.expected["vendor"])
            self.assertFalse((result.folder / "boot.img").exists())

    def test_zip_member_crc_and_ambiguous_names(self):
        data = self.archive().read_bytes()
        self.path.write_bytes(data.replace(b"B"*800, b"Z"*800, 1))
        doc = inspect_file.analyze(self.path)
        self.assertTrue(doc.directory)
        self.assertIn("CRC32", doc.ota_issue)
        self.assertIsNone(doc.ota)
        self.assertIsNone(doc.route)
        doc = inspect_file.analyze(self.archive(extra="payload.bin"))
        self.assertIsNone(doc.ota)
        self.assertIn("несколько", doc.ota_issue)

    def test_invalid_payload_zip_has_list_and_hash(self):
        self.data = b"CrAU" + bytes(480)
        doc = inspect_file.analyze(self.archive())
        self.assertTrue(doc.directory and doc.sha and doc.ota_issue)
        self.assertIsNone(doc.ota)
        self.assertIsNone(doc.route)

    def test_stop_after_first_image_discards_whole_set(self):
        for codec in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            self.archive(codec)
            def stop(*args):
                if args and args[0] == "phase" and "vendor.img" in args[1]:
                    raise Interrupted
            with self.assertRaises(Interrupted):
                self.export(("boot", "vendor"), stop)
            self.clean()

    def test_checksum_failures_leave_nothing(self):
        for match, message in ((b"A"*600, "блока"), (sha256(self.expected["boot"]).digest(), "образа")):
            self.path.write_bytes(self.data.replace(match, b"z"*len(match), 1))
            with self.assertRaisesRegex(ValueError, message):
                self.export()
            self.clean()

    def test_invalid_compressed_size_and_trailing_data(self):
        for kind, blob in ((8, b"oops"), (8, lzma.compress(bytes(BLOCK*2))),
                           (1, bz2.compress(b"A")), (1, bz2.compress(bytes(BLOCK)) + b"X"),
                           (8, lzma.compress(bytes(BLOCK))[:-1])):
            self.path.write_bytes(frame(partition("boot", BLOCK, op(kind, data=blob)), blob))
            with self.assertRaises(ValueError):
                self.export()
            self.clean()

    def test_invalid_name_or_map_protobuf_and_bounds(self):
        valid = partition("boot", BLOCK, op(6))
        bad = [b"", b"CrAU", frame(b""), frame(valid, block=19), frame(valid, version=1),
               frame(valid + partition("Boot", BLOCK, op(6))),
               frame(partition("test", BLOCK, op(0, data=bytes(BLOCK))), b"abc"),
               frame(partition("boot", BLOCK, op(6) + op(6))),
               frame(partition("boot", BLOCK, op(6, 1))),
               frame(partition("boot", BLOCK, op(6, 0, 0))),
               frame(partition("boot", BLOCK, op(6), b"X")),
               frame(partition("boot", ota.MAX_IMAGE + 1, op(6))),
               frame(f(13, f(1, b"test") + f(1, b"boot"))),
               frame(f(13, b"\x80"*12)), frame(b"\x80"*17), frame(b"\x0b"),
               struct.pack(">4sQQI", b"CrAU", 2, ota.LIMIT+1, 0)]
        for name in ("../x", "C:\\a", "prn", "com1", "nul.bin", "a.", "a/b", "b\x00d", "a"*64, " "):
            bad.append(frame(partition(name, BLOCK, op(6))))
        for seq, data in enumerate(bad):
            with self.subTest(seq=seq), self.assertRaises(ValueError):
                ota.read(io.BytesIO(data), len(data))
        self.clean()

    def test_discard_no_source_unknown_methods_and_gaps(self):
        parts = (partition("delta", BLOCK, op(10)) +
                 partition("weird", BLOCK, op(91)) +
                 partition("discard", BLOCK, op(7)) +
                 partition("gap", BLOCK*2, op(6, 1)) +
                 partition("plain", BLOCK, op(6)))
        self.path.write_bytes(frame(parts))
        rows = inspect_file.analyze(self.path).ota.partitions
        self.assertTrue(all(p.reason for p in rows[:-1]))
        for req in ([], ["missing"], ["discard"], ["delta", "plain"], ["gap"], ["weird"]):
            with self.assertRaises(ValueError):
                self.export(req)
            self.clean()
        result = self.export(["plain"])
        self.assertEqual(result.verified, 0)
        self.assertEqual((result.folder / "plain.img").read_bytes(), bytes(BLOCK))

    def test_identity_change_low_space_and_existing_images(self):
        with patch("pro3.payload.shutil.disk_usage", return_value=Mock(free=1)), self.assertRaises(ValueError):
            self.export()
        self.clean()
        doc = inspect_file.analyze(self.path)
        self.path.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "изменился"):
            ota.extract(self.path, doc.identity, doc.ota, ["boot"], self.root)
        self.clean()
        self.path.write_bytes(self.data)
        other = self.root / "boot.img"
        other.write_bytes(b"keep")
        one = self.export()
        two = self.export()
        self.assertNotEqual(one.folder, two.folder)
        self.assertEqual(other.read_bytes(), b"keep")

    def test_file_swap_same_header_different_manifest(self):
        doc = inspect_file.analyze(self.path)
        self.path.write_bytes(self.data.replace(b"boot", b"Boot", 1))
        new = inspect_file.analyze(self.path)
        with self.assertRaisesRegex(ValueError, "изменился"):
            ota.extract(self.path, new.identity, doc.ota, ["boot"], self.root)
        self.clean()

    def test_64_bit_operation_offset_without_large_allocations(self):
        at = (1 << 32) + 398
        blob = b"Z" * BLOCK
        ops = op(0, data=blob, offset=at)
        manifest = partition("large", BLOCK, ops, sha256(blob).digest())
        header = struct.pack(">4sQQI", b"CrAU", 2, len(manifest), 0) + manifest
        class Sparse:
            def seek(self, pos):
                self.start = pos
            def read(self, n):
                assert self.start == len(header)+at and n == BLOCK
                return blob
        doc = ota.read(io.BytesIO(header), len(header)+at+len(blob))
        dest = io.BytesIO()
        ota.write_image(Sparse(), doc.data_start, doc.partitions[0], dest)
        self.assertEqual(dest.getvalue(), blob)


class PayloadScreen(Data):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["Tests"])
        cls.app.setQuitOnLastWindowClosed(False)
        setup_theme(cls.app)
        graphics.set_motion(False, persist=False)

    def setUp(self):
        super().setUp()
        w = self.owner = QMainWindow()
        w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        w.available = lambda: not self.a.busy
        w.journal = Journal(path=self.root / "events.json", settings=QSettings(
            str(self.root / "workspace.ini"), QSettings.Format.IniFormat))
        w.dispatch_file = Mock()
        self.a = Analyzer(w)
        self.p = self.a.ota
        w.setCentralWidget(self.a)
        w.resize(818, 510)
        w.show()
        self.app.processEvents()
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.close)

    def idle(self, predicate=None):
        deadline = time.monotonic()+5
        if predicate is None:
            predicate = lambda: not self.a.busy
        while not predicate() and time.monotonic() < deadline:
            QTest.qWait(8)
        self.app.processEvents()
        self.assertTrue(predicate())

    def test_standalone_filter_select_export_reopen(self):
        a, p = self.a, self.p
        a.open(self.path)
        self.idle()
        self.assertTrue(p.isVisible())
        self.assertFalse(a.files_tab.isVisible())
        self.assertFalse(a.route.isVisible())
        self.assertFalse(p.extract.isEnabled())
        self.assertEqual(p.table.rowCount(), 3)
        p.query.setText("VENd")
        p.all.click()
        self.assertEqual([x.name for x in p.selected()], ["vendor"])
        p.query.clear()
        p.all.click()
        self.assertEqual([x.name for x in p.selected()], ["boot", "vendor"])
        self.assertFalse(p.table.item(2, 0).flags() & Qt.ItemFlag.ItemIsUserCheckable)
        p.clear.click()
        self.assertFalse(p.selected())
        p.query.setText(" Boot.IMG ")
        self.assertFalse(p.table.isRowHidden(0))
        self.assertTrue(p.table.isRowHidden(1))
        p.table.setFocus()
        QTest.keyClick(p.table, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual([x.name for x in p.selected()], ["boot"])
        p.table.setCurrentCell(0, 4)
        QTest.keyClick(p.table, Qt.Key.Key_Space)
        self.assertFalse(p.selected())
        QTest.keyClick(p.table, Qt.Key.Key_Space)
        self.assertTrue(p.extract.isEnabled())
        with patch("pro3.analyzer.QFileDialog.getExistingDirectory", return_value=str(self.root)):
            p.extract.click()
            self.assertTrue(a.busy and a.extracting)
            self.assertFalse(a.hash_tab.isEnabled())
            self.idle()
        self.assertTrue(p.show_folder.isVisible())
        self.assertEqual((p.folder / "boot.img").read_bytes(), self.expected["boot"])
        self.assertFalse((p.folder / "vendor.img").exists())
        self.assertTrue(a.hash_tab.isEnabled())
        self.owner.dispatch_file.assert_not_called()
        other = self.root / "plain.img"
        other.write_bytes(b"regular")
        a.open(other)
        self.idle()
        self.assertFalse(a.ota_tab.isVisible())
        self.assertIsNone(p.manifest)
        self.assertFalse(p.selected())

    def test_zip_double_click_hash_mismatch_and_stale_file(self):
        a, p = self.a, self.p
        a.open(self.archive())
        self.idle()
        self.assertTrue(a.browser.isVisible())
        self.assertTrue(a.ota_tab.isVisible())
        a.browser.navigate("images/")
        a.browser.table.setCurrentIndex(a.browser.model.index(0, 0))
        self.assertTrue(a.browser.open.isEnabled())
        QTest.keyClick(a.browser.table, Qt.Key.Key_Return)
        self.assertTrue(p.isVisible())
        p.all.click()
        a.hash_tab.click()
        a.expected.setText("0"*64)
        a.ota_tab.click()
        self.assertFalse(p.extract.isEnabled())
        a.expected.setText(a.result.sha)
        self.assertTrue(p.extract.isEnabled())
        self.path.write_bytes(b"changed")
        a.extract(self.root)
        self.assertIsNone(a.result)
        self.assertFalse(a.ota_tab.isVisible())
        self.clean()

    def test_early_list_then_cancel_and_retry(self):
        pause = threading.Event()
        real = inspect_file.analyze
        def delayed(*args, on_ota, **kwargs):
            def intercept(*data):
                on_ota(*data)
                pause.wait(timeout=4)
            return real(*args, on_ota=intercept, **kwargs)
        with patch("pro3.analyzer.analyze", side_effect=delayed):
            self.a.open(self.path)
            try:
                self.idle(self.p.isVisible)
                self.p.all.click()
                self.assertFalse(self.p.extract.isEnabled())
            finally:
                pause.set()
            self.idle()
        self.assertTrue(self.p.extract.isEnabled())
        wait = threading.Event()
        def job(*args):
            wait.wait(timeout=4)
            args[-1]()
        with patch("pro3.payload.extract", side_effect=job):
            self.a.extract(self.root)
            self.a.cancel.click()
            wait.set()
            self.idle()
        self.assertIn("отменено", self.a.state.toolTip())
        self.assertTrue(self.p.extract.isEnabled())
        self.assertFalse(self.p.show_folder.isVisible())
        self.clean()
        self.a.extract(self.root)
        self.idle()
        self.assertTrue(self.p.show_folder.isVisible())

    def test_bad_zip_ota_disables_export_and_route(self):
        a, p = self.a, self.p
        data = self.archive().read_bytes()
        self.path.write_bytes(data.replace(b"B"*800, b"Z"*800, 1))
        a.open(self.path)
        self.idle()
        self.assertTrue(a.files_tab.isVisible())
        self.assertFalse(a.ota_tab.isVisible())
        self.assertFalse(a.route.isVisible())
        self.assertIn("CRC32", a.state.toolTip())
        self.assertIsNone(p.manifest)
        self.assertTrue(a.hash_tab.isEnabled())
        self.clean()
