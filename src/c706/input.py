# SPDX-License-Identifier: GPL-3.0-or-later
"""Input model: the five keys and touch gestures, turned into UI events.

Keys arrive from the nRF as `(idx, evt)` (idx 0..4 = keys A..E; evt 1 click on
release, 4 long press first after ~1.25 s then every ~250 ms while held, 5
release after a long press, which stock N74 1.156 can also send for a press
just under the hold time, with no 4 before it; companion spec section 5,
unverified on hardware). A double click (nRF event 2) reaches this module as
two clicks (NrfLink's non-raw key handlers); there is no double-click action.
`Keys.feed()` turns them into key events with one of the actions CLICK, HOLD
(first long-press event), REPEAT (each later one) and HOLD_END (release after
a long press). A 5 without a 4 before it was a press the nRF did not count as
a click but that never reached the hold time: it becomes a CLICK, so the
press is not lost.

Touch is polled (`hal.touch.read()` -> None or (x, y), ~30 Hz);
`TouchTracker.poll()` turns contact samples into TAP, LONG_TAP and SWIPE
events. With `TouchTracker(drags=True)` (the app's tracker) a stroke that
leaves the tap slop is reported as it happens instead: DRAG_START once,
DRAG_MOVE for each sample that moved, DRAG_END on release. The release
carries what the stroke would have been without drags (`Drag.swipe`, a
SWIPE_* direction or 0), and the app turns a DRAG_END that no screen claimed
back into that SWIPE, so screens that know nothing of drags see exactly the
old events (decision 261228-235951-45).

Events are small tuples `(type, a, b)`:
  (EV_KEY, key, action)        key KEY_A..KEY_E, action CLICK/HOLD/REPEAT/HOLD_END
  (EV_TAP, x, y)               short touch without movement
  (EV_LONG_TAP, x, y)          touch held still for LONG_TAP_MS
  (EV_SWIPE, direction, 0)     SWIPE_LEFT/RIGHT/UP/DOWN (direction of finger travel)
  (EV_DRAG, phase, drag)       DRAG_START/MOVE/END; drag is the stroke's Drag object

A Drag is created once per stroke and owns its three event tuples, so a drag
allocates nothing per sample; the queue keeps at most one pending DRAG_MOVE of
a stroke (receivers read the latest position from the Drag).

Key roles are decided by the screen that receives the event; the defaults are
described in docs/design/ui.md ("Key map").
"""

KEY_A = 0
KEY_B = 1
KEY_C = 2
KEY_D = 3
KEY_E = 4
KEY_NAMES = ("A", "B", "C", "D", "E")

# raw nRF key event codes
RAW_CLICK = 1
RAW_LONG = 4
RAW_LONG_RELEASE = 5

# key actions
CLICK = 1
HOLD = 2
REPEAT = 3
HOLD_END = 4

# event types
EV_KEY = 1
EV_TAP = 2
EV_LONG_TAP = 3
EV_SWIPE = 4
EV_DRAG = 5

DRAG_START = 1
DRAG_MOVE = 2
DRAG_END = 3

SWIPE_LEFT = 1
SWIPE_RIGHT = 2
SWIPE_UP = 3
SWIPE_DOWN = 4

# touch thresholds (pixels, milliseconds)
TAP_SLOP = 14          # movement still counted as a tap / long tap
SWIPE_MIN = 45         # minimum travel along the dominant axis
SWIPE_MAX_MS = 900     # slower strokes are not swipes
LONG_TAP_MS = 650
VEL_IDLE_MS = 100      # a stroke held still this long before release has no velocity


class Keys:
    """Turns raw nRF key events into key events (stateless apart from hold tracking)."""

    def __init__(self):
        self._long = bytearray(5)   # long-press events seen in the current hold

    def feed(self, idx, evt):
        if idx < 0 or idx > 4:
            return None
        if evt == RAW_CLICK:
            self._long[idx] = 0
            return (EV_KEY, idx, CLICK)
        if evt == RAW_LONG:
            n = self._long[idx]
            if n < 255:
                self._long[idx] = n + 1
            return (EV_KEY, idx, HOLD if n == 0 else REPEAT)
        if evt == RAW_LONG_RELEASE:
            n = self._long[idx]
            self._long[idx] = 0
            return (EV_KEY, idx, HOLD_END if n else CLICK)
        return None


