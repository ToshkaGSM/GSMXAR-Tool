"""Driver tests never invoke UAC, PnPUtil, a device or external network."""
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, MagicMock

from pro3 import brom


class Transport(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.root = Path(temp.name).resolve()
        self.addCleanup(temp.cleanup)
        self.data = b"MSCF" + bytes(8)
        self.install = self.patched("pro3.drivers._install_inf", side_effect=AssertionError("real install forbidden"))
        self.patched("pro3.catalog.app_data", return_value=self.root)
        self.patched("pro3.brom.SIZE", new=len(self.data))
        self.patched("pro3.brom.SHA", new=hashlib.sha256(self.data).hexdigest())
        opener = self.patched("urllib.request.build_opener")
        self.response = opener.return_value.open.return_value.__enter__.return_value
        self.response.status = 200
        self.response.geturl.return_value = brom.URL
        self.response.read.return_value = self.data
        self.opener = opener

    def patched(self, name, **options):
        mock = patch(name, **options)
        self.addCleanup(mock.stop)
        return mock.start()

    def test_explicit_download_exact_cache_and_offline(self):
        self.assertFalse(brom.cached())
        self.assertEqual(brom.acquire(), self.data)
        self.assertEqual(brom.local(brom.cache()), self.data)
        self.assertTrue(brom.cached())
        self.response.read.assert_called_once_with(len(self.data)+1)
        self.assertEqual(self.opener.return_value.open.call_args.args[0].full_url, brom.URL)
        self.opener.reset_mock()
        file = self.root / "Драйвер.cab"
        file.write_bytes(self.data)
        self.assertEqual(brom.acquire(file), self.data)
        self.opener.assert_not_called()
        self.install.assert_not_called()

    def test_redirect_http_errors_and_wrong_data_do_not_replace_good_cache(self):
        brom.acquire()
        self.response.geturl.return_value = "https://example.test/other.cab"
        with self.assertRaises(ValueError):
            brom.acquire()
        self.response.geturl.return_value = brom.URL
        self.response.status = 404
        with self.assertRaises(ValueError):
            brom.acquire()
        self.response.status = 200
        for data in (self.data[:-1], self.data + b"!", b"x"*len(self.data)):
            self.response.read.return_value = data
            with self.assertRaises(ValueError):
                brom.acquire()
            self.assertEqual(brom.cache().read_bytes(), self.data)
        self.opener.return_value.open.side_effect = OSError("down")
        with self.assertRaisesRegex(ValueError, "Нет доступа"):
            brom.acquire()
        self.assertTrue(brom.cached())
        self.install.assert_not_called()

    def test_tampered_cab_cannot_install_or_extract(self):
        self.patched("pro3.brom.supported", return_value=True)
        brom.acquire()
        brom.cache().write_bytes(b"bad")
        self.assertFalse(brom.cached())
        with patch("subprocess.run", side_effect=AssertionError):
            with self.assertRaises(ValueError):
                brom.install()
        self.install.assert_not_called()

    def test_unsupported_machine(self):
        self.patched("pro3.brom.supported", return_value=False)
        with self.assertRaisesRegex(ValueError, "Windows"):
            brom.install()
        self.opener.assert_not_called()
        self.install.assert_not_called()

    def test_inf_files_and_all_three_ports_must_match(self):
        root = self.root / "mock"
        files = {}
        for file in brom.PACKAGE:
            p = root / file
            p.parent.mkdir(parents=True, exist_ok=True)
            data = (b"\n".join(("USB\\VID_0E8D&PID_" + key).encode() for key in brom.PORTS)
                    if file.endswith("inf") else b"file")
            p.write_bytes(data)
            files[file] = len(data), hashlib.sha256(data).hexdigest()
        self.patched("pro3.brom.PACKAGE", new=files)
        self.assertEqual(brom.verify_tree(root), root/"cdc-acm.inf")
        inf = root/"cdc-acm.inf"
        for key in brom.PORTS:
            data = inf.read_bytes().replace(key.encode(), b"ZZZZ")
            before = inf.read_bytes()
            inf.write_bytes(data)
            files[inf.name] = len(data), hashlib.sha256(data).hexdigest()
            with self.assertRaisesRegex(ValueError, "порт"):
                brom.verify_tree(root)
            inf.write_bytes(before)
            files[inf.name] = len(before), hashlib.sha256(before).hexdigest()
        (root/"x64/usb2ser.sys").write_bytes(b"fake")
        with self.assertRaises(ValueError):
            brom.verify_tree(root)
        self.install.assert_not_called()

    def test_expansion_failure_never_invokes_installer(self):
        self.patched("pro3.brom.supported", return_value=True)
        self.patched("pro3.brom.system_dir", return_value=self.root)
        brom.acquire()
        with patch("subprocess.run", return_value=MagicMock(returncode=1)) as run, \
             patch("subprocess.CREATE_NO_WINDOW", 0, create=True):
            with self.assertRaisesRegex(ValueError, "извлечь"):
                brom.install()
        self.assertEqual(run.call_args.args[0][0], str(self.root/"expand.exe"))
        self.assertFalse(run.call_args.kwargs["shell"])
        self.assertFalse(self.install.called)


if __name__ == "__main__":
    unittest.main()
