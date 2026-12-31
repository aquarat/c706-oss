# SPDX-License-Identifier: GPL-3.0-or-later
"""Routing pack (.c7n) format constants and header parsing.

Shared by the device reader (c706.routing.pack), the cost tables
(c706.routing.profile) and the host builder (tools/routepack). The format
is specified in docs/design/routing.md. Runs on MicroPython 1.29 and
CPython 3.11+.
"""

import struct

from c706.maps import fmt as mfmt

MAGIC = b"C7NP"
VERSION = 2                   # 2: steps and ferries are in every pack, attr bit 15 is A_LIMITED
HEADER_LEN = 64
ENTRY_LEN = 16
BLOCK_ENTRIES = 256
HEADER_FMT = "<4sHHII4iIBBHIIIII"     # 60 bytes, then the CRC

FLAG_ELEV = 1                 # node elevations are set (built with a DEM)
FLAG_SURF_GUESS = 2           # A_SURF_GUESS is set on roads: "probably unpaved" (packs
                              # built before 2026-12-31 have no such flag; there bit 10
                              # on a road means nothing)

# tile graph payload
TILE_VERSION = 1
TILE_HEAD = 8                 # u8 version, u8 flags, u16 nnodes, u16 nedges, u16 next
NODE_LEN = 8                  # u16 x, u16 y, u16 first edge, i16 elevation (m)
EDGE_LEN = 8                  # u16 target, u16 length (dm), u16 attr, u16 shape
EXT_LEN = 12                  # i8 dx, i8 dy, u16 node, u16 x, u16 y, i16 elev, u16 0
POS_MASK = 0x7FFF
NODE_SIGNAL = 0x8000          # in x: traffic signals at the node
NODE_BARRIER = 0x8000         # in y: a barrier that slows a bicycle (gate, cycle barrier)
TARGET_EXT = 0x8000           # edge target: index into the ext table
SHAPE_REV = 0x8000            # edge shape: stored from the target node
NO_ELEV = -32768
MAX_NODES = 32767
MAX_EDGES = 65535
MAX_DEGREE = 31               # edges at one node (the search keeps 5 bits)
MAX_LEN_DM = 65535

# edge attr word: bits 0-11 are the cost index (profile.table has 4096 entries)
CLS_MASK = 0x000F
TRAFFIC_SHIFT = 4             # 2 bits: 0 quiet, 1 ordinary, 2 main, 3 big
INFRA_SHIFT = 6               # 2 bits: 0 none, 1 shared lane / bus lane, 2 lane, 3 track
SURF_SHIFT = 8                # 2 bits: SURF_*
A_TOWPATH = 0x0400            # on a path class (8-12): a tow path
A_SURF_GUESS = 0x0400         # on a road class (0-7), in a pack with FLAG_SURF_GUESS: no
                              # surface tag where most tagged roads of its kind are
                              # unpaved (stored as paved, costed by the gravel setting)
A_CYCLE_ROUTE = 0x0800        # part of a signed cycle route (relation or lcn/rcn/ncn)
COST_MASK = 0x0FFF
A_FWD = 0x1000                # riding from this node to the target is allowed
A_BACK = 0x2000               # riding from the target to this node is allowed
A_ROUNDABOUT = 0x4000
A_LIMITED = 0x8000            # joined to the rest of the network only by steps or a ferry

# road classes (attr bits 0-3)
CLS_TRUNK = 0
CLS_PRIMARY = 1
CLS_SECONDARY = 2
CLS_TERTIARY = 3
CLS_UNCLASSIFIED = 4
CLS_RESIDENTIAL = 5
CLS_LIVING = 6
CLS_SERVICE = 7
CLS_PEDESTRIAN = 8            # pedestrian street where cycling is allowed
CLS_TRACK = 9
CLS_CYCLEWAY = 10             # cycleway, or a path / footway designated for cycling
CLS_PATH = 11                 # path / footway where cycling is allowed, not designated
CLS_BRIDLEWAY = 12
CLS_PUSH = 13                 # walking only: the bicycle is pushed
CLS_STEPS = 14                # a flight of steps: the bicycle is carried
CLS_FERRY = 15                # a ferry that takes bicycles
CLS_NAMES = ("trunk", "primary", "secondary", "tertiary", "unclassified", "residential",
             "living_street", "service", "pedestrian", "track", "cycleway", "path",
             "bridleway", "push", "steps", "ferry")

SURF_PAVED = 0
SURF_ROUGH = 1                # paved but rough: setts, cobbles, wood
SURF_GRAVEL = 2               # unpaved and firm
SURF_OFFROAD = 3              # unpaved and soft or rough
SURF_NAMES = ("paved", "rough", "gravel", "offroad")

TRAFFIC_NAMES = ("quiet", "ordinary", "main", "big")

morton = mfmt.morton
unmorton = mfmt.unmorton
crc32 = mfmt.crc32


def unit_shift(zoom):
    """Tile-local coordinates are Z21 units >> unit_shift (15 bits)."""
    s = 14 - zoom
    return s if s > 0 else 0


def tile_shift(zoom):
    """A tile is 1 << tile_shift Z21 units wide."""
    return 29 - zoom


class Header:
    def __init__(self, raw):
        if len(raw) < HEADER_LEN:
            raise ValueError("short header")
        f = struct.unpack(HEADER_FMT, raw[:60])
        if f[0] != MAGIC:
            raise ValueError("not a c7n pack")
        self.version = f[1]
        if self.version != VERSION:
            raise ValueError("unsupported routing pack version %d" % self.version)
        self.header_len = f[2]
        self.flags = f[3]
        self.file_size = f[4]
        self.bounds_e7 = (f[5], f[6], f[7], f[8])
        self.built = f[9]
        self.zoom = f[10]
        self.nblocks = f[12]
        self.meta_len = f[13]
        self.count = f[14]
        self.index_off = f[15]
        self.dir_off = f[16]
        self.data_off = f[17]
        self.meta_off = HEADER_LEN
        self.crc = struct.unpack("<I", raw[60:64])[0]
        if self.crc:
            c = crc32(raw[:60])
            if c is not None and c != self.crc:
                raise ValueError("routing pack header checksum mismatch")

    def bounds(self):
        b = self.bounds_e7
        return (b[0] * 1e-7, b[1] * 1e-7, b[2] * 1e-7, b[3] * 1e-7)


def pack_header(flags, file_size, bounds_e7, built, zoom, nblocks, meta_len, count,
                index_off, dir_off, data_off):
    head = struct.pack(HEADER_FMT, MAGIC, VERSION, HEADER_LEN, flags, file_size,
                       bounds_e7[0], bounds_e7[1], bounds_e7[2], bounds_e7[3], built,
                       zoom, 0, nblocks, meta_len, count, index_off, dir_off, data_off)
    c = crc32(head) or 0
    return head + struct.pack("<I", c)
