# SPDX-License-Identifier: GPL-3.0-or-later
"""Power policy (docs/design/power.md; decisions 261228-105528-27 to -105531-27).

One PowerPolicy per App (app.power). The App calls:
    power.apply()            from App.apply_backlight(): set the backlight
    power.note_input(ev)     from App.handle(): any key, touch or remote event
    power.tick(now)          from App.frame(): cheap; real work once a second
    shutdown(app)            from App.power_off(): the ordered power-off sequence

Backlight. Levels in percent of full PWM (settings "backlight" by day,
"backlight_night" between sunset and sunrise when "auto_night" is on, and
"backlight_dim" after "backlight_timeout" seconds without a key, touch or
alert; 0 = no timeout). Dimming never goes below what the setting says (the
default dim level is not 0, so the data stays readable on a panel that may not
be transflective). Wake: any input, a new banner or popup (lap, notification,
warnings), a ride start / pause / resume / stop / lap, and wake(reason) for
callers such as turn cues. The rider's own B-hold "off" (app.backlight_on =
False) is kept until a key or touch, as before; alerts do not override it.
Night comes from telemetry.sun at the last GNSS position this power-on and
the profile's time zone; without a position it counts as day.

CPU (device only): c706sys.pm_configure(240, 80) through hal.cpu_pm() when
"cpu_power_save" is on (240/240 when off). See firmware/cmodules/c706sys.

GNSS: "gnss_power" normal | save is passed to app.gnss.request_power_mode()
($PAIR732 ALP mode, untested on the AG3352Q; devices/gnss.py).

Battery: a "Battery low" banner at 20, 10 and 5 % (gauge percent; setting
"alert_battery"; each once until the gauge rises 5 points above; not while a
supply is confirmed). Critical: a sustained
low battery (low_run(): the gauge at or below CRIT_PCT, or battery_mv at or
below CRIT_MV (an independent floor), for CRIT_HOLD_MS and
CRIT_SAMPLES distinct reports, counted over the run's newest CRIT_WINDOW) saves the ride through App.finish_ride(True), a
banner says so, and the unit powers off CRIT_OFF_MS later. Only a confirmed
supply whose voltage is not falling defers this, and never below CRIT_FLOOR_MV.
The thresholds are assumptions until the pack is known.

Power source (docs/design/power.md "Power source"; companion spec §6, offline
analysis of N74 1.156, 2026-12-28, unverified on this unit). Four separate
observations, none of which alone proves a cable:
    f0()            raw nRF F0 byte, its age and freshness. Stock ESP: raw 0 =
                    "Chargeing" (charging or full), non-zero = "No Charge";
                    raw 1 also occurs while plugged in.
    usb_host()      hal.usb_host(): a USB host sends frames (True/False/None).
    charge_state()  "charging" (fresh raw 0, charging or full), "no_charge"
                    (fresh non-zero), "unknown" (missing or stale).
    supply()        confirmed supply: "usb" (USB host present) or "charger"
                    (fresh raw 0 and a fresh voltage that is rising, or at or
                    above FULL_MV and not falling); None = not confirmed (the
                    unit may still be plugged in).
mv_trend() is the voltage change over the last TREND_WINDOW_MS.

Auto power-off: ride stopped, no input and no movement (speed under 1 km/h or
no speed) for "auto_off_min" minutes, no confirmed supply: a 30 s popup that
any key or the "Keep on" button cancels, then App.power_off().

Charging icon: the policy puts telemetry channel "charging" = True each second
while charge_state() is "charging" (as the stock ESP shows its icon only for
raw 0), None otherwise.

Power log ("power_log"): one CSV line every LOG_S seconds appended to
<root>/c706/logs/power.csv (rotated to power.1.csv at LOG_MAX bytes);
tools/power_summary.py turns it into drain rates and mA estimates.

Active on the C706 and in the simulator (hal.board "c706" / "sim"); on other
HALs (unit tests) only the level computation runs unless .enabled is set.
"""

from c706 import compat
from c706.compat import ticks_diff
from c706.config import BACKLIGHT_MIN

