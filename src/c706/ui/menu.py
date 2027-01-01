# SPDX-License-Identifier: GPL-3.0-or-later
"""Menu engine: list menus, choice lists and the number editor.

Items:
  Item(label, SUB, action=f)          f(app) -> Screen to push (or None)
  Item(label, ACTION, action=f)       f(app) runs
  Item(label, TOGGLE, get=g, put=p)   switch drawn at the right
  Item(label, CHOICE, get=g, put=p, options=[(value, text), ...])
  Item(label, NUMBER, get=g, put=p, lo=, hi=, step=, fmt=f)
  Item(label, INFO, value=f)          f() -> text, not selectable
`value` (callable -> text) may be given for any kind to show text at the
right; `thumb` (callable(surf, x, y, w, h, fg, bg)) draws a small preview.
`sep=True` draws the group line under the row: a SEP_H px line across the
whole row in the muted colour, also under a selected row, where the usual
1 px divider is inset and left out (Menu: the page's own items, decision
270101-105700-201). Rows keep ROW_H, so scrolling and taps are unchanged.

Keys: D next item, E previous item (wrapping; hold to move faster without
wrapping), C select, A back, B close all menus. Touch: tap an item to select
it, tap the title bar arrow or swipe right to go back; a vertical drag scrolls
the list with the finger, and on release it glides on (fling) and comes to
rest on a row boundary (decision 261228-235951-45).

Drawing: rows are rendered once into a ring of RING_ROWS rows in an
off-screen surface shared by all list menus (row i in slot i % RING_ROWS)
and copied to the screen at the scroll offset; a row is rendered again only
when it changed (selection, refresh) or left the ring. A drag frame is a few
blits of cached rows and one flush of the rows area, with no allocation.
"""

from array import array

from c706 import compat
from c706 import input as I
from c706.ui import draw
from c706.ui.layouts import CONTENT_H, CONTENT_Y, SCREEN_H, SCREEN_W
from c706.ui.screen import Screen
from c706.ui.text import has_letters

SUB = 0
ACTION = 1
TOGGLE = 2
CHOICE = 3
NUMBER = 4
INFO = 5

TITLE_H = 50
TITLE_X = 44          # left edge of a long title, after the back arrow
ROW_H = 56
ROWS_Y = CONTENT_Y + TITLE_H
VISIBLE = (SCREEN_H - ROWS_Y) // ROW_H     # 7
VIEW_H = VISIBLE * ROW_H                   # 392: rows window; the 6..10 px below stay background
RING_ROWS = 12             # rows kept rendered off-screen: 320 x 672 px, 430 KB (PSRAM)
FLING_MS = 250             # a release at v px/s carries the list v * 0.25 s further
FLING_MAX = 2 * VIEW_H     # at most two screenfuls
GLIDE_TAU_MS = 60          # time constant of the glide to rest
SEP_H = 3                  # the group line under a row with sep=True
TAP_STOP_PX = 8            # a tap while the list glides further than this only stops it


class _Ring:
    """The off-screen row ring shared by all list menus (one owner at a time)."""

    def __init__(self):
        self.surf = None
        self.owner = None
        self.rows = array("i", [-1] * RING_ROWS)   # content row held by each slot
        self.failed = False

    def take(self, owner, like):
        """The ring surface for owner, its slots emptied when it changes
        hands; None when it cannot be allocated (rows are then drawn in place)."""
        if self.surf is None:
            if self.failed:
                return None
            try:
                self.surf = type(like)(SCREEN_W, RING_ROWS * ROW_H)
            except (MemoryError, TypeError, ValueError, OSError):
                self.failed = True
                return None
        if self.owner is not owner:
            self.owner = owner
            self.reset()
        return self.surf

    def reset(self):
        r = self.rows
        for k in range(RING_ROWS):
            r[k] = -1

    def drop(self, i):
        """Row i changed: render it again when it is next shown."""
        if i >= 0:
            k = i % RING_ROWS
            if self.rows[k] == i:
                self.rows[k] = -1


