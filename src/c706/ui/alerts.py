# SPDX-License-Identifier: GPL-3.0-or-later
"""Rider alerts: compact banners for what the rider must notice without
looking for it (UX review H1, H2, M2; decision 26).

Alerts(app).poll(now) runs on the app's poll frames and checks once a second:

  storage     no storage at all, or the ride is on and the recorder is not
              writing (failed to open, gave up after write errors): a
              persistent banner (B or a tap closes it; it comes back after
              STORAGE_REPEAT_MS while the problem lasts) and a mark in the
              status bar; closed when the problem ends
  paused      the ride is paused by hand and the fastest speed source (speed
              sensor, GNSS) stays above PAUSE_KMH for PAUSE_S seconds: a
              persistent "Ride paused" / "Press C to resume" banner (setting
              pause_warning). A manual pause never resumes by itself (owner,
              decision 261228-130853-30); this tells the rider instead.
  moving      the same before the start, above START_KMH for START_S
              seconds: "Moving, ride not started" / "Press C to start"
              (setting moving_prompt)
              Both close when the ride runs (or ends), when the rider has been
              below the speed for STILL_S seconds, or by B / a tap; closed by
              the rider, they come back after QUIET_MS (START_QUIET_MS) if the
              rider is still moving. The key label is the key of the
              "start_pause" action (c706.controls.KEY_ACTIONS). Sound cue
              "reminder" (category Reminders).
  sensors     a paired sensor that was connected stays lost for
              SENSOR_GRACE_S seconds: the loss is announced, at most once per
              sensor in SENSOR_RATE_MS, so a sensor that drops in and out
              stays quiet (owner, 2026-12-29). One decision makes the banner
              (setting alert_sensors) and the sound cue "sensor_lost"
              (category Sensors, off by default; the cue's own gap then
              limits all sensors together) together; "connected" follows
              only a lost banner (decision 261229-091551-58)
  gnss        while a ride is on, the fix is gone for GNSS_LOST_S seconds,
              and when it is back after that (setting alert_gnss)
  e-bike      the battery of a paired e-bike (ANT+ LEV, channel
              ebike_battery) falls to EBIKE_LOW (20, 10) %: one banner per
              step, again only after the battery was 5 % above it (setting
              alert_sensors; sound cue "sensor_battery")
  (battery banners at 20, 10 and 5 % come from c706.power, setting
              alert_battery)

Sensor losses are debounced and rate-limited per sensor; every banner goes through app.alert(),
which queues banners, places them over the least critical fields and asks for
the sound cue (App.sound -> c706.sound, which applies the sound settings).
State is kept in plain ints and small dicts; a poll with nothing new
allocates nothing beyond what the sources return.
"""

from c706 import compat
from c706 import input as I

POLL_MS = 1000
RATE_MS = 60000
# moving reminders (decision 261228-130853-30). 6 km/h is above walking and
# pushing pace (3-5 km/h), so walking the bike through a station or a cafe
# while paused stays quiet; 10 s rides out GNSS speed spikes at a standstill
# and rolling a few metres, and is about 17 m of riding at 6 km/h before the
# warning. Before the start 8 km/h for 20 s (decision 26): nothing is lost
# yet that a later press would not catch, and carrying the unit or GNSS
# warm-up should not raise it.
PAUSE_KMH = 6.0
PAUSE_S = 10
START_KMH = 8.0
START_S = 20
STILL_S = 5               # this long at or below the speed ends a moving spell
QUIET_MS = 120000         # paused: again 2 min after the rider closed the banner
START_QUIET_MS = 300000   # not started: again after 5 min
MOVING_KMH = START_KMH    # (names of decision 26)
MOVING_S = START_S
PAUSED_TITLE = "Ride paused"
START_TITLE = "Moving, ride not started"
GNSS_LOST_S = 10
SENSOR_GRACE_S = 10       # a loss shorter than this raises nothing (banner or sound)
SENSOR_RATE_MS = 300000   # one announced loss per sensor in 5 min
STORAGE_REPEAT_MS = 600000
EBIKE_LOW = (20, 10)      # e-bike battery percent steps that are announced
EBIKE_REARM = 5           # ... again once the battery was this much above the step

KIND_NAMES = {
    "hr": "Heart rate sensor", "power": "Power meter", "csc": "Speed / cadence sensor",
    "speed": "Speed sensor", "cadence": "Cadence sensor", "shifting": "Shifting",
    "ebike": "E-bike",
    "di2": "Shifting",
}

NO_STORAGE = "No storage: rides are not recorded"
NOT_RECORDING = "Not recording: storage error"


