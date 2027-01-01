"""Read-only ZIP64 analysis and UI. Inert local fixtures, never a real ROM or device."""
import hashlib
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch, Mock
import warnings
import zipfile

from PyQt6.QtCore import QSettings, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMainWindow

from pro_ui import setup_theme
from pro3 import graphics, inspect_file, recovery_zip, zip_index as zi
from pro3.analyzer import Analyzer
from pro3.records import Journal
from pro3.zip_browser import TextPreview


class Fixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.file = self.root / "Тест ПО.zip"
        self.entries = [
            ("META-INF/com/android/metadata", b"pre-device=demo\n"),
            ("payload.bin", b"CrAU" + bytes(480)),
            ("дополнения/образ.img", b"test"),
            ("дополнения/Текст.txt", "Пример".encode()),
            ("empty/", b""),
        ]
        self.write()

    def write(self, extras=()):
        with warnings.catch_warnings(), zipfile.ZipFile(self.file, "w", compression=zipfile.ZIP_DEFLATED) as z:
            warnings.simplefilter("ignore", UserWarning)
            for name, data in (*self.entries, *extras):
                z.writestr(name, data)
            z.comment = b"sample"


class ZipDirectory(Fixture):
    def test_read_before_hash_never_expands_content(self):
        progress = []
        with patch.object(zipfile.ZipFile, "open", side_effect=AssertionError("inflated a member")):
            result = inspect_file.analyze(self.file, lambda n, t: progress.append(n),
                                          on_directory=lambda d, identity: progress.append("index"))
        self.assertEqual(progress.index("index"), len(progress)-2)
        self.assertEqual(progress[-1], result.identity[2])
        self.assertEqual(result.sha, hashlib.sha256(self.file.read_bytes()).hexdigest())
        self.assertEqual(result.route, 5)
        self.assertEqual(result.kind, "ZIP")
        index = result.directory
        self.assertEqual(len(index.members), 4)
        self.assertEqual(len(index.children), 6)
        self.assertFalse(index.children["empty/"])
        self.assertEqual(index.size, sum(len(data) for _, data in self.entries))
        self.assertEqual(index.children[""][0].size, len(self.entries[0][1]))
        self.assertIn("дополнения/образ.img", index.listing())
        self.assertEqual(len(list(self.root.iterdir())), 1)

    def test_zip64_and_recovery_share_bounds(self):
        # Exercise genuine ZIP64 EOCD, locator and per-entry fields without a 4GB fixture.
        with patch.object(zipfile, "ZIP64_LIMIT", 40):
            self.write()
        result = inspect_file.analyze(self.file)
        self.assertEqual(result.kind, "ZIP64")
        self.assertTrue(result.directory.zip64)
        self.assertEqual(result.directory.members[1].size, 484)
        pack = recovery_zip.inspect(self.file)
        self.assertEqual(result.sha, pack.sha256)
        self.assertEqual(pack.targets, ("demo",))

    def test_count_overflow_limit_and_multidisk(self):
        original = self.file.read_bytes()
        for bad in (original[:-1], original + b"bad", original.replace(b"PK\x01\x02", b"PKxy", 1),
                    original.replace(b"PK\x05\x06\x00\x00", b"PK\x05\x06\x01\x00")):
            self.file.write_bytes(bad)
            result = inspect_file.analyze(self.file)
            self.assertIsNone(result.directory)
            self.assertIsNone(result.route)
            self.assertEqual(result.sha, hashlib.sha256(bad).hexdigest())
        self.file.write_bytes(original)
        with self.file.open("rb") as f, self.assertRaises(ValueError):
            zi.bounds(f, len(original), max_files=2)
        with self.file.open("rb") as f, self.assertRaises(ValueError):
            zi.bounds(f, len(original), max_directory=12)

    def test_duplicate_and_unsafe_names_are_unusable(self):
        self.write([("../demo.txt", b"nothing"), ("bad\nline.txt", b"test"), self.entries[0]])
        result = inspect_file.analyze(self.file)
        self.assertEqual(result.directory.warnings, 3)
        self.assertIsNone(result.route)
        self.assertEqual(len(result.directory.listing().splitlines()), 7)
        for e in result.directory.members[-3:]:
            self.assertFalse(e.can_read)
            with self.assertRaises(ValueError):
                zi.preview(self.file, result.identity, e)
        self.assertEqual(list(self.root.iterdir()), [self.file])
        with self.assertRaises(ValueError):
            recovery_zip.inspect(self.file)

    def test_preview_text_only_and_stale_identity(self):
        self.write([("image.txt", b"\x00demo"), ("too-long.txt", bytes(zi.MAX_TEXT+1)),
                    ("instructions.txt", "<b>Text</b>".encode("utf-16"))])
        result = inspect_file.analyze(self.file)
        entries = result.directory.members

        def show(i):
            return zi.preview(result.path, result.identity, entries[i])

        self.assertEqual(show(0), "pre-device=demo\n")
        self.assertEqual(show(3), "Пример")
        self.assertEqual(show(6), "<b>Text</b>")
        for pos in (1, 2, 4, 5):
            with self.assertRaises(ValueError):
                show(pos)
        self.file.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "изменился"):
            show(0)

    def test_empty_zip_and_plain_file(self):
        with zipfile.ZipFile(self.file, "w"):
            pass
        result = inspect_file.analyze(self.file)
        self.assertFalse(result.directory.members)
        self.assertIsNone(result.route)
        with self.assertRaises(ValueError):
            recovery_zip.inspect(self.file)
        self.file.write_bytes(b"not a zip")
        self.assertIsNone(inspect_file.analyze(self.file).directory)

    def test_cancellation_after_indexing(self):
        from pro3.work import Interrupted
        def abort(*_):
            raise Interrupted
        with self.assertRaises(Interrupted):
            inspect_file.analyze(self.file, on_directory=abort)


