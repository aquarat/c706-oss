# SPDX-License-Identifier: GPL-3.0-or-later
"""Ride graphs (c706.record.series, c706.ui.ride_graphs): the columns of a
synthetic ride against a brute-force reference, both axes, short rides and
stops, the sidecar (round trip, stale, damaged, deleted, swept), the graph
rows a ride offers, and the graph screens: goldens of every graph in day
and night, the progress state, the reading line, keys, touch and the axis
switch. Synthetic rides only (tests/fixtures/history/synthride.py)."""

import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "fixtures", "history"))

import test_ui_helpers as H  # noqa: E402  (puts src/ on the path)
import synthride  # noqa: E402

from c706 import input as I  # noqa: E402
from c706.record import history, series as SR  # noqa: E402

NOW = 1798567200              # 2026-12-29 18:00:00 UTC
RID = "20261229-110000"


def ride_file(root, seconds=10800, **kw):
    d = os.path.join(str(root), "c706", "rides")
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, RID + ".fit")
    synthride.write(p, seconds, **kw)
    s = history.tail_summary(p, RID)
    return p, s


def reference(seconds, s, w=SR.W, stop_at=None):
    """Column means by ride time and the stats, straight from the samples."""
    n = s["timer"]
    sums = [[0] * w for _ in range(5)]
    cnts = [[0] * w for _ in range(5)]
    allv = [[] for _ in range(5)]
    for t in range(seconds):
        hr, pwr, alt, temp, spd = synthride.sample(t)
        from c706.record import recorder
        raw_alt = recorder._alt(alt)
        vals = (hr, pwr, (raw_alt * 2 + 2) // 5 - 1000, temp * 10, int(spd * 1000) // 10)
        b = min(w - 1, t * w // n)
        for c in range(5):
            sums[c][b] += vals[c]
            cnts[c][b] += 1
            allv[c].append(vals[c])
    cols = [[sums[c][i] // cnts[c][i] if cnts[c][i] else SR.NO_DATA for i in range(w)]
            for c in range(5)]
    stats = [(min(v), sum(v) // len(v), max(v)) for v in allv]
    return cols, stats


@pytest.fixture(autouse=True)
def fresh():
    SR.GRAPHS.cancel()
    from c706.ui import ride_graphs
    ride_graphs._axis[0] = "time"
    yield
    SR.GRAPHS.cancel()


# ---- the columns ----------------------------------------------------------------------------


def test_columns_match_a_reference(tmp_path):
    p, s = ride_file(tmp_path, 5400)
    ser = SR.build_all(p, RID, os.path.getsize(p), s["timer"], s["dist"])
    cols, stats = reference(5400, s)
    assert ser.records == 5400 and ser.n == 5400 and ser.dist == s["dist"]
    for c in range(5):
        assert list(ser.t[c]) == cols[c], SR.CHANNELS[c]
        assert ser.stats[c] == stats[c], SR.CHANNELS[c]
    # by distance: every column has data, the climb (slow) takes fewer columns than time
    for c in range(5):
        assert SR.NO_DATA not in list(ser.d[c])
    # the other axis: distance grows along the time columns, time along the distance ones
    td = list(ser.t_dist)
    dt = list(ser.d_time)
    assert td == sorted(td) and dt == sorted(dt)
    assert abs(td[-1] * 10 - s["dist"]) < s["dist"] / SR.W + 20
    assert abs(dt[-1] * 10 - 5400) < 5400 / SR.W + 20


def test_short_ride_and_missing_channels(tmp_path):
    p, s = ride_file(tmp_path, 100, power=False, temp=False)
    ser = SR.build_all(p, RID, os.path.getsize(p), s["timer"], s["dist"])
    assert not ser.has(1) and not ser.has(3) and ser.has(0) and ser.has(2)
    assert SR.NO_DATA not in list(ser.t[0])          # gaps between records filled
    assert ser.to_bytes() and SR.Series.from_bytes(ser.to_bytes()).stats == ser.stats


def test_stop_adds_no_columns_by_time(tmp_path):
    p, s = ride_file(tmp_path, 3600, stop_at=1800)    # 5 min without records
    ser = SR.build_all(p, RID, os.path.getsize(p), s["timer"], s["dist"])
    assert s["timer"] == 3600 and s["elapsed"] == 3900
    assert ser.records == 3600 and SR.NO_DATA not in list(ser.t[0])


def test_ride_without_distance_has_only_the_time_axis(tmp_path):
    p, s = ride_file(tmp_path, 600)
    ser = SR.build_all(p, RID, os.path.getsize(p), s["timer"], 0)
    assert ser.d_time is None and ser.d[0] is None and ser.t[0] is not None
    back = SR.Series.from_bytes(ser.to_bytes())
    assert back.d_time is None and list(back.t[4]) == list(ser.t[4])


def test_not_a_fit_file(tmp_path):
    p = tmp_path / "x.fit"
    p.write_bytes(b"nothing here" * 100)
    assert SR.build_all(str(p), "x", p.stat().st_size, 100, 1000) is None


def test_sidecar_cache_stale_damaged_deleted_swept(tmp_path):
    root = str(tmp_path)
    p, s = ride_file(tmp_path, 1200)
    g = SR.GRAPHS
    assert not g.want(root, s)                       # no sidecar: a build starts
    while not g.step(1000):
        pass
    side = SR.path_of(root, RID)
    assert os.path.exists(side)
    first = g.series
    g.cancel()
    assert g.want(root, s) and g.job is None         # from the sidecar
    assert list(g.series.t[0]) == list(first.t[0]) and g.series.stats == first.stats
    g.cancel()
    s2 = dict(s)
    s2["size"] = s["size"] + 1                       # the file changed: built again
    assert SR.load(root, RID, s2["size"]) is None
    with open(side, "r+b") as f:
        f.write(b"XXXX")
    assert SR.load(root, RID, s["size"]) is None
    assert SR.Series.from_bytes(b"C7G1\x01") is None
    open(SR.path_of(root, "20200101-000000"), "wb").close()
    assert SR.sweep(root, {RID: 1}) == 1 and os.path.exists(side)
    from c706.link.store import RideStore
    RideStore(root).remove(RID)
    assert not os.path.exists(side)


def test_graph_rows_follow_what_was_recorded():
    from c706.ui.ride_graphs import channels
    s = {"hr_avg": 140, "power_avg": None, "alt_max": 300, "temp_avg": None, "speed_avg": 8.0,
         "ext": True}
    assert channels(s) == [0, 2, 4]
    s["ext"] = False                                  # a record from before the fields
    s["alt_max"] = None
    assert channels(s) == [0, 2, 3, 4]


# ---- the screens -----------------------------------------------------------------------------


def make_app(tmp_path, theme=None, seconds=10800, **kw):
    if not H.HAVE_GFX:
        pytest.skip(H.GFX_ERROR)
    from c706.app import App
    from c706 import config
    root = str(tmp_path)
    if theme is not None:
        st = config.Settings(root)
        st.set("theme", theme)
        st.save()
    p, s = ride_file(tmp_path, seconds, **kw)
    s["route"] = "Example loop"
    history.History(root).add(s)
    app = App(H.FakeHal(root, utc=NOW))
    app.profile.max_hr = 185
    app.profile.ftp = 250
    return app, s


def key(app, k, a=I.CLICK):
    app.events.put((I.EV_KEY, k, a))
    app.frame()


def tap(app, x, y):
    app.events.put((I.EV_TAP, x, y))
    app.frame()


def open_graph(app, s, c):
    from c706.ui.ride_graphs import GraphScreen, channels
    scr = GraphScreen(app, s, c, channels(s))
    app.push(scr)
    for _ in range(400):
        app.clock.advance(100)
        app.frame()
        if scr._ready:
            break
    H.settle(app)
    return scr


@pytest.mark.parametrize("theme", ["day", "night"])
def test_graph_goldens(tmp_path, theme):
    app, s = make_app(tmp_path, theme)
    scr = open_graph(app, s, 0)
    assert scr._ready
    names = ("hr", "power", "elevation", "temperature", "speed")
    for c in range(5):
        assert scr.c == c and scr.title == ("Heart rate", "Power", "Elevation", "Temperature",
                                            "Speed")[c]
        H.settle(app)
        H.check_golden("graph_%s_%s" % (names[c], theme), app.hal.display.surface)
        key(app, I.KEY_D)
    assert scr.c == 0                                 # D wraps
    key(app, I.KEY_E)
    assert scr.c == 4


def test_progress_reading_line_axis_and_touch(tmp_path):
    from c706.ui import ride_graphs as G
    app, s = make_app(tmp_path)
    scr = G.GraphScreen(app, s, 0, G.channels(s))
    old = G.STEP_MS
    G.STEP_MS = 0                                     # one step per frame
    try:
        app.push(scr)
        while SR.GRAPHS.progress() < 0.4:
            app.clock.advance(100)
            app.frame()
        assert not scr._ready
        H.settle(app, 1)
        H.check_golden("graph_progress", app.hal.display.surface)
    finally:
        G.STEP_MS = old
    while not scr._ready:
        app.clock.advance(100)
        app.frame()
    tap(app, G.PX + G.PW // 3, G.PY + G.PH // 2)
    assert scr.cx == G.PW // 3
    H.settle(app)
    H.check_golden("graph_hr_reading", app.hal.display.surface)
    cells = scr._reading()
    assert cells[0][:2] == ("Time", "1:00") and cells[1][0] == "HR" and cells[2][0] == "Distance"
    # a drag on the plot moves the line; it is not a swipe
    d = I.Drag(G.PX + 10, G.PY + 20, 0, G.PX + 30, G.PY + 20, 50)
    assert scr.drag(d.ev_start)
    d.x = G.PX + 200
    scr.drag(d.ev_move)
    scr.drag(d.ev_end)
    assert scr.cx == 200 and app.top() is scr
    key(app, I.KEY_D, I.HOLD)                         # a hold moves it too
    assert scr.cx == 200 + G.MOVE_COLS
    tap(app, 160, G.STATS_Y + 20)                     # a tap off the plot clears it
    assert scr.cx is None
    key(app, I.KEY_D)
    key(app, I.KEY_D)                                 # elevation
    key(app, I.KEY_C)                                 # by distance
    assert scr.by_distance()
    H.settle(app)
    H.check_golden("graph_elevation_distance", app.hal.display.surface)
    tap(app, 160, G.AXIS_Y + 5)                       # the axis labels switch back
    assert not scr.by_distance()
    key(app, I.KEY_C)
    app.events.put((I.EV_SWIPE, I.SWIPE_RIGHT, 0))
    app.frame()
    assert app.top() is not scr
    scr2 = open_graph(app, s, 1)
    assert scr2.by_distance()                         # the axis choice is kept


def test_rows_open_graphs_from_the_ride_summary_with_prefetch(tmp_path):
    from c706.ui import rides as R
    from c706.ui.ride_graphs import GraphScreen
    app, s = make_app(tmp_path, seconds=3600, temp=False)
    app.push(R.rides_menu(app))
    H.settle(app)
    key(app, I.KEY_C)                                 # the ride
    d = app.top()
    labels = [it.label for it in d.items]
    assert "Heart rate" in labels and "Temperature" not in labels
    for _ in range(100):                              # the columns are worked out meanwhile
        app.clock.advance(100)
        app.frame()
    assert SR.GRAPHS.series is not None and os.path.exists(SR.path_of(app.root, RID))
    assert d.items[d.sel].label == "Heart rate"
    key(app, I.KEY_C)
    g = app.top()
    assert isinstance(g, GraphScreen) and g._ready   # at once
    key(app, I.KEY_A)
    assert app.top() is d


def test_old_record_without_temperature_says_not_recorded(tmp_path):
    from c706.ui.ride_graphs import channels
    app, s = make_app(tmp_path, seconds=600, temp=False)
    s["ext"] = False
    s["temp_avg"] = None
    assert 3 in channels(s)
    scr = open_graph(app, s, 3)
    assert scr._ready and not SR.GRAPHS.series.has(3)
    H.check_golden("graph_not_recorded", app.hal.display.surface)


def test_unreadable_file_says_so(tmp_path):
    app, s = make_app(tmp_path, seconds=60)
    p = os.path.join(app.root, "c706", "rides", RID + ".fit")
    with open(p, "r+b") as f:
        f.write(b"\0" * 14)                          # the header gone
    scr = open_graph(app, s, 0)
    assert SR.GRAPHS.failed and not scr._ready and not scr.animating
