# SPDX-License-Identifier: GPL-3.0-or-later
"""The hotspot's parts under the MicroPython unix port (32-bit floats, its
asyncio and sockets): the QR encoder against the reference matrices, the
DNS answers, the HTTP server over a real loopback socket (keep-alive, a
streamed upload into c706.route.upload, a streamed file download), and the
uploaded GPX converted by the route import. Run by tests/test_build_mpunix.py;
plain functions, no pytest (CPython collects it too)."""

import asyncio
import json
import os

from c706 import compat
from c706.route import store, upload
from c706.ui import qr
from c706.wifi import dns, http

WORK = "build/mpy-wifi"
REF = "tests/fixtures/qr/reference.json"


def _unhex(s):
    return bytes(int(s[i:i + 2], 16) for i in range(0, len(s), 2))


def _clean(d):
    for n in compat.listdir(d):
        p = d + "/" + n
        if compat.isdir(p):
            _clean(p)
            os.rmdir(p)
        else:
            os.remove(p)


def test_qr_reference():
    with open(REF) as f:
        cases = json.load(f)["cases"]
    for c in cases:
        q = qr.encode(_unhex(c["data"]), c["ecl"], c["version"], c["mask"])
        for y in range(q.size):
            row = "".join("1" if q.dark(x, y) else "0" for x in range(q.size))
            assert row == c["rows"][y], (c["version"], c["ecl"], y)
    q = qr.encode(qr.wifi_text("C706-1A2B", "abcd-efgh-jkmn"))
    assert q.version == 3


def _query(name, qtype=1):
    q = b"\x12\x34\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00"
    for part in name.split("."):
        q += bytes([len(part)]) + part.encode()
    return q + b"\x00\x00" + bytes([qtype]) + b"\x00\x01"


def test_dns():
    ip = dns.ip_bytes("192.168.4.1")
    r = dns.answer(_query("captive.apple.com"), ip)
    assert r[7] == 1 and r[-4:] == ip and r[3] & 15 == 0
    r = dns.answer(_query("example.org"), ip)
    assert r[3] & 15 == 3 and r[7] == 0


def _gpx():
    out = ['<?xml version="1.0"?><gpx><trk><name>Mpy</name><trkseg>']
    for i in range(301):
        lat = 526000000 + int(i * 10 / 0.0111319491)
        out.append('<trkpt lat="%d.%07d" lon="-0.7000000"><ele>%.1f</ele></trkpt>' % (
            lat // 10000000, lat % 10000000, 100.0 + i * 0.05))
    out.append("</trkseg></trk></gpx>")
    return "\n".join(out).encode()


async def _handler(req, resp):
    if req.method == "PUT":
        up = upload.begin(WORK, req.query.get("name"), req.length, 10 ** 9)
        try:
            while req.remaining:
                up.write(await req.read(1000))
            name = up.commit()
        except BaseException:
            up.abort()
            raise
        # what the import queue does at its turn: move the finished file into
        # place and convert it (finding 31c: one partial file per upload)
        ok, _rid = store.import_file(WORK, up.path, name)
        assert ok, _rid
        await resp.json({"name": name}, 201)
        return
    if req.path == "/file":
        await resp.file(store.routes_dir(WORK) + "/mpy.gpx", "application/gpx+xml", "mpy.gpx")
        return
    if req.path == "/boom":
        raise ValueError("boom")
    await resp.send(200, "hello " + req.query.get("who", "?"))


async def _read_response(r):
    head = b""
    while not head.endswith(b"\r\n\r\n"):
        b = await r.read(1)
        if not b:
            break
        head += b
    n = 0
    for ln in head.split(b"\r\n"):
        if ln.lower().startswith(b"content-length:"):
            n = int(ln.split(b":")[1])
    body = b""
    while len(body) < n:
        body += await r.read(n - len(body))
    return head, body


async def _flow():
    compat.makedirs(WORK)
    _clean(WORK)
    srv = http.Server(_handler)
    port = 30000 + compat.ticks_ms() % 20000
    await srv.start("127.0.0.1", port)
    r, w = await asyncio.open_connection("127.0.0.1", port)
    out = {}
    w.write(b"GET /x?who=mpy%20unix HTTP/1.1\r\nHost: a\r\n\r\n")
    await w.drain()
    out["get"] = await _read_response(r)
    data = _gpx()
    w.write(b"PUT /up?name=mpy.gpx HTTP/1.1\r\nHost: a\r\nContent-Length: %d\r\n\r\n" % len(data))
    k = 0
    while k < len(data):
        w.write(data[k:k + 700])
        await w.drain()
        k += 700
    out["put"] = await _read_response(r)
    w.write(b"GET /file HTTP/1.1\r\nHost: a\r\n\r\n")
    await w.drain()
    out["file"] = await _read_response(r)
    w.write(b"GET /boom HTTP/1.1\r\nHost: a\r\n\r\n")
    await w.drain()
    out["boom"] = await _read_response(r)
    w.close()
    srv.close()
    await asyncio.sleep(0.05)
    out["data"] = data
    out["requests"] = srv.requests
    return out


def test_http_upload_download_and_import():
    out = asyncio.run(_flow())
    head, body = out["get"]
    assert head.startswith(b"HTTP/1.1 200") and body == b"hello mpy unix"
    assert b"Connection: keep-alive" in head
    head, body = out["put"]
    assert head.startswith(b"HTTP/1.1 201") and json.loads(body) == {"name": "mpy.gpx"}
    head, body = out["file"]
    assert head.startswith(b"HTTP/1.1 200") and body == out["data"]
    assert b'filename="mpy.gpx"' in head
    assert out["boom"][0].startswith(b"HTTP/1.1 500")
    assert out["requests"] == 4
    rid = store.import_source(WORK, "mpy.gpx")
    e = store.entry(store.load_index(WORK), rid)
    assert e["name"] == "Mpy" and 2900 <= e["distance"] <= 3100, e
    _clean(WORK)
