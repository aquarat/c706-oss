# SPDX-License-Identifier: GPL-3.0-or-later
"""The Wi-Fi hotspot's web app end to end on CPython (docs/design/wifi-admin.md):
the real app (test HAL) with the simulator's hal.net, the hotspot's HTTP
server on an asyncio loop in a thread, and real HTTP requests from the test.
Upload GPX files (one queued behind the other), list, navigate and delete
routes; list, download and delete rides; logs, the token and Host rules,
the connectivity probes, keep-alive, limits and the stop/idle rules."""

import asyncio
import gzip
import http.client
import importlib.util
import json
import os
import socket
import sys
import threading
import time

import pytest

import test_ui_helpers as H

ROOT = H.ROOT
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from sim.hal_sim import SimNet  # noqa: E402
from c706.wifi import hotspot as HS  # noqa: E402
from c706.wifi import http as W  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "make_vectors", os.path.join(ROOT, "tests", "fixtures", "link", "make_vectors.py"))
V = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(V)

pytestmark = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built: %s" % H.GFX_ERROR)


def gpx_text(name="North", km=6, lon="-0.7000000"):
    """km kilometres north with a 2 km climb at 6 % in the middle."""
    out = ['<?xml version="1.0"?><gpx version="1.1" creator="test"><trk><name>%s</name><trkseg>' % name]
    for i in range(km * 100 + 1):
        d = i * 10
        e = 100.0 + (0 if d < 2000 else (min(d, 4000) - 2000) * 0.06)
        lat = 526000000 + int(d / 0.0111319491)
        out.append('<trkpt lat="%d.%07d" lon="%s"><ele>%.1f</ele></trkpt>' % (
            lat // 10000000, lat % 10000000, lon, e))
    out.append("</trkseg></trk></gpx>\n")
    return "\n".join(out).encode()


def det_rnd(n, _state=[0]):
    _state[0] += 1
    return bytes(((i * 7 + _state[0]) & 0xFF) for i in range(n))


class Served:
    """The app's hotspot running on a loop in a thread."""

    def __init__(self, app):
        self.app = app
        self.loop = asyncio.new_event_loop()
        self.th = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.th.start()
        app.hal.net = SimNet()
        self.hs = HS.Hotspot(app, rnd=det_rnd)
        app.hotspot = self.hs
        assert self.call(self.hs.start())
        self.port = self.hs.http.port

    def call(self, coro, timeout=20):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    def run(self, fn):
        async def c():
            return fn()
        return self.call(c())

    def close(self):
        self.run(lambda: self.hs.stop("test"))
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.th.join(5)

    def conn(self):
        return http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)

    def req(self, method, path, body=None, headers=None, token=True, conn=None):
        c = conn or self.conn()
        h = {}
        if token:
            h["X-C706-Token"] = self.hs.token
        h.update(headers or {})
        c.request(method, path, body=body, headers=h)
        r = c.getresponse()
        data = r.read()
        if conn is None:
            c.close()
        return r, data

    def json(self, method, path, body=None, headers=None, status=200):
        r, data = self.req(method, path, body, headers)
        assert r.status == status, (r.status, data)
        return json.loads(data) if data else None

    def wait_routes(self, pred, limit_s=60):
        t0 = time.monotonic()
        while time.monotonic() - t0 < limit_s:
            j = self.json("GET", "/api/routes")
            if pred(j):
                return j
            time.sleep(0.05)
        raise AssertionError("routes never matched: %r" % j)


@pytest.fixture
def srv(tmp_path):
    app = H.make_app(tmp_path)
    s = Served(app)
    yield s
    s.close()


def raw(port, data, read=65536):
    s = socket.create_connection(("127.0.0.1", port), timeout=5)
    s.sendall(data)
    out = b""
    try:
        while True:
            b = s.recv(read)
            if not b:
                break
            out += b
    except socket.timeout:
        pass
    s.close()
    return out


# ---- credentials ---------------------------------------------------------------------



def released(log, limit_s=2.0):
    """True once a log's download hold is released. The server releases it in a finally
    after the last bytes went out, so the client can see the whole file a moment before
    (an intermittent CI failure, 2026-12-29)."""
    t0 = time.monotonic()
    while log.holds and time.monotonic() - t0 < limit_s:
        time.sleep(0.01)
    return log.holds == 0

def test_credentials_shape():
    pw = HS.make_password(lambda n: bytes(range(n)))
    assert pw == "abcd-efgh-ijkm" and len(pw) == 14
    pw = HS.make_password()
    assert len(pw) == 14 and pw[4] == "-" and pw[9] == "-"
    assert all(c in HS.PW_ALPHABET for c in pw.replace("-", ""))
    assert HS.make_password() != HS.make_password()
    assert len(HS.make_token()) == 32
    assert HS.make_ssid(b"\x02\xc7\x06\x00\x1a\x2b") == "C706-1A2B"
    assert HS.make_ssid(None) == "C706"


def test_start_sets_up_and_stop_tears_down(srv):
    hs = srv.hs
    net = srv.app.hal.net
    assert hs.state == "on" and net.active and net.last_ssid == "C706-1A2B"
    assert hs.url == "http://127.0.0.1:%d/" % srv.port
    assert len(hs.password) == 14 and hs.token
    srv.run(lambda: hs.stop("test"))
    assert hs.state == "off" and not net.active and hs.password is None and hs.token is None
    with pytest.raises(OSError):
        srv.conn().request("GET", "/")
        srv.conn().getresponse()


def test_ap_failure_is_reported(tmp_path):
    app = H.make_app(tmp_path)
    app.hal.net = SimNet()
    app.hal.net.fail = OSError("no radio")
    hs = HS.Hotspot(app)
    assert asyncio.run(hs.start()) is False
    assert hs.state == "failed" and "no radio" in hs.error and hs.password is None
    app.hal.net = None
    hs = HS.Hotspot(app)
    assert asyncio.run(hs.start()) is False and hs.error == "No Wi-Fi on this device"


# ---- page, session, token, host ---------------------------------------------------------


def test_page_session_token_and_host_rules(srv):
    r, data = srv.req("GET", "/", token=False)
    assert r.status == 200 and r.getheader("Content-Encoding") == "gzip"
    html = gzip.decompress(data)
    with open(os.path.join(ROOT, "assets", "www", "index.html"), "rb") as f:
        assert html == f.read()
    j = srv.json("GET", "/api/session", headers={})
    assert j["token"] == srv.hs.token and j["ssid"] == "C706-1A2B" and j["max_mb"] == 16
    r, data = srv.req("GET", "/api/info", token=False)
    assert r.status == 403 and json.loads(data)["error"] == "session"
    r, _ = srv.req("GET", "/api/info", headers={"X-C706-Token": "0" * 32})
    assert r.status == 403
    r, _ = srv.req("GET", "/api/info?t=" + srv.hs.token, token=False)
    assert r.status == 200
    # another origin's name for the same address (DNS rebinding) is refused
    r, _ = srv.req("GET", "/api/info", headers={"Host": "evil.example:%d" % srv.port})
    assert r.status == 403
    r, _ = srv.req("GET", "/", headers={"Host": "evil.example"}, token=False)
    assert r.status == 403
    r, _ = srv.req("GET", "/api/info", headers={"Host": "localhost:%d" % srv.port})
    assert r.status == 200
    r, _ = srv.req("GET", "/api/nothing")
    assert r.status == 404
    r, _ = srv.req("GET", "/favicon.ico", token=False)
    assert r.status == 404


def test_connectivity_probes_answer_like_the_internet(srv):
    r, data = srv.req("GET", "/hotspot-detect.html", headers={"Host": "captive.apple.com"},
                      token=False)
    assert r.status == 200 and b"<TITLE>Success</TITLE>" in data and b"Success</BODY>" in data
    r, data = srv.req("GET", "/library/test/success.html", headers={"Host": "www.apple.com"},
                      token=False)
    assert r.status == 200 and b"Success" in data
    r, data = srv.req("GET", "/generate_204", headers={"Host": "connectivitycheck.gstatic.com"},
                      token=False)
    assert r.status == 204 and data == b""
    r, data = srv.req("GET", "/ncsi.txt", headers={"Host": "www.msftncsi.com"}, token=False)
    assert data == b"Microsoft NCSI"


def test_info(srv, tmp_path):
    d = tmp_path / "c706" / "maps"
    d.mkdir(parents=True)
    (d / "rutland.c7m").write_bytes(b"x" * 4096)
    (d / "rutland.c7d").write_bytes(b"x" * 2048)
    j = srv.json("GET", "/api/info")
    assert j["fw"] and j["board"] == "test" and j["storage"] is True and j["rec"] == "stopped"
    assert j["maps"] == [{"name": "rutland", "kb": 4}] and j["dem"] == [{"name": "rutland", "kb": 2}]
    assert j["epo"]["file"] is False and j["hotspot"]["ssid"] == "C706-1A2B"
    assert j["hotspot"]["idle_left_s"] == HS.IDLE_MIN * 60
    # the map data notice (decision 261229-150617-64): a pack that cannot be
    # read still gets the OpenStreetMap one; elevation packs add theirs
    assert j["map_data"] == [{"text": "\u00a9 OpenStreetMap contributors", "licence": "ODbL 1.0",
                              "url": "https://www.openstreetmap.org/copyright"}]
    from c706.dem.fmt import ATTRIBUTION
    assert j["dem_data"] == ATTRIBUTION


def test_info_map_data_from_the_packs(srv, tmp_path):
    import shutil
    j = srv.json("GET", "/api/info")
    assert j["maps"] == [] and len(j["map_data"]) == 1 and "dem_data" not in j
    d = tmp_path / "c706" / "maps"
    d.mkdir(parents=True)
    shutil.copy(os.path.join(H.HERE, "data", "maps", "oakham.c7m"), str(d / "oakham.c7m"))
    j = srv.json("GET", "/api/info")
    assert j["map_data"] == [{"text": "\u00a9 OpenStreetMap contributors", "licence": "ODbL 1.0",
                              "url": "https://www.openstreetmap.org/copyright"}]
    assert "dem_data" not in j
    # the region's name from the pack metadata (the page shows it for the id)
    assert j["maps"] == [{"name": "oakham", "kb": os.path.getsize(str(d / "oakham.c7m")) // 1024,
                          "title": "Oakham (test)"}]
    with open(os.path.join(ROOT, "assets", "www", "index.html")) as f:
        assert "p.title||p.name" in f.read()


def test_page_shows_the_map_data_notice():
    with open(os.path.join(ROOT, "assets", "www", "index.html")) as f:
        html = f.read()
    assert '["Map data",' in html and "j.map_data" in html and "j.dem_data" in html
    assert '["Postcode data",' in html and "j.postcode_data" in html


def test_info_postcode_data_from_the_installed_file(srv, tmp_path):
    """The acknowledgements a postcode file carries (docs/design/postcodes.md,
    "Licence"), line by line; nothing without a file."""
    import postcode_helpers as PH
    assert "postcode_data" not in srv.json("GET", "/api/info")
    PH.install(tmp_path, meta={"attribution": PH.OS_LINES})
    j = srv.json("GET", "/api/info")
    url = "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/"
    assert j["postcode_data"] == [
        {"text": PH.OS_LINES[0], "licence": "", "url": ""},
        {"text": PH.OS_LINES[1], "licence": "", "url": ""},
        {"text": PH.OS_LINES[2], "licence": "OGL v3.0", "url": url}]


# ---- routes ---------------------------------------------------------------------------------


def test_upload_two_gpx_files_convert_one_after_the_other(srv):
    a = gpx_text("North", 6)
    b = gpx_text("West road", 4, "-0.7100000")
    j = srv.json("PUT", "/api/routes?name=" + "North%20loop.gpx", a, status=201)
    assert j == {"name": "North loop.gpx", "import": True}
    j = srv.json("PUT", "/api/routes?name=west.GPX", b, status=201)
    assert j["name"] == "west.gpx"          # the extension in lower case
    j = srv.wait_routes(lambda j: len(j["routes"]) == 2 and j["importing"] is None
                        and not j["queued"])
    names = sorted(r["name"] for r in j["routes"])
    assert names == ["North", "West road"]
    north = [r for r in j["routes"] if r["name"] == "North"][0]
    assert 5900 <= north["distance"] <= 6100 and 100 <= north["ascent"] <= 140
    assert north["climbs"] == 1 and north["elevation"] == "source" and not north["active"]
    assert j["failed"] == [] and j["units"] == "metric"
    # the same files the USB path would have left: sources kept, .c7r beside them
    d = os.path.join(srv.app.root, "c706", "routes")
    files = sorted(os.listdir(d))
    assert "North loop.gpx" in files and "west.gpx" in files and "index.json" in files
    assert not [f for f in files if f.endswith(".part")]
    assert srv.app.nav.pending() == []


def test_navigate_unload_and_delete_a_route(srv):
    srv.json("PUT", "/api/routes?name=n.gpx", gpx_text(), status=201)
    j = srv.wait_routes(lambda j: len(j["routes"]) == 1 and j["importing"] is None)
    rid = j["routes"][0]["id"]
    srv.json("POST", "/api/routes/%s/load" % rid)
    assert srv.app.nav.active is not None and srv.app.nav.active.id == rid
    assert srv.json("GET", "/api/routes")["routes"][0]["active"] is True
    srv.json("POST", "/api/routes/unload")
    assert srv.app.nav.active is None
    srv.json("POST", "/api/routes/%s/load" % rid)
    srv.json("DELETE", "/api/routes/" + rid)
    assert srv.app.nav.active is None and srv.json("GET", "/api/routes")["routes"] == []
    r, data = srv.req("DELETE", "/api/routes/" + rid)
    assert r.status == 404
    r, data = srv.req("POST", "/api/routes/nothing/load")
    assert r.status == 409


def test_bad_uploads(srv):
    r, data = srv.req("PUT", "/api/routes?name=photo.jpg", b"x" * 10)
    assert r.status == 415 and b"GPX and FIT" in data
    r, data = srv.req("PUT", "/api/routes?name=a.gpx", b"")
    assert r.status == 413 or r.status == 400
    # a file that converts to nothing: received, then reported as failed
    srv.json("PUT", "/api/routes?name=empty.gpx", b"<gpx></gpx>", status=201)
    j = srv.wait_routes(lambda j: j["failed"])
    assert j["failed"][0]["name"] == "empty.gpx" and "no route points" in j["failed"][0]["error"]
    # too large: refused from the headers, before the body
    out = raw(srv.port, b"PUT /api/routes?name=big.gpx HTTP/1.1\r\nHost: 127.0.0.1\r\n"
              b"X-C706-Token: " + srv.hs.token.encode() +
              b"\r\nContent-Length: 999999999\r\n\r\n")
    assert out.startswith(b"HTTP/1.1 413") and b"Connection: close" in out
    # no length (chunked): refused
    out = raw(srv.port, b"PUT /api/routes?name=c.gpx HTTP/1.1\r\nHost: 127.0.0.1\r\n"
              b"X-C706-Token: " + srv.hs.token.encode() +
              b"\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n")
    assert out.startswith(b"HTTP/1.1 411")
    # the client vanishes mid-body: the partial file is removed
    s = socket.create_connection(("127.0.0.1", srv.port), timeout=5)
    s.sendall(b"PUT /api/routes?name=cut.gpx HTTP/1.1\r\nHost: 127.0.0.1\r\nX-C706-Token: " +
              srv.hs.token.encode() + b"\r\nContent-Length: 100000\r\n\r\n" + b"<gpx>" * 100)
    time.sleep(0.2)
    s.close()
    d = os.path.join(srv.app.root, "c706", "routes")
    t0 = time.monotonic()
    while time.monotonic() - t0 < 5 and any(f.startswith("cut.gpx") for f in os.listdir(d)):
        time.sleep(0.05)
    assert not any(f.startswith("cut.gpx") for f in os.listdir(d))


def test_upload_refused_without_space(srv, monkeypatch):
    monkeypatch.setattr(type(srv.app), "free_bytes", lambda self: 500000)
    r, data = srv.req("PUT", "/api/routes?name=a.gpx", gpx_text())
    assert r.status == 507 and b"free storage" in data


# ---- rides ---------------------------------------------------------------------------------


def _rides(root):
    d = os.path.join(root, "c706", "rides")
    os.makedirs(d, exist_ok=True)
    a = V.make_fit(os.path.join(d, "20261228-100000.fit"), V.UTC, 600, 4000)
    b = V.make_fit(os.path.join(d, "20261228-120000.fit"), V.UTC + 7200, 300, 2000)
    return a, b


def test_list_download_and_delete_rides(srv):
    _rides(srv.app.root)
    j = srv.json("GET", "/api/rides")
    assert [r["id"] for r in j["rides"]] == ["20261228-100000", "20261228-120000"]
    r0 = j["rides"][0]
    assert r0["dur"] == 600 and r0["dist"] == 4000 and r0["synced"] is False and j["rec"] == "stopped"
    # the ride history's figures and totals (c706.record.history)
    assert "moving" in r0 and r0["partial"] is False and j["units"] == "metric"
    tot = dict((t["key"], t) for t in j["totals"])
    assert tot["all"]["rides"] == 2 and tot["all"]["dist"] == 6000
    path = os.path.join(srv.app.root, "c706", "rides", "20261228-100000.fit")
    r, data = srv.req("GET", "/api/rides/20261228-100000.fit?t=" + srv.hs.token, token=False)
    assert r.status == 200 and r.getheader("Content-Type") == "application/vnd.ant.fit"
    assert r.getheader("Content-Disposition") == 'attachment; filename="20261228-100000.fit"'
    with open(path, "rb") as f:
        assert data == f.read()
    r, data = srv.req("DELETE", "/api/rides/20261228-100000")
    assert r.status == 409 and json.loads(data)["error"] == "not synced"
    assert os.path.exists(path)
    srv.json("DELETE", "/api/rides/20261228-100000?force=1")
    assert not os.path.exists(path)
    j = srv.json("GET", "/api/rides")
    assert [r["id"] for r in j["rides"]] == ["20261228-120000"]
    assert [t["rides"] for t in j["totals"] if t["key"] == "all"] == [1]
    r, _ = srv.req("GET", "/api/rides/20261228-100000.fit")
    assert r.status == 404
    r, _ = srv.req("GET", "/api/rides/../../x.fit")
    assert r.status in (400, 404)


def test_unreadable_parts_are_listed_downloaded_and_deleted(srv):
    """The <name>.fit.bad files the ride repair kept (decision 261230-135000-142)."""
    _rides(srv.app.root)
    d = os.path.join(srv.app.root, "c706", "rides")
    assert srv.json("GET", "/api/rides")["bad"] == []
    blob = bytes(range(256)) * 20
    with open(os.path.join(d, "20261227-081500.fit.bad"), "wb") as f:
        f.write(blob)
    j = srv.json("GET", "/api/rides")
    assert j["bad"] == [{"name": "20261227-081500.fit.bad", "size": 5120}]
    assert len(j["rides"]) == 2                              # not a ride
    r, data = srv.req("GET", "/api/rides/20261227-081500.fit.bad?t=" + srv.hs.token, token=False)
    assert r.status == 200 and data == blob
    assert r.getheader("Content-Disposition") == 'attachment; filename="20261227-081500.fit.bad"'
    for name in ("20261228-100000.fit.bad", "..%2F..%2Fconfig%2Fsettings.json.fit.bad"):
        r, _ = srv.req("GET", "/api/rides/" + name)
        assert r.status in (400, 404)
        r, _ = srv.req("DELETE", "/api/rides/" + name)
        assert r.status in (400, 404)
    srv.json("DELETE", "/api/rides/20261227-081500.fit.bad")
    assert not os.path.exists(os.path.join(d, "20261227-081500.fit.bad"))
    j = srv.json("GET", "/api/rides")
    assert j["bad"] == [] and len(j["rides"]) == 2


def test_synced_ride_deletes_without_force_and_open_ride_is_refused(srv):
    _rides(srv.app.root)
    from c706.link.device import engine_for
    st = engine_for(srv.app).store()
    srv.call(st.ack("20261228-120000"))
    srv.json("DELETE", "/api/rides/20261228-120000")
    d = os.path.join(srv.app.root, "c706", "rides")
    open(os.path.join(d, "20261228-100000.fit.part"), "wb").close()
    r, data = srv.req("GET", "/api/rides/20261228-100000.fit")
    assert r.status == 409 and json.loads(data)["error"] == "recording"


def test_logs(srv):
    r, data = srv.req("GET", "/api/logs/crash.txt")
    assert r.status == 200 and r.getheader("Content-Disposition").startswith("attachment")
    first = json.loads(data.decode().splitlines()[0])
    assert "records" in first
    r, _ = srv.req("GET", "/api/logs/power.csv")
    assert r.status == 404
    p = os.path.join(srv.app.root, "c706", "logs")
    os.makedirs(p)
    with open(os.path.join(p, "power.csv"), "w") as f:
        f.write("utc,mv\n1,4000\n")
    r, data = srv.req("GET", "/api/logs/power.csv")
    assert r.status == 200 and data == b"utc,mv\n1,4000\n"


def test_event_log_download(srv):
    from c706.compat import ManualClock
    from c706.diag import evlog
    r, _ = srv.req("GET", "/api/logs/events.log")
    assert r.status == 404
    ev = evlog.open_log(srv.app.root, ManualClock(utc=1767020591, ticks=1000))
    try:
        ev.add("phone: connected h0 c7:06:ff:00:00:01")
        ev.flush()
        ev.add("phone: disconnected h0 after 4 s")      # buffered: the download flushes it
        info = srv.json("GET", "/api/info")
        assert info["events_log"][0] > 0 and info["events_log"][1] == 0
        r, data = srv.req("GET", "/api/logs/events.log")
        assert r.status == 200 and r.getheader("Content-Disposition").startswith("attachment")
        lines = data.decode().splitlines()
        assert lines[0].endswith("evlog: start, firmware %s" % __import__("c706").VERSION)
        assert lines[-1].endswith("phone: disconnected h0 after 4 s")
        assert released(ev)
        r, _ = srv.req("GET", "/api/logs/events.1.log")
        assert r.status == 404
        r, _ = srv.req("GET", "/api/logs/events.2.log")
        assert r.status == 404
    finally:
        evlog.close()


def test_sensor_log_download(srv):
    from c706.compat import ManualClock
    from c706.diag import sensorlog
    r, _ = srv.req("GET", "/api/logs/sensors.slg")
    assert r.status == 404
    assert srv.json("GET", "/api/info")["sensor_log"] == [0, 0, 0, 0]
    srv.app.clock = ManualClock(utc=1767020591, ticks=1000)
    sl = sensorlog.start(srv.app, spawn=False)
    try:
        sl.page(11, b"\x10\x01\xff\x5a\x10\x20\xc8\x00")   # buffered: the download writes it
        r, data = srv.req("GET", "/api/logs/sensors.slg")
        assert r.status == 200 and r.getheader("Content-Disposition").startswith("attachment")
        assert "sensors.slg" in r.getheader("Content-Disposition")
        assert data.startswith(sensorlog.HEADER) and data.endswith(b"\x10\x01\xff\x5a\x10\x20\xc8\x00")
        assert released(sl)
        info = srv.json("GET", "/api/info")
        assert info["sensor_log"][0] == len(data) and info["sensor_log"][1:] == [0, 0, 0]
        for name in ("sensors.1.slg", "sensors.4.slg", "sensors.slg.bak", "sensorsx.slg"):
            r, _ = srv.req("GET", "/api/logs/" + name)
            assert r.status == 404, name
    finally:
        sensorlog.stop(srv.app)


# ---- the HTTP server ------------------------------------------------------------------------


def test_keep_alive_serves_many_requests_on_one_connection(srv):
    c = srv.conn()
    for _ in range(6):
        r, data = srv.req("GET", "/api/info", conn=c)
        assert r.status == 200 and r.getheader("Connection") == "keep-alive"
    r, data = srv.req("GET", "/api/info", headers={"Connection": "close"}, conn=c)
    assert r.getheader("Connection") == "close"
    c.close()
    assert srv.hs.http.requests >= 7


def test_malformed_and_oversized_heads(srv):
    assert raw(srv.port, b"NONSENSE\r\n\r\n").startswith(b"HTTP/1.1 400")
    big = b"GET / HTTP/1.1\r\nHost: 127.0.0.1\r\n" + b"X-A: " + b"a" * 9000 + b"\r\n\r\n"
    assert raw(srv.port, big).startswith(b"HTTP/1.1 431")
    # the server still answers afterwards
    r, _ = srv.req("GET", "/api/session", token=False)
    assert r.status == 200


def test_connection_limit(srv):
    socks = [socket.create_connection(("127.0.0.1", srv.port), timeout=5) for _ in range(6)]
    time.sleep(0.2)
    out = raw(srv.port, b"GET /api/session HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
    assert out.startswith(b"HTTP/1.1 503")
    for s in socks:
        s.close()
    time.sleep(0.2)
    r, _ = srv.req("GET", "/api/session", token=False)
    assert r.status == 200


def test_stop_from_the_phone(srv):
    srv.json("POST", "/api/stop")
    hs = srv.hs
    assert hs.state == "on"
    srv.app.clock.advance(600)
    srv.run(hs.tick)
    assert hs.state == "off" and hs.reason == "Stopped from the phone"


# ---- the rules that stop it ----------------------------------------------------------------


def test_idle_stop_but_not_while_busy(srv):
    hs = srv.hs
    clk = srv.app.clock
    clk.advance((HS.IDLE_MIN * 60 - 5) * 1000)
    srv.run(hs.tick)
    assert hs.state == "on" and 0 < hs.idle_left_s() <= 5
    hs.transfer = ["up", "x.gpx", 1, 2]          # a transfer keeps it up
    clk.advance(60000)
    srv.run(hs.tick)
    assert hs.state == "on"
    hs.transfer = None
    clk.advance((HS.IDLE_MIN * 60 - 1) * 1000)
    srv.run(hs.tick)
    assert hs.state == "on"
    clk.advance(2000)
    srv.run(hs.tick)
    assert hs.state == "off" and "without use" in hs.reason
    assert not srv.app.hal.net.active


def test_a_request_restarts_the_idle_time_and_the_auto_off_timer(srv):
    hs = srv.hs
    clk = srv.app.clock
    clk.advance(9 * 60000)
    srv.json("GET", "/api/info")
    assert srv.app.power.last_input == clk.ticks_ms()
    clk.advance(9 * 60000)
    srv.run(hs.tick)
    assert hs.state == "on"


def test_moving_ride_stops_it(srv):
    hs = srv.hs
    srv.app.ride.start()
    srv.run(hs.tick)
    assert hs.state == "off" and hs.reason == "The ride started moving"


def test_clients_follow_the_access_point(srv):
    srv.app.hal.net.stations = 2
    srv.run(srv.hs.tick)
    assert srv.hs.clients == 2
    assert srv.json("GET", "/api/info")["hotspot"]["clients"] == 2


def test_unquote_and_query():
    assert W.unquote("a%20b%C3%A9") == "a b\u00e9"
    assert W.parse_query("name=My+route%2Fx.gpx&t=1&f") == {"name": "My route/x.gpx", "t": "1", "f": ""}
    assert W.unquote("100%") == "100%"
    with pytest.raises(W.HttpError):
        W.unquote("%ff%fe")


def test_probes_do_not_hold_the_hotspot_up(srv):
    clk = srv.app.clock
    clk.advance(9 * 60000)
    srv.req("GET", "/hotspot-detect.html", headers={"Host": "captive.apple.com"}, token=False)
    clk.advance(61000)
    srv.run(srv.hs.tick)
    assert srv.hs.state == "off"


def test_closing_while_starting_leaves_nothing_running(tmp_path):
    app = H.make_app(tmp_path)
    app.hal.net = SimNet()
    hs = HS.Hotspot(app)

    async def body():
        t = asyncio.ensure_future(hs.start())
        await asyncio.sleep(0)          # inside the server start
        hs.stop("Closed")
        ok = await t
        return ok
    assert asyncio.run(body()) is False
    assert hs.state == "off" and hs.http is None and not app.hal.net.active


# ---- user POIs (decision 261229-172445-73) ----------------------------------------------------


def test_put_and_get_user_pois(srv):
    import json as J
    assert srv.json("GET", "/api/pois") == {"version": 1, "pois": []}
    doc = {"version": 1, "pois": [
        {"lat": 526700000, "lon": -7300000, "name": "Cake stop", "kind": 4, "id": "a1"},
        {"lat": 999999999, "lon": 0, "name": "off the earth"},
        {"lat": 526710000, "lon": -7200000}]}
    j = srv.json("PUT", "/api/pois", J.dumps(doc))
    assert j == {"count": 2}
    back = srv.json("GET", "/api/pois")["pois"]
    assert back == [{"lat": 526700000, "lon": -7300000, "name": "Cake stop", "kind": 4,
                     "id": "a1"},
                    {"lat": 526710000, "lon": -7200000, "name": "", "kind": 0}]
    m = srv.app.user_pois
    assert m is not None and m.names == ["Cake stop", ""] and list(m.kind) == [4, 0]
    r, data = srv.req("PUT", "/api/pois", b'{"version": 2, "pois": []}')
    assert r.status == 400
    r, data = srv.req("PUT", "/api/pois", b"x" * 70000)
    assert r.status == 413
    assert len(srv.json("GET", "/api/pois")["pois"]) == 2      # unchanged
