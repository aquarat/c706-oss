# SPDX-License-Identifier: GPL-3.0-or-later
"""Menu > Rides: merging rides and the unreadable parts (c706.ui.ride_merge,
decision 261230-135000-142): what a
ride's detail offers, the confirmation with both rides and the gap, the
merge running between frames, a failure that leaves the rides, the prompts
after a recovered ride, and the list of .fit.bad files. Goldens of the new
screens. Synthetic rides only."""

import os

import pytest

import test_ui_helpers as H

if not H.HAVE_GFX:
    pytest.skip(H.GFX_ERROR, allow_module_level=True)

from c706 import input as I  # noqa: E402
from c706.record import fit, history, merge, recorder  # noqa: E402
from c706.ui import ride_merge as RM  # noqa: E402
from c706.ui import rides as R  # noqa: E402
from c706.ui.pages import summary as S  # noqa: E402
from c706.ui.popups import Confirm  # noqa: E402
from test_ride_merge import T0, cut, names, path, reopened, whole  # noqa: E402

NOW = T0 + 6 * 3600           # 2026-12-30 16:00:00 UTC


def make(root, theme=None):
    from c706.app import App
    from c706 import config
    if theme is not None:
        s = config.Settings(root)
        s.set("theme", theme)
        s.save()
    app = App(H.FakeHal(root, utc=NOW))
    app.history.hold()
    app.history.catch_up(5000)
    app.history.unhold()
    return app


def three(tmp_path):
    """Yesterday's ride, then today a ride cut off after 40 min and the ride
    recorded 5 min after it."""
    root = str(tmp_path)
    c = whole(root, T0 - 86400, 900)
    a = cut(root, T0, 2400, lap_at=1200)
    b = whole(root, T0 + 2700, 1500)
    return root, c, a, b


def key(app, k, a=I.CLICK):
    app.events.put((I.EV_KEY, k, a))
    app.frame()


def shot(app, name):
    H.settle(app)
    H.check_golden(name, app.hal.display.surface)


def open_list(app):
    app.push(R.rides_menu(app))
    H.settle(app)
    return app.top()


def open_ride(app, m, rid):
    for i in range(len(m.items)):
        if getattr(m.items[i], "rid", None) == rid:
            m.sel = i
            key(app, I.KEY_C)
            return app.top()
    raise AssertionError("no ride " + rid)


def to_row(app, d, label):
    for _ in range(3 * len(d.items)):
        if d.sel >= 0 and d.items[d.sel].label == label:
            return
        key(app, I.KEY_D)
    raise AssertionError("no row " + label)


def labels(scr):
    return [it.label for it in scr.items]


def run(app, limit=4000):
    """Frames until the merge on screen has ended."""
    for _ in range(limit):
        if app.merge_job is None:
            return
        app.clock.advance(33)
        app.frame()
    raise AssertionError("the merge did not end")


# ---- what the detail offers ------------------------------------------------------------------

def test_detail_offers_the_rides_next_to_it(tmp_path):
    root, c, a, b = three(tmp_path)
    app = make(root)
    m = open_list(app)
    d = open_ride(app, m, b)
    assert "Merge with previous ride" in labels(d) and "Merge with next ride" not in labels(d)
    assert labels(d).index("Merge with previous ride") == labels(d).index("Delete ride") - 1
    to_row(app, d, "Merge with previous ride")
    shot(app, "rides_detail_merge")
    app.pop()
    d = open_ride(app, m, a)
    # the ride of the day before is more than 12 h away: not offered
    assert "Merge with next ride" in labels(d) and "Merge with previous ride" not in labels(d)
    app.pop()
    d = open_ride(app, m, c)
    assert not [t for t in labels(d) if t.startswith("Merge")]


def test_overlapping_rides_are_not_offered(tmp_path):
    root = str(tmp_path)
    a = whole(root, T0, 600)
    b = whole(root, T0 + 300, 600)
    app = make(root)
    m = open_list(app)
    for rid in (a, b):
        d = open_ride(app, m, rid)
        assert not [t for t in labels(d) if t.startswith("Merge")]
        app.pop()


