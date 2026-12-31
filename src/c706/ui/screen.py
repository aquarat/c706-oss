# SPDX-License-Identifier: GPL-3.0-or-later
"""Screen base class and the dirty-rectangle list.

A Screen draws the content area (below the status bar) and handles input
events (c706.input). The app keeps one current page, a stack of full screens
(menus, editors, the ride summary) shown instead of the page, at most one
modal popup and one banner drawn over whatever is below.

render(surf, dirty) draws only what changed since the last call and adds the
rectangles it touched to `dirty`; after an `invalidate()` it redraws all of
its area.

Drags (c706.input EV_DRAG): a screen that wants them defines drag(ev) and
returns True from it for the DRAG_START it claims; it then gets the stroke's
DRAG_MOVE and DRAG_END events. A DRAG_END it returns False for becomes the
stroke's swipe (App._drag_rest). While `animating` is True (a scroll coming to
rest) the UI task renders at the touch poll rate instead of 10 Hz.
"""

from array import array

from c706.ui.layouts import CONTENT_H, CONTENT_Y, SCREEN_H, SCREEN_W


class Screen:
    title = ""
    is_page = False
    animating = False

    def __init__(self, app):
        self.app = app
        self.full = True

    def invalidate(self):
        self.full = True

    def enter(self):
        self.full = True

    def leave(self):
        pass

    def tick(self, now_ms):
        """Called every UI frame before render (timeouts, animations)."""
        pass

    def render(self, surf, dirty):
        if self.full:
            surf.fill_rect(0, CONTENT_Y, SCREEN_W, CONTENT_H, self.app.theme.bg)
            dirty.add(0, CONTENT_Y, SCREEN_W, CONTENT_H)
            self.full = False

    def event(self, ev):
        """Handle an input event; True when consumed."""
        return False


class Dirty:
    """Up to `cap` rectangles; overlapping ones are merged (merely touching
    ones are not: their union would flush pixels that did not change), and
    when the list is full everything collapses into the bounding box."""

    def __init__(self, cap=16):
        self.cap = cap
        self.r = array("h", [0] * (4 * cap))
        self.n = 0

    def clear(self):
        self.n = 0

    def full(self):
        self.n = 0
        self.add(0, 0, SCREEN_W, SCREEN_H)

    def add(self, x, y, w, h):
        if x < 0:
            w += x
            x = 0
        if y < 0:
            h += y
            y = 0
        if x + w > SCREEN_W:
            w = SCREEN_W - x
        if y + h > SCREEN_H:
            h = SCREEN_H - y
        if w <= 0 or h <= 0:
            return
        r = self.r
        x1 = x + w
        y1 = y + h
        i = 0
        while i < self.n:
            k = 4 * i
            ax = r[k]
            ay = r[k + 1]
            ax1 = ax + r[k + 2]
            ay1 = ay + r[k + 3]
            if x < ax1 and ax < x1 and y < ay1 and ay < y1:
                # overlap: merge and re-check against the others
                nx = x if x < ax else ax
                ny = y if y < ay else ay
                nx1 = x1 if x1 > ax1 else ax1
                ny1 = y1 if y1 > ay1 else ay1
                self._remove(i)
                self.add(nx, ny, nx1 - nx, ny1 - ny)
                return
            i += 1
        if self.n >= self.cap:
            bx, by, bx1, by1 = x, y, x1, y1
            for j in range(self.n):
                k = 4 * j
                if r[k] < bx:
                    bx = r[k]
                if r[k + 1] < by:
                    by = r[k + 1]
                if r[k] + r[k + 2] > bx1:
                    bx1 = r[k] + r[k + 2]
                if r[k + 1] + r[k + 3] > by1:
                    by1 = r[k + 1] + r[k + 3]
            self.n = 0
            x, y, w, h = bx, by, bx1 - bx, by1 - by
        k = 4 * self.n
        r[k] = x
        r[k + 1] = y
        r[k + 2] = w
        r[k + 3] = h
        self.n += 1

    def _remove(self, i):
        r = self.r
        last = self.n - 1
        if i != last:
            a = 4 * i
            b = 4 * last
            r[a] = r[b]
            r[a + 1] = r[b + 1]
            r[a + 2] = r[b + 2]
            r[a + 3] = r[b + 3]
        self.n = last

    def intersects(self, x, y, w, h):
        r = self.r
        for i in range(self.n):
            k = 4 * i
            if x < r[k] + r[k + 2] and r[k] < x + w and y < r[k + 1] + r[k + 3] and r[k + 1] < y + h:
                return True
        return False

    def fill_within(self, surf, x, y, w, h, c):
        """Fill the parts of (x, y, w, h) that lie inside the rectangles
        already listed (they are flushed anyway), adding none."""
        r = self.r
        x1 = x + w
        y1 = y + h
        for i in range(self.n):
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
                surf.fill_rect(ax, ay, bx - ax, by - ay, c)

    def area(self):
        a = 0
        r = self.r
        for i in range(self.n):
            a += r[4 * i + 2] * r[4 * i + 3]
        return a

    def flush(self, display):
        r = self.r
        for i in range(self.n):
            k = 4 * i
            display.flush(r[k], r[k + 1], r[k + 2], r[k + 3])
        self.n = 0
