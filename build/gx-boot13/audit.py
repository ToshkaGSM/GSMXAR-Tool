from pathlib import Path
import tempfile,sys,os
from contextlib import ExitStack
from unittest.mock import patch
from types import SimpleNamespace
from PyQt6.QtWidgets import QApplication,QLabel,QPushButton,QCheckBox,QComboBox,QTableWidget,QLineEdit,QPlainTextEdit,QWidget,QFrame,QGroupBox,QAbstractButton,QScrollArea,QDialog
from PyQt6.QtCore import QSettings,Qt,QRect,QTimer,QPoint,QProcess
from PyQt6.QtGui import QFont,QFontInfo,QFontMetricsF,QRawFont,QColor,QPixmap,QPainter
from PyQt6.QtTest import QTest
import json
base=Path(__file__).parent
kind=sys.argv[1]
width,height=map(int,sys.argv[2:4])
which=sys.argv[4:]
out=base/(kind+'-'+str(width)+'x'+str(height)+'-'+os.getenv('QT_SCALE_FACTOR','1'))
out.mkdir(exist_ok=True)
sandbox=tempfile.TemporaryDirectory()
os.environ["LOCALAPPDATA"]=sandbox.name
QSettings.setDefaultFormat(QSettings.Format.IniFormat)
QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, sandbox.name)
import mtk_pro_tool as ui
import auth_guard as auth
import pro_ui
import pro3
from pro3.graphics import set_motion
from pro3 import diagnostics as d
from pro3.shell import Palette
from pro3.help_ui import Guide
from pro3.records import Journal
if kind in ('old','ft','ftreg','ftseg','trial','trialb','trialc'):
    app=QApplication(['test','-platform','windows' if kind=='old' else 'windows:fontengine=freetype'])
    ui.setup_theme(app)
    if kind.startswith('trial') or kind=='ftseg':
        f=app.font()
        f.setStyleStrategy(QFont.StyleStrategy.PreferAntialias|QFont.StyleStrategy.NoSubpixelAntialias)
        f.setHintingPreference(QFont.HintingPreference.PreferVerticalHinting)
        f.setWeight(QFont.Weight.Medium)
        app.setFont(f)
        style=pro_ui.STYLE.replace("'Manrope','Segoe UI'; font-size:13px;", "'Manrope','Segoe UI'; font-size:13px; font-weight:500;")
        style=style.replace('#a0a4ad; font-size:12px;', '#aeb2bb; font-size:13px;').replace("font-weight:650","font-weight:600")
        style=style.replace("font-weight:750","font-weight:700").replace("font-size:10px","font-size:11px")
        style=style.replace("font-size:12px; font-weight:600;", "font-size:13px; font-weight:600;")
        if kind in ('trialb','trialc'):
            style=style.replace("font-size:12px;", "font-size:13px;")
        if kind=='trialc':
            style=style.replace("font-size:13px; font-weight:500;", "font-size:14px; font-weight:500;")
        if kind=='ftseg':
            style=style.replace("'Manrope','Segoe UI'", "'Segoe UI','Manrope'").replace("font-weight:500;","font-weight:400;")
        app.setStyleSheet(style)
else:
    app=pro_ui.create_application(['tests'])
