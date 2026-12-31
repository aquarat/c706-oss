# SPDX-License-Identifier: GPL-3.0-or-later
"""Browser front end for the simulator: asyncio HTTP + WebSocket, stdlib only.

  GET /                 the page (sim/web/index.html, app.js, style.css)
  GET /screenshot.png   the panel as PNG (what the screen shows; ?dim=1 applies the backlight)
  GET /status.json      simulator status
  GET /ws               WebSocket

WebSocket, server -> browser
  binary: screen rectangles, 10-byte header then pixels:
          u8 1, u8 flags (bit 0: zlib-deflated), u16 x, y, w, h (LE),
          then w*h RGB565 little-endian pixels (deflated when flagged)
  text:   {"t": "status", ...} twice a second, {"t": "log", "lines": [...]}
WebSocket, browser -> server (JSON text)
  {"t":"key","k":0..4,"down":true|false}        keys A..E
  {"t":"touch","x":..,"y":..,"down":true|false}  mouse = touch
  {"t":"play"} {"t":"pause"} {"t":"speed","v":N} {"t":"seek","pos":s}
  {"t":"drop","sensor":"hr|power|speed|radar","on":bool}
  {"t":"bledrop","kind":"hr|power|csc|all","on":bool}   emulated BLE sensor away / back
  {"t":"remote","fs":1..8,"kind":"single|double|long"}  AXS button (NrfEmu.remote_press)
  {"t":"phone","cmd":"next|prev|toggle|away|back|pair|forget"}  emulated iPhone (sim/phone_emu.py)
  {"t":"gnss_loss","on":bool} {"t":"battery","pct":N}
  {"t":"gnss_condition","kind":"clear|urban|tunnel|cold"}  GnssEmu.set_condition (cold: restart)
  {"t":"reset"} {"t":"hwreset"} {"t":"poweroff"} {"t":"poweron"} {"t":"full"}

Screen updates are taken from the panel memory (after the app's flush), merged
per client and sent at most 30 times a second; a slow client gets fewer,
larger updates rather than a growing backlog.
"""

import asyncio
import base64
import hashlib
import json
import os
import struct
import zlib

from sim import ant_pages, hal_sim, png

WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}
MAX_FPS = 30.0
SENSOR_TYPES = {"hr": (ant_pages.T_HR,), "power": (ant_pages.T_POWER,),
                "speed": (ant_pages.T_SPDCAD, ant_pages.T_SPD, ant_pages.T_CAD),
                "radar": (ant_pages.T_RADAR,)}


def _merge(rects, r):
    x, y, w, h = r
    out = []
    for q in rects:
        qx, qy, qw, qh = q
        if qx <= x + w and x <= qx + qw and qy <= y + h and y <= qy + qh:
            nx = min(x, qx)
            ny = min(y, qy)
            x2 = max(x + w, qx + qw)
            y2 = max(y + h, qy + qh)
            x, y, w, h = nx, ny, x2 - nx, y2 - ny
        else:
            out.append(q)
    out.append((x, y, w, h))
    if len(out) > 12:
        x0 = min(q[0] for q in out)
        y0 = min(q[1] for q in out)
        x1 = max(q[0] + q[2] for q in out)
        y1 = max(q[1] + q[3] for q in out)
        out = [(x0, y0, x1 - x0, y1 - y0)]
    return out


def ws_frame(op, data):
    n = len(data)
    if n < 126:
        head = struct.pack("!BB", 0x80 | op, n)
    elif n < 65536:
        head = struct.pack("!BBH", 0x80 | op, 126, n)
    else:
        head = struct.pack("!BBQ", 0x80 | op, 127, n)
    return head + data


async def ws_read(reader, limit=1 << 20):
    """One message: (opcode, payload bytes). Handles fragmentation and masking."""
    buf = b""
    first_op = None
    while True:
        h = await reader.readexactly(2)
        fin = h[0] & 0x80
        op = h[0] & 0x0F
        n = h[1] & 0x7F
        if n == 126:
            n = struct.unpack("!H", await reader.readexactly(2))[0]
        elif n == 127:
            n = struct.unpack("!Q", await reader.readexactly(8))[0]
        if n > limit:
            raise ValueError("message too large")
        mask = await reader.readexactly(4) if h[1] & 0x80 else None
        data = await reader.readexactly(n)
        if mask:
            data = bytes(b ^ mask[i & 3] for i, b in enumerate(data))
        if op >= 8:                 # control frames are never fragmented
            return op, data
        if first_op is None:
            first_op = op
        buf += data
        if fin:
            return first_op, buf


