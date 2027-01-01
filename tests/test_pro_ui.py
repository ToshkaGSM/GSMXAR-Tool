"""Offscreen desktop tests. No USB polling, driver installs or device commands."""
import sys
import unittest
from unittest.mock import patch

from PyQt6.QtCore import Qt, QProcess
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from pro_ui import setup_theme


@unittest.skipUnless(sys.platform == "win32", "Windows Pro GUI")
class ProTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import mtk_pro_tool as pro
        cls.pro = pro
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        setup_theme(cls.app)

    def setUp(self):
        for obj, name, value in [
            (self.pro.MTKToolWindow, "poll_com_ports", None),
            (self.pro.MTKToolWindow, "is_usbdk_installed", True),
            (self.pro.MTKToolWindow, "is_libusb_installed", True),
            (self.pro, "usbdk_service_running", True),
        ]:
            mock = patch.object(obj, name, return_value=value)
            mock.start()
            self.addCleanup(mock.stop)
        self.w = self.pro.MTKToolWindow(offline=True)
        self.assertEqual(self.w.stacked_widget.currentIndex(), 4)
        self.w.switch_mode(0)
        self.w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        self.w.show()
        self.w.resize(1000, 640)
        self.app.processEvents()
        self.addCleanup(self.w.deleteLater)
        self.addCleanup(self.w.close)

    def test_scrolling_and_navigation(self):
        w = self.w
        self.assertTrue(w.btn_run.isEnabled())
        self.assertFalse(w.driver_actions.isVisible())
        w.drivers.click()
        self.assertTrue(w.driver_actions.isVisible())
        w.combo_op.setCurrentIndex(1)
        w.chk_chain.setChecked(True)
        self.assertTrue(w.chain_selectors_widget.isVisible())
        w.left_scroll.verticalScrollBar().setValue(1000)
        self.assertTrue(w.btn_run.isVisibleTo(w))
        self.assertFalse(w.left_scroll.isAncestorOf(w.btn_run))
        w.combo_op.setCurrentIndex(0)
        self.assertFalse(w.part_row_widget.isVisible())
        w.tabs[2].click()
        w.spft_page.btn_sub_health.click()
        self.assertEqual(w.spft_page.sub_stack.currentIndex(), 1)
        w.spft_page.btn_sub_flash.click()
        self.assertEqual(w.spft_page.sub_stack.currentIndex(), 0)
        with patch.object(w.fb_page, "check_device") as scan:
            w.tabs[1].click()
            scan.assert_called_once_with(manual=False)
        self.assertEqual(w.stacked_widget.currentIndex(), 1)
        w.tabs[0].click()
        self.assertEqual(w.stacked_widget.currentIndex(), 0)
        self.assertLessEqual(w.width(), 1000)
        self.assertLessEqual(w.height(), 640)

    def test_log_and_missing_drivers(self):
        w = self.w
        self.assertTrue(w.txt_log.empty.isVisible())
        w.log("test")
        self.assertFalse(w.txt_log.empty.isVisible())
        w.clear_log_and_soc()
        self.assertTrue(w.txt_log.empty.isVisible())
        with patch.object(w, "is_libusb_installed", return_value=False):
            w.run_full_diagnostics()
        self.assertFalse(w.btn_run.isEnabled())
        self.assertTrue(w.driver_actions.isVisible())
        self.assertIn("LibUSB", w.readiness.text())

    def test_async_detection_without_hardware(self):
        fb = self.w.fb_page
        outputs = iter(["SAMPLE_SERIAL fastboot", "current-slot: b", "unlocked: no", "is-userspace: no"])
        start_process = QProcess.start

        def run_fixture(process, *_):
            start_process(process, sys.executable, ["-c", f"print({next(outputs)!r})"])

        with patch.object(QProcess, "start", run_fixture):
            self.w.tabs[1].click()
            self.assertIsNotNone(fb._probe)
            for _ in range(150):
                if not fb._probe:
                    break
                QTest.qWait(20)
            self.assertIsNone(fb._probe)
            self.assertTrue(fb.btn_check_dev.isEnabled())
            self.assertEqual(fb.card_device.value.text(), "SAMPLE_SERIAL")
            self.assertEqual(fb.card_mode.value.text(), "Bootloader")
            self.assertEqual(fb.card_lock.value.text(), "Заблокирован")
