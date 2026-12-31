# SPDX-License-Identifier: GPL-3.0-or-later
"""Barometric altitude calibration from the DEM: the reference pressure that
makes the barometer read the terrain height, only with a good fix and at the
ride start, median of ten seconds, applied once, the ride's altitude filter
restarted, implausible values refused; and the nav tick doing it."""

import test_route_helpers as H
import test_dem_pack as DP

from c706.dem import baro
from c706.dem.pack import DemPack, DemSet
from c706.devices.nrf import baro_altitude


class Link:
    def __init__(self, pa):
        self.pressure_pa = pa
        self.qnh_pa = 101325.0


def rig(tmp_path, h=250.0, pa=98000.0):
    out, _ = DP.make(tmp_path, lambda la, lo: h, name="flat%d.c7d" % int(h))
    app = H.StubApp(tmp_path)
    app.devices = Link(pa)
    t = app.tel
    t.put("fix_type", 3)
    t.put("hdop", 0.9)
    t.put("sats", 14)
    t.put("gnss_acc", 3.0)
    return app, DemSet([DemPack(out)])


def test_qnh_inverse():
    for h in (-100.0, 0.0, 250.0, 2100.0):
        for pa in (80000.0, 95000.0, 101000.0):
            q = baro.qnh_for(pa, h)
            assert abs(baro_altitude(pa, q) - h) < 0.01


def test_calibrates_once_with_a_good_fix(tmp_path):
    app, dem = rig(tmp_path)
    c = baro.BaroCal()
    before = baro_altitude(98000.0, 101325.0)
    for i in range(9):
        assert not c.tick(app, dem, 526700000, -6900000)
    assert c.tick(app, dem, 526700000, -6900000)
    assert abs(baro_altitude(98000.0, app.devices.qnh_pa) - 250.0) < 0.1
    assert abs(app.tel.get("baro_alt") - 250.0) < 0.1 and app.ride._alt_s is None
    assert abs(c.step_m - (250.0 - before)) < 0.1
    q = app.devices.qnh_pa
    for i in range(20):
        assert not c.tick(app, dem, 526700000, -6900000)
    assert app.devices.qnh_pa == q


def test_conditions(tmp_path):
    app, dem = rig(tmp_path)
    c = baro.BaroCal()
    app.tel.put("hdop", 3.5)
    for i in range(12):
        assert not c.tick(app, dem, 526700000, -6900000)
    app.tel.put("hdop", 1.0)
    app.ride.state = "running"
    app.ride.vals["elapsed"] = 600                # an hour into the ride: never
    for i in range(12):
        assert not c.tick(app, dem, 526700000, -6900000)
    assert c.vals == []
    app.ride.vals["elapsed"] = 30
    for i in range(10):
        c.tick(app, dem, 526700000, -6900000)
    assert c.done
    # outside the DEM, or without a barometer: nothing
    c2 = baro.BaroCal()
    for i in range(12):
        assert not c2.tick(app, dem, 0, 0)
    app.devices = None
    assert not baro.BaroCal().tick(app, dem, 526700000, -6900000)


def test_implausible_pressure_refused(tmp_path):
    app, dem = rig(tmp_path, h=250.0, pa=60000.0)   # would need a 765 hPa sea level
    c = baro.BaroCal()
    for i in range(15):
        assert not c.tick(app, dem, 526700000, -6900000)
    assert app.devices.qnh_pa == 101325.0


def test_nav_tick_calibrates(tmp_path):
    import os
    app, dem = rig(tmp_path)
    os.makedirs(os.path.join(str(tmp_path), "c706", "maps"))
    os.rename(dem.packs[0].path, os.path.join(str(tmp_path), "c706", "maps", "flat.c7d"))
    from c706.route.nav import Nav
    nav = Nav(app)
    app.tel.put("lat", 52.67)
    app.tel.put("lon", -0.69)
    for i in range(10):
        app.tel.put("fix_type", 3)
        app.tel.put("hdop", 0.9)
        app.tel.put("sats", 14)
        app.tel.put("lat", 52.67)
        app.tel.put("lon", -0.69)
        nav.tick()
        app.clock.advance(1000)
    assert nav.baro.done and ("Altitude calibrated", "from the elevation data") in app.notes
