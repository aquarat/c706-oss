# SPDX-License-Identifier: GPL-3.0-or-later
"""The UI under the MicroPython unix port (built-in gfx module, float32).

Skipped until tools/mpunix.sh has built build/mpunix/micropython. Checks that
every UI module imports, that a 20-minute ride renders (with the radar bar
coming and going, then with page changes and the page hint), that frames between
field polls allocate nothing on the MicroPython heap (gc.mem_alloc with the
collector off), what a poll frame allocates, and that a menu screen, the
ride history list, the saved ride's summary and its heart-rate graph render to
the same pixels as
under CPython.
"""

import json
import os
import subprocess
import sys

import pytest

import test_ui_helpers as H

ROOT = H.ROOT
SRC = os.path.join(ROOT, "src")
MPY = os.environ.get("C706_MPUNIX", os.path.join(ROOT, "build", "mpunix", "micropython"))

MODULES = ("c706.input", "c706.config", "c706.app", "c706.main", "c706.phone.media",
           "c706.ui.layouts", "c706.ui.theme", "c706.ui.text", "c706.ui.graphbuf",
           "c706.ui.fieldcell", "c706.ui.screen", "c706.ui.draw", "c706.ui.statusbar",
           "c706.ui.menu", "c706.ui.popups", "c706.ui.settings", "c706.ui.pageedit",
           "c706.ui.pages", "c706.ui.pages.base", "c706.ui.pages.data", "c706.ui.pages.map",
           "c706.ui.pages.music", "c706.ui.pages.summary", "c706.ui.pages.status",
           "c706.ui.bars", "c706.ui.sensors_menu", "c706.ui.alerts", "c706.ui.setup",
           "c706.ui.radar", "c706.ui.pagehint", "c706.sound", "c706.sound.cues", "c706.sound.synth",
           "c706.devices.es8311", "c706.ui.rides", "c706.record.history",
           "c706.ui.ride_graphs", "c706.record.series")

SCRIPT = r'''
import sys
sys.path.insert(0, sys.argv[1])
ROOTDIR = sys.argv[2]
BOARD = sys.argv[3]      # "sim" turns the HR and power bars on (board defaults)
import gc
import json
import math
import gfx
from c706 import compat
from c706.app import App

MPY = sys.implementation.name == "micropython"


class Disp:
    def __init__(self):
        self.surface = gfx.Surface(320, 480)
        self.n = 0
    def flush(self, x, y, w, h):
        self.n += 1
    def backlight(self, level):
        pass


class Hal:
    board = BOARD
    def __init__(self):
        self.display = Disp()
        self.touch = None
        self.clock = compat.ManualClock(1767261600, 1000)
        self.storage_root = ROOTDIR
        self.nrf_uart = None
        self.gnss_uart = None
    def power_off_ready(self):
        pass


def alloc():
    if MPY:
        return gc.mem_alloc()
    return 0


hal = Hal()
app = App(hal)
tel = app.tel
app.ride.start()
# running totals, not lists: a list that doubles to 32 KB mid-ride fragments
# the unix port's 2 MB heap and measures the test instead of the app
b_max = b_sum = 0
p_max = p_sum = p_n = 0
radar_seen = 0
for t in range(1200):
    tel.put("power", 200 + int(40 * math.sin(t / 7.0)))
    tel.put("hr", 130 + int(15 * math.sin(t / 90.0)))
    tel.put("cadence", 88)
    tel.put("speed", 8.0 + math.sin(t / 60.0))
    tel.put("alt", 100 + 20 * math.sin(t / 300.0))
    tel.put("battery", 80)
    # the radar bar: a vehicle closing in for 20 s of every minute, the green
    # clear, then a lost radar (stale)
    ph = t % 60
    if ph < 20:
        tel.put("radar_targets", ((150.0 - ph * 7.0, 7.0, 2 if ph > 10 else 1, 0),))
    elif ph < 24:
        tel.put("radar_targets", ())
    hal.clock.advance(1000)
    app.ride.tick()
    for k in range(4):
        hal.clock.advance(10 if k == 0 else 80)
        gc.collect()
        gc.disable()
        a0 = alloc()
        app.frame()
        a1 = alloc()
        gc.enable()
        if app.radar.drawn:
            radar_seen += 1
        if t >= 60:
            if k == 0:
                d = a1 - a0
                p_sum += d
                p_n += 1
                if d > p_max:
                    p_max = d
            elif k >= 2:
                d = a1 - a0
                b_sum += d
                if d > b_max:
                    b_max = d
    if t % 4 == 3:
        hal.clock.advance(250 - 170)

# the page hint (c706.ui.pagehint): a page change every 3 s for 30 s, so the
# box shows for 2 s, goes on a poll frame and the page shows 1 s without it;
# frames between polls allocate nothing here either
hint_seen = hint_max = 0
for t in range(1200, 1230):
    tel.put("power", 200 + int(40 * math.sin(t / 7.0)))
    tel.put("hr", 130 + int(15 * math.sin(t / 90.0)))
    tel.put("cadence", 88)
    tel.put("speed", 8.0 + math.sin(t / 60.0))
    tel.put("alt", 100 + 20 * math.sin(t / 300.0))
    tel.put("battery", 80)
    hal.clock.advance(1000)
    app.ride.tick()
    if t % 3 == 0:
        app.next_page()
    for k in range(4):
        hal.clock.advance(10 if k == 0 else 80)
        gc.collect()
        gc.disable()
        a0 = alloc()
        app.frame()
        a1 = alloc()
        gc.enable()
        if app.page_hint.drawn:
            hint_seen += 1
        if k >= 2 and a1 - a0 > hint_max:
            hint_max = a1 - a0
app.set_page(0)
app.frame()

# page editor paths (pages_changed rebuilds the screens)
from c706.ui import pageedit
app.push(pageedit.field_menu(app, 0, 0))
app.frame()
app.push(pageedit.layout_menu(app, 0))
app.frame()
app.top().activate(4)
app.frame()
assert app.pages_doc["pages"][0]["layout"] == "4", app.pages_doc["pages"][0]
app.end_ride_prompt()
app.frame()
app.finish_ride(True)
app.frame()
assert app.ride.state == "stopped"
# a menu screen for the pixel comparison (no live values on it)
app.ride.stop()
app.close_menus()
app.open_menu()
app.frame()


def shash():
    buf = app.hal.display.surface.buffer()
    h = 0
    for i in range(0, len(buf), 7):
        h = (h * 31 + buf[i]) & 0xFFFFFFF
    return h


h = shash()
# Menu > Rides with the ride just saved, and its summary (c706.ui.rides)
from c706.ui.rides import rides_menu
app.close_menus()
app.push(rides_menu(app))
app.frame()
app.frame()
rides_n = len(app.top().items)
rides_h = shash()
app.top().activate(app.top().sel)     # the newest ride is selected
app.frame()
detail_h = shash()
# the saved ride's heart-rate graph (c706.ui.ride_graphs): built, then drawn
from c706.ui.ride_graphs import GraphScreen, channels
s = app.last_summary
app.push(GraphScreen(app, s, 0, channels(s)))
for _ in range(50):
    app.frame()
    if app.top()._ready:
        break
app.frame()
graph_h = shash()
graph_ok = app.top()._ready
res = {"between_max": b_max, "between_sum": b_sum,
       "poll_avg": p_sum // p_n, "poll_max": p_max,
       "frames": app.frames, "flushes": hal.display.n, "menu_hash": h,
       "rides_n": rides_n, "rides_hash": rides_h, "detail_hash": detail_h,
       "graph_hash": graph_h, "graph_ok": graph_ok,
       "bars": app.bars.hr.on and app.bars.power.on, "radar_seen": radar_seen,
       "hint_seen": hint_seen, "hint_between_max": hint_max}
print("RESULT " + json.dumps(res))
'''


