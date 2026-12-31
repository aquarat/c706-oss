# SPDX-License-Identifier: GPL-3.0-or-later
"""Route ops of the link protocol (docs/design/link-protocol.md 3.9, 7.1) on
CPython: upload with device acks, commit, conversion, route.job, list paging,
duplicates, resume after a dropped link, gaps and overruns, hash mismatch,
errors, delete; the GATT inbox cap; the shared import helper
(c706.route.store.import_file) and the route manager's upload import
(banner, "Navigate now")."""

import asyncio
import hashlib
import importlib.util
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "tests"))

from c706.link import cbor, engine  # noqa: E402
from c706.link import frames as F  # noqa: E402
from c706.link import upload as U  # noqa: E402
from c706.route import store  # noqa: E402

import test_route_helpers as H  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "make_vectors", os.path.join(ROOT, "tests", "fixtures", "link", "make_vectors.py"))
V = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(V)


def gpx_bytes(tmp, name="Hills Loop"):
    path, _pts, _d = H.hilly_route(tmp, "src.gpx")
    data = open(path, "rb").read()
    os.remove(path)
    return data.replace(b"<name>Test route</name>", b"<name>%s</name>" % name.encode())


class Rig:
    def __init__(self, root, kind="ble", frame=182, device=None):
        self.dev = device or V.FixedDevice(str(root))
        self.eng = engine.Engine(self.dev, dev_key=True)
        self.t = V.MemTransport(kind, frame, secure=(kind == "ble"), bonded=(kind == "ble"))
        self.s = self.eng.session(self.t)
        self.n = 0

    async def req(self, **msg):
        self.n += 1
        msg.setdefault("id", self.n)
        await self.s.handle(F.CH_CTRL, cbor.encode(msg))
        out = self.t.take()
        ctrl = [cbor.decode(d) for c, d in out if c == F.CH_CTRL]
        return [m for m in ctrl if "id" in m][-1]

    async def chunk(self, data):
        await self.s.handle(F.CH_BULK, data)
        return self.t.take()

    async def push(self, data, name="Hills Loop.gpx", frame=None, stop_after=None, **extra):
        """route.put + chunks within the window -> (put response, device frames)."""
        r = await self.req(op="route.put", name=name, size=len(data),
                           sha256=hashlib.sha256(data).digest(), **extra)
        if not r["ok"] or "route" in r:
            return r, []
        frames = []
        chunks = V.upload_chunks(data, frame or self.s.frame(), r["xfer"], r["offset"])
        acked = -1
        for i in range(len(chunks)):
            if stop_after is not None and i >= stop_after:
                break
            assert i <= acked + r["win"], "the client must wait for credit"
            out = await self.chunk(chunks[i])
            frames += out
            for c, d in out:
                if c == F.CH_CTRL:
                    m = cbor.decode(d)
                    if m.get("op") == "ack":
                        acked = i - ((i - m["seq"]) & 0xFFFF)
        return r, frames

    async def wait(self):
        await V.wait_job(self.eng)
        for _ in range(5):
            await asyncio.sleep(0)


def run(coro):
    return asyncio.run(coro)


def acks(frames):
    return [cbor.decode(d)["seq"] for c, d in frames if c == F.CH_CTRL]


# ---- the whole flow ------------------------------------------------------------------


