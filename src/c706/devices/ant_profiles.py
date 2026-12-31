# SPDX-License-Identifier: GPL-3.0-or-later
"""ANT+ data page decoders, one object per paired sensor.

The nRF hands over the raw 8-byte ANT+ pages (frame cmd = device type). Each
decoder turns them into telemetry through `out(channel, value, prio)`, which
the ANT manager provides (higher prio wins while it is fresh; see ant.py).

Sources: c606-oss main/ant.c (HR, speed/cadence, power page 0x10) and
main/shifting.c (shifting page 1, common page 82, Di2), GPL-3.0-or-later,
c606-oss authors, ported and extended for the C706 MicroPython firmware.
Power pages 0x11/0x12/0x13, the common pages 0x50/0x51 and the radar pages
follow the public descriptions of the ANT+ device profiles (bike power,
bike radar, common pages); those parts are untested against real sensors.
The light electric vehicle pages (LightEV) follow the ANT+ LEV device
profile document; sources and what is untested are in its docstring.

Rollover: every event count, event time and accumulator is a wrapping
counter; deltas are taken modulo its width.
"""

from c706.compat import const, ticks_diff

POWER = const(11)
FE = const(17)
LEV = const(20)
SHIFTING = const(34)
LIGHT = const(35)
RADAR = const(40)
HR = const(120)
SPD_CAD = const(121)
CADENCE = const(122)
SPEED = const(123)
DI2 = const(128)

STALE_MS = const(3000)   # no new event for this long: the crank / wheel stands still

BATT_STATUS = ("--", "new", "good", "ok", "low", "critical", "charging", "invalid")

# priorities for channels with more than one possible source
PRIO_SENSOR = const(2)     # dedicated sensor (speed / cadence)
PRIO_POWER_STD = const(3)  # power page 0x10
PRIO_POWER_CT = const(2)   # crank torque 0x12
PRIO_POWER_WT = const(1)   # wheel torque 0x11
PRIO_FROM_POWER = const(1)  # cadence / speed derived from a power meter
PRIO_LEV = const(1)         # an e-bike's own speed: below a dedicated wheel sensor, above GNSS
PRIO_HR = const(1)          # a heart-rate sensor (strap, arm band)
PRIO_TRAINER = const(0)     # a trainer's power and heart rate: below a power meter's and a
                            # heart-rate sensor's (c706.sensors.arbiter)
PRIO_TRAINER_SPD = const(1)  # a trainer's cadence and speed: a power meter's kind, below a
                             # dedicated sensor
BATT_RANK = (0, 1, 2, 3, 4, 5, 0, 0)   # battery status -> how bad (new 1 .. critical 5)


def _u16(p, i):
    return p[i] | (p[i + 1] << 8)


class Decoder:
    """Base: common pages 0x50 (manufacturer), 0x51 (product), 0x52 (battery)."""

    kind = "sensor"
    bat_channel = None
    paged_common = True

    def __init__(self, out, wheel_m=2.105):
        self.out = out
        self.wheel_m = wheel_m
        self.pages = 0
        self.manufacturer = None
        self.model = None
        self.hw_rev = None
        self.sw_rev = None
        self.serial = None
        self.batt_v = None
        self.batt_status = None
        self.batt_pct = None
        self.op_time_s = None
        self.last_page = None
        self._batts = None      # battery identifier -> (volts, status, s) for several

    def page(self, p, now):
        self.pages += 1
        self.last_page = p[0]
        if self.paged_common and self.common(p):
            return
        self.data(p, now)

    def common(self, p):
        pg = p[0]
        if pg == 0x50:
            self.hw_rev = p[3]
            self.manufacturer = _u16(p, 4)
            self.model = _u16(p, 6)
            return True
        if pg == 0x51:
            self.sw_rev = p[3] if p[2] == 0xFF else p[3] * 100 + p[2]
            self.serial = p[4] | (p[5] << 8) | (p[6] << 16) | (p[7] << 24)
            return True
        if pg == 0x52:
            op = p[3] | (p[4] << 8) | (p[5] << 16)
            if p[2] == 0xFF or (p[2] & 0x0F) <= 1:
                self.battery(p[6], p[7], op)
            else:
                self._cells(p[2] >> 4, p[6], p[7], op)
            return True
        return False

    def _cells(self, ident, frac, desc, op):
        """A sensor with more than one battery (both pedals of a power meter)
        sends page 0x52 for each in turn: the worst one is the sensor's (the
        lowest voltage among equal statuses), so a low one does not come and
        go with the page."""
        c = self._batts
        if c is None:
            c = self._batts = {}
        coarse = desc & 0x0F
        c[ident] = (None if coarse == 0x0F else coarse + frac / 256.0, (desc >> 4) & 0x07,
                    op * (2 if desc & 0x80 else 16))
        worst = None
        for k in c:
            b = c[k]
            if worst is None or BATT_RANK[b[1]] > BATT_RANK[worst[1]] or \
                    (BATT_RANK[b[1]] == BATT_RANK[worst[1]] and b[0] is not None and
                     (worst[0] is None or b[0] < worst[0])):
                worst = b
        self.batt_v, self.batt_status, self.op_time_s = worst

    def battery(self, frac, desc, op_time=None):
        coarse = desc & 0x0F
        self.batt_v = None if coarse == 0x0F else coarse + frac / 256.0
        self.batt_status = (desc >> 4) & 0x07
        if op_time is not None:
            self.op_time_s = op_time * (2 if desc & 0x80 else 16)

    def batt_text(self):
        if self.batt_status is None:
            return "--"
        return BATT_STATUS[self.batt_status]

    def data(self, p, now):
        pass

    def tick(self, now, tx):
        pass


