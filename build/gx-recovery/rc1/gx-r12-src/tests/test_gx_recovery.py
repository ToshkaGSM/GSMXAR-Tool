"""Recovery fixtures only. No command in this module contacts a device or a real adb server."""
from __future__ import annotations

from dataclasses import replace
from hashlib import sha256
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import warnings
import zipfile

from pro3 import diagnostics as adb
from pro3 import recovery as rc
from pro3 import recovery_flash as flash
from pro3 import recovery_io as transport
from pro3 import recovery_zip as archive
from pro3.work import Interrupted


REC = adb.Device("ONLY_DEMO", "recovery", "POCO Demo", "41", "vayu")
SIDE = adb.Device(REC.serial, "sideload", "", "42")
DROID = replace(REC, state="device", transport="43")
OTHER = replace(REC, serial="OTHER_DEMO", transport="51")
DISK = "/dev/block/dm-3 10000000 2000000 8000000 20% /data"
META = "pre-device=vayu|bhima\n"
NOOP = lambda *event: None


def make_zip(path, meta=META, binary=True, files=(), compression=zipfile.ZIP_DEFLATED):
    with zipfile.ZipFile(path, "w", compression=compression) as z:
        if binary:
            z.writestr(archive.INSTALLER, b"INERT FIXTURE ONLY")
        if meta is not None:
            z.writestr(archive.META, meta)
        for name, value in files:
            z.writestr(name, value)
    return path


class Demo:
    def __init__(self):
        self.device = REC
        self.extra = ()
        self.switched = None
        self.commands = []
        self.props = {"ro.bootmode": "recovery", "ro.twrp.version": "3.7.1",
                      "ro.orangefox.version": "R11", "ro.product.device": "vayu",
                      "ro.product.model": REC.model, "ro.boot.slot_suffix": "_a"}
        self.cli, self.disk = "/sbin/twrp", DISK
        self.sha = ""
        self.hash_tools = {"sha256sum", "toybox", "busybox"}
        self.answer = {"sideload": transport.Output(0, "Total xfer: 1.00x"),
                       "push": transport.Output(0, "1 file pushed"),
                       "install": transport.Output(0, "Installation complete.")}

    @property
    def changes(self):
        return [c for c in self.commands if c in rc.REBOOTS or c[0] in ("push", "sideload")
                or c[:2] == ("shell", "mkdir") or c[:3] == ("shell", "twrp", "install")]

    def _target(self, args):
        if not self.device or args[:2] != adb.target(self.device, states=rc.STATES):
            raise AssertionError(f"Unpinned operation {args}")
        self.commands.append(args[2:])
        return args[2:]

    def __call__(self, exe, args, **kw):
        assert exe == "adb.exe"
        if args == ("devices", "-l"):
            return "".join(f"{d.serial} {d.state} model:{d.model.replace(' ', '_')} device:{d.codename} "
                           f"transport_id:{d.transport}\n" for d in (self.device, *self.extra) if d)
        args = self._target(args)
        if args[:2] == ("shell", "getprop"):
            return self.props.get(args[-1], "")
        if args[:2] == ("shell", "command"):
            return self.cli
        if args[:3] == ("shell", "df", "-k"):
            return self.disk
        if args in rc.REBOOTS:
            if self.switched:
                self.device = self.switched
            return ""
        if args[:2] == ("shell", "mkdir"):
            return ""
        if args[:2] == ("shell", "tail"):
            return "E: simulated log"
        return "87"

    def stream(self, args, control, tick, **kw):
        assert control.writing
        args = self._target(args)
        if "sha256sum" in args:
            assert kw.get("echo") is False
            if args[1] not in self.hash_tools:
                return transport.Output(127, "not found")
            return transport.Output(0, self.sha + "  " + args[-1])
        tick("percent", 47)
        if args[:3] == ("shell", "twrp", "install"):
            return self.answer["install"]
        return self.answer[args[0]]


