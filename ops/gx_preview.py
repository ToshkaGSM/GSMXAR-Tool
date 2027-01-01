"""Offscreen UI fixture. No sockets, no driver probes or device commands."""
import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"
import sys
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtWidgets import QApplication
from PyQt6.QtTest import QTest
import tempfile
from PyQt6.QtCore import QSettings
sandbox = tempfile.TemporaryDirectory()
os.environ["LOCALAPPDATA"] = sandbox.name
QSettings.setDefaultFormat(QSettings.Format.IniFormat)
QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, sandbox.name)
import mtk_pro_tool as ui
import auth_guard as auth

app = QApplication.instance() or QApplication(["MTK Tests"])
from PyQt6.QtGui import QFontDatabase
for face in ("segoeui", "seguisb", "segoeuib", "consola", "consolab", "seguisym", "seguiemj"):
    QFontDatabase.addApplicationFont("C:/Windows/Fonts/"+face+".ttf")

app.setQuitOnLastWindowClosed(False)
ui.setup_theme(app)
out = Path("build/gx-preview")
out.mkdir(parents=True, exist_ok=True)
prefix = sys.argv[1] if len(sys.argv)>1 else "preview"
size = int(sys.argv[2]) if len(sys.argv)>2 else 1350
height = int(sys.argv[3]) if len(sys.argv)>3 else 823
with (patch.object(ui.MTKToolWindow,"poll_com_ports"), patch.object(ui.MTKToolWindow,"is_usbdk_installed",return_value=True),
      patch.object(ui.MTKToolWindow,"is_libusb_installed",return_value=True), patch.object(ui,"usbdk_service_running",return_value=True),
      patch.object(ui.FastbootCenterWidget,"check_device"), patch.object(auth.GuardTransport,"post"),
      patch.object(auth,"get_device_key",return_value="test"),
      patch.object(auth,"get_pc_fingerprint",return_value=dict(hwid="71716AA1-952B-40E2-9A3A-100000000000",pc_name="WORKSHOP",username="Admin",os_info="Windows 11 Pro"))):
    from pro3.graphics import set_motion
    from pro3 import diagnostics as d
    from pro3.shell import Palette
    only = sys.argv[4:]
    set_motion(False, persist=False)
    w = ui.MTKToolWindow(offline=True)
    w.resize(size,height)
    w.show()
    app.processEvents()
    def capture(name, obj=w, wait=75):
        if only and name not in only:
            return
        QTest.qWait(wait)
        print(name, obj.width(), obj.height())
        shot = obj.grab()
        if not shot.save(str(out / f"{prefix}-{name}.png")):
            raise OSError("Preview save failed")
    def wanted(*names):
        return not only or any(n in only for n in names)
    capture("home")
    if wanted("guide"):
        from pro3.help_ui import Guide
        w.switch_mode(2)
        guide = Guide(w)
        guide.show()
        capture("guide",guide)
        guide.reject()
        w.switch_mode(4)
    if wanted("palette"):
        palette = Palette(w)
        palette.show()
        capture("palette", palette)
        palette.reject()
    for i, name in enumerate(("mtk","fastboot","spftempty","sprd","home","adb","file","history","settings")):
        if i!=4 and wanted(name):
            w.switch_mode(i)
            capture(name)
    if wanted("agents","spft","pac","recent"):
        w.switch_mode(2)
        if wanted("agents"):
            w.spft_page.agent.showPopup()
            capture("agents", w.spft_page.agent.popup)
            w.spft_page.agent.hidePopup()
        merlin = next(Path("D:/").glob("merlin_global*/images/*scatter.txt"), None)
        if merlin:
            w.spft_page.load_scatter_file(str(merlin))
            for _ in range(400):
                if not w.spft_page.busy: break
                QTest.qWait(20)
            capture("spft")
        sample = Path("build/v3-samples/s30.pac")
        if sample.is_file():
            w.switch_mode(3)
            w.sprd_page.open_package(sample)
            for _ in range(400):
                if not w.sprd_page.busy: break
                QTest.qWait(20)
            capture("pac")
    if wanted("report","recent","rows"):
        w.switch_mode(5)
        w.adb_page.set_devices((d.Device("EXAMPLE","device","Pixel 8"),))
        w._port_status()
        w.adb_page.show_report(d.make_report(dict(model="Pixel 8", brand="Google", sdk="35", release="15",
           screen="Physical size: 1080x2400", slot="_a", patch="2025-03-05", device="shiba",
           platform="zuma", abi="arm64-v8a", build="AP4A.250305.002", battery="level: 81\nscale: 100\ntemperature: 315\nvoltage: 4100\nstatus: 2",
           memory="MemTotal: 7689912 kB\nMemAvailable: 3524768 kB\n",
           data="/dev/block/dm-9 117440512 19731823 97017333 25% /data")))
        capture("report")
    if wanted("cmd","terminal","mi","cleaner","mi-review","restore","quick"):
        from pro3 import mi_cleaner as mi
        from pro3.mi_cleaner_ui import Review
        w.switch_mode(5)
        device = d.Device("DEMO","device","Xiaomi 14")
        w.adb_page.set_devices((device,))
        w.adb_page.open_tool(1)
        capture("terminal")
        cmd = w.adb_page.console
        cmd.log.appendPlainText("[16:25:54]   adb shell getprop ro.product.model\nXiaomi 14\n")
        cmd.log.appendPlainText("[16:26:03]   adb shell df -k /data\n/data   ·   stat\nВсего       225.0 ГБ\nЗанято      104.3 ГБ  (46%)\nДоступно    117.2 ГБ\n")
        cmd.log.appendPlainText("[16:26:15]   adb shell wm size\nPhysical size: 1200x2670\n")
        cmd.info.setText("Готово")
        cmd.edit.setText("shell date")
        w.adb_page.status("Команда выполнена.", "ok")
        capture("cmd")
        cmd.group.setCurrentIndex(2)
        capture("quick")
        w.adb_page.open_tool(2)
        capture("mi")
        cleaner = w.adb_page.cleaner
        ident = mi.Identity(device,"Xiaomi","Xiaomi 14",0,"build-test")
        entries = tuple(mi.Entry(app.package, mi.DISABLED if i in (4,13) else mi.ABSENT if i==12 else mi.ACTIVE)
                        for i, app in enumerate(mi.APPS) if i not in (1,6,8,17))
        cleaner.display(mi.Snapshot(ident, entries))
        cleaner.select_ads()
        w.adb_page.status("Список обновлён. Отметьте нужные приложения.", "ok")
        capture("cleaner")
        if wanted("mi-review"):
            dialog = Review(cleaner, mi.make_plan(cleaner.snapshot, mi.DISABLE, cleaner.selected))
            dialog.show()
            capture("mi-review", dialog)
            dialog.reject()
        cleaner.action.setCurrentIndex(2)
        capture("restore")
    if wanted("result","recent","rows"):
        w.dispatch_file((Path.cwd()/"mtkclient/Loader/MTK_DA_V5.bin"),6)
        for _ in range(100):
            if not w.analyzer.busy: break
            QTest.qWait(20)
        if w.analyzer.result:
            w.analyzer.expected.setText(w.analyzer.result.sha)
        capture("result")
        w.switch_mode(7)
        capture("rows")
        w.switch_mode(4)
        capture("recent")
    w.close()
    if wanted("guard","offline"):
        from PyQt6.QtCore import QRect
        from types import SimpleNamespace
        screen = SimpleNamespace(name=lambda:"",availableGeometry=lambda: QRect(0,0,size,height))
        preview = patch.object(auth.AuthGateDialog,"screen",return_value=screen)
        preview.start()
        dlg = auth.AuthGateDialog(offline=False)
        dlg.receive({"status":"ready"})
        dlg.show()
        capture("guard", dlg)
        if wanted("offline"):
            dlg.open_offline()
            capture("offline", dlg)
        dlg.reject()
        preview.stop()
    app.processEvents()
    sandbox.cleanup()
