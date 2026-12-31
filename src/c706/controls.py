# SPDX-License-Identifier: GPL-3.0-or-later
"""Remote buttons -> app actions (SRAM AXS buttons, ANT+ remotes, BLE remotes).

Producers (radio decoders, any task) report button events; the UI task turns
them into actions. Nothing here draws.

    rc = RemoteControls(root, clock, sink)     sink(ev) queues an input event
    rc.press(button_id, press, label=None)     a classified press: SINGLE / DOUBLE / LONG
    rc.tap(button_id, label=None)              a press with no edges: single or double by timing
    rc.edge(button_id, down, label=None)       raw down / up edges: single, double or long
    rc.tick(now_ms)                            resolves pending taps (UI frame)
    rc.handle(app, ev)                         (EV_REMOTE, button_id, press) from the queue
    rc.action_for(button_id, press) -> action id
    rc.set_action(button_id, press, action)    persists <root>/c706/config/controls.json

Actions (ACTIONS): the ones with a key equivalent (KEY_ACTIONS) are fed to
the app as that key event, so a remote button does exactly what the key does
on the current screen (next page on a ride page, next item in a menu, zoom
in during map zoom mode). The others call the app directly.

Button ids are strings made by the decoders from their protocol tables, e.g.
"axs:1:2" (see c706.devices.axs); the label is what the menus show. A button
that has no mapping of its own uses the "*" entry, so buttons nobody has
assigned yet still change pages.

controls.json:
    {"version": 1,
     "buttons": {"*": {"single": "next_page", "double": "prev_page", "long": "none"},
                 "axs:1:2": {"single": "prev_page"}},
     "labels": {"axs:1:2": "Left shifter, button 2"},
     "double_ms": 400, "long_ms": 700}
"""

import json

from c706 import compat
from c706 import input as I
from c706.compat import ticks_diff

EV_REMOTE = 20            # (EV_REMOTE, button_id, press): a remote button event in app.events

SINGLE = "single"
DOUBLE = "double"
LONG = "long"
PRESSES = (SINGLE, DOUBLE, LONG)
PRESS_LABELS = {SINGLE: "Single press", DOUBLE: "Double press", LONG: "Long press"}

DEFAULT_KEY = "*"
DOUBLE_MS = 400           # second tap within this -> double
LONG_MS = 700             # held this long -> long press
MAX_PAGES = 12
MAX_BUTTONS = 24
LOG_LEN = 12

# action id -> label, in menu order
ACTIONS = [
    ("none", "Nothing"),
    ("next_page", "Next page"),
    ("prev_page", "Previous page"),
    ("lap", "Lap"),
    ("start_pause", "Start / pause"),
    ("page_menu", "Page menu"),
    ("select", "Select (key C)"),
    ("back", "Back (key A)"),
    ("dismiss", "Dismiss popup"),
    ("zoom_in", "Map zoom in"),
    ("zoom_out", "Map zoom out"),
    ("backlight", "Backlight on / off"),
    ("sounds", "Sounds on / off"),
    ("music_play_pause", "Music play / pause"),
    ("music_next", "Music next track"),
    ("music_prev", "Music previous track"),
]
for _i in range(1, MAX_PAGES + 1):
    ACTIONS.append(("page_%d" % _i, "Page %d" % _i))

# actions that are exactly a key event
KEY_ACTIONS = {
    "next_page": (I.KEY_D, I.CLICK),
    "prev_page": (I.KEY_E, I.CLICK),
    "lap": (I.KEY_A, I.CLICK),
    "back": (I.KEY_A, I.CLICK),
    "start_pause": (I.KEY_C, I.CLICK),
    "select": (I.KEY_C, I.CLICK),
    "page_menu": (I.KEY_B, I.CLICK),
}

MEDIA_ACTIONS = {"music_play_pause": "play_pause", "music_next": "next", "music_prev": "prev"}

# The owner changes pages with the extra AXS buttons: every button pages
# forward by default, a double press pages back.
DEFAULT_MAP = {SINGLE: "next_page", DOUBLE: "prev_page", LONG: "none"}
# SRAM AXS "ANT+ Function 1" is usually the left button, "Function 2" the
# right one (Wahoo's and COROS's setup guides): left pages back, right forward.
DEFAULT_BUTTONS = {
    "axs:f1": ({SINGLE: "prev_page", DOUBLE: "page_1", LONG: "none"}, "Function 1"),
    "axs:f2": ({SINGLE: "next_page", DOUBLE: "page_1", LONG: "none"}, "Function 2"),
}


def action_ids():
    return [a[0] for a in ACTIONS]