class HeartRate(Decoder):
    """Device type 120. Every page: [4..5] beat time (1/1024 s), [6] beat count,
    [7] computed HR. Bit 7 of byte 0 toggles every 4 pages on paged sensors;
    legacy sensors never toggle and bytes 0..3 carry nothing then."""

    kind = "hr"
    bat_channel = "bat_hr"
    paged_common = False

    def __init__(self, out, wheel_m=2.105):
        Decoder.__init__(self, out, wheel_m)
        self.paged = False
        self.hr = None
        self.rr_ms = None
        self._toggle = None
        self._cnt = None
        self._bt = 0

    def data(self, p, now):
        t = p[0] & 0x80
        if self._toggle is None:
            self._toggle = t
        elif t != self._toggle:
            self.paged = True
            self._toggle = t
        bt = _u16(p, 4)
        cnt = p[6]
        hr = p[7]
        if hr:
            self.hr = hr
            self.out("hr", hr, PRIO_HR)
        pg = p[0] & 0x7F
        if self._cnt is not None:
            dc = (cnt - self._cnt) & 0xFF
            if dc:
                rr = None
                if self.paged and pg == 4:
                    rr = ((bt - _u16(p, 2)) & 0xFFFF) * 1000 // 1024
                elif dc == 1:
                    rr = ((bt - self._bt) & 0xFFFF) * 1000 // 1024
                if rr is not None and 200 <= rr <= 3000:
                    self.rr_ms = rr
                    self.out("rr", rr, 0)
        self._cnt = cnt
        self._bt = bt
        if not self.paged:
            return
        if pg == 2:
            self.manufacturer = p[1]
            self.serial = _u16(p, 2)
        elif pg == 3:
            self.hw_rev = p[1]
            self.sw_rev = p[2]
            self.model = p[3]
        elif pg == 7:
            if p[1] <= 100:
                self.batt_pct = p[1]
                self.out("bat_hr", p[1], 0)
            self.battery(p[2], p[3])


class EventRate:
    """Cumulative (event time 1/1024 s, revolutions) pair -> revolutions per second."""

    def __init__(self, tick_hz=1024):
        self.valid = False
        self.t = 0
        self.r = 0
        self.last_change = 0
        self.rate = None
        self.hz = tick_hz
        self.wrap_ms = 65536 * 1000 // tick_hz - 2000   # event-time wrap, with margin

    def reset(self):
        self.valid = False
        self.rate = None

    def update(self, t, r, now):
        """(rate or None, revolution delta).

        A page without a new event repeats the last rate (keeps the value
        fresh between events); after STALE_MS without one the rate is 0.0.
        """
        if not self.valid:
            self.valid = True
            self.t = t
            self.r = r
            self.last_change = now
            return None, 0
        dt = (t - self.t) & 0xFFFF
        dr = (r - self.r) & 0xFFFF
        self.t = t
        self.r = r
        if dt:
            stale = ticks_diff(now, self.last_change) > self.wrap_ms
            self.last_change = now
            if stale:
                # the previous event is older than the event-time wrap (a
                # wheel creeping at walking pace): dt wrapped, so a rate from
                # it would be far too high (27 m/s seen in a replay); count
                # the revolutions and start again from this event
                self.rate = 0.0
                return self.rate, dr
            self.rate = dr * self.hz / dt
            return self.rate, dr
        if ticks_diff(now, self.last_change) > STALE_MS:
            self.rate = 0.0
        return self.rate, 0


class SpeedCadence(Decoder):
    """Device types 121 (combined: cadence [0..3], speed [4..7], no page byte),
    122 (cadence) and 123 (speed): [4..5] event time, [6..7] revolutions."""

    bat_channel = None

    def __init__(self, out, wheel_m=2.105, dev_type=SPD_CAD):
        Decoder.__init__(self, out, wheel_m)
        self.dev_type = dev_type
        self.kind = {SPD_CAD: "speed_cadence", CADENCE: "cadence", SPEED: "speed"}[dev_type]
        self.bat_channel = {SPD_CAD: "bat_speed", CADENCE: "bat_cadence", SPEED: "bat_speed"}[dev_type]
        self.paged_common = False
        self.cad = EventRate()
        self.spd = EventRate()
        self.cadence = None
        self.speed = None
        self.revs = 0
        self._toggle = None
        self.paged = False

    def data(self, p, now):
        dt = self.dev_type
        if dt == SPD_CAD:
            self._cadence(_u16(p, 0), _u16(p, 2), now)
            self._speed(_u16(p, 4), _u16(p, 6), now)
            return
        t = p[0] & 0x80
        if self._toggle is None:
            self._toggle = t
        elif t != self._toggle:
            self.paged = True
            self._toggle = t
        if dt == CADENCE:
            self._cadence(_u16(p, 4), _u16(p, 6), now)
        else:
            self._speed(_u16(p, 4), _u16(p, 6), now)
        if self.paged:
            pg = p[0] & 0x7F
            if pg == 2:
                self.manufacturer = p[1]
                self.serial = _u16(p, 2)
            elif pg == 3:
                self.hw_rev = p[1]
                self.sw_rev = p[2]
                self.model = p[3]
            elif pg == 4:
                self.battery(p[2], p[3])

    def _cadence(self, t, r, now):
        rate, _ = self.cad.update(t, r, now)
        if rate is None:
            return
        rpm = rate * 60.0
        if rpm > 250:
            return
        self.cadence = rpm
        self.out("cadence", rpm, PRIO_SENSOR)

    def _speed(self, t, r, now):
        rate, dr = self.spd.update(t, r, now)
        if dr and dr < 1000:
            self.revs += dr
            self.out("wheel_revs_delta", dr, PRIO_SENSOR)
        if rate is None:
            return
        v = rate * self.wheel_m
        if v > 40:
            return
        self.speed = v
        self.out("wheel_speed", v, PRIO_SENSOR)


