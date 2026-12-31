# SPDX-License-Identifier: GPL-3.0-or-later
"""Regression tests for the external review of 2026-12-30, findings 12, 27, 28
and 31 (maps, the link and the hotspot), as triaged in
docs/reviews/261230-external-review-triage.md.

Each test states the behaviour wanted. Those of open findings are marked
xfail(strict=True): the suite stays green, and a test starts to fail the
suite (XPASS) when its fix lands; the mark is removed with the fix (decision
261230-110000-118).
"""

import asyncio
import os
import shutil
import socket
import time

import pytest

import test_ui_helpers as H
import test_link_gatt as LG
import test_link_routes as LR
import test_map_core0 as MC
import test_wifi_hotspot as WH
from test_wifi_hotspot import srv  # noqa: F401 - the hotspot fixture

needs_gfx = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built")
needs_pack = pytest.mark.skipif(not os.path.exists(MC.PACK),
                                reason="tests/data/maps/oakham.c7m missing")


# ---- 12: the map raster worker ---------------------------------------------------


@needs_gfx
@needs_pack
def test_exception_while_a_batch_is_posted_drains_the_worker():
    """Finding 12b, fixed: MapView.poll() drops the job through cancel(), which
    cancels and drains a posted batch."""
    a, s, fw, sa, ss = MC._views(polls=6)
    kw = dict(heading=None, labels=8)
    a.render(sa, 0, 0, 320, 351, MC.OAKHAM[0], MC.OAKHAM[1], 15, **kw)
    assert a._job.posted and a._job.lcollect is not None and fw.left > 0

    def no_memory(*args):
        raise MemoryError("label collection")
    a._lab.collect = no_memory
    with pytest.raises(MemoryError):
        a.poll()
    del a._lab.collect
    # the batch is still on the worker: it must be cancelled and waited for
    # before any Pack.fetch (which may overwrite the payloads it reads)
    assert a._drain or fw.left == 0, "the posted batch was dropped without a drain"
    a.render(sa, 0, 0, 320, 351, MC.OAKHAM[0], MC.OAKHAM[1], 15, **kw)
    assert MC._finish(a)
    a.render(sa, 0, 0, 320, 351, MC.OAKHAM[0], MC.OAKHAM[1], 15, **kw)
    s.render(ss, 0, 0, 320, 351, MC.OAKHAM[0], MC.OAKHAM[1], 15, **kw)
    assert bytes(sa.buffer()) == bytes(ss.buffer())


# ---- 27: map and track memory ----------------------------------------------------


@needs_pack
def test_open_packs_keeps_the_packs_that_fit(tmp_path, monkeypatch):
    """Finding 27a, fixed: a pack that raises MemoryError is left out."""
    from c706.maps import arena
    from c706.maps import pack as PK
    from c706.ui.pages import map as M
    d = tmp_path / "c706" / "maps"
    d.mkdir(parents=True)
    for name in ("a.c7m", "b.c7m", "c.c7m"):
        shutil.copy(MC.PACK, str(d / name))
    made = []

    class Short(arena.Arena):
        def __init__(self, size, buf=None):
            if len(made) >= 2:
                raise MemoryError("no %d bytes" % size)      # PSRAM and the heap are full
            made.append(size)
            arena.Arena.__init__(self, size, buf)
    monkeypatch.setattr(PK, "Arena", Short)
    # packs open lazily (decision 261230-230000-191): nothing is made at open,
    # so all three are kept; the one whose cache does not fit when a view
    # meets it is left out of that render and holds nothing
    packs = M.open_packs(str(tmp_path))
    assert len(packs) == 3 and not any(p.loaded for p in packs) and not made
    packs[0].ensure()
    packs[1].ensure()
    with pytest.raises(MemoryError):
        packs[2].ensure()
    assert [p.loaded for p in packs] == [True, True, False] and packs[2].f is None
    packs[0].release()
    assert not packs[0].loaded and packs[0].f is None and packs[0].cached_bytes() == 0
    for p in packs:
        p.close()


