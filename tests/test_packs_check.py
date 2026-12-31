# SPDX-License-Identifier: GPL-3.0-or-later
"""tools/packs/check.py, the check a country's packs pass before they are
published (docs/design/packs.md): the Oakham fixtures stand in for a country.
What passes, and what fails: a version that differs between the files, a
file whose name is not its pack id, a file the reader refuses, a view with no
map, a place without an elevation, a trip that is not found."""

import json
import os
import shutil
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools", "packs"))

import check as C  # noqa: E402

MAP = os.path.join(ROOT, "tests", "data", "maps", "oakham.c7m")
NET = os.path.join(ROOT, "tests", "data", "routing", "oakham.c7n")
DEM = os.path.join(ROOT, "tests", "data", "route", "tiny.c7d")
PLACES = {"places": {"Oakham station": [52.6722, -0.7341], "Oakham Castle": [52.6706, -0.7271],
                     "Catmose Street": [52.6681, -0.7262]},
          "views": ["Oakham Castle"],
          "trips": [["Oakham station", "Oakham Castle"], ["Oakham Castle", "Catmose Street"]]}


def folder(tmp_path, net=True, places=None, stem="test-oakham"):
    d = tmp_path / "packs"
    d.mkdir()
    shutil.copy(MAP, str(d / (stem + ".c7m")))
    if net:
        shutil.copy(NET, str(d / (stem + ".c7n")))
    p = tmp_path / "places.json"
    p.write_text(json.dumps(places or PLACES))
    return str(d), str(p)


def run(d, p, rid="test-oakham", **kw):
    lines = []
    rep = C.check(d, rid, p, log=lines.append, **kw)
    return rep, lines


def test_map_alone_passes_and_views_are_drawn(tmp_path):
    d, p = folder(tmp_path, net=False)
    rep, lines = run(d, p, png_dir=str(tmp_path / "png"))
    assert rep.failed == []
    m = rep.data["map"]
    assert [lv["zoom"] for lv in m["levels"]] == [8, 11, 13, 15]
    assert all(lv["bad"] == 0 and lv["sampled"] > 0 for lv in m["levels"])
    assert [v["zoom"] for v in m["views"]] == [11, 13, 15]
    assert all(v["features"] > 0 for v in m["views"])
    assert sorted(os.listdir(str(tmp_path / "png"))) == [
        "test-oakham-oakham-castle-z11.png", "test-oakham-oakham-castle-z13.png",
        "test-oakham-oakham-castle-z15.png"]
    assert any("no routing pack" in ln for ln in lines)


def test_routing_trips_and_the_version_rule(tmp_path):
    d, p = folder(tmp_path)
    rep, _lines = run(d, p)
    # the fixtures were built from two snapshots: the one failure
    assert rep.failed == ["routing: version 2026-12-30, the map pack is 2026-12-27"]
    trips = rep.data["net"]["trips"]
    assert [t["ok"] for t in trips] == [True, True]
    assert all(t["climb_m"] is not None and t["km"] >= t["crow_km"] for t in trips)
    assert all(t["steps_m"] == 0 and t["ferry_m"] == 0 for t in trips)


def test_a_file_named_for_another_id_fails(tmp_path):
    d, p = folder(tmp_path, net=False, stem="gb")
    rep, _lines = run(d, p, rid="gb")
    assert rep.failed == ["map: pack id 'test-oakham' is not the file name 'gb'"]


def test_a_missing_or_broken_map_fails(tmp_path):
    d, p = folder(tmp_path, net=False)
    rep, _lines = run(d, p, rid="nowhere")
    assert len(rep.failed) == 1 and "is missing" in rep.failed[0]
    with open(os.path.join(d, "test-oakham.c7m"), "r+b") as f:
        f.write(b"XXXX")
    rep, _lines = run(d, p)
    assert len(rep.failed) == 1 and "does not open" in rep.failed[0]


def test_a_view_outside_the_pack_fails(tmp_path):
    places = {"places": {"Trafalgar Square": [51.5080, -0.1281]}}
    d, p = folder(tmp_path, net=False, places=places)
    rep, _lines = run(d, p)
    assert rep.failed == ["map: no map at Trafalgar Square, zoom %d" % z for z in (11, 13, 15)]


def test_a_trip_that_is_not_found_fails(tmp_path):
    places = dict(PLACES)
    places["places"] = dict(PLACES["places"])
    places["places"]["Trafalgar Square"] = [51.5080, -0.1281]
    places["trips"] = [["Oakham station", "Trafalgar Square"]]
    d, p = folder(tmp_path, places=places)
    rep, _lines = run(d, p)
    assert any("Oakham station to Trafalgar Square" in f and "not found" in f
               for f in rep.failed)


def test_an_elevation_pack_must_cover_the_places(tmp_path):
    if not os.path.exists(DEM):
        pytest.skip("no DEM fixture")
    places = {"places": {"Oakham Castle": [52.6706, -0.7271], "Lerwick": [60.1547, -1.1436]},
              "views": ["Oakham Castle"]}
    d, p = folder(tmp_path, net=False, places=places)
    shutil.copy(DEM, os.path.join(d, "test-oakham.c7d"))
    rep, _lines = run(d, p)
    # tiny.c7d is a synthetic square: its id is not the file's, and it has no height there
    assert any(f.startswith("elevation: pack id") for f in rep.failed)
    assert "elevation: no height at Lerwick" in rep.failed


def test_command_line(tmp_path, capsys):
    d, p = folder(tmp_path, net=False)
    out = str(tmp_path / "result.json")
    assert C.main([d, "test-oakham", "--places", p, "--json", out, "--tiles", "5"]) == 0
    assert "all checks passed" in capsys.readouterr().out
    assert json.load(open(out))["map"]["size"] == os.path.getsize(MAP)
    assert C.main([d, "nowhere"]) == 1
