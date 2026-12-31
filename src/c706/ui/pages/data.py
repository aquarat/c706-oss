# SPDX-License-Identifier: GPL-3.0-or-later
"""Data page: a layout of field cells.

On a page with a climb or route profile field (c706.ui.route_view), a D / E
hold changes those fields' scale (D in, E out, one step on the hold and one
every SCALE_REPEAT_MS while held; decision 261228-181031-01); the page menu
offers the same as choices. The scale is kept in pages.json when the page is
left or a choice is made.
"""

from c706 import compat, input as I
from c706.ui import layouts
from c706.ui.fieldcell import FieldCell
from c706.ui.pages.base import Page, bars_item


def make_cell(app, f, rect):
    """The cell for a field: the GNSS diagnostic view for gnss_sky, else a
    FieldCell. Both have the same interface (setup, invalidate, poll, draw)."""
    if f.get("src") == "gnss_sky":
        from c706.ui import gnss_view
        return gnss_view.GnssView(app, f, rect)
    if f.get("src") in ("route_profile", "climb"):
        # route profile and climb views (c706.ui.route_view)
        from c706.ui import route_view
        return route_view.make(app, f, rect)
    return FieldCell(app, f, rect)


def uncover_cells(page, surf, dirty, x, y, w, h):
    """Page.uncover for pages of cells: background and dividers under the
    rectangle now, and the cells it touches redrawn by the next render.
    True when the rectangle touched the page's content."""
    y0 = y if y > page.cy else page.cy
    y1 = y + h
    if y1 > page.cy + page.ch:
        y1 = page.cy + page.ch
    if y1 <= y0:
        return False
    x1 = x + w
    surf.fill_rect(x, y0, w, y1 - y0, page.app.theme.bg)
    div = page.app.theme.divider
    for d in page.divs:
        ax = d[0] if d[0] > x else x
        ay = d[1] if d[1] > y0 else y0
        bx = d[0] + d[2] if d[0] + d[2] < x1 else x1
        by = d[1] + d[3] if d[1] + d[3] < y1 else y1
        if bx > ax and by > ay:
            surf.fill_rect(ax, ay, bx - ax, by - ay, div)
    dirty.add(x, y0, w, y1 - y0)
    for c in page.cells:
        if c.x < x1 and x < c.x + c.w and c.y < y1 and y0 < c.y + c.h:
            c.invalidate()
    return True


def uniform_rows(cells):
    """One value size per row: every digit cell of a row uses the smallest
    digit font picked in that row (cells of a row share their y)."""
    n = len(cells)
    for i in range(n):
        c = cells[i]
        lim = getattr(c, "digit_font", None)
        f = lim() if lim is not None else None
        if f is None:
            continue
        low = f
        for j in range(n):
            d = cells[j]
            if j == i or d.y != c.y or not hasattr(d, "digit_font"):
                continue
            g = d.digit_font()
            if g is not None and g.height < low.height:
                low = g
        if low is not f:
            c.limit(low)


SCALE_REPEAT_MS = 450


