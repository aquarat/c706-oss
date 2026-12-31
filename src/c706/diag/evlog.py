# SPDX-License-Identifier: GPL-3.0-or-later
"""Persistent field event log: the console's log lines ("ant: ...", "phone:
...", "touch: ...") kept on the eMMC as well. docs/design/diag.md ("Event
log"), decision 261229-150311-60.

    evlog.open_log(root, clock)       once at start (device_main); returns the log
    evlog.log(msg)                    main._log and every hal.log line come here
    evlog.get() -> EventLog or None
    await log.run()                   the flush task (main.main spawns it)
    log.flush() / log.close()         write what is buffered (ride saved, power-off)
    log.hold() / log.release()        a download is reading the files: no rotation

<root>/c706/logs/events.log, one line per message:

    <uptime s>.<ms> <UTC ISO 8601 | -> <tag>: <message>
    1234.567 2026-12-29T15:03:11Z phone: disconnected h3 after 4021 s (link lost or the phone)

renamed to events.1.log once it reaches LOG_MAX (the older one is dropped). Each
start writes an "evlog: start" line first, so uptimes of different boots are
told apart.

Cost: log() copies the line into one fixed RAM buffer (BUF bytes, never
grows) and returns; nothing touches the eMMC there, so the UI, the BLE pump
and the radio drivers never wait for storage. run() looks once a second and
writes the buffer with one open / append / close when it is FLUSH_MS old,
half full, or an urgent line (a failure, a crash, power) came in. A full buffer
drops new lines and says how many in the next write.

Repeats: lines that differ only in their digits ("touch: 57 bad polls",
"touch: 61 bad polls") share a shape. REPEAT_FREE lines of a shape pass per
REPEAT_MS window; the rest are counted and summed up once the window ends:
"touch: 63 bad polls [27 more like this in 60 s]".

Secrets: a line naming a password, token, passkey or key material has the
rest of the line after that word replaced by "<redacted>" (callers do not
log them; this is the second line of defence).
"""

from c706 import compat
from c706.compat import const

LOG_FILE = "c706/logs/events.log"
LOG_OLD = "c706/logs/events.1.log"
LOG_MAX = 512 * 1024             # bytes per file (two files kept)
BUF = const(8192)                # RAM buffer
FLUSH_MS = const(30000)          # oldest buffered line waits at most this long
FLUSH_FILL = const(4096)         # or until this much is buffered
TICK_S = 1.0
LINE_MAX = const(200)            # longer messages are cut
REPEAT_MS = const(60000)
REPEAT_FREE = const(3)
SHAPES = const(16)
RETRY_MS = const(60000)          # after a failed write

# words that make the line "urgent" (written within a second)
URGENT = ("fail", "error", "panic", "crash", "exception", "power off", "shutdown",
          "watchdog", "Traceback")
# words after which the rest of a line is not kept
SECRET = ("password", "passwd", "token", "passkey", "secret", "psk", " ltk", " irk")
REDACTED = b"<redacted>"

_active = None
_early = []                      # lines logged before open_log (storage mount ...)
EARLY_MAX = const(24)