class BikePower(Decoder):
    """Device type 11.

    0x10 standard power: [1] event count, [2] pedal power (bit 7 = right
         pedal, bits 0..6 %), [3] cadence (0xFF none), [4..5] accumulated
         power (W), [6..7] instantaneous power (W). Power = delta accumulated /
         delta events (survives dropped pages).
    0x11 wheel torque / 0x12 crank torque: [1] event count, [2] ticks,
         [3] cadence (0xFF none), [4..5] accumulated period (1/2048 s), [6..7]
         accumulated torque (1/32 Nm). Power = 128 pi * dTorque / dPeriod.
         The cadence byte is published when it is not 0xFF (review finding
         22d); a crank-torque page without one gives the cadence from the
         event period. Either goes to 0 after 3 s without a new event.
    0x13 torque effectiveness / pedal smoothness: [2] left TE, [3] right TE,
         [4] left PS (or combined when [5] == 0xFE), [5] right PS; 1/2 %,
         0xFF = invalid.
    """

    kind = "power"
    bat_channel = "bat_power"

    def __init__(self, out, wheel_m=2.105):
        Decoder.__init__(self, out, wheel_m)
        self.power = None
        self.cadence = None
        self.balance = None
        self.te = None        # (left, right) %, None = invalid
        self.ps = None        # (left, right) or (combined, None)
        self._std = None      # (event, accumulated power, ms of last event change)
        self._ct = None       # crank torque (event, period, torque, ms)
        self._wt = None       # wheel torque (event, ticks, period, torque, ms)

    def data(self, p, now):
        pg = p[0]
        if pg == 0x10:
            self._standard(p, now)
        elif pg == 0x12:
            self._crank(p, now)
        elif pg == 0x11:
            self._wheel(p, now)
        elif pg == 0x13:
            self._te_ps(p)
        elif pg == 0x01:
            self._calibration(p, now)    # AXS/Quarq agent: calibration responses

    # ---- calibration (AXS/Quarq agent, 2026-12-28) -------------------------
    # Page 0x01, ANT+ bike power profile (public spec via quarqd /
    # GoldenCheetah / Nordic SDK; untested on a real meter):
    #   request  01 AA FF FF FF FF FF FF          manual zero
    #            01 AB <0|1> FF FF FF FF FF       auto zero off / on
    #   response 01 AC <az> FF FF FF <cal LE16>   success, cal = offset (int16)
    #            01 AF <az> FF FF FF <cal LE16>   failed
    #            01 12 <cfg> <raw int16> <offset int16> FF
    #                                              auto-zero support: cfg bit 0
    #                                              supported, bit 1 on
    #   <az>: 0 auto zero off, 1 on, 0xFF not supported
    # Results go to on_event("calibration", (ok, offset, auto_zero)) and
    # on_event("auto_zero", (supported, on)) when the manager set on_event.

    on_event = None
    cal_offset = None       # last offset reported (1/32 Nm for Quarq)
    cal_ok = None           # True / False after a response, None before
    cal_ms = None
    auto_zero = None        # None unknown, False off, True on
    auto_zero_supported = None

    def _calibration(self, p, now):
        cid = p[1]
        if cid == 0xAC or cid == 0xAF:
            raw = p[6] | (p[7] << 8)
            self.cal_offset = raw - 0x10000 if raw & 0x8000 else raw
            self.cal_ok = cid == 0xAC
            self.cal_ms = now
            if p[2] in (0, 1):
                self.auto_zero = p[2] == 1
                self.auto_zero_supported = True
            elif p[2] == 0xFF:
                self.auto_zero_supported = False
            if self.on_event is not None:
                self.on_event("calibration", (self.cal_ok, self.cal_offset, self.auto_zero))
        elif cid == 0x12:
            self.auto_zero_supported = bool(p[2] & 1)
            self.auto_zero = bool(p[2] & 2) if self.auto_zero_supported else None
            if self.on_event is not None:
                self.on_event("auto_zero", (self.auto_zero_supported, self.auto_zero))

    @staticmethod
    def zero_request():
        return b"\x01\xaa\xff\xff\xff\xff\xff\xff"

    @staticmethod
    def auto_zero_request(on):
        return bytes((0x01, 0xAB, 1 if on else 0, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF))

    # ---- end of the AXS/Quarq calibration block ----------------------------

    def _standard(self, p, now):
        evt = p[1]
        acc = _u16(p, 4)
        inst = _u16(p, 6)
        if p[3] != 0xFF:
            self.cadence = p[3]
            self.out("cadence", p[3], PRIO_FROM_POWER)
        if p[2] != 0xFF and p[2] & 0x80:
            self.balance = p[2] & 0x7F
            self.out("balance", self.balance, 0)
        st = self._std
        if st is None:
            self._std = (evt, acc, now)
            self._set_power(inst, PRIO_POWER_STD)
            return
        de = (evt - st[0]) & 0xFF
        if de:
            dp = (acc - st[1]) & 0xFFFF
            self._std = (evt, acc, now)
            self._set_power(int(dp / de + 0.5), PRIO_POWER_STD)
        elif ticks_diff(now, st[2]) > STALE_MS:
            self._set_power(0, PRIO_POWER_STD)
        elif self.power is not None:
            self._set_power(self.power, PRIO_POWER_STD)    # hold between events

    def _set_power(self, w, prio):
        if w > 3000:
            return
        self.power = w
        self.out("power", w, prio)

    def _crank(self, p, now):
        evt = p[1]
        cad = p[3]
        period = _u16(p, 4)
        torque = _u16(p, 6)
        st = self._ct
        if st is None:
            self._ct = (evt, period, torque, now)
            self._cad_byte(cad)
            return
        de = (evt - st[0]) & 0xFF
        if not de:
            if ticks_diff(now, st[3]) > STALE_MS:
                self._set_power(0, PRIO_POWER_CT)
                self.out("cadence", 0, PRIO_FROM_POWER)
            else:
                if self.power is not None:
                    self._set_power(self.power, PRIO_POWER_CT)
                self._cad_byte(cad)
            return
        dper = (period - st[1]) & 0xFFFF
        dtq = (torque - st[2]) & 0xFFFF
        self._ct = (evt, period, torque, now)
        self._cad_byte(cad)
        if not dper:
            return
        rpm = 60.0 * de * 2048 / dper
        if cad == 0xFF and rpm <= 250:
            self.cadence = rpm
            self.out("cadence", rpm, PRIO_FROM_POWER)
        self._set_power(int(128 * 3.14159265 * dtq / dper + 0.5), PRIO_POWER_CT)

    def _cad_byte(self, cad):
        """The cadence byte of a torque page (0x11, 0x12), when it has one."""
        if cad != 0xFF:
            self.cadence = cad
            self.out("cadence", cad, PRIO_FROM_POWER)

    def _wheel(self, p, now):
        evt = p[1]
        ticks = p[2]
        period = _u16(p, 4)
        torque = _u16(p, 6)
        st = self._wt
        if st is None:
            self._wt = (evt, ticks, period, torque, now)
            self._cad_byte(p[3])
            return
        de = (evt - st[0]) & 0xFF
        if not de:
            if ticks_diff(now, st[4]) > STALE_MS:
                self._set_power(0, PRIO_POWER_WT)
                self.out("wheel_speed", 0.0, PRIO_FROM_POWER)
                if p[3] != 0xFF:
                    self.out("cadence", 0, PRIO_FROM_POWER)
            else:
                self._cad_byte(p[3])
            return
        self._cad_byte(p[3])
        dticks = (ticks - st[1]) & 0xFF
        dper = (period - st[2]) & 0xFFFF
        dtq = (torque - st[3]) & 0xFFFF
        self._wt = (evt, ticks, period, torque, now)
        if dticks:
            self.out("wheel_revs_delta", dticks, PRIO_FROM_POWER)
        if not dper:
            return
        self._set_power(int(128 * 3.14159265 * dtq / dper + 0.5), PRIO_POWER_WT)
        v = self.wheel_m * de * 2048 / dper
        if v <= 40:
            self.out("wheel_speed", v, PRIO_FROM_POWER)

    def _te_ps(self, p):
        def half(b):
            return None if b == 0xFF else b / 2.0
        lte = half(p[2])
        rte = half(p[3])
        self.te = (lte, rte)
        if p[5] == 0xFE:
            self.ps = (half(p[4]), None)
        else:
            self.ps = (half(p[4]), half(p[5]))
        te = _mean(lte, rte)
        if te is not None:
            self.out("torque_eff", te, 0)
        if lte is not None:
            self.out("torque_eff_l", lte, 0)
        if rte is not None:
            self.out("torque_eff_r", rte, 0)
        ps = _mean(self.ps[0], self.ps[1])
        if ps is not None:
            self.out("pedal_smooth", ps, 0)
        if self.ps[1] is not None:
            self.out("pedal_smooth_l", self.ps[0], 0)
            self.out("pedal_smooth_r", self.ps[1], 0)


