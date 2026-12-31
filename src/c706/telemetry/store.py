# SPDX-License-Identifier: GPL-3.0-or-later
"""Telemetry store: the latest value of every channel, with staleness.

Producers (ANT+/BLE decoders, GNSS, nRF battery and baro, the ride) call
tel.put(channel, value) in base units; readers call tel.get(channel), which is
None when the channel was never set or has not been updated within its
timeout. tel.sample(profile) (called once a second by the stats tick, i.e.
Ride.tick) appends the current value of each graphable channel to its 1 Hz
History ring.

Base units: speed m/s, distance m, durations s, altitude m, power W, HR bpm,
cadence rpm, temperature degC, energy kcal, grade %, battery %, clock = UTC s,
lat/lon degrees, heading degrees.

Fused channels: `speed` follows `wheel_speed` (speed sensor) and falls back
to `gnss_speed` once the sensor has been silent for its timeout; `alt`
follows `baro_alt`, falling back to `gnss_alt`. Producers put the raw
channels; putting `speed` or `alt` directly also works (simulator tapes).
While `tel.indoor` is set (the ride type Indoor, c706.telemetry.ride) `speed`
does not fall back to `gnss_speed`: indoors the receiver's drift is not the
bike's speed, and `speed` is the wheel's or nothing.

Staleness timeouts follow c606-oss stats.c's stale_ms idea with values per
channel below (0 = never stale). Nothing is allocated per put() or sample()
apart from the value objects the caller passes in.
"""

from array import array

from c706 import compat
from c706.compat import const
from c706.telemetry import zones

NO_DATA = const(-32768)   # History sample "no data" (C7_NO_DATA in the gfx core)
HISTORY_LEN = const(600)  # samples (s) in each History ring

# name: (timeout_ms, history scale or 0, zone model)
CHANNELS = (
    ("hr", 5000, 1, "hr"),
    ("power", 3000, 1, "power"),
    ("cadence", 3000, 1, None),
    ("speed", 4000, 100, None),          # fused, m/s; history in cm/s
    ("wheel_speed", 4000, 0, None),      # speed sensor, m/s
    ("wheel_revs", 4000, 0, None),       # speed sensor cumulative revolutions
    ("wheel_mm", 0, 0, None),            # circumference the sensor reported/uses
    ("gnss_speed", 3000, 0, None),
    ("lat", 3000, 0, None),
    ("lon", 3000, 0, None),
    ("heading", 3000, 0, None),
    ("gnss_alt", 3000, 0, None),
    ("sats", 5000, 0, None),
    ("hdop", 5000, 0, None),
    ("alt", 3000, 2, None),              # fused, m; history in 0.5 m
    ("baro_alt", 3000, 0, None),
    ("pressure", 5000, 0, None),         # Pa
    ("temp", 10000, 10, None),           # degC
    ("grade", 5000, 10, None),           # %, put by the ride from altitude/distance
    ("balance", 3000, 0, None),          # power balance: right pedal share, %
    ("torque_eff", 3000, 0, None),       # %
    ("pedal_smooth", 3000, 0, None),     # %
    ("gears", 10000, 0, None),           # (front idx, rear idx, front teeth, rear teeth), 1-based, teeth 0 = unknown
    ("gear_counts", 0, 0, None),         # (front gears, rear gears)
    ("battery", 15000, 0, None),         # this unit, %
    ("battery_mv", 15000, 0, None),
    ("charging", 15000, 0, None),
    ("bat_hr", 0, 0, None),              # sensor batteries, %
    ("bat_power", 0, 0, None),
    ("bat_speed", 0, 0, None),
    ("bat_cadence", 0, 0, None),
    ("bat_shift", 0, 0, None),
    ("bat_radar", 0, 0, None),
    ("bat_light", 0, 0, None),
    # an e-bike's own system (ANT+ LEV, c706.devices.ant_profiles.LightEV)
    ("ebike_battery", 10000, 0, None),   # the bike's battery, %
    ("ebike_assist", 5000, 0, None),     # assist level 0..7 as the bike numbers it (0 off)
    ("ebike_mode", 5000, 0, None),       # (level, index 1..modes or 0, modes or 0)
    ("ebike_assist_pct", 5000, 0, None),  # motor power as a share of motor plus rider power, %
    ("ebike_range", 10000, 0, None),     # remaining range, m
    ("ebike_speed", 4000, 0, None),      # the bike's own speed, m/s
    ("ebike_odo", 10000, 0, None),       # the bike's odometer, m (int)
    ("radar", 3000, 0, None),            # vehicles behind (count)
    ("radar_range", 3000, 0, None),      # nearest vehicle, m
    ("radar_speed", 3000, 0, None),      # nearest vehicle closing speed, m/s
    ("radar_targets", 3000, 0, None),    # tuple of (range m, speed m/s, threat, side), nearest first
    ("music", 0, 0, None),               # "artist - title" text
    ("music_state", 0, 0, None),         # 'playing' | 'paused' | None
    ("route_left", 10000, 0, None),      # m to the end of the route
    ("route_eta", 10000, 0, None),       # UTC s of arrival
    ("route_next", 10000, 0, None),      # m to the next turn
    ("route_off", 10000, 0, None),       # m off the route
    ("route_turn", 10000, 0, None),      # the next turn as text ("Left", "Rbt 2")
    ("dest_dist", 10000, 0, None),       # m in a straight line to the destination
    ("dest_bearing", 10000, 0, None),    # compass bearing to it, degrees
    ("utc", 0, 0, None),                 # UTC s, when the clock object has none
)

