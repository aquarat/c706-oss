# SPDX-License-Identifier: GPL-3.0-or-later
"""The default constellations, GPS + Galileo + BeiDou, and the migration of
settings files written before them (decision 261231-155600-200)."""

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (os.path.join(ROOT, "src"), os.path.join(ROOT, "tests"), ROOT):
    if p not in sys.path:
        sys.path.insert(0, p)

from c706 import config  # noqa: E402
from c706.devices import gnss as G  # noqa: E402

GPS = 1 << G.SYS_GPS
GLO = 1 << G.SYS_GLONASS
GAL = 1 << G.SYS_GALILEO
BDS = 1 << G.SYS_BEIDOU
QZS = 1 << G.SYS_QZSS


# ---- defaults and the migration ----------------------------------------------------------------

def _load(tmp_path, stored):
    if stored is not None:
        os.makedirs(os.path.dirname(config.settings_path(str(tmp_path))), exist_ok=True)
        with open(config.settings_path(str(tmp_path)), "w") as f:
            json.dump(stored, f)
    return config.Settings.load(str(tmp_path))


def test_new_default_set(tmp_path):
    s = _load(tmp_path, None)
    assert config.gnss_mask(s.get) == GPS | GAL | BDS and not s.migrated
    assert GPS | GAL | BDS in G.SEARCH_SETS                  # the receiver takes it


def test_old_default_moves_to_the_new_default(tmp_path):
    # a file from before: other settings changed, the switches never touched
    s = _load(tmp_path, {"theme": "night"})
    assert config.gnss_mask(s.get) == GPS | GAL | BDS and not s.migrated


def test_a_riders_choice_is_kept(tmp_path):
    # QZSS switched off before: GLONASS (then on by default) stays on
    s = _load(tmp_path, {"gnss_qzss": False})
    assert config.gnss_mask(s.get) == GPS | GLO | GAL | BDS and s.migrated
    s.save()
    with open(config.settings_path(str(tmp_path))) as f:
        assert json.load(f) == {"gnss_glonass": True, "gnss_chosen": True}
    s2 = config.Settings.load(str(tmp_path))
    assert config.gnss_mask(s2.get) == GPS | GLO | GAL | BDS and not s2.migrated
    # GLONASS switched off before: QZSS stays on
    s3 = _load(tmp_path, {"gnss_glonass": False})
    assert config.gnss_mask(s3.get) == GPS | GAL | BDS | QZS and s3.migrated


def test_a_new_choice_is_not_migrated_again(tmp_path):
    s = _load(tmp_path, None)
    s.set("gnss_qzss", True)                                # switched on today
    assert s.get("gnss_chosen") is True
    s.save()
    s2 = config.Settings.load(str(tmp_path))
    assert config.gnss_mask(s2.get) == GPS | GAL | BDS | QZS and not s2.migrated
    s.set("gnss_qzss", False)                               # and off again
    s.save()
    s3 = config.Settings.load(str(tmp_path))
    assert config.gnss_mask(s3.get) == GPS | GAL | BDS and not s3.migrated


def test_app_writes_a_migrated_file(tmp_path):
    import test_ui_helpers as U
    os.makedirs(os.path.dirname(config.settings_path(str(tmp_path))), exist_ok=True)
    with open(config.settings_path(str(tmp_path)), "w") as f:
        json.dump({"gnss_qzss": False}, f)
    app = U.make_app(tmp_path)
    assert config.gnss_mask(app.settings.get) == GPS | GLO | GAL | BDS
    with open(config.settings_path(str(tmp_path))) as f:
        assert json.load(f).get("gnss_chosen") is True
