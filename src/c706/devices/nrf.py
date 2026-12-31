# SPDX-License-Identifier: GPL-3.0-or-later
"""Link to the nRF coprocessor (keys, power, battery, RTC, sensors, ANT+ radio).

Ported from c606-oss main/nrf_link.c and the frame handling in main/main.c
(GPL-3.0-or-later, c606-oss authors), modified for the C706 MicroPython
firmware. Protocol facts: docs/hardware/c706.md and the companion
specification docs/research/c706-companion-spec.md (offline analysis of the
stock nRF application N74 1.142 and 1.156, 2026-12-28; unverified on this
unit's wire unless docs/hardware/c706.md says otherwise). The target is N74
1.156; 1.142 differs only in fields this module reports without interpreting.

Frame, both directions (spec §4):

    0   1   2   3    4     5    6 .. 6+len-1   N+2   N+3
    A5  N   6F  F1   TYPE  CMD  payload        CRClo CRChi

N = len + 4 (total frame N + 4), both ends send F1 (not checked), TYPE 1..5,
CRC-16/XMODEM over bytes 0..N+1, little-endian. The application accepts
N < 0x85 (APP_MAX_N); the loader's data packets are longer (N up to 0x89):
an offline trace decoder uses FrameParser(max_n=TRACE_MAX_N), never the
runtime link.

Shared helpers (the simulator's nRF emulator uses them too):
    crc16_xmodem(buf, n=None) -> int
    build_frame(type_, cmd, payload, dir_=0xF1) -> bytes
    FrameParser(size=512, max_n=APP_MAX_N).feed(data, now_ms=None)
        -> list of (dir_, type_, cmd, payload)
    reason_frame(reason), identity_frame(fw_lo, fw_hi), mode_reply_frame(mode)
        -> stock-format nRF->ESP frames (tests, emulator)

NrfLink(uart, ...) is the asyncio driver. Link phases (spec §9, ESP order 2):

    unknown -> app (mode reply 1 seen) -> reason (valid E2 02 reason) ->
    guard (8 s ANT guard) -> ready;   loader (mode reply 0) from any phase

  - boot: the mode query `24 01 FF FF 00 FF FF FF` once, 50 ms, then the
    power-on command plus GNSS wake every second until a valid reason reply
    (`E2 02 00 00 FF <reason LE16> FF`, reason 4, 5 or 6), with back-off after
    10 tries and at most HANDSHAKE_MAX_TRIES tries. A reason is accepted even
    when the mode reply was lost. The identity (`01/01`) and F0 come in the same
    exchange in either order; each is validated on its own.
  - every power-on exchange closes the nRF's ANT channels and BLE links
    (spec §5): the handshake never runs again once a reason arrived, never
    retries while ANT traffic shows an active radio session, and the 8 s ANT
    guard restarts at every accepted reason. A reason we did not ask for is a
    peer restart: pending operations are invalidated and restart handlers run.
  - loader: application traffic stops (send() refuses everything but the mode
    query), a diagnostic is logged and loader handlers run. Nothing here
    starts an update.
  - silence expires freshness (*_ms attributes, fresh()); a late sensor or
    ANT packet never starts a handshake.
"""

import asyncio
from array import array

from c706 import compat
from c706.compat import const
from c706.devices import timeutil

SYNC = const(0xA5)
MARK = const(0x6F)
DIR_ESP = const(0xF1)
TYPE_QUERY = const(1)
TYPE_SET = const(2)
TYPE_REPORT = const(4)     # nRF -> ESP reports and replies
TYPE_REPORT_ONCE = const(5)  # first RTC report after an accepted set
CMD_DATA = const(0x00)     # 'R' battery, 'S' RTC
CMD_ANT = const(0x01)      # ANT channel control / events, identity, mode
RTC_SYNC_MS = const(600000)  # at most one clock set from GNSS per 10 min
CMD_SYS = const(0x10)      # keys, power, GPS, panel, scan, sensor stream
MAX_FRAME = const(0x88)    # the nRF application rejects N >= 0x85
APP_MAX_N = const(0x84)
TRACE_MAX_N = const(0xFF)  # offline loader traces only
PARTIAL_TIMEOUT_MS = const(250)   # N74 frame assembly: 0x1000 RTC ticks

SYS_KEY = const(0x49)
SYS_SCAN = const(0xE1)
SYS_CTRL = const(0xE2)
SYS_STATUS = const(0xF0)
SYS_SENSOR = const(0xF1)
SYS_SCAN_RESULT = const(0xF3)
ANT_IDENTITY = const(0x01)
ANT_STATUS = const(0x17)
ANT_MODE = const(0x24)
ANT_DIAG_META = const(0x25)
ANT_DIAG_ACK = const(0x26)
ANT_NAME = const(0x27)
ANT_BLE = const(0xF2)

# E2 02 <id> 00 00 <val> 00 00
CTRL_POWER = const(0x00)   # 1 = power-on exchange, 0 = power off, 3 = reduced power
CTRL_GPS = const(0x07)     # 0 off, 1 wake pulse (parked Airoha), 2 rail cycle + wake
CTRL_SENSOR_RATE = const(0x08)  # 0 axes at 0x148 ticks (~50 Hz), 1 at 0x333 (~20 Hz)
CTRL_PANEL = const(0x09)   # display/touch module: 0 off, 1 on, 2 reset pulse

# power-on reasons (spec §4 outbound E2): 4 from state 3 (charge screen),
# 6 from state 5 (manual start); N73 also treats 5 as manual
REASON_CHARGE = const(4)
REASON_MANUAL_N73 = const(5)
REASON_MANUAL = const(6)
REASONS = (4, 5, 6)

