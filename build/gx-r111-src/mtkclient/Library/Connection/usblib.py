# MTK Flash Client (c) B.Kerler 2018-2025. GNU GPL v3.
# Modified for MTKClient Pro 3.0, December 2026. Stock service builds only.
# See LICENSE and ops/stock_tree.py for the build-time selection of features.
import logging
import os
import sys
from queue import Queue
import usb.core
import usb.util
import time
import inspect
import traceback
import array
import usb.backend.libusb0
import usb.backend.libusb1
from struct import pack, calcsize
from enum import Enum
from binascii import hexlify
from ctypes import c_void_p, c_int
from mtkclient.Library.DA.xmlflash.xml_param import max_xml_data_length
from mtkclient.Library.utils import write_object
from mtkclient.Library.Connection.devicehandler import DeviceClass
USB_DIR_OUT = 0
USB_DIR_IN = 128
USB_TYPE_MASK = 3 << 5
USB_TYPE_STANDARD = 0 << 5
USB_TYPE_CLASS = 1 << 5
USB_TYPE_VENDOR = 2 << 5
USB_TYPE_RESERVED = 3 << 5
USB_RECIP_MASK = 31
USB_RECIP_DEVICE = 0
USB_RECIP_INTERFACE = 1
USB_RECIP_ENDPOINT = 2
USB_RECIP_OTHER = 3
USB_RECIP_PORT = 4
USB_RECIP_RPIPE = 5
tag = 0

class CdcCmds:
    SEND_ENCAPSULATED_COMMAND = 0
    GET_ENCAPSULATED_RESPONSE = 1
    SET_COMM_FEATURE = 2
    GET_COMM_FEATURE = 3
    CLEAR_COMM_FEATURE = 4
    SET_AUX_LINE_STATE = 16
    SET_HOOK_STATE = 17
    PULSE_SETUP = 18
    SEND_PULSE = 19
    SEND_PULSE_TIME = 20
    RING_AUX_JACK = 21
    SET_LINE_CODING = 32
    GET_LINE_CODING = 33
    SET_CONTROL_LINE_STATE = 34
    SEND_BREAK = 35
    SET_RINGER_PARMS = 48
    GET_RINGER_PARMS = 49
    SET_OPERATION_PARMS = 50
    GET_OPERATION_PARMS = 51
    SET_LINE_PARMS = 52
    GET_LINE_PARMS = 53
    DIAL_DIGITS = 54
    SET_UNIT_PARAMETER = 55
    GET_UNIT_PARAMETER = 56
    CLEAR_UNIT_PARAMETER = 57
    GET_PROFILE = 58
    SET_ETHERNET_MULTICAST_FILTERS = 64
    SET_ETHERNET_POWER_MANAGEMENT_PATTERN_FILTER = 65
    GET_ETHERNET_POWER_MANAGEMENT_PATTERN_FILTER = 66
    SET_ETHERNET_PACKET_FILTER = 67
    GET_ETHERNET_STATISTIC = 68
    SET_ATM_DATA_FORMAT = 80
    GET_ATM_DEVICE_STATISTICS = 81
    SET_ATM_DEFAULT_VC = 82
    GET_ATM_VC_STATISTICS = 83
    GET_NTB_PARAMETERS = 128
    GET_NET_ADDRESS = 129
    SET_NET_ADDRESS = 130
    GET_NTB_FORMAT = 131
    SET_NTB_FORMAT = 132
    GET_NTB_INPUT_SIZE = 133
    SET_NTB_INPUT_SIZE = 134
    GET_MAX_DATAGRAM_SIZE = 135
    SET_MAX_DATAGRAM_SIZE = 136
    GET_CRC_MODE = 137
    SET_CRC_MODE = 138

