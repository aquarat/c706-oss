# SPDX-License-Identifier: GPL-3.0-or-later
"""Time from a page swipe to the first frame of the map page, and where it goes.

    build/mpunix/micropython -X heapsize=16M tools/map_switch_bench.py [PACK [LAT LON [ZOOM]]]
    .venv/bin/python tools/map_switch_bench.py [PACK [LAT LON [ZOOM]]]

Runs the real App with a fake display (flush counts pixels, sends nothing)
under the MicroPython unix port (built-in gfx and c7map) or CPython (host
twins), on the default pages (page 3 is the map, heading up, labels on).
PACK defaults to tests/data/maps/oakham.c7m with a view in Oakham; give a
country or city pack and a position for realistic numbers (decision
261229-204911-100 used a London pack at Trafalgar Square, z15).

Each case swipes from the page before the map onto the map and times the
App.frame() that handles the swipe (page switch, render, dirty-rectangle
work; the flush is counted in pixels, the device's flush time is 0.1 us per
pixel plus about 1.5 ms), and the frame after it (where the up-to-date map
follows when the first frame showed the retained canvas, "stale"). The map
render inside each is timed separately (MapView.render, with whether the
tile canvas was reused and the label pass). Then one "RESULT {json}" line.

Cases:
  first        the first visit (packs opened, MapView made, cold tiles)
  back_still   back on the map, the rider has not moved
  back_jitter  back after the heading moved 3 degrees (one rotation step)
  back_moved   back after riding on 400 m (beyond the canvas margin)
  back_turned  back after the heading turned 40 degrees (heading up)
  calib        one full labelled 320x452 render at the view (warm), to scale
               against the device's measured render (maps.md, "Performance")
"""

import gc
import json
import math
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
from c706.maps import view as V  # noqa: E402


def us():
    if MPY:
        return time.ticks_us()
    return int(time.perf_counter() * 1000000)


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


# time spent in MapView.render, per call
_R = {"us": 0, "n": 0, "reused": None, "label_us": 0, "labels": 0}
_render = V.MapView.render


def _timed_render(self, *a, **kw):
    t0 = us()
    r = _render(self, *a, **kw)
    _R["us"] += us() - t0
    _R["n"] += 1
    _R["reused"] = self.reused
    _R["label_us"] = 0 if self.reused else self.label_us
    _R["labels"] = self.labels_placed
    return r


V.MapView.render = _timed_render


def main():
    args = sys.argv[1:]
    pack = args[0] if args else ROOT + "/tests/data/maps/oakham.c7m"
    lat = float(args[1]) if len(args) > 2 else 52.6705
    lon = float(args[2]) if len(args) > 2 else -0.7270
    zoom = int(args[3]) if len(args) > 3 else 15
    # one storage root per pack (the app opens every pack in c706/maps)
    name = pack.rsplit("/", 1)[-1]
    root = ROOT + "/build/map-switch-bench/" + name.rsplit(".", 1)[0]
    mkdirs(root + "/c706/maps")
    link = root + "/c706/maps/" + name
    try:
        os.stat(link)
    except OSError:
        if MPY:
            # no symlink in the unix port's os: copy small packs only
            if os.stat(pack)[6] > 64 * 1024 * 1024:
                print("pack over 64 MB: link it first: ln -s PACK %s" % link)
                sys.exit(2)
            with open(pack, "rb") as f:
                data = f.read()
            with open(link, "wb") as f:
                f.write(data)
            data = None
        else:
            os.symlink(os.path.abspath(pack), link)
    try:
        os.remove(root + "/config/pages.json")
    except OSError:
        pass
    hal = Hal(root)
    app = App(hal)
    app.pages_doc["pages"][2]["zoom"] = zoom
    app.build_pages()
    tel = app.tel
    pos = [lat, lon, 30.0, 6.0]

    def gnss():
        tel.put("lat", pos[0])
        tel.put("lon", pos[1])
        tel.put("speed", pos[3])
        tel.put("heading", pos[2])

    def ride(metres):
        # along the heading
        a = pos[2] * math.pi / 180.0
        pos[0] += metres * math.cos(a) / 111320.0
        pos[1] += metres * math.sin(a) / (111320.0 * math.cos(pos[0] * 0.0174533))

    def settle(n=6):
        for _ in range(n):
            gnss()
            app.clock.advance(250)
            app.frame()

    res = {}

    def swipe_onto_map(name, before=None):
        """From page 2 (index 1) to the map by a swipe left; times the frame."""
        if app.page_index != 1:
            app.set_page(1)
            settle(2)
        if before is not None:
            before()
        gnss()
        app.clock.advance(33)
        _R["us"] = 0
        _R["n"] = 0
        _R["reused"] = None
        gc.collect()
        p0 = hal.display.px
        a0 = gc.mem_alloc() if MPY else 0
        d = I.Drag(250, 300, app.clock.ticks_ms(), 235, 300, app.clock.ticks_ms())
        d.move(120, 300, app.clock.ticks_ms() + 90)
        d.swipe = I.SWIPE_LEFT
        app.events.put(d.ev_start)
        app.frame()                 # DRAG_START: nothing claims it on a data page
        app.events.put(d.ev_end)
        t0 = us()
        app.frame()                 # DRAG_END -> swipe -> set_page -> render
        t1 = us()
        a1 = gc.mem_alloc() if MPY else 0
        assert app.page_index == 2, app.page_index
        res[name] = {"frame_us": t1 - t0, "map_us": _R["us"], "reused": _R["reused"],
                     "stale": bool(getattr(app.page, "stale", False)),
                     "label_us": _R["label_us"], "labels": _R["labels"],
                     "px": hal.display.px - p0, "alloc": a1 - a0}
        # the next pass (33 ms later): the up-to-date map when a retained
        # canvas was shown
        _R["us"] = 0
        _R["reused"] = None
        gnss()
        app.clock.advance(33)
        p0 = hal.display.px
        t0 = us()
        app.frame()
        t1 = us()
        res[name]["next_us"] = t1 - t0
        res[name]["next_map_us"] = _R["us"]
        res[name]["next_px"] = hal.display.px - p0
        settle(3)

    # the first visit
    app.set_page(1)
    settle(2)
    swipe_onto_map("first")
    pg = app.page
    assert pg.view is not None, "no map view (pack not found?)"

    swipe_onto_map("back_still")

    def jitter():
        pos[2] = (pos[2] + 3) % 360
    swipe_onto_map("back_jitter", jitter)
    swipe_onto_map("back_moved", lambda: ride(400))

    def turn():
        pos[2] = (pos[2] + 40) % 360
    swipe_onto_map("back_turned", turn)

    # calibration: a full labelled render of a 320x452 map at the view, warm
    v = pg.view
    s = gfx.Surface(320, 452)
    cal = V.MapView(v.packs, canvas_margin=0)
    cal.render(s, 0, 0, 320, 452, lat, lon, zoom, labels=8)
    ts = []
    for _ in range(3):
        t0 = us()
        _render(cal, s, 0, 0, 320, 452, lat, lon, zoom, labels=8)
        ts.append(us() - t0)
    ts.sort()
    res["calib"] = {"render_us": ts[1], "labels": cal.labels_placed, "tiles": cal.tiles_drawn}

    for k in res:
        print("%-12s %s" % (k, json.dumps(res[k])))
    res["impl"] = sys.implementation.name
    print("RESULT " + json.dumps(res))


main()
