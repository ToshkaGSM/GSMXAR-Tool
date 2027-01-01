# MTK Flash Client (c) B.Kerler 2018-2025. GNU GPL v3.
# Modified for MTKClient Pro 3.0, December 2026. Stock service builds only.
# See LICENSE and ops/stock_tree.py for the build-time selection of features.
import logging
import os
from enum import Enum
from io import BytesIO
from struct import pack
from mtkclient.Library.gui_utils import structhelper_io
from mtkclient.Library.Partitions import generic
AB_FLAG_OFFSET = 6
AB_PARTITION_ATTR_SLOT_ACTIVE = 1 << 2
AB_PARTITION_ATTR_BOOT_SUCCESSFUL = 1 << 6
AB_PARTITION_ATTR_UNBOOTABLE = 1 << 7
AB_SLOT_ACTIVE_VAL = 63
AB_SLOT_INACTIVE_VAL = 0
AB_SLOT_ACTIVE = 1
AB_SLOT_INACTIVE = 0

class GptSettings:
    gpt_num_part_entries = 0
    gpt_part_entry_size = 0
    gpt_part_entry_start_lba = 0

    def __init__(self, gpt_num_part_entries: str, gpt_part_entry_size: str, gpt_part_entry_start_lba: str):
        self.gpt_num_part_entries = int(gpt_num_part_entries)
        self.gpt_part_entry_size = int(gpt_part_entry_size)
        self.gpt_part_entry_start_lba = int(gpt_part_entry_start_lba)

