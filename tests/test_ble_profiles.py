# SPDX-License-Identifier: GPL-3.0-or-later
"""BLE profile parsers against hand-built packets from the GATT specifications
(field order and units), flag combinations, rollovers, stop detection and
truncated packets; and the clients' telemetry on a fake connection."""

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from c706 import compat  # noqa: E402
from c706.ble import client, cps, csc, hrs, revs, uuids  # noqa: E402
from c706.ble.central import Characteristic, Gatt, Service  # noqa: E402


def h(s):
    return bytes.fromhex(s.replace(" ", ""))


# ---------------------------------------------------------------- heart rate

@pytest.mark.parametrize("pkt, want", [
    ("00 48", (72, None, None, [])),                       # uint8, nothing else
    ("01 48 01", (328, None, None, [])),                   # uint16 value
    ("06 50", (80, True, None, [])),                       # contact supported + detected
    ("04 00", (0, False, None, [])),                       # supported, not detected
    ("08 5A 34 12", (90, None, 0x1234, [])),               # energy expended
    ("10 5A 00 04", (90, None, None, [1000])),             # RR 1024/1024 s
    ("19 01 01 34 12 00 04 00 02", (257, None, 0x1234, [1000, 500])),
    ("16 4A 21 03 1E 03", (74, True, None, [782, 779])),   # typical strap packet
    ("10 5A 00", (90, None, None, [])),                    # half an RR interval: dropped
    ("18 5A 34", (90, None, None, [])),                    # energy cut short
])
def test_hr_parse(pkt, want):
    assert hrs.parse(h(pkt)) == want


@pytest.mark.parametrize("pkt", ["", "00", "01 48"])
def test_hr_parse_short(pkt):
    with pytest.raises(ValueError):
        hrs.parse(h(pkt))


def test_hr_build_roundtrip():
    for args in ((60,), (300,), (140, True, 500, (440, 441)), (120, False)):
        b = hrs.build(*args)
        hr, contact, energy, rr = hrs.parse(b)
        assert hr == args[0]
        if len(args) > 1:
            assert contact == args[1]
        if len(args) > 3:
            assert rr == [(v * 1000 + 512) >> 10 for v in args[3]]


# ---------------------------------------------------------------- cycling power

FULL = ("FF 1F" "FA 00" "64" "23 01" "03 02 01 00 00 08" "10 00 00 04" "2C 01 CE FF"
        "40 01 E0 FF" "23 61 45" "5A 00" "0E 01" "64 00")


def test_cps_all_flags_field_order():
    m = cps.parse_measurement(h(FULL))
    assert m.flags == 0x1FFF and not m.truncated
    assert m.power == 250
    assert m.balance == 50.0 and m.balance_left
    assert m.acc_torque == 0x0123 and m.torque_crank
    assert m.wheel_revs == 0x00010203 and m.wheel_time == 0x0800
    assert m.crank_revs == 16 and m.crank_time == 0x0400
    assert (m.force_max, m.force_min) == (300, -50)
    assert (m.torque_max, m.torque_min) == (10.0, -1.0)
    assert (m.angle_max, m.angle_min) == (0x123, 0x456)
    assert (m.tds, m.bds) == (90, 270)
    assert m.energy_kj == 100 and m.offset_comp


def test_cps_build_matches_hand_packet():
    b = cps.build_measurement(250, balance=50.0, balance_left=True, acc_torque=0x0123,
                              wheel=(0x00010203, 0x0800), crank=(16, 0x0400),
                              force=(300, -50), torque=(320, -32), angles=(0x123, 0x456),
                              tds=90, bds=270, energy_kj=100, offset_comp=True)
    # build() sets bit 3 only through acc_torque's source, which it leaves at wheel based
    assert b[2:] == h(FULL)[2:]
    assert (b[0] | b[1] << 8) == 0x1FF7


@pytest.mark.parametrize("pkt, power, crank, wheel", [
    ("00 00 C8 00", 200, None, None),
    ("00 00 F6 FF", -10, None, None),                              # sint16
    ("20 00 C8 00 0A 00 00 08", 200, (10, 2048), None),
    ("10 00 2C 01 FF FF FF FF 00 F8", 300, None, (0xFFFFFFFF, 0xF800)),
    ("30 00 2C 01 05 00 00 00 00 08 0A 00 00 04", 300, (10, 1024), (5, 2048)),
])
def test_cps_flag_combinations(pkt, power, crank, wheel):
    m = cps.parse_measurement(h(pkt))
    assert m.power == power
    assert (None if m.crank_revs is None else (m.crank_revs, m.crank_time)) == crank
    assert (None if m.wheel_revs is None else (m.wheel_revs, m.wheel_time)) == wheel


def test_cps_truncated():
    m = cps.parse_measurement(h("21 00 C8 00 60 0A 00"))     # balance, crank cut short
    assert m.power == 200 and m.balance == 48.0 and m.crank_revs is None and m.truncated
    with pytest.raises(ValueError):
        cps.parse_measurement(h("00 00 C8"))
    # one Measurement reused: fields of the previous packet do not leak
    m = cps.Measurement()
    cps.parse_measurement(h(FULL), m)
    cps.parse_measurement(h("00 00 64 00"), m)
    assert m.power == 100 and m.energy_kj is None and m.wheel_revs is None


