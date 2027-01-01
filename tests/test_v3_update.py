"""Migration is restricted to known V2 executables and a signed current x64 build."""
import base64
import hashlib
import os
from pathlib import Path
import struct
import tempfile
import time
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from pro3 import RELEASE, trust, update


class Migration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.unexpanded = Path(tmp.name)
        self.root = Path(tmp.name).resolve()
        self.old = self.root / "Мастерская — старая копия.exe"
        self.backup = self.old.with_suffix(".exe.old")
        self.v3 = self.root / "v3.exe"
        self.old.write_bytes(b"old signed-by-fingerprint example")
        data = bytearray(2048)
        data[:2] = b"MZ"
        struct.pack_into("<I", data, 60, 128)
        data[128:134] = b"PE\0\0\x64\x86"
        data[152:154] = b"\x0b\x02"
        self.v3.write_bytes(data)
        key = Ed25519PrivateKey.generate()
        now = int(time.time())
        payload = dict(kind="release", schema=1, issued=now - 60, expires=now + 3600, serial=39,
                       version=".".join(map(str, RELEASE)), notes="Проверка", file=trust.descriptor(self.v3))
        self.signed = trust.canonical(dict(payload=payload, signature=base64.b64encode(
            key.sign(trust.message("release", payload))).decode()))
        for p in (patch.dict(trust.PUBLIC, {"release": base64.b64encode(key.public_key().public_bytes_raw()).decode()}),
                  patch.object(update, "_serial", return_value=39),
                  patch.object(update, "LEGACY", {trust.sha(self.old): self.old.stat().st_size})):
            p.start()
            self.addCleanup(p.stop)

    def test_migration(self):
        original = self.old.read_bytes()
        new = self.v3.read_bytes()
        result = update.migrate_legacy(self.old, self.v3, self.signed)
        self.assertEqual(self.backup, result)
        self.assertEqual(self.old.read_bytes(), new)
        self.assertEqual(self.v3.read_bytes(), new)
        self.assertEqual(result.read_bytes(), original)
        self.assertFalse(list(self.root.glob(".mtk-copy-*")))
        with self.assertRaises(trust.ChannelError):
            update.migrate_legacy(self.old, self.v3, self.signed)

    def test_unknown_exe_same_size_and_old_collision(self):
        original = self.old.read_bytes()
        self.old.write_bytes(hashlib.sha256(original).digest()[:1] + original[1:])
        with self.assertRaises(trust.ChannelError):
            update.migrate_legacy(self.old, self.v3, self.signed)
        self.assertFalse(self.backup.exists())
        self.old.write_bytes(original)
        self.backup.write_bytes(b"retained")
        with self.assertRaises(trust.ChannelError):
            update.migrate_legacy(self.old, self.v3, self.signed)
        self.assertEqual(self.backup.read_bytes(), b"retained")
        self.assertEqual(self.old.read_bytes(), original)

    def test_temp_short_path_and_unicode_name(self):
        source = self.unexpanded/self.v3.name
        target = self.unexpanded/self.old.name
        self.assertEqual(update.location(target),self.old)
        backup = update.migrate_legacy(target, source, self.signed)
        self.assertEqual(backup,self.backup)
        self.assertEqual(self.old.read_bytes(), self.v3.read_bytes())

    def test_reject_multiple_links_and_traversal(self):
        other=self.root/"link.exe"
        os.link(self.old,other)
        for path in (other,self.old):
            with self.assertRaises(trust.ChannelError):
                update.location(path)
        other.unlink()
        with self.assertRaises(trust.ChannelError):
            update.location(self.root/".."/self.root.name/self.old.name)

    def test_wrong_payload_and_serial(self):
        original = self.old.read_bytes()
        with patch.object(update, "_serial", return_value=40), self.assertRaises(trust.ChannelError):
            update.migrate_legacy(self.old, self.v3, self.signed)
        with self.assertRaises(trust.ChannelError):
            update.migrate_legacy(self.old, self.v3, self.signed[:-1])
        self.v3.write_bytes(self.v3.read_bytes()[:-1] + b"X")
        with self.assertRaises(trust.ChannelError):
            update.migrate_legacy(self.old, self.v3, self.signed)
        self.assertEqual(self.old.read_bytes(), original)
        self.assertFalse(self.backup.exists())

    def test_rollback_on_failed_check(self):
        validate = trust.validate_file
        original = self.old.read_bytes()
        def damage(file, *args, **kwargs):
            if file == self.old:
                raise trust.ChannelError("Unexpected content")
            return validate(file, *args, **kwargs)
        with patch.object(trust, "validate_file", side_effect=damage), self.assertRaises(trust.ChannelError):
            update.migrate_legacy(self.old, self.v3, self.signed)
        self.assertEqual(self.old.read_bytes(), original)
        self.assertFalse(self.backup.exists())
        self.assertFalse(list(self.root.glob(".mtk-copy-*")))
