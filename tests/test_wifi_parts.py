# SPDX-License-Identifier: GPL-3.0-or-later
"""The hotspot's parts without the app: the QR encoder against a reference
encoder, the DNS responder, the route upload helper, the import queue,
the generated page and the device's access point object (c706.hal.net)
over a stand-in `network` module."""

import asyncio
import json
import os
import socket
import struct
import subprocess
import sys
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from c706.ui import qr  # noqa: E402
from c706.wifi import dns  # noqa: E402
from c706.route import upload  # noqa: E402


# ---- QR ------------------------------------------------------------------------------------


def _ref():
    with open(os.path.join(ROOT, "tests", "fixtures", "qr", "reference.json")) as f:
        return json.load(f)["cases"]


@pytest.mark.parametrize("case", _ref(), ids=lambda c: "%s-v%d-%s-m%d" % (
    c["data"][:8], c["version"], c["ecl"], c["mask"]))
def test_qr_matches_the_reference_encoder(case):
    d = bytes.fromhex(case["data"])
    q = qr.encode(d, case["ecl"], case["version"], case["mask"])
    rows = ["".join("1" if q.dark(x, y) else "0" for x in range(q.size)) for y in range(q.size)]
    assert rows == case["rows"]


def test_qr_version_choice_and_limits():
    w = qr.wifi_text("C706-1A2B", "abcd-efgh-jkmn")
    assert w == "WIFI:T:WPA;S:C706-1A2B;P:abcd-efgh-jkmn;;"
    q = qr.encode(w, "M")
    assert q.version == 3 and q.size == 29 and 0 <= q.mask <= 7
    assert qr.encode("http://192.168.4.1/", "M").version == 2
    assert qr.capacity(1, "L") == 17 and qr.capacity(10, "M") == 213
    with pytest.raises(qr.QRError):
        qr.encode(b"x" * 300, "M")
    assert qr.wifi_text('a;b', 'p:q"\\') == 'WIFI:T:WPA;S:a\\;b;P:p\\:q\\"\\\\;;'


def test_qr_draw_runs():
    class Surf:
        def __init__(self):
            self.rects = []

        def fill_rect(self, x, y, w, h, c):
            self.rects.append((x, y, w, h, c))
    q = qr.encode("http://192.168.4.1/", "M")
    s = Surf()
    side = qr.draw(s, q, 10, 20, 4, 1, 0, quiet=2)
    assert side == (q.size + 4) * 4
    assert s.rects[0] == (10, 20, side, side, 0)
    dark = sum(w * h for x, y, w, h, c in s.rects if c == 1)
    assert dark == 16 * sum(1 for y in range(q.size) for x in range(q.size) if q.dark(x, y))


# ---- DNS -----------------------------------------------------------------------------------


def query(name, qtype=1, qid=0x1234, flags=0x0100):
    q = struct.pack(">HHHHHH", qid, flags, 1, 0, 0, 0)
    for part in name.split("."):
        q += bytes([len(part)]) + part.encode()
    return q + b"\x00" + struct.pack(">HH", qtype, 1)


IP = bytes([192, 168, 4, 1])


def test_dns_answers_probe_names_with_the_c706():
    r = dns.answer(query("captive.apple.com"), IP)
    qid, flags, qd, an, ns, ar = struct.unpack(">HHHHHH", r[:12])
    assert qid == 0x1234 and flags & 0x8000 and flags & 0x0400 and flags & 0x0100
    assert flags & 0xF == 0 and (qd, an, ns, ar) == (1, 1, 0, 0)
    assert r.endswith(b"\xc0\x0c\x00\x01\x00\x01\x00\x00\x00\x3c\x00\x04" + IP)
    r = dns.answer(query("CAPTIVE.Apple.COM"), IP)
    assert struct.unpack(">H", r[6:8])[0] == 1


