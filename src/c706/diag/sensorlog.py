# SPDX-License-Identifier: GPL-3.0-or-later
"""Sensor debug log: every ANT+ page and nRF channel status, the ANT
manager's channel decisions, BLE sensor notifications, nRF UART health, GC
pauses and the telemetry arbiter around stale power, timestamped to the
millisecond, in a compact binary file. Off by default (setting "sensor_log",
Menu > Sensors > Sensor debug log). docs/design/diag.md ("Sensor debug log"),
decision 261229-165547-79.

    sensorlog.start(app) -> SensorLog or None     setting on (main, the menu)
    sensorlog.stop(app)                           setting off: written, detached
    sensorlog.get() -> SensorLog or None
    sensorlog.note_gc(ms)                         main.gc_task after gc.collect()
    sensorlog.flush() / sensorlog.close()         ride end / before power-off

Producers hold the log in an attribute while it is on and call it directly:
AntManager.slog (frames, channel events), NrfLink.rx_stats (reader
statistics), Central.slog (BLE notifications), Arbiter.slog (power, cadence
and HR: a value accepted 2.5 s or more after the one before, a value refused
while the owner's was 2 s or older). Each call writes a few bytes
into a RAM buffer and returns; nothing on those paths touches storage.

Files: <root>/c706/logs/sensors.slg, rotated at FILE_MAX to sensors.1.slg ..
sensors.3.slg (the oldest goes), FILES files at most. A file starts with
HEADER; records follow, little-endian, each "<kind u8> <dt u16> ...", dt the
ms since the previous record:

    SYNC    A5 5A C7 53 <ticks u32> <utc u32 (0 = unknown)> <len u32>   16 bytes, no dt
    PAGE    01 dt <ANT device type> <8 page bytes>                 12
    STATUS  02 dt <type> <num u16> <trans> <status>                8  (nRF 01/17 frame)
    ANT     03 dt <event code> <device type> <arg u16>             7  (EV_* below)
    BLE     04 dt <conn handle> <value handle u16> <n> <n bytes>   7 + n
    HEALTH  05 dt <H_FIELDS x u16>                                 3 + 2 * H_FIELDS
    GC      06 dt <ms u16>                                         5
    TEXT    07 dt <n> <n bytes UTF-8>                              4 + n

Every buffer written (a chunk) starts with SYNC (absolute ticks and UTC) whose
len is the chunk's length in bytes; a SYNC also follows a dt that would not
fit 16 bits (len 0 there). A chunk cut short by a power cut is told by the
bytes at its end not being the next SYNC: the decoder keeps its records up to
the next SYNC and drops the one cut in half.
tools/sensorlog.py decodes and analyses the file.

Cost: two BUF-byte buffers outside the GC heap (PSRAM on the device), taken
when the log is first switched on. Records fill one buffer; the task looks
every TICK_S, adds a HEALTH record, and when the buffer holds FLUSH_FILL bytes
or its oldest record is FLUSH_MS old swaps the buffers and appends the full
one in PIECE-byte writes (open / append / close each), yielding between
them, so a write never holds the event loop for more than one piece. A full
buffer drops new records and counts them (HEALTH field 12).
"""

from c706 import compat
from c706.compat import const, ticks_diff

LOG_DIR = "c706/logs"
NAMES = ("sensors.slg", "sensors.1.slg", "sensors.2.slg", "sensors.3.slg")
FILES = 4
FILE_MAX = 4 * 1024 * 1024
HEADER = b"C7SL\x01\x00\x00\x00"
BUF = const(32768)               # bytes per buffer (two)
FLUSH_FILL = const(16384)
FLUSH_MS = const(30000)
PIECE = const(4096)
TICK_S = 1.0
STATE_MS = const(60000)          # ANT sensor state lines this often
TEXT_MAX = const(160)
BLE_MAX = const(64)              # notification bytes kept
RETRY_MS = const(60000)

K_SYNC = const(0xA5)
SYNC_MAGIC = b"\xa5\x5a\xc7\x53"
K_PAGE = const(1)
K_STATUS = const(2)
K_ANT = const(3)
K_BLE = const(4)
K_HEALTH = const(5)
K_GC = const(6)
K_TEXT = const(7)

