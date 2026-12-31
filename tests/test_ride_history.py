# SPDX-License-Identifier: GPL-3.0-or-later
"""Ride history (c706.record.history, docs/design/telemetry.md "Ride
history"): summaries from the FIT session and from the records, the catalog
file (append, torn tail, duplicates, vanished and changed files, damage),
the background work, totals, and the app saving a summary with every ride.
All rides are synthetic."""

import asyncio
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "src"))
sys.path.insert(0, HERE)

import pytest  # noqa: E402

from c706 import compat  # noqa: E402
from c706.compat import ManualClock  # noqa: E402
from c706.record import history, recorder  # noqa: E402
from c706.telemetry.profile import Profile  # noqa: E402
from test_telemetry_ride import Sim, schedule  # noqa: E402

UTC_TUE = 1798538400        # 2026-12-29 10:00:00 UTC, a Tuesday


def rides_dir(root):
    return os.path.join(str(root), "c706", "rides")


def record(root, seconds=900, tz=60, ftp=250, start=None, stop=True, power=True):
    """A synthetic ride recorded by the real recorder; -> (sim, recorder)."""
    sim = Sim(Profile({"auto_lap_m": 5000, "tz_min": tz, "ftp": ftp}))
    if start is not None:
        sim.clock.set_utc(start)
    rec = recorder.Recorder(sim.tel, sim.ride, str(root))
    sim.ride.start()
    for s in schedule()[:seconds]:
        sim.step(*(s if power else (None,) + tuple(s[1:])))
    if stop:
        sim.ride.stop()
    return sim, rec


def summ(rid, dist=20000, moving=3600, asc=200, **kw):
    s = {"id": rid, "start": history.id_local(rid), "tz": 0, "dist": dist, "moving": moving,
         "timer": moving + 60, "elapsed": moving + 300, "ascent": asc, "descent": asc,
         "speed_avg": dist / float(moving), "speed_max": 14.0, "laps": 1, "size": 1000}
    s.update(kw)
    return s


def stub(root, s):
    """A stand-in .fit file of the summary's size (never parsed: its record exists)."""
    d = rides_dir(root)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, s["id"] + ".fit"), "wb") as f:
        f.write(b"\0" * s["size"])


# ---- summaries ------------------------------------------------------------------------------


def test_session_summary_equals_the_ride_totals(tmp_path):
    sim, rec = record(tmp_path)
    rid = os.path.basename(rec.last_path)[:-4]
    assert rid == "20260101-110000"                  # local time: UTC+1
    a = history.tail_summary(rec.last_path, rid)
    b = history.from_acc(sim.ride.total, sim.ride.laps_done, sim.profile, None, rid, 60,
                         sim.ride.types.type)
    b["size"] = os.path.getsize(rec.last_path)
    assert a == b
    assert a["tz"] == 60 and a["start"] == 1767261600 and a["timer"] == 900
    assert a["dist"] == int(sim.ride.total.dist_mm / 1000 + 0.5)
    assert a["power_avg"] == round(sim.ride.total.pwr_avg()) and a["np"] and a["work"]
    assert a["laps"] == sim.ride.laps_done == 2 and a["tss"] and a["if"]
    assert a["hr_max"] == sim.ride.total.hr_max and a["kcal"]
    assert not a["partial"]


def test_ride_without_power_has_no_power_figures(tmp_path):
    sim, rec = record(tmp_path, 300, power=False)
    a = history.tail_summary(rec.last_path, "x")
    assert a["power_avg"] is None and a["np"] is None and a["work"] is None


def test_records_scan_when_the_session_is_missing(tmp_path):
    sim, rec = record(tmp_path, 1500, stop=False)
    full = history.from_acc(sim.ride.total, sim.ride.laps_done + 1, None, None, "", 60)
    rec.close()                                      # cut off: header says 0 bytes, no session
    part = rec.path
    path = part[:-5]
    os.rename(part, path)
    os.remove(recorder.ck_path(part))
    rid = os.path.basename(path)[:-4]
    assert history.tail_summary(path, rid) is None
    d = history.Derive(path, rid, os.path.getsize(path))
    steps = 1
    while d.step():
        steps += 1
    s = d.result
    assert steps > 3                                 # BLOCK bytes per step
    assert s["partial"] and s["id"] == rid and s["tz"] == 60
    for k in ("dist", "timer", "moving", "power_avg", "power_max", "hr_avg", "hr_max", "laps",
              "cad_avg"):
        assert abs(s[k] - full[k]) <= 1, (k, s[k], full[k])
    assert s["start"] == sim.ride.total.start_utc


