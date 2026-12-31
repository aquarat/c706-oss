# SPDX-License-Identifier: GPL-3.0-or-later
"""A BLE sensor that is connected and sends nothing (external review 261230,
finding 06; decision 261230-114800-122).

Its values are assumed, not measured: the rate it held, then 0 after 3 s
(many speed and cadence sensors go quiet at a standstill). The arbiter
publishes an assumed value only for the channel's owner or when nobody
measures the channel, never renews the owner's hold with it, and drops an
assumed wheel speed of 0 while GNSS shows movement. All inputs are synthetic."""

import asyncio
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import sim  # noqa: E402

sim.setup_paths()

from test_sensors_manager import _ble_rig, _pair_all, _virtual  # noqa: E402

from c706.compat import ManualClock  # noqa: E402
from c706.sensors import arbiter as AR  # noqa: E402
from c706.telemetry import profile, ride  # noqa: E402
from c706.telemetry.store import Telemetry  # noqa: E402

M_PER_DEG = 111195.0


def rig():
    c = ManualClock(ticks=1000)
    tel = Telemetry(c)
    return c, tel, AR.Arbiter(tel, c.ticks_ms)


# ---------------------------------------------------------------- the arbiter

def test_assumed_value_is_published_for_the_owner_without_renewing_its_hold():
    c, tel, a = rig()
    assert a.put("ble:csc", "cadence", 90, 2)
    for _ in range(3):                                   # the held rate, once a second
        c.advance(1000)
        assert a.put("ble:csc", "cadence", 90, AR.SILENT)
    assert tel.get("cadence") == 90
    c.advance(100)                                       # 3.1 s after the last measurement
    assert a.owner("cadence") is None
    assert a.put("ant:11", "cadence", 85, 1)             # a lower prio that measures takes over
    assert a.owner("cadence") == "ant:11" and tel.get("cadence") == 85


def test_assumed_value_never_takes_a_channel_from_a_source_that_measures():
    c, tel, a = rig()
    assert a.put("ant:11", "cadence", 85, 1)
    n = a.rejected
    assert not a.put("ble:csc", "cadence", 0.0, AR.SILENT)    # prio 2 when it measures
    assert tel.get("cadence") == 85 and a.rejected == n + 1
    c.advance(AR.HOLD_MS + 1)                            # nobody measures any more
    assert a.put("ble:csc", "cadence", 0.0, AR.SILENT)
    assert tel.get("cadence") == 0.0
    assert a.owner("cadence") is None                    # and the zero holds nothing
    assert a.put("ant:11", "cadence", 84, 1)
    assert tel.get("cadence") == 84


def test_assumed_value_on_a_channel_nobody_has_fed():
    c, tel, a = rig()
    assert a.put("ble:pm", "power", 0, AR.SILENT)
    assert tel.get("power") == 0 and a.owner("power") is None
    assert a.put("ant:11", "power", 200, 3)
    assert tel.get("power") == 200


def test_assumed_standing_wheel_is_dropped_while_gnss_moves():
    c, tel, a = rig()
    assert a.put("ble:csc", "wheel_speed", 8.0, 2)
    c.advance(3500)
    tel.put("gnss_speed", 8.0)
    assert not a.put("ble:csc", "wheel_speed", 0.0, AR.SILENT)
    assert tel.get("wheel_speed") == 8.0 and a.gnss_moving == 1
    c.advance(600)                                       # 4.1 s: the sensor's value is stale
    tel.put("gnss_speed", 8.0)
    assert tel.get("wheel_speed") is None and tel.get("speed") == 8.0


def test_assumed_standing_wheel_stands_without_gnss_movement():
    for gnss in (None, 0.0, AR.GNSS_MOVING - 0.05):
        c, tel, a = rig()
        assert a.put("ble:csc", "wheel_speed", 8.0, 2)
        c.advance(3500)
        if gnss is not None:
            tel.put("gnss_speed", gnss)
        assert a.put("ble:csc", "wheel_speed", 0.0, AR.SILENT)
        assert tel.get("wheel_speed") == 0.0 and tel.get("speed") == 0.0


def test_held_wheel_speed_is_not_dropped_for_gnss_movement():
    c, tel, a = rig()
    assert a.put("ble:csc", "wheel_speed", 8.0, 2)
    c.advance(1000)
    tel.put("gnss_speed", 7.5)
    assert a.put("ble:csc", "wheel_speed", 8.0, AR.SILENT)    # between two notifications
    assert tel.get("speed") == 8.0


def test_measured_standing_wheel_beats_gnss_movement():
    """A sensor that keeps notifying an unchanged count measures the stop
    (a rear-wheel sensor on a trainer, GNSS drifting by the window)."""
    c, tel, a = rig()
    assert a.put("ble:csc", "wheel_speed", 8.0, 2)
    c.advance(3500)
    tel.put("gnss_speed", 3.0)
    assert a.put("ble:csc", "wheel_speed", 0.0, 2)
    assert tel.get("speed") == 0.0


