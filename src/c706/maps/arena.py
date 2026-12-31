# SPDX-License-Identifier: GPL-3.0-or-later
"""Memory outside the scanned GC heap, and a tile cache built on it.

buffer(n, dma=False): a writable buffer of n bytes. On the device it comes
from the C module c7rt (heap_caps_malloc: PSRAM, or internal DMA-capable RAM
with dma=True), so the garbage collector neither scans nor moves it and a
large cache does not lengthen every collection (review M1). Elsewhere, and
when c7rt is missing, a bytearray.

Arena: a ring allocator over one such buffer that caches tile payloads.
Payloads are stored back to back; a new one overwrites the oldest (FIFO). An
entry that is used again while it is in the older half of the ring is
copied to the head, so the tiles of the current view stay; one that lies
right at the head (a copy would overwrite itself) becomes the newest where
it is, and the older entries before it are dropped. Entries are memoryview
slices of the buffer: valid until the ring wraps onto them. A caller that
holds several views at once checks with span() / writes() that the next
store does not overwrite one of them (Pack.fetch does).

Runs on MicroPython 1.29 and CPython 3.11+.
"""


def buffer(n, dma=False):
    try:
        import c7rt
    except ImportError:
        return bytearray(n)
    try:
        return c7rt.Buffer(n, 1 if dma else 0)
    except (MemoryError, OSError, ValueError, AttributeError):
        if dma:
            return None
        return bytearray(n)


def external():
    """True when buffer() memory is outside the GC heap (c7rt present)."""
    try:
        import c7rt  # noqa: F401
        return True
    except ImportError:
        return False


class Arena:
    OVERHEAD = 48           # bookkeeping per entry (dict slot, list, memoryview)

    def __init__(self, size, buf=None):
        self.size = size
        self.buf = buf if buf is not None else buffer(size)
        self.mv = memoryview(self.buf)
        self.head = 0
        self.order = []      # keys, oldest first
        self.entries = {}    # key -> [off, n, view]
        self.used = 0
        self.evicted = 0
        self.refreshed = 0

    def __len__(self):
        return len(self.entries)

    def max_entry(self):
        return self.size // 4

    def _dist(self, off):
        """Bytes from the head forward to off (how soon off is overwritten)."""
        d = off - self.head
        return d if d >= 0 else d + self.size

    def get(self, key):
        """The view of key, or None. Refreshes an entry close to being overwritten."""
        e = self.entries.get(key)
        if e is None:
            return None
        if self._dist(e[0]) < self.size // 2 and len(self.order) > 1:
            self._refresh(key, e)
        return e[2]

    def will_refresh(self, key):
        """Bytes the head moves for a get(key) (for the caller's budget)."""
        e = self.entries.get(key)
        if e is None or len(self.order) <= 1:
            return 0
        if self._dist(e[0]) >= self.size // 2:
            return 0
        off = self._place(e[1])
        if off <= e[0] < off + e[1]:
            return e[0] - off + e[1]      # taken where it is (_refresh)
        return e[1]

    def span(self, key):
        """(offset, length) of key's bytes in the buffer, or None."""
        e = self.entries.get(key)
        return None if e is None else (e[0], e[1])

    def writes(self, n):
        """(start, end) of the bytes a put / reserve of n bytes, or a get
        that copies an entry of n bytes, would write now; None when such an
        entry is not cached (nothing written)."""
        if n > self.max_entry() or n == 0:
            return None
        off = self._place(n)
        return off, off + n

    def _refresh(self, key, e):
        n = e[1]
        old = e[0]
        off = self._place(n)
        if off <= old < off + n:
            # the entry starts within n bytes of the head, so a copy to the
            # head would overwrite itself: what lies between is older; drop
            # that and take the entry as the newest where it is (a view left
            # just ahead of the head would be overwritten by the next store)
            self._evict_range(off, old - off, keep=key)
            self.order.remove(key)
            self.order.append(key)
            self.head = old + n
            self.refreshed += 1
            return
        if old <= off < old + n:
            # the head inside an entry: entries never overlap, so not reached
            self._release(off, n)
            return
        self._evict_range(off, n, keep=key)
        self.mv[off:off + n] = self.mv[old:old + n]
        self.order.remove(key)
        self.order.append(key)
        e[0] = off
        e[2] = self.mv[off:off + n]
        self.head = off + n
        self.refreshed += 1

    def _place(self, n):
        off = self.head
        if off + n > self.size:
            off = 0
        return off

    def _release(self, off, n):
        pass

    def _evict_range(self, off, n, keep=None):
        end = off + n
        wrapped = off < self.head
        i = 0
        order = self.order
        while i < len(order):
            k = order[i]
            e = self.entries[k]
            eo = e[0]
            hit = eo < end and eo + e[1] > off
            if wrapped and eo >= self.head:
                hit = True          # the skipped tail past the old head
            if not hit:
                break
            if k == keep:
                i += 1
                continue
            del self.entries[k]
            order.pop(i)
            self.used -= e[1]
            self.evicted += 1

    def put(self, key, data):
        """Copy data in; returns its view (data itself when too large to cache)."""
        n = len(data)
        if n > self.max_entry() or n == 0:
            return data
        off = self._place(n)
        self._evict_range(off, n)
        self.mv[off:off + n] = data
        return self._add(key, off, n)

    def reserve(self, key, n):
        """Room for n bytes under key; returns the writable view to fill
        (None when n is too large: the caller reads it itself)."""
        if n > self.max_entry() or n == 0:
            return None
        off = self._place(n)
        self._evict_range(off, n)
        return self._add(key, off, n)

    def _add(self, key, off, n):
        old = self.entries.pop(key, None)
        if old is not None:
            self.order.remove(key)
            self.used -= old[1]
        v = self.mv[off:off + n]
        self.entries[key] = [off, n, v]
        self.order.append(key)
        self.head = off + n
        self.used += n
        return v

    def drop(self, key):
        e = self.entries.pop(key, None)
        if e is not None:
            self.order.remove(key)
            self.used -= e[1]

    def clear(self):
        self.entries = {}
        self.order = []
        self.head = 0
        self.used = 0