app.setQuitOnLastWindowClosed(False)
print('testing',out,app.platformName(),app.primaryScreen().devicePixelRatio())
set_motion(False, persist=False)
checks=set()
images=0
details=[]
seenfaces={}
def audit(name,obj):
    global images
    if which and name not in which: return
    for _ in range(4): app.processEvents()
    pic=obj.grab()
    if not os.getenv('GX_AUDIT_SILENT'):
        assert pic.save(str(out/(name+'.png')))
    images+=1
    if isinstance(obj,ui.MTKToolWindow) and width>=980 and height>=600:
        frame=obj.centralWidget()
        if frame.horizontalScrollBar().isVisible() or frame.verticalScrollBar().isVisible():
            checks.add((name,"shell scroll", "", "", "", obj.shell.width(), obj.shell.height(), width,height))
    for item in obj.findChildren(QWidget):
        if not item.isVisible() or item.isWindow(): continue
        if not isinstance(item,(QLabel,QAbstractButton,QComboBox,QLineEdit,QPlainTextEdit,QTableWidget,QGroupBox)):continue
        txt=getattr(item,'text',lambda:'')() if not isinstance(item,QComboBox) else item.currentText()
        if not txt and not isinstance(item,(QTableWidget,QPlainTextEdit,QLineEdit)): continue
        rect=item.contentsRect()
        fm=item.fontMetrics()
        font=item.font()
        nm=item.objectName()
        cls=type(item).__name__
        face=item.fontInfo().family()
        desc=(face,font.pixelSize(),int(font.weight()),font.styleStrategy().value,font.hintingPreference().value)
        seenfaces[(cls,nm)]=desc
        info=[name,cls,nm,txt[:85],rect.width(),rect.height(),fm.horizontalAdvance(txt),fm.height(),*desc]
        details.append(info)
        def warn(msg):
            checks.add((name,msg,cls,nm,txt[:45],rect.width(),rect.height(),fm.horizontalAdvance(txt),fm.height()))
        if isinstance(item,QLabel):
            if item.wordWrap():
                need=item.heightForWidth(item.width())
                if need>item.height()+1:
                    warn('wrap cut '+str(need-item.height()))
            elif '\n' not in txt and (fm.horizontalAdvance(txt)>rect.width()+1 or fm.height()>rect.height()+1):
                warn('label cut')
        if isinstance(item,QAbstractButton):
            hint=item.sizeHint()
            if hint.width()>item.width()+1 and txt:
                warn('button width '+str(hint.width()-item.width()))
            if fm.height()>rect.height()+1 and txt:
                warn('button height')
        if isinstance(item,QComboBox):
            if fm.horizontalAdvance(txt)>item.width()-36 and txt and not item.toolTip():warn('combo cut')
    if name in ('settings','adb'):
        for item in obj.findChildren(QLabel):
            if not item.isVisible(): continue
            if item.text().startswith('Загрузите Android'):
                p=item.parentWidget()
                obj.grab(QRect(p.mapTo(obj,QPoint(0,0)),p.size())).save(str(out/'adb-card.png'))
            if item.text().startswith('После перезапуска показывать'):
                p=item.parentWidget()
                origin=item.mapTo(obj,QPoint(0,0))
                obj.grab(QRect(origin.x()-5,origin.y()-30,item.width()+10,item.height()+36)).save(str(out/'settings-note.png'))
def present(dlg,name):
    dlg.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    dlg.show()
    audit(name,dlg)
    dlg.reject()
    dlg.deleteLater()
def blocked(*args, **kwargs):
    raise AssertionError("Unexpected device or network access")
