# SPDX-License-Identifier: GPL-3.0-or-later
"""Sensor manager: arbitration across radios, sensors.json v1 -> v2, the ANT+
bridge (one file for both radios, calibration), BLE reconnect with backoff,
several sensors of one kind, rename / wheel size / forget."""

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
from sim import clock as clockmod  # noqa: E402
from sim.testing import run_virtual  # noqa: E402

from c706.ble.central import Central  # noqa: E402
from c706.compat import ManualClock  # noqa: E402
from c706.devices import ant, nrf  # noqa: E402
from c706.hal.base import ByteStream  # noqa: E402
from c706.sensors import ant_bridge, store  # noqa: E402
from c706.sensors.arbiter import Arbiter  # noqa: E402
from c706.sensors.manager import SensorManager  # noqa: E402
from c706.telemetry.store import Telemetry  # noqa: E402


class Tel:
    def __init__(self):
        self.v = {}
        self.puts = []

    def put(self, ch, value):
        self.v[ch] = value
        self.puts.append((ch, value))


# ---------------------------------------------------------------- arbiter

def test_arbiter_priorities():
    now = [0]
    tel = Tel()
    a = Arbiter(tel, lambda: now[0])
    assert a.put("ble:pm", "cadence", 88, 1)
    assert a.put("ble:csc", "cadence", 90, 2)          # higher prio takes over at once
    assert not a.put("ble:pm", "cadence", 87, 1)       # lower prio ignored while fresh
    assert tel.v["cadence"] == 90 and a.owner("cadence") == "ble:csc"
    now[0] = 3500                                       # owner silent > 3 s
    assert a.put("ble:pm", "cadence", 86, 1) and a.owner("cadence") == "ble:pm"
    # equal prio: the owner keeps it (one meter over ANT+ and BLE, two meters)
    assert a.put("ant:11", "power", 200, 3)
    assert not a.put("ble:pm", "power", 201, 3)
    assert a.put("ant:11", "power", 202, 3)
    # same source, lower prio (ANT+ 0x12 after 0x10): ignored while 0x10 is fresh
    assert not a.put("ant:11", "power", 150, 2)
    assert tel.v["power"] == 202


def test_arbiter_wheel_revs_one_total_and_wheel_size():
    now = [0]
    tel = Tel()
    a = Arbiter(tel, lambda: now[0])
    a.set_wheel_mm("ble:pm", 2100)
    a.set_wheel_mm("ble:csc", 2096)
    a.put("ble:pm", "wheel_revs_delta", 3, 1)
    assert tel.v["wheel_revs"] == 3 and tel.v["wheel_mm"] == 2100
    a.put("ble:csc", "wheel_revs_delta", 2, 2)          # better source: continues the total
    a.put("ble:pm", "wheel_revs_delta", 9, 1)           # ignored
    assert tel.v["wheel_revs"] == 5 and tel.v["wheel_mm"] == 2096
    assert not a.put("ble:csc", "wheel_revs_delta", 0, 2)
    a.forget("ble:csc")
    assert a.owner("wheel_revs") is None


# ---------------------------------------------------------------- sensors.json

def _write(root, doc):
    os.makedirs(os.path.join(root, "c706", "config"), exist_ok=True)
    with open(os.path.join(root, "c706", "config", "sensors.json"), "w") as f:
        json.dump(doc, f)


def _read(root):
    with open(os.path.join(root, "c706", "config", "sensors.json")) as f:
        return json.load(f)


class AntRig:
    def __init__(self, root):
        self.c = ManualClock(ticks=1000)
        self.tel = Telemetry(self.c)
        self.s = ByteStream()
        self.link = nrf.NrfLink(self.s, self.tel, clock=self.c)
        self.ant = ant.AntManager(self.link, self.tel, root=root, clock=self.c)
        self.link.feed(nrf.build_frame(4, 0x10, bytes.fromhex("E2020000FF0400FF")))   # reason 4
        self.c.advance(nrf.ANT_HOLDOFF_MS)

    def page(self, dev_type, payload):
        self.link.feed(nrf.build_frame(4, dev_type, payload))