def start_key():
    """Label of the key that starts, pauses and resumes the ride ("C")."""
    try:
        from c706.controls import KEY_ACTIONS
        return I.KEY_NAMES[KEY_ACTIONS["start_pause"][0]]
    except (ImportError, KeyError, IndexError):
        return I.KEY_NAMES[I.KEY_C]


class Reminder:
    """One moving reminder: counts seconds above a speed while its ride state
    lasts and raises a persistent banner (see the module docstring)."""

    def __init__(self, key, kmh, secs, quiet_ms, title, verb):
        self.key = key
        self.kmh = kmh
        self.secs = secs
        self.quiet_ms = quiet_ms
        self.title = title
        self.verb = verb
        self.text = None
        self.fast_s = 0
        self.slow_s = 0
        self.shown = False
        self.closed_ms = None      # when the rider closed it (B or a tap)
        self.raised = 0            # banners raised (tests, status)

    def reset(self, app):
        if self.shown:
            app.clear_alert(self.key)
        self.shown = False
        self.fast_s = 0
        self.slow_s = 0
        self.closed_ms = None

    def step(self, app, now, active, kmh):
        """One second; active: the ride state and setting call for it;
        kmh: the fastest speed source, None without any."""
        if not active:
            if self.shown or self.fast_s or self.closed_ms is not None:
                self.reset(app)
            return
        if kmh is not None and kmh > self.kmh:
            self.fast_s += 1
            self.slow_s = 0
        else:
            self.slow_s += 1
            if self.slow_s >= STILL_S:
                # stopped: this moving spell is over, so is its banner
                self.fast_s = 0
                if self.shown:
                    app.clear_alert(self.key)
                    self.shown = False
        if self.shown and not app.alert_shown(self.key):
            self.shown = False                 # closed by the rider
            self.closed_ms = now
        if self.shown or self.fast_s < self.secs:
            return
        if self.closed_ms is not None and compat.ticks_diff(now, self.closed_ms) < self.quiet_ms:
            return
        if self.text is None:
            self.text = "Press %s to %s" % (start_key(), self.verb)
        self.shown = True
        self.closed_ms = None
        self.raised += 1
        app.alert(self.key, self.title, self.text, kind="warn", persistent=True,
                  sound="reminder")