class gpt(generic):

    def __init__(self, rf, filesize: int, num_part_entries=0, part_entry_size=0, part_entry_start_lba=0, loglevel=logging.INFO, *args, **kwargs):
        super().__init__(rf, filesize, num_part_entries, part_entry_size, part_entry_start_lba, loglevel, *args, **kwargs)

    class gpt_header:

        def __init__(self, data):
            sh = structhelper_io(data)
            self.signature = sh.bytes(8)
            self.revision = sh.dword()
            self.header_size = sh.dword()
            self.crc32 = sh.dword()
            self.reserved = sh.dword()
            self.current_lba = sh.qword()
            self.backup_lba = sh.qword()
            self.first_usable_lba = sh.qword()
            self.last_usable_lba = sh.qword()
            self.disk_guid = sh.bytes(16)
            self.part_entry_start_lba = sh.qword()
            self.num_part_entries = sh.dword()
            self.part_entry_size = sh.dword()

    class gpt_partition:

        def __init__(self, data):
            sh = structhelper_io(data)
            self.type = sh.bytes(16)
            self.unique = sh.bytes(16)
            self.first_lba = sh.qword()
            self.last_lba = sh.qword()
            self.flags = sh.qword()
            self.name = sh.ustring(72)

        def create(self):
            val = pack('16s16sQQQ72s', self.type, self.unique, self.first_lba, self.last_lba, self.flags, self.name)
            return val

    class efi_type(Enum):
        EFI_UNUSED = 0
        EFI_MBR = 38661697
        EFI_SYSTEM = 3240784680
        EFI_BIOS_BOOT = 560488776
        EFI_IFFS = 3552568030
        EFI_SONY_BOOT = 4093744946
        EFI_LENOVO_BOOT = 3217010663
        EFI_MSR = 3821658902
        EFI_BASIC_DATA = 3956318370
        EFI_LDM_META = 1476970666
        EFI_LDM = 2946195616
        EFI_RECOVERY = 3734289316
        EFI_GPFS = 934280336
        EFI_STORAGE_SPACES = 3881611151
        EFI_HPUX_DATA = 1971932190
        EFI_HPUX_SERVICE = 3802261288
        EFI_LINUX_DAYA = 264650159
        EFI_LINUX_RAID = 2711455759
        EFI_LINUX_ROOT32 = 1145541952
        EFI_LINUX_ROOT64 = 1332264163
        EFI_LINUX_ROOT_ARM32 = 1775949584
        EFI_LINUX_ROOT_ARM64 = 3105992773
        EFI_LINUX_SWAP = 106429805
        EFI_LINUX_LVM = 3872838521
        EFI_LINUX_HOME = 2470103009
        EFI_LINUX_SRV = 999261221
        EFI_LINUX_DM_CRYPT = 2147403209
        EFI_LINUX_LUKS = 3397221579
        EFI_LINUX_RESERVED = 2376479545
        EFI_FREEBSD_BOOT = 2210229149
        EFI_FREEBSD_DATA = 1366195380
        EFI_FREEBSD_SWAP = 1366195381
        EFI_FREEBSD_UFS = 1366195382
        EFI_FREEBSD_VINUM = 1366195384
        EFI_FREEBSD_ZFS = 1366195386
        EFI_OSX_HFS = 1212568320
        EFI_OSX_UFS = 1430672128
        EFI_OSX_ZFS = 1787399363
        EFI_OSX_RAID = 1380010308
        EFI_OSX_RAID_OFFLINE = 1380010308
        EFI_OSX_RECOVERY = 1114599284
        EFI_OSX_LABEL = 1281450597
        EFI_OSX_TV_RECOVERY = 1382376303
        EFI_OSX_CORE_STORAGE = 1400139634
        EFI_SOLARIS_BOOT = 1786956613
        EFI_SOLARIS_ROOT = 1787154253
        EFI_SOLARIS_SWAP = 1787282543
        EFI_SOLARIS_BACKUP = 1787520043
        EFI_SOLARIS_USR = 1787399363
        EFI_SOLARIS_VAR = 1787753193
        EFI_SOLARIS_HOME = 1787869753
        EFI_SOLARIS_ALTERNATE = 1787986853
        EFI_SOLARIS_RESERVED1 = 1788107323
        EFI_SOLARIS_RESERVED2 = 1788227793
        EFI_SOLARIS_RESERVED3 = 1788348263
        EFI_SOLARIS_RESERVED4 = 1788224383
        EFI_SOLARIS_RESERVED5 = 1787636423
        EFI_NETBSD_SWAP = 1240763698
        EFI_NETBSD_FFS = 1240763738
        EFI_NETBSD_LFS = 1240763778
        EFI_NETBSD_RAID = 1240763818
        EFI_NETBSD_CONCAT = 766843332
        EFI_NETBSD_ENCRYPT = 766843372
        EFI_CHROMEOS_KERNEL = 4265224797
        EFI_CHROMEOS_ROOTFS = 1018749442
        EFI_CHROMEOS_FUTURE = 772437309
        EFI_HAIKU = 1111905073
        EFI_MIDNIGHTBSD_BOOT = 2245387358
        EFI_MIDNIGHTBSD_DATA = 2245387354
        EFI_MIDNIGHTBSD_SWAP = 2245387355
        EFI_MIDNIGHTBSD_UFS = 60092299
        EFI_MIDNIGHTBSD_VINUM = 2245387356
        EFI_MIDNIGHTBSD_ZFS = 2245387357
        EFI_CEPH_JOURNAL = 1169200798
        EFI_CEPH_ENCRYPT = 1169200798
        EFI_CEPH_OSD = 1337818665
        EFI_CEPH_ENCRYPT_OSD = 1337818665
        EFI_CEPH_CREATE = 2311421848
        EFI_CEPH_ENCRYPT_CREATE = 2311421848
        EFI_OPENBSD = 2186069920
        EFI_QNX = 3472206253
        EFI_PLAN9 = 3373799673
        EFI_VMWARE_VMKCORE = 2636600192
        EFI_VMWARE_VMFS = 2855395370
        EFI_VMWARE_RESERVED = 2442719228

    def parseheader(self):
        self.rf.seek(self.sectorsize)
        return self.gpt_header(self.rf.bytes(92))

    def parse_gpt(self):
        if self.header.revision != 65536:
            self.error('Unknown GPT revision.')
            return False
        if self.part_entry_start_lba != 0:
            start = self.part_entry_start_lba
        else:
            start = self.header.part_entry_start_lba * self.sectorsize
        entrysize = self.header.part_entry_size
        self.partentries = []

        class partf:
            unique = b''
            first_lba = 0
            last_lba = 0
            flags = 0
            sector = 0
            sectors = 0
            type = b''
            name = ''
            entryoffset = 0
        num_part_entries = self.header.num_part_entries
        for idx in range(0, num_part_entries):
            self.rf.seek(start + idx * entrysize)
            data = self.rf.bytes(entrysize)
            if int(data[16:32].hex(), 16) == 0:
                break
            partentry = self.gpt_partition(data)
            pa = partf()
            guid1 = int.from_bytes(partentry.unique[0:4], 'little')
            guid2 = int.from_bytes(partentry.unique[4:6], 'little')
            guid3 = int.from_bytes(partentry.unique[6:8], 'little')
            guid4 = int.from_bytes(partentry.unique[8:10], 'little')
            guid5 = partentry.unique[10:16].hex()
            pa.unique = '{:08x}-{:04x}-{:04x}-{:04x}-{}'.format(guid1, guid2, guid3, guid4, guid5)
            pa.sector = partentry.first_lba
            pa.sectors = partentry.last_lba - partentry.first_lba + 1
            pa.flags = partentry.flags
            pa.entryoffset = start + idx * entrysize
            ptype = int.from_bytes(partentry.type[0:4], 'little')
            try:
                pa.type = self.efi_type(ptype).name
            except Exception:
                pa.type = hex(ptype)
            pa.name = partentry.name
            if pa.type == 'EFI_UNUSED':
                continue
            self.partentries.append(pa)
        self.totalsectors = self.header.last_usable_lba + 34
        return True

    def parse(self) -> bool:
        for sectorsize in [512, 4096]:
            self.sectorsize = sectorsize
            self.rf.seek(self.sectorsize)
            self.header = self.gpt_header(self.rf.bytes(92))
            if self.header.signature == b'EFI PART':
                return self.parse_gpt()
        return False

    def generate_rawprogram(self, lun, sectorsize, directory):
        fname = 'rawprogram' + str(lun) + '.xml'
        with open(os.path.join(directory, fname), 'wb') as wf:
            mstr = '<?xml version="1.0" ?>\n<data>\n'
            partofsingleimage = 'false'
            readbackverify = 'false'
            sparse = 'false'
            for partition in self.partentries:
                filename = partition.name + '.bin'
                mstr += f'\t<program SECTOR_SIZE_IN_BYTES="{sectorsize}" ' + f'file_sector_offset="0" filename="{filename}" ' + f'label="{partition.name}" num_partition_sectors="{partition.sectors}" ' + f'partofsingleimage="{partofsingleimage}" physical_partition_number="{str(lun)}" ' + f'readbackverify="{readbackverify}" size_in_KB="{partition.sectors * sectorsize / 1024:.1f}" sparse="{sparse}" ' + f'start_byte_hex="{hex(partition.sector * sectorsize)}" start_sector="{partition.sector}"/>\n'
            partofsingleimage = 'true'
            sectors = self.header.first_usable_lba
            mstr += f'\t<program SECTOR_SIZE_IN_BYTES="{sectorsize}" ' + 'file_sector_offset="0" ' + f'filename="gpt_{str(lun)}.bin" ' + 'label="PrimaryGPT" ' + f'num_partition_sectors="{sectors}" ' + f'partofsingleimage="{partofsingleimage}" ' + f'physical_partition_number="{str(lun)}" ' + f'readbackverify="{readbackverify}" ' + f'size_in_KB="{sectors * sectorsize / 1024:.1f}" ' + f'sparse="{sparse}" ' + 'start_byte_hex="0x0" ' + 'start_sector="0"/>\n'
            sectors = self.header.first_usable_lba - 1
            mstr += f'\t<program SECTOR_SIZE_IN_BYTES="{sectorsize}" ' + 'file_sector_offset="0" ' + f'filename="gpt_backup{str(lun)}.bin" ' + 'label="BackupGPT" ' + f'num_partition_sectors="{sectors}" ' + f'partofsingleimage="{partofsingleimage}" ' + f'physical_partition_number="{str(lun)}" ' + f'readbackverify="{readbackverify}" ' + f'size_in_KB="{sectors * sectorsize / 1024:.1f}" ' + f'sparse="{sparse}" ' + f'start_byte_hex="({sectorsize}*NUM_DISK_SECTORS)-{sectorsize * sectors}." ' + f'start_sector="NUM_DISK_SECTORS-{sectors}."/>\n'
            mstr += '</data>'
            wf.write(bytes(mstr, 'utf-8'))
            print(f'Wrote partition xml as {fname}')

    def test(self):
        res = self.printfile(os.path.join('TestFiles', 'gpt_sm8180x.bin'))
        assert res, "GPT Partition wasn't decoded properly"

    def patch(self, data: bytes, partitionname='boot', active: bool=True):
        try:
            rf = BytesIO(data)
            for sectorsize in [512, 4096]:
                self.sectorsize = sectorsize
                result = self.parse()
                if result:
                    for partition in self.partentries:
                        if partitionname.lower() == partition.name.lower():
                            rf.seek(partition.entryoffset)
                            sdata = rf.read(self.header.part_entry_size)
                            partentry = self.gpt_partition(sdata)
                            flags = partentry.flags
                            if active:
                                flags |= AB_PARTITION_ATTR_SLOT_ACTIVE << AB_FLAG_OFFSET * 8
                            else:
                                flags |= AB_PARTITION_ATTR_UNBOOTABLE << AB_FLAG_OFFSET * 8
                            partentry.flags = flags
                            data = partentry.create()
                            return (data, partition.entryoffset)
                    break
            return (None, None)
        except Exception as e:
            self.error(str(e))
        return (None, None)

    def get_flag(self, imagename):
        if '.' in imagename:
            imagename = imagename[:imagename.find('.')]
        try:
            self.rf.seek(0)
            return self.get_flag_data(imagename)
        except Exception:
            return (None, None)

    def get_flag_data(self, imagename: str):
        pos = self.rf.getpos()
        for sectorsize in [512, 4096]:
            self.rf.seek(pos)
            self.sectorsize = sectorsize
            try:
                result = self.parse()
            except Exception:
                return (None, None)
            if result:
                for partition in self.partentries:
                    if imagename in partition.name.lower():
                        return (partition.sector, sectorsize)
        return (None, None)
