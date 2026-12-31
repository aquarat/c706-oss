# SPDX-License-Identifier: GPL-3.0-or-later
"""Graphs of a past ride (decision 261229-172517-85): heart rate, power,
elevation, temperature and speed over the ride, one screen each, opened
from the rows of a ride's summary in Menu > Rides.

The columns come from c706.record.series (one pass over the FIT records,
cached in a sidecar per ride); while they are worked out the plot shows
how far it got, 25 ms of work per frame at the touch poll rate. The plot is drawn with
gfx.Surface.graph like the graph fields: filled and outlined, heart rate
and power coloured by the rider's zones. x is ride time by default (one
record per running second, so time columns are exact and every ride has
them); C switches to distance and back (kept for the next graph).

Keys: D / E next / previous graph, C time / distance, hold D / E moves the
reading line, A back, B closes the menus. Touch: a tap or drag on the plot
puts a reading line there (time, value, distance at that point), a tap on
the axis labels switches the axis, a swipe right goes back, left to the
next graph.
"""

from c706 import input as I
from c706.record import series as SR
from c706.telemetry import units as U
from c706.telemetry import zones as Z
from c706.ui.layouts import CONTENT_H, CONTENT_Y, SCREEN_H, SCREEN_W
from c706.ui.menu import TITLE_H, draw_title
from c706.ui.screen import Screen

LABELS = ("Heart rate", "Power", "Elevation", "Temperature", "Speed")
SHORT = ("HR", "Power", "Elevation", "Temp", "Speed")      # the reading line's caption
QUANT = ("hr", "power", "altitude", "temperature", "speed")
ZONE = ("hr", "power", None, None, None)
MIN_SPAN = (20, 100, 60, 50, 500)        # stored units: 20 bpm, 100 W, 30 m, 5 degC, 5 m/s
FROM_ZERO = (False, True, False, False, True)

STATS_Y = CONTENT_Y + TITLE_H            # 82
STATS_H = 56
PX = 44
PW = SR.W                                # 268
PY = STATS_Y + STATS_H + 12              # 150
PH = 256
AXIS_Y = PY + PH + 4                     # x labels
HINT_Y = SCREEN_H - 26
STEP_MS = 25                             # build work per frame while the graph waits for it
MOVE_COLS = 8                            # a D / E hold moves the reading line this far

_axis = ["time"]                         # time / distance, kept between graphs


def channels(s):
    """Channel indexes a ride's summary says it recorded (records written
    before the altitude / temperature fields existed: both offered)."""
    out = []
    if s.get("hr_avg") is not None:
        out.append(0)
    if s.get("power_avg") is not None:
        out.append(1)
    ext = s.get("ext", True)
    if s.get("alt_max") is not None or not ext:
        out.append(2)
    if s.get("temp_avg") is not None or not ext:
        out.append(3)
    if s.get("speed_avg") is not None:
        out.append(4)
    return out


def graph_rows(app, s):
    """[(label, action)] for a ride's summary: one row per recorded channel."""
    out = []
    chans = channels(s)
    for c in chans:
        out.append((LABELS[c], (lambda a, c=c: GraphScreen(a, s, c, chans))))
    return out


def _unit(app, c):
    return U.default_unit(QUANT[c], app.profile)


def value_parts(app, c, v):
    """(text, unit) of a stored value of channel c in the rider's units."""
    if v is None or v == SR.NO_DATA:
        return U.format(QUANT[c], None, _unit(app, c), app.profile)
    return U.format(QUANT[c], v / SR.SCALE[c], _unit(app, c), app.profile)


def value_text(app, c, v, unit=True):
    t, u = value_parts(app, c, v)
    return (t + " " + u) if unit and u else t


