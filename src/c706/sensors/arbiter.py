# SPDX-License-Identifier: GPL-3.0-or-later
"""Which source feeds a telemetry channel when several can (any radio).

Every producer (ANT+ decoder, BLE profile client) calls
`put(src, channel, value, prio)`; `src` names the sensor ("ant:11",
"ble:aa:bb:..."). For each channel one source owns it:

  - a better kind of source takes over at once: a dedicated speed / cadence
    sensor (prio 2) from a power meter's cadence or wheel speed (prio 1), an
    e-bike's or a trainer's own speed and a trainer's cadence (prio 1)
    likewise. For `power` and `hr` every prio from 1 up is the same kind (a
    power meter, a heart-rate sensor; the prio only ranks one meter's
    pages), and a trainer's power or heart rate (prio 0) is a lesser kind:
    the rider's own meter or strap wins (decision 261230-231300-185);
  - between two sources of the same kind, ANT+ is preferred to BLE (owner,
    decision 261230-182300-163): an ANT+ source takes the channel from a
    BLE owner at once, and a BLE source gets it only when the ANT+ owner
    has put nothing for HOLD_MS (silent, out of range, switched off). One
    Quarq or heart-rate strap heard over both radios is therefore read
    over ANT+, with BLE as the fallback;
  - the owner keeps it against another source of the same kind and radio
    (two BLE power meters: no flip-flopping);
  - a value of lower prio from the owner itself is ignored while the owner's
    higher-prio value is fresh (ANT+ power pages 0x10 over 0x12 over 0x11);
  - after HOLD_MS without a value from the owner, anyone may take over;
  - a value put with prio SILENT is assumed, not measured: a connected sensor
    that sends nothing is read as a standing wheel or crank (many go quiet at
    a standstill), and the value it held is repeated between its events. It
    is published only for the channel's owner or when nobody has measured
    the channel within HOLD_MS, and it never renews the owner's hold, so a
    sensor that is connected but silent gives way to any source that measures;
  - an assumed `wheel_speed` of 0 is dropped while GNSS shows travel:
    `wheel_speed` then goes stale and `speed` falls back to GNSS (decision
    261230-114800-122). Travel is a `gnss_speed` of GNSS_FAST or more, or one
    of GNSS_MOVING or more with ground covered: GNSS_MOVED_M from where the
    speed last rose above GNSS_MOVING, over GNSS_MOVED_MS or longer, and
    again within every GNSS_WINDOW_MS. A receiver that stands still and
    drifts covers no ground, so a real stop with a quiet sensor stays a stop
    (decision 261230-161000-155).

`wheel_revs_delta` adds the owner's new revolutions to one cumulative
`wheel_revs` for the ride, and `wheel_mm` follows the owner's wheel size so
distance uses the circumference that belongs to those revolutions.

With one source for a channel none of the rules between sources applies: a
lone power meter, of either radio, is read exactly as before the radio
preference (tests/test_sensors_radio_pref.py replays one meter through the
arbiter of both versions).

`watch(src)` / `moved(src)`: for a watched source the arbiter notes when it
last put a measured value that shows its bike being ridden (power or
cadence above 0, new wheel revolutions, a wheel or e-bike speed of
MOVING_MPS or more), whether or not the value won its channel. The ride
type selector asks (c706.telemetry.ridetype, SensorManager.ride_votes).
"""

from math import cos

from c706.compat import const, ticks_diff

HOLD_MS = const(3000)
SILENT = const(-1)             # prio of a value assumed from a sensor's silence
GNSS_MOVING = 2.0 / 3.6        # m/s: GNSS speed below this is standing still (the ride's GPS_MIN_SPEED)
GNSS_FAST = 3.0                # m/s: at or above this the GNSS speed alone shows travel
GNSS_MOVED_M = 25.0            # below it: this much ground covered ...
GNSS_MOVED_MS = const(5000)    # ... over at least this long above GNSS_MOVING ...
GNSS_WINDOW_MS = const(30000)  # ... and again within every such window
M_PER_DEG = 111195.0
RAD_PER_DEG = 0.017453293
MOVING_MPS = 0.8               # a wheel or e-bike speed at or above this: the bike is ridden
_MOVING_CH = ("power", "cadence", "wheel_revs_delta", "wheel_speed", "ebike_speed")

