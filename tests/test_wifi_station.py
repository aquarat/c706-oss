# SPDX-License-Identifier: GPL-3.0-or-later
"""Station mode: the device's hal.net over a stand-in network module (scan
rows, the status mapping, the station and the access point never together),
the saved networks (kept off the data volume, never more than six) and the
Station service (join outcomes with plain reasons, the saved network joined
by itself, a drop noticed)."""

import asyncio
import json
import os
import sys
import types

import pytest

import install_helpers as IH
from c706.wifi import station as S


def run(coro):
    return asyncio.run(coro)


# ---- c706.hal.net over a stand-in network module -----------------------------------------------


class FakeSta:
    scan_result = []
    status_seq = []
    calls = []

    def __init__(self, idx):
        self.idx = idx
        self._active = False
        self.connected = False

    def active(self, v=None):
        if v is None:
            return self._active
        FakeSta.calls.append(("active", self.idx, v))
        self._active = v

    def config(self, *a, **kw):
        FakeSta.calls.append(("config", self.idx, dict(kw)))

    def scan(self):
        return list(FakeSta.scan_result)

    def connect(self, *a):
        FakeSta.calls.append(("connect",) + a)

    def disconnect(self):
        FakeSta.calls.append(("disconnect",))

    def status(self, what=None):
        if what == "rssi":
            if not self.connected:
                raise OSError("not connected")
            return -61
        return FakeSta.status_seq.pop(0) if len(FakeSta.status_seq) > 1 else FakeSta.status_seq[0]

    def isconnected(self):
        return self.connected

    def ifconfig(self):
        return ("192.168.1.77", "255.255.255.0", "192.168.1.1", "192.168.1.1")


@pytest.fixture
def fake_network(monkeypatch):
    mod = types.ModuleType("network")
    mod.WLAN = FakeSta
    mod.AP_IF = 1
    mod.STA_IF = 0
    FakeSta.calls = []
    FakeSta.scan_result = []
    FakeSta.status_seq = [1000]
    monkeypatch.setitem(sys.modules, "network", mod)
    return mod


def test_scan_rows_one_per_name_strongest_first():
    from c706.hal.net import scan_rows
    recs = [(b"Home", b"\x01" * 6, 1, -70, 3, False),
            (b"Home", b"\x02" * 6, 6, -48, 3, False),       # the same network, nearer
            (b"", b"\x03" * 6, 11, -40, 3, False),          # hidden
            (b"Cafe", b"\x04" * 6, 11, -66, 0, False),
            (b"\xff\xfe", b"\x05" * 6, 11, -30, 3, False),  # not UTF-8
            ("Caf\u00e9 Zo\u00eb".encode(), b"\x06" * 6, 1, -80, 4, False),
            (b"Campus", b"\x07" * 6, 1, -55, 5, False),     # 802.1X
            (b"New", b"\x08" * 6, 1, -90, 7, False),        # WPA2 / WPA3
            (b"short",)]
    assert scan_rows(recs) == [("Home", -48, "psk"), ("Campus", -55, "enterprise"),
                               ("Cafe", -66, "open"), ("Caf\u00e9 Zo\u00eb", -80, "psk"),
                               ("New", -90, "psk")]


def test_device_station_calls_and_status(fake_network):
    from c706.hal.net import WlanAp
    net = WlanAp()
    assert FakeSta.calls == [] and net.sta_status() == "off"
    with pytest.raises(OSError):
        net.sta_scan()
    net.sta_start()
    assert ("active", 0, True) in FakeSta.calls
    assert ("config", 0, {"reconnects": 2}) in FakeSta.calls       # the driver gives up by itself
    FakeSta.scan_result = [(b"Home", b"\x01" * 6, 1, -50, 3, False)]
    assert net.sta_scan() == [("Home", -50, "psk")]
    net.sta_connect("Home", "secret pass")
    assert FakeSta.calls[-2:] == [("disconnect",), ("connect", "Home", "secret pass")]
    net.sta_connect("Cafe", "")
    assert FakeSta.calls[-1] == ("connect", "Cafe")                # an open network: no key
    for code, want in ((1001, "connecting"), (1000, "idle"), (1010, "connected"),
                       (201, "no_network"), (210, "no_network"), (212, "no_network"),
                       (202, "wrong_password"), (15, "wrong_password"), (204, "wrong_password"),
                       (200, "failed"), (8, "failed")):
        FakeSta.status_seq = [code]
        assert net.sta_status() == want, code
    assert net.sta_code == 8
    assert net.sta_rssi() is None and not net.sta_linked() and net.sta_ip() is None
    net._sta.connected = True
    assert net.sta_rssi() == -61 and net.sta_linked() and net.sta_ip() == "192.168.1.77"
    net.sta_stop()
    assert FakeSta.calls[-2:] == [("disconnect",), ("active", 0, False)]
    assert net.sta_status() == "off" and not net.sta_active
    assert net.set_clock(1798632000) is False       # no machine module here


