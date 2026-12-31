# SPDX-License-Identifier: GPL-3.0-or-later
"""Route profile and climb fields: large data fields drawn by themselves
(the pattern of ui/gnss_view.py), reading app.nav (c706.route.nav.Nav).

route_profile (ProfileView): the elevation profile of the loaded route with
"you are here", climbs coloured by grade (the rest grey), the part ridden
paler, distance and ascent to go.

  mode   min cell (w x h)  contents
  full   280 x 180         header (to go, ascent to go), profile with
                           elevation and distance labels, climb numbers
  graph  150 x 96          one header line, profile
  text    90 x 40          distance to go, ascent to go

climb (ClimbView): during a climb of the route, the rest of the climb
(profile from here to the top, coloured by grade), distance and ascent to
the top, current and average grade, "Climb 2/5"; before a climb, the next
one; without a route, the live climb from the barometric altitude (distance,
gain and grade so far: nothing is known about the top). Same modes and
minimum sizes.

On the 320 x 448 content area: layouts 1, 2 and the wide cell of 3t -> full;
3, 4, 5, 6, 7, 8, the narrow cells of 3t and the full-width map strip ->
graph; 10 and the narrow map cells -> text.

Grade colours (c706.ui.palette.grade_rgb(), current palette): below 3 %,
3-6, 6-9, 9-12, 12 % and more; a lightness ramp like the zone colours, so
the bands stay apart under colour-vision deficiency. Descents and the
parts outside climbs are grey.

Scale (decision 261228-181031-01): the field key "scale" holds the metres
shown ahead (config.CLIMB_SCALES, config.PROFILE_SCALES); absent = the
automatic scale, the rest of the climb (the whole climb before it) or the
whole route. zoom(-1 / +1) steps through the fixed scales and the automatic
one, sorted by the length they show now; the data page calls it on a D / E
hold (D in, E out, as on the map) and keeps the result in pages.json. A
fixed climb scale shows the road ahead from the rider, past the top when
the climb ends inside it (the top marked by a line); a fixed profile scale
starts a tenth of it behind the rider. For 2 s after a change the chart
shows the scale in its top-left corner.

Redraw: poll() compares a few ints (marker column, rounded values, state)
and draws only when one changed; drawing a profile is one 1-px fill per
column.
"""

from c706 import compat, config
from c706.ui import theme as T

PROFILE_ID = "route_profile"
CLIMB_ID = "climb"
SOURCES = (PROFILE_ID, CLIMB_ID)
MIN_SIZE = {"full": (280, 180), "graph": (150, 96), "text": (90, 40)}
MODES = ("full", "graph", "text")
PAD = 6
GRADE_STEPS = (3.0, 6.0, 9.0, 12.0)
GRADE_SPAN_M = 100.0        # grade colour from the slope over at least this
AUTO = 0                    # the automatic scale (no "scale" key)
SCALE_HINT_MS = 2000        # the scale label after a change
BEHIND = 0.1                # a fixed route profile window starts this much behind


def step_scale(cur, fixed, auto_len, step):
    """The scale after one step: the fixed scales and AUTO (showing auto_len m
    now) sorted by length; step -1 = shorter (zoom in), +1 = longer. Clamped
    at the ends."""
    lv = [(m, m) for m in fixed]
    lv.append((auto_len if auto_len and auto_len > 0 else fixed[-1] * 2, AUTO))
    lv.sort(key=lambda t: t[0] + (0 if t[1] == AUTO else 1))
    if cur not in fixed:
        cur = AUTO
    i = 0
    for j in range(len(lv)):
        if lv[j][1] == cur:
            i = j
            break
    i += step
    if i < 0:
        i = 0
    if i >= len(lv):
        i = len(lv) - 1
    return lv[i][1]


def mode_for(w, h):
    for m in MODES:
        mw, mh = MIN_SIZE[m]
        if w >= mw and h >= mh:
            return m
    return None


def fits(sid, w, h):
    return mode_for(w, h) is not None


def grade_index(g):
    """0..4 for < 3, 3-6, 6-9, 9-12, >= 12 %."""
    i = 0
    for s in GRADE_STEPS:
        if g >= s:
            i += 1
    return i