def test_track_zoom_copy_is_evicted_before_the_next_is_built(monkeypatch):
    """Finding 27c, fixed: the least recently used copy goes first."""
    from c706.maps import overlay
    path = overlay.Path()
    for i in range(2000):
        path.append(52.6 + i * 0.0001, -0.7)
    held = []
    real = overlay._Thin

    class Counted(real):
        def __init__(self, tol):
            held.append(len(path._thin))       # copies alive while this one is built
            real.__init__(self, tol)
    monkeypatch.setattr(overlay, "_Thin", Counted)
    for z in (13, 14, 15, 16, 17, 13):
        path.thinned(z)
    assert len(held) == 6 and len(path._thin) <= path.MAX_CACHED
    assert max(held) < path.MAX_CACHED, "a copy is built while MAX_CACHED others are held"


# ---- 28: the link beside sensors and FIT writes ----------------------------------


# finding 28b, fixed: the link status refresh (every 30 s, phone connected or not) listed and
# sorted the rides folder each time; RideStore.counts() now keeps its answer until something
# changes it
def test_status_refresh_without_a_phone_does_not_list_the_rides_again(tmp_path, monkeypatch):
    from c706.link import store as RS
    per, eng, g, _data = LG.make(tmp_path)
    assert not g.links                       # no phone connected
    g.refresh()                              # the first one may read the folder
    assert eng.status()["rides"] == 1
    listed = []
    real = RS.RideStore._names

    def names(self):
        listed.append(1)
        return real(self)
    monkeypatch.setattr(RS.RideStore, "_names", names)
    for _ in range(3):                       # three more status periods, nothing changed
        g.refresh()
    assert not listed, "the rides folder was listed %d times" % len(listed)


# finding 28c, fixed: ride.ack / ride.del of a ride whose CRC is not cached read the whole file
# without yielding (RideStore._verify passed no sleep to file_crc)
def test_cold_ride_ack_checksum_yields(tmp_path):
    from c706.link import store as RS
    d = tmp_path / "c706" / "rides"
    d.mkdir(parents=True)
    rid = "20261228-112000"
    LG.V.make_fit(str(d / (rid + ".fit")), LG.V.UTC, 3600, 30000)
    st = RS.RideStore(str(tmp_path))
    with open(st.path(rid), "rb") as f:
        data = f.read()
    assert len(data) > 8 * RS.BLOCK and st.entry(rid).get("crc") is None

    async def body():
        turns = [0]

        async def other():
            while True:
                turns[0] += 1
                await asyncio.sleep(0)
        t = asyncio.ensure_future(other())
        await asyncio.sleep(0)
        n0 = turns[0]
        await st.ack(rid, RS.crc32(data))
        n = turns[0] - n0
        t.cancel()
        return n
    assert st.synced(rid) is False
    n = asyncio.run(body())
    assert st.synced(rid)
    assert n >= 2, "other tasks ran %d times during the checksum" % n


# ---- 31: the hotspot and route jobs ----------------------------------------------


def _put_head(s, name, n):
    return ("PUT /api/routes?name=%s HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nX-C706-Token: %s\r\n"
            "Content-Length: %d\r\nConnection: close\r\n\r\n"
            % (name, s.port, s.hs.token, n)).encode()


def _answer(sock):
    out = b""
    sock.settimeout(5)
    try:
        while True:
            b = sock.recv(65536)
            if not b:
                break
            out += b
    except socket.timeout:
        pass
    sock.close()
    return int(out.split(b" ", 2)[1]) if out.startswith(b"HTTP/") else None


def _uploading(s, name, done, limit_s=3.0, other_than=None):
    """The hotspot's transfer record once an upload of `name` has taken
    `done` bytes (and is not the record `other_than`); None after limit_s."""
    t0 = time.monotonic()
    while time.monotonic() - t0 < limit_s:
        t = s.run(lambda: s.hs.transfer)
        if t is not None and t is not other_than and t[0] == "up" and t[1] == name \
                and t[2] >= done:
            return t
        time.sleep(0.01)
    return None


@needs_gfx
def test_refused_requests_do_not_restart_the_idle_time(srv):  # noqa: F811
    """Finding 31a, fixed: touch() comes after the Host and token checks."""
    hs = srv.hs
    clk = srv.app.clock
    clk.advance(9 * 60000)
    r, _d = srv.req("GET", "/api/info", token=False)
    assert r.status == 403
    r, _d = srv.req("GET", "/api/info", headers={"Host": "other.example"})
    assert r.status == 403
    clk.advance(61000)
    srv.run(hs.tick)
    assert hs.state == "off", "requests the hotspot refused kept it up"


