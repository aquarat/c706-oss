# SPDX-License-Identifier: GPL-3.0-or-later
"""Menu > Rides (c706.ui.rides) and the summary screens (ui/pages/summary.py):
goldens of the list, a ride's detail, the totals and the end-of-ride summary;
keys, drag scrolling, delete with confirmation, summaries worked out while
the list is open. Synthetic rides only."""

import os

import pytest

import test_ui_helpers as H

if not H.HAVE_GFX:
    pytest.skip(H.GFX_ERROR, allow_module_level=True)

from c706 import input as I  # noqa: E402
from c706.record import history  # noqa: E402
from c706.ui import rides as R  # noqa: E402
from c706.ui.pages import summary as S  # noqa: E402
from c706.ui.popups import Confirm  # noqa: E402
from test_ride_history import record, rides_dir, stub, summ  # noqa: E402

NOW = 1798567200              # 2026-12-29 18:00:00 UTC, a Tuesday

RIDES = [
    summ("20261228-100000", 60000, 7200, 800, power_avg=180, power_max=800, np=200, work=1296,
         hr_avg=140, hr_max=170, cad_avg=85, cad_max=115, kcal=1200, tss=128.0, laps=3,
         route="Example loop", size=400000, alt_max=300, temp_avg=10, temp_max=15,
         **{"if": 0.80}),
    summ("20261227-090000", 102300, 13510, 1210, hr_avg=139, hr_max=171, kcal=2410, size=780000),
    summ("20261222-173000", 25100, 3480, 120, power_avg=188, power_max=640, np=196, work=654,
         size=190000),
    summ("20261212-100500", 48000, 6100, 410, size=300000),
    summ("20261130-080000", 80200, 10400, 905, power_avg=175, np=190, work=1820, size=600000),
    summ("20260614-064500", 121000, 15800, 1650, power_avg=181, np=199, work=2860, size=900000),
    summ("20260301-091000", 34500, 4750, 280, size=250000),
    summ("20251220-100000", 52000, 7000, 520, size=380000),
]


def make(tmp_path, theme=None, synced=(), records=True):
    from c706.app import App
    from c706 import config
    root = str(tmp_path)
    if theme is not None:
        s = config.Settings(root)
        s.set("theme", theme)
        s.save()
    h = history.History(root)
    for s in RIDES:
        stub(root, s)
        if records:
            h.add(s)
    if synced:
        from c706.link.store import RideStore
        st = RideStore(root)
        for rid in synced:
            st.entry(rid)["synced"] = True
        st._save()
    return App(H.FakeHal(root, utc=NOW))


def key(app, k, a=I.CLICK):
    app.events.put((I.EV_KEY, k, a))
    app.frame()


def shot(app, name):
    H.settle(app)
    H.check_golden(name, app.hal.display.surface)


def to_row(app, d, label):
    """D until row `label` of a summary is selected."""
    for _ in range(3 * len(d.items)):
        if d.sel >= 0 and d.items[d.sel].label == label:
            return
        key(app, I.KEY_D)
    raise AssertionError("no row " + label)


def open_list(app):
    app.push(R.rides_menu(app))
    H.settle(app)
    return app.top()


def test_list_golden(tmp_path):
    app = make(tmp_path, synced=("20261227-090000",))
    m = open_list(app)
    assert len(m.items) == 1 + len(RIDES)
    assert m.items[0].label == "Totals" and m.items[0].sub == "This week: 1 ride \u00b7 60.00 km"
    assert m.items[1].rid == "20261228-100000" and m.items[2].synced
    assert m.items[1].label == "Mon 28 Dec 10:00"
    assert m.items[8].label == "Sat 20 Dec 2025 10:00"         # another year: with it
    shot(app, "rides_list")


def test_list_night_golden(tmp_path):
    app = make(tmp_path, theme="night")
    open_list(app)
    key(app, I.KEY_D)
    shot(app, "rides_list_night")


def test_detail_and_totals_goldens(tmp_path):
    app = make(tmp_path)
    m = open_list(app)
    assert m.sel == 1                                # the newest ride is selected
    key(app, I.KEY_C)
    d = app.top()
    assert isinstance(d, S.TileList) and d.title == "Ride"
    assert d.items[d.sel].label == "Heart rate"      # the first graph row is in view
    shot(app, "rides_detail")
    to_row(app, d, "Heart rate")                     # D stops on the first graph row
    labels = [it.label for it in d.items]
    i = labels.index("Heart rate")
    assert labels[i - 1:i + 5] == ["Graphs", "Heart rate", "Power", "Elevation",
                                   "Temperature", "Speed"]
    for _ in range(4):
        key(app, I.KEY_D)                            # one row and one press each
    assert d.items[d.sel].label == "Speed" and d.top == 4
    shot(app, "rides_detail_graphs")
    to_row(app, d, "Delete ride")
    labels = [it.label for it in d.items]
    assert "File" in labels and "Phone sync" in labels and "Route" in labels
    shot(app, "rides_detail_end")
    key(app, I.KEY_D)                                # wraps to the top
    assert d.top == 0 and d.items[d.sel].label == "Heart rate"
    key(app, I.KEY_A)
    assert app.top() is m
    m.sel = 0
    key(app, I.KEY_C)                                # Totals
    t = app.top()
    assert isinstance(t, R.TotalsScreen)
    shot(app, "rides_totals")


