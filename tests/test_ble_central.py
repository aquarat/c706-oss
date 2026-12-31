# SPDX-License-Identifier: GPL-3.0-or-later
"""c706.ble.central over the emulated radio (sim.ble_emu): scanning with
filters, connect / timeout, discovery, read / write, notifications, MTU,
pairing and the bond store, GAP serialisation, peripheral-role rules."""

import asyncio
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import sim  # noqa: E402

sim.setup_paths()

from sim import ble_emu  # noqa: E402
from sim.testing import run_virtual  # noqa: E402

from c706.ble import adv, central, uuids  # noqa: E402
from c706.ble.central import Central, GattError  # noqa: E402


def SRC():
    return {"hr": 140, "power": 210, "cadence": 88, "speed": 9.0}


def make(kinds=("hr", "power", "csc"), **kw):
    radio = ble_emu.Radio(ble_emu.default_peripherals(SRC, kinds))
    return radio, Central(radio, None, **kw)


def test_scan_filters_and_merge():
    async def go(clock):
        radio, ble = make()
        seen = {}
        hr_only = {}
        ble.scan_start("all", lambda a: seen.__setitem__(a.key, a))
        ble.scan_start("hr", lambda a: hr_only.__setitem__(a.key, a), services=[uuids.HEART_RATE])
        await asyncio.sleep(3)
        ble.scan_stop("all")
        ble.scan_stop("hr")
        assert not ble.scanning
        assert len(seen) == 3
        assert list(hr_only) == ["c7:06:b1:e0:00:01"]
        a = hr_only["c7:06:b1:e0:00:01"]
        # name only in the scan response: merged with the advertisement
        assert a.name == "HRM-Dual 4E21"
        assert a.services == [uuids.HEART_RATE]
        assert a.appearance == 0x0341
        assert a.connectable and a.rssi == -58
        names = {}
        ble.scan_start("n", lambda a: names.__setitem__(a.key, a.name), names=["QUARQ"])
        await asyncio.sleep(2)
        ble.scan_stop("n")
        assert list(names.values()) == ["QUARQ DZero 1A2B"]
    run_virtual(go)


def test_connect_discover_read_notify():
    async def go(clock):
        radio, ble = make(("hr",))
        per = radio.peripherals[0]
        c = await ble.connect(per.addr_type, per.addr, timeout_ms=3000)
        assert c.connected and c.mtu == 23 and c.interval_ms == 30.0
        assert await c.exchange_mtu() == 247
        g = await c.discover()
        assert g.has(uuids.HEART_RATE) and g.has(uuids.BATTERY) and g.has(uuids.DEVICE_INFO)
        ch = g.char(uuids.HEART_RATE, uuids.HR_MEASUREMENT)
        assert ch.cccd == ch.value_handle + 1
        assert await c.read(g.char(uuids.BATTERY, uuids.BATTERY_LEVEL)) == b"\x57"
        assert (await c.read(g.char(uuids.DEVICE_INFO, uuids.MANUFACTURER_NAME))) == b"Emulated"
        got = []
        await c.subscribe(ch, got.append)
        await asyncio.sleep(3.5)
        assert len(got) == 3 and got[0][1] == 140
        with pytest.raises(GattError) as e:
            await c.read(ch)                  # notify-only: read not permitted
        assert e.value.status == 0x02
        with pytest.raises(ValueError):
            await c.write(ch, bytes(250))     # longer than MTU - 3
        lost = []
        c.on_disconnect.append(lost.append)
        await c.disconnect()
        await asyncio.sleep(0.1)
        assert not c.connected and lost == [c] and not ble.conns
        with pytest.raises(OSError):
            await c.read(ch)
    run_virtual(go)


def test_connect_timeout_and_dropped_link():
    async def go(clock):
        radio, ble = make(("csc",))
        per = radio.peripherals[0]
        per.dropped = True
        with pytest.raises(OSError) as e:
            await ble.connect(per.addr_type, per.addr, timeout_ms=1000)
        assert e.value.args[0] == central.ETIMEDOUT
        per.dropped = False
        c = await ble.connect(per.addr_type, per.addr, timeout_ms=3000)
        lost = []
        c.on_disconnect.append(lost.append)
        per.dropped = True
        await asyncio.sleep(3)
        assert lost == [c] and not c.connected
    run_virtual(go)


