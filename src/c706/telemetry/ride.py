# SPDX-License-Identifier: GPL-3.0-or-later
"""Ride state: timer, auto-pause, laps and the ride/lap accumulators.

One Ride per Telemetry. The stats task calls ride.tick() once a second; tick()
reads the store, advances the timer, accumulates the ride and the current
lap, derives grade/VAM/normalised power, updates the History rings
(tel.sample) and notifies listeners (the FIT recorder) with
listener(event, ride) for 'start', 'pause', 'resume', 'autopause',
'autoresume', 'lap', 'tick' (each running second), 'type' (the ride's type
changed: ride.types, c706.telemetry.ridetype) and 'stop'.

Ride type: `ride.types` (a ridetype.Selector) holds the type of the ride
that is on. It is the profile's default at the start; `ride.votes` (fn() ->
[(sensor id, type, moving)], SensorManager.ride_votes) lets a paired sensor
with a ride type set it once it has been present; ride.set_type(key) is the
rider's choice. With the type Indoor nothing comes from GNSS: `speed` is the
wheel's (Telemetry.indoor), distance is the wheel's, positions are not
accumulated, and auto-pause follows the wheel, or power and cadence when
there is no wheel speed (decision 261230-182000-160).

Ported from c606-oss (GPL-3.0-or-later, c606-oss authors):
  ride.c   timer states; auto-pause below 1.5 km/h for 3 s, a manual pause
           is never auto-resumed. Changed here: resume above 2.0 km/h (ride.c
           3 km/h; owner decision 261228-130852-30) so pushing the bike
           counts; nothing, distance included, accumulates while paused.
  trip.c   distance from the wheel sensor, else GNSS steps with a 2 km/h
           floor, a 200 m glitch cap and a 15 s hold-off after the wheel
           sensor was last heard; auto laps carry the overshoot into the
           next lap.
  stats.c  averages over running time only, skip-zero averaging for
           cadence (power keeps zeros, both variants are available).
  health.c calories per second from the best source: power (W / 990),
           else heart rate (Keytel et al. 2005 with the paper's sign for the
           female weight term), else MET by speed; time in HR/power zones.
  tracklog.c  ascent hysteresis, grade over a >= 30 m base line, moving
           time above 0.5 m/s.
Not in c606-oss: normalised power (30 s rolling mean, 4th-power mean),
IF/TSS, VAM, smoothed altitude, 3/10/30 s power from the History ring.

Memory: fixed-size rings only (NP 30 samples, grade/VAM 30 samples); a lap
is two preallocated accumulators that swap, so a 4-hour ride with auto laps
does not grow memory. Sums are integers where the device's float32 would
lose precision (distance in mm, energy in J, millikcal).
"""

import math
from array import array

from c706 import compat
from c706.compat import const
from c706.telemetry import zones
from c706.telemetry.ridetype import Selector
from c706.telemetry.sun import Sun

STOPPED = "stopped"
RUNNING = "running"
PAUSED = "paused"
AUTOPAUSED = "autopaused"

GPS_MIN_SPEED = 2.0 / 3.6      # m/s, below this a GNSS step is standing still
GPS_MAX_STEP_M = 200.0         # larger GNSS jumps are fix glitches
WHEEL_HOLDOFF_MS = const(15000)  # GNSS distance is kept back this long after the wheel sensor was heard
REVS_KEEP_MS = const(64000)    # a sensor unheard for longer: its next count is a new baseline
WHEEL_MAX_MPS = const(40)      # revolutions faster than this add no distance (mm per ms)
WHEEL_SLACK_MS = const(1000)   # ... over the time since the count moved plus this (late pages)
WHEEL_CAND_MS = const(8000)    # silent this soon after the wheel moved: it went silent while moving
GAP_DONE_CAP = const(100000000)  # mm of GNSS distance remembered against a returning wheel count
WITNESS_MAX = const(10)        # seconds of GNSS following the wheel remembered (decision 175)
WITNESS_MIN = const(5)         # ... at least this many: GNSS is a witness for a wheel gap
GAP_SLACK_MM = const(20000)    # a returning count may exceed twice what GNSS saw by this
AUTO_PAUSE_S = const(3)
MOVING_MIN = 0.5               # m/s
INDOOR_ACTIVE = 3.0            # m/s stood in for "pedalling" on an indoor ride without a wheel speed
GRADE_BASE_M = 30.0
GRADE_RING = const(30)
NP_WINDOW = const(30)
ASCENT_HYST_BARO = 2.0         # m, on the smoothed altitude
ASCENT_HYST_GNSS = 6.0
ALT_ALPHA_BARO = 0.3           # EMA weight of a new altitude sample
ALT_ALPHA_GNSS = 0.15
TICK_CAP_MS = const(5000)      # longer gaps count as this for per-sample integrals

