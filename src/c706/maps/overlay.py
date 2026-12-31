# SPDX-License-Identifier: GPL-3.0-or-later
"""Routes and ridden tracks as overlay polylines.

A Path holds its points as integer Z21 world units (see proj.py) and, per
integer display zoom, a thinned copy (radial distance filter at about 1 px)
with bounding boxes per chunk of points, so drawing a view only transforms
the chunks that can be visible. The transform and clipping run in C
(c7map.polyline). Appending (a growing track) updates the cached copies
incrementally.

Storage (review M2): points sit in fixed blocks of BLOCK points
(array('i') allocated once at full size), never in one array that grows by
realloc, so a 24 h track costs one 4 KB allocation every BLOCK points and
cannot fail on a large contiguous regrowth in a fragmented heap. Each block
has one extra slot holding the first point of the next block, so a run that
crosses blocks is drawn as one piece per block without a gap. A Path stops
growing without bound at max_points: it then drops every other point (the
track keeps its shape at half the density) and goes on.
"""

from array import array

from c706.maps import proj

CHUNK = 32              # points per bounding box
BLOCK = 512             # points per storage block (a multiple of CHUNK)
MAX_POINTS = 65536      # 36 h at one point per 2 s, then decimate by 2

_ZEROS = None


def _block():
    global _ZEROS
    if _ZEROS is None:
        _ZEROS = [0] * (2 * (BLOCK + 1))
    return array("i", _ZEROS)


