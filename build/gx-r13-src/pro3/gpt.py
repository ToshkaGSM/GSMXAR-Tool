"""Conservative read-only GPT validation before a MediaTek operation.

The host neither rebuilds a damaged GPT nor substitutes guessed offsets.
Only complete sectors from the user area are read.
"""
from __future__ import annotations

import struct
import zlib

from .firmware import NAME, aligned, check


def layout(read, sector, capacity):
    check(sector in (512,4096) and type(capacity) is int and
          68*sector <= capacity <= (1 << 44) and capacity % sector == 0,
          "Не удалось подтвердить размер пользовательской области.")
    last_lba = capacity//sector - 1
    head = bytearray(read("user", sector, sector))
    check(len(head) == sector and head[:8]==b"EFI PART","Основной заголовок GPT недоступен.")
    rev, length, crc, reserved = struct.unpack_from("<4I", head, 8)
    check(rev == 0x10000 and 92 <= length <= sector and reserved == 0, "Неподдерживаемый формат GPT.")
    head[16:20]=bytes(4)
    check(zlib.crc32(head[:length]) == crc, "Не совпала контрольная сумма заголовка GPT.")
    current, backup, begin, end = struct.unpack_from("<4Q", head, 24)
    start, count, size, table_crc = struct.unpack_from("<QIII",head,72)
    check(0 < count <= 4096 and 128 <= size <= 1024 and size & (size-1)==0, "Недопустимый размер таблицы GPT.")
    limit = aligned(count * size, sector)
    check(current == 1 and 2 <= start and start + limit//sector <= begin <= end and
          end + limit//sector < backup <= last_lba, "Границы GPT не соответствуют размеру накопителя.")
    block = read("user", start*sector, limit)
    check(len(block) == limit and zlib.crc32(block[:count*size]) == table_crc,
          "Контрольная сумма записей GPT не совпала.")
    result, spans = {}, []
    for pos in range(0,count*size,size):
        entry = block[pos:pos+size]
        if entry[:16]==bytes(16):
            continue
        first, last = struct.unpack_from("<QQ", entry, 32)
        check(begin <= first <= last <= end, "Раздел GPT выходит за пределы памяти.")
        name = entry[56:128].decode("utf-16le").partition("\0")[0].lower()
        check(NAME.fullmatch(name) and name not in result, "Пустое, неоднозначное или повторяющееся имя раздела GPT.")
        spans.append((first,last))
        result[name] = (first*sector, (last-first+1)*sector)
    spans.sort()
    check(result and all(a[1] < b[0] for a,b in zip(spans,spans[1:])), "GPT пустая или области разделов перекрываются.")
    return result
