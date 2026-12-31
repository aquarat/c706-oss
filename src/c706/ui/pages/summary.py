# SPDX-License-Identifier: GPL-3.0-or-later
"""Ride summaries: the end-of-ride summary (after Save, "Ride saved" or "Ride
not saved"), a ride's detail from Menu > Rides and the totals screen
(decision 261229-165631-76).

All three are TileList screens: list-menu rows (ui/menu.py, so they scroll,
drag and glide like every menu) of two figures each, plus heading, caption,
information and action rows. A summary is the dict of
c706.record.history (base units); the screens format it with the rider's
units when they are built. The end-of-ride summary is the same rows as the
detail screen, in a shorter window above a Done button.
"""

from c706 import input as I
from c706.record.recorder import civil
from c706.telemetry import units as U
from c706.ui import draw
from c706.ui.layouts import SCREEN_H, SCREEN_W
from c706.ui.menu import ACTION, INFO, ROW_H, ROWS_Y, SUB, Item, ListMenu

BTN_H = 56
GRAPHS_AFTER = 4          # tile rows before the graph rows in a ride's summary
DONE_ROWS = 5             # rows above the Done button (4 with a "not saved" reason)
SEP = " \u00b7 "
DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


# ---- formatting -------------------------------------------------------------------

def fmt(app, quantity, v):
    """(text, suffix) of a value in base units, in the rider's default unit."""
    return U.format(quantity, v, U.default_unit(quantity, app.profile), app.profile)


def local_of(s):
    """Local seconds of a summary's start (its own UTC offset), or None."""
    st = s.get("start")
    if not st:
        return None
    return st + (s.get("tz") or 0) * 60