def test_upload_commit_convert_list_delete(tmp_path):
    data = gpx_bytes(tmp_path)

    async def body():
        rig = Rig(tmp_path)
        r, frames = await rig.push(data)
        assert r["ok"] and r["offset"] == 0 and r["win"] == F.WIN_UP_BLE
        n = (len(data) + 177) // 178
        want = list(range(15, n - 1, 16)) + [n - 1]
        assert acks(frames) == want                    # every win/2 chunks, and the LAST
        assert await rig.req(op="route.commit") == {"id": rig.n, "ok": True}
        j = await rig.req(op="route.job")
        assert j["state"] == "converting" and j["name"] == "Hills Loop.gpx"
        await rig.wait()
        ev = [cbor.decode(d) for c, d in rig.t.take() if c == F.CH_STATUS]
        assert ev == [{"evt": "route_added", "route": "hills-loop", "name": "Hills Loop"}]
        j = await rig.req(op="route.job")
        assert j == {"id": rig.n, "ok": True, "state": "done", "name": "Hills Loop.gpx",
                     "route": "hills-loop"}
        lst = await rig.req(op="route.list")
        row = lst["routes"][0]
        assert row["id"] == "hills-loop" and row["name"] == "Hills Loop" and row["climbs"] == 2
        assert 11000 < row["dist"] < 13000 and row["asc"] > 200 and row["active"] is False
        d = os.path.join(str(tmp_path), "c706", "routes")
        idx = json.load(open(os.path.join(d, "index.json")))
        e = idx["routes"][0]
        assert e["src"] == "Hills Loop.gpx" and e["src_sha256"] == hashlib.sha256(data).hexdigest()
        assert open(os.path.join(d, "Hills Loop.gpx"), "rb").read() == data
        assert os.listdir(os.path.join(d, ".upload")) == []
        # the same bytes again, under another name: nothing to send
        r2, _ = await rig.push(data, name="again.gpx")
        assert r2["route"] == "hills-loop"
        # the USB import does not offer the uploaded file as new
        assert store.pending(str(tmp_path)) == []
        assert (await rig.req(op="route.del", route="hills-loop"))["ok"]
        assert (await rig.req(op="route.del", route="hills-loop"))["err"] == "not found"
        assert (await rig.req(op="route.list"))["routes"] == []
        assert not os.path.exists(os.path.join(d, "Hills Loop.gpx"))
    run(body())


def test_resume_after_a_dropped_link(tmp_path):
    data = gpx_bytes(tmp_path)

    async def body():
        rig = Rig(tmp_path)
        r, frames = await rig.push(data, stop_after=30)      # 30 chunks, then the link drops
        rig.s.close()                                         # flushes the write buffer
        rig2 = Rig(tmp_path, device=rig.dev)
        r2 = await rig2.req(op="route.put", name="Hills Loop.gpx", size=len(data),
                            sha256=hashlib.sha256(data).digest())
        assert r2["offset"] == 30 * 178 and r2["xfer"] == 1
        chunks = V.upload_chunks(data, 182, r2["xfer"], r2["offset"])
        for c in chunks:
            await rig2.chunk(c)
        assert (await rig2.req(op="route.commit"))["ok"]
        await rig2.wait()
        assert (await rig2.req(op="route.job"))["state"] == "done"
        rd = os.path.join(str(tmp_path), "c706", "routes", "Hills Loop.gpx")
        assert open(rd, "rb").read() == data
    run(body())