def test_dns_other_names_fail_fast_and_aaaa_is_empty():
    r = dns.answer(query("www.icloud.com"), IP)
    flags, qd, an = struct.unpack(">HHH", r[2:8])
    assert flags & 0xF == 3 and qd == 1 and an == 0 and len(r) == len(query("www.icloud.com"))
    r = dns.answer(query("captive.apple.com", qtype=28), IP)
    flags, an = struct.unpack(">H", r[2:4])[0], struct.unpack(">H", r[6:8])[0]
    assert flags & 0xF == 0 and an == 0


def test_dns_malformed():
    assert dns.answer(b"\x00" * 5, IP) is None
    assert dns.answer(query("x.com", flags=0x8100), IP) is None         # a response
    r = dns.answer(query("x.com")[:14], IP)
    assert r[3] & 0xF == 1                                                # format error
    r = dns.answer(query("x.com", flags=0x2100), IP)                      # opcode 4
    assert r[3] & 0xF == 4
    bad = struct.pack(">HHHHHH", 1, 0x100, 1, 0, 0, 0) + b"\xc0\x0c" + b"\x00\x01\x00\x01"
    assert dns.answer(bad, IP)[3] & 0xF == 1                              # compressed qname


def test_dns_responder_over_udp():
    async def body():
        d = dns.Responder("192.168.4.1", 0, host="127.0.0.1")
        d.open()
        t = asyncio.ensure_future(d.run())
        loop = asyncio.get_running_loop()
        c = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        c.setblocking(False)
        c.sendto(query("captive.apple.com"), ("127.0.0.1", d.port))
        r = await asyncio.wait_for(loop.sock_recv(c, 512), 5)
        c.sendto(query("example.org", qid=7), ("127.0.0.1", d.port))
        r2 = await asyncio.wait_for(loop.sock_recv(c, 512), 5)
        d.stop()
        await asyncio.wait_for(t, 5)
        c.close()
        return r, r2, d
    r, r2, d = asyncio.run(body())
    assert r.endswith(IP) and r2[3] & 0xF == 3 and d.queries == 2 and d.answered == 1
    assert d.sock is None


# ---- route upload -----------------------------------------------------------------------------


def test_source_names():
    assert upload.source_name("North loop.gpx") == "North loop.gpx"
    assert upload.source_name("../../etc/x.GPX") == "x.gpx"
    assert upload.source_name("C:\\Users\\me\\a.fit") == "a.fit"
    assert upload.source_name('we:ird*na?me".gpx') == "we_ird_na_me_.gpx"
    assert upload.source_name("...hidden.gpx") == "hidden.gpx"
    assert upload.source_name(".gpx") == "route.gpx"
    # the link's rule (store.source_name): ASCII only, the same name either way
    assert upload.source_name("Caf\u00e9 ride.gpx") == "Caf_ ride.gpx"
    assert upload.source_name(" Hills.GPX ") == "Hills.gpx"
    assert len(upload.source_name("a" * 300 + ".gpx")) == upload.NAME_MAX + 4
    for bad in ("photo.jpg", "gpx", None, "index.json"):
        with pytest.raises(upload.UploadError):
            upload.source_name(bad)


def test_upload_write_commit_abort(tmp_path):
    root = str(tmp_path)
    up = upload.begin(root, "r.gpx", 10, free=10 ** 9)
    d = os.path.join(root, "c706", "routes")
    assert os.listdir(d) == [os.path.basename(up.part)]
    assert up.part.endswith(".part") and os.path.basename(up.part).startswith("r.gpx.")
    up.write(b"01234")
    with pytest.raises(upload.UploadError):
        up.commit()                       # incomplete
    up.write(b"56789")
    with pytest.raises(upload.UploadError):
        up.write(b"x")                    # more than announced
    assert up.commit() == "r.gpx"
    # the finished file waits for the import queue, which moves it into place
    assert up.path == up.part and open(up.path, "rb").read() == b"0123456789"
    done = os.path.basename(up.path)
    assert os.listdir(d) == [done]
    up = upload.begin(root, "s.fit", 3, free=10 ** 9)
    up.write(b"a")
    up.abort()
    assert os.listdir(d) == [done]                    # only the aborted one is gone


