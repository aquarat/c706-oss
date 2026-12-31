# SPDX-License-Identifier: GPL-3.0-or-later
"""Ride history: a summary of every finished ride, kept in one small catalog
(docs/design/telemetry.md "Ride history", decision 261229-165631-75).

<root>/c706/rides/history.bin is a 16-byte header (b"C7H1", u16 record
size, 10 bytes reserved) and one fixed-size record per ride (REC bytes,
layout FMT below). A record holds what the history screens and the web app
show: start (UTC) and the ride's UTC offset, elapsed, timer and moving time,
distance, ascent, descent, average and maximum speed, power (average,
maximum, normalised, work), heart rate, cadence, calories, laps, TSS and IF,
the FIT file's size and the name of the route followed.

- A saved ride's record is appended (`add`), so a power cut while writing
  can only leave a torn last record, which the next load drops.
- The FIT files stay the truth: a load drops records of files that have
  gone, keeps the last of duplicates, and queues every finished ride without
  a record (saved before this catalog existed, repaired at start-up, or its
  record lost) or whose file size changed. `step()` works through that
  queue a little at a time: the session and activity messages are read from
  the last TAIL bytes of the file (one small read); a file without a session
  is scanned BLOCK bytes per step and its totals rebuilt from the records
  (`partial` summaries). A record whose ride is re-derived keeps its route.
- Rewrites (dropping records, sorting after appends, deleting) go through
  compat.atomic_write; a catalog that cannot be read is rebuilt from the
  files (route names are then lost; they are not in the FIT file).
- Memory: the records live in one bytearray while someone holds the
  history (`hold` / `unhold`: the Rides screens, the start-up pass, the web
  app), REC bytes per ride and no object per ride; `get(k)` unpacks one.

`get(root)` gives the one History of a storage root, shared by the app, the
link's ride store and the web app.
"""

import struct

from c706 import compat
from c706.record import fit
from c706.telemetry import ridetype

RIDES_DIR = "c706/rides"
CATALOG = "history.bin"
BAD_EXT = ".fit.bad"      # an unreadable part the repair kept (recorder.BAD)
MAGIC = b"C7H1"
HEAD = 16
REC = 104
# id, start, tz_min, flags, size, elapsed, timer, moving, dist,
# ascent, descent, speed avg, speed max (mm/s), power avg, max, NP, work kJ,
# HR avg, max, cadence avg, max, kcal, laps, TSS x10, IF x1000, route,
# then (valid with FLAG_EXT) maximum altitude m, average and maximum temperature degC
FMT = "<20sIhHIIIIIHHHHHHHHBBBBHHHH24shbb"
ROUTE_MAX = 24
TAIL = 4096
BLOCK = 1024              # bytes of records scanned per step (about 1 ms on the unix port)
MAX_LEFT = 4096           # an unparsed rest longer than this: the file is damaged there
FLAG_PARTIAL = 1          # totals rebuilt from the records (no session message)
FLAG_EXT = 2              # the last 4 bytes hold altitude and temperature (else: unknown,
                          # a record written before they were added, 2026-12-29)
FLAG_GAPS = 4             # the file holds less than the ride (its save note: fit.save_note)
TYPE_SHIFT = 8            # bits 8..11 of the flags: the ride type (ridetype.index; 0 = none,
TYPE_MASK = 0x0F00        # also every record written before ride types, 2026-12-30)
O_FLAGS = 26
NONE16 = 0x7FFF
NONE8 = 0x7F

U32 = 0xFFFFFFFF
U16 = 0xFFFF
U8 = 0xFF

# offsets inside a record, for the list and the totals
O_START = 20
O_TZ = 24
O_MOVING = 40
O_DIST = 44
O_ASC = 48


# ---- dates --------------------------------------------------------------------

def days_from_civil(y, m, d):
    """Days since 1970-01-01 of a proleptic Gregorian date (Hinnant)."""
    if m <= 2:
        y -= 1
    era = (y if y >= 0 else y - 399) // 400
    yoe = y - era * 400
    mp = m - 3 if m > 2 else m + 9
    doy = (153 * mp + 2) // 5 + d - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    return era * 146097 + doe - 719468