def test_cps_feature_and_control_point():
    assert cps.parse_feature(h("0F 02 08 00")) == 0x0008020F
    names = cps.feature_names(0x0008020F)
    assert "pedal power balance" in names and "offset compensation" in names
    assert "enhanced offset compensation" in names
    assert cps.cp_request(cps.OP_START_OFFSET_COMP) == b"\x0c"
    assert cps.parse_cp_response(h("20 0C 01 38 01")) == (12, 1, h("38 01"))
    assert cps.parse_cp_response(h("20 05 01 59 01")) == (5, 1, h("59 01"))
    with pytest.raises(ValueError):
        cps.parse_cp_response(h("0C 01"))


# ---------------------------------------------------------------- CSC

def test_csc_parse():
    assert csc.parse(h("03 0A 00 00 00 00 04 05 00 00 08")) == (10, 1024, 5, 2048)
    assert csc.parse(h("01 0A 00 00 00 00 04")) == (10, 1024, None, None)
    assert csc.parse(h("02 05 00 00 08")) == (None, None, 5, 2048)
    assert csc.parse(h("03 0A 00 00 00 00 04 05 00")) == (10, 1024, None, None)   # crank cut
    assert csc.parse(h("03 0A 00")) == (None, None, None, None)
    with pytest.raises(ValueError):
        csc.parse(b"")
    assert csc.parse(csc.build(wheel=(0x12345678, 0xABCD), crank=(0x1234, 0x5678))) == \
        (0x12345678, 0xABCD, 0x1234, 0x5678)


# ---------------------------------------------------------------- revolution counters

def test_revs_rollover_32_bit_wheel_and_16_bit_time():
    r = revs.RevCounter(32, 1024)
    assert r.update(0xFFFFFFFF, 0xFC00, 0) == (None, 0)
    rate, dr = r.update(0x00000003, 0x0400, 1000)        # 4 revs in 0x0800/1024 = 2 s
    assert dr == 4 and rate == 2.0


def test_revs_rollover_crank_16_bit():
    r = revs.RevCounter(16, 1024)
    r.update(0xFFFE, 0xFF00, 0)
    rate, dr = r.update(0x0001, 0x0100, 1000)            # 3 revs in 512/1024 s
    assert dr == 3 and rate == 6.0


def test_revs_cps_wheel_time_2048():
    r = revs.RevCounter(32, 2048)
    r.update(100, 0, 0)
    rate, dr = r.update(104, 4096, 2000)
    assert (rate, dr) == (2.0, 4)


def test_revs_hold_then_stop():
    r = revs.RevCounter(16, 1024)
    r.update(0, 0, 0)
    r.update(2, 1024, 1000)
    assert r.update(2, 1024, 2000) == (2.0, 0)           # held between events
    assert r.update(2, 1024, 4100) == (0.0, 0)           # > 3 s without an event
    r2 = revs.RevCounter(16, 1024)
    r2.update(0, 0, 0)
    r2.update(2, 1024, 1000)
    assert not r2.tick(3000)
    assert r2.tick(4500) and r2.rate == 0.0


def test_revs_ignores_bad_steps():
    r = revs.RevCounter(16, 1024, max_rate_hz=250 / 60.0)
    r.update(0, 0, 0)
    assert r.update(1, 0, 500) == (None, 0)              # count without a time step
    assert r.update(10, 1024, 1000) == (None, 10)        # 600 rpm: rate rejected, revs kept
    assert r.update(5000, 2048, 2000) == (None, 0)       # jump: restart
    r.update(5002, 3072, 3000)
    assert r.rate == 2.0
    # a gap longer than the event-time wrap (64 s): no bogus delta
    assert r.update(5100, 100, 3000 + 70000) == (0.0, 0)


# ---------------------------------------------------------------- clients on a fake link

class FakeConn:
    def __init__(self, values=None):
        self.connected = True
        self.subs = {}
        self.writes = []
        self.values = values or {}
        self.central = None

    async def read(self, ch, timeout_ms=0):
        return self.values.get(ch.uuid, b"")

    async def subscribe(self, ch, cb, indicate=False, timeout_ms=0):
        self.subs[ch.uuid] = cb

    async def write(self, ch, data, response=True, timeout_ms=0):
        self.writes.append((ch.uuid, bytes(data)))


def table(svc, chars):
    s = Service(svc, 1, 40)
    h_ = 2
    for u, props in chars:
        s.chars.append(Characteristic(s, u, h_, h_ + 1, props))
        h_ += 3
    return Gatt([s])


def run(coro):
    import asyncio
    return asyncio.run(coro)