class _Pal:
    def __init__(self, th, name):
        from c706.ui import palette as P
        # five grade bands, then the flat grey (palette.grade_rgb; the night
        # theme lifts the darkest band there)
        rgbs = P.grade_rgb("night" if th.name == "night" else "day", name)
        self.grade = [T.rgb(c[0], c[1], c[2]) for c in rgbs[:5]]
        f = rgbs[5]
        self.flat = T.rgb(f[0], f[1], f[2])
        self.grade_done = [T.blend(c, th.bg, 0.55) for c in self.grade]
        self.flat_done = T.blend(self.flat, th.bg, 0.55)
        self.edge = th.fg
        self.grid = T.blend(th.faint, th.bg, 0.5)
        self.marker = th.accent


_PALS = {}


def palette(th):
    try:
        from c706.ui import palette as P
        name = P.current()
    except ImportError:
        name = "standard"
    key = th.name + "/" + name
    p = _PALS.get(key)
    if p is None or p.bg != th.bg:
        p = _Pal(th, name)
        p.bg = th.bg
        _PALS[key] = p
    return p


# ---- text helpers -----------------------------------------------------------------

def _imperial(app):
    return getattr(getattr(app, "profile", None), "units", "metric") == "imperial"


def dist_text(m, imperial=False):
    """'3.2 km', '850 m', '2.0 mi', '900 ft'."""
    if m is None:
        return "--"
    if imperial:
        mi = m / 1609.344
        if mi < 0.2:
            return "%d ft" % int(m * 3.28084 + 0.5)
        return ("%.1f mi" % mi) if mi < 99.95 else ("%d mi" % int(mi + 0.5))
    if m < 1000.0:
        return "%d m" % int(m + 0.5)
    km = m / 1000.0
    return ("%.1f km" % km) if km < 99.95 else ("%d km" % int(km + 0.5))


def alt_text(m, imperial=False, sign=True):
    if m is None:
        return "--"
    v = int(m * 3.28084 + 0.5) if imperial else int(m + 0.5)
    return ("+%d %s" if sign else "%d %s") % (v, "ft" if imperial else "m")


def grade_text(g):
    if g is None:
        return "-- %"
    return "%.1f %%" % g


def split_unit(s):
    """('3.2', 'km') from '3.2 km'."""
    i = s.find(" ")
    return (s, "") if i < 0 else (s[:i], s[i + 1:])


# ---- profile drawing --------------------------------------------------------------

def draw_profile(surf, pal, prof, d0, d1, x, y, w, h, climbs=None, colour_all=False,
                 done_d=None, lo=None, hi=None, min_span=40.0):
    """Profile of prof between distances d0..d1 into the box; climbs (sorted
    Climb list) coloured by grade (all of it with colour_all); the part
    before done_d paler. Returns (lo, hi) of the elevation scale."""
    if w < 2 or h < 2 or d1 <= d0:
        return lo, hi
    span = (d1 - d0) / w
    if lo is None or hi is None:
        lo = hi = prof.at(d0)
        c = 0
        while c <= w:
            e = prof.at(d0 + c * span)
            if e < lo:
                lo = e
            if e > hi:
                hi = e
            c += 2
        if hi - lo < min_span:
            mid = (hi + lo) * 0.5
            lo = mid - min_span * 0.5
            hi = mid + min_span * 0.5
        pad = (hi - lo) * 0.08
        lo -= pad
        hi += pad
    k = h / (hi - lo)
    half = span * 0.5
    gs = GRADE_SPAN_M * 0.5 if half < GRADE_SPAN_M * 0.5 else half
    ci = 0
    nc = len(climbs) if climbs else 0
    base = y + h
    for c in range(w):
        d = d0 + (c + 0.5) * span
        e = prof.at(d)
        top = base - int((e - lo) * k + 0.5)
        if top < y:
            top = y
        if top > base - 1:
            top = base - 1
        inside = colour_all
        if not inside and nc:
            while ci < nc and climbs[ci].end < d:
                ci += 1
            inside = ci < nc and climbs[ci].start <= d
        done = done_d is not None and d < done_d
        if inside:
            g = prof.grade(d - gs, d + gs)
            col = (pal.grade_done if done else pal.grade)[grade_index(g)] if g > 0.0 else \
                (pal.flat_done if done else pal.flat)
        else:
            col = pal.flat_done if done else pal.flat
        surf.fill_rect(x + c, top, 1, base - top, col)
        surf.fill_rect(x + c, top, 1, 2, pal.edge)
    return lo, hi