TICK_MS = 1000
WARN_MS = 30000              # auto power-off warning
# The nRF's gauge (00/52) is the primary criterion, as on the stock ESP (off at
# 1-5 %). Its table (companion spec section 6) runs 0 % = 3000 mV, 25 % = 3547,
# 50 % = 3811, 75 % = 4007, 100 % = 4320 mV (a 4.35 V cell), so the voltage is
# only the independent floor near the table's low end (review
# 261228-hwsw-review-2 HS5; set from the pack when measured, O1).
CRIT_PCT = 5                 # gauge at or below: low (stock: off at 1-5 %)
CRIT_RELEASE_PCT = 8
CRIT_MV = 3100               # filtered voltage at or below: low whatever the gauge says
CRIT_RELEASE_MV = 3200       # a report at or above this (and the gauge released) ends a run
CRIT_FLOOR_MV = 3050         # below this no supply defers the shutdown
CRIT_HOLD_MS = 30000
CRIT_SAMPLES = 10            # distinct battery reports in the low run
CRIT_WINDOW = 40             # the run's newest reports the counts are taken over
CRIT_OFF_MS = 5000
MV_MIN = 2500                # plausible battery_mv; outside it the report is ignored
MV_MAX = 4600
REARM_PCT = 5
MOVING_MPS = 0.28            # 1 km/h
# power source
F0_CHARGING = 0              # stock ESP: "Chargeing" (charging or full)
F0_NO_CHARGE = 1             # stock ESP: "No Charge" (also seen while plugged in)
LINK_SILENT_MS = 15000       # no nRF frame for this long: F0 is stale
FULL_MV = 4250               # with fresh raw 0 and a steady voltage: charger confirmed (~90 %)
TREND_STEP_MS = 5000
TREND_WINDOW_MS = 120000
TREND_MIN_MS = 30000         # less history than this: trend unknown
# the nRF's filter moves the reported voltage at most about -0.04 / +0.2 mV a
# second above 3284 mV (spec section 6): over TREND_WINDOW_MS that is -5 / +24 mV
TREND_MV = 8                 # rising: at least this over the window (charging)
TREND_DOWN_MV = 3            # falling: at least this over the window
LOG_S = 60
LOG_MAX = 512 * 1024
LOG_FILE = "c706/logs/power.csv"
LOG_OLD = "c706/logs/power.1.csv"
# ext = 1 only for a confirmed supply (2026-12-28; before that any non-zero F0 or a USB host)
LOG_HEADER = ("utc,up_s,mv,pct,ext,bl,bl_state,cpu,ride,fix,gnss_mode,ble_links,ble_scan,"
              "ant_open,frames,flushes,f0,f0_age_s,usb,charge,supply,mv_trend,low\n")
ACTIVE_BOARDS = ("c706", "sim")

TIMEOUTS = (0, 5, 15, 30, 60, 120)
AUTO_OFF_MIN = (0, 5, 10, 15, 30, 60)
WARN_PCTS = (20, 10, 5)      # gauge percent, setting "alert_battery" (the UX fixes' key)
GNSS_MODES = ("normal", "save")

# power-off sequence timing (ms)
PARK_MS = 100                # $PAIR650,0 is ~16 bytes; the module stops listening after it
ANT_GAP_MS = 30
ANT_CLOSE_MAX_MS = 300       # wait after AntManager.close_all(), at most
ANT_PUMP_MS = 100            # ... then its queue is pumped this often
ANT_CLOSE_ALL_MS = 4000      # ... until every close is out, at most (8 channels, 500 ms apart)
NRF_REPEAT_MS = 500