def test_derive_gives_up_on_a_file_that_is_not_fit(tmp_path):
    p = tmp_path / "x.fit"
    p.write_bytes(b"not a fit file at all" * 10)
    d = history.Derive(str(p), "20260101-100000", p.stat().st_size)
    while d.step():
        pass
    assert d.result is None


def test_pack_roundtrip_and_missing_values():
    s = history.from_session({}, None, "20261228-100000-2", None)
    r = history.unpack(history.pack(s))
    assert r == s
    s = summ("20261228-100000", power_avg=180, power_max=800, np=200, work=1300, hr_avg=140,
             hr_max=170, cad_avg=85, cad_max=115, kcal=1200, tss=95.3, route="Example loop",
             partial=True)
    s["if"] = 0.871
    r = history.unpack(history.pack(s))
    for k in s:
        if isinstance(s[k], float):
            assert abs(r[k] - s[k]) < 0.002, k
        else:
            assert r[k] == s[k], k
    assert len(history.pack(s)) == history.REC == struct.calcsize(history.FMT)


def test_route_names_are_cut_between_characters():
    name = "Col de la Croix-de-Fer \u00e9t\u00e9 loop"
    b = history._route_bytes(name)
    assert len(b) <= history.ROUTE_MAX
    b.decode()                                       # whole characters only
    r = history.unpack(history.pack(summ("20260101-100000", route=name)))
    assert name.startswith(r["route"])
    assert history._route_bytes("\u00e9" * 30) == ("\u00e9" * 12).encode()


def test_offset_from_the_id():
    st = history.id_local("20261228-100000") - 3600
    assert history.tz_from_id("20261228-100000", st) == 60
    assert history.tz_from_id("20261228-100000", st + 3600 + 5 * 3600 + 1800 + 20) == -330
    assert history.tz_from_id("20000101-000000", UTC_TUE) == 0       # no clock at the start
    assert history.tz_from_id("bad", UTC_TUE) == 0


# ---- the catalog -----------------------------------------------------------------------------


def test_backfill_newest_first_and_then_kept(tmp_path):
    for k in range(3):
        record(tmp_path, 120, start=1767261600 + k * 86400)
    h = history.History(str(tmp_path))
    h.hold()
    assert h.count() == 0 and h.pending() == 3
    clock = ManualClock()
    h.step(0, clock)                                 # one ride per step (session in the tail)
    assert h.count() == 1 and h.get(0)["id"] == "20260103-110000"
    h.catch_up()
    assert h.pending() == 0 and [h.get(k)["id"] for k in range(3)] == [
        "20260103-110000", "20260102-110000", "20260101-110000"]
    h.unhold()
    assert not h.loaded()
    h2 = history.History(str(tmp_path))
    h2.hold()
    assert h2.pending() == 0 and h2.count() == 3     # read from history.bin
    data = open(os.path.join(rides_dir(tmp_path), "history.bin"), "rb").read()
    assert data[:4] == b"C7H1" and len(data) == history.HEAD + 3 * history.REC
    ids = [data[history.HEAD + k * history.REC:][:15] for k in range(3)]
    assert ids == sorted(ids)                        # rewritten in order