def test_file_opened_again_mid_ride_says_so(tmp_path, monkeypatch):
    root = str(tmp_path)
    a, b, _ = reopened(root, monkeypatch)
    monkeypatch.undo()
    app = make(root)
    m = open_list(app)
    d = open_ride(app, m, b)
    assert "Continues the previous ride" in labels(d) and "Merge with previous ride" in labels(d)
    assert "Part of the ride is not in the file" in labels(d)
    app.pop()
    d = open_ride(app, m, a)
    assert "Continued in the next ride" in labels(d) and "Merge with next ride" in labels(d)


# ---- the confirmation and the merge ------------------------------------------------------------

def test_confirmation_shows_both_rides_and_the_gap(tmp_path):
    root, c, a, b = three(tmp_path)
    app = make(root)
    m = open_list(app)
    d = open_ride(app, m, b)
    to_row(app, d, "Merge with previous ride")
    key(app, I.KEY_C)
    s = app.top()
    assert isinstance(s, RM.MergeScreen) and s.title == "Merge rides"
    assert labels(s) == ["2 rides become one", "Wed 30 Dec 10:00", "Gap", "Wed 30 Dec 10:45",
                         "Merge", "Cancel"]
    assert [it.value() for it in s.items[1:4]] == ["0:40:00", "0:05:00", "0:25:00"]
    assert s.items[s.sel].label == "Merge"
    shot(app, "rides_merge_confirm")
    before = names(root)
    to_row(app, s, "Cancel")
    key(app, I.KEY_C)
    assert app.top() is d and names(root) == before and app.merge_job is None


def test_confirmation_night_golden(tmp_path):
    root, c, a, b = three(tmp_path)
    app = make(root, theme="night")
    app.push(RM.MergeScreen(app, [a, b]))
    shot(app, "rides_merge_confirm_night")


def test_gap_of_more_than_an_hour_is_pointed_out(tmp_path):
    root = str(tmp_path)
    a = whole(root, T0, 600)
    b = whole(root, T0 + 3 * 3600, 600)
    app = make(root)
    app.push(RM.MergeScreen(app, [a, b]))
    s = app.top()
    assert labels(s)[3:5] == ["Wed 30 Dec 13:00", "More than an hour apart"]
    assert s.items[2].value() == "2:50:00" and "Merge" in labels(s)


def test_merge_from_the_detail(tmp_path):
    root, c, a, b = three(tmp_path)
    app = make(root)
    m = open_list(app)
    d = open_ride(app, m, b)
    to_row(app, d, "Merge with previous ride")
    key(app, I.KEY_C)
    s = app.top()
    key(app, I.KEY_C)                                      # Merge
    assert s.state == "working" and app.merge_job is s.job
    assert labels(s) == ["Merging rides", "Merging", "Cancel"]
    frames = 0
    seen = set()
    while app.merge_job is not None:
        app.clock.advance(33)
        app.frame()
        frames += 1
        seen.add(s.pct)
        # the UI task is asked for frames at the touch rate while it works
        assert s.animating or app.merge_job is None
        assert frames < 4000
    assert frames > 20 and len(seen) > 15                    # between frames, the bar moving
    assert not s.animating
    new = a + "-1"
    assert app.top() is s and s.state == "done"
    assert labels(s) == ["Rides merged", "Done"] and s.items[0].head == new + ".fit"
    assert s.items[s.sel].label == "Done"
    shot(app, "rides_merge_done")
    key(app, I.KEY_C)
    assert app.top() is m                                    # the merge screen and the detail closed
    assert [n for n in names(root) if n.endswith(".fit")] == sorted([c + ".fit", new + ".fit"])
    assert fit.check(path(root, new)) == (3900, 1)
    H.settle(app)
    assert [getattr(it, "rid", None) for it in m.items] == [None, new, c]
    h = app.history
    assert h.count() == 2 and h.find(new)["timer"] == 3900 and h.find(new)["elapsed"] == 4200
    week = h.totals(NOW, 0)[0]
    assert week[1] == 2 and week[3] == 3900 + 900             # rides, moving time: once each
    from c706.link.store import RideStore
    rows = RideStore(root).rows()[0]
    assert [r["id"] for r in rows] == [c, new] and rows[1]["parts"] == [a, b]
    # the merged ride opens like any other, with its graphs
    d = open_ride(app, m, new)
    assert d.items[0].label == "Wed 30 Dec 2026" and "Heart rate" in labels(d)


