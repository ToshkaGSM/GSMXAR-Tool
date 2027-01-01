from pathlib import Path
import tempfile
import unittest

from pro3 import xiaomi

START = r'''@echo off
fastboot %* getvar product 2>&1 | findstr /r /c:"^product: *merlin*" || @echo mismatch && exit /B 1
set CURRENT_ANTI_VER=2
for /f "tokens=2 delims=: " %%i in ('fastboot %* getvar rollback_ver 2^>^&1') do (set version=%%i)
if %version% GTR %CURRENT_ANTI_VER% (
exit /B 1
)
'''
COMMANDS = r'''fastboot %* flash boot %~dp0\images\boot.img || @echo error && exit /B 1
fastboot %* flash userdata %~dp0\images\data.img || @echo error && exit /B 1
fastboot %* reboot || @echo error && exit /B 1
'''


class StockScriptTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()/"Прошивка 3"
        self.path = self.root/"flash_all.bat"
        self.file = self.root/"images/boot.img"
        self.file.parent.mkdir(parents=True)
        self.file.write_bytes(b"sample"*128)
        (self.file.with_name("data.img")).write_bytes(b"sample"*128)
        self.path.write_text(START+COMMANDS,"utf-8")

    def test_build_only_with_product_check(self):
        p=xiaomi.script(self.path)
        self.assertEqual(p.product,"merlin")
        self.assertEqual(p.minimum_version,2)
        self.assertTrue(p.data_loss)
        self.assertEqual([s.operation for s in p.steps],["flash","flash","reboot"])
        self.assertEqual(p.steps[0].args(),["flash","boot",str(self.file)])
        self.file.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            p.steps[0].args()

    def test_guards(self):
        p=xiaomi.script(self.path)
        for devices,product,version,works in [
            ("A fastboot","merlin","2",True),
            ("A fastboot","merlin","3",False),
            ("A fastboot","merlin","",False),
            ("A fastboot","other","1",False),
            ("A fastboot\nB fastboot","merlin","0",False),
            ("","merlin","0",False)]:
            def fixture(args):
                if args==["devices"]:
                    return devices
                self.assertEqual(args[:3],["-s","A","getvar"])
                return "product: "+product if args[-1]=="product" else "rollback_ver: "+version
            if works:
                self.assertEqual(xiaomi.detect(fixture,p),("A","merlin"))
            else:
                with self.assertRaises(ValueError):
                    xiaomi.detect(fixture,p)

    def test_incomplete_or_unsupported_script_fails_before_preview(self):
        for body in (COMMANDS,START,START+"start program.exe\n"+COMMANDS,START+COMMANDS.replace("boot.img","../boot.img"),
                     START+COMMANDS.replace("boot.img","absent.img"),START+COMMANDS+"fastboot erase userdata\n",
                     START+COMMANDS.replace("flash boot","flash nvram")):
            self.path.write_text(body,"utf8")
            with self.assertRaises((OSError,ValueError)):
                xiaomi.script(self.path)
