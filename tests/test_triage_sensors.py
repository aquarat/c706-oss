# SPDX-License-Identifier: GPL-3.0-or-later
"""External review triage (docs/reviews/261230-external-review-triage.md),
findings 05 (radar), 06 (silent BLE sensors), 19 (wheel distance) and 22
(loss indicators).

Each test states the behaviour a fix should give. Those of open findings
fail today for the reason in their xfail mark; strict, so the test flips
when the fix lands and the mark is removed with it (decision
261230-110000-118). All inputs are synthetic (no real positions or device
addresses)."""

import asyncio
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import sim  # noqa: E402

sim.setup_paths()

import test_ui_helpers as H  # noqa: E402
from test_ant_channels import Rig, write_sensors  # noqa: E402
from test_gnss_helpers import nmea  # noqa: E402
from test_sensors_manager import _ble_rig, _pair_all, _virtual  # noqa: E402
from test_ui_radar import StubApp, poll  # noqa: E402

from c706.compat import ManualClock  # noqa: E402
from c706.devices import ant_profiles as P  # noqa: E402
from c706.devices import gnss as G  # noqa: E402
from c706.hal.base import ByteStream  # noqa: E402
from c706.sensors.manager import SensorManager  # noqa: E402
from c706.telemetry import profile, ride  # noqa: E402
from c706.telemetry.store import Telemetry  # noqa: E402
from c706.ui import alerts as A  # noqa: E402
from c706.ui import radar as R  # noqa: E402

need_gfx = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built")

M_PER_DEG = 111195.0


def xf(finding, what):
    return pytest.mark.xfail(strict=True,
                             reason="external review 261230 finding %s: %s" % (finding, what))


# ---------------------------------------------------------------- 05 radar

def radar_page(pg, threat=0, side=0, rng=0, speed=0):
    return bytes((pg, threat, side, rng & 0xFF, (rng >> 8) & 0xFF, (rng >> 16) & 0xFF,
                  speed & 0xFF, speed >> 8))


def radar_rig():
    app = StubApp()
    dec = P.Radar(lambda ch, v, prio: app.tel.put(ch, v))
    return app, dec, R.RadarBar(app)


def test_radar_expired_vehicle_is_not_revived_by_the_other_page():
    """Finding 05a, fixed: the decoder drops the four targets of a page it has
    not heard for 3 s before it builds the list."""
    app, dec, rb = radar_rig()
    dec.page(radar_page(0x30, threat=2, rng=8, speed=4), app.clock.ticks_ms())   # 25 m, fast
    poll(rb, app)
    assert app.sounds and app.sounds[0][0] == "radar_fast"
    for _ in range(16):                      # 4 s without a page: every channel is stale
        poll(rb, app)
    assert app.tel.get("radar_targets") is None and rb.state == R.HIDDEN
    dec.page(radar_page(0x31), app.clock.ticks_ms())     # slots 5..8: nothing behind
    poll(rb, app)
    assert app.tel.get("radar_targets") == ()
    assert [s[0] for s in app.sounds] == ["radar_fast"]


def test_radar_range_goes_with_the_last_vehicle():
    """Finding 05b, fixed: range and speed are cleared with the last vehicle."""
    app, dec, rb = radar_rig()
    dec.page(radar_page(0x30, threat=2, rng=8, speed=4), app.clock.ticks_ms())
    assert app.tel.get("radar_range") == 25.0
    app.clock.advance(250)
    dec.page(radar_page(0x30), app.clock.ticks_ms())     # clear
    assert app.tel.get("radar") == 0
    assert app.tel.get("radar_range") is None
    assert app.tel.get("radar_speed") is None


