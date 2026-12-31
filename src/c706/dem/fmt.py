# SPDX-License-Identifier: GPL-3.0-or-later
"""The .c7d elevation pack format (version 1), shared by the device reader
and tools/dem/build.py. Little-endian; full description in docs/design/dem.md.

    header (64 bytes) | metadata JSON | cell table (16 B per cell) |
    tile table (8 B per tile) | tile payloads

Header:
    0  4   magic "C7DM"
    4  u16 version (1)            6  u16 header length (64)
    8  u32 flags (0)              12 u32 file size
    16 4 x i32 bounds: min lon, min lat, max lon, max lat (1e-7 deg)
    32 u32 build time (Unix s)    36 u16 tile edge T (samples, 64)
    38 u16 latitude step (1/100 arc-second: 100 = 1", 300 = 3")
    40 u32 metadata offset        44 u32 metadata length
    48 u32 cell table offset      52 u32 cell count
    56 u32 tile table offset      60 u32 CRC-32 of bytes 0..59 (0 = not set)

Cell (one 1 x 1 degree square, sorted by lat then lon):
    i16 south latitude, i16 west longitude (whole degrees), u16 nx (samples
    per row), u16 ny (rows), u16 longitude step (1/100 arc-second), u16 tiles
    per row, u32 index of the cell's first tile in the tile table.
    Sample (r, c) lies at latitude south + 1 - r * lat_step, longitude west +
    c * lon_step: row 0 is the north edge, the south edge belongs to the cell
    below (as in the Copernicus tiles: pixel is point). The longitude step
    grows with latitude like Copernicus's (LON_FACTOR).

Tiles: T x T samples, row-major from the cell's north-west corner, tiles per
row = ceil(nx / T); edge tiles are padded by repeating the last sample.
Tile entry: u32 offset (from the file start), u32 length. Length 0: the
offset field is an i32 constant for the whole tile (-32768 = no data, e.g.
outside the region). Otherwise a raw-deflate stream of T*T int16 residuals
(metres): sample = left + up - up_left + residual (first row: left, first
column: up, first sample: residual); deflate window 2^13 (8 KB).
"""

import struct

MAGIC = b"C7DM"
VERSION = 1
HEADER_LEN = 64
CELL_LEN = 16
TILE_ENTRY = 8
NO_DATA = -32768
WBITS = 13           # raw-deflate window of the tile payloads: 8 KB (a T = 64 tile)
ATTRIBUTION = ("produced using Copernicus WorldDEM-30 \u00a9 DLR e.V. 2010-2014 and \u00a9 "
               "Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the "
               "European Union and ESA; all rights reserved")
ATTRIBUTION_SHORT = "Elevation: Copernicus DEM \u00a9 DLR, Airbus"

# Copernicus DEM longitude spacing factor by |latitude| band (south edge of
# the cell for the northern hemisphere, north edge for the southern)
_BANDS = ((50, 1.0), (60, 1.5), (70, 2.0), (80, 3.0), (85, 4.0), (90, 6.0))


def lon_factor(lat_s):
    """Longitude step / latitude step for the cell with south edge lat_s."""
    a = lat_s if lat_s >= 0 else -(lat_s + 1)
    for top, f in _BANDS:
        if a < top:
            return f
    return 6.0


class FormatError(ValueError):
    pass


def crc32(data):
    try:
        import binascii
        return binascii.crc32(data) & 0xFFFFFFFF
    except (ImportError, AttributeError):
        return None


class Header:
    def __init__(self, raw):
        if len(raw) < HEADER_LEN or raw[:4] != MAGIC:
            raise FormatError("not a .c7d file")
        f = struct.unpack_from("<HHII4iIHHIIIIII", raw, 4)
        (self.version, self.hlen, self.flags, self.size, b0, b1, b2, b3, self.built,
         self.tile, self.lat_step, self.meta_off, self.meta_len, self.cell_off,
         self.cells, self.tile_off, self.crc) = f
        if self.version != VERSION:
            raise FormatError("unsupported .c7d version %d" % self.version)
        self.bounds = (b0, b1, b2, b3)
        if self.crc:
            c = crc32(raw[:60])
            if c is not None and c != self.crc:
                raise FormatError("header CRC mismatch")
        if self.tile < 2 or self.lat_step == 0:
            raise FormatError("bad header")


def build_header(size, bounds, built, tile, lat_step, meta_off, meta_len, cell_off, cells,
                 tile_off):
    b = bytearray(struct.pack("<4sHHII4iIHHIIIIII", MAGIC, VERSION, HEADER_LEN, 0, size,
                              bounds[0], bounds[1], bounds[2], bounds[3], built, tile,
                              lat_step, meta_off, meta_len, cell_off, cells, tile_off, 0))
    c = crc32(bytes(b[:60])) or 0
    struct.pack_into("<I", b, 60, c)
    return bytes(b)


def predict_encode(v, t):
    """Residuals (list of ints) of a T x T tile of ints (row-major list)."""
    r = [0] * (t * t)
    for y in range(t):
        o = y * t
        for x in range(t):
            i = o + x
            if y == 0:
                p = v[i - 1] if x else 0
            elif x == 0:
                p = v[i - t]
            else:
                p = v[i - 1] + v[i - t] - v[i - t - 1]
            r[i] = v[i] - p
    return r


def predict_decode(a, t):
    """In place: residuals -> samples (array 'h' of T x T)."""
    for x in range(1, t):
        a[x] = a[x - 1] + a[x]
    for y in range(1, t):
        o = y * t
        a[o] = a[o - t] + a[o]
        up = o - t
        for i in range(o + 1, o + t):
            a[i] = a[i] + a[i - 1] + a[up + (i - o)] - a[up + (i - o) - 1]
