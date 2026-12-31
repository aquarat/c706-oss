# SPDX-License-Identifier: GPL-3.0-or-later
"""Link engine ops on CPython: authentication, rides (paging, resume after a
dropped link, CRC checks, the live ride), credits, events, the store's index."""

import asyncio
import binascii
import importlib.util
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from c706.link import auth, cbor, engine, store  # noqa: E402
from c706.link import frames as F  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "make_vectors", os.path.join(ROOT, "tests", "fixtures", "link", "make_vectors.py"))
V = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(V)

RID = "20261228-102000"


def rides_dir(root):
    d = os.path.join(str(root), "c706", "rides")
    os.makedirs(d, exist_ok=True)
    return d


def add_ride(root, rid=RID, seconds=20, start=V.UTC):
    return V.make_fit(os.path.join(rides_dir(root), rid + ".fit"), start, seconds, 150)


class Rig:
    """One engine and one session over a MemTransport."""

    def __init__(self, root, kind="tcp", frame=F.TCP_MAX_FRAME, secure=False, bonded=False,
                 dev_key=True, device=None):
        self.dev = device or V.FixedDevice(str(root))
        self.eng = engine.Engine(self.dev, dev_key=dev_key)
        self.t = V.MemTransport(kind, frame, secure, bonded)
        self.s = self.eng.session(self.t)

    async def raw(self, data):
        await self.s.handle(F.CH_CTRL, data)
        return self.t.take()

    async def req(self, **msg):
        out = await self.raw(cbor.encode(msg))
        ctrl = [cbor.decode(d) for c, d in out if c == F.CH_CTRL]
        return ctrl[0] if ctrl else None

    async def login(self):
        ch = await self.req(id=1, op="auth.challenge")
        cn = os.urandom(16)
        r = await self.req(id=2, op="auth.prove", kid=auth.kid_of(auth.DEV_KEY), cnonce=cn,
                           mac=auth.client_mac(auth.DEV_KEY, ch["nonce"], cn))
        assert r["ok"], r
        return r

    async def fetch(self, **msg):
        """Request a transfer and collect it -> (response, payload bytes, chunks)."""
        await self.s.handle(F.CH_CTRL, cbor.encode(msg))
        await V.drain(self.s)
        out = self.t.take()
        resp = cbor.decode(out[0][1])
        chunks = [F.parse_chunk(d) for c, d in out if c == F.CH_BULK]
        data = b"".join(bytes(ch[3]) for ch in chunks)
        return resp, data, chunks


def run(coro):
    return asyncio.run(coro)


# ---- requests and authentication --------------------------------------------------------


def test_bad_requests_and_unknown_ops(tmp_path):
    async def body():
        r = Rig(tmp_path)
        out = await r.raw(b"\xff\x00")
        assert cbor.decode(out[0][1]) == {"id": 0, "ok": False, "err": "bad request"}
        out = await r.raw(cbor.encode([1, 2]))
        assert cbor.decode(out[0][1])["err"] == "bad request"
        assert (await r.req(id=70000, op="info"))["err"] == "bad request"
        assert (await r.req(id=3))["err"] == "bad request"
        assert (await r.req(id=4, op="nope"))["err"] == "unauthorized"
        await r.login()
        assert (await r.req(id=5, op="nope"))["err"] == "unknown op"
        assert (await r.req(id=6, op="ride.list", offset=-1))["err"] == "bad request"
        assert (await r.req(id=7, op="ride.list", unsynced=1))["err"] == "bad request"
        assert await r.req(op="status") is None            # no id: no answer
        assert (await r.req(id=8, op="time.set", unix_ms=5))["err"] == "bad request"
        assert (await r.req(id=9, op="time.set", unix_ms=V.UTC * 1000,
                            tz_offset_s=99999))["err"] == "bad request"
        assert (await r.req(id=10, op="time.set", unix_ms=V.UTC * 1000 + 999,
                            tz_offset_s=-18000))["ok"]
        assert r.dev.time_set == (V.UTC, -18000)
    run(body())


def test_info_frame_clamp_and_too_big(tmp_path):
    async def body():
        r = Rig(tmp_path)
        assert (await r.req(id=1, op="info", frame=10))["frame"] == F.MIN_FRAME
        assert (await r.req(id=2, op="info", frame=99999))["frame"] == F.TCP_MAX_FRAME
        r.dev.fw = "x" * 300
        assert (await r.req(id=3, op="info", frame=160))["err"] == "too big"
        b = Rig(tmp_path, "ble", 20, True, True)
        assert (await b.req(id=1, op="info")) == {"id": 1, "ok": False, "err": "mtu"}
    run(body())