# sensor debug log (c706.diag.sensorlog EV_TEL_GAP / EV_ARB_REJECT): channels
# watched, by their code in the log, and when a rejection is worth a record
LOG_CHANNELS = {"power": 1, "cadence": 2, "hr": 3}
LOG_GAP_MS = const(2500)       # an accepted value this long after the one before
LOG_REJECT_AGE_MS = const(2000)  # a value refused while the owner's is this old
EV_TEL_GAP = const(15)
EV_ARB_REJECT = const(16)


class Arbiter:
    def __init__(self, tel, ticks):
        self.tel = tel
        self.ticks = ticks
        self.own = {}             # channel -> [src, prio, ms]
        self.revs_total = 0
        self.wheel_mm = {}        # src -> circumference in mm
        self._mm_put = None
        self.rejected = 0
        self.gnss_moving = 0      # assumed wheel-speed zeros dropped for GNSS movement
        self._g_at = None         # GNSS travel: ticks of the anchor position, None below GNSS_MOVING
        self._g_lat = 0.0
        self._g_lon = 0.0
        self._g_k = 0.0           # metres per degree of longitude at the anchor
        self._g_seen = 0          # ticks of the last look at GNSS
        self._g_ok = False        # ground was covered within the window
        self.slog = None          # sensor debug log while it is on
        self._acc_ms = {}         # channel -> ticks of the last accepted value (while logging)
        self._moved = {}          # watched src -> ticks of its last sign of riding (None: none yet)
        self.radio_wins = 0       # times an ANT+ source took a channel from a fresh BLE owner

    def accept(self, src, ch, prio, now):
        e = self.own.get(ch)
        if prio < 0:
            # assumed from silence: for the owner, or when nobody measures the
            # channel; the hold is not renewed (its age is the age of the data)
            if e is None or e[0] == src or ticks_diff(now, e[2]) > HOLD_MS:
                return True
            self.rejected += 1
            return False
        if e is None:
            self.own[ch] = [src, prio, now]
            return True
        if e[0] == src:
            # the owner itself: its better pages hold against its lesser ones
            if prio >= e[1] or ticks_diff(now, e[2]) > HOLD_MS:
                e[1] = prio
                e[2] = now
                return True
            self.rejected += 1
            return False
        if ticks_diff(now, e[2]) <= HOLD_MS:
            # another source while the owner's value is fresh: a better kind
            # of source wins, then ANT+ over BLE, else the owner keeps it
            if (ch == "power" or ch == "hr") and (prio > 0) == (e[1] > 0):
                d = 0                 # one kind: a power meter, a heart-rate sensor
            else:
                d = prio - e[1]       # (a trainer's power and heart rate are prio 0)
            if d < 0 or (d == 0 and not (is_ant(src) and not is_ant(e[0]))):
                self.rejected += 1
                return False
            if d == 0:
                self.radio_wins += 1
        e[0] = src
        e[1] = prio
        e[2] = now
        return True

    def watch(self, src, on=True):
        """Note signs of riding from `src` from now on (on=False: stop)."""
        if on:
            if src not in self._moved:
                self._moved[src] = None
        else:
            self._moved.pop(src, None)

    def moved(self, src, within_ms=HOLD_MS):
        """True when watched source `src` showed its bike being ridden in the
        last within_ms."""
        t = self._moved.get(src)
        return t is not None and ticks_diff(self.ticks(), t) <= within_ms

    def gnss_travel(self, now):
        """Does GNSS show the bike travelling? Looked at with every wheel
        speed a sensor puts, measured or assumed (about once a second), so
        the answer is there when a sensor goes quiet.

        A speed of GNSS_FAST or more is travel by itself. Between
        GNSS_MOVING and that it needs ground covered: GNSS_MOVED_M in a
        straight line from the anchor (where the speed last rose above
        GNSS_MOVING, or where the last GNSS_MOVED_M were completed), over at
        least GNSS_MOVED_MS the first time, and again within GNSS_WINDOW_MS.
        The speed of a standing receiver under a poor sky reaches 2 to 3 km/h
        for seconds at a time while its position stays within a few metres."""
        tel = self.tel
        gs = tel.get("gnss_speed")
        if gs is None or gs < GNSS_MOVING:
            self._g_at = None
            self._g_ok = False
            return False
        lat = tel.get("lat")
        lon = tel.get("lon")
        if lat is None or lon is None:
            self._g_at = None
            self._g_ok = False
            return gs >= GNSS_FAST
        if self._g_at is None or ticks_diff(now, self._g_seen) > HOLD_MS:
            # the first look above GNSS_MOVING, or the first after a time
            # nobody looked: ground is counted from here
            self._g_ok = False
            self._g_anchor(now, lat, lon)
        else:
            dy = (lat - self._g_lat) * M_PER_DEG
            dx = (lon - self._g_lon) * self._g_k
            age = ticks_diff(now, self._g_at)
            if dx * dx + dy * dy >= GNSS_MOVED_M * GNSS_MOVED_M:
                if self._g_ok or age >= GNSS_MOVED_MS:
                    self._g_ok = True
                    self._g_anchor(now, lat, lon)
            elif age > GNSS_WINDOW_MS:
                self._g_ok = False
                self._g_anchor(now, lat, lon)
        self._g_seen = now
        return self._g_ok or gs >= GNSS_FAST

    def _g_anchor(self, now, lat, lon):
        self._g_at = now
        self._g_lat = lat
        self._g_lon = lon
        self._g_k = M_PER_DEG * cos(lat * RAD_PER_DEG)

    def put(self, src, ch, value, prio=0):
        if self.tel is None:
            return False
        now = self.ticks()
        if self._moved and src in self._moved and prio >= 0 and value and ch in _MOVING_CH:
            if value >= MOVING_MPS or (ch != "wheel_speed" and ch != "ebike_speed"):
                self._moved[src] = now
        if ch == "wheel_revs_delta":
            if value <= 0 or not self.accept(src, "wheel_revs", prio, now):
                return False
            self.revs_total += value
            mm = self.wheel_mm.get(src)
            if mm and mm != self._mm_put:
                self._mm_put = mm
                self.tel.put("wheel_mm", mm)
            self.tel.put("wheel_revs", self.revs_total)
            return True
        if not self.accept(src, ch, prio, now):
            if self.slog is not None:
                self._log_reject(ch, now)
            return False
        if ch == "wheel_speed":
            travel = self.gnss_travel(now)
            if travel and prio < 0 and not value:
                self.gnss_moving += 1
                return False
        if self.slog is not None:
            self._log_gap(ch, now)
        self.tel.put(ch, value)
        return True

    def _log_gap(self, ch, now):
        code = LOG_CHANNELS.get(ch)
        if code is None:
            return
        last = self._acc_ms.get(ch)
        self._acc_ms[ch] = now
        if last is not None:
            d = ticks_diff(now, last)
            if d >= LOG_GAP_MS:
                self.slog.ant_event(EV_TEL_GAP, code, d)

    def _log_reject(self, ch, now):
        code = LOG_CHANNELS.get(ch)
        if code is None:
            return
        e = self.own.get(ch)
        age = ticks_diff(now, e[2]) if e is not None else 0
        if age >= LOG_REJECT_AGE_MS:
            self.slog.ant_event(EV_ARB_REJECT, code, age)

    def owner(self, ch):
        """Source currently feeding `ch` (fresh within HOLD_MS), or None."""
        e = self.own.get(ch)
        if e is None or ticks_diff(self.ticks(), e[2]) > HOLD_MS:
            return None
        return e[0]

    def set_wheel_mm(self, src, mm):
        if (int(mm) if mm else None) == self.wheel_mm.get(src):
            return                              # unchanged (the ANT+ bridge sends it often)
        if mm:
            self.wheel_mm[src] = int(mm)
        else:
            self.wheel_mm.pop(src, None)
        if self.owner("wheel_revs") == src and mm and self.tel is not None:
            self._mm_put = int(mm)
            self.tel.put("wheel_mm", int(mm))

    def forget(self, src):
        for ch in list(self.own.keys()):
            if self.own[ch][0] == src:
                del self.own[ch]
        self.wheel_mm.pop(src, None)
        self._moved.pop(src, None)


def is_ant(src):
    """True for an ANT+ source id ("ant:<device type>", c706.sensors.ant_bridge.src)."""
    return src[0:4] == "ant:"