def _dur(s):
    s = int(s)
    if s < 3600:
        return "%d:%02d" % (s // 60, s % 60)
    return "%d:%02d" % (s // 3600, (s // 60) % 60)


class GraphScreen(Screen):
    def __init__(self, app, s, c, chans):
        Screen.__init__(self, app)
        self.s = s
        self.chans = chans
        self.c = c
        self.title = LABELS[c]
        self.cx = None            # reading line column
        self._pct = -1
        self._held = False
        self._zones = bytearray(PW)
        self._zkey = None         # (channel, axis) the zone colours were worked out for
        self._ready = False
        self._plot = False        # stats and plot to draw again (reading line moved)

    # ---- data ----

    def enter(self):
        self.full = True
        self._zkey = None
        self._ready = SR.GRAPHS.want(self.app.root, self.s)

    def tick(self, now):
        g = SR.GRAPHS
        if self._ready or g.failed:
            self.animating = False
            return
        # frames at the touch rate while the columns are worked out (the
        # rider is waiting for them), STEP_MS of work in each
        self.animating = True
        if g.step(STEP_MS, self.app.clock):
            self._ready = True
            self.animating = False
            self.full = True
        elif g.failed:
            self.animating = False
            self.full = True          # "could not be read"

    def ser(self):
        return SR.GRAPHS.series if self._ready else None

    def by_distance(self):
        ser = self.ser()
        return _axis[0] == "distance" and ser is not None and ser.d_time is not None

    def columns(self):
        ser = self.ser()
        if ser is None:
            return None
        return ser.d[self.c] if self.by_distance() else ser.t[self.c]

    def vrange(self, vals):
        lo = 32767
        hi = -32768
        for v in vals:
            if v != SR.NO_DATA:
                if v < lo:
                    lo = v
                if v > hi:
                    hi = v
        if hi < lo:
            return 0, 1
        c = self.c
        if FROM_ZERO[c] and lo > 0:
            lo = 0
        span = hi - lo
        if span < MIN_SPAN[c]:
            extra = MIN_SPAN[c] - span
            if FROM_ZERO[c]:
                hi += extra
            else:
                lo -= extra // 2
                hi += extra - extra // 2
            span = hi - lo
        pad = span // 16 + 1
        if not (FROM_ZERO[c] and lo == 0):
            lo -= pad
        hi += pad
        return lo, hi

    # ---- drawing ----

    def render(self, surf, dirty):
        app = self.app
        th = app.theme
        if self.full:
            surf.fill_rect(0, CONTENT_Y, SCREEN_W, CONTENT_H, th.bg)
            draw_title(app, surf, self.title)
            self._pct = -1
            if self._ready:
                self._draw_all(surf)
            elif SR.GRAPHS.failed:
                self._message(surf, "The ride file could not be read", None)
            dirty.add(0, CONTENT_Y, SCREEN_W, CONTENT_H)
            self.full = False
            self._plot = False
            if self._ready:
                return
        if self._plot:
            self._plot = False
            if self._ready:
                self._draw_stats(surf)
                self._draw_plot(surf)
                dirty.add(0, STATS_Y, SCREEN_W, PY + PH + 4 - STATS_Y)
            return
        if not self._ready and not SR.GRAPHS.failed:
            p = int(SR.GRAPHS.progress() * 100)
            if p != self._pct:
                self._pct = p
                self._message(surf, "Reading the ride", p)
                dirty.add(0, PY, SCREEN_W, PH)

    def _message(self, surf, text, pct):
        app = self.app
        th = app.theme
        f = app.fonts
        surf.fill_rect(0, PY, SCREEN_W, PH, th.bg)
        cy = PY + PH // 2
        tf, t, tw = f.fit("body", text, SCREEN_W - 32)
        surf.text(tf, t, (SCREEN_W - tw) // 2, cy - tf.height - 6, th.fg)
        if pct is not None:
            bw = SCREEN_W - 80
            surf.fill_rect(40, cy + 8, bw, 8, th.button_bg)
            surf.fill_rect(40, cy + 8, bw * pct // 100, 8, th.accent)
            pt = "%d %%" % pct
            pw = f.small.measure(pt)
            surf.text(f.small, pt, (SCREEN_W - pw) // 2, cy + 24, th.muted)

    def _draw_all(self, surf):
        self._draw_stats(surf)
        self._draw_plot(surf)
        self._draw_axis(surf)

    def _cells(self, surf, cells):
        """Three cells across the stats row: label, value, unit (small, like
        the summary's figures)."""
        app = self.app
        th = app.theme
        f = app.fonts
        surf.fill_rect(0, STATS_Y, SCREEN_W, STATS_H, th.bg)
        cw = (SCREEN_W - 16) // 3
        for i in range(len(cells)):
            label, text, unit = cells[i]
            x = 12 + i * cw
            lf, lab, _ = f.fit("cap", label.upper(), cw - 8)
            surf.text(lf, lab, x, STATS_Y + 3 + f.cap.ascent - lf.ascent, th.muted)
            uw = f.small.measure(unit) + 4 if unit else 0
            vf, t, tw = f.fit("body_bold", text, cw - 8 - uw)
            base = STATS_Y + 20 + f.body_bold.ascent
            surf.text(vf, t, x, base - vf.ascent, th.fg)
            if unit:
                surf.text(f.small, unit, x + tw + 4, base - f.small.ascent, th.muted)
        surf.hline(14, STATS_Y + STATS_H - 1, SCREEN_W - 28, th.divider)

    def _draw_stats(self, surf):
        app = self.app
        c = self.c
        ser = self.ser()
        st = ser.stats[c] if ser is not None else None
        if self.cx is not None and st is not None:
            self._cells(surf, self._reading())
            return
        if st is None:
            self._cells(surf, (("Min", "--", ""), ("Avg", "--", ""), ("Max", "--", "")))
            return
        mn, av, mx = st
        s = self.s

        def cell(label, v):
            t, u = value_parts(app, c, v)
            return (label, t, u)
        if c == 1:
            np_ = s.get("np")
            cells = (cell("Avg", av), cell("NP", np_), cell("Max", mx))
        elif c == 2:
            t, u = U.format("altitude", s.get("ascent"), _unit(app, 2), app.profile)
            cells = (cell("Min", mn), cell("Max", mx), ("Ascent", t, u))
        elif c == 4:
            sa = s.get("speed_avg")
            # the ride's average (distance / time), not the mean of the records
            cells = (cell("Avg", int(sa * 100 + 0.5) if sa is not None else av),
                     cell("Max", mx), cell("Min", mn))
        else:
            cells = (cell("Min", mn), cell("Avg", av), cell("Max", mx))
        self._cells(surf, cells)

    def _reading(self):
        """The reading line's cells: where (time or distance), the value, the other axis."""
        app = self.app
        ser = self.ser()
        i = self.cx
        vals = self.columns()
        v = vals[i] if vals is not None else SR.NO_DATA
        du = U.default_unit("distance", app.profile)
        if self.by_distance():
            other = ser.d_time[i]
            t, u = U.format("distance", ser.dist * (i + 0.5) / PW, du, app.profile)
            where = ("Distance", t, u)
            ot = ("Time", _dur(other * 10) if other != SR.NO_DATA else "--", "")
        else:
            other = ser.t_dist[i]
            where = ("Time", _dur(ser.n * (i + 0.5) / PW), "")
            t, u = U.format("distance", other * 10 if other != SR.NO_DATA else None, du,
                            app.profile)
            ot = ("Distance", t, u)
        t, u = value_parts(app, self.c, v)
        return (where, (SHORT[self.c], t, u), ot)

    def _draw_plot(self, surf):
        app = self.app
        th = app.theme
        f = app.fonts
        c = self.c
        surf.fill_rect(0, PY - 10, SCREEN_W, PH + 14, th.bg)
        vals = self.columns()
        if vals is None or SR.GRAPHS.series.stats[c] is None:
            self._message(surf, "Not recorded on this ride", None)
            return
        lo, hi = self.vrange(vals)
        kind = ZONE[c]
        zs = self._zones
        zk = (c, self.by_distance())
        if zk != self._zkey:
            self._zkey = zk
            prof = app.profile
            for i in range(PW):
                v = vals[i]
                z = Z.zone_of(kind, v, prof) if kind is not None and v != SR.NO_DATA else None
                zs[i] = z if z is not None else 0
        # grid: top, middle, bottom with their values at the left
        for k in range(3):
            y = PY + (PH - 1) * k // 2
            surf.hline(PX, y, PW, th.divider)
            v = hi - (hi - lo) * k // 2
            t = value_text(app, c, v, False)
            lf, t, tw = f.fit("small", t, PX - 6)
            ty = y - lf.height // 2
            if ty < PY - 8:
                ty = PY - 8
            if ty + lf.height > PY + PH + 2:
                ty = PY + PH + 2 - lf.height
            surf.text(lf, t, PX - 5 - tw, ty, th.muted)
        surf.graph(PX, PY, PW, PH, vals, zs, th.zone_fill(kind), PW - 1, lo, hi, 0)
        surf.graph(PX, PY, PW, PH, vals, zs, th.zone_line(kind), PW - 1, lo, hi, 1)
        i = self.cx
        if i is not None:
            x = PX + i
            surf.vline(x, PY, PH, th.fg)
            v = vals[i]
            if v != SR.NO_DATA and hi > lo:
                y = PY + PH - 1 - (v - lo) * (PH - 1) // (hi - lo)
                surf.circle(x, y, 4, th.fg, True)

    def _draw_axis(self, surf):
        app = self.app
        th = app.theme
        f = app.fonts
        ser = self.ser()
        surf.fill_rect(0, AXIS_Y, SCREEN_W, SCREEN_H - AXIS_Y, th.bg)
        if ser is None:
            return
        if self.by_distance():
            u = U.default_unit("distance", app.profile)
            labels = []
            for k in range(3):
                t, uu = U.format("distance", ser.dist * k / 2.0, u, app.profile)
                labels.append(t + (" " + uu if k == 2 else ""))
            cap = "Distance"
        else:
            labels = [_dur(ser.n * k // 2) for k in range(3)]
            cap = "Ride time"
        for k in range(3):
            t = labels[k]
            tw = f.small.measure(t)
            x = PX + (PW - 1) * k // 2 - tw // 2
            if x + tw > SCREEN_W - 4:
                x = SCREEN_W - 4 - tw
            if k == 0:
                x = PX
            surf.text(f.small, t, x, AXIS_Y, th.muted)
        hint = cap + ("  \u00b7  C: by " + ("time" if self.by_distance() else "distance")
                      if ser.d_time is not None else "")
        hf, hint, hw = f.fit("small", hint, SCREEN_W - 24)
        surf.text(hf, hint, (SCREEN_W - hw) // 2, HINT_Y, th.faint)

    def _redraw(self):
        """Stats and plot again at the next render (the reading line moved)."""
        self._plot = True

    # ---- input ----

    def switch(self, d):
        n = len(self.chans)
        if n < 2:
            return
        k = self.chans.index(self.c) if self.c in self.chans else 0
        self.c = self.chans[(k + d) % n]
        self.title = LABELS[self.c]
        self.app.status.title = self.title
        self.full = True

    def toggle_axis(self):
        ser = self.ser()
        if ser is None or ser.d_time is None:
            return
        _axis[0] = "time" if _axis[0] == "distance" else "distance"
        self.full = True

    def _set_cx(self, x):
        i = x - PX
        if i < 0:
            i = 0
        if i >= PW:
            i = PW - 1
        if i != self.cx:
            self.cx = i
            self._redraw()

    def _in_plot(self, x, y):
        return PX - 8 <= x < PX + PW + 8 and PY - 8 <= y < PY + PH + 8

    def event(self, ev):
        app = self.app
        t = ev[0]
        if t == I.EV_KEY:
            k = ev[1]
            a = ev[2]
            if a == I.CLICK:
                if k == I.KEY_A:
                    app.pop()
                elif k == I.KEY_B:
                    app.close_menus()
                elif k == I.KEY_C:
                    self.toggle_axis()
                elif k == I.KEY_D:
                    self.switch(1)
                elif k == I.KEY_E:
                    self.switch(-1)
                return True
            if a == I.HOLD or a == I.REPEAT:
                if self._ready and k in (I.KEY_D, I.KEY_E):
                    i = PW // 2 if self.cx is None else self.cx
                    self._set_cx(PX + i + (MOVE_COLS if k == I.KEY_D else -MOVE_COLS))
                    return True
            return False
        if t == I.EV_TAP:
            x = ev[1]
            y = ev[2]
            if y < STATS_Y:
                if y >= CONTENT_Y and x < 70:
                    app.pop()
                return True
            if self._ready and self._in_plot(x, y):
                self._set_cx(x)
            elif y >= AXIS_Y:
                self.toggle_axis()
            elif self.cx is not None:
                self.cx = None
                self._redraw()
            return True
        if t == I.EV_SWIPE:
            if ev[1] == I.SWIPE_RIGHT:
                app.pop()
            elif ev[1] == I.SWIPE_LEFT:
                self.switch(1)
            return True
        return False

    def drag(self, ev):
        """A stroke that starts on the plot moves the reading line (any
        direction); strokes elsewhere stay swipes."""
        d = ev[2]
        if ev[1] == I.DRAG_START:
            if not self._ready or not self._in_plot(d.x0, d.y0):
                return False
            self._held = True
            self._set_cx(d.x)
            return True
        if not self._held:
            return False
        self._set_cx(d.x)
        if ev[1] == I.DRAG_END:
            self._held = False
        return True
