# SPDX-License-Identifier: GPL-3.0-or-later
"""Route upload end to end with tools/c706sync.py route-push: into the real
app in the simulator over its TCP link (the route lands in routes/index.json
and the Routes menu, and the app offers "Navigate now"), with a dropped link
resumed against the CPython server, and into the MicroPython unix port's
server (the firmware's engine and converter running on MicroPython)."""

import asyncio
import hashlib
import json
import os
import subprocess
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (os.path.join(ROOT, "tools"), os.path.join(ROOT, "src"), os.path.join(ROOT, "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)

import c706sync  # noqa: E402
from c706.link import engine, tcp  # noqa: E402
from c706.link import frames as F  # noqa: E402
import test_sync_tool as T  # noqa: E402

GPX = os.path.join(ROOT, "tests", "data", "route", "upload.gpx")


def test_route_push_into_the_simulator(tmp_path, capsys):
    """route-push over the simulator's TCP link (BLE-sized frames): the app's
    route manager converts it, index.json and the Routes menu list it, the
    app offers "Navigate now"; route-list, a second push (already there) and
    route-del."""
    T._need_app()
    import sim
    sim.setup_paths()
    from sim import run as simrun
    from sim import synth
    from sim.testing import run_virtual
    from sim.world import Simulator
    port = T.free_port()
    res = {}

    async def body(clock):
        s = Simulator(synth.generate(minutes=2), clock, workdir=str(tmp_path / "wd"), app="main",
                      gnss_fix_delay_s=2.0)
        a = simrun.build_parser().parse_args(["--link-port", str(port)])
        link = await simrun.start_link(s, a, 0)
        s.start()
        await asyncio.sleep(12.0)
        app = s.hal.app
        assert app is not None and s.app_error is None
        hp = "127.0.0.1:%d" % port
        seen = res["seen"] = []
        real = app.nav.announce

        def announce(rid):
            real(rid)
            p = app.popup
            seen.append((type(p).__name__, getattr(p, "title", None), getattr(p, "text", None),
                         len(app.stack)))
            res["pop"] = p
        app.nav.announce = announce

        def client():
            res["push"] = c706sync.main(["route-push", "--tcp", hp, "--frame", "182", GPX])
            res["list"] = c706sync.main(["route-list", "--tcp", hp])
            res["again"] = c706sync.main(["route-push", "--tcp", hp, GPX, "--name", "Copy.gpx"])
        await T.in_thread(client, 120)
        res["root"] = app.root
        from c706.route import store
        from c706.ui.route_menu import routes_menu
        idx = store.load_index(app.root)
        res["idx"] = idx
        m = routes_menu(app)
        m.build()
        res["menu"] = [it.label for it in m.items]
        pop = res.get("pop")
        if pop is not None:
            pop.ok()                                 # "Navigate now" (timed out by now)
        res["active"] = app.nav.active.id if app.nav.active is not None else None
        d = os.path.join(app.root, "c706", "routes")
        res["files"] = sorted(os.listdir(d))
        res["src"] = open(os.path.join(d, "upload.gpx"), "rb").read()
        rid = idx["routes"][0]["id"] if idx["routes"] else "none"
        res["del"] = await T.in_thread(lambda: c706sync.main(["route-del", "--tcp", hp, rid]))
        res["after"] = store.load_index(app.root)["routes"]
        link.close()
        await s.shutdown()
    run_virtual(body)
    assert res["push"] == 0 and res["list"] == 0 and res["again"] == 0 and res["del"] == 0
    (e,) = res["idx"]["routes"]
    assert e["id"] == "upload" and e["name"] == "Upload test loop" and e["src"] == "upload.gpx"
    assert 3900 < e["distance"] < 4200 and e["climbs"] >= 1
    data = open(GPX, "rb").read()
    assert e["src_sha256"] == hashlib.sha256(data).hexdigest()
    assert res["src"] == data
    assert res["files"] == [".upload", "index.json", "upload.c7r", "upload.gpx"]
    assert "Upload test loop" in res["menu"]
    assert res["seen"] == [("Confirm", "Route loaded", "Upload test loop", 0)]
    assert res["active"] == "upload"
    assert res["after"] == []
    out = capsys.readouterr().out
    assert "converted, route upload" in out and "already on the device as upload" in out
    assert "Upload test loop" in out and "deleted upload" in out


def test_route_push_resumes_after_dropped_links(tmp_path, monkeypatch):
    """The link drops twice mid-upload: route.put again resumes from what the
    device kept (the offsets grow), and the file converts."""
    data = open(GPX, "rb").read()
    drops = {"n": 0, "chunks": 0}
    orig = engine.Session._on_bulk

    async def on_bulk(self, frame):
        drops["chunks"] += 1
        if drops["chunks"] in (20, 50) and drops["n"] < 2:
            drops["n"] += 1
            self.t.w.close()                    # the link drops mid-upload
            return
        return await orig(self, frame)
    monkeypatch.setattr(engine.Session, "_on_bulk", on_bulk)
    puts = []
    real_request = c706sync.LinkClient.request

    def request(self, op, **args):
        r = real_request(self, op, **args)
        if op == "route.put":
            puts.append(r.get("offset"))
        return r
    monkeypatch.setattr(c706sync.LinkClient, "request", request)
    logs = []

    def client(port):
        cli = c706sync.LinkClient("127.0.0.1", port, frame=160)
        cli.connect()
        return c706sync.push_route(cli, GPX, log=logs.append)
    rid, eng = T._serve(tmp_path / "dev", client)
    assert rid == "upload" and drops["n"] == 2
    assert puts[0] == 0 and puts[1] > 0 and puts[2] > puts[1]
    d = tmp_path / "dev" / "c706" / "routes"
    assert (d / "upload.gpx").read_bytes() == data
    assert any("resuming" in m for m in logs)


def test_route_push_to_the_unix_port_server(tmp_path):
    """The firmware's engine, upload and converter on MicroPython: a GPX of
    about 1 MB pushed with 182-byte frames (BLE-sized), converted, listed.
    Also the figure for docs/design/link-protocol.md ("Measured")."""
    if not (os.path.isfile(T.MP) and os.access(T.MP, os.X_OK)):
        pytest.skip("no MicroPython unix port at %s" % T.MP)
    import test_route_helpers as H
    pts = H.walk([(90, 20000), ("arc", 90, -90, 300), (0, 20000), ("arc", 0, 60, 300),
                  (60, 20000), ("arc", 60, 180, 500), (240, 39000)], spacing=8.0)
    d = H.cumdist(pts)
    f = H.profile_fn([(5000, 0.0), (3000, 5.0), (2000, -4.0), (100000, 0.0)])
    big = str(tmp_path / "Century.gpx")
    H.write_gpx(big, pts, [f(x) for x in d], name="Century")
    size = os.path.getsize(big)
    assert 0.8e6 < size < 1.3e6
    root = tmp_path / "dev"
    root.mkdir()
    port = T.free_port()
    p = subprocess.Popen([T.MP, "-X", "heapsize=8m", os.path.join(ROOT, "tools", "c706sync_mpserve.py"),
                          str(root), str(port), "300"],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        line = p.stdout.readline()
        assert line.startswith("serving"), line
        cli = c706sync.LinkClient("127.0.0.1", port, frame=182, timeout=60)
        cli.connect()
        logs = []
        t0 = time.monotonic()
        rid = c706sync.push_route(cli, big, wait=False, log=logs.append)
        t_send = time.monotonic() - t0
        j = cli.wait_job(300)
        t_all = time.monotonic() - t0
        assert rid is None and j["state"] == "done" and j["route"] == "century", j
        rows = cli.routes()
        assert [r["id"] for r in rows] == ["century"] and 99000 < rows[0]["dist"] < 101500
        cli.close()
    finally:
        p.kill()
        p.wait(5)
    sys.stderr.write("unix port: %d bytes in %.2f s (%.0f kB/s, frame 182), converted after "
                     "%.2f s\n" % (size, t_send, size / t_send / 1000, t_all))
    idx = json.load(open(root / "c706" / "routes" / "index.json"))
    assert idx["routes"][0]["src"] == "Century.gpx"