def test_radar_fast_escalation_inside_the_tone_gap_still_sounds():
    """Finding 05d, fixed: a fast tone held back by the 2 s gap sounds when
    the gap ends."""
    app = StubApp()
    rb = R.RadarBar(app)
    poll(rb, app, ((100.0, 4.0, 1, 0),))
    poll(rb, app, ((60.0, 12.2, 2, 0),), ms=1000)        # fast 1 s after the first tone
    for _ in range(20):                                  # 5 s more, still fast
        poll(rb, app, ((30.0, 12.2, 2, 0),))
    assert "radar_fast" in [s[0] for s in app.sounds]


# ---------------------------------------------------------------- 06 silent BLE sensors

def _silent_csc(tmp_path, seconds=20):
    """A ride at 10 m/s by GNSS with a BLE speed/cadence sensor whose link
    stays up while it stops notifying; a power meter gives cadence 90."""
    out = {}

    async def go(clock):
        radio, ble, tel, sm = _ble_rig(tmp_path, ("csc",), clock=clock)
        src = {"speed": 10.0, "cadence": 90.0}
        radio.peripherals[0].source = lambda: src
        task = asyncio.ensure_future(sm.run())
        sm.scan(True)
        await asyncio.sleep(3)
        _pair_all(sm)
        sm.scan(False)
        await asyncio.sleep(8)
        assert sm.ble_sensors[0].state == "connected"
        assert abs(tel.get("wheel_speed") - 10.0) < 0.3
        r = ride.Ride(tel, profile.Profile({}))
        pos = [0.0]

        async def second():
            pos[0] += 10.0 / M_PER_DEG
            tel.put("gnss_speed", 10.0)
            tel.put("lat", 10.0 + pos[0])
            tel.put("lon", 20.0)
            sm.arb.put("ant:11", "cadence", 90, 1)       # the power meter's cadence
            await asyncio.sleep(1)
            r.tick()

        await second()
        r.start()
        for _ in range(5):
            await second()
        src.clear()                                      # link up, no notifications
        for _ in range(seconds):
            await second()
        out["link"] = sm.ble_sensors[0].state
        out["state"] = r.state
        out["speed"] = tel.get("speed")
        out["cadence"] = tel.get("cadence")
        out["timer_s"] = r.total.timer_ms // 1000
        task.cancel()

    _virtual(go)
    return out


def test_silent_ble_speed_sensor_does_not_pause_a_moving_ride(tmp_path):
    """Finding 06a, fixed: the zero assumed from the sensor's silence gives way
    to GNSS at 10 m/s (decision 261230-114800-122)."""
    o = _silent_csc(tmp_path)
    assert o["link"] == "connected"
    assert o["state"] == ride.RUNNING
    assert o["speed"] is not None and o["speed"] > 5.0
    assert o["timer_s"] >= 24


def test_silent_ble_cadence_sensor_gives_way_to_the_power_meter(tmp_path):
    """Finding 06a, fixed: an assumed cadence 0 no longer holds the channel
    against the power meter's 90 rpm."""
    o = _silent_csc(tmp_path)
    assert o["cadence"] == 90


def test_silent_ble_power_meter_gives_way_to_live_ant_power(tmp_path):
    """Finding 06b, fixed: the silent meter's assumed 0 W does not renew its
    hold, so the ANT+ meter takes the channel 3 s after the last notification."""
    out = {}

    async def go(clock):
        radio, ble, tel, sm = _ble_rig(tmp_path, ("power",), clock=clock)
        src = {"power": 230, "cadence": 92, "speed": 9.5}
        radio.peripherals[0].source = lambda: src
        task = asyncio.ensure_future(sm.run())
        sm.scan(True)
        await asyncio.sleep(3)
        _pair_all(sm)
        sm.scan(False)
        await asyncio.sleep(8)
        assert tel.get("power") == 230 and sm.arb.owner("power").startswith("ble:")
        src.clear()                                      # link up, no notifications
        await asyncio.sleep(0.3)
        for _ in range(20):                              # ANT+ 0x10 pages, 200 W, 1 Hz
            sm.arb.put("ant:11", "power", 200, 3)
            await asyncio.sleep(1)
        out["link"] = sm.ble_sensors[0].state
        out["power"] = tel.get("power")
        task.cancel()

    _virtual(go)
    assert out["link"] == "connected"
    assert out["power"] == 200