def test_gap_overrun_and_stale_chunks(tmp_path):
    data = gpx_bytes(tmp_path)[:2000]       # bytes only: never committed

    async def body():
        rig = Rig(tmp_path, kind="tcp", frame=160)
        await rig.req(op="info")
        r = await rig.req(op="route.put", name="x.gpx", size=len(data),
                          sha256=hashlib.sha256(data).digest())
        assert r["err"] == "unauthorized"
        rig.s._authed = True
        r = await rig.req(op="route.put", name="x.gpx", size=len(data),
                          sha256=hashlib.sha256(data).digest())
        assert r["win"] == F.WIN_UP_TCP
        ch = V.upload_chunks(data, 160, r["xfer"])
        assert await rig.chunk(F.chunk(0, 0, 99, b"stale")) == []      # another xfer
        await rig.chunk(ch[0])
        await rig.chunk(ch[1])
        out = await rig.chunk(ch[3])
        assert out == [(F.CH_BULK, F.chunk(2, F.F_LAST | F.F_ABORT, r["xfer"], b"gap"))]
        assert await rig.chunk(ch[2]) == []                             # ignored after the abort
        assert (await rig.req(op="route.commit"))["err"] == "incomplete"
        r = await rig.req(op="route.put", name="x.gpx", size=len(data),
                          sha256=hashlib.sha256(data).digest())
        assert r["offset"] == 2 * 156                                   # chunks 0 and 1 kept
        # more bytes than announced
        big = V.upload_chunks(data + b"x" * 200, 160, r["xfer"], r["offset"])
        out = []
        for c in big:
            out += await rig.chunk(c)
        assert [F.parse_chunk(d)[3].tobytes() for c, d in out if c == F.CH_BULK] == [b"size"]
        # LAST before size
        r = await rig.req(op="route.put", name="x.gpx", size=len(data),
                          sha256=hashlib.sha256(data).digest())
        assert r["offset"] == len(data) - len(data) % 156 and r["offset"] < len(data)
        prev = r["offset"]
        out = await rig.chunk(F.chunk(0, F.F_LAST, r["xfer"], data[r["offset"]:r["offset"] + 10]))
        assert [F.parse_chunk(d)[3].tobytes() for c, d in out if c == F.CH_BULK] == [b"size"]
        # xfer.cancel keeps the bytes; another file's put deletes them
        r = await rig.req(op="route.put", name="x.gpx", size=len(data),
                          sha256=hashlib.sha256(data).digest())
        assert r["offset"] == prev + 10
        assert (await rig.req(op="xfer.cancel"))["ok"]
        assert rig.s.up is None
        other = b"<gpx/>"
        r = await rig.req(op="route.put", name="y.gpx", size=len(other),
                          sha256=hashlib.sha256(other).digest())
        assert r["offset"] == 0
        assert len(os.listdir(U.upload_dir(str(tmp_path)))) == 1
    run(body())


def test_errors(tmp_path):
    data = b"<gpx></gpx>"
    sha = hashlib.sha256(data).digest()

    async def body():
        rig = Rig(tmp_path)

        async def put(**kw):
            a = dict(op="route.put", name="a.gpx", size=len(data), sha256=sha)
            a.update(kw)
            return (await rig.req(**a)).get("err")
        assert await put(name="") == "bad request"
        assert await put(name="x" * 65) == "bad request"
        assert await put(name=5) == "bad request"
        assert await put(sha256=b"12") == "bad request"
        assert await put(size=-1) == "bad request"
        assert await put(name="a.tcx") == "bad format"
        assert await put(name="a", fmt="kml") == "bad format"
        assert await put(name="a", fmt=3) == "bad request"
        assert await put(size=0) == "too large"
        assert await put(size=U.MAX_SIZE + 1) == "too large"
        rig.dev.free = 100                         # KiB
        assert await put() == "no space"
        rig.dev.free = 1048576
        assert await put(name="a", fmt="gpx") is None
        # wrong hash: deleted, the next put starts at 0
        r = await rig.req(op="route.put", name="a.gpx", size=len(data), sha256=bytes(32))
        await rig.chunk(F.chunk(0, F.F_LAST, r["xfer"], data))
        assert (await rig.req(op="route.commit"))["err"] == "hash mismatch"
        assert os.listdir(U.upload_dir(str(tmp_path))) == []
        assert (await rig.req(op="route.commit"))["err"] == "no upload"
        for bad in ("", "../x", "A", "-a", "a" * 41, 7):
            assert (await rig.req(op="route.del", route=bad))["err"] == "bad request"
        # a file that does not convert: the job fails with a plain reason
        r, _ = await rig.push(data, name="empty.gpx")
        assert (await rig.req(op="route.commit"))["ok"]
        assert await put(name="b.gpx", sha256=bytes(range(32))) == "busy"
        await rig.wait()
        ev = [cbor.decode(d) for c, d in rig.t.take() if c == F.CH_STATUS]
        assert ev == [{"evt": "route_failed", "name": "empty.gpx",
                       "err": "no route points in the file"}]
        j = await rig.req(op="route.job")
        assert j["state"] == "failed" and j["err"] == "no route points in the file"
        d = store.routes_dir(str(tmp_path))
        assert "empty.gpx" not in os.listdir(d) and store.pending(str(tmp_path)) == []
        # no storage
        rig2 = Rig(None, device=V.FixedDevice(None))
        assert (await rig2.req(op="route.list"))["err"] == "no storage"
        assert (await rig2.req(op="route.put", name="a.gpx", size=3, sha256=sha))["err"] \
            == "no storage"
        assert (await rig2.req(op="route.job")) == {"id": rig2.n, "ok": True, "state": "idle"}
    run(body())