def test_scan_pauses_for_connect_and_resumes():
    async def go(clock):
        radio, ble = make(("hr", "power"))
        found = []
        ble.scan_start("ui", lambda a: found.append(a.key))
        await asyncio.sleep(1)
        p = radio.find("power")
        c1 = asyncio.ensure_future(ble.connect(p.addr_type, p.addr))
        h = radio.find("hr")
        c2 = asyncio.ensure_future(ble.connect(h.addr_type, h.addr))
        a, b = await asyncio.gather(c1, c2)
        assert a.connected and b.connected and a.handle != b.handle
        assert ble.scanning and radio.scans >= 3      # restarted after each connect
        # discovery on two links at once: serialised (the emulator raises EBUSY otherwise)
        ga, gb = await asyncio.gather(a.discover(), b.discover())
        assert ga.has(uuids.CYCLING_POWER) and gb.has(uuids.HEART_RATE)
        ble.scan_stop("ui")
    run_virtual(go)


def test_pairing_bond_store(tmp_path):
    async def go(clock):
        path = str(tmp_path / "ble_secrets.json")
        radio, ble = make(("power",), secrets_path=path)
        p = radio.peripherals[0]
        p.pairing = True
        assert ble.configure_security(bond=True)
        c = await ble.connect(p.addr_type, p.addr)
        assert await c.pair()
        assert c.encrypted and c.bonded and c.key_size == 16
        await asyncio.sleep(0.1)
        doc = json.load(open(path))
        assert len(doc["secrets"]) == 1
        ble2 = Central(ble_emu.Radio(), None, secrets_path=path)
        assert ble2.secrets.get(2, 0, None) == b"\x00" * 16
        assert ble2.secrets.forget(p.addr) == 1
    run_virtual(go)


def test_register_services_only_before_central_use():
    async def go(clock):
        radio, ble = make(("hr",))
        assert ble.register_services(((0x1234, ()),)) is not None
        ble.scan_start("x", lambda a: None)
        with pytest.raises(OSError) as e:
            ble.register_services(((0x1234, ()),))
        assert e.value.args[0] == central.EBUSY
    run_virtual(go)


def test_queue_bound_drops_oldest_notification():
    radio, ble = make(("hr",))
    ble.active(True)
    radio._irq = ble._irq
    c = central.Connection(ble, 0, 1, b"\x01" * 6)
    ble.conns[0] = c
    for i in range(central.QUEUE_MAX + 5):
        ble._irq(18, (0, 3, bytes((i,))))
    assert len(ble._q) == central.QUEUE_MAX and ble.dropped == 5
    assert ble._q[0][3] == bytes((5,))


def test_uuids_and_adv_parser():
    assert uuids.canon("0000180d-0000-1000-8000-00805F9B34FB") == 0x180D
    s = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
    assert uuids.from_le(uuids.to_le(s)) == s
    assert uuids.to_le(0x2A37) == b"\x37\x2a"
    data = adv.build(name="Ab", services=(0x1818, s), appearance=0x0484,
                     manufacturer=(0x0059, b"\x01\x02"), service_data=((0xFE95, b"\x09"),))
    a = adv.Advert(1, b"\x00\x01\x02\x03\x04\x05")
    assert a.update(adv.ADV_IND, data, -50)
    assert not a.update(adv.ADV_IND, data, -51)      # same payload: not reparsed
    assert a.rssi == -51 and a.name == "Ab" and a.appearance == 0x0484
    assert a.services == [0x1818, s, 0xFE95]
    assert a.manufacturer == [(0x0059, b"\x01\x02")]
    assert a.key == "00:01:02:03:04:05"
    # truncated structure: what came before it is kept
    b = adv.Advert(0, bytes(6))
    b.update(adv.ADV_IND, data[:-1], -40)
    assert b.name is None and 0x1818 in b.services
    assert adv.addr_bytes("c7:06:b1:e0:00:01") == bytes((0xC7, 6, 0xB1, 0xE0, 0, 1))
