# SPDX-License-Identifier: GPL-3.0-or-later
"""Sound settings > Test sounds: one row per sound cue, so the rider can hear
every one and judge whether it needs to change (decision 261229-180354-92).

    Volume                      the sound_volume choice; a change plays the
                                last cue heard again at the new volume
    Play all                    every cue in list order, its row selected
                                while it plays; any key or touch stops it
    RIDE / NAVIGATION / ...     headings (c706.sound.names.GROUPS)
    Ride start   >              a cue: its plain name, when it plays, "Off"
    The ride timer starts       when its category is switched off

The rows come from sound.names.list_rows(), so a new cue gets a row by itself.
Selecting a cue plays it through Sound.test(): past the settings gate (the
master switch, its category, its minimum gap) without changing a setting,
but through the queue and the device like any cue, one at a time; a new
selection cuts the previous test play short. When sounds are off a note at
the top says these play anyway.

Runs on MicroPython 1.29 and CPython 3.11+.
"""

from c706 import compat
from c706 import input as I
from c706.sound import cues as C
from c706.sound import names
from c706.ui import draw
from c706.ui.layouts import SCREEN_W
from c706.ui.menu import ACTION, CHOICE, INFO, ROW_H, Item, ListMenu

GAP_MS = 700          # silence between two cues of Play all
VOLUME_OPTIONS = [("quiet", "Quiet"), ("low", "Low"), ("medium", "Medium"), ("high", "High")]


def sound_test_menu(app):
    return SoundTest(app)