def test_progress_golden(tmp_path):
    root, c, a, b = three(tmp_path)
    app = make(root)
    app.push(RM.MergeScreen(app, [a, b]))
    s = app.top()
    s.start()
    s.refresh()
    for _ in range(90):
        s.job.step()
    s.pct = int(s.job.progress() * 100)
    assert 20 < s.pct < 60
    s.tick = lambda now: None                              # hold it there for the picture
    s.full = True
    shot(app, "rides_merge_progress")
    s.job.cancel()


def test_cancel_and_back_leave_the_rides(tmp_path):
    root, c, a, b = three(tmp_path)
    app = make(root)
    before = names(root)
    app.push(RM.MergeScreen(app, [a, b]))
    s = app.top()
    key(app, I.KEY_C)
    for _ in range(5):
        app.clock.advance(33)
        app.frame()
    assert a + "-1.fit.mrg" in names(root)
    to_row(app, s, "Cancel")
    key(app, I.KEY_C)
    assert app.merge_job is None and names(root) == before
    assert app.top() is s and s.state == "ask" and "Merge" in labels(s)   # the question again
    assert app.banner is None                                # nothing to announce
    to_row(app, s, "Merge")
    key(app, I.KEY_C)
    for _ in range(5):
        app.clock.advance(33)
        app.frame()
    key(app, I.KEY_A)                                        # back while it runs
    assert app.merge_job is None and names(root) == before


def test_failure_says_why_and_that_the_rides_are_unchanged(tmp_path):
    root, c, a, b = three(tmp_path)
    with open(path(root, b), "r+b") as f:
        f.seek(9000)
        f.write(b"\x55")
    app = make(root)
    before = names(root)
    app.push(RM.MergeScreen(app, [a, b]))
    s = app.top()
    key(app, I.KEY_C)
    run(app)
    assert app.top() is s and s.state == "failed"
    assert labels(s) == ["Not merged", b + ".fit is damaged", "Close"]
    assert s.items[0].head == "The rides are unchanged"
    assert names(root) == before
    shot(app, "rides_merge_failed")
    key(app, I.KEY_C)                                        # Close
    assert app.top() is not s


def test_overlap_is_refused_on_the_confirmation(tmp_path):
    root = str(tmp_path)
    a = whole(root, T0, 600)
    b = whole(root, T0 + 300, 600)
    app = make(root)
    app.push(RM.MergeScreen(app, [a, b]))
    s = app.top()
    assert labels(s)[-2:] == ["These rides overlap in time", "Close"] and "Merge" not in labels(s)
    s.start()
    assert s.job is None


def test_menu_timeout_does_not_stop_a_merge_during_a_ride(tmp_path):
    root, c, a, b = three(tmp_path)
    app = make(root)
    app.settings.set("menu_timeout_s", 1)
    H.ride(app, 5)                                           # a ride is on: menus time out
    app.push(RM.MergeScreen(app, [a, b]))
    s = app.top()
    key(app, I.KEY_C)
    assert s.keep_open
    frames = 0
    while app.merge_job is not None:
        app.clock.advance(250)                               # far past the timeout
        app.frame()
        frames += 1
        assert frames < 4000
    assert frames > 8 and app.top() is s and s.state == "done" and not s.keep_open
    assert fit.check(path(root, a + "-1")) == (3900, 1)
    assert app.ride.state == "running" and app.recorder.recording()


def test_one_merge_at_a_time(tmp_path):
    """A second confirmation opened over a running merge (a prompt could do
    that) cannot start another: the first goes on when it shows again."""
    root = str(tmp_path)
    c = whole(root, T0 - 3600, 300)
    a = cut(root, T0, 2400)
    b = whole(root, T0 + 2700, 1500)
    app = make(root)
    app.push(RM.MergeScreen(app, [a, b]))
    first = app.top()
    key(app, I.KEY_C)
    for _ in range(5):
        app.clock.advance(33)
        app.frame()
    assert app.merge_job is first.job
    assert not RM.prompt(app, [c, a], "x", "y") and app.popup is None   # no prompt meanwhile
    app.push(RM.MergeScreen(app, [c, a]))
    second = app.top()
    key(app, I.KEY_C)                                        # Merge
    assert second.job is None and second.state == "failed"
    assert labels(second) == ["Not merged", "Another merge is running", "Close"]
    assert app.merge_job is first.job
    key(app, I.KEY_C)                                        # Close
    assert app.top() is first
    run(app)
    assert first.state == "done"
    assert sorted(n for n in names(root) if n.endswith(".fit")) == [c + ".fit", a + "-1.fit"]


