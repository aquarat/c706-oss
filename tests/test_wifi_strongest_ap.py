# SPDX-License-Identifier: GPL-3.0-or-later
"""The station joins the access point of a name that the scan heard
strongest (decision 261230-204700-167; docs/design/map-install.md, "Wi-Fi
station" and "Speed on a real network"): c706.hal.net over a stand-in
network module remembers it at a scan and names it by its address, forgets
it, and joins any access point of the name when the port's connect() has no
such argument or no scan heard the name; c706.wifi.station falls back when
the named one does not answer, reports the channel, and logs the signal and
the channel but neither a name nor an address."""

import asyncio
import sys
import types

import pytest

import install_helpers as IH
from c706.wifi import station as S


def run(coro):
    return asyncio.run(coro)


# ---- joining the strongest access point of a name -------------------------------------------

NEAR = b"\x02\x00\x00\x00\x00\x0b"
FAR = b"\x02\x00\x00\x00\x00\x06"


class FakeWlan:
    """network.WLAN with the bssid argument, as the ESP32 port has it."""
    scan_result = []
    calls = []
    channel = 11
    kwargs = True

    def __init__(self, idx):
        self.idx = idx
        self._active = False
        self.connected = False

    def active(self, v=None):
        if v is None:
            return self._active
        self._active = v

    def config(self, *a, **kw):
        if a == ("channel",):
            return FakeWlan.channel
        return None

    def scan(self):
        return list(FakeWlan.scan_result)

    def connect(self, *a, **kw):
        if kw and not FakeWlan.kwargs:
            raise TypeError("unexpected keyword argument")
        FakeWlan.calls.append((a, kw))

    def disconnect(self):
        pass

    def status(self, what=None):
        if what == "rssi":
            if not self.connected:
                raise OSError("not connected")
            return -50
        return 1010 if self.connected else 1001

    def isconnected(self):
        return self.connected

    def ifconfig(self):
        return ("192.168.1.77", "255.255.255.0", "192.168.1.1", "192.168.1.1")


@pytest.fixture
def wlan(monkeypatch):
    mod = types.ModuleType("network")
    mod.WLAN = FakeWlan
    mod.AP_IF = 1
    mod.STA_IF = 0
    FakeWlan.calls = []
    FakeWlan.kwargs = True
    FakeWlan.channel = 11
    # the owner's network: one name, the far access point on the lower channel
    # (the driver's own scan would take it), the near one on channel 11
    FakeWlan.scan_result = [(b"Home", FAR, 6, -74, 6, False),
                            (b"Other", b"\x02\x00\x00\x00\x00\x33", 6, -73, 3, False),
                            (b"Home", NEAR, 11, -50, 6, False),
                            (b"Open", b"\x02\x00\x00\x00\x00\x44", 1, -60, 0, False)]
    monkeypatch.setitem(sys.modules, "network", mod)
    from c706.hal.net import WlanAp
    net = WlanAp()
    net.sta_start()
    return net


def test_scan_remembers_the_strongest_access_point_of_each_name():
    from c706.hal.net import scan_rows
    aps = {}
    rows = scan_rows(FakeWlan.scan_result or [(b"Home", FAR, 6, -74, 6, False),
                                              (b"Home", NEAR, 11, -50, 6, False)], aps)
    assert rows[0][:2] == ("Home", -50)
    assert aps["Home"] == (NEAR, 11)
    # a record without a usable address: the name is joined without one
    aps = {}
    scan_rows([(b"Odd", b"\x01\x02", 3, -40, 3, False)], aps)
    assert aps == {"Odd": None}


def test_join_names_the_strongest_access_point(wlan):
    net = wlan
    assert net.sta_scan()[0] == ("Home", -50, "psk")
    net.sta_connect("Home", "secret pass")
    assert FakeWlan.calls[-1] == (("Home", "secret pass"), {"bssid": NEAR})
    assert net.sta_pinned
    net.sta_connect("Open", "")
    assert FakeWlan.calls[-1] == (("Open",), {"bssid": b"\x02\x00\x00\x00\x00\x44"})
    # a name the scan did not hear: any access point
    net.sta_connect("Elsewhere", "password1")
    assert FakeWlan.calls[-1] == (("Elsewhere", "password1"), {}) and not net.sta_pinned
    # forgotten: any access point of the name
    net.sta_unpin("Home")
    net.sta_connect("Home", "secret pass")
    assert FakeWlan.calls[-1] == (("Home", "secret pass"), {}) and not net.sta_pinned
    # a new scan names it again
    net.sta_scan()
    net.sta_connect("Home", "secret pass")
    assert FakeWlan.calls[-1][1] == {"bssid": NEAR}
    net.sta_stop()
    assert not net.sta_pinned