def test_end_of_ride_summary_has_the_detail_rows(tmp_path):
    app = H.make_app(tmp_path)
    H.ride(app, 300)
    app._route_name = lambda: "Canal path"
    app.finish_ride(True)
    s = app.top()
    assert isinstance(s, S.SummaryScreen) and s.title == "Ride saved" and s.visible == 5
    detail = S.detail_screen(app, s.summary)
    detail.build()
    assert [it.label for it in s.items] == [it.label for it in detail.items]
    key(app, I.KEY_D)                                # D / E scroll the figures
    assert s.top == 1
    key(app, I.KEY_C)                                # C closes, as before
    assert app.top() is app.page
    app.open_menu()
    H.settle(app)
    labels = [it.label for it in app.top().items]
    assert "Rides" in labels and "Last ride" not in labels


def test_delete_from_the_detail(tmp_path):
    app = make(tmp_path, synced=("20261228-100000",))
    m = open_list(app)
    key(app, I.KEY_C)
    d = app.top()
    to_row(app, d, "Delete ride")
    key(app, I.KEY_C)
    p = app.popup
    assert isinstance(p, Confirm) and p.title == "Delete this ride?"
    assert "not synced" not in p.text.lower()
    H.settle(app)
    H.check_golden("rides_delete_confirm", app.hal.display.surface)
    key(app, I.KEY_C)
    path = os.path.join(rides_dir(app.root), "20261228-100000.fit")
    assert not os.path.exists(path)
    assert app.top() is m
    H.settle(app)
    assert len(m.items) == len(RIDES) and m.items[1].rid == "20261227-090000"
    from c706.link.store import RideStore
    assert "20261228-100000" not in RideStore(app.root)._index()
    h = history.History(app.root)
    h.hold()
    assert h.find("20261228-100000") is None and h.count() == len(RIDES) - 1
    assert app.banner is not None and app.banner.title == "Ride deleted"


def test_delete_warns_when_not_synced_and_cancel_keeps_it(tmp_path):
    app = make(tmp_path)
    open_list(app)
    key(app, I.KEY_C)
    d = app.top()
    to_row(app, d, "Delete ride")
    key(app, I.KEY_C)
    assert "Not synced" in app.popup.text
    key(app, I.KEY_A)
    assert app.popup is None and app.top() is d
    assert os.path.exists(os.path.join(rides_dir(app.root), "20261228-100000.fit"))


def test_list_drags_like_every_menu(tmp_path):
    app = make(tmp_path)
    m = open_list(app)
    assert m.max_scroll() > 0
    H.settle(app)
    pts = [(160, 400), (160, 380)] + [(160, 380 - 20 * k) for k in range(1, 9)]
    for p in pts:
        app.hal.touch.pt = p
        app.poll_touch(app.clock.ticks_ms())
        app.clock.advance(33)
        app.frame()
    app.hal.touch.pt = None
    app.poll_touch(app.clock.ticks_ms())
    for _ in range(40):
        app.clock.advance(33)
        app.frame()
    assert m.scroll > 0 and m.scroll % 56 == 0 and not m.animating
    assert app.top() is m                            # a drag opens nothing


def test_summaries_are_worked_out_while_the_list_is_open(tmp_path):
    from c706.app import App
    root = str(tmp_path)
    for k in range(3):
        record(tmp_path, 120, start=NOW - (k + 1) * 86400)
    app = App(H.FakeHal(root, utc=NOW))
    m = open_list(app)
    labels = [m.items[i].label for i in range(len(m.items))]
    assert "Reading older rides" in labels or len(m.items) == 4
    for _ in range(20):
        app.clock.advance(600)
        app.frame()
    assert app.history.pending() == 0
    assert len(m.items) == 4 and m.items[1].rid == "20261228-190000"
    key(app, I.KEY_A)
    assert not app.history.loaded()                  # the records go with the screen


def test_no_storage_and_no_rides(tmp_path):
    from c706.app import App
    app = App(H.FakeHal(None, utc=NOW))
    m = R.rides_menu(app)
    app.push(m)
    H.settle(app)
    assert m.items[0].label.startswith("No storage")
    app2 = App(H.FakeHal(str(tmp_path), utc=NOW))
    m2 = open_list(app2)
    assert [it.label for it in m2.items] == ["No rides yet", "Saved rides show here"]


def test_backfill_golden(tmp_path):
    from c706.app import App
    root = str(tmp_path)
    h = history.History(root)
    for s in RIDES[:3]:
        stub(root, s)
        h.add(s)
    sim, rec = record(tmp_path, 60, start=NOW - 40 * 86400)
    app = App(H.FakeHal(root, utc=NOW))
    app.history.step = lambda *a, **k: app.history.pending()     # hold the work back
    open_list(app)
    shot(app, "rides_list_reading")
