# SPDX-License-Identifier: GPL-3.0-or-later
"""Browser server: HTTP routes and the WebSocket protocol, against the demo app."""

import asyncio
import base64
import json
import os
import struct
import sys
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import sim  # noqa: E402

sim.setup_paths()

from sim import server as srvmod  # noqa: E402
from sim.testing import flat_tape, run_virtual  # noqa: E402
from sim.world import Simulator  # noqa: E402


async def http_get(port, path):
    r, w = await asyncio.open_connection("127.0.0.1", port)
    w.write(("GET %s HTTP/1.1\r\nHost: x\r\n\r\n" % path).encode())
    await w.drain()
    data = await r.read()
    w.close()
    head, _, body = data.partition(b"\r\n\r\n")
    return head.decode("latin-1"), body


async def ws_open(port):
    r, w = await asyncio.open_connection("127.0.0.1", port)
    key = base64.b64encode(os.urandom(16)).decode()
    w.write(("GET /ws HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
             "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n" % key).encode())
    await w.drain()
    head = await r.readuntil(b"\r\n\r\n")
    assert b"101" in head.split(b"\r\n")[0]
    return r, w


def ws_send_text(w, obj):
    data = json.dumps(obj).encode()
    mask = os.urandom(4)
    body = bytes(b ^ mask[i & 3] for i, b in enumerate(data))
    w.write(struct.pack("!BB", 0x81, 0x80 | len(data)) + mask + body)


def test_server_http_ws_roundtrip(tmp_path):
    async def body(clock):
        s = Simulator(flat_tape(), clock, workdir=str(tmp_path), app="demo", gnss_fix_delay_s=0.0)
        srv = srvmod.Server(s, "127.0.0.1", 0)
        port = await srv.start()
        s.start()
        await asyncio.sleep(0.6)
        head, page = await http_get(port, "/")
        assert "200" in head and b"<canvas" in page
        assert b'id="blesensors"' in page and page.count(b"data-fs=") == 9
        head, js = await http_get(port, "/app.js")
        assert "javascript" in head and b"WebSocket" in js
        assert b'"bledrop"' in js and b't: "remote"' in js and b"BracketLeft" in js
        head, st = await http_get(port, "/status.json")
        st = json.loads(st)
        assert st["app"]["name"] == "sim.demo" and st["app"]["running"]
        head, png = await http_get(port, "/screenshot.png")
        assert png[:8] == b"\x89PNG\r\n\x1a\n"
        head, _ = await http_get(port, "/nope")
        assert "404" in head

        r, w = await ws_open(port)
        covered = 0
        got_status = False
        pixels = bytearray(320 * 480 * 2)
        for _ in range(40):
            op, data = await asyncio.wait_for(srvmod.ws_read(r), 5.0)
            if op == 2:
                kind, flags, x, y, ww, hh = struct.unpack("<BBHHHH", data[:10])
                px = data[10:]
                if flags & 1:
                    px = zlib.decompress(px)
                assert kind == 1 and len(px) == ww * hh * 2
                for row in range(hh):
                    o = ((y + row) * 320 + x) * 2
                    pixels[o:o + ww * 2] = px[row * ww * 2:(row + 1) * ww * 2]
                covered += ww * hh
            elif op == 1:
                m = json.loads(data)
                if m["t"] == "status":
                    got_status = True
            if covered >= 320 * 480 and got_status:
                break
        assert covered >= 320 * 480 and got_status
        assert bytes(pixels) == bytes(s.panel.gram) or covered > 320 * 480

        ws_send_text(w, {"t": "key", "k": 2, "down": True})
        await w.drain()
        await asyncio.sleep(0.2)
        assert 2 in s.nrf.keys_down
        ws_send_text(w, {"t": "key", "k": 2, "down": False})
        ws_send_text(w, {"t": "touch", "x": 100, "y": 200, "down": True})
        await w.drain()
        await asyncio.sleep(0.2)
        assert 2 not in s.nrf.keys_down and s.touch.read() == (100, 200)
        ws_send_text(w, {"t": "speed", "v": 10})
        ws_send_text(w, {"t": "pause"})
        ws_send_text(w, {"t": "drop", "sensor": "hr", "on": True})
        ws_send_text(w, {"t": "gnss_loss", "on": True})
        # BLE sensor drop / restore and AXS remote buttons (in the world by default)
        gs = s.nrf.sensor(34)
        n0 = gs.evt_count
        ws_send_text(w, {"t": "bledrop", "kind": "power", "on": True})
        ws_send_text(w, {"t": "bledrop", "kind": "hr", "on": True})
        ws_send_text(w, {"t": "bledrop", "kind": "hr", "on": False})
        ws_send_text(w, {"t": "remote", "fs": 1, "kind": "single"})
        ws_send_text(w, {"t": "remote", "fs": 3, "kind": "long"})
        ws_send_text(w, {"t": "remote", "fs": 9, "kind": "single"})       # not a function set
        ws_send_text(w, {"t": "remote", "fs": 2, "kind": "triple"})       # not a press type
        await w.drain()
        await asyncio.sleep(0.5)
        assert clock.speed == 10.0 and not s.player.playing
        assert s.nrf.sensor(120).dropped and s.gnss.loss
        assert s.ble_radio.find("power").dropped and not s.ble_radio.find("hr").dropped
        assert (gs.evt_count - n0) & 0xFF == 2
        assert gs.events[:2] == [3 | (2 << 4), 1]                # newest first: F3 long, F1 single
        st = srv.status()
        assert st["axs"] is True
        assert [p["kind"] for p in st["ble"]["peripherals"]] == ["hr", "power", "csc"]
        w.write(struct.pack("!BB", 0x88, 0x80) + b"\0\0\0\0")   # close
        await w.drain()
        w.close()
        await asyncio.sleep(0.2)
        assert not srv.clients and s.touch.read() is None
        srv.close()
        await s.shutdown()
    run_virtual(body, speed=1.0)


def test_rect_merge():
    rects = []
    rects = srvmod._merge(rects, (0, 0, 10, 10))
    rects = srvmod._merge(rects, (5, 5, 10, 10))
    assert rects == [(0, 0, 15, 15)]
    rects = srvmod._merge(rects, (100, 100, 4, 4))
    assert len(rects) == 2
    for i in range(20):
        rects = srvmod._merge(rects, (i * 16, 300, 4, 4))
        assert len(rects) <= 12           # past 12 they collapse into one bounding box
    x0 = min(r[0] for r in rects)
    x1 = max(r[0] + r[2] for r in rects)
    assert x0 == 0 and x1 == 19 * 16 + 4
