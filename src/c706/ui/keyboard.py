# SPDX-License-Identifier: GPL-3.0-or-later
"""Text entry with an on-screen keyboard (docs/design/ui.md "Text entry";
decision 261230-132900-137).

    app.push(TextEntry(app, "Password", on_done, masked=True, min_len=8, max_len=63,
                       hint="8 to 63 characters"))
    def on_done(app, text): ...      # called after the screen has closed

One screen: the title bar (its arrow cancels), the text with a caret, a hint
line, and five rows of keys. Three pages: lower case and upper case letters
(both with a row of digits above, so a postcode or a typical password needs
no page change) and symbols (every printable ASCII symbol). The shift key
switches between the letter pages and stays; "#+=" / "abc" switches to the
symbols and back.

Touch: a key is typed when the finger lifts, on the key under it then, so a
finger that landed beside the key can slide onto it; the key under the finger
is highlighted and its character shows at the caret while the finger is
down. Holding the delete key deletes on. A tap on the title arrow cancels;
a swipe right cancels only while the text is empty (a stroke across the
keys must not lose what was typed).

Keys (when touch is locked, wet or failing): D / E move the highlighted key
forward / back, held they move a row down / up; C types it; A cancels; B
closes all menus. "Done" is one E press from the first key.

Masked input shows dots; the last character typed shows for REVEAL_MS, and
the "Show" key shows the whole text.

Options: text (initial), masked, min_len / max_len, caps (start on the upper
case page: postcodes), hint, validate(text) -> None or a message shown
instead of the hint when Done is refused, on_cancel(app).
"""

from c706 import compat
from c706 import input as I
from c706.ui import draw
from c706.ui.layouts import CONTENT_H, CONTENT_Y, SCREEN_H, SCREEN_W
from c706.ui.menu import TITLE_H, draw_title
from c706.ui.screen import Screen

FIELD_Y = CONTENT_Y + TITLE_H + 6      # 88
FIELD_H = 44
FIELD_X = 8
HINT_Y = FIELD_Y + FIELD_H + 4         # 136
HINT_H = 22
KB_Y = HINT_Y + HINT_H + 4             # 162
ROWS = 5
ROW_PITCH = (SCREEN_H - KB_Y) // ROWS  # 63
KEY_H = ROW_PITCH - 4                  # 59 px: about 9 mm if the panel is 3.5" (not measured)
COL = 32                               # key pitch: ten keys across
KEY_W = COL - 2
SHOW_W = 60
REVEAL_MS = 1500
REPEAT_MS = 110                        # delete rate while the key is held

LOWER = ("1234567890", "qwertyuiop", "asdfghjkl", "zxcvbnm")
UPPER = ("1234567890", "QWERTYUIOP", "ASDFGHJKL", "ZXCVBNM")
SYMBOLS = ("!@#$%^&*()", "-_=+[]{}\\|", ";:'\",./?<", ">`~")
PAGES = {"abc": LOWER, "ABC": UPPER, "sym": SYMBOLS}

# key kinds
K_CHAR = 0
K_SHIFT = 1
K_DEL = 2
K_PAGE = 3
K_SPACE = 4
K_DONE = 5
K_SHOW = 6

BULLET = "\u2022"


class Key:
    def __init__(self, x, y, w, h, kind, ch="", row=0):
        self.x = x
        self.y = y
        self.w = w
        self.h = h
        self.kind = kind
        self.ch = ch
        self.row = row