_RING = _Ring()


class Item:
    def __init__(self, label, kind=ACTION, action=None, get=None, put=None, options=None,
                 lo=0, hi=100, step=1, fmt=None, value=None, thumb=None, enabled=True,
                 big_step=None, sep=False):
        self.label = label
        self.kind = kind
        self.action = action
        self.get = get
        self.put = put
        self.options = options
        self.lo = lo
        self.hi = hi
        self.step = step
        self.big_step = big_step if big_step is not None else step * 5
        self.fmt = fmt
        self.value = value
        self.thumb = thumb
        self.enabled = enabled
        self.sep = sep

    def value_text(self):
        if self.value is not None:
            return self.value()
        if self.kind == CHOICE and self.get is not None:
            v = self.get()
            for o in self.options:
                if o[0] == v:
                    return o[1]
            return ""
        if self.kind == NUMBER and self.get is not None:
            v = self.get()
            return self.fmt(v) if self.fmt is not None else str(v)
        return None

    def selectable(self):
        return self.enabled and self.kind != INFO


def draw_title(app, surf, title, back=True):
    th = app.theme
    f = app.fonts
    surf.fill_rect(0, CONTENT_Y, SCREEN_W, TITLE_H, th.title_bg)
    surf.hline(0, CONTENT_Y + TITLE_H - 1, SCREEN_W, th.divider)
    # centred when it fits between margins as wide as the back arrow's,
    # otherwise left-aligned after the arrow to show more of a long title
    left = TITLE_X if back else 12
    tf, t, tw = f.fit("title", title, SCREEN_W - left - 8)
    x = (SCREEN_W - tw) // 2
    if x < left:
        x = left
    surf.text(tf, t, x, CONTENT_Y + (TITLE_H - tf.height) // 2, th.fg)
    if back:
        draw.chevron_left(surf, 16, CONTENT_Y + TITLE_H // 2, 20, th.fg, 3)


class ListMenu(Screen):
    # the rows window: `visible` rows of ROW_H from ROWS_Y; below it the
    # background is filled down to `rows_end` (a subclass draws what is under
    # that, e.g. a button); `back` draws the title's back arrow
    visible = VISIBLE
    rows_end = SCREEN_H
    back = True

    def __init__(self, app, title, items, sel=0):
        Screen.__init__(self, app)
        self.title = title
        self._items_src = items
        self.items = []
        self.sel = sel
        self.top = 0              # first row shown at rest (scroll == top * ROW_H)
        self.scroll = 0           # px of content above the rows window
        self._dsel = -1
        self._dscroll = -1
        self._dragging = False    # the list follows the finger
        self._held = False        # a claimed stroke is still down (also after _stop)
        self._s0 = 0              # scroll when the drag started
        self._target = 0          # where a glide comes to rest
        self._anim_t = 0

    def build(self):
        src = self._items_src
        self.items = src() if callable(src) else src

    def enter(self):
        moving = self._dragging or self.animating
        keep = self.scroll
        self.build()
        n = len(self.items)
        if self.sel >= n:
            self.sel = n - 1
        if self.sel < 0:
            self.sel = 0
        if n and not self.items[self.sel].selectable():
            self.move(1, True)
        self._scroll_to_sel()
        if moving:
            # rebuilt under the finger (a refreshing menu): stay where it is
            self.scroll = keep
            self._clamp()
            if self.animating and self._target > self.max_scroll():
                self._target = self.max_scroll()
        self.full = True

    def refresh(self):
        """Rebuild the items (labels or values changed) and redraw."""
        self.enter()

    def max_scroll(self):
        m = (len(self.items) - self.visible) * ROW_H
        return m if m > 0 else 0

    def _clamp(self):
        m = self.max_scroll()
        if self.scroll > m:
            self.scroll = m
        if self.scroll < 0:
            self.scroll = 0

    def _scroll_to_sel(self):
        if self.sel < self.top:
            self.top = self.sel
        if self.sel >= self.top + self.visible:
            self.top = self.sel - self.visible + 1
        maxtop = len(self.items) - self.visible
        if maxtop < 0:
            maxtop = 0
        if self.top > maxtop:
            self.top = maxtop
        if self.top < 0:
            self.top = 0
        self.scroll = self.top * ROW_H

    def move(self, d, wrap):
        n = len(self.items)
        if n == 0:
            return
        s = self.sel
        for _ in range(n):
            s += 1 if d > 0 else -1
            if s >= n:
                if not wrap:
                    s = n - 1
                    break
                s = 0
            if s < 0:
                if not wrap:
                    s = 0
                    break
                s = n - 1
            if self.items[s].selectable():
                break
        if self.items[s].selectable():
            self.sel = s
        self._scroll_to_sel()

    # ------------------------------------------------------------ drawing

    def render(self, surf, dirty):
        app = self.app
        if self.animating:
            self._animate(app.clock.ticks_ms())
        if self.full:
            draw_title(app, surf, self.title, self.back)
            dirty.add(0, CONTENT_Y, SCREEN_W, TITLE_H)
            self._dsel = -1
            self._dscroll = -1
            if _RING.owner is self:
                _RING.owner = None       # the items may have changed: render them again
            self.full = False
        if _RING.owner is not self:
            self._dscroll = -1
        ring = _RING.take(self, surf)
        sel = self.sel
        scroll = self.scroll
        if sel == self._dsel and scroll == self._dscroll:
            return
        if sel != self._dsel:
            _RING.drop(self._dsel)
            _RING.drop(sel)
        bg = app.theme.bg
        if scroll != self._dscroll:
            self._paint(surf, ring, scroll, bg)
            self.draw_scrollbar(surf)
            dirty.add(0, ROWS_Y, SCREEN_W, SCREEN_H - ROWS_Y)
        else:
            self._paint_row(surf, ring, self._dsel, scroll, bg, dirty)
            self._paint_row(surf, ring, sel, scroll, bg, dirty)
        self._dsel = sel
        self._dscroll = scroll

    def _paint(self, surf, ring, scroll, bg):
        """The rows window at this scroll offset, from the ring."""
        n = len(self.items)
        vh = self.visible * ROW_H
        y1 = ROWS_Y + vh
        i = scroll // ROW_H
        y = ROWS_Y + i * ROW_H - scroll
        surf.set_clip(0, ROWS_Y, SCREEN_W, vh)
        while y < y1:
            if i >= n:
                surf.fill_rect(0, y, SCREEN_W, y1 - y, bg)
                break
            self._row_to(surf, ring, i, y, SCREEN_W, bg)
            i += 1
            y += ROW_H
        surf.clear_clip()
        if self.rows_end > y1:
            surf.fill_rect(0, y1, SCREEN_W, self.rows_end - y1, bg)

    def _paint_row(self, surf, ring, i, scroll, bg, dirty):
        """One row in place (the selection moved); the scrollbar column is kept."""
        if i < 0 or i >= len(self.items):
            return
        y = ROWS_Y + i * ROW_H - scroll
        y1 = ROWS_Y + self.visible * ROW_H
        if y + ROW_H <= ROWS_Y or y >= y1:
            return
        surf.set_clip(0, ROWS_Y, SCREEN_W, self.visible * ROW_H)
        self._row_to(surf, ring, i, y, SCREEN_W - 5, bg)
        surf.clear_clip()
        top = y if y > ROWS_Y else ROWS_Y
        bot = y + ROW_H if y + ROW_H < y1 else y1
        dirty.add(0, top, SCREEN_W, bot - top)

    def _row_to(self, surf, ring, i, y, w, bg):
        if ring is None:
            surf.fill_rect(0, y, w, ROW_H, bg)
            self.draw_row(surf, i, y)
            self._sep(surf, i, y)
            return
        k = i % RING_ROWS
        sy = k * ROW_H
        if _RING.rows[k] != i:
            ring.fill_rect(0, sy, SCREEN_W, ROW_H, bg)
            self.draw_row(ring, i, sy)
            self._sep(ring, i, sy)
            _RING.rows[k] = i
        surf.blit(ring, 0, y, 0, sy, w, ROW_H)

    def _sep(self, surf, i, y):
        """The group line under row i when its item has sep=True (drawn for
        every list menu, over whatever its draw_row drew)."""
        if getattr(self.items[i], "sep", False):
            surf.fill_rect(0, y + ROW_H - SEP_H, SCREEN_W - 5, SEP_H, self.app.theme.muted)

    def draw_scrollbar(self, surf):
        n = len(self.items)
        vis = self.visible
        if n <= vis:
            return
        th = self.app.theme
        area = (SCREEN_H if vis == VISIBLE else ROWS_Y + vis * ROW_H + 8) - ROWS_Y - 8
        h = area * vis // n
        if h < 20:
            h = 20
        y = ROWS_Y + 4 + (area - h) * self.scroll // ((n - vis) * ROW_H)
        surf.fill_rect(SCREEN_W - 4, y, 3, h, th.faint)

    def draw_row(self, surf, i, y):
        app = self.app
        th = app.theme
        f = app.fonts
        it = self.items[i]
        selected = i == self.sel and it.selectable()
        bg = th.accent if selected else th.bg
        fg = th.accent_fg if selected else (th.fg if it.enabled else th.faint)
        mc = th.accent_fg if selected else th.muted
        surf.fill_rect(0, y, SCREEN_W - 5, ROW_H, bg)
        if not selected:
            surf.hline(14, y + ROW_H - 1, SCREEN_W - 28, th.divider)
        right = SCREEN_W - 16
        cy = y + ROW_H // 2
        if it.kind in (SUB, CHOICE, NUMBER):
            draw.chevron_right(surf, right - 8, cy, 14, mc, 2)
            right -= 18
        if it.kind == TOGGLE:
            on = bool(it.get()) if it.get is not None else False
            knob = th.bg if not selected else th.accent
            draw.toggle(surf, right - 44, cy - 12, on,
                        th.ok if not selected else th.accent_fg,
                        th.faint, knob if on else th.bg)
            right -= 52
        if it.thumb is not None:
            it.thumb(surf, right - 30, y + 8, 30, ROW_H - 16, mc, bg)
            right -= 40
        vt = it.value_text()
        if vt:
            # the value gets what the label leaves, at least half of the row
            avail = right - 16
            maxv = avail - f.body.measure(it.label) - 10
            if maxv < avail // 2:
                maxv = avail // 2
            vf, vt, vw = f.fit("small", vt, maxv)
            surf.text(vf, vt, right - vw, cy - vf.height // 2, mc)
            right -= vw + 10
        lf, label, _ = f.fit("body", it.label, right - 16)
        surf.text(lf, label, 16, cy - lf.height // 2, fg)

    # ------------------------------------------------------------ input

    def activate(self, i):
        """Run row i. An exception from its action is logged and shown as a
        notice; the menu stays (it used to end the UI task, which closes every
        menu: owner report 2026-12-28, sensor rows)."""
        try:
            self._activate(i)
        except Exception as e:      # noqa: BLE001
            app = self.app
            log = getattr(getattr(app, "hal", None), "log", None)
            if log is not None:
                log("menu %r row %d: %r" % (self.title, i, e))
            try:
                from c706.diag import crashlog
                crashlog.record("exception", "menu %s row %d" % (self.title, i),
                                tb=crashlog.format_exc(e))
            except Exception:       # noqa: BLE001
                pass
            notify = getattr(app, "notify", None)
            if notify is not None:
                notify("Could not open", "The error is in the crash log", timeout_ms=3000)

    def _activate(self, i):
        if i < 0 or i >= len(self.items):
            return
        it = self.items[i]
        if not it.selectable():
            return
        app = self.app
        if it.kind == SUB:
            scr = it.action(app) if it.action is not None else None
            if scr is not None:
                app.push(scr)
        elif it.kind == ACTION:
            if it.action is not None:
                it.action(app)
            if app.top() is self:
                self.refresh()
        elif it.kind == TOGGLE:
            it.put(not it.get())
            self.refresh()
        elif it.kind == CHOICE:
            app.push(ChoiceMenu(app, it))
        elif it.kind == NUMBER:
            app.push(NumberEditor(app, it))

    def event(self, ev):
        app = self.app
        t = ev[0]
        if t == I.EV_KEY:
            if self._dragging or self.animating:
                self._stop()            # keys act on rows at rest
            k = ev[1]
            a = ev[2]
            if a == I.CLICK:
                if k == I.KEY_A:
                    app.pop()
                elif k == I.KEY_B:
                    app.close_menus()
                elif k == I.KEY_C:
                    self.activate(self.sel)
                elif k == I.KEY_D:
                    self.move(1, True)
                elif k == I.KEY_E:
                    self.move(-1, True)
                return True
            if a == I.HOLD or a == I.REPEAT:
                if k == I.KEY_D:
                    self.move(1, False)
                    self.move(1, False)
                    return True
                if k == I.KEY_E:
                    self.move(-1, False)
                    self.move(-1, False)
                    return True
            return False
        if t == I.EV_TAP:
            x = ev[1]
            y = ev[2]
            if self.animating:
                if abs(self._target - self.scroll) > TAP_STOP_PX:
                    self._stop()        # a tap stops a gliding list; it selects nothing
                    return True
                self.scroll = self._target
                self._settle()
            if y < ROWS_Y:
                if y >= CONTENT_Y and x < 70:
                    app.pop()
                return True
            if y >= ROWS_Y + self.visible * ROW_H:
                return self.tap_below(x, y)
            i = (y - ROWS_Y + self.scroll) // ROW_H
            if i < len(self.items) and self.items[i].selectable():
                self.sel = i
                self.activate(i)
            return True
        if t == I.EV_SWIPE:
            d = ev[1]
            if d == I.SWIPE_RIGHT:
                app.pop()
            elif d == I.SWIPE_UP:
                self.page(1)
            elif d == I.SWIPE_DOWN:
                self.page(-1)
            return True
        return False

    def tap_below(self, x, y):
        """A tap under the rows window (nothing there in a plain list)."""
        return True

    def drag(self, ev):
        """Vertical drags scroll the list (claimed when it is longer than the
        window); sideways strokes stay swipes (swipe right = back)."""
        d = ev[2]
        ph = ev[1]
        if ph == I.DRAG_START:
            if self.max_scroll() <= 0:
                return False
            if abs(d.ys - d.y0) <= abs(d.xs - d.x0):
                return False
            self._dragging = True
            self._held = True
            self.animating = False
            self._s0 = self.scroll
            self._follow(d)
            return True
        if not self._held:
            return False
        if ph == I.DRAG_END:
            self._held = False
        if not self._dragging:
            return True               # stopped by a key: the rest of the stroke does nothing
        self._follow(d)
        if ph == I.DRAG_END:
            self._dragging = False
            v = d.vy * FLING_MS // 1000
            fm = 2 * self.visible * ROW_H       # at most two screenfuls
            if v > fm:
                v = fm
            elif v < -fm:
                v = -fm
            self._glide(self.scroll - v)
        return True

    def _follow(self, d):
        self.scroll = self._s0 - d.dy
        self._clamp()

    def _snap(self, s):
        """s rounded to the nearest row boundary within the list."""
        s = (s + ROW_H // 2) // ROW_H * ROW_H
        m = self.max_scroll()
        if s > m:
            s = m
        if s < 0:
            s = 0
        return s

    def _glide(self, target):
        self._target = self._snap(target)
        if self._target == self.scroll:
            self._settle()
            return
        self.animating = True
        self._anim_t = self.app.clock.ticks_ms()

    def _animate(self, now):
        dt = compat.ticks_diff(now, self._anim_t)
        if dt <= 0:
            return
        self._anim_t = now
        diff = self._target - self.scroll
        step = diff * dt // (dt + GLIDE_TAU_MS)
        if step == 0:
            step = 1 if diff > 0 else -1
        self.scroll += step
        diff = self._target - self.scroll
        if -1 <= diff <= 1:
            self.scroll = self._target
            self._settle()

    def _stop(self):
        """End a drag or glide at once on the nearest row boundary."""
        self._dragging = False
        self.scroll = self._snap(self.scroll)
        self._settle()

    def _settle(self):
        """At rest: top follows the scroll offset and the selection moves
        into view if it left it (keys then act on rows that are shown)."""
        self.animating = False
        self.top = self.scroll // ROW_H
        n = len(self.items)
        if n == 0:
            return
        top = self.top
        last = top + self.visible - 1
        if last >= n:
            last = n - 1
        if top <= self.sel <= last:
            return
        start = top if self.sel < top else last
        step = 1 if self.sel < top else -1
        i = start
        while top <= i <= last:
            if self.items[i].selectable():
                self.sel = i
                return
            i += step

    def page(self, d):
        n = len(self.items)
        top = self.top + d * (self.visible - 1)
        maxtop = n - self.visible
        if maxtop < 0:
            maxtop = 0
        if top > maxtop:
            top = maxtop
        if top < 0:
            top = 0
        self.top = top
        self.scroll = top * ROW_H
        if self.sel < top:
            self.sel = top
        if self.sel >= top + self.visible:
            self.sel = top + self.visible - 1
        if n and not self.items[self.sel].selectable():
            self.move(1, False)


class ChoiceMenu(ListMenu):
    """Pick one of an item's options; returns on selection."""

    def __init__(self, app, item):
        self.item = item
        cur = item.get()
        sel = 0
        opts = []
        for i in range(len(item.options)):
            o = item.options[i]
            if o[0] == cur:
                sel = i
            opts.append(Item(o[1], ACTION))
        ListMenu.__init__(self, app, item.label, opts, sel)
        self._cur = cur

    def draw_row(self, surf, i, y):
        ListMenu.draw_row(self, surf, i, y)
        th = self.app.theme
        on = self.item.options[i][0] == self._cur
        c = th.accent_fg if i == self.sel else th.fg
        if on:
            draw.radio(surf, SCREEN_W - 30, y + ROW_H // 2, True, c)
        else:
            draw.radio(surf, SCREEN_W - 30, y + ROW_H // 2, False,
                       th.accent_fg if i == self.sel else th.faint)

    def activate(self, i):
        v = self.item.options[i][0]
        self.item.put(v)
        self.app.pop()


class NumberEditor(Screen):
    """Edit a number: E / + up, D / - down (hold for big steps), C save, A cancel."""

    BTN_Y = SCREEN_H - 76
    PM_Y = CONTENT_Y + TITLE_H + 150

    def __init__(self, app, item):
        Screen.__init__(self, app)
        self.item = item
        self.value = item.get()
        self._dval = None

    def clamp(self, v):
        it = self.item
        if v < it.lo:
            v = it.lo
        if v > it.hi:
            v = it.hi
        if isinstance(it.step, float):
            v = round(v / it.step) * it.step
        return v

    def text(self):
        it = self.item
        return it.fmt(self.value) if it.fmt is not None else str(self.value)

    def render(self, surf, dirty):
        app = self.app
        th = app.theme
        f = app.fonts
        if self.full:
            surf.fill_rect(0, CONTENT_Y, SCREEN_W, CONTENT_H, th.bg)
            draw_title(app, surf, self.item.label)
            # - and + buttons
            for i in range(2):
                cx = 52 if i == 0 else SCREEN_W - 52
                surf.circle(cx, self.PM_Y, 34, th.button_bg, True)
                surf.fill_rect(cx - 14, self.PM_Y - 2, 28, 5, th.fg)
                if i == 1:
                    surf.fill_rect(cx - 2, self.PM_Y - 14, 5, 28, th.fg)
            bw = (SCREEN_W - 48) // 2
            draw.button(surf, f.body_bold, "Cancel", 16, self.BTN_Y, bw, 56, th.button_bg, th.fg)
            draw.button(surf, f.body_bold, "Save", 32 + bw, self.BTN_Y, bw, 56, th.accent, th.accent_fg)
            hint = "E up  D down  C save  A cancel"
            hw = f.small.measure(hint)
            surf.text(f.small, hint, (SCREEN_W - hw) // 2, self.BTN_Y - 40, th.faint)
            dirty.add(0, CONTENT_Y, SCREEN_W, CONTENT_H)
            self._dval = None
            self.full = False
        if self.value == self._dval:
            return
        self._dval = self.value
        x0 = 92
        w = SCREEN_W - 2 * x0
        y0 = self.PM_Y - 60
        surf.fill_rect(x0, y0, w, 120, th.bg)
        # "200 W" -> big "200" with "W" under it; text values use the text fonts
        t = self.text()
        unit = ""
        sp = t.find(" ")
        if sp > 0 and not has_letters(t[:sp]):
            unit = t[sp + 1:]
            t = t[:sp]
        ladder = f.words if has_letters(t) else f.digits
        font = ladder[-1]
        for fnt in ladder:
            top, bot = f.ink_box(fnt)
            if fnt.measure(t) <= w and bot - top <= 80:
                font = fnt
                break
        top, bot = f.ink_box(font)
        tw = font.measure(t)
        ty = self.PM_Y - (bot - top) // 2 - top - (12 if unit else 0)
        surf.text(font, t, x0 + (w - tw) // 2, ty, th.fg)
        if unit:
            uw = f.body.measure(unit)
            surf.text(f.body, unit, x0 + (w - uw) // 2, ty + bot + 4, th.muted)
        dirty.add(x0, y0, w, 120)

    def bump(self, n):
        self.value = self.clamp(self.value + n)

    def save(self):
        self.item.put(self.value)
        self.app.pop()

    def event(self, ev):
        app = self.app
        it = self.item
        t = ev[0]
        if t == I.EV_KEY:
            k = ev[1]
            a = ev[2]
            if a == I.CLICK:
                if k == I.KEY_E:
                    self.bump(it.step)
                elif k == I.KEY_D:
                    self.bump(-it.step)
                elif k == I.KEY_C:
                    self.save()
                elif k == I.KEY_A:
                    app.pop()
                elif k == I.KEY_B:
                    app.close_menus()
                return True
            if a == I.HOLD or a == I.REPEAT:
                if k == I.KEY_E:
                    self.bump(it.big_step)
                    return True
                if k == I.KEY_D:
                    self.bump(-it.big_step)
                    return True
            return False
        if t == I.EV_TAP or t == I.EV_LONG_TAP:
            x = ev[1]
            y = ev[2]
            big = t == I.EV_LONG_TAP
            if y < CONTENT_Y + TITLE_H:
                if x < 70 and y >= CONTENT_Y:
                    app.pop()
                return True
            if abs(y - self.PM_Y) <= 40:
                if x < 100:
                    self.bump(-(it.big_step if big else it.step))
                elif x > SCREEN_W - 100:
                    self.bump(it.big_step if big else it.step)
                return True
            if y >= self.BTN_Y:
                if x < SCREEN_W // 2:
                    app.pop()
                else:
                    self.save()
            return True
        if t == I.EV_SWIPE:
            if ev[1] == I.SWIPE_RIGHT:
                app.pop()
            return True
        return False
