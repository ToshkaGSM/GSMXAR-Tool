"""Record the actual Qt UI, with an explicit demo Android report and offline firmware samples.
Requires ffmpeg (imageio-ffmpeg installed only in build/gx-video). No live USB, Guard or drivers.
"""
import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QT_SCALE_FACTOR"] = "1"
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

from PyQt6.QtCore import QSettings, QAbstractAnimation, QVariantAnimation
from PyQt6.QtGui import QImage, QFontDatabase
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

root = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/"tests"))
from pro3 import VERSION
out = root/"dist"/("GSMXAR-"+VERSION)
out.mkdir(parents=True,exist_ok=True)
width,height,fps = 1360,840,25
sys.path.insert(0,str(root/"build/gx-video"))
import imageio_ffmpeg


def record(app, window, dest):
    from pro3 import diagnostics as d
    from pro3.graphics import set_motion
    tmp = dest.with_name("demo-gx-recording.mp4")
    cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-f", "rawvideo",
           "-pixel_format", "rgba", "-video_size", f"{width}x{height}", "-framerate", str(fps),
           "-i", "pipe:0","-an", "-c:v", "libx264", "-threads", "4","-preset", "medium",
           "-pix_fmt","yuv420p","-crf","15","-movflags","+faststart","-y",str(tmp)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    def emit(n=1):
        app.processEvents()
        img = window.grab().toImage().convertToFormat(QImage.Format.Format_RGBA8888)
        assert img.width()==width and img.height()==height
        raw = img.constBits().asstring(img.sizeInBytes())
        for _ in range(n):
            proc.stdin.write(raw)

    def settle():
        for _ in range(600):
            if window.available():
                break
            QTest.qWait(20)
        assert window.available()
        app.processEvents()

    def animate(frames=8):
        running = [a for a in window.findChildren(QVariantAnimation)
                   if a.state()==QAbstractAnimation.State.Running]
        for anim in running:
            anim.pause()
        for i in range(frames):
            for anim in running:
                anim.setCurrentTime(min(anim.duration(), (i+1)*1000//fps))
            emit()
        for anim in running:
            if anim.state()!=QAbstractAnimation.State.Stopped:
                anim.setCurrentTime(anim.duration())
                anim.stop()
        window.stacked_widget.end()
        window.adb_page.tools.end()
        window.shell.rail.sync_marker()

    def switch(page):
        window.switch_mode(page)
        animate()
        assert window.stacked_widget.currentIndex()==page

    def snapshot(file):
        assert window.grab().save(str(out/file))
    try:
        hero = window.home.hero
        hero.timer.stop()
        hero.step = 0
        hero.update()
        emit(10)
        for _ in range(hero.target):
            hero.advance()
            emit()
        snapshot("GSMXAR-Tool.png")
        emit(36)
        from test_v3_firmware import sample_scatter
        from test_v3_pac import make_pac
        workspace = Path(os.environ["LOCALAPPDATA"])
        sample_scatter(workspace)
        for page,path in [(2,workspace/"тест scatter.txt"), (3,make_pac(workspace/"T610-demo.pac"))]:
            if not path or not path.is_file():
                continue
            tile = window.home.tiles[page]
            if page==2:
                tile._hover(True)
                animate(5)
                tile._hover(False)
                switch(2)
                emit(14)
                window.spft_page.load_scatter_file(str(path))
                settle()
                assert window.spft_page.grid.plan_rows()
                snapshot("SP-Flash-Tool.png")
                emit(40)
                search = window.spft_page.grid.search
                for c in "boot":
                    search.setText(search.text()+c)
                    emit(3)
                emit(18)
                search.clear()
            else:
                switch(3)
                emit(10)
                window.sprd_page.open_package(path)
                settle()
                snapshot("SPRD-Flasher.png")
                emit(44)
        switch(6)
        window.dispatch_file(root/"mtkclient/Loader/MTK_DA_V5.bin",6)
        settle()
        assert window.analyzer.result
        emit(12)
        window.analyzer.expected.setText(window.analyzer.result.sha)
        emit(32)
        snapshot("File-Analyzer.png")
        switch(5)
        emit(15)
        adb = window.adb_page
        from test_gx_adb import FakeAndroid
        from pro3 import mi_cleaner as mi
        phone = FakeAndroid()
        phone.known.update(app.package for app in mi.APPS if app.group != mi.PARTNERS and app.package != mi.APPS[1].package)
        phone.stat = "4096:58982400:31638528:30724096"
        phone.df = ""
        adb.set_devices((phone.target,))
        window._port_status()
        adb.show_report(d.make_report(dict(model="POCO Demo",brand="Xiaomi",sdk="37",release="17",
                        screen="Physical size: 1280x2772",slot="_b",patch="2026-11-01",device="demo",
                        platform="Android",abi="arm64-v8a",build="Пример отчёта",clock="2027-01-01T14:00:00+0300",
                        battery="level: 81\nscale: 100\ntemperature: 315\nvoltage: 4100\nstatus: 2",
                        memory="MemTotal: 7689912 kB\nMemAvailable: 3524768 kB\n",
                        usage=d.stat_info(phone.stat),source="stat")))
        animate(19)
        emit(40)
        snapshot("ADB-demo.png")
        adb.open_tool(1)
        animate()
        emit(18)
        with patch.object(d, "_invoke", side_effect=phone):
            adb.console.run("shell getprop ro.product.model")
            settle()
            emit(22)
            adb.console.quick[0].click()
            settle()
            emit(24)
            adb.console.insert_example(5)
            emit(15)
            adb.console.send.click()
            settle()
            emit(32)
            snapshot("ADB-Commands.png")
            adb.console.group.setCurrentIndex(2)
            emit(24)
            adb.open_tool(2)
            animate()
            emit(38)
            adb.scan_mi.click()
            settle()
            assert adb.cleaner.snapshot
            emit(18)
            adb.cleaner.ads.click()
            app.processEvents()
            emit(45)
            assert len(adb.cleaner.selected)==1 and not phone.changes
            snapshot("MI-Cleaner.png")
            adb.cleaner.action.setCurrentIndex(2)
            emit(36)
        switch(7)
        adb.set_devices(())
        window._port_status()
        emit(27)
        switch(4)
        emit(12)
        for _ in range(2):
            hero.toggle()
            hero.timer.stop()
            for _ in range(abs(hero.target-hero.step)):
                hero.advance()
                emit()
        emit(22)
    finally:
        proc.stdin.close()
        if proc.wait(timeout=45):
            raise RuntimeError("Encoder failed")
        set_motion(False,persist=False)
    tmp.replace(dest)
    subprocess.run([cmd[0],"-v","error","-xerror","-i",str(dest),"-f","null","-"],check=True,timeout=40)
    print("GSMXAR UI demo",dest.stat().st_size,"bytes, silent, decoded OK")


def run(folder):
    os.environ["LOCALAPPDATA"] = folder
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat,QSettings.Scope.UserScope,folder)
    import mtk_pro_tool as ui
    from pro3.graphics import set_motion
    from pro3.records import Journal
    app = QApplication(["GSMXAR UI Recording"])
    app.setQuitOnLastWindowClosed(False)
    for face in ("segoeui","seguisb","segoeuib","consola","consolab","seguisym","seguiemj"):
        QFontDatabase.addApplicationFont("C:/Windows/Fonts/"+face+".ttf")
    ui.setup_theme(app)
    set_motion(True,persist=False)
    journal = Journal(path=Path(folder)/"journal.json",settings=QSettings(str(Path(folder)/"prefs.ini"),QSettings.Format.IniFormat))
    with (patch.object(ui.MTKToolWindow,"poll_com_ports"),patch.object(ui.MTKToolWindow,"is_usbdk_installed",return_value=True),
          patch.object(ui.MTKToolWindow,"is_libusb_installed",return_value=True),patch.object(ui,"usbdk_service_running",return_value=True),
          patch.object(ui.FastbootCenterWidget,"check_device"),patch("pro3.records.Journal",return_value=journal)):
        window = ui.MTKToolWindow(offline=True)
        window.resize(width,height)
        window.show()
        app.processEvents()
        record(app,window,out/"GSMXAR-Tool-demo.mp4")
        window.close()


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as work:
        run(work)
