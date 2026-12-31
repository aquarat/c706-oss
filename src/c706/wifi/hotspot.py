# SPDX-License-Identifier: GPL-3.0-or-later
"""The Wi-Fi hotspot: an access point with a web app for the phone
(docs/design/wifi-admin.md; decisions 261229-083222-47 .. 261229-083226-47).

    hs = Hotspot(app)          # app.hotspot (made by c706.wifi.screen)
    await hs.start()           # credentials, AP, web server, DNS responder
    hs.stop(reason)            # all of it off, radio off; reason shown on screen
    hs.state                   "off" | "starting" | "on" | "failed"
    hs.ssid, hs.password, hs.url, hs.token, hs.clients, hs.error
    hs.transfer                ["up" | "down", name, done bytes, total] or None
    hs.activity                the last thing that happened ("Received x.gpx")

Every start makes a new password (12 characters from a 32-letter alphabet,
60 bits, shown as three groups of four) and a new API token; neither is ever
logged. The SSID is C706-XXXX from the last two bytes of the AP's MAC
address. The hotspot runs only while its screen is open; it stops by itself
after IDLE_MIN minutes without a request or a key press (not while a route
converts or a transfer runs) and when a ride starts moving again.
"""

from c706 import compat

IDLE_MIN = 10
PW_ALPHABET = "abcdefghijkmnpqrstuvwxyz23456789"     # no l, o, 0, 1
PW_GROUPS = 3
PW_GROUP = 4
TICK_S = 1


def _random(n):
    import os
    return os.urandom(n)


def make_password(rnd=_random):
    """xxxx-xxxx-xxxx from PW_ALPHABET (32 letters: 5 bits each)."""
    b = rnd(PW_GROUPS * PW_GROUP)
    out = []
    for i in range(len(b)):
        if i and i % PW_GROUP == 0:
            out.append("-")
        out.append(PW_ALPHABET[b[i] & 31])
    return "".join(out)


def make_token(rnd=_random):
    return "".join("%02x" % x for x in rnd(16))


def make_ssid(mac):
    if not mac or len(mac) < 2:
        return "C706"
    return "C706-%02X%02X" % (mac[-2], mac[-1])


