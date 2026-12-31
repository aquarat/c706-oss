# SPDX-License-Identifier: GPL-3.0-or-later
"""Popups (modal) and banners (non-modal) drawn over the current screen.

Popups take every input event while open. Banners sit at the top of the
content area, close by themselves and on a tap; keys pass through them.

  PowerOff     "Power off?"  A confirms (as the vendor firmware), any other
               key or 8 s cancels
  Confirm      generic yes/no: C confirms, A cancels
  EndRide      Save / Discard / Resume list: D/E move, C selects, A resumes;
               Resume is preselected
  Banner       lap, ride-state, alert and notification banners

While a ride is on, a popup ignores confirming presses (and taps) for its
first ARM_MS, so a second press of a key whose hold opened it, or a bump,
cannot end the ride or power off (decision 26). Banners are compact and sit
where they cover no power or heart-rate field (App.banner_y); B or a tap
closes one.
"""

from c706 import compat
from c706 import input as I
from c706.ui import draw
from c706.ui.layouts import CONTENT_Y, SCREEN_W

ARM_MS = 1000     # confirming presses ignored this long after opening, while riding


class Popup:
    modal = True

    def __init__(self, app, x, y, w, h, timeout_ms=0):
        self.app = app
        self.x = x
        self.y = y
        self.w = w
        self.h = h
        self.full = True
        self.timeout_ms = timeout_ms
        self.t0 = app.clock.ticks_ms()
        ride = getattr(app, "ride", None)
        self.arm_ms = ARM_MS if ride is not None and ride.state != "stopped" else 0

    def rect(self):
        return (self.x, self.y, self.w, self.h)

    def elapsed(self, now):
        return compat.ticks_diff(now, self.t0)

    def armed(self):
        """False during the first arm_ms after opening (confirmations ignored)."""
        return not self.arm_ms or self.elapsed(self.app.clock.ticks_ms()) >= self.arm_ms

    def tick(self, now):
        """Return False when the popup should close (timeout)."""
        if self.timeout_ms and self.elapsed(now) >= self.timeout_ms:
            self.on_timeout()
            return False
        return True

    def on_timeout(self):
        pass

    def close(self):
        self.app.close_popup(self)

    def frame(self, surf):
        th = self.app.theme
        surf.fill_rect(self.x - 3, self.y - 3, self.w + 6, self.h + 6, th.popup_edge)
        surf.fill_rect(self.x, self.y, self.w, self.h, th.popup_bg)

    def draw(self, surf):
        self.frame(surf)

    def changed(self, now):
        """True when the popup must be redrawn this frame (animation)."""
        return self.full

    def event(self, ev):
        return True