def test_tcp_auth_rules(tmp_path):
    async def body():
        r = Rig(tmp_path)
        assert (await r.req(id=1, op="status"))["err"] == "unauthorized"
        cn = bytes(16)
        kid = auth.kid_of(auth.DEV_KEY)
        assert (await r.req(id=2, op="auth.prove", kid=kid, cnonce=cn, mac=bytes(32)))["err"] \
            == "no challenge"
        ch = await r.req(id=3, op="auth.challenge")
        assert (await r.req(id=4, op="auth.prove", kid=kid, cnonce=cn, mac=bytes(32)))["err"] \
            == "bad mac"
        # a nonce is good for one attempt only
        mac = auth.client_mac(auth.DEV_KEY, ch["nonce"], cn)
        assert (await r.req(id=5, op="auth.prove", kid=kid, cnonce=cn, mac=mac))["err"] \
            == "no challenge"
        ch = await r.req(id=6, op="auth.challenge")
        assert (await r.req(id=7, op="auth.prove", kid=bytes(8), cnonce=cn, mac=mac))["err"] \
            == "unknown key"
        ch = await r.req(id=8, op="auth.challenge")
        assert (await r.req(id=9, op="auth.prove", kid=kid[:4], cnonce=cn, mac=mac))["err"] \
            == "bad request"
        assert not r.s.authed()
        # the development key is refused unless enabled (a C706)
        c = Rig(tmp_path, dev_key=False)
        ch = await c.req(id=1, op="auth.challenge")
        mac = auth.client_mac(auth.DEV_KEY, ch["nonce"], cn)
        assert (await c.req(id=2, op="auth.prove", kid=kid, cnonce=cn, mac=mac))["err"] \
            == "unknown key"
    run(body())


def test_mint_over_bonded_ble_then_tcp_with_that_key(tmp_path):
    async def body():
        dev = V.FixedDevice(str(tmp_path))
        plain = Rig(tmp_path, "ble", 182, False, False, dev_key=False, device=dev)
        assert (await plain.req(id=1, op="ride.list"))["err"] == "unauthorized"
        enc = Rig(tmp_path, "ble", 182, True, False, dev_key=False, device=dev)
        assert (await enc.req(id=1, op="auth.mint"))["err"] == "not bonded"
        b = Rig(tmp_path, "ble", 182, True, True, dev_key=False, device=dev)
        m = await b.req(id=1, op="auth.mint", name="iPhone")
        key, kid = m["key"], m["kid"]
        assert len(key) == 32 and kid == auth.kid_of(key)
        doc = json.load(open(os.path.join(str(tmp_path), "c706", "config", "link_keys.json")))
        assert doc["keys"][0]["kid"] == kid.hex() and doc["keys"][0]["name"] == "iPhone"
        t = Rig(tmp_path, dev_key=False, device=dev)       # a fresh engine reads the file
        ch = await t.req(id=1, op="auth.challenge")
        cn = os.urandom(16)
        r = await t.req(id=2, op="auth.prove", kid=kid, cnonce=cn,
                        mac=auth.client_mac(key, ch["nonce"], cn))
        assert r["mac"] == auth.device_mac(key, ch["nonce"], cn)
        assert (await t.req(id=3, op="auth.mint"))["err"] == "not bonded"
        for i in range(5):
            await b.req(id=10 + i, op="auth.mint")
        assert b.eng.keys.count() == auth.MAX_KEYS
        assert b.eng.keys.lookup(kid) is None            # the oldest went
        assert (await b.req(id=20, op="auth.revoke", kid=bytes(8)))["err"] == "not found"
        assert (await b.req(id=21, op="auth.revoke"))["n"] == auth.MAX_KEYS
    run(body())


# ---- rides ------------------------------------------------------------------------------


