# SPDX-License-Identifier: GPL-3.0-or-later
"""Field cells, graph resampling, dirty rectangles and allocation per frame."""

import gc
import tracemalloc

import pytest

import test_ui_helpers as H
from c706.telemetry.profile import Profile
from c706.telemetry.store import History, NO_DATA
from c706.ui.graphbuf import GraphBuf
from c706.ui.screen import Dirty


def hist_with(values, scale=1):
    h = History(600, scale)
    for v in values:
        h.push(v)
    return h


def cols(g):
    """Columns oldest to newest."""
    out = []
    for k in range(g.w):
        out.append(g.values[(g.head + 1 + k) % g.w])
    return out


def test_graph_window_longer_than_width_averages():
    h = hist_with(range(1, 201))          # 200 samples 1..200
    g = GraphBuf(100, 200, h, "power", None, Profile())
    c = cols(g)
    assert c[0] == 1                       # mean of 1, 2 -> 1.5 -> int 1
    assert c[-1] == 199                    # mean of 199, 200
    assert NO_DATA not in c


def test_graph_window_shorter_than_width_repeats():
    h = hist_with([10, 20, 30])
    g = GraphBuf(100, 50, h, "power", None, Profile())
    c = cols(g)
    assert c[-2:] == [30, 30]              # 2 columns per sample
    assert c[-6:-4] == [10, 10]
    assert c[0] == NO_DATA


def test_graph_sync_pushes_only_on_new_columns():
    h = hist_with([100] * 10)
    g = GraphBuf(100, 300, h, "power", None, Profile())   # 3 s per column
    assert not g.sync()
    h.push(100)
    h.push(100)
    pushed = g.sync() or False
    h.push(100)
    pushed = g.sync() or pushed
    assert pushed
    assert not g.sync()


def test_graph_gaps_and_zones():
    p = Profile({"ftp": 200})
    h = hist_with([None, None, 300, 300])
    g = GraphBuf(4, 4, h, "power", "power", p)
    assert cols(g)[:2] == [NO_DATA, NO_DATA]
    assert g.zones[g.head] == 7            # 150 % FTP and above: zone 7


def test_graph_autorange_floors_and_smoothing():
    p = Profile({"ftp": 250, "max_hr": 190})
    g = GraphBuf(50, 50, hist_with([100] * 50), "power", "power", p)
    assert (g.vmin, g.vmax) == (0, 250)    # floor: FTP
    h = g.hist
    for _ in range(10):
        h.push(600)
    g.sync()
    assert g.vmax >= 660                   # grows at once, no clipping
    for _ in range(60):
        h.push(100)
        g.sync()
    assert 250 <= g.vmax < 660             # shrinks back gradually
    hr = GraphBuf(50, 50, hist_with([140] * 50), "hr", "hr", p)
    assert hr.vmin == 90 and hr.vmax == 161    # half max .. 85 % of max
    alt = GraphBuf(50, 50, hist_with([200] * 50, 2), "alt", None, p)
    assert alt.vmax - alt.vmin >= 60       # at least 30 m (scale 2)


def test_dirty_merges_overlaps_only():
    d = Dirty(4)
    d.add(0, 0, 10, 10)
    d.add(10, 0, 10, 10)                   # touching: kept apart
    assert d.n == 2
    d.add(5, 5, 10, 10)                    # overlaps both: one rect
    assert d.n == 1
    assert tuple(d.r[0:4]) == (0, 0, 20, 15)
    for i in range(6):
        d.add(i * 50, 300, 20, 20)
    assert d.n <= 4
    d.add(-10, -10, 5, 5)                  # off screen
    d.add(310, 470, 50, 50)                # clipped
    assert d.intersects(315, 475, 2, 2)


needs_gfx = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built")


@needs_gfx
def test_cell_polls_only_report_real_changes(tmp_path):
    app = H.make_app(tmp_path)
    H.ride(app, 60)
    H.settle(app)
    page = app.page
    for c in page.cells:
        assert not c.poll()                # nothing new since the last draw
    app.tel.put("hr", 151)
    hr = page.cells[1]
    assert hr.poll()                       # text changed
    hr.draw(app.hal.display.surface)
    app.tel.put("hr", 151.2)               # same text, same zone
    assert not hr.poll()
    z0 = hr.zone
    app.tel.put("hr", 175)                 # zone 4 -> 5 with max HR 185
    assert hr.poll() and hr.zone != z0


@needs_gfx
def test_value_font_steps_down_after_an_hour(tmp_path):
    pages = {"version": 1, "pages": [{"type": "data", "layout": "6",
                                      "fields": [{"src": "ride_time"}] * 6}]}
    app = H.make_app(tmp_path, pages=pages)
    H.ride(app, 3590)
    H.settle(app)
    cell = app.page.cells[0]
    font_short = cell.font
    H.ride(app, 20, start=False)
    H.settle(app)
    assert cell.text.count(":") == 2
    assert cell.font is font_short          # the chosen font stays
    tw = app.fonts.digits[0].measure(cell.text)
    assert tw > cell.vw                     # but the drawn text needed a smaller one


@needs_gfx
def test_no_allocation_between_polls_and_flat_memory(tmp_path):
    """Frames between field polls allocate (almost) nothing; a long ride does
    not grow memory. (CPython counts every int above 256 as an allocation;
    MicroPython's small ints are not heap objects, see test_ui_mpy.py for the
    device-like numbers.)"""
    app = H.make_app(tmp_path)
    # the loop below feeds no data for 16 s: the GNSS-lost banner would come up
    # (c706.ui.alerts); this test measures the cells, not the banner
    app.settings.set("alert_gnss", False)
    H.ride(app, 300)
    H.settle(app)
    tracemalloc.start()
    try:
        peaks = []
        for _ in range(50):
            app.clock.advance(250)
            app.frame()                    # poll frame
            app.clock.advance(80)
            tracemalloc.reset_peak()
            # what reading the counter costs: CPython 3.11 counts the int it
            # returns (32 bytes), 3.14 does not; only the frame is checked
            m0 = tracemalloc.get_traced_memory()[0]
            m1 = tracemalloc.get_traced_memory()[0]
            cur0 = tracemalloc.get_traced_memory()[0]
            app.frame()                    # frame between polls
            cur1, peak = tracemalloc.get_traced_memory()
            peaks.append(peak - cur0)
            assert cur1 - cur0 <= max(0, m1 - m0)
        assert max(peaks) < 512, peaks
        # 30 minutes of riding with frames at 4 Hz: no growth
        for k in range(30):
            H.ride(app, 60, start=False)
            for _ in range(4):
                app.clock.advance(250)
                app.frame()
            if k == 5:
                app.hal.display.flushes.clear()
                gc.collect()
                base = tracemalloc.get_traced_memory()[0]
        # what is kept, not cyclic garbage CPython has yet to collect: when
        # it collects depends on how many objects the tests before left
        # alive (about 16 KB of garbage in the full suite, none alone)
        gc.collect()
        grown = tracemalloc.get_traced_memory()[0] - base
        assert grown < 16 * 1024, grown
    finally:
        tracemalloc.stop()
