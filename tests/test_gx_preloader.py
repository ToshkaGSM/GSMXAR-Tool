"""Offline MediaTek memory profiles. No USB polling, no session and no flash writes."""
import hashlib
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMainWindow

from pro_ui import setup_theme
from pro3 import firmware, graphics, preloaders as library, stock
from pro3.preloader_ui import ProfileDialog, PreloaderPicker


def sample():
    return next(row for row in library.profiles() if row.code == "dandelion" and row.title == "Redmi 9A Global")


def spec(row):
    return dict(action="service", op="layout", speed="auto", emi_profile=row.uid, emi_sha=row.digest, emi="")


def mock_image(emi, offset=0, padded=False):
    data = bytearray(256)
    data[:17] = library.GFH+b"FILE_INFO"
    data.extend(emi)
    data.extend(struct.pack("<I", len(emi)))
    if padded:
        data.extend(bytes(2048))
    data.extend(bytes(32))
    struct.pack_into("<4I", data, 32, len(data), 0x100000, 256, 32)
    return (b"EMMC_BOOT\0".ljust(offset, b"\0") if offset else b"") + data


class Tables(unittest.TestCase):
    def test_pinned_pack_and_crosscheck_all_tables(self):
        rows = library.profiles()
        self.assertGreater(len(rows), 900)
        self.assertEqual(len({r.uid for r in rows}), len(rows))
        self.assertGreater(len({r.digest for r in rows}), 700)
        from mtkclient.Library.DA.daconfig import DAconfig
        from mtkclient.config.brom_config import DAmodes
        fake = SimpleNamespace(config=SimpleNamespace(chipconfig=SimpleNamespace(damode=DAmodes.XFLASH)))
        for row in rows:
            self.assertTrue(row.title and row.code and row.project and row.names)
            self.assertFalse(any("patch" in n.lower() for n in row.names))
            self.assertTrue(row.build if row.stock else row.variant)
            if row.limitation:
                with self.assertRaisesRegex(ValueError, "XFlash"):
                    stock.validate_files(spec(row))
                raw = library._load()[1][row.digest]
            else:
                raw = library.selected(spec(row))
            self.assertEqual(library.table_info(raw), (row.project, row.version, row.count))
            self.assertEqual(hashlib.sha256(raw).hexdigest(), row.digest)
            self.assertNotIn(library.GFH, raw)
            self.assertEqual(DAconfig.m_extract_emi(fake, raw), (row.version, raw))

    def test_altered_pack_unknown_entry_and_forged_hash(self):
        raw = (library.resources()/library.PACK_NAME).read_bytes()
        for data in (raw[:-1], raw + b"bad", b""):
            with self.assertRaises(ValueError):
                library.decode(data)
        for override in (dict(emi_profile="from-server"), dict(emi_profile=[]),
                         dict(emi_sha=None), dict(emi_sha="0"*64), dict(emi="manual.bin"),
                         dict(action="flash"), dict(action="wipe"), dict(boot_confirm=True),
                         dict(scatter="any.txt")):
            with self.assertRaises(ValueError):
                stock.validate_files({**spec(sample()), **override})

    def test_not_a_boot_replacement(self):
        row = sample()
        with self.assertRaises(ValueError):
            firmware.inspect_preloader(library.selected(spec(row)))
        with self.assertRaises(ValueError):
            firmware.boot_replacement(b"", library.selected(spec(row)))
        with patch("pro3.stock.read_scatter",side_effect=AssertionError("unexpected scatter")):
            with self.assertRaises(ValueError):
                stock.validate_inputs({**spec(row),"action":"flash"})

    def test_standalone_table_and_wrappers_immutable(self):
        data = library.selected(spec(sample()))
        for offset in (0, 2048):
            for padded in (True, False):
                raw = mock_image(data, offset, padded)
                self.assertEqual(library.table_bytes(raw), data)
                with self.assertRaises(ValueError):
                    library.table_bytes(raw[:-1])
        for junk in (b"", data[:-1], data[:115], b"abc"+data,
                     data[:108]+bytes(4)+data[112:], data.replace(b"MTK_BIN", b"BAD_BIN")):
            with self.assertRaises(ValueError):
                library.table_bytes(junk)

    def test_user_image_and_tamper(self):
        data = library.selected(spec(sample()))
        with tempfile.TemporaryDirectory() as work:
            p = Path(work)/"preloader.img"
            p.write_bytes(mock_image(data, 2048))
            job = dict(action="service", speed="auto", emi=str(p), emi_sha=stock.identity(p,4<<20))
            stock.validate_files(job)
            self.assertEqual(stock.service_table(job), data)
            p.write_bytes(data)
            with self.assertRaises(ValueError):
                stock.service_table(job)
            with self.assertRaises(ValueError):
                stock.validate_files(job)

    def test_platform_mismatch(self):
        row = sample()
        self.assertEqual(row.chip, "MT6765")
        library.verify_platform(row, {"MT6765","MT8768T"})
        with self.assertRaises(ValueError):
            library.verify_platform(row, {"MT6781"})

    def test_mock_transport_uses_selected_memory_no_boot_path_and_oem_gates(self):
        from mtkclient.config.brom_config import DAmodes
        job = spec(sample())
        data = library.selected(job)
        def run(chip="MT6765", security=None, mode=DAmodes.XFLASH, good=True):
            cfg = SimpleNamespace(chipconfig=SimpleNamespace(name=chip), hwcode=1,
                                  target_config=security or {}, is_brom=True)
            mtk = Mock()
            mtk.preloader.init.return_value = True
            loader = mtk.daloader
            self.loader = loader
            loader.daconfig.loader = "agent.bin"
            loader.daconfig.storage.flashtype = "emmc"
            loader.daconfig.emi = data if good else None
            loader.flashmode = mode
            loader.da.upload_da.return_value = True
            with patch("mtkclient.config.mtk_config.MtkConfig", return_value=cfg), \
                 patch("mtkclient.Library.mtk_class.Mtk", return_value=mtk), \
                 patch("pro3.stock.check_cancelled"), patch("pro3.stock.output"), \
                 patch("pro3.stock.Device") as dev:
                stock.connect(None, job)
                self.assertIsNone(cfg.preloader_filename)
                self.assertEqual(data, cfg.preloader)
                loader.daconfig.extract_emi.assert_called_once_with(data)
                dev.assert_called_once_with(mtk, "auto", True)
                loader.writeflash.assert_not_called()
        run()
        for opts in (dict(chip="MT6768"),dict(security={"sla":True}),dict(security={"daa":True}),
                     dict(mode=DAmodes.XML),dict(good=False)):
            with self.assertRaises(ValueError):
                run(**opts)
            self.loader.da.upload_da.assert_not_called()