class Drag:
    """One stroke that left the tap slop.

    x0, y0   where the finger touched down
    xs, ys   where the drag was recognised (first sample beyond TAP_SLOP)
    x, y     the latest sample; dx, dy = x - xs, y - ys (follow the finger
             from here, so the content does not jump by the slop)
    vx, vy   velocity in px/s, smoothed over the last samples; 0 when the
             finger rested VEL_IDLE_MS before release
    ms       duration from touch-down (set on each sample and at release)
    swipe    at DRAG_END: SWIPE_* the stroke counts as without drags, or 0
    """

    def __init__(self, x0, y0, t0, x, y, t):
        self.x0 = x0
        self.y0 = y0
        self.t0 = t0
        self.xs = x
        self.ys = y
        self.x = x
        self.y = y
        self.dx = 0
        self.dy = 0
        self.vx = 0
        self.vy = 0
        self.t = t
        self.ms = _diff(t, t0)
        self.swipe = 0
        self.ev_start = (EV_DRAG, DRAG_START, self)
        self.ev_move = (EV_DRAG, DRAG_MOVE, self)
        self.ev_end = (EV_DRAG, DRAG_END, self)

    def move(self, x, y, t):
        dt = _diff(t, self.t)
        if dt > 0:
            # px/s, half old and half new (integers: no float objects per sample)
            self.vx = (self.vx + (x - self.x) * 1000 // dt) // 2
            self.vy = (self.vy + (y - self.y) * 1000 // dt) // 2
        self.x = x
        self.y = y
        self.dx = x - self.xs
        self.dy = y - self.ys
        self.t = t
        self.ms = _diff(t, self.t0)


class TouchTracker:
    """Gesture recognition from polled touch points.

    poll(pt, now_ms) is called at the touch poll rate with the current contact
    (None when nothing touches) and returns an event tuple or None. With
    drags=True, strokes beyond the tap slop come as EV_DRAG events (module
    docstring); without, as one SWIPE (or nothing) on release.
    """

    def __init__(self, drags=False):
        self.drags = drags
        self.down = False
        self.x0 = 0
        self.y0 = 0
        self.x = 0
        self.y = 0
        self.t0 = 0
        self.moved = False
        self.long_sent = False
        self.drag = None

    def poll(self, pt, now_ms):
        if pt is not None:
            x = pt[0]
            y = pt[1]
            if not self.down:
                self.down = True
                self.x0 = self.x = x
                self.y0 = self.y = y
                self.t0 = now_ms
                self.moved = False
                self.long_sent = False
                self.drag = None
                return None
            same = x == self.x and y == self.y
            self.x = x
            self.y = y
            if abs(x - self.x0) > TAP_SLOP or abs(y - self.y0) > TAP_SLOP:
                self.moved = True
            if not self.moved and not self.long_sent and _diff(now_ms, self.t0) >= LONG_TAP_MS:
                self.long_sent = True
                return (EV_LONG_TAP, self.x0, self.y0)
            if self.drags and self.moved and not self.long_sent:
                d = self.drag
                if d is None:
                    d = self.drag = Drag(self.x0, self.y0, self.t0, x, y, now_ms)
                    return d.ev_start
                if same:
                    d.ms = _diff(now_ms, self.t0)
                    return None
                d.move(x, y, now_ms)
                return d.ev_move
            return None
        if not self.down:
            return None
        self.down = False
        if self.long_sent:
            return None
        sw = self._swipe(now_ms)
        d = self.drag
        if d is not None:
            self.drag = None
            if _diff(now_ms, d.t) >= VEL_IDLE_MS:
                d.vx = 0
                d.vy = 0
            d.ms = _diff(now_ms, self.t0)
            d.swipe = sw
            return d.ev_end
        if not self.moved:
            return (EV_TAP, self.x0, self.y0)
        if sw:
            return (EV_SWIPE, sw, 0)
        return None

    def _swipe(self, now_ms):
        """SWIPE_* of the stroke just released, 0 when it is none."""
        if not self.moved or _diff(now_ms, self.t0) > SWIPE_MAX_MS:
            return 0
        dx = self.x - self.x0
        dy = self.y - self.y0
        adx = abs(dx)
        ady = abs(dy)
        if adx >= ady and adx >= SWIPE_MIN:
            return SWIPE_LEFT if dx < 0 else SWIPE_RIGHT
        if ady > adx and ady >= SWIPE_MIN:
            return SWIPE_UP if dy < 0 else SWIPE_DOWN
        return 0


def _diff(a, b):
    # ticks are monotonic ms counters; the 30-bit wrap of MicroPython ticks_ms
    # is handled by c706.compat.ticks_diff where it matters, here short spans only
    d = a - b
    if d < -0x20000000:
        d += 0x40000000
    return d


class EventQueue:
    """Bounded FIFO of input events (drops the oldest when full)."""

    def __init__(self, cap=16):
        self._q = []
        self._cap = cap

    def put(self, ev):
        if ev is None:
            return
        q = self._q
        if q and q[-1] is ev:
            return      # a DRAG_MOVE already waiting: it reads the latest position
        if len(self._q) >= self._cap:
            self._q.pop(0)
        self._q.append(ev)

    def get(self):
        if self._q:
            return self._q.pop(0)
        return None

    def __len__(self):
        return len(self._q)
