# SPDX-License-Identifier: GPL-3.0-or-later
"""The whole hotspot under the MicroPython unix port: the real App (built-in
gfx), a loopback stand-in for hal.net, the hotspot started from its screen,
and a client on the same asyncio loop doing what Safari does (session, an
uploaded GPX converted by the route import, a ride recorded by the app
listed, downloaded and deleted, the info page). The hotspot screen renders
to the same pixels as under CPython, and its frames between status updates
allocate nothing on the MicroPython heap. Skipped until tools/mpunix.sh has
built build/mpunix/micropython."""

import json
import os
import subprocess
import sys

import pytest

import test_ui_helpers as H

ROOT = H.ROOT
SRC = os.path.join(ROOT, "src")
MPY = os.environ.get("C706_MPUNIX", os.path.join(ROOT, "build", "mpunix", "micropython"))

SCRIPT = r'''
import sys
sys.path.insert(0, sys.argv[1])
ROOTDIR = sys.argv[2]
PORT = int(sys.argv[3])
import asyncio
import gc
import json
import math
import gfx
from c706 import compat
from c706 import input as I
from c706.app import App
from c706.diag import evlog          # imported at boot by c706.main, as on the device

MPY = sys.implementation.name == "micropython"


class Disp:
    def __init__(self):
        self.surface = gfx.Surface(320, 480)
    def flush(self, x, y, w, h):
        pass
    def backlight(self, level):
        pass


class Net:
    http_host = "127.0.0.1"
    http_port = PORT
    dns_port = None
    ip = "127.0.0.1"
    active = False
    def mac(self):
        return b"\x02\xc7\x06\x00\x1a\x2b"
    def ap_start(self, ssid, pw):
        self.active = True
        return self.ip
    def ap_stop(self):
        self.active = False
    def ap_clients(self):
        return 1 if self.active else 0


class Hal:
    board = "test"
    def __init__(self):
        self.display = Disp()
        self.touch = None
        self.clock = compat.ManualClock(1767261600, 1000)
        self.storage_root = ROOTDIR
        self.nrf_uart = None
        self.gnss_uart = None
        self.net = Net()
    def power_off_ready(self):
        pass


def gpx(path):
    """A 4 km route written straight to a file (the client streams it)."""
    f = open(path, "w")
    f.write('<?xml version="1.0"?><gpx><trk><name>Mpy loop</name><trkseg>\n')
    for i in range(401):
        lat = 526000000 + int(i * 10 / 0.0111319491)
        f.write('<trkpt lat="%d.%07d" lon="-0.7000000"><ele>%.1f</ele></trkpt>\n' % (
            lat // 10000000, lat % 10000000, 100.0 + i * 0.05))
    f.write("</trkseg></trk></gpx>\n")
    f.close()
    return path


async def request(method, path, body=b"", token=None, src=None):
    r, w = await asyncio.open_connection("127.0.0.1", PORT)
    n = len(body)
    if src is not None:
        import os
        n = os.stat(src)[6]
    h = "%s %s HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\nContent-Length: %d\r\n" % (
        method, path, n)
    if token:
        h += "X-C706-Token: %s\r\n" % token
    w.write(h.encode() + b"\r\n" + body)
    await w.drain()
    if src is not None:
        f = open(src, "rb")
        while True:
            b = f.read(2048)
            if not b:
                break
            w.write(b)
            await w.drain()
        f.close()
    data = b""
    while True:
        b = await r.read(4096)
        if not b:
            break
        data += b
    w.close()
    i = data.find(b"\r\n\r\n")
    return int(data[9:12]), data[i + 4:]


async def main():
    hal = Hal()
    app = App(hal)
    tel = app.tel
    # a short ride, saved by the app's recorder
    app.ride.start()
    for t in range(40):
        tel.put("power", 200)
        tel.put("hr", 130)
        tel.put("speed", 8.0)
        tel.put("lat", 51.5 + t * 0.00007)
        tel.put("lon", -0.12)
        hal.clock.advance(1000)
        app.ride.tick()
    app.finish_ride(True)
    app.frame()
    rid = app.recorder.last_path.rsplit("/", 1)[-1][:-4]
    from c706.wifi.screen import HotspotScreen
    app.close_menus()
    app.push(HotspotScreen(app))
    await asyncio.sleep(0.05)
    hs = app.hotspot
    assert hs.state == "on", hs.error
    res = {"url": hs.url}
    st, b = await request("GET", "/api/session")
    tok = json.loads(b)["token"]
    res["session"] = st
    st, b = await request("PUT", "/api/routes?name=Mpy%20loop.gpx", b"", tok,
                          gpx(ROOTDIR + "/upload.gpx"))
    res["put"] = (st, json.loads(b))
    for _ in range(400):
        st, b = await request("GET", "/api/routes", b"", tok)
        j = json.loads(b)
        if j["routes"] and j["importing"] is None:
            break
        await asyncio.sleep(0.01)
    res["routes"] = [(r["name"], r["distance"]) for r in j["routes"]]
    st, b = await request("GET", "/api/rides", b"", tok)
    res["rides"] = [r["id"] for r in json.loads(b)["rides"]]
    st, b = await request("GET", "/api/rides/%s.fit" % rid, b"", tok)
    f = open(app.recorder.last_path, "rb")
    res["fit_same"] = (st, b == f.read())
    f.close()
    res["del"] = [(await request("DELETE", "/api/rides/" + rid, b"", tok))[0],
                  (await request("DELETE", "/api/rides/%s?force=1" % rid, b"", tok))[0]]
    st, b = await request("GET", "/api/info", b"", tok)
    res["info"] = (st, json.loads(b)["hotspot"]["ssid"])
    st, b = await request("GET", "/hotspot-detect.html")
    res["probe"] = (st, b"Success" in b)
    # the screen with fixed credentials: same pixels as CPython, no allocation between updates
    hs.password = "abcd-efgh-jkmn"
    hs.url = "http://192.168.4.1/"
    hs.activity = "Received Mpy loop.gpx"
    hs._last = hal.clock.ticks_ms()
    scr = app.top()
    scr._qr = None
    scr.full = True
    app.frame()
    worst = 0
    for k in range(20):
        hal.clock.advance(100)
        gc.collect()
        if MPY:
            gc.disable()
            a0 = gc.mem_alloc()
        scr._t = hal.clock.ticks_ms()         # between the 500 ms status checks
        app.poll_now = False
        scr.render(hal.display.surface, app.dirty)
        if MPY:
            d = gc.mem_alloc() - a0
            gc.enable()
            if d > worst:
                worst = d
    res["between_alloc"] = worst
    buf = hal.display.surface.buffer()
    h = 0
    for i in range(0, len(buf), 7):
        h = (h * 31 + buf[i]) & 0xFFFFFFF
    res["hash"] = h
    app.handle((I.EV_KEY, I.KEY_A, I.CLICK))
    res["after"] = (hs.state, hal.net.active)
    print("RESULT " + json.dumps(res))

asyncio.run(main())
'''