def _marker(surf, pal, th, x, y, h, cx, ey, on):
    surf.fill_rect(cx - 1, y, 2, h, pal.marker if on else th.faint)
    if on:
        surf.circle(cx, ey, 6, th.bg, True)
        surf.circle(cx, ey, 4, pal.marker, True)
    else:
        surf.circle(cx, ey, 5, th.faint, False)


# ---- the cells ----------------------------------------------------------------------

class _View:
    """FieldCell interface: setup(), invalidate(), poll() -> bool, draw(surf);
    x, y, w, h, dirty, text."""

    def __init__(self, app, fcfg, rect, sid):
        self.app = app
        self.x, self.y, self.w, self.h = rect
        self.sid = fcfg.get("src", sid)
        self.src = None
        self.style = "plain"
        self.graph = None
        self.mode = mode_for(self.w, self.h) or "text"
        self.dirty = True
        self.text = ""
        self.draws = 0
        sc = fcfg.get("scale", AUTO)
        self.scale = sc if sc in self.FIXED else AUTO
        self._hint_t = None
        self.setup()

    FIXED = ()
    AUTO_LABEL = "Auto"

    def auto_len(self):
        """Metres the automatic scale shows now (None when unknown)."""
        return None

    def zoom(self, step):
        """One scale step (-1 in, +1 out); True when the scale changed. The
        scale label shows either way (feedback at the ends too)."""
        if self.mode == "text":
            return False
        sc = step_scale(self.scale, self.FIXED, self.auto_len(), step)
        self._hint_t = self.app.clock.ticks_ms()
        self.dirty = True
        if sc == self.scale:
            return False
        self.scale = sc
        return True

    def set_scale(self, sc):
        self.scale = sc if sc in self.FIXED else AUTO
        self.dirty = True

    def scale_label(self, imperial=False):
        if self.scale == AUTO:
            return self.AUTO_LABEL
        return dist_text(self.scale, imperial)

    def scale_options(self, imperial=False):
        """(value, label) pairs for the page menu, AUTO first."""
        out = [(AUTO, self.AUTO_LABEL)]
        for m in self.FIXED:
            out.append((m, dist_text(m, imperial)))
        return out

    def _hint_on(self):
        t = self._hint_t
        if t is None:
            return False
        if compat.ticks_diff(self.app.clock.ticks_ms(), t) >= SCALE_HINT_MS:
            self._hint_t = None
            return False
        return True

    def _scale_hint(self, surf, th, box):
        """'Scale 2 km' in the top-left corner of the chart box."""
        if box is None or not self._hint_on():
            return
        s = "Scale " + self.scale_label(_imperial(self.app))
        f, s, sw = self.app.fonts.fit("small", s, box[2] - 8)
        surf.fill_rect(box[0], box[1], sw + 8, f.height + 4, th.bg)
        surf.text(f, s, box[0] + 4, box[1] + 2, th.fg)

    def setup(self):
        f = self.app.fonts
        self.f_cap = f.cap
        self.f_small = f.small
        self.f_tiny = f.words[-1]
        self.invalidate()

    def invalidate(self):
        self.dirty = True
        self._key = None
        self._route = None

    def _nav(self):
        return getattr(self.app, "nav", None)

    def _line(self, surf, role, s, x, y, avail, c, right=False):
        f, s, w = self.app.fonts.fit(role, s, avail)
        surf.text(f, s, x + avail - w if right else x, y, c)
        return w

    def _big_value(self, surf, s, x, y, w, h, c, unit_c):
        """'3.2 km' as a large number with a caption-size unit, within w x h."""
        fonts = self.app.fonts
        num, unit = split_unit(s)
        fu = self.f_cap
        uw = fu.measure(unit) + 4 if unit else 0
        best = None
        for f in fonts.digits:
            if f.height > h + 6:
                continue
            if f.measure(num) + uw <= w:
                best = f
                break
        if best is None:
            best = fonts.words[-1]
        adv = surf.text(best, num, x, y, c)
        if unit:
            asc = best.ascent
            surf.text(fu, unit, x + adv + 4, y + asc - fu.ascent, unit_c)

    def poll(self):
        k = self._state() * 2 + (1 if self._hint_on() else 0)
        nav = self._nav()
        ar = nav.active if nav is not None else None
        if self.dirty or k != self._key or ar is not self._route:
            self._key = k
            self._route = ar
            return True
        return False


