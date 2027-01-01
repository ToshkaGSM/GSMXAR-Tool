"""Stock Android response fixtures. Never start a real adb subprocess."""
from dataclasses import replace
from types import SimpleNamespace
import subprocess
import threading
import unittest
from unittest.mock import patch

from pro3 import diagnostics as d, adb_commands as cmd, mi_cleaner as mi
from pro3.work import Interrupted

DEVICE = d.Device("DEMO_SERIAL", "device", "POCO Demo", "47")
ADS, CHINA, ANALYTICS = (a.package for a in mi.APPS[:3])
GETAPPS = "com.xiaomi.mipicks"
PROTECTED = {"android","com.android.systemui","com.miui.securitycenter","com.android.settings",
             "com.miui.packageinstaller","com.android.phone","com.google.android.gms",
             "com.miui.home","com.xiaomi.finddevice","com.miui.backup","com.android.providers.media"}
USER_APP = "test.client.private"


def tick(*_):
    pass


class FakeAndroid:
    """Simulated connection, app inventory, package-manager refusal and USB outcomes."""
    def __init__(self):
        self.target = DEVICE
        self.connected = True
        self.user = 0
        self.maker = "Xiaomi"
        self.model = "POCO Demo"
        self.build = "Xiaomi/demo/demo:17/TEST/1:user/release-keys"
        self.known = {ADS, ANALYTICS, GETAPPS, "com.miui.videoplayer", "com.facebook.services"} | PROTECTED
        self.user_apps = {USER_APP, CHINA}
        self.disabled = {"com.miui.videoplayer"}
        self.absent = {"com.facebook.services"}
        self.commands = []
        self.changes = []
        self.before = None
        self.after = None
        self.fail = None
        self.corrupt = None
        self.df = "/dev/block/dm-3 10000 2000 7990 21% /data"
        self.stat = "4096:2000:1792:1600"
        self.tmp = ""
        self.diskstats = "Data-Free: 3072K / 10240K total = 30% free"
        self.bad_output = False

    @staticmethod
    def answer(value):
        if isinstance(value, Exception):
            raise value
        return value

    def __call__(self, exe, args, **kwargs):
        assert exe == "adb.exe"
        self.commands.append(args)
        if args == ("devices","-l"):
            return ("List of devices attached\n" + (f"{self.target.serial} {self.target.state} model:POCO_Demo transport_id:{self.target.transport}\n"
                                                     if self.connected else "") + "OTHER device model:Pixel transport_id:5\n")
        if args == ("version",):
            return "Android Debug Bridge version [fixture]"
        assert args[:2] == ("-t", "47"), args
        assert self.connected
        if args[2] != "shell":
            return "device\n" if args[2] == "get-state" else ""
        op = args[3:]
        if self.before:
            self.before(op)
        if op[0] == "getprop":
            return {"ro.product.manufacturer":self.maker,"ro.product.model":self.model,
                    "ro.build.fingerprint":self.build, "ro.build.version.release":"17"}.get(op[-1], "")
        if op == ("am","get-current-user"):
            return str(self.user)
        if op[:3] == ("pm","list","packages"):
            if self.corrupt is not None:
                return self.corrupt
            if "--user" not in op:
                return "package:android"
            assert op[-2:] == ("--user", str(self.user)) and "-s" in op
            packages = self.known.copy()
            if "-s" not in op:
                packages |= self.user_apps
            if "-u" not in op:
                packages -= self.absent
            if "-d" in op:
                packages &= self.disabled
            if "-e" in op:
                packages -= self.disabled
            if self.bad_output and "-d" in op:
                packages.add(ADS)
            return "\r\n".join("package:" + p for p in sorted(packages))
        if op[0] in ("pm","cmd"):
            self.changes.append(op)
            assert op[-3:-1] == ("--user",str(self.user))
            name = op[-1]
            assert name not in PROTECTED and name in self.known and name not in self.user_apps
            if self.fail:
                return self.answer(self.fail)
            if op[:2] == ("pm","disable-user"):
                self.disabled.add(name)
            elif op[:2] == ("pm","enable"):
                self.disabled.discard(name)
            elif op[:3] == ("pm","uninstall","-k"):
                self.absent.add(name)
            elif op[:3] == ("cmd","package","install-existing"):
                self.absent.remove(name)
            else:
                raise AssertionError(op)
            if self.after:
                self.after(op)
            return "Success\n"
        if op == d.EXTRA["data"]:
            return self.answer(self.df)
        if op in d.STORAGE_PROBES:
            return self.answer((self.stat, self.tmp, self.diskstats)[d.STORAGE_PROBES.index(op)])
        if op == ("shell",):
            raise AssertionError("Interactive shells must not be used")
        if op == ("date",):
            return "Fri Jan  1 11:00:00 UTC 2027\n"
        if op == ("date", "+%Y-%m-%dT%H:%M:%S%z"):
            return "2027-01-01T14:00:00+0300"
        return ""