class Fixtures(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.file = make_zip(self.root / "Тестовая прошивка & 1.ZIP")
        self.package = archive.inspect(self.file)
        self.phone = Demo()
        self.phone.sha = self.package.sha256
        self.events = []
        for obj, name, func in ((adb, "_invoke", self.phone), (transport, "stream", self.phone.stream)):
            mock = patch.object(obj, name, side_effect=func)
            mock.start()
            self.addCleanup(mock.stop)

    def tick(self, *args):
        self.events.append(args)

    def plan(self, method=flash.INSTALL, package=None, folder="/sdcard"):
        if method == flash.SIDE:
            self.phone.device = SIDE
            folder = ""
        return flash.prepare(package or self.package, self.phone.device, method, folder, self.tick)

    def send(self, plan, **kwargs):
        return flash.execute(plan, transport.Transfer(), self.tick, confirmed=True, **kwargs)


class Packages(Fixtures):
    def test_digest_metadata_and_progress(self):
        make_zip(self.file, META + "pre-build-incremental=0001\nota-wipe=yes\n")
        package = archive.inspect(self.file, self.tick)
        self.assertEqual(package.targets, ("vayu", "bhima"))
        self.assertTrue(package.wipe and package.incremental and package.installable)
        self.assertEqual(package.entries, 2)
        self.assertEqual(package.size, self.file.stat().st_size)
        self.assertEqual(package.sha256, sha256(self.file.read_bytes()).hexdigest())
        self.assertEqual(self.events[-1][0], self.events[-1][1])
        package.compare("\t" + package.sha256.upper() + "\n")
        for invalid in ("9"*64, "na", "a"*65):
            with self.assertRaises(ValueError):
                package.compare(invalid)
        self.assertEqual(list(self.root.iterdir()), [self.file])
        self.assertFalse(self.phone.commands)

    def test_a_b_or_plain(self):
        for payload, kind in ((b"CrAUtest", "OTA A/B"), (b"other", "Обычный ZIP")):
            make_zip(self.file, None, False, [("payload.bin", payload)])
            package = archive.inspect(self.file)
            self.assertEqual(package.kind, kind)
            self.assertEqual(package.installable, payload.startswith(b"CrAU"))
            self.assertFalse(package.targets)

    def test_corrupt_member_detected_before_device(self):
        make_zip(self.file, compression=zipfile.ZIP_STORED)
        data = self.file.read_bytes()
        self.file.write_bytes(data.replace(b"INERT", b"CHANG"))
        with self.assertRaisesRegex(ValueError, "проверить ZIP"):
            archive.inspect(self.file)
        self.assertFalse(self.phone.commands)

    def test_refuse_malformed_paths_and_duplicate_entries(self):
        for name in ("../file.bin", "/foo", "a\\b", "a/../b", "c:/abc", archive.INSTALLER):
            with self.subTest(name=name), warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                make_zip(self.file, files=[(name, b"test")])
                if name == "a\\b":
                    # The Windows writer normalizes the separator in both headers.
                    self.file.write_bytes(self.file.read_bytes().replace(b"a/b", b"a\\b"))
                with self.assertRaises(ValueError):
                    archive.inspect(self.file)

    def test_limits_and_inconsistent_metadata(self):
        for key in ("MAX_FILES", "MAX_DIRECTORY", "MAX_EXPANDED"):
            with patch.object(archive, key, 1), self.assertRaises(ValueError):
                archive.inspect(self.file)
        for meta in (META + "pre-device=other", "pre-device=vayu|not here", "x"*131073):
            make_zip(self.file, meta)
            with self.assertRaises(ValueError):
                archive.inspect(self.file)

    def test_incomplete_or_wrong_extension(self):
        original = self.file.read_bytes()
        for data in (b"", b"MZ" + original, original[:-2], original + b"bad", b"no"):
            self.file.write_bytes(data)
            with self.assertRaises(ValueError):
                archive.inspect(self.file)
        with self.assertRaises(ValueError):
            archive.inspect(make_zip(self.root/"image.zip.part"))

    def test_locked_digest_rejects_replaced_bytes_with_same_stamp(self):
        orig = self.file.stat()
        raw = self.file.read_bytes()
        self.file.write_bytes(raw[:-6] + b"!" + raw[-5:])
        os.utime(self.file, ns=(orig.st_atime_ns, orig.st_mtime_ns))
        with self.assertRaisesRegex(ValueError, "изменился"), archive.verified(self.package, self.tick):
            self.fail("Changed file passed")

    @unittest.skipUnless(os.name == "nt", "Windows sharing semantics")
    def test_verified_file_denies_write_and_rename_not_read(self):
        with archive.verified(self.package, self.tick):
            self.assertEqual(len(self.file.read_bytes()), self.package.size)
            with self.assertRaises(OSError):
                self.file.open("ab").close()
            with self.assertRaises(OSError):
                self.file.rename(self.root / "moved.zip")
        self.file.rename(self.root / "moved.zip")

    def test_cancel_read(self):
        def cancel(n, total):
            if n:
                raise Interrupted
        with self.assertRaises(Interrupted):
            archive.inspect(self.file, cancel)
        self.assertFalse(self.phone.changes)


class RecoveryConsole(Fixtures):
    def test_shortcuts_are_unique_and_understood(self):
        names = [entry.command for group in rc.QUICK.values() for entry in group]
        self.assertEqual(len(set(names)), 28)
        for command in names:
            with self.subTest(command=command):
                args = rc.parse(command)
                self.assertTrue(rc.allowed(args, REC))
                if args not in rc.REBOOTS:
                    rc.execute(args, REC, self.tick)
                else:
                    with self.assertRaisesRegex(ValueError, "Подтвердите"):
                        rc.execute(args, REC, self.tick)
        self.assertFalse(self.phone.changes)

    def test_parse_scoped_commands(self):
        self.assertEqual(rc.parse("adb -s ONLY_DEMO log", REC), rc.LOG)
        self.assertEqual(rc.parse("df -k /usb_otg"), ("shell", "df", "-k", "/usb_otg"))
        self.assertEqual(rc.parse("twrp sideload"), rc.TWRP_SIDE)
        self.assertEqual(rc.parse("adb.exe getprop ro.build.date.utc"), ("shell", "getprop", "ro.build.date.utc"))
        for raw in (" ", "adb -s OTHER_DEMO log", "adb -t 41 info", "adb shell date; ls",
                    "shell df -h /other", "df -h\nreboot", "shell getprop ro.abc|date", "date && date",
                    "push archive.zip /tmp", "sideload other.zip", "twrp install any.zip"):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                rc.parse(raw, REC)
        with self.assertRaises(ValueError):
            rc.execute(("shell", "date;"), REC, self.tick)
        self.assertFalse(self.phone.commands)

    def test_sideload_only_permits_local_and_info(self):
        self.phone.device = SIDE
        self.assertIn("ADB Sideload", rc.execute(("info",), SIDE, self.tick).output)
        for args in (rc.LOG, rc.TWRP_SIDE, ("reboot",), ("get-state",)):
            with self.assertRaisesRegex(ValueError, "Sideload"):
                rc.execute(args, SIDE, self.tick, confirmed=True)
        self.assertFalse(self.phone.commands)

    def test_device_reported_as_android_requires_recovery_evidence(self):
        self.phone.device = DROID
        self.assertFalse(rc.allowed(rc.LOG, DROID))
        profile = rc.probe(DROID, self.tick)
        self.assertTrue(profile.recovery and profile.cli)
        self.assertEqual((profile.title, profile.slot, profile.battery), ("OrangeFox R11", "a", "87 %"))
        self.assertIn("simulated", rc.execute(rc.LOG, DROID, self.tick, profile=profile).output)
        self.phone.props.clear()
        with self.assertRaises(ValueError):
            rc.execute(rc.LOG, DROID, self.tick, profile=profile)
        with self.assertRaises(ValueError):
            self.plan(flash.COPY)
        self.assertFalse(self.phone.changes)

    def test_reboot_transition_matches_serial_and_does_not_transfer(self):
        self.phone.switched = SIDE
        self.phone.extra = (OTHER,)
        result = rc.execute(rc.TWRP_SIDE, REC, self.tick, confirmed=True, wait=1)
        self.assertEqual(result.devices, (SIDE, OTHER))
        self.assertEqual(self.phone.changes, [rc.TWRP_SIDE])
        self.assertTrue(any(event and event[0] == "phase" for event in self.events))

    def test_changed_device_not_adopted(self):
        self.phone.switched = replace(SIDE, serial=OTHER.serial)
        with patch.object(rc.time, "monotonic", side_effect=[0, .1, 2]), patch.object(rc.time, "sleep"):
            result = rc.execute(rc.TWRP_SIDE, REC, self.tick, confirmed=True, wait=1)
        self.assertEqual(result.devices, ())
        self.assertEqual(result.tone, "warn")

    def test_missing_cli_and_duplicate_serial(self):
        self.phone.cli = ""
        with self.assertRaisesRegex(ValueError, "недоступна"):
            rc.execute(rc.TWRP_SIDE, REC, self.tick, confirmed=True)
        self.phone.extra = (SIDE,)
        with self.assertRaisesRegex(ValueError, "Повторяется"):
            rc.current(REC)
        with self.assertRaises(ValueError):
            rc.current(replace(REC, state="unauthorized"))
        self.assertFalse(self.phone.changes)

    def test_missing_transport_id_uses_selected_serial_only(self):
        old = self.phone.device = replace(REC, transport="")
        self.assertEqual(rc.current(old), ("-s", REC.serial))
        self.assertTrue(rc.probe(old, self.tick).recovery)
        with self.assertRaises(ValueError):
            rc.target(replace(old, serial="-e"))


class Flash(Fixtures):
    def test_read_only_plan_safe_remote_and_double_confirmation(self):
        plan = self.plan()
        self.assertRegex(plan.remote, r"^/sdcard/GSMXAR-[a-f0-9]{10}/update-[a-f0-9]{12}\.zip$")
        self.assertEqual(plan.available, 8000000*1024)
        self.assertFalse(self.phone.changes)
        with self.assertRaisesRegex(ValueError, "Подтвердите"):
            flash.execute(plan, transport.Transfer(), self.tick)
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.send(plan, expected="0"*64)
        for bad in (replace(plan, token="abc/.."), replace(plan, folder="/cache"),
                    replace(plan, method=flash.SIDE), replace(plan, method="unknown")):
            with self.assertRaises(ValueError):
                self.send(bad)
        self.assertFalse(self.phone.changes)

    def test_wipe_requires_separate_approval(self):
        package = archive.inspect(make_zip(self.file, META+"ota-wipe=yes"))
        plan = self.plan(flash.SIDE, package)
        with self.assertRaisesRegex(ValueError, "очистку"):
            self.send(plan)
        self.assertFalse(self.phone.changes)
        self.assertEqual(self.send(plan, wipe_confirmed=True).tone, "ok")
        self.assertEqual(self.phone.changes, [("sideload", str(package.path))])

    def test_no_cli_can_copy_but_cannot_install(self):
        self.phone.cli = ""
        with self.assertRaisesRegex(ValueError, "twrp"):
            self.plan()
        plan = self.plan(flash.COPY)
        self.assertEqual(self.send(plan).tone, "ok")
        self.assertEqual(len(self.phone.changes), 2)
        self.assertEqual(self.phone.changes[-1], ("push", "-Z", str(self.file), plan.remote))

    def test_wrong_device_or_non_installer_cannot_flash(self):
        self.phone.props["ro.product.device"] = "different"
        with self.assertRaisesRegex(ValueError, "предназначен"):
            self.plan()
        self.assertEqual(self.plan(flash.COPY).method, flash.COPY)
        ordinary = archive.inspect(make_zip(self.file, None, False, [("README.txt", "hello")]))
        with self.assertRaisesRegex(ValueError, "Установщик"):
            self.plan(flash.SIDE, ordinary)
        with self.assertRaises(ValueError):
            flash.prepare(ordinary, SIDE, flash.COPY, "/sdcard", self.tick)
        self.assertFalse(self.phone.changes)

    def test_validated_twrp_order_and_one_selection_only(self):
        package = archive.inspect(make_zip(self.root / "ota-1.0.zip"))
        self.phone.sha = package.sha256
        plan = self.plan(package=package)
        self.assertEqual(self.send(plan, expected=package.sha256).tone, "ok")
        self.assertTrue(plan.remote.endswith("/ota-1.0.zip"))
        self.assertEqual(self.phone.commands[-4:], [
            ("shell", "mkdir", plan.directory), ("push", "-Z", str(package.path), plan.remote),
            ("shell", "sha256sum", plan.remote), ("shell", "twrp", "install", plan.remote)])
        self.assertFalse(any(c in rc.REBOOTS for c in self.phone.commands))

    def test_stale_information_and_connection_stop_before_write(self):
        plan = self.plan()
        for changed in (OTHER, replace(REC, transport="5"), SIDE, None):
            self.phone.device = changed
            with self.assertRaisesRegex(ValueError, "изменились"):
                self.send(plan)
        self.phone.device = REC
        self.phone.props["ro.boot.slot_suffix"] = "_b"
        with self.assertRaisesRegex(ValueError, "Изменились"):
            self.send(plan)
        self.assertFalse(self.phone.changes)

    def test_lost_connection_during_digest_aborts(self):
        plan = self.plan()

        def unplug(*args):
            if args and args[0] == "percent":
                self.phone.device = OTHER

        with self.assertRaises(ValueError):
            flash.execute(plan, transport.Transfer(), unplug, confirmed=True)
        self.assertFalse(self.phone.changes)

    def test_file_removed_while_reviewing(self):
        plan = self.plan()
        self.file.unlink()
        with self.assertRaisesRegex(ValueError, "изменился"):
            self.send(plan)
        self.assertFalse(self.phone.changes)

    def test_unavailable_or_full_storage_stops_before_write(self):
        plan = self.plan()
        for line in ("", "df: permission denied", "rootfs 9999999 1 8000000 1% /",
                     "tmpfs 9999999 1 8000000 1% /sdcard", "dm-1 123 0 124 0% /data", "dm-1 4096 1 4095 0% /data"):
            self.phone.disk = line
            with self.subTest(disk=line), self.assertRaises(ValueError):
                self.send(plan)
        self.assertFalse(self.phone.changes)

    def test_failure_copy_checksum_mismatch_or_missing_tool_never_install(self):
        plan = self.plan()
        self.phone.answer["push"] = transport.Output(0, "failed", "error")
        with self.assertRaisesRegex(ValueError, "Копирование"):
            self.send(plan)
        self.phone.answer["push"] = transport.Output(0, "")
        self.phone.sha = "0"*64
        with self.assertRaisesRegex(ValueError, "отличается"):
            self.send(self.plan())
        self.phone.hash_tools.clear()
        with self.assertRaisesRegex(ValueError, "проверить SHA"):
            self.send(self.plan())
        self.assertEqual(self.send(self.plan(flash.COPY)).tone, "warn")
        self.assertFalse(any(c[:3] == ("shell", "twrp", "install") for c in self.phone.commands))

    def test_busybox_fallback_and_ambiguous_installer(self):
        self.phone.hash_tools = {"busybox"}
        self.phone.answer["install"] = transport.Output(0, "OK")
        with self.assertRaises(transport.Uncertain):
            self.send(self.plan())
        self.assertEqual(self.phone.commands[-2][:3], ("shell", "busybox", "sha256sum"))
        self.phone.answer["install"] = transport.Output(0, "Installation complete.", "E: bad")
        with self.assertRaisesRegex(ValueError, "ошибке"):
            self.send(self.plan())

    def test_lost_sideload_result_never_claims_install_success(self):
        for response in (transport.Output(0, ""),
                         transport.Output(1, "adb: failed to read command: No error")):
            self.phone.answer["sideload"] = response
            with self.assertRaises(transport.Uncertain):
                self.send(self.plan(flash.SIDE))
        self.assertEqual(len(self.phone.changes), 2)

    def test_device_error_code_is_more_important_than_exit_status(self):
        for error, tip in [("E3004: Wrong model", "кодовое имя"), ("E:Unable to mount /data", "монтирования"),
                           ("E:Signature verification failed", "SHA-256"), ("No space left", "места")]:
            self.assertTrue(transport._ERROR.search(error))
            self.phone.answer["install"] = transport.Output(0, "Installation complete.", error)
            with self.assertRaisesRegex(ValueError, tip):
                self.send(self.plan())

    def test_cancel_before_write(self):
        plan = self.plan()
        control = transport.Transfer()
        self.assertTrue(control.stop())
        with self.assertRaises(Interrupted):
            flash.execute(plan, control, self.tick, confirmed=True)
        with self.assertRaises(Interrupted):
            control.arm()
        self.assertFalse(self.phone.changes)


class Streams(unittest.TestCase):
    def test_stream_error_survives_zero_exit_and_trimmed_tail(self):
        events = []
        control = transport.Transfer()
        control.arm()
        with patch.object(adb, "process_options", return_value=("adb.exe", {"shell": False})), \
                patch.object(transport.subprocess, "Popen") as start:
            proc = start.return_value
            proc.stdout = io.BytesIO(b"[ 35%] a.zip\r[ 35%] a.zip\r[ 99%] a.zip\r" +
                     b"\033[31mUpdater process ended with ERROR: 7\033[0m\n" + b"finished\n"*15000 +
                     b"Installation complete.\n")
            proc.poll.return_value = proc.wait.return_value = 0
            result = transport.stream(("-t", "1", "shell", "twrp", "install", "/sdcard/a.zip"),
                                      control, lambda *event: events.append(event))
            self.assertEqual(result.code, 0)
            self.assertIn("ERROR: 7", result.error)
            self.assertNotIn("ERROR: 7", result.text)
            self.assertIn("Installation complete.", result.text)
            self.assertEqual([x[1] for x in events if x[0] == "percent"], [35, 99])
            self.assertTrue(proc.stdout.closed)
            self.assertFalse(start.call_args.kwargs["shell"])

    def test_stop_after_arm_needs_explicit_force_and_terminates_only_client(self):
        control = transport.Transfer()
        control.arm()
        with patch.object(adb, "process_options", return_value=("adb.exe", {})), \
                patch.object(transport.subprocess, "Popen") as start:
            proc = control.start(("sideload", "sample.zip"))
            proc.poll.return_value = None
            self.assertFalse(control.stop())
            proc.terminate.assert_not_called()
            self.assertTrue(control.stop(force=True))
            proc.terminate.assert_called_once()
            with self.assertRaises(transport.Uncertain):
                control.check()


if __name__ == "__main__":
    unittest.main()