class Alerts:
    def __init__(self, app):
        self.app = app
        self._t = None
        self._last = {}            # key -> ms of its last banner
        self._ebike_step = 0       # steps of EBIKE_LOW already announced (0: none)
        self._sens = {}            # sensor key -> last state
        self._sens_lost = {}       # sensor key -> True after a lost banner
        self._sens_down = {}       # sensor key -> ms it went from connected to lost
        self._fix = None           # last fix state while riding
        self._nofix_s = 0
        self._gnss_lost = False
        self.paused = Reminder("paused", PAUSE_KMH, PAUSE_S, QUIET_MS, PAUSED_TITLE, "resume")
        self.moving = Reminder("moving", START_KMH, START_S, START_QUIET_MS, START_TITLE, "start")
        self.storage = None       # current storage problem text, or None
        self._storage_ms = None    # when its banner was last raised

    # ------------------------------------------------------------ helpers

    def _rate_ok(self, key, now, rate=RATE_MS):
        t = self._last.get(key)
        if t is not None and compat.ticks_diff(now, t) < rate:
            return False
        self._last[key] = now
        return True

    def _setting(self, key):
        try:
            return self.app.settings.get(key)
        except (KeyError, AttributeError):
            return True

    # ------------------------------------------------------------ poll

    def poll(self, now):
        if self._t is not None and compat.ticks_diff(now, self._t) < POLL_MS:
            return
        self._t = now
        self.check_storage(now)
        self.check_moving(now)
        banners = bool(self._setting("alert_sensors"))
        if banners or self._setting("sound_sensor"):
            self.check_sensors(now, banners)
        if banners:
            self.check_ebike()
        if self._setting("alert_gnss"):
            self.check_gnss(now)

    def check_ebike(self):
        """E-bike battery low: one banner per step of EBIKE_LOW on the way down."""
        v = self.app.tel.get("ebike_battery")
        if v is None:
            return
        lvl = 0                       # the deepest step the battery is at or under
        for i in range(len(EBIKE_LOW)):
            if v <= EBIKE_LOW[i]:
                lvl = i + 1
        told = self._ebike_step
        if lvl > told:
            self._ebike_step = lvl
            self.app.alert("ebike_bat", "E-bike battery %d %%" % v, "", kind="warn",
                           sound="sensor_battery")
        elif told and v >= EBIKE_LOW[told - 1] + EBIKE_REARM:
            self._ebike_step = lvl    # charged past the step: it is announced again

    def check_storage(self, now):
        app = self.app
        prob = app.storage_problem()
        if prob is None:
            if self.storage is not None:
                app.clear_alert("storage")
            self.storage = None
            self._storage_ms = None
            return
        again = self._storage_ms is not None and \
            compat.ticks_diff(now, self._storage_ms) >= STORAGE_REPEAT_MS
        if prob != self.storage or (again and not app.alert_shown("storage")):
            self.storage = prob
            self._storage_ms = now
            app.alert("storage", prob, "", kind="alert", persistent=True, sound="storage")

    def speed_kmh(self):
        """Fastest of the speed sources (speed, wheel sensor, GNSS) in km/h,
        None when none has a value: any one of them moving is moving."""
        tel = self.app.tel
        best = None
        for ch in ("speed", "wheel_speed", "gnss_speed"):
            v = tel.get(ch)
            if v is not None and (best is None or v > best):
                best = v
        return None if best is None else best * 3.6

    def check_moving(self, now):
        app = self.app
        st = app.ride.state
        kmh = self.speed_kmh()
        # (not while a popup is open: the End ride popup pauses the ride; nor
        # over a menu, where C selects a row instead of doing what the
        # reminder says: it comes once the menu is closed, finding 23a)
        quiet = app.popup is not None or bool(getattr(app, "stack", None))
        self.paused.step(app, now, st == "paused" and not quiet and
                         bool(self._setting("pause_warning")), kmh)
        self.moving.step(app, now, st == "stopped" and not quiet and
                         bool(self._setting("moving_prompt")), kmh)

    def check_sensors(self, now, banners=True):
        app = self.app
        summ = getattr(app.status, "summary", None)
        lst = summ.get("sensors") if summ else None
        if not lst:
            return
        down = self._sens_down
        for i in range(len(lst)):
            s = lst[i]
            key = s.get("id", i)
            st = s.get("state")
            prev = self._sens.get(key)
            if st != prev:
                self._sens[key] = st
                if st == "lost" and prev == "connected":
                    down[key] = now
                elif st == "connected":
                    down.pop(key, None)
                    if self._sens_lost.get(key):
                        self._sens_lost[key] = False
                        if banners:
                            app.alert("sensor:%s" % (key,), self._name(s) + " connected", "",
                                      kind="ok")
                elif st != "lost" and st != "searching" and st != "connecting":
                    # standby, forgotten: not a loss. A reconnect attempt is
                    # still one: if it fails the sensor is announced (finding 22a)
                    down.pop(key, None)
            t = down.get(key)
            if t is None or compat.ticks_diff(now, t) < SENSOR_GRACE_S * 1000:
                continue
            del down[key]                      # decided: announce now or stay quiet
            if not self._rate_ok("lost:%s" % (key,), now, SENSOR_RATE_MS):
                continue
            # the one announcement: banner and sound together (the sound
            # settings still gate the cue, c706.sound)
            if banners:
                self._sens_lost[key] = True
                # one banner key per sensor: with a shared key the second of
                # two sensors lost together replaced the first (finding 22a)
                app.alert("sensor:%s" % (key,), self._name(s) + " lost", "Searching",
                          kind="alert", sound="sensor_lost")
            else:
                app.sound("sensor_lost")

    @staticmethod
    def _name(s):
        return s.get("name") or KIND_NAMES.get(s.get("kind"), "Sensor")

    def check_gnss(self, now):
        app = self.app
        if app.ride.state == "stopped":
            self._fix = None
            self._nofix_s = 0
            self._gnss_lost = False
            return
        fix = app.tel.get("lat") is not None
        if fix:
            self._nofix_s = 0
            if self._gnss_lost:
                self._gnss_lost = False
                app.alert("gnss", "GNSS signal back", "", kind="ok")
        elif self._fix is not None or self._nofix_s:
            # lost after having had a fix in this ride
            self._nofix_s += 1
            if self._nofix_s == GNSS_LOST_S and not self._gnss_lost:
                self._gnss_lost = True
                # what still counts depends on a wheel sensor being there
                # (UX review 2 U3, finding 22e)
                wheel = app.tel.get("wheel_speed") is not None
                app.alert("gnss", "GNSS signal lost",
                          "Distance from the speed sensor only" if wheel
                          else "No distance or track for now",
                          kind="alert", sound="gnss_lost")
        if fix:
            self._fix = True
