"""Integrated 1.3 desktop interactions. All transports and installers replaced with doubles."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PyQt6.QtCore import QSettings, Qt, QProcess
from PyQt6.QtWidgets import QApplication
from PyQt6.QtTest import QTest

import mtk_pro_tool as ui
from pro_ui import setup_theme
from pro3 import brom, graphics
from pro3.device_ui import options
from pro3.records import Journal
from pro3.shell import Palette
from test_gx_bootloader import Phone


class UI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["Tests"])
        cls.app.setQuitOnLastWindowClosed(False)
        setup_theme(cls.app)
        graphics.set_motion(False, persist=False)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.journal = Journal(path=self.root / "events.json", settings=QSettings(
            str(self.root / "settings.ini"), QSettings.Format.IniFormat))
        for obj, attr, result in [(ui.MTKToolWindow, "poll_com_ports", None),
                                  (ui.MTKToolWindow, "is_usbdk_installed", True),
                                  (ui.MTKToolWindow, "is_libusb_installed", True),
                                  (ui, "usbdk_service_running", True),
                                  (ui.FastbootCenterWidget, "check_device", None),
                                  (brom, "cached", False), (brom, "staged", False)]:
            p = patch.object(obj, attr, return_value=result)
            p.start()
            self.addCleanup(p.stop)
        self.phone = Phone()
        for p in (patch("pro3.records.Journal", return_value=self.journal),
                  patch.object(QProcess, "start", side_effect=AssertionError("real QProcess")),
                  patch("pro3.drivers._install_inf", side_effect=AssertionError("real installer")),
                  patch("pro3.diagnostics._invoke", side_effect=AssertionError("real ADB")),
                  patch("pro3.bootloader._transport", return_value=self.phone),
                  patch("pro3.brom.fetch", side_effect=AssertionError("external network"))):
            p.start()
            self.addCleanup(p.stop)
        self.w = ui.MTKToolWindow(offline=True)
        self.w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        self.w.resize(980, 600)
        self.w.show()
        self.w.switch_mode(0)
        self.app.processEvents()
        self.addCleanup(self.w.deleteLater)
        self.addCleanup(self.close_dialogs)
        orig = self.w.show_device_dialog

        def hidden(dialog):
            dialog.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
            orig(dialog)
        self.w.show_device_dialog = hidden

    def close_dialogs(self):
        d = getattr(self.w, "device_dialog", None)
        if d:
            self.idle(d)
            if getattr(d, "operation", None):
                d.back()
            d.reject()
        if self.w.available():
            self.w.close()

    def idle(self, widget):
        for _ in range(500):
            self.app.processEvents()
            if not widget.busy:
                break
            QTest.qWait(8)
        self.assertFalse(widget.busy)

    def test_equal_79_profiles_and_independent_choices(self):
        a, b = self.w.mtk_agents, self.w.spft_page
        def data(picker):
            return [picker.itemData(i) for i in range(picker.count())]
        self.assertEqual(data(a.agent), data(b.agent))
        self.assertEqual(a.agent.currentData(), "auto")
        self.assertEqual(len([v for v in data(a.agent) if isinstance(v, dict)]), 79)
        self.assertEqual(data(a.agent)[-2:], ["manual", "universal"])
        a.agent.popup.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        a.agent.showPopup()
        a.agent.query.setText("dandelion")
        self.assertEqual(a.agent.results.count(), 1)
        QTest.keyClick(a.agent.query, Qt.Key.Key_Return)
        self.assertEqual(a.agent.currentData()["id"], "redmi-9a")
        self.assertEqual(b.agent.currentData(), "auto")
        a.detected("MT6768/MT6769", "0x707")
        self.assertEqual(a.agent.currentData()["id"], "redmi-9a")
        self.assertEqual(a.suggestion.profile["id"], "mt6768")
        self.assertIn("Ручной выбор сохранён", self.w.txt_log.toPlainText())
        b.models = [p for p in b.models if p["id"] != "redmi-9a"]
        b._list()
        self.assertEqual(a.agent.currentData(), "missing")
        with patch("pro3.agent_ui.notice") as issue:
            self.assertIsNone(a.selection())
            issue.assert_called_once()

    def test_refresh_from_mtk_while_inspecting_scatter_unblocks_both_lists(self):
        w = self.w
        a, b = w.mtk_agents, w.spft_page
        b.session = object()
        with patch("pro3.mtk_ui.Task") as task:
            a.fetch_profiles()
            self.assertTrue(a.busy_catalog and b.busy_catalog)
            self.assertFalse(a.update_catalog.isEnabled())
            b.busy = True
            try:
                task.call_args.args[2](b.models[:3])
                task.call_args.kwargs["cleanup"]()
                self.assertFalse(a.busy_catalog or b.busy_catalog)
                self.assertTrue(a.update_catalog.isEnabled())
                self.assertFalse(b.update_catalog.isEnabled())
                self.assertEqual(len(a.models), 3)
                self.assertEqual(a.agent.count(), b.agent.count())
                self.assertIn("Каталог обновлён", w.txt_log.toPlainText())
            finally:
                b.busy = False
                b.session = None
                b.refresh()
            self.assertTrue(b.update_catalog.isEnabled())

    def test_detection_isolated_from_service_and_from_later_session(self):
        w = self.w
        with patch.object(w.service, "_launch") as launch:
            w.mtk_agents.detect_da.click()
            launch.assert_called_once_with({"action": "detect"})
            self.assertTrue(w.devices_busy())
            self.assertFalse(w.tabs[2].isEnabled())
            w.service.line('@MTK3 {"kind":"detected","name":"MT6765/MT8768t","hw":"0x766"}')
            w.service.finished(0, QProcess.ExitStatus.NormalExit)
        self.assertTrue(w.available())
        self.assertIn("MT6765", w.mtk_agents.agent.currentText())
        self.assertIn("0x766", w.lbl_soc_val.toolTip())
        with patch.object(w.service, "_launch", side_effect=lambda spec: w.service.end(True,"test")) as launch:
            w.service.request("layout")
            self.idle(w.service)
            spec = launch.call_args.args[0]
            self.assertEqual(spec["agent_mode"], "auto")
            self.assertFalse(spec["da"] or spec["platform"])
        self.assertFalse(w.mtk_agents.last_chip)

    def test_spft_detection_never_sends_flash_plan_or_accidental_auth(self):
        w = self.w
        w.switch_mode(2)
        p = w.spft_page
        p.custom_da, p.custom_auth = "fake.bin", "fake.auth"
        with patch.object(p, "spawn") as spawn:
            p.detect_da.click()
            self.assertTrue(p.busy)
            self.assertFalse(p.btn_start_flash.isEnabled() or p.btn_brom.isEnabled())
            self.assertEqual(json.loads(spawn.call_args.args[-1]), {"action": "detect"})
            p.event_line('{"kind":"detected","name":"MT6789/MT8781V","hw":"0x1208"}')
            p.on_exit(0, True)
        self.assertFalse(p.busy)
        self.assertIn("MT6789", p.agent.currentText())
        self.assertEqual(p.suggestion.profile["bundled"], "MTK_DA_V6.bin")
        self.assertFalse(w.mtk_agents.last_chip)
        with patch.object(p, "spawn"), patch("pro3.panels.notice"):
            p.detect_da.click()
            p.on_exit(0, True)
        self.assertFalse(p.last_chip)
        self.assertFalse(p.busy)

    def test_both_driver_entry_points_no_implicit_install(self):
        w = self.w
        with patch.object(brom, "install") as install, patch.object(brom, "acquire") as acquire:
            for index, button in ((0, w.btn_brom), (2, w.spft_page.btn_brom)):
                w.switch_mode(index)
                button.click()
                dlg = w.device_dialog
                self.assertFalse(dlg.install_btn.isEnabled())
                self.assertFalse(w.available())
                self.assertFalse(dlg.save.isEnabled())
                dlg.close_btn.click()
                self.assertTrue(w.available())
            install.assert_not_called()
            acquire.assert_not_called()

    def test_brom_requires_explicit_consent_success_and_restart_prompt(self):
        with patch.object(brom, "supported", return_value=True), patch.object(brom, "cached", return_value=True), \
             patch.object(brom, "install", return_value=3010) as install:
            self.w.open_brom()
            dlg = self.w.device_dialog
            self.assertTrue(dlg.install_btn.isEnabled())
            with patch("pro3.brom_ui.notice", return_value=False):
                dlg.install_btn.click()
                install.assert_not_called()
            with patch("pro3.brom_ui.notice", return_value=True):
                dlg.install_btn.click()
                self.idle(dlg)
                install.assert_called_once_with()
            self.assertIn("перезагрузите", dlg.status.text())
            self.assertIn("brom", str(self.journal.items))
            install.return_value = 259
            with patch("pro3.brom_ui.notice", return_value=True):
                dlg.install_btn.click()
                self.idle(dlg)
            self.assertIn("более подходящий драйвер", dlg.status.text())
            self.assertIn("warn", str(self.journal.items))

    def test_mtk_operations_keep_the_mtk_transport_and_driver_checks(self):
        w = self.w
        modes = ["layout", "read", "write", "erase", "dump", "reboot"]
        self.assertEqual([w.combo_op.itemData(i) for i in range(w.combo_op.count())], modes)
        for ready in (False, True):
            w.status_flags["usbdk"] = ready
            w.update_start_button_state()
            for index, mode in enumerate(modes):
                with self.subTest(mode=mode, usbdk=ready):
                    w.combo_op.setCurrentIndex(index)
                    self.assertEqual(options(w)[0], mode)
                    self.assertEqual(w.btn_run.isEnabled(), ready)
                    for element in (w.mtk_agents, w.nv_box, w.txt_log, w.btn_brom):
                        self.assertTrue(element.isVisible())
                    for element in (w.lbl_port_text, w.edit_preview, w.operation_hint, w.readiness):
                        self.assertNotIn("Fastboot", element.text())
        w.fb_page.check_device.assert_not_called()

    def test_mtk_selection_uses_action_id_after_reordering(self):
        w = self.w
        w.combo_op.setCurrentIndex(-1)
        self.assertFalse(w.btn_run.isEnabled())
        self.assertFalse(w.edit_preview.text())
        w.combo_op.insertItem(0, "Перезагрузить устройство", "reboot")
        w.combo_op.setCurrentIndex(0)
        self.assertIn("Перезагрузить", w.btn_run.text())
        self.assertIn("Перезагрузка", w.edit_preview.text())
        with patch.object(w.service, "_launch", side_effect=lambda spec: w.service.end(True, "test")) as launch:
            w.btn_run.click()
            self.idle(w.service)
            spec = launch.call_args.args[0]
            self.assertEqual((spec["action"], spec["op"], spec["keys"]), ("service", "reboot", []))
        w.fb_page.check_device.assert_not_called()

    def open_from_palette(self, query):
        menu = Palette(self.w)
        self.addCleanup(menu.deleteLater)
        menu.edit.setText(query)
        self.assertEqual(menu.list.count(), 1)
        self.assertIn("Fastboot", menu.list.currentItem().text())
        menu.choose()
        menu.action()
        self.assertEqual(self.w.stacked_widget.currentIndex(), 1)
        dlg = self.w.device_dialog
        self.idle(dlg)
        return dlg

    def test_fastboot_shortcuts_only_probe_in_the_fastboot_tab(self):
        w = self.w
        w.status_flags["usbdk"] = False
        w.update_start_button_state()
        with patch.object(w.service, "_launch") as usb:
            for query, mode in (("fastboot unlock", "unlock"), ("fastboot lock", "lock"), ("fastboot слоты", "info"),
                                ("блокировка", "lock"), ("разблокировка", "unlock")):
                with self.subTest(query=query):
                    w.switch_mode(0)
                    dlg = self.open_from_palette(query)
                    self.assertEqual(dlg.mode, mode)
                    self.assertIsNotNone(dlg.snapshot)
                    self.assertFalse(dlg.operation or self.phone.sends)
                    dlg.reject()
            usb.assert_not_called()
        w.fb_page.check_device.assert_not_called()

    def test_explicit_unlock_ui_double_click_has_one_confirmation_and_result(self):
        w = self.w
        dlg = self.open_from_palette("fastboot unlock")
        self.assertFalse(w.available())
        self.assertTrue(dlg.unlock_btn.isEnabled())
        self.assertFalse(dlg.lock_btn.isEnabled())
        self.assertFalse(dlg.lock_btn.isVisible())
        self.assertFalse(self.phone.sends)
        dlg.unlock_btn.click()
        self.assertFalse(dlg.send_btn.isEnabled())
        dlg.typed.setText("UNLOCK onyx")
        self.assertFalse(dlg.send_btn.isEnabled())
        dlg.backup.setChecked(True)
        self.assertTrue(dlg.send_btn.isEnabled())
        dlg.send_btn.click()
        dlg.send_btn.click()
        dlg.reject()
        self.idle(dlg)
        self.assertEqual(len(self.phone.sends), 1)
        self.assertTrue(dlg.snapshot.unlocked)
        self.assertIn("подтвердил", dlg.status.text())
        self.assertFalse(dlg.typed.text() or dlg.backup.isChecked() or dlg.operation)
        self.assertTrue(dlg.lock_btn.isEnabled())
        dlg.lock_btn.click()
        dlg.backup.setChecked(True)
        dlg.typed.setText("LOCK onyx")
        self.assertFalse(dlg.send_btn.isEnabled())
        dlg.original.setChecked(True)
        self.assertTrue(dlg.send_btn.isEnabled())
        dlg.back_btn.click()
        self.assertFalse(dlg.typed.text() or dlg.original.isChecked() or dlg.send_btn.isEnabled())
        dlg.reject()
        self.assertTrue(w.available())
        self.assertEqual(len(self.phone.sends), 1)
        self.assertEqual(w.fb_page.current_serial, self.phone.serial)
        self.assertIn("boot_unlock", str(self.journal.items))
        self.assertNotIn(self.phone.serial, str(self.journal.items))

    def test_fastboot_path_search_and_console(self):
        w = self.w
        w.switch_mode(1)
        w.fb_page.btn_boot.click()
        d = w.device_dialog
        self.idle(d)
        d.parts_btn.click()
        d.query.setText("ext4")
        self.assertEqual(d.count.text(), "1 / 3")
        self.assertFalse(d.compare_btn.isEnabled())
        d.query.setText("boot_b")
        self.assertTrue(d.compare_btn.isEnabled())
        path = self.root / "small.img"
        path.write_bytes(bytes(1024))
        with patch("pro3.bootloader_ui.QFileDialog.getOpenFileName", return_value=(str(path),"")):
            d.compare_btn.click()
            self.idle(d)
        self.assertIn("Помещается", d.fit.text())
        d.reject()
        with patch.object(w.fb_page.process, "start") as launch:
            for action in ("unlock", "lock"):
                w.fb_page.edit_console_input.setText("fastboot flashing " + action)
                w.fb_page.execute_custom_console_cmd()
                d = w.device_dialog
                self.idle(d)
                self.assertEqual(d.mode, action)
                self.assertFalse(self.phone.sends)
                d.reject()
            for args in (["flashing","unlock_critical"], ["-s","fake","flashing","lock"], ["oem","unlock"]):
                w.fb_page.run_fastboot_cmd(args)
                self.assertIsNone(w.device_dialog)
            launch.assert_not_called()

    def test_stale_preview_cannot_issue_command(self):
        self.w.open_bootloader()
        d = self.w.device_dialog
        self.idle(d)
        d.unlock_btn.click()
        d.backup.setChecked(True)
        d.typed.setText("UNLOCK onyx")
        self.phone.serial = "changed"
        d.send_btn.click()
        self.idle(d)
        self.assertIn("другой телефон", d.status.text())
        self.assertIsNone(d.snapshot)
        self.assertFalse(d.send_btn.isEnabled())
        self.assertFalse(self.phone.sends)


if __name__ == "__main__":
    unittest.main()