def clock_text(app, loc):
    """HH:MM of local seconds, 12 or 24 h as the profile says."""
    t = loc % 86400
    h = t // 3600
    m = (t // 60) % 60
    if getattr(app.profile, "clock", "24h") == "12h":
        ap = "am" if h < 12 else "pm"
        h = h % 12
        if h == 0:
            h = 12
        return "%d:%02d%s" % (h, m, ap)
    return "%02d:%02d" % (h, m)


def date_text(loc, year=True, weekday=True):
    """"Tue 29 Dec 2026" of local seconds."""
    y, mo, d = civil(loc)[0:3]
    t = "%d %s" % (d, MONTHS[mo - 1])
    if weekday:
        t = DAYS[(loc // 86400 + 3) % 7] + " " + t
    if year:
        t += " %d" % y
    return t


def size_text(n):
    if n is None:
        return "--"
    if n < 1024 * 1024:
        return "%d KB" % ((n + 1023) // 1024)
    return "%.1f MB" % (n / 1048576.0)


def utc_text(st):
    y, mo, d, h, mi, s = civil(st)
    return "%04d-%02d-%02d %02d:%02d" % (y, mo, d, h, mi)


def _tile(app, label, quantity, v):
    t, s = fmt(app, quantity, v)
    return (label, t, s)


def tiles(app, s):
    """[(label, text, suffix)] of a summary, most wanted first; power, heart
    rate, cadence and calories only when the ride had them."""
    out = [_tile(app, "Distance", "distance", s.get("dist")),
           _tile(app, "Moving time", "duration", s.get("moving")),
           _tile(app, "Avg speed", "speed", s.get("speed_avg")),
           _tile(app, "Ascent", "altitude", s.get("ascent"))]
    pw = s.get("power_avg") is not None
    hr = s.get("hr_avg") is not None
    if pw:
        out.append(_tile(app, "Avg power", "power", s.get("power_avg")))
        out.append(_tile(app, "Norm. power", "power", s.get("np")))
    if hr:
        out.append(_tile(app, "Avg HR", "hr", s.get("hr_avg")))
    if s.get("kcal"):
        out.append(_tile(app, "Calories", "energy", s.get("kcal")))
    out.append(_tile(app, "Ride time", "duration", s.get("timer")))
    out.append(_tile(app, "Elapsed time", "duration", s.get("elapsed")))
    out.append(_tile(app, "Max speed", "speed", s.get("speed_max")))
    out.append(_tile(app, "Descent", "altitude", s.get("descent")))
    if pw:
        out.append(_tile(app, "Max power", "power", s.get("power_max")))
        w = s.get("work")
        out.append(("Work", "--" if w is None else "%d" % w, "kJ"))
        if s.get("tss") is not None:
            out.append(("TSS", "%d" % int(s["tss"] + 0.5), ""))
            out.append(("IF", "%.2f" % s["if"] if s.get("if") is not None else "--", ""))
    if hr:
        out.append(_tile(app, "Max HR", "hr", s.get("hr_max")))
    if s.get("cad_avg") is not None:
        out.append(_tile(app, "Avg cadence", "cadence", s.get("cad_avg")))
    laps = s.get("laps")
    out.append(("Laps", "--" if laps is None else "%d" % laps, ""))
    return out


def head_texts(app, s):
    """(date line, time line) of a summary's heading row."""
    loc = local_of(s)
    if loc is None:
        return ("Date not known", s.get("route") or "")
    sub = clock_text(app, loc)
    el = s.get("elapsed")
    if el:
        sub += " \u2013 " + clock_text(app, loc + el)
    if s.get("type"):
        from c706.telemetry.ridetype import short
        sub += SEP + short(s["type"])     # the ride's type, before a long route name
    if s.get("route"):
        sub += SEP + s["route"]
    return (date_text(loc), sub)


# ---- rows ------------------------------------------------------------------------------

def head_item(label, sub):
    it = Item(label, INFO)
    it.head = sub
    return it


def caption_item(text, value=None):
    it = Item(text, INFO)
    it.cap = value or ""
    return it


def note_item(text):
    it = Item(text, INFO)
    it.note = True
    return it


def tile_items(pairs):
    out = []
    for i in range(0, len(pairs), 2):
        it = Item(pairs[i][0], INFO)
        it.tiles = (pairs[i], pairs[i + 1] if i + 1 < len(pairs) else None)
        out.append(it)
    return out


def summary_items(app, s, synced=None, actions=(), graphs=(), info=(), type_item=None):
    """Rows of a ride's summary: heading, figures, graph rows [(label,
    f(app) -> screen)], file facts, `info` lines (text), then actions
    [(label, f(app))]. synced: True / False shows the phone sync row.
    type_item: the "Ride type" row of a ride whose type can be changed
    (Menu > Rides): the first of the actions. The type itself is in the
    heading (head_texts)."""
    hl, hs = head_texts(app, s)
    out = [head_item(hl, lambda t=hs: t)]
    rows = tile_items(tiles(app, s))
    # the graph rows right after the main figures (the first screen), then the rest
    for it in rows[:GRAPHS_AFTER]:
        out.append(it)
    if graphs:
        out.append(caption_item("Graphs"))
        for label, f in graphs:
            out.append(Item(label, SUB, action=f))
        out.append(caption_item("More figures"))
    for it in rows[GRAPHS_AFTER:]:
        out.append(it)
    st = s.get("start")
    if st:
        out.append(Item("Start (UTC)", INFO, value=lambda t=utc_text(st): t))
    if s.get("route"):
        out.append(Item("Route", INFO, value=lambda t=s["route"]: t))
    if s.get("id"):
        out.append(Item("File", INFO, value=lambda t=s["id"] + ".fit": t))
        out.append(Item("File size", INFO, value=lambda t=size_text(s.get("size")): t))
    if synced is not None:
        out.append(Item("Phone sync", INFO,
                        value=lambda t="Synced" if synced else "Not synced": t))
    if s.get("partial"):
        out.append(Item("Totals from the records", INFO))
    if s.get("gaps"):
        out.append(Item("Part of the ride is not in the file", INFO))
    for text in info:
        out.append(Item(text, INFO))
    if type_item is not None:
        out.append(type_item)
    for label, f in actions:
        out.append(Item(label, ACTION, action=f))
    return out


# ---- the screen -------------------------------------------------------------------------

class TileList(ListMenu):
    """A list menu of summary rows. D / E scroll a row at a time (and stop on
    an action row when one comes into view); C runs the selected action. With
    done=True: a Done button under a shorter window, A / B / C close."""

    def __init__(self, app, title, items, done=False, note=None):
        ListMenu.__init__(self, app, title, items, -1)
        self.done = done
        self.note = note
        if done:
            self.back = False
            self.visible = DONE_ROWS - (1 if note else 0)
            self.rows_end = ROWS_Y + self.visible * ROW_H + 6

    # ---- selection: only action rows, and only in view ----

    def _pick(self, d=1):
        """Keep the selection when it is an action row in view, else the
        first one in view (the last for d < 0), else none (-1)."""
        top = self.top
        last = top + self.visible - 1
        n = len(self.items)
        if last >= n:
            last = n - 1
        s = self.sel
        if top <= s <= last and self.items[s].selectable():
            return
        rng = range(top, last + 1) if d > 0 else range(last, top - 1, -1)
        for i in rng:
            if self.items[i].selectable():
                self.sel = i
                return
        self.sel = -1

    def enter(self):
        moving = self._dragging or self.animating
        self.build()
        n = len(self.items)
        maxtop = n - self.visible if n > self.visible else 0
        if self.top > maxtop:
            self.top = maxtop
        if not moving:
            self.scroll = self.top * ROW_H
        self._clamp()
        if self.sel >= n:
            self.sel = -1
        self._pick()
        self.full = True

    def _scroll_to_sel(self):
        if 0 <= self.sel < len(self.items):
            ListMenu._scroll_to_sel(self)

    def move(self, d, wrap):
        n = len(self.items)
        if n == 0:
            return
        top = self.top
        vis = self.visible
        i = self.sel + d if self.sel >= 0 else (top if d > 0 else top + vis - 1)
        while top <= i < top + vis and 0 <= i < n:
            if self.items[i].selectable():
                self.sel = i
                return
            i += d
        maxtop = n - vis if n > vis else 0
        t = top + d
        if t > maxtop:
            t = 0 if wrap else maxtop
        elif t < 0:
            t = maxtop if wrap else 0
        self.top = t
        self.scroll = t * ROW_H
        e = t + vis - 1 if d > 0 else t        # the row that came into view
        if t != top and 0 <= e < n and self.items[e].selectable():
            self.sel = e
        else:
            self._pick(d)

    def page(self, d):
        n = len(self.items)
        maxtop = n - self.visible if n > self.visible else 0
        t = self.top + d * (self.visible - 1)
        if t > maxtop:
            t = maxtop
        if t < 0:
            t = 0
        self.top = t
        self.scroll = t * ROW_H
        self._pick(d)

    def _settle(self):
        ListMenu._settle(self)
        self._pick()

    # ---- drawing ----

    def render(self, surf, dirty):
        if self.full and self.done:
            self.draw_footer(surf)
            dirty.add(0, self.rows_end, SCREEN_W, SCREEN_H - self.rows_end)
        ListMenu.render(self, surf, dirty)

    def draw_footer(self, surf):
        app = self.app
        th = app.theme
        f = app.fonts
        y0 = self.rows_end
        surf.fill_rect(0, y0, SCREEN_W, SCREEN_H - y0, th.bg)
        by = SCREEN_H - BTN_H - 12
        if self.note:
            nf, lines = f.fit_wrap("small", self.note, SCREEN_W - 32, 2)
            y = by - 6 - len(lines) * (nf.height + 2)
            for ln in lines:
                w = nf.measure(ln)
                surf.text(nf, ln, (SCREEN_W - w) // 2, y, th.bad)
                y += nf.height + 2
        draw.button(surf, f.body_bold, "Done", 16, by, SCREEN_W - 32, BTN_H, th.accent, th.accent_fg)

    def draw_row(self, surf, i, y):
        it = self.items[i]
        tl = getattr(it, "tiles", None)
        if tl is not None:
            self._draw_tiles(surf, tl, y)
            return
        if getattr(it, "head", None) is not None:
            self._draw_head(surf, it, y)
            return
        if getattr(it, "cap", None) is not None:
            self._draw_caption(surf, it, y)
            return
        if getattr(it, "note", False):
            th = self.app.theme
            f = self.app.fonts
            surf.fill_rect(0, y, SCREEN_W - 5, ROW_H, th.bg)
            nf, t, w = f.fit("small", it.label, SCREEN_W - 32)
            surf.text(nf, t, 16, y + (ROW_H - nf.height) // 2, th.bad)
            return
        if it.kind == INFO and it.value is not None:
            self._draw_info(surf, it, y)
            return
        ListMenu.draw_row(self, surf, i, y)

    def _draw_tiles(self, surf, tl, y):
        app = self.app
        th = app.theme
        f = app.fonts
        surf.fill_rect(0, y, SCREEN_W - 5, ROW_H, th.bg)
        colw = SCREEN_W // 2 - 24
        for c in range(2):
            t = tl[c]
            if t is None:
                continue
            label, txt, suf = t
            x = 16 + c * (SCREEN_W // 2)
            lf, lab, _ = f.fit("cap", label.upper(), colw)
            surf.text(lf, lab, x, y + 3 + f.cap.ascent - lf.ascent, th.muted)
            sw = f.small.measure(suf) + 5 if suf else 0
            vf, txt, tw = f.fit("title", txt, colw - sw)
            base = y + 20 + f.title.ascent        # common baseline of value and unit
            surf.text(vf, txt, x, base - vf.ascent, th.fg)
            if suf:
                surf.text(f.small, suf, x + tw + 5, base - f.small.ascent, th.muted)
        surf.hline(14, y + ROW_H - 1, SCREEN_W - 28, th.divider)

    def _draw_head(self, surf, it, y):
        app = self.app
        th = app.theme
        f = app.fonts
        surf.fill_rect(0, y, SCREEN_W - 5, ROW_H, th.bg)
        w = SCREEN_W - 32
        lf, t, _ = f.fit("body_bold", it.label, w)
        surf.text(lf, t, 16, y + 1 + f.body_bold.ascent - lf.ascent, th.fg)
        sub = it.head() if callable(it.head) else it.head
        if sub:
            sf, t, _ = f.fit("small", sub, w)
            surf.text(sf, t, 16, y + 31 + f.small.ascent - sf.ascent, th.muted)
        surf.hline(14, y + ROW_H - 1, SCREEN_W - 28, th.divider)

    def _draw_caption(self, surf, it, y):
        app = self.app
        th = app.theme
        f = app.fonts
        surf.fill_rect(0, y, SCREEN_W - 5, ROW_H, th.bg)
        yb = y + ROW_H - f.cap.height - 8
        hf, h, hw = f.fit("cap", it.label.upper(), SCREEN_W - 32)
        surf.text(hf, h, 16, yb + f.cap.ascent - hf.ascent, th.muted)
        if it.cap:
            vf, v, vw = f.fit("small", it.cap, SCREEN_W - 48 - hw)
            surf.text(vf, v, SCREEN_W - 16 - vw, yb + f.cap.ascent - vf.ascent, th.muted)

    def _draw_info(self, surf, it, y):
        app = self.app
        th = app.theme
        f = app.fonts
        surf.fill_rect(0, y, SCREEN_W - 5, ROW_H, th.bg)
        cy = y + ROW_H // 2
        W = SCREEN_W
        value = it.value_text() or ""
        maxv = W - 48 - f.body.measure(it.label)
        if maxv < W // 2:
            maxv = W // 2
        vf, v, vw = f.fit("body_bold", value, maxv)
        surf.text(vf, v, W - 16 - vw, cy - vf.height // 2, th.fg)
        lf, lab, _ = f.fit("body", it.label, W - 48 - vw)
        surf.text(lf, lab, 16, cy - lf.height // 2, th.fg)
        surf.hline(14, y + ROW_H - 1, W - 28, th.divider)

    # ---- input ----

    def event(self, ev):
        if self.done:
            t = ev[0]
            if t == I.EV_KEY:
                if ev[2] == I.CLICK and ev[1] in (I.KEY_A, I.KEY_B, I.KEY_C):
                    if self._dragging or self.animating:
                        self._stop()
                    self.app.pop()
                    return True
        return ListMenu.event(self, ev)

    def tap_below(self, x, y):
        if self.done and y >= SCREEN_H - BTN_H - 20:
            self.app.pop()
        return True


class SummaryScreen(TileList):
    """The end-of-ride summary of summary `s` (shown after Save)."""

    def __init__(self, app, s, title="Ride saved", note=None):
        TileList.__init__(self, app, title, lambda: summary_items(app, s), True, note)
        self.summary = s


def detail_screen(app, s, synced=None, actions=(), graphs=()):
    """A ride's summary from Menu > Rides: the same rows, the whole height."""
    return TileList(app, "Ride", lambda: summary_items(app, s, synced, actions, graphs))


def totals_items(app, totals):
    names = {"week": "This week", "month": "This month", "year": "This year",
             "all": "All rides"}
    out = []
    for key, n, dist, mov, asc in totals:
        out.append(caption_item(names[key]))
        for it in tile_items([("Rides", "%d" % n, ""),
                              _tile(app, "Distance", "distance", dist),
                              _tile(app, "Moving time", "duration", mov),
                              _tile(app, "Ascent", "altitude", asc)]):
            out.append(it)
    return out
