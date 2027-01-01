import os
import sys
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
from PyQt6.QtCore import Qt
os.environ['MTKGUARD_URL']='http://127.0.0.1:1'
from PyQt6.QtWidgets import QApplication
import auth_guard as auth
app=QApplication([])
from pro_ui import setup_theme
setup_theme(app)
auth.get_pc_fingerprint=lambda:dict(pc_name="SERVICE-PC",username="User",os_info="Windows 11 Pro",hwid="00000000-0000-0000-0000-000000000000")
auth.get_device_key=lambda:"abcdef"*8
def save(w,name):
    for i in range(4):app.processEvents()
    print(name, w.width(), w.height(), "min", w.minimumSizeHint().width(), w.minimumSizeHint().height())
    w.grab().save("build/redesign/"+name+".png")
w=auth.AuthGateDialog()
w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen); w.show()
w.poll.stop()
w.receive({"status":"pending","req_id":"c734fd26"})
save(w,"online")
w.open_offline()
save(w,"offline")
w.reject()
if "main" in sys.argv:
    import mtk_pro_tool as m
    m.MTKToolWindow.poll_com_ports=lambda self:None
    m.FastbootCenterWidget.check_device=lambda *a,**kw:None
    main=m.MTKToolWindow(offline=True)
    main.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen); main.show()
    save(main,"mtk")
    for idx,name in [(1,"fb"),(2,"spft")]:
        main.switch_mode(idx)
        save(main,name)
    main.resize(1000,640)
    save(main,"smallspft")
    main.switch_mode(0)
    main.combo_op.setCurrentIndex(1)
    save(main,"smallmtk")
    main.close()

