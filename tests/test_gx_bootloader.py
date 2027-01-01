"""Fastboot fixtures. The system client and USB are never opened in this suite."""
from dataclasses import replace
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from pro3 import bootloader as boot


class Phone:
    def __init__(self):
        self.serial = "SERIAL-PRIVATE"
        self.fields = {"product": "onyx", "version-bootloader": "ABC-12", "secure": "yes", "unlocked": "no",
                       "is-userspace": "no", "current-slot": "a", "slot-count": "2",
                       "slot-successful:a": "yes", "slot-unbootable:a": "no", "slot-retry-count:a": "7",
                       "slot-successful:b": "no", "slot-unbootable:b": "no", "slot-retry-count:b": "3",
                       "snapshot-update-status": "none", "battery-soc-ok": "yes", "max-download-size": "0x10000000",
                       "partition-size:boot_a": "0x4000000", "partition-type:boot_a": "raw",
                       "partition-size:boot_b": "67108864", "is-logical:boot_a": "no",
                       "partition-type:system_a": "ext4", "is-logical:system_a": "yes",
                       "imei": "991234567891234", "serialno": self.serial, "token": "private"}
        self.commands = []
        self.listing = None
        self.permission = "(bootloader) get_unlock_ability: 1\nOKAY [  0.001s]\nFinished. Total time: 0.002s"
        self.can_all, self.change = True, True
        self.result = (0, "OKAY [  0.023s]\nFinished. Total time: 0.023s")
        self.on_send = None

    @property
    def sends(self):
        return [v for v in self.commands if v[-1] in boot.MUTATIONS]

    def __call__(self, args, timeout):
        self.commands.append(args)
        if args == ("devices",):
            return 0, self.serial + "\tfastboot\r\n" if self.listing is None else self.listing
        assert args[:2] == ("-s", self.serial), args
        if args[2:] == ("flashing", "get_unlock_ability"):
            return 0, self.permission
        if args[2] == "getvar":
            key = args[3]
            if key == "all" and self.can_all:
                return 0, "\n".join(f"(bootloader) {k}: {v}" for k, v in self.fields.items()) + "\nFinished."
            if key in self.fields:
                return 0, f"{key}: {self.fields[key]}\r\nFinished. Total time: 0.003s"
            return 1, "FAILED (remote: 'GetVar Variable Not found')"
        assert timeout == 120 and args[2] == "flashing" and args[3] in ("unlock", "lock"), args
        if self.change:
            self.fields["unlocked"] = "yes" if args[3] == "unlock" else "no"
        if self.on_send:
            self.on_send()
        return self.result


