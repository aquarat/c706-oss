# SPDX-License-Identifier: GPL-3.0-or-later
"""Page position, shown for a moment after a page change (decision 139).

      ( • ● • • • • )        or, with more than seven pages,        ( 9/12 )

The dots that used to sit in the status bar: one per page 9 px apart, the
current page's larger and in the bar's text colour; "9/12" with more than
MAX_DOTS pages. They show in a small box with cut corners, in the status
bar's colours, centred GAP px below the top of the page's content (so under
the HR bar's strip when that is on, and clear of the pause frame), for
SHOW_MS after App.set_page() changed the page; a further change shows the
new position and starts the time again.

It is not a screen and takes no input. App.render() calls prepare() before
the page draws and render() after the radar bar, before the status bar,
banners and popups:

- A page change redraws the whole page anyway, so showing the box costs its
  own drawing and no extra flush.
- While it shows, the page under it goes on updating: when the page drew
  inside the box's rectangle (a cell changed, the map moved or is being
  panned), the box is drawn again in the same frame. The box is opaque and
  has no anti-aliased edge, so drawing it again never changes a pixel
  outside what the page redrew, and it adds no dirty rectangle.
- When its time is over, Page.uncover() redraws what lay under it (the
  cells it touched; on a map page those cells and the map from the tile
  canvas), as for the radar bar. The time is checked on the app's poll
  frames (4 Hz), where the cells are read anyway, so the box goes 2.0 to
  2.25 s after the change and frames between polls still allocate nothing.
- A banner or a popup that lies over its place wins: the box is not drawn
  while one is there, and shows for what is left of its time when that one
  closes first. A banner at the bottom of the page does not affect it.
- A drag the page takes (panning the map) ends it at once, so pan frames
  never draw it.
- Not on menus or other full screens (opening one ends it), not at start-up
  (only set_page() with a new index shows it) and not with a single page.
"""

from c706 import compat
from c706.ui import draw
from c706.ui.layouts import SCREEN_W

SHOW_MS = 2000
MAX_DOTS = 7       # more pages than this show as "3/9"
DOT_PITCH = 9
PAD = 10           # between the box's sides and the dots or the text
H = 24
GAP = 6            # below the top of the page's content


class PageHint:
    def __init__(self, app):
        self.app = app
        self.on = False        # within SHOW_MS of a page change
        self.drawn = False     # its pixels are on the surface
        self.t0 = 0            # ticks_ms of the page change
        self.page = None       # the page screen it belongs to
        self.index = 0
        self.count = 0
        self.text = ""         # "3/9" with more than MAX_DOTS pages
        self.x = 0
        self.y = 0
        self.w = 0
        self.h = H

    def show(self):
        """The page changed (App.set_page): show the new position, or start
        the time again when it already shows."""
        app = self.app
        n = len(app.pages)
        if app.stack or n < 2:
            self.on = False
            return
        page = app.page
        self.page = page
        self.index = app.page_index
        self.count = n
        if n <= MAX_DOTS:
            self.text = ""
            w = 2 * PAD + (n - 1) * DOT_PITCH + 9
        else:
            self.text = "%d/%d" % (self.index + 1, n)
            w = 2 * PAD + app.fonts.cap.measure(self.text)
        self.w = w
        self.x = (SCREEN_W - w) // 2
        self.y = app.content_rect(page.cfg)[0] + GAP
        self.t0 = app.clock.ticks_ms()
        self.on = True

    def hide(self):
        """End it now (a menu opens, the map is panned); what is drawn goes
        with the next render."""
        self.on = False

    def tick(self, now):
        """On the app's poll frames: the time is over after SHOW_MS."""
        if self.on and compat.ticks_diff(now, self.t0) >= SHOW_MS:
            self.on = False

    def _over(self, ov):
        """An overlay (banner, popup) touches the box's place."""
        if ov is None:
            return False
        return ov.x - 3 < self.x + self.w and self.x < ov.x + ov.w + 3 and \
            ov.y - 3 < self.y + self.h and self.y < ov.y + ov.h + 3

    def _under(self, ov):
        """An overlay covers all of it."""
        if ov is None:
            return False
        return ov.x <= self.x and self.x + self.w <= ov.x + ov.w and \
            ov.y <= self.y and self.y + self.h <= ov.y + ov.h

    def blocked(self):
        """A banner or a popup lies over its place: that one wins."""
        app = self.app
        return self._over(app.banner) or self._over(app.popup)

    # ------------------------------------------------------------ rendering

    def prepare(self, surf, dirty, base, full):
        """Before the page renders: give back the area when the time is over
        (the page redraws only what lay under the box)."""
        if not self.drawn:
            return
        app = self.app
        if full or base is not self.page or app.stack:
            self.drawn = False        # everything under it is drawn again
            return
        if self.on and not self.blocked():
            return
        self.drawn = False
        if self._under(app.banner) or self._under(app.popup):
            return                    # it is drawn over: nothing to give back
        f = getattr(base, "uncover", None)
        if f is not None:
            f(surf, dirty, self.x, self.y, self.w, self.h)
        else:
            base.invalidate()

    def render(self, surf, dirty, base, full):
        """After the page: draw the box when it appears, or again when the
        page drew under it."""
        if not self.on:
            return
        if base is not self.page or self.app.stack:
            self.on = False           # the pages were rebuilt, or a screen is over them
            return
        if self.blocked():
            return
        if full or not self.drawn:
            self.draw(surf)
            dirty.add(self.x, self.y, self.w, self.h)
            self.drawn = True
        elif dirty.intersects(self.x, self.y, self.w, self.h):
            self.draw(surf)

    def draw(self, surf):
        app = self.app
        th = app.theme
        x = self.x
        y = self.y
        w = self.w
        h = self.h
        bg = th.bar_bg
        edge = th.popup_edge
        draw.cut_rect(surf, x, y, w, h, edge)
        if edge != bg:
            draw.cut_rect(surf, x + 1, y + 1, w - 2, h - 2, bg)
        if self.text:
            font = app.fonts.cap
            surf.text(font, self.text, x + PAD, y + (h - font.height) // 2, th.bar_fg)
            return
        cy = y + h // 2
        px = x + PAD + 4
        i = 0
        while i < self.count:
            if i == self.index:
                surf.circle(px, cy, 4, th.bar_fg, True)
            else:
                surf.circle(px, cy, 2, th.bar_muted, True)
            px += DOT_PITCH
            i += 1