def test_route_list_pages_fit_a_small_frame(tmp_path):
    d = store.routes_dir(str(tmp_path))
    os.makedirs(d)
    idx = {"version": 1, "active": "r-3", "routes": []}
    for i in range(7):
        rid = ("r-%d" % i) if i < 6 else "x" * 40
        idx["routes"].append({"id": rid, "file": rid + ".c7r", "name": "Ä long route name " * 5,
                              "distance": 123456789, "ascent": 4321, "elevation": "dem",
                              "climbs": 12})
    store.save_index(str(tmp_path), idx)

    async def body():
        rig = Rig(tmp_path, kind="tcp", frame=160)
        rig.s._authed = True
        await rig.req(op="info", frame=160)
        got = []
        off = 0
        while True:
            rig.n = 65534
            r = await rig.req(op="route.list", offset=off)
            assert len(cbor.encode(r)) <= 160 and r["routes"]
            got += r["routes"]
            if "next" not in r:
                break
            assert r["next"] > off
            off = r["next"]
        assert [g["id"] for g in got][:3] == ["r-0", "r-1", "r-2"] and len(got) == 7
        assert all(len(g["name"]) == 32 for g in got)
        assert [g["active"] for g in got] == [False] * 3 + [True] + [False] * 3
        rig.n = 0
        assert (await rig.req(op="route.list", offset=50))["routes"] == []
    run(body())


def test_c7r_upload(tmp_path):
    path, _p, _d = H.hilly_route(tmp_path)
    from c706.route.convert import convert
    c7 = os.path.join(str(tmp_path), "x.c7r")
    convert(path, c7, name="Encoded on the phone")
    data = open(c7, "rb").read()

    async def body():
        rig = Rig(tmp_path)
        r, frames = await rig.push(data, name="phone.c7r")
        assert (await rig.req(op="route.commit"))["ok"]
        await rig.wait()
        j = await rig.req(op="route.job")
        assert j["state"] == "done" and j["route"] == "encoded-on-the-phone"
        r2, _ = await rig.push(data, name="phone.c7r")
        assert r2["route"] == "encoded-on-the-phone"          # found by the .c7r's sha256
    run(body())


def test_gatt_inbox_drops_bulk_past_the_cap(tmp_path):
    P = pytest.importorskip("c706.ble.peripheral")
    from c706.link import gatt

    async def body():
        per = P.FakePeripheral()
        eng = engine.Engine(V.FixedDevice(str(tmp_path)))
        g = gatt.LinkGatt(eng, per)
        c = per.connect(encrypted=True, bonded=True, mtu=185)
        await asyncio.sleep(0)
        ln = g.links[c]
        for i in range(gatt.INBOX_MAX + 5):
            g._on_bulk(c, F.chunk(i, 0, 1, b"x"))
        g._on_ctrl(c, cbor.encode({"id": 1, "op": "info"}))      # control frames still queue
        assert ln.dropped == 5 and len(ln.inbox) == gatt.INBOX_MAX + 1
    run(body())


# ---- the shared import helper -----------------------------------------------------