def rect_message(gram, x, y, w, h):
    stride = hal_sim.W * 2
    if x == 0 and w == hal_sim.W:
        px = bytes(gram[y * stride:(y + h) * stride])
    else:
        parts = []
        for yy in range(y, y + h):
            o = yy * stride + x * 2
            parts.append(gram[o:o + w * 2])
        px = b"".join(parts)
    flags = 0
    if len(px) > 2048:
        z = zlib.compress(px, 1)
        if len(z) < len(px):
            px = z
            flags = 1
    return struct.pack("<BBHHHH", 1, flags, x, y, w, h) + px


class WsClient:
    def __init__(self, server, reader, writer):
        self.server = server
        self.reader = reader
        self.writer = writer
        self.rects = [(0, 0, hal_sim.W, hal_sim.H)]
        self.event = asyncio.Event()
        self.event.set()
        self.status_due = True
        self.closed = False
        self.bytes_sent = 0

    def dirty(self, x, y, w, h):
        if w > 0 and h > 0:
            self.rects = _merge(self.rects, (x, y, w, h))
        else:
            self.status_due = True
        self.event.set()

    async def send(self, op, data):
        self.writer.write(ws_frame(op, data))
        self.bytes_sent += len(data)
        await self.writer.drain()

    async def sender(self):
        sim = self.server.sim
        while not self.closed:
            await self.event.wait()
            self.event.clear()
            rects, self.rects = self.rects, []
            for r in rects:
                await self.send(2, rect_message(sim.panel.gram, *r))
            if self.status_due:
                self.status_due = False
                await self.send(1, json.dumps(self.server.status()).encode())
            await asyncio.sleep(sim.clock.real_to_virtual(1.0 / MAX_FPS))

    async def ticker(self):
        sim = self.server.sim
        seen = max(0, sim.log_seq - 50)
        while not self.closed:
            if sim.log_seq != seen:
                n = min(50, sim.log_seq - seen, len(sim.logs))
                seen = sim.log_seq
                await self.send(1, json.dumps({"t": "log", "lines": sim.logs[-n:]}).encode())
            self.status_due = True
            self.event.set()
            await asyncio.sleep(sim.clock.real_to_virtual(0.5))

    async def receiver(self):
        while True:
            op, data = await ws_read(self.reader)
            if op == 8:
                return
            if op == 9:
                await self.send(10, data)
                continue
            if op != 1:
                continue
            try:
                msg = json.loads(data.decode("utf-8"))
            except ValueError:
                continue
            self.server.handle(msg, self)