LAP_MANUAL = "manual"
LAP_DISTANCE = "distance"
LAP_END = "session_end"


def met_for_speed(kmh):
    """Vendor MET steps for cycling (c606-oss health.c met_for_speed)."""
    if kmh <= 0:
        return 0.0
    if kmh < 16.0:
        return 4.2
    if kmh < 19.2:
        return 6.3
    if kmh < 22.4:
        return 8.4
    if kmh < 25.6:
        return 10.5
    if kmh < 30.6:
        return 12.6
    if kmh < 32.0:
        return 14.7
    return 16.8


def keytel_kcal_min(hr, kg, age, female):
    """Keytel et al. 2005, kcal/min (paper sign for the female weight term)."""
    if female:
        v = (-20.4022 + 0.4472 * hr - 0.1263 * kg + 0.0740 * age) / 4.184
    else:
        v = (-55.0969 + 0.6309 * hr + 0.1988 * kg + 0.2017 * age) / 4.184
    return v if v > 0 else 0.0


def haversine_m(lat1, lon1, lat2, lon2):
    d2r = math.pi / 180.0
    dlat = (lat2 - lat1) * d2r
    dlon = (lon2 - lon1) * d2r
    s1 = math.sin(dlat / 2)
    s2 = math.sin(dlon / 2)
    a = s1 * s1 + math.cos(lat1 * d2r) * math.cos(lat2 * d2r) * s2 * s2
    if a > 1.0:
        a = 1.0
    return 2 * 6371000.0 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


class Acc:
    """Accumulators for one ride or one lap."""

    def __init__(self):
        self.hr_zone_s = array("I", [0] * (zones.HR_ZONES + 1))
        self.power_zone_s = array("I", [0] * (zones.POWER_ZONES + 1))
        self.reset(None, 0)

    def reset(self, utc, dist_mm=0):
        self.start_utc = utc
        self.end_utc = utc
        self.trigger = None
        self.index = 0
        self.elapsed_ms = 0
        self.timer_ms = 0
        self.moving_ms = 0
        self.dist_mm = dist_mm
        self.speed_max = 0.0
        self.hr_sum = 0
        self.hr_n = 0
        self.hr_max = 0
        self.hr_min = 0
        self.cad_sum = 0
        self.cad_n = 0
        self.cad_nz = 0
        self.cad_max = 0
        self.pwr_sum = 0
        self.pwr_n = 0
        self.pwr_nz = 0
        self.pwr_max = 0
        self.np_mean4 = 0.0
        self.np_n = 0
        self.work_j = 0
        self.mkcal = 0
        self.ascent = 0.0
        self.descent = 0.0
        self.alt_max = None
        self.alt_min = None
        self.alt_first = None
        self.alt_last = None
        self.grade_dist0 = 0
        self.temp_sum = 0.0
        self.temp_n = 0
        self.temp_max = None
        self.temp_min = None
        self.bal_sum = 0
        self.bal_n = 0
        self.start_lat = None
        self.start_lon = None
        self.end_lat = None
        self.end_lon = None
        for i in range(len(self.hr_zone_s)):
            self.hr_zone_s[i] = 0
        for i in range(len(self.power_zone_s)):
            self.power_zone_s[i] = 0

    # ---- derived ----
    @property
    def distance(self):
        return self.dist_mm / 1000.0

    @property
    def timer_s(self):
        return self.timer_ms / 1000.0

    @property
    def elapsed_s(self):
        return self.elapsed_ms / 1000.0

    @property
    def moving_s(self):
        return self.moving_ms / 1000.0

    def speed_avg(self):
        return self.dist_mm / self.timer_ms if self.timer_ms >= 1000 else None

    def speed_avg_moving(self):
        return self.dist_mm / self.moving_ms if self.moving_ms >= 1000 else None

    def hr_avg(self):
        return self.hr_sum / self.hr_n if self.hr_n else None

    def cad_avg(self):
        """Average cadence excluding zeros (coasting)."""
        return self.cad_sum / self.cad_nz if self.cad_nz else None

    def cad_avg0(self):
        return self.cad_sum / self.cad_n if self.cad_n else None

    def pwr_avg(self):
        return self.pwr_sum / self.pwr_n if self.pwr_n else None

    def pwr_avg_nz(self):
        return self.pwr_sum / self.pwr_nz if self.pwr_nz else None

    def np(self):
        if self.np_n < 1:
            return None
        return math.sqrt(math.sqrt(self.np_mean4))

    def kcal(self):
        return self.mkcal / 1000.0

    def kj(self):
        return self.work_j / 1000.0

    def temp_avg(self):
        return self.temp_sum / self.temp_n if self.temp_n else None

    def balance_avg(self):
        return self.bal_sum / self.bal_n if self.bal_n else None

    def avg_grade(self):
        d = self.dist_mm - self.grade_dist0
        if self.alt_first is None or d < GRADE_BASE_M * 1000:
            return None
        return (self.alt_last - self.alt_first) * 100000.0 / d


