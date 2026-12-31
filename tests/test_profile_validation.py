# SPDX-License-Identifier: GPL-3.0-or-later
"""Rider profile values are checked where they come in: from profile.json and
from the menus (external review 261230 findings 08a and 25b). A number that
is not finite or out of range is refused and the current value stays."""

import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import sim  # noqa: E402

sim.setup_paths()

import test_ui_helpers as H  # noqa: E402

from c706.telemetry import profile as P  # noqa: E402

needs_gfx = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built")

INF = float("inf")
NAN = float("nan")


def load(tmp_path, text):
    path = str(tmp_path / "profile.json")
    with open(path, "w") as f:
        f.write(text)
    return P.Profile.load(path)


@pytest.mark.parametrize("key", ["max_hr", "resting_hr", "lthr", "ftp", "weight_kg", "height_cm",
                                 "bike_weight_kg", "birth_year", "tz_min", "wheel_mm",
                                 "auto_pause_kmh", "auto_resume_kmh", "auto_lap_m"])
@pytest.mark.parametrize("bad", ["1e999", "-1e999", "1e30", "-1e30"])
def test_every_number_refuses_values_that_are_not_finite_or_absurd(tmp_path, key, bad):
    p = load(tmp_path, '{"%s": %s, "ftp_note": "kept"}' % (key, bad))
    assert getattr(p, key) == P.DEFAULTS[key]
    assert type(getattr(p, key)) is type(P.DEFAULTS[key])
    assert p._extra == {"ftp_note": "kept"}              # the rest of the file is read


def test_nan_is_refused():
    p = P.Profile()
    for key in ("weight_kg", "max_hr", "tz_min", "auto_pause_kmh"):
        assert P._check(key, NAN) is None
        assert not p.set(key, NAN) and getattr(p, key) == P.DEFAULTS[key]


def test_limits_take_what_the_menus_and_a_hand_edit_can_mean():
    p = P.Profile({"weight_kg": 135.5, "ftp": 650, "max_hr": 201, "tz_min": -720,
                   "wheel_mm": 2290, "auto_lap_m": 20000, "birth_year": 1950})
    assert (p.weight_kg, p.ftp, p.max_hr, p.tz_min, p.wheel_mm, p.auto_lap_m, p.birth_year) == \
        (135.5, 650, 201, -720, 2290, 20000, 1950)
    p = P.Profile({"weight_kg": 0, "ftp": 0})            # 0: not set (W/kg shows "--")
    assert p.weight_kg == 0.0 and p.ftp == 0
    p = P.Profile({"weight_kg": 401, "max_hr": 256, "tz_min": 841, "wheel_mm": 5001})
    assert (p.weight_kg, p.max_hr, p.tz_min, p.wheel_mm) == (75.0, 185, 0, 2105)
    assert P.Profile({"tz_min": -721}).tz_min == 0


def test_zone_lists_refuse_values_that_are_not_finite():
    d = P.default_hr_zones("max")
    for bad in ([0.5, 0.6, 0.7, 0.8, INF], [0.5, 0.6, NAN, 0.8, 0.9], [0.5, 0.6, 0.7, 0.8, 11.0],
                [0.5, 0.6, 0.7, 0.8, True]):
        assert P.Profile({"hr_zones": bad}).hr_zones == d
    assert P.Profile({"hr_zones": [0.5, 0.6, 0.7, 0.8, 0.95]}).hr_zones[-1] == 0.95


def test_set_checks_like_the_file_and_reports_the_outcome():
    p = P.Profile()
    assert p.set("weight_kg", 82) and p.weight_kg == 82.0 and isinstance(p.weight_kg, float)
    assert not p.set("weight_kg", INF) and p.weight_kg == 82.0
    assert not p.set("weight_kg", "82") and p.weight_kg == 82.0
    assert not p.set("sex", "x") and p.sex == "m"
    assert p.set("sex", "f") and p.sex == "f"
    assert p.set("auto_pause", False) and p.auto_pause is False
    assert p.set("tz_min", -300) and p.tz_min == -300
    assert p.set("my_note", "anything") and p.my_note == "anything"      # not a profile key


@needs_gfx
def test_menu_edit_goes_through_the_check_and_saves_only_what_was_taken(tmp_path):
    from c706.ui import settings as S
    app = H.make_app(tmp_path)
    H.settle(app)
    path = P.profile_path(app.root)
    S._set_profile(app, "weight_kg", 68.5)
    assert app.profile.weight_kg == 68.5
    with open(path) as f:
        assert json.load(f)["weight_kg"] == 68.5
    S._set_profile(app, "weight_kg", INF)                # refused: nothing changes
    S._set_profile(app, "max_hr", NAN)
    assert app.profile.weight_kg == 68.5 and app.profile.max_hr == P.DEFAULTS["max_hr"]
    with open(path) as f:
        d = json.load(f)
    assert d["weight_kg"] == 68.5 and d["max_hr"] == P.DEFAULTS["max_hr"]
    assert P.Profile.load(path).weight_kg == 68.5
