# SPDX-License-Identifier: GPL-3.0-or-later
"""The GNSS diagnostic field wired into the app: field sources, page config,
data and map pages, the page editor, and the simulator's condition controls
(--gnss-condition, the browser message, the script action)."""

import asyncio

import pytest

import test_gnss_helpers as GH  # noqa: F401  (sys.path for src/ and sim/)
from c706 import config
from c706.compat import ManualClock
from c706.telemetry import sources
from c706.telemetry.profile import Profile
from c706.telemetry.store import Telemetry

S = sources.SOURCES
NEW = ("gnss_sky", "sats_view", "fix_type", "hdop", "pdop", "gnss_acc", "ttff")


def test_sources_in_the_sensors_category():
    ids = [s.id for s in S.category("Sensors")]
    for sid in NEW:
        assert sid in ids, sid
    # after "sats", in the table's order
    k = ids.index("sats")
    assert tuple(ids[k + 1:k + 1 + len(NEW)]) == NEW
    assert S["gnss_acc"].units == ("m",)
    assert S["ttff"].quantity == "duration" and S["gnss_acc"].quantity == "distance"


def test_source_values():
    clock = ManualClock()
    tel = Telemetry(clock)
    p = Profile()
    for sid in NEW:
        assert S[sid].format(tel, None, None, p)[0] == "--", sid
    labels = {0: "No fix", 1: "No fix", 2: "2D", 3: "3D", 4: "DGPS", 5: "RTK float",
              6: "RTK", 7: "DR"}
    for code in labels:
        tel.put("fix_type", code)
        assert S["fix_type"].format(tel, None, None, p)[0] == labels[code]
        assert S["gnss_sky"].format(tel, None, None, p)[0] == labels[code]
    tel.put("fix_type", 9)
    assert S["fix_type"].format(tel, None, None, p)[0] == "--"
    tel.put("hdop", 0.84)
    tel.put("pdop", 1.5)
    tel.put("sats_view", 37)
    tel.put("gnss_acc", 3.4)
    tel.put("ttff", 23.0)
    assert S["hdop"].format(tel, None, None, p)[0] == "0.84"
    assert S["pdop"].format(tel, None, None, p)[0] == "1.50"
    assert S["sats_view"].format(tel, None, None, p)[0] == "37"
    assert S["gnss_acc"].format(tel, None, None, p) == ("3", "m")
    assert S["gnss_acc"].default_unit(Profile({"units": "imperial"})) == "m"
    assert S["ttff"].format(tel, None, None, p)[0] == "0:23"


def test_validate_keeps_orient_for_gnss_sky_only():
    v = config.validate_field
    assert v({"src": "gnss_sky", "orient": "heading"}, S) == {"src": "gnss_sky", "orient": "heading"}
    assert v({"src": "gnss_sky", "orient": "north"}, S) == {"src": "gnss_sky", "orient": "north"}
    assert v({"src": "gnss_sky", "orient": "up"}, S) == {"src": "gnss_sky"}
    assert v({"src": "gnss_sky", "style": "graph"}, S) == {"src": "gnss_sky"}
    assert v({"src": "speed", "orient": "heading"}, S) == {"src": "speed"}
    doc = config.validate({"version": 1, "pages": [
        {"type": "data", "layout": "1", "fields": [{"src": "gnss_sky", "orient": "heading"}]},
        {"type": "map", "fields": [{"src": "gnss_sky"}, {"src": "speed"}]}]}, S)
    assert doc["pages"][0]["fields"] == [{"src": "gnss_sky", "orient": "heading"}]
    assert doc["pages"][1]["fields"][0] == {"src": "gnss_sky"}


# ---------------------------------------------------------------- app pages

needs_gfx = pytest.mark.skipif(not GH.HAVE_GFX, reason="host gfx library not built")


def _app(tmp_path, pages):
    import test_ui_helpers as U
    return U.make_app(tmp_path, pages={"version": 1, "pages": pages})


@needs_gfx
def test_pages_build_gnss_view_cells(tmp_path):
    from c706.ui.fieldcell import FieldCell
    from c706.ui.gnss_view import GnssView
    app = _app(tmp_path, [
        {"type": "data", "layout": "2",
         "fields": [{"src": "gnss_sky", "orient": "heading"}, {"src": "speed"}]},
        {"type": "map", "fields": [{"src": "speed"}, {"src": "gnss_sky"}, {"src": "distance"}]},
    ])
    d = app.pages[0].cells
    assert isinstance(d[0], GnssView) and isinstance(d[1], FieldCell)
    assert d[0].mode == "half" and d[0].heading_up
    m = app.pages[1].cells
    assert isinstance(m[1], GnssView) and isinstance(m[0], FieldCell)
    assert m[1].mode == "text" and not m[1].heading_up
    import test_ui_helpers as U
    for i in (0, 1):
        app.set_page(i)
        U.ride(app, 3, start=False)
        U.settle(app)
    assert m[1].text == "No GNSS"           # no receiver on the fake HAL