def run(exe, script, out, board="test"):
    env = dict(os.environ)
    env["PYTHONPATH"] = os.path.join(ROOT, "sim", "hostmods")
    cmd = [exe, script, SRC, out, board]
    if exe == MPY:
        # the heap of the other MicroPython gates (test_build_mpunix.py): with
        # the unix default of 2 MB the modules compiled from source after the
        # 1200 s ride (menus, rides, graphs; frozen in flash on the device)
        # found no free 5 KB block once c706.sound grew by 2.5 KB (Test
        # sounds, 2026-12-29). Per-frame allocation is measured the same way.
        cmd = [exe, "-X", "heapsize=8m", script, SRC, out, board]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=120, env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    for line in r.stdout.splitlines():
        if line.startswith("RESULT "):
            return json.loads(line[7:])
    raise AssertionError("no result: " + r.stdout + r.stderr)


need_mpy = pytest.mark.skipif(not os.path.exists(MPY), reason="build/mpunix/micropython not built")


@need_mpy
def test_imports():
    code = "import sys; sys.path.insert(0, %r)\n" % SRC
    for m in MODULES:
        code += "import %s\n" % m
    r = subprocess.run([MPY, "-c", code], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr


@need_mpy
@pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built")
@pytest.mark.parametrize("board", [
    # 14 s each; the default run keeps "sim" (with the HR and power bars, so the
    # superset of what is drawn) and runs "test" (no bars) only with
    # C706_UI_MPY_LONG=1, to keep the CPython suite near 60 s (2026-12-28)
    pytest.param("test", marks=pytest.mark.skipif(
        os.environ.get("C706_UI_MPY_LONG") != "1",
        reason="the no-bars variant: set C706_UI_MPY_LONG=1")),
    "sim",
])
def test_ride_frames_allocation_and_pixels(tmp_path, board):
    r = subprocess.run([MPY, "-c", "import gfx"], capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        pytest.skip("build/mpunix/micropython was built without the gfx module")
    script = tmp_path / "ui.py"
    script.write_text(SCRIPT)
    (tmp_path / "mp").mkdir()
    (tmp_path / "cp").mkdir()
    mp = run(MPY, str(script), str(tmp_path / "mp"), board)
    cp = run(sys.executable, str(script), str(tmp_path / "cp"), board)
    print("micropython:", mp)
    assert mp["bars"] == (board == "sim")
    assert mp["radar_seen"] > 1000 and mp["radar_seen"] == cp["radar_seen"], (mp, cp)
    # frames between polls: no heap allocation at all on MicroPython
    assert mp["between_max"] == 0, mp
    # nor while the page hint shows and when it goes (30 s, a page change every 3 s)
    assert mp["hint_seen"] == 80 and mp["hint_seen"] == cp["hint_seen"], (mp, cp)
    assert mp["hint_between_max"] == 0, mp
    # a poll frame formats the changed values; keep it small (bytes)
    assert mp["poll_avg"] < 4096, mp
    assert mp["menu_hash"] == cp["menu_hash"]
    # the ride history: the saved ride listed, list and summary pixels the same
    assert mp["rides_n"] == 2 and mp["rides_hash"] == cp["rides_hash"], (mp, cp)
    assert mp["detail_hash"] == cp["detail_hash"], (mp, cp)
    assert mp["graph_ok"] and mp["graph_hash"] == cp["graph_hash"], (mp, cp)