class SoundTest(ListMenu):
    def __init__(self, app):
        ListMenu.__init__(self, app, "Test sounds", self._rows)
        self.order = []          # cue names in list order (Play all)
        self.last = None         # the cue heard last (played again on a volume change)
        self._all = -1           # Play all: index in order of the cue it is on, -1 off
        self._gap_t = None       # Play all: when the last cue ended
        self._shown = None       # the cue drawn as playing
        self.keep_open = False   # True while Play all runs (no menu timeout)
        self._swallow = False    # the rest of a stroke that stopped Play all

    # ------------------------------------------------------------ rows

    def _rows(self):
        app = self.app
        s = app.settings
        out = []
        if getattr(app.hal, "audio", None) is None or app.audio is None:
            it = Item("Speaker not available", INFO)
            it.sub = "Nothing can play on this device"
            out.append(it)
        elif not s.get("sounds"):
            it = Item("Sounds are off", INFO)
            it.sub = "These play anyway for testing"
            out.append(it)
        out.append(Item("Volume", CHOICE, get=lambda: s.get("sound_volume"),
                        put=self._volume, options=VOLUME_OPTIONS))
        it = Item("Stop" if self._all >= 0 else "Play all", ACTION,
                  action=lambda a: self.toggle_all())
        it.sub = "Any key stops" if self._all >= 0 else "Each sound in turn, by name"
        it.play_all = True
        out.append(it)
        order = []
        for g in names.list_rows():
            h = Item(g[0], INFO)
            h.heading = True
            out.append(h)
            for r in g[1]:
                name = r[0]
                it = Item(r[1], ACTION, action=lambda a, n=name: self.play(n))
                it.cue = name
                it.sub = r[2]
                out.append(it)
                order.append(name)
        self.order = order
        return out

    def row_of(self, name):
        for i in range(len(self.items)):
            if getattr(self.items[i], "cue", None) == name:
                return i
        return -1

    def _volume(self, v):
        app = self.app
        app.settings.set("sound_volume", v)
        app._save_settings()
        self.play(self.last if self.last is not None else "sounds_on")

    # ------------------------------------------------------------ playing

    def play(self, name):
        """Play one cue for the rider (a row was selected)."""
        a = self.app.audio
        if a is None:
            return False
        self.last = name
        return a.test(name)

    def toggle_all(self):
        if self._all >= 0:
            self.stop_all()
            return
        a = self.app.audio
        if a is None or self.app.hal.audio is None or not self.order:
            return
        self._all = 0
        self._gap_t = None
        self.keep_open = True
        self._play_at(0)

    def _play_at(self, k):
        name = self.order[k]
        self.play(name)
        i = self.row_of(name)
        if i >= 0:
            self.sel = i
            self._scroll_to_sel()
        self.full = True

    def stop_all(self):
        """End Play all and the cue it plays; the selection goes back to its row."""
        if self._all < 0:
            return
        self._all = -1
        self._gap_t = None
        self.keep_open = False
        a = self.app.audio
        if a is not None:
            a.stop_test()
        self.build()
        for i in range(len(self.items)):
            if getattr(self.items[i], "play_all", False):
                self.sel = i
        self._scroll_to_sel()
        self.full = True

    def tick(self, now):
        a = self.app.audio
        cur = a.testing() if a is not None else None
        if cur != self._shown:
            self._shown = cur
            self.full = True       # the playing mark moves
        if self._all < 0:
            return
        if cur is not None:
            self._gap_t = None
            return
        if self._gap_t is None:
            self._gap_t = now
            return
        if compat.ticks_diff(now, self._gap_t) < GAP_MS:
            return
        self._gap_t = None
        k = self._all + 1
        if k >= len(self.order):
            self.stop_all()
            return
        self._all = k
        self._play_at(k)

    def leave(self):
        self._all = -1
        self.keep_open = False
        a = self.app.audio
        if a is not None:
            a.stop_test()

    # ------------------------------------------------------------ input

    def event(self, ev):
        if self._all >= 0:
            # any key or touch ends Play all (and does nothing else)
            t = ev[0]
            if t == I.EV_KEY and ev[2] != I.CLICK and ev[2] != I.HOLD:
                return True
            self.stop_all()
            return True
        return ListMenu.event(self, ev)

    def drag(self, ev):
        if self._all >= 0 and ev[1] == I.DRAG_START:
            self.stop_all()            # the stroke stops Play all and does nothing else
            self._swallow = True
            return True
        if self._swallow:
            if ev[1] == I.DRAG_END:
                self._swallow = False
            return True
        return ListMenu.drag(self, ev)

    # ------------------------------------------------------------ drawing

    def draw_row(self, surf, i, y):
        it = self.items[i]
        sub = getattr(it, "sub", None)
        app = self.app
        th = app.theme
        f = app.fonts
        if getattr(it, "heading", False):
            surf.fill_rect(0, y, SCREEN_W - 5, ROW_H, th.bg)
            hf, h, _ = f.fit("cap", it.label.upper(), SCREEN_W - 32)
            surf.text(hf, h, 16, y + ROW_H - f.cap.height - 8 + f.cap.ascent - hf.ascent, th.muted)
            return
        if sub is None:
            ListMenu.draw_row(self, surf, i, y)
            return
        selected = i == self.sel and it.selectable()
        bg = th.accent if selected else th.bg
        fg = th.accent_fg if selected else th.fg
        mc = th.accent_fg if selected else th.muted
        surf.fill_rect(0, y, SCREEN_W - 5, ROW_H, bg)
        if not selected:
            surf.hline(14, y + ROW_H - 1, SCREEN_W - 28, th.divider)
        right = SCREEN_W - 16
        # the marks sit on the name's line; the line under it is the
        # description's, across the whole row
        cy = y + ROW_H // 2 if not sub else y - 1 + f.body.height // 2
        name = getattr(it, "cue", None)
        tag = None
        tc = mc
        if name is not None:
            if name == self._shown:
                tc = th.accent_fg if selected else th.ok
                draw.speaker(surf, right - 18, cy - 9, 18, tc)
                tag = "Playing"
            else:
                draw.play(surf, right - 14, cy - 8, 16, mc)
                if self._cat_off(name):
                    tag = "Off"
            right -= 28
        elif getattr(it, "play_all", False):
            if self._all >= 0:
                surf.fill_rect(right - 15, cy - 7, 14, 14, mc)       # stop square
            else:
                draw.play(surf, right - 14, cy - 8, 16, mc)
            right -= 28
        if tag is not None:
            tf = f.small
            tw = tf.measure(tag)
            surf.text(tf, tag, right - tw, cy - tf.height // 2, tc)
            right -= tw + 8
        lf, t, _ = f.fit("body", it.label, right - 16)
        if not sub:
            surf.text(lf, t, 16, cy - lf.height // 2, fg)
            return
        surf.text(lf, t, 16, y - 1 + f.body.ascent - lf.ascent, fg)
        sf, t, _ = f.fit("small", sub, SCREEN_W - 32)
        surf.text(sf, t, 16, y + 29 + f.small.ascent - sf.ascent, mc)

    def _cat_off(self, name):
        """True when the cue's category switch is off (it would not sound
        on a ride)."""
        key = C.category_key(C.CUES[name][0])
        if key is None:
            return False
        return not self.app.settings.get(key)
