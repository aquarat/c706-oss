# SPDX-License-Identifier: GPL-3.0-or-later
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from c706.compat import ManualClock  # noqa: E402
from c706.telemetry import sources, store, units  # noqa: E402
from c706.telemetry.profile import Profile  # noqa: E402
from c706.telemetry.ride import Ride  # noqa: E402
from test_telemetry_ride import make_ride  # noqa: E402

S = sources.SOURCES

# the ids named in docs/design/architecture.md
ARCH = ("power power_3s power_10s power_30s power_lap power_avg power_max np hr hr_avg hr_max "
        "hr_lap hr_zone power_zone speed speed_avg speed_max cadence cadence_avg distance "
        "distance_lap ride_time lap_time elapsed clock alt ascent descent grade temp calories "
        "battery laps sunrise sunset gears music").split()


def test_architecture_ids_present():
    for i in ARCH:
        assert i in S, i


def test_source_members():
    for sid in S:
        s = S[sid]
        assert s.id == sid
        assert s.label and s.short and len(s.short) <= 10, sid
        assert s.quantity in units.UNITS, sid
        assert s.units and all(u in units.UNITS[s.quantity] for u in s.units), sid
        assert s.zone in (None, "hr", "power")
        assert s.category in sources.CATEGORIES
        if s.history is not None:
            assert store.Telemetry(ManualClock()).history(s.history) is not None, sid
    assert len(S.keys()) == len(S.values()) == len(S)
    assert S.category("Power")[0].id == "power"


def test_read_and_format_empty():
    c = ManualClock()
    tel = store.Telemetry(c)
    p = Profile()
    r = Ride(tel, p)
    for sid in S:
        s = S[sid]
        text, suf = s.format(tel, r, None, p)
        assert isinstance(text, str) and isinstance(suf, str)
        s.format(tel, None, None, p)


def test_read_and_format_during_ride():
    sim = make_ride(stop=False)
    tel, r, p = sim.tel, sim.ride, sim.profile
    tel.put("gears", (2, 9, 50, 15))
    tel.put("balance", 49)
    tel.put("battery", 80)
    tel.put("music", "Artist - Title")
    got = {}
    for sid in S:
        got[sid] = S[sid].format(tel, r, None, p)
    for sid in ("power", "power_3s", "np", "hr", "hr_zone", "speed", "distance", "ride_time",
                "lap_time", "clock", "alt", "ascent", "calories", "laps", "gears", "gear_ratio",
                "sunrise", "sunset", "daylight_left", "music", "balance", "kj", "vam"):
        assert got[sid][0] != "--", sid
    assert got["gears"] == ("2-9", "")
    assert got["gear_combo"] == ("50/15", "")
    assert got["kj"][1] == "kJ"
    assert got["dist_next"][1] == "m"
    assert got["power_zone"][1] == "Z"


def test_imperial_defaults():
    p = Profile({"units": "imperial"})
    assert S["speed"].default_unit(p) == "mph"
    assert S["distance"].default_unit(p) == "mi"
    assert S["dist_next"].default_unit(p) == "m"
    assert S["kj"].default_unit(p) == "kJ"
