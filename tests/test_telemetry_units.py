# SPDX-License-Identifier: GPL-3.0-or-later
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import pytest  # noqa: E402

from c706.telemetry import units  # noqa: E402
from c706.telemetry.profile import Profile  # noqa: E402

P = Profile({"max_hr": 190, "lthr": 170, "ftp": 250, "weight_kg": 70, "resting_hr": 50})
F = units.format


@pytest.mark.parametrize("q,v,u,out", [
    ("speed", 8.0, "km/h", ("28.8", "km/h")),
    ("speed", 8.0, "mph", ("17.9", "mph")),
    ("speed", 0.0, "km/h", ("0.0", "km/h")),
    ("speed", 1000 / 300.0, "min/km", ("5:00", "/km")),
    ("speed", 0.2, "min/km", ("--", "/km")),
    ("speed", 1609.344 / 240, "min/mi", ("4:00", "/mi")),
    ("distance", 12345.0, "km", ("12.35", "km")),
    ("distance", 123456.0, "km", ("123.5", "km")),
    ("distance", 1609.344 * 3, "mi", ("3.00", "mi")),
    ("distance", 742.4, "m", ("742", "m")),
    ("altitude", 100.0, "ft", ("328", "ft")),
    ("altitude", -0.4, "m", ("0", "m")),
    ("power", 251.6, "W", ("252", "W")),
    ("power", 210.0, "W/kg", ("3.0", "W/kg")),
    ("power", 250.0, "%FTP", ("100", "%FTP")),
    ("power", 250.0, "zone", ("4", "Z")),
    ("power", 0.0, "zone", ("0", "Z")),
    ("hr", 171.0, "%max", ("90", "%max")),
    ("hr", 170.0, "%LTHR", ("100", "%LTHR")),
    ("hr", 120.0, "%HRR", ("50", "%HRR")),
    ("hr", 152.0, "zone", ("4.0", "Z")),
    ("hr", 161.5, "zone", ("4.5", "Z")),
    ("hr", 60.0, "zone", ("0.6", "Z")),
    ("hr", 200.0, "zone", ("5.9", "Z")),
    ("temperature", 20.0, "F", ("68", "\u00b0F")),
    ("temperature", -3.4, "C", ("-3", "\u00b0C")),
    ("energy", 100.0, "kJ", ("418", "kJ")),
    ("duration", 59.4, "auto", ("0:59", "")),
    ("duration", 3599.0, "auto", ("59:59", "")),
    ("duration", 3600.0, "auto", ("1:00:00", "")),
    ("duration", 125.0, "h:mm:ss", ("0:02:05", "")),
    ("duration", 7300.0, "mm:ss", ("121:40", "")),
    ("clock", 13 * 3600 + 5 * 60, "24h", ("13:05", "")),
    ("clock", 13 * 3600 + 5 * 60, "12h", ("1:05", "pm")),
    ("clock", 30, "12h", ("12:00", "am")),
    ("gears", (2, 7, 50, 17), "index", ("2-7", "")),
    ("gears", (2, 7, 50, 17), "teeth", ("50/17", "")),
    ("gears", (2, 7, 0, 0), "teeth", ("2-7", "")),
    ("ratio", 50 / 17.0, "", ("2.94", "")),
    ("balance", 52, "L/R", ("48/52", "L/R")),
    ("heading", 44.0, "compass", ("NE", "")),
    ("heading", 350.0, "compass", ("N", "")),
    ("heading", 350.4, "deg", ("350", "\u00b0")),
    ("text", "Artist - Title", "", ("Artist - Title", "")),
    ("grade", -0.3, "%", ("0", "%")),
])
def test_format(q, v, u, out):
    assert F(q, v, u, P) == out


def test_none_and_defaults():
    assert F("power", None, "W", P) == ("--", "W")
    assert F("speed", 10.0, None, P) == ("36.0", "km/h")
    imp = Profile({"units": "imperial", "clock": "12h", "tz_min": 60})
    assert F("speed", 10.0, None, imp) == ("22.4", "mph")
    assert F("distance", 1609.344, None, imp) == ("1.00", "mi")
    assert F("clock", 0, None, imp) == ("1:00", "am")
    assert F("clock", 0, "auto", P) == ("00:00", "")
    assert units.default_unit("altitude", imp) == "ft"


def test_bad_values_render_none():
    assert F("power", "x", "W", P) == ("--", "W")
    assert F("power", 100, "W/kg", Profile({"weight_kg": 0})) == ("--", "W/kg")


def test_every_unit_has_a_suffix():
    for q in units.UNITS:
        for u in units.UNITS[q]:
            assert isinstance(units.suffix(u), str)