def action_label(aid):
    for a in ACTIONS:
        if a[0] == aid:
            return a[1]
    return aid


def controls_path(root):
    return compat.join(root, "c706/config/controls.json")


class RemoteControls:
    def __init__(self, root=None, clock=None, sink=None, log=None):
        self.root = root
        self.clock = clock
        self.sink = sink          # sink(ev): app.events.put
        self.log = log
        self.buttons = {DEFAULT_KEY: dict(DEFAULT_MAP)}
        self.labels = {}
        self.double_ms = DOUBLE_MS
        self.long_ms = LONG_MS
        self.learn = None         # callable(button_id, press) while the learn screen is open
        self.recent = []          # [(ticks, button_id, press)], newest last
        self.counts = {}          # button_id -> presses seen since boot
        self.pending = 0          # taps / holds waiting for tick()
        self._tap = {}            # button_id -> [first tap ticks, taps]
        self._down = {}           # button_id -> [down ticks, long sent]
        self.performed = 0
        self.dropped = 0
        for bid in DEFAULT_BUTTONS:
            self.buttons[bid] = dict(DEFAULT_BUTTONS[bid][0])
            self.labels[bid] = DEFAULT_BUTTONS[bid][1]
        if root is not None:
            self.load()

    # ------------------------------------------------------------ helpers

    def ticks(self):
        if self.clock is not None:
            return self.clock.ticks_ms()
        return compat.ticks_ms()

    def _log(self, msg):
        if self.log is not None:
            self.log("controls: " + msg)

    def label(self, bid):
        if bid == DEFAULT_KEY:
            return "Other buttons"
        return self.labels.get(bid, bid)

    def known(self):
        """Button ids the menu lists: assigned or seen, then the default."""
        out = []
        for b in self.labels:
            if b != DEFAULT_KEY and b not in out:
                out.append(b)
        for b in self.buttons:
            if b != DEFAULT_KEY and b not in out:
                out.append(b)
        out.sort()
        out.append(DEFAULT_KEY)
        return out

    def action_for(self, bid, press):
        m = self.buttons.get(bid)
        if m is not None and press in m:
            return m[press]
        d = self.buttons.get(DEFAULT_KEY) or DEFAULT_MAP
        return d.get(press, "none")

    def set_action(self, bid, press, action):
        if press not in PRESSES or action not in action_ids():
            return False
        m = self.buttons.get(bid)
        if m is None:
            if len(self.buttons) >= MAX_BUTTONS:
                return False
            m = {}
            self.buttons[bid] = m
        m[press] = action
        self.save()
        return True

    def reset(self, bid):
        """Forget a button's own mapping (it falls back to the default)."""
        if bid == DEFAULT_KEY:
            self.buttons[DEFAULT_KEY] = dict(DEFAULT_MAP)
        elif bid in DEFAULT_BUTTONS:
            self.buttons[bid] = dict(DEFAULT_BUTTONS[bid][0])
        elif bid in self.buttons:
            del self.buttons[bid]
        self.save()

    def _wants_double(self, bid):
        return self.action_for(bid, DOUBLE) != "none"

    # ------------------------------------------------------------ producers

    def _remember(self, bid, label):
        if label and self.labels.get(bid) != label and len(self.labels) < MAX_BUTTONS:
            self.labels[bid] = label

    def press(self, bid, press, label=None):
        """A classified press from a decoder."""
        if press not in PRESSES:
            return
        self._remember(bid, label)
        now = self.ticks()
        self.counts[bid] = self.counts.get(bid, 0) + 1
        self.recent.append((now, bid, press))
        if len(self.recent) > LOG_LEN:
            self.recent.pop(0)
        if self.sink is not None:
            self.sink((EV_REMOTE, bid, press))
        else:
            self.dropped += 1

    def tap(self, bid, label=None):
        """A press without edges: single, or double when a second one follows quickly."""
        self._remember(bid, label)
        now = self.ticks()
        t = self._tap.get(bid)
        if t is not None and ticks_diff(now, t[0]) <= self.double_ms:
            del self._tap[bid]
            self.pending = len(self._tap) + len(self._down)
            self.press(bid, DOUBLE)
            return
        if not self._wants_double(bid) and self.learn is None:
            self.press(bid, SINGLE)
            return
        self._tap[bid] = [now, 1]
        self.pending = len(self._tap) + len(self._down)

    def edge(self, bid, down, label=None):
        """Raw button edges: down, then up (long press when held LONG_MS)."""
        self._remember(bid, label)
        now = self.ticks()
        if down:
            if bid not in self._down:
                self._down[bid] = [now, False]
            self.pending = len(self._tap) + len(self._down)
            return
        d = self._down.pop(bid, None)
        self.pending = len(self._tap) + len(self._down)
        if d is None:
            return
        if d[1] or ticks_diff(now, d[0]) >= self.long_ms:
            if not d[1]:
                self.press(bid, LONG)
            return
        self.tap(bid)

    def tick(self, now=None):
        """Fire taps whose double-press window closed and long presses still held."""
        if not self.pending:
            return
        if now is None:
            now = self.ticks()
        for bid in list(self._tap):
            t = self._tap[bid]
            if ticks_diff(now, t[0]) > self.double_ms:
                del self._tap[bid]
                self.press(bid, SINGLE)
        for bid in self._down:
            d = self._down[bid]
            if not d[1] and ticks_diff(now, d[0]) >= self.long_ms:
                d[1] = True
                self.press(bid, LONG)
        self.pending = len(self._tap) + len(self._down)

    # ------------------------------------------------------------ UI task

    def handle(self, app, ev):
        """An (EV_REMOTE, button_id, press) event taken from the input queue."""
        bid = ev[1]
        press = ev[2]
        if self.learn is not None:
            self.learn(bid, press)
            return None
        act = self.action_for(bid, press)
        self.perform(app, act)
        return act

    def perform(self, app, act):
        if act is None or act == "none":
            return False
        self.performed += 1
        k = KEY_ACTIONS.get(act)
        if k is not None:
            # through the app's own input path: popups, menus, backlight wake
            app.handle((I.EV_KEY, k[0], k[1]))
            return True
        if act == "backlight":
            app.toggle_backlight()
            return True
        _wake(app)
        if act == "sounds":
            # the quick switch (decision 261229-084205-54): banner "Sounds on" / "off"
            app.toggle_sounds()
            return True
        if act == "dismiss":
            if app.banner is not None:
                app.close_popup(app.banner)
            elif app.popup is not None:
                app.close_popup(app.popup)
            return True
        if act in MEDIA_ACTIONS:
            # send to the phone and show brief feedback (c706.ui.nowplaying)
            from c706.ui.nowplaying import media_key
            media_key(app, MEDIA_ACTIONS[act])
            return True
        if act == "zoom_in" or act == "zoom_out":
            if app.stack or app.popup is not None:
                return False
            pg = app.page
            if pg is None or not hasattr(pg, "set_zoom"):
                return False
            pg.set_zoom(pg.zoom + (1 if act == "zoom_in" else -1))
            return True
        if act.startswith("page_"):
            try:
                n = int(act[5:])
            except ValueError:
                return False
            if n < 1 or n > len(app.pages):
                return False
            if app.popup is not None:
                return False
            app.close_menus()
            app.set_page(n - 1)
            return True
        return False

    # ------------------------------------------------------------ persistence

    def load(self):
        text = compat.read_text(controls_path(self.root))
        if text is None:
            return False
        try:
            doc = json.loads(text)
        except ValueError:
            return False
        if not isinstance(doc, dict):
            return False
        ids = action_ids()
        btns = doc.get("buttons")
        if isinstance(btns, dict):
            for bid in btns:
                m = btns[bid]
                if not isinstance(bid, str) or not isinstance(m, dict):
                    continue
                clean = {}
                for p in PRESSES:
                    a = m.get(p)
                    if isinstance(a, str) and a in ids:
                        clean[p] = a
                if bid == DEFAULT_KEY:
                    d = dict(DEFAULT_MAP)
                    for p in clean:
                        d[p] = clean[p]
                    self.buttons[DEFAULT_KEY] = d
                elif bid in self.buttons:
                    for p in clean:
                        self.buttons[bid][p] = clean[p]
                elif clean and len(self.buttons) < MAX_BUTTONS:
                    self.buttons[bid] = clean
        labels = doc.get("labels")
        if isinstance(labels, dict):
            for bid in labels:
                v = labels[bid]
                if isinstance(bid, str) and isinstance(v, str) and len(self.labels) < MAX_BUTTONS:
                    self.labels[bid] = v[:40]
        v = doc.get("double_ms")
        if isinstance(v, int) and 150 <= v <= 1000:
            self.double_ms = v
        v = doc.get("long_ms")
        if isinstance(v, int) and 300 <= v <= 3000:
            self.long_ms = v
        return True

    def save(self):
        if self.root is None:
            return False
        doc = {"version": 1, "buttons": self.buttons, "labels": self.labels,
               "double_ms": self.double_ms, "long_ms": self.long_ms}
        try:
            compat.makedirs(compat.join(self.root, "c706/config"))
            compat.atomic_write(controls_path(self.root), json.dumps(doc))
        except OSError:
            self._log("cannot write controls.json")
            return False
        return True


    # ------------------------------------------------------------ radios

    def ant_event(self, sensor, kind, data):
        """AntManager event handler (nRF task): AXS buttons, warnings, calibration."""
        if kind == "button":
            from c706.devices import axs
            fs, press = data
            self.press(axs.button_id(fs), press, axs.button_label(fs))
        elif kind == "battery_low":
            self.note("Low battery", "%s: %s" % (data[1], data[2]), "sensor_battery")
        elif kind == "calibration":
            ok, off, _ = data
            if ok:
                self.note("Power meter zeroed", "Offset %s" % ("--" if off is None else "%d" % off))
            else:
                self.note("Power meter zero failed",
                          "" if off is None else "Offset %d" % off)

    def note(self, title, text="", sound=None):
        if self.sink is not None:
            if sound is None:
                self.sink((EV_NOTE, title, text))
            else:
                self.sink((EV_NOTE, title, text, sound))