def test_v1_file_migrates_and_both_radios_share_it(tmp_path):
    root = str(tmp_path)
    _write(root, {"version": 1, "imported": True, "sensors": [{"type": 120, "num": 6898, "trans": 1}]})
    rig = AntRig(root)
    sm = SensorManager(rig.tel, root, rig.c)
    sm.attach_ant(rig.ant)
    lst = sm.paired()
    assert [(d["id"], d["kind"], d["radio"]) for d in lst] == [("ant:120:6898:1", "hr", "ANT+")]
    assert lst[0]["name"] == "Heart rate 6898" and lst[0]["state"] == "searching"
    # a BLE sensor and an ANT+ rename: one file, version 2, ANT part readable by v1 code
    from c706.ble import adv, client
    a = adv.Advert(1, bytes.fromhex("c706b1e00002"))
    a.update(0, adv.build(name="QUARQ", services=(0x1818,)), -60)
    sm._found[a.key] = (a, client.profile("power"))
    assert sm.pair("ble:" + a.key)
    assert sm.rename("ant:120:6898:1", "Chest strap")
    doc = _read(root)
    assert doc["version"] == 2
    kinds = [(e.get("radio"), e.get("kind"), e.get("name")) for e in doc["sensors"]]
    assert ("ant", "hr", "Chest strap") in kinds and ("ble", "power", None) in kinds
    rig2 = AntRig(root)                                   # AntManager.load() on the v2 file
    assert [(s.dev_type, s.num) for s in rig2.ant.sensors] == [(120, 6898)]
    # AntManager.pair() saves through the sensor manager: the BLE entry survives
    assert rig.ant.pair(11, 2001, 5)
    doc = _read(root)
    assert len([e for e in doc["sensors"] if e.get("radio") == "ble"]) == 1
    assert len([e for e in doc["sensors"] if isinstance(e.get("type"), int)]) == 2
    sm2 = SensorManager(rig.tel, root, rig.c)
    sm2.attach_ant(rig2.ant)
    assert sm2.sensor("ant:120:6898:1").display_name == "Chest strap"
    assert sm2.ble_sensors[0].default_name == "QUARQ"


def test_store_rejects_bad_entries(tmp_path):
    root = str(tmp_path)
    _write(root, {"version": 2, "sensors": [{"radio": "ble", "addr": "zz"}, {"radio": "ble"},
                                             "x", {"radio": "ble", "addr": "c7:06:00:00:00:01"}]})
    imported, a, b = store.load(root)
    assert imported and a == [] and [e["addr"] for e in b] == ["c7:06:00:00:00:01"]
    with open(store.path(root), "w") as f:
        f.write("{broken")
    assert store.load(root) == (None, [], [])
    # no ANT manager attached: ANT entries from the file are kept on save
    _write(root, {"version": 1, "sensors": [{"type": 11, "num": 5, "trans": 5}]})
    sm = SensorManager(Tel(), root)
    sm.save()
    assert _read(root)["sensors"] == [{"type": 11, "num": 5, "trans": 5}]


def test_ant_publish_goes_through_arbiter_and_calibration(tmp_path):
    rig = AntRig(str(tmp_path))
    sm = SensorManager(rig.tel, str(tmp_path), rig.c)
    sm.attach_ant(rig.ant)
    # the official AntManager hooks, not methods replaced on the instance
    assert "publish" not in vars(rig.ant) and "save" not in vars(rig.ant)
    assert rig.ant._publisher is not None and rig.ant._saver == sm.save
    rig.ant.pair(11, 2001, 5)
    rig.link.feed(nrf.build_frame(4, 0x01, bytes((0x17, 11, 2001 & 0xFF, 2001 >> 8, 5, 3, 0xFF, 0xFF))))
    s = rig.ant.find(11)
    assert s.state == "connected"
    rig.page(11, bytes((0x10, 1, 0xB2, 90, 0xC8, 0, 0xC8, 0)))
    assert rig.tel.get("power") == 200 and rig.tel.get("cadence") == 90 and rig.tel.get("balance") == 50
    assert sm.arb.owner("power") == "ant:11"
    # BLE power meter of equal prio cannot steal the channel while ANT+ is fresh
    assert not sm.arb.put("ble:x", "power", 999, 3)
    assert sm.can_calibrate("ant:11:2001:5")

    async def go():
        t = asyncio.ensure_future(ant_bridge.calibrate(rig.ant, 11, timeout_ms=2000))
        await asyncio.sleep(0.05)
        for _ in range(5):
            rig.c.advance(ant.CLOSE_GAP_MS)
            rig.ant.pump()
        rig.page(11, bytes((0x01, 0xAC, 0xFF, 0xFF, 0xFF, 0xFF, 0xF0, 0xFF)))
        return await t

    ok, off, text = asyncio.run(go())
    assert ok and off == -16 and text == "Offset -16"
    sent = nrf.FrameParser().feed(rig.s.take())
    assert any(f[2] == 11 and f[3][:2] == b"\x01\xaa" for f in sent), sent


# ---------------------------------------------------------------- BLE through the emulator

def _ble_rig(tmp_path, kinds=("hr", "power", "csc"), clock=None):
    src = {"hr": 150, "power": 230, "cadence": 92, "speed": 9.5}
    radio = ble_emu.Radio(ble_emu.default_peripherals(lambda: src, kinds))
    ble = Central(radio, None)
    tel = Telemetry(clock)
    sm = SensorManager(tel, str(tmp_path), clock, ble=ble)
    return radio, ble, tel, sm