def run(exe, script, out, port):
    env = dict(os.environ)
    env["PYTHONPATH"] = os.path.join(ROOT, "sim", "hostmods")
    # 8 MB like the device's heap (PSRAM), as the other MicroPython gate tests: with
    # radar, sounds, the event log and the map notices merged, the unix port's
    # default 2 MB no longer holds the whole app plus the modules compiled from source
    r = subprocess.run([exe, "-X", "heapsize=8m", script, SRC, out, str(port)], capture_output=True, text=True,
                       timeout=180, env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    for line in r.stdout.splitlines():
        if line.startswith("RESULT "):
            return json.loads(line[7:])
    raise AssertionError("no result: " + r.stdout + r.stderr)


def free_port():
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@pytest.mark.skipif(not os.path.exists(MPY), reason="build/mpunix/micropython not built")
@pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built")
def test_hotspot_under_micropython(tmp_path):
    r = subprocess.run([MPY, "-c", "import gfx"], capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        pytest.skip("build/mpunix/micropython was built without the gfx module")
    script = tmp_path / "wifi.py"
    script.write_text(SCRIPT)
    (tmp_path / "mp").mkdir()
    (tmp_path / "cp").mkdir()
    mp = run(MPY, str(script), str(tmp_path / "mp"), free_port())
    cp = run(sys.executable, str(script), str(tmp_path / "cp"), free_port())
    print("micropython:", mp)
    for res in (mp, cp):
        assert res["session"] == 200 and res["put"] == [201, {"name": "Mpy loop.gpx",
                                                               "import": True}]
        assert len(res["routes"]) == 1 and res["routes"][0][0] == "Mpy loop"
        assert 3900 <= res["routes"][0][1] <= 4100
        assert len(res["rides"]) == 1 and res["fit_same"] == [200, True]
        assert res["del"] == [409, 200]
        assert res["info"] == [200, "C706-1A2B"] and res["probe"] == [200, True]
        assert res["after"] == ["off", False]
    assert mp["between_alloc"] == 0, mp
    assert mp["hash"] == cp["hash"]
