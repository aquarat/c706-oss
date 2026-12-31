# SPDX-License-Identifier: GPL-3.0-or-later
"""The link service over GATT on the peripheral layer's FakePeripheral
(c706.ble.peripheral): registration flags, frames within the MTU, ENOMEM
retries, encryption gating, the status value, disconnects, main.py's hook."""

import asyncio
import binascii
import importlib.util
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

P = pytest.importorskip("c706.ble.peripheral")

from c706.link import cbor, gatt  # noqa: E402
from c706.link import frames as F  # noqa: E402
from c706.link.engine import Engine  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "make_vectors", os.path.join(ROOT, "tests", "fixtures", "link", "make_vectors.py"))
V = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(V)

RID = "20261228-102000"


def make(tmp_path):
    d = os.path.join(str(tmp_path), "c706", "rides")
    os.makedirs(d, exist_ok=True)
    data = V.make_fit(os.path.join(d, RID + ".fit"), V.UTC, 120, 900)
    per = P.FakePeripheral()
    eng = Engine(V.FixedDevice(str(tmp_path)), dev_key=False)
    g = gatt.LinkGatt(eng, per)
    return per, eng, g, data


async def settle(n=200):
    for _ in range(n):
        await asyncio.sleep(0)


def frames(per, handle):
    return [d for c, h, d, k in per.sent if h == handle]


def test_registration():
    per = P.FakePeripheral()
    g = gatt.LinkGatt(Engine(V.FixedDevice(None)), per)
    (u, chars, hs), = per.services
    assert per.app_service() == F.SERVICE_UUID
    assert hs == g.handles
    flags = [c[1] for c in chars]
    for f in flags:
        assert not f & P.FLAG_INDICATE                       # notify only (rowing D84)
    assert flags[0] & P.FLAG_WRITE and flags[0] & P.FLAG_WRITE_NO_RESPONSE
    assert flags[0] & P.FLAG_WRITE_ENCRYPTED and flags[1] & P.FLAG_WRITE_ENCRYPTED
    assert flags[2] & P.FLAG_READ_ENCRYPTED and flags[2] & P.FLAG_NOTIFY
    assert [c[2] for c in chars][:2] == [512, 512]


def test_session_over_gatt(tmp_path):
    async def body():
        per, eng, g, data = make(tmp_path)
        h_ctrl, h_bulk, h_status = g.handles
        c = per.connect(encrypted=False, bonded=False, mtu=185)
        per.phone_write(c, h_ctrl, cbor.encode({"id": 1, "op": "ride.list"}))
        await settle()
        assert cbor.decode(frames(per, h_ctrl)[-1])["err"] == "unauthorized"
        per.encrypt(c, bonded=True)
        per.phone_write(c, h_ctrl, cbor.encode({"id": 2, "op": "info"}))
        await settle()
        info = cbor.decode(frames(per, h_ctrl)[-1])
        assert info["frame"] == 182 and info["auth"]
        st = cbor.decode(per.read(h_status))
        assert st["rides"] == 1 and st["rec"] == "stopped"
        per.phone_write(c, h_ctrl, cbor.encode({"id": 3, "op": "ride.get", "ride": RID}))
        await settle(5)
        per.congested = True                        # ENOMEM for a while: retried
        await asyncio.sleep(0.05)
        per.congested = False
        for _ in range(100):
            await settle()
            if eng.sessions[0].xfer is None:
                break
        resp = cbor.decode(frames(per, h_ctrl)[-1])
        got = bytearray()
        for d in frames(per, h_bulk):
            assert len(d) <= 182
            got += F.parse_chunk(d)[3]
        assert bytes(got) == data and binascii.crc32(got) == resp["crc32"]
        assert g.links[c].t.retries > 0
        per.phone_write(c, h_ctrl, cbor.encode({"id": 4, "op": "auth.mint"}))
        await settle()
        assert len(cbor.decode(frames(per, h_ctrl)[-1])["key"]) == 32
        # events go out on the status characteristic, and refresh its value
        eng.ride_saved(os.path.join(str(tmp_path), "c706", "rides", RID + ".fit"))
        await settle()
        ev = cbor.decode(frames(per, h_status)[-1])
        assert ev["evt"] == "ride_saved" and ev["ride"] == RID
        per.disconnect(c)
        await settle()
        assert c not in g.links and eng.sessions == []
    asyncio.run(body())


def test_small_mtu_and_dead_link(tmp_path):
    async def body():
        per, eng, g, data = make(tmp_path)
        h_ctrl, h_bulk, h_status = g.handles
        c = per.connect(encrypted=True, bonded=True, mtu=23)
        per.phone_write(c, h_ctrl, cbor.encode({"id": 1, "op": "info"}))
        await settle()
        assert cbor.decode(frames(per, h_ctrl)[-1]) == {"id": 1, "ok": False, "err": "mtu"}
        per.set_mtu(c, 247)
        per.phone_write(c, h_ctrl, cbor.encode({"id": 2, "op": "ride.get", "ride": RID}))
        await settle(3)
        n = len(frames(per, h_bulk))
        assert all(len(d) <= 244 for d in frames(per, h_bulk))
        per.links.pop(c)                           # the link went without a disconnect event
        await settle()
        assert len(frames(per, h_bulk)) <= n + 1
        assert await g.links[c].t.send(F.CH_CTRL, b"x") is False
    asyncio.run(body())


def test_register_phone_services_registers_the_link(tmp_path, monkeypatch):
    """main.register_phone_services() registers the link service before the
    phone link starts the peripheral."""
    from c706 import main
    per = P.FakePeripheral()
    monkeypatch.setattr(P, "_inst", per)
    calls = []

    class App:
        root = str(tmp_path)
        hal = type("H", (), {"board": "sim"})()
        ride = None

    link = pytest.importorskip("c706.phone.link")
    monkeypatch.setattr(link, "setup",
                        lambda app, hal: calls.append(list(per.services)) or ["task"])
    hal = type("H", (), {"ble": object()})()
    app = App()
    tasks = main.register_phone_services(app, hal)
    assert calls and calls[0][0][0] == F.SERVICE_UUID     # registered before setup ran
    assert tasks[0] == "task" and len(tasks) == 2
    tasks[1].close()                                     # the status coroutine, not run here
    assert app.link_gatt.handles == per.services[0][2]