class BootloaderTests(unittest.TestCase):
    def setUp(self):
        p = patch.object(boot, "_transport", side_effect=AssertionError("unexpected client"))
        p.start()
        self.addCleanup(p.stop)
        self.phone = Phone()
        self.state = boot.probe(run=self.phone)
        self.grant = boot.Approval("unlock", "UNLOCK onyx", True)
        self.assertFalse(self.phone.sends)

    def test_inventory_and_report(self):
        s = self.state
        self.assertEqual((s.mode, s.active, s.product), ("Bootloader", "a", "onyx"))
        self.assertTrue(s.allowed and s.secure)
        self.assertIs(s.unlocked, False)
        self.assertEqual(len(s.slots), 2)
        self.assertEqual(s.slots[0], boot.Slot("a", True, False, 7))
        self.assertEqual(s.partitions[0], boot.Partition("boot_a", 64 << 20, "raw", False))
        self.assertIsNone(s.partitions[-1].size)
        self.assertTrue(s.partitions[-1].logical)
        self.assertEqual(s.partitions[1].size, 64 << 20)
        self.assertEqual(s.max_download, 256 << 20)
        self.assertIn("boot_a", s.report())
        for secret in (self.phone.serial, "991234567891234", "private", "imei", "serialno", "token"):
            self.assertNotIn(secret, s.report())
        self.assertNotIn(self.phone.serial, repr(s))
        self.assertNotIn(self.phone.serial, replace(s, product=self.phone.serial).report())

    def test_multiple_or_untrusted_transport(self):
        for listing in ("", "T1 fastboot\nT2 fastboot", "T1 fastboot\nT1 fastboot", "T1 offline", "T1 fastboot ?",
                        "tcp:127.0.0.1:99 fastboot", "??? fastboot", "-s fastboot", "x;whoami fastboot",
                        "unknown fastboot", "ok fastboot\nunknown unauthorized"):
            self.phone.listing = listing
            with self.subTest(listing=listing), self.assertRaises(ValueError):
                boot.change(self.state, self.grant, run=self.phone)
            self.assertFalse(self.phone.sends)

    def test_ability_must_be_explicit(self):
        for s in ("", "get_unlock_ability 1", "Finished. Total time: 1", "unlocked: yes",
                  "get_unlock_ability: 1\nget_unlock_ability: 0", "get_unlock_ability: 1\nFAILED",
                  "get_unlock_ability: 10", "get_unlock_ability: 1 \nfAstboot: error: foo", "OKAY"):
            self.assertIsNone(boot.ability(s), s)
        self.assertIs(boot.ability(" (bootloader) get_unlock_ability=0\r\n"), False)
        self.assertIs(boot.ability("get_unlock_ability: 1"), True)

    def test_no_inference_from_secure_or_getvar_all(self):
        del self.phone.fields["unlocked"]
        s = boot.probe(run=self.phone)
        self.assertTrue(s.secure)
        self.assertIsNone(s.unlocked)
        self.assertTrue(s.blocked("lock") and s.blocked("unlock"))
        self.phone.fields["unlocked"] = "no"

        def inconsistent(args, timeout):
            if args[-1] == "unlocked":
                return 0, "unlocked: yes"
            return self.phone(args, timeout)
        with self.assertRaisesRegex(ValueError, "противоречивые"):
            boot.probe(run=inconsistent)

        def absent(args, timeout):
            if args[-1] == "unlocked":
                return 1, "unlocked: no"
            return self.phone(args, timeout)
        self.assertIsNone(boot.probe(run=absent).unlocked)

    def test_no_getvar_all_falls_back_to_short_queries(self):
        self.phone.can_all = False
        state = boot.probe(run=self.phone)
        self.assertFalse(state.partitions)
        self.assertEqual(state.slots, self.state.slots)
        self.assertIs(state.unlocked, False)
        self.assertEqual(state.product, self.state.product)
        self.assertTrue(all(c == ("devices",) or c[:2] == ("-s", self.phone.serial) for c in self.phone.commands))

    def test_individual_queries_catch_low_charge_or_update_without_inventory(self):
        self.phone.can_all = False
        for key, value, reason in (("battery-soc-ok", "no", "заряд"),
                                    ("snapshot-update-status", "merging", "обновлен")):
            with self.subTest(key), patch.dict(self.phone.fields, {key: value}):
                state = boot.probe(run=self.phone)
                self.assertIn(reason, state.blocked("unlock"))
                self.assertEqual(state.version, "ABC-12")
                self.assertTrue(state.secure)
                self.assertEqual(state.max_download, self.state.max_download)
        self.assertFalse(self.phone.sends)

    def test_fastbootd_is_read_only(self):
        self.phone.commands.clear()
        self.phone.fields["is-userspace"] = "yes"
        state = boot.probe(run=self.phone)
        self.assertEqual(state.mode, "fastbootd")
        self.assertIsNone(state.allowed)
        self.assertFalse(any("flashing" in cmd for cmd in self.phone.commands))
        self.assertIn("fastbootd", state.blocked("unlock"))
        with self.assertRaises(ValueError):
            boot.change(state, self.grant, run=self.phone)
        self.assertFalse(self.phone.sends)

    def test_conditions_that_stop_unlock(self):
        for changes in (dict(allowed=False), dict(allowed=None), dict(userspace=True), dict(userspace=None),
                        dict(unlocked=True), dict(unlocked=None), dict(product=""), dict(update="merging"),
                        dict(battery_ok=False), dict(product="bad;name")):
            state = replace(self.state, **changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                boot.change(state, self.grant, run=self.phone)
            self.assertFalse(self.phone.sends)

    def test_wrong_typing_or_backup_or_action_must_stop(self):
        for grant in (replace(self.grant, typed="UNLOCK"), replace(self.grant, typed="unlock onyx"),
                      replace(self.grant, typed="UNLOCK other"), replace(self.grant, backup=False),
                      replace(self.grant, backup=1), replace(self.grant, action="unlock_critical"),
                      replace(self.grant, action="lock"), replace(self.grant, typed="UNLOCK onyx\n")):
            with self.assertRaises(ValueError):
                boot.change(self.state, grant, run=self.phone)
            self.assertFalse(self.phone.sends)

    def test_stale_id_chip_slot_version_or_permission_stops_before_send(self):
        for key, value in (("current-slot", "b"), ("unlocked", "yes"), ("product", "other"),
                           ("version-bootloader", "123"), ("is-userspace", "yes"), ("partition-size:boot_a", "64")):
            p = Phone()
            p.fields[key] = value
            with self.assertRaises(ValueError):
                boot.change(self.state, self.grant, run=p)
            self.assertFalse(p.sends)
        for key, value in (("serial", "other"), ("permission", "get_unlock_ability: 0")):
            p = Phone()
            setattr(p, key, value)
            with self.assertRaises(ValueError):
                boot.change(self.state, self.grant, run=p)
            self.assertFalse(p.sends)

    def test_confirmed_unlock_and_verified_lock(self):
        res = boot.change(self.state, self.grant, run=self.phone)
        self.assertTrue(res.confirmed and res.current.unlocked)
        self.assertEqual(self.phone.sends, [("-s", self.phone.serial, "flashing", "unlock")])
        grant = boot.Approval("lock", "LOCK onyx", True, True)
        with self.assertRaises(ValueError):
            boot.change(res.current, replace(grant, stock=False), run=self.phone)
        for attr in (dict(successful=False), dict(unbootable=True)):
            slots = (replace(res.current.slots[0], **attr), res.current.slots[1])
            self.assertTrue(replace(res.current, slots=slots).blocked("lock"))
        self.assertTrue(replace(res.current, active="").blocked("lock"))
        self.assertEqual(len(self.phone.sends), 1)
        res = boot.change(res.current, grant, run=self.phone)
        self.assertTrue(res.confirmed)
        self.assertFalse(res.current.unlocked)
        self.assertEqual(self.phone.sends[-1], ("-s", self.phone.serial, "flashing", "lock"))
        self.assertEqual(len(self.phone.sends), 2)

    def test_no_retry_and_no_false_success(self):
        for code, text in ((1, "OKAY"), (0, ""), (0, "OKAY\nFAILED (remote: 'not allowed')"),
                           (0, "fastboot: error: command failed\nOKAY"), (0, "remote: not allowed\nOKAY")):
            p = Phone()
            p.result = code, text
            self.assertFalse(boot.change(self.state, self.grant, run=p).confirmed)
            self.assertEqual(len(p.sends), 1)
        for issue in ("no effect", "drop", "swap", "timeout"):
            p = Phone()
            def after():
                if issue == "drop":
                    p.listing = ""
                elif issue == "swap":
                    p.serial = "ANOTHER"
                elif issue == "timeout":
                    raise TimeoutError("late")
            p.change = issue != "no effect"
            p.on_send = after
            self.assertFalse(boot.change(self.state, self.grant, run=p).confirmed)
            self.assertEqual(len(p.sends), 1)

    def test_malformed_records(self):
        values = boot.values("(bootloader) unlocked: yes\nunlocked: no\nsecret: hidden\n"
                             "partition-size:../../thing: 0x200\npartition-size:a: 0xABCXYZ\n"
                             "slot-count: 400\nslot-successful:cat: yes\nproduct: <html>")
        s = boot.snapshot("demo", values, None)
        self.assertFalse(s.product or s.slots)
        self.assertIsNone(s.unlocked)
        self.assertNotIn("secret", values)
        self.assertEqual(s.partitions, (boot.Partition("a", None, "", None),))
        with self.assertRaises(ValueError):
            boot.values("a" * 1048577)

    def test_compare_raw_sparse_and_oversize(self):
        with tempfile.TemporaryDirectory() as work:
            part = boot.Partition("boot_a", 8192, "raw", False)
            raw = Path(work) / "образ.bin"
            raw.write_bytes(bytes(4096))
            self.assertEqual(boot.compare_image(raw, part), (False, 4096, 4096))
            image = struct.pack("<I4H4I", 0xED26FF3A, 1, 0, 28, 12, 4096, 3, 1, 0)
            image += struct.pack("<HHII", 0xCAC2, 0, 3, 16) + bytes(4)
            raw.write_bytes(image)
            self.assertEqual(boot.compare_image(raw, part), (True, 12288, -4096))
            self.assertEqual(raw.read_bytes(), image)
            raw.write_bytes(image[:20])
            with self.assertRaises(ValueError):
                boot.compare_image(raw, part)
            with self.assertRaises(ValueError):
                boot.compare_image(raw, replace(part, size=None))


if __name__ == "__main__":
    unittest.main()
