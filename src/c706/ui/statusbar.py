# SPDX-License-Identifier: GPL-3.0-or-later
"""Status bar: 32 px at the top of every screen.

    14:32 ●                  ⚙ ♥ ⚡ ᛒ 📍 87% ▮

Left: time of day, then the ride state: a red dot while recording, a red
ring struck through while the ride runs but nothing is written (storage
error), an amber "PAUSED" / "AUTO" pill while paused or auto-paused, a grey
ring before the start. Right, from the edge: the battery, the GNSS pin
(green with a hole with a fix, plain grey while searching), the phone link
when a phone is connected, a padlock while touch is locked, the sensor
icons. The page position is not here: it shows for 2 s under the bar after a
page change (c706.ui.pagehint, decision 139).

Icons (decision 141): every icon is drawn in a box of draw.ICON x draw.ICON
px (16), vertically centred, in slots PITCH px apart, so they are the same
height and evenly spaced. The pin, the rune, the heart, the bolt and the
padlock fill the box's height; the round ones (crank, cog, ride-state ring
and dot) are 15 px across.

Battery (decision 140, setting battery_show): "percent" (default) is the
number with a small upright battery mark after it, a label that never shows
a level; "icon" is the battery gauge alone. Charging puts a bolt before the
mark or the gauge. At draw.BATT_LOW % or less the number and the mark (or
the gauge's fill) take the "bad" colour. Without a reading: "--" and the
mark in grey, or the empty gauge.

Sensor icons: with paired sensors (app.sensors.summary()), one icon per kind
that is paired, right to left power (bolt), heart rate (heart), e-bike (a
wheel with a bolt), speed / cadence (crank), shifting (cog): in colour while connected, grey while
searching or connecting, grey with a red stroke when lost; a red bar under
the icon when a connected sensor of that kind reports a low battery. Icons
that do not fit between the ride state and the other icons are left out, the
leftmost kinds first. Without paired sensors (or without a sensor manager)
the heart and the bolt show while the hr / power channels have data.

The bar keeps the last drawn state in plain ints and strings and redraws only
when one of them changes (the clock once a minute). The sensor list is read
once a second (SENSORS_MS) and kept as one int, so frames allocate nothing.
"""

from c706 import compat
from c706.ui import draw
from c706.ui.layouts import SCREEN_W, STATUS_H

RIDE_CODES = {"stopped": 0, "running": 1, "paused": 2, "autopaused": 3}
R_NOREC = 4            # added to the ride code: the ride is on but not written
PITCH = 20             # icon slots: a draw.ICON box and 4 px, so icons are evenly spaced
# bits of the icons int (_state)
I_HR = 1
I_POWER = 2
I_SPEED = 4
I_FIX = 8
I_PHONE = 16
I_CHARGING = 32
I_LOCK = 64
I_GAUGE = 128          # setting battery_show "icon": the gauge instead of the number

SENSORS_MS = 1000
# icon groups, drawn right to left: sensor kinds of each
GROUPS = (("power",), ("hr",), ("csc", "speed", "cadence"), ("shifting", "di2"), ("ebike",))
G_POWER = 0
G_HR = 1
G_SPEED = 2
G_SHIFT = 3
G_EBIKE = 4
# the order they are drawn in, from the battery leftwards: what is left out
# first when the bar is full comes last. An e-bike's link (its battery, the
# ride's type) ranks before the crank and the cog.
ORDER = (G_POWER, G_HR, G_EBIKE, G_SPEED, G_SHIFT)
# per group 3 bits: state (0 none paired, 1 searching, 2 connected, 3 lost) + 4 low battery
S_SEARCH = 1
S_UP = 2
S_LOST = 3
S_LOW = 4


def group_of(kind):
    for i in range(len(GROUPS)):
        if kind in GROUPS[i]:
            return i
    return -1


def sensor_code(summary):
    """Status-bar int of a SensorManager.summary(): 3 bits per GROUPS entry;
    -1 when nothing is paired (the bar then shows the channel icons)."""
    lst = summary.get("sensors") if summary else None
    if not lst:
        return -1
    code = 0
    for g in range(len(GROUPS)):
        st = 0
        low = False
        for s in lst:
            if group_of(s["kind"]) != g:
                continue
            state = s["state"]
            if state == "connected":
                st = S_UP
                if s.get("low"):
                    low = True
            elif state == "lost":
                if st != S_UP:
                    st = S_LOST
            elif st == 0:
                st = S_SEARCH
        code |= ((st | (S_LOW if low else 0)) << (3 * g))
    return code


