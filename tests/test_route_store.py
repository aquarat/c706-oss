# SPDX-License-Identifier: GPL-3.0-or-later
"""The routes folder and the route manager: pending files, import (and
re-import of a changed file), index.json, add_c7r for the device link,
delete, the active route across restarts, app.route for the map, the
channels put each tick (distance and ascent to go, ETA, to the top), the
automatic climb page, the import task, and the app wiring (menu, fields,
main's nav task)."""

import asyncio
import json
import os

import test_route_helpers as H

from c706.route import c7r, store
from c706.route.nav import Nav, climb_page


def routes(tmp):
    d = os.path.join(str(tmp), "c706", "routes")
    os.makedirs(d, exist_ok=True)
    return d


def test_pending_import_index(tmp_path):
    d = routes(tmp_path)
    H.hilly_route(d, "Hills Loop.gpx")
    open(os.path.join(d, "notes.txt"), "w").write("x")
    assert store.pending(str(tmp_path)) == ["Hills Loop.gpx"]
    rid = store.import_source(str(tmp_path), "Hills Loop.gpx", created=H.T0)
    assert rid == "hills-loop"
    idx = json.load(open(os.path.join(d, "index.json")))
    e = idx["routes"][0]
    assert e["id"] == "hills-loop" and e["file"] == "hills-loop.c7r" and e["climbs"] == 2
    assert e["src"] == "Hills Loop.gpx" and len(e["sha256"]) == 64 and e["created"] == H.T0
    assert store.pending(str(tmp_path)) == []
    # the file changes: it is pending again and re-imported under the same id
    with open(os.path.join(d, "Hills Loop.gpx"), "a") as f:
        f.write("\n<!-- edited -->\n")
    assert store.pending(str(tmp_path)) == ["Hills Loop.gpx"]
    assert store.import_source(str(tmp_path), "Hills Loop.gpx") == "hills-loop"
    assert len(store.load_index(str(tmp_path))["routes"]) == 1


def test_add_c7r_for_the_link_and_delete(tmp_path):
    d = routes(tmp_path)
    path, pts, dd = H.hilly_route(tmp_path)
    from c706.route.convert import convert
    tmp = os.path.join(str(tmp_path), "incoming.c7r")
    convert(path, tmp)
    rid = store.add_c7r(str(tmp_path), tmp, name="From the phone")
    assert rid == "from-the-phone" and not os.path.exists(tmp)
    assert os.path.exists(os.path.join(d, "from-the-phone.c7r"))
    # a broken file is refused and nothing is indexed
    bad = os.path.join(str(tmp_path), "bad.c7r")
    open(bad, "wb").write(b"C7R1" + bytes(40))
    try:
        store.add_c7r(str(tmp_path), bad)
        raise AssertionError("accepted a broken file")
    except ValueError:
        pass
    assert len(store.load_index(str(tmp_path))["routes"]) == 1
    convert(path, tmp)
    assert store.add_c7r(str(tmp_path), tmp, replace=rid) == rid
    assert store.delete(str(tmp_path), rid)
    assert store.load_index(str(tmp_path))["routes"] == []
    assert not os.path.exists(os.path.join(d, "from-the-phone.c7r"))


def test_index_survives_garbage(tmp_path):
    d = routes(tmp_path)
    open(os.path.join(d, "index.json"), "w").write("{not json")
    assert store.load_index(str(tmp_path)) == {"version": 1, "active": None, "routes": []}
    open(os.path.join(d, "index.json"), "w").write(json.dumps(
        {"active": "gone", "routes": [{"id": "a", "file": "a.c7r"}, {"bad": 1}, "x"]}))
    idx = store.load_index(str(tmp_path))
    assert idx["active"] is None and [e["id"] for e in idx["routes"]] == ["a"]
    assert store.make_id("Ça va? Tour!", idx) == "a-va-tour"
    assert store.make_id("a", idx) == "a-2" and store.make_id("", idx) == "route"


def loaded(tmp_path, **settings):
    d = routes(tmp_path)
    H.hilly_route(d, "hills.gpx")
    store.import_source(str(tmp_path), "hills.gpx")
    app = H.StubApp(tmp_path)
    app.settings.v.update(settings)
    nav = Nav(app)
    app.nav = nav
    assert nav.load("hills")
    return app, nav


def drive(app, nav, pts, d, upto, speed=8.0, start=0.0):
    """Fixes along the route up to distance `upto`, one per 8 m."""
    from c706.route import geo
    i = 0
    x = start
    while x <= upto:
        while i < len(d) - 2 and d[i + 1] < x:
            i += 1
        f = (x - d[i]) / (d[i + 1] - d[i])
        la = pts[i][0] + int((pts[i + 1][0] - pts[i][0]) * f)
        lo = pts[i][1] + int((pts[i + 1][1] - pts[i][1]) * f)
        dy = (pts[i + 1][0] - pts[i][0]) * H.M_PER_E7
        dx = (pts[i + 1][1] - pts[i][1]) * H.M_PER_E7 * 0.6
        app.tel.put("lat", la * 1e-7)
        app.tel.put("lon", lo * 1e-7)
        app.tel.put("heading", geo.bearing(dx, dy))
        app.tel.put("speed", speed)
        nav.tick()
        app.clock.advance(1000)
        x += speed


