# SPDX-License-Identifier: GPL-3.0-or-later
"""Joining a Wi-Fi network (station mode) and the saved networks
(docs/design/map-install.md; decision 261230-132500-133).

    st = station(app)              # app.station, made on first use
    rows = await st.scan()         # [(ssid, rssi, kind, saved)] strongest first
    ok = await st.connect(ssid, password)     # joins; saved when it worked
    ok = await st.auto_connect()   # the strongest saved network in range
    st.state                       "off" | "scanning" | "connecting" | "connected" | "failed"
    st.ssid, st.error (text for the rider), st.reason ("wrong_password" ...)
    st.rssi(), st.ip(), st.bars()  # signal: dBm, 0..4 bars
    st.channel()                   # the joined access point's channel
    st.stop()                      # leaves the network; radio off
    st.saved                       SavedNetworks: names(), get(ssid), put(), forget()

A name with several access points: hal.net joins the one the last scan
heard strongest (decision 261230-204700-167); when that one does not answer,
connect() tries once more with any access point of the name.

The station never runs with the hotspot (hal.net refuses, and so does
start()). Saved networks, with their passwords, are kept in the ESP32's NVS
partition (namespace "c706wifi", one blob; a file under hal.flash_root in
the simulator), not on the eMMC with the logs and rides, and are never
logged or shown in full.
"""

import json

from c706 import compat

CONNECT_S = 20              # one join attempt, to an address
POLL_MS = 250
FAIL_GRACE_MS = 4000        # a failure status must last this long (the driver retries)
MAX_SAVED = 6
NVS_NAMESPACE = "c706wifi"
NVS_KEY = "nets"
BLOB_MAX = 1536
FILE_NAME = "wifi_networks.json"
SSID_MAX = 32
PASSWORD_MIN = 8            # WPA2 passphrase: 8..63 printable ASCII characters
PASSWORD_MAX = 63

REASONS = {
    "wrong_password": "Wrong password",
    "no_network": "Network not found",
    "no_address": "Joined, but the network gave no address",
    "timeout": "No answer from the network",
    "hotspot": "Stop the Wi-Fi hotspot first",
    "no_wifi": "This device has no Wi-Fi",
    "unsupported": "This kind of network is not supported",
}


def reason_text(reason, code=0):
    t = REASONS.get(reason)
    if t is not None:
        return t
    if code:
        return "Could not join (code %d)" % code
    return "Could not join"


def password_ok(password):
    """A WPA passphrase the driver takes: 8..63 printable ASCII characters."""
    n = len(password)
    if n < PASSWORD_MIN or n > PASSWORD_MAX:
        return False
    for ch in password:
        if not 32 <= ord(ch) <= 126:
            return False
    return True


def bars(rssi):
    """Signal strength as 0..4 bars."""
    if rssi is None:
        return 0
    if rssi >= -55:
        return 4
    if rssi >= -67:
        return 3
    if rssi >= -78:
        return 2
    return 1


def open_kv(hal=None, log=None):
    """Where the saved networks live: NVS on the C706, a file under
    hal.flash_root in the simulator, None (this session only) otherwise."""
    from c706.ble.bonds import FileKV, NvsKV
    try:
        import esp32
        if hasattr(esp32, "NVS"):
            return NvsKV(NVS_NAMESPACE, NVS_KEY)
    except (ImportError, OSError) as e:
        if log is not None and not isinstance(e, ImportError):
            log("wifi: NVS unavailable: %r" % (e,))
    root = getattr(hal, "flash_root", None) if hal is not None else None
    if root:
        return FileKV(compat.join(root, FILE_NAME))
    return None