def _virtual(fn):
    def body(clock):
        undo = []
        clockmod.patch_compat(clock, undo)

        async def go():
            try:
                return await fn(clock)
            finally:
                clockmod.unpatch(undo)
        return go()
    return run_virtual(body)


def _pair_all(sm):
    for d in sm.found():
        assert sm.pair(d["id"])


def test_search_pair_connect_and_two_meters(tmp_path):
    async def go(clock):
        radio, ble, tel, sm = _ble_rig(tmp_path, clock=clock)
        second = ble_emu.PowerMeter(name="QUARQ DZero 3C4D", addr="c7:06:b1:e0:00:09")
        second.source = radio.peripherals[0].source
        radio.add(second)
        task = asyncio.ensure_future(sm.run())
        sm.scan(True)
        await asyncio.sleep(4)
        found = sm.found()
        assert len(found) == 4 and found[0]["rssi"] >= found[-1]["rssi"]
        _pair_all(sm)
        sm.scan(False)
        assert len(sm.found()) == 0                     # paired ones left out
        await asyncio.sleep(15)
        assert [s.state for s in sm.ble_sensors] == ["connected"] * 4
        assert len(ble.conns) == 4
        assert tel.get("power") == 230 and tel.get("hr") == 150
        # both meters deliver; one owns power, the other is ignored (equal prio, sticky)
        owner = sm.arb.owner("power")
        assert owner in [s.src for s in sm.ble_sensors if s.kind == "power"]
        # the owner goes away: the other meter takes over within the hold time
        loser = [s for s in sm.ble_sensors if s.src == owner][0]
        radio.drop("all", False)
        [p for p in radio.peripherals if p.addr == loser.addr][0].dropped = True
        await asyncio.sleep(6)
        assert loser.state == "lost"
        assert sm.arb.owner("power") not in (None, owner)
        assert sm.summary()["connected"] == 3 and sm.summary()["missing"] == 1
        task.cancel()
    _virtual(go)


def test_reconnect_backoff(tmp_path):
    async def go(clock):
        radio, ble, tel, sm = _ble_rig(tmp_path, ("hr",), clock=clock)
        p = radio.peripherals[0]
        p.accept_connect = False
        task = asyncio.ensure_future(sm.run())
        sm.scan(True)
        await asyncio.sleep(2)
        _pair_all(sm)
        sm.scan(False)
        await asyncio.sleep(20)
        s = sm.ble_sensors[0]
        # attempts after 0, 1, 2, 5, 10 s of backoff (plus connect time): 5 or 6 in 20 s
        assert 4 <= radio.connect_attempts <= 6, radio.connect_attempts
        assert s.state == "searching" and s.fails == radio.connect_attempts
        p.accept_connect = True
        await asyncio.sleep(35)
        assert s.state == "connected" and s.fails == 0 and s.connects == 1
        # lost link: reconnects after about a second, without backoff
        n = radio.connect_attempts
        p.dropped = True
        await asyncio.sleep(3)
        assert s.state == "lost"
        p.dropped = False
        await asyncio.sleep(3)
        assert s.state == "connected" and radio.connect_attempts == n + 1
        task.cancel()
    _virtual(go)


def test_rename_wheel_forget(tmp_path):
    async def go(clock):
        radio, ble, tel, sm = _ble_rig(tmp_path, ("csc",), clock=clock)
        task = asyncio.ensure_future(sm.run())
        sm.scan(True)
        await asyncio.sleep(3)
        _pair_all(sm)
        sm.scan(False)
        await asyncio.sleep(6)
        s = sm.ble_sensors[0]
        assert s.state == "connected" and s.battery == 93
        assert tel.get("bat_speed") == 93
        assert abs(tel.get("wheel_speed") - 9.5) < 0.3
        assert sm.rename(s.id, "Gravel bike") and s.display_name == "Gravel bike"
        assert not sm.set_wheel_mm(s.id, 500)
        assert sm.set_wheel_mm(s.id, 2000)
        await asyncio.sleep(3)
        assert abs(tel.get("wheel_speed") - 9.5 * 2.0 / 2.105) < 0.3
        rows = dict(sm.detail(s.id))
        assert rows["Wheel"] == "2000 mm" and rows["Battery"] == "93 %"
        assert rows["Maker"] == "Emulated" and rows["Measures"] == "speed and cadence"
        e = _read(str(tmp_path))["sensors"][0]
        assert e["name"] == "Gravel bike" and e["wheel_mm"] == 2000 and e["info"]["serial"] == "2B3C"
        assert sm.forget(s.id)
        await asyncio.sleep(1)
        assert sm.ble_sensors == [] and not ble.conns
        assert _read(str(tmp_path))["sensors"] == []
        task.cancel()
    _virtual(go)
