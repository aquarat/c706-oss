# SPDX-License-Identifier: GPL-3.0-or-later
"""Cycling Power service 0x1818: measurement, feature, sensor location and
control point (Bluetooth Cycling Power Service 1.1, public spec; not yet run
against a real power meter).

Cycling Power Measurement 0x2A63 (little-endian), in this order:
  flags uint16
  instantaneous power sint16 W                         always
  bit 0  pedal power balance uint8, 1/2 %              (bit 1: reference is the left pedal)
  bit 2  accumulated torque uint16, 1/32 Nm            (bit 3: 0 wheel based, 1 crank based)
  bit 4  wheel revolutions uint32 + last wheel event time uint16, 1/2048 s
  bit 5  crank revolutions uint16 + last crank event time uint16, 1/1024 s
  bit 6  extreme force magnitudes: max sint16 N, min sint16 N
  bit 7  extreme torque magnitudes: max sint16, min sint16, 1/32 Nm
  bit 8  extreme angles: max uint12, min uint12 degrees, packed in 3 bytes
  bit 9  top dead spot angle uint16 degrees
  bit 10 bottom dead spot angle uint16 degrees
  bit 11 accumulated energy uint16 kJ
  bit 12 offset compensation indicator (no field)

Control point 0x2A66: write [op, params...] with indications enabled; the
meter indicates [0x20, op, result, params...]. Result 1 success, 2 op code
not supported, 3 invalid parameter, 4 operation failed. Offset compensation
(op 12, "zero offset") answers with a sint16 raw offset; enhanced offset
compensation (op 16) with sint16 offset plus manufacturer data.

Telemetry: `power` (prio 3), `balance` (right pedal %; only when the meter
says the reference pedal is the left one), `cadence` from crank revolutions
and `wheel_speed` / `wheel_revs_delta` from wheel revolutions (both prio 1,
so a dedicated speed/cadence sensor wins), `bat_power` via the battery
service.
"""

import asyncio

from c706.compat import const, ticks_diff
from c706.ble import uuids
from c706.ble.central import PROP_INDICATE, PROP_READ, Flag, wait_ms
from c706.ble.client import (MAX_POWER, MAX_RPM, MAX_SPEED, PRIO_FROM_POWER, PRIO_POWER,
                             PRIO_SILENT, ProfileClient)
from c706.ble.revs import STALE_MS, RevCounter

F_BALANCE = const(0x0001)
F_BALANCE_LEFT = const(0x0002)
F_ACC_TORQUE = const(0x0004)
F_TORQUE_CRANK = const(0x0008)
F_WHEEL = const(0x0010)
F_CRANK = const(0x0020)
F_FORCE = const(0x0040)
F_TORQUE = const(0x0080)
F_ANGLES = const(0x0100)
F_TDS = const(0x0200)
F_BDS = const(0x0400)
F_ENERGY = const(0x0800)
F_OFFSET_COMP = const(0x1000)

# feature bits (0x2A65)
FEATURES = (
    "pedal power balance", "accumulated torque", "wheel revolutions", "crank revolutions",
    "extreme magnitudes", "extreme angles", "dead spot angles", "accumulated energy",
    "offset compensation indicator", "offset compensation", "measurement masking",
    "multiple sensor locations", "crank length adjustment", "chain length adjustment",
    "chain weight adjustment", "span length adjustment", "torque based",
    "measurement direction", "factory calibration date",
    "enhanced offset compensation",
)
FEAT_OFFSET_COMP = const(1 << 9)
FEAT_CRANK_LENGTH = const(1 << 12)
FEAT_TORQUE_CONTEXT = const(1 << 16)
FEAT_ENHANCED_OFFSET = const(1 << 19)

