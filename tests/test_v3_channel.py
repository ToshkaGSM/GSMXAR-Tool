import hashlib
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import urllib.request
import base64
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from pro3 import trust
from pro3.catalog import resources, da_codes, matches
from server import pro3_channel as server


def envelope(k, role, payload):
    now = int(time.time())
    p = {"kind": role, "schema": 1, "serial": 12, "issued": now - 30, "expires": now+3600, **payload}
    return trust.canonical({"payload": p, "signature": base64.b64encode(k.sign(trust.message(role, p))).decode()})


class SignedChannel(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.key = Ed25519PrivateKey.generate()
        pub = base64.b64encode(self.key.public_key().public_bytes_raw()).decode()
        pk = patch.dict(trust.PUBLIC, {"release": pub})
        pk.start()
        self.addCleanup(pk.stop)
        self.blob = bytes(range(256))*768
        self.desc = {"sha256": hashlib.sha256(self.blob).hexdigest(), "size": len(self.blob)}
        self.payload = {"version": ".".join(map(str, trust.RELEASE)), "notes": "Тест", "file": self.desc}
        self.signed = envelope(self.key, "release", self.payload)

    def test_signed_metadata(self):
        self.assertEqual(trust.verify(self.signed, "release")["version"], self.payload["version"])
        for data in (b"{}", self.signed.replace(self.payload["version"].encode(), b"9.9.9"), self.signed[:-1], self.signed + b"x",
                     envelope(self.key, "release", {**self.payload, "version": "3.0.0"}),
                     envelope(self.key, "release", {**self.payload, "url": "https://example.net"}),
                     envelope(self.key, "release", {**self.payload, "expires": int(time.time()) - 1})):
            with self.assertRaises(trust.ChannelError):
                trust.verify(data, "release")
        with self.assertRaises(trust.ChannelError):
            trust.verify(self.signed, "catalog")
        with self.assertRaises(trust.ChannelError):
            trust.verify(self.signed, "release", floor=13)

    def test_refuse_redirect(self):
        with self.assertRaises(trust.ChannelError):
            trust.NoRedirect().redirect_request(None, None, 301, None, None, "https://other.invalid")

    def test_guard_private_range_resume_interrupt_and_revocation(self):
        root = self.root
        (root / "release.json").write_bytes(self.signed)
        (root / "files").mkdir()
        (root / "files" / self.desc["sha256"]).write_bytes(self.blob)
        database = root / "test.sqlite"
        con = sqlite3.connect(database)
        self.addCleanup(con.close)
        token = "t"*43
        hwid = "TEST-PRO-3"
        session = (token, hwid)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("CREATE TABLE sessions (token TEXT, hwid TEXT, kill INTEGER, last_seen INTEGER)")
        con.execute("INSERT INTO sessions VALUES (?,?,0,?)", (token, hwid, int(time.time())))
        con.commit()
        srv = server.channel(root, database, 0)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        with patch.object(trust, "SERVER", "http://127.0.0.1:" + str(srv.server_port)):
            for bad in (None, (token, "TEST-PRO-X"), ("x"*43, hwid)):
                with self.assertRaises(trust.ChannelError):
                    trust.get_metadata("release", bad)
            self.assertEqual(trust.get_metadata("release", session)[1], self.signed)
            dest = root / "out" / "verified.bin"
            dest.parent.mkdir()
            (dest.parent / (self.desc["sha256"] + ".partial")).write_bytes(self.blob[:123])
            with patch.object(trust, "_get", wraps=trust._get) as getter:
                trust.download(self.desc, dest, session)
                self.assertEqual(getter.call_args.args[2], 123)
            self.assertEqual(dest.read_bytes(), self.blob)
            dest.unlink()
            tmp = dest.parent / (self.desc["sha256"] + ".partial")
            tmp.write_bytes(b"corrupt")
            with self.assertRaises(trust.ChannelError):
                trust.download(self.desc, dest, session)
            self.assertFalse(dest.exists())
            self.assertFalse(tmp.exists())
            with self.assertRaises(trust.ChannelError):
                trust._get("files/"+self.desc["sha256"], session, self.desc["size"] + 1)
            with self.assertRaises(trust.ChannelError):
                trust._get("files/"+"a"*64, session)
            con.execute("UPDATE sessions SET last_seen=0")
            con.commit()
            with self.assertRaises(trust.ChannelError):
                trust.get_metadata("release", session)
            con.execute("UPDATE sessions SET last_seen=?, kill=1", (int(time.time()),))
            con.commit()
            with self.assertRaises(trust.ChannelError):
                trust.get_metadata("release", session)

    def test_matching_local_profiles_and_agents(self):
        d = trust.verify((resources() / "pro3/catalog.json").read_bytes(), "catalog")
        profiles = {p["id"]: p for p in d["models"]}
        for chip in ("mt6765", "mt6768"):
            row = profiles[chip]
            self.assertFalse(row["tested"])
            p = trust.validate_file(resources() / "mtkclient" / "Loader" / row["bundled"], row["da"])
            self.assertIn(int(chip[2:], 16), da_codes(p))
        fake = type("Scatter", (), {"platform":"MT6765", "project":"dandelion"})
        self.assertTrue(matches(profiles["redmi-9a"], fake))
        self.assertFalse(matches(profiles["redmi-9c"], fake))
        self.assertFalse(matches(profiles["mt6768"], fake))
        self.assertFalse(matches(profiles["honor-8a"], fake))
        self.assertTrue(matches(profiles["mt6765"], fake))
        fake.project = "Gale"
        self.assertFalse(matches(profiles["redmi-13c"], fake))
        fake.platform = "MT6768"
        self.assertTrue(matches(profiles["redmi-13c"], fake))
        self.assertFalse(matches(profiles["redmi-note-9"], fake))