def test_device_station_and_access_point_never_together(fake_network):
    from c706.hal.net import WlanAp
    net = WlanAp()
    net.sta_start()
    with pytest.raises(OSError) as e:
        net.ap_start("C706-ABCD", "abcd-efgh-jkmn")
    assert "joined" in str(e.value) and not net.active
    net.sta_stop()
    net.active = True                               # the access point is on
    with pytest.raises(OSError) as e:
        net.sta_start()
    assert "hotspot" in str(e.value) and not net.sta_active


def test_epoch_offset_for_the_system_clock():
    from c706.hal import net
    assert net._epoch_offset() == 0                 # CPython counts from 1970


# ---- saved networks ----------------------------------------------------------------------------


class KV:
    def __init__(self, text=None):
        self.text = text
        self.writes = 0

    def read(self):
        return self.text

    def write(self, t):
        self.text = t
        self.writes += 1


def test_saved_networks_order_cap_and_forget():
    kv = KV()
    s = S.SavedNetworks(kv)
    assert s.names() == [] and s.get("x") is None
    for i in range(8):
        s.put("net%d" % i, "password%d" % i)
    assert s.names() == ["net7", "net6", "net5", "net4", "net3", "net2"]    # newest first, six
    s.put("net4", "changed pw")
    assert s.names()[0] == "net4" and s.get("net4") == "changed pw" and len(s.nets) == 6
    s.put("open one", "")
    assert s.get("open one") == ""
    assert s.forget("net4") and not s.forget("net4")
    again = S.SavedNetworks(kv)                     # what a restart reads
    assert again.names() == s.names() and again.get("net7") == "password7"
    assert len(kv.text) <= S.BLOB_MAX
    # long names and passwords still fit the blob: the oldest go
    big = S.SavedNetworks(KV())
    for i in range(6):
        big.put(("n%d" % i) * 16, "p" * 63)
    assert len(json.dumps({"version": 1, "nets": big.nets})) <= S.BLOB_MAX


def test_saved_networks_bad_documents():
    for text in (None, "", "not json", "[]", json.dumps({"nets": "x"}),
                 json.dumps({"nets": [1, {"ssid": 5}, {"ssid": "", "password": "x"},
                                      {"ssid": "n" * 40, "password": "x"}]})):
        assert S.SavedNetworks(KV(text)).nets == []
    s = S.SavedNetworks(KV(json.dumps({"nets": [{"ssid": "ok", "password": "12345678"}]})))
    assert s.names() == ["ok"]
    assert S.SavedNetworks(None).put("x", "y") is False     # no store: this session only


def test_helpers():
    assert S.password_ok("12345678") and S.password_ok("p" * 63) and S.password_ok("a b~!@#$%")
    assert not S.password_ok("1234567") and not S.password_ok("p" * 64)
    assert not S.password_ok("caf\u00e9 pass")
    assert [S.bars(r) for r in (None, -40, -55, -60, -70, -85)] == [0, 4, 4, 3, 2, 1]
    assert S.reason_text("wrong_password") == "Wrong password"
    assert S.reason_text("failed", 8) == "Could not join (code 8)"
    assert S.reason_text("failed") == "Could not join"


# ---- the Station service -----------------------------------------------------------------------


@pytest.fixture
def st(tmp_path, monkeypatch):
    IH.fast(monkeypatch)
    app = IH.StubApp(tmp_path)
    return S.Station(app)


def test_join_saves_and_reports_signal(st):
    net = st.net
    assert run(st.connect(IH.WIFI, IH.WIFI_PW))
    assert st.state == "connected" and st.ssid == IH.WIFI and st.error is None
    assert st.rssi() == -50 and st.bars() == 4 and st.ip() == "127.0.0.1"
    assert st.saved.get(IH.WIFI) == IH.WIFI_PW
    # in internal flash, not on the data volume
    assert os.path.exists(os.path.join(st.app.hal.flash_root, "wifi_networks.json"))
    assert not os.path.exists(os.path.join(st.app.root, "c706"))
    st.stop()
    assert st.state == "off" and not net.sta_active and st.rssi() is None
    st.stop()                                       # twice is fine