class DataPage(Page):
    kind = "data"

    def __init__(self, app, cfg, index):
        Page.__init__(self, app, cfg, index)
        self.layout = cfg.get("layout", "6")
        # content between the status bar and the HR / power bar strips
        self.cy, self.ch = app.content_rect(cfg)
        rects = layouts.cells(self.layout, y=self.cy, h=self.ch)
        fields = cfg.get("fields", [])
        self.cells = []
        for i in range(len(rects)):
            f = fields[i] if i < len(fields) else {"src": "speed"}
            self.cells.append(make_cell(app, f, rects[i]))
        uniform_rows(self.cells)
        self.divs = layouts.dividers(self.layout, y=self.cy, h=self.ch)
        self._zoom_t = None
        self._scaled = False      # a scale changed since the last save

    def scale_cells(self):
        """Indexes of the cells with a chart scale (climb, route profile)."""
        out = []
        for i in range(len(self.cells)):
            c = self.cells[i]
            if hasattr(c, "zoom") and c.mode != "text":
                out.append(i)
        return out

    def page_event(self, ev):
        if ev[0] != I.EV_KEY or ev[1] not in (I.KEY_D, I.KEY_E):
            return False
        a = ev[2]
        if a not in (I.HOLD, I.REPEAT, I.HOLD_END):
            return False
        idx = self.scale_cells()
        if not idx:
            return False
        if a == I.HOLD_END:
            self._zoom_t = None
            return True
        now = self.app.clock.ticks_ms()
        if a == I.REPEAT and self._zoom_t is not None and \
                compat.ticks_diff(now, self._zoom_t) < SCALE_REPEAT_MS:
            return True
        self._zoom_t = now
        step = -1 if ev[1] == I.KEY_D else 1
        for i in idx:
            if self.cells[i].zoom(step):
                self._scaled = True
        return True

    def leave(self):
        if self._scaled:
            self.save_scales()

    def save_scales(self):
        """Write changed scales to this page's fields in pages.json (through
        pages_doc: pages_changed swaps in validated copies, so self.cfg can be
        an older dict)."""
        self._scaled = False
        app = self.app
        lst = app.pages_doc["pages"]
        if self.index >= len(lst):
            return
        fields = lst[self.index].get("fields", [])
        changed = False
        for i in self.scale_cells():
            if i >= len(fields):
                continue
            f = fields[i]
            if f.get("src") != self.cells[i].sid:
                continue
            sc = self.cells[i].scale
            if sc:
                if f.get("scale") != sc:
                    f["scale"] = sc
                    changed = True
            elif "scale" in f:
                del f["scale"]
                changed = True
        if changed:
            app.pages_changed(rebuild=False)
            self.cfg = lst[self.index]

    def invalidate(self):
        self.full = True

    def uncover(self, surf, dirty, x, y, w, h):
        uncover_cells(self, surf, dirty, x, y, w, h)

    def restyle(self):
        """Theme, profile or unit change: recompute cell fonts and graphs."""
        for c in self.cells:
            c.setup()
        uniform_rows(self.cells)
        self.full = True

    def enter(self):
        self.full = True
        for c in self.cells:
            if c.graph is not None:
                c.graph.reset()

    def render(self, surf, dirty):
        app = self.app
        poll = app.poll_now
        if self.full:
            th = app.theme
            surf.fill_rect(0, self.cy, layouts.SCREEN_W, self.ch, th.bg)
            for d in self.divs:
                surf.fill_rect(d[0], d[1], d[2], d[3], th.divider)
            dirty.add(0, self.cy, layouts.SCREEN_W, self.ch)
            for c in self.cells:
                c.invalidate()
            poll = True
            self.full = False
        for c in self.cells:
            if poll or c.dirty:
                if c.poll():
                    c.draw(surf)
                    dirty.add(c.x, c.y, c.w, c.h)

    def cell_at(self, x, y):
        for i in range(len(self.cells)):
            c = self.cells[i]
            if c.x <= x < c.x + c.w and c.y <= y < c.y + c.h:
                return i
        return -1

    def long_tap(self, x, y):
        i = self.cell_at(x, y)
        if i < 0:
            return False
        self.app.open_field_editor(self.index, i)
        return True

    def menu_items(self):
        from c706.ui import menu
        idx = self.index
        out = [menu.Item("Edit this page", menu.SUB,
                         action=lambda app: app.page_editor(idx))]
        page = self
        imp = getattr(getattr(self.app, "profile", None), "units", "metric") == "imperial"
        for i in self.scale_cells():
            c = self.cells[i]

            def put(v, c=c):
                c.set_scale(v)
                page.save_scales()

            out.append(menu.Item("Climb scale" if c.sid == "climb" else "Profile scale",
                                 menu.CHOICE, get=lambda c=c: c.scale, put=put,
                                 options=c.scale_options(imp)))
        bars_item(self, out)
        return out
