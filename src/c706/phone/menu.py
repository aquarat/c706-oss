# SPDX-License-Identifier: GPL-3.0-or-later
"""Menu > Phone: link state, Pair phone (with the passkey screen), Forget
phone, the Wi-Fi hotspot (c706.wifi.screen: the phone's browser manages the
C706), the track popup switch and where to put music on remote buttons.
docs/design/media.md, "Pairing".

PairScreen is a modal popup: it opens the pairing window (app.phone.
pair_start()), says what to do on the iPhone, shows the six-digit passkey
large when the phone asks for it (the C706 pairs as DisplayOnly: the rider
types the code on the iPhone), and the result. A or B cancels.
"""

from c706 import input as I
from c706.ui.menu import ACTION, INFO, SUB, TOGGLE, Item, ListMenu
from c706.ui.popups import Confirm, Popup
from c706.ui.layouts import SCREEN_W

DONE_MS = 2500                  # the result stays this long


def phone_entry(app):
    """The main menu's "Phone" item action (None: no phone link)."""
    return phone_menu


def phone_menu(app):
    def items():
        link = getattr(app, "phone", None)
        if link is None:
            return [Item("Phone link not available", INFO),
                    _wifi_item(),
                    Item("Track change popup", TOGGLE, get=lambda: app.settings.get("track_popup"),
                         put=lambda v: app.set_setting("track_popup", v))]
        out = [Item("Phone", INFO, value=lambda: link.rows()[0][1])]
        if link.bonded():
            out.append(Item("Paired", INFO, value=link.phone_name))
        out.append(Item("Pair phone", ACTION, action=open_pairing))
        if link.bonded():
            out.append(Item("Forget phone", ACTION, action=forget_prompt))
        out.append(_wifi_item())
        out.append(Item("Track change popup", TOGGLE, get=lambda: app.settings.get("track_popup"),
                        put=lambda v: app.set_setting("track_popup", v)))
        out.append(Item("Music on remote buttons", SUB, action=_buttons))
        return out

    return ListMenu(app, "Phone", items)


def _wifi_item():
    """Wi-Fi hotspot with the web app (docs/design/wifi-admin.md)."""
    return Item("Wi-Fi hotspot", SUB, action=_wifi)


def _wifi(app):
    from c706.wifi.screen import open_hotspot
    return open_hotspot(app)


def _buttons(app):
    try:
        from c706.ui.remote_menu import buttons_menu
    except ImportError:
        return None
    return buttons_menu(app)


def _rebuild(app):
    t = app.top()
    if t is not None and hasattr(t, "build"):
        t.enter()


def forget_prompt(app):
    def do(a):
        a.phone.forget()
        _rebuild(a)
        a.notify("Phone forgotten", "Also forget C706 in the iPhone's Bluetooth settings",
                 timeout_ms=6000)
    app.popup_open(Confirm(app, "Forget phone?",
                           "Media controls stop until the phone is paired again.",
                           "Forget", do, danger=True))


def open_pairing(app):
    link = getattr(app, "phone", None)
    if link is None:
        app.notify("Phone link not available")
        return
    app.popup_open(PairScreen(app, link))


def _group(n):
    s = "%06d" % n
    return s[:3] + " " + s[3:]


class PairScreen(Popup):
    W = 300
    H = 300

    def __init__(self, app, link):
        Popup.__init__(self, app, (SCREEN_W - self.W) // 2, 110, self.W, self.H)
        self.arm_ms = 0
        self.link = link
        self.done_t = None
        self._secs = -1
        link.listeners.append(self)
        link.pair_start()

    def on_pair_event(self, kind):
        self.full = True
        if kind in ("paired", "failed", "timeout"):
            self.done_t = self.app.clock.ticks_ms()

    def close(self):
        if self in self.link.listeners:
            self.link.listeners.remove(self)
        if self.link.pairing():
            self.link.pair_cancel()
        Popup.close(self)

    def tick(self, now):
        if self.done_t is not None and self.elapsed_since(now) >= DONE_MS:
            self.close()
            _rebuild(self.app)
            return True
        return True

    def elapsed_since(self, now):
        from c706 import compat
        return compat.ticks_diff(now, self.done_t)

    def changed(self, now):
        if self.full:
            return True
        s = self.link.pair_seconds_left()
        return s != self._secs

    def _lines(self):
        link = self.link
        r = link.pair_result
        if r == "ok":
            return ("Phone paired", None, "Media controls are on.")
        if r == "timeout":
            return ("Not paired", None, "Pairing timed out.")
        if r == "failed":
            return ("Not paired", None, "Pairing failed. Try again.")
        if link.passkey is not None:
            return ("Pair phone", link.passkey, "Enter this code on the iPhone.")
        return ("Pair phone", None,
                "On the iPhone open Settings > Bluetooth and tap C706.")

    def draw(self, surf):
        app = self.app
        th = app.theme
        f = app.fonts
        self.frame(surf)
        title, code, text = self._lines()
        tf, t, tw = f.fit("title", title, self.w - 24)
        surf.text(tf, t, self.x + (self.w - tw) // 2, self.y + 16, th.popup_fg)
        y = self.y + 24 + f.title.height
        if code is not None:
            s = _group(code)
            df = None
            for cand in f.digits:
                if cand.measure(s) <= self.w - 24:
                    df = cand
                    break
            if df is None:
                df = f.digits[-1]
            dw = df.measure(s)
            surf.text(df, s, self.x + (self.w - dw) // 2, y + 8, th.popup_fg)
            y += df.height + 24
        sf, lines = f.fit_wrap("body", text, self.w - 32, 3)
        for ln in lines:
            lw = sf.measure(ln)
            surf.text(sf, ln, self.x + (self.w - lw) // 2, y, th.muted)
            y += sf.height + 4
        secs = self.link.pair_seconds_left()
        self._secs = secs
        if self.link.pairing():
            hint = "A Cancel   %d:%02d" % (secs // 60, secs % 60)
            hf, h, hw = f.fit("small", hint, self.w - 24)
            surf.text(hf, h, self.x + (self.w - hw) // 2, self.y + self.h - 34, th.muted)
        self.full = False

    def event(self, ev):
        t = ev[0]
        if t == I.EV_KEY and ev[2] == I.CLICK:
            if ev[1] in (I.KEY_A, I.KEY_B) or self.done_t is not None:
                self.close()
                _rebuild(self.app)
            return True
        if t == I.EV_TAP and self.done_t is not None:
            self.close()
            _rebuild(self.app)
        return True