# ---------------------------------------------------------------- 19 wheel distance

SPEED = 123          # ANT+ bike speed sensor


class WheelRig:
    """An ANT+ speed sensor through the nRF link, the sensor manager's
    arbiter and the ride's distance step; GNSS moves at the same speed."""

    def __init__(self, root, wheel_mm=2000, speed=10.0):
        self.rig = Rig(root=root)
        self.sm = SensorManager(self.rig.tel, root, self.rig.c)
        self.sm.attach_ant(self.rig.ant)
        assert self.rig.ant.pair(SPEED, 1001, 1)
        self.rig.status(SPEED, 1001, 1, 3)
        assert self.sm.set_wheel_mm("ant:123:1001:1", wheel_mm)
        self.tel = self.rig.tel
        self.ride = ride.Ride(self.tel, profile.Profile({"wheel_mm": wheel_mm}))
        self.speed = speed
        self.revs_s = int(speed * 1000 / wheel_mm)       # whole revolutions per second
        self.t = 0
        self.revs = 0
        self.pos = 0.0

    def second(self, heard=True, extra_revs=0):
        """One second of riding; heard=False: the sensor's page is not received
        (its counters go on); extra_revs: revolutions the page adds on top."""
        self.rig.c.advance(1000)
        self.t = (self.t + 1024) & 0xFFFF
        self.revs = (self.revs + self.revs_s + extra_revs) & 0xFFFF
        if heard:
            self.rig.page(SPEED, bytes((0, 0, 0, 0, self.t & 0xFF, self.t >> 8,
                                        self.revs & 0xFF, self.revs >> 8)))
        self.pos += self.speed / M_PER_DEG
        self.tel.put("gnss_speed", self.speed)
        self.tel.put("lat", 10.0 + self.pos)
        self.tel.put("lon", 20.0)
        self.ride.tick()

    def dist_m(self):
        return self.ride.total.dist_mm / 1000.0


def test_wheel_gap_keeps_the_distance(tmp_path):
    """Finding 19a, fixed: the revolution baseline is kept across the gap and
    the recovered count gives the gap's distance (decision 261230-121200-124;
    more in tests/test_ride_wheel_gaps.py)."""
    w = WheelRig(str(tmp_path))
    w.second()
    w.ride.start()
    for _ in range(10):
        w.second()
    d0 = w.dist_m()
    assert 85.0 <= d0 <= 100.0                           # 10 m a second by the wheel
    for _ in range(7):
        w.second(heard=False)
    for _ in range(10):
        w.second()
    assert w.dist_m() - d0 >= 165.0, w.dist_m() - d0     # 170 m ridden since


def test_refused_wheel_spike_adds_no_distance(tmp_path):
    """Finding 19b, fixed: revolutions that would mean more than 40 m/s since
    the count last moved add no distance."""
    w = WheelRig(str(tmp_path), wheel_mm=2105, speed=8.42)    # 4 rev/s
    w.second()
    w.ride.start()
    for _ in range(10):
        w.second()
    before = w.dist_m()
    w.second(extra_revs=56)                              # 60 rev in 1 s: 126.3 m/s
    assert w.tel.get("wheel_speed") < 40.0               # the speed was refused
    assert w.dist_m() - before < 45.0, w.dist_m() - before