@pytest.mark.parametrize("case,reason,text", [
    ("wrong", "wrong_password", "Wrong password"),
    ("gone", "no_network", "Network not found"),
    ("noaddr", "no_address", "Joined, but the network gave no address"),
    ("silent", "timeout", "No answer from the network"),
])
def test_join_failures_have_plain_reasons(st, case, reason, text):
    net = st.net
    ssid, pw = IH.WIFI, IH.WIFI_PW
    if case == "wrong":
        pw = "not the password"
    elif case == "gone":
        ssid = "Nowhere"
    elif case == "noaddr":
        net.sta_fail = "no_address"
    elif case == "silent":
        net.join_polls = 10 ** 9
    assert not run(st.connect(ssid, pw, timeout_s=0.2))
    assert st.state == "failed" and st.reason == reason and st.error == text
    assert st.saved.names() == []                   # nothing that did not work is kept
    assert st.rssi() is None


def test_a_failure_the_driver_recovers_from_is_not_reported(st, monkeypatch):
    monkeypatch.setattr(S, "FAIL_GRACE_MS", 200)
    net = st.net
    seq = ["no_network", "no_network", "connecting", "connected"]
    real = net.sta_status
    net.sta_status = lambda: seq.pop(0) if len(seq) > 1 else (seq[0] if seq[0] != "connected"
                                                              else real())
    net.join_polls = 0

    def status():
        v = seq.pop(0) if len(seq) > 1 else seq[0]
        if v == "connected":
            net._sta = "connected"
        return v
    net.sta_status = status
    assert run(st.connect(IH.WIFI, IH.WIFI_PW, timeout_s=2))
    assert st.state == "connected"


def test_auto_connect(st):
    net = st.net
    # nothing saved: the rider chooses
    assert not run(st.auto_connect())
    assert st.state == "idle" and net.scans == 0 and net.sta_active
    # saved but not in range
    st.saved.put("Elsewhere", "12345678")
    assert not run(st.auto_connect())
    assert st.state == "idle" and net.joins == []
    # two saved in range: the stronger one
    net.networks["Second network"] = (-40, "psk", "second pass")
    st.saved.put("Second network", "second pass")
    st.saved.put(IH.WIFI, IH.WIFI_PW)
    assert run(st.auto_connect())
    assert st.ssid == "Second network" and net.joins == ["Second network"]
    assert run(st.auto_connect()) and net.joins == ["Second network"]       # already joined
    # the stronger one refuses the saved password: the next is tried
    st.stop()
    net.joins = []
    net.networks["Second network"] = (-40, "psk", "changed")
    assert run(st.auto_connect())
    assert st.ssid == IH.WIFI and net.joins == ["Second network", IH.WIFI]
    # all saved ones in range fail
    st.stop()
    net.networks[IH.WIFI] = (-50, "psk", "changed too")
    assert not run(st.auto_connect())
    assert st.state == "failed" and st.reason == "wrong_password"


def test_drop_is_noticed(st):
    assert run(st.connect(IH.WIFI, IH.WIFI_PW))
    assert st.check()
    st.net.sta_drop()
    assert not st.check()
    assert st.state == "failed" and st.error == "The Wi-Fi connection dropped"
    assert st.ssid == IH.WIFI                       # kept for the reconnect
    assert run(st.connect(st.ssid))                 # the saved password
    assert st.state == "connected"


def test_stop_during_a_join_ends_it(st):
    st.net.join_polls = 10 ** 9

    async def body():
        t = asyncio.create_task(st.connect(IH.WIFI, IH.WIFI_PW, timeout_s=30))
        await asyncio.sleep(0.05)
        assert st.state == "connecting"
        st.stop()
        return await asyncio.wait_for(t, 2)
    assert run(body()) is False
    assert st.state == "off" and not st.net.sta_active


def test_no_wifi_and_scan_failure(tmp_path, monkeypatch):
    IH.fast(monkeypatch)
    app = IH.StubApp(tmp_path)
    app.hal.net = None
    st = S.Station(app)
    assert not st.available() and not st.start()
    assert st.error == "This device has no Wi-Fi"
    app2 = IH.StubApp(tmp_path)
    app2.hal.net.fail = OSError("no radio")
    st2 = S.Station(app2)
    assert run(st2.scan()) == [] and st2.state == "failed"
    assert st2.error == "Wi-Fi did not start: no radio"
    app2.hal.net.fail = None

    def boom():
        raise OSError("scan failed")
    app2.hal.net.sta_scan = boom
    assert run(st2.scan()) == [] and st2.error == "The search failed: scan failed"


def test_passwords_are_never_logged(st, capsys, monkeypatch):
    from c706.diag import crashlog
    notes = []
    monkeypatch.setattr(crashlog, "record", lambda kind, msg, **kw: notes.append(msg))
    assert run(st.connect(IH.WIFI, IH.WIFI_PW))
    assert not run(st.connect(IH.WIFI, "another wrong one", timeout_s=0.2))
    st.stop()
    out = capsys.readouterr()
    text = out.out + out.err + "\n".join(notes)
    assert notes and IH.WIFI_PW not in text and "another wrong one" not in text
    assert IH.WIFI not in text                      # nor the network's name