class Android(unittest.TestCase):
    def setUp(self):
        self.emulator = FakeAndroid()
        fake = patch.object(d, "_invoke", side_effect=self.emulator)
        fake.start()
        self.addCleanup(fake.stop)


class Storage(Android):
    def test_df_shapes_and_reserves(self):
        for raw in ("/dev/dm-1 1024 256 512 34% /data",
                    "Filesystem 1K-blocks Used Available Use% Mounted on\r\n"
                    "/very/long/mount\r\n 1024 256 512 34% /data/\r\r\n",
                    "/dev/dm-1 1024 256 512 34 % /data",
                    "fs 1.0G 500M 524M 50% /system\nfs 1.0M 256K 512KiB 34% /data",
                    "/data 1M 256K 512K 4096",
                    "Filesystem 512-blocks Used Available Capacity Mounted on\nany 2048 512 1024 34% /data",
                    "/data: 1024K total, 256K used, 512K available (block size 4096)"):
            with self.subTest(raw=raw):
                self.assertEqual(d.storage_info(raw), (262144,1048576,524288))
        self.assertEqual(d.storage_info("x 1024 1024 0 100% /data"), (1048576,1048576,0))
        for bad in ("dummy 1024 1024 200 100% /data","x 12 3 2 30% /metadata","x 12 3 2 30% /sdcard",
                    "fs -10 10 5 12% /data", "fs 65536 512 100 1% /data/user/10","fs 0 0 0 - /data"):
            self.assertIsNone(d.storage_info(bad))

    def test_stat_includes_separate_free_and_available_counts(self):
        self.assertEqual(d.stat_info("4096:1024:768:500\r\n"), (1048576,4194304,2048000))
        for raw in ("0:10:10:10","1000:10:10:10","4096:1024:768:800","4096:1:20:10",
                    "error","4096:0:0:0","4096:4:-1:0","4096:500:4:2:1"):
            self.assertIsNone(d.stat_info(raw))
        self.assertIsNone(d.diskstats_info("Cache-Free: 200K / 500K total"))
        self.assertIsNone(d.diskstats_info("Data-Free: 900K / 500K total"))

    def test_modern_xiaomi_protected_data_no_private_files(self):
        self.emulator.df = PermissionError("restricted")
        report = d.diagnose(DEVICE, tick)
        self.assertEqual(report.storage_source, "stat")
        self.assertEqual(report.metrics[-1][1], 10)
        self.assertEqual(dict(report.fields)["Доступно /data"], d.pretty(1600*4096))
        self.assertNotIn(DEVICE.serial, report.text())
        self.assertNotIn("diskstats", str(self.emulator.commands))
        self.assertFalse(any("ls" in a for a in self.emulator.commands))

    def test_device_time_is_separate_from_pc_and_not_guessed(self):
        report = d.diagnose(DEVICE, tick)
        self.assertIn("Часы Android    01.01.2027  14:00:00  +0300", report.text())
        self.assertIn("Отчёт на ПК", report.text())
        self.assertFalse(d.phone_time("2027-02-31T14:00:00+0300"))
        self.assertFalse(d.make_report({}).phone_time)

    def test_only_uses_other_counters_when_necessary(self):
        self.assertEqual(d.diagnose(DEVICE,tick).storage_source,"df")
        self.assertFalse(any("stat" in a for a in self.emulator.commands))
        self.emulator.df = "/dev/dm 1000 500 500 50% /data_mirror/data_ce/null"
        self.emulator.stat = "unsupported"
        self.emulator.tmp = "4096:1000:100:100"
        self.assertEqual(d.diagnose(DEVICE,tick).metrics[-1][1],90)
        self.emulator.tmp = TimeoutError()
        self.emulator.diskstats = "Cache-Free: 2K / 9K total\nData-Free: 3072K / 10240K total = 30% free\nprivate.extra"
        report = d.diagnose(DEVICE,tick)
        self.assertEqual(report.storage_source, "dumpsys")
        self.assertIn("резерв",report.text())
        self.assertNotIn("private",report.text())
        self.assertEqual(report.metrics[-1][1],70)
        self.emulator.diskstats = "error"
        report = d.diagnose(DEVICE,tick)
        self.assertIsNone(report.metrics[-1][1])
        self.assertIn("Android не вернул",report.text())
        self.assertEqual(report.title, "Xiaomi POCO Demo")