# ---------------------------------------------------------------- through the manager

def _silent_speed_sensor(tmp_path, gnss_speed, seconds=12):
    """A ride with a BLE speed sensor that stops notifying while its link
    stays up; gnss_speed None: no fix at all (indoors)."""
    out = {}

    async def go(clock):
        radio, ble, tel, sm = _ble_rig(tmp_path, ("csc",), clock=clock)
        src = {"speed": 8.0, "cadence": 80.0}
        radio.peripherals[0].source = lambda: src
        task = asyncio.ensure_future(sm.run())
        sm.scan(True)
        await asyncio.sleep(3)
        _pair_all(sm)
        sm.scan(False)
        await asyncio.sleep(8)
        assert sm.ble_sensors[0].state == "connected"
        r = ride.Ride(tel, profile.Profile({}))
        pos = [0.0]
        gs = [8.0 if gnss_speed is not None else None]

        async def second():
            if gs[0] is not None:
                pos[0] += gs[0] / M_PER_DEG
                tel.put("gnss_speed", gs[0])
                tel.put("lat", 10.0 + pos[0])
                tel.put("lon", 20.0)
            await asyncio.sleep(1)
            r.tick()

        await second()
        r.start()
        for _ in range(5):
            await second()
        src.clear()                                      # link up, no notifications
        gs[0] = gnss_speed
        speeds = []
        for _ in range(seconds):
            await second()
            speeds.append(tel.get("speed"))
        out["link"] = sm.ble_sensors[0].state
        out["state"] = r.state
        out["speeds"] = speeds
        out["dropped"] = sm.arb.gnss_moving
        out["dist_m"] = r.total.dist_mm / 1000.0
        task.cancel()

    _virtual(go)
    return out


def test_silent_speed_sensor_at_a_real_stop_still_auto_pauses(tmp_path):
    o = _silent_speed_sensor(tmp_path, 0.0)
    assert o["link"] == "connected"
    assert o["state"] == ride.AUTOPAUSED
    assert o["speeds"][-1] == 0.0 and o["dropped"] == 0


def test_silent_speed_sensor_indoors_still_auto_pauses(tmp_path):
    o = _silent_speed_sensor(tmp_path, None)
    assert o["state"] == ride.AUTOPAUSED
    assert o["speeds"][-1] == 0.0


def test_silent_speed_sensor_with_gnss_movement_shows_gnss_speed(tmp_path):
    o = _silent_speed_sensor(tmp_path, 6.0)
    assert o["link"] == "connected" and o["state"] == ride.RUNNING
    assert 0.0 not in o["speeds"], o["speeds"]           # the assumed zero is never shown
    assert o["speeds"][-1] == 6.0 and o["dropped"] >= 5


def test_silent_speed_sensor_with_gnss_movement_keeps_the_distance(tmp_path):
    """5 s at 8 m/s by the wheel, then 30 s at 6 m/s that only GNSS sees: the
    GNSS distance of the silence is kept back for the hold-off, then counted
    in full (decision 261230-121200-124)."""
    o = _silent_speed_sensor(tmp_path, 6.0, seconds=30)
    assert o["state"] == ride.RUNNING
    assert 205.0 <= o["dist_m"] <= 222.0, o["dist_m"]


def test_single_silent_power_meter_still_reads_zero(tmp_path):
    """One BLE power meter that goes quiet (coasting): power 0 for as long as
    the link is up, as before the assumed values got their own prio."""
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
        assert tel.get("power") == 230
        src.clear()
        seen = []
        for _ in range(12):
            await asyncio.sleep(1)
            seen.append((tel.get("power"), tel.get("cadence")))
        out["seen"] = seen
        out["source"] = sm.power_source()
        task.cancel()

    _virtual(go)
    assert [p for p, _c in out["seen"][4:]] == [0] * 8, out["seen"]
    assert (0, 0.0) in out["seen"]                       # cadence 0 once, then stale
    assert out["source"] is not None and out["source"].kind == "power"


# ---------------------------------------------------------------- travel, not drift
# (fable review 261230 sens-4; decision 261230-161000-155)

def _travel(a, c, tel, seconds, speed, pos, heading=(1.0, 0.0)):
    """`seconds` of GNSS at `speed` along `heading`, the arbiter looking once
    a second as it does with a sensor's wheel speed; -> its last answer."""
    ok = False
    for _ in range(seconds):
        c.advance(1000)
        pos[0] += speed * heading[0] / M_PER_DEG
        pos[1] += speed * heading[1] / M_PER_DEG
        tel.put("gnss_speed", speed)
        tel.put("lat", 10.0 + pos[0])
        tel.put("lon", 20.0 + pos[1])
        ok = a.gnss_travel(c.ticks_ms())
    return ok


