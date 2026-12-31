# SPDX-License-Identifier: GPL-3.0-or-later
"""profile.get (docs/design/link-protocol.md 3.11): the rider's units, clock
and zones for a client, through the engine with a fake device and with
AppDevice; keys left out when a reference is not set; the largest answer in
the smallest frame; authentication; a device without the op; no feat tag."""

import importlib.util
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "tests"))

from c706.link import cbor, engine  # noqa: E402
from c706.link import frames as F  # noqa: E402
from c706.link.device import AppDevice, Standalone, profile_info  # noqa: E402
from c706.telemetry import zones as Z  # noqa: E402
from c706.telemetry.profile import Profile  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "make_vectors", os.path.join(ROOT, "tests", "fixtures", "link", "make_vectors.py"))
V = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(V)

import test_link_engine as LE  # noqa: E402


class Hal:
    board = "test"


class FakeApp:
    """What AppDevice reads of the app for profile.get."""

    def __init__(self, root, profile):
        self.hal = Hal()
        self.root = str(root)
        self.profile = profile


class ProfileDevice(V.FixedDevice):
    def __init__(self, root, profile):
        V.FixedDevice.__init__(self, root)
        self.p = profile

    def profile(self):
        return profile_info(self.p)


def ask(dev, kind="ble", frame=F.MIN_FRAME, login=False):
    async def body():
        r = LE.Rig(dev.root, kind=kind, frame=frame, secure=kind == "ble", device=dev)
        if login:
            await r.login()
        return await r.req(id=9, op="profile.get"), r
    return LE.run(body())


def test_defaults_metric(tmp_path):
    res, _ = ask(ProfileDevice(str(tmp_path), Profile()))
    assert res == {"id": 9, "ok": True, "units": "metric", "clock": "24h", "hr_zone_mode": "max",
                   "max_hr": 185, "lthr": 165, "ftp": 200,
                   # 50/60/70/80/90 % of 185, half up (92.5 -> 93, 129.5 -> 130)
                   "hr_zones": [93, 111, 130, 148, 167],
                   # 55/75/90/105/120/150 % of 200
                   "power_zones": [110, 150, 180, 210, 240, 300]}
    for k in ("hr", "power"):
        assert res[k + "_zones"] == [int(b + 0.5) for b in Z.bounds_abs(k, Profile())]


def test_imperial_12h_lthr(tmp_path):
    p = Profile({"units": "imperial", "clock": "12h", "hr_zone_mode": "lthr", "lthr": 170,
                 "hr_zones": [0.68, 0.85, 0.90, 0.95, 1.00], "ftp": 255})
    res, _ = ask(ProfileDevice(str(tmp_path), p))
    assert (res["units"], res["clock"], res["hr_zone_mode"]) == ("imperial", "12h", "lthr")
    assert res["lthr"] == 170 and res["max_hr"] == 185
    assert res["hr_zones"] == [116, 145, 153, 162, 170]       # of LTHR, not of max HR
    assert res["power_zones"] == [140, 191, 230, 268, 306, 383]


def test_unset_references_leave_their_keys_out(tmp_path):
    p = Profile({"ftp": 0})
    res, _ = ask(ProfileDevice(str(tmp_path), p))
    assert "ftp" not in res and "power_zones" not in res and res["hr_zones"]
    p = Profile({"max_hr": 0, "ftp": 0})             # max mode without max HR: no HR zones
    res, _ = ask(ProfileDevice(str(tmp_path), p))
    assert "max_hr" not in res and "hr_zones" not in res and res["lthr"] == 165
    d = profile_info(Profile({"hr_zone_mode": "lthr", "lthr": 0}))
    assert "hr_zones" not in d and "lthr" not in d and d["max_hr"] == 185


