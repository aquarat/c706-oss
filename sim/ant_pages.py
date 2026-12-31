# SPDX-License-Identifier: GPL-3.0-or-later
"""Emulated ANT+ sensors: each one turns the rider state into the 8-byte data
pages the real sensor broadcasts, following the ANT+ device profiles, so the
app's decoders see the same bytes as from real hardware.

Sensors (device type, channel period):
  HeartRate        120  8070/32768 s  page 4 (+ background pages 2/3)
  Power            11   8182/32768 s  page 0x10 power-only (+ 0x50/0x51 every 121)
  SpeedCadence     121  8086/32768 s  combined page (no page number)
  Cadence          122  8102/32768 s  page 0 (+ background 1/2/3)
  Speed            123  8118/32768 s  page 0 (+ background 1/2/3)
  Radar            40   8192/32768 s  pages 0x30/0x31 radar targets (synthetic cars)

Event times are in 1/1024 s and wrap at 64 s, revolution counts wrap at 65536,
exactly as on the wire. `sample` is the dict from sim.tape.TapePlayer.sample().
"""

import math
import random

T_HR = 120
T_POWER = 11
T_SPDCAD = 121
T_CAD = 122
T_SPD = 123
T_RADAR = 40

MANUFACTURER_ID = 255      # "development" manufacturer id in ANT+ common pages


class _Revs:
    """Cumulative revolutions with the time of the last whole revolution."""

    def __init__(self):
        self.phase = 0.0          # revolutions, float
        self.count = 0            # whole revolutions (wraps at 65536 on the wire)
        self.event_t = 0.0        # seconds (sensor clock) of the last whole revolution

    def advance(self, t0, t1, rate_hz):
        if rate_hz <= 0 or t1 <= t0:
            return
        p0 = self.phase
        p1 = p0 + rate_hz * (t1 - t0)
        k = math.floor(p1)
        if k > math.floor(p0):
            # time of the last integer crossing inside [t0, t1]
            self.event_t = t0 + (k - p0) / rate_hz
            self.count += int(k - math.floor(p0))
        self.phase = p1

    def wire(self):
        return int(self.event_t * 1024) & 0xFFFF, self.count & 0xFFFF


class AntSensor:
    devtype = 0
    period = 8192 / 32768.0
    field = None              # tape field that must be present for the sensor to send
    name = "sensor"

    def __init__(self, num, trans=1):
        self.num = num
        self.trans = trans
        self.msg = 0
        self.dropped = False      # set by the UI ("drop HR")
        self._t = None

    def present(self, sample):
        if self.dropped:
            return False
        if self.field is None:
            return True
        return sample.get(self.field) is not None

    def page(self, t, sample):
        dt = 0.0 if self._t is None else max(0.0, t - self._t)
        t0 = t - dt
        self._t = t
        pg = self._page(t0, t, sample)
        self.msg += 1
        return bytes(pg)

    def _page(self, t0, t1, sample):
        raise NotImplementedError

    def receive(self, page):
        """A page sent to the sensor by the head unit; returns a reply page or None."""
        return None