def id_local(rid):
    """Local seconds since 1970 of a ride id's start (YYYYMMDD-HHMMSS), or None."""
    try:
        y = int(rid[0:4])
        mo = int(rid[4:6])
        d = int(rid[6:8])
        h = int(rid[9:11])
        mi = int(rid[11:13])
        s = int(rid[13:15])
    except (ValueError, IndexError, TypeError):
        return None
    if not (1 <= mo <= 12 and 1 <= d <= 31):
        return None
    return days_from_civil(y, mo, d) * 86400 + h * 3600 + mi * 60 + s


def tz_from_id(rid, start):
    """The ride's UTC offset in minutes: its id is the local start time, so
    the difference to the UTC start, rounded to 15 minutes (0 when that is
    more than 14 hours, e.g. a ride started without a clock)."""
    loc = id_local(rid)
    if loc is None or not start:
        return 0
    d = loc - start
    q = (d + 450) // 900 if d >= 0 else -((-d + 450) // 900)
    if q > 56 or q < -56:
        return 0
    return q * 15


# ---- summaries ------------------------------------------------------------------
# A summary is a dict in base units (telemetry.md): id, start (UTC s or None),
# tz (min), partial, size, elapsed, timer, moving (s), dist, ascent, descent
# (m), speed_avg, speed_max (m/s), power_avg, power_max, np (W), work (kJ),
# hr_avg, hr_max (bpm), cad_avg, cad_max (rpm), kcal, laps, tss, if, route,
# gaps (True: the file holds less than the ride recorded; its totals are the
# whole ride's), type (the ride type key the file's session says,
# c706.telemetry.ridetype; None for cycling / generic). Missing values are None.

def _s(v):
    return None if v is None else (v + 500) // 1000


def from_session(f, act=None, rid="", size=None):
    """Summary from FIT session fields {num: value} (fit.find_message), the
    activity message's fields giving the local time offset."""
    st = f.get(2)
    start = st + fit.EPOCH_UNIX if st else None
    tz = None
    if act is not None:
        ts = act.get(253)
        lt = act.get(5)
        if ts and lt and lt != ts:
            d = lt - ts
            tz = (d + 30) // 60 if d >= 0 else -((-d + 30) // 60)
    if tz is None:
        tz = tz_from_id(rid, start)
    di = f.get(9)
    spd = f.get(14)
    smx = f.get(15)
    work = f.get(48)
    tss = f.get(35)
    if_ = f.get(36)
    am = f.get(50)
    return {
        "id": rid, "start": start, "tz": tz, "partial": False, "gaps": False, "size": size,
        "elapsed": _s(f.get(7)), "timer": _s(f.get(8)), "moving": _s(f.get(59)),
        "dist": None if di is None else (di + 50) // 100,
        "ascent": f.get(22), "descent": f.get(23),
        "speed_avg": None if spd is None else spd / 1000.0,
        "speed_max": None if smx is None else smx / 1000.0,
        "power_avg": f.get(20), "power_max": f.get(21), "np": f.get(34),
        "work": None if work is None else (work + 500) // 1000,
        "hr_avg": f.get(16), "hr_max": f.get(17), "cad_avg": f.get(18), "cad_max": f.get(19),
        "kcal": f.get(11) or None, "laps": f.get(26),
        "tss": None if tss is None else tss / 10.0,
        "if": None if if_ is None else if_ / 1000.0,
        "route": None, "ext": True,
        "alt_max": None if am is None else (am + 2) // 5 - 500,
        "temp_avg": f.get(57), "temp_max": f.get(58),
        "type": ridetype.from_fit(f.get(5), f.get(6)),
    }


def session_fields(acc, laps, profile, ts_end, rtype=None):
    """{num: value} of the session message the recorder writes for `acc`
    (rtype: the ride's type key)."""
    from c706.record import recorder
    vals = recorder.session_values(acc, ts_end, laps, profile, None,
                                   ridetype.fit(rtype) if rtype is not None else None)
    fl = recorder.SESSION.fields
    f = {}
    for i in range(len(fl)):
        f[fl[i][0]] = vals[i]
    return f