def test_a_fast_gnss_speed_is_travel_at_once():
    c, tel, a = rig()
    assert _travel(a, c, tel, 1, AR.GNSS_FAST, [0.0, 0.0])
    tel.put("gnss_speed", AR.GNSS_FAST)                  # and without a position
    tel.put("lat", None)
    assert a.gnss_travel(c.ticks_ms())


def test_a_slow_gnss_speed_is_travel_once_ground_is_covered():
    c, tel, a = rig()
    pos = [0.0, 0.0]
    assert not _travel(a, c, tel, 10, 2.0, pos)          # 18 m from the first look
    assert _travel(a, c, tel, 5, 2.0, pos)               # 28 m
    assert _travel(a, c, tel, 60, 2.0, pos)              # and stays travel while it goes on
    assert not _travel(a, c, tel, 1, 0.2, pos)           # a stop ends it at once
    assert not _travel(a, c, tel, 5, 2.0, pos)           # and ground counts from there


def test_drift_covers_no_ground():
    """0.8 m/s reported for a minute while the position wanders inside a few
    metres (a standing receiver under a poor sky)."""
    c, tel, a = rig()
    pos = [0.0, 0.0]
    seen = []
    for i in range(60):
        h = ((1.0, 0.0), (0.0, 1.0), (-1.0, 0.0), (0.0, -1.0))[(i // 4) % 4]
        seen.append(_travel(a, c, tel, 1, 0.8, pos, h))
    assert not any(seen)


def test_ground_covered_stops_counting_when_it_is_not_covered_again():
    """Travel, then a speed that stays above the threshold with no ground
    covered: the answer lapses within one window."""
    c, tel, a = rig()
    pos = [0.0, 0.0]
    assert _travel(a, c, tel, 20, 2.0, pos)
    seen = [_travel(a, c, tel, 1, 0.8, pos, ((1.0, 0.0), (-1.0, 0.0))[i % 2]) for i in range(40)]
    assert seen[0] and not seen[-1]
    assert seen.index(False) <= AR.GNSS_WINDOW_MS // 1000 + 1


def test_a_position_jump_is_not_travel_by_itself():
    c, tel, a = rig()
    pos = [0.0, 0.0]
    assert not _travel(a, c, tel, 2, 0.8, pos)
    pos[0] += 40.0 / M_PER_DEG                           # the fix jumps 40 m
    assert not _travel(a, c, tel, 1, 0.8, pos)
    assert not _travel(a, c, tel, 1, 0.1, pos)           # and the speed falls again


def test_ground_is_not_counted_over_a_time_nobody_looked():
    c, tel, a = rig()
    pos = [0.0, 0.0]
    assert not _travel(a, c, tel, 2, 2.0, pos)
    c.advance(60000)                                     # no wheel speed from any sensor
    pos[0] += 500.0 / M_PER_DEG
    assert not _travel(a, c, tel, 1, 2.0, pos)
    assert _travel(a, c, tel, 14, 2.0, pos)


def test_assumed_standing_wheel_stands_against_a_slow_gnss_speed_without_ground():
    c, tel, a = rig()
    assert a.put("ble:csc", "wheel_speed", 8.0, 2)
    pos = [0.0, 0.0]
    for _ in range(8):                                   # 8 s of drift at 2.9 km/h
        _travel(a, c, tel, 1, 0.8, pos)
        assert a.put("ble:csc", "wheel_speed", 0.0, AR.SILENT)
    assert tel.get("wheel_speed") == 0.0 and tel.get("speed") == 0.0 and a.gnss_moving == 0


def _quiet_sensor_ride(gnss, ride_s=60, ride_speed=8.4, auto_pause=True):
    """A ride with a BLE speed sensor through the real client: `ride_s`
    seconds with notifications at `ride_speed`, then the sensor says nothing
    with its link up while GNSS reports gnss(s) m/s, s counted from the last
    notification. -> per second of the silence (state, fused speed), the
    metres counted in it, and the arbiter."""
    from c706 import compat
    from c706.ble import csc

    class Conn:
        connected = True

    c = ManualClock(ticks=1000)
    real = compat.ticks_ms
    compat.ticks_ms = c.ticks_ms
    try:
        tel = Telemetry(c)
        arb = AR.Arbiter(tel, c.ticks_ms)
        r = ride.Ride(tel, profile.Profile({"wheel_mm": 2100, "auto_pause": auto_pause}))
        r.start()
        sp = csc.CscClient(Conn(), None, lambda ch, v, p=0: arb.put("ble:csc", ch, v, p))
        revs = wt = 0
        pos = 0.0
        seen = []
        dist0 = 0
        per_s = ride_speed / 2.1                         # revolutions a second
        s = 0
        while True:
            gs = ride_speed if s < ride_s else gnss(s - ride_s)
            if gs is None:
                break
            c.advance(1000)
            if s < ride_s:
                revs = int((s + 1) * per_s)
                wt = int((s + 1) * 1024) & 0xFFFF
                sp.value(bytes((0x01, revs & 0xFF, (revs >> 8) & 0xFF, 0, 0, wt & 0xFF, wt >> 8)))
            pos += gs / M_PER_DEG
            tel.put("gnss_speed", gs)
            tel.put("lat", 10.0 + pos)
            tel.put("lon", 20.0)
            sp.tick(c.ticks_ms())
            r.tick()
            if s == ride_s - 1:
                dist0 = r.total.dist_mm
            if s >= ride_s:
                seen.append((r.state, tel.get("speed")))
            s += 1
    finally:
        compat.ticks_ms = real
    return seen, (r.total.dist_mm - dist0) / 1000.0, arb


def _resumes(seen):
    return sum(1 for i in range(1, len(seen))
               if seen[i - 1][0] == ride.AUTOPAUSED and seen[i][0] == ride.RUNNING)


def test_a_stop_stays_paused_through_drift_bursts():
    """A 4 min stop, GNSS at 0.8 m/s for 5 s (then 8 s) in every 30: before
    decision 155 the ride resumed 7 times and counted 29 s and 11 m of the
    stop (53 s and 34 m with the longer bursts)."""
    for burst in (5, 8):
        seen, dist_m, _arb = _quiet_sensor_ride(
            lambda s: None if s >= 240 else 0.8 if (s + 20) % 30 < burst else 0.1)
        assert seen[8][0] == ride.AUTOPAUSED, seen[:10]
        assert _resumes(seen) == 0 and dist_m == 0.0, (burst, _resumes(seen), dist_m)


def test_drift_that_begins_as_the_wheel_stops_only_delays_the_pause():
    """GNSS still at 0.8 m/s for 8 s after the last revolution: for GNSS the
    bike has not stopped yet (the ground covered before counts), so the pause
    comes when the speed falls, with the metres GNSS saw until then. Later
    bursts change nothing."""
    seen, dist_m, _arb = _quiet_sensor_ride(
        lambda s: None if s >= 240 else 0.8 if s % 30 < 8 else 0.1)
    assert seen[12][0] == ride.AUTOPAUSED, seen[:14]
    assert _resumes(seen) == 0
    assert dist_m <= 8 * 0.8, dist_m


def test_a_stop_pauses_within_one_window_when_the_drift_never_stops():
    """GNSS never falls below 2 km/h at the stop: the travel seen before the
    stop lapses after one window without ground covered."""
    seen, dist_m, _arb = _quiet_sensor_ride(lambda s: None if s >= 120 else 0.7 + 0.2 * (s % 2))
    states = [st for st, _v in seen]
    assert ride.AUTOPAUSED in states
    first = states.index(ride.AUTOPAUSED)
    # a straight line at 0.8 m/s is the worst case for the ground rule: 24 m in 30 s
    assert first <= AR.GNSS_WINDOW_MS // 1000 + 10, first
    assert _resumes(seen) == 0


def test_sensor_going_silent_on_a_slow_climb_does_not_pause_the_ride():
    """Decision 122's case below GNSS_FAST: 2.2 m/s (8 km/h) when the sensor
    stops sending. The ground covered while it still sent counts, so the
    assumed zero is never shown and the ride never pauses."""
    assert 2.2 < AR.GNSS_FAST
    seen, dist_m, arb = _quiet_sensor_ride(lambda s: None if s >= 60 else 2.2, ride_speed=2.2)
    assert all(st == ride.RUNNING for st, _v in seen), seen
    assert 0.0 not in [v for _st, v in seen]
    assert seen[-1][1] == 2.2 and arb.gnss_moving > 50
    assert 110.0 <= dist_m <= 135.0, dist_m             # 60 s at 2.2 m/s, by GNSS after the hold-off


def test_setting_off_with_a_silent_sensor_resumes_the_ride():
    """A stop with the sensor quiet, then the bike moves and the sensor still
    says nothing (it has failed). The ride resumes once GNSS shows travel:
    within 16 s at 2.5 m/s (25 m of ground, then the 4 s the sensor's last
    value lives), within 6 s at GNSS_FAST or more."""
    for speed, within in ((2.5, 16), (5.0, 6)):
        seen, _d, _arb = _quiet_sensor_ride(
            lambda s: None if s >= 80 else 0.0 if s < 40 else speed)
        assert seen[39][0] == ride.AUTOPAUSED
        states = [st for st, _v in seen[40:]]
        assert ride.RUNNING in states, (speed, states)
        assert states.index(ride.RUNNING) < within, (speed, states.index(ride.RUNNING))
        assert states[-1] == ride.RUNNING and seen[-1][1] == speed
