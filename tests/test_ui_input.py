# SPDX-License-Identifier: GPL-3.0-or-later
"""Key and touch input model (c706.input)."""

import test_ui_helpers  # noqa: F401  (paths)
from c706 import input as I


def test_keys_click_hold_repeat_release():
    k = I.Keys()
    assert k.feed(2, I.RAW_CLICK) == (I.EV_KEY, 2, I.CLICK)
    assert k.feed(0, I.RAW_LONG) == (I.EV_KEY, 0, I.HOLD)
    assert k.feed(0, I.RAW_LONG) == (I.EV_KEY, 0, I.REPEAT)
    assert k.feed(0, I.RAW_LONG) == (I.EV_KEY, 0, I.REPEAT)
    assert k.feed(0, I.RAW_LONG_RELEASE) == (I.EV_KEY, 0, I.HOLD_END)
    # a new hold starts with HOLD again
    assert k.feed(0, I.RAW_LONG) == (I.EV_KEY, 0, I.HOLD)


def test_keys_independent_and_bad_input():
    k = I.Keys()
    assert k.feed(3, I.RAW_LONG)[2] == I.HOLD
    assert k.feed(4, I.RAW_LONG)[2] == I.HOLD
    assert k.feed(5, I.RAW_CLICK) is None
    assert k.feed(1, 9) is None


def run(tt, pts, t0=0, dt=33):
    out = []
    t = t0
    for p in pts:
        ev = tt.poll(p, t)
        if ev is not None:
            out.append(ev)
        t += dt
    return out


def test_tap():
    assert run(I.TouchTracker(), [(100, 200), (102, 201), None]) == [(I.EV_TAP, 100, 200)]


def test_long_tap_fires_once_while_held():
    pts = [(50, 60)] * 30 + [None]
    assert run(I.TouchTracker(), pts) == [(I.EV_LONG_TAP, 50, 60)]


def test_swipes():
    left = [(250, 200), (200, 202), (150, 205), (100, 205), None]
    assert run(I.TouchTracker(), left) == [(I.EV_SWIPE, I.SWIPE_LEFT, 0)]
    right = [(50, 200), (120, 200), (200, 210), None]
    assert run(I.TouchTracker(), right) == [(I.EV_SWIPE, I.SWIPE_RIGHT, 0)]
    up = [(160, 400), (160, 330), (165, 250), None]
    assert run(I.TouchTracker(), up) == [(I.EV_SWIPE, I.SWIPE_UP, 0)]
    down = [(160, 100), (160, 180), None]
    assert run(I.TouchTracker(), down) == [(I.EV_SWIPE, I.SWIPE_DOWN, 0)]


def test_slow_drag_and_small_move_are_ignored():
    slow = [(250, 200)] + [(250 - 4 * i, 200) for i in range(1, 40)] + [None]
    assert run(I.TouchTracker(), slow) == []
    small = [(100, 100), (120, 100), None]   # moved, but under SWIPE_MIN
    assert run(I.TouchTracker(), small) == []


def test_ticks_wrap():
    tt = I.TouchTracker()
    t0 = (1 << 30) - 100
    assert tt.poll((10, 10), t0) is None
    ev = tt.poll((10, 10), 600)    # wrapped: 700 ms later
    assert ev == (I.EV_LONG_TAP, 10, 10)


def test_queue_bounded():
    q = I.EventQueue(cap=3)
    for i in range(5):
        q.put((I.EV_KEY, i, I.CLICK))
    q.put(None)
    assert len(q) == 3
    assert q.get()[1] == 2
    assert q.get()[1] == 3
    assert q.get()[1] == 4
    assert q.get() is None


def test_release_without_hold_is_a_click():
    # stock N74 1.156 can send 5 alone for a press just under the hold time
    # (companion spec section 5): the press must not be lost
    from c706 import input as I
    k = I.Keys()
    assert k.feed(2, I.RAW_LONG_RELEASE) == (I.EV_KEY, 2, I.CLICK)
    assert k.feed(2, I.RAW_LONG) == (I.EV_KEY, 2, I.HOLD)
    assert k.feed(2, I.RAW_LONG_RELEASE) == (I.EV_KEY, 2, I.HOLD_END)