def test_power_off_stops_a_merge(tmp_path):
    root, c, a, b = three(tmp_path)
    app = make(root)
    before = names(root)
    app.push(RM.MergeScreen(app, [a, b]))
    key(app, I.KEY_C)
    for _ in range(5):
        app.clock.advance(33)
        app.frame()
    j = app.merge_job
    assert j is not None
    app.power_off()
    assert app.merge_job is None and j.state == "failed" and names(root) == before


# ---- prompts -----------------------------------------------------------------------------------

def test_prompt_after_a_ride_that_follows_a_recovered_one(tmp_path):
    root, c, a, b = three(tmp_path)
    app = make(root)
    assert not RM.after_ride(app, b)                         # nothing was recovered at this start
    app.recovered = [path(root, a)]
    assert not RM.after_ride(app, a) and not RM.after_ride(app, c)
    assert RM.after_ride(app, b)
    p = app.popup
    assert isinstance(p, Confirm) and p.title == "This ride is in 2 parts"
    assert p.text == "The ride before it was cut off 0:05:00 earlier. Merge them?"
    assert p.ok_label == "C Merge" and p.cancel_label == "A Later"
    shot(app, "rides_merge_prompt")
    key(app, I.KEY_C)
    s = app.top()
    assert isinstance(s, RM.MergeScreen) and s.ids == [a, b] and app.merge_job is None
    assert "Merge" in labels(s)                              # the details, then the choice
    app.pop()
    assert RM.after_ride(app, b)
    key(app, I.KEY_A)                                        # Later
    assert app.popup is None and not isinstance(app.top(), RM.MergeScreen)


def test_finish_ride_asks_after_a_recovered_ride(tmp_path):
    root = str(tmp_path)
    a = cut(root, NOW - 900, 600)
    app = make(root)
    app.recovered = [path(root, a)]
    H.ride(app, 120)
    app.finish_ride(True)
    assert isinstance(app.top(), S.SummaryScreen) and app.top().title == "Ride saved"
    p = app.popup
    assert isinstance(p, Confirm) and p.title == "This ride is in 2 parts"
    key(app, I.KEY_C)
    s = app.top()
    assert isinstance(s, RM.MergeScreen) and s.ids[0] == a
    key(app, I.KEY_C)
    run(app)
    assert app.top() is s and s.state == "done"
    key(app, I.KEY_C)                                        # Done
    assert isinstance(app.top(), S.SummaryScreen)             # back on the summary
    assert [n for n in names(root) if n.endswith(".fit")] == [a + "-1.fit"]
    assert fit.check(path(root, a + "-1")) == (720, 1)


def test_no_prompt_at_power_off_or_for_an_older_ride(tmp_path):
    root = str(tmp_path)
    a = cut(root, NOW - 900, 600)
    app = make(root)
    app.recovered = [path(root, a)]
    H.ride(app, 60)
    app.power_off()
    assert app.popup is None
    root2 = str(tmp_path / "far")
    a2 = cut(root2, NOW - 86400, 600)
    app2 = make(root2)
    app2.recovered = [path(root2, a2)]
    H.ride(app2, 60)
    app2.finish_ride(True)
    assert app2.popup is None                                # a day apart


def test_prompt_after_the_repair_of_a_reopened_ride(tmp_path, monkeypatch):
    root = str(tmp_path)
    a, b, _ = reopened(root, monkeypatch)
    monkeypatch.undo()
    app = make(root)
    assert not RM.after_repair(app, [path(root, b)])
    assert RM.after_repair(app, [path(root, a)])
    p = app.popup
    assert p.title == "A ride is in 2 parts" and p.text == "Storage failed during it. Merge the parts?"
    key(app, I.KEY_C)
    s = app.top()
    assert isinstance(s, RM.MergeScreen) and s.ids == [a, b]
    key(app, I.KEY_C)
    run(app)
    assert [n for n in names(root) if n.endswith(".fit")] == [a + "-1.fit"]
    assert not history.tail_summary(path(root, a + "-1"), a + "-1")["gaps"]