class ProfileView(_View):
    FIXED = config.PROFILE_SCALES
    AUTO_LABEL = "Whole route"

    def __init__(self, app, fcfg, rect):
        _View.__init__(self, app, fcfg, rect, PROFILE_ID)

    def auto_len(self):
        nav = self._nav()
        ar = nav.active if nav is not None else None
        return ar.total if ar is not None else None

    def window(self, ar):
        """(d0, d1) of the chart: the whole route, or the fixed scale from a
        tenth of it behind the rider."""
        tot = ar.total
        if self.scale == AUTO or self.scale >= tot:
            return 0.0, tot
        a = ar.matcher.along or 0.0
        d0 = a - self.scale * BEHIND
        if d0 < 0.0:
            d0 = 0.0
        d1 = d0 + self.scale
        if d1 > tot:
            d1 = tot
            d0 = tot - self.scale
        return d0, d1

    def setup(self):
        _View.setup(self)
        self._cbox = self._chart_rect()

    def _chart(self):
        return self._cbox

    def _chart_rect(self):
        x, y, w, h = self.x, self.y, self.w, self.h
        if self.mode == "full":
            top = y + self.f_cap.ascent + 12
            left = x + PAD + self.f_tiny.measure("8888") + 4
            bottom = y + h - self.f_tiny.ascent - 8
            return left, top, x + w - PAD - left, bottom - top
        if self.mode == "graph":
            top = y + self.f_cap.ascent + 10
            return x + PAD, top, w - 2 * PAD, y + h - 4 - top
        return None

    def _state(self):
        nav = self._nav()
        ar = nav.active if nav is not None else None
        if ar is None:
            return -1
        m = ar.matcher
        a = m.along
        ch = self._chart()
        col = -1
        off = 0
        if a is not None and ch is not None and ar.total > 0:
            d0, d1 = self.window(ar)
            col = int((a - d0) * ch[2] / (d1 - d0))
            off = int(d0 * ch[2] / (d1 - d0)) % 1000     # the window slid a pixel
        left = int(m.left() / 100.0) if a is not None else -1
        st = 1 if m.state == "on" else (2 if m.state == "off" else 0)
        # an int key: no tuple per poll
        return (((col + 2) * 4 + st) * 100000 + (left + 1) % 100000) * 1000 + off

    def draw(self, surf):
        app = self.app
        th = app.theme
        x, y, w, h = self.x, self.y, self.w, self.h
        surf.set_clip(x, y, w, h)
        surf.fill_rect(x, y, w, h, th.bg)
        nav = self._nav()
        ar = nav.active if nav is not None else None
        imp = _imperial(app)
        self.draws += 1
        if ar is None:
            self.text = "No route"
            self._msg(surf, th, "No route", "Menu > Routes" if self.mode == "full" else "")
        else:
            m = ar.matcher
            on = m.state == "on"
            left = m.left()
            asc = ar.asc_left()
            if left is None:
                left = ar.total
                asc = ar.profile.ascent_total() if ar.profile is not None else None
            t_left = dist_text(left, imp)
            t_asc = alt_text(asc, imp) if asc is not None else ""
            self.text = t_left
            ink = th.fg if on else th.muted
            if self.mode == "text":
                self._text_mode(surf, th, t_left, t_asc, ink)
            else:
                self._header(surf, th, ar, t_left, t_asc, ink, on)
                self._draw_chart(surf, th, ar, on)
        surf.clear_clip()
        self.dirty = False

    def _msg(self, surf, th, a, b):
        fonts = self.app.fonts
        f, a, aw = fonts.fit("body", a, self.w - 2 * PAD)
        yy = self.y + (self.h - f.height) // 2 - (8 if b else 0)
        surf.text(f, a, self.x + (self.w - aw) // 2, yy, th.muted)
        if b:
            fs, b, bw = fonts.fit("small", b, self.w - 2 * PAD)
            surf.text(fs, b, self.x + (self.w - bw) // 2, yy + f.height + 2, th.faint)

    def _text_mode(self, surf, th, t_left, t_asc, ink):
        fonts = self.app.fonts
        avail = self.w - 2 * PAD
        fb, t1, _ = fonts.fit("body_bold", t_left + " to go", avail)
        fs, t2, _ = fonts.fit("small", t_asc + " to go" if t_asc else "", avail)
        tot = fb.height + (fs.height if t2 else 0)
        yy = self.y + (self.h - tot) // 2
        surf.text(fb, t1, self.x + PAD, yy, ink)
        if t2:
            surf.text(fs, t2, self.x + PAD, yy + fb.height, th.muted)

    def _header(self, surf, th, ar, t_left, t_asc, ink, on):  # noqa: ARG002
        x = self.x + PAD
        avail = self.w - 2 * PAD
        y = self.y + 4
        s = t_left + " to go"
        if self.mode == "full":
            aw = self.app.fonts.fit("cap", t_asc, avail // 2)[2] if t_asc else 0
            self._line(surf, "cap", s, x, y, avail - aw - 10, ink)
            if t_asc:
                self._line(surf, "cap", t_asc, x, y, avail, ink, right=True)
        else:
            # narrow cells: the two numbers only ("8.8 km  +207 m")
            if t_asc:
                s = t_left + "  " + t_asc
            self._line(surf, "cap", s, x, y, avail, ink)

    def _draw_chart(self, surf, th, ar, on):
        pal = palette(th)
        cx, cy, cw, ch = self._chart()
        prof = ar.profile
        if prof is None:
            f = self.f_small
            msg = "No elevation data"
            surf.text(f, msg, cx + (cw - f.measure(msg)) // 2, cy + ch // 2 - f.ascent // 2,
                      th.muted)
            # still show progress as a bar
            a = ar.matcher.along
            surf.fill_rect(cx, cy + ch - 6, cw, 4, pal.flat)
            if a is not None:
                surf.fill_rect(cx, cy + ch - 6, int(cw * a / ar.total), 4, pal.marker)
            return
        a = ar.matcher.along
        d0, d1 = self.window(ar)
        span = d1 - d0
        lo, hi = draw_profile(surf, pal, prof, d0, d1, cx, cy, cw, ch, ar.climbs,
                              done_d=a, min_span=50.0)
        if self.mode == "full":
            ft = self.f_tiny
            imp = _imperial(self.app)
            for v, yy in ((hi, cy), (lo, cy + ch - ft.ascent - 2)):
                s = "%d" % int((v * 3.28084 if imp else v) + 0.5)
                surf.text(ft, s, cx - ft.measure(s) - 4, yy, th.muted)
            by = cy + ch + 4
            surf.text(ft, dist_text(d0, imp) if d0 > 0.0 else "0", cx, by, th.muted)
            s = dist_text(d1, imp)
            surf.text(ft, s, cx + cw - ft.measure(s), by, th.muted)
            # climb numbers above their tops
            for i in range(len(ar.climbs)):
                c = ar.climbs[i]
                if c.end < d0 or c.end > d1:
                    continue
                px = cx + int((c.end - d0) * cw / span)
                ey = cy + ch - int((prof.at(c.end) - lo) * ch / (hi - lo))
                s = "%d" % (i + 1)
                sw = ft.measure(s)
                tx = px - sw // 2
                if tx < cx:
                    tx = cx
                if tx + sw > cx + cw:
                    tx = cx + cw - sw
                ty = ey - ft.ascent - 6
                if ty < cy:
                    ty = cy
                surf.text(ft, s, tx, ty, th.fg)
        if a is not None and d0 <= a <= d1:
            mx = cx + int((a - d0) * cw / span)
            ey = cy + ch - int((prof.at(a) - lo) * ch / (hi - lo))
            _marker(surf, pal, th, cx, cy, ch, mx, ey, on)
        self._scale_hint(surf, th, (cx, cy, cw, ch))


class ClimbView(_View):
    FIXED = config.CLIMB_SCALES
    AUTO_LABEL = "To the top"

    def __init__(self, app, fcfg, rect):
        _View.__init__(self, app, fcfg, rect, CLIMB_ID)

    def auto_len(self):
        kind, data = self._what()
        if kind == "on":
            return data.tracker.to_top()[0]
        if kind == "next":
            return data.climbs[data.tracker.next].length
        return None

    def _what(self):
        """(kind, data): ('on', (route, i)), ('next', (route, i)), ('live', live),
        ('last', live), ('none', route or None)."""
        nav = self._nav()
        if nav is None:
            return "none", None
        ar = nav.active
        if ar is not None and ar.tracker is not None and ar.matcher.state == "on":
            tr = ar.tracker
            if tr.cur >= 0:
                return "on", ar
            if tr.next >= 0:
                return "next", ar
        lv = nav.live
        if lv.on:
            return "live", lv
        return "none", ar

    def _state(self):
        kind, data = self._what()
        g = self.app.tel.get("grade")
        gi = int(g * 2) if g is not None else -999
        if kind == "on":
            tr = data.tracker
            t = tr.to_top()
            return (1 * 64 + tr.cur) * 10000000 + int(t[0] / 10.0) * 1000 + (gi % 1000)
        if kind == "next":
            tr = data.tracker
            # a fixed scale shows the road from here: redraw every 10 m
            q = 100.0 if self.scale == AUTO else 10.0
            return (2 * 64 + tr.next) * 10000000 + int(tr.to_next() / q) * 1000 + (gi % 1000)
        if kind == "live":
            return 3 * 640000000 + int(data.gain()) * 100000 + int(data.length() / 10.0) * 1000 \
                + (gi % 1000)
        return 4 * 640000000 + (gi % 1000)

    def draw(self, surf):
        app = self.app
        th = app.theme
        x, y, w, h = self.x, self.y, self.w, self.h
        surf.set_clip(x, y, w, h)
        surf.fill_rect(x, y, w, h, th.bg)
        self.draws += 1
        kind, data = self._what()
        imp = _imperial(app)
        g = app.tel.get("grade")
        now = "Now " + grade_text(g)
        if kind == "on":
            ar = data
            tr = ar.tracker
            c = ar.climbs[tr.cur]
            d, up, avg = tr.to_top()
            title = "Climb %d/%d" % (tr.cur + 1, len(ar.climbs))
            self.text = title
            self._layout(surf, th, title, _cat(c), dist_text(d, imp), alt_text(up, imp),
                         now, "Avg " + grade_text(avg), "to top")
            if self.scale == AUTO:
                self._chart(surf, th, ar.profile, tr.along, c.end, True, tr.along)
            else:
                self._chart(surf, th, ar.profile, tr.along,
                            min(tr.along + self.scale, ar.total), False, tr.along,
                            ar.climbs, c.end)
        elif kind == "next":
            ar = data
            tr = ar.tracker
            c = ar.climbs[tr.next]
            title = "Next climb in " + dist_text(tr.to_next(), imp)
            self.text = title
            self._layout(surf, th, title, "%d/%d" % (tr.next + 1, len(ar.climbs)),
                         dist_text(c.length, imp), alt_text(c.gain, imp), now,
                         "Avg " + grade_text(c.grade), "long")
            if self.scale == AUTO or tr.along is None:
                self._chart(surf, th, ar.profile, c.start, c.end, True, None)
            else:
                self._chart(surf, th, ar.profile, tr.along,
                            min(tr.along + self.scale, ar.total), False, tr.along,
                            ar.climbs, c.end)
        elif kind == "live":
            lv = data
            title = "Climbing"
            self.text = title
            self._layout(surf, th, title, "", dist_text(lv.length(), imp),
                         alt_text(lv.gain(), imp), now, "Avg " + grade_text(lv.grade()), "so far")
            if self.mode == "full":
                self._hint(surf, th, "No route: no distance to the top")
            self._scale_hint(surf, th, self._chart_box)
        else:
            ar = data
            title = "No more climbs" if ar is not None and ar.climbs else "No climb"
            self.text = title
            self._layout(surf, th, title, "", None, None, now, "", "")
            if ar is None and self.mode == "full":
                self._hint(surf, th, "A climb shows here when the road rises")
            self._scale_hint(surf, th, self._chart_box)
        surf.clear_clip()
        self.dirty = False

    def _layout(self, surf, th, title, right, v1, v2, s1, s2, cap):
        """Header, two values (v1 distance, v2 ascent), a line of grades."""
        x = self.x + PAD
        avail = self.w - 2 * PAD
        y = self.y + 4
        fonts = self.app.fonts
        if self.mode == "text":
            fb, t1, _ = fonts.fit("body_bold", (v1 + "  " + v2) if v1 else title, avail)
            fs, t2, _ = fonts.fit("small", s1 + ("  " + s2 if s2 else ""), avail)
            tot = fb.height + fs.height
            yy = self.y + (self.h - tot) // 2
            surf.text(fb, t1, x, yy, th.fg)
            surf.text(fs, t2, x, yy + fb.height, th.muted)
            self._chart_box = None
            return
        rw = fonts.fit("cap", right, avail // 3)[2] if right else 0
        self._line(surf, "cap", title, x, y, avail - rw - 8, th.fg)
        if right:
            self._line(surf, "cap", right, x, y, avail, th.muted, right=True)
        y += self.f_cap.ascent + 8
        if self.mode == "graph":
            if v1:
                self._line(surf, "body_bold", v1 + "  " + v2 + "  " + s1, x, y, avail, th.fg)
            else:
                self._line(surf, "body_bold", s1, x, y, avail, th.fg)
            y += fonts.body_bold.height + 2
            self._chart_box = (x, y, avail, self.y + self.h - 4 - y)
            return
        # full
        vh = (self.h - 120) // 3
        if vh > 64:
            vh = 64
        if vh < 30:
            vh = 30
        if v1:
            half = avail // 2
            self._big_value(surf, v1, x, y, half - 6, vh, th.fg, th.muted)
            self._big_value(surf, v2, x + half, y, half, vh, th.fg, th.muted)
            y += vh + 6
            if cap:
                self._line(surf, "small", cap, x, y, avail, th.muted)
                y += self.f_small.height
        fb = fonts.body_bold
        self._line(surf, "body_bold", s1, x, y, avail // 2 - 6, th.fg)
        if s2:
            self._line(surf, "body_bold", s2, x + avail // 2, y, avail - avail // 2, th.fg)
        y += fb.height + 4
        self._chart_box = (x, y, avail, self.y + self.h - self.f_tiny.ascent - 10 - y)

    def _hint(self, surf, th, s):
        b = self._chart_box
        if b is None or b[3] < 20:
            return
        f, s, sw = self.app.fonts.fit("small", s, b[2])
        surf.text(f, s, b[0] + (b[2] - sw) // 2, b[1] + b[3] // 2 - f.height // 2, th.faint)

    def _chart(self, surf, th, prof, d0, d1, colour, here, climbs=None, top=None):
        """The profile d0..d1: all of it coloured by grade (colour) or the
        climbs only; top (a fixed scale) = the climb's top, marked by a line
        and its elevation when inside the window."""
        b = self._chart_box
        if b is None or prof is None or d1 - d0 < 1.0:
            return
        x, y, w, h = b
        if h < 16:
            return
        pal = palette(th)
        lo, hi = draw_profile(surf, pal, prof, d0, d1, x, y, w, h, climbs, colour, None,
                              min_span=30.0)
        ft = self.f_tiny
        imp = _imperial(self.app)
        e_lbl = None
        if top is None:
            e_lbl = (prof.at(d1), x + w)
        elif d0 < top < d1:
            tx = x + int((top - d0) * w / (d1 - d0))
            surf.fill_rect(tx, y, 1, h, th.muted)
            e_lbl = (prof.at(top), tx)
        if self.mode == "full":
            s = dist_text(d1 - d0, imp)
            surf.text(ft, s, x + w - ft.measure(s), y + h + 4, th.muted)
            surf.text(ft, "0", x, y + h + 4, th.muted)
            if e_lbl is not None:
                s = "%d" % int((e_lbl[0] * 3.28084 if imp else e_lbl[0]) + 0.5)
                sx = e_lbl[1] - ft.measure(s) - (0 if top is None else 3)
                if sx < x:
                    sx = x
                surf.text(ft, s, sx, y, th.muted)
        if here is not None:
            ey = y + h - int((prof.at(here) - lo) * h / (hi - lo))
            _marker(surf, pal, th, x, y, h, x + 1, ey, True)
        self._scale_hint(surf, th, b)


def _cat(c):
    from c706.route.c7r import CAT_NAMES
    return CAT_NAMES[c.cat] if 0 <= c.cat < len(CAT_NAMES) else ""


def make(app, f, rect):
    """The view for a field of source PROFILE_ID or CLIMB_ID."""
    if f.get("src") == CLIMB_ID:
        return ClimbView(app, f, rect)
    return ProfileView(app, f, rect)