class ArchiveDesktop(Fixture):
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
        self.b = self.a.browser
        w.setCentralWidget(self.a)
        w.resize(880, 524)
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

    def test_index_shown_while_hashing_and_filter_kept_on_success(self):
        pause = threading.Event()
        real = inspect_file.analyze

        def delayed(*args, on_directory, **kwargs):
            def intercept(*data):
                on_directory(*data)
                pause.wait(timeout=4)
            return real(*args, on_directory=intercept, **kwargs)

        with patch("pro3.analyzer.analyze", side_effect=delayed):
            self.a.open(self.file)
            try:
                self.idle(lambda: self.b.isVisible())
                self.assertTrue(self.a.busy)
                self.assertFalse(self.a.route.isVisible())
                self.assertFalse(self.b.save.isEnabled())
                self.b.query.setText("ОБРАЗ")
                self.idle(lambda: self.b.model.rowCount() == 1)
            finally:
                pause.set()
            self.idle()
        self.assertTrue(self.b.save.isEnabled())
        self.assertEqual(self.b.model.rowCount(), 1)
        self.assertEqual(self.b.model.index(0, 0).data(), "дополнения/образ.img")
        self.b.query.setText("missing")
        self.idle(self.b.empty.isVisible)
        self.b.up.click()
        self.assertEqual(self.b.model.rowCount(), 4)

    def test_table_enter_back_sort_text_and_hash_navigation(self):
        a,b = self.a, self.b
        a.open(self.file)
        self.idle()
        self.assertTrue(b.isVisible())
        self.assertTrue(a.files_tab.isVisible())
        self.assertFalse(a.hashes[0].isVisible())
        self.assertTrue(a.route.isEnabled())
        i = next(i for i, row in enumerate(b.model.rows) if row.name == "META-INF")
        b.table.setCurrentIndex(b.model.index(i, 0))
        QTest.keyClick(b.table, Qt.Key.Key_Return)
        self.assertEqual(b.folder, "META-INF/")
        QTest.keyClick(b.table, Qt.Key.Key_Backspace)
        self.assertEqual(b.folder, "")
        self.assertEqual(b.current().name, "META-INF")
        b.table.sortByColumn(1, Qt.SortOrder.DescendingOrder)
        self.assertEqual(b.model.rows[-1].path, "payload.bin")
        self.assertTrue(b.model.rows[0].folder)
        b.navigate("META-INF/com/android/")
        b.table.setCurrentIndex(b.model.index(0, 0))
        self.assertTrue(b.open.isEnabled())
        preview = TextPreview(b, self.file, a.result.identity, b.current())
        self.addCleanup(preview.deleteLater)
        self.idle(preview.copy.isEnabled)
        self.assertEqual(preview.text.toPlainText(), "pre-device=demo\n")
        self.assertTrue(preview.text.isReadOnly())
        a.hash_tab.click()
        self.assertTrue(a.hashes[0].isVisible())
        a.expected.setText("0"*64)
        a.files_tab.click()
        self.assertFalse(a.route.isEnabled())
        a.expected.setText(a.result.sha)
        a.route.click()
        self.owner.dispatch_file.assert_called_once_with(self.file, 5)
        self.assertEqual(b.folder, "META-INF/com/android/")

    def test_full_export_and_invalidation(self):
        self.a.open(self.file)
        self.idle()
        self.b.query.setText("payload")
        self.b.refresh()
        report = self.root/"list.txt"
        with patch("pro3.analyzer.QFileDialog.getSaveFileName", return_value=(str(report), "")):
            self.b.save.click()
        text = report.read_text("utf-8-sig")
        self.assertIn("дополнения/образ.img", text)
        self.assertIn("payload.bin", text)
        self.assertNotIn(str(self.root), text)
        self.file.unlink()
        self.assertFalse(self.a.verify_current())
        self.assertIsNone(self.b.directory)
        self.assertFalse(self.a.files_tab.isVisible())
        self.assertTrue(self.a.hashes[0].isVisible())
        self.assertFalse(self.a.hashes[0].text())

    def test_failed_or_nonzip_drops_old_list(self):
        self.a.open(self.file)
        self.idle()
        self.file.write_bytes(b"PK\x03\x04invalid")
        self.a.open(self.file)
        self.idle()
        self.assertFalse(self.a.files_tab.isVisible())
        self.assertFalse(self.a.route.isEnabled())
        self.assertTrue(self.a.hashes[0].text())
        self.assertIn("недоступен", self.a.state.toolTip())
        self.a.open(self.root / "absent")
        self.idle()
        self.assertFalse(self.a.files_tab.isVisible())
        self.assertIsNone(self.b.directory)
        self.assertIsNone(self.a.result)
