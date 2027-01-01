"""Read-only interoperability with the shipped Fastboot binary and a loopback-only fake peer.

No device discovery. Every process targets a unique 127.0.0.1 TCP port. Only
getvar and flashing get_unlock_ability are allowed by this test harness.
"""
import socketserver
import struct
import sys
import threading
import unittest

from pro3 import bootloader as boot


class Peer(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(4)
        self.wfile.write(b"FB01")
        if self.rfile.read(4) != b"FB01":
            return

        def send(payload):
            self.wfile.write(struct.pack(">Q", len(payload)) + payload)

        while True:
            size = self.rfile.read(8)
            if len(size) != 8:
                return
            n, = struct.unpack(">Q", size)
            if not 0 < n <= 256:
                return
            req = self.rfile.read(n).decode("ascii")
            self.server.requests.append(req)
            if req == "getvar:all":
                for name, value in self.server.fields.items():
                    send(("INFO" + name + ": " + value).encode())
                send(b"OKAY")
            elif req.startswith("getvar:") and req[7:] in self.server.fields:
                send(b"OKAY" + self.server.fields[req[7:]].encode())
            elif req == "flashing get_unlock_ability":
                send(b"INFOget_unlock_ability: " + self.server.ability)
                send(b"OKAY")
            else:
                send(b"FAILunknown variable")


@unittest.skipUnless(sys.platform == "win32", "Bundled Windows tool")
class NativeClient(unittest.TestCase):
    def test_native_client_read_only(self):
        server = socketserver.TCPServer(("127.0.0.1", 0), Peer)
        self.addCleanup(server.server_close)
        server.fields = {"product": "demo", "unlocked": "no", "is-userspace": "no",
                         "current-slot": "a", "slot-count": "2",
                         "partition-size:boot_a": "0x1000000", "partition-type:boot_a": "raw",
                         "slot-successful:a": "yes", "slot-successful:b": "no",
                         "slot-unbootable:a": "no", "slot-unbootable:b": "no",
                         "slot-retry-count:a": "7", "slot-retry-count:b": "0",
                         "serialno": "not-for-report"}
        server.requests, server.ability = [], b"1"
        thread = threading.Thread(target=lambda: server.serve_forever(0.05), daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        run = boot._transport()
        endpoint = "tcp:127.0.0.1:" + str(server.server_address[1])

        def local(args, timeout):
            if args == ("devices",):
                return 0, "LOCAL-FAKE\tfastboot\n"
            self.assertEqual(args[:2], ("-s", "LOCAL-FAKE"))
            self.assertTrue(args[2] == "getvar" or args[2:] == ("flashing", "get_unlock_ability"))
            return run(("-s", endpoint, *args[2:]), timeout)

        result = boot.probe(run=local)
        self.assertEqual(result.product, "demo")
        self.assertEqual(result.partitions, (boot.Partition("boot_a", 1 << 24, "raw", None),))
        self.assertIs(result.allowed, True)
        self.assertFalse(result.blocked("unlock"))
        self.assertNotIn("not-for-report", result.report())
        server.ability = b"0"
        self.assertIs(boot.ability(local(("-s", "LOCAL-FAKE", "flashing", "get_unlock_ability"), 5)[1]), False)
        self.assertTrue(all(c.startswith("getvar:") or c == "flashing get_unlock_ability" for c in server.requests))
