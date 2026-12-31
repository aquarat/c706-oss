# SPDX-License-Identifier: GPL-3.0-or-later
"""Routing pack (.c7n) reader.

Opening a pack reads the header, the JSON metadata and the block index
(4 bytes per 256 tiles), and refuses a file that is shorter than its header
says (ValueError); the directory (16 bytes per tile) is loaded whole
while it fits DIR_RAM_BYTES, else read in 4 KB blocks kept in DIR_SLOTS
slots. A tile is one read: graph(tx, ty) for the search, tile(tx, ty) for
the graph and the shapes together (snapping and the route's geometry). On
the device a read goes through an 8 KB staging buffer in internal DMA-capable
RAM, as the map pack's do (the eMMC driver copies sector by sector into
memory that is not: maps.md, "Tile I/O and memory"); a tile is returned as
memoryviews of a bytearray of its own, so it stays valid for as long as the
caller holds it.

Counters for tests and measurements: reads, read_bytes.

Runs on MicroPython 1.29 and CPython 3.11+.
"""

import json
import struct

from c706 import compat
from c706.routing import fmt

DIR_RAM_BYTES = 256 * 1024
DIR_SLOTS = 8
STAGE_BYTES = 8192             # internal DMA staging for reads (device)
MAPS_DIR = "c706/maps"         # routing packs live beside the map packs
EXT = ".c7n"


def read_meta(path):
    f = open(path, "rb")
    try:
        h = fmt.Header(f.read(fmt.HEADER_LEN))
        f.seek(h.meta_off)
        return h, json.loads(f.read(h.meta_len))
    finally:
        f.close()