def _mean(a, b):
    if a is None:
        return b
    if b is None:
        return a
    return (a + b) / 2.0


class Shifting(Decoder):
    """Device type 34 (ANT+ shifting: SRAM AXS/eTap, Magene QED, Shimano).

    Page 1: [3] bits 0..4 rear gear, 5..7 front gear (0-based, all ones =
    invalid), [4] totals in the same layout. A gear counts only when its total
    is non-zero and not below the index (as the vendor validates it).
    Page 0x52: batteries per component, kept apart by identifier; the worst
    one is shown. Ported from c606-oss shifting.c.
    """

    kind = "shifting"
    bat_channel = "bat_shift"
    paged_common = False      # page numbers above 0x7F are used; no toggle mask

    def __init__(self, out, wheel_m=2.105):
        Decoder.__init__(self, out, wheel_m)
        self.front = 0
        self.rear = 0
        self.front_total = 0
        self.rear_total = 0
        self.valid = False
        self.shifts = 0
        self.on_change = None   # cb(front, rear, front_changed, rear_changed)
        self._batt = {}          # identifier -> (volts or None, status)
        self.di2 = False

    def data(self, p, now):
        pg = p[0]
        if pg == 0x01:
            self._status(p)
        elif pg == 0x52:
            self._battery(p)
        elif pg == 0x50 or pg == 0x51:
            self.common(p)

    def _status(self, p):
        rear = p[3] & 0x1F
        front = p[3] >> 5
        rt = p[4] & 0x1F
        ft = p[4] >> 5
        rv = rear != 0x1F and rt and rt >= rear
        fv = front != 0x07 and ft and ft >= front
        if rv:
            self.rear_total = rt
        if fv:
            self.front_total = ft
        self.update_gears(front + 1 if fv else 0, rear + 1 if rv else 0)

    def update_gears(self, front, rear):
        """1-based gears, 0 = that end unknown."""
        first = not self.valid
        rc = False
        fc = False
        if rear:
            rc = self.rear != rear
            self.rear = rear
        if front:
            fc = self.front != front
            self.front = front
        if not rear and not front:
            return
        self.valid = True
        self.out("gears", (front, rear, 0, 0), 0)
        if self.front_total or self.rear_total:
            self.out("gear_counts", (self.front_total, self.rear_total), 0)
        if rc or fc:
            if not first:
                self.shifts += 1
            if self.on_change is not None:
                self.on_change(front, rear, fc, rc)

    def _battery(self, p):
        ident = p[2] >> 4
        coarse = p[7] & 0x0F
        status = (p[7] >> 4) & 0x07
        v = None if coarse == 0x0F else coarse + p[6] / 256.0
        self._batt[ident] = (v, status)
        min_v = None
        worst = 0
        for k in self._batt:
            bv, bs = self._batt[k]
            if bv is not None and (min_v is None or bv < min_v):
                min_v = bv
            if 1 <= bs <= 5 and bs > worst:
                worst = bs
        self.batt_v = min_v
        self.batt_status = worst if worst else None
        if min_v is not None:
            self.out("bat_shift_v", min_v, 0)