class Picker(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["Tests"])
        cls.app.setQuitOnLastWindowClosed(False)
        setup_theme(cls.app)
        graphics.set_motion(False, persist=False)

    def setUp(self):
        w = self.host = QMainWindow()
        w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        self.picker = PreloaderPicker(w)
        w.setCentralWidget(self.picker)
        w.show()
        self.app.processEvents()
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.close)

    def test_search_filter_enter_and_cancel(self):
        p = self.picker
        p.showPopup()
        self.app.processEvents()
        d = p.dialog
        self.assertFalse(d.choose.isEnabled())
        d.search.setText("xiaomi redmi9a dandelion global")
        self.assertTrue(d.model.rows)
        self.assertTrue(all(p.title.endswith(" Global") for p in d.model.rows))
        d.search.setText("Редми 9А Россия")
        self.assertTrue(d.model.rows)
        self.assertEqual({p.title for p in d.model.rows}, {"Redmi 9A Russia"})
        d.search.setText("Redmi 9A Global")
        self.assertEqual({p.title for p in d.model.rows}, {"Redmi 9A Global"})
        self.assertFalse(d.choose.isEnabled())
        d.search.setText("definitely not present")
        self.assertFalse(d.model.rows)
        d.search.setText("9A dandelion Global")
        d.source.setCurrentIndex(1)
        d.brand.setCurrentIndex(d.brand.findData("Redmi"))
        self.assertIn(sample(), d.model.rows)
        d.table.setCurrentIndex(d.model.index(d.model.rows.index(sample()), 0))
        self.assertIn("MT6765", d.project.toolTip())
        self.assertTrue(d.choose.isEnabled())
        d.choose.click()
        self.app.processEvents()
        self.assertIsNone(p.dialog)
        self.assertIs(p.profile, sample())
        self.assertEqual(p.currentText(), sample().title)
        self.assertEqual(p.currentData(), sample().uid)
        QTest.keyClick(p, Qt.Key.Key_Down)
        self.app.processEvents()
        d = p.dialog
        self.assertEqual(d.current(), sample())
        d.search.setText("Infinix")
        QTest.keyClick(d.search, Qt.Key.Key_Escape)
        self.app.processEvents()
        self.assertIsNone(p.dialog)
        self.assertEqual(p.profile, sample())
        p.select()
        self.assertEqual(p.currentIndex(), -1)

    def test_manual_choice_and_reselect(self):
        p = self.picker
        p.select(sample())
        manual = Mock()
        p.manualRequested.connect(manual)
        p.showPopup()
        p.dialog.file.click()
        self.app.processEvents()
        manual.assert_called_once()
        p.select(path=Path("preloader_test.img"))
        self.assertEqual(p.currentText(), "preloader_test.img")
        self.assertIsNone(p.profile)
        p.showPopup()
        d = p.dialog
        d.search.setText("fleur")
        d.first()
        self.assertTrue(d.current())
        d.accept()
        self.assertIsNotNone(p.profile)
        self.assertIn("fleur", p.profile.search)

    def test_reference_only_entry_cannot_be_activated(self):
        p = self.picker
        p.showPopup()
        d = p.dialog
        n = next(i for i, row in enumerate(d.model.rows) if row.limitation)
        d.table.setCurrentIndex(d.model.index(n, 0))
        self.assertFalse(d.choose.isEnabled())
        self.assertIn("XFlash", d.project.toolTip())
        d.accept()
        self.assertIs(p.dialog, d)
        d.reject()
        self.assertIsNone(p.profile)