@needs_gfx
def test_a_download_does_not_fail_an_upload_in_progress(srv):  # noqa: F811
    """Finding 31b, fixed: each request keeps its own transfer record."""
    WH._rides(srv.app.root)
    body = WH.gpx_text("North", 6)
    half = len(body) // 2
    up = socket.create_connection(("127.0.0.1", srv.port), timeout=5)
    up.sendall(_put_head(srv, "north.gpx", len(body)) + body[:half])
    assert _uploading(srv, "north.gpx", half)
    r, data = srv.req("GET", "/api/rides/20261228-100000.fit")
    assert r.status == 200 and len(data) > 1000
    up.sendall(body[half:])
    assert _answer(up) == 201, "the upload did not survive a download beside it"
    j = srv.wait_routes(lambda j: j["importing"] is None and not j["queued"]
                        and (j["routes"] or j["failed"]))
    assert [r["name"] for r in j["routes"]] == ["North"] and j["failed"] == []


@needs_gfx
def test_two_uploads_of_one_name_do_not_share_the_partial_file(srv):  # noqa: F811
    """Finding 31c, fixed: each upload has a partial file of its own and the
    import queue moves the finished file into place at its turn. The test
    waits until both requests are being served, so the two always overlap
    (the server-free check is tests/test_route_upload_parts.py)."""
    a = WH.gpx_text("North", 6)
    b = WH.gpx_text("South", 6, "-0.7100000")
    assert len(a) == len(b)
    half = len(a) // 2
    s1 = socket.create_connection(("127.0.0.1", srv.port), timeout=5)
    s1.sendall(_put_head(srv, "same.gpx", len(a)) + a[:half])
    first = _uploading(srv, "same.gpx", half)
    assert first is not None
    s2 = socket.create_connection(("127.0.0.1", srv.port), timeout=5)
    s2.sendall(_put_head(srv, "same.gpx", len(b)) + b[:half])
    # the second request is being served beside the first (each request
    # has its own transfer record, finding 31b)
    assert _uploading(srv, "same.gpx", half, 10.0, first) is not None
    parts = [f for f in os.listdir(os.path.join(srv.app.root, "c706", "routes"))
             if f.endswith(".part")]
    assert len(parts) == 2, parts
    s1.sendall(a[half:])
    r1 = _answer(s1)
    s2.sendall(b[half:])
    r2 = _answer(s2)
    assert (r1, r2) == (201, 201)
    j = srv.wait_routes(lambda j: j["importing"] is None and not j["queued"]
                        and (j["routes"] or j["failed"]))
    # every upload the device accepted is a route now; none was mixed with the other
    assert j["failed"] == [], (r1, r2, j["failed"])
    # one route of that name: the later upload replaced the earlier one
    assert [r["name"] for r in j["routes"]] == ["South"]
    routes = os.path.join(srv.app.root, "c706", "routes")
    assert open(os.path.join(routes, "same.gpx"), "rb").read() == b
    assert not [f for f in os.listdir(routes) if f.endswith((".part", ".keep"))]


def test_route_job_reports_the_sessions_own_upload(tmp_path):
    """Finding 31d, fixed: after route.commit a session's route.job is that
    upload's conversion (decision 261230-220300-176)."""
    from c706.link.device import AppDevice
    from c706.route import upload
    from c706.route.nav import Nav
    app = LR.App(tmp_path)
    app.ride.state = "running"                # banners, not the popup
    nav = Nav(app)
    app.nav = nav
    dev = AppDevice.__new__(AppDevice)
    dev.app = app
    dev.root = app.root
    rig = LR.Rig(tmp_path, device=dev)
    good = LR.gpx_bytes(tmp_path, "Wi-Fi ride")

    async def body():
        r, _frames = await rig.push(b"<gpx></gpx>", name="Link ride.gpx")
        assert r["ok"]
        assert (await rig.req(op="route.commit"))["ok"]
        # a hotspot upload arrives before the link client's next route.job
        up = upload.begin(app.root, "Wi-Fi ride.gpx", len(good), free=10 ** 9)
        up.write(good)
        name = up.commit()                    # up.path is the finished file after it
        nav.start_import_file(up.path, name)
        while nav.busy():
            await asyncio.sleep(0)
        return await rig.req(op="route.job")
    job = LR.run(body())
    assert nav.failed == {"Link ride.gpx": "no route points in the file"}
    assert job["state"] == "failed" and job["name"] == "Link ride.gpx", job