class StatusBar:
    def __init__(self, app):
        self.app = app
        self.full = True
        self._minute = -1
        self._ride = -1
        self._icons = -1
        self._batt = -2
        self._title = None
        self._clock = ""
        self._sens = -1          # sensor_code() as last drawn
        self._sens_now = -1      # sensor_code() as last read
        self._sens_ms = None
        self.summary = None      # the last app.sensors.summary() (also read by c706.ui.alerts)
        self.title = None        # set by the app: None on pages, menu title otherwise

    def invalidate(self):
        self.full = True

    def _sensors(self):
        """sensor_code() of app.sensors, read at most once per SENSORS_MS."""
        app = self.app
        sm = app.sensors
        if sm is None or not hasattr(sm, "summary"):
            return -1
        now = app.clock.ticks_ms()
        if self._sens_ms is None or compat.ticks_diff(now, self._sens_ms) >= SENSORS_MS:
            self._sens_ms = now
            self.summary = sm.summary()
            self._sens_now = sensor_code(self.summary)
        return self._sens_now

    def _state(self):
        app = self.app
        tel = app.tel
        utc = tel.utc()
        minute = -1
        if utc is not None:
            tz = app.profile.tz_min * 60 if app.profile is not None else 0
            minute = int((utc + tz) // 60) % 1440
        ride = RIDE_CODES.get(app.ride.state, 0) if app.ride is not None else 0
        if ride and hasattr(app, "recording_ok") and not app.recording_ok():
            ride += R_NOREC
        icons = 0
        if self.title is None and hasattr(app, "touch_locked") and app.touch_locked():
            icons |= I_LOCK
        if tel.get("hr") is not None:
            icons |= I_HR
        if tel.get("power") is not None:
            icons |= I_POWER
        if tel.get("cadence") is not None or tel.get("wheel_speed") is not None:
            icons |= I_SPEED
        if tel.get("lat") is not None:
            icons |= I_FIX
        if app.media is not None and app.media.state.connected:
            icons |= I_PHONE
        # "charging" is put by c706.power only for a fresh raw nRF F0 0 (charging or full,
        # as the stock ESP's icon); unknown, stale or raw 1 draw no icon
        if tel.get("charging") is True:
            icons |= I_CHARGING
        st = getattr(app, "settings", None)
        if st is not None and st.get("battery_show") == "icon":
            icons |= I_GAUGE
        b = tel.get("battery")
        batt = -1 if b is None else int(b + 0.5)
        return minute, ride, icons, batt

    def render(self, surf, dirty):
        app = self.app
        minute, ride, icons, batt = self._state()
        sens = self._sensors()
        if not self.full and minute == self._minute and ride == self._ride and \
                icons == self._icons and batt == self._batt and \
                self.title == self._title and sens == self._sens:
            return
        self._sens = sens
        if minute != self._minute:
            if minute < 0:
                self._clock = "--:--"
            elif app.profile is not None and app.profile.clock == "12h":
                h = (minute // 60) % 12
                self._clock = "%d:%02d" % (12 if h == 0 else h, minute % 60)
            else:
                self._clock = "%02d:%02d" % (minute // 60, minute % 60)
        self._minute = minute
        self._ride = ride
        self._icons = icons
        self._batt = batt
        self._title = self.title
        self.full = False
        self.draw(surf, ride, icons, batt)
        dirty.add(0, 0, SCREEN_W, STATUS_H)

    def _sensor_icon(self, surf, g, st, low, x, y):
        """One sensor group's icon in the draw.ICON box at x, y."""
        th = self.app.theme
        up = st == S_UP
        if g == G_POWER:
            draw.bolt(surf, x, y, draw.ICON, th.warn if up else th.bar_muted)
        elif g == G_HR:
            draw.heart(surf, x, y, th.rec if up else th.bar_muted)
        elif g == G_SPEED:
            draw.cadence(surf, x + 8, y + 8, 7, th.bar_fg if up else th.bar_muted)
        elif g == G_EBIKE:
            draw.ebike(surf, x, y, th.bar_fg if up else th.bar_muted,
                       th.warn if up else th.bar_muted)
        else:
            draw.cog(surf, x + 8, y + 8, 7, th.bar_fg if up else th.bar_muted, th.bar_bg)
        if st == S_LOST:
            surf.line(x + 1, y + 1, x + 14, y + 14, th.bad, 2)
        if low:
            surf.fill_rect(x + 1, STATUS_H - 4, 14, 3, th.bad)

    def _norec(self, surf, x, cy):
        """Red ring struck through: the ride is on but nothing is recorded."""
        th = self.app.theme
        surf.circle(x, cy, 7, th.rec, False)
        surf.circle(x, cy, 6, th.rec, False)
        surf.line(x - 6, cy + 6, x + 6, cy - 6, th.rec, 2)

    def _battery(self, surf, rx, cy, icons, batt):
        """The battery, right-aligned at rx; returns its left edge."""
        th = self.app.theme
        fg = th.bar_fg
        if icons & I_GAUGE:
            rx -= 26
            draw.battery(surf, rx, cy - 6, None if batt < 0 else batt, fg, th.bad,
                         bool(icons & I_CHARGING))
            if icons & I_CHARGING:
                rx -= 14
            return rx
        # the number, labelled by the small battery mark after it
        font = self.app.fonts.cap
        if batt < 0:
            col = th.bar_muted
            s = "--"
        else:
            col = th.bad if batt <= draw.BATT_LOW else fg
            s = "%d%%" % batt
        rx -= 8
        draw.battery_mark(surf, rx, cy - 7, col)
        rx -= font.measure(s) + 4
        surf.text(font, s, rx, (STATUS_H - font.height) // 2, col)
        if icons & I_CHARGING:
            # charging: a bolt before the number (the number stays beside its mark)
            rx -= 15
            draw.bolt(surf, rx, cy - 7, 14, fg)
        return rx

    def draw(self, surf, ride, icons, batt):
        app = self.app
        th = app.theme
        f = app.fonts
        bg = th.bar_bg
        fg = th.bar_fg
        surf.fill_rect(0, 0, SCREEN_W, STATUS_H, bg)
        font = f.bar
        ty = (STATUS_H - font.height) // 2
        x = 8
        x += surf.text(font, self._clock, x, ty, fg)
        x += 10
        cy = STATUS_H // 2
        st = ride & 3
        norec = ride & R_NOREC
        if st == 1 and not norec:
            draw.rec_dot(surf, x + 7, cy, 7, th.rec)
            x += 16
        elif st == 2 or st == 3:
            # amber pill: obvious at a glance on every page
            lab = "PAUSED" if st == 2 else "AUTO"
            pf = f.cap
            pw = pf.measure(lab) + 12
            draw.round_rect(surf, x, 4, pw, STATUS_H - 8, 5, th.warn)
            surf.text(pf, lab, x + 6, (STATUS_H - pf.height) // 2, 0)
            x += pw
            if norec:
                x += 4
                self._norec(surf, x + 7, cy)
                x += 16
        elif st == 1:
            self._norec(surf, x + 7, cy)
            x += 16
        else:
            # before the start: a grey ring, "not recording"
            surf.circle(x + 7, cy, 7, th.bar_muted, False)
            x += 16
        left = x + 8             # sensor icons stay to the right of this
        # right side, from the right edge: battery, then one slot per icon
        rx = self._battery(surf, SCREEN_W - 8, cy, icons, batt) - 4
        iy = cy - draw.ICON // 2
        rx -= PITCH
        draw.gnss(surf, rx + 2, iy, th.ok, bool(icons & I_FIX), th.bar_muted, bg)
        if icons & I_PHONE:
            rx -= PITCH
            draw.ble(surf, rx + 2, iy, fg)
        if icons & I_LOCK:
            rx -= PITCH
            draw.padlock(surf, rx + 2, iy, fg)
        sens = self._sens
        if sens >= 0:
            for g in ORDER:
                code = (sens >> (3 * g)) & 7
                st = code & 3
                if not st:
                    continue
                if rx - PITCH < left:
                    break
                rx -= PITCH
                self._sensor_icon(surf, g, st, code & S_LOW, rx + 2, iy)
        else:
            if icons & I_POWER and rx - PITCH >= left:
                rx -= PITCH
                draw.bolt(surf, rx + 2, iy, draw.ICON, th.warn)
            if icons & I_HR and rx - PITCH >= left:
                rx -= PITCH
                draw.heart(surf, rx + 2, iy, th.rec)