class PowerPolicy:
    def __init__(self, app, enabled=None):
        self.app = app
        self.hal = app.hal
        board = getattr(self.hal, "board", None)
        self.board = board
        self.enabled = (board in ACTIVE_BOARDS) if enabled is None else enabled
        self.clock = app.clock
        from c706.telemetry.sun import Sun
        self.sun = Sun()
        now = self.clock.ticks_ms()
        self.t0 = now
        self.last_input = now        # key, touch, remote: auto power-off and dim timers
        self.last_wake = now         # input or alert: dim timer
        self.last_move = now
        self.dimmed = False
        self.night = False
        self.level = None            # last level written (0..1023)
        self._ready = None
        self._banner = None
        self._popup = None
        self._wake = False
        self._next = now
        self.warned = []
        self.crit_since = None       # first report of the current low run
        self.low_n = 0               # low reports among the run's newest CRIT_WINDOW
        self.mid_n = 0               # ... and reports between the threshold and the release level
        self._win = bytearray(CRIT_WINDOW)   # those reports, a ring: 1 low, 2 in between
        self._win_i = 0
        self.crit = None             # None | "low" | "deferred" (low run complete, supply)
        self._recv = None            # receive tick of the last battery report counted
        self._last_low = False       # that report was low
        self._trend = []             # [(tick, mv)] every TREND_STEP_MS
        self.off_at = None
        self.warning = None          # the auto power-off popup while shown
        self.cpu = None              # (max, min) applied, or None
        self.cpu_ok = None
        self.log_next = compat.ticks_add(now, LOG_S * 1000)
        self._frames = 0
        self._flushes = 0
        self.log_lines = 0
        self.reason = None           # why the policy powered off (tests, log)
        # seconds: dim this long after the last input even with the backlight
        # timeout off (a long map download, c706.maps.install); None otherwise
        self.dim_hold = None
        ride = getattr(app, "ride", None)
        if ride is not None:
            ride.listeners.append(self._ride_event)

    # ---- settings -------------------------------------------------------------

    def _s(self, key, default=None):
        try:
            return self.app.settings.get(key)
        except KeyError:
            return default

    # ---- backlight ------------------------------------------------------------

    def target(self):
        """Backlight level 0..1023 for the current state."""
        app = self.app
        if not app.backlight_on:
            return 0
        pct = self._s("backlight", 60)
        if self.night and self._s("auto_night", False):
            n = self._s("backlight_night", pct)
            if n < BACKLIGHT_MIN:
                n = BACKLIGHT_MIN   # 0 would leave a dark unit no key lights, all night
            if n < pct:
                pct = n
        if self.dimmed:
            d = self._s("backlight_dim", pct)
            if d < pct:
                pct = d
        return pct * 1023 // 100

    def apply(self, force=False):
        d = getattr(self.hal, "display", None)
        if d is None or not hasattr(d, "backlight"):
            return
        lvl = self.target()
        if force or lvl != self.level:
            self.level = lvl
            d.backlight(lvl)

    def wake(self, reason=None, now=None):
        """Restart the dim timer and undim (alerts, turn cues). Only input
        (note_input) and movement restart the auto power-off timer."""
        self.last_wake = self.clock.ticks_ms() if now is None else now
        if self.dimmed:
            self.dimmed = False
            self.apply()

    def note_input(self, ev=None):
        now = self.clock.ticks_ms()
        self.last_input = now
        self.wake("input", now)

    def keep_awake(self, now=None):
        """Restart the auto power-off timer without waking the backlight
        (requests to the hotspot's web app, c706.wifi)."""
        self.last_input = self.clock.ticks_ms() if now is None else now

    def _ride_event(self, ev, ride):
        if ev != "tick":
            self._wake = True       # stats task or key handler: act in tick()

    def is_night(self):
        utc = None
        try:
            utc = self.clock.utc()
        except AttributeError:
            pass
        tz = getattr(getattr(self.app, "profile", None), "tz_min", 0) or 0
        day = self.sun.is_day(utc, tz)
        return day is False

    # ---- tick -------------------------------------------------------------------

    def tick(self, now=None):
        app = self.app
        if now is None:
            now = self.clock.ticks_ms()
        d = getattr(self.hal, "display", None)
        ready = getattr(d, "ready", True)
        if ready != self._ready:
            # the panel came up (or went away): write the level again
            self._ready = ready
            self.apply(force=True)
        if app.banner is not self._banner or app.popup is not self._popup:
            if (app.banner is not None and app.banner is not self._banner) or \
                    (app.popup is not None and app.popup is not self._popup):
                self._wake = True
            self._banner = app.banner
            self._popup = app.popup
        if self._wake:
            self._wake = False
            self.wake("alert", now)
        if not self.enabled or ticks_diff(now, self._next) < 0:
            return
        self._next = compat.ticks_add(now, TICK_MS)
        self._second(now)

    def _second(self, now):
        app = self.app
        tel = app.tel
        lat = tel.get("lat")
        lon = tel.get("lon")
        if lat is not None and lon is not None:
            self.sun.set_position(lat, lon)
        night = self.is_night()
        spd = tel.get("speed")
        if spd is not None and spd >= MOVING_MPS:
            self.last_move = now
        to = self._s("backlight_timeout", 0)
        if self.dim_hold and (not to or to > self.dim_hold):
            to = self.dim_hold
        self.dimmed = bool(to) and app.popup is None and \
            ticks_diff(now, self.last_wake) >= to * 1000
        self.night = night
        self.apply()
        if self.board == "c706":
            self._cpu()
        self._gnss()
        tel.put("charging", True if self.charge_state(now) == "charging" else None)
        if self._battery(now):
            return
        self._auto_off(now)
        if self._s("power_log", False) and ticks_diff(now, self.log_next) >= 0:
            self.log_next = compat.ticks_add(now, LOG_S * 1000)
            self.write_log(now)

    # ---- CPU and GNSS -----------------------------------------------------------

    def _cpu(self):
        want = (240, 80) if self._s("cpu_power_save", True) else (240, 240)
        if want == self.cpu:
            return
        self.cpu = want
        f = getattr(self.hal, "cpu_pm", None)
        self.cpu_ok = bool(f(want[0], want[1])) if f is not None else False

    def _gnss(self):
        gn = getattr(self.app, "gnss", None)
        if gn is None or not hasattr(gn, "request_power_mode"):
            return
        want = self._s("gnss_power", "normal")
        if gn.power_mode_want != want:
            gn.request_power_mode(want)

    # ---- battery ----------------------------------------------------------------

    # ---- power source -------------------------------------------------------------
    # Companion spec §6 (offline analysis of N74 1.156 and N73 1.967, 2026-12-28; unverified
    # on this unit): the stock ESP shows "Chargeing" for raw F0 0 and "No Charge" for any other
    # value; raw 0 also covers full, raw 1 also occurs while plugged in, and the nRF sends F0
    # only on charge-state events, the power-on exchange and control 08. Neither F0 nor a USB
    # host says the battery is not draining, so the low-voltage path below never relies on them
    # alone.

    def usb_host(self):
        """hal.usb_host(): True while a USB host sends frames; None without the call."""
        f = getattr(self.hal, "usb_host", None)
        if f is None:
            return None
        try:
            return bool(f())
        except OSError:
            return None

    def _link_live(self, link, now):
        """The nRF link is up and has sent something within LINK_SILENT_MS."""
        if link is None or not getattr(link, "alive", True):
            return False
        if getattr(link, "phase", None) in ("unknown", "loader"):
            return False
        last = None
        for t in (getattr(link, "battery_ms", None), getattr(link, "status_f0_ms", None)):
            if t is not None and (last is None or ticks_diff(t, last) > 0):
                last = t
        if last is not None:
            return ticks_diff(now, last) < LINK_SILENT_MS
        if hasattr(link, "battery_ms"):
            return False
        # an nrf.py without battery_ms: the battery channel is the link's heartbeat
        age = self.app.tel.age_ms("battery_mv")
        return age is not None and age < LINK_SILENT_MS

    def f0(self, now=None):
        """(raw, age_ms, fresh). raw None: never received. Fresh: received with a timestamp
        (NrfLink.status_f0_ms) while the link stays up and not silent. Stock sends F0 only on
        events, so a value is not aged out while the link keeps reporting."""
        if now is None:
            now = self.clock.ticks_ms()
        link = self.app.devices
        raw = getattr(link, "status_f0", None)
        t = getattr(link, "status_f0_ms", None)
        if raw is None:
            return None, None, False
        if t is None:
            return raw, None, False         # no receive time: freshness unknown
        age = ticks_diff(now, t)
        return raw, age, self._link_live(link, now)

    def charge_state(self, now=None):
        """'charging' (fresh raw 0: charging or full), 'no_charge' (fresh non-zero) or
        'unknown' (missing or stale)."""
        raw, _, fresh = self.f0(now)
        if raw is None or not fresh:
            return "unknown"
        return "charging" if raw == F0_CHARGING else "no_charge"

    def _mv(self):
        """Fresh, plausible battery_mv, else None."""
        mv = self.app.tel.get("battery_mv")
        if mv is None or mv < MV_MIN or mv > MV_MAX:
            return None
        return mv

    def _track(self, now):
        """Keep the voltage history for mv_trend() (one point per TREND_STEP_MS)."""
        mv = self._mv()
        tr = self._trend
        while tr and ticks_diff(now, tr[0][0]) > TREND_WINDOW_MS:
            tr.pop(0)
        if mv is None:
            return
        if not tr or ticks_diff(now, tr[-1][0]) >= TREND_STEP_MS:
            tr.append((now, mv))

    def mv_trend(self, now=None):
        """Voltage change in mV over the last TREND_WINDOW_MS (mean of the newest three
        points minus the oldest three), None with under TREND_MIN_MS of history."""
        if now is None:
            now = self.clock.ticks_ms()
        tr = self._trend
        if len(tr) < 6 or ticks_diff(tr[-1][0], tr[0][0]) < TREND_MIN_MS:
            return None
        old = (tr[0][1] + tr[1][1] + tr[2][1]) / 3.0
        new = (tr[-1][1] + tr[-2][1] + tr[-3][1]) / 3.0
        return int(round(new - old))

    def supply(self, now=None):
        """Confirmed external supply: 'usb', 'charger' or None (not confirmed; unknown).

        usb:     hal.usb_host() is True (a host sends frames, so the cable carries VBUS).
        charger: fresh raw F0 0 and a fresh voltage that is rising (mv_trend >= TREND_MV),
                 or at or above FULL_MV and not falling. Covers a charger without data lines.
        Raw F0 1, stale or missing F0, or raw 0 with a falling or unknown voltage: None."""
        if now is None:
            now = self.clock.ticks_ms()
        if self.usb_host():
            return "usb"
        if self.charge_state(now) != "charging":
            return None
        mv = self._mv()
        tr = self.mv_trend(now)
        if mv is None or tr is None:
            return None
        if tr >= TREND_MV or (mv >= FULL_MV and tr > -TREND_DOWN_MV):
            return "charger"
        return None

    def external_power(self):
        """Compatibility name: a confirmed supply (supply() is not None)."""
        return self.supply() is not None

    # ---- battery ----------------------------------------------------------------

    def _low_sample(self, now):
        """Count the newest battery report into the low run. A report counts once (its
        receive time comes from the telemetry age). Stale or missing reports neither count
        nor end the run."""
        tel = self.app.tel
        mv = self._mv()
        pct = tel.get("battery")
        if pct is not None and (pct < 0 or pct > 100):
            pct = None
        ch = "battery_mv"
        if mv is None:
            ch = "battery"
            if pct is None:
                return
        age = tel.age_ms(ch)
        if age is None:
            return
        recv = compat.ticks_add(self.clock.ticks_ms(), -age)
        if self._recv is not None and ticks_diff(recv, self._recv) <= 0:
            return
        self._recv = recv
        # either signal low makes the report low; release needs both above
        low = (pct is not None and pct <= CRIT_PCT) or (mv is not None and mv <= CRIT_MV)
        release = (pct is None or pct >= CRIT_RELEASE_PCT) and \
            (mv is None or mv >= CRIT_RELEASE_MV)
        self._last_low = low
        if release:
            self._end_run()
            self.crit = None
            return
        if low:
            if self.crit_since is None:
                self.crit_since = now
            self._count(1)
        elif self.crit_since is not None:
            self._count(2)
            if not self.low_n:
                # CRIT_WINDOW reports in between and no low one left among them: the
                # run is over, and its old reports do not weigh on the next one
                self._end_run()

    def _count(self, kind):
        """One report of the run into the ring of its newest CRIT_WINDOW (1 low, 2 in
        between); the report that falls out leaves the counts."""
        w = self._win
        i = self._win_i
        old = w[i]
        if old == 1:
            self.low_n -= 1
        elif old == 2:
            self.mid_n -= 1
        w[i] = kind
        self._win_i = i + 1 if i + 1 < CRIT_WINDOW else 0
        if kind == 1:
            self.low_n += 1
        else:
            self.mid_n += 1

    def _end_run(self):
        self.crit_since = None
        self.low_n = 0
        self.mid_n = 0
        w = self._win
        for i in range(CRIT_WINDOW):
            w[i] = 0
        self._win_i = 0

    def low_run(self, now):
        """True when the low run is complete: CRIT_HOLD_MS since its first report, at least
        CRIT_SAMPLES low reports and at least three in four low among its newest
        CRIT_WINDOW reports, and the newest report low and still fresh (old evidence alone
        does not complete it, and old in-between reports do not hold it up: external
        review 261230 finding 04c)."""
        if self.crit_since is None or not self._last_low:
            return False
        if self._mv() is None and self.app.tel.get("battery") is None:
            return False
        return ticks_diff(now, self.crit_since) >= CRIT_HOLD_MS and \
            self.low_n >= CRIT_SAMPLES and self.low_n >= 3 * self.mid_n

    def defer_critical(self, now):
        """A confirmed supply holding the voltage up defers the critical shutdown: the
        voltage is fresh, above CRIT_FLOOR_MV, and its trend is known and not falling."""
        if self.supply(now) is None:
            return False
        mv = self._mv()
        tr = self.mv_trend(now)
        return mv is not None and mv > CRIT_FLOOR_MV and tr is not None and tr > -TREND_DOWN_MV

    def _battery(self, now):
        """Low-battery warnings and the critical shutdown; True once it acts."""
        app = self.app
        if self.off_at is not None:
            if ticks_diff(now, self.off_at) >= 0:
                self.off_at = None
                app.power_off()
            return True
        self._track(now)
        self._low_sample(now)
        if self.low_run(now):
            if not self.defer_critical(now):
                self.crit = "low"
                # the deadline first: a banner or a sound that raises in critical()
                # must not leave the unit on, repeating the shutdown each second
                # (external review 261230 finding 04g)
                self.off_at = compat.ticks_add(now, CRIT_OFF_MS)
                self.critical(now)
                return True
            self.crit = "deferred"
        pct = app.tel.get("battery")
        if pct is None or not self._s("alert_battery", False):
            return False
        # stock stays quiet on raw 0 alone; here a stale or wrong 0 must not hide the warning
        quiet = self.supply(now) is not None
        due = False
        for t in WARN_PCTS:
            if t in self.warned:
                if pct >= t + REARM_PCT:
                    self.warned.remove(t)
            elif pct <= t and not quiet:
                self.warned.append(t)       # all thresholds passed: one banner
                due = True
        if due:
            app.notify("Battery low", "%d %% left" % pct, 8000)
            _sound(app, "battery_low")
        return False

    def critical(self, now):
        app = self.app
        self.reason = "battery"
        text = "Powering off."
        if app.ride.state != "stopped":
            try:
                app.finish_ride(True)
            except Exception as e:      # noqa: BLE001 - the ride is stopped (saved) before any UI work
                msg = "power: finish_ride: %r" % (e,)
                print(msg)
                try:
                    from c706.diag import evlog
                    evlog.log(msg)
                except ImportError:
                    pass
                if app.ride.state != "stopped":
                    app.ride.stop()
            # what the recorder left on storage, not "Ride saved" whatever happened
            text = getattr(app, "save_line", lambda: "Ride saved.")() + " Powering off."
        app.notify("Battery empty", text, CRIT_OFF_MS + 1000)
        _sound(app, "battery_critical")
        self.off_at = compat.ticks_add(now, CRIT_OFF_MS)

    # ---- auto power-off -----------------------------------------------------------

    def _auto_off(self, now):
        app = self.app
        mins = self._s("auto_off_min", 0)
        idle = ticks_diff(now, self.last_input)
        still = ticks_diff(now, self.last_move)
        quiet = idle if idle < still else still
        # only a confirmed supply keeps the unit on: raw F0 1 on battery does not (spec §6)
        ok = bool(mins) and app.ride.state == "stopped" and self.supply(now) is None
        w = self.warning
        if w is not None:
            if app.popup is not w:
                self.warning = None         # cancelled or timed out
            elif not ok or quiet < mins * 60000:
                app.close_popup(w)
                self.warning = None
            return
        if ok and quiet >= mins * 60000:
            if app.popup is not None:
                # a confirmation nobody answered for the whole idle time ("USB
                # maintenance?", "Delete this ride?") is closed unanswered: it
                # used to keep the unit on until the cell was empty (finding 29a)
                app.close_popup(app.popup)
            self.warning = auto_off_popup(app, self, mins)
            app.popup_open(self.warning)
            self.wake("warning", now)

    def auto_power_off(self):
        self.reason = "idle"
        self.warning = None
        self.app.power_off()

    # ---- power log ----------------------------------------------------------------

    def log_line(self, now):
        app = self.app
        hal = self.hal
        tel = app.tel
        utc = None
        try:
            utc = self.clock.utc()
        except AttributeError:
            pass
        up = ticks_diff(now, self.t0) // 1000
        mv = tel.get("battery_mv")
        pct = tel.get("battery")
        d = getattr(hal, "display", None)
        bl = getattr(d, "level", None)
        if self.level is not None:
            bl = self.level
        state = "off" if not app.backlight_on else ("dim" if self.dimmed else
                                                    ("night" if self.night and self._s("auto_night", False)
                                                     else "on"))
        cpu = "%d/%d" % self.cpu if self.cpu is not None else ""
        gn = getattr(app, "gnss", None)
        fix = tel.get("fix")
        gmode = getattr(gn, "power_mode", None) or ""
        links = ""
        scan = ""
        ble = getattr(hal, "_ble", None) if self.board == "sim" else getattr(hal, "ble", None)
        if ble is not None:
            try:
                links = len(ble.conns)
                scan = 1 if ble.scanning else 0
            except AttributeError:
                pass
        ant_open = ""
        ant = getattr(app, "ant", None)
        if ant is not None:
            n = 0
            for s in getattr(ant, "sensors", ()):
                if getattr(s, "state", None) in ("searching", "connected"):
                    n += 1
            ant_open = n
        frames = app.frames - self._frames
        self._frames = app.frames
        fl = getattr(d, "flushes", 0)
        if not isinstance(fl, int):
            fl = len(fl)
        flushes = fl - self._flushes
        self._flushes = fl
        f0, f0_age, _ = self.f0(now)
        usb = self.usb_host()
        sup = self.supply(now)
        low = ""
        if self.crit_since is not None:
            low = "%s:%d" % (self.crit or "run", self.low_n)

        def v(x):
            return "" if x is None else str(x)

        return ",".join((v(int(utc) if utc is not None else None), str(up), v(mv), v(pct),
                         "1" if sup is not None else "0", v(bl), state, cpu,
                         app.ride.state, v(fix), gmode, v(links), v(scan), v(ant_open),
                         str(frames), str(flushes), v(f0),
                         v(f0_age // 1000 if f0_age is not None else None),
                         "" if usb is None else ("1" if usb else "0"),
                         self.charge_state(now), sup or "", v(self.mv_trend(now)), low)) + "\n"

    def write_log(self, now=None):
        root = getattr(self.app, "root", None)
        if root is None:
            return False
        if now is None:
            now = self.clock.ticks_ms()
        line = self.log_line(now)
        path = compat.join(root, LOG_FILE)
        try:
            size = compat.file_size(path)
            if size is not None and size >= LOG_MAX:
                old = compat.join(root, LOG_OLD)
                if compat.exists(old):
                    compat.remove(old)
                compat.rename(path, old)
                size = None
            if size is None:
                compat.makedirs(path.rsplit("/", 1)[0])
            with open(path, "a") as f:
                if not size:
                    f.write(LOG_HEADER)
                f.write(line)
        except OSError:
            return False
        self.log_lines += 1
        return True


# ---- auto power-off popup ------------------------------------------------------


def auto_off_popup(app, policy, minutes):
    """30 s warning: any key or "Keep on" cancels; timeout or "Power off" powers off."""
    from c706 import input as I
    from c706.ui.popups import Confirm

    class AutoOff(Confirm):
        def __init__(self):
            Confirm.__init__(self, app, "Powering off",
                             "No activity for %d min. Any key keeps it on." % minutes,
                             "Power off", lambda a: policy.auto_power_off(),
                             cancel_label="Keep on", timeout_ms=WARN_MS, danger=True)

        def on_timeout(self):
            policy.auto_power_off()

        def event(self, ev):
            if ev[0] == I.EV_KEY:
                if ev[2] in (I.CLICK, I.HOLD):
                    self.cancel()
                return True
            return Confirm.event(self, ev)

    return AutoOff()


# ---- power-off sequence ---------------------------------------------------------


def _sound(app, cue):
    """A sound cue when the app has sounds (stand-in apps in tests may not)."""
    f = getattr(app, "sound", None)
    if f is not None:
        f(cue)


def shutdown(app, sleep_ms=None):
    """The ordered power-off sequence (battery review H3). Returns the steps run.

    0. audio: the amplifier and codec off (when the board has hal.audio)
    1. GNSS: $PAIR650,0 (RTC/backup mode, as the vendor before power-off)
    2. ANT+: AntManager.close_all() (deliberate closes, no reopen); without it, a
       close frame for each channel still open or searching
    3. display: backlight 0, DISPOFF
    4. BLE: radio off (links dropped cleanly)
    5. storage: hal.power_off_ready() (crash log clean flag, sync, unmount)
    6. nRF: power-off command, sent again after NRF_REPEAT_MS
    Each step is bounded and may fail without stopping the next. sleep_ms is
    the wait function (compat.sleep_ms on the device; None: no waits).
    """
    hal = app.hal
    steps = []
    try:
        from c706.diag import evlog
        pol = getattr(app, "power", None)
        evlog.log("power: powering off (%s)" % (getattr(pol, "reason", None) or "requested"))
    except ImportError:
        pass

    def nap(ms):
        if sleep_ms is not None:
            sleep_ms(ms)

    snd = getattr(app, "audio", None)
    if snd is not None and getattr(hal, "audio", None) is not None:
        # amplifier off first: no pop while the rails fall
        try:
            snd.silence()
            snd.close()
            steps.append("audio")
        except (OSError, AttributeError):
            pass

    gn = getattr(app, "gnss", None)
    if gn is not None and hasattr(gn, "park"):
        try:
            gn.park()
            nap(PARK_MS)
            steps.append("gnss")
        except OSError:
            pass
    ant = getattr(app, "ant", None)
    link = app.devices
    close_all = getattr(ant, "close_all", None) if ant is not None else None
    if close_all is not None:
        # the ANT manager closes on purpose (nothing reopens after its backoff)
        try:
            n = close_all()
            if n:
                nap(min(n * ANT_GAP_MS, ANT_CLOSE_MAX_MS))
                # close_all() sends the first close and queues the rest behind the
                # manager's gap between closes: pump until they are out (finding
                # 30b, hwsw review 2 HS9)
                pending = getattr(ant, "pending", None)
                waited = 0
                while pending is not None and pending() and waited < ANT_CLOSE_ALL_MS:
                    nap(ANT_PUMP_MS)
                    waited += ANT_PUMP_MS
                    ant.pump()
            steps.append("ant:%d" % n)
        except (OSError, AttributeError):
            pass
    elif ant is not None and link is not None and hasattr(link, "send_ant"):
        try:
            from c706.devices import ant as antmod
            from c706.devices import nrf
            n = 0
            for s in getattr(ant, "sensors", ()):
                if getattr(s, "state", None) in (antmod.ST_SEARCHING, antmod.ST_CONNECTED):
                    if link.send_ant(nrf.TYPE_SET, nrf.CMD_ANT,
                                     bytes((antmod.SUB_CHANNEL, s.dev_type, 0, 0, 0, 1, 0, 0))):
                        n += 1
                        nap(ANT_GAP_MS)
            steps.append("ant:%d" % n)
        except (OSError, ImportError, AttributeError):
            pass
    d = getattr(hal, "display", None)
    if d is not None:
        try:
            d.backlight(0)
            if hasattr(d, "power"):
                d.power(False)
            steps.append("display")
        except (OSError, RuntimeError):
            pass
    ble = getattr(hal, "_ble", None) if getattr(hal, "board", None) == "sim" else getattr(hal, "ble", None)
    if ble is not None and hasattr(ble, "active"):
        try:
            ble.active(False)
            steps.append("ble")
        except (OSError, AttributeError):
            pass
    try:
        hal.power_off_ready()
        steps.append("storage")
    except AttributeError:
        pass
    if link is not None and hasattr(link, "power_off"):
        link.power_off()
        nap(NRF_REPEAT_MS)
        if sleep_ms is not None:
            link.power_off()        # the ESP is still running: the first frame may have been lost
        steps.append("nrf")
    return steps


# ---- menus ---------------------------------------------------------------------


def _minutes(v):
    return "Off" if not v else "%d min" % v


def _seconds(v):
    if not v:
        return "Always on"
    if v >= 60:
        return "%d min" % (v // 60)
    return "%d s" % v


def backlight_items(app):
    """Display menu entries for the timeout, dim and night levels."""
    from c706.ui.menu import CHOICE, NUMBER, TOGGLE, Item
    s = app.settings
    pct = lambda v: "%d %%" % v     # noqa: E731
    return [
        Item("Backlight timeout", CHOICE, get=lambda: s.get("backlight_timeout"),
             put=lambda v: app.set_setting("backlight_timeout", v),
             options=[(v, _seconds(v)) for v in TIMEOUTS]),
        Item("Dimmed level", NUMBER, get=lambda: s.get("backlight_dim"),
             put=lambda v: app.set_setting("backlight_dim", int(v)),
             lo=0, hi=100, step=5, fmt=pct, big_step=20),
        Item("Night level", NUMBER, get=lambda: s.get("backlight_night"),
             put=lambda v: app.set_setting("backlight_night", int(v)),
             lo=BACKLIGHT_MIN, hi=100, step=5, fmt=pct, big_step=20),
        Item("Night level after sunset", TOGGLE, get=lambda: s.get("auto_night"),
             put=lambda v: app.set_setting("auto_night", v)),
    ]


def power_menu(app):
    from c706.ui.menu import CHOICE, INFO, TOGGLE, Item, ListMenu
    s = app.settings

    def choice(label, key, options):
        return Item(label, CHOICE, get=lambda: s.get(key),
                    put=lambda v: app.set_setting(key, v), options=options)

    def toggle(label, key):
        return Item(label, TOGGLE, get=lambda: s.get(key), put=lambda v: app.set_setting(key, v))

    def battery():
        mv = app.tel.get("battery_mv")
        pct = app.tel.get("battery")
        if mv is None and pct is None:
            return "No data"
        out = []
        if pct is not None:
            out.append("%d %%" % pct)
        if mv is not None:
            out.append("%.2f V" % (mv / 1000.0))
        return "  ".join(out)

    def items():
        return [
            Item("Battery", INFO, value=battery),
            choice("Auto power off", "auto_off_min", [(v, _minutes(v)) for v in AUTO_OFF_MIN]),
            choice("GNSS power", "gnss_power",
                   [("normal", "Normal"), ("save", "Power saving (untested)")]),
            toggle("CPU power saving", "cpu_power_save"),
            toggle("Power log", "power_log"),
        ]

    return ListMenu(app, "Power", items)