def test_standby_wheel_size_leaves_the_active_sensor_alone(tmp_path):
    """Finding 19c, fixed: each ANT+ sensor has its own wheel size; the
    source's size is that of the sensor whose revolutions are counted
    (decision 261230-220000-173; more in tests/test_sensors_wheel_size.py)."""
    root = str(tmp_path)
    write_sensors(root, [{"type": SPEED, "num": 1001, "trans": 1},
                         {"type": SPEED, "num": 1002, "trans": 1}])
    rig = Rig(root=root)
    sm = SensorManager(rig.tel, root, rig.c)
    sm.attach_ant(rig.ant)
    rig.ant.start()
    rig.drain()
    rig.status(SPEED, 1001, 1, 3)
    st = dict((d["id"], d["state"]) for d in sm.paired())
    assert st["ant:123:1002:1"] == "standby"
    assert sm.set_wheel_mm("ant:123:1001:1", 2000)       # bike A, active
    assert sm.set_wheel_mm("ant:123:1002:1", 2400)       # bike B, standby
    t = revs = 0
    for _ in range(5):                                   # bike A: 5 rev/s
        rig.c.advance(1000)
        t += 1024
        revs += 5
        rig.page(SPEED, bytes((0, 0, 0, 0, t & 0xFF, t >> 8, revs & 0xFF, revs >> 8)))
    assert abs(rig.tel.get("wheel_speed") - 10.0) < 0.05, rig.tel.get("wheel_speed")
    assert rig.tel.get("wheel_mm") == 2000


# ---------------------------------------------------------------- 22 loss indicators

class FakeSensors:
    def __init__(self, n=1):
        names = ("Chest strap", "Crank meter")
        kinds = ("hr", "power")
        self.lst = [{"id": "s%d" % i, "kind": kinds[i], "name": names[i],
                     "state": "connected", "low": False} for i in range(n)]

    def summary(self):
        return {"sensors": self.lst}


def frames(app, seconds):
    for _ in range(seconds):
        app.tel.put("speed", 8.3)
        for _ in range(4):
            app.clock.advance(250)
            app.frame()


def titles(app):
    out = [n[0] for n in app._notes]
    if app.banner is not None:
        out.append(app.banner.title)
    return out


@pytest.fixture
def app(tmp_path):
    a = H.make_app(tmp_path)
    H.settle(a)
    a.settings.set("moving_prompt", False)
    return a


@need_gfx
def test_failed_reconnect_keeps_the_loss_announcement(app):
    """Finding 22a, fixed: a reconnect attempt keeps the loss timer."""
    app.sensors = FakeSensors()
    frames(app, 2)
    app.sensors.lst[0]["state"] = "lost"
    frames(app, 2)
    app.sensors.lst[0]["state"] = "connecting"           # the manager tries again
    frames(app, 2)
    app.sensors.lst[0]["state"] = "lost"                 # and fails
    seen = []
    for _ in range(A.SENSOR_GRACE_S + 5):
        frames(app, 1)
        seen += titles(app)
    assert "Chest strap lost" in seen


@need_gfx
def test_two_sensors_lost_together_are_both_announced(app):
    """Finding 22a, fixed: one banner key per sensor."""
    app.sensors = FakeSensors(2)
    frames(app, 2)
    for s in app.sensors.lst:
        s["state"] = "lost"
    seen = []
    for _ in range(A.SENSOR_GRACE_S + 12):
        frames(app, 1)
        seen += titles(app)
    assert "Chest strap lost" in seen and "Crank meter lost" in seen


@need_gfx
def test_gnss_lost_text_names_the_speed_sensor_only_with_one(app):
    """Finding 22e, fixed: the text says what still counts."""
    app.ride.start()
    for _ in range(3):
        app.tel.put("lat", 10.0)
        app.tel.put("lon", 20.0)
        frames(app, 1)
    seen = []
    for _ in range(A.GNSS_LOST_S + 6):                   # no fix, no wheel sensor
        frames(app, 1)
        b = app.banner
        if b is not None and b.title == "GNSS signal lost":
            seen.append(b.line1)
    assert seen, "no GNSS banner"
    assert app.tel.get("wheel_speed") is None
    assert "speed sensor" not in seen[0]


def gnss_rig():
    c = ManualClock(ticks=0)
    tel = Telemetry(c)
    return c, tel, G.Gnss(ByteStream(), tel, clock=c)