def from_acc(acc, laps, profile=None, ts_end=None, rid="", tz=0, rtype=None):
    """Summary of a ride's accumulators (telemetry.ride.Acc), with the same
    rounding as the session message the recorder writes for them. rtype:
    the ride's type key."""
    if ts_end is None:
        ts_end = acc.end_utc if acc.end_utc is not None else acc.start_utc
    if ts_end is None:
        ts_end = fit.EPOCH_UNIX
    s = from_session(session_fields(acc, laps, profile, ts_end, rtype), None, rid)
    if acc.start_utc is None:
        s["start"] = None
    s["tz"] = tz
    return s


def tail_summary(path, rid, size=None):
    """Summary from the session and activity messages in the last TAIL bytes
    of a finished FIT file, or None when there is no session message."""
    if size is None:
        size = compat.file_size(path)
    if not size:
        return None
    n = TAIL if size > TAIL else size
    f = open(path, "rb")
    try:
        f.seek(size - n)
        tail = f.read(n)
    finally:
        f.close()
    sess = fit.find_message(tail, 18)
    if sess is None:
        return None
    s = from_session(sess, fit.find_message(tail, 34), rid, size)
    s["gaps"] = fit.save_note(tail) is not None
    return s


class Derive:
    """Works out one ride's summary in steps: step() -> True while work is
    left; then `result` is the summary (None when the file has no ride)."""

    def __init__(self, path, rid, size):
        self.path = path
        self.rid = rid
        self.size = size
        self.result = None
        self.done = False
        self.f = None
        self.rb = None

    def step(self):
        if self.done:
            return False
        try:
            if self.rb is None:
                s = tail_summary(self.path, self.rid, self.size)
                if s is not None:
                    self.result = s
                    self.done = True
                    return False
                self._open()
                return not self.done
            return self._scan()
        except (OSError, ValueError, IndexError, KeyError, TypeError):
            self.close()
            if self.rb is not None and self.result is None:
                self._finish()
            self.done = True
            return False

    def _open(self):
        from c706.record.recorder import _Rebuild
        self.rb = _Rebuild()
        f = open(self.path, "rb")
        self.f = f
        h = f.read(fit.HEADER_SIZE)
        if len(h) < 12 or h[8:12] != b".FIT":
            self.close()
            self.done = True
            return
        hs = h[0]
        declared = struct.unpack_from("<I", h, 4)[0]
        end = self.size
        if declared and hs + declared + 2 <= end:
            end = hs + declared
        f.seek(hs)
        self.pos = hs
        self.end = end
        self.defs = {}
        self.left = b""

    def _scan(self):
        n = self.end - self.pos
        if n > BLOCK:
            n = BLOCK
        b = self.f.read(n) if n > 0 else b""
        if b:
            self.pos += len(b)
            data = self.left + b if self.left else b
            good = fit.scan(data, self.rb.msg, self.defs)
            self.left = data[good:]
        if not b or self.pos >= self.end or len(self.left) > MAX_LEFT:
            # the end, or a message that does not parse: what was read counts
            self.close()
            self._finish()
            self.done = True
            return False
        return True

    def _finish(self):
        rb = self.rb
        a = rb.total
        if rb.first_ts is not None and rb.last_ts is not None:
            span = (rb.last_ts - rb.first_ts) * 1000
            if span > a.elapsed_ms:
                a.elapsed_ms = span
        laps = rb.laps + (1 if rb.lap.timer_ms else 0)
        ts_end = rb.last_ts + fit.EPOCH_UNIX if rb.last_ts is not None else None
        if rb.first_ts is not None:
            a.start_utc = rb.first_ts + fit.EPOCH_UNIX    # the start event, not the first record
        s = from_acc(a, laps, None, ts_end, self.rid)
        if rb.sport is not None:
            s["type"] = ridetype.from_fit(rb.sport[0], rb.sport[1])
        s["tz"] = tz_from_id(self.rid, s["start"])
        s["partial"] = True
        s["size"] = self.size
        self.result = s

    def close(self):
        f = self.f
        self.f = None
        if f is not None:
            try:
                f.close()
            except OSError:
                pass