# (EV_NOTE, title, text[, sound cue]): a banner from a producer, shown by the UI task
EV_NOTE = 21


def handle_event(app, ev):
    """App input path: remote button and note events (True when handled)."""
    rc = getattr(app, "controls", None)
    if ev[0] == EV_NOTE:
        app.notify(ev[1], ev[2])
        if len(ev) > 3:
            app.sound(ev[3])
        return True
    if ev[0] == EV_REMOTE:
        if rc is not None:
            rc.handle(app, ev)
        return True
    return False


def _wake(app):
    if not app.backlight_on:
        app.backlight_on = True
        app.apply_backlight()


# ---- raw page capture (for completing the protocol tables from a real bike) ----

CAPTURE_TYPES = (34, 11, 16)
CAPTURE_MAX_BYTES = 4 * 1024 * 1024


def capture_dir(root):
    return compat.join(root, "c706/logs")


class Capture:
    """Writes ANT+ pages of the shifting / power channels to
    <root>/c706/logs/ant-capture-NNN.txt: one line per page whose bytes
    differ from the last page with the same number on that channel,
    "<ms since start> <device type> <8 bytes hex> <repeats of the previous>".
    Lines are written once a second; the file stops at CAPTURE_MAX_BYTES."""

    def __init__(self, root, clock, types=CAPTURE_TYPES):
        self.root = root
        self.clock = clock
        self.types = types
        self.path = None
        self.lines = []
        self.bytes = 0
        self.pages = 0
        self.written = 0
        self._last = {}           # (type, page number) -> [bytes, repeats]
        self._t0 = None
        self._flush_t = None
        self.marks = 0

    def start(self):
        d = capture_dir(self.root)
        compat.makedirs(d)
        n = 0
        while n < 1000:
            p = compat.join(d, "ant-capture-%03d.txt" % n)
            if not compat.exists(p):
                break
            n += 1
        self.path = compat.join(d, "ant-capture-%03d.txt" % n)
        self._t0 = self.clock.ticks_ms()
        self._flush_t = self._t0
        self.lines.append("# c706 ANT+ capture: ms type page-bytes repeats-of-previous\n")
        self.flush()
        return self.path

    def mark(self, text):
        """A line from the user (the learn screen writes the button they pressed)."""
        self.marks += 1
        self.lines.append("# %d mark %s\n" % (ticks_diff(self.clock.ticks_ms(), self._t0), text))

    def tap(self, dev_type, p, now):
        if dev_type not in self.types or self.path is None:
            return
        self.pages += 1
        key = (dev_type, p[0])
        e = self._last.get(key)
        b = bytes(p)
        if e is not None and e[0] == b:
            e[1] += 1
        else:
            rep = e[1] if e is not None else 0
            self._last[key] = [b, 0]
            self.lines.append("%d %d %s %d\n" % (ticks_diff(now, self._t0), dev_type,
                                                 " ".join("%02x" % x for x in b), rep))
        if ticks_diff(now, self._flush_t) >= 1000:
            self._flush_t = now
            self.flush()

    def flush(self):
        if not self.lines or self.path is None:
            return
        text = "".join(self.lines)
        self.lines = []
        if self.bytes + len(text) > CAPTURE_MAX_BYTES:
            return
        try:
            with open(self.path, "a") as f:
                f.write(text)
        except OSError:
            return
        self.bytes += len(text)
        self.written += 1

    def stop(self):
        self.flush()
        self.path = None