class UsbClass(DeviceClass):

    @staticmethod
    def load_windows_dll():
        if os.name == 'nt':
            try:
                windows_dir = os.path.join(os.path.abspath(os.path.dirname(__file__)), '..', '..', 'Windows')
                try:
                    os.add_dll_directory(windows_dir)
                except Exception:
                    pass
                os.environ['PATH'] = windows_dir + ';' + os.environ['PATH']
            except Exception:
                pass
            del windows_dir

    def __init__(self, loglevel=logging.INFO, portconfig=None, devclass=-1):
        super().__init__(loglevel, portconfig, devclass)
        self.load_windows_dll()
        self.connected = False
        self.timeout = 1000
        self.buffer = array.array('B', [0]) * 1048576
        self.vid = None
        self.pid = None
        self.fast = False
        self.stopbits = None
        self.databits = None
        self.interface = None
        self.parity = None
        self.baudrate = None
        self.EP_IN = None
        self.EP_OUT = None
        self.is_serial = False
        self.queue = Queue()
        if sys.platform.startswith('freebsd') or sys.platform.startswith('linux') or sys.platform.startswith('darwin'):
            self.backend = usb.backend.libusb1.get_backend(find_library=lambda x: 'libusb-1.0.so')
        elif sys.platform.startswith('win32'):
            dll = 'libusb-1.0.dll' if calcsize('P') * 8 == 64 else 'libusb32-1.0.dll'
            library = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', 'Windows', dll))
            self.backend = usb.backend.libusb1.get_backend(find_library=lambda x: library)
        if self.backend is not None:
            try:
                self.backend.lib.libusb_set_option.argtypes = [c_void_p, c_int]
                self.backend.lib.libusb_set_option(self.backend.ctx, 1)
            except Exception:
                self.backend = None

    def set_fast_mode(self, enabled):
        self.fast = bool(enabled)

    def verify_data(self, data, pre='RX:'):
        if self.__logger.level == logging.DEBUG:
            frame = inspect.currentframe()
            stack_trace = traceback.format_stack(frame)
            td = []
            for trace in stack_trace:
                if 'verify_data' not in trace and 'Port' not in trace:
                    td.append(trace)
            self.debug(td[:-1])
        if isinstance(data, bytes) or isinstance(data, bytearray):
            if data[:5] == b'<?xml':
                try:
                    rdata = b''
                    for line in data.split(b'\n'):
                        try:
                            self.debug(pre + line.decode('utf-8'))
                            rdata += line + b'\n'
                        except Exception:
                            v = hexlify(line)
                            self.debug(pre + v.decode('utf-8'))
                    return rdata
                except Exception as err:
                    self.debug(str(err))
                    pass
            if logging.DEBUG >= self.__logger.level:
                self.debug(pre + hexlify(data).decode('utf-8'))
        elif logging.DEBUG >= self.__logger.level:
            self.debug(pre + hexlify(data).decode('utf-8'))
        return data

    def get_interface_count(self):
        if self.vid is not None:
            self.device = usb.core.find(idVendor=self.vid, idProduct=self.pid, backend=self.backend)
            if self.device is None:
                self.debug("Couldn't detect the device. Is it connected ?")
                return False
            try:
                self.device.set_configuration()
            except Exception as err:
                self.debug(str(err))
                pass
            self.configuration = self.device.get_active_configuration()
            self.debug(2, self.configuration)
            return self.configuration.bNumInterfaces
        else:
            self.__logger.error('No device detected. Is it connected ?')
        return 0

    def set_line_coding(self, baudrate=None, parity=0, databits=8, stopbits=1, isFtdi=False):
        sbits = {1: 0, 1.5: 1, 2: 2}
        dbits = {5, 6, 7, 8, 16}
        pmodes = {0, 1, 2, 3, 4}
        brates = {300, 600, 1200, 2400, 4800, 9600, 14400, 19200, 28800, 38400, 57600, 115200, 230400, 460800, 921600}
        if stopbits is not None:
            if stopbits not in sbits.keys():
                valid = ', '.join((str(k) for k in sorted(sbits.keys())))
                raise ValueError(f'Valid stopbits are {valid}')
            self.stopbits = stopbits
        else:
            self.stopbits = 0
        if databits is not None:
            if databits not in dbits:
                valid = ', '.join((str(d) for d in sorted(dbits)))
                raise ValueError(f'Valid databits are {valid}')
            self.databits = databits
        else:
            self.databits = 0
        if parity is not None:
            if parity not in pmodes:
                valid = ', '.join((str(pm) for pm in sorted(pmodes)))
                raise ValueError(f'Valid parity modes are {valid}')
            self.parity = parity
        else:
            self.parity = 0
        if baudrate is not None:
            if baudrate not in brates:
                brs = sorted(brates)
                dif = [abs(br - baudrate) for br in brs]
                best = brs[dif.index(min(dif))]
                raise ValueError(f'Invalid baudrates, nearest valid is {best}')
            self.baudrate = baudrate
        linecode = [self.baudrate & 255, self.baudrate >> 8 & 255, self.baudrate >> 16 & 255, self.baudrate >> 24 & 255, sbits[self.stopbits], self.parity, self.databits]
        txdir = 0
        req_type = 1
        recipient = 1
        req_type = (txdir << 7) + (req_type << 5) + recipient
        data = bytearray(linecode)
        wIndex = 1 if isFtdi else 0
        try:
            wlen = self.ctrl_transfer(req_type, CdcCmds.SET_LINE_CODING, data_or_w_length=data, w_index=wIndex)
            self.debug(f'Linecoding set, {wlen}b sent')
        except Exception:
            pass

    def setbreak(self):
        txdir = 0
        req_type = 1
        recipient = 1
        req_type = (txdir << 7) + (req_type << 5) + recipient
        wlen = self.device.ctrl_transfer(bm_request_type=req_type, b_request=CdcCmds.SEND_BREAK, w_value=0, data_or_w_length=0, w_index=1)
        self.debug(f'Break set, {wlen}b sent')

    def setcontrollinestate(self, rts=None, dtr=None, is_ftdi=False):
        cmds = CdcCmds()
        ctrlstate = (2 if rts else 0) + (1 if dtr else 0)
        if is_ftdi:
            ctrlstate += 1 << 8 if dtr is not None else 0
            ctrlstate += 2 << 8 if rts is not None else 0
        txdir = 0
        req_type = 2 if is_ftdi else 1
        recipient = 0 if is_ftdi else 1
        req_type = (txdir << 7) + (req_type << 5) + recipient
        try:
            wlen = self.ctrl_transfer(bm_request_type=req_type, b_request=1 if is_ftdi else cmds.SET_CONTROL_LINE_STATE, w_value=ctrlstate, w_index=1 if is_ftdi else 0, data_or_w_length=0)
            self.debug(f'Linecoding set, {wlen}b sent')
        except Exception:
            pass

    def flush(self):
        return

    def connect(self, ep_in=-1, ep_out=-1, devclass=2):
        if self.connected:
            self.close()
            self.connected = False
        self.device = None
        self.EP_OUT = None
        self.EP_IN = None
        devices = usb.core.find(find_all=True, bDeviceClass=devclass, backend=self.backend)
        for dev in list(filter(lambda x: x.idVendor in [3725, 4100, 8921, 4046], devices)):
            if dev.idVendor in self.portconfig and dev.idProduct in self.portconfig[dev.idVendor]:
                self.device = dev
                self.vid = dev.idVendor
                self.pid = dev.idProduct
                self.interface = self.portconfig[dev.idVendor][dev.idProduct]
                break
        if self.device is None:
            self.debug("Couldn't detect the device. Is it connected ?")
            return False
        try:
            self.configuration = self.device.get_active_configuration()
        except usb.core.USBError as e:
            if e.strerror == 'Configuration not set':
                self.device.set_configuration()
                self.configuration = self.device.get_active_configuration()
            if e.errno == 13:
                self.backend = usb.backend.libusb0.get_backend()
                self.device = usb.core.find(idVendor=self.vid, idProduct=self.pid, backend=self.backend)
        if self.configuration is None:
            self.error("Couldn't get device configuration.")
            return False
        if self.interface == -1:
            for interfacenum in range(0, self.configuration.bNumInterfaces):
                itf = usb.util.find_descriptor(self.configuration, bInterfaceNumber=interfacenum)
                if self.devclass != -1:
                    if itf.bInterfaceClass == self.devclass:
                        self.interface = interfacenum
                        break
                else:
                    self.interface = interfacenum
                    break
        self.debug(self.configuration)
        if self.interface > self.configuration.bNumInterfaces:
            print('Invalid interface, max number is %d' % self.configuration.bNumInterfaces)
            return False
        if self.interface != -1:
            itf = usb.util.find_descriptor(self.configuration, bInterfaceNumber=self.interface)
            try:
                if self.device.is_kernel_driver_active(0):
                    self.debug('Detaching kernel driver')
                    self.device.detach_kernel_driver(0)
            except Exception as err:
                self.debug(f'No kernel driver supported: {str(err)}')
            try:
                usb.util.claim_interface(self.device, 0)
            except Exception:
                pass
            self.debug(self.configuration)
            try:
                if self.device.is_kernel_driver_active(self.interface):
                    self.debug('Detaching kernel driver')
                    self.device.detach_kernel_driver(self.interface)
            except Exception as err:
                self.debug(f'No kernel driver supported: {str(err)}')
            try:
                if self.interface != 0:
                    usb.util.claim_interface(self.device, self.interface)
            except Exception:
                return False
            self.EP_OUT = ep_out
            self.EP_IN = ep_in
            if ep_out == -1:
                self.EP_OUT = usb.util.find_descriptor(itf, custom_match=lambda xe: usb.util.endpoint_direction(xe.bEndpointAddress) == usb.util.ENDPOINT_OUT)
            if ep_in == -1:
                self.EP_IN = usb.util.find_descriptor(itf, custom_match=lambda xe: usb.util.endpoint_direction(xe.bEndpointAddress) == usb.util.ENDPOINT_IN)
            self.connected = True
            return True
        print("Couldn't find CDC interface. Aborting.")
        self.connected = False
        return False

    def close(self, reset=False):
        if self.connected:
            try:
                if reset:
                    self.device.reset()
                try:
                    if not self.device.is_kernel_driver_active(self.interface):
                        self.device.attach_kernel_driver(0)
                except Exception:
                    pass
            except Exception as err:
                self.info(str(err))
            if reset:
                try:
                    if not self.device.is_kernel_driver_active(0):
                        self.device.attach_kernel_driver(0)
                except Exception:
                    pass
            pass
            usb.util.dispose_resources(self.device)
            del self.device
            if reset:
                time.sleep(2)
            self.connected = False

    def write(self, command, pktsize=None):
        if pktsize is None:
            pktsize = self.EP_OUT.wMaxPacketSize
        if isinstance(command, str):
            command = bytes(command, 'utf-8')
        if getattr(self, 'pro_stock_strict', False):
            if not command:
                return self.EP_OUT.write(b'') == 0
            if not pktsize or pktsize < 0:
                return False
            for offset in range(0, len(command), pktsize):
                part = command[offset:offset + pktsize]
                if self.EP_OUT.write(part) != len(part):
                    raise OSError('USB передал неполный пакет DA. Повтор исключён.')
            return True
        pos = 0
        if command != b'':
            i = 0
            while pos < len(command):
                try:
                    ctr = self.EP_OUT.write(command[pos:pos + pktsize])
                    if ctr <= 0:
                        self.info(ctr)
                    else:
                        pos += ctr
                except Exception as err:
                    self.debug(str(err))
                    i += 1
                    if i == 3:
                        return False
                    pass
        else:
            try:
                self.EP_OUT.write(b'')
            except usb.core.USBError as err:
                error = str(err.strerror)
                if 'timeout' in error:
                    try:
                        self.EP_OUT.write(b'')
                    except Exception as err:
                        self.debug(str(err))
                        return False
                return True
        self.verify_data(bytearray(command), 'TX:')
        return True

    def get_read_packetsize(self):
        return self.EP_IN.wMaxPacketSize

    def get_write_packetsize(self):
        return self.EP_OUT.wMaxPacketSize

    def usbread(self, resplen=None, maxtimeout=100, w_max_packet_size=None):
        if resplen is None:
            resplen = self.maxsize
        if resplen <= 0:
            self.info('Warning !')
        res = bytearray()
        timeout = 0
        loglevel = self.loglevel
        epr = self.EP_IN.read
        q = self.queue
        b = self.buffer
        if w_max_packet_size is None:
            w_max_packet_size = self.EP_IN.wMaxPacketSize
        extend = res.extend
        fast = self.fast
        buffer = None
        buflen = min(resplen, w_max_packet_size)
        if self.fast:
            buffer = b[:buflen]
        bytestoread = resplen
        empty_reads = 0
        while bytestoread > 0:
            bytestoread = resplen - len(res) if len(res) < resplen else 0
            if not q.empty():
                extend(q.get(bytestoread))
            if bytestoread <= 0:
                break
            sz = min(buflen, bytestoread)
            try:
                if fast:
                    rlen = epr(buffer, timeout)
                    if rlen > sz:
                        self.warning('Buffer overflow')
                        q.put(buffer[rlen:])
                        if self.loglevel == logging.DEBUG:
                            self.warning(traceback.format_exc())
                            self.warning(f'{rlen} vs {sz}')
                            self.warning(buffer[sz:].hex())
                            sys.stdout.flush()
                    extend(buffer[:rlen])
                    if rlen < sz and maxtimeout == -1:
                        break
                else:
                    dt = epr(sz)
                    rlen = len(dt)
                    extend(dt)
                    if rlen < sz and maxtimeout == -1:
                        break
                if getattr(self, 'pro_stock_strict', False):
                    empty_reads = 0 if rlen else empty_reads + 1
                    if empty_reads > 2:
                        raise OSError('Пустые ответы USB. Проверьте кабель и порт.')
            except usb.core.USBError as e:
                error = str(e.strerror)
                if 'timed out' in error:
                    self.debug('Timed out')
                    if timeout == maxtimeout:
                        return b''
                    timeout += 1
                    pass
                elif 'Overflow' in error:
                    self.error('USB Overflow')
                    return b''
                elif 'No such device' in error:
                    self.error('Device disconnected')
                    sys.exit(1)
                else:
                    self.info(repr(e))
                    return b''
        if loglevel == logging.DEBUG:
            self.debug('USB ' + inspect.currentframe().f_back.f_code.co_name + ': length(' + hex(resplen) + ')')
            if self.loglevel == logging.DEBUG:
                self.verify_data(res[:resplen], 'RX:')
        return res[:resplen]

    def usbxmlread(self, maxtimeout=100):
        res = bytearray()
        timeout = 0
        loglevel = self.loglevel
        epr = self.EP_IN.read
        w_max_packet_size = self.EP_IN.wMaxPacketSize
        extend = res.extend
        buffer = None
        if self.fast:
            buffer = self.buffer[:w_max_packet_size]
        while len(res) < max_xml_data_length:
            try:
                if self.fast:
                    rlen = epr(buffer, timeout)
                    extend(buffer[:rlen])
                else:
                    extend(epr(w_max_packet_size))
            except usb.core.USBError as e:
                error = str(e.strerror)
                if 'timed out' in error:
                    self.debug('Timed out')
                    if timeout == maxtimeout:
                        return b''
                    timeout += 1
                    pass
                elif 'Overflow' in error:
                    self.error('USB Overflow')
                    return b''
                else:
                    self.info(repr(e))
                    return b''
            if res[-1] == b'\x00':
                break
        if loglevel == logging.DEBUG:
            self.debug('USB ' + inspect.currentframe().f_back.f_code.co_name + ': length(' + hex(len(res)) + ')')
            if self.loglevel == logging.DEBUG:
                self.verify_data(res, 'RX:')
        return res

    def ctrl_transfer(self, bm_request_type, b_request, w_value=0, w_index=0, data_or_w_length=None):
        ret = self.device.ctrl_transfer(bmRequestType=bm_request_type, bRequest=b_request, wValue=w_value, wIndex=w_index, data_or_wLength=data_or_w_length)
        return ret[0] | ret[1] << 8

    class DeviceClass:
        vid = 0
        pid = 0

        def __init__(self, vid, pid):
            self.vid = vid
            self.pid = pid

    def detectdevices(self):
        dev = usb.core.find(find_all=True, backend=self.backend)
        ids = [self.DeviceClass(cfg.idVendor, cfg.idProduct) for cfg in dev]
        return ids

    def usbwrite(self, data, pktsize=None):
        if pktsize is None:
            pktsize = len(data)
        res = self.write(data, pktsize)
        return res

    def usbreadwrite(self, data, resplen):
        self.usbwrite(data)
        res = self.usbread(resplen)
        return res