# fused channel: (target, preferred source, fallback source)
_FUSE = (("speed", "wheel_speed", "gnss_speed"), ("alt", "baro_alt", "gnss_alt"))


class History:
    """1 Hz ring of int16 samples (value * scale) with a parallel zone ring.

    values[head] is the newest sample; a missing sample is NO_DATA.
    """

    def __init__(self, n, scale=1, zone=None):
        self.n = n
        self.scale = scale
        self.zone = zone
        self.values = array("h", [NO_DATA] * n)
        self.zones = bytearray(n)
        self.head = n - 1
        self.count = 0

    def push(self, value, zone=0):
        h = self.head + 1
        if h >= self.n:
            h = 0
        if value is None:
            self.values[h] = NO_DATA
            self.zones[h] = 0
        else:
            v = int(round(value * self.scale))
            if v > 32767:
                v = 32767
            elif v < -32767:
                v = -32767
            self.values[h] = v
            self.zones[h] = zone if zone else 0
        self.head = h
        self.count += 1

    def clear(self):
        for i in range(self.n):
            self.values[i] = NO_DATA
            self.zones[i] = 0
        self.head = self.n - 1
        self.count = 0

    def at(self, back):
        """Raw stored sample `back` seconds ago (0 = newest), NO_DATA if none."""
        if back >= self.n or back >= self.count:
            return NO_DATA
        i = self.head - back
        if i < 0:
            i += self.n
        return self.values[i]

    def mean(self, window):
        """Mean value (base units) of the newest `window` samples with data."""
        if window > self.n:
            window = self.n
        if window > self.count:
            window = self.count
        s = 0
        k = 0
        i = self.head
        vals = self.values
        for _ in range(window):
            v = vals[i]
            if v != NO_DATA:
                s += v
                k += 1
            i -= 1
            if i < 0:
                i = self.n - 1
        if not k:
            return None
        return s / k / self.scale

    def minmax(self, window):
        """(min, max) raw stored values of the newest `window` samples, or None."""
        if window > self.n:
            window = self.n
        if window > self.count:
            window = self.count
        lo = 32767
        hi = -32767
        found = False
        i = self.head
        vals = self.values
        for _ in range(window):
            v = vals[i]
            if v != NO_DATA:
                found = True
                if v < lo:
                    lo = v
                if v > hi:
                    hi = v
            i -= 1
            if i < 0:
                i = self.n - 1
        return (lo, hi) if found else None