# key events (spec §5): event = LE16 - 0x8000
KEY_CLICK = const(1)
KEY_DOUBLE = const(2)
KEY_LONG = const(4)        # held / repeat (~1.25 s, then ~250 ms; not measured)
KEY_LONG_RELEASE = const(5)  # long release, possibly without a preceding 4
KEY_EVENTS = (1, 2, 4, 5)

PHASE_UNKNOWN = "unknown"
PHASE_APP = "app"
PHASE_REASON = "reason"
PHASE_GUARD = "guard"
PHASE_READY = "ready"
PHASE_LOADER = "loader"

ANT_HOLDOFF_MS = const(8000)
HANDSHAKE_PERIOD_MS = const(1000)
HANDSHAKE_MAX_TRIES = const(16)       # 10 at 1 s, then 2, 4, 8, 16, 30, 30 s
HANDSHAKE_MAX_PERIOD_MS = const(30000)
MODE_WAIT_MS = const(50)
EXCHANGE_SETTLE_MS = const(1000)      # reason -> identity/F0 normally within ms
SOLICIT_MS = const(3000)              # a reason this soon after our request answers it
RADIO_QUIET_MS = const(2000)          # ANT traffic this recent = active radio session
PANEL_RESET_MS = const(150)
LINK_STALE_MS = const(3000)           # battery 52 comes every second in states >= 3
BATTERY_STALE_MS = const(5000)
SENSOR_STALE_MS = const(2000)
RTC_STALE_MS = const(3000)
RTC_SET_CONFIRM_MS = const(3000)

QUERY_SLAVE_MODE = b"\x24\x01\xff\xff\x00\xff\xff\xff"

# stock minimum accepted clock (spec §7): 2025-04-01 05:35:38 UTC
RTC_MIN_UNIX = 0x67EB7B2A

# F1 subtypes and their exact lengths including page and subtype (spec §7)
SENSOR_MAG = const(0x00)
SENSOR_ACCEL = const(0x01)
SENSOR_GYRO = const(0x02)       # no producer in N74: never reported
SENSOR_BARO = const(0x03)
SENSOR_LIGHT = const(0x04)
SENSOR_NTC = const(0x0A)
SENSOR_LEN = {0x00: 10, 0x01: 8, 0x03: 8, 0x04: 6, 0x0A: 4}

# accelerometer: signed 14-bit counts after the nRF's shift; counts per g are
# not known (spec §7: calibrate with +-1 g poses). This provisional scale
# (14 bits over +-8 g) only feeds the unverified `accel` value; `accel_raw`
# keeps the counts.
ACCEL_COUNTS_PER_G = 1024.0
ACCEL_RAW_MAX = const(8191)
# the readings' units are inferred (C606/R), not measured on a C706
SENSOR_UNITS_VERIFIED = False
QNH_PA = 101325.0

# plausibility bounds for values that reach telemetry
PRESSURE_MIN_PA = 30000.0
PRESSURE_MAX_PA = 120000.0
TEMP_MIN_C = -40.0
TEMP_MAX_C = 85.0
BATTERY_MAX_MV = const(5000)


def _make_table():
    t = array("H", [0] * 256)
    for i in range(256):
        c = i << 8
        for _ in range(8):
            c = ((c << 1) ^ 0x1021) if c & 0x8000 else (c << 1)
        t[i] = c & 0xFFFF
    return t


_CRC_T = _make_table()

try:
    # C on the device (firmware/cmodules/c706gfx/mod_c7rt.c); about half the
    # parser's time at stock N74 rates (review 261228-efficiency-review-2 E2)
    from c7rt import crc16_xmodem as _crc_c
except ImportError:
    _crc_c = None


def crc16_xmodem(buf, n=None):
    """CRC-16/XMODEM (poly 0x1021, init 0, no reflection) of buf[:n]."""
    if n is None:
        n = len(buf)
    if _crc_c is not None:
        return _crc_c(memoryview(buf)[:n])
    crc = 0
    t = _CRC_T
    for i in range(n):
        crc = ((crc << 8) & 0xFFFF) ^ t[((crc >> 8) ^ buf[i]) & 0xFF]
    return crc


def build_frame(type_, cmd, payload, dir_=DIR_ESP):
    """One frame as bytes."""
    n = len(payload)
    if n + 8 > MAX_FRAME:
        raise ValueError("payload too long")
    f = bytearray(n + 8)
    f[0] = SYNC
    f[1] = n + 4
    f[2] = MARK
    f[3] = dir_
    f[4] = type_
    f[5] = cmd
    f[6:6 + n] = payload
    crc = crc16_xmodem(f, n + 6)
    f[n + 6] = crc & 0xFF
    f[n + 7] = crc >> 8
    return bytes(f)


def ctrl_frame(id_, val, grp=0x02, type_=TYPE_SET):
    """`E2 <grp> <id> 00 00 <val> 00 00` as one frame (bytes)."""
    return build_frame(type_, CMD_SYS, bytes((SYS_CTRL, grp, id_, 0, 0, val, 0, 0)))


def reason_frame(reason=REASON_MANUAL):
    """The nRF's power-on reason reply in stock format (spec §4)."""
    return build_frame(TYPE_REPORT, CMD_SYS, bytes((SYS_CTRL, 0x02, 0, 0, 0xFF,
                                                    reason & 0xFF, reason >> 8, 0xFF)))


# N74 node objects (spec §4 "Version", §1 "N74 1.156 differences")
IDENTITY_1156 = b"\x01\x01\x4a\x00\x6b\x00\xff\x00\x38\x0b"
IDENTITY_1142 = b"\x01\x01\x4a\x00\x6b\x00\xff\x00\x2a\x0b"


def identity_frame(payload=IDENTITY_1156):
    return build_frame(TYPE_REPORT, CMD_ANT, payload)