def build(page, masked=False):
    """The keys of a page, in reading order (the order D / E move in)."""
    rows = PAGES[page]
    keys = []
    for r in range(4):
        y = KB_Y + r * ROW_PITCH
        chars = rows[r]
        n = len(chars)
        if r == 3:
            # shift | letters | delete
            if page != "sym":
                keys.append(Key(1, y, 46, KEY_H, K_SHIFT, "", r))
            x0 = 48 + (7 - n) * COL // 2
            for i in range(n):
                keys.append(Key(x0 + i * COL + 1, y, KEY_W, KEY_H, K_CHAR, chars[i], r))
            keys.append(Key(SCREEN_W - 47, y, 46, KEY_H, K_DEL, "", r))
        else:
            x0 = (SCREEN_W - n * COL) // 2
            for i in range(n):
                keys.append(Key(x0 + i * COL + 1, y, KEY_W, KEY_H, K_CHAR, chars[i], r))
    y = KB_Y + 4 * ROW_PITCH
    keys.append(Key(1, y, 62, KEY_H, K_PAGE, "abc" if page == "sym" else "#+=", 4))
    keys.append(Key(65, y, 158, KEY_H, K_SPACE, " ", 4))
    keys.append(Key(225, y, 94, KEY_H, K_DONE, "", 4))
    if masked:
        keys.append(Key(SCREEN_W - FIELD_X - SHOW_W, FIELD_Y, SHOW_W, FIELD_H, K_SHOW, "", 5))
    return keys