def test_add_appends_and_a_torn_record_is_dropped(tmp_path):
    root = str(tmp_path)
    a = summ("20261201-080000")
    b = summ("20261202-080000", size=1200)
    stub(root, a)
    stub(root, b)
    h = history.History(root)
    h.add(a)                                         # not loaded: appended to the file
    h.add(b)
    path = os.path.join(rides_dir(root), "history.bin")
    assert os.path.getsize(path) == history.HEAD + 2 * history.REC
    with open(path, "ab") as f:
        f.write(history.pack(summ("20261203-080000"))[:40])      # power cut mid-append
    h.hold()
    assert h.count() == 2 and h.pending() == 0
    assert os.path.getsize(path) == history.HEAD + 2 * history.REC
    assert h.find("20261202-080000")["size"] == 1200


def test_duplicates_vanished_and_changed_files(tmp_path):
    root = str(tmp_path)
    sim, rec = record(tmp_path, 120)
    rid = os.path.basename(rec.last_path)[:-4]
    gone = summ("20251130-080000")
    h = history.History(root)
    s = history.tail_summary(rec.last_path, rid)
    s["route"] = "Canal path"
    h.add(s)
    s2 = dict(s)
    s2["route"] = "Canal path, second"
    h.add(s2)                                        # a duplicate: the last one counts
    h.add(gone)                                      # its file is not there
    h.hold()
    assert h.count() == 1 and h.find(rid)["route"] == "Canal path, second"
    assert h.find(gone["id"]) is None
    h.unhold()
    with open(rec.last_path, "ab") as f:             # the file changed under the record
        f.write(b"\0" * 10)
    h.hold()
    assert h.count() == 0 and h.pending() == 1
    h.catch_up()
    r = h.find(rid)
    assert r["size"] == os.path.getsize(rec.last_path) and r["route"] == "Canal path, second"


def test_damaged_catalog_is_rebuilt_and_tmp_is_used(tmp_path):
    root = str(tmp_path)
    record(tmp_path, 120)
    path = os.path.join(rides_dir(root), "history.bin")
    with open(path, "wb") as f:
        f.write(b"garbage" * 30)
    h = history.History(root)
    h.hold()
    assert h.pending() == 1
    h.catch_up()
    assert h.count() == 1
    h.unhold()
    os.rename(path, path + ".tmp")                   # the window inside compat.rename
    h.hold()
    assert h.count() == 1 and h.pending() == 0


def test_forget_with_and_without_the_records_loaded(tmp_path):
    root = str(tmp_path)
    for rid in ("20261201-080000", "20261202-080000", "20261203-080000"):
        s = summ(rid)
        stub(root, s)
        history.History(root).add(s)
    h = history.History(root)
    h.forget("20261202-080000")                      # file rewritten without it
    h.hold()
    assert [h.get(k)["id"] for k in range(h.count())] == ["20261203-080000", "20261201-080000"]
    v = h.version
    h.forget("20261203-080000")
    assert h.version != v and h.count() == 1
    h.unhold()
    h.hold()
    assert h.count() == 1


def test_rides_being_recorded_are_not_listed(tmp_path):
    root = str(tmp_path)
    s = summ("20261201-080000")
    stub(root, s)
    open(os.path.join(rides_dir(root), "20261201-080000.fit.part"), "wb").close()
    h = history.History(root)
    h.hold()
    assert h.pending() == 0 and h.count() == 0


def test_listdir_sizes(tmp_path):
    (tmp_path / "a.fit").write_bytes(b"12345")
    (tmp_path / "sub").mkdir()
    assert compat.listdir_sizes(str(tmp_path)) == [("a.fit", 5)]
    assert compat.listdir_sizes(str(tmp_path / "missing")) == []


# ---- totals ---------------------------------------------------------------------------------------


