# SPDX-License-Identifier: GPL-3.0-or-later
"""The link engine under the MicroPython unix port: the protocol vectors
(CBOR, CRC-32, HMAC) and a TCP-style session that authenticates, lists, fetches
a FIT ride in BLE-sized chunks with credits, resumes and acknowledges it;
the route upload vector session replayed (upload, device acks, commit, the
conversion on MicroPython, route.job, list, errors, delete).
Run by tests/test_build_mpunix.py; plain functions, no pytest."""

import asyncio
import binascii
import json
import os

from c706 import compat
from c706.link import auth, cbor, engine
from c706.link import frames as F
from c706.link.device import Standalone

VEC = "tests/fixtures/link/vectors.json"
WORK = "build/mpy-link"


def _unhex(s):
    return bytes(int(s[i:i + 2], 16) for i in range(0, len(s), 2))


def _val(v):
    if isinstance(v, dict):
        if len(v) == 1 and "$bytes" in v:
            return _unhex(v["$bytes"])
        d = {}
        for k in v:
            d[k] = _val(v[k])
        return d
    if isinstance(v, list):
        return [_val(x) for x in v]
    return v


def _vectors():
    with open(VEC) as f:
        return json.load(f)


def test_cbor_vectors():
    v = _vectors()
    for c in v["cbor"]:
        val = _val(c["value"])
        if not (isinstance(val, dict) and len(val) > 1):     # MicroPython dicts are unordered
            assert cbor.encode(val) == _unhex(c["hex"]), c["name"]
        else:
            assert len(cbor.encode(val)) == len(c["hex"]) // 2
        assert cbor.decode(_unhex(c["hex"])) == _val(c["value"]), c["name"]
    for c in v["cbor_invalid"]:
        try:
            cbor.decode(_unhex(c["hex"]))
        except ValueError:
            continue
        raise AssertionError("decoded invalid " + c["name"])


def test_crc_and_hmac_vectors():
    v = _vectors()
    for c in v["crc32"]:
        assert binascii.crc32(_unhex(c["hex"])) & 0xFFFFFFFF == c["crc32"]
    h = v["hmac"]
    key = _unhex(h["dev_key"])
    assert key == auth.DEV_KEY
    assert auth.kid_of(key) == _unhex(h["dev_kid"])
    n = _unhex(h["nonce"])
    cn = _unhex(h["cnonce"])
    assert auth.client_mac(key, n, cn) == _unhex(h["client_mac"])
    assert auth.device_mac(key, n, cn) == _unhex(h["device_mac"])
    r = h["rfc4231_case2"]
    assert auth.hmac_sha256(_unhex(r["key"]), _unhex(r["data"])) == _unhex(r["mac"])


class _T:
    kind = "tcp"
    secure = False
    bonded = False

    def __init__(self, frame):
        self.max_frame = frame
        self.out = []

    async def send(self, chan, data):
        self.out.append((chan, bytes(data)))
        return True


def _write_ride(path):
    v = _vectors()
    for c in v["crc32"]:
        if c.get("file") == "20261228-102000.fit":
            data = _unhex(c["hex"])
            with open(path, "wb") as f:
                f.write(data)
            return data, c["crc32"]
    raise AssertionError("no ride vector")


def _clean(d):
    for n in compat.listdir(d):
        os.remove(d + "/" + n)


async def _session():
    rides = WORK + "/c706/rides"
    compat.makedirs(rides)
    _clean(rides)
    data, crc = _write_ride(rides + "/20261228-102000.fit")
    with open(rides + "/20261228-160000.fit.part", "wb") as f:
        f.write(b"x")
    dev = Standalone(WORK, "unix")
    eng = engine.Engine(dev, dev_key=True)
    t = _T(F.TCP_MAX_FRAME)
    s = eng.session(t)

    async def req(d):
        t.out = []
        await s.handle(F.CH_CTRL, cbor.encode(d))
        assert t.out and t.out[0][0] == F.CH_CTRL
        return cbor.decode(t.out[0][1])

    r = await req({"id": 1, "op": "info", "frame": 160})
    assert r["ok"] and r["frame"] == 160 and r["board"] == "unix" and not r["auth"]
    r = await req({"id": 2, "op": "ride.list"})
    assert r["err"] == "unauthorized"
    r = await req({"id": 3, "op": "auth.challenge"})
    cn = bytes(range(16))
    mac = auth.client_mac(auth.DEV_KEY, r["nonce"], cn)
    r2 = await req({"id": 4, "op": "auth.prove", "kid": auth.kid_of(auth.DEV_KEY),
                    "cnonce": cn, "mac": mac})
    assert r2["ok"] and r2["mac"] == auth.device_mac(auth.DEV_KEY, r["nonce"], cn)
    r = await req({"id": 5, "op": "ride.list"})
    assert [x["id"] for x in r["rides"]] == ["20261228-102000"]
    assert r["rides"][0]["dur"] == 20 and r["rides"][0]["dist"] == 150
    r = await req({"id": 6, "op": "ride.get", "ride": "20261228-160000"})
    assert r["err"] == "recording"

    # whole file, acking every 2 chunks with a window the engine sets to 64
    t.out = []
    await s.handle(F.CH_CTRL, cbor.encode({"id": 7, "op": "ride.get", "ride": "20261228-102000"}))
    resp = cbor.decode(t.out[0][1])
    assert resp["crc32"] == crc and resp["size"] == len(data)
    got = bytearray()
    for _ in range(2000):
        await asyncio.sleep(0)
        if s.xfer is None:
            break
    for chan, fr in t.out[1:]:
        seq, flags, xfer, payload = F.parse_chunk(fr)
        assert xfer == resp["xfer"]
        got.extend(payload)
    assert bytes(got) == data

    # resume from byte 500
    t.out = []
    await s.handle(F.CH_CTRL, cbor.encode({"id": 8, "op": "ride.get", "ride": "20261228-102000",
                                           "offset": 500}))
    for _ in range(2000):
        await asyncio.sleep(0)
        if s.xfer is None:
            break
    tail = bytearray()
    for chan, fr in t.out[1:]:
        tail.extend(F.parse_chunk(fr)[3])
    assert bytes(got[:500]) + bytes(tail) == data

    r = await req({"id": 9, "op": "ride.ack", "ride": "20261228-102000", "crc32": crc})
    assert r["ok"]
    r = await req({"id": 10, "op": "ride.list", "unsynced": True})
    assert r["rides"] == []
    r = await req({"id": 11, "op": "status"})
    assert r["rides"] == 1 and r["unsynced"] == 0
    _clean(rides)