# ANT manager events (K_ANT code); arg in brackets
EV_OPEN_Q = const(1)        # open queued [consecutive fails so far]
EV_OPEN_TX = const(2)       # open frame sent to the nRF [opens of this sensor]
EV_CLOSE_Q = const(3)       # intentional close queued
EV_CLOSE_TX = const(4)      # close frame sent
EV_CONNECTED = const(5)     # status 3 accepted: connected
EV_DATA_BACK = const(6)     # data made a searching / new binding connected
EV_LOST_STATUS = const(7)   # status 4 with stale data: lost, nRF searching [data age ms]
EV_LOST_SILENT = const(8)   # no data for too long: lost [data age ms]
EV_ENDED_STATUS = const(9)  # channel taken as closed by a status [reopen delay s]
EV_ENDED_DEADLINE = const(10)  # search deadline passed [reopen delay s]
EV_TEARDOWN = const(11)     # every binding expired (exchange, loader, link)
EV_TX_PAGE = const(12)      # page sent to the sensor [page[0] << 8 | page[1]]
EV_SCAN = const(13)         # scan requested [seconds, 0 = stop]
EV_PULLED_IN = const(14)    # reopen pulled in to MOVING_BACKOFF_S while moving
# from the arbiter (c706.sensors.arbiter), device type field = channel (TEL_CODES)
EV_TEL_GAP = const(15)      # a value accepted this long after the one before [ms]
EV_ARB_REJECT = const(16)   # a value refused while the owner's was old [owner's age ms]
EV_COUNT = const(32)        # + index in ant.COUNT_KEYS: a frame ignored or refused

EV_NAMES = {EV_OPEN_Q: "open queued", EV_OPEN_TX: "open sent", EV_CLOSE_Q: "close queued",
            EV_CLOSE_TX: "close sent", EV_CONNECTED: "connected (status 3)",
            EV_DATA_BACK: "connected (data)", EV_LOST_STATUS: "lost (status 4)",
            EV_LOST_SILENT: "lost (no data)", EV_ENDED_STATUS: "ended (status)",
            EV_ENDED_DEADLINE: "ended (search deadline)", EV_TEARDOWN: "bindings expired",
            EV_TX_PAGE: "page sent", EV_SCAN: "scan", EV_PULLED_IN: "reopen pulled in",
            EV_TEL_GAP: "telemetry gap", EV_ARB_REJECT: "arbiter refused a value"}
TEL_CODES = {1: "power", 2: "cadence", 3: "hr"}

# HEALTH fields, in order (u16 each, saturated; "d" = change since the last one)
H_NAMES = ("frames", "bad_crc", "dropped_bytes", "expired", "handler_errors", "reads",
           "max_read", "max_pending", "max_read_gap_ms", "loop_lag_ms", "ble_rx", "ble_qdrop",
           "log_dropped", "ant_txq")
H_FIELDS = const(14)

TEL_CHANNELS = ("power", "cadence", "hr")

_U16 = const(65535)

active = None


def _sat(v):
    if v is None or v < 0:
        return 0
    return v if v < _U16 else _U16


def path_of(root, name):
    """The file for a download name (one of NAMES), or None."""
    if not root or name not in NAMES:
        return None
    return compat.join(root, LOG_DIR + "/" + name)


def sizes(root):
    """Bytes of each of NAMES (0: none)."""
    out = []
    for n in NAMES:
        p = path_of(root, n)
        out.append((compat.file_size(p) or 0) if p else 0)
    return out


def _buffer(n):
    try:
        from c706.maps.arena import buffer
        b = buffer(n)
    except ImportError:
        b = None
    return b if b is not None else bytearray(n)