class Confirm(Popup):
    W = 288
    H = 196

    def __init__(self, app, title, text, ok_label, on_ok, cancel_label="Cancel",
                 timeout_ms=0, on_cancel=None, danger=False, ok_key="C", cancel_key="A"):
        Popup.__init__(self, app, (SCREEN_W - self.W) // 2, 130, self.W, self.H, timeout_ms)
        self.title = title
        self.text = text
        # key letters on the buttons ("A Cancel", "C Discard")
        self.ok_label = (ok_key + " " + ok_label) if ok_key else ok_label
        self.cancel_label = (cancel_key + " " + cancel_label) if cancel_key else cancel_label
        self.on_ok = on_ok
        self.on_cancel = on_cancel
        self.danger = danger
        self._bar = -1

    def btn_rects(self):
        bw = (self.w - 36) // 2
        by = self.y + self.h - 68
        return (self.x + 12, by, bw, 56), (self.x + 24 + bw, by, bw, 56)

    def draw(self, surf):
        app = self.app
        th = app.theme
        f = app.fonts
        self.frame(surf)
        tf, t, tw = f.fit("title", self.title, self.w - 24)
        surf.text(tf, t, self.x + (self.w - tw) // 2, self.y + 16 + f.title.ascent - tf.ascent,
                  th.popup_fg)
        sf, lines = f.fit_wrap("small", self.text, self.w - 32, 2)
        ly = self.y + 24 + f.title.height
        for ln in lines:
            lw = sf.measure(ln)
            surf.text(sf, ln, self.x + (self.w - lw) // 2, ly, th.muted)
            ly += sf.height + 2
        c, o = self.btn_rects()
        bf, t, _ = f.fit("body", self.cancel_label, c[2] - 12)
        draw.button(surf, bf, t, c[0], c[1], c[2], c[3],
                    th.button_bg, th.popup_fg)
        bf, t, _ = f.fit("body", self.ok_label, o[2] - 12)
        draw.button(surf, bf, t, o[0], o[1], o[2], o[3],
                    th.bad if self.danger else th.accent, th.accent_fg)
        self._bar = -1
        self.draw_bar(surf, app.clock.ticks_ms())
        self.full = False

    def draw_bar(self, surf, now):
        if not self.timeout_ms:
            return
        th = self.app.theme
        left = self.timeout_ms - self.elapsed(now)
        if left < 0:
            left = 0
        bw = (self.w - 24) * left // self.timeout_ms
        surf.fill_rect(self.x + 12, self.y + self.h - 8, self.w - 24, 4, th.button_bg)
        surf.fill_rect(self.x + 12, self.y + self.h - 8, bw, 4, th.muted)
        self._bar = bw

    def changed(self, now):
        if self.full:
            return True
        if not self.timeout_ms:
            return False
        left = self.timeout_ms - self.elapsed(now)
        bw = (self.w - 24) * (left if left > 0 else 0) // self.timeout_ms
        return bw != self._bar

    def ok(self):
        self.close()
        if self.on_ok is not None:
            self.on_ok(self.app)

    def cancel(self):
        self.close()
        if self.on_cancel is not None:
            self.on_cancel(self.app)

    def on_timeout(self):
        if self.on_cancel is not None:
            self.on_cancel(self.app)

    def event(self, ev):
        t = ev[0]
        if t == I.EV_KEY:
            if ev[2] == I.CLICK:
                if ev[1] == I.KEY_C:
                    if self.armed():
                        self.ok()
                elif ev[1] == I.KEY_A or ev[1] == I.KEY_B:
                    self.cancel()
            return True
        if t == I.EV_TAP:
            c, o = self.btn_rects()
            x = ev[1]
            y = ev[2]
            if c[1] <= y < c[1] + c[3]:
                if c[0] <= x < c[0] + c[2]:
                    self.cancel()
                elif o[0] <= x < o[0] + o[2] and self.armed():
                    self.ok()
            return True
        return True


class PowerOff(Confirm):
    """Power-off confirmation: A (again) confirms, other keys cancel, 8 s timeout.
    While riding the app opens it only after a 2 s hold of A (App.handle)."""

    def __init__(self, app):
        Confirm.__init__(self, app, "Power off?", "Press A again to power off.",
                         "Power off", lambda a: a.power_off(), timeout_ms=8000, danger=True,
                         ok_key="A", cancel_key="")

    def event(self, ev):
        t = ev[0]
        if t == I.EV_KEY:
            if ev[1] == I.KEY_A and ev[2] in (I.HOLD_END, I.REPEAT):
                return True        # the hold that opened the popup
            if ev[2] == I.CLICK or ev[2] == I.HOLD:
                if ev[1] == I.KEY_A:
                    if self.armed():
                        self.ok()
                else:
                    self.cancel()
            return True
        return Confirm.event(self, ev)


class EndRide(Popup):
    """Save / Discard / Resume after C hold. Resume is preselected (Save is
    one D press away), and C selects only after ARM_MS."""

    W = 288
    ROW = 62
    OPTIONS = ("Save ride", "Discard ride", "Resume")

    def __init__(self, app, sel=2):
        h = 70 + 3 * self.ROW + 12
        Popup.__init__(self, app, (SCREEN_W - self.W) // 2, 110, self.W, h)
        self.sel = sel

    def draw(self, surf):
        app = self.app
        th = app.theme
        f = app.fonts
        self.frame(surf)
        t = "End ride?"
        tw = f.title.measure(t)
        surf.text(f.title, t, self.x + (self.w - tw) // 2, self.y + 18, th.popup_fg)
        for i in range(3):
            ry = self.y + 70 + i * self.ROW
            sel = i == self.sel
            bg = (th.bad if i == 1 else th.accent) if sel else th.button_bg
            fg = th.accent_fg if sel else th.popup_fg
            draw.button(surf, f.body_bold, self.OPTIONS[i], self.x + 12, ry, self.w - 24,
                        self.ROW - 8, bg, fg)
        self.full = False

    def choose(self, i):
        app = self.app
        self.close()
        if i == 0:
            app.finish_ride(True)
        elif i == 1:
            app.popup_open(Confirm(app, "Discard ride?", "The ride is deleted and not saved.",
                                   "Discard", lambda a: a.finish_ride(False), danger=True,
                                   on_cancel=lambda a: a.popup_open(EndRide(a, 1))))
        else:
            app.resume_ride()

    def event(self, ev):
        t = ev[0]
        if t == I.EV_KEY:
            k = ev[1]
            if ev[2] == I.CLICK:
                if k == I.KEY_D:
                    self.sel = (self.sel + 1) % 3
                    self.full = True
                elif k == I.KEY_E:
                    self.sel = (self.sel + 2) % 3
                    self.full = True
                elif k == I.KEY_C:
                    if self.armed() or self.sel == 2:
                        self.choose(self.sel)
                elif k == I.KEY_A:
                    self.choose(2)
            return True
        if t == I.EV_TAP:
            y = ev[2] - (self.y + 70)
            if 0 <= y < 3 * self.ROW and self.x <= ev[1] < self.x + self.w:
                i = y // self.ROW
                if self.armed() or i == 2:
                    self.choose(i)
            return True
        return True


class Banner(Popup):
    """Non-modal compact banner (lap, ride state, alert, notification).

    One line (H1: lap, ride state, or a title without text) or a title and
    one line of text (H2). The app places it (App.banner_y) at the top or the
    bottom of the content, whichever covers no power or heart-rate field;
    the coloured edge faces the page. kind: "lap" (warn edge), "note"
    (accent), "alert" (bad), "ok" / "warn" (ride state). persistent: no
    timeout, closed by B, a tap, or the app when the condition ends.
    """

    modal = False
    H1 = 60
    H2 = 84

    def __init__(self, app, title, line1="", line2="", timeout_ms=4000, kind="lap",
                 persistent=False, key=None):
        h = self.H2 if line1 and kind != "lap" else self.H1
        y = app.banner_y(h) if hasattr(app, "banner_y") else CONTENT_Y
        Popup.__init__(self, app, 0, y, SCREEN_W, h, 0 if persistent else timeout_ms)
        self.arm_ms = 0
        self.title = title
        self.line1 = line1
        self.line2 = line2
        self.kind = kind
        self.persistent = persistent
        self.key = key            # alert key (c706.ui.alerts), None for others

    def edge_colour(self):
        th = self.app.theme
        k = self.kind
        if k == "lap" or k == "warn":
            return th.warn
        if k == "alert":
            return th.bad
        if k == "ok":
            return th.ok
        return th.accent

    def draw(self, surf):
        app = self.app
        th = app.theme
        f = app.fonts
        bg = th.banner_bg
        fg = th.banner_fg
        surf.fill_rect(self.x, self.y, self.w, self.h, bg)
        top = self.y <= CONTENT_Y + 24      # at the top: edge at the bottom
        ey = self.y + self.h - 5 if top else self.y
        surf.fill_rect(self.x, ey, self.w, 5, self.edge_colour())
        cy = self.y + (0 if top else 5)
        ch = self.h - 5
        if self.kind == "lap":
            t = self.title + "   " + self.line1 if self.line1 else self.title
            tf, t, tw = f.fit("big", t, SCREEN_W - 24)
            surf.text(tf, t, (SCREEN_W - tw) // 2, cy + (ch - tf.height) // 2, fg)
        elif not self.line1:
            tf, t, tw = f.fit("body_bold", self.title, SCREEN_W - 32)
            surf.text(tf, t, (SCREEN_W - tw) // 2, cy + (ch - tf.height) // 2, fg)
        else:
            tf, t, _ = f.fit("body_bold", self.title, SCREEN_W - 32)
            surf.text(tf, t, 16, cy + 6 + f.body_bold.ascent - tf.ascent, fg)
            sf, t, _ = f.fit("small", self.line1, SCREEN_W - 32)
            surf.text(sf, t, 16, cy + 10 + f.body_bold.height, fg)
        self.full = False

    def event(self, ev):
        if ev[0] == I.EV_TAP and self.y <= ev[2] < self.y + self.h:
            self.close()
            return True
        return False
