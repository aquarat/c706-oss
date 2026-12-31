# SPDX-License-Identifier: GPL-3.0-or-later
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from c706.telemetry import zones  # noqa: E402
from c706.telemetry.profile import Profile, default_hr_zones, profile_path  # noqa: E402


def test_hr_zones_percent_max():
    p = Profile({"max_hr": 200})
    # bounds 100 / 120 / 140 / 160 / 180 bpm
    assert [zones.zone_of("hr", v, p) for v in (60, 99, 100, 119, 120, 140, 160, 179, 180, 210)] == \
        [0, 0, 1, 1, 2, 3, 4, 4, 5, 5]
    assert zones.zone_of("hr", None, p) is None


def test_hr_zones_lthr():
    p = Profile({"lthr": 160, "hr_zone_mode": "lthr", "hr_zones": default_hr_zones("lthr")})
    # 68 / 85 / 90 / 95 / 100 % of 160 = 108.8 / 136 / 144 / 152 / 160
    assert [zones.zone_of("hr", v, p) for v in (100, 110, 136, 150, 152, 165)] == [0, 1, 2, 3, 4, 5]


def test_power_zones_coggan():
    p = Profile({"ftp": 200})
    # 55/75/90/105/120/150 % = 110/150/180/210/240/300 W
    assert [zones.zone_of("power", v, p) for v in (0, 1, 109, 110, 150, 180, 210, 240, 299, 300, 900)] == \
        [0, 1, 1, 2, 3, 4, 5, 6, 6, 7, 7]


def test_no_reference():
    p = Profile({"ftp": 0})
    assert zones.zone_of("power", 100, p) is None
    assert zones.zone_of("power", 0, p) == 0


def test_zone_counts_match_the_ui_palette():
    """The colours moved to c706.ui.theme (decision 261228-110637-26): one
    colour per zone, zone 0 included."""
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import sim
    sim.setup_paths()
    from c706.ui import theme
    for kind in ("hr", "power"):
        assert len(theme.zone_palette(kind)) == zones.count(kind) + 1 == len(zones.NAMES[kind])
    assert not hasattr(zones, "palette") and not hasattr(zones, "ink")


def test_profile_roundtrip(tmp_path):
    path = profile_path(str(tmp_path))
    p = Profile.load(path)              # missing: defaults
    assert p.max_hr == 185 and p.power_zones[0] == 0.55
    p.ftp = 280
    p.units = "imperial"
    p.save(path)
    assert os.path.exists(path) and not os.path.exists(path + ".tmp")
    q = Profile.load(path)
    assert q.ftp == 280 and q.units == "imperial"
    assert json.load(open(path))["version"] == 2     # 2: auto-resume default (decision 30)


def test_profile_rejects_bad_values(tmp_path):
    path = str(tmp_path / "profile.json")
    with open(path, "w") as f:
        json.dump({"ftp": "high", "max_hr": -3, "units": "furlongs",
                   "hr_zones": [0.5, 0.4, 0.7, 0.8, 0.9], "future_key": 7, "weight_kg": 68}, f)
    p = Profile.load(path)
    assert p.ftp == 200 and p.max_hr == 185 and p.units == "metric"
    assert p.hr_zones == [0.5, 0.6, 0.7, 0.8, 0.9]
    assert p.weight_kg == 68.0
    assert p.to_dict()["future_key"] == 7
    with open(path, "w") as f:
        f.write("{not json")
    assert Profile.load(path).ftp == 200