# control point
OP_SET_CUMULATIVE = const(1)
OP_UPDATE_LOCATION = const(2)
OP_REQ_LOCATIONS = const(3)
OP_SET_CRANK_LENGTH = const(4)
OP_REQ_CRANK_LENGTH = const(5)
OP_START_OFFSET_COMP = const(12)
OP_MASK = const(13)
OP_REQ_SAMPLING_RATE = const(14)
OP_REQ_CAL_DATE = const(15)
OP_START_ENHANCED_OFFSET = const(16)
OP_RESPONSE = const(0x20)

R_SUCCESS = const(1)
R_NOT_SUPPORTED = const(2)
R_INVALID = const(3)
R_FAILED = const(4)
RESULTS = {1: "Success", 2: "Not supported", 3: "Invalid parameter", 4: "Failed"}

CP_TIMEOUT_MS = const(30000)    # the spec's procedure timeout

LOCATIONS = ("Other", "Top of shoe", "In shoe", "Hip", "Front wheel", "Left crank",
             "Right crank", "Left pedal", "Right pedal", "Front hub", "Rear dropout",
             "Chainstay", "Rear wheel", "Rear hub", "Chest", "Spider", "Chain ring")


def _s16(v):
    return v - 65536 if v & 0x8000 else v


class Measurement:
    """One parsed 0x2A63 value; absent fields are None. Reusable (parse(data, m))."""

    def __init__(self):
        self.clear()

    def clear(self):
        self.flags = 0
        self.power = None
        self.balance = None           # % of the reference pedal
        self.balance_left = False     # reference pedal is the left one
        self.acc_torque = None        # 1/32 Nm (raw)
        self.torque_crank = False
        self.wheel_revs = None
        self.wheel_time = None        # 1/2048 s
        self.crank_revs = None
        self.crank_time = None        # 1/1024 s
        self.force_max = None
        self.force_min = None
        self.torque_max = None        # Nm
        self.torque_min = None
        self.angle_max = None
        self.angle_min = None
        self.tds = None
        self.bds = None
        self.energy_kj = None
        self.offset_comp = False
        self.truncated = False


def parse_measurement(data, m=None):
    """Bytes -> Measurement. Fields after a truncation point are left None and
    m.truncated is set; fewer than 4 bytes raise ValueError."""
    n = len(data)
    if n < 4:
        raise ValueError("short power measurement")
    if m is None:
        m = Measurement()
    else:
        m.clear()
    f = data[0] | (data[1] << 8)
    m.flags = f
    m.power = _s16(data[2] | (data[3] << 8))
    m.offset_comp = bool(f & F_OFFSET_COMP)
    m.balance_left = bool(f & F_BALANCE_LEFT)
    m.torque_crank = bool(f & F_TORQUE_CRANK)
    i = 4

    if f & F_BALANCE:
        if i + 1 > n:
            m.truncated = True
            return m
        m.balance = data[i] / 2.0
        i += 1
    if f & F_ACC_TORQUE:
        if i + 2 > n:
            m.truncated = True
            return m
        m.acc_torque = data[i] | (data[i + 1] << 8)
        i += 2
    if f & F_WHEEL:
        if i + 6 > n:
            m.truncated = True
            return m
        m.wheel_revs = data[i] | (data[i + 1] << 8) | (data[i + 2] << 16) | (data[i + 3] << 24)
        m.wheel_time = data[i + 4] | (data[i + 5] << 8)
        i += 6
    if f & F_CRANK:
        if i + 4 > n:
            m.truncated = True
            return m
        m.crank_revs = data[i] | (data[i + 1] << 8)
        m.crank_time = data[i + 2] | (data[i + 3] << 8)
        i += 4
    if f & F_FORCE:
        if i + 4 > n:
            m.truncated = True
            return m
        m.force_max = _s16(data[i] | (data[i + 1] << 8))
        m.force_min = _s16(data[i + 2] | (data[i + 3] << 8))
        i += 4
    if f & F_TORQUE:
        if i + 4 > n:
            m.truncated = True
            return m
        m.torque_max = _s16(data[i] | (data[i + 1] << 8)) / 32.0
        m.torque_min = _s16(data[i + 2] | (data[i + 3] << 8)) / 32.0
        i += 4
    if f & F_ANGLES:
        if i + 3 > n:
            m.truncated = True
            return m
        m.angle_max = data[i] | ((data[i + 1] & 0x0F) << 8)
        m.angle_min = (data[i + 1] >> 4) | (data[i + 2] << 4)
        i += 3
    if f & F_TDS:
        if i + 2 > n:
            m.truncated = True
            return m
        m.tds = data[i] | (data[i + 1] << 8)
        i += 2
    if f & F_BDS:
        if i + 2 > n:
            m.truncated = True
            return m
        m.bds = data[i] | (data[i + 1] << 8)
        i += 2
    if f & F_ENERGY:
        if i + 2 > n:
            m.truncated = True
            return m
        m.energy_kj = data[i] | (data[i + 1] << 8)
        i += 2
    return m


