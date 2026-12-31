# SPDX-License-Identifier: GPL-3.0-or-later
"""MicroPython gate for the BLE layer (run by tests/test_build_mpunix.py under
the unix port, single-precision floats; plain asserts, no pytest).

The parsers and counters, then the whole flow on real time: the emulated
radio (sim/ble_emu.py, kept to the MicroPython subset) -> Central -> search
-> pair -> connect -> profile clients -> arbiter -> telemetry, and a lost
link coming back."""

import sys

_here = __file__.rsplit("/", 1)[0] if "/" in __file__ else "."
_root = _here.rsplit("/", 2)[0] if _here.count("/") >= 2 else "../.."
if _root + "/sim" not in sys.path:
    sys.path.append(_root + "/sim")
if _root + "/src" not in sys.path:      # pytest on CPython also collects this file
    sys.path.append(_root + "/src")
MICROPYTHON = sys.implementation.name == "micropython"

import asyncio  # noqa: E402

from c706 import compat  # noqa: E402
from c706.ble import adv, central, cps, csc, hrs, revs, uuids  # noqa: E402


def h(s):
    s = s.replace(" ", "")
    return bytes(int(s[i:i + 2], 16) for i in range(0, len(s), 2))


def test_parsers():
    assert hrs.parse(h("16 4A 21 03 1E 03")) == (74, True, None, [782, 779])
    assert hrs.parse(h("19 01 01 34 12 00 04 00 02")) == (257, None, 0x1234, [1000, 500])
    m = cps.parse_measurement(h("FF 1F FA 00 64 23 01 03 02 01 00 00 08 10 00 00 04 2C 01 CE FF"
                                "40 01 E0 FF 23 61 45 5A 00 0E 01 64 00"))
    assert m.power == 250 and m.wheel_revs == 0x00010203 and m.crank_revs == 16
    assert (m.angle_max, m.angle_min) == (0x123, 0x456) and m.energy_kj == 100
    assert m.torque_max == 10.0 and m.force_min == -50
    assert csc.parse(h("03 0A 00 00 00 00 04 05 00 00 08")) == (10, 1024, 5, 2048)
    assert cps.parse_cp_response(h("20 0C 01 38 01")) == (12, 1, h("38 01"))
    assert uuids.canon("0000180d-0000-1000-8000-00805f9b34fb") == 0x180D
    s = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
    assert uuids.from_le(uuids.to_le(s)) == s
    a = adv.Advert(1, h("c706b1e00001"))
    a.update(0, adv.build(name="HRM", services=(0x180D,), appearance=0x0341), -60)
    assert a.name == "HRM" and a.services == [0x180D] and a.key == "c7:06:b1:e0:00:01"


def test_revs_rollover():
    r = revs.RevCounter(32, 1024)
    r.update(0xFFFFFFFF, 0xFC00, 0)
    rate, dr = r.update(3, 0x0400, 1000)
    assert dr == 4 and rate == 2.0
    r = revs.RevCounter(16, 1024)
    r.update(0xFFFE, 0xFF00, 0)
    assert r.update(1, 0x0100, 1000) == (6.0, 3)


def test_gatt_error_is_oserror():
    e = central.GattError(2, "read")
    assert isinstance(e, OSError) and e.status == 2


def test_pair_connect_data_and_loss():
    if not MICROPYTHON:
        return          # real time; CPython runs the same flow on virtual time (test_sensors_*)
    import ble_emu
    from c706.sensors.manager import SensorManager
    from c706.telemetry.store import Telemetry

    src = {"hr": 150, "power": 230, "cadence": 92, "speed": 9.5}
    radio = ble_emu.Radio(ble_emu.default_peripherals(lambda: src))
    ble = central.Central(radio, None)
    tel = Telemetry(compat.SystemClock())
    sm = SensorManager(tel, None, None, ble=ble)
    result = {}

    async def go():
        task = asyncio.create_task(sm.run())
        sm.scan(True)
        t0 = compat.ticks_ms()
        while len(sm.found()) < 3 and compat.ticks_diff(compat.ticks_ms(), t0) < 5000:
            await asyncio.sleep(0.1)
        for d in sm.found():
            sm.pair(d["id"])
        sm.scan(False)
        t0 = compat.ticks_ms()
        while compat.ticks_diff(compat.ticks_ms(), t0) < 12000:
            await asyncio.sleep(0.2)
            if all(s.state == "connected" for s in sm.ble_sensors) and \
                    all(c.rx >= 2 for s in sm.ble_sensors for c in s.clients):
                break
        await asyncio.sleep(1.5)
        result["states"] = [s.state for s in sm.ble_sensors]
        for ch in ("hr", "power", "cadence", "wheel_speed", "balance", "bat_power"):
            result[ch] = tel.get(ch)
        result["cad_owner"] = sm.arb.owner("cadence")
        csc_s = [s for s in sm.ble_sensors if s.kind == "csc"][0]
        result["csc_src"] = csc_s.src
        radio.drop("csc")
        await asyncio.sleep(3)
        result["lost"] = csc_s.state
        radio.drop("csc", False)
        t0 = compat.ticks_ms()
        while csc_s.state != "connected" and compat.ticks_diff(compat.ticks_ms(), t0) < 8000:
            await asyncio.sleep(0.2)
        result["back"] = csc_s.state
        task.cancel()
        ble.stop()

    asyncio.run(go())
    assert result["states"] == ["connected"] * 3, result
    assert result["hr"] == 150 and abs(result["power"] - 230) <= 1, result
    assert abs(result["cadence"] - 92) < 4 and abs(result["wheel_speed"] - 9.5) < 0.5, result
    assert abs(result["balance"] - 52) < 0.6 and result["bat_power"] == 64, result
    assert result["cad_owner"] == result["csc_src"], result
    assert result["lost"] == "lost" and result["back"] == "connected", result