# ---- records ----------------------------------------------------------------------

def _u(v, inv, hi):
    if v is None:
        return inv
    if not isinstance(v, int):
        v = int(v + 0.5) if v >= 0 else 0      # floats only: v + 0.5 is a float32 on the device
    elif v < 0:
        v = 0
    return hi if v > hi else v


def _route_bytes(name):
    """UTF-8 of a route name, at most ROUTE_MAX bytes, cut between characters."""
    if not name:
        return b""
    b = name.encode()
    if len(b) <= ROUTE_MAX:
        return b
    i = ROUTE_MAX
    while i > 0 and (b[i] & 0xC0) == 0x80:      # b[i] is the first byte left out
        i -= 1
    return b[:i]


def _sv(v, none, lo, hi):
    """A signed field: None as `none`, else rounded and clamped to lo..hi."""
    if v is None:
        return none
    if not isinstance(v, int):
        v = int(v + 0.5) if v >= 0 else -int(-v + 0.5)
    return lo if v < lo else hi if v > hi else v


def pack(s):
    """REC bytes of a summary."""
    flags = (FLAG_PARTIAL if s.get("partial") else 0) | (FLAG_EXT if s.get("ext", True) else 0) | \
        (FLAG_GAPS if s.get("gaps") else 0) | (ridetype.index(s.get("type")) << TYPE_SHIFT)
    tz = s.get("tz") or 0
    if tz > 32767 or tz < -32768:
        tz = 0
    spd = s.get("speed_avg")
    smx = s.get("speed_max")
    tss = s.get("tss")
    if_ = s.get("if")
    return struct.pack(
        FMT, s["id"].encode(), _u(s.get("start"), 0, U32 - 1), tz, flags,
        _u(s.get("size"), U32, U32 - 1), _u(s.get("elapsed"), U32, U32 - 1),
        _u(s.get("timer"), U32, U32 - 1), _u(s.get("moving"), U32, U32 - 1),
        _u(s.get("dist"), U32, U32 - 1), _u(s.get("ascent"), U16, U16 - 1),
        _u(s.get("descent"), U16, U16 - 1),
        _u(None if spd is None else spd * 1000, U16, U16 - 1),
        _u(None if smx is None else smx * 1000, U16, U16 - 1),
        _u(s.get("power_avg"), U16, U16 - 1), _u(s.get("power_max"), U16, U16 - 1),
        _u(s.get("np"), U16, U16 - 1), _u(s.get("work"), U16, U16 - 1),
        _u(s.get("hr_avg"), U8, U8 - 1), _u(s.get("hr_max"), U8, U8 - 1),
        _u(s.get("cad_avg"), U8, U8 - 1), _u(s.get("cad_max"), U8, U8 - 1),
        _u(s.get("kcal"), U16, U16 - 1), _u(s.get("laps"), U16, U16 - 1),
        _u(None if tss is None else tss * 10, U16, U16 - 1),
        _u(None if if_ is None else if_ * 1000, U16, U16 - 1),
        _route_bytes(s.get("route")), _sv(s.get("alt_max"), NONE16, -32768, NONE16 - 1),
        _sv(s.get("temp_avg"), NONE8, -128, NONE8 - 1), _sv(s.get("temp_max"), NONE8, -128, NONE8 - 1))


def _n(v, inv):
    return None if v == inv else v