class SavedNetworks:
    """Networks the rider joined, newest first: [{"ssid", "password"}]."""

    def __init__(self, kv=None):
        self.kv = kv
        self.nets = []
        # which group of root certificates the map server's chain checked
        # against last time (c706.wifi.client.trust_group): a hint, not a secret
        self.root = 0
        self.save_errors = 0
        self.load()

    def _doc(self):
        d = {"version": 1, "nets": self.nets}
        if self.root:
            d["root"] = self.root
        return json.dumps(d)

    def load(self):
        self.nets = []
        self.root = 0
        if self.kv is None:
            return
        try:
            d = json.loads(self.kv.read() or "{}")
        except (ValueError, OSError):
            return
        if isinstance(d, dict) and isinstance(d.get("root"), int) and d["root"] > 0:
            self.root = d["root"]
        lst = d.get("nets") if isinstance(d, dict) else None
        if not isinstance(lst, list):
            return
        for e in lst:
            if not isinstance(e, dict):
                continue
            s = e.get("ssid")
            p = e.get("password", "")
            if isinstance(s, str) and s and len(s) <= SSID_MAX and isinstance(p, str) \
                    and len(self.nets) < MAX_SAVED:
                self.nets.append({"ssid": s, "password": p})

    def save(self):
        if self.kv is None:
            return False
        try:
            self.kv.write(self._doc())
            return True
        except (OSError, ValueError):
            self.save_errors += 1
            return False

    def names(self):
        return [e["ssid"] for e in self.nets]

    def get(self, ssid):
        """The saved password ("" for an open network), None when not saved."""
        for e in self.nets:
            if e["ssid"] == ssid:
                return e["password"]
        return None

    def put(self, ssid, password):
        """Save (or move to the front); the oldest goes when the list is full."""
        self.nets = [e for e in self.nets if e["ssid"] != ssid]
        self.nets.insert(0, {"ssid": ssid, "password": password or ""})
        while len(self.nets) > MAX_SAVED:
            self.nets.pop()
        while len(self.nets) > 1 and len(self._doc()) > BLOB_MAX:
            self.nets.pop()
        return self.save()

    def forget(self, ssid):
        n = len(self.nets)
        self.nets = [e for e in self.nets if e["ssid"] != ssid]
        if len(self.nets) != n:
            self.save()
            return True
        return False


def station(app):
    st = getattr(app, "station", None)
    if st is None:
        st = Station(app)
        app.station = st
    return st


