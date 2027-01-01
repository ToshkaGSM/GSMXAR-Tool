"""Desktop tests. USB never opened, no live Guard session."""
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PyQt6.QtCore import Qt, QProcess
from PyQt6.QtWidgets import QApplication
from PyQt6.QtTest import QTest

from pro_ui import setup_theme
from pro3 import mtk_ui, sprd_ui
from pro3 import catalog
from test_v3_pac import make_pac
from test_v3_firmware import sample_scatter


class GuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["Tests"])
        cls.app.setQuitOnLastWindowClosed(False)
        setup_theme(cls.app)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for path in ("pro3.panels.notice","pro3.mtk_ui.notice","pro3.sprd_ui.notice"):
            mock = patch(path, return_value=False)
            mock.start()
            self.addCleanup(mock.stop)

    def show(self, widget):
        self.addCleanup(widget.deleteLater)
        self.addCleanup(widget.close)
        widget.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        widget.resize(990,595)
        widget.show()
        self.app.processEvents()
        return widget

    def idle(self, widget):
        for _ in range(500):
            if not widget.busy:
                break
            QTest.qWait(15)
        self.assertFalse(widget.busy)

    def test_scatter_default_manual_reset_and_usb_free_check(self):
        page = self.show(mtk_ui.SPFTCenterWidget())
        s = sample_scatter(self.root)
        page.open_package(s.path)
        self.idle(page)
        self.assertEqual(page.grid.selection(),["boot"])
        self.assertTrue(page.emi.isChecked())
        self.assertEqual(page.agent.currentData(), "auto")
        self.assertEqual(page.suggestion.profile["id"], "redmi-note-9")
        self.assertEqual(page.agent.itemData(page.agent.count()-1),"universal")
        page.grid.clear.click()
        self.assertFalse(page.check_btn.isEnabled())
        page.grid.standard.click()
        page.check_btn.click()
        self.idle(page)
        self.assertIn("проверены файлы",page.txt_log.toPlainText().lower())
        page.custom_da = "manual.bin"
        page.custom_auth = "manual.auth"
        page.open_package(s.path)
        self.idle(page)
        self.assertFalse(page.custom_auth or page.custom_da)
        page.table.item(0,0).setCheckState(Qt.CheckState.Checked)
        page.emi.setChecked(False)
        page.check_btn.click()
        self.idle(page)
        self.assertIn("включите",page.txt_log.toPlainText())
        self.assertIsNone(page.temp)

    def test_agent_search_and_local_pair(self):
        page = self.show(mtk_ui.SPFTCenterWidget())
        picker = page.agent
        picker.popup.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        picker.showPopup()
        picker.query.setText("DANDElion")
        self.assertEqual(picker.results.count(), 1)
        QTest.keyClick(picker.query, Qt.Key.Key_Return)
        self.assertEqual(picker.currentData()["id"], "redmi-9a")
        s = sample_scatter(self.root)
        folder = self.root / "DA"
        folder.mkdir()
        (folder / "MY_DA.bin").write_bytes((catalog.resources() / "mtkclient/Loader/MTK_DA_V5.bin").read_bytes())
        extra = folder / "second.auth"
        first = folder / "OEM.auth"
        first.write_bytes(b"test data")
        extra.write_bytes(b"a different file")
        self.assertFalse(catalog.package_agents(s))
        extra.unlink()
        page.open_package(s.path)
        self.idle(page)
        self.assertEqual(picker.currentData(), "auto")
        self.assertEqual(page.suggestion.profile["id"], "redmi-note-9")
        self.assertEqual(picker.itemData(picker.count()-1), "universal")
        a = picker.itemData(picker.count()-3)
        self.assertIsInstance(a, catalog.PackageAgent)
        self.assertEqual(a.auth, first.resolve())
        picker.setCurrentIndex(picker.count()-3)
        page.check_btn.click()
        self.idle(page)
        self.assertIn("Связанный Auth готов",page.txt_log.toPlainText())
        first.write_bytes(b"modified")
        with self.assertRaises(ValueError):
            a.paths()

    def test_pac_filter_change_port_and_cancel(self):
        page = self.show(sprd_ui.SPRDCenterWidget())
        page.open_package(make_pac(self.root/"sample.pac"))
        self.idle(page)
        self.assertEqual(page.grid.selection(),[2])
        self.assertTrue(page.flash.isEnabled())
        page.grid.mode.setCurrentIndex(2)
        self.assertTrue(page.table.isRowHidden(0))
        self.assertFalse(page.table.isRowHidden(2))
        page.grid.clear.click()
        self.assertFalse(page.flash.isEnabled())
        page.grid.standard.click()
        page.check_btn.click()
        self.idle(page)
        self.assertEqual(len(page.product_hash),64)
        page.probe()
        self.assertTrue(page.busy)
        page.stop_process()
        self.idle(page)
        self.assertFalse(page.active)
        port = SimpleNamespace(vid=0x1782,pid=0x4d00,device="COM2",description="Test")
        page.set_ports([port])
        self.assertEqual(page.port.itemData(1),("COM2",0x4d00))
        page.set_ports([])
        self.assertEqual(page.port.count(),1)

    def test_spreadtrum_read_only_memory_check(self):
        page = self.show(sprd_ui.SPRDCenterWidget())
        self.assertFalse(page.inspect.isEnabled())
        page.open_package(make_pac(self.root/"sample.pac"))
        self.idle(page)
        self.assertTrue(page.inspect.isEnabled())
        page.grid.clear.click()
        self.assertTrue(page.inspect.isEnabled())
        page.set_ports([SimpleNamespace(vid=0x1782,pid=0x4d00,device="COM2",description="Test")])
        cmd = ("print('@SPRD DEVICE BootROM Demo')\nprint('@SPRD CHIP 123 512 4096 Demo')\n"
               "print('@SPRD PART boot 1048576')\nprint('@SPRD PART recovery 2097152')\n"
               "print('@SPRD INFO 2')")
        start = QProcess.start
        calls = []
        def fake(obj,exe,args):
            calls.append((args,sorted(p.name for p in Path(obj.workingDirectory()).iterdir())))
            start(obj,sys.executable,["-c",cmd])
        with (patch.object(sprd_ui,"native_helper", return_value=sys.executable),
              patch.object(sprd_ui,"notice", return_value=True),
              patch.object(QProcess, "start", fake)):
            page.inspect_device()
            self.idle(page)
        self.assertEqual(calls[0][0][:3],["--info","COM2",str(0x4D00)])
        self.assertEqual(len(calls[0][0]),5)
        self.assertEqual(calls[0][1],["fdl1.bin","fdl2.bin"])
        self.assertEqual(page.capacities["boot"],1048576)
        self.assertIn("Прочитано 2",page.state.text())
        self.assertIn("0x0000007B",page.chip)
        self.assertIsNone(page.temp)
        self.assertIsNone(page.receipt)

    def test_driver_requires_consent_and_no_reboot(self):
        page = self.show(sprd_ui.SPRDCenterWidget())
        with patch.object(sprd_ui.drivers, "install_vcom", return_value=3010) as mock:
            page.setup_driver()
            mock.assert_not_called()
            with patch.object(sprd_ui,"notice",return_value=True):
                page.driver.click()
                self.assertFalse(page.stop_btn.isEnabled())
                self.idle(page)
                self.assertIn("перезапустите",page.state.text())
            mock.assert_called_once_with()

    def test_spreadtrum_protocol_without_hardware(self):
        page = self.show(sprd_ui.SPRDCenterWidget())
        page.open_package(make_pac(self.root/"sample.pac"))
        self.idle(page)
        port = SimpleNamespace(vid=0x1782,pid=0x4d00,device="COM2",description="Test")
        page.set_ports([port])
        cmd = ("print('@SPRD DEVICE BootROM Demo')\nprint('@SPRD CHIP 123 512 4096 Demo')\n"
               "print('@SPRD PLAN boot 2048 1048576')\nprint('@SPRD CONFIRM 1',flush=True)\n"
               "import sys\nif sys.stdin.readline().strip()!='write':sys.exit(130)\n"
               "print('@SPRD BEGIN boot')\nprint('@SPRD WRITE boot 2048 2048')\n"
               "print('@SPRD ACK boot')\nprint('@SPRD COMPLETE 1')")
        start = QProcess.start
        with (patch.object(sprd_ui,"native_helper", return_value=sys.executable),
              patch.object(sprd_ui,"notice", return_value=True),
              patch.object(QProcess, "start",lambda obj,*args: start(obj,sys.executable,["-c",cmd]))):
            page.run_flash()
            self.idle(page)
        self.assertEqual(page.state.text(),"Запись завершена")
        self.assertIsNone(page.temp)
        self.assertTrue(page.receipt.completed)

    def test_usb_error_even_after_code_zero(self):
        page = self.show(mtk_ui.SPFTCenterWidget())
        page.open_package(sample_scatter(self.root).path)
        self.idle(page)
        cmd = """print('@MTK3 {"kind":"device","name":"MT6768","hw":"0x707"}')
print('@MTK3 {"kind":"connected","storage":"EMMC","protocol":"XFlash","agent":"V5"}')
print('@MTK3 {"kind":"ready","partitions":1,"bytes":1024}')
print('@MTK3 {"kind":"confirm","names":["boot"]}',flush=True)
input()
assert input()=="write"
print('@MTK3 {"kind":"begin","name":"boot","amount":1024}')
print("USBError(5, 'Input/Output Error')")
print('Failed to write boot.img')
"""
        start=QProcess.start
        with (patch.object(mtk_ui,"notice",return_value=True),
              patch.object(QProcess,"start",lambda obj,*args: start(obj,sys.executable,["-c",cmd]))):
            page.execute_scatter_flash()
            self.idle(page)
        self.assertIn("не завершена",page.state.text())
        self.assertIn("USBError",page.receipt.error)
        self.assertIn("Нет подтверждения для boot",page.txt_log.toPlainText())
        self.assertIsNone(page.temp)

    def test_batch_exit_zero_without_acknowledgment(self):
        import fastboot_tools as fb
        from pro3 import xiaomi
        page = self.show(fb.FastbootCenterWidget())
        (self.root/"boot.img").write_bytes(b"android"*200)
        img = (self.root/"boot.img").resolve()
        step=xiaomi.Step("flash","boot",img,xiaomi.stamp(img.stat()))
        plan=xiaomi.Plan("merlin","",None,(step,xiaomi.Step("reboot","")))
        (self.root/"flash_all.bat").write_text("fixture")
        page.edit_mi_bat.setText(str(self.root/"flash_all.bat"))
        start = QProcess.start
        def fake(obj,exe,args):
            calls.append(args)
            start(obj,sys.executable,["-c","print("+repr(output)+")"])
        for output,expected in [("OKAY",2),("FAILED",1),("no response",1)]:
            calls = []
            with (patch.object(xiaomi,"script",return_value=plan),
                  patch.object(xiaomi,"probe",return_value=("ABC","merlin")),
                  patch.object(fb,"notice",return_value=True),
                  patch.object(QProcess,"start",fake)):
                page.execute_xiaomi_script()
                self.idle(page)
            self.assertEqual(len(calls),expected)
            self.assertEqual(calls[0][:4],["-s","ABC","flash","boot"])
            self.assertFalse(page.fb_queue)