class ScsiCmds(Enum):
    SC_TEST_UNIT_READY = (0,)
    SC_REQUEST_SENSE = (3,)
    SC_FORMAT_UNIT = (4,)
    SC_READ_6 = (8,)
    SC_WRITE_6 = (10,)
    SC_INQUIRY = (18,)
    SC_MODE_SELECT_6 = (21,)
    SC_RESERVE = (22,)
    SC_RELEASE = (23,)
    SC_MODE_SENSE_6 = (26,)
    SC_START_STOP_UNIT = (27,)
    SC_SEND_DIAGNOSTIC = (29,)
    SC_PREVENT_ALLOW_MEDIUM_REMOVAL = (30,)
    SC_READ_FORMAT_CAPACITIES = (35,)
    SC_READ_CAPACITY = (37,)
    SC_WRITE_10 = (42,)
    SC_VERIFY = (47,)
    SC_READ_10 = (40,)
    SC_SYNCHRONIZE_CACHE = (53,)
    SC_READ_TOC = (67,)
    SC_READ_HEADER = (68,)
    SC_MODE_SELECT_10 = (85,)
    SC_MODE_SENSE_10 = (90,)
    SC_READ_12 = (168,)
    SC_WRITE_12 = (170,)
    SC_PASCAL_MODE = 255