DI2_REQUEST = b"\x80\x08\xff\x00\xff\xff\xff\xff"
DI2_REQ_PERIOD_MS = const(10000)


class Di2(Shifting):
    """Device type 128 (Shimano D-Fly private pages; ported from shifting.c).

    Page 0: [2] front, [3] rear (1-based, 0 unknown), [4] battery %.
    Page 0x11: [2] front gear count, [3] rear gear count; sent only after the
    request page 80 08 FF 00 FF FF FF FF, repeated every ~10 s until known.
    """

    kind = "di2"

    def __init__(self, out, wheel_m=2.105):
        Shifting.__init__(self, out, wheel_m)
        self.di2 = True
        self._req_ms = None
        self._last_ms = None

    def data(self, p, now):
        self._last_ms = now
        pg = p[0]
        if pg == 0x00:
            front = p[2] if p[2] <= 3 else 0
            rear = p[3] if p[3] <= 13 else 0
            if p[4] and p[4] <= 100:
                self.batt_pct = p[4]
                self.out("bat_shift", p[4], 0)
            self.update_gears(front, rear)
        elif pg == 0x11:
            if p[2] and p[2] <= 3:
                self.front_total = p[2]
            if p[3] and p[3] <= 13:
                self.rear_total = p[3]
            if self.front_total or self.rear_total:
                self.out("gear_counts", (self.front_total, self.rear_total), 0)
        elif pg == 0x50 or pg == 0x51:
            self.common(p)

    def tick(self, now, tx):
        """tx(page) sends an 8-byte page to the sensor; called about once a second."""
        if self._last_ms is None or ticks_diff(now, self._last_ms) > 10000:
            return
        if self.front_total and self.rear_total:
            return
        if self._req_ms is not None and ticks_diff(now, self._req_ms) < DI2_REQ_PERIOD_MS:
            return
        self._req_ms = now
        tx(DI2_REQUEST)


RADAR_RANGE_M = 3.125     # per range step (6 bits)
RADAR_SPEED_MPS = 3.04    # per closing speed step (4 bits)
RADAR_HALF_MS = const(3000)   # a page half (four targets) not heard for this long is dropped


