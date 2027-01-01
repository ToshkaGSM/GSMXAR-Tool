"""Offscreen integration tests for the shipped workspace, with simulated hardware only."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
import sys
import time

from PyQt6.QtCore import QSettings, Qt, QUrl, QMimeData, QPoint, QPointF, QTimer
from PyQt6.QtGui import QDropEvent, QDragEnterEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QDialog
from pro_ui import setup_theme
from pro3 import diagnostics as d, graphics, VERSION
from pro3.plan_ui import PlanDialog
from pro3.records import Journal
from pro3.shell import Palette
from test_v3_pac import make_pac
from test_v3_firmware import sample_scatter
from test_v3_xiaomi import START, COMMANDS


@unittest.skipUnless(sys.platform == "win32", "Desktop integration")
class Workspace(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import mtk_pro_tool as ui
        cls.ui = ui
        cls.app = QApplication.instance() or QApplication(["Tests"])
        cls.app.setQuitOnLastWindowClosed(False)
        setup_theme(cls.app)
        graphics.set_motion(False, persist=False)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.journal = Journal(path=self.root/"journal.json",settings=QSettings(
            str(self.root/"prefs.ini"), QSettings.Format.IniFormat))
        for obj, name, value in [(self.ui.MTKToolWindow,"poll_com_ports",None),
                                (self.ui.MTKToolWindow,"is_usbdk_installed",True),
                                (self.ui.MTKToolWindow,"is_libusb_installed",True),
                                (self.ui,"usbdk_service_running",True),
                                (self.ui.FastbootCenterWidget,"check_device",None)]:
            p = patch.object(obj, name, return_value=value)
            p.start()
            self.addCleanup(p.stop)
        with patch("pro3.records.Journal", return_value=self.journal), patch("auth_guard.channel_session",return_value=None):
            self.w = self.ui.MTKToolWindow(offline=True)
        if self.app.platformName() != "offscreen":
            self.w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        self.w.resize(980,600)
        self.w.show()
        self.w.activateWindow()
        QTest.qWait(20)
        self.addCleanup(self.w.deleteLater)
        self.addCleanup(self.w.close)

    def idle(self):
        for _ in range(500):
            if self.w.available():
                break
            QTest.qWait(10)
        self.assertTrue(self.w.available())
        self.app.processEvents()

    def test_workspace_switch_and_narrow(self):
        w = self.w
        self.assertEqual(w.stacked_widget.currentIndex(),4)
        self.assertEqual(w.stacked_widget.count(),9)
        self.assertEqual(len(w.tabs),9)
        self.assertEqual(w.windowTitle(), "GSMXAR Tool " + VERSION)
        for size in ((980,600),(1180,712),(1360,844)):
            w.resize(*size)
            self.app.processEvents()
            self.assertEqual(w.shell.rail.compact,size[0] < 1180)
            for i, button in enumerate(w.tabs):
                button.click()
                self.app.processEvents()
                self.assertEqual(w.stacked_widget.currentIndex(),i)
                self.assertEqual(button.role,"active")
                self.assertEqual((w.width(),w.height()),size)
                self.assertLessEqual(w.shell.rail.session.geometry().bottom(),w.height()+1)
                self.assertFalse(w.grab().isNull())

    def test_flag_picker_manual_path_and_service_request(self):
        w = self.w
        w.switch_mode(0)
        self.app.processEvents()
        self.assertFalse(w.preloader_picker.isVisible())
        w.chk_preloader.click()
        self.app.processEvents()
        p = w.preloader_picker
        d = p.dialog
        self.assertTrue(p.isVisible())
        self.assertTrue(d.isVisible())
        self.assertFalse(d.choose.isEnabled())
        d.search.setText("dandelion 9a global")
        d.first()
        selected = d.current()
        self.assertTrue(selected.stock)
        d.choose.click()
        self.app.processEvents()
        self.assertEqual(p.currentText(),selected.title)
        self.assertFalse(w.edit_preloader.text())
        self.assertIn(selected.build,w.preloader_note.toolTip())
        self.assertIn(selected.code,w.edit_preview.text())
        requests=[]
        def capture(spec):
            requests.append(spec)
            w.service.end(True,"test")
        with patch.object(w.service, "_launch", side_effect=capture):
            w.service.request("layout")
            self.idle()
        self.assertEqual(requests[0]["emi_profile"],selected.uid)
        self.assertEqual(requests[0]["emi_sha"],selected.digest)
        self.assertEqual(requests[0]["emi"],"")
        with patch("mtk_pro_tool.QFileDialog.getOpenFileName",return_value=(str(self.root/"preloader.img"),"")):
            w.btn_browse_preloader.click()
        self.assertEqual(p.currentText(),"preloader.img")
        self.assertIsNone(p.profile)
        w.chk_preloader.click()
        self.assertFalse(p.isVisible())
        self.assertFalse(w.edit_preloader.text())
        self.assertNotIn("DRAM", w.edit_preview.text())
        w.chk_preloader.setChecked(True)
        with patch("pro3.device_ui.notice") as issue, patch.object(w.service, "_launch") as no_start:
            w.service.request("layout")
            issue.assert_called_once()
            no_start.assert_not_called()
        self.assertTrue(w.available())

    def test_palette_keyboard_and_displayed_data(self):
        palette=Palette(self.w)
        palette.show()
        self.addCleanup(palette.deleteLater)
        palette.edit.setText("нет_такой_команды")
        self.assertEqual(palette.list.count(),0)
        palette.edit.setText("пакеты")
        self.assertEqual(palette.list.count(),1)
        palette.edit.setText("unIsoC")
        self.assertEqual(palette.list.count(),1)
        QTest.keyClick(palette.edit,Qt.Key.Key_Down)
        QTest.keyClick(palette.edit,Qt.Key.Key_Return)
        self.assertIsNotNone(palette.action)
        palette.action()
        self.assertEqual(self.w.stacked_widget.currentIndex(),3)
        self.assertFalse(self.w.sprd_page.busy)
        self.assertFalse(self.w.sprd_page.flash.isEnabled())

    def test_global_shortcuts(self):
        w = self.w
        for key,i in ((Qt.Key.Key_5,5),(Qt.Key.Key_0,4),(Qt.Key.Key_3,2)):
            QTest.keyClick(w,key,Qt.KeyboardModifier.ControlModifier)
            self.app.processEvents()
            self.assertEqual(w.stacked_widget.currentIndex(),i)
        QTest.keyClick(w,Qt.Key.Key_F,Qt.KeyboardModifier.ControlModifier)
        self.app.processEvents()
        self.assertTrue(w.spft_page.txt_log.bar.isVisible())

    def test_scaled_desktop_and_context_help(self):
        from pro3.help_ui import TOPICS, Guide
        from PyQt6.QtCore import QTimer
        w = self.w
        w.resize(820,460)
        self.app.processEvents()
        self.assertEqual((w.width(), w.height()),(820,460))
        frame = w.centralWidget()
        for bar in (frame.horizontalScrollBar(), frame.verticalScrollBar()):
            self.assertGreater(bar.maximum(),0)
            bar.setValue(bar.maximum())
        self.assertEqual(set(TOPICS),set(range(9)))
        shown = []
        def capture():
            dlg = self.app.activeModalWidget()
            if isinstance(dlg, Guide):
                shown.append(dlg.index)
            if dlg:
                dlg.reject()
        for i in range(9):
            w.switch_mode(i)
            self.app.processEvents()
            QTimer.singleShot(30, capture)
            if i == 0:
                QTest.keyClick(w,Qt.Key.Key_F1)
            else:
                w.shell.help_button.click()
            self.app.processEvents()
        self.assertEqual(shown,list(range(9)))
        w.resize(980,600)
        self.app.processEvents()
        self.assertFalse(frame.verticalScrollBar().isVisible())
        self.assertFalse(frame.horizontalScrollBar().isVisible())

    def test_guarded_actions_and_transfer_focus(self):
        w = self.w
        w.updating=True
        w.sync_lock()
        self.assertFalse(w.shell.search.isEnabled())
        self.assertFalse(w.shell.rail.update_button.isEnabled())
        self.assertFalse(w.tabs[0].isEnabled())
        w.switch_mode(3)
        self.assertEqual(w.stacked_widget.currentIndex(),4)
        w.updating=False
        w.sync_lock()
        w.dispatch_file(make_pac(self.root/"S30.PAC"))
        self.assertTrue(w.sprd_page.busy)
        w.tabs[1].click()
        self.idle()
        self.assertEqual(w.stacked_widget.currentIndex(),3)
        self.assertEqual(self.journal.items[0][1:],[3,"pac","ok"])
        self.assertEqual(self.journal.files[0][1],3)
        self.assertIsNone(w.sprd_page.receipt)
        w.switch_mode(4)
        self.assertTrue(w.home.links[0].isVisible())
        self.assertEqual(w.home.links[0].accessibleName(),"S30.PAC")

    def test_drop_and_plan_includes_hidden(self):
        w = self.w
        path = sample_scatter(self.root).path
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path))])
        args = (QPoint(5,5),Qt.DropAction.CopyAction,mime,Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        enter = QDragEnterEvent(*args)
        w.home.dragEnterEvent(enter)
        self.assertTrue(enter.isAccepted())
        drag = QDropEvent(QPointF(args[0]), *args[1:])
        w.home.dropEvent(drag)
        self.assertTrue(drag.isAccepted())
        self.idle()
        self.assertEqual(w.stacked_widget.currentIndex(),2)
        grid = w.spft_page.grid
        self.assertEqual(grid.selection(),["boot"])
        grid.search.setText("userdata")
        self.assertIn("скрыто 1", grid.total.text())
        self.assertEqual(grid.plan_rows()[0].name,"boot")
        grid.mode.setCurrentIndex(4)
        grid.search.clear()
        grid.table.item(2,0).setCheckState(Qt.CheckState.Checked)
        self.assertTrue(grid.plan_rows()[1].attention)
        self.assertEqual(self.journal.files[0],[str(path),2])
        dialog = PlanDialog(w,"План","Scatter",grid.plan_rows())
        self.assertEqual(dialog.table.rowCount(),2)
        dialog.deleteLater()
        self.assertFalse(w.spft_page.active)
        self.assertTrue(grid.plan.isEnabled())
        grid.set_locked(True)
        self.assertFalse(grid.plan.isEnabled())
        grid.mark(False)
        self.assertEqual(grid.selection(),["boot","userdata"])

    def test_file_check_transfer_and_stale_result(self):
        w = self.w
        path = make_pac(self.root/"тест.pac")
        w.dispatch_file(path,6)
        self.idle()
        self.assertTrue(w.analyzer.route.isVisible())
        w.analyzer.expected.setText("bad")
        self.assertFalse(w.analyzer.route.isEnabled())
        w.analyzer.expected.setText("0"*64)
        self.assertFalse(w.analyzer.route.isEnabled())
        w.analyzer.expected.setText(w.analyzer.result.crc)
        self.assertIn("совпадают",w.analyzer.match.text())
        w.analyzer.route.click()
        self.idle()
        self.assertEqual(w.stacked_widget.currentIndex(),3)
        w.switch_mode(6)
        path.write_bytes(b"changed")
        self.assertFalse(w.analyzer.verify_current())
        self.assertFalse(w.analyzer.save.isEnabled())
        self.assertFalse(w.analyzer.route.isVisible())
        self.assertEqual(w.analyzer.hashes[0].text(),"")

    def test_serial_events_are_not_guesses(self):
        w=self.w
        obj = SimpleNamespace(vid=0x0e8d, pid=0x9999, device="COM6")
        w._ports_ready([obj])
        self.assertEqual(w.home.devices,[])
        obj.pid=0x2000
        w._ports_ready([obj])
        self.assertIn("Preloader",w.home.title.text())
        w.home.find.click()
        self.assertEqual(w.stacked_widget.currentIndex(),0)
        w._ports_ready([])
        self.assertFalse(w.home.devices)
        self.assertFalse(w.service.busy)

    def test_read_only_scan_and_auth_required(self):
        w=self.w
        dev = d.Device("LOCAL_SERIAL","unauthorized","Example")
        with patch.object(d,"scan", return_value=((dev,), (), [])), patch.object(d,"_invoke") as invoke:
            w.home.find.click()
            self.idle()
            self.assertIn("ADB",w.home.title.text())
            w.home.find.click()
            self.assertEqual(w.stacked_widget.currentIndex(),5)
            self.assertFalse(w.adb_page.read.isEnabled())
            self.assertIn("подтвердите",w.adb_page.state.text())
            invoke.assert_not_called()
        w.adb_page.set_devices([d.Device("DEVICE","device")])
        with patch.object(d,"diagnose",return_value=d.make_report({"model":"Example"})):
            w.adb_page.read.click()
            self.idle()
        self.assertEqual(w.adb_page.report.title,"Example")
        self.assertNotIn("LOCAL_SERIAL",self.journal.path.read_text())
        self.assertNotIn("DEVICE",self.journal.path.read_text())
        self.assertNotIn("Example",self.journal.path.read_text())

    def test_no_background_flash_bat_and_preview(self):
        w = self.w
        folder = self.root/"images"
        folder.mkdir()
        (folder/"boot.img").write_bytes(b"X"*1024)
        (folder/"data.img").write_bytes(b"M"*2048)
        f = self.root/"flash_all.bat"
        f.write_text(START+COMMANDS,"utf-8")
        with patch.object(w.fb_page.process,"start") as launch, patch("pro3.xiaomi.probe") as phone, \
                patch.object(PlanDialog,"exec", return_value=0) as preview:
            w.dispatch_file(f)
            self.assertEqual(w.stacked_widget.currentIndex(),1)
            self.assertEqual(w.fb_page.edit_mi_bat.text(),str(f))
            w.fb_page.plan_button.click()
            self.idle()
            preview.assert_called_once()
            launch.assert_not_called()
            phone.assert_not_called()
        self.assertEqual(self.journal.items[0][1:],[1,"test","ok"])

    def test_history_filter_clear_cancel_and_search_log(self):
        w = self.w
        self.journal.event(3,"write","failed")
        self.journal.event(2,"health","ok")
        w.switch_mode(7)
        w.history_page.search.setText("ошибка")
        self.assertEqual(len(w.history_page.rows),1)
        with patch("pro3.workspace.notice", return_value=False):
            w.history_page.clear.click()
            w.switch_mode(8)
            w.settings_page.keep.click()
        self.assertEqual(len(self.journal.items),2)
        self.assertTrue(w.settings_page.keep.isChecked())
        with patch("pro3.workspace.notice", return_value=True):
            w.settings_page.keep.click()
        self.assertFalse(self.journal.path.exists())
        w.switch_mode(0)
        w.log("first result\nsecond Result")
        w.txt_log.show_query()
        w.txt_log.query.setText("result")
        self.assertEqual(w.txt_log.textCursor().selectedText(),"result")
        QTest.keyClick(w.txt_log.query, Qt.Key.Key_Return)
        self.assertEqual(w.txt_log.textCursor().selectedText(),"Result")
        QTest.keyClick(w.txt_log.query, Qt.Key.Key_Escape)
        self.assertFalse(w.txt_log.bar.isVisible())

    def test_motion_toggle_quiescent_on_hidden_page(self):
        w=self.w
        graphics.set_motion(True,persist=False)
        self.addCleanup(graphics.set_motion,False,False)
        w.home.hero.toggle()
        self.assertTrue(w.home.hero.timer.isActive())
        w.switch_mode(1)
        self.assertFalse(w.home.hero.timer.isActive())
        w.fb_page.scanner_bar.start_scanning()
        self.assertTrue(w.fb_page.scanner_bar.timer.isActive())
        graphics.set_motion(False,persist=False)
        self.assertFalse(w.fb_page.scanner_bar.timer.isActive())
        self.assertTrue(w.stacked_widget.layer.isHidden())
        w.fb_page.scanner_bar.set_progress(45.0)
        self.assertEqual(w.fb_page.scanner_bar.display_progress,45.0)

    def fake_android(self, tool=1):
        from test_gx_adb import DEVICE, FakeAndroid
        emulator = FakeAndroid()
        fake = patch.object(d,"_invoke",side_effect=emulator)
        fake.start()
        self.addCleanup(fake.stop)
        self.w.open_adb(tool)
        page = self.w.adb_page
        page.set_devices((DEVICE,))
        self.app.processEvents()
        return page, emulator

    def test_move_adb_terminal_no_implicit_execution(self):
        w = self.w
        page, phone = self.fake_android()
        w.switch_mode(1)
        self.assertFalse(hasattr(w.fb_page,"combo_cli_mode"))
        with patch.object(w.fb_page,"run_fastboot_cmd") as fastboot:
            w.fb_page.edit_console_input.setText("fastboot getvar product")
            w.fb_page.btn_send_cmd.click()
            fastboot.assert_called_once_with(["getvar","product"])
            w.fb_page.edit_console_input.setText("Adb.exe shell date")
            w.fb_page.btn_send_cmd.click()
            self.assertEqual(fastboot.call_count,1)
        self.assertEqual(w.stacked_widget.currentIndex(),5)
        self.assertEqual(page.tools.currentWidget(),page.console)
        self.assertEqual(page.console.edit.text(),"shell date")
        self.assertFalse(phone.commands)
        QTest.keyClick(page.console.edit,Qt.Key.Key_Return)
        self.idle()
        self.assertIn("Fri Jan",page.console.log.toPlainText())
        self.assertEqual(self.journal.items[0][1:],[5,"adb","ok"])
        self.assertNotIn("shell date",self.journal.path.read_text())

    def test_command_history_success_failure_and_reset(self):
        page, phone = self.fake_android()
        console = page.console
        console.quick[5].customContextMenuRequested.emit(QPoint(2,2))
        self.assertEqual(console.edit.text(),"shell date")
        self.assertFalse(phone.commands)
        console.quick[0].click()
        self.idle()
        self.assertIn("Доступно",console.log.toPlainText())
        console.edit.setText("scratch")
        console.quick[5].click()
        self.idle()
        self.assertEqual(console.edit.text(),"scratch")
        QTest.keyClick(console.edit,Qt.Key.Key_Up)
        self.assertEqual(console.edit.text(),"shell date")
        QTest.keyClick(console.edit,Qt.Key.Key_Down)
        self.assertEqual(console.edit.text(),"scratch")
        calls = len(phone.commands)
        console.edit.setText("shell date && other")
        console.send.click()
        self.assertEqual(len(phone.commands),calls)
        self.assertIn("не поддерживается",page.state.text())
        console.group.setCurrentIndex(2)
        with patch("pro3.adb_console.notice",return_value=False) as dialog:
            console.quick[5].click()
            dialog.assert_called_once()
            self.assertEqual(len(phone.commands),calls)
        page.set_devices((d.Device("SOME_OTHER","device"),))
        self.assertFalse(console.edit.history)
        self.assertFalse(console.edit.text())
        self.assertFalse(console.log.toPlainText())
        self.assertNotIn("DEMO_SERIAL",self.journal.path.read_text())

    def test_palette_routes_to_adb_and_refresh_preserves_panel(self):
        page, phone = self.fake_android()
        for term,index in (("MI cleaner",2),("терминал",1)):
            menu=Palette(self.w)
            menu.edit.setText(term)
            self.assertEqual(menu.list.count(),1)
            menu.choose()
            menu.action()
            menu.deleteLater()
            self.assertEqual(page.tools.currentIndex(),index)
        self.assertFalse(phone.commands)
        self.w.search_devices()
        self.idle()
        self.assertEqual(self.w.stacked_widget.currentIndex(),5)
        self.assertEqual(page.tools.currentIndex(),1)
        self.assertEqual(page.current(),phone.target)
        self.assertEqual(len(page.devices),2)
        self.assertNotIn("shell",str(phone.commands))
        with patch("pro3.adb_console.notice",return_value=True):
            page.console.run("adb reboot bootloader")
            self.assertFalse(page.stop.isVisible())
            self.idle()
        self.assertIsNone(page.current())
        self.assertFalse(page.read.isEnabled())
        self.assertIn("Перезагрузка",page.state.text())

    def test_mi_scan_filter_select_restore_and_hidden_rows(self):
        from test_gx_adb import ADS, ANALYTICS
        from pro3.mi_cleaner_ui import Review
        from pro3 import mi_cleaner as mi
        page, phone = self.fake_android(2)
        cleaner=page.cleaner
        self.assertFalse(cleaner.review.isEnabled())
        page.scan_mi.click()
        self.idle()
        self.assertEqual(cleaner.table.rowCount(),5)
        self.assertFalse(cleaner.selected)
        self.assertEqual(cleaner.current_action(),mi.DISABLE)
        self.assertFalse(phone.changes)
        cleaner.ads.click()
        self.assertEqual(cleaner.selected,{ADS})
        cleaner.query.setText("analytics")
        self.assertIn("Скрыто 1",cleaner.count._source)
        self.assertTrue(cleaner.table.isRowHidden(0))
        rect=cleaner.table.visualItemRect(cleaner.table.item(1,1))
        QTest.mouseClick(cleaner.table.viewport(),Qt.MouseButton.LeftButton,pos=rect.center())
        self.assertEqual(cleaner.selected,{ADS,ANALYTICS})
        with patch.object(Review,"exec",return_value=QDialog.DialogCode.Rejected):
            cleaner.review.click()
        self.assertFalse(phone.changes)
        with patch.object(Review,"exec",return_value=QDialog.DialogCode.Accepted):
            cleaner.review.click()
            self.assertTrue(page.busy)
            self.assertFalse(page.select.isEnabled())
            self.assertFalse(self.w.tabs[1].isEnabled())
            self.idle()
        self.assertTrue({ADS, ANALYTICS} <= phone.disabled)
        self.assertFalse(cleaner.selected)
        self.assertIn("2 из 2",page.state.text())
        cleaner.query.clear()
        cleaner.action.setCurrentIndex(cleaner.action.findData(mi.RESTORE))
        self.assertTrue(cleaner.table.isRowHidden(2))
        cleaner.click_row(0,1)
        self.assertEqual(cleaner.selected,{ADS})
        with patch.object(Review,"exec",return_value=QDialog.DialogCode.Accepted):
            cleaner.review.click()
            self.idle()
        self.assertNotIn(ADS,phone.disabled)
        self.assertIn(ANALYTICS,phone.disabled)
        data = self.journal.path.read_text()
        self.assertNotIn(ADS,data)
        self.assertNotIn("DEMO_SERIAL",data)
        self.assertIn("mi_restore",data)
        page.set_devices(())
        self.assertIsNone(cleaner.snapshot)
        self.assertFalse(page.scan_mi.isEnabled())

    def test_mi_preview_layout_and_action_guard(self):
        from pro3.mi_cleaner_ui import Review
        from pro3 import mi_cleaner as mi
        page, phone = self.fake_android(2)
        page.scan_mi.click()
        self.idle()
        pane = page.cleaner
        pane.ads.click()
        for size in ((980,600),(1180,712),(1360,840)):
            self.w.resize(*size)
            self.app.processEvents()
            self.assertLessEqual(pane.action.geometry().right(),pane.panel.width())
            self.assertLess(pane.group.geometry().right(),pane.ads.geometry().left())
            self.assertLess(pane.query.geometry().right(),pane.group.geometry().left())
            self.assertLess(pane.review.geometry().bottom(),pane.panel.height())
            self.assertFalse(self.w.centralWidget().verticalScrollBar().isVisible())
        plan=mi.make_plan(pane.snapshot,mi.DISABLE,pane.selected)
        dialog = Review(pane,plan)
        dialog.show()
        self.app.processEvents()
        self.assertTrue(dialog.cancel.isDefault())
        self.assertFalse(dialog.accept_action.isDefault())
        dialog.reject()
        dialog.deleteLater()
        pane.action.setCurrentIndex(pane.action.findData(mi.REMOVE))
        self.assertFalse(pane.review.isEnabled())
        self.assertFalse(pane.selected)
        self.assertFalse(phone.changes)
        pane.action.setCurrentIndex(pane.action.findData(mi.RESTORE))
        self.assertFalse(pane.ads.isEnabled())

    def test_mi_refusal_unauthorized_and_rescan_after_guarded_abort(self):
        from pro3.mi_cleaner_ui import Review
        page, phone=self.fake_android(2)
        page.set_devices((d.Device("X","unauthorized"),))
        page.scan_mi.click()
        self.assertFalse(phone.commands)
        page.set_devices((phone.target,))
        page.scan_mi.click()
        self.idle()
        page.cleaner.ads.click()
        phone.user=10
        with patch.object(Review,"exec",return_value=QDialog.DialogCode.Accepted), \
                patch("pro3.mi_cleaner_ui.notice") as issue:
            page.cleaner.review.click()
            self.idle()
        issue.assert_called_once()
        self.assertNotIn("Изменения проверены",page.state.text())
        self.assertIsNone(page.cleaner.snapshot)
        self.assertFalse(phone.changes)