def test_import_file_helper(tmp_path):
    root = str(tmp_path)
    inbox = tmp_path / "incoming"
    inbox.mkdir()
    p, _x, _y = H.hilly_route(inbox, "upload.tmp")
    ok, rid = store.import_file(root, p, "My Ride: day 1|2.gpx")
    assert ok and rid == "my-ride-day-1-2"
    d = store.routes_dir(root)
    assert os.path.exists(os.path.join(d, "My Ride_ day 1_2.gpx")) and not os.path.exists(p)
    e = store.entry(store.load_index(root), rid)
    assert e["src"] == "My Ride_ day 1_2.gpx"
    # a broken file: (False, reason) and nothing left behind
    bad = inbox / "bad"
    bad.write_bytes(b"<gpx></gpx>")
    assert store.import_file(root, str(bad), "bad.gpx") == (False, "no route points in the file")
    assert "bad.gpx" not in os.listdir(d)
    assert store.import_file(root, str(inbox / "missing"), "m.gpx")[0] is False
    junk = inbox / "junk"
    junk.write_bytes(b"\x00" * 40)
    assert store.import_file(root, str(junk), "junk") == (False, "not a GPX, FIT or C7R file")


def test_file_format_and_source_name(tmp_path):
    assert store.file_format("a.GPX") == "gpx" and store.file_format("b.fit") == "fit"
    assert store.file_format("c.c7r") == "c7r" and store.file_format("d.tcx") is None
    f = tmp_path / "f"
    f.write_bytes(b"\x0e\x10\x00\x00\x00\x00\x00\x00.FIT")
    assert store.file_format("upload", str(f)) == "fit"
    f.write_bytes(b"C7R1\x00")
    assert store.file_format("upload", str(f)) == "c7r"
    f.write_bytes(b'<?xml version="1.0"?><gpx>')
    assert store.file_format("upload", str(f)) == "gpx"
    assert store.source_name("../../etc/passwd", "gpx") == "passwd.gpx"
    assert store.source_name("..hidden.GPX", "gpx") == "hidden.gpx"
    assert store.source_name("Tour (2).fit", "fit") == "Tour (2).fit"
    assert store.source_name("", "gpx") == "route.gpx"
    assert len(store.source_name("x" * 100 + ".gpx", "gpx")) == store.NAME_MAX + 4


# ---- the route manager: uploads converted off the UI task, announced --------------------


class App(H.StubApp):
    def __init__(self, root):
        H.StubApp.__init__(self, root)
        self.opened = []

    def popup_open(self, p):
        self.popup = p
        self.opened.append(p)

    def close_popup(self, p):
        if self.popup is p:
            self.popup = None


def test_nav_import_file_announces_and_offers_navigation(tmp_path):
    from c706.route.nav import Nav
    from c706.link.device import AppDevice
    app = App(tmp_path)
    nav = Nav(app)
    app.nav = nav
    inbox = tmp_path / "in"
    inbox.mkdir()
    p, _x, _y = H.hilly_route(inbox, "a.part")

    async def body():
        job = nav.start_import_file(p, "Hills.gpx")
        assert job is not None and nav.importing == ("Hills.gpx", 0.0)
        assert nav.busy() and nav.job is job                          # at once (route.job)
        while job.state == "converting":
            await asyncio.sleep(0)
        return job
    job = run(body())
    assert job.state == "done" and job.route == "hills" and nav.job is job
    assert nav.importing is None
    (pop,) = app.opened
    assert pop.title == "Route loaded" and pop.text == "Test route"
    assert nav.active is None
    pop.ok()                                       # "Navigate now"
    assert nav.active is not None and nav.active.id == "hills"
    # while riding: a banner only
    app.popup = None
    app.ride.state = "running"
    nav.announce("hills")
    assert app.notes[-1] == ("Route loaded", "Test route") and len(app.opened) == 1
    # the AppDevice hooks the engine uses
    dev = AppDevice.__new__(AppDevice)
    dev.app = app
    dev.root = app.root
    assert dev.route_busy() is False and dev.route_job() is job
    assert dev.route_delete("hills") and nav.active is None


