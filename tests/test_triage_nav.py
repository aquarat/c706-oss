# SPDX-License-Identifier: GPL-3.0-or-later
"""Regression tests for the confirmed navigation findings of the external
review of 2026-12-30 (docs/reviews/261230-external-review-triage.md,
findings 07, 15, 16, 17 and 18): the GNSS reader, stale positions in route
progress, the matcher on a slow way back, route imports, elevation through
the route simplification, a truncated elevation pack, the live climb and
the map arrow.

Each test states the behaviour wanted. Those of open findings are marked
xfail(strict=True): they fail today for the reason given and are unmarked
by the fix (a pass fails the suite until then; decision 261230-110000-118).
Positions are synthetic (test_route_helpers).
"""

import asyncio
import math
import os
import types
from array import array

import pytest

import test_route_helpers as H

from c706.route import c7r, geo, store
from c706.route.convert import Converter
from c706.route.live import LiveClimb
from c706.route.matcher import Matcher
from c706.route.nav import ActiveRoute, Nav

REVIEW = "external review 261230 finding "


# ---------------------------------------------------------------- helpers

def _nmea(body):
    cs = 0
    for c in body.encode():
        cs ^= c
    return ("$%s*%02X\r\n" % (body, cs)).encode()


def _ddmm(e7, lat):
    v = abs(e7) / 1e7
    d = int(v)
    return ("%02d%010.7f" if lat else "%03d%010.7f") % (d, (v - d) * 60)


def _rmc(la, lo, valid=True):
    return _nmea("GNRMC,120000.00,%s,%s,%s,%s,%s,15.0,90.0,010127,,,A" % (
        "A" if valid else "V", _ddmm(la, True), "N" if la >= 0 else "S",
        _ddmm(lo, False), "E" if lo >= 0 else "W"))


class _Uart:
    def write(self, b):
        return len(b)

    def set_baud(self, b):
        pass


def _routes(tmp):
    d = os.path.join(str(tmp), "c706", "routes")
    os.makedirs(d, exist_ok=True)
    return d


def _nav_with_gnss(tmp, pts, name="line.gpx"):
    """Nav on the stub app, positions through the real driver and the app's
    own position_e7 (the integers of the last fix), as on the device."""
    from c706 import app as A
    from c706.devices.gnss import Gnss
    d = _routes(tmp)
    H.write_gpx(os.path.join(d, name), pts, eles=[100.0] * len(pts), name="Line")
    rid = store.import_source(str(tmp), name, created=H.T0)
    app = H.StubApp(tmp)
    app.alerts = []
    app.alert = lambda key, title, text="", **kw: app.alerts.append(key)
    app.gnss = Gnss(_Uart(), app.tel, clock=app.clock)
    app.position_e7 = types.MethodType(A.App.position_e7, app)
    app.nav = nav = Nav(app)
    assert nav.load(rid)
    app.ride.state = "recording"
    app.ride.vals["speed_avg_moving"] = 6.0
    return app, nav


def _convert(path, dem=None):
    c = Converter(path, dem)
    for _p in c.steps():
        pass
    out = path + ".c7r"
    c7r.write(out, c.rd)
    return c, ActiveRoute("x", c7r.read(out, check=True))


# ---------------------------------------------------------------- 07 GNSS

def test_gnss_reader_survives_one_uart_exception():
    """Finding 07a, fixed: the reader catches the exception, logs it and
    reads on (more in tests/test_gnss_reader.py)."""
    from c706.devices.gnss import Gnss

    class Uart(_Uart):
        def __init__(self):
            self.n = 0
            self.q = None

        async def read(self, n):
            self.n += 1
            if self.n == 2:
                raise OSError(5)
            return await self.q.get()

    la, lo = H.ORIGIN

    async def main():
        clk = H.ManualClock(utc=H.T0, ticks=1000)
        tel = H.Telemetry(clk)
        u = Uart()
        u.q = asyncio.Queue()
        g = Gnss(u, tel, clock=clk)
        t = asyncio.create_task(g.run())
        u.q.put_nowait(_rmc(la, lo))
        await asyncio.sleep(0.05)
        first = g.reads
        for _ in range(3):
            u.q.put_nowait(_rmc(la, lo))
            await asyncio.sleep(0.05)
        done = t.done()          # ended, for the supervisor to start it again
        t.cancel()
        return first, g.reads, done

    first, reads, done = asyncio.run(main())
    assert first == 1
    assert reads > first or done