def mode_reply_frame(mode=1, echo=0xFFFF):
    """`24 01 echoLo echoHi 00 mode FF FF` (mode 1 application, 0 loader)."""
    return build_frame(TYPE_REPORT, CMD_ANT, bytes((ANT_MODE, 0x01, echo & 0xFF, echo >> 8,
                                                    0x00, mode, 0xFF, 0xFF)))


# the vendor's SendPowerOffCmd, for code that runs without an NrfLink
# (c706.hal.device.power_off_now, the crash-loop power-off)
POWER_OFF_FRAME = ctrl_frame(CTRL_POWER, 0)


class FrameParser:
    """Byte-stream framer with the nRF application's acceptance rules.

    A candidate needs f[0] == A5, f[2] == 6F, 1 <= TYPE <= 5, 5 <= N <= max_n
    (payload of at least one byte, total >= 9 as N74 checks) and a good CRC;
    anything else drops one byte and resyncs. With now_ms, a partial frame
    older than PARTIAL_TIMEOUT_MS is dropped (`expired`) before new bytes
    unless those bytes complete it into a valid frame (`late`): now_ms is
    when the reader got the bytes, not when they arrived (they wait in the
    UART ring while the event loop is busy), so a frame split between two
    reads around a stall is still good. One the new bytes do not yet complete
    stays too; the CRC check and resync deal with it once they do.
    """

    def __init__(self, size=512, max_n=APP_MAX_N):
        self.buf = bytearray(size)
        self._mv = memoryview(self.buf)
        self.max_n = max_n
        self.fill = 0
        self.frames = 0
        self.bad_crc = 0
        self.dropped = 0
        self.expired = 0
        self.late = 0             # partial frames older than the timeout, kept: completed
        self._last_ms = None

    def reset(self):
        self.fill = 0

    def feed(self, data, now_ms=None):
        out = []
        if now_ms is not None:
            if (self.fill and self._last_ms is not None
                    and compat.ticks_diff(now_ms, self._last_ms) > PARTIAL_TIMEOUT_MS):
                if self._completes(data):
                    self.late += 1
                else:
                    self.expired += 1
                    self.dropped += self.fill
                    self.fill = 0
            self._last_ms = now_ms
        buf = self.buf
        size = len(buf)
        i = 0
        n = len(data)
        while i < n:
            room = size - self.fill
            k = n - i
            if k > room:
                k = room
            buf[self.fill:self.fill + k] = data[i:i + k]
            self.fill += k
            i += k
            self._scan(out)
            if self.fill == size:
                # a full buffer without a frame: keep only from the last sync byte
                j = size - 1
                while j > 0 and buf[j] != SYNC:
                    j -= 1
                if j == 0:
                    self.dropped += size
                    self.fill = 0
                else:
                    self.dropped += j
                    self._shift(j)
        return out

    def _completes(self, data):
        """False when the partial frame in the buffer plus `data` holds the
        whole candidate and it is not a valid frame (bad header or CRC); True
        when it is valid or more bytes are needed to tell (rare path)."""
        j = bytes(self._mv[:self.fill]) + bytes(data[:self.max_n + 4])
        if len(j) < 6:
            return True
        if j[0] != SYNC or j[2] != MARK or j[4] < 1 or j[4] > 5 or j[1] > self.max_n or j[1] < 5:
            return False
        total = j[1] + 4
        if len(j) < total:
            return True
        return crc16_xmodem(j, total - 2) == (j[total - 2] | (j[total - 1] << 8))

    def _shift(self, pos):
        if pos <= 0:
            return
        rem = self.fill - pos
        if rem > 0:
            self.buf[0:rem] = self._mv[pos:self.fill]
        self.fill = rem

    def _scan(self, out):
        buf = self.buf
        fill = self.fill
        pos = 0
        max_n = self.max_n
        while fill - pos >= 9:
            if (buf[pos] != SYNC or buf[pos + 2] != MARK or buf[pos + 4] < 1
                    or buf[pos + 4] > 5 or buf[pos + 1] > max_n or buf[pos + 1] < 5):
                pos += 1
                self.dropped += 1
                continue
            total = buf[pos + 1] + 4
            if fill - pos < total:
                break
            want = buf[pos + total - 2] | (buf[pos + total - 1] << 8)
            if _crc_c is not None:
                crc = _crc_c(self._mv[pos:pos + total - 2])
            else:
                crc = 0
                t = _CRC_T
                for j in range(pos, pos + total - 2):
                    crc = ((crc << 8) & 0xFFFF) ^ t[((crc >> 8) ^ buf[j]) & 0xFF]
            if crc != want:
                self.bad_crc += 1
                pos += 1
                continue
            out.append((buf[pos + 3], buf[pos + 4], buf[pos + 5],
                        bytes(self._mv[pos + 6:pos + total - 2])))
            self.frames += 1
            pos += total
        self._shift(pos)


def _s16(lo, hi):
    v = lo | (hi << 8)
    return v - 0x10000 if v & 0x8000 else v


def _u16(lo, hi):
    return lo | (hi << 8)


def baro_altitude(pa, qnh=QNH_PA):
    """International standard atmosphere altitude (m) for a pressure in Pa."""
    if pa is None or pa <= 0:
        return None
    return 44330.0 * (1.0 - (pa / qnh) ** 0.1903)


def hexs(b):
    return " ".join(["%02X" % x for x in b])


