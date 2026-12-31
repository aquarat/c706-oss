# SPDX-License-Identifier: GPL-3.0-or-later
"""Every value a sensor sends is used where a telemetry channel exists for it,
under the precedence of decision 261230-182300-163 (owner, 2026-12-30;
decision 261230-231300-185): the torque pages' cadence bytes, an FE-C
trainer's speed, cadence, power and heart rate, and the worst of a sensor's
batteries. Synthetic pages only."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from c706.compat import ManualClock  # noqa: E402
from c706.devices import ant_profiles as P  # noqa: E402
from c706.sensors import arbiter as A  # noqa: E402
from c706.telemetry.store import Telemetry  # noqa: E402

TRAINER = "ant:17"
METER = "ant:11"
STRAP = "ant:120"
BLE_STRAP = "ble:c7:06:00:00:00:01"
SPEED = "ant:123"


def rec():
    c = ManualClock(ticks=1000)
    got = []
    return c, got, (lambda ch, v, prio: got.append((ch, v, prio)))


def last(got, ch):
    v = [x for x in got if x[0] == ch]
    return v[-1] if v else None


def ct_page(evt, cad, period, torque):
    return bytes((0x12, evt & 0xFF, evt & 0xFF, cad, period & 0xFF, (period >> 8) & 0xFF,
                  torque & 0xFF, (torque >> 8) & 0xFF))


# ---- power meter torque pages ------------------------------------------------------

def test_crank_torque_cadence_byte_then_zero_after_three_still_seconds():
    c, got, out = rec()
    d = P.BikePower(out)
    period = torque = 0
    for evt in range(1, 6):
        c.advance(667)
        period += 1365
        torque += 600
        d.page(ct_page(evt, 88, period, torque), c.ticks_ms())
    assert last(got, "cadence") == ("cadence", 88, P.PRIO_FROM_POWER)
    assert d.cadence == 88
    assert not [x for x in got if x[0] == "cadence" and x[1] not in (88,)]   # the byte, not 90
    for _ in range(3):                         # repeated, no new event: the byte, held
        c.advance(250)
        d.page(ct_page(5, 88, period, torque), c.ticks_ms())
    assert last(got, "cadence")[1] == 88
    for _ in range(14):                        # 3.5 s more of the same event
        c.advance(250)
        d.page(ct_page(5, 88, period, torque), c.ticks_ms())
    assert last(got, "cadence")[1] == 0 and last(got, "power")[1] == 0


def test_crank_torque_without_a_cadence_byte_still_works_one_out():
    c, got, out = rec()
    d = P.BikePower(out)
    period = torque = 0
    for evt in range(1, 6):
        c.advance(667)
        period += 1365
        torque += 600
        d.page(ct_page(evt, 0xFF, period, torque), c.ticks_ms())
    ch, v, prio = last(got, "cadence")
    assert abs(v - 90.0) < 0.1 and prio == P.PRIO_FROM_POWER


def test_wheel_torque_cadence_byte_is_published():
    c, got, out = rec()
    d = P.BikePower(out)
    period = torque = 0
    for evt in range(1, 6):
        c.advance(500)
        period += 1024
        torque += 300
        d.page(bytes((0x11, evt, evt, 75, period & 0xFF, period >> 8, torque & 0xFF,
                      torque >> 8)), c.ticks_ms())
    assert last(got, "cadence") == ("cadence", 75, P.PRIO_FROM_POWER)
    assert last(got, "wheel_speed") is not None and last(got, "power") is not None
    got.clear()
    for _ in range(6):
        c.advance(250)
        d.page(bytes((0x11, 5, 5, 0xFF, period & 0xFF, period >> 8, torque & 0xFF,
                      torque >> 8)), c.ticks_ms())
    assert last(got, "cadence") is None        # 0xFF: no cadence from this page


# ---- FE-C trainer -----------------------------------------------------------------------

def fe16(speed_mm_s, hr=0xFF, hr_src=0, dist=0):
    return bytes((0x10, 25, 0, dist & 0xFF, speed_mm_s & 0xFF, speed_mm_s >> 8, hr,
                  hr_src | 0x04 | (3 << 4)))


def fe25(evt, cad, acc, inst):
    return bytes((0x19, evt & 0xFF, cad, acc & 0xFF, (acc >> 8) & 0xFF, inst & 0xFF,
                  (inst >> 8) & 0x0F, 3 << 4))


def test_trainer_speed_cadence_power_and_heart_rate():
    c, got, out = rec()
    d = P.make_decoder(P.FE, out)
    assert d.kind == "trainer"
    d.page(fe16(8333, hr=131, hr_src=3), c.ticks_ms())
    assert last(got, "wheel_speed") == ("wheel_speed", 8.333, P.PRIO_TRAINER_SPD)
    assert last(got, "hr") == ("hr", 131, P.PRIO_TRAINER)
    d.page(fe25(1, 92, 0, 210), c.ticks_ms())
    assert last(got, "power") == ("power", 210, P.PRIO_TRAINER)
    assert last(got, "cadence") == ("cadence", 92, P.PRIO_TRAINER_SPD)
    acc = 0
    for evt in range(2, 6):                    # accumulated power over the events
        c.advance(250)
        acc += 250
        d.page(fe25(evt, 92, acc, 999), c.ticks_ms())
    assert last(got, "power")[1] == 250
    c.advance(250)
    d.page(fe25(9, 92, acc + 4 * 200, 999), c.ticks_ms())     # three pages missed
    assert last(got, "power")[1] == 200
    for _ in range(14):                        # no new event for 3.5 s
        c.advance(250)
        d.page(fe25(9, 92, acc + 800, 0), c.ticks_ms())
    assert last(got, "power")[1] == 0


def test_trainer_invalid_fields_are_left_out():
    c, got, out = rec()
    d = P.make_decoder(P.FE, out)
    d.page(fe16(0xFFFF, hr=140, hr_src=0), c.ticks_ms())   # no speed; HR with no source
    d.page(fe25(1, 0xFF, 0, 0xFFF), c.ticks_ms())
    assert got == []
    d.page(fe16(0), c.ticks_ms())                          # standing: 0 m/s is a speed
    assert got == [("wheel_speed", 0.0, P.PRIO_TRAINER_SPD)]


def arb():
    c = ManualClock(ticks=1000)
    tel = Telemetry(c)
    return c, tel, A.Arbiter(tel, c.ticks_ms)


def test_a_power_meter_wins_power_from_a_trainer_both_ways():
    c, tel, a = arb()
    assert a.put(TRAINER, "power", 180, P.PRIO_TRAINER)
    c.advance(250)
    assert a.put(METER, "power", 200, P.PRIO_POWER_CT)      # the meter takes it at once
    for _ in range(8):
        c.advance(250)
        assert not a.put(TRAINER, "power", 180, P.PRIO_TRAINER)
        assert a.put(METER, "power", 201, P.PRIO_POWER_STD)
    assert a.owner("power") == METER and tel.get("power") == 201
    c.advance(3500)                                         # the meter goes quiet
    assert a.put(TRAINER, "power", 181, P.PRIO_TRAINER)
    assert a.owner("power") == TRAINER


def test_a_heart_rate_sensor_wins_from_a_trainer_on_either_radio():
    c, tel, a = arb()
    assert a.put(TRAINER, "hr", 120, P.PRIO_TRAINER)
    c.advance(250)
    assert a.put(BLE_STRAP, "hr", 125, P.PRIO_HR)           # BLE strap over an ANT+ trainer
    c.advance(250)
    assert not a.put(TRAINER, "hr", 120, P.PRIO_TRAINER)
    assert a.put(STRAP, "hr", 126, P.PRIO_HR)               # ANT+ strap over BLE strap
    assert a.owner("hr") == STRAP and tel.get("hr") == 126


def test_a_dedicated_speed_sensor_wins_speed_from_a_trainer():
    c, tel, a = arb()
    assert a.put(TRAINER, "wheel_speed", 8.0, P.PRIO_TRAINER_SPD)
    c.advance(250)
    assert a.put(SPEED, "wheel_speed", 8.2, P.PRIO_SENSOR)
    c.advance(250)
    assert not a.put(TRAINER, "wheel_speed", 8.0, P.PRIO_TRAINER_SPD)
    assert tel.get("wheel_speed") == 8.2


def test_a_trainer_alone_gives_an_indoor_ride_its_speed_and_distance():
    """Decision 261230-182000-160 left a trainer's own speed and distance:
    with FE-C page 16 the ride counts speed x time (a wheel source without
    revolutions), and auto-pause follows that speed."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from test_telemetry_ride import Sim
    from c706.telemetry import ride as ride_mod
    from c706.telemetry.profile import Profile
    sim = Sim(Profile({"ride_type": "indoor", "auto_lap_m": 0}), gnss=False, wheel=False,
              baro=False)
    a = A.Arbiter(sim.tel, sim.clock.ticks_ms)
    d = P.make_decoder(P.FE, lambda ch, v, prio: a.put(TRAINER, ch, v, prio))
    sim.ride.start()
    acc = 0
    for k in range(60):
        acc += 200
        d.page(fe16(10000), sim.clock.ticks_ms())              # 10 m/s
        d.page(fe25(k, 90, acc, 200), sim.clock.ticks_ms())
        sim.step(None, None, 0.0, 0.0)
    assert sim.ride.state == ride_mod.RUNNING
    assert sim.tel.get("speed") == 10.0 and sim.tel.get("power") == 200
    assert 580 <= sim.ride.total.distance <= 600              # m
    for _ in range(5):
        d.page(fe16(0), sim.clock.ticks_ms())
        d.page(fe25(59, 0, acc, 0), sim.clock.ticks_ms())
        sim.step(None, None, 0.0, 0.0)
    assert sim.ride.state == ride_mod.AUTOPAUSED