class Station:
    def __init__(self, app, kv=None):
        self.app = app
        self.net = getattr(app.hal, "net", None)
        if kv is None:
            kv = open_kv(app.hal, _log)
        self.saved = SavedNetworks(kv)
        self.state = "off"
        self.ssid = None
        self.error = None
        self.reason = None
        self.found = []             # the last scan: [(ssid, rssi, kind, saved)]
        self.heap = None            # (before, after) c7rt.heap() around the first start
        self._gen = 0               # stop() during a join ends it

    def available(self):
        return self.net is not None and hasattr(self.net, "sta_start")

    # ---- radio -------------------------------------------------------------------

    def _fail(self, reason, code=0):
        self.state = "failed"
        self.reason = reason
        self.error = reason_text(reason, code)
        return False

    def start(self):
        """Station interface on. False (state "failed") when it cannot."""
        if not self.available():
            return self._fail("no_wifi")
        hs = getattr(self.app, "hotspot", None)
        if hs is not None and hs.state in ("starting", "on"):
            return self._fail("hotspot")
        if getattr(self.net, "sta_active", False):
            return True
        before = _heap()
        try:
            self.net.sta_start()
        except (OSError, ValueError, RuntimeError) as e:
            self.state = "failed"
            self.reason = "start"
            self.error = "Wi-Fi did not start: %s" % (e,)
            _record("wifi: station: " + self.error)
            return False
        self.heap = (before, _heap())
        _record("wifi: station on, heap %r -> %r" % (before, self.heap[1]))
        if self.state in ("off", "failed"):
            self.state = "idle"
        return True

    def stop(self):
        """Leave the network; station and radio off. Safe to call twice."""
        self._gen += 1
        was = self.state
        self.state = "off"
        self.ssid = None
        if self.available():
            try:
                self.net.sta_stop()
            except (OSError, ValueError, RuntimeError) as e:
                _log("wifi: station stop: %r" % (e,))
        if was not in ("off", "failed"):
            _record("wifi: station off")

    def rssi(self):
        if self.state != "connected":
            return None
        return self.net.sta_rssi()

    def bars(self):
        return bars(self.rssi())

    def ip(self):
        if self.state != "connected":
            return None
        return self.net.sta_ip()

    def channel(self):
        """The joined access point's channel, None when not joined or the
        HAL does not say."""
        f = getattr(self.net, "sta_channel", None)
        if self.state != "connected" or f is None:
            return None
        return f()

    def check(self):
        """Still joined? Updates state ("connected" -> "failed" on a drop)."""
        if self.state != "connected":
            return False
        if self.net.sta_status() == "connected":
            return True
        self._fail("lost")
        self.error = "The Wi-Fi connection dropped"
        return False

    # ---- scan and join ---------------------------------------------------------------

    async def scan(self):
        """Networks in range; [] with state "failed" when the scan fails. The
        driver's scan blocks for about two seconds."""
        import asyncio
        if not self.start():
            return []
        prev = self.state
        self.state = "scanning"
        await asyncio.sleep(0.05)        # a frame with "Searching" before the blocking call
        try:
            rows = self.net.sta_scan()
        except (OSError, ValueError, RuntimeError) as e:
            self.state = "failed"
            self.reason = "scan"
            self.error = "The search failed: %s" % (e,)
            return []
        names = self.saved.names()
        self.found = [(r[0], r[1], r[2], r[0] in names) for r in rows]
        self.state = prev if prev == "connected" else "idle"
        return self.found

    async def connect(self, ssid, password=None, save=True, timeout_s=CONNECT_S):
        """Join ssid (password None: the saved one). True when joined with an
        address; otherwise state "failed" with reason and error set."""
        if not self.start():
            return False
        if password is None:
            password = self.saved.get(ssid) or ""
        self._gen += 1
        gen = self._gen
        self.state = "connecting"
        self.ssid = ssid
        self.error = None
        self.reason = None
        net = self.net
        while True:
            try:
                net.sta_connect(ssid, password)
            except (OSError, ValueError, RuntimeError) as e:
                self.state = "failed"
                self.reason = "start"
                self.error = "Could not join: %s" % (e,)
                return False
            ok = await self._joined(gen, timeout_s)
            if ok is None:
                return False            # stopped, or another join started
            if ok:
                break
            # the join named the access point the last scan heard strongest
            # (hal.net): when that one is gone, any access point of the name
            if (self.reason in ("no_network", "timeout") and getattr(net, "sta_pinned", False)
                    and hasattr(net, "sta_unpin")):
                net.sta_unpin(ssid)
                self.state = "connecting"
                self.error = None
                self.reason = None
                continue
            return False
        self.state = "connected"
        ch = getattr(net, "sta_channel", None)
        _record("wifi: joined a network, signal %r dBm, channel %r"
                % (net.sta_rssi(), ch() if ch is not None else None))
        if save:
            self.saved.put(ssid, password)
        return True

    async def _joined(self, gen, timeout_s):
        """Wait for the join begun by sta_connect(): True with an address,
        False with state "failed" (reason and error set), None when stop()
        or another join took over."""
        import asyncio
        net = self.net
        t0 = compat.ticks_ms()
        bad = None                      # (status, since): a failure the driver reports
        while True:
            await asyncio.sleep(POLL_MS / 1000)
            if self._gen != gen:
                return None
            st = net.sta_status()
            now = compat.ticks_ms()
            if st == "connected":
                return True
            if st in ("wrong_password", "no_network", "failed"):
                # the driver reports "not found" and "wrong password" while it
                # still retries: believed once it has lasted FAIL_GRACE_MS
                if bad is None or bad[0] != st:
                    bad = (st, now)
                if compat.ticks_diff(now, bad[1]) >= FAIL_GRACE_MS:
                    return self._fail(st, getattr(net, "sta_code", 0))
            else:
                bad = None
            if compat.ticks_diff(now, t0) >= timeout_s * 1000:
                if bad is not None:
                    return self._fail(bad[0], getattr(net, "sta_code", 0))
                return self._fail("no_address" if net.sta_linked() else "timeout")

    async def auto_connect(self):
        """Join the strongest saved network in range. False with state
        "idle" when there is none (the rider chooses one), "failed" when the
        saved ones in range did not work."""
        if self.state == "connected" and self.check():
            return True
        if not self.saved.nets:
            if self.start():
                self.state = "idle"
            return False
        rows = await self.scan()
        if self.state == "failed":
            return False
        tried = False
        for r in rows:
            if not r[3]:
                continue
            tried = True
            if await self.connect(r[0], None, save=False):
                self.saved.put(r[0], self.saved.get(r[0]) or "")    # newest first
                return True
            if self.state == "off":
                return False
        if not tried:
            self.state = "idle"
        return False


def _heap():
    try:
        import c7rt
        h = c7rt.heap()
        return None if h is None else tuple(h)
    except (ImportError, AttributeError):
        return None


def _log(msg):
    print(msg)
    try:
        from c706.diag import evlog
        evlog.log(msg)
    except ImportError:
        pass


def _record(msg):
    try:
        from c706.diag import crashlog
        crashlog.record("note", msg)
    except Exception:       # noqa: BLE001
        pass