def build_measurement(power, balance=None, balance_left=True, acc_torque=None, wheel=None,
                      crank=None, force=None, torque=None, angles=None, tds=None, bds=None,
                      energy_kj=None, offset_comp=False):
    """Measurement bytes (simulator, tests). wheel=(revs, time 1/2048 s),
    crank=(revs, time 1/1024 s), force/torque=(max, min) raw, angles=(max, min)."""
    f = 0
    body = bytearray()
    p = power & 0xFFFF
    if balance is not None:
        f |= F_BALANCE
        if balance_left:
            f |= F_BALANCE_LEFT
        body.append(int(round(balance * 2)) & 0xFF)
    if acc_torque is not None:
        f |= F_ACC_TORQUE
        body.extend(bytes((acc_torque & 0xFF, (acc_torque >> 8) & 0xFF)))
    if wheel is not None:
        f |= F_WHEEL
        r, t = wheel
        r &= 0xFFFFFFFF
        body.extend(bytes((r & 0xFF, (r >> 8) & 0xFF, (r >> 16) & 0xFF, (r >> 24) & 0xFF,
                           t & 0xFF, (t >> 8) & 0xFF)))
    if crank is not None:
        f |= F_CRANK
        r, t = crank
        body.extend(bytes((r & 0xFF, (r >> 8) & 0xFF, t & 0xFF, (t >> 8) & 0xFF)))
    for flag, v in ((F_FORCE, force), (F_TORQUE, torque)):
        if v is not None:
            f |= flag
            a = v[0] & 0xFFFF
            b = v[1] & 0xFFFF
            body.extend(bytes((a & 0xFF, a >> 8, b & 0xFF, b >> 8)))
    if angles is not None:
        f |= F_ANGLES
        a, b = angles
        body.extend(bytes((a & 0xFF, ((a >> 8) & 0x0F) | ((b & 0x0F) << 4), (b >> 4) & 0xFF)))
    for flag, v in ((F_TDS, tds), (F_BDS, bds), (F_ENERGY, energy_kj)):
        if v is not None:
            f |= flag
            body.extend(bytes((v & 0xFF, (v >> 8) & 0xFF)))
    if offset_comp:
        f |= F_OFFSET_COMP
    return bytes((f & 0xFF, f >> 8, p & 0xFF, p >> 8)) + bytes(body)


def parse_feature(data):
    """0x2A65 uint32 bit field."""
    if len(data) < 4:
        raise ValueError("short feature")
    return data[0] | (data[1] << 8) | (data[2] << 16) | (data[3] << 24)


def feature_names(bits):
    return [FEATURES[i] for i in range(len(FEATURES)) if bits & (1 << i)]


def cp_request(op, params=b""):
    return bytes((op,)) + bytes(params)


def parse_cp_response(data):
    """[0x20, request op, result, params...] -> (op, result, params bytes)."""
    if len(data) < 3 or data[0] != OP_RESPONSE:
        raise ValueError("not a control point response")
    return data[1], data[2], bytes(data[3:])


