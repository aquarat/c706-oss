# SPDX-License-Identifier: GPL-3.0-or-later
"""Cost of a drag frame against a full redraw: list menus and the map.

    build/mpunix/micropython -X heapsize=16M tools/drag_bench.py [PACK]
    .venv/bin/python tools/drag_bench.py [PACK]

Runs the real App with a fake display (flush counts pixels, sends nothing)
under the MicroPython unix port (built-in gfx and c7map) or CPython (host
twins). PACK defaults to tests/data/maps/oakham.c7m. Prints one line per
case: the median time of App.frame() in microseconds, the most bytes one
frame allocated on the MicroPython heap (collector off; 0 under CPython),
leaving out the 4 Hz field-poll frames (status bar and alerts allocate
there, drag or not), and the pixels flushed per frame, then a "RESULT {json}" line (tests/test_ui_drag_mpy.py
reads it). Decision 261228-235951-45 and docs/design/ui.md ("Drag
scrolling") have the numbers and the device estimate.

The last cases are the page hint's (c706.ui.pagehint, decision
261230-131900-139; numbers in ui.md, "Page hint"): map pan frames started
within 2 s of a page change, a page change with and without the hint, and
the frame the hint goes on against a plain poll frame.
"""

import gc
import json
import os
import sys

MPY = sys.implementation.name == "micropython"
if MPY:
    _here = sys.argv[0].rsplit("/", 1)[0] if "/" in sys.argv[0] else "."
    ROOT = _here + "/.."
else:
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, ROOT + "/sim/hostmods")
sys.path.insert(0, ROOT + "/src")

import time  # noqa: E402

import gfx  # noqa: E402
from c706 import compat  # noqa: E402
from c706 import input as I  # noqa: E402
from c706.app import App  # noqa: E402
from c706.ui import menu as M  # noqa: E402


def us():
    if MPY:
        return time.ticks_us()
    return int(time.perf_counter() * 1000000)


def alloc():
    return gc.mem_alloc() if MPY else 0


class Disp:
    def __init__(self):
        self.surface = gfx.Surface(320, 480)
        self.px = 0

    def flush(self, x, y, w, h):
        self.px += w * h

    def backlight(self, level):
        pass


class Hal:
    board = "test"

    def __init__(self, root):
        self.display = Disp()
        self.touch = None
        self.clock = compat.ManualClock(1767261600, 1000)
        self.storage_root = root
        self.nrf_uart = None
        self.gnss_uart = None

    def power_off_ready(self):
        pass


def mkdirs(p):
    acc = ""
    for part in p.split("/"):
        if not part:
            acc = "/"
            continue
        acc = acc + part if acc.endswith("/") or not acc else acc + "/" + part
        try:
            os.mkdir(acc)
        except OSError:
            pass


def copy(src, dst):
    with open(src, "rb") as f:
        data = f.read()
    with open(dst, "wb") as f:
        f.write(data)


