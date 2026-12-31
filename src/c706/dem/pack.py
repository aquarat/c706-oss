# SPDX-License-Identifier: GPL-3.0-or-later
"""DEM pack reader: elevation at a position, bilinear between the four
surrounding samples, with a small LRU cache of decoded tiles.

    p = DemPack(path, cache_tiles=8)
    p.elevation(lat_e7, lon_e7) -> metres (float) or None outside the data
    s = DemSet.open_dir(maps_dir)     # every .c7d in a folder
    s.elevation(lat_e7, lon_e7)

Positions are integers in 1e-7 degrees (floats in degrees are accepted and
converted). The cell table stays in RAM (16 bytes per square degree); a tile
entry is read from the file when its tile is first needed (8 bytes); a
decoded tile is T*T int16 (8 KB for T = 64). Lookups along a route touch the
same few tiles, so with the default cache a route costs a handful of tile
decodes per 5 km at 3" (docs/design/dem.md has the timings).
"""

from array import array
import json
import struct

from c706 import compat
from c706.dem import fmt


def _inflate(data):
    # tiles are raw deflate with an 8 KB window (fmt.WBITS); MicroPython's
    # deflate needs the window size given (a raw stream carries none)
    try:
        import deflate
    except ImportError:
        import zlib
        return zlib.decompress(data, -fmt.WBITS)
    import io
    return deflate.DeflateIO(io.BytesIO(data), deflate.RAW, fmt.WBITS).read()


def _e7(v):
    if isinstance(v, int):
        return v
    return int(round(v * 1e7))


class _Cell:
    def __init__(self, rec, lat_step):
        self.lat, self.lon, self.nx, self.ny, self.lon_step, self.tx, self.first = \
            struct.unpack("<hhHHHHI", rec)
        # rows / columns per 1e-7 degree
        self.kr = 3600.0 * 100.0 / (lat_step * 1e7)
        self.kc = 3600.0 * 100.0 / (self.lon_step * 1e7)