def unpack(b, off=0):
    """Summary of the record at b[off:off + REC]."""
    v = struct.unpack_from(FMT, b, off)
    rid = v[0]
    i = rid.find(b"\x00")
    if i >= 0:
        rid = rid[:i]
    route = v[25]
    i = route.find(b"\x00")
    if i >= 0:
        route = route[:i]
    try:
        route = route.decode() if route else None
    except ValueError:
        route = None
    ext = bool(v[3] & FLAG_EXT)
    spd = _n(v[11], U16)
    smx = _n(v[12], U16)
    tss = _n(v[23], U16)
    if_ = _n(v[24], U16)
    return {
        "id": rid.decode(), "start": v[1] or None, "tz": v[2],
        "partial": bool(v[3] & FLAG_PARTIAL), "gaps": bool(v[3] & FLAG_GAPS),
        "size": _n(v[4], U32),
        "elapsed": _n(v[5], U32), "timer": _n(v[6], U32), "moving": _n(v[7], U32),
        "dist": _n(v[8], U32), "ascent": _n(v[9], U16), "descent": _n(v[10], U16),
        "speed_avg": None if spd is None else spd / 1000.0,
        "speed_max": None if smx is None else smx / 1000.0,
        "power_avg": _n(v[13], U16), "power_max": _n(v[14], U16), "np": _n(v[15], U16),
        "work": _n(v[16], U16), "hr_avg": _n(v[17], U8), "hr_max": _n(v[18], U8),
        "cad_avg": _n(v[19], U8), "cad_max": _n(v[20], U8), "kcal": _n(v[21], U16),
        "laps": _n(v[22], U16), "tss": None if tss is None else tss / 10.0,
        "if": None if if_ is None else if_ / 1000.0, "route": route,
        "ext": ext, "alt_max": _n(v[26], NONE16) if ext else None,
        "temp_avg": _n(v[27], NONE8) if ext else None,
        "temp_max": _n(v[28], NONE8) if ext else None,
        "type": ridetype.by_index((v[3] & TYPE_MASK) >> TYPE_SHIFT),
    }


def header():
    h = bytearray(HEAD)
    h[0:4] = MAGIC
    struct.pack_into("<H", h, 4, REC)
    return h


def _rid_at(b, off):
    rid = bytes(b[off:off + 20])
    i = rid.find(b"\x00")
    return rid[:i] if i >= 0 else rid


def scan(root):
    """One directory pass over the rides under root: ({id: size} of the
    finished rides, [(name, size)] of the unreadable parts the repair kept
    as <name>.fit.bad, oldest first)."""
    from c706.link.store import valid_id
    d = compat.join(root, RIDES_DIR)
    names = compat.listdir_sizes(d)
    have = set()
    for n, _ in names:
        have.add(n)
    out = {}
    bad = []
    for n, sz in names:
        if n.endswith(".fit"):
            rid = n[:-4]
            if valid_id(rid) and (n + ".part") not in have:
                out[rid] = sz
        elif n.endswith(BAD_EXT):
            bad.append((n, sz))
    bad.sort()
    return out, bad


def finished(root):
    """{id: size} of the finished rides under root (one directory pass)."""
    return scan(root)[0]


def bad_files(root):
    """[(name, size)] of the unreadable parts kept under root (recorder.repair
    renames a .part it cannot read to <name>.fit.bad), oldest first."""
    return scan(root)[1]


def remove_bad(root, name):
    """Delete unreadable part `name` (a <name>.fit.bad in the rides folder,
    nothing else). -> True when it is gone."""
    if not name.endswith(BAD_EXT) or "/" in name or "\\" in name or name.startswith("."):
        return False
    p = compat.join(compat.join(root, RIDES_DIR), name)
    return compat.remove(p) or not compat.exists(p)


# ---- the catalog --------------------------------------------------------------------

