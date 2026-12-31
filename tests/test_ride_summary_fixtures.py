# SPDX-License-Identifier: GPL-3.0-or-later
"""The ride summary fixtures (tests/fixtures/ride_summary/: FIT files and
expected.json, the device's own figures for them, which the iOS app's FIT
reader and summary are compared with) are what the device code makes now,
and say what they are meant to say. Cross-checked with fitdecode, an
independent FIT reader, when it is installed."""

import importlib.util
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIX = os.path.join(ROOT, "tests", "fixtures", "ride_summary")
sys.path.insert(0, os.path.join(ROOT, "src"))

from c706.record import fit, history  # noqa: E402


def _gen():
    spec = importlib.util.spec_from_file_location("make_fixtures",
                                                  os.path.join(FIX, "make_fixtures.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@pytest.fixture(scope="module")
def exp():
    with open(os.path.join(FIX, "expected.json"), encoding="utf-8") as f:
        return json.load(f)


def _committed():
    return sorted(n for n in os.listdir(FIX) if n.endswith(".fit") or n == "expected.json")


def test_fixtures_match_the_generator(tmp_path):
    m = _gen()
    m.build(str(tmp_path))
    made = sorted(os.listdir(str(tmp_path)))
    assert made == _committed()
    for name in made:
        with open(os.path.join(str(tmp_path), name), "rb") as f:
            a = f.read()
        with open(os.path.join(FIX, name), "rb") as f:
            b = f.read()
        assert a == b, "%s differs: run tests/fixtures/ride_summary/make_fixtures.py" % name


def test_generation_is_deterministic(tmp_path):
    m = _gen()
    one = tmp_path / "one"
    two = tmp_path / "two"
    one.mkdir()
    two.mkdir()
    m.build(str(one))
    m.build(str(two))
    for name in sorted(os.listdir(str(one))):
        assert (one / name).read_bytes() == (two / name).read_bytes(), name


def test_size_and_synthetic_places(exp):
    total = sum(os.path.getsize(os.path.join(FIX, n)) for n in _committed())
    assert total < 1536 * 1024
    for name in exp["files"]:
        with open(os.path.join(FIX, name), "rb") as f:
            data = f.read()
        for g, v, dv in _gen().read_fit(data)[0]:
            if g == 20 and v.get(0) is not None:
                deg = 180.0 / 2 ** 31
                assert abs(v[0] * deg) < 0.05 and abs(v[1] * deg) < 0.05, name   # near 0 N 0 E


def test_device_readers_take_every_file(exp):
    for name, f in exp["files"].items():
        p = os.path.join(FIX, name)
        assert os.path.getsize(p) == f["size"]
        if name == "devfields.fit":
            # the device's read-back of its own files takes little-endian definitions only
            with pytest.raises(ValueError):
                fit.check(p)
            assert f["check"] == {"error": "fit byte order"}
        else:
            n, sessions = fit.check(p)
            assert [n, sessions] == f["check"] == [f["fit"]["records"], f["fit"]["sessions"]]
        assert f["fit"]["crc_ok"], name
        tail = history.tail_summary(p, f["id"])
        if f["fit"]["sessions"]:
            assert tail is not None and tail["dist"] == f["summary"]["dist"], name
        else:
            assert tail is None and f["summary"]["partial"] is True, name
        assert history.tz_from_id(f["id"], f["summary"]["start"]) == f["summary"]["tz"], name


def test_what_each_file_is(exp):
    F = exp["files"]
    full = F["full.fit"]
    s = full["summary"]
    c = full["fit"]
    assert 2400 <= s["elapsed"] <= 3600 and c["laps"] >= 2 and s["type"] == "road"
    kinds = [e[2] for e in c["timer_events"]]
    assert kinds.count(4) >= 3 and kinds.count(0) >= 3          # stop_all / start: two pauses
    assert c["messages"]["7"] == 1                               # zones_target: a rider profile
    assert s["tss"] is not None and s["if"] is not None
    assert len(full["zones_s"]["hr"]) == 6 and len(full["zones_s"]["power"]) == 8
    assert sum(full["zones_s"]["hr"]) == s["timer"]
    assert full["channels"] == [0, 1, 2, 3, 4]
    for ch in ("hr", "power", "alt", "temp", "speed"):
        assert full["series"]["channels"][ch]["stats"] is not None, ch
    types = {"type_road.fit": ("road", 7), "type_gravel.fit": ("gravel", 46),
             "type_mtb.fit": ("mtb", 8), "type_ebike.fit": ("ebike", 28),
             "type_emtb.fit": ("emtb", 47), "type_indoor.fit": ("indoor", 6),
             "type_none.fit": (None, 0)}
    for name, (key, sub) in types.items():
        f = F[name]
        assert f["summary"]["type"] == key and f["fit"]["sport"] == {"sport": 2, "sub_sport": sub}
        assert f["fit"]["session_sport"] == [[2, sub]]
        assert f["fit"]["records_with_ebike"] == (f["fit"]["records"] if key in ("ebike", "emtb")
                                                   else 0), name
    assert F["type_indoor.fit"]["fit"]["records_with_position"] == 0
    assert F["type_indoor.fit"]["series"]["channels"]["alt"]["t"] is None
    assert F["type_none.fit"]["head_metric"][1].count("\u00b7") == 0     # no type in the heading
    p = F["partial.fit"]
    assert p["fit"]["save_note"]["records"] == p["fit"]["records"] < p["fit"]["save_note"]["seconds"]
    assert p["fit"]["save_note"]["magic"] == fit.SAVE_MAGIC and p["summary"]["gaps"] is True
    m = F["merged.fit"]
    assert m["fit"]["save_note"] is None and m["fit"]["laps"] == 3
    assert [e[2] for e in m["fit"]["timer_events"]] == [0, 4, 0, 4]
    d = F["devfields.fit"]["fit"]
    assert d["developer"]["data_ids"] == 1 and d["developer"]["field_descriptions"] == 2
    assert 0 < d["developer"]["records_with_dev_data"] < d["records"]
    assert d["big_endian_definitions"] >= 1 and d["redefined_locals"] >= 2
    n = F["nosession.fit"]
    assert n["fit"]["sessions"] == 0 and n["fit"]["activities"] == 0 and n["fit"]["crc_ok"]
    assert n["summary"]["partial"] is True and n["zones_s"] is None


def test_totals_cases(exp):
    names = [c["name"] for c in exp["totals"]]
    assert len(names) == len(set(names)) and len(names) >= 15
    for c in exp["totals"]:
        keys = [e[0] for e in c["expected"]]
        assert keys == ["week", "month", "year", "all"]
        assert c["expected"][3][1] == len(c["rides"])


def test_profile(exp):
    from c706.link.device import profile_info
    from c706.telemetry.profile import Profile
    assert exp["profile"] == profile_info(Profile())


def test_fitdecode_reads_the_same(exp):
    fitdecode = pytest.importorskip("fitdecode")
    for name, f in exp["files"].items():
        by = {}
        dev = 0
        pos = 0
        with fitdecode.FitReader(os.path.join(FIX, name),
                                 check_crc=fitdecode.CrcCheck.RAISE) as fr:
            for fm in fr:
                if fm.frame_type != fitdecode.FIT_FRAME_DATA:
                    continue
                g = fm.global_mesg_num
                by[str(g)] = by.get(str(g), 0) + 1
                if g == 20:
                    if any(type(x.field_def).__name__ == "DevFieldDefinition" for x in fm.fields):
                        dev += 1
                    if fm.get_value("position_lat", fallback=None) is not None:
                        pos += 1
        assert by == f["fit"]["messages"], name
        assert pos == f["fit"]["records_with_position"], name
        want = f["fit"]["developer"]["records_with_dev_data"] if f["fit"]["developer"] else 0
        assert dev == want, name