def _toggle(msg):
    return 0x80 if (msg // 4) & 1 else 0x00


class HeartRate(AntSensor):
    devtype = T_HR
    period = 8070 / 32768.0
    field = "hr"
    name = "HR"

    def __init__(self, num=0x3039, trans=1):
        AntSensor.__init__(self, num, trans)
        self.beats = _Revs()
        self.prev_event_t = 0.0

    def _page(self, t0, t1, s):
        bpm = s.get("hr") or 0
        last = self.beats.event_t
        before = self.beats.count
        self.beats.advance(t0, t1, bpm / 60.0)
        if self.beats.count != before:
            self.prev_event_t = last
        m = self.msg % 68
        page = 4
        if m >= 64:
            page = 2 if (self.msg // 68) % 2 == 0 else 3
        pg = bytearray(8)
        pg[0] = page | _toggle(self.msg)
        if page == 4:
            pg[1] = 0xFF
            pt = int(self.prev_event_t * 1024) & 0xFFFF
            pg[2] = pt & 0xFF
            pg[3] = pt >> 8
        elif page == 2:
            pg[1] = MANUFACTURER_ID
            pg[2] = self.num & 0xFF
            pg[3] = self.num >> 8
        else:
            pg[1] = 1      # hardware version
            pg[2] = 3      # software version
            pg[3] = 7      # model
        et, cnt = self.beats.wire()
        pg[4] = et & 0xFF
        pg[5] = et >> 8
        pg[6] = cnt & 0xFF
        pg[7] = int(round(bpm)) & 0xFF
        return pg


class Power(AntSensor):
    devtype = T_POWER
    period = 8182 / 32768.0
    field = "power"
    name = "power"

    def __init__(self, num=2001, trans=5):
        AntSensor.__init__(self, num, trans)
        self.events = 0
        self.acc = 0
        self.pending_reply = None

    def _page(self, t0, t1, s):
        if self.pending_reply is not None:
            pg = self.pending_reply
            self.pending_reply = None
            return pg
        m = self.msg % 121
        if m == 120:
            pg = bytearray(8)
            if (self.msg // 121) % 2 == 0:
                pg[0] = 0x50
                pg[1] = 0xFF
                pg[2] = 0xFF
                pg[3] = 2                       # hw revision
                pg[4] = MANUFACTURER_ID & 0xFF
                pg[5] = MANUFACTURER_ID >> 8
                pg[6] = 11                      # model number
                pg[7] = 0
            else:
                pg[0] = 0x51
                pg[1] = 0xFF
                pg[2] = 0xFF                    # sw revision supplemental: none
                pg[3] = 12                      # sw revision main
                sn = 0x0A0B0000 | self.num
                for i in range(4):
                    pg[4 + i] = (sn >> (8 * i)) & 0xFF
            return pg
        p = int(round(s.get("power") or 0))
        cad = s.get("cadence")
        if p > 0 or (cad or 0) > 0:
            self.events = (self.events + 1) & 0xFF
            self.acc = (self.acc + p) & 0xFFFF
        pg = bytearray(8)
        pg[0] = 0x10
        pg[1] = self.events
        pg[2] = 0xFF                            # pedal power not used
        pg[3] = 0xFF if cad is None else min(254, int(round(cad)))
        pg[4] = self.acc & 0xFF
        pg[5] = self.acc >> 8
        pg[6] = p & 0xFF
        pg[7] = (p >> 8) & 0xFF
        return pg

    def receive(self, page):
        # calibration request (page 0x01, 0xAA manual zero): reply success
        if len(page) == 8 and page[0] == 0x01 and page[1] == 0xAA:
            self.pending_reply = bytearray((0x01, 0xAC, 0xFF, 0xFF, 0xFF, 0xFF, 0x00, 0x00))
            return True
        return None


class SpeedCadence(AntSensor):
    devtype = T_SPDCAD
    period = 8086 / 32768.0
    field = "speed"
    name = "speed/cadence"

    def __init__(self, num=3001, trans=1, wheel_m=2.105):
        AntSensor.__init__(self, num, trans)
        self.wheel_m = wheel_m
        self.crank = _Revs()
        self.wheel = _Revs()

    def _page(self, t0, t1, s):
        self.crank.advance(t0, t1, (s.get("cadence") or 0) / 60.0)
        self.wheel.advance(t0, t1, (s.get("speed") or 0) / self.wheel_m)
        ct, cc = self.crank.wire()
        wt, wc = self.wheel.wire()
        return bytearray((ct & 0xFF, ct >> 8, cc & 0xFF, cc >> 8,
                          wt & 0xFF, wt >> 8, wc & 0xFF, wc >> 8))


class _BscSingle(AntSensor):
    """Cadence-only (122) and speed-only (123) sensors share the page layout."""

    def __init__(self, num, trans=1):
        AntSensor.__init__(self, num, trans)
        self.revs = _Revs()
        self.op_time = 0.0

    def _rate(self, s):
        raise NotImplementedError

    def _page(self, t0, t1, s):
        self.revs.advance(t0, t1, self._rate(s))
        self.op_time += t1 - t0
        m = self.msg % 68
        page = 0
        if m >= 64:
            page = 1 + (self.msg // 68) % 3
        pg = bytearray(8)
        pg[0] = page | _toggle(self.msg)
        if page == 0:
            pg[1] = pg[2] = pg[3] = 0xFF
        elif page == 1:
            ot = int(self.op_time / 2) & 0xFFFFFF
            pg[1] = ot & 0xFF
            pg[2] = (ot >> 8) & 0xFF
            pg[3] = ot >> 16
        elif page == 2:
            pg[1] = MANUFACTURER_ID
            pg[2] = self.num & 0xFF
            pg[3] = self.num >> 8
        else:
            pg[1] = 1
            pg[2] = 4
            pg[3] = 9
        et, cnt = self.revs.wire()
        pg[4] = et & 0xFF
        pg[5] = et >> 8
        pg[6] = cnt & 0xFF
        pg[7] = cnt >> 8
        return pg


class Cadence(_BscSingle):
    devtype = T_CAD
    period = 8102 / 32768.0
    field = "cadence"
    name = "cadence"

    def __init__(self, num=3101, trans=1):
        _BscSingle.__init__(self, num, trans)

    def _rate(self, s):
        return (s.get("cadence") or 0) / 60.0


class Speed(_BscSingle):
    devtype = T_SPD
    period = 8118 / 32768.0
    field = "speed"
    name = "speed"

    def __init__(self, num=3201, trans=1, wheel_m=2.105):
        _BscSingle.__init__(self, num, trans)
        self.wheel_m = wheel_m

    def _rate(self, s):
        return (s.get("speed") or 0) / self.wheel_m


# ---- radar ------------------------------------------------------------------

RADAR_RANGE_UNIT_M = 3.125
RADAR_SPEED_UNIT_MS = 3.04


class Radar(AntSensor):
    """Rear radar with synthetic cars that come up from behind and pass.

    Pages 0x30 (targets 1-4) and 0x31 (targets 5-8): byte 1 threat level
    (2 bits per target: 0 none, 1 approaching, 2 fast approaching), byte 2
    threat side (2 bits: 0 behind, 1 right, 2 left), bytes 3-5 range (6 bits
    per target, 3.125 m units), bytes 6-7 closing speed (4 bits per target,
    3.04 m/s units), all packed LSB first. The layout follows the ANT+ bike
    radar profile as published by open decoders; not checked against a real
    radar.
    """

    devtype = T_RADAR
    period = 8192 / 32768.0
    field = None
    name = "radar"

    def __init__(self, num=4001, trans=1, seed=7, mean_gap_s=45.0):
        AntSensor.__init__(self, num, trans)
        self.rnd = random.Random(seed)
        self.mean_gap_s = mean_gap_s
        self.cars = []            # [range_m, closing_ms]
        self.next_car = None

    def _update(self, t0, t1):
        dt = t1 - t0
        if self.next_car is None:
            self.next_car = t1 + self.rnd.uniform(5, self.mean_gap_s)
        if t1 >= self.next_car and len(self.cars) < 8:
            self.cars.append([150.0, self.rnd.uniform(3.0, 14.0)])
            self.next_car = t1 + self.rnd.expovariate(1.0 / self.mean_gap_s)
        for c in self.cars:
            c[0] -= c[1] * dt
        self.cars = [c for c in self.cars if c[0] > 0]
        self.cars.sort(key=lambda c: c[0])

    def _page(self, t0, t1, s):
        self._update(t0, t1)
        second = self.msg % 2 == 1
        group = self.cars[4:8] if second else self.cars[0:4]
        pg = bytearray(8)
        pg[0] = 0x31 if second else 0x30
        threat = 0
        side = 0
        rng = 0
        spd = 0
        for i, (r, v) in enumerate(group):
            level = 2 if v > 10.0 else 1
            threat |= level << (2 * i)
            rng |= (min(63, int(r / RADAR_RANGE_UNIT_M)) & 0x3F) << (6 * i)
            spd |= (min(15, int(v / RADAR_SPEED_UNIT_MS)) & 0x0F) << (4 * i)
        pg[1] = threat
        pg[2] = side
        pg[3] = rng & 0xFF
        pg[4] = (rng >> 8) & 0xFF
        pg[5] = (rng >> 16) & 0xFF
        pg[6] = spd & 0xFF
        pg[7] = spd >> 8
        return pg


# ---- SRAM AXS groupset and Quarq power meter (AXS/Quarq agent, 2026-12-28) ----

T_SHIFTING = 34
SRAM_ID = 268
QUARQ_ID = 7

# ANT+ shifting component ids (page 0x52 byte 2 high nibble)
C_FD = 1
C_RD = 2
C_LEFT = 3
C_RIGHT = 4

PRESS_KINDS = {"single": 0, "double": 1, "long": 2}


class AxsGroupset(AntSensor):
    """A 2x12 SRAM AXS road groupset as the rear derailleur broadcasts it
    (ANT+ shifting profile, device type 34, API level 1):

      page 0x01 every slot by default: gears (rear bits 0-4, front 5-7,
                0-based from the small chainring / large sprocket), totals,
                shift count;
      page 0x02 every 4th slot and the two slots after an event: event count
                and the five newest events (bits 0-3 function set, bits 4-5
                press 0 single / 1 double / 2 long), newest first;
      page 0x03 the first four slots: function sets 1..3 single + long;
      page 0x05 every 60th slot: API level 1;
      page 0x52 every 240th slot (about a minute) for the weakest battery, and
                on request (common page 70, descriptor = component id).

    Gears follow the rider: the emulator shifts towards the sprocket that
    gives the tape's cadence at the tape's speed, one sprocket per 1.2 s, and
    changes chainring with hysteresis, so climbs ride in small gears.
    `press(fs, kind)` is a controller button assigned to "ANT+ Function fs".
    The layouts follow docs/research/sram-axs-quarq.md (spec paraphrases, no
    capture of a real groupset yet)."""

    devtype = T_SHIFTING
    period = 8192 / 32768.0
    field = "speed"
    name = "AXS"

    def __init__(self, num=5001, trans=5, wheel_m=2.105, front=(35, 48),
                 rear=(33, 28, 24, 21, 19, 17, 15, 14, 13, 12, 11, 10)):
        AntSensor.__init__(self, num, trans)
        self.wheel_m = wheel_m
        self.front_teeth = tuple(front)
        self.rear_teeth = tuple(rear)
        self.front = 1                  # 0-based
        self.rear = 6
        self.shift_count = 0
        self.evt_count = 0
        self.events = []                # event bytes, newest first
        self.event_slots = 0            # slots left that must carry page 2
        self.api_level = 1
        self.last_shift_t = None
        self.batteries = {C_RD: (7.9, 2), C_FD: (7.8, 2), C_LEFT: (2.95, 3), C_RIGHT: (3.0, 2)}
        self.requests = []              # pending page-70 replies (component ids)
        self.shifts_log = []            # (t, front, rear) for tests

    # ---- rider ---------------------------------------------------------------

    def _shift(self, t, s):
        speed = s.get("speed") or 0.0
        cad = s.get("cadence")
        if speed < 1.0 or cad is None or cad < 30:
            return                      # standing or coasting: no shifting
        if self.last_shift_t is not None and t - self.last_shift_t < 1.2:
            return
        ratio = speed / (cad / 60.0) / self.wheel_m        # chainring / sprocket
        f = self.front
        if len(self.front_teeth) > 1:
            if f == 1 and ratio < 1.9:
                f = 0
            elif f == 0 and ratio > 2.9:
                f = 1
        target = self.front_teeth[f] / ratio
        best = min(range(len(self.rear_teeth)), key=lambda i: abs(self.rear_teeth[i] - target))
        r = self.rear
        if best > r:
            r += 1
        elif best < r:
            r -= 1
        if f != self.front or r != self.rear:
            self.front = f
            self.rear = r
            self.shift_count = (self.shift_count + 1) & 0xFF
            self.last_shift_t = t
            self.shifts_log.append((t, f, r))
            if len(self.shifts_log) > 500:
                del self.shifts_log[:250]

    def press(self, fs, kind="single"):
        """A controller button assigned to ANT+ Function `fs` (1..8)."""
        k = PRESS_KINDS.get(kind, kind)
        self.evt_count = (self.evt_count + 1) & 0xFF
        self.events.insert(0, (fs & 0x0F) | ((k & 0x03) << 4))
        del self.events[5:]
        self.event_slots = 2

    def receive(self, page):
        if len(page) == 8 and page[0] == 0x46 and page[6] == 0x52 and page[7] == 0x01:
            self.requests.append(page[3])
            return True
        return None

    # ---- pages ---------------------------------------------------------------

    def _battery_page(self, cid):
        v, st = self.batteries.get(cid, (None, 7))
        pg = bytearray(8)
        pg[0] = 0x52
        pg[1] = 0xFF
        pg[2] = (len(self.batteries) & 0x0F) | ((cid & 0x0F) << 4)
        ot = int(self.msg * self.period / 16) & 0xFFFFFF
        pg[3] = ot & 0xFF
        pg[4] = (ot >> 8) & 0xFF
        pg[5] = ot >> 16
        if v is None:
            pg[6] = 0xFF
            pg[7] = 0x0F | ((st & 7) << 4)
        else:
            pg[6] = int((v - int(v)) * 256) & 0xFF
            pg[7] = (int(v) & 0x0F) | ((st & 7) << 4)
        return pg

    def _page(self, t0, t1, s):
        self._shift(t1, s)
        m = self.msg
        if self.requests:
            return self._battery_page(self.requests.pop(0))
        if self.event_slots > 0 or (self.api_level and m % 4 == 3):
            if self.event_slots > 0:
                self.event_slots -= 1
            pg = bytearray(8)
            pg[0] = 0x02
            pg[1] = self.evt_count
            for i in range(5):
                pg[2 + i] = self.events[i] if i < len(self.events) else 0x00
            pg[7] = 0xFF
            return pg
        if m < 4:
            # function sets 1..3: single and long press enabled (bits 1, 3)
            return bytearray((0x03, 0xAA, 0xFA, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF))
        if m % 60 == 30:
            lv = self.api_level
            return bytearray((0x05, 0x00, lv & 0xFF, 0, 0, 0, 0xFF, 0xFF))
        if m % 240 == 120:
            worst = min(self.batteries, key=lambda c: (-self.batteries[c][1], self.batteries[c][0]))
            return self._battery_page(worst)
        pg = bytearray(8)
        pg[0] = 0x01
        pg[1] = self.shift_count
        pg[2] = 0xFF
        pg[3] = (self.rear & 0x1F) | ((self.front & 0x07) << 5)
        pg[4] = (len(self.rear_teeth) & 0x1F) | ((len(self.front_teeth) & 0x07) << 5)
        pg[5] = 0x00
        pg[6] = 0x00
        pg[7] = 0x00
        return pg


class Quarq(Power):
    """A Quarq DZero-style crank power meter: crank torque page 0x12 three
    slots in four, standard power 0x10 (with an estimated balance) in the
    fourth, manufacturer 7, battery page 0x52, and page 0x01 calibration:
    manual zero answers 0xAC with the offset (1/32 Nm, int16, drifting a few
    points per zero), auto zero on / off (0xAB) is answered with the
    auto-zero support page 0x12. Layouts from Quarq's own simulator
    (SRAM/headunit_test ct_sim.py) and the ANT+ bike power profile."""

    name = "Quarq"

    def __init__(self, num=2002, trans=5, offset=312, balance_right=48, batt_v=2.95):
        Power.__init__(self, num, trans)
        self.offset = offset
        self.balance_right = balance_right
        self.batt_v = batt_v
        self.auto_zero = True
        self.zeros = 0
        self.ct_evt = 0
        self.ct_period = 0              # 1/2048 s
        self.ct_torque = 0              # 1/32 Nm
        self.crank = _Revs()
        self._crank_seen = 0

    def receive(self, page):
        if len(page) != 8 or page[0] != 0x01:
            return None
        if page[1] == 0xAA:
            self.zeros += 1
            self.offset += (3, -2, 1, -4, 2)[self.zeros % 5]
            off = self.offset & 0xFFFF
            self.pending_reply = bytearray((0x01, 0xAC, 1 if self.auto_zero else 0, 0xFF, 0xFF, 0xFF,
                                            off & 0xFF, off >> 8))
            return True
        if page[1] == 0xAB:
            self.auto_zero = page[2] == 1
            self.pending_reply = bytearray((0x01, 0x12, 0x01 | (0x02 if self.auto_zero else 0),
                                            0xFF, 0xFF, 0xFF, 0xFF, 0xFF))
            return True
        return None

    def _page(self, t0, t1, s):
        if self.pending_reply is not None:
            pg = self.pending_reply
            self.pending_reply = None
            return pg
        p = s.get("power") or 0
        cad = s.get("cadence") or 0
        # crank events: torque accumulates per revolution
        before = self.crank.count
        self.crank.advance(t0, t1, cad / 60.0)
        n = self.crank.count - before
        if n > 0 and cad > 0:
            per = 60.0 / cad
            torque_nm = p * per / (2 * math.pi)
            self.ct_evt = (self.ct_evt + n) & 0xFF
            self.ct_period = (self.ct_period + int(round(per * 2048 * n))) & 0xFFFF
            self.ct_torque = (self.ct_torque + int(round(torque_nm * 32 * n))) & 0xFFFF
        m = self.msg % 121
        if m == 120:
            pg = bytearray(8)
            k = (self.msg // 121) % 3
            if k == 0:
                pg[0] = 0x50
                pg[1] = 0xFF
                pg[2] = 0xFF
                pg[3] = 3
                pg[4] = QUARQ_ID
                pg[5] = 0
                pg[6] = 9
                pg[7] = 0
            elif k == 1:
                pg[0] = 0x51
                pg[1] = 0xFF
                pg[2] = 0xFF
                pg[3] = 30
                sn = 0x00C00000 | self.num
                for i in range(4):
                    pg[4 + i] = (sn >> (8 * i)) & 0xFF
            else:
                pg[0] = 0x52
                pg[1] = 0xFF
                pg[2] = 0xFF
                pg[3] = pg[4] = pg[5] = 0
                pg[6] = int((self.batt_v - int(self.batt_v)) * 256) & 0xFF
                pg[7] = (int(self.batt_v) & 0x0F) | (2 << 4)
            return pg
        if self.msg % 4 == 3:
            pg = Power._page(self, t0, t1, s)
            if pg[0] == 0x10 and (s.get("power") or 0) > 0:
                pg[2] = 0x80 | self.balance_right
            return pg
        return bytearray((0x12, self.ct_evt, 0xFF, min(254, int(round(cad))) if cad else 0,
                          self.ct_period & 0xFF, self.ct_period >> 8,
                          self.ct_torque & 0xFF, self.ct_torque >> 8))


def default_sensors(tape, radar=False, combined_speed_cadence=True, axs=True, quarq=False):
    """The sensors present in the simulated world, from what the tape carries.
    axs: an SRAM AXS groupset (when the tape has speed); quarq: the power
    meter is a Quarq (crank torque pages, calibration) instead of the plain
    power-only meter."""
    out = []
    if tape.has("hr"):
        out.append(HeartRate())
    if tape.has("power"):
        out.append(Quarq() if quarq else Power())
    if axs and tape.has("speed"):
        out.append(AxsGroupset())
    if combined_speed_cadence:
        if tape.has("speed"):
            out.append(SpeedCadence())
    else:
        if tape.has("cadence"):
            out.append(Cadence())
        if tape.has("speed"):
            out.append(Speed())
    if radar:
        out.append(Radar())
    return out
