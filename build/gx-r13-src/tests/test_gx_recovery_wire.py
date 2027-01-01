"""Run the bundled adb CLI against a disposable loopback peer only. No daemon or USB."""
import hashlib
from pathlib import Path
import socketserver
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import zipfile

from pro3 import diagnostics as adb, recovery_flash as flash, recovery_io as transport, recovery_zip as archive


class Peer(socketserver.StreamRequestHandler):
    def handle(self):
        try:
            self.connection.settimeout(4)
            self.serve()
        except BaseException as exc:
            self.server.exceptions.append(exc)

    def serve(self):
        def read():
            length = int(self.rfile.read(4), 16)
            return self.rfile.read(length).decode()
        write = self.wfile.write
        server = self.server
        command = read()
        if command == "host:version":
            write(b"OKAY00040029")
            return
        if command == "host:devices-l":
            data = f"FIXTURE {server.mode} model:POCO_Demo device:vayu transport_id:58\n".encode()
            write(b"OKAY%04x" % len(data) + data)
            return
        if command == "host-transport-id:58:features":
            write(b"OKAY0000")  # Classic shell/sync like an older recovery.
            return
        if command != "host:transport-id:58":
            raise ValueError(command)
        write(b"OKAY")
        command = read()
        server.commands.append(command)
        if command.startswith("sideload-host:"):
            _, size, stride = command.split(":")
            if int(size) != len(server.data) or server.mode != "sideload":
                raise ValueError("Wrong length or unsupported mode")
            write(b"OKAY")
            block = int(stride)
            # Ask for blocks in reverse order and include the short final block.
            for index in reversed(range((len(server.data)+block-1)//block)):
                write(b"%08d" % index)
                expected = server.data[block*index:block*(index+1)]
                received = self.rfile.read(len(expected))
                if received != expected:
                    raise ValueError("Mismatching block")
                server.received += len(received)
            write(server.verdict)
        elif command.startswith("shell:") and server.mode == "recovery":
            args = command[6:]
            if args.startswith("mkdir "):
                server.directory = args[6:]
                value = ""
            elif args.startswith("sha256sum "):
                if args != "sha256sum " + server.remote:
                    raise ValueError("Hash target")
                value = hashlib.sha256(server.upload).hexdigest() + "  " + server.remote
            elif args.startswith("twrp install "):
                if args != "twrp install " + server.remote or server.upload != server.data:
                    raise ValueError("Install target")
                value = "Installing ZIP...\nInstallation complete.\n"
            else:
                value = {
                    "getprop ro.bootmode": "recovery", "getprop ro.twrp.version": "3.7.1",
                    "getprop ro.orangefox.version": "", "command -v twrp": "/system/bin/twrp",
                    "getprop ro.product.device": "vayu", "getprop ro.product.model": "POCO Demo",
                    "getprop ro.boot.slot_suffix": "_a", "cat /sys/class/power_supply/battery/capacity": "90",
                    "df -k /sdcard": "/dev/dm-3 10000000 1000000 9000000 10% /data"
                }[args]
            write(b"OKAY" + value.encode() + b"\n")
        elif command == "sync:" and server.mode == "recovery":
            write(b"OKAY")
            while True:
                ident, length = struct.unpack("<4sI", self.rfile.read(8))
                if ident == b"QUIT":
                    break
                if ident == b"DONE":
                    if server.upload != server.data:
                        raise ValueError("Wrong data")
                    write(b"OKAY" + bytes(4))
                    continue
                if length > 1024*1024:
                    raise ValueError("Unexpected frame")
                raw = self.rfile.read(length)
                if ident == b"STAT":
                    server.remote = raw.decode("ascii")
                    if not server.remote.startswith(server.directory + "/update-"):
                        raise ValueError("Remote ZIP name")
                    write(b"STAT" + bytes(12))
                elif ident == b"SEND":
                    if raw.decode().split(",")[0] != server.remote:
                        raise ValueError("Unexpected target")
                elif ident == b"DATA":
                    server.upload += raw
                else:
                    raise ValueError(ident)
        else:
            raise ValueError(command)


@unittest.skipUnless(sys.platform == "win32", "Bundled Windows platform tools")
class RealClient(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name).resolve()/"Тест без телефона & 1.zip"
        with zipfile.ZipFile(path, "w") as f:
            f.writestr(archive.INSTALLER, b"INERT FIXTURE"*32000)
            f.writestr(archive.META, b"pre-device=vayu")
        self.package = archive.inspect(path)
        self.server = srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Peer)
        self.addCleanup(srv.server_close)
        srv.upload = b""
        srv.directory = srv.remote = ""
        srv.mode, srv.verdict = "sideload", b"DONEDONE"
        srv.data, srv.received = path.read_bytes(), 0
        srv.commands, srv.exceptions = [], []
        thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": .025}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(srv.shutdown)
        popen = subprocess.Popen

        def local_only(argv, *args, **kwargs):
            self.assertEqual(Path(argv[0]), adb.resources()/"adb.exe")
            self.assertFalse(kwargs["shell"])
            self.assertNotIn("ADB_SERVER_SOCKET", kwargs["env"])
            return popen([argv[0], "-H", "127.0.0.1", "-P", str(srv.server_address[1]), *argv[1:]], *args, **kwargs)

        guard = patch.object(subprocess, "Popen", side_effect=local_only)
        guard.start()
        self.addCleanup(guard.stop)
        self.events = []

    def request(self, method=flash.SIDE):
        tick = lambda *event: self.events.append(event)
        device, = adb.list_adb()
        plan = flash.prepare(self.package, device, method, "" if method == flash.SIDE else "/sdcard", tick)
        self.assertFalse(self.server.upload)
        self.assertFalse(self.server.received)
        return flash.execute(plan, transport.Transfer(), tick, confirmed=True)

    def test_sideload_47_is_transfer_estimate(self):
        response = self.request()
        self.assertEqual(response.tone, "ok")
        self.assertIn("передан", response.message)
        self.assertEqual(self.server.received, self.package.size)
        self.assertIn(("percent", 47), self.events)
        self.assertEqual(len(self.server.commands), 1)
        self.assertFalse(self.server.exceptions)

    def test_sideload_explicit_recovery_failure_also_prints_xfer(self):
        self.server.verdict = b"FAILFAIL"
        with self.assertRaisesRegex(ValueError, "ошибкой"):
            self.request()
        self.assertEqual(self.server.received, self.package.size)
        self.assertTrue(any("Total xfer" in str(line) for line in self.events))
        self.assertEqual(len(self.server.commands), 1)
        self.assertFalse(self.server.exceptions)

    def test_sideload_lost_handshake_is_not_a_success(self):
        self.server.verdict = b""
        with self.assertRaises(transport.Uncertain):
            self.request()
        self.assertIn(("percent", 47), self.events)
        self.assertEqual(len(self.server.commands), 1)
        self.assertFalse(self.server.exceptions)

    def test_real_push_checksum_then_twrp(self):
        self.server.mode = "recovery"
        response = self.request(flash.INSTALL)
        self.assertEqual(response.tone, "ok")
        self.assertEqual(self.server.upload, self.server.data)
        self.assertEqual(self.server.commands[-3:], ["sync:", "shell:sha256sum " + self.server.remote,
                                                     "shell:twrp install " + self.server.remote])
        self.assertFalse(self.server.exceptions)