class SensorLog:
    def __init__(self, root, clock=None, buf_size=BUF, file_max=FILE_MAX, files=FILES, bufs=None):
        self.root = root
        self.clock = clock
        self._tk = clock.ticks_ms if clock is not None else compat.ticks_ms
        self.dir = compat.join(root, LOG_DIR) if root else None
        self.paths = [compat.join(self.dir, NAMES[i]) for i in range(files)] if root else []
        self.path = self.paths[0] if self.paths else None
        self.cap = buf_size
        self.file_max = file_max
        if bufs is None or len(bufs[0]) < buf_size:
            bufs = [memoryview(_buffer(buf_size)), memoryview(_buffer(buf_size))]
        self._bufs = bufs
        self._cur = 0
        self.mv = self._bufs[0]
        self.n = 0
        self.last = 0             # ticks of the last record
        self.first_ms = 0         # ticks of the first record in the buffer
        # a buffer being written: (memoryview, position, end)
        self._wbuf = None
        self._wpos = 0
        self._wend = 0
        self.on = True
        self.records = 0
        self.pages = 0
        self.dropped = 0          # records lost to a full buffer (total)
        self._dropped_h = 0       # at the last HEALTH record
        self.writes = 0
        self.bytes_written = 0
        self.errors = 0
        self.lost_bytes = 0
        self.last_error = None
        self.retry_at = None
        self.rotations = 0
        self.holds = 0
        self.ble_rx = 0
        self._ble_h = 0
        self._ble_drop_h = 0
        self._nrf_h = None        # parser counters at the last HEALTH record
        self._tel = {}            # channel -> (stale, owner)
        self._state_ms = None
        self.app = None

    # ---- time and room -------------------------------------------------------

    def _utc(self):
        c = self.clock
        if c is None:
            return 0
        try:
            u = c.utc()
        except (AttributeError, TypeError, ValueError):
            return 0
        if u is None or u < 0:
            return 0
        return int(u) & 0xFFFFFFFF

    def _sync(self, n, t):
        mv = self.mv
        mv[n:n + 4] = SYNC_MAGIC
        t &= 0xFFFFFFFF
        mv[n + 4] = t & 255
        mv[n + 5] = (t >> 8) & 255
        mv[n + 6] = (t >> 16) & 255
        mv[n + 7] = (t >> 24) & 255
        u = self._utc()
        mv[n + 8] = u & 255
        mv[n + 9] = (u >> 8) & 255
        mv[n + 10] = (u >> 16) & 255
        mv[n + 11] = (u >> 24) & 255
        mv[n + 12] = 0                # chunk length: set by _swap() for the first one
        mv[n + 13] = 0
        mv[n + 14] = 0
        mv[n + 15] = 0
        if n == 0:
            self.first_ms = t
        self.last = t
        return n + 16

    def _begin(self, kind, k):
        """Room for a k-byte record (kind and dt written): its offset, or -1."""
        t = self._tk()
        n = self.n
        d = ticks_diff(t, self.last)
        if n == 0 or d > _U16 or d < 0:
            if n + 16 + k > self.cap:
                self.dropped += 1
                return -1
            n = self._sync(n, t)
            d = 0
        elif n + k > self.cap:
            self.dropped += 1
            return -1
        mv = self.mv
        mv[n] = kind
        mv[n + 1] = d & 255
        mv[n + 2] = d >> 8
        self.last = t
        self.records += 1
        return n

    # ---- records -------------------------------------------------------------

    def page(self, dev_type, p):
        """An ANT+ data page (cmd = device type, 8 bytes)."""
        n = self._begin(K_PAGE, 12)
        if n < 0:
            return
        mv = self.mv
        mv[n + 3] = dev_type & 255
        if len(p) == 8:
            mv[n + 4:n + 12] = p
        else:
            for i in range(8):
                mv[n + 4 + i] = p[i] if i < len(p) else 0
        self.n = n + 12
        self.pages += 1

    def status(self, p):
        """An nRF channel status `17 type numLo numHi trans st ..`."""
        n = self._begin(K_STATUS, 8)
        if n < 0:
            return
        mv = self.mv
        for i in range(5):
            mv[n + 3 + i] = p[1 + i]
        self.n = n + 8

    def ant_frame(self, cmd, p):
        """Every frame the ANT manager sees: data pages and channel statuses."""
        if len(p) < 6:
            return
        if cmd == 1:
            if p[0] == 0x17:
                self.status(p)
        elif cmd != 0 and cmd != 0x10 and len(p) >= 8:
            self.page(cmd, p)

    def ant_event(self, code, dev_type, arg=0):
        n = self._begin(K_ANT, 7)
        if n < 0:
            return
        mv = self.mv
        arg = _sat(arg)
        mv[n + 3] = code
        mv[n + 4] = dev_type & 255
        mv[n + 5] = arg & 255
        mv[n + 6] = arg >> 8
        self.n = n + 7

    def ble(self, conn, vh, data):
        """A BLE notification or indication from a sensor."""
        k = len(data)
        if k > BLE_MAX:
            k = BLE_MAX
        n = self._begin(K_BLE, 7 + k)
        self.ble_rx += 1
        if n < 0:
            return
        mv = self.mv
        mv[n + 3] = conn & 255
        mv[n + 4] = vh & 255
        mv[n + 5] = (vh >> 8) & 255
        mv[n + 6] = k
        for i in range(k):
            mv[n + 7 + i] = data[i]
        self.n = n + 7 + k

    def gc(self, ms):
        n = self._begin(K_GC, 5)
        if n < 0:
            return
        ms = _sat(ms)
        mv = self.mv
        mv[n + 3] = ms & 255
        mv[n + 4] = ms >> 8
        self.n = n + 5

    def text(self, msg):
        if not isinstance(msg, bytes):
            msg = str(msg).encode()
        if len(msg) > TEXT_MAX:
            msg = msg[:TEXT_MAX]
        k = len(msg)
        n = self._begin(K_TEXT, 4 + k)
        if n < 0:
            return
        mv = self.mv
        mv[n + 3] = k
        mv[n + 4:n + 4 + k] = msg
        self.n = n + 4 + k

    def health(self, vals):
        """vals: H_FIELDS numbers (H_NAMES)."""
        n = self._begin(K_HEALTH, 3 + 2 * H_FIELDS)
        if n < 0:
            return
        mv = self.mv
        j = n + 3
        for i in range(H_FIELDS):
            v = _sat(vals[i]) if i < len(vals) else 0
            mv[j] = v & 255
            mv[j + 1] = v >> 8
            j += 2
        self.n = j

    # ---- the once-a-second probe ------------------------------------------------

    def baseline(self, app):
        """Counters as they are now, so the first HEALTH record holds changes."""
        link = getattr(app, "devices", None)
        ps = getattr(link, "parser", None)
        if ps is not None:
            self._nrf_h = (ps.frames, ps.bad_crc, ps.dropped, ps.expired,
                           getattr(link, "handler_errors", 0), getattr(link, "rx_reads", 0))
        bd = getattr(getattr(getattr(app, "hal", None), "ble", None), "dropped", None)
        if isinstance(bd, int):
            self._ble_drop_h = bd

    def probe(self, app=None):
        """HEALTH from the nRF link, the ANT manager and BLE; telemetry
        staleness and arbiter owner changes; ANT sensor states every
        STATE_MS. Called by run() every TICK_S."""
        app = app if app is not None else self.app
        link = getattr(app, "devices", None) if app is not None else None
        ant = getattr(app, "ant", None) if app is not None else None
        vals = [0] * H_FIELDS
        ps = getattr(link, "parser", None)
        if ps is not None:
            now = (ps.frames, ps.bad_crc, ps.dropped, ps.expired, getattr(link, "handler_errors", 0),
                   getattr(link, "rx_reads", 0))
            prev = self._nrf_h if self._nrf_h is not None else now
            for i in range(6):
                vals[i] = now[i] - prev[i]
            self._nrf_h = now
            vals[6] = getattr(link, "rx_max_read", 0)
            vals[7] = getattr(link, "rx_max_pending", 0)
            vals[8] = getattr(link, "rx_max_gap", 0)
            link.rx_max_read = 0
            link.rx_max_pending = 0
            link.rx_max_gap = 0
        if ant is not None:
            vals[9] = getattr(ant, "loop_lag_max", 0)
            ant.loop_lag_max = 0
            vals[13] = len(getattr(ant, "_txq", ()))
        vals[10] = self.ble_rx - self._ble_h
        self._ble_h = self.ble_rx
        ble = getattr(getattr(app, "hal", None), "ble", None) if app is not None else None
        bd = getattr(ble, "dropped", None)
        if isinstance(bd, int):
            vals[11] = bd - self._ble_drop_h if self._ble_drop_h <= bd else bd
            self._ble_drop_h = bd
        vals[12] = self.dropped - self._dropped_h
        self._dropped_h = self.dropped
        self.health(vals)
        if app is not None:
            self._probe_tel(app)
            now = self._tk()
            if self._state_ms is None or ticks_diff(now, self._state_ms) >= STATE_MS:
                self._state_ms = now
                self.ant_states(ant)

    def _probe_tel(self, app):
        tel = getattr(app, "tel", None)
        if tel is None:
            return
        sm = getattr(app, "sensors", None)
        arb = getattr(sm, "arb", None)
        own = getattr(arb, "own", None)
        for ch in TEL_CHANNELS:
            try:
                stale = tel.get(ch) is None
                age = tel.age_ms(ch)
            except (KeyError, AttributeError, TypeError):
                continue
            e = own.get(ch) if isinstance(own, dict) else None
            owner = _src(e[0]) if e else "-"
            prev = self._tel.get(ch)
            if prev is None:
                self._tel[ch] = (stale, owner)
                if age is None:
                    continue
            elif prev == (stale, owner):
                continue
            self._tel[ch] = (stale, owner)
            msg = "tel %s %s: value %s ms old" % (ch, "stale" if stale else "fresh",
                                                  "-" if age is None else age)
            if e:
                msg += ", owner %s prio %s (%d ms)" % (owner, e[1], ticks_diff(self._tk(), e[2]))
            self.text(msg)

    def ant_states(self, ant):
        """One TEXT line per ANT sensor: state and counters."""
        if ant is None:
            return
        now = self._tk()
        for s in getattr(ant, "sensors", ()):
            age = s.age_ms(now) if hasattr(s, "age_ms") else None
            self.text("ant %d %s%s pages %d losses %d opens %d fails %d fast %d age %s"
                      % (s.dev_type, s.state, "" if s.active else " standby", s.pages,
                         s.losses, s.opens, s.fails, s.fast, "-" if age is None else age))

    # ---- writing ----------------------------------------------------------------

    def due(self, now=None):
        if self.n == 0:
            return False
        if now is None:
            now = self._tk()
        if self.retry_at is not None and ticks_diff(now, self.retry_at) < 0:
            return False
        return self.n >= FLUSH_FILL or ticks_diff(now, self.first_ms) >= FLUSH_MS

    def _swap(self):
        """The filled buffer becomes the one being written; False when a
        write is still pending or there is nothing to write."""
        if self._wbuf is not None or self.n == 0:
            return False
        mv = self.mv
        n = self.n
        mv[12] = n & 255              # the first SYNC's chunk length
        mv[13] = (n >> 8) & 255
        mv[14] = (n >> 16) & 255
        mv[15] = (n >> 24) & 255
        self._wbuf = mv
        self._wpos = 0
        self._wend = n
        self._cur ^= 1
        self.mv = self._bufs[self._cur]
        self.n = 0
        return True

    def _start_chunk(self):
        """Rotation and the file header before a chunk's first piece."""
        size = compat.file_size(self.path)
        if size is None:
            compat.makedirs(self.dir)
        elif size + self._wend > self.file_max and size > 0 and self.holds == 0:
            self._rotate()
            size = None
        if not size:
            with open(self.path, "ab") as f:
                f.write(HEADER)

    def _rotate(self):
        ps = self.paths
        last = len(ps) - 1
        if last <= 0:
            compat.remove(ps[0])
            return
        if compat.exists(ps[last]):
            compat.remove(ps[last])
        for i in range(last - 1, -1, -1):
            if compat.exists(ps[i]):
                compat.rename(ps[i], ps[i + 1])
        self.rotations += 1

    def _piece(self, k=PIECE):
        """Append up to k bytes of the pending buffer. True when it is done."""
        mv = self._wbuf
        a = self._wpos
        if a == 0:
            self._start_chunk()
        b = self._wend if self._wend - a <= k else a + k
        with open(self.path, "ab") as f:
            f.write(mv[a:b])
        self.bytes_written += b - a
        self._wpos = b
        if b >= self._wend:
            self._wbuf = None
            self.writes += 1
            self.retry_at = None
            return True
        return False

    def _failed(self, e):
        self.errors += 1
        self.last_error = e
        self.lost_bytes += self._wend - self._wpos
        self._wbuf = None
        self.retry_at = compat.ticks_add(self._tk(), RETRY_MS)

    def flush(self):
        """Write everything now (ride end, power-off, before a download):
        a pending buffer first, then the current one. True when it wrote."""
        if self.path is None:
            return False
        wrote = False
        for _ in range(2):
            if self._wbuf is None and not self._swap():
                break
            try:
                while not self._piece(self._wend):
                    pass
                wrote = True
            except OSError as e:
                self._failed(e)
                break
        return wrote

    async def write_async(self):
        """Swap and append the full buffer piece by piece, yielding between
        pieces. True when a buffer was written."""
        import asyncio
        if self.path is None or not self._swap():
            return False
        while self._wbuf is not None:
            try:
                self._piece()
            except OSError as e:
                self._failed(e)
                return False
            await asyncio.sleep(0)
        return True

    def hold(self):
        self.holds += 1

    def release(self):
        if self.holds > 0:
            self.holds -= 1

    def summary(self):
        return {"records": self.records, "pages": self.pages, "dropped": self.dropped,
                "writes": self.writes, "bytes": self.bytes_written, "errors": self.errors,
                "lost_bytes": self.lost_bytes, "buffered": self.n, "rotations": self.rotations}

    async def run(self, app=None):
        import asyncio
        if app is not None:
            self.app = app
        while self.on:
            await asyncio.sleep(TICK_S)
            try:
                self.probe()
                if self.due():
                    await self.write_async()
            except Exception as e:      # noqa: BLE001 - a debug log must not end the app
                self.errors += 1
                self.last_error = e


