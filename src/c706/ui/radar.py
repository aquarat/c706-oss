# SPDX-License-Identifier: GPL-3.0-or-later
"""Radar bar: approaching vehicles on a narrow strip along one screen edge.

    +--------------------------+--+
    | status bar               |  |
    +--------------------------+--+
    |                          |░░|   strip tinted by the highest threat
    |      page content        |▓▓|   vehicle 100 m back, approaching (amber)
    |                          |░░|
    |                          |██|   vehicle 40 m back, fast (red, taller,
    |                          |░░|   with a chevron)
    |                          |/^|   the rider (a triangle)
    +--------------------------+--+

Decision 261229-070000-46. Shown over the ride pages (data, map, climb and
route views, music) while the ANT+ radar reports at least one vehicle and
its data is fresh; never over menus, editors or the ride summary. Settings
(settings.json): radar_bar (on by default), radar_side (right by default).

States, updated on the app's poll frames (4 Hz):
  hidden   the setting is off, no radar, or its data is stale (the radar
           channels go stale 3 s after the last page): no stale markers stay
  threat   at least one vehicle: markers by range (top = FULL_M or more,
           bottom = at the rider), amber (approaching) or red (fast) on a
           strip tinted by the highest threat
  clear    the last vehicle has gone: the strip turns green (the palette's
           "ok") with only the rider marker for CLEAR_MS, then hides; a new
           vehicle brings the threat state back at once, a lost radar hides
           it at once

Sound (App.sound; c706.sound applies the sound settings): "radar" when the
number of vehicles goes up, "radar_fast" instead when the highest threat is a
fast vehicle (also when a vehicle already shown becomes fast), "radar_clear"
when the clear state starts; vehicle tones (either kind) and clear tones
each at most once per SOUND_GAP_MS. A fast tone held back by that gap is
owed: it sounds when the gap ends if a fast vehicle is still behind (one
fast tone per fast threat, external review 261230 finding 05d).

Drawing follows the overlay pattern of the banners: the strip is drawn after
the page, before the status bar, banners and popups. When its content
changed only the strip is redrawn and flushed. When the page redrew
something under the strip, the strip is drawn again inside those dirty
rectangles only (they are flushed anyway). When it hides or moves, the page
redraws just what lies under it (Page.uncover): the cells it covered, and on
a map page the map from its tile canvas; never a full-screen redraw. Frames
between polls allocate nothing.

The byte layout of the radar pages is from public descriptions of the ANT+
bike radar profile and is not checked against a real radar
(c706.devices.ant_profiles.Radar).
"""

from array import array

from c706 import compat
from c706.ui import theme as themes
from c706.ui.layouts import SCREEN_W

W = 20                 # strip width, px (6 % of the screen; a multiple of 4 for the panel)
EDGE = 2               # threat-coloured line along the strip's inner edge
FULL_M = 150           # range at the top of the strip, m (the decoder reaches 196.9 m)
CLEAR_MS = 2500        # green "clear" after the last vehicle
SOUND_GAP_MS = 2000    # each sound at most this often
MAX_TARGETS = 8        # the radar reports up to 8 vehicles
MARK_W = 14            # vehicle marker width
MARK_H = 12            # approaching vehicle height
FAST_H = 18            # fast vehicle height (shape, not only colour, tells them apart)
RIDER_H = 14           # rider triangle height (and width)
RIDER_GAP = 6          # rider triangle above the strip's bottom edge
TOP_PAD = 4 + FAST_H // 2   # centre of a marker at FULL_M below the strip's top
R8_FULL = FULL_M * 8   # ranges are kept in 1/8 m (the radar's 3.125 m step is 25)

HIDDEN = 0
THREAT = 1
CLEAR = 2

APPROACHING = 1
FAST = 2


def marker_y(r8, top, bottom):
    """Centre y of a vehicle r8 eighths of a metre back on a track from
    top (FULL_M or more) to bottom (at the rider)."""
    if r8 < 0:
        r8 = 0
    if r8 > R8_FULL:
        r8 = R8_FULL
    return bottom - r8 * (bottom - top) // R8_FULL


def strip_x(side):
    """Left edge of the strip on side "left" or "right"."""
    return 0 if side == "left" else SCREEN_W - W