class NetPack:
    """An open routing pack."""

    def __init__(self, path, dir_ram=DIR_RAM_BYTES):
        self.path = path
        self.reads = 0
        self.read_bytes = 0
        self._stage = None
        try:
            import c7rt  # noqa: F401 - device only: stage reads in DMA RAM
            from c706.maps.arena import buffer
            self._stage = buffer(STAGE_BYTES, dma=True)
        except ImportError:
            self._stage = None
        try:
            self.f = open(path, "rb")
        except Exception:
            self._free_stage()
            raise
        try:
            h = fmt.Header(self.f.read(fmt.HEADER_LEN))
            self.header = h
            # a file shorter than its header says (a copy that was cut short)
            # is refused here, not at the first tile a search needs beyond
            # the cut (independent review 261230, an unconfirmed suspicion:
            # confirmed)
            size = compat.file_size(path)
            if size is not None and size < h.file_size:
                raise ValueError("routing pack is cut short")
            self.f.seek(h.meta_off)
            self.meta = json.loads(self.f.read(h.meta_len))
            self._index = self._read(h.index_off, h.nblocks * 4)
            self._dir = None
            if h.count * fmt.ENTRY_LEN <= dir_ram:
                self._dir = self._read(h.dir_off, h.count * fmt.ENTRY_LEN)
            self.reads = 0
            self.read_bytes = 0
        except Exception:
            self.f.close()
            self._free_stage()
            raise
        self.zoom = h.zoom
        self.count = h.count
        self.bounds = h.bounds()
        self.elevation = bool(h.flags & fmt.FLAG_ELEV)
        self.surf_guess = bool(h.flags & fmt.FLAG_SURF_GUESS)
        self.tile_shift = fmt.tile_shift(h.zoom)
        self.unit_shift = fmt.unit_shift(h.zoom)
        self.tile_units = (1 << self.tile_shift) >> self.unit_shift
        self._slots = {}
        self._slot_age = 0

    def close(self):
        if self.f is not None:
            self.f.close()
            self.f = None
        self._free_stage()

    def _free_stage(self):
        """Give the staging buffer back now: 8 KB of internal DMA RAM on the
        device, which the collector would return only some time after every
        search (as maps.pack.Pack.close(); independent review 261230,
        finding c-4). Nothing keeps a view of it: _read() copies out."""
        st = self._stage
        self._stage = None
        if st is not None and hasattr(st, "deinit"):
            st.deinit()

    def covers(self, lat, lon):
        b = self.bounds
        return b[0] <= lon <= b[2] and b[1] <= lat <= b[3]

    def _read(self, off, n):
        """n bytes at off as a bytearray of their own."""
        self.f.seek(off)
        self.reads += 1
        self.read_bytes += n
        out = bytearray(n)
        mv = memoryview(out)
        st = self._stage
        if st is None:
            got = self.f.readinto(mv)
        else:
            got = 0
            sv = memoryview(st)
            ns = len(st)
            while got < n:
                k = n - got if n - got < ns else ns
                r = self.f.readinto(sv[:k])
                if not r:
                    break
                mv[got:got + r] = sv[:r]
                got += r
        if got != n:
            raise ValueError("short read in routing pack")
        return out

    def _block(self, bi):
        """Directory block bi as (bytes, offset of its first entry in them)."""
        h = self.header
        if self._dir is not None:
            return self._dir, bi * fmt.BLOCK_ENTRIES * fmt.ENTRY_LEN
        s = self._slots.get(bi)
        self._slot_age += 1
        if s is None:
            if len(self._slots) >= DIR_SLOTS:
                old = None
                for k in self._slots:
                    if old is None or self._slots[k][1] < self._slots[old][1]:
                        old = k
                del self._slots[old]
            n = min(fmt.BLOCK_ENTRIES, h.count - bi * fmt.BLOCK_ENTRIES)
            data = self._read(h.dir_off + bi * fmt.BLOCK_ENTRIES * fmt.ENTRY_LEN,
                              n * fmt.ENTRY_LEN)
            s = [data, 0]
            self._slots[bi] = s
        s[1] = self._slot_age
        return s[0], 0

    def find(self, tx, ty):
        """(offset in the file, graph length, shape length) or None."""
        h = self.header
        if h.count == 0 or tx < 0 or ty < 0 or tx > 0xFFFF or ty > 0xFFFF:
            return None
        key = fmt.morton(tx, ty)
        idx = self._index
        lo = 0
        hi = h.nblocks
        up = struct.unpack_from
        while lo + 1 < hi:
            mid = (lo + hi) >> 1
            if up("<I", idx, mid * 4)[0] <= key:
                lo = mid
            else:
                hi = mid
        if up("<I", idx, lo * 4)[0] > key:
            return None
        data, base = self._block(lo)
        n = min(fmt.BLOCK_ENTRIES, h.count - lo * fmt.BLOCK_ENTRIES)
        a = 0
        b = n
        while a < b:
            mid = (a + b) >> 1
            k = up("<I", data, base + mid * fmt.ENTRY_LEN)[0]
            if k < key:
                a = mid + 1
            elif k > key:
                b = mid
            else:
                e = up("<IIII", data, base + mid * fmt.ENTRY_LEN)
                return h.data_off + e[1], e[2], e[3]
        return None

    def graph(self, tx, ty):
        """The tile's graph payload, or None when the pack has no such tile."""
        e = self.find(tx, ty)
        if e is None:
            return None
        return self._read(e[0], e[1])

    def tile(self, tx, ty):
        """(graph payload, shape payload), or None."""
        e = self.find(tx, ty)
        if e is None:
            return None
        glen = (e[1] + 3) & ~3
        mv = memoryview(self._read(e[0], glen + e[2]))
        return mv[:e[1]], mv[glen:glen + e[2]]

    def tiles(self):
        """Every (tx, ty) of the pack, in file order (tools and tests)."""
        h = self.header
        out = []
        for bi in range(h.nblocks):
            data, base = self._block(bi)
            n = min(fmt.BLOCK_ENTRIES, h.count - bi * fmt.BLOCK_ENTRIES)
            for i in range(n):
                out.append(fmt.unmorton(struct.unpack_from("<I", data,
                                                           base + i * fmt.ENTRY_LEN)[0]))
        return out