class Hotspot:
    def __init__(self, app, rnd=_random):
        self.app = app
        self.net = getattr(app.hal, "net", None)
        self.rnd = rnd
        self.state = "off"
        self.ssid = None
        self.password = None
        self.token = None
        self.url = None
        self.error = None
        self.reason = None          # why it last stopped
        self.clients = 0
        self.transfer = None
        self.activity = None
        self.http = None
        self.dns = None
        self.api = None
        self.heap = None            # (before, after) c7rt.heap() around the start
        self.listeners = []         # f(hotspot, event): "on", "off", "failed"
        self._last = 0
        self._task = None
        self._stop_at = None
        self._gen = 0               # start/stop count: a start resumed after a stop sees it

    def available(self):
        return self.net is not None

    # ---- activity ------------------------------------------------------------

    def touch(self):
        self._last = self.app.clock.ticks_ms()
        p = getattr(self.app, "power", None)
        if p is not None and hasattr(p, "keep_awake"):
            p.keep_awake()          # requests keep the auto power-off away

    def note(self, text):
        self.activity = text

    def busy(self):
        nav = getattr(self.app, "nav", None)
        return self.transfer is not None or (nav is not None and nav.busy())

    def idle_left_s(self):
        if self.state != "on":
            return None
        if self.busy():
            return IDLE_MIN * 60
        el = compat.ticks_diff(self.app.clock.ticks_ms(), self._last) // 1000
        left = IDLE_MIN * 60 - el
        return left if left > 0 else 0

    # ---- start / stop ----------------------------------------------------------

    def _emit(self, ev):
        for f in list(self.listeners):
            try:
                f(self, ev)
            except Exception:       # noqa: BLE001 - a listener must not stop the hotspot
                pass

    async def start(self):
        if self.state in ("starting", "on"):
            return True
        net = self.net
        if net is None:
            self.state = "failed"
            self.error = "No Wi-Fi on this device"
            self._emit("failed")
            return False
        self.state = "starting"
        self._gen += 1
        gen = self._gen
        self.error = None
        self.reason = None
        self.activity = None
        self.transfer = None
        before = _heap()            # before the first network.WLAN() (esp_wifi_init)
        self.password = make_password(self.rnd)
        self.token = make_token(self.rnd)
        self.ssid = make_ssid(net.mac())
        try:
            ip = net.ap_start(self.ssid, self.password)
        except (OSError, ValueError, RuntimeError) as e:
            return self._failed("Wi-Fi did not start: %s" % (e,))
        try:
            from c706.wifi.api import Api
            from c706.wifi.http import Server
            self.api = Api(self)
            srv = Server(self.api.handle, log=_log)
            self.http = srv
            await srv.start(net.http_host, net.http_port)
            if self._gen != gen or self.state != "starting":
                # stop() ran while the server was starting (the screen closed at once)
                srv.close()
                self.http = None
                return False
            port = srv.port
            self.url = "http://%s/" % ip if port == 80 else "http://%s:%d/" % (ip, port)
            if getattr(net, "dns_port", None):
                from c706.wifi.dns import Responder
                self.dns = Responder(ip, net.dns_port)
                self.dns.open()
                import asyncio
                asyncio.create_task(self.dns.run())
        except (OSError, ValueError, MemoryError) as e:
            self._teardown()
            return self._failed("Web server did not start: %s" % (e,))
        self.heap = (before, _heap())
        self.state = "on"
        self._last = self.app.clock.ticks_ms()
        _record("wifi: hotspot on (%s), heap %r -> %r" % (self.ssid, before, self.heap[1]))
        import asyncio
        self._task = asyncio.create_task(self._run())
        self._emit("on")
        return True

    def _failed(self, msg):
        self.state = "failed"
        self.error = msg
        self.password = None
        self.token = None
        _record("wifi: " + msg)
        self._emit("failed")
        return False

    def _teardown(self):
        if self.http is not None:
            self.http.close()
            self.http = None
        if self.dns is not None:
            self.dns.stop()
            self.dns = None
        if self.net is not None:
            self.net.ap_stop()

    def stop(self, reason=None):
        """Everything off (web server, DNS, AP and radio). Safe to call twice."""
        if self.state == "off":
            return
        was = self.state
        self.state = "off"
        self._gen += 1
        self._teardown()
        self.reason = reason
        self.password = None
        self.token = None
        self.clients = 0
        self.transfer = None
        t = self._task
        self._task = None
        if t is not None:
            try:
                t.cancel()
            except (RuntimeError, AttributeError):
                pass
        if was == "on":
            _record("wifi: hotspot off (%s)" % (reason or "closed"))
            self._emit("off")

    def stop_soon(self, reason, ms=500):
        """Stop after the current response went out (POST /api/stop)."""
        self._stop_at = (compat.ticks_add(self.app.clock.ticks_ms(), ms), reason)

    # ---- monitor -------------------------------------------------------------------

    def tick(self, now=None):
        """Once a second while on: phones joined, the ride, idle time."""
        if self.state != "on":
            return
        if now is None:
            now = self.app.clock.ticks_ms()
        self.clients = self.net.ap_clients()
        if self._stop_at is not None and compat.ticks_diff(now, self._stop_at[0]) >= 0:
            reason = self._stop_at[1]
            self._stop_at = None
            self.stop(reason)
            return
        if self.app.ride.state == "running":
            self.stop("The ride started moving")
            return
        if self.busy():
            self._last = now
            return
        if compat.ticks_diff(now, self._last) >= IDLE_MIN * 60000:
            self.stop("Stopped after %d minutes without use" % IDLE_MIN)

    async def _run(self):
        import asyncio
        while self.state == "on":
            try:
                self.tick()
            except Exception as e:      # noqa: BLE001 - keep monitoring
                _log("wifi: tick: %r" % (e,))
            await asyncio.sleep(TICK_S)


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