def cp_response(op, result, params=b""):
    return bytes((OP_RESPONSE, op, result)) + bytes(params)


class CyclingPowerClient(ProfileClient):
    kind = "power"
    service = uuids.CYCLING_POWER
    bat_channel = "bat_power"

    def __init__(self, conn, gatt, out, wheel_mm=2105, log=None):
        ProfileClient.__init__(self, conn, gatt, out, wheel_mm, log)
        self.m = Measurement()
        self.features = None
        self.location = None
        self.power = None
        self.balance = None           # right pedal %
        self.cadence = None
        self.speed = None
        self.energy_kj = None
        self.torque_nm = None         # from accumulated torque over crank revolutions
        self.offset_comp = False
        self.crank = RevCounter(16, 1024, MAX_RPM / 60.0)
        self.wheel = RevCounter(32, 2048, MAX_SPEED)
        self._acc_torque = None
        self._cp = None
        self._cp_ready = False
        self._cp_flag = Flag()
        self._cp_resp = None
        self._cp_lock = asyncio.Lock()
        self.last_cal = None          # (ok, offset, text) of the last calibration

    async def setup(self):
        ch = self.char(uuids.CP_MEASUREMENT)
        if ch is None:
            return False
        feat = self.char(uuids.CP_FEATURE)
        if feat is not None and feat.can(PROP_READ):
            try:
                self.features = parse_feature(await self.conn.read(feat))
            except (OSError, ValueError):
                pass
        loc = self.char(uuids.SENSOR_LOCATION)
        if loc is not None and loc.can(PROP_READ):
            try:
                b = await self.conn.read(loc)
                if b and b[0] < len(LOCATIONS):
                    self.location = LOCATIONS[b[0]]
            except OSError:
                pass
        await self.conn.subscribe(ch, self.value)
        self._cp = self.char(uuids.CP_CONTROL_POINT)
        return True

    # ---- measurement ---------------------------------------------------------

    def value(self, data):
        try:
            m = parse_measurement(data, self.m)
        except ValueError:
            self.bad += 1
            return
        self.rx += 1
        now = _ticks()
        self.last_rx = now
        self.offset_comp = m.offset_comp
        w = m.power
        if 0 <= w <= MAX_POWER:
            self.power = w
            self.out("power", w, PRIO_POWER)
        if m.balance is not None and m.balance_left and m.balance <= 100:
            self.balance = 100.0 - m.balance
            self.out("balance", self.balance, 0)
        if m.energy_kj is not None:
            self.energy_kj = m.energy_kj
        if m.crank_revs is not None:
            rate, dr = self.crank.update(m.crank_revs, m.crank_time, now)
            if rate is not None:
                self.cadence = rate * 60.0
                self.out("cadence", self.cadence, PRIO_FROM_POWER)
            if m.acc_torque is not None and m.torque_crank:
                if self._acc_torque is not None and dr:
                    dt = (m.acc_torque - self._acc_torque) & 0xFFFF
                    self.torque_nm = dt / 32.0 / dr
                self._acc_torque = m.acc_torque
        if m.wheel_revs is not None:
            rate, dr = self.wheel.update(m.wheel_revs, m.wheel_time, now)
            if dr:
                self.out("wheel_revs_delta", dr, PRIO_FROM_POWER)
            if rate is not None:
                self.speed = rate * self.wheel_m
                self.out("wheel_speed", self.speed, PRIO_FROM_POWER)

    def tick(self, now):
        if self.last_rx is None or not self.conn.connected:
            return
        silent = ticks_diff(now, self.last_rx) > STALE_MS
        if silent:
            # meter connected but silent (coasting): zero rather than stale.
            # Assumed, not measured (PRIO_SILENT): another meter that sends
            # takes the channel (c706.sensors.arbiter)
            self.power = 0
            self.out("power", 0, PRIO_SILENT)
            if self.crank.rate:
                self.crank.rate = 0.0
                self.cadence = 0.0
                self.out("cadence", 0.0, PRIO_SILENT)
        elif self.crank.tick(now):
            self.cadence = 0.0
            self.out("cadence", 0.0, PRIO_FROM_POWER)
        if self.wheel.tick(now):
            self.speed = 0.0
            self.out("wheel_speed", 0.0, PRIO_SILENT if silent else PRIO_FROM_POWER)

    # ---- control point ---------------------------------------------------------

    def can_calibrate(self):
        if self._cp is None or not self._cp.can(PROP_INDICATE):
            return False
        if self.features is None:
            return True           # unknown: try, the meter answers "not supported"
        return bool(self.features & (FEAT_OFFSET_COMP | FEAT_ENHANCED_OFFSET))

    def _cp_value(self, data):
        try:
            self._cp_resp = parse_cp_response(data)
        except ValueError:
            return
        self._cp_flag.set()

    async def control(self, op, params=b"", timeout_ms=CP_TIMEOUT_MS):
        """One control point procedure -> (result code, response params).
        OSError when the meter has no control point or the link drops;
        result None on timeout."""
        if self._cp is None:
            raise OSError(95)
        async with self._cp_lock:
            if not self._cp_ready:
                await self.conn.subscribe(self._cp, self._cp_value, indicate=True)
                self._cp_ready = True
            self._cp_resp = None
            await self.conn.write(self._cp, cp_request(op, params), True)
            t0 = _ticks()
            while True:
                left = timeout_ms - ticks_diff(_ticks(), t0)
                if left <= 0 or not await wait_ms(self._cp_flag, left):
                    return None, b""
                r = self._cp_resp
                if r is not None and r[0] == op:
                    return r[1], r[2]

    async def calibrate(self, timeout_ms=CP_TIMEOUT_MS):
        """Zero offset ("calibrate"). Returns (ok, offset or None, text)."""
        enhanced = self.features is not None and bool(self.features & FEAT_ENHANCED_OFFSET) \
            and not (self.features & FEAT_OFFSET_COMP)
        op = OP_START_ENHANCED_OFFSET if enhanced else OP_START_OFFSET_COMP
        try:
            res, params = await self.control(op, b"", timeout_ms)
        except OSError:
            self.last_cal = (False, None, "No connection")
            return self.last_cal
        if res is None:
            self.last_cal = (False, None, "No answer")
        elif res == R_SUCCESS:
            off = None
            if len(params) >= 2:
                off = _s16(params[0] | (params[1] << 8))
            self.last_cal = (True, off, "Offset %d" % off if off is not None else "Done")
        else:
            self.last_cal = (False, None, RESULTS.get(res, "Result %d" % res))
        return self.last_cal

    async def crank_length(self):
        """Crank length in mm from the meter, or None."""
        res, params = await self.control(OP_REQ_CRANK_LENGTH, b"", 5000)
        if res == R_SUCCESS and len(params) >= 2:
            return (params[0] | (params[1] << 8)) / 2.0
        return None

    async def set_crank_length(self, mm):
        v = int(round(mm * 2))
        res, _ = await self.control(OP_SET_CRANK_LENGTH, bytes((v & 0xFF, v >> 8)), 5000)
        return res == R_SUCCESS

    def status(self):
        out = []
        if self.location:
            out.append(("Location", self.location))
        if self.energy_kj is not None:
            out.append(("Energy", "%d kJ" % self.energy_kj))
        if self.torque_nm is not None:
            out.append(("Torque", "%.1f Nm" % self.torque_nm))
        if self.features is not None:
            out.append(("Balance", "Yes" if self.features & 1 else "No"))
        if self.last_cal is not None:
            out.append(("Calibration", self.last_cal[2]))
        return out


def _ticks():
    from c706 import compat
    return compat.ticks_ms()
