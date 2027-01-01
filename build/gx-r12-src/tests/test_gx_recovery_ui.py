"""Qt paths for recovery. Every query and transfer is intercepted by the same test-only peer."""
import sys
import time
from unittest import skipUnless
from unittest.mock import patch

from PyQt6.QtCore import QMimeData, QPoint, QPointF, QSettings, QUrl, Qt
from PyQt6.QtGui import QDragEnterEvent, QDropEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QDialog, QMainWindow, QStackedWidget

from pro_ui import setup_theme
from pro3 import graphics, recovery as rc, recovery_flash as flash, recovery_io as transport, recovery_zip as archive
from pro3.adb_ui import AdbPage
from pro3.records import Journal
from pro3.recovery_review import Review
from pro3.recovery_ui import INDEX
from test_gx_recovery import Fixtures, REC, OTHER, DROID, SIDE, META, make_zip


@skipUnless(sys.platform == "win32", "Windows desktop")
class RecoveryDesktop(Fixtures):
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
        w.stacked_widget = QStackedWidget()
        w.setCentralWidget(w.stacked_widget)
        w.journal = Journal(path=self.root / "events.json", settings=QSettings(
            str(self.root / "workspace.ini"), QSettings.Format.IniFormat))
        w.available = lambda: not self.page.busy
        self.page = w.adb_page = AdbPage(w)
        w.stacked_widget.addWidget(self.page)
        self.r = self.page.recovery
        self.page.open_tool(INDEX)
        w.resize(870, 540)
        w.show()
        self.app.processEvents()
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.close)

    def idle(self, predicate=None):
        deadline = time.monotonic() + 6
        if predicate is None:
            predicate = lambda: not self.page.busy
        while not predicate() and time.monotonic() < deadline:
            QTest.qWait(8)
        self.app.processEvents()
        self.assertTrue(predicate(), self.page.state.toolTip())

    def select(self, device=REC, mode=flash.INSTALL):
        self.phone.device = device
        self.page.set_devices((device,), True)
        self.r.mode.setCurrentIndex(self.r.mode.findData(mode))
        self.r.add_files([self.file])
        self.assertTrue(self.page.busy)
        self.assertFalse(self.r.start.isEnabled())
        self.assertFalse(self.page.select.isEnabled())
        self.assertFalse(any(tab.isEnabled() for tab in self.page.tabs))
        self.idle()
        self.assertEqual(self.r.selected(), self.package)
        self.assertTrue(self.r.start.isEnabled())

    def test_autoroute_and_modes(self):
        p, r = self.page, self.r
        p.open_tool(0)
        p.search.click()
        self.idle()
        self.assertIs(p.tools.currentWidget(), r)
        self.assertTrue(p.detect.isVisible())
        self.assertTrue(r.quick["log"].isEnabled())
        self.assertFalse(p.read.isEnabled())
        self.assertEqual(r._next()[0], "twrp sideload")
        p.detect.click()
        self.idle()
        self.assertIn("OrangeFox R11", r.log.toPlainText())
        self.assertIn("87 %", p.state.toolTip())
        p.set_devices((DROID,))
        self.assertFalse(r.quick["log"].isEnabled())
        self.assertEqual(r._next()[0], "reboot sideload")
        r.mode.setCurrentIndex(r.mode.findData(flash.COPY))
        self.assertEqual(r._next()[0], "reboot recovery")
        p.set_devices((SIDE,))
        self.assertEqual(r.method(), flash.SIDE)
        self.assertFalse(r.mode.isEnabled())
        self.assertFalse(r.folder_row.isVisible())
        self.assertFalse(r.quick["reboot"].isEnabled())
        self.assertFalse(r.start.isEnabled())
        r.run("log")
        self.assertIn("Sideload", p.state.toolTip())
        self.assertFalse(self.phone.changes)

    def test_two_devices_no_default_and_clear_console_on_switch(self):
        p, r = self.page, self.r
        p.set_devices((REC, OTHER), True)
        self.assertIsNone(p.current())
        self.assertFalse(r.start.isEnabled())
        p.select.setCurrentIndex(1)
        r.edit.setText("log")
        QTest.keyClick(r.edit, Qt.Key.Key_Return)
        self.idle()
        self.assertIn("simulated", r.log.toPlainText())
        QTest.keyClick(r.edit, Qt.Key.Key_Up)
        self.assertEqual(r.edit.text(), "log")
        p.select.setCurrentIndex(2)
        self.assertFalse(r.edit.history)
        self.assertFalse(r.edit.text())
        self.assertTrue(r.log.document().isEmpty())
        self.assertFalse(self.phone.changes)

    def test_files_drop_duplicates_bad_replacement_and_removal(self):
        r = self.r
        self.page.set_devices((SIDE,))
        other = make_zip(self.root / "addon-2.zip")
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(x)) for x in (self.file, other)])
        args = (Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        drag = QDragEnterEvent(QPoint(2, 2), *args)
        r.dragEnterEvent(drag)
        self.assertTrue(drag.isAccepted())
        drop = QDropEvent(QPointF(2, 2), *args)
        r.dropEvent(drop)
        self.idle()
        self.assertEqual(r.files.count(), 2)
        self.assertEqual(r.selected(), self.package)
        self.assertTrue(r.copy_hash.isEnabled())
        r.add_files([other])
        self.idle()
        self.assertEqual(r.files.count(), 2)
        self.assertEqual(r.selected().path, other)
        r.add_files([self.root / "missing.zip"])
        self.idle()
        self.assertIn("missing.zip", r.log.toPlainText())
        self.assertIsNone(r.selected())
        self.assertFalse(r.start.isEnabled())
        r.files.setCurrentRow(0)
        r.remove.click()
        self.assertTrue(self.file.is_file())
        self.assertEqual(r.files.count(), 1)
        self.assertFalse(self.phone.commands)

    def test_read_only_file_and_unavailable_cli(self):
        self.phone.cli = ""
        self.page.set_devices((REC,))
        self.page.detect.click()
        self.idle()
        r = self.r
        self.assertFalse(r.start.isEnabled())
        self.assertIn("Включите ADB Sideload", r.hint.text())
        r.add_files([make_zip(self.file, None, False, [("hello", b"non-installable")])])
        self.idle()
        r.mode.setCurrentIndex(r.mode.findData(flash.INSTALL))
        self.assertFalse(r.start.isEnabled())
        self.assertIn("Установщик", r.hint.text())
        r.mode.setCurrentIndex(r.mode.findData(flash.COPY))
        self.assertTrue(r.start.isEnabled())
        self.assertTrue(r.folder_row.isVisible())
        self.assertFalse(self.phone.changes)

    def test_review_wipe_checksum_and_default_cancel(self):
        package = archive.inspect(make_zip(self.file, META + "ota-wipe=yes"))
        plan = self.plan(flash.SIDE, package)
        dialog = Review(self.r, plan)
        self.addCleanup(dialog.deleteLater)
        self.assertTrue(dialog.cancel.isDefault())
        self.assertFalse(dialog.accept_action.isEnabled())
        dialog.agree.setChecked(True)
        self.assertFalse(dialog.accept_action.isEnabled())
        dialog.wipe.setChecked(True)
        self.assertTrue(dialog.accept_action.isEnabled())
        dialog.expected.setText("0"*64)
        self.assertFalse(dialog.accept_action.isEnabled())
        dialog.accept()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
        dialog.expected.setText(package.sha256.upper())
        self.assertTrue(dialog.accept_action.isEnabled())
        dialog.accept_action.click()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertFalse(self.phone.changes)

    def test_cancel_review_or_stale_controls_prevent_transfer(self):
        self.select()
        with patch.object(Review, "exec", return_value=QDialog.DialogCode.Rejected) as ask:
            self.r.start.click()
            self.idle()
            ask.assert_called_once()
        self.assertIn("отменена", self.r.log.toPlainText())
        self.assertTrue(self.r.start.isEnabled())

        def alternate():
            self.r.folder.setCurrentIndex(1)
            return QDialog.DialogCode.Accepted

        with patch.object(Review, "exec", side_effect=alternate):
            self.r.start.click()
            self.idle()
        self.assertFalse(self.phone.changes)
        self.assertTrue(self.page.select.isEnabled())

    def test_twrp_one_click_only_installs_one_and_keeps_journal_private(self):
        self.select()
        r = self.r
        r.add_files([make_zip(self.root/"second.zip")])
        self.idle()
        r.files.setCurrentRow(0)
        with patch.object(Review, "exec", return_value=QDialog.DialogCode.Accepted) as ask:
            r.start.click()
            r.start_action()
            self.page.open_tool(0)
            self.assertIs(self.page.tools.currentWidget(), r)
            self.idle()
            ask.assert_called_once()
        self.assertEqual(self.phone.changes[-1][:3], ("shell", "twrp", "install"))
        self.assertEqual(self.phone.changes[1][2], str(self.file))
        self.assertEqual(len(self.phone.changes), 3)
        self.assertIsNone(r.control)
        self.assertEqual(r.files.itemWidget(r.files.item(0)).mark.text(), "TWRP")
        self.assertEqual(r.files.itemWidget(r.files.item(1)).mark.text(), "")
        journal = self.owner.journal.path.read_text("utf8")
        self.assertIn(flash.INSTALL, journal)
        for private in (self.file.name, self.file.stem, REC.serial, self.package.sha256):
            self.assertNotIn(private, journal)

    def test_sideload_success_clears_stale_target(self):
        self.select(SIDE, flash.SIDE)
        with patch.object(Review, "exec", return_value=QDialog.DialogCode.Accepted):
            self.r.start.click()
            self.idle()
        self.assertIsNone(self.page.current())
        self.assertFalse(self.r.start.isEnabled())
        self.assertIn("ZIP передан", self.r.log.toPlainText())
        self.assertEqual(self.phone.changes, [("sideload", str(self.package.path))])

    def test_transition_requires_review_and_unblocks_stop_wait(self):
        p, r = self.page, self.r
        p.set_devices((REC,))
        with patch("pro3.recovery_ui.notice", return_value=False):
            r.start.click()
        self.assertFalse(self.phone.commands)
        with patch("pro3.recovery_ui.notice", return_value=True):
            r.start.click()
            self.idle(p.stop.isVisible)
            self.assertEqual(p.stop.text().strip(), "Не ждать")
            p.stop.click()
            self.idle()
        self.assertIsNone(p.current())
        self.assertEqual(self.phone.changes, [rc.TWRP_SIDE])
        self.assertIn("Ожидание остановлено", r.log.toPlainText())
        self.assertEqual(p.stop.text().strip(), "Остановить")

    def test_cancel_in_progress_requires_second_confirmation(self):
        r = self.r
        r.control = control = transport.Transfer()
        control.arm()
        self.page.begin("Mock test")
        with patch("pro3.recovery_ui.notice", return_value=False):
            self.page.stop.click()
        control.check()
        with patch("pro3.recovery_ui.notice", return_value=True):
            self.page.stop.click()
        with self.assertRaises(transport.Uncertain):
            control.check()
        r.control = None
        self.page.finish()