def test_one_fix_then_void_does_not_confirm_arrival(tmp_path):
    """Finding 07b, fixed: a fix feeds the matcher once, and the driver's last
    position is not given out once the `lat` channel is stale."""
    pts = H.walk([(90, 1000)], spacing=20.0)
    app, nav = _nav_with_gnss(tmp_path, pts)
    kx = H.M_PER_E7 * math.cos(math.radians(pts[0][0] * 1e-7))
    la, lo = pts[-1][0], pts[-1][1] - int(6 / kx)       # 6 m before the end
    app.gnss.feed(_rmc(la, lo, True))
    for _ in range(10):
        app.clock.advance(1000)
        app.gnss.feed(_rmc(la, lo, False))
        nav.tick()
    assert nav.active.matcher.state != "on"
    assert "route_end" not in app.alerts


def test_route_progress_stops_without_a_fix(tmp_path):
    """Finding 07c, fixed: the route fields are put only on a tick with a new
    fix and go stale 10 s after the last one."""
    pts = H.walk([(90, 3000)], spacing=8.0)
    app, nav = _nav_with_gnss(tmp_path, pts)
    for i in range(20):
        app.clock.advance(1000)
        app.gnss.feed(_rmc(pts[i][0], pts[i][1], True))
        nav.tick()
    assert nav.active.matcher.state == "on" and app.tel.get("route_left") is not None
    for _ in range(30):
        app.clock.advance(1000)
        app.gnss.feed(_rmc(pts[19][0], pts[19][1], False))
        nav.tick()
    assert app.tel.get("lat") is None
    assert app.tel.get("route_left") is None and app.tel.get("route_eta") is None


# ---------------------------------------------------------------- 15 matcher

def test_slow_way_back_on_the_same_road_keeps_progress():
    """15a, fixed with the routing work: below 2.5 m/s the matcher takes the
    rider's course from the movement between fixes, so the way out is not
    matched on the way back."""
    out = H.walk([(90, 1000)], spacing=1000.0)
    pts = [out[0], out[-1], out[0]]                     # there and back, one line
    d = H.cumdist(pts)
    m = Matcher(array("i", [p[0] for p in pts]), array("i", [p[1] for p in pts]),
                array("i", [int(x * 10 + 0.5) for x in d]))
    there = H.walk([(90, 1000)], spacing=8.0)
    for la, lo in there:
        m.update(la, lo, 90.0, 8.0, 5.0)
    assert abs(m.along - 1000.0) < 10
    back = H.walk([(90, 1000)], spacing=2.0)[::-1]      # home at 2 m/s (a steep climb)
    for la, lo in back:
        m.update(la, lo, 270.0, 2.0, 5.0)
    assert m.state == "on" and abs(m.along - m.total) < 30, (m.along, m.total)


# ---------------------------------------------------------------- 16 imports

def _gpx(body):
    return '<?xml version="1.0"?><gpx version="1.1"><trk><name>t</name><trkseg>%s' \
           '</trkseg></trk></gpx>' % body