class Console(Android):
    def test_32_shortcuts_and_manual_use_same_parser(self):
        all_commands = [s for rows in cmd.QUICK.values() for s in rows]
        self.assertEqual(len(set(s.command for s in all_commands)),32)
        for shortcut in all_commands:
            request = cmd.parse("adb "+shortcut.command)
            self.assertEqual(request.text,shortcut.command)
            self.assertEqual(request,cmd.parse("ADB.exe  "+shortcut.command))
            cmd.execute(request, DEVICE, tick, confirmed=True)
        self.assertIn("2027",cmd.execute(cmd.parse("date"),DEVICE,tick).output)
        self.assertEqual(cmd.parse("adb -s DEMO_SERIAL shell getprop ro.test",DEVICE).text, "shell getprop ro.test")
        self.assertEqual(cmd.parse("pm list packages -s test").text,"shell pm list packages -s test")
        self.assertFalse(self.emulator.changes)

    def test_local_commands_do_not_require_target(self):
        for name in ("help", "adb --version", "devices", "devices -l"):
            response = cmd.execute(cmd.parse(name), None, tick)
            self.assertTrue(response.output)
            self.assertNotIn(DEVICE.serial, response.output)
        self.assertNotIn("shell",str(self.emulator.commands))
        self.assertEqual(d.target(d.Device("S","device")),("-s","S"))

    def test_reject_injection_wrong_serial_shell_and_nested_flags(self):
        for raw in ("adb", "adb -s OTHER shell wm size", "-t 21 shell date", "adb -H remote devices",
                    "adb shell getprop ro.build;rm", "shell date\nreboot", "shell date && id",
                    "shell date | cat", "shell date>file", "shell getprop $(id)", "shell getprop --help",
                    "shell", "cmd.exe /c", "pm list packages --user 2", "shell pm list packages -s a;id",
                    "adb shell pm clear com.android.settings", "adb uninstall test", "shell pm path \"x\""):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                cmd.parse(raw, DEVICE)
        with self.assertRaises(ValueError):
            cmd.execute(cmd.Command(("shell","unsupported")),DEVICE,tick)
        self.assertFalse(self.emulator.commands)

    def test_reboot_settings_need_confirmation_and_current_connection(self):
        for item in cmd.QUICK["Действия"]:
            with self.assertRaises(ValueError):
                cmd.execute(cmd.parse(item.command),DEVICE,tick)
        self.assertEqual(self.emulator.commands,[])
        self.emulator.target = replace(DEVICE,transport="49")
        with self.assertRaisesRegex(ValueError,"подключение"):
            cmd.execute(cmd.parse("reboot recovery"),DEVICE,tick,confirmed=True)
        self.assertFalse(any("reboot" in call for call in self.emulator.commands))

    def test_storage_and_date_commands(self):
        self.emulator.df = ""
        result = cmd.execute(cmd.parse("df -k /data"),DEVICE,tick)
        self.assertIn("stat",result.output)
        self.assertIn("Доступно",result.output)
        self.emulator.connected = False
        with self.assertRaises(ValueError):
            cmd.execute(cmd.parse("date"),DEVICE,tick)
        self.assertNotIn("date",str(self.emulator.commands))


