"""Read-only integrity diagnostics. No login, USB connections or network requests."""
import logging
import subprocess
import os

from . import VERSION
from .catalog import local, resources, da_codes
from .pac import crc16, native_helper
from .trust import require, validate_file


def check_installation():
    from mtkclient.Library.mtk_class import Mtk
    from mtkclient.config.mtk_config import MtkConfig
    from mtkclient.config.brom_config import hwconfig
    from mtkclient.Library.Partitions.gpt import GptSettings
    from PyQt6.QtNetwork import QSslSocket
    from PyQt6.QtWidgets import QApplication
    from PyQt6.QtGui import QFontDatabase, QIcon
    app = QApplication.instance() or QApplication(["GSMXAR Tool check"])
    require(QSslSocket.supportsSsl(),"Нет TLS для Guard.")
    root = resources()
    from .drivers import FILES, verified, verified_vcom
    for installer in FILES:
        verified(installer)
    verified_vcom()
    print("Verified installers",len(FILES),"+ UNISOC VCOM")
    for name in ("adb.exe","fastboot.exe","AdbWinApi.dll","AdbWinUsbApi.dll","pro3/icons/drop.svg","pro3/icons/checked.svg"):
        require((root/name).is_file(),"Нет "+name)
    require(crc16(b"123456789")==0xbb3d, "CRC module")
    engine = subprocess.run([native_helper(),"--version"], cwd=native_helper().parent, timeout=15,
                            stdin=subprocess.DEVNULL, capture_output=True, creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    require(engine.returncode==0 and b"@SPRD ENGINE stock-" in engine.stdout, "SPRD engine")
    print(engine.stdout.decode().strip())
    profiles = local()
    from .mtk_ui import SPFTCenterWidget
    from .sprd_ui import SPRDCenterWidget
    from fastboot_tools import FastbootCenterWidget
    from pro_ui import setup_theme
    setup_theme(app)
    from .scene import frame, FRAMES
    from .adb_ui import AdbPage
    from . import adb_commands as commands, diagnostics as adb, mi_cleaner as mi
    from .analyzer import Analyzer
    from .home import Home
    from .workspace import History, Settings
    from .shell import Palette, Shell
    from .help_ui import Guide
    from .records import Journal
    from .inspect_file import analyze
    from pathlib import Path
    import tempfile
    from PyQt6.QtCore import QSettings
    from PyQt6.QtWidgets import QMainWindow
    require(not QIcon(str(root/"GSMXARTool.ico")).isNull(), "Значок")
    for family in ("Manrope", "JetBrains Mono"):
        require(family in QFontDatabase.families(), "Нет шрифта " + family)
    for i in range(FRAMES):
        pixmap = frame(i)
        require(not pixmap.isNull() and pixmap.width() == 1048 and pixmap.height() == 643, "3D / WebP")
    with tempfile.TemporaryDirectory() as work:
        host = QMainWindow()
        host.offline = True
        host.journal = Journal(host, Path(work)/"history.json", QSettings(str(Path(work)/"prefs.ini"), QSettings.Format.IniFormat))
        host.open_file = host.check_updates = host.search_devices = host.switch_mode = lambda *_: None
        host.shell = Shell(host)
        host.setCentralWidget(host.shell)
        dashboard = Home(host)
        host.stacked_widget.addWidget(dashboard)
        host.adb_page = android = AdbPage(host)
        inspector = Analyzer(host)
        for page in (dashboard, android, inspector, History(host), Settings(host), Palette(host), Guide(host)):
            if not isinstance(page, (Palette, Guide)):
                page.resize(1020,680)
            require(not page.grab().isNull(), "Рендер интерфейса")
            page.close()
        require(adb.stat_info("4096:1000:350:300") == (2662400,4096000,1228800), "ADB /data")
        for group in commands.QUICK.values():
            for shortcut in group:
                require(commands.parse(shortcut.command).text == shortcut.command, "Команда ADB")
        demo = adb.Device("DEMO", "device", "Demo")
        android.set_devices((demo,))
        android.open_tool(1)
        require(not android.grab().isNull() and android.console.send.isEnabled(), "Консоль ADB")
        android.open_tool(2)
        android.cleaner.display(mi.Snapshot(mi.Identity(demo,"Xiaomi","Demo",0,"fixture"),
            tuple(mi.Entry(app.package, mi.ACTIVE) for app in mi.APPS)))
        require(not android.grab().isNull() and android.cleaner.table.rowCount()==len(mi.CATALOG) and
                not android.cleaner.review.isEnabled(), "MI Cleaner")
        print("ADB · /data, command palette, MI Cleaner and empty selection OK (fixtures only)")
        from . import agents, bootloader as boot, brom
        from .bootloader_ui import BootloaderDialog
        from .brom_ui import DriverDialog
        from .agent_ui import ServiceAgents
        from .trust import sha
        require(sha(root/"fastboot.exe") == boot.FASTBOOT_SHA, "Fastboot version")
        require(DriverDialog and ServiceAgents and len(brom.PACKAGE) == 4 and len(brom.PORTS) == 3 and
                brom.URL.startswith("https://catalog.s.download.windowsupdate.com/"), "Пакет BROM")
        state = boot.snapshot("LOCAL", boot.values("product: demo\nis-userspace: no\nunlocked: no\n"
                "partition-size:boot_a: 0x2000000\ncurrent-slot: a\nslot-successful:a: yes"), True)
        require(not state.blocked("unlock") and state.blocked("lock") and
                state.partitions[0].size == 32<<20 and "LOCAL" not in state.report(), "Проверка загрузчика")
        review = BootloaderDialog(host)
        review.render(state)
        review.review("unlock")
        require(not review.send_btn.isEnabled() and not review.grab().isNull(), "Защита подтверждения")
        review.back()
        review.switch(1)
        require(review.table.rowCount()==1 and not review.grab().isNull(), "Таблица разделов")
        review.close()
        require(agents.recommend(profiles, agents.Hint("MT6765","dandelion")).profile["id"]=="redmi-9a",
                "Подбор DA по проекту")
        print("Bootloader review, partitions, BROM driver and DA selection OK (fixtures only)")
        from . import recovery as rc, recovery_zip as archive, recovery_flash as flash
        import zipfile
        android.open_tool(3)
        android.set_devices((adb.Device("DEMO", "sideload", transport="17"),))
        target = android.recovery
        require(not target.start.isEnabled() and not target.quick["log"].isEnabled(), "Sideload guard")
        for entries in rc.QUICK.values():
            for entry in entries:
                require(rc.parse(entry.command), "Быстрая команда рекавери")
        fixture = Path(work)/"Тестовый архив.zip"
        with zipfile.ZipFile(fixture, "w", compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr(archive.INSTALLER, b"demo")
            z.writestr(archive.META, b"pre-device=demo")
        package = archive.inspect(fixture)
        with archive.verified(package, lambda *_: None):
            require(package.installable, "ZIP verification")
        target._add(package)
        target.files.setCurrentRow(0)
        target.refresh_controls()
        require(target.start.isEnabled() and target.method() == flash.SIDE and
                not android.grab().isNull(), "ZIP selection")
        print("Recovery · ZIP, SHA-256, modes and commands OK (fixtures only)")
        checked = analyze(fixture)
        require(checked.sha == package.sha256, "Сверка SHA-256 в анализаторе")
        inspector.display_directory(checked.directory, checked.identity)
        require(inspector.browser.model.rowCount() == 1, "Каталог ZIP")
        inspector.browser.navigate("META-INF/com/android/")
        require(inspector.browser.current() is None and inspector.browser.model.rows[0].can_read
                and not inspector.grab().isNull(), "Содержимое ZIP")
        inspector.reset()
        print("ZIP browser · folders, text and sums OK (fixture only)")
        from . import payload, preloaders
        from .preloader_ui import ProfileDialog
        # A full 4 KiB ZERO partition with an independently specified SHA-256.
        data = bytes.fromhex("437241550000000000000002000000000000004600000004188020200028066a3d0a04"
                             "626f6f743a250880201220ad7facb2586fc6e966c004d7d1d16b024f5805ff7cb47c7a"
                             "85dabd8b48892ca7420e08061000180032040800100142006d657461666f6f746572")
        for item in (Path(work)/"payload.bin", Path(work)/"ota.zip"):
            if item.suffix == ".bin":
                item.write_bytes(data)
            else:
                with zipfile.ZipFile(item,"w",compression=zipfile.ZIP_DEFLATED) as z:
                    z.writestr("payload.bin", data)
            result = analyze(item)
            require(result.ota and not result.ota_issue and result.ota.partitions[0].name=="boot", "OTA parsing")
            inspector.display_ota(result.ota,result.identity)
            inspector.show_files(2)
            inspector.ota.mark(True)
            require(not inspector.grab().isNull() and inspector.ota.selected(), "Выбор раздела OTA")
            exported = payload.extract(item,result.identity,result.ota,["boot"],Path(work).resolve())
            require(exported.verified==1 and (exported.folder/"boot.img").read_bytes()==bytes(4096), "OTA export")
            inspector.reset()
        print("Payload · unpacked raw and ZIP, image SHA-256 OK (fixtures only)")
        selector = ProfileDialog(host)
        selector.search.setText("dandelion")
        require(selector.model.rows and not selector.choose.isEnabled(), "Каталог EMI")
        selector.first()
        record = selector.current()
        require(record.stock and record.code=="dandelion" and not selector.grab().isNull(), "Поиск прелоудера")
        profile = preloaders.selected(dict(action="service", emi_profile=record.uid, emi_sha=record.digest))
        require(preloaders.table_bytes(profile)==profile, "Таблица EMI")
        selector.close()
        print("Preloader · verified DRAM catalog",len(preloaders.profiles()),"profiles")
        require(analyze(root/"pro3/catalog.json").sha, "Анализатор")
        host.close()
    print("GSMXAR · artwork, fonts, overview, ADB, analyzer, history, settings, search and guide OK")
    screens = (SPFTCenterWidget(),SPRDCenterWidget(),FastbootCenterWidget())
    for screen in screens:
        screen.resize(1000,600)
        require(not screen.grab().isNull(),"Отрисовка экрана")
    require(screens[0].agent.currentData()=="auto" and screens[0].agent.itemData(screens[0].agent.count()-1)=="universal" and len(screens[0].models)==len(profiles),
            "Встроенные профили DA")
    require(not screens[1].flash.isEnabled(),"SPRD without PAC")
    for screen in screens:
        screen.close()
    print("Qt · SPFT / PAC / Fastboot widgets OK")
    for file in sorted({p["bundled"] for p in profiles}):
        rows = [p for p in profiles if p["bundled"] == file]
        path = root/"mtkclient"/"Loader"/file
        validate_file(path,rows[0]["da"])
        da_codes(path)
        cfg = MtkConfig(loglevel=logging.ERROR,gui=None,guiprogress=None)
        cfg.gpt_settings = GptSettings(0,0,0)
        cfg.stock,cfg.generatekeys,cfg.internal_flash,cfg.loader = True,False,False,str(path)
        obj = Mtk(config=cfg,loglevel=logging.ERROR)
        loader = obj.daloader
        require(obj.port.cdc.backend is not None, "libusb")
        ver = 6 if file=="MTK_DA_V6.bin" else 5
        for row in rows:
            require(row["da"] == rows[0]["da"])
            hw, chip = next((k,c) for k,c in hwconfig.items() if c.name and c.damode==ver and
                row["platform"] in {s.split(" ")[0].upper() for s in c.name.split("/")} and c.dacode in loader.daconfig.dasetup)
            cfg.chipconfig,cfg.hwcode,cfg.hwver,cfg.swver = chip,hw,0,0
            match = agents.recommend(profiles, hardware=agents.platforms(chip.name))
            require(match.profile and match.scope == "chip" and match.profile["da"] == row["da"],
                    "DA не совпадает с контроллером " + row["platform"])
            loader.daconfig.da_loader=None
            require(loader.daconfig.setup() is not None,row["platform"])
            loader.set_da()
            require(loader.flashmode==ver and not loader.patch, row["platform"])
        print(file,len(rows))
    # Confirm the built-in fallback can locate the loaders *without* an explicit path.
    cfg = MtkConfig(loglevel=logging.ERROR,gui=None,guiprogress=None)
    cfg.gpt_settings = GptSettings(0,0,0)
    cfg.stock,cfg.generatekeys,cfg.internal_flash,cfg.loader = True,False,False,None
    universal = Mtk(config=cfg,loglevel=logging.ERROR).daloader.daconfig
    require({0x6765,0x6768} <= set(universal.dasetup),"Не найдены встроенные DA для MT6765 и MT6768.")
    cfg.chipconfig = next(chip for chip in hwconfig.values() if chip.name and "MT6765" in chip.name and chip.damode==5)
    universal.extract_emi(profile)
    require(universal.emi==profile and universal.emiver==record.version, "Передача EMI")
    print("Universal DA index",len(universal.dasetup))
    return f"GSMXAR Tool {VERSION} · OK · {len(profiles)} profiles · USB OFF · NETWORK OFF"


def run():
    from .worker_io import connect_pipes
    connect_pipes()
    os.environ["QT_QPA_PLATFORM"]="offscreen"
    try:
        print(check_installation(), flush=True)
        return 0
    except Exception:
        import traceback
        traceback.print_exc()
        return 2