class RadarBar:
    def __init__(self, app):
        self.app = app
        self.on = True
        self.side = "right"
        self.state = HIDDEN
        self.count = 0              # vehicles at the last poll
        self.top = 0                # highest threat at the last poll (0, 1, 2)
        self.fast_told = False      # the fast vehicle(s) behind had their fast tone
        self.n = 0                  # markers to draw
        self.r8 = array("h", [0] * MAX_TARGETS)      # nearest first
        self.kind = bytearray(MAX_TARGETS)
        self._r8 = array("h", [0] * MAX_TARGETS)     # scratch for the next poll
        self._kind = bytearray(MAX_TARGETS)
        self.clear_t = 0
        self.sound_t = {}           # kind -> ticks of the last sound
        self.changed = False        # strip content differs from what is drawn
        # geometry (set for the page the strip is drawn on)
        self.x = SCREEN_W - W
        self.y = 0
        self.h = 0
        self._geo = None            # page the geometry belongs to
        self.drawn = False          # the strip is on the screen
        self._on_page = None        # page it was drawn over
        self._moved = False         # side changed while drawn
        # colours, cached per theme (no allocation while drawing)
        self._th = None
        self.col = 0
        self.tint = 0
        self.c_warn = 0
        self.c_bad = 0
        self.ink_bad = 0
        self.tri = array("h", [0] * 6)
        self.configure()

    # ------------------------------------------------------------ setup

    def configure(self):
        """Settings changed (radar_bar, radar_side)."""
        s = self.app.settings
        self.on = bool(s.get("radar_bar"))
        side = s.get("radar_side")
        if side != self.side:
            self.side = side
            self._moved = True
            self._geo = None
        if not self.on:
            self.state = HIDDEN
            self.count = 0
            self.n = 0
        self.changed = True

    def restyle(self):
        """Theme or palette changed: new colours on the next draw."""
        self._th = None
        self.changed = True

    def _colours(self):
        th = self.app.theme
        if th is self._th:
            return
        self._th = th
        self.c_warn = th.warn
        self.c_bad = th.bad
        self.ink_bad = themes.ink_for(th.bad)
        self._pick()

    def _pick(self):
        """Strip colour and tint for the current state and highest threat."""
        th = self._th
        if th is None:
            return
        if self.state == CLEAR:
            c = th.ok
        elif self.top >= FAST:
            c = th.bad
        else:
            c = th.warn
        self.col = c
        self.tint = themes.blend(c, th.bg, th.graph_tint)

    # ------------------------------------------------------------ state

    def poll(self, now):
        """Read the radar (poll frames only); sets self.changed when the strip
        must be drawn again."""
        tg = None
        if self.on:
            tg = self.app.tel.get("radar_targets")
        prev = self.state
        top = 0
        n = 0
        if tg is not None:
            r8 = self._r8
            kind = self._kind
            for t in tg:
                if n >= MAX_TARGETS:
                    break
                k = t[2]
                if not k:
                    continue
                k = FAST if k >= FAST else APPROACHING
                v = int(t[0] * 8 + 0.5)
                r8[n] = v if v < R8_FULL else R8_FULL
                kind[n] = k
                if k > top:
                    top = k
                n += 1
        if tg is None:
            state = HIDDEN
        elif n:
            state = THREAT
        elif prev == THREAT:
            state = CLEAR
            self.clear_t = now
        elif prev == CLEAR and compat.ticks_diff(now, self.clear_t) < CLEAR_MS:
            state = CLEAR
        else:
            state = HIDDEN
        if top < FAST:
            self.fast_told = False
        if n > self.count:
            self._sound("radar_fast" if top >= FAST else "radar", now)
        elif top >= FAST and not self.fast_told:
            # a vehicle behind speeds up, or its fast tone fell in the gap
            # after another vehicle tone: tried again until it has sounded
            self._sound("radar_fast", now)
        if state == CLEAR and prev != CLEAR:
            self._sound("radar_clear", now)
        self.count = n
        changed = state != prev
        if state == THREAT:
            if top != self.top or n != self.n:
                changed = True
            else:
                for i in range(n):
                    if self._r8[i] != self.r8[i] or self._kind[i] != self.kind[i]:
                        changed = True
                        break
        if changed:
            # swap the marker buffers
            a = self.r8
            self.r8 = self._r8
            self._r8 = a
            b = self.kind
            self.kind = self._kind
            self._kind = b
            self.n = n if state == THREAT else 0
            self.top = top
            self.state = state
            self._pick()
            self.changed = True
        return changed

    def _sound(self, kind, now):
        # "radar" and "radar_fast" share one gap: one tone per 2 s for vehicles
        grp = "radar_clear" if kind == "radar_clear" else "radar"
        last = self.sound_t.get(grp)
        if last is not None and compat.ticks_diff(now, last) < SOUND_GAP_MS:
            return
        self.sound_t[grp] = now
        if kind == "radar_fast":
            self.fast_told = True
        self.app.sound(kind)

    def shown(self):
        return self.state != HIDDEN

    # ------------------------------------------------------------ rendering

    def prepare(self, surf, dirty, base, full):
        """Before the page renders: give back the area under a strip that
        hides or moves (the page redraws only what lies under it)."""
        if not self.drawn:
            return
        if full or base is not self._on_page or self.app.stack:
            # another screen, or a full redraw: everything is drawn again
            self.drawn = False
            self._moved = False
            return
        if self.state == HIDDEN or self._moved:
            f = getattr(base, "uncover", None)
            if f is not None:
                f(surf, dirty, self.x, self.y, W, self.h)
            else:
                base.invalidate()
            self.drawn = False
            self._moved = False
            self._geo = None

    def render(self, surf, dirty, base, full):
        """After the page (and the pause frame): draw the strip when it
        changed, or inside the dirty rectangles the page drew under it."""
        if self.state == HIDDEN or base is None or not getattr(base, "is_page", False) \
                or self.app.stack:
            return
        if base is not self._geo:
            self._geo = base
            y, h = self.app.content_rect(base.cfg)
            self.y = y
            self.h = h
            self.x = strip_x(self.side)
            self.drawn = False
            self._moved = False
        if full or not self.drawn or self.changed or base is not self._on_page:
            self.draw(surf)
            dirty.add(self.x, self.y, W, self.h)
            self.drawn = True
            self.changed = False
            self._on_page = base
            return
        x = self.x
        y = self.y
        h = self.h
        if not dirty.intersects(x, y, W, h):
            return
        # the page drew under the strip: draw it again where it is flushed
        r = dirty.r
        x1 = x + W
        y1 = y + h
        for i in range(dirty.n):
            k = 4 * i
            ax = r[k]
            ay = r[k + 1]
            bx = ax + r[k + 2]
            by = ay + r[k + 3]
            if ax < x:
                ax = x
            if ay < y:
                ay = y
            if bx > x1:
                bx = x1
            if by > y1:
                by = y1
            if bx > ax and by > ay:
                surf.set_clip(ax, ay, bx - ax, by - ay)
                self.draw(surf)
        surf.clear_clip()

    def track(self):
        """(top, bottom) centre y of a marker at FULL_M and at the rider."""
        bottom = self.y + self.h - RIDER_GAP - RIDER_H - 2 - MARK_H // 2
        return self.y + TOP_PAD, bottom

    def draw(self, surf):
        self._colours()
        th = self._th
        x = self.x
        y = self.y
        h = self.h
        surf.fill_rect(x, y, W, h, self.tint)
        ex = x if self.side == "right" else x + W - EDGE
        surf.fill_rect(ex, y, EDGE, h, self.col)
        # centre of the area beside the edge line
        cx = x + EDGE + (W - EDGE) // 2 if self.side == "right" else x + (W - EDGE) // 2
        fg = th.fg
        # the rider: a triangle pointing up at the bottom
        t = self.tri
        yb = y + h - RIDER_GAP
        half = RIDER_H // 2
        t[0] = cx
        t[1] = yb - RIDER_H
        t[2] = cx + half
        t[3] = yb
        t[4] = cx - half
        t[5] = yb
        surf.fill_poly(t, fg)
        if self.state != THREAT:
            return
        top, bottom = self.track()
        mx = cx - MARK_W // 2
        # farthest first, so the nearest vehicle is drawn on top
        i = self.n - 1
        while i >= 0:
            my = marker_y(self.r8[i], top, bottom)
            if self.kind[i] == FAST:
                mh = FAST_H
                c = self.c_bad
            else:
                mh = MARK_H
                c = self.c_warn
            ty = my - mh // 2
            surf.fill_round_rect(mx - 1, ty - 1, MARK_W + 2, mh + 2, 4, fg)
            surf.fill_round_rect(mx, ty, MARK_W, mh, 3, c)
            if mh == FAST_H:
                # a chevron pointing up: closing fast
                t[0] = cx
                t[1] = ty + 3
                t[2] = cx + 4
                t[3] = ty + mh - 5
                t[4] = cx - 4
                t[5] = ty + mh - 5
                surf.fill_poly(t, self.ink_bad)
            i -= 1