class Radar(Decoder):
    """Device type 40, ANT+ bike radar. UNTESTED byte layout (public profile
    descriptions, not checked against a real radar):

    pages 0x30 (targets 1..4) and 0x31 (targets 5..8):
      [1] threat level, 2 bits per target (0 none, 1 approaching, 2 fast)
      [2] threat side, 2 bits per target (0 behind, 1 right, 2 left)
      [3..5] range, 6 bits per target, 3.125 m steps (24 bits LE)
      [6..7] closing speed, 4 bits per target, 3.04 m/s steps (16 bits LE)
    Telemetry: radar (vehicles with a threat), radar_range / radar_speed (the
    nearest one; cleared with the last vehicle), radar_targets (tuple of
    (range m, speed m/s, threat, side), nearest first).

    Each page carries four of the eight targets and the list is built from
    both. The four of a page not heard for RADAR_HALF_MS (the staleness
    timeout of the radar channels) are dropped before the list is built, so
    a page for one half never brings back vehicles the other half reported
    before a gap (decision 261230-115800-123).
    """

    kind = "radar"
    bat_channel = "bat_radar"

    def __init__(self, out, wheel_m=2.105):
        Decoder.__init__(self, out, wheel_m)
        self.threat = bytearray(8)
        self.side = bytearray(8)
        self.range_m = [0.0] * 8
        self.speed = [0.0] * 8
        self.targets = ()
        self._half_ms = [None, None]      # when page 0x30 / 0x31 was last heard

    def data(self, p, now):
        pg = p[0]
        if pg != 0x30 and pg != 0x31:
            return
        base = 0 if pg == 0x30 else 4
        self._half_ms[base >> 2] = now
        other = 1 - (base >> 2)
        t = self._half_ms[other]
        if t is not None and ticks_diff(now, t) >= RADAR_HALF_MS:
            self._half_ms[other] = None
            for k in range(4 - base, 8 - base):
                self.threat[k] = 0
        thr = p[1]
        sd = p[2]
        rng = p[3] | (p[4] << 8) | (p[5] << 16)
        spd = p[6] | (p[7] << 8)
        for i in range(4):
            k = base + i
            self.threat[k] = (thr >> (2 * i)) & 3
            self.side[k] = (sd >> (2 * i)) & 3
            self.range_m[k] = ((rng >> (6 * i)) & 0x3F) * RADAR_RANGE_M
            self.speed[k] = ((spd >> (4 * i)) & 0x0F) * RADAR_SPEED_MPS
        self.publish()

    def publish(self):
        lst = []
        for k in range(8):
            if self.threat[k]:
                lst.append((self.range_m[k], self.speed[k], self.threat[k], self.side[k]))
        lst.sort()
        self.targets = tuple(lst)
        self.out("radar", len(lst), 0)
        self.out("radar_targets", self.targets, 0)
        if lst:
            self.out("radar_range", lst[0][0], 0)
            self.out("radar_speed", lst[0][1], 0)
        else:
            self.out("radar_range", None, 0)
            self.out("radar_speed", None, 0)


LEV_KMH10 = 1.0 / 36.0          # m/s per 0.1 km/h
LEV_REQ_PAGE5 = b"\x46\xff\xff\xff\xff\x04\x05\x01"   # common page 70: send page 5, 4 times
LEV_REQ_PERIOD_MS = const(30000)
LEV_REQ_TRIES = const(3)
LEV_TEMP = ("--", "cold", "cool", "warm", "warm", "hot", "--", "--")
LEV_ERRORS = ("None", "Battery error", "Drive train error", "Battery end of life", "Overheating")
# assist levels a bike with N modes uses (profile table 6-1): the level
# numbers are not 1..N
LEV_LEVELS = ((), (7,), (3, 7), (2, 4, 7), (1, 3, 5, 7), (1, 2, 3, 5, 7), (1, 2, 3, 4, 5, 7),
              (1, 2, 3, 4, 5, 6, 7))


def lev_mode(level, modes):
    """(index 1..modes, modes) of an assist level on a bike with `modes`
    assist modes, (0, modes) for off; None when the level is not one the
    table gives for that count (the bike numbers its modes its own way)."""
    if not modes or modes >= len(LEV_LEVELS):
        return None
    if level == 0:
        return (0, modes)
    lv = LEV_LEVELS[modes]
    for i in range(len(lv)):
        if lv[i] == level:
            return (i + 1, modes)
    return None