class Points:
    """Growable x, y int pairs in fixed blocks. Reads like a flat sequence
    (len() counts values, [i] indexes values, -1 / -2 the last point)."""

    def __init__(self):
        self.blocks = []
        self.n = 0

    def __len__(self):
        return 2 * self.n

    def __getitem__(self, i):
        if i < 0:
            i += 2 * self.n
        if i < 0 or i >= 2 * self.n:
            raise IndexError("point index")
        p = i >> 1
        return self.blocks[p // BLOCK][2 * (p % BLOCK) + (i & 1)]

    def add(self, x, y):
        n = self.n
        b = n // BLOCK
        j = n % BLOCK
        if j == 0:
            self.blocks.append(_block())
            if b:
                prev = self.blocks[b - 1]
                prev[2 * BLOCK] = x
                prev[2 * BLOCK + 1] = y
        blk = self.blocks[b]
        blk[2 * j] = x
        blk[2 * j + 1] = y
        self.n = n + 1

    def extend(self, vals):
        """Append the points of vals, an array('i') of x, y values: a block
        at a time (15 times quicker than add() per point under MicroPython)."""
        m = len(vals) // 2
        i = 0
        while i < m:
            n = self.n
            b = n // BLOCK
            j = n % BLOCK
            if j == 0:
                self.blocks.append(_block())
                if b:
                    prev = self.blocks[b - 1]
                    prev[2 * BLOCK] = vals[2 * i]
                    prev[2 * BLOCK + 1] = vals[2 * i + 1]
            k = BLOCK - j
            if k > m - i:
                k = m - i
            self.blocks[b][2 * j:2 * (j + k)] = vals[2 * i:2 * (i + k)]
            self.n = n + k
            i += k

    def truncate(self, n):
        """Keep the first n points (n <= len), freeing unused blocks."""
        self.n = n
        keep = (n + BLOCK - 1) // BLOCK
        while len(self.blocks) > keep:
            self.blocks.pop()

    def set(self, i, x, y):
        blk = self.blocks[i // BLOCK]
        j = i % BLOCK
        blk[2 * j] = x
        blk[2 * j + 1] = y
        if j == 0 and i:
            prev = self.blocks[i // BLOCK - 1]
            prev[2 * BLOCK] = x
            prev[2 * BLOCK + 1] = y

    def pieces(self, start, count):
        """(array, first point, points) runs covering points [start,
        start + count), each run ending on the next block's first point when
        the range continues, so consecutive runs join."""
        out = []
        left = count
        i = start
        while left >= 2 or (left == 1 and not out):
            b = i // BLOCK
            j = i % BLOCK
            avail = BLOCK - j
            if left > avail:
                out.append((self.blocks[b], j, avail + 1))
                left -= avail
                i += avail
            else:
                if left >= 2:
                    out.append((self.blocks[b], j, left))
                break
        return out


class _Thin:
    def __init__(self, tol):
        self.tol = tol
        self.pts = Points()
        self.boxes = array("i")     # minx, miny, maxx, maxy per chunk (small: n / 32)

    def add(self, x, y, force):
        p = self.pts
        n = p.n
        if n and not force:
            dx = x - p[-2]
            dy = y - p[-1]
            if -self.tol < dx < self.tol and -self.tol < dy < self.tol:
                return False
        # a chunk c covers points [c*CHUNK, c*CHUNK + CHUNK] (shares its last
        # point with the next chunk)
        if n % CHUNK == 0:
            if n:
                b = self.boxes
                _grow(b, len(b) - 4, x, y)
            self.boxes.extend((x, y, x, y))
        else:
            _grow(self.boxes, len(self.boxes) - 4, x, y)
        p.add(x, y)
        return True


def _grow(b, i, x, y):
    if x < b[i]:
        b[i] = x
    if y < b[i + 1]:
        b[i + 1] = y
    if x > b[i + 2]:
        b[i + 2] = x
    if y > b[i + 3]:
        b[i + 3] = y


class Path:
    """A route or track. `points`: iterable of (lat, lon) pairs (degrees, or
    ints in 1e-7 degrees, see proj.world), or None."""

    MAX_CACHED = 3       # zoom levels kept

    def __init__(self, points=None, max_points=MAX_POINTS):
        self.pts = Points()
        self.max_points = max_points
        self.decimations = 0
        self._thin = {}
        self._use = []
        if points is not None:
            for p in points:
                self.append(p[0], p[1])

    def __len__(self):
        return self.pts.n

    def append(self, lat, lon):
        x, y = proj.world(lat, lon)
        self.append_world(x, y)

    def append_world(self, x, y):
        if self.pts.n >= self.max_points:
            self._decimate()
        self.pts.add(x, y)
        for t in self._thin.values():
            t.add(x, y, False)

    def extend_world(self, vals):
        """append_world() for every point of vals (an array('i') of world x,
        y values), in one go where nothing else has to follow each point."""
        m = len(vals) // 2
        if self._thin or self.pts.n + m > self.max_points:
            for i in range(m):
                self.append_world(vals[2 * i], vals[2 * i + 1])
        else:
            self.pts.extend(vals)

    def _decimate(self):
        """Keep points 0, 2, 4, ... (in place) and rebuild thinned copies lazily."""
        p = self.pts
        n = p.n
        k = 0
        i = 0
        while i < n:
            p.set(k, p[2 * i], p[2 * i + 1])
            k += 1
            i += 2
        p.truncate(k)
        self._thin = {}
        self._use = []
        self.decimations += 1

    def clear(self):
        self.pts = Points()
        self._thin = {}
        self._use = []

    def thinned(self, zoom):
        """The _Thin copy for integer zoom (built on first use)."""
        z = int(zoom)
        t = self._thin.get(z)
        if t is None:
            tol = 1 << (proj.ZW - z) if z <= proj.ZW else 1
            # make room first: with MAX_CACHED copies held, building one more
            # put a fourth copy of a long track in memory (finding 27c)
            if len(self._thin) >= self.MAX_CACHED:
                for k in self._use:
                    if k in self._thin:
                        del self._thin[k]
                        break
            t = _Thin(tol)
            p = self.pts
            n = p.n
            i = 0
            while i < n:
                t.add(p[2 * i], p[2 * i + 1], i == 0)
                i += 1
            self._thin[z] = t
            if len(self._thin) > self.MAX_CACHED:
                for k in self._use:
                    if k != z and k in self._thin:
                        del self._thin[k]
                        break
        if z in self._use:
            self._use.remove(z)
        self._use.append(z)
        return t

    def ranges(self, zoom, x0, y0, x1, y1):
        """Point ranges (start, count) of the thinned copy whose chunks touch
        the world box [x0, x1] x [y0, y1]; consecutive chunks are merged.
        Draw a range with t.pts.pieces(start, count)."""
        t = self.thinned(zoom)
        b = t.boxes
        n = t.pts.n
        out = []
        nc = len(b) // 4
        c = 0
        start = -1
        while c < nc:
            i = 4 * c
            vis = b[i] <= x1 and b[i + 2] >= x0 and b[i + 1] <= y1 and b[i + 3] >= y0
            if vis and start < 0:
                start = c * CHUNK
            elif not vis and start >= 0:
                out.append((start, c * CHUNK - start + 1))
                start = -1
            c += 1
        if start >= 0 and n - start >= 2:
            out.append((start, n - start))
        return t, out

    def last_world(self):
        if not self.pts.n:
            return None
        return self.pts[-2], self.pts[-1]