def test_hr_client_publishes(monkeypatch):
    out = []
    g = table(uuids.HEART_RATE, [(uuids.HR_MEASUREMENT, 0x10), (uuids.BODY_SENSOR_LOCATION, 0x02)])
    c = FakeConn({uuids.BODY_SENSOR_LOCATION: b"\x01"})
    cl = hrs.HeartRateClient(c, g, lambda ch, v, p: out.append((ch, v, p)))
    assert run(cl.setup()) and cl.location == "Chest"
    cb = c.subs[uuids.HR_MEASUREMENT]
    cb(h("16 4A 21 03 1E 03"))
    assert out == [("hr", 74, 1), ("rr", 782, 0), ("rr", 779, 0)]    # a sensor: PRIO_HR
    out.clear()
    cb(h("04 00"))                 # strap off the skin: nothing
    cb(b"\x01")                    # broken: counted
    assert out == [] and cl.bad == 1 and cl.contact is False


def test_cps_client_publishes_and_stops(monkeypatch):
    now = [10000]
    monkeypatch.setattr(compat, "ticks_ms", lambda: now[0])
    out = []
    g = table(uuids.CYCLING_POWER, [(uuids.CP_MEASUREMENT, 0x10), (uuids.CP_FEATURE, 0x02),
                                    (uuids.CP_CONTROL_POINT, 0x28)])
    c = FakeConn({uuids.CP_FEATURE: h("0D 02 00 00")})
    cl = cps.CyclingPowerClient(c, g, lambda ch, v, p: out.append((ch, v, p)), wheel_mm=2000)
    assert run(cl.setup()) and cl.can_calibrate()
    cb = c.subs[uuids.CP_MEASUREMENT]
    cb(cps.build_measurement(210, balance=48.0, crank=(100, 0), wheel=(1000, 0)))
    now[0] += 1000
    cb(cps.build_measurement(220, balance=48.0, crank=(101, 683), wheel=(1004, 2048)))
    d = dict((ch, (v, p)) for ch, v, p in out)
    assert d["power"] == (220, client.PRIO_POWER)
    assert d["balance"] == (52.0, 0)
    assert abs(d["cadence"][0] - 60 * 1024 / 683) < 0.01 and d["cadence"][1] == client.PRIO_FROM_POWER
    assert d["wheel_speed"] == (8.0, client.PRIO_FROM_POWER)      # 4 rev/s x 2.0 m
    assert ("wheel_revs_delta", 4, client.PRIO_FROM_POWER) in out
    out.clear()
    now[0] += 3500                 # silent meter (coasting): power and cadence 0
    cl.tick(now[0])
    # assumed, not measured: another meter that sends may take the channel
    assert ("power", 0, client.PRIO_SILENT) in out and ("cadence", 0.0, client.PRIO_SILENT) in out
    # unknown balance reference: not published
    out.clear()
    cb(cps.build_measurement(200, balance=48.0, balance_left=False))
    assert [o for o in out if o[0] == "balance"] == []


def test_csc_client_stop_while_connected(monkeypatch):
    now = [5000]
    monkeypatch.setattr(compat, "ticks_ms", lambda: now[0])
    out = []
    g = table(uuids.CSC, [(uuids.CSC_MEASUREMENT, 0x10), (uuids.CSC_FEATURE, 0x02)])
    c = FakeConn({uuids.CSC_FEATURE: b"\x02\x00"})
    cl = csc.CscClient(c, g, lambda ch, v, p: out.append((ch, v, p)), wheel_mm=2100)
    run(cl.setup())
    assert cl.bat_channel == "bat_cadence"          # crank only
    cb = c.subs[uuids.CSC_MEASUREMENT]
    cb(csc.build(crank=(10, 0)))
    now[0] += 1000
    cb(csc.build(crank=(11, 640)))
    assert out[-1] == ("cadence", 96.0, client.PRIO_SENSOR)
    out.clear()
    now[0] += 1000
    cl.tick(now[0])                                  # held: nothing received, so assumed
    assert out == [("cadence", 96.0, client.PRIO_SILENT)]
    now[0] += 2500
    out.clear()
    cl.tick(now[0])                                  # sensor went quiet: 0, not stale
    assert out == [("cadence", 0.0, client.PRIO_SILENT)]


def test_registry_classify_and_make_clients():
    from c706.ble import adv
    a = adv.Advert(1, bytes(6))
    a.update(0, adv.build(services=(uuids.CSC, uuids.CYCLING_POWER)), -50)
    assert client.classify(a).kind == "power"        # lowest rank wins
    b = adv.Advert(1, bytes(6))
    b.update(0, adv.build(name="x"), -50)
    assert client.classify(b) is None
    g = Gatt([Service(uuids.HEART_RATE, 1, 5), Service(uuids.CSC, 6, 9)])
    kinds = [c.kind for c in client.make_clients(FakeConn(), g, None)]
    assert kinds == ["csc", "hr"]
    p = client.register("test", "Test", 0xFFF0, None, match=lambda adv_: adv_.name == "x", rank=5)
    try:
        assert client.classify(b) is p
    finally:
        client.PROFILES.remove(p)
    assert client.parse_battery(b"\x57") == 87 and client.parse_battery(b"\xc8") is None