def names(shape):
    """The name table of a tile's shape payload: index -> text ('' at 0)."""
    out = [""]
    pos = 0
    n, pos = _varint(shape, pos)
    for _ in range(n):
        ln, pos = _varint(shape, pos)
        out.append(bytes(shape[pos:pos + ln]).decode("utf-8"))
        pos += ln
    return out


def _varint(b, pos):
    v = 0
    sh = 0
    while True:
        c = b[pos]
        pos += 1
        v |= (c & 0x7F) << sh
        if c < 0x80:
            return v, pos
        sh += 7


def head(graph):
    """(nodes, edge records, ext entries) of a graph payload."""
    return struct.unpack_from("<HHH", graph, 2)


def node(graph, i):
    """(x, y, first edge, elevation) of node i (flag bits still in x, y)."""
    return struct.unpack_from("<HHHh", graph, fmt.TILE_HEAD + i * fmt.NODE_LEN)


def edge(graph, e):
    """(target, length dm, attr, shape) of edge record e."""
    nn = struct.unpack_from("<H", graph, 2)[0]
    return struct.unpack_from("<HHHH", graph,
                              fmt.TILE_HEAD + (nn + 1) * fmt.NODE_LEN + e * fmt.EDGE_LEN)


def ext(graph, i):
    """(dx, dy, node, x, y, elevation) of ext entry i."""
    nn, ne = struct.unpack_from("<HH", graph, 2)
    return struct.unpack_from("<bbHHHh", graph, fmt.TILE_HEAD + (nn + 1) * fmt.NODE_LEN +
                              ne * fmt.EDGE_LEN + i * fmt.EXT_LEN)


def edge_node(graph, e):
    """The node whose edge list holds edge record e."""
    nn = struct.unpack_from("<H", graph, 2)[0]
    lo = 0
    hi = nn
    up = struct.unpack_from
    while lo + 1 < hi:
        mid = (lo + hi) >> 1
        if up("<H", graph, fmt.TILE_HEAD + mid * fmt.NODE_LEN + 4)[0] <= e:
            lo = mid
        else:
            hi = mid
    return lo


def target(graph, tx, ty, tgt):
    """(tx, ty, node, x, y, elevation) of an edge's target field."""
    if tgt & fmt.TARGET_EXT:
        x = ext(graph, tgt & 0x7FFF)
        return tx + x[0], ty + x[1], x[2], x[3], x[4], x[5]
    n = node(graph, tgt)
    return tx, ty, tgt, n[0], n[1], n[3]


def packs_dir(root):
    """The folder routing packs are kept in: beside the map packs."""
    return root + "/" + MAPS_DIR


def list_packs(root):
    """[(path, Header)] of the routing packs on the storage, readable ones
    only, smallest area first."""
    import os
    out = []
    if root is None:
        return out
    d = packs_dir(root)
    try:
        names = os.listdir(d)
    except OSError:
        return out
    for n in sorted(names):
        if not n.endswith(EXT):
            continue
        path = d + "/" + n
        try:
            f = open(path, "rb")
            try:
                h = fmt.Header(f.read(fmt.HEADER_LEN))
            finally:
                f.close()
        except (OSError, ValueError):
            continue
        out.append((path, h))
    out.sort(key=_area)
    return out


def _area(e):
    b = e[1].bounds_e7
    return (b[2] - b[0]) // 1000 * ((b[3] - b[1]) // 1000)


def packs_for(root, points):
    """Paths of the routing packs whose bounds hold every (lat_e7, lon_e7)
    of `points`, smallest area first. The bounds are rectangles: a pack can
    hold a place by its rectangle and have no road there (a neighbouring
    country's), so a search that finds no road in one goes on to the next
    (review finding nav-9)."""
    out = []
    for path, h in list_packs(root):
        b = h.bounds_e7
        ok = True
        for la, lo in points:
            if not (b[0] <= lo <= b[2] and b[1] <= la <= b[3]):
                ok = False
                break
        if ok:
            out.append(path)
    return out


def pack_for(root, points):
    """The first of packs_for(), or None."""
    got = packs_for(root, points)
    return got[0] if got else None