def test_one_queue_for_usb_wifi_and_link_files(tmp_path):
    # decision 261229-092757-59: USB copies, Wi-Fi uploads and link uploads
    # share one queue, one conversion at a time, one notice when it runs dry
    from c706.route import store, upload
    from c706.route.nav import Nav
    from c706.link.device import AppDevice
    app = App(tmp_path)
    app.ride.state = "running"                     # banners, not the popup
    nav = Nav(app)
    app.nav = nav
    dev = AppDevice.__new__(AppDevice)
    dev.app = app
    dev.root = app.root
    d = store.routes_dir(app.root)
    os.makedirs(d)
    H.hilly_route(d, "usb.gpx")                    # copied over USB
    inbox = tmp_path / "in"
    inbox.mkdir()
    lp, _x, _y = H.hilly_route(inbox, "link.part")
    data = open(lp, "rb").read()
    seen = []

    async def body():
        assert nav.start_import()                  # USB: pending files
        assert not nav.start_import()              # already waiting: not twice
        up = upload.begin(app.root, "Wi-Fi ride.gpx", len(data), free=10 ** 9)
        up.write(data)
        name = up.commit()
        assert name == "Wi-Fi ride.gpx"
        wj = nav.start_import_file(up.path, name)
        assert nav.pending() == []                 # queued, not shown as "new"
        assert dev.route_busy()                    # the link answers busy meanwhile
        lj = dev.route_import(lp, "Link ride.gpx", store.ImportJob("Link ride.gpx"))
        assert nav.queued == ["Wi-Fi ride.gpx", "Link ride.gpx"]
        while nav.busy():
            seen.append(nav.importing[0] if nav.importing else None)
            await asyncio.sleep(0)
        return wj, lj
    wj, lj = run(body())
    order = []
    for n in seen:
        if n is not None and (not order or order[-1] != n):
            order.append(n)
    assert order == ["usb.gpx", "Wi-Fi ride.gpx", "Link ride.gpx"]     # one at a time
    assert wj.state == "done" and lj.state == "done" and nav.job is lj
    assert len(nav.imported) == 3 and wj.route in nav.imported and lj.route in nav.imported
    assert app.notes == [("Routes loaded", "3 new")] and app.opened == []
    assert not dev.route_busy() and dev.route_job() is lj
    assert sorted(os.listdir(d)) == sorted(["Link ride.gpx", "Wi-Fi ride.gpx", "index.json",
                                            "usb.gpx"] + [store.entry(store.load_index(
                                                app.root), r)["file"] for r in nav.imported])


def test_failed_upload_is_removed_and_listed(tmp_path):
    from c706.route import store, upload
    from c706.route.nav import Nav
    app = App(tmp_path)
    nav = Nav(app)
    up = upload.begin(app.root, "empty.gpx", 11, free=10 ** 9)
    up.write(b"<gpx></gpx>")
    name = up.commit()

    async def body():
        job = nav.start_import_file(up.path, name)
        while nav.busy():
            await asyncio.sleep(0)
        return job
    job = run(body())
    assert job.state == "failed" and nav.failed == {"empty.gpx": "no route points in the file"}
    assert not os.path.exists(up.path) and nav.pending() == []   # not left as "new"
    assert app.notes == [("Route not imported", "empty.gpx: no route points in the file")]


def test_engine_never_converts_beside_the_app_queue(tmp_path):
    from c706.link.engine import Engine

    class Dev:
        root = str(tmp_path)

        def route_import(self, *a):
            return None                           # no storage on the app side
    eng = Engine.__new__(Engine)
    eng.device = Dev()
    eng.route_job = None
    eng.event = lambda evt: None
    job = eng.start_route_import(str(tmp_path / "x.part"), "x.gpx", "gpx", "00" * 32)
    assert job.state == "failed" and job.err == "no storage"


def test_nav_import_file_failure(tmp_path):
    from c706.route.nav import Nav
    app = App(tmp_path)
    nav = Nav(app)
    bad = tmp_path / "bad"
    bad.write_bytes(b"<gpx></gpx>")

    async def body():
        job = nav.start_import_file(str(bad), "bad.gpx")
        while job.state == "converting":
            await asyncio.sleep(0)
        return job
    job = run(body())
    assert job.state == "failed" and job.err == "no route points in the file"
    assert app.notes == [("Route not imported", "bad.gpx: no route points in the file")]
    assert app.opened == [] and nav.importing is None