class DemPack:
    def __init__(self, path, cache_tiles=8):
        self.path = path
        self.f = open(path, "rb")
        try:
            raw = self.f.read(fmt.HEADER_LEN)
            h = fmt.Header(raw)
            self.header = h
            self.f.seek(h.meta_off)
            try:
                self.meta = json.loads(self.f.read(h.meta_len).decode())
            except ValueError:
                raise fmt.FormatError("metadata is not JSON")
            self.f.seek(h.cell_off)
            tab = self.f.read(h.cells * fmt.CELL_LEN)
            if len(tab) != h.cells * fmt.CELL_LEN:
                raise fmt.FormatError("truncated cell table")
        except Exception:
            self.f.close()
            raise
        self.tile = h.tile
        self.cells = {}
        for i in range(h.cells):
            c = _Cell(tab[i * fmt.CELL_LEN:(i + 1) * fmt.CELL_LEN], h.lat_step)
            self.cells[c.lat * 1000 + c.lon] = c
        self.id = self.meta.get("id", path.rsplit("/", 1)[-1])
        self.bounds = h.bounds
        self.cache_max = cache_tiles
        self._cache = {}          # tile index -> array('h') or int constant
        self._order = []          # LRU, oldest first
        self._entries = {}        # tile index -> (offset, length), small cache
        self.decodes = 0
        self.reads = 0

    def close(self):
        if self.f is not None:
            self.f.close()
            self.f = None

    def covers(self, lat_e7, lon_e7):
        return self._cell(lat_e7 // 10000000, lon_e7 // 10000000) is not None

    def _cell(self, la, lo):
        return self.cells.get(la * 1000 + lo)

    # ------------------------------------------------------------ tiles

    def _entry(self, idx):
        e = self._entries.get(idx)
        if e is None:
            self.f.seek(self.header.tile_off + idx * fmt.TILE_ENTRY)
            b = self.f.read(fmt.TILE_ENTRY)
            if len(b) != fmt.TILE_ENTRY:
                raise fmt.FormatError("truncated tile table")
            e = struct.unpack("<II", b)
            if len(self._entries) >= 256:
                self._entries = {}
            self._entries[idx] = e
        return e

    def _tile(self, idx):
        t = self._cache.get(idx)
        if t is not None:
            o = self._order
            if o[-1] != idx:
                o.remove(idx)
                o.append(idx)
            return t
        off, ln = self._entry(idx)
        if ln == 0:
            t = off - 0x100000000 if off & 0x80000000 else off
        else:
            self.f.seek(off)
            data = self.f.read(ln)
            self.reads += 1
            raw = _inflate(data)
            n = self.tile * self.tile
            if len(raw) != 2 * n:
                raise fmt.FormatError("bad tile size")
            t = array("h", bytearray(raw))
            fmt.predict_decode(t, self.tile)
            self.decodes += 1
        self._cache[idx] = t
        self._order.append(idx)
        if len(self._order) > self.cache_max:
            old = self._order.pop(0)
            del self._cache[old]
        return t

    def sample(self, cell, r, c):
        """Sample (row, column) of a cell, None for no data."""
        T = self.tile
        idx = cell.first + (r // T) * cell.tx + (c // T)
        t = self._tile(idx)
        if isinstance(t, int):
            return None if t == fmt.NO_DATA else t
        return t[(r % T) * T + (c % T)]

    # ------------------------------------------------------------ lookups

    def _row(self, cell, r, lon_e7):
        """Elevation along row r of cell at a longitude (linear in longitude);
        rows past the south edge are the next cell's first rows."""
        if r >= cell.ny:
            below = self._cell(cell.lat - 1, cell.lon)
            if below is None:
                r = cell.ny - 1
            else:
                return self._row(below, r - cell.ny, lon_e7)
        cp = (lon_e7 - cell.lon * 10000000) * cell.kc
        c0 = int(cp)
        if c0 < 0:
            c0 = 0
        fc = cp - c0
        a = self.sample(cell, r, c0)
        if c0 + 1 < cell.nx:
            b = self.sample(cell, r, c0 + 1)
        else:
            east = self._cell(cell.lat, cell.lon + 1)
            b = self.sample(east, r, 0) if east is not None and east.ny == cell.ny else a
        if a is None or b is None:
            return a if b is None else (b if a is None else None)
        return a + (b - a) * fc

    def elevation(self, lat, lon):
        """Metres at (lat, lon) (1e-7 degree ints or float degrees), or None."""
        lat = _e7(lat)
        lon = _e7(lon)
        la = lat // 10000000
        lo = lon // 10000000
        cell = self._cell(la, lo)
        if cell is None:
            return None
        rp = ((la + 1) * 10000000 - lat) * cell.kr
        r0 = int(rp)
        fr = rp - r0
        a = self._row(cell, r0, lon)
        b = self._row(cell, r0 + 1, lon)
        if a is None or b is None:
            return b if a is None else a
        return a + (b - a) * fr


class DemSet:
    """Several packs; the first that has data at a position answers."""

    def __init__(self, packs):
        self.packs = packs

    @classmethod
    def open_dir(cls, d, cache_tiles=8):
        packs = []
        for name in compat.listdir(d):
            if not name.endswith(".c7d"):
                continue
            try:
                packs.append(DemPack(compat.join(d, name), cache_tiles))
            except (OSError, ValueError):
                pass
        return cls(packs)

    def __len__(self):
        return len(self.packs)

    def elevation(self, lat, lon):
        lat = _e7(lat)
        lon = _e7(lon)
        for p in self.packs:
            v = p.elevation(lat, lon)
            if v is not None:
                return v
        return None

    def attribution(self):
        for p in self.packs:
            a = p.meta.get("attribution_short")
            if a:
                return a
        return fmt.ATTRIBUTION_SHORT if self.packs else None

    def close(self):
        for p in self.packs:
            p.close()
        self.packs = []
