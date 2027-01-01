# MTK Flash Client (c) B.Kerler 2018-2025. GNU GPL v3.
# Modified for MTKClient Pro 3.0, December 2026. Stock service builds only.
# See LICENSE and ops/stock_tree.py for the build-time selection of features.
import os
import logging
from mtkclient.Library.gui_utils import LogBase
from mtkclient.config.brom_config import Chipconfig, DAmodes, hwconfig
try:
    from PySide6.QtCore import QObject
except ImportError:

    class QObject:

        def tr(self, arg):
            return
    pass

class MtkConfig(metaclass=LogBase):

    def __init__(self, loglevel=logging.INFO, gui=None, guiprogress=None, update_status_text=None):
        self.peek = None
        self.gui = gui
        self.loglevel = loglevel
        self.guiprogress = guiprogress
        self.update_status_text = update_status_text
        self.pid = -1
        self.cid = None
        self.vid = -1
        self.var1 = 10
        self.auth = None
        self.cert = None
        self.is_brom = False
        self.skipwdt = False
        self.interface = -1
        self.readsocid = False
        self.enforcecrash = False
        self.debugmode = False
        self.preloader = None
        self.write_preloader_to_file = False
        self.preloader_filename = None
        self.payloadfile = None
        self.loader = None
        self.iot = False
        self.internal_flash = False
        self.gpt_file = None
        self.tr = QObject().tr
        self.ptype = 'kamakiri2'
        self.generatekeys = None
        self.daconfig = None
        self.bmtflag = None
        self.bmtblockcount = None
        self.bmtpartsize = None
        self.packetsizeread = 1024
        self.flashinfo = None
        self.readsize = 0
        self.sparesize = 16
        self.plcap = None
        self.blver = -2
        self.gcpu = None
        self.pagesize = 512
        self.SECTOR_SIZE_IN_BYTES = 4096
        self.baudrate = 115200
        self.cpu = ''
        self.hwcode = None
        self.meid = None
        self.socid = None
        self.target_config = None
        self.chipconfig = Chipconfig()
        self.gpt_settings = None
        self.hwparam = None
        self.hwparam_path = '.'
        self.sram = None
        self.dram = None
        self.otp = None
        self.stock = False
        if loglevel == logging.DEBUG:
            logfilename = os.path.join('logs', 'log.txt')
            fh = logging.FileHandler(logfilename)
            self.__logger.addHandler(fh)
            self.__logger.setLevel(logging.DEBUG)
        else:
            self.__logger.setLevel(logging.INFO)
        self.reconnect = True
        self.uartloglevel = 2
        self.hwver = 51712
        self.swver = 0

    def set_peek(self, peek):
        self.peek = peek

    def set_da_config(self, daconfig):
        self.daconfig = daconfig

    def set_gui_status(self, status):
        if self.update_status_text is not None:
            self.update_status_text.emit(status)

    def get_hwcode(self):
        if self.hwcode is None:
            if self.peek is not None:
                self.hwcode = self.peek(8388608, 4)
                self.set_hwcode(self.hwcode)
        return self.hwcode

    def get_cid(self):
        if self.cid is None:
            self.cid = self.hwparam.loadsetting('cid')
        return self.cid

    def set_cid(self, cid):
        self.hwparam.writesetting('cid', cid.hex())
        self.cid = cid.hex()

    def set_hwcode(self, hwcode):
        self.hwparam.writesetting('hwcode', hex(hwcode))

    def set_meid(self, meid):
        self.meid = meid
        self.hwparam.writesetting('meid', meid.hex())

    def get_otp(self):
        if self.otp is None:
            self.otp = self.hwparam.loadsetting('otp')
        if self.preloader is not None:
            idx = self.preloader.find(b'MMM\x010')
            if idx != -1:
                self.otp = self.preloader[idx + 12:idx + 12 + 32]
                self.hwparam.writesetting('otp', self.otp.hex())
        if self.otp is None:
            self.otp = 32 * b'\x00'
        return self.otp

    def set_otp(self, otp):
        self.otp = otp
        self.hwparam.writesetting('otp', otp.hex())

    def get_meid(self):
        if self.meid is None:
            if self.peek is not None:
                if self.chipconfig.meid_addr is not None:
                    self.meid = self.peek(self.chipconfig.meid_addr, 16)
                self.meid = self.peek(1050860, 16)
        return self.meid

    def set_socid(self, socid):
        self.socid = socid
        self.hwparam.writesetting('socid', socid.hex())

    def get_socid(self):
        if self.socid is None:
            if self.chipconfig.socid_addr is not None:
                if self.peek is not None:
                    self.socid = self.peek(1050860, 32)
                    self.set_socid(self.socid)
        return self.socid

    def set_hwparam_path(self, path):
        if path is not None:
            self.hwparam_path = path

    def default_values(self, hwcode):
        if self.chipconfig.var1 is None:
            self.chipconfig.var1 = 10
        if self.chipconfig.watchdog is None:
            self.chipconfig.watchdog = 268464128
        if self.chipconfig.uart is None:
            self.chipconfig.uart = 285220864
        if self.chipconfig.brom_payload_addr is None:
            self.chipconfig.brom_payload_addr = 1051136
        if self.chipconfig.da_payload_addr is None:
            self.chipconfig.da_payload_addr = 2097152
        if self.chipconfig.iot is None:
            self.chipconfig.iot = False
        if self.chipconfig.cqdma_base is None:
            self.chipconfig.cqdma_base = None
        if self.chipconfig.gcpu_base is None:
            self.chipconfig.gcpu_base = None
        if self.chipconfig.sej_base is None:
            self.chipconfig.sej_base = None
        if self.chipconfig.dacode is None:
            self.chipconfig.dacode = hwcode
        if self.chipconfig.ap_dma_mem is None:
            self.chipconfig.ap_dma_mem = 285212672 + 416
        if self.chipconfig.damode is None:
            self.chipconfig.damode = DAmodes.LEGACY
        if self.chipconfig.dxcc_base is None:
            self.chipconfig.dxcc_base = None
        if self.chipconfig.meid_addr is None:
            self.chipconfig.meid_addr = None
        if self.chipconfig.socid_addr is None:
            self.chipconfig.socid_addr = None
        if self.chipconfig.prov_addr is None:
            self.chipconfig.prov_addr = None

    def init_hwcode(self, hwcode):
        self.hwcode = hwcode
        if hwcode in hwconfig:
            self.chipconfig = hwconfig[hwcode]
        else:
            self.chipconfig = Chipconfig()
        self.default_values(hwcode)

    def get_watchdog_addr(self):
        wdt = self.chipconfig.watchdog
        if wdt != 0:
            if wdt == 268464128:
                return [wdt, 570425444]
            elif wdt == 270606336:
                return [wdt, 570425344]
            elif wdt == 270602240:
                return [wdt, 570425444]
            elif wdt == 268465152:
                return [wdt, 570425344]
            elif wdt == 3221225472:
                return [wdt, 8804]
            elif wdt == 2684551168:
                return [wdt, 8704]
            elif wdt == 8704:
                if self.hwcode == 25206 or self.hwcode == 33123:
                    return [wdt, 1628176384]
                elif self.hwcode == 25169 or self.hwcode == 25878:
                    return [wdt, 2147680256]
                elif self.hwcode == 25173:
                    return [wdt, 1881014272]
                else:
                    return [wdt, 1879199744]
            else:
                return [wdt, 570425444]

    def bmtsettings(self, hwcode):
        bmtflag = 1
        bmtblockcount = 0
        bmtpartsize = 0
        if hwcode in [26002, 33063, 25969]:
            if self.daconfig.storage.flashtype == 'emmc':
                bmtflag = 1
                bmtblockcount = 168
                bmtpartsize = 22020096
        elif hwcode in [25968, 33127, 25984, 26421, 26451, 26453, 26450, 26005, 26517, 26471, 26519, 33123, 33063]:
            bmtflag = 1
            bmtpartsize = 0
        elif hwcode in [25969]:
            if self.daconfig.storage.flashtype == 'nand':
                bmtflag = 0
                bmtblockcount = 56
                bmtpartsize = 14680064
            elif self.daconfig.storage.flashtype == 'emmc':
                bmtflag = 1
                bmtblockcount = 168
                bmtpartsize = 22020096
        elif hwcode in [25973]:
            if self.daconfig.storage.flashtype == 'nand':
                bmtflag = 0
                bmtblockcount = 80
            elif self.daconfig.storage.flashtype == 'emmc':
                bmtflag = 1
                bmtblockcount = 168
                bmtpartsize = 22020096
        elif hwcode in [25986]:
            if self.daconfig.storage.flashtype == 'emmc':
                bmtflag = 2
                bmtblockcount = 168
                bmtpartsize = 22020096
        elif hwcode in [25970]:
            if self.daconfig.storage.flashtype == 'nand':
                bmtflag = 0
                bmtpartsize = 22020096
                bmtblockcount = 168
            elif self.daconfig.storage.flashtype == 'emmc':
                bmtflag = 0
                bmtpartsize = 168
                bmtblockcount = 80
        elif hwcode in [25975, 25987, 25993]:
            if self.daconfig.storage.flashtype == 'nand':
                bmtflag = 0
                bmtpartsize = 10485760
                bmtblockcount = 168
        self.bmtflag = bmtflag
        self.bmtblockcount = bmtblockcount
        self.bmtpartsize = bmtpartsize
        return (bmtflag, bmtblockcount, bmtpartsize)