def test_list_paging_and_unsynced_filter(tmp_path):
    async def body():
        for i in range(7):
            add_ride(tmp_path, "20261201-08%02d00" % i, 5 + i, V.UTC + i * 3600)
        add_ride(tmp_path, "20261201-080000-1", 3)
        with open(os.path.join(rides_dir(tmp_path), "notes.fit"), "wb") as f:
            f.write(b"x")                          # not a ride id: not listed
        r = Rig(tmp_path)
        await r.login()
        await r.req(id=3, op="info", frame=160)
        seen = []
        off = 0
        pages = 0
        while True:
            p = await r.req(id=4, op="ride.list", offset=off)
            assert len(cbor.encode(p)) <= 160 and p["rides"]
            seen += [x["id"] for x in p["rides"]]
            pages += 1
            if "next" not in p:
                break
            assert p["next"] > off
            off = p["next"]
        assert pages >= 4
        assert seen == sorted(seen) and len(seen) == 8 and "20261201-080000-1" in seen
        assert (await r.req(id=5, op="ride.list", offset=99)) == {"id": 5, "ok": True, "rides": []}
        await r.req(id=6, op="ride.ack", ride="20261201-080300")
        await r.req(id=7, op="ride.ack", ride="20261201-080300")   # twice is fine
        p = await r.req(id=8, op="info", frame=4096)
        p = await r.req(id=9, op="ride.list", unsynced=True)
        ids = [x["id"] for x in p["rides"]]
        assert "20261201-080300" not in ids and len(ids) == 7
        st = await r.req(id=10, op="status")
        assert (st["rides"], st["unsynced"]) == (8, 7)
    run(body())


def test_ride_get_whole_and_resumed_after_a_dropped_link(tmp_path):
    data = add_ride(tmp_path, seconds=200)
    crc = binascii.crc32(data)

    async def body():
        dev = V.FixedDevice(str(tmp_path))
        eng = engine.Engine(dev, dev_key=True)
        # a BLE link (frame 182) that drops after 5 chunks
        t = V.MemTransport("ble", 182, True, True)
        s = eng.session(t)
        sent = [0]

        def on_send(chan, d):
            if chan == F.CH_BULK:
                sent[0] += 1
                if sent[0] >= 5:
                    t.alive = False
        t.on_send = on_send
        await s.handle(F.CH_CTRL, cbor.encode({"id": 1, "op": "ride.get", "ride": RID}))
        await V.drain(s)
        out = t.take()
        resp = cbor.decode(out[0][1])
        assert (resp["size"], resp["crc32"], resp["offset"], resp["win"]) == (len(data), crc, 0,
                                                                            F.WIN_BLE)
        got = bytearray()
        for c, d in out[1:]:
            seq, flags, x, p = F.parse_chunk(d)
            assert len(d) <= 182 and x == resp["xfer"] and not flags & F.F_LAST
            got += p
        assert len(got) == 5 * 178
        s.close()
        # reconnect and resume from what arrived
        t2 = V.MemTransport("ble", 182, True, True)
        s2 = eng.session(t2)
        await s2.handle(F.CH_CTRL, cbor.encode({"id": 2, "op": "ride.get", "ride": RID,
                                                "offset": len(got)}))
        await V.drain(s2)
        out = t2.take()
        resp = cbor.decode(out[0][1])
        assert resp["offset"] == len(got) and resp["crc32"] == crc
        seqs = []
        for c, d in out[1:]:
            seq, flags, x, p = F.parse_chunk(d)
            seqs.append(seq)
            got += p
        assert seqs == list(range(len(seqs)))
        assert F.parse_chunk(out[-1][1])[1] == F.F_LAST
        assert bytes(got) == data and binascii.crc32(bytes(got)) == crc
        # offset == size: one empty LAST chunk
        await s2.handle(F.CH_CTRL, cbor.encode({"id": 3, "op": "ride.get", "ride": RID,
                                                "offset": len(data)}))
        await V.drain(s2)
        out = t2.take()
        assert len(out) == 2 and out[1][1] == F.chunk(0, F.F_LAST, 2)
    run(body())


def test_live_ride_refused_and_not_listed(tmp_path):
    async def body():
        add_ride(tmp_path)
        live = "20261228-160000"
        with open(os.path.join(rides_dir(tmp_path), live + ".fit.part"), "wb") as f:
            f.write(b"\x0e" * 100)
        r = Rig(tmp_path)
        await r.login()
        p = await r.req(id=3, op="ride.list")
        assert [x["id"] for x in p["rides"]] == [RID]
        for op in ("ride.get", "ride.ack", "ride.del"):
            assert (await r.req(id=4, op=op, ride=live))["err"] == "recording"
        # a finished file with a .part beside it (repair pending) is not offered either
        add_ride(tmp_path, live)
        assert (await r.req(id=5, op="ride.get", ride=live))["err"] == "recording"
        assert [x["id"] for x in (await r.req(id=6, op="ride.list"))["rides"]] == [RID]
    run(body())