class LightEV(Decoder):
    """Device type 20, ANT+ light electric vehicle (an e-bike's system).

    Layouts from "ANT+ Device Profile - Light Electric Vehicle", D00001390
    Rev 1.1 (tables 5-2 to 5-13 and 6-1), cross-checked against two open
    implementations that agree with it on every field read here: the
    Connect IQ decoder EBikeSensor.mc of maca88/E-Bike-Edge-MultiField and
    the encoder of OpenSourceEBike/TSDZ2_wireless (firmware/ant_lev). The
    code is ours. UNTESTED ON HARDWARE, every field: no e-bike has been
    heard by this firmware, and the stock nRF application may not open
    device type 20 at all (docs/design/ebike.md, "The radio").

    The bike sends pages 1, 2 (or 34) and 3 once a second each, a fourth
    slot with page 4, 5 or a common page. All values little-endian:

    every page [6], [7] bits 0..3   speed, 12 bits, 0.1 km/h ([7] bits 4..7
                                    reserved: masked)
    page 1  [1] temperature state: bits 0..2 battery, 4..6 motor (0 unknown,
                1 cold .. 5 hot), bit 3 / bit 7 battery / motor overheat alert
            [2] travel mode: bits 3..5 assist level 0..7 (0 off), bits 0..2
                regenerative level
            [3] system state: bit 4 throttle, 3 light, 2 high beam, 1 left,
                0 right turn signal
            [4] gear state: bit 7 gears exist, 6 manual, 2..5 rear 1..15,
                0..1 front 1..3
            [5] error: 0 none, 1 battery, 2 drive train, 3 battery end of
                life, 4 overheating, 16.. the maker's own
    page 2  [1..3] odometer, 0.01 km; [4], [5] bits 0..3 remaining range,
            km, 0 unknown
    page 34 [1..3] odometer; [4], [5] bits 0..3 consumption, 0.1 Wh/km,
            0 unknown
    page 3  [1] bits 0..6 battery state of charge %, bit 7 battery empty
            warning; [2] [3] [4] as page 1; [5] assist share %, motor power
            of motor plus rider power, 0xFF unknown
    page 4  [2], [3] bits 0..3 charge cycles (0 unknown); [3] bits 4..7,
            [4] consumption 0.1 Wh/km; [5] battery voltage, 0.25 V (0
            unknown); [6..7] distance on this charge, 0.1 km (0 unknown)
    page 5  [2] bits 3..5 assist modes, 0..2 regenerative modes; [3], [4]
            bits 0..3 wheel circumference mm (0 unknown)
    Page 5 is sent on request only by the profile's rules: it is asked for
    with common page 70, LEV_REQ_TRIES times at most (the stock nRF may not
    transmit: docs/hardware/c706.md).

    Telemetry: ebike_battery (%), ebike_assist (level 0..7), ebike_mode
    ((level, index of the mode or 0, modes or 0)), ebike_assist_pct (%), ebike_range (m),
    ebike_speed (m/s), ebike_odo (m, int). The bike's speed is also put as
    `wheel_speed` with PRIO_LEV once this bike has reported a speed above
    zero: a bike that never fills the field must not read as a standing
    wheel, which would pause the ride against GNSS.
    """

    kind = "ebike"
    bat_channel = "ebike_battery"

    def __init__(self, out, wheel_m=2.105):
        Decoder.__init__(self, out, wheel_m)
        self.speed = None           # m/s
        self.soc = None             # %
        self.empty = False          # the bike's battery-empty warning
        self.assist = None          # level 0..7
        self.regen = None
        self.assist_pct = None      # motor share of the total power, %
        self.modes = 0              # assist modes the bike has (page 5), 0 unknown
        self.regen_modes = 0
        self.range_km = None
        self.odo_m = None
        self.wh_km = None
        self.volts = None
        self.cycles = None
        self.charge_km = None
        self.wheel_mm = None
        self.error = 0
        self.system = 0
        self.gear = 0
        self.temp = 0
        self.on_event = None        # cb(kind, data): "ebike_error" (code)
        self._moved = False         # the bike has reported a speed above 0
        self._req_ms = None
        self._reqs = 0
        self._page5 = False
        self._mt = None             # the last `ebike_mode` tuple

    def data(self, p, now):
        pg = p[0]
        if pg == 1:
            self.temp = p[1]
            self._state(p)
            if p[5] != self.error:
                self.error = p[5]
                if self.on_event is not None:
                    self.on_event("ebike_error", p[5])
            self._speed(p)
        elif pg == 2 or pg == 34:
            self.odo_m = (p[1] | (p[2] << 8) | (p[3] << 16)) * 10
            self.out("ebike_odo", self.odo_m, 0)
            v = p[4] | ((p[5] & 0x0F) << 8)
            if pg == 2:
                if v:
                    self.range_km = v
                    self.out("ebike_range", v * 1000, 0)
            elif v:
                self.wh_km = v / 10.0
            self._speed(p)
        elif pg == 3:
            soc = p[1] & 0x7F
            if soc <= 100:
                self.soc = soc
                self.batt_pct = soc
                self.out("ebike_battery", soc, 0)
            self.empty = bool(p[1] & 0x80)
            self._state(p)
            if p[5] <= 100:
                self.assist_pct = p[5]
                self.out("ebike_assist_pct", p[5], 0)
            self._speed(p)
        elif pg == 4:
            v = p[2] | ((p[3] & 0x0F) << 8)
            self.cycles = v or None
            v = ((p[3] & 0xF0) << 4) | p[4]
            if v:
                self.wh_km = v / 10.0
            self.volts = p[5] * 0.25 if p[5] else None
            v = _u16(p, 6)
            self.charge_km = v / 10.0 if v else None
        elif pg == 5:
            self._page5 = True
            self.modes = (p[2] >> 3) & 7
            self.regen_modes = p[2] & 7
            v = p[3] | ((p[4] & 0x0F) << 8)
            self.wheel_mm = v or None
            if self.assist is not None:
                self.out("ebike_mode", self._mode(), 0)

    def _state(self, p):
        self.assist = (p[2] >> 3) & 7
        self.regen = p[2] & 7
        self.system = p[3]
        self.gear = p[4]
        self.out("ebike_assist", self.assist, 0)
        self.out("ebike_mode", self._mode(), 0)

    def _mode(self):
        """(level, index 1..modes or 0, modes or 0) for the `ebike_mode` channel."""
        t = self._mt
        if t is None or t[0] != self.assist or t[2] != self.modes:
            m = lev_mode(self.assist, self.modes)
            t = (self.assist, m[0] if m is not None else 0, self.modes)
            self._mt = t                # one tuple per change, not per page
        return t

    def _speed(self, p):
        v = (p[6] | ((p[7] & 0x0F) << 8)) * LEV_KMH10
        self.speed = v
        self.out("ebike_speed", v, 0)
        if v > 0:
            self._moved = True
        if self._moved:
            self.out("wheel_speed", v, PRIO_LEV)

    def tick(self, now, tx):
        """Ask for page 5 (assist modes, wheel size) until it has come, at
        most LEV_REQ_TRIES times per connection."""
        if self._page5 or self._reqs >= LEV_REQ_TRIES:
            return
        if self._req_ms is not None and ticks_diff(now, self._req_ms) < LEV_REQ_PERIOD_MS:
            return
        self._req_ms = now
        self._reqs += 1
        tx(LEV_REQ_PAGE5)

    def error_text(self):
        e = self.error
        if e < len(LEV_ERRORS):
            return LEV_ERRORS[e]
        return "Error %d" % e

    def mode_text(self):
        """"Off", "2/3" (the second of three assist modes) or the level."""
        if self.assist is None:
            return None
        return mode_text(self.assist, self.modes)