def _src(s):
    """Arbiter source for the log: BLE addresses left out."""
    s = str(s)
    if s.startswith("ble:"):
        return "ble"
    return s


# ---- module API -----------------------------------------------------------------

_task = None
_spare = None                    # the buffers of a log switched off, for the next one


def get():
    return active


def _attach(app, sl):
    ant = getattr(app, "ant", None)
    if ant is not None and hasattr(ant, "slog"):
        ant.slog = sl
    link = getattr(app, "devices", None)
    if link is not None and hasattr(link, "rx_stats"):
        link.rx_stats = sl is not None
    arb = getattr(getattr(app, "sensors", None), "arb", None)
    if arb is not None and hasattr(arb, "slog"):
        arb.slog = sl
    ble = getattr(getattr(app, "hal", None), "ble", None)
    if ble is not None and hasattr(ble, "slog"):
        ble.slog = sl


def start(app, spawn=True):
    """Switch the log on for `app` (its storage root, clock, nRF link, ANT
    manager, hal.ble); spawns its task when spawn. The same log is used
    again after a stop (the buffers are kept)."""
    global active, _task
    if active is not None:
        return active
    root = getattr(app, "root", None)
    if not root:
        return None
    sl = SensorLog(root, getattr(app, "clock", None), bufs=_spare)
    sl.app = app
    active = sl
    try:
        from c706 import VERSION
    except ImportError:
        VERSION = "?"
    sl.text("start, firmware %s" % (VERSION,))
    ant = getattr(app, "ant", None)
    if ant is not None:
        sl.text("ant profile %s, link %s" % (ant.nrf_profile(), getattr(app.devices, "phase", "?")))
        sl.ant_states(ant)
        sl._state_ms = sl._tk()
    sl.baseline(app)
    _attach(app, sl)
    if spawn:
        try:
            import asyncio
            _task = asyncio.create_task(sl.run(app))
        except RuntimeError:          # no running loop (tests)
            _task = None
    return sl


def stop(app):
    """Switch it off: detach, write what is buffered, end the task."""
    global active, _task, _spare
    sl = active
    if sl is None:
        return False
    _attach(app, None)
    sl.text("stop")
    sl.flush()
    sl.on = False
    active = None
    _spare = sl._bufs
    t = _task
    _task = None
    if t is not None:
        try:
            t.cancel()
        except Exception:       # noqa: BLE001
            pass
    return True


def note_gc(ms):
    sl = active
    if sl is not None:
        sl.gc(ms)


def flush():
    sl = active
    if sl is None:
        return False
    try:
        return sl.flush()
    except Exception:       # noqa: BLE001
        return False


def close():
    """Before power-off: what is buffered goes to the eMMC."""
    sl = active
    if sl is None:
        return False
    try:
        sl.text("power off")
        return sl.flush()
    except Exception:       # noqa: BLE001
        return False