class History:
    def __init__(self, root):
        self.root = root
        self.dir = compat.join(root, RIDES_DIR)
        self.path = compat.join(self.dir, CATALOG)
        self.buf = None           # records, sorted by id (oldest first)
        self.version = 0          # changes whenever the records change
        self.holds = 0
        self._todo = []           # ids still without a record, the newest last
        self._sizes = None        # {id: size} of the finished rides at load
        self._routes = {}         # route names kept while a ride is re-derived
        self._job = None
        self._tot = None          # (key, totals) of the last totals() pass
        self.errors = 0           # rides whose summary could not be worked out
        self.bad = []             # [(name, size)] of unreadable parts, as of the last load

    # ---- holding ---------------------------------------------------------------

    def hold(self):
        """Load the records (once) and keep them until the last unhold()."""
        self.holds += 1
        if self.buf is None:
            self.load()

    def unhold(self):
        if self.holds > 0:
            self.holds -= 1
        if self.holds == 0:
            self.release()

    def release(self):
        if self._job is not None:
            self._job.close()
            self._job = None
        self.buf = None
        self._todo = []
        self._sizes = None
        self._routes = {}
        self._tot = None

    def loaded(self):
        return self.buf is not None

    # ---- file ------------------------------------------------------------------

    def _read(self):
        """Records of the catalog file as (bytes, record size), torn tail cut."""
        for p in (self.path, self.path + ".tmp"):
            try:
                f = open(p, "rb")
            except OSError:
                continue
            try:
                data = f.read()
            except OSError:
                data = b""
            finally:
                f.close()
            if len(data) >= HEAD and data[0:4] == MAGIC:
                rs = struct.unpack_from("<H", data, 4)[0]
                if rs >= REC:
                    return data, rs
            if p == self.path:
                return b"", REC       # damaged: rebuilt from the files
        return b"", REC

    def load(self):
        data, rs = self._read()
        sizes, self.bad = scan(self.root)
        n = (len(data) - HEAD) // rs if len(data) >= HEAD else 0
        dirty = len(data) != HEAD + n * rs or rs != REC
        pick = {}                 # id -> offset of its last record
        last = b""
        for k in range(n):
            off = HEAD + k * rs
            rid = _rid_at(data, off)
            if rid < last:
                dirty = True      # appended out of order: sort on rewrite
            last = rid
            if rid in pick:
                dirty = True
            pick[rid] = off
        ids = sorted(pick.keys())
        buf = bytearray()
        todo = []
        for rid in ids:
            off = pick[rid]
            sid = rid.decode()
            sz = sizes.get(sid)
            if sz is None:
                dirty = True      # the file has gone
                continue
            if struct.unpack_from("<I", data, off + 28)[0] != sz:
                s = unpack(data, off)
                if s["route"]:
                    self._routes[sid] = s["route"]
                todo.append(sid)  # the file changed: work it out again
                dirty = True
                continue
            buf.extend(data[off:off + REC])
        del data
        have = set()
        for rid in ids:
            have.add(rid.decode())
        for sid in sizes:
            if sid not in have:
                todo.append(sid)
        todo.sort()
        self.buf = buf
        self._todo = todo
        self._sizes = sizes
        self.version += 1
        if dirty:
            self._rewrite()

    def _rewrite(self):
        try:
            compat.makedirs(self.dir)
            compat.atomic_write(self.path, bytes(header()) + bytes(self.buf))
        except OSError:
            pass

    def _append(self, rec):
        """Append one record to the file (a new file gets the header first)."""
        compat.makedirs(self.dir)
        sz = compat.file_size(self.path)
        ok = False
        if sz is not None and sz >= HEAD and (sz - HEAD) % REC == 0:
            f = open(self.path, "rb")
            try:
                h = f.read(HEAD)
            finally:
                f.close()
            ok = h[0:4] == MAGIC and struct.unpack_from("<H", h, 4)[0] == REC
        if not ok:
            if self.buf is not None:
                self._insert(rec)
                self._rewrite()
                return
            compat.atomic_write(self.path, bytes(header()) + bytes(rec))
            return
        f = open(self.path, "ab")
        try:
            f.write(rec)
            compat.fsync(f)
        finally:
            f.close()
        if self.buf is not None:
            self._insert(rec)

    # ---- records ---------------------------------------------------------------

    def count(self):
        return 0 if self.buf is None else len(self.buf) // REC

    def _find(self, rid):
        """(index, found) of id bytes `rid` in the sorted records."""
        b = self.buf
        lo = 0
        hi = len(b) // REC
        while lo < hi:
            mid = (lo + hi) // 2
            if _rid_at(b, mid * REC) < rid:
                lo = mid + 1
            else:
                hi = mid
        found = lo < len(b) // REC and _rid_at(b, lo * REC) == rid
        return lo, found

    def _insert(self, rec):
        rid = _rid_at(rec, 0)
        i, found = self._find(rid)
        o = i * REC
        if found:
            self.buf[o:o + REC] = rec
        else:
            self.buf[o:o] = rec
        self.version += 1

    def get(self, k):
        """Summary of the k-th newest ride (0 = the newest)."""
        n = self.count()
        return unpack(self.buf, (n - 1 - k) * REC)

    def find(self, rid):
        """Summary of ride `rid`, or None."""
        if self.buf is None:
            return None
        i, found = self._find(rid.encode())
        return unpack(self.buf, i * REC) if found else None

    def neighbours(self, rid):
        """(older, newer): the summaries of the rides right before and after
        ride `rid` in the records (None where there is none)."""
        if self.buf is None:
            return None, None
        i, found = self._find(rid.encode())
        if not found:
            return None, None
        n = self.count()
        return (unpack(self.buf, (i - 1) * REC) if i > 0 else None,
                unpack(self.buf, (i + 1) * REC) if i + 1 < n else None)

    def pending(self):
        """Rides still without a summary (0 when nothing is loaded)."""
        if self.buf is None:
            return 0
        return len(self._todo) + (1 if self._job is not None else 0)

    def add(self, s):
        """Store a finished ride's summary (at save). Raises OSError."""
        rec = pack(s)
        self._append(rec)
        rid = s["id"]
        if rid in self._todo:
            self._todo.remove(rid)
        if self._sizes is not None and s.get("size") is not None:
            self._sizes[rid] = s["size"]

    def found(self, rid, size=None):
        """A finished ride appeared after the records were loaded (the
        start-up repair finished it): queue it for a summary, so an open
        Rides list shows it (external review 25g). With nothing loaded there
        is nothing to do: the next load finds the file."""
        if self.buf is None or rid in self._todo:
            return
        if size is None:
            size = compat.file_size(compat.join(self.dir, rid + ".fit"))
        if size is None:
            return
        if self._sizes is not None:
            self._sizes[rid] = size
        self._todo.append(rid)
        self._todo.sort()
        self.version += 1

    def forget(self, rid):
        """Drop ride `rid`'s record (its file was deleted)."""
        if rid in self._todo:
            self._todo.remove(rid)
        if self._job is not None and self._job.rid == rid:
            self._job.close()
            self._job = None
        if self.buf is None:
            data, rs = self._read()
            if rs != REC or not data:
                return
            n = (len(data) - HEAD) // REC
            out = bytearray(header())
            drop = False
            key = rid.encode()
            for k in range(n):
                off = HEAD + k * REC
                if _rid_at(data, off) == key:
                    drop = True
                else:
                    out.extend(data[off:off + REC])
            if drop:
                try:
                    compat.atomic_write(self.path, bytes(out))
                except OSError:
                    pass
            return
        i, found = self._find(rid.encode())
        if found:
            o = i * REC
            self.buf[o:o + REC] = b""
            self.version += 1
            self._rewrite()

    def set_type(self, rid, key):
        """Ride `rid`'s file now says type `key` (c706.record.retype: the
        file's size is unchanged, so a load would not see it): its record
        follows. -> True when a record was changed."""
        bits = ridetype.index(key) << TYPE_SHIFT
        rb = rid.encode()
        if self.buf is not None:
            i, found = self._find(rb)
            if not found:
                return False
            o = i * REC + O_FLAGS
            fl = struct.unpack_from("<H", self.buf, o)[0]
            if fl & TYPE_MASK == bits:
                return False
            struct.pack_into("<H", self.buf, o, (fl & ~TYPE_MASK) | bits)
            self.version += 1
            self._rewrite()
            return True
        data, rs = self._read()
        if rs != REC or not data:
            return False              # rebuilt from the files at the next load
        data = bytearray(data)
        hit = False
        for k in range((len(data) - HEAD) // REC):
            off = HEAD + k * REC
            if _rid_at(data, off) == rb:
                fl = struct.unpack_from("<H", data, off + O_FLAGS)[0]
                if fl & TYPE_MASK != bits:
                    struct.pack_into("<H", data, off + O_FLAGS, (fl & ~TYPE_MASK) | bits)
                    hit = True
        if hit:
            compat.atomic_write(self.path, bytes(data))
        return hit

    # ---- background work ---------------------------------------------------------

    def step(self, budget_ms=20, clock=None):
        """Work out summaries for rides without one, for about budget_ms
        (at least one step); -> rides still pending."""
        if self.buf is None:
            return 0
        t0 = compat.ticks_ms() if clock is None else clock.ticks_ms()
        while True:
            self._one()
            if self.pending() == 0:
                break
            now = compat.ticks_ms() if clock is None else clock.ticks_ms()
            if compat.ticks_diff(now, t0) >= budget_ms:
                break
        return self.pending()

    def _one(self):
        j = self._job
        if j is None:
            if not self._todo:
                return
            rid = self._todo.pop()
            size = self._sizes.get(rid) if self._sizes is not None else None
            if size is None:
                size = compat.file_size(compat.join(self.dir, rid + ".fit"))
            if size is None:
                return
            j = Derive(compat.join(self.dir, rid + ".fit"), rid, size)
            self._job = j
        if j.step():
            return
        self._job = None
        s = j.result
        if s is None:
            self.errors += 1
            return
        if not s.get("route"):
            s["route"] = self._routes.pop(j.rid, None)
        try:
            self._append(pack(s))
        except OSError:
            self.errors += 1
            self._insert(pack(s))      # shown now; written again at the next load

    def catch_up(self, budget_ms=2000, clock=None):
        """Blocking: work for up to budget_ms (tools and tests)."""
        return self.step(budget_ms, clock)

    # ---- totals --------------------------------------------------------------------

    def totals(self, now_utc, tz_min=0):
        """[(key, rides, distance m, moving s, ascent m)] for "week" (from
        Monday), "month", "year" and "all", in local time (each ride in its
        own offset, now in tz_min). Without the time (now_utc None or before
        2000) only "all" counts."""
        from c706.record.recorder import civil
        known = now_utc is not None and now_utc > 946684800 + 86400
        key = (self.version, tz_min, (int(now_utc) + tz_min * 60) // 86400 if known else None)
        if self._tot is not None and self._tot[0] == key:
            return self._tot[1]          # one pass per change or day (the list asks often)
        out = {"week": [0, 0, 0, 0], "month": [0, 0, 0, 0], "year": [0, 0, 0, 0],
               "all": [0, 0, 0, 0]}
        if known:
            loc = int(now_utc) + tz_min * 60
            today = loc // 86400
            wk0 = today - (today + 3) % 7
            y, mo = civil(loc)[0:2]
            m0 = days_from_civil(y, mo, 1)
            m1 = days_from_civil(y + (1 if mo == 12 else 0), 1 if mo == 12 else mo + 1, 1)
            y0 = days_from_civil(y, 1, 1)
            y1 = days_from_civil(y + 1, 1, 1)
        b = self.buf
        n = self.count()
        for k in range(n):
            o = k * REC
            start = struct.unpack_from("<I", b, o + O_START)[0]
            tz = struct.unpack_from("<h", b, o + O_TZ)[0]
            mov = struct.unpack_from("<I", b, o + O_MOVING)[0]
            dist = struct.unpack_from("<I", b, o + O_DIST)[0]
            asc = struct.unpack_from("<H", b, o + O_ASC)[0]
            vals = (1, 0 if dist == U32 else dist, 0 if mov == U32 else mov,
                    0 if asc == U16 else asc)
            keys = ["all"]
            if known and start:
                day = (start + tz * 60) // 86400
                if wk0 <= day < wk0 + 7:
                    keys.append("week")
                if m0 <= day < m1:
                    keys.append("month")
                if y0 <= day < y1:
                    keys.append("year")
            for k2 in keys:
                t = out[k2]
                for i in range(4):
                    t[i] += vals[i]
        res = []
        for k in ("week", "month", "year", "all"):
            t = out[k]
            res.append((k, t[0], t[1], t[2], t[3]))
        self._tot = (key, res)
        return res


_ALL = {}


def get(root):
    """The History of a storage root (one per root), or None without one."""
    if not root:
        return None
    h = _ALL.get(root)
    if h is None:
        h = History(root)
        _ALL[root] = h
    return h


def forget(root, rid):
    h = get(root)
    if h is not None:
        h.forget(rid)