def test_ack_and_delete_check_the_crc(tmp_path):
    data = add_ride(tmp_path)
    crc = binascii.crc32(data)

    async def body():
        r = Rig(tmp_path)
        await r.login()
        assert (await r.req(id=3, op="ride.ack", ride=RID, crc32=crc ^ 0xFF))["err"] \
            == "crc mismatch"
        assert not store.RideStore(str(tmp_path)).synced(RID)
        assert (await r.req(id=4, op="ride.del", ride=RID))["err"] == "not synced"
        assert (await r.req(id=5, op="ride.del", ride=RID, crc32=crc + 1, force=True))["err"] \
            == "crc mismatch"
        assert (await r.req(id=6, op="ride.ack", ride=RID, crc32=crc))["ok"]
        idx = json.load(open(os.path.join(rides_dir(tmp_path), "index.json")))
        assert idx["rides"][RID]["synced"] is True and idx["rides"][RID]["crc"] == crc
        assert (await r.req(id=7, op="ride.del", ride=RID, crc32=crc))["ok"]
        assert not os.path.exists(os.path.join(rides_dir(tmp_path), RID + ".fit"))
        assert (await r.req(id=8, op="ride.get", ride=RID))["err"] == "not found"
        idx = json.load(open(os.path.join(rides_dir(tmp_path), "index.json")))
        assert RID not in idx["rides"]
    run(body())


def test_delete_during_a_transfer_aborts_it(tmp_path):
    add_ride(tmp_path, seconds=300)

    async def body():
        r = Rig(tmp_path, "ble", 182, True, True)
        await r.req(id=1, op="ride.ack", ride=RID)
        r.t.on_send = None
        await r.s.handle(F.CH_CTRL, cbor.encode({"id": 2, "op": "ride.get", "ride": RID}))
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        out = await r.raw(cbor.encode({"id": 3, "op": "ride.del", "ride": RID}))
        bulk = [F.parse_chunk(d) for c, d in r.t.out + out if c == F.CH_BULK]
        ab = [b for b in bulk if b[1] & F.F_ABORT]
        assert ab and bytes(ab[-1][3]) == b"deleted" and ab[-1][1] == F.F_LAST | F.F_ABORT
        assert cbor.decode([d for c, d in out if c == F.CH_CTRL][-1])["ok"]
    run(body())


def test_credit_window_and_its_timeout(tmp_path, monkeypatch):
    add_ride(tmp_path, seconds=300)
    monkeypatch.setattr(F, "CREDIT_WAIT_MS", 50)

    async def body():
        r = Rig(tmp_path, "ble", 182, True, True)
        await r.s.handle(F.CH_CTRL, cbor.encode({"id": 1, "op": "ride.get", "ride": RID}))
        x = r.s.xfer
        x.win = 4
        await r.s.handle(F.CH_CTRL, cbor.encode({"op": "ack", "xfer": x.xfer + 1, "seq": 0}))
        assert x.acked is None                       # stale xfer: ignored
        await r.s.handle(F.CH_CTRL, cbor.encode({"op": "ack", "xfer": x.xfer, "seq": 0}))
        for _ in range(30):
            await asyncio.sleep(0)
        n = len([1 for c, d in r.t.out if c == F.CH_BULK])
        assert n == 5                                # seq 0..4: window of 4 past the ack
        await asyncio.sleep(0.2)                     # no ack: the window lapses
        for _ in range(3000):
            await asyncio.sleep(0)
            if x.done:
                break
        assert x.done and x.credit_timeouts == 1 and r.eng.stats["credit_timeouts"] == 1
        assert F.parse_chunk(r.t.out[-1][1])[1] == F.F_LAST
    run(body())


def test_cancel_and_replace(tmp_path):
    add_ride(tmp_path, seconds=300)

    async def body():
        r = Rig(tmp_path, "ble", 182, True, True)
        await r.s.handle(F.CH_CTRL, cbor.encode({"id": 1, "op": "ride.get", "ride": RID}))
        x1 = r.s.xfer
        await asyncio.sleep(0)
        await r.s.handle(F.CH_CTRL, cbor.encode({"id": 2, "op": "ride.get", "ride": RID,
                                                 "offset": 1000}))
        x2 = r.s.xfer
        assert x2.xfer == x1.xfer + 1 and x1.src.f is None
        assert (await r.req(id=3, op="xfer.cancel"))["ok"]
        assert r.s.xfer is None
        assert (await r.req(id=4, op="xfer.cancel"))["ok"]
    run(body())