def test_totals_by_week_month_year(tmp_path):
    root = str(tmp_path)
    rows = [summ("20261228-060000", 10000, 1000, 10),          # Monday: this week
            summ("20261227-230000", 20000, 2000, 20),          # Sunday: last week, this month
            summ("20261130-080000", 40000, 4000, 40),          # last month
            summ("20260101-000000", 80000, 8000, 80),          # this year
            summ("20251231-235900", 160000, 16000, 160)]       # last year
    rows[1]["tz"] = -60          # 23:00 local on Sunday is Monday 00:00 UTC: still Sunday
    rows[1]["start"] = history.id_local(rows[1]["id"]) + 3600
    h = history.History(root)
    for s in rows:
        stub(root, s)
        h.add(s)
    h.hold()
    t = dict((r[0], r[1:]) for r in h.totals(UTC_TUE, 0))
    assert t["week"] == (1, 10000, 1000, 10)
    assert t["month"] == (2, 30000, 3000, 30)
    assert t["year"] == (4, 150000, 15000, 150)
    assert t["all"] == (5, 310000, 31000, 310)
    t = dict((r[0], r[1:]) for r in h.totals(None, 0))       # no clock: only "all"
    assert t["week"][0] == 0 and t["all"][0] == 5
    # a rider east of UTC: Monday 00:30 local is still Sunday in UTC
    t = dict((r[0], r[1:]) for r in h.totals(history.id_local("20261228-003000") - 3600, 60))
    assert t["week"][0] == 1


# ---- the app --------------------------------------------------------------------------------------


@pytest.fixture
def app(tmp_path):
    import test_ui_helpers as H
    if not H.HAVE_GFX:
        pytest.skip(H.GFX_ERROR)
    return H.make_app(tmp_path)


def test_saved_ride_gets_its_summary_with_the_route(app):
    import test_ui_helpers as H
    app.ride.start()
    app._route_name = lambda: "Canal path"
    H.ride(app, 200, start=False)
    app.finish_ride(True)
    s = app.top().summary
    assert s["route"] == "Canal path" and s["id"] == "20260101-100000" and s["size"]
    h = history.History(app.root)
    h.hold()
    r = h.find(s["id"])
    assert r["route"] == "Canal path" and r["dist"] == s["dist"] and r["timer"] == 200
    assert r["power_avg"] == s["power_avg"] and h.pending() == 0


def test_discarded_ride_leaves_no_summary(app):
    import test_ui_helpers as H
    H.ride(app, 30)
    app.finish_ride(False)
    assert not os.path.exists(os.path.join(rides_dir(app.root), "history.bin"))


def test_summary_write_failure_is_caught_up_later(app, monkeypatch):
    import test_ui_helpers as H
    H.ride(app, 60)

    def fail(s):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(app.history, "add", fail)
    app.finish_ride(True)
    assert app.top().title == "Ride saved"
    monkeypatch.undo()
    h = app.history
    h.hold()
    assert h.pending() == 1
    h.catch_up()
    assert h.count() == 1 and h.get(0)["timer"] == 60


def test_history_task_after_the_repair(tmp_path):
    import test_ui_helpers as H
    if not H.HAVE_GFX:
        pytest.skip(H.GFX_ERROR)
    record(tmp_path, 120)
    record(tmp_path, 120, start=1767261600 + 86400)
    app = H.make_app(tmp_path)
    app.powered_off = False
    from c706 import main

    async def go():
        async def repair():
            return []
        t = asyncio.ensure_future(repair())
        return await main.history_task(app, t, delay_ms=0, pause_ms=0)
    assert asyncio.run(go()) == 2
    assert not app.history.loaded()                  # let go after the work
    h = history.History(app.root)
    h.hold()
    assert h.count() == 2 and h.pending() == 0


def test_altitude_and_temperature_fields_and_older_records(tmp_path):
    sim, rec = record(tmp_path, 300)
    a = history.tail_summary(rec.last_path, "x")
    t = sim.ride.total
    assert a["ext"] and a["alt_max"] == int(t.alt_max + 0.5) and a["temp_avg"] == round(t.temp_avg())
    r = history.unpack(history.pack(a))
    assert (r["alt_max"], r["temp_avg"], r["temp_max"]) == (a["alt_max"], a["temp_avg"],
                                                             a["temp_max"])
    old = bytearray(history.pack(a))
    old[26] &= ~history.FLAG_EXT                     # as written before the fields existed
    old[100:104] = b"\0\0\0\0"
    r = history.unpack(old)
    assert not r["ext"] and r["alt_max"] is None and r["temp_avg"] is None
    none = history.unpack(history.pack(history.from_session({}, None, "y", 1)))
    assert none["ext"] and none["alt_max"] is None and none["temp_max"] is None
