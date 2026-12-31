# SPDX-License-Identifier: GPL-3.0-or-later
"""Region pack reader with a tile cache outside the GC heap.

Opening a pack reads the header, the level table, the JSON metadata and the
per-level block indexes (4 bytes per 256 tiles), then loads each level's
whole directory (12 bytes per tile) into one buffer while they fit
DIR_RAM_BYTES (lowest zoom first): finding such a tile is two binary searches
in RAM and no read. A level that does not fit keeps the 3 KB directory-block
reads, cached in DIR_SLOTS slots.

Payloads live in an Arena (c706.maps.arena): one buffer of cache_bytes,
from PSRAM outside the GC heap on the device, so the collector does not scan
it (review M1). They come back ready for c7map.render (raw-deflate tiles are
inflated once, on load) as memoryview slices of that buffer.

fetch(li, coords) is the frame path: it looks up every tile of a batch, then
reads the misses in ascending file offset, so a view costs forward seeks
only (in FatFs a backward seek walks the cluster chain from the start of the
file unless fast seek is on; review H2). Raw payloads are read straight into
the cache (through a small internal DMA staging buffer on the device, so the
SD driver does one transfer per chunk instead of bouncing sector by sector).

Sea areas (decision 261229-181500-97): a pack whose metadata has "sea"
leaves out most tiles that are all sea. is_sea(li, x, y) says whether a
missing tile lies in such an area (its nearest stored ancestor is the
all-sea tile, recognised by its directory entry once read), and `sea` is
the payload to draw there; tile_range(li) covers the whole pack.

Counters for tests and tuning: reads, read_bytes, seeks_back, loaded_bytes.

Runs on MicroPython 1.29 and CPython 3.11+.
"""

import binascii
import json
import struct

from c706.maps import fmt
from c706.maps.arena import Arena, buffer

DIR_RAM_BYTES = 1024 * 1024     # whole-level directories kept in RAM, per pack
DIR_SLOTS = 32                  # cached directory blocks of the other levels
STAGE_BYTES = 8192              # internal DMA staging for payload reads (device)


def _inflate(data):
    try:
        import zlib
        return zlib.decompress(data, -15)
    except ImportError:
        import deflate
        import io
        return deflate.DeflateIO(io.BytesIO(data), deflate.RAW).read()


def read_meta(path):
    """(Header, metadata dict) of a pack file without loading its indexes."""
    f = open(path, "rb")
    try:
        h = fmt.Header(f.read(fmt.HEADER_LEN))
        f.seek(h.meta_off)
        return h, json.loads(f.read(h.meta_len))
    finally:
        f.close()


def _refresh_writes(ar, k):
    """(start, end) a get(k) copies to, or None (no copy)."""
    sp = ar.span(k)
    w = ar.writes(sp[1])
    if w is not None and w[0] <= sp[0] < w[1]:
        return None                # taken where it is (Arena._refresh)
    return w


def _overlaps(pins, w, cut):
    """True when w overwrites a payload handed out for an entry before cut."""
    if w is not None:
        for p in pins:
            if p[2] < cut and p[0] < w[1] and p[1] > w[0]:
                return True
    return False


def _clash(pins, w, i, cut):
    """The batch length (at most cut) that lets entry i store into w:
    i when w overwrites a payload handed out for an entry before i, else the
    first later such entry (dropped with the rest), else cut."""
    if w is None:
        return cut
    lo = cut
    for p in pins:
        if p[2] < lo and p[0] < w[1] and p[1] > w[0]:
            if p[2] < i:
                return i
            lo = p[2]
    return lo