with ExitStack() as stack:
    for obj,attr,ret in [(ui.MTKToolWindow,"poll_com_ports",None),(ui.MTKToolWindow,"is_usbdk_installed",True),
                         (ui.MTKToolWindow,"is_libusb_installed",True),(ui,"usbdk_service_running",True),
                         (ui.FastbootCenterWidget,"check_device",None),(auth.GuardTransport,"post",None),
                         (auth,"get_device_key","test"),(auth,"channel_session",None),(auth,"get_pc_fingerprint",dict(hwid="FFFFFFFF-1234-4040-ABCD-000000000000",pc_name="WORKSHOP",username="Admin",os_info="Windows 11 Pro"))]:
        stack.enter_context(patch.object(obj,attr,return_value=ret))
    stack.enter_context(patch.object(d,'_invoke',side_effect=blocked))
    stack.enter_context(patch.object(QProcess,"start",side_effect=blocked))
    stack.enter_context(patch("serial.tools.list_ports.comports",side_effect=blocked))
    stack.enter_context(patch("socket.create_connection",side_effect=blocked))
    stack.enter_context(patch('pro3.records.Journal',return_value=Journal(path=Path(sandbox.name)/"journal.json",settings=QSettings(sandbox.name+"/prefs.ini",QSettings.Format.IniFormat))))
    w=ui.MTKToolWindow(offline=False)
    w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    w.resize(width,height)
    w.show()
    app.processEvents()
    print('size',w.width(),w.height(), 'content',w.shell.width(),w.shell.height())
    names=('mtk','fastboot','spft','sprd','home','adb','file','history','settings')
    for i,name in enumerate(names):
        w.switch_mode(i)
        app.processEvents()
        audit(name,w)
        if not which or 'help-'+name in which:present(Guide(w),'help-'+name)
        if name=='mtk' and (not which or any(x.startswith("preloader") for x in which)):
            from pro3.preloader_ui import ProfileDialog
            w.chk_preloader.setChecked(True)
            picker=w.preloader_picker
            dlg=ProfileDialog(w)
            dlg.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
            dlg.resize(min(910,width-35),min(645,height-54))
            dlg.show()
            app.processEvents()
            audit("preloader-list",dlg)
            dlg.search.setText("dandelion")
            for idx, row in enumerate(dlg.model.rows):
                if row.stock and "Redmi 9A" in row.title and "Global" in row.title:
                    dlg.table.setCurrentIndex(dlg.model.index(idx,0))
                    break
            assert dlg.current()
            audit("preloader-search",dlg)
            picker.select(dlg.current())
            dlg.close()
            dlg.deleteLater()
            audit('preloader',w)
            w.chk_preloader.setChecked(False)
        if name=='mtk' and (not which or 'drivers' in which):
            from pro3.bootloader_ui import BootloaderDialog
            from pro3 import bootloader as bl
            dlg=BootloaderDialog(w)
            dlg.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
            dlg.resize(min(836,width-24), min(592,height-36))
            dlg.show()
            app.processEvents()
            audit('boot-none',dlg)
            raw={"product":"demo", "unlocked":"no", "is-userspace":"no", "current-slot":"a","slot-count":"2",
                 "version-bootloader":"1.0.4-demo","secure":"yes","snapshot-update-status":"none",
                 "slot-successful:a":"yes", "slot-unbootable:a":"no","slot-retry-count:a":"7",
                 "slot-successful:b":"no","slot-unbootable:b":"no","slot-retry-count:b":"3",
                 "battery-soc-ok":"yes", "max-download-size":"0x10000000"}
            for p,size in (("boot_a",64),("boot_b",64),("dtbo_a",32),("dtbo_b",32),("init_boot_a",8),("init_boot_b",8),("recovery",128),("super",9120),("system_a",2400),("userdata",110120),("vendor_a",1040),("vendor_b",1040)):
                raw["partition-size:"+p]=hex(size*1048576)
                raw["partition-type:"+p]="ext4" if p.startswith(("system","vendor")) else "f2fs" if p=="userdata" else "raw"
                raw["is-logical:"+p]="yes" if p.startswith(("system","vendor")) else "no"
            dlg.render(bl.snapshot("TEST-123",raw,True))
            dlg.message("Проверка завершена. На телефоне ничего не изменено.", "#62dcb0")
            audit('boot',dlg)
            dlg.switch(1)
            audit('slots',dlg)
            dlg.switch(0)
            dlg.review("unlock")
            audit('boot-unlock',dlg)
            dlg.back()
            dlg.render(bl.snapshot("TEST-123",dict(raw,unlocked="yes"),True))
            dlg.review('lock')
            audit('boot-lock',dlg)
            dlg.back()
            dlg.render(bl.snapshot("TEST-123",dict(raw,**{'is-userspace':'yes'}),None))
            audit('boot-fastbootd',dlg)
            dlg.reject()
            dlg.deleteLater()
            from pro3.brom_ui import DriverDialog
            with patch('pro3.brom.staged',return_value=False):
                present(DriverDialog(w),'brom')
            with patch('pro3.brom.staged',return_value=True), patch('pro3.brom.cached',return_value=True):
                present(DriverDialog(w),'brom-ready')
            picker=w.mtk_agents.agent
            picker.popup.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
            picker.showPopup()
            audit('mtk-agents',picker.popup)
            picker.hidePopup()
            w.lbl_soc_val.setText("MT6765/MT8768t   ·   0x766")
            w.lbl_soc_dot.setStyleSheet("color:#6be3bd")
            w.mtk_agents.detected('MT6765/MT8768t','0x766')
            audit('mtk-detect',w)
            w.mtk_agents.forget_detection()
            w.clear_log_and_soc()
            w.mtk_agents.agent.setCurrentIndex(w.mtk_agents.agent.count()-1)
            audit('mtk-universal',w)
            w.mtk_agents.agent.setCurrentIndex(0)
            w.drivers.setChecked(True)
            audit('drivers',w)
            w.drivers.setChecked(False)
            for op in range(w.combo_op.count()):
                w.combo_op.setCurrentIndex(op)
                audit('mtk-'+str(op),w)
                if op in (1,3):
                    w.chk_chain.setChecked(True)
                    audit('mtk-chain-'+str(op),w)
                    w.chk_chain.setChecked(False)
            w.combo_op.setCurrentIndex(0)
            w.txt_log.bar.show()
            audit('mtk-search',w)
            w.txt_log.bar.hide()
        elif name=='spft':
            w.spft_page.detected("MT6789/MT8781V","0x1208")
            w.spft_page.set_device("MT6789/MT8781V   ·   0x1208")
            audit("spft-detect",w)
            w.spft_page.forget_detection()
            w.spft_page.clear_log()
            w.spft_page.btn_sub_health.click()
            audit('spft-health',w)
            w.spft_page.btn_sub_flash.click()
            picker=w.spft_page.agent
            picker.popup.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
            picker.showPopup()
            audit('agents',picker.popup)
            picker.hidePopup()
            from pro3.plan_ui import Row,PlanDialog
            present(PlanDialog(w,"План операции", "Прошивка Android_scatter.txt",[
                Row("boot","boot.img",1024**2,"Запись"),
                Row("system","system.img",2000000000,"Запись"),
                Row("userdata","userdata.img",200000000,"Замена данных",True)]),'plan')
            for g,screen in ((w.spft_page.grid,"scatter-list"),):
                g.replace([(n,n,t,n+".img","Выбрано",True,"Тест",False) for n,t in (('boot',1024),('recovery',4096),('super',30000000))])
                audit(screen,w)
                g.replace([])
        elif name=='sprd':
            g=w.sprd_page.grid
            g.replace([(n,n,t,n+".img","Выбрано",True,"Тест",False) for n,t in (('boot',1024),('recovery',4096),('super',30000000))])
            audit('pac-list',w)
            g.replace([])
        elif name=='fastboot':
            w.fb_page.txt_log.bar.show()
            audit('fastboot-search',w)
            w.fb_page.txt_log.bar.hide()
        elif name=='file':
            path=Path(sandbox.name)/"Пример образа для проверки.img"
            path.write_bytes(b'TEST'*1256)
            w.analyzer.open(path)
            for _ in range(100):
                if not w.analyzer.busy:break
                QTest.qWait(20)
            audit('result',w)
            if not which or any(s.startswith(("zip-","payload")) for s in which):
                from dataclasses import replace
                import zipfile
                from pro3 import zip_index as zi
                from pro3.zip_browser import TextPreview
                from pro3.inspect_file import analyze
                sys.path.insert(0,str(Path.cwd()/"tests"))
                import test_gx_payload as payload_sample
                from pro3 import payload
                import io,struct
                fixture,_=payload_sample.sample(extra=True)
                w.analyzer.reset()
                demo=Path(sandbox.name)/"FLEURGlobal_OS1.0.9.0.TKEMIXM_DEMO.zip"
                with zipfile.ZipFile(demo,"w",compression=zipfile.ZIP_DEFLATED) as z:
                    z.writestr("META-INF/com/android/metadata","ota-type=AB\npre-device=giuliac\npost-sdk-level=36\n")
                    z.writestr("META-INF/com/android/metadata.pb",b"1234")
                    z.writestr("META-INF/com/android/otacert",b"demo")
                    z.writestr("META-INF/com/google/android/update-binary",b"demo")
                    z.writestr("firmware-update/boot.img",b"sample")
                    z.writestr("firmware-update/dtbo.img",b"sample")
                    z.writestr("payload.bin",fixture,compress_type=zipfile.ZIP_STORED)
                    z.writestr("payload_properties.txt","FILE_SIZE=3919804231\n")
                    z.writestr("care_map.pb",b"demo123")
                    z.writestr("apex_info.pb",b"demo")
                    z.writestr("README.txt","GSMXAR Tool 1.2")
                a=analyze(demo)
                item=a.directory.members[0]
                browser=w.analyzer.browser
                if not which or "zip-preview" in which:
                    dialog=TextPreview(browser,demo,a.identity,item)
                    for _ in range(40):
                        if dialog.copy.isEnabled():break
                        QTest.qWait(20)
                    present(dialog,'zip-preview')
                d0=a.directory
                size=3919804231
                def adjust(e):
                    return replace(e,size=size,packed=size) if e.path=="payload.bin" else e
                d1=zi.Directory(True,tuple(map(adjust,d0.members)),{k:tuple(map(adjust,v)) for k,v in d0.children.items()},d0.size+size,0)
                manifest=Path("build/gx-library/fleur_global.manifest").read_bytes()
                real=payload.read(io.BytesIO(struct.pack(">4sQQI",b"CrAU",2,len(manifest),0)+manifest),size,entry=adjust(a.ota.entry))
                a=replace(a,directory=d1,note=d1.summary,kind=d1.kind,identity=(0,0,size+500,0),ota=real)
                w.analyzer.watch.stop()
                w.analyzer.path=demo
                w.analyzer.title.setText(demo.name)
                w.analyzer.subtitle.setText("D:/Firmware/POCO")
                w.analyzer.success(a)
                w.analyzer.watch.stop()
                w.analyzer.state.setText("Файл прочитан за 32,1 с   ·   Пример архива")
                audit('zip-root',w)
                w.analyzer.ota_tab.click()
                panel=w.analyzer.ota
                for j,part in enumerate(panel.rows):
                    if part.name in ("boot","dtbo","vendor_boot","init_boot","vbmeta") and not part.reason:
                        panel.table.item(j,0).setCheckState(Qt.CheckState.Checked)
                audit("payload-zip",w)
                panel.query.setText("boot")
                audit("payload-filter",w)
                panel.query.clear()
                w.analyzer.files_tab.click()
                browser.navigate("META-INF/com/android/")
                browser.table.setCurrentIndex(browser.model.index(0,0))
                audit('zip-folder',w)
                browser.query.setText("img")
                browser.refresh()
                audit('zip-search',w)
                browser.query.setText("nothing")
                browser.refresh()
                audit('zip-empty',w)
                w.analyzer.show_files(False)
                audit('zip-hash',w)
                w.analyzer.reset()
                a=replace(a,directory=None,note=real.summary,kind="Android OTA Payload",identity=(0,0,size,0),ota=replace(real,entry=None),route=None)
                w.analyzer.title.setText("payload.bin")
                w.analyzer.success(a)
                w.analyzer.watch.stop()
                w.analyzer.state.setText("Файл прочитан за 28,7 с   ·   Пример OTA")
                panel.query.setText("boot")
                panel.all.click()
                panel.query.clear()
                audit("payload",w)
                panel.completed(payload.Result(Path("D:/Firmware/POCO/GSMXAR_Payload_DEMO"),{},0))
                audit("payload-ready",w)
                w.analyzer.reset()
            w.journal.recent(path,6)
            w.switch_mode(4)
            audit('recent',w)
        elif name=='adb':
            w.adb_page.set_devices((d.Device("EXAMPLE","device","Xiaomi 14"),))
            w._port_status()
            w.adb_page.show_report(d.make_report(dict(model="Xiaomi 14", brand="Xiaomi", sdk="35", release="15",
                screen="Physical size: 1080x2400", slot="_a", patch="2025-03-05", device="houji",
                platform="pineapple", abi="arm64-v8a", build="AP4A.250305.002", battery="level: 81\nscale: 100\ntemperature: 315\nvoltage: 4100\nstatus: 2",
                memory="MemTotal: 7689912 kB\nMemAvailable: 3524768 kB\n",
                data="/dev/block/dm-9 117440512 19731823 97017333 25% /data")))
            audit('report',w)
            w.adb_page.open_tool(1)
            cmd=w.adb_page.console
            cmd.log.appendPlainText("[16:25:54]   adb shell getprop ro.product.model\nXiaomi 14\n")
            cmd.log.appendPlainText("[16:26:03]   adb shell df -k /data\n/data   ·   stat\nВсего       225.0 ГБ\nЗанято      104.3 ГБ  (46%)\nДоступно    117.2 ГБ\n")
            cmd.log.appendPlainText("[16:26:15]   adb shell wm size\nPhysical size: 1200x2670\n")
            cmd.info.setText("Готово")
            cmd.edit.setText("shell date")
            w.adb_page.status("Команда выполнена.", "ok")
            for j in range(cmd.group.count()):
                cmd.group.setCurrentIndex(j)
                audit('commands'+str(j),w)
            if not which or "help-commands" in which:present(Guide(w),'help-commands')
            from pro3 import mi_cleaner as mi
            from pro3.mi_cleaner_ui import Review
            w.adb_page.open_tool(2)
            audit('mi',w)
            cleaner=w.adb_page.cleaner
            ident=mi.Identity(w.adb_page.devices[0],"Xiaomi","Xiaomi 14",0,"build-test")
            entries=tuple(mi.Entry(pkg.package, mi.DISABLED if j in (4,13) else mi.ABSENT if j==12 else mi.ACTIVE) for j,pkg in enumerate(mi.APPS))
            cleaner.display(mi.Snapshot(ident,entries))
            cleaner.select_ads()
            w.adb_page.status("Список обновлён. Отметьте нужные приложения.", "ok")
            audit('cleaner',w)
            if not which or "review" in which:present(Review(cleaner,mi.make_plan(cleaner.snapshot,mi.DISABLE,cleaner.selected)),'review')
            cleaner.action.setCurrentIndex(2)
            audit("restore",w)
            if not which or 'help-mi' in which:present(Guide(w),'help-mi')

            import zipfile
            from pro3 import recovery as rc, recovery_zip as rz, recovery_flash as rf
            from pro3.recovery_review import Review
            from dataclasses import replace
            p=w.adb_page
            p.open_tool(3)
            r=p.recovery
            empty=(d.Device("EXAMPLE","device","POCO X3 Pro"),)
            recovery=d.Device("DEMO","recovery","POCO X3 Pro","58","vayu")
            sideload=d.Device("DEMO","sideload","","59")
            p.set_devices(())
            audit("recovery-start",w)
            p.set_devices(empty)
            audit("recovery-android",w)
            p.set_devices((recovery,))
            audit("recovery-empty",w)
            profile=rc.Profile(recovery, True,True,'vayu','POCO X3 Pro','3.7.1_12-0','','','83 %')
            r.profile=profile
            p.describe()
            r.log.appendPlainText("[12:08:15]   info\n"+profile.summary()+"\n\n[12:08:21]   adb shell df -h\nFilesystem        Size   Used   Avail   Use%   Mounted on\n/dev/block/dm-3   110G    38G     72G    35%   /data\n/dev/block/sda7   384M    43M    341M    11%   /cache")
            p1=Path(sandbox.name)/'lineage-22.2-vayu-demo.zip'
            with zipfile.ZipFile(p1,'w') as z:
                z.writestr(rz.INSTALLER,b"TEST FIXTURE")
                z.writestr(rz.META,b"pre-device=vayu|bhima")
            pkg=rz.inspect(p1)
            p1=Path("D:/Firmware/POCO")/p1.name
            pkg=replace(pkg,path=p1,identity=(0,0,1614532423,0))
            r._add(pkg)
            r.files.setCurrentRow(0)
            r.refresh_controls()
            audit("recovery-single",w)
            for name,size in [('MindTheGapps-15.0-arm64-demo.zip',454324225),('Add-ons-vayu-demo.zip',18456744)]:
                r._add(replace(pkg,path=p1.with_name(name),identity=(0,0,size,0),targets=()))
            r.mode.setCurrentIndex(1)
            r.refresh_controls()
            audit("recovery",w)
            print('rec layout',w.width(), w.height(),r.left.size(),r.right.size(),r.files.size(),r.hint.size(),r.log.size())
            if not which or "rec-review" in which:
                a=rf.Plan(pkg,profile,rf.INSTALL,'/sdcard','a3d4c57979',78846020000)
                present(Review(r,a),'rec-review')
                present(Review(r,replace(a,package=replace(pkg, wipe=True,incremental=True,path=p1.with_name("very-long-name"*12+".zip")))),'rec-wipe')
                present(Review(r,replace(a,profile=rc.Profile(sideload),method=rf.SIDE,folder='')),'rec-side-plan')
                present(Review(r,replace(a,method=rf.COPY)),'rec-copy')
            r.log.show_query()
            audit("recovery-search",w)
            r.log.hide_query()
            p.set_devices((sideload,))
            r.log.appendPlainText("\n[12:10:01]   ADB Sideload   ·   lineage-22.2-vayu-demo.zip\n[12:10:05]   ADB Sideload · Оценка передачи, не процент установки")
            p.begin("ADB Sideload · Оценка передачи, не процент установки   ·   47 %")
            p.stop.setText(" Прервать ADB")
            p.bar.setValue(47)
            r.info.setText("47 %")
            audit("recovery-transfer",w)
            p.finish()
            p.describe()
            audit("recovery-side",w)
            r.mode.setCurrentIndex(2)
            p.set_devices((recovery,))
            r._mark("Проверить","warn")
            audit("recovery-copy",w)
            r._add(replace(pkg, path=p1.with_name("Помощь-прошивка-длинное-имя-"*5+".zip"),wipe=True))
            r.files.setCurrentRow(r.files.count()-1)
            p.status("Телефон отключился. Проверьте, завершилась ли установка на телефоне. Повторите поиск.", "warn")
            audit("recovery-long",w)
            if not which or "help-recovery" in which:present(Guide(w),'help-recovery')

    if not which or "palette" in which:present(Palette(w),'palette')
    from PyQt6.QtWidgets import QMessageBox, QProgressDialog
    dlg=QMessageBox(w)
    dlg.setOption(QMessageBox.Option.DontUseNativeDialog,True)
    dlg.setText("Доступна GSMXAR Tool 1.2")
    dlg.setInformativeText("В ADB добавлены рекавери, установка ZIP и быстрые команды. Программа перезапустится. Предыдущая версия останется рядом с расширением .old.")
    dlg.addButton("Обновить", QMessageBox.ButtonRole.AcceptRole)
    dlg.addButton("Отмена", QMessageBox.ButtonRole.RejectRole)
    present(dlg,"update")
    progress=QProgressDialog("Загрузка   ·   44 МБ / 86 МБ", "Отмена", 0, 1000, w)
    progress.setMinimumWidth(420)
    progress.setValue(510)
    present(progress,"progress")
    w.close()
    if not which or "guard" in which or "offline" in which:
        screen=SimpleNamespace(name=lambda:"",availableGeometry=lambda: QRect(0,0,width,height))
        with patch.object(auth.AuthGateDialog,"screen",return_value=screen):
            dlg=auth.AuthGateDialog(offline=False)
            dlg.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
            dlg.receive({"status":"ready"})
            dlg.show()
            audit('guard',dlg)
            dlg.open_offline()
            audit('offline',dlg)
            dlg.reject()
    app.processEvents()
outfile=out/'status.json'
outfile.write_text(json.dumps({'checks':sorted(checks),'images':images,'labels':details},ensure_ascii=False,indent=2),'utf8')
print('screens',images,'controls',len(details),'checks',len(checks))
for key,val in seenfaces.items():
    if key[1] in ('muted','note','micro','strong','section','overline','chip','navVersion','key','brand') or key[0]=='Button' and not key[1]:
        print(key,val)
seen=set()
for k in sorted(checks):
    if k[1:5] not in seen and len(seen)<38:
        print(k)
        seen.add(k[1:5])
sandbox.cleanup()