class Server:
    def __init__(self, sim, host="127.0.0.1", port=8000):
        self.sim = sim
        self.host = host
        self.port = port
        self.clients = set()
        self._srv = None
        sim.panel.listeners.append(self._dirty)

    def _dirty(self, x, y, w, h):
        for c in self.clients:
            c.dirty(x, y, w, h)

    async def start(self):
        self._srv = await asyncio.start_server(self._conn, self.host, self.port)
        socks = self._srv.sockets or []
        if socks:
            self.port = socks[0].getsockname()[1]
        return self.port

    def close(self):
        if self._srv:
            self._srv.close()

    def status(self):
        st = self.sim.status()
        st["t"] = "status"
        st["clients"] = len(self.clients)
        return st

    # ---- control messages -------------------------------------------------

    def handle(self, msg, client=None):
        sim = self.sim
        t = msg.get("t")
        if t == "key":
            k = int(msg.get("k", -1))
            if 0 <= k <= 4:
                if msg.get("down"):
                    sim.nrf.key_down(k, real_time=True)
                else:
                    sim.nrf.key_up(k)
        elif t == "touch":
            if msg.get("down"):
                sim.touch.press(msg.get("x", 0), msg.get("y", 0))
            else:
                sim.touch.release()
        elif t == "play":
            sim.player.play()
        elif t == "pause":
            sim.player.pause()
        elif t == "speed":
            v = float(msg.get("v", 1))
            if 0.1 <= v <= 1000:
                sim.clock.set_speed(v)
        elif t == "seek":
            sim.player.seek(float(msg.get("pos", 0)))
        elif t == "drop":
            types = SENSOR_TYPES.get(msg.get("sensor"), ())
            for s in sim.nrf.sensors:
                if s.devtype in types:
                    s.dropped = bool(msg.get("on"))
        elif t == "bledrop":
            kind = msg.get("kind")
            if isinstance(kind, str):
                sim.ble_drop(kind, bool(msg.get("on")))
        elif t == "remote":
            try:
                fs = int(msg.get("fs", 0))
            except (TypeError, ValueError):
                fs = 0
            if 1 <= fs <= 8:
                sim.remote_press(fs, msg.get("kind") or "single")
        elif t == "phone":
            cmd = msg.get("cmd")
            if isinstance(cmd, str):
                from sim import phone_emu
                phone_emu.command(sim, cmd)
        elif t == "gnss_loss":
            sim.gnss.loss = bool(msg.get("on"))
        elif t == "gnss_condition":
            kind = msg.get("kind")
            if isinstance(kind, str):
                sim.gnss_condition(kind)
        elif t == "battery":
            sim.nrf.battery_pct = max(0.0, min(100.0, float(msg.get("pct", 50))))
        elif t == "reset":
            sim._spawn(sim.restart_app("restart from the browser"))
        elif t == "hwreset":
            sim.nrf.ant_reset()
            sim._spawn(sim.restart_app("hardware reset from the browser"))
        elif t == "poweroff":
            sim.power_button_off()
        elif t == "poweron":
            if not sim.nrf.esp_on:
                sim._esp_power_on()
        elif t == "full" and client is not None:
            client.dirty(0, 0, hal_sim.W, hal_sim.H)
        if client is not None:
            client.status_due = True
            client.event.set()

    # ---- HTTP -------------------------------------------------------------

    async def _conn(self, reader, writer):
        try:
            head = await reader.readuntil(b"\r\n\r\n")
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError):
            writer.close()
            return
        lines = head.decode("latin-1").split("\r\n")
        try:
            method, target, _ver = lines[0].split(" ", 2)
        except ValueError:
            writer.close()
            return
        headers = {}
        for ln in lines[1:]:
            if ":" in ln:
                k, v = ln.split(":", 1)
                headers[k.strip().lower()] = v.strip()
        path, _, query = target.partition("?")
        try:
            if path == "/ws" and headers.get("upgrade", "").lower() == "websocket":
                await self._websocket(reader, writer, headers)
                return
            if method != "GET":
                await self._reply(writer, 405, "text/plain", b"method not allowed")
            elif path in STATIC:
                name, ctype = STATIC[path]
                with open(os.path.join(WEB_DIR, name), "rb") as f:
                    await self._reply(writer, 200, ctype, f.read())
            elif path == "/screenshot.png":
                scale = 1.0
                if "dim=1" in query:
                    scale = max(0.05, self.sim.panel.level / 1023.0)
                body = png.encode(self.sim.panel.gram, hal_sim.W, hal_sim.H, scale)
                await self._reply(writer, 200, "image/png", body,
                                  extra="Content-Disposition: inline; filename=\"c706-sim.png\"\r\n")
            elif path == "/status.json":
                await self._reply(writer, 200, "application/json",
                                  json.dumps(self.status()).encode())
            else:
                await self._reply(writer, 404, "text/plain", b"not found")
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            if not writer.is_closing():
                writer.close()

    async def _reply(self, writer, code, ctype, body, extra=""):
        reason = {200: "OK", 404: "Not Found", 405: "Method Not Allowed", 400: "Bad Request"}.get(code, "")
        writer.write(("HTTP/1.1 %d %s\r\nContent-Type: %s\r\nContent-Length: %d\r\n"
                      "Cache-Control: no-store\r\n%sConnection: close\r\n\r\n"
                      % (code, reason, ctype, len(body), extra)).encode("latin-1") + body)
        await writer.drain()

    async def _websocket(self, reader, writer, headers):
        key = headers.get("sec-websocket-key")
        if not key:
            await self._reply(writer, 400, "text/plain", b"missing key")
            return
        accept = base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()
        writer.write(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
                      "Connection: Upgrade\r\nSec-WebSocket-Accept: %s\r\n\r\n" % accept).encode())
        await writer.drain()
        c = WsClient(self, reader, writer)
        self.clients.add(c)
        tasks = [asyncio.ensure_future(c.sender()), asyncio.ensure_future(c.ticker())]
        try:
            await c.receiver()
        except (asyncio.IncompleteReadError, ConnectionError, ValueError):
            pass
        finally:
            c.closed = True
            self.clients.discard(c)
            for t in tasks:
                t.cancel()
            # let go of any key still held by this client
            for k in list(self.sim.nrf.keys_down):
                self.sim.nrf.key_up(k)
            self.sim.touch.release()