def test_session():
    asyncio.run(_session())


async def _window():
    rides = WORK + "/c706/rides"
    compat.makedirs(rides)
    _clean(rides)
    _write_ride(rides + "/20261228-102000.fit")
    eng = engine.Engine(Standalone(WORK, "unix"), dev_key=True)
    t = _T(F.TCP_MAX_FRAME)
    t.kind = "ble"
    t.secure = True
    t.max_frame = 160
    s = eng.session(t)
    await s.handle(F.CH_CTRL, cbor.encode({"id": 1, "op": "ride.get", "ride": "20261228-102000"}))
    x = s.xfer
    assert x.win == F.WIN_BLE
    x.win = 2                       # small window to see the credit wait
    await s.handle(F.CH_CTRL, cbor.encode({"op": "ack", "xfer": x.xfer, "seq": 0}))
    for _ in range(50):
        await asyncio.sleep(0)
    n = len([1 for c, fr in t.out if c == F.CH_BULK])
    assert n == 3, n                # seq 0, 1, 2 then waits for credit
    await s.handle(F.CH_CTRL, cbor.encode({"op": "ack", "xfer": x.xfer, "seq": 2}))
    for _ in range(50):
        await asyncio.sleep(0)
    n = len([1 for c, fr in t.out if c == F.CH_BULK])
    assert n == 5, n
    s.close()
    _clean(rides)


def test_credit_window():
    asyncio.run(_window())


def _rmtree(d):
    for n in compat.listdir(d):
        p = d + "/" + n
        if compat.isdir(p):
            _rmtree(p)
            os.rmdir(p)
        else:
            os.remove(p)


async def _route_vectors():
    """Replay the vector session "ble: route upload ..." through the engine
    on MicroPython: every device frame after each client frame decodes to
    the vector's (the info answer aside: storage and time differ)."""
    v = _vectors()
    sess = v["sessions"][4]
    assert sess["name"].startswith("ble: route upload")
    root = WORK + "/routes-vec"
    compat.makedirs(root)
    _rmtree(root)
    eng = engine.Engine(Standalone(root, "unix"), dev_key=False)
    t = _T(sess["frame"])
    t.kind = "ble"
    t.secure = True
    s = eng.session(t)
    ex = sess["exchanges"]
    i = 0
    n = 0
    while i < len(ex):
        e = ex[i]
        assert e["dir"] == "c2d"
        want = []
        j = i + 1
        while j < len(ex) and ex[j]["dir"] == "d2c":
            want.append(ex[j])
            j += 1
        t.out = []
        await s.handle(e["chan"], _unhex(e["hex"]))
        if any("evt" in w.get("decoded", {}) for w in want):
            for _ in range(20000):           # the conversion runs, its event goes out
                jb = eng.route_job
                if jb is None or jb.state != "converting":
                    break
                await asyncio.sleep(0)
            for _ in range(10):
                await asyncio.sleep(0)
        got = list(t.out)
        assert len(got) == len(want), (e.get("decoded"), got, want)
        info = e.get("decoded", {}).get("op") == "info"
        for w in want:
            hit = None
            for g in got:
                if g[0] != w["chan"]:
                    continue
                if "chunk" in w:
                    ok = g[1] == _unhex(w["hex"])
                else:
                    ok = info or cbor.decode(g[1]) == _val(w["decoded"])
                if ok:
                    hit = g
                    break
            assert hit is not None, (e.get("decoded"), w, got)
            got.remove(hit)
        n += 1
        i = j
    assert n > 30
    _rmtree(root)


def test_route_vectors():
    asyncio.run(_route_vectors())