def test_nav_progress_channels_and_restart(tmp_path):
    app, nav = loaded(tmp_path)
    assert app.route is nav.active.path and len(app.route) == nav.active.n
    _p, pts, d = H.hilly_route(tmp_path, "x.gpx")
    app.ride.vals["speed_avg_moving"] = 8.0
    drive(app, nav, pts, d, 3000)
    tel = app.tel
    assert nav.active.state == "on"
    assert abs(tel.get("route_left") - (d[-1] - 3000)) < 30
    assert abs(tel.get("route_asc_left") - (2000 * 0.06 + 96)) < 12
    assert abs(tel.get("route_eta") - (app.clock.utc() + (d[-1] - 3000) / 8.0)) < 10
    assert abs(tel.get("climb_left") - 2000) < 120 and abs(tel.get("climb_asc_left") - 120) < 12
    # the active route comes back after a restart
    app2 = H.StubApp(tmp_path)
    nav2 = Nav(app2)
    assert nav2.active is not None and nav2.active.id == "hills" and app2.route is not None
    nav2.unload()
    assert app2.route is None and Nav(H.StubApp(tmp_path)).active is None


def test_climb_page_switches_and_returns(tmp_path):
    app, nav = loaded(tmp_path, climb_auto=True)
    app.pages_doc = {"pages": [{"type": "data", "fields": [{"src": "speed"}]},
                               {"type": "data", "fields": [{"src": "climb"}]}]}
    assert climb_page(app) == 1
    _p, pts, d = H.hilly_route(tmp_path, "x.gpx")
    drive(app, nav, pts, d, 1800)
    assert app.page_index == 0
    drive(app, nav, pts, d, 2500, start=1808)
    assert app.page_index == 1                  # on the climb
    drive(app, nav, pts, d, 5600, start=2508)
    assert app.page_index == 0                  # back after the top
    app.settings.v["climb_auto"] = False
    nav2 = Nav(app)
    drive(app, nav2, pts, d, 2500)
    assert app.page_index == 0


def test_import_task_and_notice(tmp_path):
    d = routes(tmp_path)
    H.hilly_route(d, "a.gpx")
    open(os.path.join(d, "b.gpx"), "w").write("<gpx></gpx>")
    app = H.StubApp(tmp_path)
    nav = Nav(app)
    got = asyncio.run(nav.import_task(nav.pending()))
    assert got == ["a"] and nav.importing is None
    assert ("Route loaded", "Test route") in app.notes      # one new route: its name
    assert any(n[0] == "Route not imported" and n[1].startswith("b.gpx") for n in app.notes)


def test_no_storage(tmp_path):
    app = H.StubApp(None)
    nav = Nav(app)
    assert nav.routes() == [] and nav.pending() == [] and not nav.start_import()
    nav.tick()                                   # nothing loaded: no channels, no error
    assert app.tel.get("route_left") is None


def test_size_setting_filters_climbs(tmp_path):
    app, nav = loaded(tmp_path)
    ar = nav.active
    assert len(ar.climbs) == 2
    ar.all_climbs.append(type(ar.all_climbs[0])(9000, 9600, 20, 3.4, 4.0, 0))   # score 2040
    app.settings.v["climb_size"] = "medium"
    nav.size_changed()
    assert len(nav.active.climbs) == 2 and nav.active.tracker.climbs is nav.active.climbs
    app.settings.v["climb_size"] = "all"
    nav.size_changed()
    assert len(nav.active.climbs) == 3


def test_routes_menu_rows(tmp_path):
    from c706.ui import route_menu as RM
    app, nav = loaded(tmp_path)
    d = routes(tmp_path)
    H.hilly_route(d, "second.gpx", with_ele=False)
    m = RM.routes_menu(app)
    m.build()
    labels = [it.label for it in m.items]
    assert labels[:3] == ["Import 1 new file", "Climbs on this route", "Unload route"]
    assert "Test route" in labels and "Climbs shown" in labels
    on = [it for it in m.items if it.label == "Test route"][0]
    assert on.value_text() == "On"
    r = RM.route_menu(app, "hills")
    r.build()
    rows = dict((it.label, it.value_text()) for it in r.items)
    assert rows["Ascent"].endswith(" m") and rows["Climbs"] == "2" and rows["Elevation from"] == "the file"
    cl = RM.climb_rows(app, nav.active)
    assert len(cl) == 2 and cl[0][0].startswith("1  at 1.") and "Cat 3" in cl[0][0]
    assert RM.climb_rows(app, None) == [("No route loaded", "")]
    app.profile.units = "imperial"
    assert "mi" in RM.climb_rows(app, nav.active)[0][1]


def test_routes_menu_without_storage():
    from c706.ui import route_menu as RM
    app = H.StubApp(None)
    app.nav = Nav(app)
    m = RM.routes_menu(app)
    m.build()
    assert [it.label for it in m.items] == ["No storage: routes need the eMMC"]