class Telemetry:
    def __init__(self, clock, history_len=HISTORY_LEN):
        self.clock = clock
        self._index = {}
        self._names = []
        self._val = []
        # lists, not array('i'): ticks are 62-bit on the 64-bit unix port
        # (small ints either way, so assignment does not allocate)
        self._ts = []
        self._timeout = []
        self._set = bytearray()
        self._hist = []
        self._fuse = []        # (target idx, preferred idx, fallback idx)
        self._fuse_of = {}     # source idx -> fuse entry index
        self.indoor = False    # True: `speed` never falls back to `gnss_speed`
        self.history_len = history_len
        for c in CHANNELS:
            self.define(c[0], c[1], c[2], c[3])
        for target, pref, fall in _FUSE:
            k = len(self._fuse)
            self._fuse.append((self._index[target], self._index[pref], self._index[fall]))
            self._fuse_of[self._index[pref]] = k
            self._fuse_of[self._index[fall]] = k
        self._graphed = [i for i in range(len(self._names)) if self._hist[i] is not None]

    def define(self, name, timeout_ms=5000, scale=0, zone=None):
        """Add a channel (or change its timeout). Returns its index."""
        i = self._index.get(name)
        if i is not None:
            self._timeout[i] = timeout_ms
            return i
        i = len(self._names)
        self._index[name] = i
        self._names.append(name)
        self._val.append(None)
        self._ts.append(0)
        self._timeout.append(timeout_ms)
        self._set.append(0)
        self._hist.append(History(self.history_len, scale, zone) if scale else None)
        if scale and hasattr(self, "_graphed"):
            self._graphed.append(i)
        return i

    def channels(self):
        return self._names

    def _fresh(self, i, now):
        if not self._set[i]:
            return False
        to = self._timeout[i]
        return to == 0 or compat.ticks_diff(now, self._ts[i]) < to

    def put(self, ch, value):
        i = self._index.get(ch)
        if i is None:
            i = self.define(ch)
        now = self.clock.ticks_ms()
        if value is None:
            self._set[i] = 0
            self._val[i] = None
        else:
            self._val[i] = value
            self._ts[i] = now
            self._set[i] = 1
        k = self._fuse_of.get(i)
        if k is not None:
            target, pref, fall = self._fuse[k]
            back = not (self.indoor and k == 0)     # k 0 is `speed` (_FUSE)
            if i == pref or (back and not self._fresh(pref, now)):
                self._val[target] = value
                if value is None:
                    if i == pref and back and self._fresh(fall, now):
                        self._val[target] = self._val[fall]
                        self._ts[target] = self._ts[fall]
                        self._set[target] = 1
                    else:
                        self._set[target] = 0
                else:
                    self._ts[target] = now
                    self._set[target] = 1

    def get(self, ch):
        i = self._index.get(ch)
        if i is None or not self._set[i]:
            return None
        to = self._timeout[i]
        if to and compat.ticks_diff(self.clock.ticks_ms(), self._ts[i]) >= to:
            return None
        return self._val[i]

    def last(self, ch):
        """Latest value even when stale (None if never set)."""
        i = self._index.get(ch)
        if i is None or not self._set[i]:
            return None
        return self._val[i]

    def age_ms(self, ch):
        i = self._index.get(ch)
        if i is None or not self._set[i]:
            return None
        return compat.ticks_diff(self.clock.ticks_ms(), self._ts[i])

    def history(self, ch):
        i = self._index.get(ch)
        return None if i is None else self._hist[i]

    def utc(self):
        """UTC seconds from the clock object, else the `utc` channel."""
        f = getattr(self.clock, "utc", None)
        if f is not None:
            t = f()
            if t is not None:
                return t
        return self.get("utc")

    def expire(self):
        """Forget values past their timeout (keeps ticks wrap-around harmless)."""
        now = self.clock.ticks_ms()
        for i in range(len(self._names)):
            if self._set[i] and self._timeout[i] and \
                    compat.ticks_diff(now, self._ts[i]) >= self._timeout[i]:
                self._set[i] = 0

    def sample(self, profile=None):
        """Append the current value of each graphable channel to its History."""
        for i in self._graphed:
            h = self._hist[i]
            v = self.get(self._names[i])
            z = 0
            if v is not None and h.zone is not None and profile is not None:
                z = zones.zone_of(h.zone, v, profile)
                if z is None:
                    z = 0
            h.push(v, z)