def test_integers_only_and_rounding():
    d = profile_info(Profile({"max_hr": 181, "ftp": 333}))
    for k in d:
        v = d[k]
        for x in (v if isinstance(v, list) else [v]):
            assert isinstance(x, (int, str)) and not isinstance(x, bool), (k, x)
    # float noise does not move a bound: 0.7 x 85 is 59.49999999999999 in doubles
    assert 0.7 * 85 < 59.5
    assert profile_info(Profile({"max_hr": 85}))["hr_zones"][2] == 60
    assert profile_info(Profile())["hr_zones"][2] == 130


def test_largest_answer_fits_the_smallest_frame(tmp_path):
    p = Profile({"units": "imperial", "clock": "24h", "hr_zone_mode": "lthr", "max_hr": 255,
                 "lthr": 255, "ftp": 5000, "hr_zones": [6.0, 7.0, 8.0, 9.0, 10.0],
                 "power_zones": [5.0, 6.0, 7.0, 8.0, 9.0, 10.0]})
    assert p.ftp == 5000 and p.hr_zones[-1] == 10.0       # the profile's own limits
    d = profile_info(p)
    assert d["power_zones"][-1] == 50000 and d["hr_zones"][-1] == 2550
    data = cbor.encode(dict([("id", 0xFFFF), ("ok", True)] + list(d.items())))
    assert len(data) <= F.MIN_FRAME, len(data)
    res, _ = ask(ProfileDevice(str(tmp_path), p), frame=F.MIN_FRAME)
    assert res["ok"] and res["power_zones"] == d["power_zones"]


def test_app_device(tmp_path):
    p = Profile({"units": "imperial", "ftp": 0})
    dev = AppDevice(FakeApp(tmp_path, p))
    res, _ = ask(dev)
    assert res["ok"] and res["units"] == "imperial" and "ftp" not in res
    p.set("units", "metric")                           # read when asked, not cached
    p.set("ftp", 280)
    res, _ = ask(dev)
    assert res["units"] == "metric" and res["ftp"] == 280 and res["power_zones"][0] == 154
    assert dev.profile() == profile_info(p)


def test_app_device_on_the_simulator_app(tmp_path):
    H = pytest.importorskip("test_ui_helpers")
    if not H.HAVE_GFX:
        pytest.skip("host gfx library not built")
    from c706.link.device import engine_for
    app = H.make_app(tmp_path)
    eng = engine_for(app, dev_key=True)
    assert eng.device.profile() == profile_info(app.profile)

    async def body():
        r = LE.Rig(tmp_path, device=eng.device)
        await r.login()
        return await r.req(id=4, op="profile.get")
    res = LE.run(body())
    assert res["ok"] and res["units"] == app.profile.units and res["max_hr"] == app.profile.max_hr


def test_unauthenticated_tcp_is_refused(tmp_path):
    dev = ProfileDevice(str(tmp_path), Profile())
    res, _ = ask(dev, kind="tcp", frame=F.TCP_MAX_FRAME)
    assert res == {"id": 9, "ok": False, "err": "unauthorized"}
    res, _ = ask(dev, kind="tcp", frame=F.TCP_MAX_FRAME, login=True)
    assert res["ok"] and res["max_hr"] == 185


def test_a_device_without_it_answers_unknown_op(tmp_path):
    res, _ = ask(V.FixedDevice(str(tmp_path)))
    assert res == {"id": 9, "ok": False, "err": "unknown op"}
    res, _ = ask(Standalone(str(tmp_path)))
    assert res == {"id": 9, "ok": False, "err": "unknown op"}
    # an app without a profile (never on the device) says the same
    res, _ = ask(AppDevice(FakeApp(tmp_path, None)))
    assert res == {"id": 9, "ok": False, "err": "unknown op"}


def test_no_feature_tag(tmp_path):
    info = LE.run(_info(tmp_path))
    assert info["feat"] == ["rides", "logs", "mint", "routes", "events", "nav"]


async def _info(tmp_path):
    r = LE.Rig(tmp_path, kind="ble", frame=182, secure=True,
               device=ProfileDevice(str(tmp_path), Profile()))
    return await r.req(id=1, op="info")