def _days_to_civil(z):
    """Days since 1970-01-01 -> (year, month, day) (H. Hinnant's algorithm)."""
    z += 719468
    era = (z if z >= 0 else z - 146096) // 146097
    doe = z - era * 146097
    yoe = (doe - doe // 1460 + doe // 36524 - doe // 146096) // 365
    y = yoe + era * 400
    doy = doe - (365 * yoe + yoe // 4 - yoe // 100)
    mp = (5 * doy + 2) // 153
    d = doy - (153 * mp + 2) // 5 + 1
    m = mp + 3 if mp < 10 else mp - 9
    return (y + 1 if m <= 2 else y, m, d)


def iso_utc(t):
    """Unix seconds -> b"2026-12-29T15:03:11Z"."""
    t = int(t)
    days = t // 86400
    s = t - days * 86400
    y, m, d = _days_to_civil(days)
    return b"%04d-%02d-%02dT%02d:%02d:%02dZ" % (y, m, d, s // 3600, (s // 60) % 60, s % 60)


def _shape(b):
    """FNV-1a over the bytes of a line, digits left out (a small int)."""
    h = 0x811C9DC5 & 0x3FFFFFFF
    for c in b:
        if 48 <= c <= 57:
            continue
        h = ((h ^ c) * 0x01000193) & 0x3FFFFFFF
    return h


def redact(msg):
    """bytes with anything after a secret-looking word replaced."""
    low = msg.lower()
    cut = -1
    for w in SECRET:
        i = low.find(w)
        if i >= 0 and (cut < 0 or i < cut):
            cut = i + len(w)
    if cut < 0:
        return msg.encode()
    return msg[:cut].encode() + b" " + REDACTED


def _lock():
    try:
        import _thread
        return _thread.allocate_lock()
    except (ImportError, AttributeError):
        return None


class EventLog:
    def __init__(self, root, clock=None, enabled=True):
        self.root = root
        self.clock = clock
        self.enabled = enabled
        self.path = compat.join(root, LOG_FILE) if root else None
        self.old = compat.join(root, LOG_OLD) if root else None
        self.buf = bytearray(BUF)
        self.mv = memoryview(self.buf)
        self.n = 0
        self.first_ms = 0         # ticks of the oldest buffered line
        self.urgent = False
        self.dropped = 0          # lines lost to a full buffer since the last write
        self.dropped_total = 0
        self.lines = 0            # lines taken
        self.suppressed = 0       # repeats counted instead of written (total)
        self.writes = 0
        self.bytes_written = 0
        self.errors = 0
        self.last_error = None
        self.rotations = 0
        self.holds = 0
        self.retry_at = None
        self._utc_s = None
        self._utc_b = b"-"
        # repeat shapes: hash, window start, lines in window, suppressed, last line
        self._kh = [0] * SHAPES
        self._kt = [0] * SHAPES
        self._kn = [0] * SHAPES
        self._ks = [0] * SHAPES
        self._km = [None] * SHAPES
        self._lk = _lock()

    # ---- time ----------------------------------------------------------------

    def _ticks(self):
        c = self.clock
        return c.ticks_ms() if c is not None else compat.ticks_ms()

    def _utc(self):
        c = self.clock
        u = None
        if c is not None:
            try:
                u = c.utc()
            except (AttributeError, TypeError, ValueError):
                u = None
        if u is None:
            return b"-"
        s = int(u)
        if s != self._utc_s:
            self._utc_s = s
            self._utc_b = iso_utc(s)
        return self._utc_b

    # ---- taking lines ------------------------------------------------------

    def add(self, msg, now=None):
        """Buffer one message (str). Never raises, never waits for storage."""
        if not self.enabled or self.path is None:
            return False
        lk = self._lk
        if lk is not None:
            lk.acquire()
        try:
            return self._add(msg, now)
        except Exception:      # noqa: BLE001 - logging must not take anything down
            return False
        finally:
            if lk is not None:
                lk.release()

    def _add(self, msg, now=None):
        if not isinstance(msg, str):
            msg = str(msg)
        if len(msg) > LINE_MAX:
            msg = msg[:LINE_MAX]
        b = redact(msg)
        if now is None:
            now = self._ticks()
        h = _shape(b)
        kh = self._kh
        i = -1
        for j in range(SHAPES):
            if kh[j] == h and self._km[j] is not None:
                i = j
                break
        if i < 0:
            # a new shape takes the slot whose window began longest ago
            i = 0
            age = -1
            for j in range(SHAPES):
                if self._km[j] is None:
                    i = j
                    break
                a = compat.ticks_diff(now, self._kt[j])
                if a > age:
                    age = a
                    i = j
            self._summary(i)
            kh[i] = h
            self._kt[i] = now
            self._kn[i] = 0
            self._ks[i] = 0
        elif compat.ticks_diff(now, self._kt[i]) >= REPEAT_MS:
            self._summary(i)
            self._kt[i] = now
            self._kn[i] = 0
        self._km[i] = b
        self._kn[i] += 1
        self.lines += 1
        if self._kn[i] > REPEAT_FREE:
            self._ks[i] += 1
            self.suppressed += 1
            return False
        for w in URGENT:
            if w in msg:
                self.urgent = True
                break
        self._put(now, b, None)
        return True

    def _summary(self, i):
        """Write the count of suppressed repeats of shape slot i (and reset it)."""
        n = self._ks[i]
        if n and self._km[i] is not None:
            self._ks[i] = 0
            self._put(self._ticks(), self._km[i],
                      b" [%d more like this in %d s]" % (n, REPEAT_MS // 1000))

    def _put(self, now, b, tail):
        up = b"%d.%03d " % (now // 1000, now % 1000) if now >= 0 else b"0.000 "
        u = self._utc()
        k = len(up) + len(u) + 1 + len(b) + 1 + (len(tail) if tail else 0)
        n = self.n
        if n + k > BUF:
            self.dropped += 1
            self.dropped_total += 1
            self.urgent = True
            return False
        if n == 0:
            self.first_ms = now
        mv = self.mv
        mv[n:n + len(up)] = up
        n += len(up)
        mv[n:n + len(u)] = u
        n += len(u)
        mv[n] = 32
        n += 1
        mv[n:n + len(b)] = b
        n += len(b)
        if tail:
            mv[n:n + len(tail)] = tail
            n += len(tail)
        mv[n] = 10
        self.n = n + 1
        return True

    # ---- writing ------------------------------------------------------------

    def due(self, now=None):
        """True when the buffer should go to the eMMC now."""
        if self.n == 0 and not self.dropped:
            return False
        if now is None:
            now = self._ticks()
        if self.retry_at is not None and compat.ticks_diff(now, self.retry_at) < 0:
            return False
        return (self.urgent or self.n >= FLUSH_FILL
                or compat.ticks_diff(now, self.first_ms) >= FLUSH_MS)

    def tick(self, now=None):
        """Once a second: summaries of repeat windows that ended, then a
        write when one is due. Returns True when it wrote."""
        if now is None:
            now = self._ticks()
        lk = self._lk
        if lk is not None:
            lk.acquire()
        try:
            for i in range(SHAPES):
                if self._ks[i] and compat.ticks_diff(now, self._kt[i]) >= REPEAT_MS:
                    self._summary(i)
                    self._kt[i] = now
                    self._kn[i] = 0
        finally:
            if lk is not None:
                lk.release()
        if self.due(now):
            return self.flush()
        return False

    def flush(self, summaries=False):
        """Write the buffer (one append; a second one for the note about
        dropped lines when it did not fit). summaries: count pending repeats
        first (before power-off). True when something was written."""
        if self.path is None:
            return False
        lk = self._lk
        if lk is not None:
            lk.acquire()
        try:
            if summaries:
                for i in range(SHAPES):
                    self._summary(i)
            wrote = False
            for _ in range(2):
                if self.dropped:
                    d = self.dropped
                    self.dropped = 0
                    if not self._put(self._ticks(), b"evlog: %d lines dropped (buffer full)" % d, None):
                        self.dropped = d
                if self.n == 0:
                    break
                if not self._write():
                    break
                wrote = True
                if not self.dropped:
                    break
            return wrote
        finally:
            if lk is not None:
                lk.release()

    def _write(self):
        n = self.n
        try:
            self._rotate()
            with open(self.path, "ab") as f:
                f.write(self.mv[:n])
        except OSError as e:
            self.errors += 1
            self.last_error = e
            self.retry_at = compat.ticks_add(self._ticks(), RETRY_MS)
            return False
        self.retry_at = None
        self.writes += 1
        self.bytes_written += n
        self.n = 0
        self.urgent = False
        return True

    def _rotate(self):
        size = compat.file_size(self.path)
        if size is None:
            compat.makedirs(self.path.rsplit("/", 1)[0])
            return
        if size < LOG_MAX or self.holds > 0:
            return
        if compat.exists(self.old):
            compat.remove(self.old)
        compat.rename(self.path, self.old)
        self.rotations += 1

    def close(self):
        """Before power-off: pending repeat counts and the buffer to the eMMC."""
        self.flush(True)

    def hold(self):
        self.holds += 1

    def release(self):
        if self.holds > 0:
            self.holds -= 1

    def paths(self):
        """[(name, path)] of the files that exist, oldest first."""
        out = []
        if self.path is None:
            return out
        for name, p in (("events.1.log", self.old), ("events.log", self.path)):
            if compat.file_size(p) is not None:
                out.append((name, p))
        return out

    def summary(self):
        return {"lines": self.lines, "suppressed": self.suppressed, "writes": self.writes,
                "bytes": self.bytes_written, "dropped": self.dropped_total,
                "errors": self.errors, "buffered": self.n, "rotations": self.rotations}

    async def run(self):
        import asyncio
        while True:
            try:
                self.tick()
            except Exception:      # noqa: BLE001 - the log must not end the app
                pass
            await asyncio.sleep(TICK_S)


# ---- module API ----------------------------------------------------------------


def open_log(root, clock=None, enabled=True):
    """The event log under <root>/c706/logs (None without storage)."""
    global _active
    if not root:
        _active = None
        return None
    _active = EventLog(root, clock, enabled)
    try:
        from c706 import VERSION
    except ImportError:
        VERSION = "?"
    _active.add("evlog: start, firmware %s" % (VERSION,))
    for m in _early:
        _active.add(m)         # timed at open (a second or so after they happened)
    del _early[:]
    return _active


def get():
    return _active


def close():
    """Flush and forget the active log (power-off, tests)."""
    global _active
    a = _active
    if a is not None:
        a.close()
    _active = None
    del _early[:]


def log(msg):
    """Buffer a line in the active log; False without one. Never raises."""
    a = _active
    if a is None:
        if len(_early) < EARLY_MAX:
            _early.append(msg)
        return False
    return a.add(msg)


def flush():
    a = _active
    if a is None:
        return False
    try:
        return a.flush()
    except Exception:      # noqa: BLE001
        return False


def path_of(root, name):
    """The file for a download name ("events.log" / "events.1.log"), or None."""
    if not root:
        return None
    if name == "events.log":
        return compat.join(root, LOG_FILE)
    if name == "events.1.log":
        return compat.join(root, LOG_OLD)
    return None