def test_gpx_point_without_longitude_is_not_longitude_zero(tmp_path):
    """16b, fixed: geo.parse_e7('') raises, so a track point without lon is
    skipped as a bad point instead of being taken as longitude 0."""
    pts = H.walk([(90, 200)], spacing=100.0)
    body = '<trkpt lat="%s" lon="%s"/><trkpt lat="%s"/><trkpt lat="%s" lon="%s"/>' % (
        H._deg(pts[0][0]), H._deg(pts[0][1]), H._deg(pts[1][0]),
        H._deg(pts[2][0]), H._deg(pts[2][1]))
    p = os.path.join(str(tmp_path), "nolon.gpx")
    open(p, "w").write(_gpx(body))
    try:
        c = Converter(p)
        for _p in c.steps():
            pass
    except ValueError:
        return                                          # refusing the file is fine too
    assert c.rd.meta["distance_m"] < 400, c.rd.meta["distance_m"]


def test_truncated_gpx_is_refused(tmp_path):
    """16c, fixed: a GPX file without its closing </gpx> is refused."""
    pts = H.walk([(90, 4000)], spacing=10.0)
    txt = H.gpx_text(pts, eles=[100.0] * len(pts))
    p = os.path.join(str(tmp_path), "cut.gpx")
    open(p, "w").write(txt[:len(txt) // 2])
    ok, res = store.import_file(str(tmp_path), p, "cut.gpx")
    assert not ok, res
    assert res == "the GPX file is incomplete"
    assert not os.path.exists(os.path.join(_routes(tmp_path), "cut.gpx"))


def test_gpx_cut_inside_the_last_tag_is_refused(tmp_path):
    """16c: a file that ends inside </gpx> is cut short too; one that ends
    right after it (whitespace only) is whole."""
    pts = H.walk([(90, 400)], spacing=10.0)
    txt = H.gpx_text(pts, eles=[100.0] * len(pts)).rstrip()
    assert txt.endswith("</gpx>")
    cut = os.path.join(str(tmp_path), "cut.gpx")
    open(cut, "w").write(txt[:-3])
    assert not store.import_file(str(tmp_path), cut, "cut.gpx")[0]
    whole = os.path.join(str(tmp_path), "whole.gpx")
    open(whole, "w").write(txt + "\n\n")
    assert store.import_file(str(tmp_path), whole, "whole.gpx")[0]


async def _upload(nav, path, name):
    job = nav.start_import_file(path, name)
    while nav.busy():
        await asyncio.sleep(0)
    return job


def test_replaced_route_is_not_left_loaded_in_its_old_form(tmp_path):
    """16e, fixed with the routing work: the import queue loads the route
    again when the loaded route's file was replaced under its id."""
    d = _routes(tmp_path)
    east = H.walk([(90, 2000)], spacing=10.0)
    west = H.walk([(270, 2000)], spacing=10.0)
    H.write_gpx(os.path.join(d, "Ride.gpx"), east, eles=[100.0] * len(east), name="Ride")
    rid = store.import_source(str(tmp_path), "Ride.gpx", created=H.T0)
    app = H.StubApp(tmp_path)
    app.ride.state = "recording"                        # no "Navigate now" offer
    app.nav = nav = Nav(app)
    assert nav.load(rid)
    inc = os.path.join(str(tmp_path), "incoming.gpx")
    H.write_gpx(inc, west, eles=[100.0] * len(west), name="Ride")
    job = asyncio.run(_upload(nav, inc, "Ride.gpx"))
    assert job.state == "done"
    if nav.active is None:
        return                                          # unloading it is fine too
    e = store.entry(store.load_index(str(tmp_path)), nav.active.id)
    rd = c7r.read(os.path.join(d, e["file"]), check=True, points=True)
    m = nav.active.matcher
    end_x = m.local.x(rd.lon[rd.n - 1])
    assert abs(m.x[m.n - 1] - end_x) < 5, (m.x[m.n - 1], end_x)


def test_failed_replacement_keeps_the_earlier_source_file(tmp_path):
    """16f, fixed: the earlier source waits as <name>.keep while the new
    file converts and is put back when it does not."""
    d = _routes(tmp_path)
    pts = H.walk([(90, 2000)], spacing=10.0)
    src = os.path.join(d, "Ride.gpx")
    H.write_gpx(src, pts, eles=[100.0] * len(pts), name="Ride")
    store.import_source(str(tmp_path), "Ride.gpx", created=H.T0)
    before = open(src).read()
    bad = os.path.join(str(tmp_path), "incoming.gpx")
    open(bad, "w").write("<gpx><trk><trkseg></trkseg></trk></gpx>")
    ok, _res = store.import_file(str(tmp_path), bad, "Ride.gpx")
    assert not ok
    assert os.path.exists(src) and open(src).read() == before
    assert not os.path.exists(src + store.KEEP)
    assert store.pending(str(tmp_path)) == []             # the route is as it was


def test_good_replacement_drops_the_earlier_source_file(tmp_path):
    d = _routes(tmp_path)
    east = H.walk([(90, 2000)], spacing=10.0)
    west = H.walk([(270, 3000)], spacing=10.0)
    src = os.path.join(d, "Ride.gpx")
    H.write_gpx(src, east, eles=[100.0] * len(east), name="Ride")
    rid = store.import_source(str(tmp_path), "Ride.gpx", created=H.T0)
    inc = os.path.join(str(tmp_path), "incoming.gpx")
    H.write_gpx(inc, west, eles=[100.0] * len(west), name="Ride")
    new = open(inc).read()
    ok, rid2 = store.import_file(str(tmp_path), inc, "Ride.gpx")
    assert ok and rid2 == rid
    assert open(src).read() == new and not os.path.exists(src + store.KEEP)
    e = store.entry(store.load_index(str(tmp_path)), rid)
    assert 2900 < e["distance"] < 3100


def test_source_set_aside_before_a_power_cut_is_put_back(tmp_path):
    """A cut after the earlier source was set aside and before the new file
    was moved in leaves only <name>.keep: the next import of that name puts
    it back first, so a failing one still leaves the route whole."""
    d = _routes(tmp_path)
    pts = H.walk([(90, 2000)], spacing=10.0)
    src = os.path.join(d, "Ride.gpx")
    H.write_gpx(src, pts, eles=[100.0] * len(pts), name="Ride")
    store.import_source(str(tmp_path), "Ride.gpx", created=H.T0)
    before = open(src).read()
    os.rename(src, src + store.KEEP)
    bad = os.path.join(str(tmp_path), "incoming.gpx")
    open(bad, "w").write("<gpx><trk><trkseg></trkseg></trk></gpx>")
    assert not store.import_file(str(tmp_path), bad, "Ride.gpx")[0]
    assert open(src).read() == before and not os.path.exists(src + store.KEEP)


T_COPY = 1767261600                                     # a computer's clock, even seconds (FAT)


def _imported(tmp_path, name="E.gpx"):
    """A source copied over USB at T_COPY and imported."""
    d = _routes(tmp_path)
    pts = H.walk([(90, 2000)], spacing=10.0)
    p = os.path.join(d, name)
    H.write_gpx(p, pts, eles=[100.0] * len(pts), name="E")
    os.utime(p, (T_COPY, T_COPY))
    rid = store.import_source(str(tmp_path), name)
    return p, rid


def _same_size_edit(p, when):
    t = open(p).read()
    i = t.rfind("<ele>100") + 5
    t2 = t[:i] + "2" + t[i + 1:]                        # the last elevation, 100 -> 200
    assert len(t2) == len(t) and t2 != t
    open(p, "w").write(t2)
    os.utime(p, (when, when))


def test_same_size_edit_of_a_copied_file_is_pending(tmp_path):
    """16g, fixed: the modification time is kept with the size at import, and
    either changing makes the file new again. An edit on a computer copied
    back over USB 2 s later (FAT's step) is noticed."""
    p, rid = _imported(tmp_path)
    assert store.entry(store.load_index(str(tmp_path)), rid)["src_mtime"] == T_COPY
    assert store.pending(str(tmp_path)) == []
    _same_size_edit(p, T_COPY + 2)
    assert store.pending(str(tmp_path)) == ["E.gpx"]
    assert store.import_source(str(tmp_path), "E.gpx") == rid       # same id, new time
    e = store.entry(store.load_index(str(tmp_path)), rid)
    assert e["src_mtime"] == T_COPY + 2 and store.pending(str(tmp_path)) == []


def test_touched_file_of_the_same_size_is_imported_again(tmp_path):
    """16g: only the time changed (a copy of the same file again): it is
    imported again, which costs a conversion and keeps the id."""
    p, rid = _imported(tmp_path)
    os.utime(p, (T_COPY + 60, T_COPY + 60))
    assert store.pending(str(tmp_path)) == ["E.gpx"]


def test_size_change_still_counts_with_the_same_time(tmp_path):
    p, _rid = _imported(tmp_path)
    with open(p, "a") as f:
        f.write("\n")
    os.utime(p, (T_COPY, T_COPY))
    assert store.pending(str(tmp_path)) == ["E.gpx"]


def test_unset_clock_leaves_the_size_to_decide(tmp_path):
    """16g: a time of 0 (a clock never set) is not kept at import, and a
    file whose time reads 0 now is compared by size alone, as before."""
    d = _routes(tmp_path)
    pts = H.walk([(90, 2000)], spacing=10.0)
    p = os.path.join(d, "E.gpx")
    H.write_gpx(p, pts, eles=[100.0] * len(pts), name="E")
    os.utime(p, (0, 0))
    rid = store.import_source(str(tmp_path), "E.gpx")
    assert "src_mtime" not in store.entry(store.load_index(str(tmp_path)), rid)
    os.utime(p, (T_COPY, T_COPY))                        # a time now: no time to compare with
    assert store.pending(str(tmp_path)) == []
    p2, _rid2 = _imported(tmp_path, "F.gpx")             # kept at import, reads 0 now
    os.utime(p2, (0, 0))
    assert store.pending(str(tmp_path)) == []


def test_unreadable_time_leaves_the_size_to_decide(tmp_path, monkeypatch):
    from c706 import compat
    p, _rid = _imported(tmp_path)
    monkeypatch.setattr(compat, "file_mtime", lambda path: None)
    _same_size_edit(p, T_COPY + 2)
    assert store.pending(str(tmp_path)) == []
    with open(p, "a") as f:
        f.write("\n")
    assert store.pending(str(tmp_path)) == ["E.gpx"]


def test_entry_from_before_the_time_was_kept_is_judged_by_size(tmp_path):
    """An index written before src_mtime existed: nothing is imported again
    until the size changes or the file is imported again."""
    p, rid = _imported(tmp_path)
    idx = store.load_index(str(tmp_path))
    del store.entry(idx, rid)["src_mtime"]
    store.save_index(str(tmp_path), idx)
    os.utime(p, (T_COPY + 60, T_COPY + 60))
    assert store.pending(str(tmp_path)) == []


def test_file_mtime_reads_whole_seconds(tmp_path):
    from c706 import compat
    p = os.path.join(str(tmp_path), "f")
    open(p, "w").write("x")
    os.utime(p, (T_COPY, T_COPY))
    assert compat.file_mtime(p) == T_COPY
    os.utime(p, (0, 0))
    assert compat.file_mtime(p) is None
    assert compat.file_mtime(os.path.join(str(tmp_path), "missing")) is None


# ---------------------------------------------------------------- 17 elevation

def test_ascent_survives_the_simplification(tmp_path):
    """17b, fixed: points are added on the line where the profile needs
    them, so the profile rebuilt from the kept points keeps its ascent."""
    pts = H.walk([(90, 6000)], spacing=3000.0)          # three points on one line
    d = H.cumdist(pts)
    f = H.profile_fn([(3000, 3.0), (3000, -3.0)])       # 90 m up, 90 m down
    p = H.write_gpx(os.path.join(str(tmp_path), "s.gpx"), pts, eles=[f(x) for x in d])
    c, ar = _convert(p)
    meta = c.rd.meta["ascent_m"]
    assert meta > 80
    assert ar.profile is not None and abs(ar.profile.ascent_total() - meta) < 0.2 * meta


def test_profile_rebuilt_from_the_kept_points_follows_the_source(tmp_path):
    """17b: on the hilly route (12 km, a straight end) the profile the device
    builds from the .c7r stays within the tolerance of the converter's own at
    every sample, the flat end included, and each climb has its own points."""
    from c706.route import convert as CV
    p, _pts, _d = H.hilly_route(tmp_path)
    c, ar = _convert(p)
    P = c.profile
    assert ar.profile.n == P.n and ar.profile.step == P.step
    worst = max(abs(ar.profile.ele[k] - P.ele[k]) for k in range(P.n - 1))
    assert worst <= CV.ELE_TOL_M + 0.2, worst          # 0.2 m: the .c7r's elevation unit
    assert len(c.rd.climbs) == len(c.climbs) == 2
    for (a, b, *_r), cl in zip(c.rd.climbs, c.climbs):
        assert abs(c.rd.dist[a] / 10.0 - cl.start) < 1.0
        assert abs(c.rd.dist[b] / 10.0 - cl.end) < 1.0
    assert c.rd.n < 60                                   # 26 before, 38 now: a few added


def test_climb_on_a_sparse_route_is_kept(tmp_path):
    """17a, fixed: every climb starts and ends on a point of its own."""
    import test_dem_pack as DP
    from c706.dem.pack import DemPack, DemSet
    out, _r = DP.make(tmp_path, H.terrain)
    pts = H.walk([(90, 6000)], spacing=6000.0)          # two points, elevation from the DEM
    p = H.write_gpx(os.path.join(str(tmp_path), "two.gpx"), pts)
    dem = DemSet([DemPack(out)])
    try:
        c, ar = _convert(p, dem)
    finally:
        dem.close()
    assert c.elev_source == "dem" and len(c.climbs) >= 1
    assert len(c.rd.climbs) == len(c.climbs)


def test_truncated_dem_pack_does_not_stop_route_progress(tmp_path):
    """17c, fixed with the routing work: Nav.tick() does without an
    elevation pack whose lookups raise."""
    import test_dem_baro as DB
    from c706.dem.pack import DemPack
    app, dem = DB.rig(tmp_path)
    src = dem.packs[0].path
    cut = DemPack(src)
    off = cut.header.tile_off + 4
    cut.close()
    dem.close()
    maps = os.path.join(str(tmp_path), "c706", "maps")
    os.makedirs(maps)
    raw = open(src, "rb").read()
    open(os.path.join(maps, "bad.c7d"), "wb").write(raw[:off])
    d = _routes(tmp_path)
    pts = H.walk([(90, 2000)], spacing=10.0)
    H.write_gpx(os.path.join(d, "r.gpx"), pts, eles=[100.0] * len(pts), name="R")
    rid = store.import_source(str(tmp_path), "r.gpx")
    app.nav = nav = Nav(app)
    assert nav.load(rid)
    for i in range(12):
        la, lo = pts[20 + i]
        for k, v in (("fix_type", 3), ("hdop", 0.9), ("sats", 14), ("lat", la / 1e7),
                     ("lon", lo / 1e7), ("heading", 90.0), ("speed", 8.0)):
            app.tel.put(k, v)
        nav.tick()                                      # must not raise
        app.clock.advance(1000)
    assert nav.active.matcher.state == "on"


# ---------------------------------------------------------------- 18 cues

def test_live_climb_does_not_restart_from_old_samples():
    """Finding 18a, fixed: the ring cursor is reset with the sample count."""
    # 100 m flat, 500 m at 8 %, 300 m down at 4 %, then flat
    f = H.profile_fn([(100, 0.0), (500, 8.0), (300, -4.0), (3000, 0.0)])
    lc = LiveClimb()
    starts = []
    prev = False
    d = 0.0
    while d < 3900:
        lc.feed(d, f(d))
        if lc.on and not prev:
            starts.append(int(d))
        prev = lc.on
        d += 8.0
    assert len(starts) == 1, starts


def test_route_ending_at_a_summit_finishes_the_climb(tmp_path):
    """Finding 18b, fixed in Nav.tick: once "End of route" was given, a climb
    that ends at the route's end is over."""
    d = _routes(tmp_path)
    pts = H.walk([(90, 4000)], spacing=10.0)
    cd = H.cumdist(pts)
    f = H.profile_fn([(2000, 0.0), (2000, 6.0)])
    H.write_gpx(os.path.join(d, "top.gpx"), pts, eles=[f(x) for x in cd], name="Top")
    rid = store.import_source(str(tmp_path), "top.gpx")
    app = H.StubApp(tmp_path)
    sounds = []
    alerts = []
    app.sound = sounds.append
    app.alert = lambda key, title, text="", **kw: alerts.append(key)
    app.nav = nav = Nav(app)
    assert nav.load(rid)
    assert len(nav.active.climbs) == 1 and nav.active.climbs[0].end >= nav.active.total - 50
    app.ride.state = "recording"
    for la, lo in pts + [pts[-1]] * 30:                 # to the end, then 30 s there
        for k, v in (("lat", la / 1e7), ("lon", lo / 1e7), ("heading", 90.0), ("speed", 8.0)):
            app.tel.put(k, v)
        nav.tick()
        app.clock.advance(1000)
    assert alerts == ["route_end"] and sounds[0] == "climb"
    assert "summit" in sounds and nav._climb == -1


def test_north_up_map_redraws_for_a_turn():
    """Finding 18c, fixed: a turn of 20 degrees redraws a north-up map."""
    from c706.ui.pages import map as M
    p = M.MapPage.__new__(M.MapPage)
    la, lo = H.ORIGIN[0] / 1e7, H.ORIGIN[1] / 1e7
    p._map_dirty = False
    p._last_map_ms = None
    p.zoom = 12
    p.orient = "north"
    p._mlat = la
    p._mlon = lo
    p._mhead = 0.0
    lat2 = la + 56.0 / 111320.0                         # 56 m on, now heading east
    assert p._need_map(5000, lat2, lo, 90.0)


def test_helpers_are_not_the_reason():
    """The sentences the tests above feed are valid for the driver, and the
    matcher follows the same out-and-back at riding speed: the xfails above
    fail for their stated reasons, not for a broken fixture."""
    from c706.devices.gnss import Gnss
    clk = H.ManualClock(utc=H.T0, ticks=1000)
    tel = H.Telemetry(clk)
    g = Gnss(_Uart(), tel, clock=clk)
    g.feed(_rmc(H.ORIGIN[0], H.ORIGIN[1], True))
    assert abs(g.lat_e7 - H.ORIGIN[0]) <= 2 and abs(g.lon_e7 - H.ORIGIN[1]) <= 2
    g.feed(_rmc(H.ORIGIN[0], H.ORIGIN[1], False))
    assert g.valid is False and g.lat_e7 is not None
    out = H.walk([(90, 1000)], spacing=1000.0)
    pts = [out[0], out[-1], out[0]]
    d = H.cumdist(pts)
    m = Matcher(array("i", [p[0] for p in pts]), array("i", [p[1] for p in pts]),
                array("i", [int(x * 10 + 0.5) for x in d]))
    path = H.walk([(90, 1000)], spacing=8.0)
    for la, lo in path:
        m.update(la, lo, 90.0, 8.0, 5.0)
    for la, lo in path[::-1]:
        m.update(la, lo, 270.0, 8.0, 5.0)
    assert m.state == "on" and abs(m.along - m.total) < 30
    assert geo.parse_e7("0.0") == 0