def test_recover_task_asks_after_the_repair(tmp_path, monkeypatch):
    import asyncio
    from c706 import main
    root = str(tmp_path)
    monkeypatch.setattr(recorder, "MAX_PENDING", 2000)
    import test_ride_merge as TM
    sf = TM._faults(monkeypatch)
    clk, tel, r, rec = TM._ride(root, T0)
    r.start()
    for i in range(400):
        sf.full = 100 <= i < 200
        TM._tick(clk, tel, r, i)
    r.stop()
    monkeypatch.undo()
    monkeypatch.setattr(main, "RECOVER_DELAY_MS", 0)
    app = make(root)
    app.full_renders = 1
    done = asyncio.run(main.recover_task(app, main.pending_parts(root)))
    assert len(done) == 1
    assert app.popup is not None and app.popup.title == "A ride is in 2 parts"


# ---- unreadable parts --------------------------------------------------------------------------

def bad(root, name, size):
    with open(os.path.join(root, recorder.RIDES_DIR, name), "wb") as f:
        f.write(b"\xa5" * size)


def test_unreadable_parts_are_listed_and_deleted(tmp_path):
    root, c, a, b = three(tmp_path)
    bad(root, "20261228-081500.fit.bad", 412345)
    bad(root, "20261130-173000-1.fit.bad", 5000)
    app = make(root)
    m = open_list(app)
    assert labels(m)[:2] == ["Totals", "Unreadable parts"]
    assert m.items[1].sub == "2 files \u00b7 408 KB"
    shot(app, "rides_list_unreadable")
    m.sel = 1
    key(app, I.KEY_C)
    s = app.top()
    assert isinstance(s, RM.BadList) and s.title == "Unreadable parts"
    assert labels(s) == ["Ride files that could not be read", "30 Nov 2026 17:30",
                         "28 Dec 2026 08:15"]
    assert [it.value() for it in s.items[1:]] == ["5 KB", "403 KB"]
    shot(app, "rides_unreadable_parts")
    to_row(app, s, "28 Dec 2026 08:15")
    key(app, I.KEY_C)
    p = app.popup
    assert isinstance(p, Confirm) and p.title == "Delete this file?"
    assert p.text == "20261228-081500.fit.bad"
    key(app, I.KEY_A)                                        # Cancel keeps it
    assert "20261228-081500.fit.bad" in names(root)
    key(app, I.KEY_C)
    key(app, I.KEY_C)                                        # Delete
    assert "20261228-081500.fit.bad" not in names(root)
    assert app.top() is s and labels(s) == ["Ride files that could not be read",
                                            "30 Nov 2026 17:30"]
    assert app.banner.title == "File deleted"
    to_row(app, s, "30 Nov 2026 17:30")
    key(app, I.KEY_C)
    key(app, I.KEY_C)
    assert labels(s)[1:] == ["None"]
    key(app, I.KEY_A)
    H.settle(app)
    assert app.top() is m and labels(m)[:2] != ["Totals", "Unreadable parts"]
    # the rides are untouched
    assert [n for n in names(root) if n.endswith(".fit")] == sorted(
        [c + ".fit", a + ".fit", b + ".fit"])


def test_no_row_without_unreadable_parts(tmp_path):
    root, c, a, b = three(tmp_path)
    app = make(root)
    m = open_list(app)
    assert "Unreadable parts" not in labels(m)


def test_remove_bad_takes_only_bad_files(tmp_path):
    root, c, a, b = three(tmp_path)
    bad(root, "20261228-081500.fit.bad", 100)
    for name in (a + ".fit", "../" + a + ".fit.bad", "history.bin", ".fit.bad/x"):
        assert not history.remove_bad(root, name)
    assert history.remove_bad(root, "20261228-081500.fit.bad")
    assert history.bad_files(root) == [] and len(history.finished(root)) == 3