def test_index_cache_and_rebuild(tmp_path):
    data = add_ride(tmp_path)

    async def body():
        st = store.RideStore(str(tmp_path))
        rows, nxt = st.rows()
        assert nxt is None and rows[0]["dur"] == 20 and rows[0]["dist"] == 150
        assert rows[0]["start"] == V.UTC and rows[0]["size"] == len(data)
        await st.ack(RID)
        idx = os.path.join(rides_dir(tmp_path), "index.json")
        assert json.load(open(idx))["rides"][RID]["synced"]
        # a changed file is summarised again, the flag stays
        add_ride(tmp_path, seconds=40)
        st2 = store.RideStore(str(tmp_path))
        rows, _ = st2.rows()
        assert rows[0]["dur"] == 40 and rows[0]["synced"]
        # a corrupt index is rebuilt (flags lost)
        with open(idx, "w") as f:
            f.write("{not json")
        st3 = store.RideStore(str(tmp_path))
        rows, _ = st3.rows()
        assert rows[0]["synced"] is False and rows[0]["dur"] == 40
        assert json.load(open(idx))["v"] == 1
        # a file that is not FIT lists with nulls
        with open(os.path.join(rides_dir(tmp_path), "20261229-000000.fit"), "wb") as f:
            f.write(os.urandom(3000))
        rows, _ = store.RideStore(str(tmp_path)).rows()
        assert rows[1]["start"] is None and rows[1]["dur"] is None and rows[1]["size"] == 3000
        with pytest.raises(store.LinkError):
            store.RideStore(None)
    run(body())


def test_ride_counts_are_kept_until_something_changes_them(tmp_path, monkeypatch):
    # external review 28b: the status refresh asks every 30 s
    from c706 import compat
    add_ride(tmp_path)
    rig = Rig(tmp_path)
    st = rig.eng.store()
    listed = []
    real = store.RideStore._names
    monkeypatch.setattr(store.RideStore, "_names",
                        lambda self: listed.append(1) or real(self))
    now = [1000]
    monkeypatch.setattr(compat, "ticks_ms", lambda: now[0])

    async def body():
        assert rig.eng.status()["rides"] == 1 and rig.eng.status()["unsynced"] == 1
        assert len(listed) == 1
        # a ride is saved: the engine is told, the next status counts again
        path = os.path.join(rides_dir(tmp_path), "20261228-120000.fit")
        V.make_fit(path, V.UTC + 6000, 20, 150)
        rig.eng.ride_saved(path)
        assert rig.eng.status()["rides"] == 2 and rig.eng.status()["unsynced"] == 2
        assert len(listed) == 2
        # an acknowledgement changes the unsynced count
        await st.ack(RID)
        assert rig.eng.status()["unsynced"] == 1
        # a removal changes both
        st.remove(RID)
        assert rig.eng.status()["rides"] == 1 and rig.eng.status()["unsynced"] == 1
        n = len(listed)
        for _ in range(5):
            rig.eng.status()
        assert len(listed) == n
        # a file that appeared behind the store's back (the start-up repair
        # tells it; anything else is seen after COUNTS_MAX_MS at the latest)
        V.make_fit(os.path.join(rides_dir(tmp_path), "20261228-130000.fit"), V.UTC + 9000, 20, 150)
        assert rig.eng.status()["rides"] == 1
        st.changed()
        assert rig.eng.status()["rides"] == 2
        V.make_fit(os.path.join(rides_dir(tmp_path), "20261228-140000.fit"), V.UTC + 12000, 20, 150)
        now[0] += store.COUNTS_MAX_MS - 1
        assert rig.eng.status()["rides"] == 2
        now[0] += 1
        assert rig.eng.status()["rides"] == 3
    run(body())


def test_no_storage(tmp_path):
    async def body():
        dev = V.FixedDevice(None)
        r = Rig(tmp_path, device=dev)
        await r.login()
        assert (await r.req(id=3, op="ride.list"))["err"] == "no storage"
        st = await r.req(id=4, op="status")
        assert st["rides"] == 0
    run(body())


def test_valid_ids():
    for ok in ("20261228-102000", "20261228-102000-1", "20261228-102000-123"):
        assert store.valid_id(ok)
    for bad in ("", "20261228-102000-", "20261228-102000-1234", "2026122-1020000", "../../x",
                "20261228_102000", None, 5, "20261228-10200a"):
        assert not store.valid_id(bad)


