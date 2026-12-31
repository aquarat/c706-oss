# SPDX-License-Identifier: GPL-3.0-or-later
"""Region pack (.c7m) format constants and header parsing.

Shared by the device reader (c706.maps.pack) and the host builder
(tools/mappack). The format is specified in docs/design/maps.md.
Runs on MicroPython 1.29 and CPython 3.11+.
"""

import struct

MAGIC = b"C7MP"
VERSION = 1
HEADER_LEN = 64
LEVEL_LEN = 32
ENTRY_LEN = 12
BLOCK_ENTRIES = 256
EXTENT_LOG2 = 12
EXTENT = 1 << EXTENT_LOG2

# header flags
FLAG_DEFLATE = 1          # some tiles are raw-deflate compressed
FLAG_LABELS = 2           # tile payloads end with a label group (kind 2)

# directory entry: length field top bit marks a raw-deflate payload
LEN_DEFLATE = 0x80000000
LEN_MASK = 0x7FFFFFFF

# tile payload
PAYLOAD_VERSION = 1
KIND_LINE = 0
KIND_AREA = 1
KIND_POINT = 2            # labels (class LABEL_CLASS, last); the renderer never reaches it
LABEL_CLASS = 255

# struct layouts (little-endian)
HEADER_FMT = "<4sHHII4iIBBHIIIII"   # 60 bytes, then 4 reserved
LEVEL_FMT = "<BBBBIIIII4H"


def crc32(data):
    """binascii.crc32 where the port has it, else None (check skipped)."""
    try:
        import binascii
        return binascii.crc32(data) & 0xFFFFFFFF
    except (ImportError, AttributeError):
        return None


def morton(x, y):
    """Interleave 16-bit x (even bits) and y (odd bits) into a 32-bit key."""
    k = 0
    i = 0
    while i < 16:
        k |= ((x >> i) & 1) << (2 * i)
        k |= ((y >> i) & 1) << (2 * i + 1)
        i += 1
    return k


def unmorton(k):
    x = 0
    y = 0
    i = 0
    while i < 16:
        x |= ((k >> (2 * i)) & 1) << i
        y |= ((k >> (2 * i + 1)) & 1) << i
        i += 1
    return x, y


class Level:
    """One stored zoom level of a pack (from the level table)."""

    def __init__(self, raw):
        (self.zoom, self.zmin, self.zmax, _r, self.count, self.dir_off,
         self.nblocks, self.index_off, self.per_block,
         self.x0, self.y0, self.x1, self.y1) = struct.unpack(LEVEL_FMT, raw)
        self.index = None     # u32 first key per directory block (loaded by the reader)

    def pack(self):
        return struct.pack(LEVEL_FMT, self.zoom, self.zmin, self.zmax, 0, self.count,
                           self.dir_off, self.nblocks, self.index_off, self.per_block,
                           self.x0, self.y0, self.x1, self.y1)


class Header:
    def __init__(self, raw):
        if len(raw) < HEADER_LEN:
            raise ValueError("short header")
        f = struct.unpack(HEADER_FMT, raw[:60])
        if f[0] != MAGIC:
            raise ValueError("not a c7m pack")
        self.version = f[1]
        if self.version != VERSION:
            raise ValueError("unsupported pack version %d" % self.version)
        self.header_len = f[2]
        self.flags = f[3]
        self.file_size = f[4]
        # bounds in 1e-7 degrees: min_lon, min_lat, max_lon, max_lat
        self.bounds_e7 = (f[5], f[6], f[7], f[8])
        self.built = f[9]
        self.nlevels = f[10]
        self.extent_log2 = f[11]
        self.buffer = f[12]
        self.meta_off = f[13]
        self.meta_len = f[14]
        self.levels_off = f[15]
        self.data_off = f[16]
        self.crc = f[17]          # crc32 of bytes 0..55, 0 = not set
        if self.crc:
            c = crc32(raw[:56])
            if c is not None and c != self.crc:
                raise ValueError("pack header checksum mismatch")

    def bounds(self):
        b = self.bounds_e7
        return (b[0] * 1e-7, b[1] * 1e-7, b[2] * 1e-7, b[3] * 1e-7)


def pack_header(flags, file_size, bounds_e7, built, nlevels, buffer, meta_off, meta_len,
                levels_off, data_off):
    def build(crc):
        head = struct.pack(HEADER_FMT, MAGIC, VERSION, HEADER_LEN, flags, file_size,
                           bounds_e7[0], bounds_e7[1], bounds_e7[2], bounds_e7[3], built,
                           nlevels, EXTENT_LOG2, buffer, meta_off, meta_len, levels_off,
                           data_off, crc)
        return head + b"\0" * (HEADER_LEN - len(head))
    c = crc32(build(0)[:56]) or 0
    return build(c)