def test_void_rmc_without_gga_reports_no_fix():
    """Finding 22b, fixed: a GGA quality older than 2.5 s is not a fix once
    RMC says void."""
    c, tel, g = gnss_rig()
    for i in range(3):
        c.advance(1000)
        t = "1200%02d.000" % i
        g.feed(nmea("GNRMC,%s,A,1000.0000,N,02000.0000,E,3.0,270.0,170926,,,A" % t))
        g.feed(nmea("GNGGA,%s,1000.0000,N,02000.0000,E,1,09,0.80,35.6,M,47.0,M,," % t))
    assert tel.get("fix_type") == G.FIX_3D and abs(tel.get("gnss_acc") - 0.8 * G.UERE_M) < 0.01
    for i in range(3, 6):
        c.advance(1000)
        g.feed(nmea("GNRMC,1200%02d.000,V,,,,,,,170926,,,N" % i))
    assert tel.get("fix") == 0                           # the RMC side agrees: no fix
    assert tel.get("fix_type") == G.FIX_NONE
    assert tel.get("gnss_acc") is None


def test_grade_stops_without_altitude():
    """Finding 22c, fixed: without any altitude source the smoothed altitude
    is dropped, and grade and VAM with it."""
    c = ManualClock(ticks=1000)
    tel = Telemetry(c)
    r = ride.Ride(tel, profile.Profile({}))
    alt = 100.0
    for _ in range(20):                                  # 10 m/s up a 5 % slope
        alt += 0.5
        tel.put("wheel_speed", 10.0)
        tel.put("baro_alt", alt)
        c.advance(1000)
        r.tick()
    assert tel.get("grade") is not None and tel.get("grade") > 3.0
    for _ in range(20):                                  # still climbing, no altitude
        tel.put("wheel_speed", 10.0)
        c.advance(1000)
        r.tick()
    assert tel.get("alt") is None
    assert tel.get("grade") is None
    assert r.vam is None


def power_rig():
    c = ManualClock(ticks=1000)
    tel = Telemetry(c)
    return c, tel, P.BikePower(lambda ch, v, prio: tel.put(ch, v))


def test_crank_torque_page_cadence_byte_is_published():
    """22d, fixed (owner, 2026-12-30: every value a sensor sends is used;
    decision 261230-231300-185): the 0x12 page's cadence byte is published
    when it is not 0xFF, at the power meter's cadence priority, as the 0x10
    page's is."""
    c, tel, dec = power_rig()
    period = torque = 0
    for evt in range(1, 8):                              # 90 rpm: one event per 1365/2048 s
        c.advance(667)
        period += 1365
        torque += 600
        dec.page(bytes((0x12, evt, evt, 90, period & 0xFF, period >> 8,
                        torque & 0xFF, torque >> 8)), c.ticks_ms())
    assert tel.get("power") is not None                  # the page is decoded
    assert tel.get("cadence") == 90


# 22d' stays open until the owner has recorded a coast (decision
# 261230-231400-186). It needs data, not a choice: whether a meter that sends
# only the standard power page (0x10) keeps sending its last cadence byte
# when the crank stops, or sends 0 itself. The decoder publishes the byte as
# it comes; the power goes to 0 after 3 s without a new event.
#
# The owner's steps:
#   1. Menu > Sensors > Sensor debug log: on (setting `sensor_log`).
#   2. Ride with the power meter paired over ANT+, pedalling steadily.
#   3. Stop pedalling and coast for 10 s, cranks still. Pedal for a minute.
#      Coast for 10 s again. Stop.
#   4. Switch the log off (it writes what it holds) and copy c706/logs off
#      the device (the Wi-Fi web app's Device tab, sensors.slg ..
#      sensors.3.slg, or `tools/bringup.py pull`).
#   5. `tools/sensorlog.py --coast <the logs folder>`: one line per coast of
#      3 s or more, per page (10, 11, 12), with the cadence bytes the meter
#      sent and a reading. "the cadence byte is 0 after 3 s" on the 0x10 lines
#      of both coasts: the meter zeroes it itself; delete this test and close
#      22d'. "the cadence byte is still N after 3 s": zero the 0x10 cadence
#      after the 3 s that zero the power, remove the mark below. For the
#      pages themselves: `tools/sensorlog.py --dump --from S --to S` around
#      a coast's time.
@xf("22d'", "needs a sensor debug log of a coasting ANT+ power meter "
            "(tools/sensorlog.py --coast): whether a meter repeats its last "
            "cadence byte while the crank stands is not known, so the 0x10 page's "
            "cadence is published as sent")