class Pack:
    """An open region pack. `path` on the eMMC; `cache_bytes` sizes the tile cache.

    lazy=True (the map page, decision 261230-230000-191): only the header,
    the level table and the metadata are read; the file is closed again and
    the tile cache, the directories and the staging buffer (about 0.6 to
    1.7 MB of PSRAM) are made at the first find(), fetch() or is_sea(), that
    is when a view meets the pack's box. release() gives them back and
    keeps what was read first; the next lookup makes them again."""

    budget_share = 4               # a fetch() reads at most 1 / this of the cache

    def __init__(self, path, cache_bytes=512 * 1024, dir_ram=DIR_RAM_BYTES, lazy=False):
        self.path = path
        self.reads = 0            # file reads issued (for tests and tuning)
        self.read_bytes = 0
        self.seeks_back = 0       # reads that started before the previous read's end
        self.loaded_bytes = 0
        self.loads = 0            # times the cache and directories were made
        self._pos = 0
        self.f = open(path, "rb")
        self._stage = None
        self._dir_ram = dir_ram
        self.cache_bytes = cache_bytes
        self._arena = None
        self._dirbuf = None
        self.dir_bytes = 0
        self._none = {}           # (li, x, y) of tiles the pack does not have
        self._slots = None        # directory-block cache (levels not in RAM)
        self._slot_key = []
        self._slot_use = []
        self._tick = 0
        self.used = 0             # MapView's counter when a view last met the pack
        try:
            self._open_meta()
        except Exception:
            self.f.close()
            raise
        if lazy:
            self.f.close()
            self.f = None
        else:
            try:
                self.ensure()
            except Exception:
                self.release()
                if self.f:
                    self.f.close()
                    self.f = None
                raise

    @property
    def loaded(self):
        """True while the tile cache and the directories are held."""
        return self._arena is not None

    def ensure(self):
        """Make the tile cache, the directories and the staging buffer when
        they are not held (MemoryError leaves nothing half made)."""
        if self._arena is not None:
            return
        try:
            if self.f is None:
                self.f = open(self.path, "rb")
                self._pos = 0
            self._load_dirs(self._dir_ram)
            self._arena = Arena(self.cache_bytes)
            if self._stage is None:
                try:
                    import c7rt  # noqa: F401 - device only: stage reads in DMA RAM
                    self._stage = buffer(STAGE_BYTES, dma=True)
                except ImportError:
                    self._stage = None
        except Exception:
            self.release()
            raise
        self.loads += 1

    def release(self):
        """Give back the tile cache, the directories and the staging buffer
        and close the file; the header, levels and metadata stay. Payloads
        handed out before must not be in use."""
        if self._arena is not None:
            self._arena.clear()
            self._arena = None
        self._none = {}
        self._seac = {}
        self._slots = None
        self._slot_key = []
        self._slot_use = []
        for lev in self.levels:
            lev.dir = None
            lev.index = b""
        self._dirbuf = None
        self.dir_bytes = 0
        st = self._stage
        self._stage = None
        if st is not None and hasattr(st, "deinit"):
            st.deinit()
        if self.f:
            self.f.close()
            self.f = None

    def _seek_read_into(self, off, mv):
        """Read len(mv) bytes at off into mv."""
        if off < self._pos:
            self.seeks_back += 1
        n = len(mv)
        self.f.seek(off)
        self.reads += 1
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
            raise ValueError("short read in pack")
        self.read_bytes += n
        self._pos = off + n

    def _read(self, off, n):
        b = bytearray(n)
        self._seek_read_into(off, memoryview(b))
        return bytes(b)

    def _open_meta(self):
        self.f.seek(0)
        h = fmt.Header(self.f.read(fmt.HEADER_LEN))
        self.header = h
        raw = self._read(h.levels_off, h.nlevels * fmt.LEVEL_LEN)
        self.meta = json.loads(self._read(h.meta_off, h.meta_len))   # before the indexes: forward
        self.levels = []
        i = 0
        while i < h.nlevels:
            lev = fmt.Level(raw[i * fmt.LEVEL_LEN:(i + 1) * fmt.LEVEL_LEN])
            lev.index = b""
            lev.dir = None
            self.levels.append(lev)
            i += 1
        self.classes = [c[0] for c in self.meta.get("classes", [])]
        # label groups (decision 261229-172445-72): the header flag and a
        # label class list of a version this firmware reads
        lm = self.meta.get("labels")
        self.flags_labels = bool(h.flags & fmt.FLAG_LABELS) and isinstance(lm, dict) and \
            lm.get("v") == 1
        self.bounds = h.bounds()
        self.sea = None
        sm = self.meta.get("sea")
        if isinstance(sm, dict) and sm.get("v") == 1 and isinstance(sm.get("tile"), str):
            try:
                self.sea = bytes(binascii.unhexlify(sm["tile"]))
            except (ValueError, TypeError):
                self.sea = None
        self._sea_off = None      # file offset of the shared all-sea payload, once seen
        self._not_sea = {}        # offsets of payloads of the sea tile's length that are not it
        self._seac = {}           # (li, x, y) -> is_sea answer

    def _load_dirs(self, dir_ram):
        # whole directories in RAM, lowest zoom first, while they fit
        want = {}
        total = 0
        for lev in sorted(self.levels, key=lambda v: v.zoom):
            n = lev.count * fmt.ENTRY_LEN
            if n and total + n <= dir_ram:
                want[id(lev)] = True
                total += n
        self.dir_bytes = total
        self._dirbuf = buffer(total) if total else None
        mv = memoryview(self._dirbuf) if total else None
        o = 0
        # each level's block index, then its directory: file order, forward only
        for lev in sorted(self.levels, key=lambda v: v.index_off):
            if lev.nblocks:
                lev.index = self._read(lev.index_off, lev.nblocks * 4)
            if id(lev) in want:
                n = lev.count * fmt.ENTRY_LEN
                self._seek_read_into(lev.dir_off, mv[o:o + n])
                lev.dir = mv[o:o + n]
                o += n

    def close(self):
        # the staging buffer is 8 KB of internal RAM: given back now, not when
        # the collector gets to this object (the map installer closes the
        # packs to make room for a download)
        self.release()

    # -- levels ----------------------------------------------------------

    def level_for(self, zoom):
        """Index of the level to draw display zoom `zoom` from: the highest
        stored zoom <= zoom (over-zoom), else the lowest level."""
        best = -1
        bz = -1
        z = int(zoom)
        i = 0
        for lev in self.levels:
            if lev.zoom <= z and lev.zoom > bz and lev.count:
                best = i
                bz = lev.zoom
            i += 1
        if best < 0:
            lo = 99
            i = 0
            for lev in self.levels:
                if lev.zoom < lo and lev.count:
                    lo = lev.zoom
                    best = i
                i += 1
        return best

    def tile_range(self, li):
        """(x0, y0, x1, y1) of level li's tiles; for a pack with sea areas the
        range of its lowest level at this zoom too (all-sea tiles above it
        are mostly not stored)."""
        lev = self.levels[li]
        x0 = lev.x0
        y0 = lev.y0
        x1 = lev.x1
        y1 = lev.y1
        if not lev.count:
            x0 = y0 = 1 << 30
            x1 = y1 = -1
        if self.sea is not None:
            for b in self.levels:
                if b.count and b.zoom < lev.zoom:
                    d = lev.zoom - b.zoom
                    x0 = min(x0, b.x0 << d)
                    y0 = min(y0, b.y0 << d)
                    x1 = max(x1, ((b.x1 + 1) << d) - 1)
                    y1 = max(y1, ((b.y1 + 1) << d) - 1)
        return x0, y0, x1, y1

    def is_sea(self, li, x, y):
        """True when tile (x, y) of level li, not stored, lies in an all-sea
        area: its nearest stored ancestor (lower levels, highest first) is
        the all-sea tile."""
        if self.sea is None:
            return False
        if self._arena is None:
            self.ensure()
        k = (li, x, y)
        r = self._seac.get(k)
        if r is not None:
            return r
        r = False
        z = self.levels[li].zoom
        best = None
        while True:
            # the highest level below the last one tried
            cand = -1
            cz = -1
            j = 0
            for lev in self.levels:
                if lev.count and lev.zoom < z and lev.zoom > cz:
                    cand = j
                    cz = lev.zoom
                j += 1
            if cand < 0:
                break
            d = self.levels[li].zoom - cz
            loc = self.find(cand, x >> d, y >> d)
            if loc is not None:
                best = loc
                break
            z = cz
        if best is not None:
            r = self._is_sea_payload(best)
        if len(self._seac) > 4096:
            self._seac = {}
        self._seac[k] = r
        return r

    def _is_sea_payload(self, loc):
        off, ln, defl = loc
        if self._sea_off is not None:
            return off == self._sea_off
        if defl or ln != len(self.sea) or off in self._not_sea:
            return False
        if self._read(off, ln) == self.sea:
            self._sea_off = off
            return True
        if len(self._not_sea) > 64:
            self._not_sea = {}
        self._not_sea[off] = True
        return False

    # -- directory -------------------------------------------------------

    def _block(self, li, b):
        """Directory block b of level li (a level not held in RAM)."""
        self._tick += 1
        k = (li, b)
        lev = self.levels[li]
        size = lev.per_block * fmt.ENTRY_LEN
        if self._slots is None or len(self._slots) < DIR_SLOTS * size:
            self._slots = buffer(DIR_SLOTS * size)
            self._slot_key = [None] * DIR_SLOTS
            self._slot_use = [0] * DIR_SLOTS
            self._slot_len = [0] * DIR_SLOTS
        keys = self._slot_key
        mv = memoryview(self._slots)
        i = 0
        while i < DIR_SLOTS:
            if keys[i] == k:
                self._slot_use[i] = self._tick
                return mv[i * size:i * size + self._slot_len[i]]
            i += 1
        start = b * lev.per_block
        n = lev.count - start
        if n > lev.per_block:
            n = lev.per_block
        old = 0
        i = 1
        while i < DIR_SLOTS:
            if self._slot_use[i] < self._slot_use[old]:
                old = i
            i += 1
        keys[old] = None
        nb = n * fmt.ENTRY_LEN
        view = mv[old * size:old * size + nb]
        self._seek_read_into(lev.dir_off + start * fmt.ENTRY_LEN, view)
        keys[old] = k
        self._slot_use[old] = self._tick
        self._slot_len[old] = nb
        return view

    def find(self, li, x, y):
        """-> (file offset, stored length, deflated) or None."""
        lev = self.levels[li]
        if not lev.count or x < lev.x0 or x > lev.x1 or y < lev.y0 or y > lev.y1:
            return None
        if self._arena is None:
            self.ensure()
        key = fmt.morton(x, y)
        if lev.dir is not None:
            blk = lev.dir
        else:
            idx = lev.index
            lo = 0
            hi = lev.nblocks - 1
            if struct.unpack_from("<I", idx, 0)[0] > key:
                return None
            while lo < hi:                 # last block whose first key <= key
                mid = (lo + hi + 1) >> 1
                if struct.unpack_from("<I", idx, mid * 4)[0] <= key:
                    lo = mid
                else:
                    hi = mid - 1
            blk = self._block(li, lo)
        lo = 0
        hi = len(blk) // fmt.ENTRY_LEN - 1
        while lo <= hi:
            mid = (lo + hi) >> 1
            k, off, ln = struct.unpack_from("<III", blk, mid * fmt.ENTRY_LEN)
            if k == key:
                return (self.header.data_off + off, ln & fmt.LEN_MASK, bool(ln & fmt.LEN_DEFLATE))
            if k < key:
                lo = mid + 1
            else:
                hi = mid - 1
        return None

    # -- tiles -----------------------------------------------------------

    def tile(self, li, x, y):
        """Payload of tile (x, y) of level li (bytes-like, cached), or None."""
        out = []
        self.fetch(li, ((x, y),), out)
        return out[0]

    def fetch(self, li, coords, out):
        """Append the payloads of coords [(x, y), ...] (None where the pack has
        no tile) to out, in order. Misses are read in ascending file offset.
        Returns how many coords were handled: fewer than len(coords) when the
        batch would need more than a quarter of the cache, or when storing a
        payload would overwrite one this call already handed out. Every
        payload handed out stays valid until the next fetch(). Always at
        least one.

        The cache holds the view's tiles while a batch takes at most a
        quarter of the ring; the validity itself does not rest on that
        estimate (deflated payloads grow when inflated): each store is
        checked against the bytes already handed out (Arena.writes)."""
        if self._arena is None:
            self.ensure()
        ar = self._arena
        budget = ar.size // self.budget_share
        need = 0
        todo = []                  # (offset, length, deflated, index in batch, key)
        res = []
        pins = []                  # (start, end, index in batch) of arena bytes handed out
        n = 0
        for c in coords:
            k = (li, c[0], c[1])
            if k in self._none:
                res.append(None)
                n += 1
                continue
            if k in ar.entries:
                cost = ar.will_refresh(k)
                if n and need + cost > budget:
                    break
                if cost and _overlaps(pins, _refresh_writes(ar, k), n):
                    break          # its copy to the head would overwrite one of this batch
                need += cost
                v = ar.get(k)
                sp = ar.span(k)
                pins.append((sp[0], sp[0] + sp[1], n))
                res.append(v)
                n += 1
                continue
            loc = self.find(li, c[0], c[1])
            if loc is None:
                if len(self._none) > 4096:
                    self._none = {}
                self._none[k] = True
                res.append(None)
                n += 1
                continue
            if n and need + loc[1] > budget:
                break
            need += loc[1]
            todo.append((loc[0], loc[1], loc[2], len(res), k))
            res.append(None)
            n += 1
        todo.sort()
        done = {}                  # file offset -> payload (deduplicated tiles)
        for t in todo:
            off, ln, defl, i, k = t
            if i >= n:
                continue           # cut below: not handed out
            d = done.get(off)
            if d is None:
                data = None
                size = ln
                if defl:
                    data = _inflate(self._read(off, ln))
                    size = len(data)
                # a store that would overwrite a payload of this batch: the
                # batch ends before the later of the two
                n = _clash(pins, ar.writes(size), i, n)
                if n <= i:
                    continue
                d = self._load(k, off, ln, defl, data)
                done[off] = d
                sp = ar.span(k)
                if sp is not None:
                    pins.append((sp[0], sp[0] + sp[1], i))
            elif k not in ar.entries and not _overlaps(pins, ar.writes(len(d)), n):
                ar.put(k, d)       # cached under this key too; d stays valid
            res[i] = d
        for j in range(n):
            out.append(res[j])
        return n

    def _load(self, k, off, ln, defl, data=None):
        ar = self._arena
        if defl:
            if data is None:
                data = _inflate(self._read(off, ln))
            self.loaded_bytes += len(data)
            return ar.put(k, data)
        v = ar.reserve(k, ln)
        if v is None:
            data = self._read(off, ln)
            self.loaded_bytes += ln
            return data
        try:
            self._seek_read_into(off, v)
        except (OSError, ValueError):
            ar.drop(k)
            raise
        self.loaded_bytes += ln
        return v

    def drop_cache(self):
        """Forget every cached payload (they are read again); views handed
        out before must not be in use."""
        if self._arena is not None:
            self._arena.clear()

    def cached_bytes(self):
        return self._arena.used if self._arena is not None else 0

    def covers(self, lat, lon):
        b = self.bounds
        return b[0] <= lon <= b[2] and b[1] <= lat <= b[3]