class TextEntry(Screen):
    animating = True            # frames at the touch poll rate: the key under the finger

    def __init__(self, app, title, on_done, text="", masked=False, min_len=0, max_len=64,
                 caps=False, hint=None, validate=None, on_cancel=None):
        Screen.__init__(self, app)
        self.title = title
        self.on_done = on_done
        self.on_cancel = on_cancel
        self.text = text or ""
        self.masked = masked
        self.min_len = min_len
        self.max_len = max_len
        self.hint = hint or ""
        self.validate = validate
        self.message = None         # why Done was refused
        self.show = not masked
        self.page = "ABC" if caps else "abc"
        self.keys = build(self.page, masked)
        self.cur = 0                # the key the hardware keys are on
        self.key_mode = False       # the highlight follows D / E (not the finger)
        self.hot = None             # index of the highlighted key
        self._finger = None         # (x, y) of the finger while it is down
        self._repeat = False        # delete is held
        self._spent = False         # a long press typed its key: nothing more until it lifts
        self._repeat_t = 0
        self._reveal_t = None       # when the last typed character hides again
        self._dfield = None
        self._dhint = None
        self._dhot = None
        self._dkeys = None

    # ---- text ------------------------------------------------------------------

    def ok(self):
        """None when Done may be taken, else why not."""
        n = len(self.text)
        if n < self.min_len:
            return self.hint or ("At least %d characters" % self.min_len)
        if self.validate is not None:
            return self.validate(self.text)
        return None

    def type(self, ch):
        if len(self.text) >= self.max_len:
            self.message = "At most %d characters" % self.max_len
            return
        self.text += ch
        self.message = None
        if self.masked and not self.show:
            self._reveal_t = compat.ticks_add(self.app.clock.ticks_ms(), REVEAL_MS)

    def delete(self):
        if self.text:
            self.text = self.text[:-1]
        self.message = None
        self._reveal_t = None

    def set_page(self, page):
        if page == self.page:
            return
        kind = self.keys[self.cur].kind if self.cur < len(self.keys) else K_CHAR
        self.page = page
        self.keys = build(page, self.masked)
        # the highlight stays on the key that switched the page
        self.cur = 0
        for i in range(len(self.keys)):
            if self.keys[i].kind == kind and kind != K_CHAR:
                self.cur = i
                break
        self._dkeys = None

    def press(self, i):
        """Act on key i."""
        if i is None or i < 0 or i >= len(self.keys):
            return
        k = self.keys[i]
        kind = k.kind
        if kind == K_CHAR or kind == K_SPACE:
            self.type(k.ch)
        elif kind == K_DEL:
            self.delete()
        elif kind == K_SHIFT:
            self.set_page("abc" if self.page == "ABC" else "ABC")
        elif kind == K_PAGE:
            if self.page == "sym":
                self.set_page(self._letters)
            else:
                self._letters = self.page
                self.set_page("sym")
        elif kind == K_SHOW:
            self.show = not self.show
            self._reveal_t = None
        elif kind == K_DONE:
            self.done()

    _letters = "abc"

    def done(self):
        why = self.ok()
        if why is not None:
            self.message = why
            return
        app = self.app
        text = self.text
        app.pop()
        if self.on_done is not None:
            self.on_done(app, text)

    def cancel(self, all_menus=False):
        app = self.app
        if all_menus:
            app.close_menus()
        else:
            app.pop()
        if self.on_cancel is not None:
            self.on_cancel(app)

    # ---- geometry --------------------------------------------------------------

    def key_at(self, x, y):
        """Index of the key for a touch at x, y: the key under it, or the
        nearest key of that row (no dead gaps between keys); None above the
        keyboard unless it is the Show key."""
        keys = self.keys
        if y < KB_Y - 4:
            for i in range(len(keys)):
                k = keys[i]
                if k.kind == K_SHOW and k.x - 6 <= x and k.y - 4 <= y < k.y + k.h + 4:
                    return i
            return None
        r = (y - KB_Y) // ROW_PITCH
        if r < 0:
            r = 0
        if r >= ROWS:
            r = ROWS - 1
        best = None
        bd = 1 << 30
        for i in range(len(keys)):
            k = keys[i]
            if k.row != r:
                continue
            if x < k.x:
                d = k.x - x
            elif x >= k.x + k.w:
                d = x - (k.x + k.w) + 1
            else:
                return i
            if d < bd:
                bd = d
                best = i
        return best

    def _move(self, d, rows=False):
        keys = self.keys
        n = len(keys)
        if not rows:
            self.cur = (self.cur + d) % n
            return
        # a row down / up: the key nearest in x
        k = keys[self.cur]
        cx = k.x + k.w // 2
        last = keys[n - 1].row
        r = k.row + d
        if r > last:
            r = 0
        if r < 0:
            r = last
        best = self.cur
        bd = 1 << 30
        for i in range(n):
            kk = keys[i]
            if kk.row != r:
                continue
            dd = abs(kk.x + kk.w // 2 - cx)
            if dd < bd:
                bd = dd
                best = i
        self.cur = best

    # ---- input -----------------------------------------------------------------

    def tick(self, now):
        tt = getattr(self.app, "touch", None)
        down = tt is not None and tt.down
        if down:
            self._finger = (tt.x, tt.y)
            if self.key_mode:
                self.key_mode = False
        else:
            # the release's tap or drag end was handled before this tick
            self._finger = None
            self._spent = False
            self._repeat = False
        if self._repeat and compat.ticks_diff(now, self._repeat_t) >= REPEAT_MS:
            self._repeat_t = now
            self.delete()
        if self.key_mode:
            self.hot = self.cur
        elif down and not self._spent:
            self.hot = self.key_at(tt.x, tt.y)
        else:
            self.hot = None
        if self._reveal_t is not None and compat.ticks_diff(now, self._reveal_t) >= 0:
            self._reveal_t = None

    def _release(self, x, y):
        """The finger lifted at x, y (or where it was last seen)."""
        f = self._finger
        self._finger = None
        if f is not None:
            x = f[0]
            y = f[1]
        self.key_mode = False
        self.press(self.key_at(x, y))

    def event(self, ev):
        t = ev[0]
        if t == I.EV_KEY:
            k = ev[1]
            a = ev[2]
            if a == I.CLICK:
                if k == I.KEY_A:
                    self.cancel()
                elif k == I.KEY_B:
                    self.cancel(True)
                elif not self.key_mode:
                    self.key_mode = True        # the first press only shows where it is
                elif k == I.KEY_C:
                    self.press(self.cur)
                elif k == I.KEY_D:
                    self._move(1)
                elif k == I.KEY_E:
                    self._move(-1)
                return True
            if a == I.HOLD or a == I.REPEAT:
                if k == I.KEY_D or k == I.KEY_E:
                    self.key_mode = True
                    self._move(1 if k == I.KEY_D else -1, True)
                    return True
                if k == I.KEY_C and self.key_mode and self.keys[self.cur].kind == K_DEL:
                    self.delete()
                    return True
            return False
        if t == I.EV_TAP:
            x = ev[1]
            y = ev[2]
            if y < CONTENT_Y + TITLE_H:
                self._finger = None
                if y >= CONTENT_Y and x < 70:
                    self.cancel()
                return True
            self._release(x, y)
            return True
        if t == I.EV_LONG_TAP:
            i = self.key_at(ev[1], ev[2])
            if i is not None and self.keys[i].kind == K_DEL:
                self.delete()
                self._repeat = True
                self._repeat_t = self.app.clock.ticks_ms()
            else:
                self._release(ev[1], ev[2])     # a slow press still types
                self._spent = True
            return True
        if t == I.EV_SWIPE:
            if ev[1] == I.SWIPE_RIGHT and not self.text:
                self.cancel()
            return True
        return False

    def drag(self, ev):
        """A finger that slides on the keys: the key it is on when it lifts
        is typed (strokes that start in the title bar stay swipes)."""
        d = ev[2]
        ph = ev[1]
        if ph == I.DRAG_START:
            return d.y0 >= CONTENT_Y + TITLE_H
        if d.y0 < CONTENT_Y + TITLE_H:
            return False
        if ph == I.DRAG_END:
            self._finger = None
            self.key_mode = False
            self.press(self.key_at(d.x, d.y))
        return True

    # ---- drawing ---------------------------------------------------------------

    def shown_text(self):
        """(text before the caret as drawn, pending character or "")."""
        t = self.text
        if self.masked and not self.show:
            n = len(t)
            if self._reveal_t is not None and n:
                t = BULLET * (n - 1) + t[n - 1]
            else:
                t = BULLET * n
        pend = ""
        if not self.key_mode and self.hot is not None and self.hot < len(self.keys):
            k = self.keys[self.hot]
            if k.kind == K_CHAR:
                pend = k.ch
        return t, pend

    def render(self, surf, dirty):
        app = self.app
        th = app.theme
        if self.full:
            surf.fill_rect(0, CONTENT_Y, SCREEN_W, CONTENT_H, th.bg)
            draw_title(app, surf, self.title)
            dirty.add(0, CONTENT_Y, SCREEN_W, CONTENT_H)
            self._dfield = None
            self._dhint = None
            self._dkeys = None
            self._dhot = None
            self.full = False
        t, pend = self.shown_text()
        fkey = (t, pend, self.show)
        if fkey != self._dfield:
            self._dfield = fkey
            self._draw_field(surf, t, pend)
            dirty.add(0, FIELD_Y, SCREEN_W, FIELD_H)
        why = self.ok()
        hkey = (self.message, len(self.text), why is None)
        if hkey != self._dhint:
            self._dhint = hkey
            self._draw_hint(surf)
            dirty.add(0, HINT_Y, SCREEN_W, HINT_H)
        valid = why is None
        kkey = (self.page, valid)
        if kkey != self._dkeys:
            self._dkeys = kkey
            self._dhot = self.hot
            surf.fill_rect(0, KB_Y - 2, SCREEN_W, SCREEN_H - KB_Y + 2, th.bg)
            for i in range(len(self.keys)):
                self._draw_key(surf, i, i == self.hot, valid)
            dirty.add(0, KB_Y - 2, SCREEN_W, SCREEN_H - KB_Y + 2)
            if self.masked:
                dirty.add(0, FIELD_Y, SCREEN_W, FIELD_H)
        elif self.hot != self._dhot:
            for i in (self._dhot, self.hot):
                if i is not None and i < len(self.keys):
                    k = self.keys[i]
                    self._draw_key(surf, i, i == self.hot, valid)
                    dirty.add(k.x, k.y, k.w, k.h)
            self._dhot = self.hot

    def _draw_field(self, surf, t, pend):
        app = self.app
        th = app.theme
        f = app.fonts
        x0 = FIELD_X
        w = SCREEN_W - 2 * FIELD_X - (SHOW_W + 6 if self.masked else 0)
        surf.fill_rect(0, FIELD_Y, SCREEN_W, FIELD_H, th.bg)
        draw.round_rect(surf, x0, FIELD_Y, w, FIELD_H, 6, th.title_bg)
        font = f.body
        avail = w - 20
        pw = font.measure(pend) + 8 if pend else 0
        avail -= pw
        # the end of the text is what is being typed: cut at the front
        shown = t
        if font.measure(shown) > avail:
            ell = "\u2026"
            ew = font.measure(ell)
            i = 1
            while i < len(t) and font.measure(t[i:]) + ew > avail:
                i += 1
            shown = ell + t[i:]
        ty = FIELD_Y + (FIELD_H - font.height) // 2
        x = x0 + 8
        x += surf.text(font, shown, x, ty, th.fg)
        if pend:
            # the key under the finger: typed when it lifts
            surf.fill_rect(x + 1, FIELD_Y + 6, pw - 2, FIELD_H - 12, th.accent)
            surf.text(font, pend, x + 4, ty, th.accent_fg)
            x += pw
        surf.fill_rect(x + 1, FIELD_Y + 8, 2, FIELD_H - 16, th.accent)     # caret
        if self.masked:
            for i in range(len(self.keys)):
                if self.keys[i].kind == K_SHOW:
                    self._draw_key(surf, i, i == self.hot, True)

    def _draw_hint(self, surf):
        app = self.app
        th = app.theme
        f = app.fonts
        surf.fill_rect(0, HINT_Y, SCREEN_W, HINT_H, th.bg)
        n = len(self.text)
        count = "%d" % n
        cw = f.small.measure(count)
        msg = self.message or self.hint
        if msg:
            hf, h, _w = f.fit("small", msg, SCREEN_W - 2 * FIELD_X - cw - 12)
            surf.text(hf, h, FIELD_X + 4, HINT_Y + 1, th.bad if self.message else th.muted)
        surf.text(f.small, count, SCREEN_W - FIELD_X - 4 - cw, HINT_Y + 1,
                  th.muted if self.ok() is None else th.faint)

    def _draw_key(self, surf, i, hot, valid):
        app = self.app
        th = app.theme
        f = app.fonts
        k = self.keys[i]
        kind = k.kind
        fg = th.fg
        if kind == K_CHAR or kind == K_SPACE:
            bg = th.button_bg
        elif kind == K_DONE:
            bg = th.accent if valid else th.title_bg
            fg = th.accent_fg if valid else th.faint
        elif kind == K_SHIFT and self.page == "ABC":
            bg = th.fg                  # shift is on: inverted
            fg = th.bg
        else:
            bg = th.title_bg
        if hot:
            if kind == K_DONE and valid:
                bg = th.fg
                fg = th.bg
            else:
                bg = th.accent
                fg = th.accent_fg
        surf.fill_rect(k.x - 1, k.y - 1, k.w + 2, k.h + 2, th.bg)
        draw.round_rect(surf, k.x, k.y, k.w, k.h, 6, bg)
        cx = k.x + k.w // 2
        cy = k.y + k.h // 2
        if kind == K_CHAR:
            font = f.body
            tw = font.measure(k.ch)
            surf.text(font, k.ch, cx - tw // 2, cy - font.height // 2, fg)
        elif kind == K_SHIFT:
            _arrow_up(surf, cx, cy, fg)
        elif kind == K_DEL:
            _delete_sign(surf, cx, cy, fg, bg)
        else:
            if kind == K_SPACE:
                label = "space"
                fg = th.accent_fg if hot else th.muted
            elif kind == K_DONE:
                label = "Done"
            elif kind == K_SHOW:
                label = "Hide" if self.show else "Show"
            else:
                label = k.ch
            font = f.cap
            tw = font.measure(label)
            surf.text(font, label, cx - tw // 2, cy - font.height // 2, fg)


def _arrow_up(surf, cx, cy, c):
    """The shift sign: an upward arrow."""
    for i in range(11):
        surf.hline(cx - i, cy - 12 + i, 2 * i + 1, c)
    surf.fill_rect(cx - 4, cy - 1, 9, 12, c)


def _delete_sign(surf, cx, cy, c, bg):
    """The delete sign: a box pointing left with a cross in it."""
    h = 10
    x0 = cx - 15
    for i in range(h + 1):
        # the point on the left
        surf.vline(x0 + i, cy - i, 2 * i + 1, c)
    surf.fill_rect(x0 + h, cy - h, 20, 2 * h + 1, c)
    mx = x0 + h + 9
    surf.line(mx - 5, cy - 5, mx + 5, cy + 5, bg, 2)
    surf.line(mx - 5, cy + 5, mx + 5, cy - 5, bg, 2)