def mode_text(level, modes):
    if level == 0:
        return "Off"
    m = lev_mode(level, modes)
    if m is None:
        return "%d" % level
    return "%d/%d" % m


class Light(Decoder):
    """Device type 35: recognised; only the common pages are decoded."""

    kind = "light"
    bat_channel = "bat_light"


class Trainer(Decoder):
    """Device type 17, ANT+ fitness equipment (FE-C): a smart trainer. Pages
    from the public descriptions of the FE-C profile; UNTESTED against a real
    trainer, and the stock nRF may not open the type.

    0x10 general FE data: [1] equipment type, [2] elapsed time (1/4 s),
         [3] distance (m, wraps at 256), [4..5] speed (1/1000 m/s, 0xFFFF
         none), [6] heart rate (0xFF none), [7] bits 0..1 heart rate source
         (0 none, 1 ANT+ monitor, 2 EM 5 kHz, 3 hand contact), bit 2 distance
         kept, bit 3 virtual speed, bits 4..6 FE state
    0x19 trainer data: [1] event count, [2] cadence (0xFF none), [3..4]
         accumulated power (W), [5], [6] bits 0..3 instantaneous power
         (12 bits, 0xFFF none), [6] bits 4..7 trainer status, [7] flags and
         FE state

    Telemetry, under decision 261230-182300-163's kinds: `wheel_speed` and
    `cadence` at PRIO_TRAINER_SPD (a dedicated sensor's win), `power` and
    `hr` at PRIO_TRAINER (a power meter's and a heart-rate sensor's win).
    Power is the accumulated power over the events, as page 0x10 of a power
    meter, and 0 after 3 s without a new event. The ride's distance follows
    the speed (no revolution count), as for an e-bike's speed.
    """

    kind = "trainer"

    def __init__(self, out, wheel_m=2.105):
        Decoder.__init__(self, out, wheel_m)
        self.speed = None           # m/s
        self.virtual = False        # the speed is the trainer's virtual speed
        self.hr = None
        self.hr_source = 0
        self.cadence = None
        self.power = None
        self.state = None           # FE state 0..7
        self._ev = None             # (event, accumulated power, ms of the last new event)

    def data(self, p, now):
        pg = p[0]
        if pg == 0x10:
            self.state = (p[7] >> 4) & 0x07
            self.virtual = bool(p[7] & 0x08)
            v = _u16(p, 4)
            if v != 0xFFFF:
                v = v / 1000.0
                if v <= 40:
                    self.speed = v
                    self.out("wheel_speed", v, PRIO_TRAINER_SPD)
            src = p[7] & 0x03
            if src and p[6] and p[6] != 0xFF:
                self.hr = p[6]
                self.hr_source = src
                self.out("hr", p[6], PRIO_TRAINER)
        elif pg == 0x19:
            self.state = (p[7] >> 4) & 0x07
            if p[2] != 0xFF:
                self.cadence = p[2]
                self.out("cadence", p[2], PRIO_TRAINER_SPD)
            evt = p[1]
            acc = _u16(p, 3)
            inst = p[5] | ((p[6] & 0x0F) << 8)
            st = self._ev
            if st is None:
                self._ev = (evt, acc, now)
                if inst != 0xFFF:
                    self._power(inst)
                return
            de = (evt - st[0]) & 0xFF
            if de:
                self._ev = (evt, acc, now)
                self._power(int(((acc - st[1]) & 0xFFFF) / de + 0.5))
            elif ticks_diff(now, st[2]) > STALE_MS:
                self._power(0)
            elif self.power is not None:
                self._power(self.power)

    def _power(self, w):
        if w > 3000:
            return
        self.power = w
        self.out("power", w, PRIO_TRAINER)


def make_decoder(dev_type, out, wheel_m=2.105):
    if dev_type == HR:
        return HeartRate(out, wheel_m)
    if dev_type in (SPD_CAD, CADENCE, SPEED):
        return SpeedCadence(out, wheel_m, dev_type)
    if dev_type == POWER:
        return BikePower(out, wheel_m)
    if dev_type == SHIFTING:
        # AXS/Quarq agent: the Rev 2 pages (events = AXS buttons, batteries
        # per component) live in c706.devices.axs, a Shifting subclass
        from c706.devices.axs import AxsShifting
        return AxsShifting(out, wheel_m)
    if dev_type == DI2:
        return Di2(out, wheel_m)
    if dev_type == RADAR:
        return Radar(out, wheel_m)
    if dev_type == LIGHT:
        return Light(out, wheel_m)
    if dev_type == FE:
        return Trainer(out, wheel_m)
    if dev_type == LEV:
        return LightEV(out, wheel_m)
    return None