class Cleaner(Android):
    def plan(self, action=mi.DISABLE, names=(ADS,)):
        return mi.make_plan(mi.scan(DEVICE,tick),action,names)

    def test_scans_only_known_system_entries(self):
        result = mi.scan(DEVICE, tick)
        self.assertEqual(len(mi.APPS),len(mi.CATALOG))
        self.assertFalse(set(mi.CATALOG) & PROTECTED)
        self.assertEqual({row.package for row in result.entries}, self.emulator.known-PROTECTED)
        self.assertNotIn(CHINA, str(result))
        self.assertNotIn(USER_APP, str(result))
        self.assertIn(mi.Entry("com.miui.videoplayer",mi.DISABLED), result.entries)
        self.assertIn(mi.Entry("com.facebook.services",mi.ABSENT), result.entries)
        self.assertFalse(self.emulator.changes)

    def test_only_xiaomi_and_consistent_lists(self):
        for name in ("Xiaomi","Redmi","POCO"):
            self.emulator.maker=name
            self.assertTrue(mi.scan(DEVICE,tick).entries)
        self.emulator.maker = "Another"
        with self.assertRaises(ValueError):
            mi.scan(DEVICE,tick)
        self.emulator.maker = "Xiaomi"
        for bad in ("", "Failure [no access]","package:android\nError: bad response",
                    "package:android\npackage:com.miui.msa.global;id"):
            self.emulator.corrupt = bad
            with self.assertRaises(ValueError):
                mi.scan(DEVICE,tick)
        self.emulator.corrupt = None
        self.emulator.bad_output = True
        with self.assertRaises(ValueError):
            mi.scan(DEVICE,tick)
        self.assertFalse(self.emulator.changes)

    def test_unavailable_stale_and_forged_action(self):
        snapshot = mi.scan(DEVICE,tick)
        for action,names in ((mi.DISABLE,[]),(mi.DISABLE,[ADS,ADS]),(mi.DISABLE,["com.android.settings"]),
                             (mi.DISABLE,[CHINA]),(mi.RESTORE,[ADS]), (mi.REMOVE,[GETAPPS]),
                             ("unlisted",[ADS]), (mi.REMOVE,["com.miui.videoplayer"])):
            with self.assertRaises(ValueError):
                mi.make_plan(snapshot, action, names)
        plan = mi.Plan(snapshot.identity,mi.REMOVE,(mi.Entry("com.android.settings",mi.ACTIVE),))
        self.assertEqual(mi.apply(plan,tick).status,"failed")
        self.emulator.user=10
        with self.assertRaises(ValueError):
            mi.scan(replace(DEVICE,state="unauthorized"),tick)
        self.assertFalse(self.emulator.changes)

    def test_user_change_model_change_ota_and_reconnect(self):
        plan = self.plan()
        for attr, replacement in (("user",10),("model","Other"),("build","Updated"),("connected",False),
                                  ("target",replace(DEVICE,transport="88")),("target",replace(DEVICE,state="offline"))):
            value = getattr(self.emulator,attr)
            setattr(self.emulator,attr,replacement)
            with self.subTest(attr=attr):
                result=mi.apply(plan,tick)
                self.assertEqual(result.status,"failed")
                self.assertFalse(self.emulator.changes)
            setattr(self.emulator,attr,value)
        self.emulator.disabled.add(ADS)
        self.assertEqual(mi.apply(plan,tick).status,"failed")
        self.assertFalse(self.emulator.changes)

    def test_explicit_user_and_recovery_after_rescan(self):
        self.emulator.user=10
        operations = ((mi.DISABLE,("pm","disable-user")),
                      (mi.RESTORE,("pm","enable")),
                      (mi.REMOVE,("pm","uninstall","-k")),
                      (mi.RESTORE,("cmd","package","install-existing")))
        for operation, prefix in operations:
            result = mi.apply(self.plan(operation), tick)
            self.assertEqual(result.status,"ok",result.message)
            self.assertEqual(result.completed,(ADS,))
            self.assertEqual(self.emulator.changes[-1], (*prefix,"--user","10",ADS))
        self.assertNotIn(ADS,self.emulator.absent | self.emulator.disabled)
        self.assertEqual(len(self.emulator.changes),4)

    def test_zero_exit_with_no_effect_and_oem_refusal_are_failures(self):
        for result in ("Success", "Failure [DELETE_FAILED_USER_RESTRICTED]",PermissionError("Запрещено"),TimeoutError()):
            self.emulator.fail=result
            outcome=mi.apply(self.plan(mi.DISABLE,(ADS,ANALYTICS)),tick)
            self.assertEqual(outcome.status,"failed")
            self.assertFalse(outcome.completed)
            self.assertIn("не подтверждён",outcome.message)
            self.assertEqual(len(self.emulator.changes),1)
            self.emulator.changes.clear()

    def test_unplug_while_writing_never_claims_success_or_retries(self):
        self.emulator.after=lambda _:setattr(self.emulator,"connected",False)
        result = mi.apply(self.plan(mi.REMOVE, (ADS,ANALYTICS)),tick)
        self.assertEqual(result.status,"failed")
        self.assertEqual(len(self.emulator.changes),1)
        self.assertIsNone(result.snapshot)
        self.assertFalse(result.completed)
        self.emulator.connected=True
        self.assertIn(mi.Entry(ADS,mi.ABSENT),mi.scan(DEVICE,tick).entries)

    def test_cancel_during_change_verifies_then_stops(self):
        stop=threading.Event()
        self.emulator.after=lambda _:stop.set()
        def checkpoint(*_):
            if stop.is_set():
                raise Interrupted()
        result = mi.apply(self.plan(mi.DISABLE,(ADS,ANALYTICS)),checkpoint)
        self.assertEqual(result.status,"cancel")
        self.assertEqual(result.completed,(ADS,))
        self.assertEqual(len(self.emulator.changes),1)
        self.assertIn(mi.Entry(ADS,mi.DISABLED),result.snapshot.entries)
        self.assertNotIn(ANALYTICS,self.emulator.disabled)

    def test_permission_lost_on_second_item_partial_outcome(self):
        self.emulator.after=lambda _:setattr(self.emulator,"fail",PermissionError("Нет доступа"))
        result=mi.apply(self.plan(mi.DISABLE,(ADS,ANALYTICS)),tick)
        self.assertEqual(result.status,"failed")
        self.assertEqual(result.completed,(ADS,))
        self.assertEqual(len(self.emulator.changes),2)
        self.assertNotIn(ANALYTICS,self.emulator.disabled)


class Process(unittest.TestCase):
    def test_sanitized_subprocess_and_output_bound(self):
        with patch.object(subprocess,"run",return_value=SimpleNamespace(returncode=0,stdout=b"ok",stderr=b"")) as proc:
            with patch.dict("os.environ",{"ANDROID_SERIAL":"wrong","ADB_SERVER_SOCKET":"tcp:example"}):
                result = d._invoke("adb.exe",("-t","47","shell","date"))
            self.assertEqual(result,"ok")
            self.assertFalse(proc.call_args.kwargs["shell"])
            self.assertNotIn("ANDROID_SERIAL",proc.call_args.kwargs["env"])
            self.assertNotIn("ADB_SERVER_SOCKET",proc.call_args.kwargs["env"])
            self.assertEqual(proc.call_args.args[0][1:],["-t","47","shell","date"])
            with self.assertRaises(ValueError):
                d._invoke("adb.exe",("version",),limit=1)
            proc.return_value=SimpleNamespace(returncode=1,stdout=b"",stderr=b"SecurityException: private detail")
            with self.assertRaisesRegex(PermissionError,"Android") as exc:
                d._invoke("adb.exe",("version",))
            self.assertNotIn("private",str(exc.exception))