def test_join_without_a_scan_or_on_a_port_without_the_argument(wlan):
    net = wlan
    net.sta_connect("Home", "secret pass")          # no scan yet
    assert FakeWlan.calls[-1] == (("Home", "secret pass"), {}) and not net.sta_pinned
    net.sta_scan()
    FakeWlan.kwargs = False                         # network.WLAN.connect without bssid
    net.sta_connect("Home", "secret pass")
    assert FakeWlan.calls[-1] == (("Home", "secret pass"), {}) and not net.sta_pinned


def test_channel_of_the_joined_access_point(wlan):
    net = wlan
    assert net.sta_channel() is None                # not joined
    net._sta.connected = True
    assert net.sta_channel() == 11
    net.sta_stop()
    assert net.sta_channel() is None


class PinNet:
    """hal.net's station half with two access points under one name: the
    strongest is named by sta_connect() until sta_unpin()."""

    def __init__(self, near_answers=True):
        self.sta_active = False
        self.sta_code = 0
        self.sta_pinned = False
        self.near_answers = near_answers
        self.pins = {}
        self.joins = []             # (name, pinned)
        self.st = "off"
        self.ap = None

    def sta_start(self):
        self.sta_active = True
        self.st = "idle"

    def sta_scan(self):
        self.pins = {IH.WIFI: "near"}
        return [(IH.WIFI, -50, "psk")]

    def sta_connect(self, ssid, password):
        pin = self.pins.get(ssid)
        self.sta_pinned = pin is not None
        self.joins.append((ssid, self.sta_pinned))
        if pin is not None and not self.near_answers:
            self.st = "no_network"
            self.sta_code = 201
            return
        self.ap = pin or "far"
        self.st = "connected"

    def sta_unpin(self, ssid):
        self.pins.pop(ssid, None)

    def sta_status(self):
        return self.st if self.sta_active else "off"

    def sta_linked(self):
        return self.st == "connected"

    def sta_rssi(self):
        if self.st != "connected":
            return None
        return -50 if self.ap == "near" else -74

    def sta_channel(self):
        if self.st != "connected":
            return None
        return 11 if self.ap == "near" else 6

    def sta_ip(self):
        return "192.168.1.77" if self.st == "connected" else None

    def sta_stop(self):
        self.sta_active = False
        self.sta_pinned = False
        self.st = "off"


def test_station_joins_the_strongest_and_logs_signal_and_channel(tmp_path, monkeypatch):
    IH.fast(monkeypatch)
    notes = []
    monkeypatch.setattr(S, "_record", notes.append)
    net = PinNet()
    st = S.Station(IH.StubApp(tmp_path, net))
    st.saved.put(IH.WIFI, IH.WIFI_PW)
    assert run(st.auto_connect())
    assert net.joins == [(IH.WIFI, True)] and net.ap == "near"
    assert st.rssi() == -50 and st.channel() == 11
    assert "wifi: joined a network, signal -50 dBm, channel 11" in notes
    # neither the name nor the password is in what was logged
    assert not [n for n in notes if IH.WIFI in n or IH.WIFI_PW in n]
    st.stop()
    assert st.channel() is None


def test_station_falls_back_when_the_strongest_is_gone(tmp_path, monkeypatch):
    IH.fast(monkeypatch)
    net = PinNet(near_answers=False)
    st = S.Station(IH.StubApp(tmp_path, net))
    st.saved.put(IH.WIFI, IH.WIFI_PW)
    assert run(st.auto_connect())
    # the named access point did not answer: once more with any of the name
    assert net.joins == [(IH.WIFI, True), (IH.WIFI, False)]
    assert st.state == "connected" and net.ap == "far" and st.channel() == 6


def test_station_wrong_password_is_not_tried_again_unpinned(tmp_path, monkeypatch):
    IH.fast(monkeypatch)
    net = PinNet()

    def refuse(ssid, password):
        net.sta_pinned = True
        net.joins.append((ssid, True))
        net.st = "wrong_password"
    net.sta_connect = refuse
    st = S.Station(IH.StubApp(tmp_path, net))
    assert not run(st.connect(IH.WIFI, "not the password", timeout_s=0.3))
    assert st.reason == "wrong_password" and len(net.joins) == 1


def test_station_without_a_channel_in_the_hal(tmp_path, monkeypatch):
    IH.fast(monkeypatch)
    net = PinNet()
    del PinNet.sta_channel
    try:
        st = S.Station(IH.StubApp(tmp_path, net))
        assert run(st.connect(IH.WIFI, IH.WIFI_PW))
        assert st.channel() is None
    finally:
        PinNet.sta_channel = lambda self: (None if self.st != "connected"
                                           else (11 if self.ap == "near" else 6))
