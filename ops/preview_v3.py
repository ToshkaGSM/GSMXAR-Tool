"""Offscreen UI fixture. No sockets, no driver probes or device commands."""
import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"
import sys
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtWidgets import QApplication
from PyQt6.QtTest import QTest
import mtk_pro_tool as ui
import auth_guard as auth

app = QApplication.instance() or QApplication(["MTK Tests"])
from PyQt6.QtGui import QFontDatabase, QFont
for face in ("segoeui", "seguisb", "segoeuib", "consola", "consolab", "seguisym", "seguiemj"):
    QFontDatabase.addApplicationFont("C:/Windows/Fonts/"+face+".ttf")
app.setFont(QFont("Segoe UI", 10))
app.setQuitOnLastWindowClosed(False)
ui.setup_theme(app)
out = Path("build/preview3")
out.mkdir(parents=True, exist_ok=True)
prefix = sys.argv[1] if len(sys.argv)>1 else "preview"
size = int(sys.argv[2]) if len(sys.argv)>2 else 1350
height = int(sys.argv[3]) if len(sys.argv)>3 else 823
with (patch.object(ui.MTKToolWindow,"poll_com_ports"), patch.object(ui.MTKToolWindow,"is_usbdk_installed",return_value=True),
      patch.object(ui.MTKToolWindow,"is_libusb_installed",return_value=True), patch.object(ui,"usbdk_service_running",return_value=True),
      patch.object(ui.FastbootCenterWidget,"check_device"), patch.object(auth.GuardTransport,"post"),
      patch.object(auth,"get_device_key",return_value="test"),
      patch.object(auth,"get_pc_fingerprint",return_value=dict(hwid="71716AA1-952B-40E2-9A3A-100000000000",pc_name="WORKSHOP",username="Admin",os_info="Windows 11 Pro"))):
    w = ui.MTKToolWindow(offline=True)
    w.resize(size,height)
    w.show()
    app.processEvents()
    def capture(name, obj=w, wait=370):
        QTest.qWait(wait)
        print(name, obj.width(), obj.height())
        obj.grab().save(str(out / f"{prefix}-{name}.png"))
    capture("mtk")
    w.switch_mode(1)
    capture("fastboot")
    w.switch_mode(2)
    capture("spftempty")
    w.spft_page.agent.showPopup()
    capture("agents", w.spft_page.agent.popup)
    w.spft_page.agent.hidePopup()
    merlin = next(Path("D:/").glob("merlin_global*/images/*scatter.txt"), None)
    if merlin:
        w.spft_page.edit_scatter.setText(str(merlin))
        w.spft_page.load_scatter_file(str(merlin))
        capture("spft", wait=900)
    if hasattr(w, "sprd_page"):
        w.switch_mode(3)
        capture("sprd")
        sample = Path("build/v3-samples/s30.pac")
        if sample.is_file():
            w.sprd_page.open_package(sample)
            capture("pac", wait=1050)
    w.close()
    dlg = auth.AuthGateDialog(offline=False)
    dlg.receive({"status":"ready"})
    dlg.show()
    capture("guard", dlg)
    dlg.reject()