def _labels(menu):
    menu.build()
    return [it.label for it in menu.items]


@needs_gfx
def test_page_editor_sky_plot_choice(tmp_path):
    from c706.ui import pageedit
    app = _app(tmp_path, [{"type": "data", "layout": "2",
                           "fields": [{"src": "gnss_sky"}, {"src": "speed"}]}])
    m = pageedit.field_menu(app, 0, 0)
    m.build()
    sky = [it for it in m.items if it.label == "Sky plot"]
    assert len(sky) == 1
    it = sky[0]
    assert it.get() == "north"
    it.put("heading")
    assert app.pages_doc["pages"][0]["fields"][0] == {"src": "gnss_sky", "orient": "heading"}
    assert app.pages[0].cells[0].heading_up
    it.put("north")
    assert app.pages_doc["pages"][0]["fields"][0] == {"src": "gnss_sky"}
    assert "Sky plot" not in _labels(pageedit.field_menu(app, 0, 1))


@needs_gfx
def test_page_editor_hides_gnss_sky_where_it_does_not_fit(tmp_path, monkeypatch):
    from c706.ui import gnss_view, pageedit
    app = _app(tmp_path, [{"type": "data", "layout": "10", "fields": [{"src": "speed"}] * 10},
                          {"type": "map", "fields": [{"src": "speed"}] * 4}])
    assert pageedit._cell_size(app, 0, 0) == (159, 88)
    assert "GNSS sky view" in _labels(pageedit.sources_menu(app, 0, 0, "Sensors"))
    assert "GNSS sky view" in _labels(pageedit.sources_menu(app, 1, 3, "Sensors"))
    seen = []

    def fits(w, h):
        seen.append((w, h))
        return w >= 200
    monkeypatch.setattr(gnss_view, "fits", fits)
    labels = _labels(pageedit.sources_menu(app, 0, 0, "Sensors"))
    assert "GNSS sky view" not in labels and "Satellites in view" in labels
    assert seen == [(159, 88)]
    # the current source stays selected when gnss_sky is left out before it
    app.pages_doc["pages"][0]["fields"][0] = {"src": "ttff"}
    menu = pageedit.sources_menu(app, 0, 0, "Sensors")
    menu.build()
    assert menu.items[menu.sel].label == "Time to first fix"


# ---------------------------------------------------------------- simulator

def test_run_parses_gnss_conditions():
    from sim import run
    a = run.build_parser().parse_args(["--gnss-condition", "60:30:urban",
                                       "--gnss-condition", "200:5:cold"])
    assert run.parse_gnss_conditions(a.gnss_condition) == [(60.0, 30.0, "urban"),
                                                           (200.0, 5.0, "cold")]
    for bad in ("60:30", "60:30:fog", "x:30:urban"):
        with pytest.raises(SystemExit):
            run.parse_gnss_conditions([bad])
    assert run.parse_script("5:gnss:tunnel") == [(5.0, "gnss", ["tunnel"])]


def test_simulator_conditions_and_controls(tmp_path):
    from sim import server as srvmod
    from sim.testing import flat_tape, run_virtual
    from sim.world import Simulator

    async def body(clock):
        s = Simulator(flat_tape(), clock, workdir=str(tmp_path), app="demo", gnss_parked=False,
                      gnss_fix_delay_s=1.0, gnss_conditions=[(0.0, 1000.0, "urban")])
        srv = srvmod.Server(s, "127.0.0.1", 0)
        s.start()
        await asyncio.sleep(3.0)
        assert s.status()["gnss"]["condition"] == "urban"
        assert s.gnss.last.get("condition") == "urban"
        srv.handle({"t": "gnss_condition", "kind": "tunnel"})
        assert s.gnss.condition == "tunnel"
        await asyncio.sleep(1.5)
        assert s.status()["gnss"]["condition"] == "tunnel" and not s.status()["gnss"]["fix"]
        srv.handle({"t": "gnss_condition", "kind": "clear"})
        assert s.gnss.condition is None
        assert s.status()["gnss"]["condition"] == "urban"     # the scripted window again
        srv.handle({"t": "gnss_condition", "kind": "cold"})
        assert not s.gnss.almanac and not s.gnss.had_fix
        srv.handle({"t": "gnss_condition", "kind": "fog"})
        srv.handle({"t": "gnss_condition", "kind": 3})
        assert s.gnss.condition is None
        assert s.gnss_condition("open") and not s.gnss_condition("snow")
        await s.shutdown()

    run_virtual(body)