# ---- batteries --------------------------------------------------------------------------

def b52(ident, n, status, volts=3):
    return bytes((0x52, 0xFF, (ident << 4) | n, 0, 0, 0, 0x80, (status << 4) | volts))


def test_worst_of_two_pedal_batteries_is_the_meters():
    c, got, out = rec()
    d = P.BikePower(out)
    d.page(b52(1, 2, 2), c.ticks_ms())                     # left good
    d.page(b52(2, 2, 4, volts=2), c.ticks_ms())             # right low
    assert d.batt_text() == "low" and abs(d.batt_v - 2.5) < 1e-6
    d.page(b52(1, 2, 2), c.ticks_ms())                     # left again: still the right's
    assert d.batt_text() == "low"
    d.page(b52(2, 2, 3), c.ticks_ms())                     # right replaced: ok
    assert d.batt_text() == "ok"


def test_single_battery_page_as_before():
    c, got, out = rec()
    d = P.BikePower(out)
    d.page(bytes((0x52, 0xFF, 0xFF, 0x10, 0, 0, 0x80, 0x33)), c.ticks_ms())
    assert d.batt_text() == "ok" and abs(d.batt_v - 3.5) < 1e-6 and d.op_time_s == 256   # 16 s units
    d.page(b52(1, 1, 4), c.ticks_ms())                     # one battery, numbered
    assert d.batt_text() == "low"
