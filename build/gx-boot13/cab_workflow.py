import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from pathlib import Path
import tempfile, os, sys, shutil, unittest
from unittest.mock import patch
os.environ['QT_QPA_PLATFORM']='offscreen'
sys.path.insert(0,str(Path('tests').resolve()))
import test_gx_13_ui as base
from pro3 import brom, drivers, trust
from pro3 import adb_commands
from PyQt6.QtWidgets import QFileDialog
print('Quick commands',sum(len(items) for items in adb_commands.QUICK.values()))
cached_check=brom.cached
def test_offline(self):
    cab=Path('dist/MediaTek-USB-3.0.1504.0/MediaTek-3.0.1504.0.cab').resolve()
    data=brom.local(cab)
    exported=self.root/'пакет с пробелами 123.cab'
    invalid=self.root/'повреждено.cab'
    invalid.write_bytes(data[:-1]+bytes([data[-1]^127]))
    checks=[]
    def mock_windows(inf):
        self.assertEqual(inf,brom.verify_tree(inf.parent))
        self.assertTrue(str(inf.resolve()).startswith(str(Path(tempfile.gettempdir()).resolve())))
        checks.append((inf,trust.sha(inf)))
        return 0
    with patch.dict(os.environ,LOCALAPPDATA=str(self.root/'Каталог теста Windows')), \
         patch.object(brom,'cached',cached_check), patch.object(drivers,'_install_inf',side_effect=mock_windows) as pnp, \
         patch('pro3.brom_ui.notice',return_value=True):
        self.assertFalse(brom.cached())
        self.w.btn_brom.click()
        dlg=self.w.device_dialog
        with patch.object(QFileDialog,'getOpenFileName',return_value=(str(cab),'')):
            dlg.browse.click()
            self.idle(dlg)
        self.assertTrue(dlg.install_btn.isEnabled(),dlg.status.text())
        self.assertEqual(brom.local(brom.cache()),data)
        with patch.object(QFileDialog,'getSaveFileName',return_value=(str(exported),'')):
            dlg.save.click()
        self.assertEqual(brom.local(exported),data)
        with patch.object(QFileDialog,'getOpenFileName',return_value=(str(invalid),'')):
            dlg.browse.click()
            self.idle(dlg)
        self.assertIn('Неверный пакет',dlg.status.text())
        self.assertEqual(brom.local(brom.cache()),data)
        pnp.assert_not_called()
        dlg.close_btn.click()
        self.w.switch_mode(2)
        self.w.spft_page.btn_brom.click()
        dlg=self.w.device_dialog
        self.assertTrue(dlg.install_btn.isEnabled())
        dlg.install_btn.click()
        self.idle(dlg)
        self.assertEqual(len(checks),1,dlg.status.text())
        self.assertIn('приняла',dlg.status.text())
        self.assertFalse(checks[0][0].exists())
        self.assertEqual(checks[0][1],brom.PACKAGE['cdc-acm.inf'][1])
        self.assertIn('brom',str(self.journal.items))
        dlg.close_btn.click()
        print('Real CAB passed: open, save, block corruption, cache, real expand, four hashes and cleanup. No PnPUtil or USB.')
base.UI.test_offline_cab=test_offline
result=unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite([base.UI('test_offline_cab')]))
assert result.wasSuccessful()