command_block_wrapper = [('dCBWSignature', '4s'), ('dCBWTag', 'I'), ('dCBWDataTransferLength', 'I'), ('bmCBWFlags', 'B'), ('bCBWLUN', 'B'), ('bCBWCBLength', 'B'), ('CBWCB', '16s')]
command_block_wrapper_len = 31
command_status_wrapper = [('dCSWSignature', '4s'), ('dCSWTag', 'I'), ('dCSWDataResidue', 'I'), ('bCSWStatus', 'B')]
command_status_wrapper_len = 13

class Scsi:
    """
    FIHTDC, PCtool
    """
    SC_READ_NV = 240
    SC_SWITCH_STATUS = 241
    SC_SWITCH_PORT = 242
    SC_MODEM_STATUS = 244
    SC_SHOW_PORT = 245
    SC_MODEM_DISCONNECT = 246
    SC_MODEM_CONNECT = 247
    SC_DIAG_RUT = 248
    SC_READ_BATTERY = 249
    SC_READ_IMAGE = 250
    SC_ENABLE_ALL_PORT = 253
    SC_MASS_STORGE = 254
    SC_ENTER_DOWNLOADMODE = 255
    SC_ENTER_FTMMODE = 224
    SC_SWITCH_ROOT = 225
    "\n    //Div2-5-3-Peripheral-LL-ADB_ROOT-00+/* } FIHTDC, PCtool */\n    //StevenCPHuang 2011/08/12 porting base on 1050 --\n    //StevenCPHuang_20110820,add Moto's mode switch cmd to support PID switch function ++\n    "
    SC_MODE_SWITCH = 214

    def __init__(self, loglevel=logging.INFO, vid=None, pid=None, interface=-1):
        self.vid = vid
        self.pid = pid
        self.interface = interface
        self.ctrlinterface = None
        self.Debug = False
        self.usb = None
        self.loglevel = loglevel

    def connect(self):
        self.usb = UsbClass(loglevel=self.loglevel, portconfig=[self.vid, self.pid, self.interface], devclass=8)
        if self.usb.connect():
            self.usb.connected = True
            return True
        return False

    def send_mass_storage_command(self, lun, cdb, direction, data_length):
        global tag
        cmd = cdb[0]
        if 0 <= cmd < 32:
            cdb_len = 6
        elif 32 <= cmd < 96:
            cdb_len = 10
        elif 96 <= cmd < 128:
            cdb_len = 0
        elif 128 <= cmd < 160:
            cdb_len = 16
        elif 160 <= cmd < 192:
            cdb_len = 12
        else:
            cdb_len = 6
        if len(cdb) != cdb_len:
            print("Error, cdb length doesn't fit allowed cbw packet length")
            return 0
        if cdb_len == 0 or cdb_len > command_block_wrapper_len:
            print('Error, invalid data packet length, should be max of 31 bytes.')
            return 0
        else:
            data = write_object(command_block_wrapper, b'USBC', tag, data_length, direction, lun, cdb_len, cdb)['raw_data']
            if len(data) != 31:
                print('Error, invalid data packet length, should be 31 bytes, but length is %d' % len(data))
                return 0
            tag += 1
            self.usb.write(data, 31)
        return tag

    def send_htc_adbenable(self):
        print('Sending HTC adb enable command')
        common_cmnd = b'\x16htc\x80\x01'
        '\n        Flag values:\n            1: Enable adb daemon from mass_storage\n            2: Disable adb daemon from mass_storage\n            3: cancel unmount BAP cdrom\n            4: cancel unmount HSM rom\n        '
        lun = 0
        datasize = common_cmnd[4]
        timeout = 5000
        ret_tag = self.send_mass_storage_command(lun, common_cmnd, USB_DIR_IN, datasize)
        ret_tag += self.send_mass_storage_command(lun, common_cmnd, USB_DIR_IN, datasize)
        if datasize > 0:
            data = self.usb.read(datasize, timeout)
            print(f'DATA: {hexlify(data).decode('utf-8')}')
        print('Sent HTC adb enable command')

    def send_htc_ums_adbenable(self):
        print('Sending HTC ums adb enable command')
        brequesttype = USB_DIR_IN | USB_TYPE_VENDOR | USB_RECIP_DEVICE
        brequest = 160
        wvalue = 1
        '\n        wValue:\n            0: Disable adb daemon\n            1: Enable adb daemon\n        '
        windex = 0
        w_length = 1
        ret = self.usb.ctrl_transfer(brequesttype, brequest, wvalue, windex, w_length)
        print('Sent HTC ums adb enable command: %x' % ret)

    def send_zte_adbenable(self):
        common_cmnd = b'\x86zte\x80\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00'
        common_cmnd2 = b'\x86zte\x80\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00'
        '\n        Flag values:\n            0: disable adbd ---for 736T\n            1: enable adbd ---for 736T\n            2: disable adbd ---for All except 736T\n            3: enable adbd ---for All except 736T\n        '
        lun = 0
        datasize = common_cmnd[4]
        timeout = 5000
        ret_tag = self.send_mass_storage_command(lun, common_cmnd, USB_DIR_IN, datasize)
        ret_tag += self.send_mass_storage_command(lun, common_cmnd, USB_DIR_IN, datasize)
        ret_tag = self.send_mass_storage_command(lun, common_cmnd2, USB_DIR_IN, datasize)
        ret_tag += self.send_mass_storage_command(lun, common_cmnd2, USB_DIR_IN, datasize)
        if datasize > 0:
            data = self.usb.read(datasize, timeout)
            print(f'DATA: {hexlify(data).decode('utf-8')}')
        print('Send HTC adb enable command')

    def send_fih_adbenable(self):
        if self.usb.connect():
            print('Sending FIH adb enable command')
            datasize = 36
            common_cmnd = bytes([self.SC_SWITCH_PORT]) + b'FI1' + pack('<H', datasize)
            '\n            Flag values:\n                common_cmnd[3]->1: Enable adb daemon from mass_storage\n                common_cmnd[3]->0: Disable adb daemon from mass_storage\n            '
            lun = 0
            timeout = 5000
            ret_tag = None
            ret_tag += self.send_mass_storage_command(lun, common_cmnd, USB_DIR_IN, 1536)
            if datasize > 0:
                data = self.usb.read(datasize, timeout)
                print(f'DATA: {hexlify(data).decode('utf-8')}')
            print('Sent FIH adb enable command')
            self.usb.close()

    def send_alcatel_adbenable(self):
        if self.usb.connect():
            print('Sending alcatel adb enable command')
            datasize = 36
            common_cmnd = b'\x16\xf9\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00'
            lun = 0
            timeout = 5000
            self.send_mass_storage_command(lun, common_cmnd, USB_DIR_IN, 1536)
            if datasize > 0:
                data = self.usb.read(datasize, timeout)
                print(f'DATA: {hexlify(data).decode('utf-8')}')
            print('Sent alcatel adb enable command')
            self.usb.close()

    def send_fih_root(self):
        if self.usb.connect():
            print('Sending FIH root command')
            datasize = 36
            common_cmnd = bytes([self.SC_SWITCH_ROOT]) + b'FIH' + pack('<H', datasize)
            lun = 0
            timeout = 5000
            ret_tag = self.send_mass_storage_command(lun, common_cmnd, USB_DIR_IN, 1536)
            ret_tag += self.send_mass_storage_command(lun, common_cmnd, USB_DIR_IN, 1536)
            if datasize > 0:
                data = self.usb.read(datasize, timeout)
                print(f'DATA: {hexlify(data).decode('utf-8')}')
            print('Sent FIH root command')
            self.usb.close()

    def close(self):
        self.usb.close()
        return True