def test_repeated_standard_power_event_stops_cadence():
    c, tel, dec = power_rig()
    for evt in range(1, 5):
        c.advance(250)
        acc = 200 * evt
        dec.page(bytes((0x10, evt, 0xFF, 90, acc & 0xFF, acc >> 8, 200, 0)), c.ticks_ms())
    assert tel.get("power") == 200 and tel.get("cadence") == 90
    last = bytes((0x10, 4, 0xFF, 90, 800 & 0xFF, 800 >> 8, 200, 0))
    for _ in range(20):                                  # 5 s of the same event
        c.advance(250)
        dec.page(last, c.ticks_ms())
    assert tel.get("power") == 0
    assert tel.get("cadence") in (None, 0)


def test_void_rmc_with_gga_still_coming_keeps_the_gga_fix_type():
    """The other side of 22b: a receiver that reports dead reckoning in GGA
    (quality 6) while RMC is void keeps that fix type, with no flicker
    between the two sentences of an epoch."""
    c, tel, g = gnss_rig()
    seen = set()
    for i in range(6):
        c.advance(1000)
        g.feed(nmea("GNRMC,1200%02d.000,V,,,,,,,170926,,,N" % i))
        seen.add(tel.get("fix_type"))
        g.feed(nmea("GNGGA,1200%02d.000,1000.0000,N,02000.0000,E,6,00,9.90,35.6,M,47.0,M,," % i))
        seen.add(tel.get("fix_type"))
    assert seen == {G.FIX_NONE, G.FIX_DR} or seen == {G.FIX_DR}
    assert tel.get("fix_type") == G.FIX_DR
    c.advance(1000)
    g.feed(nmea("GNRMC,120007.000,V,,,,,,,170926,,,N"))
    assert tel.get("fix_type") == G.FIX_DR               # one GGA late is not a loss


def test_grade_comes_back_with_the_altitude():
    c = ManualClock(ticks=1000)
    tel = Telemetry(c)
    r = ride.Ride(tel, profile.Profile({}))
    alt = 100.0

    def climb(n, with_alt):
        nonlocal alt
        for _ in range(n):
            alt += 0.5
            tel.put("wheel_speed", 10.0)
            if with_alt:
                tel.put("baro_alt", alt)
            c.advance(1000)
            r.tick()

    climb(20, True)
    climb(20, False)
    assert tel.get("grade") is None
    climb(3, True)
    assert tel.get("grade") is None                      # 30 m of base line first
    climb(10, True)
    assert 3.0 < tel.get("grade") < 7.0                  # 5 %, not a jump from the gap


@need_gfx
def test_gnss_lost_text_with_a_speed_sensor_says_where_distance_comes_from(app):
    app.ride.start()
    seen = []
    for i in range(3 + A.GNSS_LOST_S + 6):
        app.tel.put("wheel_speed", 8.0)
        if i < 3:
            app.tel.put("lat", 10.0)
            app.tel.put("lon", 20.0)
        frames(app, 1)
        b = app.banner
        if b is not None and b.title == "GNSS signal lost":
            seen.append(b.line1)
    assert seen and seen[0] == "Distance from the speed sensor only"
