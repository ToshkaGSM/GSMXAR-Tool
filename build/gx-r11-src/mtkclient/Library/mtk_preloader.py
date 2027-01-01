# MTK Flash Client (c) B.Kerler 2018-2025. GNU GPL v3.
# Modified for MTKClient Pro 3.0, December 2026. Stock service builds only.
# See LICENSE and ops/stock_tree.py for the build-time selection of features.
import os
import logging
import sys
import time
from enum import Enum
from struct import unpack, pack
from binascii import hexlify
from mtkclient.Library.settings import HwParam
from mtkclient.Library.gui_utils import LogBase, logsetup, progress
from mtkclient.Library.error import ErrorHandler
from mtkclient.config.brom_config import DAmodes
USBDL_BIT_EN = 1
USBDL_BROM = 2
USBDL_TIMEOUT_MASK = 65532
USBDL_TIMEOUT_MAX = USBDL_TIMEOUT_MASK >> 2
USBDL_MAGIC = 1145831424
MISC_LOCK_KEY_MAGIC = 44440

def calc_xflash_checksum(data):
    checksum = 0
    pos = 0
    for i in range(0, len(data) // 4):
        checksum += unpack('<I', data[i * 4:i * 4 + 4])[0]
        pos += 4
    if len(data) % 4 != 0:
        for i in range(4 - len(data) % 4):
            checksum += data[pos]
            pos += 1
    return checksum & 4294967295

class Preloader(metaclass=LogBase):

    class Rsp(Enum):
        NONE = b''
        CONF = b'i'
        STOP = b'\x96'
        ACK = b'Z'
        NACK = b'\xa5'

    class Cap(Enum):
        PL_CAP0_XFLASH_SUPPORT = 1 << 0
        PL_CAP0_MEID_SUPPORT = 1 << 1
        PL_CAP0_SOCID_SUPPORT = 1 << 2

    class Cmd(Enum):
        SEND_PARTITION_DATA = b'p'
        JUMP_TO_PARTITION = b'q'
        CHECK_USB_CMD = b'r'
        STAY_STILL = b'\x80'
        CMD_88 = b'\x88'
        CMD_READ16_A2 = b'\xa2'
        I2C_INIT = b'\xb0'
        I2C_DEINIT = b'\xb1'
        I2C_WRITE8 = b'\xb2'
        I2C_READ8 = b'\xb3'
        I2C_SET_SPEED = b'\xb4'
        I2C_INIT_EX = b'\xb6'
        I2C_DEINIT_EX = b'\xb7'
        I2C_WRITE8_EX = b'\xb8'
        "\n        / Boot-loader resposne from BLDR_CMD_READY (0xB8)\n        STATUS_READY                0x00        // secure RO is found and ready to serve\n        STATUS_SECURE_RO_NOT_FOUND  0x01        // secure RO is not found: first download? => dead end...\n        STATUS_SUSBDL_NOT_SUPPORTED 0x02        // BL didn't enable Secure USB DL\n        "
        I2C_READ8_EX = b'\xb9'
        I2C_SET_SPEED_EX = b'\xba'
        GET_MAUI_FW_VER = b'\xbf'
        OLD_SLA_SEND_AUTH = b'\xc1'
        OLD_SLA_GET_RN = b'\xc2'
        OLD_SLA_VERIFY_RN = b'\xc3'
        PWR_INIT = b'\xc4'
        PWR_DEINIT = b'\xc5'
        PWR_READ16 = b'\xc6'
        PWR_WRITE16 = b'\xc7'
        CMD_C8 = b'\xc8'
        READ16 = b'\xd0'
        READ32 = b'\xd1'
        WRITE16 = b'\xd2'
        WRITE16_NO_ECHO = b'\xd3'
        WRITE32 = b'\xd4'
        JUMP_DA = b'\xd5'
        JUMP_BL = b'\xd6'
        SEND_DA = b'\xd7'
        GET_TARGET_CONFIG = b'\xd8'
        SEND_ENV_PREPARE = b'\xd9'
        brom_register_access = b'\xda'
        UART1_LOG_EN = b'\xdb'
        UART1_SET_BAUDRATE = (b'\xdc',)
        BROM_DEBUGLOG = (b'\xdd',)
        JUMP_DA64 = (b'\xde',)
        GET_BROM_LOG_NEW = (b'\xdf',)
        SEND_CERT = (b'\xe0',)
        GET_ME_ID = b'\xe1'
        SEND_AUTH = b'\xe2'
        SLA = b'\xe3'
        CMD_E4 = b'\xe4'
        CMD_E5 = b'\xe5'
        CMD_E6 = b'\xe6'
        GET_SOC_ID = b'\xe7'
        CMD_E8 = b'\xe8'
        ZEROIZATION = b'\xf0'
        GET_PL_CAP = b'\xfb'
        CMD_FA = b'\xfa'
        GET_HW_SW_VER = b'\xfc'
        GET_HW_CODE = b'\xfd'
        GET_BL_VER = b'\xfe'
        GET_VERSION = b'\xff'

    def __init__(self, mtk, loglevel=logging.INFO):
        self.mtk = mtk
        self.__logger, self.info, self.debug, self.warning, self.error = logsetup(self, self.__logger, loglevel, mtk.config.gui)
        self.info = self.__logger.info
        self.debug = self.__logger.debug
        self.error = self.__logger.error
        self.eh = ErrorHandler()
        self.gcpu = None
        self.config = mtk.config
        self.display = True
        self.rbyte = self.mtk.port.rbyte
        self.rword = self.mtk.port.rword
        self.rdword = self.mtk.port.rdword
        self.usbread = self.mtk.port.usbread
        self.usbwrite = self.mtk.port.usbwrite
        self.echo = self.mtk.port.echo
        self.sendcmd = self.mtk.port.mtk_cmd

    def init(self, display=True, directory: str=None):
        if directory:
            self.mtk.config.hwparam_path = directory
        if os.path.exists(os.path.join(self.mtk.config.hwparam_path, '.state')):
            try:
                os.remove(os.path.join(self.mtk.config.hwparam_path, '.state'))
            except OSError:
                pass
        readsocid = self.config.readsocid
        if self.config.chipconfig.damode == DAmodes.XML:
            readsocid = True
        skipwdt = self.config.skipwdt
        self.info('Status: Waiting for PreLoader VCOM, please reconnect mobile/iot device to brom mode')
        self.config.set_gui_status(self.config.tr('Status: Waiting for connection'))
        res = False
        maxtries = 100
        tries = 0
        while not res and tries < 1000:
            if self.mtk.serialportname:
                res = self.mtk.port.serial_handshake(maxtries=maxtries)
            else:
                res = self.mtk.port.handshake(maxtries=maxtries)
            if not res:
                if display:
                    self.error('Status: Handshake failed, retrying...')
                    self.config.set_gui_status(self.config.tr('Status: Handshake failed, retrying...'))
                self.mtk.port.close()
                tries += 1
        if tries == 1000:
            return False
        if not self.echo(self.Cmd.GET_HW_CODE.value):
            if not self.echo(self.Cmd.GET_HW_CODE.value):
                self.error('Sync error. Please power off the device and retry.')
                self.config.set_gui_status(self.config.tr('Sync error. Please power off the device and retry.'))
            return False
        val = self.rdword()
        if val is None or self.config.iot:
            self.config.hwver = self.read_a2(2147483648)
            self.config.hwcode = self.read_a2(2147483656)
            self.config.hw_sub_code = self.read_a2(2147483660)
            self.config.swver = (self.read32(2686189832) & 4294901760) >> 16
            self.config.iot = True
            self.info('Detected iot mode !')
        else:
            self.config.hwcode = val >> 16 & 65535
            self.config.hwver = val & 65535
            self.info('Detected regular mode !')
        self.config.init_hwcode(self.config.hwcode)
        cpu = self.config.chipconfig.name
        if self.display:
            self.info('\tCPU:\t\t\t' + cpu + '(' + self.config.chipconfig.description + ')')
            self.config.cpu = cpu.replace('/', '_')
            self.info('\tHW version:\t\t' + hex(self.config.hwver))
            self.info('\tWDT:\t\t\t' + hex(self.config.chipconfig.watchdog))
            self.info('\tUart:\t\t\t' + hex(self.config.chipconfig.uart))
            self.info('\tBrom payload addr:\t' + hex(self.config.chipconfig.brom_payload_addr))
            self.info('\tDA payload addr:\t' + hex(self.config.chipconfig.da_payload_addr))
            if self.config.chipconfig.cqdma_base is not None:
                self.info('\tCQ_DMA addr:\t\t' + hex(self.config.chipconfig.cqdma_base))
            self.info('\tVar1:\t\t\t' + hex(self.config.chipconfig.var1))
        if not skipwdt:
            if self.display:
                self.info('Disabling Watchdog...')
            self.setreg_disablewatchdogtimer(self.config.hwcode, self.config.hwver)
        if self.display:
            self.info('HW code:\t\t\t' + hex(self.config.hwcode))
        self.config.target_config = self.get_target_config(self.display)
        self.info('Get Target info')
        self.get_blver()
        self.get_bromver()
        meid = None
        if self.config.chipconfig.iot:
            self.config.iot = True
        if self.config.hwcode in [25185]:
            self.config.iot = True
        if not self.config.iot:
            res = self.get_hw_sw_ver()
            self.config.hw_sub_code = 0
            self.config.hwver = 0
            self.config.swver = 0
            if res != -1:
                self.config.hw_sub_code = res[0]
                self.config.hwver = res[1]
                self.config.swver = res[2]
        if self.display:
            self.info('\tHW subcode:\t\t' + hex(self.config.hw_sub_code))
            self.info('\tHW Ver:\t\t\t' + hex(self.config.hwver))
            self.info('\tSW Ver:\t\t\t' + hex(self.config.swver))
        if not self.config.iot:
            meid = self.get_meid()
        if meid is not None:
            self.config.hwparam = HwParam(self.mtk.config, self.config.meid.hex(), self.mtk.config.hwparam_path)
        else:
            self.config.hwparam = HwParam(self.mtk.config, '', self.mtk.config.hwparam_path)
        if meid is not None:
            self.config.hwparam.writesetting('hwcode', hex(self.config.hwcode))
            self.config.set_meid(meid)
            if self.display:
                self.info('ME_ID:\t\t\t' + hexlify(meid).decode('utf-8').upper())
            if readsocid or self.config.chipconfig.socid_addr:
                socid = self.get_socid()
                if len(socid) >= 16:
                    self.config.set_socid(socid)
                if self.display:
                    if socid != b'':
                        self.info('SOC_ID:\t\t\t' + hexlify(socid).decode('utf-8').upper())
                        self.config.hwparam.writesetting('socid', hexlify(socid).decode('utf-8'))
        if self.config.auth is not None and self.config.is_brom and self.config.target_config['daa']:
            if os.path.exists(self.config.auth):
                authdata = open(self.config.auth, 'rb').read()
                self.send_auth(authdata)
            else:
                self.error(f"Couldn't find auth file {self.config.auth}")
        elif self.config.is_brom and self.config.target_config['daa']:
            self.warning('Auth file is required. Use --auth option.')
        if self.config.cert is not None and self.config.is_brom and self.config.target_config['daa']:
            if os.path.exists(self.config.cert):
                certdata = open(self.config.cert, 'rb').read()
                self.send_root_cert(certdata)
            else:
                self.error(f"Couldn't find cert file {self.config.cert}")
        if self.config.iot:
            if self.config.hwcode == 25185:
                RTC_BASE = 2691760128
                PMU_BASE = 2691694592
                EMI_REMAP = 2689662976
                RGU_BASE = 2684551168
                GPIO_BASE = 2684485632
                MR_BOOTCODE = 0
                MR_FB0RB1 = 2
                MR_FB1RB0 = 3
                if self.config.swver == 13760 and self.config.hw_sub_code == 32768:
                    if self.config.hwver == 51969:
                        self.info('MTK 6261DA detected :)')
                    else:
                        self.info('MTK 6261MA detected :)')
                    sys.stdout.flush()
                    self.write16(RGU_BASE, 8704)
                    self.write16(PMU_BASE + 2600, 32768)
                    self.write16(PMU_BASE + 2596, 2)
                    self.write32(EMI_REMAP, self.read32(EMI_REMAP) | MR_FB0RB1)
                elif self.config.hw_sub_code == 32768:
                    if self.config.swver == 13824:
                        self.info('MTK 2503 detected :)')
                    elif self.config.swver == 30272:
                        self.info('MTK 2503DV detected :)')
                    sys.stdout.flush()
                    self.write16(PMU_BASE + 2600, self.read16(2691697192 | 16384))
                    self.write16(PMU_BASE + 2560, self.read16(2691697152) | 16)
                    self.write16(RGU_BASE, 8704)
                    self.write32(GPIO_BASE + 792, 8192)
                    self.write32(GPIO_BASE + 20, 8192)
                    self.write32(GPIO_BASE + 3160, 7340032)
                    self.write16(RTC_BASE + 76, 6743)
                    self.write16(RTC_BASE + 76, 11112)
                    self.write16(RTC_BASE + 76, 1070)
                    self.write16(RTC_BASE + 16, 0)
                    self.write16(RTC_BASE + 8, 0)
                    self.write16(RTC_BASE + 12, 0)
                    self.write16(RTC_BASE + 116, 1)
                    self.write16(RTC_BASE + 80, 41815)
                    self.write16(RTC_BASE + 84, 26578)
                    self.write16(RTC_BASE + 116, 1)
                    self.write16(RTC_BASE + 104, 22634)
                    self.write16(RTC_BASE + 116, 1)
                    self.write16(RTC_BASE + 104, 37174)
                    self.write16(RTC_BASE + 116, 1)
                    self.write16(RTC_BASE, 17166)
                    self.write16(RTC_BASE + 116, 1)
                    '\n                    self.write32(0xA0510000, self.read32(0xA0510000) | 2) # Set MB0 to Bank0 and MB1 to Bank1, map rom to ram\n\n                    # SetLongPressPWKEY\n                    self.write16(0xA0700F00, 0x0041)\n                    self.write16(0xA0700F00, 0x0051)\n                    self.write16(0xA0700F00, 0x0041)\n                    '
                    self.write32(EMI_REMAP, self.read32(EMI_REMAP) | MR_FB0RB1)
        if self.config.target_config['sla'] and self.config.chipconfig.damode == DAmodes.XML:
            self.handle_sla(func=None, isbrom=self.config.is_brom)
        return True

    def read_a2(self, addr, dwords=1) -> list:
        cmd = self.Cmd.CMD_READ16_A2
        if self.echo(cmd.value):
            if self.echo(pack('>I', addr)):
                self.echo(pack('>I', dwords))
                return unpack('>H', self.usbread(2))[0]
        return []

    def read(self, addr, dwords=1, length=32, direct: bool=False) -> list:
        result = []
        cmd = self.Cmd.READ16 if length == 16 else self.Cmd.READ32
        if self.echo(cmd.value):
            if self.echo(pack('>I', addr)):
                ack = self.echo(pack('>I', dwords))
                status = self.rword()
                if ack and status <= 255:
                    if length == 32:
                        result = self.rdword(dwords, direct=direct)
                    else:
                        result = self.rword(dwords)
                    status2 = unpack('>H', self.usbread(2))[0]
                    if status2 <= 255:
                        return result
                else:
                    self.error(self.eh.status(status))
        return result

    def read32(self, addr, dwords=1) -> (list, int):
        return self.read(addr, dwords, 32)

    def read32_direct(self, addr, dwords=1) -> (list, int):
        return self.read(addr, dwords, 32, direct=True)

    def read16(self, addr, dwords=1) -> (list, int):
        return self.read(addr, dwords, 16)

    def write(self, addr, values, length=32) -> bool:
        cmd = self.Cmd.WRITE16 if length == 16 else self.Cmd.WRITE32
        packfmt = '>H' if length == 16 else '>I'
        if isinstance(values, int):
            values = [values]
        if self.echo(cmd.value):
            if self.echo(pack('>I', addr)):
                ack = self.echo(pack('>I', len(values)))
                status = self.rword()
                if status > 255:
                    self.error(f'Error on da_write{length}, addr {hex(addr)}, {self.eh.status(status)}')
                    return False
                if ack and status <= 3:
                    for val in values:
                        if not self.echo(pack(packfmt, val)):
                            break
                    status2 = self.rword()
                    if status2 <= 255:
                        return True
                    else:
                        self.error(f'Error on da_write{length}, addr {hex(addr)}, {self.eh.status(status2)}')
            else:
                self.error(f'Error on da_write{length}, addr {hex(addr)}, write address')
        else:
            self.error(f'Error on da_write{length}, addr {hex(addr)}, send cmd')
        return False

    def write16(self, addr, words) -> bool:
        return self.write(addr, words, 16)

    def write32(self, addr, dwords) -> bool:
        return self.write(addr, dwords, 32)

    def run_ext_cmd(self, cmd: bytes=b'\xb1'):
        self.usbwrite(self.Cmd.CMD_C8.value)
        assert self.usbread(1) == self.Cmd.CMD_C8.value
        self.usbwrite(cmd)
        assert self.usbread(1) == cmd
        self.usbread(1)
        self.usbread(2)

    def setreg_disablewatchdogtimer(self, hwcode, hwver):
        """
        SetReg_DisableWatchDogTimer; BRom_WriteCmd32(): Reg 0x10007000[1]={ Value 0x22000000 }.
        """
        addr, value = self.config.get_watchdog_addr()
        if hwcode in [9765, 9507, 30338, 30342, 22834]:
            self.write16(2718236672, 8704)
            res = True
        elif hwcode == 25185:
            if hwver in [51714, 51969]:
                '\n                self.write16(0x80000000, 0x1)\n                self.write16(0x80000008, 0x1)\n                self.write16(0x8000000C, 0x1)\n                self.write16(0x80000000, 0x1)\n                self.write16(0x80000004, 0x1)\n                self.write16(0xA01C0108, 0x2)\n                ##\n                self.read32(0xA01C0108)\n                self.write16(0xA0700A28, self.read16(0xA0700A28) | 0x4000)\n                self.write16(0xA0700A00, self.read16(0xA0700A00) | 0x1)\n                self.write16(0xA0030000, 0x2200)\n                self.read16(0xA0710000)\n                self.read16(0xA0710050)\n                self.read16(0xA0710054)\n                self.write16(0xA0710068, 0x586A)\n                self.write16(0xA0710074, 0x0001)\n                self.read16(0xA0710000)\n                self.write16(0xA0710068, 0x9136)\n                self.write16(0xA0710074, 0x0001)\n                self.read16(0xA0710000)\n                self.write16(0xA0710071, 0x430E)\n                self.write16(0xA0710074, 0x0001)\n                self.read16(0xA0710000)\n                # D8\n                self.write32(0xA0510000, self.read32(0xA0510000) | 2)\n                self.write32(0xA0510000, self.read32(0xA0510000) | 2)\n                '
                self.write16(2684551168, 8704)
                self.write16(2198274056, 43981)
                self.write16(2198274064, 3)
                self.write32(2689662976, self.read32(2689662976, 1) | 2)
            else:
                self.write16(2684551168, 8704)
            res = True
        elif hwcode in [25973, 25975]:
            '\n            SoCs which share the same watchdog IP as mt6577 must use 16-bit I/O.\n            For example: mt6575, mt8317 and mt8377 (their hwcodes are 0x6575).\n            '
            res = self.write16(addr, value)
        else:
            res = self.write32(addr, value)
            if res and hwcode == 26002:
                '\n                mt6592 has an additional watchdog register at 0x10000500.\n                TODO: verify if writing to this register is actually needed.\n                '
                res = self.write32(268436736, 570425344)
        if not res:
            self.error('Received wrong SetReg_DisableWatchDogTimer response')
            return False
        else:
            return True

    def get_bromver(self):
        if self.usbwrite(self.Cmd.GET_VERSION.value):
            res = self.usbread(1)
            self.mtk.config.bromver = unpack('B', res)[0]
            return self.mtk.config.bromver
        return -1

    def get_blver(self):
        if self.usbwrite(self.Cmd.GET_BL_VER.value):
            res = self.usbread(1)
            if res == self.Cmd.GET_BL_VER.value:
                self.info('BROM mode detected.')
                self.mtk.config.is_brom = True
            self.mtk.config.blver = unpack('B', res)[0]
            return self.mtk.config.blver
        return -1

    def get_target_config(self, display=True):
        if self.echo(self.Cmd.GET_TARGET_CONFIG.value):
            target_config, status = unpack('>IH', self.rbyte(6))
            sbc = True if target_config & 1 else False
            sla = True if target_config & 2 else False
            daa = True if target_config & 4 else False
            swjtag = True if target_config & 6 else False
            epp = True if target_config & 8 else False
            cert = True if target_config & 16 else False
            memread = True if target_config & 32 else False
            memwrite = True if target_config & 64 else False
            cmd_c8 = True if target_config & 128 else False
            if display:
                self.info(f'Target config:\t\t{hex(target_config)}')
                self.info(f'\tSBC enabled:\t\t{sbc}')
                self.info(f'\tSLA enabled:\t\t{sla}')
                self.info(f'\tDAA enabled:\t\t{daa}')
                self.info(f'\tSWJTAG enabled:\t\t{swjtag}')
                self.info(f'\tEPP_PARAM at 0x600 after EMMC_BOOT/SDMMC_BOOT:\t{epp}')
                self.info(f'\tRoot cert required:\t{cert}')
                self.info(f'\tMem read auth:\t\t{memread}')
                self.info(f'\tMem write auth:\t\t{memwrite}')
                self.info(f'\tCmd 0xC8 blocked:\t{cmd_c8}')
            if status > 255:
                raise Exception('Get Target Config Error')
            return {'sbc': sbc, 'sla': sla, 'daa': daa, 'epp': epp, 'cert': cert, 'memread': memread, 'memwrite': memwrite, 'cmdC8': cmd_c8}
        else:
            self.warning('CMD Get_Target_Config not supported.')
            return {'sbc': False, 'sla': False, 'daa': False, 'epp': False, 'cert': False, 'memread': False, 'memwrite': False, 'cmdC8': False}

    def jump_da(self, addr):
        self.info(f'Jumping to {hex(addr)}')
        self.config.set_gui_status(self.config.tr(f'Jumping to {hex(addr)}'))
        if self.echo(self.Cmd.JUMP_DA.value):
            self.usbwrite(pack('>I', addr))
            data = b''
            try:
                resaddr = self.rdword()
            except Exception as e:
                self.error(f'Jump_DA Resp2 {str(e)} ,' + hexlify(data).decode('utf-8'))
                self.config.set_gui_status(self.config.tr('DA Error'))
                return False
            if resaddr == addr:
                try:
                    status = self.rword()
                    time.sleep(0.1)
                except Exception as e:
                    self.error(f'Jump_DA No data available {str(e)} ,' + hexlify(data).decode('utf-8'))
                    self.config.set_gui_status(self.config.tr('DA Error'))
                    return False
                if status == 0:
                    self.info(f'Jumping to {hex(addr)}: ok.')
                    self.config.set_gui_status(self.config.tr(f'Jumping to {hex(addr)}: ok.'))
                    return True
            self.error(f'Jump_DA status error:{self.eh.status(status)}')
            self.config.set_gui_status(self.config.tr('DA Error'))
        return False

    def uart1_log_enable(self):
        if self.echo(self.Cmd.UART1_LOG_EN):
            status = self.rword()
            if status == 0:
                return True
            else:
                self.error(f'Uart1 log enable error:{self.eh.status(status)}')
        return False

    def uart1_set_baud(self, baudrate):
        if self.echo(self.Cmd.UART1_SET_BAUDRATE.value):
            self.usbwrite(pack('>I', baudrate))
            status = self.rword()
            if status == 0:
                return True
            else:
                self.error(f'Uart1 set baudrate error:{self.eh.status(status)}')
        return False

    def send_root_cert(self, cert):
        gen_chksum, data = self.prepare_data(b'', cert)
        if self.echo(self.Cmd.SEND_CERT.value):
            if self.echo(pack('>I', len(data))):
                status = self.rword()
                if 0 <= status <= 255:
                    if not self.upload_data(cert, gen_chksum):
                        self.error('Error on uploading certificate.')
                        return False
                    return True
                self.error(f'Send cert error:{self.eh.status(status)}')
        return False

    def send_auth(self, auth):
        gen_chksum, data = self.prepare_data(data=auth, sigdata=b'', maxsize=len(auth))
        if self.echo(self.Cmd.SEND_AUTH.value):
            length = len(data)
            self.usbwrite(int.to_bytes(length, 4, 'big'))
            rlen = self.rdword()
            if rlen != length:
                return False
            self.config.set_gui_status(self.config.tr('Uploading data.'))
            status = self.rword()
            if status < 255:
                bytestowrite = len(data)
                pos = 0
                maxoutsize = self.mtk.port.cdc.EP_IN.wMaxPacketSize
                while bytestowrite > 0:
                    size = min(bytestowrite, maxoutsize)
                    self.usbwrite(data[pos:pos + size])
                    bytestowrite -= size
                    pos += size
                self.usbwrite(b'')
                time.sleep(0.035)
                crc = self.rword()
                _ = crc
                status = self.rword()
                if 0 <= status <= 255:
                    return True
            if status == 7436:
                self.info('No auth needed.')
            else:
                self.error(f'Send auth error:{self.eh.status(status)}')
        return False

    def handle_sla(self, func=None, isbrom: bool=True):
        raise RuntimeError('Требуется заводская авторизация производителя.')

    def get_brom_log(self):
        if self.echo(self.Cmd.BROM_DEBUGLOG.value):
            length = self.rdword()
            logdata = self.rbyte(length)
            return logdata
        else:
            self.error('Brom log cmd not supported.')
        return b''

    def get_brom_log_new(self):
        if self.echo(self.Cmd.GET_BROM_LOG_NEW.value):
            length = self.rdword()
            logdata = self.rbyte(length)
            status = self.rword()
            if status == 0:
                return logdata
            else:
                self.error(f'Brom log status error:{self.eh.status(status)}')
        return b''

    def get_hwcode(self):
        res = self.sendcmd(self.Cmd.GET_HW_CODE.value, 4)
        return unpack('>HH', res)

    def get_plcap(self):
        res = self.sendcmd(self.Cmd.GET_PL_CAP.value, 8)
        self.mtk.config.plcap = unpack('>II', res)
        return self.mtk.config.plcap

    def get_hw_sw_ver(self):
        res = self.sendcmd(self.Cmd.GET_HW_SW_VER.value, 8)
        return unpack('>HHHH', res)

    def get_meid(self):
        if self.usbwrite(self.Cmd.GET_BL_VER.value):
            res = self.usbread(1)
            if res == self.Cmd.GET_BL_VER.value:
                self.usbwrite(self.Cmd.GET_ME_ID.value)
                if self.usbread(1) == self.Cmd.GET_ME_ID.value:
                    length = unpack('>I', self.usbread(4))[0]
                    self.mtk.config.meid = self.usbread(length)
                    status = unpack('<H', self.usbread(2))[0]
                    if status == 0:
                        self.config.is_brom = True
                        return self.mtk.config.meid
                    else:
                        self.error('Error on get_meid: ' + self.eh.status(status))
            elif int.from_bytes(res, 'little') > 2:
                self.usbwrite(self.Cmd.GET_ME_ID.value)
                if self.usbread(1) == self.Cmd.GET_ME_ID.value:
                    length = unpack('>I', self.usbread(4))[0]
                    self.mtk.config.meid = self.usbread(length)
                    status = unpack('<H', self.usbread(2))[0]
                    self.config.is_brom = False
                    if status == 0:
                        return self.mtk.config.meid
                    else:
                        self.error('Error on get_meid: ' + self.eh.status(status))
                self.config.is_brom = False
        return None

    def get_socid(self):
        if self.usbwrite(self.Cmd.GET_BL_VER.value):
            res = self.usbread(1)
            if res == self.Cmd.GET_BL_VER.value:
                self.usbwrite(self.Cmd.GET_SOC_ID.value)
                if self.usbread(1) == self.Cmd.GET_SOC_ID.value:
                    length = unpack('>I', self.usbread(4))[0]
                    self.mtk.config.socid = self.usbread(length)
                    status = unpack('<H', self.usbread(2))[0]
                    if status == 0:
                        return self.mtk.config.socid
                    else:
                        self.error('Error on get_socid: ' + self.eh.status(status))
            elif int.from_bytes(res, 'little') > 2:
                self.usbwrite(self.Cmd.GET_SOC_ID.value)
                if self.usbread(1) == self.Cmd.GET_SOC_ID.value:
                    length = unpack('>I', self.usbread(4))[0]
                    self.mtk.config.socid = self.usbread(length)
                    status = unpack('<H', self.usbread(2))[0]
                    self.config.is_brom = False
                    if status == 0:
                        return self.mtk.config.socid
                    else:
                        self.error('Error on get_socid: ' + self.eh.status(status))
                self.config.is_brom = False
        return b''

    @staticmethod
    def prepare_data(data, sigdata=b'', maxsize=0):
        gen_chksum = 0
        data = data[:maxsize] + sigdata
        if len(data + sigdata) % 2 != 0:
            data += b'\x00'
        for x in range(0, len(data), 2):
            gen_chksum ^= unpack('<H', data[x:x + 2])[0]
        if len(data) & 1 != 0:
            gen_chksum ^= data[-1:]
        return (gen_chksum, data)

    def upload_data(self, data, gen_chksum):
        self.config.set_gui_status(self.config.tr('Uploading data.'))
        bytestowrite = len(data)
        if hasattr(self.mtk.port.cdc, 'EP_IN'):
            maxinsize = self.mtk.port.cdc.EP_IN.wMaxPacketSize
        else:
            maxinsize = 1024
        pos = 0
        while bytestowrite > 0:
            _sz = min(bytestowrite, maxinsize)
            self.usbwrite(data[pos:pos + _sz])
            bytestowrite -= _sz
            pos += _sz
            if pos % 8192 == 0:
                self.usbwrite(b'')
        if self.config.hwcode != 9521:
            self.usbwrite(b'')
            time.sleep(0.12)
        try:
            res = self.rword(2)
            if isinstance(res, tuple) and res == []:
                self.error('No reply from da loader.')
                return False
            if isinstance(res, tuple):
                checksum, status = res
                if gen_chksum != checksum and checksum != 0:
                    self.warning("Checksum of upload doesn't match !")
                if 0 <= status <= 255:
                    return True
                else:
                    self.error('upload_data failed with error: ' + self.eh.status(status))
                    return False
            else:
                self.error('Error on getting checksum while uploading data.')
                return False
        except Exception as e:
            self.error(f'upload_data resp error : {str(e)}')
            return False

    def send_env_prepare(self, address, size, dadata):
        self.config.set_gui_status(self.config.tr('Sending ENV.'))
        gen_chksum, data = self.prepare_data(dadata, b'', size)
        if not self.echo(self.Cmd.SEND_ENV_PREPARE.value):
            self.error('Error on ENV cmd')
            self.config.set_gui_status(self.config.tr('Error on DA_Send cmd'))
            return False
        if not self.echo(address):
            self.error('Error on ENV address')
            self.config.set_gui_status(self.config.tr('Error on DA_Send address'))
            return False
        if not self.echo(len(data)):
            self.error('Error on ENV size')
            self.config.set_gui_status(self.config.tr('Error on DA_Send size'))
            return False
        if not self.echo(67149824):
            self.error('Error on ENV Addr1')
            self.config.set_gui_status(self.config.tr('Error on ENV Addr1'))
            return False
        if not self.echo(4096):
            self.error('Error on ENV Size1')
            self.config.set_gui_status(self.config.tr('Error on ENV Size1'))
            return False
        status = self.rword()
        if status != 0:
            return False
        if self.upload_data(data, gen_chksum):
            tmp = self.rdword()
            tmp2 = self.rword()
            self.usbwrite(b'Z')
            tmp = self.rword()
            self.usbwrite(b'Z')
            self.usbwrite(b'\x00')
            tmp = self.rword()
            self.usbwrite(b'Z')
            tmp = self.rword()
            self.usbwrite(b'Z')
            self.usbwrite(b'i')
            tmp = self.rword()
            self.usbwrite(b'Z')
            tmp = self.rword()
            self.usbwrite(b'Z')
            tmp = self.rword()
            tmp = self.rdword()
            self.usbwrite(b'Z')
            tmp = self.rword()
            tmp = self.rdword()
            _ = tmp
            _ = tmp2
            return True
        return False

    def send_da(self, address, size, sig_len, dadata):
        self.config.set_gui_status(self.config.tr('Sending DA.'))
        gen_chksum, data = self.prepare_data(dadata[:-sig_len], dadata[-sig_len:], size)
        if not self.echo(self.Cmd.SEND_DA.value):
            self.error('Error on DA_Send cmd')
            self.config.set_gui_status(self.config.tr('Error on DA_Send cmd'))
            return False
        if not self.echo(address):
            self.error('Error on DA_Send address')
            self.config.set_gui_status(self.config.tr('Error on DA_Send address'))
            return False
        if not self.echo(len(data)):
            self.error('Error on DA_Send size')
            self.config.set_gui_status(self.config.tr('Error on DA_Send size'))
            return False
        if not self.echo(sig_len):
            self.error('Error on DA_Send sig_len')
            self.config.set_gui_status(self.config.tr('Error on DA_Send sig_len'))
            return False
        status = self.rword()
        if status == 7437:
            self.info('SLA required ...')
            if not self.handle_sla(func=None, isbrom=self.config.is_brom):
                self.info('Bad sla challenge :(')
                return False
            status = 0
        if 0 <= status <= 255:
            if not self.upload_data(data, gen_chksum):
                self.error('Error on uploading da data')
                return False
            else:
                return True
        self.error(f'DA_Send status error:{self.eh.status(status)}')
        self.config.set_gui_status(self.config.tr('Error on DA_Send'))
        return False