def test_upload_refusals(tmp_path):
    root = str(tmp_path)
    with pytest.raises(upload.UploadError) as e:
        upload.begin(None, "a.gpx", 1)
    assert e.value.args[1] == "storage"
    with pytest.raises(upload.UploadError) as e:
        upload.begin(root, "a.gpx", 0)
    assert e.value.args[1] == "size"
    with pytest.raises(upload.UploadError) as e:
        upload.begin(root, "a.gpx", upload.MAX_BYTES + 1)
    assert e.value.args[1] == "size"
    with pytest.raises(upload.UploadError) as e:
        upload.begin(root, "a.gpx", 1000, free=upload.SPARE_BYTES)
    assert e.value.args[1] == "space"
    assert not os.path.exists(os.path.join(root, "c706", "routes"))


# ---- page -----------------------------------------------------------------------------------


def test_page_module_is_current():
    r = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "mkpage.py"), "--check"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    from c706.wifi import page
    assert len(page.HTML_GZ) < 8192          # flash and one TCP burst


def test_page_has_no_external_resources():
    with open(os.path.join(ROOT, "assets", "www", "index.html")) as f:
        html = f.read()
    for bad in ("http://", "https://", "//cdn", "<script src", "<link rel=\"stylesheet\""):
        assert bad not in html.replace("http://192.168.4.1", ""), bad


# ---- c706.hal.net over a stand-in network module ---------------------------------------------


class FakeWLAN:
    SEC_WPA2 = 3
    calls = []

    def __init__(self, idx):
        self.idx = idx
        self._active = False
        self.cfg = {}
        FakeWLAN.calls.append(("new", idx))

    def config(self, *a, **kw):
        if a:
            return b"\x24\x6f\x28\x00\xab\xcd" if a[0] == "mac" else None
        FakeWLAN.calls.append(("config", dict(kw), self._active))
        self.cfg.update(kw)

    def active(self, v=None):
        if v is None:
            return self._active
        FakeWLAN.calls.append(("active", v))
        self._active = v

    def ifconfig(self):
        return ("192.168.4.1", "255.255.255.0", "192.168.4.1", "192.168.4.1")

    def status(self, what):
        assert what == "stations"
        return [(b"\x01" * 6,), (b"\x02" * 6,)]


@pytest.fixture
def fake_network(monkeypatch):
    mod = types.ModuleType("network")
    mod.WLAN = FakeWLAN
    mod.AP_IF = 1
    mod.AUTH_WPA2_PSK = 3
    FakeWLAN.calls = []
    monkeypatch.setitem(sys.modules, "network", mod)
    return mod


def test_device_ap_is_configured_before_it_goes_active(fake_network):
    from c706.hal.net import WlanAp
    from c706.wifi.hotspot import make_ssid
    ap = WlanAp()
    assert FakeWLAN.calls == []            # nothing touches the radio at build time
    assert make_ssid(ap.mac()) == "C706-ABCD"
    assert ap.ap_start("C706-ABCD", "abcd-efgh-jkmn") == "192.168.4.1"
    cfg = [c for c in FakeWLAN.calls if c[0] == "config"]
    act = FakeWLAN.calls.index(("active", True))
    assert len(cfg) == 1 and FakeWLAN.calls.index(cfg[0]) < act and cfg[0][2] is False
    kw = cfg[0][1]
    assert kw["ssid"] == "C706-ABCD" and kw["password"] == "abcd-efgh-jkmn" and kw["security"] == 3
    assert kw["hidden"] is False and kw["max_clients"] == 2
    assert ap.ap_clients() == 2 and ap.active
    ap.ap_stop()
    assert FakeWLAN.calls[-1] == ("active", False) and ap.ap_clients() == 0 and not ap.active


def test_device_ap_without_network_module(monkeypatch):
    monkeypatch.setitem(sys.modules, "network", None)
    from c706.hal.net import WlanAp
    ap = WlanAp()
    assert ap.mac() is None
    with pytest.raises(OSError):
        ap.ap_start("C706", "x" * 14)
    ap.ap_stop()
