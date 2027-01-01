# MTK Flash Client (c) B.Kerler 2018-2025. GNU GPL v3.
# Modified for MTKClient Pro 3.0, December 2026. Stock service builds only.
# See LICENSE and ops/stock_tree.py for the build-time selection of features.
max_node_value_length = 256
max_address_length = 9
max_xml_data_length = 2097152

class DataType:
    DT_PROTOCOL_FLOW = 1
    DT_MESSAGE = 2

class ChecksumAlgorithm:
    NONE = 'NONE'
    USB = 'USB'
    STORAGE = 'STORAGE'
    USB_STORAGE = 'USB-STORAGE'

class LogLevel:
    TRACE = 'TRACE'
    DEBUG = 'DEBUG'
    INFO = 'INFO'
    WARN = 'WARN'
    ERROR = 'ERROR'

class LogChannel:
    USB = 'USB'
    UART = 'UART'

class BatterySetting:
    YES = 'YES'
    NO = 'NO'
    AUTO_DETECT = 'AUTO-DETECT'

class FtSystemOSE:
    OS_WIN = 'WINDOWS'
    OS_LINUX = 'LINUX'