def parse_identity(p):
    """The 01/01 node object (spec §4 "Version"), or None when malformed.

    p[1] bit 7 boot flag, low 7 bits address; p[2:4] node ID LE16; p[4:6]
    manufacturer LE16; p[6] configuration; p[7] hardware; p[8] secondary and
    p[9] primary version byte; version thousandths = 100 * p[9] + p[8].
    """
    if len(p) != 10 or p[0] != ANT_IDENTITY:
        return None
    th = 100 * p[9] + p[8]
    return {
        "boot": bool(p[1] & 0x80),
        "address": p[1] & 0x7F,
        "node": _u16(p[2], p[3]),
        "manufacturer": _u16(p[4], p[5]),
        "config": p[6],
        "hw": p[7],
        "fw_raw": (p[8], p[9]),
        "version_k": th,
        "version": "%d.%03d" % (th // 1000, th % 1000),
    }


def parse_reason(type_, p):
    """Reason value of a valid power-on reason reply, else None (spec §4)."""
    if (type_ != TYPE_REPORT or len(p) != 8 or p[0] != SYS_CTRL or p[1] != 0x02
            or p[2] != 0 or p[3] != 0 or p[4] != 0xFF or p[7] != 0xFF):
        return None
    r = _u16(p[5], p[6])
    if r not in REASONS:
        return None
    return r


class NrfLink:
    """asyncio driver for the nRF link.

    uart   HAL byte stream: async read(n) -> 1..n bytes, write(b)
    tel    telemetry store (put(ch, value)) or None
    clock  object with ticks_ms() (default: compat)
    utc    object with set_rtc(unix_seconds) (hal.clock) or None
    log    callable(str) or None

    Telemetry: battery (%), battery_mv, temp (degC), pressure (Pa),
    baro_alt (m, standard atmosphere against .qnh_pa).

    Interface (power and ANT managers, diagnostics):
      phase                 "unknown" | "app" | "reason" | "guard" | "ready" | "loader"
      ready()               True in phase "ready" (ANT traffic allowed); ant_ready() alias
      alive                 True from phase "reason" on, False in "loader"
      alive_ms, reason_ms   ticks of the first / last accepted reason
      reason                last power-on reason (4, 5, 6) or None
      identity              dict (boot, address, node, manufacturer, config, hw,
                            fw_raw, version_k, version "1.156") or None; fw is the
                            older (hw, p[8], p[9]) tuple
      status_f0, status_f0_ms       last raw F0 byte and its receive ticks
      battery_mv, battery_pct, battery_ms
      rtc_utc, rtc_ms, rtc_set_state
      exchanges, peer_restarts, loader_seen, rejects (dict of counts)
      radio_busy            optional callable -> True while ANT/BLE links are live
    Sensors (units inferred, SENSOR_UNITS_VERIFIED False): mag_raw, mag_otp,
    accel_raw, accel (provisional g), gyro (always empty: no producer),
    gyro_available False, temp_c, pressure_pa, light_raw, ntc_c,
    sensor_ms {subtype: ticks}, sensor_stream (bool).
    """

    def __init__(self, uart, tel=None, clock=None, utc=None, log=None):
        self.uart = uart
        self.tel = tel
        self.clock = clock
        self.utc = utc
        self.log = log
        self.parser = FrameParser()
        self._phase = PHASE_UNKNOWN
        self.alive = False
        self.alive_ms = 0
        self.reason_ms = None
        self.first_power_on_ms = None
        self.reason = None
        self.mode = None
        self.mode_ms = None
        self.identity = None
        self.identity_ms = None
        self.fw = None
        self.exchanges = 0
        self.peer_restarts = 0
        self.loader_seen = 0
        self.last_diag = None
        self.last_rx_ms = None
        self.battery_pct = None
        self.battery_mv = None
        self.battery_ms = None
        self.status_f0 = None
        self.status_f0_ms = None
        self.rtc_utc = None
        self.rtc_ms = None
        self.rtc_set_state = None      # None | pending | confirmed | mismatch | unconfirmed | invalidated
        self.rtc_set_acked = False     # the type 05 report followed the set
        self._rtc_set = None           # (unix, ticks sent)
        self._rtc_sync_ms = None       # last clock set from GNSS (_sync_rtc)
        self.temp_c = None
        self.pressure_pa = None
        self.qnh_pa = QNH_PA
        self.accel_raw = None
        self.accel = [0.0, 0.0, 0.0]
        self.accel_scale_verified = False
        self.gyro = []
        self.gyro_available = False
        self.mag_raw = None
        self.mag_otp = None
        self.light_raw = None
        self.ntc_c = None
        self.sensor_ms = {}
        self.sensor_stream = False
        self.sensor_verified = SENSOR_UNITS_VERIFIED
        self.name_pages = 0
        self.diag_pages = 0
        self.unknown = 0
        self.rejects = {}
        self.handler_errors = 0       # exceptions caught per frame in feed()
        self._err_log_ms = None
        self.reserved_odd = 0
        self.radio_busy = None
        self.handshake_tries = 0
        self.handshake_suppressed = 0
        self.handshake_gave_up = False
        self.key_held = bytearray(5)
        self.key_holds = bytearray(5)
        self._key_cbs = []
        self._raw_key_cbs = []
        self._hold_cbs = []
        self._frame_cbs = []
        self._restart_cbs = []
        self._loader_cbs = []
        self._unknown_logged = 0
        self._reject_logged = 0
        self._mode_sent = False
        self._power_req_ms = None
        self._radio_ms = None
        self._settle_id = False
        self._settle_f0 = False
        self.tx_frames = 0
        self.tx_refused = 0
        self.power_off_sent = 0
        # reader statistics while rx_stats is True (the sensor debug log reads
        # and resets the maxima once a second): reads, the largest read, the
        # most bytes still waiting in the UART ring after a read, the longest
        # time between two reads (ms)
        self.rx_stats = False
        self.rx_reads = 0
        self.busy_us = 0               # c706.diag.perf: reader() time in feed()
        self.busy_max_us = 0
        self.rx_max_read = 0
        self.rx_max_pending = 0
        self.rx_max_gap = 0
        self._rx_ms = None

    # ---- plumbing ---------------------------------------------------------

    def ticks(self):
        if self.clock is not None:
            return self.clock.ticks_ms()
        return compat.ticks_ms()

    def _log(self, msg):
        if self.log is not None:
            self.log("nrf: " + msg)

    def _age(self, ms):
        if ms is None:
            return None
        return compat.ticks_diff(self.ticks(), ms)

    def _reject(self, kind, p=None):
        self.rejects[kind] = self.rejects.get(kind, 0) + 1
        if self._reject_logged < 30:
            self._reject_logged += 1
            if p is None:
                self._log("rejected %s" % kind)
            else:
                self._log("rejected %s: %s" % (kind, hexs(p[:12])))

    def add_key_handler(self, cb, raw=False):
        """cb(idx, evt): idx 0..4 = keys A..E; evt 1 click, 4 held/repeat, 5 release
        (a release can come without a preceding 4). raw=False handlers get a
        double click (2) as two clicks; raw=True handlers get every event code."""
        if raw:
            self._raw_key_cbs.append(cb)
        else:
            self._key_cbs.append(cb)

    def add_hold_handler(self, cb):
        """cb(idx) once per hold, on its first 4 (repeats do not trigger it again)."""
        self._hold_cbs.append(cb)

    def add_frame_handler(self, cb):
        """cb(type_, cmd, payload) -> True when it consumed the frame (ANT manager)."""
        self._frame_cbs.append(cb)

    def add_restart_handler(self, cb):
        """cb(solicited) after every power-on exchange but the first: the nRF has
        closed its ANT channels and BLE links. solicited False = peer restart."""
        self._restart_cbs.append(cb)

    def add_loader_handler(self, cb):
        """cb() when the nRF reports loader mode (application traffic stops)."""
        self._loader_cbs.append(cb)

    # ---- phases -----------------------------------------------------------

    @property
    def phase(self):
        ph = self._phase
        if ph != PHASE_REASON:
            return ph
        age = self._age(self.reason_ms)
        if age >= ANT_HOLDOFF_MS:
            return PHASE_READY
        if (self._settle_id and self._settle_f0) or age >= EXCHANGE_SETTLE_MS:
            return PHASE_GUARD
        return PHASE_REASON

    def ready(self):
        return self.phase == PHASE_READY

    def ant_ready(self):
        return self.ready()

    def ant_wait_ms(self):
        """ms until ANT commands are allowed (None while no reason was accepted)."""
        if self._phase != PHASE_REASON:
            return None
        left = ANT_HOLDOFF_MS - self._age(self.reason_ms)
        return left if left > 0 else 0

    def fresh(self, what, max_ms=None):
        """True when the last `what` arrived recently: "link", "battery", "f0",
        "rtc" or an F1 subtype (int)."""
        if what == "link":
            ms, lim = self.last_rx_ms, LINK_STALE_MS
        elif what == "battery":
            ms, lim = self.battery_ms, BATTERY_STALE_MS
        elif what == "f0":
            ms, lim = self.status_f0_ms, BATTERY_STALE_MS
        elif what == "rtc":
            ms, lim = self.rtc_ms, RTC_STALE_MS
        else:
            ms, lim = self.sensor_ms.get(what), SENSOR_STALE_MS
        if ms is None:
            return False
        return self._age(ms) <= (lim if max_ms is None else max_ms)

    def radio_active(self):
        if self.radio_busy is not None:
            try:
                if self.radio_busy():
                    return True
            except Exception:
                pass
        return self._radio_ms is not None and self._age(self._radio_ms) < RADIO_QUIET_MS

    # ---- transmit ---------------------------------------------------------

    def send(self, type_, cmd, payload):
        """Write one frame; False (nothing sent) while the nRF is in its loader,
        except for the mode query."""
        if self._phase == PHASE_LOADER and not (cmd == CMD_ANT and payload[:1] == b"\x24"):
            self.tx_refused += 1
            return False
        if (cmd == CMD_SYS and len(payload) >= 6 and payload[0] == SYS_CTRL
                and payload[1] == 0x02 and payload[2] == CTRL_POWER and payload[5] == 1):
            self._power_req_ms = self.ticks()
            if self.alive and self.radio_active():
                self._log("power-on exchange requested while radios are active: "
                          "the nRF closes its ANT channels and BLE links")
        self.uart.write(build_frame(type_, cmd, payload))
        self.tx_frames += 1
        return True

    def send_ctrl(self, id_, val, grp=0x02, type_=TYPE_SET):
        return self.send(type_, CMD_SYS, bytes((SYS_CTRL, grp, id_, 0, 0, val, 0, 0)))

    def power_on(self):
        if self.first_power_on_ms is None:
            self.first_power_on_ms = self.ticks()
        return self.send_ctrl(CTRL_POWER, 1)

    def request_exchange(self, force=False):
        """One more power-on exchange (reason, identity, F0 again). It closes the
        nRF's ANT channels and BLE links: refused while radios are active
        unless force."""
        if not force and self.radio_active():
            self.handshake_suppressed += 1
            return False
        return self.power_on()

    def power_off(self):
        """The nRF cuts the ESP32's power after this. It is the last step of
        c706.power.shutdown(), which parks the GNSS, closes the ANT+ channels,
        turns the display off and syncs/unmounts storage first (in that order,
        each bounded) and sends this frame twice, 500 ms apart."""
        ok = self.send_ctrl(CTRL_POWER, 0)
        if ok:
            self.power_off_sent += 1
        return ok

    def gps_power(self, val):
        return self.send_ctrl(CTRL_GPS, val)

    def panel_power(self, val):
        return self.send_ctrl(CTRL_PANEL, val)

    def sensor_rate(self, fast):
        """E2 02 08: axis sensors at ~50 Hz (fast) or ~20 Hz. In N74 the same flag
        also gates the inferred 85 % charge limit (spec §6): not used by the app."""
        return self.send_ctrl(CTRL_SENSOR_RATE, 0 if fast else 1)

    async def reset_panel(self):
        """Display/touch module reset pulse through the nRF, then 150 ms."""
        self.panel_power(2)
        await asyncio.sleep(PANEL_RESET_MS / 1000)

    def send_ant(self, type_, cmd, payload):
        """Send an ANT command or page; False (nothing sent) before phase ready."""
        if not self.ready():
            return False
        return self.send(type_, cmd, payload)

    def set_rtc(self, t):
        """Set the nRF calendar to Unix seconds t (UTC): `53 FF ss mm hh day
        month1 year1900`, type 02 (spec §7, month one-based on input). False when
        t is below the stock minimum or out of the wire's year range, or the nRF
        application has not answered."""
        t = int(t)
        if t < RTC_MIN_UNIX or not self.alive:
            self._reject("rtc_set")
            return False
        y, mo, d, hh, mm, ss = timeutil.civil_from_unix(t)
        if y - 1900 > 255:
            self._reject("rtc_set")
            return False
        if not self.send(TYPE_SET, CMD_DATA, bytes((0x53, 0xFF, ss, mm, hh, d, mo, y - 1900))):
            return False
        self._rtc_set = (t, self.ticks())
        self.rtc_set_state = "pending"
        self.rtc_set_acked = False
        return True

    # ---- receive ----------------------------------------------------------

    def feed(self, data):
        for f in self.parser.feed(data, self.ticks()):
            try:
                self.handle_frame(f[0], f[1], f[2], f[3])
            except Exception as e:
                # one failing handler (a decoder, a shift or remote mapper) must
                # not stall the reader: key presses travel in the same stream
                # (review 261228-reliability-review-2 R4). Counted, logged at
                # most once a minute, and the next frame goes on.
                self.handler_errors += 1
                now = self.ticks()
                if self._err_log_ms is None or compat.ticks_diff(now, self._err_log_ms) > 60000:
                    self._err_log_ms = now
                    self._log("frame handler error (%d so far) on %02X/%02X: %r"
                              % (self.handler_errors, f[1], f[2], e))

    def handle_frame(self, dir_, type_, cmd, p):
        n = len(p)
        if n == 0:
            self._reject("empty")
            return
        self.last_rx_ms = self.ticks()
        if cmd not in (CMD_DATA, CMD_ANT, CMD_SYS) or (cmd == CMD_ANT and p[0] == ANT_STATUS) \
                or (cmd == CMD_SYS and p[0] == SYS_SCAN_RESULT):
            self._radio_ms = self.last_rx_ms
        for cb in self._frame_cbs:
            if cb(type_, cmd, p):
                return
        sub = p[0]
        if cmd == CMD_SYS:
            if sub == SYS_KEY:
                self._key(p)
                return
            if sub == SYS_CTRL:
                self._ctrl(type_, p)
                return
            if sub == SYS_STATUS:
                self._f0(p)
                return
            if sub == SYS_SENSOR:
                self._sensor(p)
                return
        elif cmd == CMD_DATA:
            if sub == 0x52:                        # 'R': battery
                self._battery(p)
                return
            if sub == 0x53:                        # 'S': RTC
                self._rtc(type_, p)
                return
        elif cmd == CMD_ANT:
            if sub == ANT_IDENTITY:
                self._identity(p)
                return
            if sub == ANT_MODE:
                self._mode(type_, p)
                return
            if sub == ANT_NAME:
                # 27 addr[6] len name: identifying data, counted, not kept or logged
                self.name_pages += 1
                return
            if sub in (ANT_DIAG_META, ANT_DIAG_ACK):
                # application diagnostic file pages: never acknowledged from here
                self.diag_pages += 1
                return
        self.unknown += 1
        if self._unknown_logged < 50:
            self._unknown_logged += 1
            self._log("frame t%d c%02X: %s" % (type_, cmd, hexs(p[:12])))

    def _ctrl(self, type_, p):
        if len(p) >= 3 and p[1] == 0x02 and p[2] == CTRL_POWER:
            r = parse_reason(type_, p)
            if r is None:
                self._reject("reason", p)
                return
            self._on_reason(r)
            return
        self._reject("ctrl", p)

    def _on_reason(self, r):
        now = self.ticks()
        solicited = (self._power_req_ms is not None
                     and compat.ticks_diff(now, self._power_req_ms) <= SOLICIT_MS)
        first = self.exchanges == 0
        was = self._phase
        self.exchanges += 1
        self.reason = r
        self.reason_ms = now
        self._settle_id = False
        self._settle_f0 = False
        self._phase = PHASE_REASON
        if not self.alive:
            self.alive = True
        if first:
            self.alive_ms = now
            self._log("power-on reason %d (phase %s -> reason)" % (r, was))
            return
        if not solicited:
            self.peer_restarts += 1
            self.last_diag = "unsolicited power-on reason %d: nRF restart" % r
            self._log(self.last_diag)
            self._invalidate()
        else:
            self._log("power-on exchange %d, reason %d: ANT guard restarts" % (self.exchanges, r))
        for cb in self._restart_cbs:
            cb(solicited)

    def _invalidate(self):
        """Pending operations do not survive a peer restart: the nRF has lost its
        key interpreter state (a held key's release may never come) and may have
        dropped a pending clock set. Radio state is the restart handlers' job."""
        for i in range(5):
            self.key_held[i] = 0
            self.key_holds[i] = 0
        if self.rtc_set_state == "pending":
            self.rtc_set_state = "invalidated"
            self._rtc_set = None

    def _mode(self, type_, p):
        if type_ != TYPE_REPORT or len(p) != 8 or p[1] != 0x01 or p[4] != 0:
            self._reject("mode", p)
            return
        m = p[5]
        self.mode = m
        self.mode_ms = self.ticks()
        if m == 1:
            if self._phase in (PHASE_UNKNOWN, PHASE_LOADER):
                self._phase = PHASE_APP
                self._log("mode reply: application")
            return
        if m == 0:
            self._phase = PHASE_LOADER
            self.alive = False
            self.loader_seen += 1
            self.last_diag = "nRF reports loader mode: application traffic suspended, no update started"
            self._log(self.last_diag)
            for cb in self._loader_cbs:
                cb()
            return
        self._reject("mode_value", p)

    def _identity(self, p):
        ident = parse_identity(p)
        if ident is None:
            self._reject("identity", p)
            return
        self.identity = ident
        self.identity_ms = self.ticks()
        self.fw = (p[7], p[8], p[9])
        if self._phase == PHASE_REASON:
            self._settle_id = True
        self._log("identity node %d manufacturer 0x%04X hw %d version %s%s"
                  % (ident["node"], ident["manufacturer"], ident["hw"], ident["version"],
                     " (boot flag)" if ident["boot"] else ""))

    def _f0(self, p):
        if len(p) != 8 or p[1] != 0x02:
            self._reject("f0", p)
            return
        if p[3] != 0xFF or p[7] != 0xFF:
            self.reserved_odd += 1
        raw = p[2]
        if raw != self.status_f0:
            self._log("status F0 %02X" % raw)
        if raw > 1:
            self._reject("f0_value", p)
        self.status_f0 = raw
        self.status_f0_ms = self.ticks()
        if self._phase == PHASE_REASON:
            self._settle_f0 = True

    def _battery(self, p):
        if len(p) != 8:
            self._reject("battery", p)
            return
        if p[1] != 0xFF or p[7] != 0xFF:
            self.reserved_odd += 1
        mv = _u16(p[4], p[5])
        pct = p[6]
        if mv > BATTERY_MAX_MV:
            self._reject("battery_value", p)
            return
        self.battery_mv = mv
        self.battery_pct = pct
        self.battery_ms = self.ticks()
        if self.tel is not None:
            if pct <= 100:
                self.tel.put("battery", pct)
            self.tel.put("battery_mv", mv)

    def _rtc(self, type_, p):
        """`53 FF ss mm hh day month0 year1900` (month zero-based going out);
        type 05 is the first report after an accepted set."""
        if len(p) != 8 or p[1] != 0xFF or type_ not in (TYPE_REPORT, TYPE_REPORT_ONCE):
            self._reject("rtc", p)
            return
        ss, mm, hh, dd, mon0, yy = p[2], p[3], p[4], p[5] & 0x1F, p[6], p[7]
        if mon0 > 11 or dd < 1 or hh > 23 or mm > 59 or ss > 59:
            self._reject("rtc", p)
            return
        t = timeutil.unix_from_civil(1900 + yy, mon0 + 1, dd, hh, mm, ss)
        if timeutil.civil_from_unix(t)[2] != dd:
            self._reject("rtc", p)              # e.g. 30 February
            return
        if type_ == TYPE_REPORT_ONCE:
            self.rtc_set_acked = True
        self._rtc_check_set(t, type_)
        if t < RTC_MIN_UNIX:
            # below the stock minimum: a never-set clock, not a time source
            self.rejects["rtc_unset"] = self.rejects.get("rtc_unset", 0) + 1
            return
        self.rtc_utc = t
        self.rtc_ms = self.ticks()
        if self.utc is not None:
            self.utc.set_rtc(t)
            self._sync_rtc(t)

    def _sync_rtc(self, t):
        """Set the nRF clock from GNSS time when the two differ by more than 2 s,
        at most every RTC_SYNC_MS: the next ride then starts with the right
        clock instead of stepping it when the first fix comes (review
        261228-reliability-review-2 R1)."""
        f = getattr(self.utc, "gnss_utc", None)
        g = f() if f is not None else None
        if g is None or -2 <= g - t <= 2:
            return
        now = self.ticks()
        if self._rtc_sync_ms is not None and compat.ticks_diff(now, self._rtc_sync_ms) < RTC_SYNC_MS:
            return
        self._rtc_sync_ms = now
        if self.set_rtc(g):
            self._log("clock set from GNSS (was %+d s)" % (t - g))

    def _rtc_check_set(self, t, type_):
        if self._rtc_set is None:
            return
        want, sent = self._rtc_set
        el = compat.ticks_diff(self.ticks(), sent)
        exp = want + el // 1000
        if exp - 2 <= t <= exp + 2:
            self.rtc_set_state = "confirmed"
            self._rtc_set = None
        elif type_ == TYPE_REPORT_ONCE:
            self.rtc_set_state = "mismatch"
            self._rtc_set = None
            self._log("clock set not applied: report %d, expected %d" % (t, exp))
        elif el > RTC_SET_CONFIRM_MS:
            self.rtc_set_state = "unconfirmed"
            self._rtc_set = None

    def _key(self, p):
        """`49 keyLo keyHi FF FF FF evtLo evtHi`, event = LE16 - 0x8000."""
        if len(p) != 8:
            self._reject("key", p)
            return
        idx = _u16(p[1], p[2])
        evt = _u16(p[6], p[7]) - 0x8000
        if idx > 4 or evt not in KEY_EVENTS:
            self._reject("key", p)
            return
        first_hold = False
        if evt == KEY_LONG:
            first_hold = self.key_holds[idx] == 0
            self.key_held[idx] = 1
            if self.key_holds[idx] < 255:
                self.key_holds[idx] += 1
        else:
            self.key_held[idx] = 0
            self.key_holds[idx] = 0
        for cb in self._raw_key_cbs:
            cb(idx, evt)
        if evt == KEY_DOUBLE:
            for cb in self._key_cbs:
                cb(idx, KEY_CLICK)
            for cb in self._key_cbs:
                cb(idx, KEY_CLICK)
        else:
            for cb in self._key_cbs:
                cb(idx, evt)
        if first_hold:
            for cb in self._hold_cbs:
                cb(idx)

    def _sensor(self, p):
        """F1 samples, validated by subtype and exact length (spec §7)."""
        n = len(p)
        if n < 2:
            self._reject("sensor", p)
            return
        sub = p[1]
        if sub == SENSOR_GYRO:
            self._reject("sensor_gyro", p)       # no F1 02 producer in N74
            return
        want = SENSOR_LEN.get(sub)
        if want is None or n != want:
            self._reject("sensor_len", p)
            return
        now = self.ticks()
        if sub == SENSOR_BARO:
            tc = _s16(p[2], p[3]) / 100.0
            pa = (p[4] | (p[5] << 8) | (p[6] << 16) | (p[7] << 24)) / 100.0
            if not (TEMP_MIN_C <= tc <= TEMP_MAX_C and PRESSURE_MIN_PA <= pa <= PRESSURE_MAX_PA):
                self._reject("sensor_baro", p)
                return
            self.temp_c = tc
            self.pressure_pa = pa
            if self.tel is not None:
                self.tel.put("temp", tc)
                self.tel.put("pressure", pa)
                alt = baro_altitude(pa, self.qnh_pa)
                if alt is not None:
                    self.tel.put("baro_alt", alt)
        elif sub == SENSOR_ACCEL:
            raw = [_s16(p[2], p[3]), _s16(p[4], p[5]), _s16(p[6], p[7])]
            for v in raw:
                if v > ACCEL_RAW_MAX or v < -ACCEL_RAW_MAX - 1:
                    self._reject("sensor_accel", p)
                    return
            self.accel_raw = raw
            a = self.accel
            for i in range(3):
                a[i] = raw[i] / ACCEL_COUNTS_PER_G
        elif sub == SENSOR_MAG:
            self.mag_raw = [_u16(p[2], p[3]), _u16(p[4], p[5]), _u16(p[6], p[7])]
            self.mag_otp = bytes(p[8:10])
        elif sub == SENSOR_LIGHT:
            self.light_raw = p[2] | (p[3] << 8) | (p[4] << 16) | (p[5] << 24)
        elif sub == SENSOR_NTC:
            self.ntc_c = _s16(p[2], p[3]) / 100.0
            self.sensor_ms[sub] = now
            return
        self.sensor_ms[sub] = now
        self.sensor_stream = True

    # ---- tasks ------------------------------------------------------------

    async def reader(self):
        uart = self.uart
        while True:
            data = await uart.read(256)
            if data:
                if self.rx_stats:
                    self._rx_note(len(data))
                t0 = compat.ticks_us()
                self.feed(data)
                d = compat.ticks_diff(compat.ticks_us(), t0)
                self.busy_us += d
                if d > self.busy_max_us:
                    self.busy_max_us = d

    def _rx_note(self, k):
        now = self.ticks()
        self.rx_reads += 1
        if k > self.rx_max_read:
            self.rx_max_read = k
        if self._rx_ms is not None:
            g = compat.ticks_diff(now, self._rx_ms)
            if g > self.rx_max_gap:
                self.rx_max_gap = g
        self._rx_ms = now
        f = getattr(self.uart, "any", None)
        if f is not None:
            try:
                w = f()
            except (OSError, AttributeError, TypeError):
                w = 0
            if w > self.rx_max_pending:
                self.rx_max_pending = w

    async def handshake(self, period_ms=HANDSHAKE_PERIOD_MS, max_tries=HANDSHAKE_MAX_TRIES):
        """Mode query once, then power-on + GNSS wake every second until a valid
        reason. After 10 tries the period doubles every try, up to 30 s, and after
        max_tries the handshake stops (a later reason is still accepted). Returns
        at once when a reason was already accepted (task restart) or the nRF is in
        its loader. Retries are skipped while ANT traffic shows active links."""
        if self.alive or self._phase == PHASE_LOADER:
            return self.alive
        if not self._mode_sent and self.mode is None:
            self._mode_sent = True
            self.send(TYPE_SET, CMD_ANT, QUERY_SLAVE_MODE)
            await asyncio.sleep(MODE_WAIT_MS / 1000)
        tries = 0
        while not self.alive and self._phase != PHASE_LOADER:
            if tries >= max_tries:
                self.handshake_gave_up = True
                self.last_diag = "no power-on reason after %d tries" % tries
                self._log(self.last_diag + "; ANT stays held")
                return False
            if tries > 0 and self.radio_active():
                self.handshake_suppressed += 1
            else:
                self.power_on()
                self.gps_power(1)
            tries += 1
            self.handshake_tries = tries
            p = period_ms
            if tries > 10:
                p = period_ms << min(tries - 10, 5)
                if p > HANDSHAKE_MAX_PERIOD_MS:
                    p = HANDSHAKE_MAX_PERIOD_MS
            waited = 0
            while waited < p and not self.alive and self._phase != PHASE_LOADER:
                await asyncio.sleep(0.02)
                waited += 20
        return self.alive

    async def wait_alive(self, timeout_ms):
        waited = 0
        while not self.alive and waited < timeout_ms:
            await asyncio.sleep(0.02)
            waited += 20
        return self.alive

    async def wait_ant_ready(self):
        while not self.ready():
            await asyncio.sleep(0.1)

    async def run(self):
        """Reader plus handshake; returns never (cancel the task to stop)."""
        t = asyncio.create_task(self.reader())
        await self.handshake()
        await t