def median(xs):
    xs = sorted(xs)
    return xs[len(xs) // 2]


def measure(app, step, n):
    """step(i) before each App.frame(); median us, max bytes (frames between
    polls), flushed px per frame."""
    hal = app.hal
    ts = []
    amax = 0
    px = 0
    for i in range(n):
        step(i)
        app.clock.advance(33)
        gc.collect()
        gc.disable()
        p0 = hal.display.px
        a0 = alloc()
        t0 = us()
        app.frame()
        t1 = us()
        a1 = alloc()
        gc.enable()
        ts.append(t1 - t0)
        if not app.poll_now and a1 - a0 > amax:
            amax = a1 - a0
        px += hal.display.px - p0
    return median(ts), amax, px // n


def feed(app, drag, x, y):
    """One touch sample of the drag, as poll_touch() queues it."""
    drag.move(x, y, app.clock.ticks_ms())
    app.events.put(drag.ev_move)


def main():
    pack = sys.argv[1] if len(sys.argv) > 1 else ROOT + "/tests/data/maps/oakham.c7m"
    root = ROOT + "/build/drag-bench"
    mkdirs(root + "/c706/maps")
    copy(pack, root + "/c706/maps/bench.c7m")
    try:
        os.remove(root + "/config/pages.json")
    except OSError:
        pass
    hal = Hal(root)
    app = App(hal)
    res = {}

    # ---- menu: 30 rows with a value at the right, like the settings menus
    def val(i):
        return lambda: "%d W" % (100 + i)
    items = [M.Item("Setting number %d" % i, M.CHOICE, options=[(0, "x")], get=lambda: 0,
                    value=val(i)) for i in range(30)]
    m = M.ListMenu(app, "Bench", items)
    app.push(m)
    app.frame()
    d = I.Drag(160, 420, app.clock.ticks_ms(), 160, 405, app.clock.ticks_ms())
    app.events.put(d.ev_start)
    app.frame()

    # steady drag: rows already in the ring (back and forth over 3 rows)
    def wiggle(i):
        feed(app, d, 160, 405 - (i % 40) * 4 if (i // 40) % 2 == 0 else 405 - 160 + (i % 40) * 4)
    for i in range(80):            # fill the ring with the rows this touches
        wiggle(i)
        app.clock.advance(33)
        app.frame()
    res["menu_drag"] = measure(app, wiggle, 120)

    # each frame brings a new row in (fast drag through the whole list)
    pos = [405]

    def through(i):
        pos[0] -= 56
        if 405 - pos[0] > 1300:
            pos[0] = 405
            M._RING.reset()
        feed(app, d, 160, pos[0])
    res["menu_drag_new_row"] = measure(app, through, 40)

    # what a drag frame costs when nothing is cached: every visible row drawn
    def nocache(i):
        M._RING.reset()
        feed(app, d, 160, 405 - (i % 2) * 30)
    res["menu_drag_uncached"] = measure(app, nocache, 40)
    app.events.put(d.ev_end)
    app.frame()
    m.animating = False

    # key navigation as before: D moves the selection (two rows redrawn)
    def key_d(i):
        app.events.put((I.EV_KEY, I.KEY_D, I.CLICK))
    res["menu_key_d"] = measure(app, key_d, 40)

    def full(i):
        m.full = True
    res["menu_full"] = measure(app, full, 40)
    app.close_menus()

    # ---- map page (page 3 of the defaults), Oakham
    app.set_page(2)
    tel = app.tel

    def gnss():
        # fresh every frame: channels go stale after a few seconds
        tel.put("lat", 52.660)
        tel.put("lon", -0.735)
        tel.put("speed", 0.0)
        tel.put("heading", 30.0)
    for _ in range(8):
        gnss()
        app.clock.advance(250)
        app.frame()
    pg = app.page
    assert pg.drawn and pg.view is not None

    def raster(i):
        gnss()
        pg.view.invalidate()
        pg._map_dirty = True
    res["map_raster"] = measure(app, raster, 12)

    def reuse(i):
        gnss()
        pg._map_dirty = True
    res["map_reused"] = measure(app, reuse, 20)

    x, y, w, h = pg.map_rect
    d = I.Drag(160, y + h // 2, app.clock.ticks_ms(), 175, y + h // 2,
               app.clock.ticks_ms())
    gnss()
    t0 = us()
    app.events.put(d.ev_start)
    app.frame()
    res["map_begin_pan"] = (us() - t0, 0, 0)
    assert pg._drag is d

    def pan(i):
        feed(app, d, 175 + (i % 30) * 3, y + h // 2 + (i % 30) * 2)
    res["map_pan"] = measure(app, pan, 60)
    assert pg.pan_frames >= 59
    app.events.put(d.ev_end)
    app.frame()

    # ---- the page hint (c706.ui.pagehint, decision 139). A pan that starts
    # within 2 s of a page change ends the hint: its pan frames cost what
    # they cost without it
    for _ in range(8):             # the map back at rest
        gnss()
        app.clock.advance(250)
        app.frame()
    app.set_page(1)
    app.set_page(2)
    for _ in range(3):             # the retained canvas, then the map (no pan before that)
        gnss()
        app.clock.advance(33)
        app.frame()
    assert app.page_hint.drawn
    d = I.Drag(160, y + h // 2, app.clock.ticks_ms(), 175, y + h // 2,
               app.clock.ticks_ms())
    app.events.put(d.ev_start)
    app.frame()
    assert pg._drag is d and not app.page_hint.drawn
    n0 = pg.pan_frames
    res["map_pan_after_change"] = measure(app, pan, 60)
    assert pg.pan_frames - n0 >= 59
    app.events.put(d.ev_end)
    app.frame()

    # a page change between two data pages (a full redraw either way), with
    # the box and without it
    def switch(i):
        gnss()
        app.set_page(i % 2)

    def switch_bare(i):
        switch(i)
        app.page_hint.hide()
    measure(app, switch_bare, 4)   # first visits load fonts and graph buffers
    res["page_change_bare"] = measure(app, switch_bare, 30)
    assert not app.page_hint.drawn
    res["page_change_hint"] = measure(app, switch, 30)
    assert app.page_hint.drawn

    # the frame the box goes on (a poll frame: the cells under it redrawn),
    # against a poll frame of the same page without it
    def gone(i):
        gnss()
        app.set_page(i % 2)
        app.frame()
        app.clock.advance(2000)
    res["hint_goes"] = measure(app, gone, 30)
    assert not app.page_hint.on and not app.page_hint.drawn

    def poll(i):
        gnss()
        app.set_page(i % 2)
        app.page_hint.hide()
        app.frame()
        app.clock.advance(2000)
    res["poll_frame"] = measure(app, poll, 30)

    for k in ("menu_drag", "menu_drag_new_row", "menu_drag_uncached", "menu_key_d",
              "menu_full", "map_raster", "map_reused", "map_begin_pan", "map_pan",
              "map_pan_after_change", "page_change_hint", "page_change_bare", "hint_goes",
              "poll_frame"):
        t, a, px = res[k]
        print("%-20s %8d us %6d B %7d px" % (k, t, a, px))
    out = {}
    for k in res:
        out[k] = list(res[k])
    out["impl"] = sys.implementation.name
    print("RESULT " + json.dumps(out))


main()