class Ride:
    def __init__(self, tel, profile):
        self.tel = tel
        self.profile = profile
        self.state = STOPPED
        self.started = False
        self.listeners = []
        self.listener_error = None
        self.sun = Sun()
        self.total = Acc()
        self.lap_acc = Acc()
        self.prev_lap = Acc()
        self.laps_done = 0
        self.last_lap_trigger = None
        self.vam = None
        self.grade = None
        self._last_tick = None
        self._still_s = 0
        self._np_ring = array("H", [0] * NP_WINDOW)
        self._np_i = 0
        self._np_k = 0
        self._np_sum = 0
        self._w_ms = 0            # running ms counted for per-second sums (capped per tick)
        self._w_s = 0             # ... whole seconds of it given out (decision 174)
        self._g_dist = array("i", [0] * GRADE_RING)   # odometer mm
        self._g_alt = array("f", [0.0] * GRADE_RING)
        self._g_i = 0
        self._g_k = 0
        self._odo_mm = 0          # distance since boot, any state (grade base)
        self._alt_s = None        # smoothed altitude; None while no source is fresh
        self._alt_c = None        # the same for ascent: kept through a gap of its source
        self._alt_ref = None      # hysteresis reference (on _alt_c)
        self._alt_baro = False
        self._fix_lat = None
        self._fix_lon = None
        self._wheel_revs = None   # wheel_revs at the last tick that saw it
        self._revs_at = 0         # ticks when that count last moved (or was first seen)
        self._wheel_at = None     # ticks when a wheel sensor was last heard
        self._moved_at = None     # ticks when the wheel last gave distance
        self._cand_mm = 0         # GNSS mm since then, while the sensor is still heard
        self._gap_silent = False  # the wheel sensor is silent (a gap is open)
        self._gap_mm = 0          # GNSS mm of the gap, kept back
        self._gap_done = 0        # GNSS mm of the gap, already counted
        self._witness = 0         # recent seconds in which GNSS saw the wheel's movement
        self._gap_fix = True      # GNSS had a fix all through the open gap
        self._gap_seen = 0        # mm GNSS speed x time saw in the gap
        self._cand_seen = 0       # the same since the wheel last moved, while still heard
        self.wheel_refused = 0    # revolution steps refused as impossible
        self.kcal_source = None
        self.types = Selector(profile)   # the ride's type and who set it
        self.votes = None         # fn() -> [(sensor id, type key, moving)], or None
        self._getters = self._build_getters()

    # ---- listeners ----
    def _emit(self, ev):
        for fn in self.listeners:
            try:
                fn(ev, self)
            except Exception as e:  # noqa: BLE001 - the stats task must keep running
                self.listener_error = e
                if not compat.MICROPYTHON and getattr(self, "raise_listener_errors", False):
                    raise

    # ---- timer ----
    def start(self):
        if self.state != STOPPED:
            return
        utc = self.tel.utc()
        self.total.reset(utc)
        self.lap_acc.reset(utc)
        self.prev_lap.reset(utc)
        self.laps_done = 0
        self.last_lap_trigger = None
        self._np_i = self._np_k = self._np_sum = 0
        self._np_ring = array("H", [0] * NP_WINDOW)     # no samples of the ride before
        self._w_ms = self._w_s = 0
        if self._alt_s is None:
            self._alt_c = None    # no altitude now: nothing from before the start counts
        self._alt_ref = self._alt_c
        self._still_s = 0
        self.started = True
        self.types.start()
        self.tel.indoor = self.indoor()
        lat, lon = self._pos()
        self.total.start_lat = self.lap_acc.start_lat = lat
        self.total.start_lon = self.lap_acc.start_lon = lon
        self.state = RUNNING
        self._emit("start")

    # ---- ride type ----
    def indoor(self):
        return self.types.type == "indoor"

    def _pos(self):
        """(lat, lon) for the ride's figures: nothing on an indoor ride."""
        if self.types.type == "indoor":
            return None, None
        return self.tel.get("lat"), self.tel.get("lon")

    def set_type(self, key):
        """The rider picks the type of the ride that is on. -> True when it
        changed."""
        if self.state == STOPPED or not self.types.choose(key):
            return False
        self._type_changed()
        return True

    def _type_changed(self):
        self.tel.indoor = self.indoor()
        self._emit("type")

    def pause(self):
        if self.state == RUNNING:
            self.state = PAUSED
            self._emit("pause")
        elif self.state == AUTOPAUSED:
            # a manual pause during an auto-pause stays paused (no auto-resume)
            self.state = PAUSED
            self._emit("pause")

    def resume(self):
        if self.state in (PAUSED, AUTOPAUSED):
            self.state = RUNNING
            self._still_s = 0
            self._emit("resume")

    def toggle(self):
        if self.state == STOPPED:
            self.start()
        elif self.state in (RUNNING, AUTOPAUSED):
            # C while auto-paused pauses (review 261228-ux-review-2 U1): the rider
            # stopping at a cafe expects the timer to stay stopped while walking
            self.pause()
        else:
            self.resume()

    def lap(self):
        if self.state == STOPPED:
            return
        self._close_lap(LAP_MANUAL, 0)

    def stop(self):
        if self.state == STOPPED:
            return
        self._close_lap(LAP_END, 0)
        self.total.end_utc = self.tel.utc()
        self.total.end_lat, self.total.end_lon = self._pos()
        self.state = STOPPED
        self._emit("stop")

    def _close_lap(self, trigger, carry_mm):
        a = self.lap_acc
        a.trigger = trigger
        a.index = self.laps_done
        a.end_utc = self.tel.utc()
        a.end_lat, a.end_lon = self._pos()
        a.dist_mm -= carry_mm
        self.laps_done += 1
        self.last_lap_trigger = trigger
        # swap the accumulators: no allocation per lap
        self.prev_lap, self.lap_acc = a, self.prev_lap
        self._emit("lap")
        b = self.lap_acc
        b.reset(a.end_utc, carry_mm)
        b.start_lat = a.end_lat
        b.start_lon = a.end_lon
        b.alt_first = self._alt_s
        b.alt_last = self._alt_s

    # ---- 1 Hz ----
    def tick(self):
        tel = self.tel
        p = self.profile
        now = tel.clock.ticks_ms()
        if self._last_tick is None:
            dt = 1000
        else:
            dt = compat.ticks_diff(now, self._last_tick)
            if dt < 0:
                dt = 0
        self._last_tick = now
        tel.expire()
        utc = tel.utc()

        types = self.types
        if self.state == STOPPED:
            types.idle()              # no ride: the default, as the profile has it now
        indoor = types.type == "indoor"
        if tel.indoor != indoor:
            tel.indoor = indoor
        spd = tel.get("speed")
        hr = tel.get("hr")
        cad = tel.get("cadence")
        pwr = tel.get("power")
        lat = tel.get("lat")
        lon = tel.get("lon")
        if lat is not None:
            self.sun.set_position(lat, lon)
        act = spd                     # what auto-pause and moving time go by
        if indoor:
            # nothing from GNSS: no position for the distance or the laps,
            # and without a wheel speed the pedals say whether the ride is on
            lat = lon = None
            if spd is None and (pwr is not None or cad is not None):
                act = 0.0
                if (pwr or 0) > 0 or (cad or 0) > 0:
                    # above the pause and resume speeds, whatever they are set to
                    act = (max(p.auto_pause_kmh, p.auto_resume_kmh) + 1.0) / 3.6
                    if act < INDOOR_ACTIVE:
                        act = INDOOR_ACTIVE

        step_mm = self._distance_step(now, dt, spd, lat, lon)
        self._odo_mm += step_mm
        self._altitude()
        self._auto_pause(act)

        running = self.state == RUNNING
        if running and self.votes is not None and types.source == "default":
            # a paired sensor that carries a ride type and has been present
            # sets the type (decision 261230-182100-161)
            try:
                v = self.votes()
            except Exception as e:  # noqa: BLE001 - a sensor list must not stop the ride
                self.listener_error = e
                v = None
            if v and types.tick(True, v, tel.get("lat"), tel.get("lon")):
                self._type_changed()
        if self.state != STOPPED:
            self.total.elapsed_ms += dt
            self.lap_acc.elapsed_ms += dt
        if running:
            self._accumulate(dt, step_mm, spd, hr, cad, pwr, utc, lat, lon, act)
        if self._grade_update(spd):
            tel.put("grade", self.grade)
        tel.sample(p)
        if running:
            self._emit("tick")
            lap_len = p.auto_lap_m
            if lap_len and self.lap_acc.dist_mm >= lap_len * 1000:
                carry = self.lap_acc.dist_mm - int(lap_len * 1000)
                self._close_lap(LAP_DISTANCE, carry)

    def _distance_step(self, now, dt, spd, lat, lon):
        """Distance moved since the last tick in mm (trip.c rules, with the
        gap rules of decision 261230-121200-124).

        The wheel first: new revolutions x circumference, or speed x time for
        a source without a revolution count. Revolutions that would mean more
        than WHEEL_MAX_MPS since the count last moved are refused. GNSS steps
        count for a rider without a wheel sensor. While a wheel sensor that
        was there is silent they are kept back for WHEEL_HOLDOFF_MS: if the
        sensor returns within that time and its count covers the gap, the
        wheel's distance is used, otherwise the GNSS distance is; either way
        the gap's distance is counted once.
        """
        tel = self.tel
        revs = tel.get("wheel_revs")
        wspd = tel.get("wheel_speed")
        heard = True
        wheel = 0
        if revs is not None:
            base = self._wheel_revs
            self._wheel_revs = revs
            if base is None or revs < base or self._wheel_at is None or \
                    compat.ticks_diff(now, self._wheel_at) > REVS_KEEP_MS:
                # the first count, or the first after a silence too long to
                # trust the difference (a sensor restarted in between): a
                # baseline only
                self._revs_at = now
            elif revs != base:
                circ = tel.get("wheel_mm") or self.profile.wheel_mm
                wheel = (revs - base) * circ
                span = compat.ticks_diff(now, self._revs_at)
                if span < dt:
                    span = dt
                self._revs_at = now
                if wheel > WHEEL_MAX_MPS * (span + WHEEL_SLACK_MS):
                    self.wheel_refused += 1         # faster than any wheel turns
                    wheel = 0
        elif wspd is None:
            heard = False
        elif self._wheel_revs is None:
            # a wheel source that sends no revolution count: speed x time
            wheel = int(wspd * (dt if dt < TICK_CAP_MS else TICK_CAP_MS))
        g = 0
        if lat is None or lon is None:
            self._fix_lat = None
        else:
            plat = self._fix_lat
            plon = self._fix_lon
            self._fix_lat = lat
            self._fix_lon = lon
            if plat is not None and not wheel:
                gs = tel.get("gnss_speed")
                if gs is None:
                    gs = spd
                if gs is None or gs >= GPS_MIN_SPEED:
                    d = haversine_m(plat, plon, lat, lon)
                    if 0 < d < GPS_MAX_STEP_M:
                        g = int(d * 1000)
        if heard:
            self._wheel_at = now
        # what GNSS speed saw this tick (mm), None without a fix and a speed
        gs = tel.get("gnss_speed") if lat is not None else None
        seen = None if gs is None else int(gs * (dt if dt < TICK_CAP_MS else TICK_CAP_MS))
        if wheel:
            if self._gap_silent:
                # back after a silence: the wheel's count for the gap if it
                # covers at least half of what GNSS saw, else the GNSS distance;
                # less what GNSS already added
                tot = self._gap_mm + self._gap_done
                if wheel * 2 < tot:
                    wheel = tot
                elif self._witness >= WITNESS_MIN and self._gap_fix and \
                        wheel > 2 * (tot if tot > self._gap_seen else self._gap_seen) + GAP_SLACK_MM:
                    # GNSS, which followed the wheel before the gap and kept
                    # its fix through it, saw far less: a counter that
                    # restarted near its wrap, not revolutions (decision
                    # 261230-220200-175; review sens-8)
                    self.wheel_refused += 1
                    wheel = tot
                wheel -= self._gap_done
                if wheel < 0:
                    wheel = 0
                self._gap_silent = False
            elif seen is not None and seen * 2 >= wheel:
                if self._witness < WITNESS_MAX:
                    self._witness += 1          # GNSS sees the wheel's movement
            else:
                self._witness = self._witness - 2 if self._witness > 2 else 0
            self._gap_mm = 0
            self._gap_done = 0
            self._cand_mm = 0
            self._cand_seen = 0
            self._moved_at = now
            return wheel
        if self._wheel_at is None:
            return g                                # no wheel sensor this ride
        if heard:
            if self._gap_silent:
                # heard again without new distance (a stop during the gap):
                # what GNSS saw of the gap counts
                step = self._gap_mm
                self._gap_mm = 0
                self._gap_done = 0
                self._gap_silent = False
                self._cand_mm = 0
                self._cand_seen = 0
                self._moved_at = now
                return step
            # between two revolutions, standing, or the store still holding
            # the values of a sensor that has just gone silent: remember what
            # GNSS sees, for the last case
            self._cand_mm += g
            if seen:
                self._cand_seen += seen
            return 0
        if not self._gap_silent:
            self._gap_silent = True
            self._gap_fix = True
            self._gap_seen = 0
            if self._moved_at is not None and \
                    compat.ticks_diff(now, self._moved_at) <= WHEEL_CAND_MS:
                self._gap_mm = self._cand_mm        # it went silent while moving
                self._gap_seen = self._cand_seen
            self._cand_mm = 0
            self._cand_seen = 0
        if seen is None:
            self._gap_fix = False
        elif self._gap_seen < GAP_DONE_CAP:
            self._gap_seen += seen
        self._gap_mm += g
        if compat.ticks_diff(now, self._wheel_at) < WHEEL_HOLDOFF_MS:
            return 0
        step = self._gap_mm
        self._gap_mm = 0
        if self._gap_done < GAP_DONE_CAP:
            self._gap_done += step
        return step

    def _altitude(self):
        tel = self.tel
        a = tel.get("baro_alt")
        baro = a is not None
        if not baro:
            a = tel.get("alt")
        if a is None:
            # every altitude source is stale (3 s): no smoothed altitude either,
            # so grade, VAM and ascent stop instead of running on the last value
            # (finding 22c); the grade ring starts again when one returns
            self._alt_s = None
            self._g_k = 0
            return
        k = ALT_ALPHA_BARO if baro else ALT_ALPHA_GNSS
        if self._alt_c is None or baro != self._alt_baro:
            # the first altitude, or the other source: its offset is not a climb
            self._alt_s = self._alt_c = float(a)
            self._alt_baro = baro
            self._alt_ref = self._alt_c
            return
        # ascent goes on from where the same source left off, so what was
        # climbed in a gap is counted when it returns (independent review
        # 261230 sens-3: a 4 s gap every 30 s lost 40 % of a climb)
        self._alt_c += k * (a - self._alt_c)
        if self._alt_s is None:
            self._alt_s = float(a)      # grade and VAM start again at the new value
        else:
            self._alt_s += k * (a - self._alt_s)

    def altitude_reset(self):
        """The altitude scale has changed (a barometer calibration): the
        filters start again from the next value, and the step is neither
        ascent nor descent."""
        self._alt_s = None
        self._alt_c = None
        self._g_k = 0

    def _accumulate(self, dt, step_mm, spd, hr, cad, pwr, utc, lat, lon, act=None):
        p = self.profile
        if act is None:
            act = spd
        moving = act is not None and act >= MOVING_MIN
        # the tick's samples stand for the time since the tick before, in whole
        # seconds of the running time (rounded as it adds up, at most
        # TICK_CAP_MS a tick): a late tick counts its two seconds, jitter of a
        # few ms none (external review 261230 finding 20b, decision
        # 261230-220100-174)
        self._w_ms += dt if dt < TICK_CAP_MS else TICK_CAP_MS
        ws = (self._w_ms + 500) // 1000 - self._w_s
        self._w_s += ws
        if self._w_s >= 1000000:
            self._w_s -= 1000000
            self._w_ms -= 1000000000
        temp = self.tel.get("temp")
        bal = self.tel.get("balance")
        # ascent / descent with hysteresis on the smoothed altitude
        up = 0.0
        down = 0.0
        alt = self._alt_s
        if alt is not None:
            ca = self._alt_c
            if self._alt_ref is None:
                self._alt_ref = ca
            hyst = ASCENT_HYST_BARO if self._alt_baro else ASCENT_HYST_GNSS
            if ca >= self._alt_ref + hyst:
                up = ca - self._alt_ref
                self._alt_ref = ca
            elif ca <= self._alt_ref - hyst:
                down = self._alt_ref - ca
                self._alt_ref = ca
        # normalised power: 30 s rolling mean of the running seconds with power
        x4 = None
        if pwr is not None:
            pi = int(pwr + 0.5)
            if pi < 0:
                pi = 0
            if pi > 65535:
                pi = 65535
            r = self._np_ring
            for _ in range(ws):
                self._np_sum += pi - r[self._np_i]
                r[self._np_i] = pi
                self._np_i = (self._np_i + 1) % NP_WINDOW
                if self._np_k < NP_WINDOW:
                    self._np_k += 1
            if ws and self._np_k == NP_WINDOW:
                m = self._np_sum / NP_WINDOW
                x4 = m * m * m * m
        # calories (health.c kcal_second), per second of the tick. An estimate
        # must not cost the record: a value that cannot be turned into an
        # integer (a profile number that is not finite, external review
        # 261230 finding 08b) gives no calories for this second
        try:
            if pwr is not None:
                mk = int(pwr * 1000 / 990.0 + 0.5)
                self.kcal_source = "power"
            elif hr is not None and hr > 0:
                per_min = keytel_kcal_min(hr, p.weight_kg or 75.0, p.age(utc), p.sex == "f")
                mk = int(per_min * 1000 / 60.0 + 0.5)
                self.kcal_source = "hr"
            elif spd is not None:
                mk = int(met_for_speed(spd * 3.6) * (p.weight_kg or 75.0) * 1000 / 3600.0 + 0.5)
                self.kcal_source = "speed"
            else:
                mk = 0
                self.kcal_source = None
        except (OverflowError, ValueError):
            mk = 0
            self.kcal_source = None
        hz = zones.zone_of("hr", hr, p) if hr is not None else None
        pz = zones.zone_of("power", pwr, p) if pwr is not None else None
        for a in (self.total, self.lap_acc):
            a.timer_ms += dt
            if moving:
                a.moving_ms += dt
            a.dist_mm += step_mm
            a.end_utc = utc
            if a.start_lat is None and lat is not None:
                a.start_lat = lat
                a.start_lon = lon
            if spd is not None and spd > a.speed_max:
                a.speed_max = spd
            if hr is not None and hr > 0:
                h = int(hr + 0.5)
                a.hr_sum += h * ws
                a.hr_n += ws
                if h > a.hr_max:
                    a.hr_max = h
                if a.hr_min == 0 or h < a.hr_min:
                    a.hr_min = h
            if cad is not None:
                c = int(cad + 0.5)
                a.cad_sum += c * ws
                a.cad_n += ws
                if c > 0:
                    a.cad_nz += ws
                if c > a.cad_max:
                    a.cad_max = c
            if pwr is not None:
                w = int(pwr + 0.5)
                a.pwr_sum += w * ws
                a.pwr_n += ws
                if w > 0:
                    a.pwr_nz += ws
                if w > a.pwr_max:
                    a.pwr_max = w
                a.work_j += w * ws
            if x4 is not None:
                a.np_n += ws
                a.np_mean4 += (x4 - a.np_mean4) * ws / a.np_n
            a.mkcal += mk * ws
            a.ascent += up
            a.descent += down
            if alt is not None:
                if a.alt_max is None or alt > a.alt_max:
                    a.alt_max = alt
                if a.alt_min is None or alt < a.alt_min:
                    a.alt_min = alt
                if a.alt_first is None:
                    a.alt_first = alt
                    a.grade_dist0 = a.dist_mm
                a.alt_last = alt
            if temp is not None:
                a.temp_sum += temp * ws
                a.temp_n += ws
                if a.temp_max is None or temp > a.temp_max:
                    a.temp_max = temp
                if a.temp_min is None or temp < a.temp_min:
                    a.temp_min = temp
            if bal is not None:
                a.bal_sum += int(bal + 0.5) * ws
                a.bal_n += ws
            if hz is not None:
                a.hr_zone_s[hz] += ws
            if pz is not None:
                a.power_zone_s[pz] += ws

    def _auto_pause(self, spd):
        """ride.c ride_speed(): pause after 3 s below the pause speed, resume
        above the resume speed (never below the pause speed). Nothing is
        accumulated while auto-paused, distance included (as Garmin)."""
        p = self.profile
        if not p.auto_pause:
            self._still_s = 0
            if self.state == AUTOPAUSED:
                # switched off during an auto-pause (the menu is used at a
                # standstill): the ride runs again at once, whatever the speed,
                # as it would have with the setting off (external review
                # 261230 finding 09a)
                self.state = RUNNING
                self._emit("autoresume")
            return
        if spd is None:
            self._still_s = 0
            return
        kmh = spd * 3.6
        if self.state == RUNNING:
            if kmh < p.auto_pause_kmh:
                self._still_s += 1
                if self._still_s >= AUTO_PAUSE_S:
                    self.state = AUTOPAUSED
                    self._emit("autopause")
            else:
                self._still_s = 0
        elif self.state == AUTOPAUSED and kmh > p.auto_resume_kmh and kmh >= p.auto_pause_kmh:
            self.state = RUNNING
            self._still_s = 0
            self._emit("autoresume")

    def _grade_update(self, spd):
        """Grade over a >= 30 m base line of the smoothed altitude; VAM over 30 s.

        Returns True when a new grade was computed.
        """
        alt = self._alt_s
        if alt is None:
            self.grade = None
            self.vam = None
            return False
        i = self._g_i
        self._g_dist[i] = self._odo_mm
        self._g_alt[i] = alt
        self._g_i = (i + 1) % GRADE_RING
        if self._g_k < GRADE_RING:
            self._g_k += 1
        n = self._g_k
        # VAM: altitude change over the ring span, m/h, while moving
        if n >= 10 and spd is not None and spd >= MOVING_MIN:
            j = (self._g_i - n) % GRADE_RING
            self.vam = (alt - self._g_alt[j]) * 3600.0 / (n - 1)
        else:
            self.vam = None
        if spd is None or spd < MOVING_MIN:
            # standing still: keep the last grade, the store times it out
            return False
        g = None
        for back in range(1, n):
            j = (i - back) % GRADE_RING
            d = self._odo_mm - self._g_dist[j]
            if d >= GRADE_BASE_M * 1000:
                g = (alt - self._g_alt[j]) * 100000.0 / d
                break
        if g is not None:
            if g > 40.0:
                g = 40.0
            elif g < -40.0:
                g = -40.0
            self.grade = g
            return True
        return False

    # ---- values for sources ----
    def _build_getters(self):
        g = {}

        def lapf(name):
            return lambda: getattr(self.lap_acc, name)()

        def prevf(name):
            return lambda: getattr(self.prev_lap, name)() if self.laps_done else None

        g["ride_time"] = lambda: self.total.timer_s
        g["elapsed"] = lambda: self.total.elapsed_s
        g["moving_time"] = lambda: self.total.moving_s
        g["distance"] = lambda: self.total.distance
        g["speed_avg"] = lambda: self.total.speed_avg()
        g["speed_avg_moving"] = lambda: self.total.speed_avg_moving()
        g["speed_max"] = lambda: self.total.speed_max if self.total.timer_ms else None
        g["hr_avg"] = lambda: self.total.hr_avg()
        g["hr_max"] = lambda: self.total.hr_max or None
        g["cadence_avg"] = lambda: self.total.cad_avg()
        g["cadence_avg0"] = lambda: self.total.cad_avg0()
        g["cadence_max"] = lambda: self.total.cad_max or None
        g["power_avg"] = lambda: self.total.pwr_avg()
        g["power_avg_nz"] = lambda: self.total.pwr_avg_nz()
        g["power_max"] = lambda: self.total.pwr_max or None
        g["np"] = lambda: self.total.np()
        g["if"] = lambda: self._if(self.total)
        g["tss"] = lambda: self._tss(self.total)
        g["kj"] = lambda: self.total.kj()
        g["calories"] = lambda: self.total.kcal()
        g["kcal_h"] = lambda: self.total.kcal() * 3600000.0 / self.total.timer_ms if self.total.timer_ms >= 60000 else None
        g["ascent"] = lambda: self.total.ascent
        g["descent"] = lambda: self.total.descent
        g["alt_max"] = lambda: self.total.alt_max
        g["alt_min"] = lambda: self.total.alt_min
        g["grade"] = lambda: self.grade
        g["vam"] = lambda: self.vam
        g["temp_avg"] = lambda: self.total.temp_avg()
        g["temp_max"] = lambda: self.total.temp_max
        g["temp_min"] = lambda: self.total.temp_min
        g["balance_avg"] = lambda: self.total.balance_avg()
        g["laps"] = lambda: self.laps_done + 1 if self.started else 0
        g["hr_zone_time"] = lambda: self._zone_time("hr")
        g["power_zone_time"] = lambda: self._zone_time("power")
        g["lap_time"] = lambda: self.lap_acc.timer_s
        g["lap_elapsed"] = lambda: self.lap_acc.elapsed_s
        g["lap_distance"] = lambda: self.lap_acc.distance
        g["lap_speed_avg"] = lapf("speed_avg")
        g["lap_speed_max"] = lambda: self.lap_acc.speed_max if self.lap_acc.timer_ms else None
        g["lap_hr_avg"] = lapf("hr_avg")
        g["lap_hr_max"] = lambda: self.lap_acc.hr_max or None
        g["lap_cadence_avg"] = lapf("cad_avg")
        g["lap_power_avg"] = lapf("pwr_avg")
        g["lap_power_max"] = lambda: self.lap_acc.pwr_max or None
        g["lap_np"] = lapf("np")
        g["lap_kj"] = lapf("kj")
        g["lap_calories"] = lapf("kcal")
        g["lap_ascent"] = lambda: self.lap_acc.ascent
        g["lap_descent"] = lambda: self.lap_acc.descent
        g["lap_grade"] = lapf("avg_grade")
        g["prev_lap_time"] = lambda: self.prev_lap.timer_s if self.laps_done else None
        g["prev_lap_distance"] = lambda: self.prev_lap.distance if self.laps_done else None
        g["prev_lap_speed_avg"] = prevf("speed_avg")
        g["prev_lap_hr_avg"] = prevf("hr_avg")
        g["prev_lap_power_avg"] = prevf("pwr_avg")
        g["prev_lap_np"] = prevf("np")
        g["prev_lap_cadence_avg"] = prevf("cad_avg")
        return g

    def names(self):
        return sorted(self._getters)

    def get(self, name):
        f = self._getters.get(name)
        if f is None:
            return None
        return f()

    def _if(self, a):
        np_ = a.np()
        ftp = self.profile.ftp
        return np_ / ftp if np_ is not None and ftp else None

    def _tss(self, a):
        np_ = a.np()
        ftp = self.profile.ftp
        if np_ is None or not ftp:
            return None
        f = np_ / ftp
        return a.timer_ms / 1000.0 * np_ * f / (ftp * 3600.0) * 100.0

    def _zone_time(self, kind):
        """Ride time spent in the zone the current reading is in."""
        tel = self.tel
        v = tel.get("hr" if kind == "hr" else "power")
        z = zones.zone_of(kind, v, self.profile)
        if z is None:
            return None
        arr = self.total.hr_zone_s if kind == "hr" else self.total.power_zone_s
        return arr[z]