# ---- logs and events ---------------------------------------------------------------------


def test_logs_get_from_the_crash_log(tmp_path):
    from c706.diag import crashlog
    from c706.link.device import Standalone
    crashlog.open_log(None, flash=False)
    try:
        crashlog.record("note", "link test")

        async def body():
            r = Rig(tmp_path, "ble", 182, True, True, device=Standalone(str(tmp_path), "sim"))
            resp, data, chunks = await r.fetch(id=1, op="logs.get")
            assert resp["size"] == len(data) and resp["crc32"] == binascii.crc32(data)
            lines = data.decode().splitlines()
            assert json.loads(lines[0])["store"] == "ram"
            assert json.loads(lines[-1])["msg"] == "link test"
        run(body())
    finally:
        crashlog.close()


def test_logs_get_event_log(tmp_path):
    from c706.compat import ManualClock
    from c706.diag import evlog
    from c706.link.device import Standalone
    ev = evlog.open_log(str(tmp_path), ManualClock(utc=1767020591, ticks=1000))
    try:
        ev.add("ant: hr 12345 connected")

        async def body():
            r = Rig(tmp_path, "ble", 182, True, True, device=Standalone(str(tmp_path), "sim"))
            resp, data, chunks = await r.fetch(id=1, op="logs.get", name="events")
            assert resp["size"] == len(data) and resp["crc32"] == binascii.crc32(data)
            assert data.decode().splitlines()[-1].endswith("ant: hr 12345 connected")
            assert ev.holds == 0                  # the transfer let go of the file
            resp, data, chunks = await r.fetch(id=2, op="logs.get", name="events", offset=10)
            assert resp["offset"] == 10
            resp, _, _ = await r.fetch(id=3, op="logs.get", name="events.1")
            assert resp["err"] == "not found"
            resp, _, _ = await r.fetch(id=4, op="logs.get", name="nope")
            assert resp["err"] == "bad request"
        run(body())
    finally:
        evlog.close()


class _Ride:
    def __init__(self):
        self.listeners = []
        self.state = "stopped"
        self.profile = None

    def emit(self, ev, state):
        self.state = state
        for fn in self.listeners:
            fn(ev, self)


class _App:
    def __init__(self, root):
        from c706.compat import ManualClock
        from c706.telemetry.profile import Profile
        from c706.telemetry.store import Telemetry
        self.root = root
        self.clock = ManualClock(V.UTC)
        self.hal = type("H", (), {"board": "sim", "clock": self.clock})()
        self.tel = Telemetry(self.clock)
        self.ride = _Ride()
        self.profile = Profile()
        self.recorder = type("R", (), {"last_path": None})()

    def free_bytes(self):
        return 5 * 1024 * 1024


def test_app_device_events_and_time(tmp_path):
    from c706.link.device import engine_for
    from c706.telemetry import profile as P

    async def body():
        app = _App(str(tmp_path))
        app.tel.put("battery", 73.6)
        eng = engine_for(app, dev_key=True)
        assert engine_for(app) is eng
        authed = V.MemTransport("ble", 182, True, True)
        anon = V.MemTransport("tcp")
        sa = eng.session(authed)
        eng.session(anon)
        st = eng.status()
        assert st == {"rec": "stopped", "rides": 0, "unsynced": 0, "free_kb": 5120, "bat": 74}
        app.ride.emit("start", "running")
        add_ride(tmp_path)
        app.recorder.last_path = os.path.join(rides_dir(tmp_path), RID + ".fit")
        app.ride.emit("stop", "stopped")
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        evs = [cbor.decode(d) for c, d in authed.out if c == F.CH_STATUS]
        assert evs[0] == {"evt": "rec", "rec": "running"}
        assert {"evt": "rec", "rec": "stopped"} in evs
        assert {"evt": "ride_saved", "ride": RID, "size": os.path.getsize(
            app.recorder.last_path)} in evs
        assert anon.out == []                         # not authenticated: no events
        await sa.handle(F.CH_CTRL, cbor.encode({"id": 1, "op": "time.set",
                                                "unix_ms": V.UTC * 1000, "tz_offset_s": 7200}))
        assert app.profile.tz_min == 120
        assert P.Profile.load(P.profile_path(str(tmp_path))).tz_min == 120
        info = cbor.decode([d for c, d in authed.take() if c == F.CH_CTRL][-1])
        assert info["ok"]
    run(body())
