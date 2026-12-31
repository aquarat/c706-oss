# SPDX-License-Identifier: GPL-3.0-or-later
"""hal.net on the C706: the ESP32-S3's Wi-Fi as an access point for the
hotspot (docs/design/wifi-admin.md; contract in docs/design/architecture.md,
"HAL contract").

    net = WlanAp()            # touches no radio: network.WLAN is made on first ap_start()
    ip = net.ap_start(ssid, password)   # WPA2-PSK; OSError when Wi-Fi does not start
    net.ap_clients() -> int   # stations joined
    net.ap_stop()             # AP off; with no station interface active this is
                              # esp_wifi_stop(): radio and PHY off
    net.mac() -> bytes | None

The configuration (SSID, password, WPA2) is set before the interface goes
active, so the AP never runs open, not even for a moment. The Wi-Fi driver's
memory stays allocated after ap_stop() (MicroPython never calls
esp_wifi_deinit()); with CONFIG_SPIRAM_TRY_ALLOCATE_WIFI_LWIP most of it is
in PSRAM (decision 261229-083225-47). QEMU has no Wi-Fi: importing this
module and building WlanAp() touch nothing there (the QEMU self-check's
"wifi" step); ap_start() never returns in QEMU (tried 2026-12-29).

Station mode (joining a Wi-Fi network for map downloads,
docs/design/map-install.md), on the same object:

    net.sta_start()               station interface on; OSError when Wi-Fi does
                                  not start or the access point is on
    net.sta_scan() -> [(ssid, rssi dBm, kind)]   blocks about 2 s; strongest
                                  first, one row per name, hidden networks left
                                  out; kind "open" | "psk" | "enterprise"
    net.sta_connect(ssid, password)   begins joining and returns at once: the
                                  access point of that name the last scan
                                  heard strongest (see below), else any
    net.sta_status() -> "off" | "idle" | "connecting" | "connected" |
                        "wrong_password" | "no_network" | "failed"
    net.sta_code                  the driver's reason code behind "failed"
    net.sta_linked() -> bool      joined at radio level (with or without an address)
    net.sta_rssi() -> dBm | None  net.sta_ip() -> str | None
    net.sta_channel() -> int | None   the joined access point's channel
    net.sta_pinned                the join in progress or made names one
                                  access point (the strongest of the scan)
    net.sta_unpin(ssid)           forget the scan's access point for a name:
                                  the next sta_connect() takes any
    net.sta_stop()                leave the network, station off; with the
                                  access point off this is esp_wifi_stop()
    net.set_clock(utc)            the system clock certificate dates are
                                  checked against (mbedtls reads time())

A network of several access points under one name: the driver joins the
first one it hears with the name (its fast scan: the lowest channel), not
the strongest. On the owner's network that was a far access point at -74
dBm on channel 6 with another beside the unit at -50 dBm on channel
11, and a download ran at 14 KB/s instead of 240 (verified on hardware
2026-12-30; docs/design/map-install.md "Speed on a real network", decision
261230-204700-167). sta_scan() therefore remembers the strongest access
point of every name and sta_connect() asks for that one by its address.
The addresses stay in this object and are never logged.

The station and the access point never run together (decision
261230-132500-133: the access point alone leaves 27 KB of internal RAM in the
heavy state): sta_start() refuses while the access point is on, ap_start()
while the station is. The driver keeps no credentials (MicroPython sets
WIFI_STORAGE_RAM); saved networks are c706.wifi.station's. Passwords are
never logged.
"""

AP_IP = "192.168.4.1"
HTTP_PORT = 80
DNS_PORT = 53
MAX_CLIENTS = 2
CHANNEL = 6
START_WAIT_MS = 3000
STA_RECONNECTS = 2          # driver retries per sta_connect() before it reports the reason

# ESP-IDF disconnect reasons MicroPython's WLAN.status() passes through
# (ports/esp32/network_wlan.c): 201, 210-212 no such network; 202 wrong
# password (also given for 205, connection failed); a wrong WPA2 password
# usually ends as 15 (4-way handshake timeout) or 204 (handshake timeout)
_NO_NETWORK = (201, 210, 211, 212)
_WRONG_PASSWORD = (202, 15, 204)
_STAT_IDLE = 1000
_STAT_CONNECTING = 1001
_STAT_GOT_IP = 1010
# authmode of a scan record: 0 open; 1 WEP, 2 WPA, 3 WPA2, 4 WPA/WPA2, 6 WPA3,
# 7 WPA2/WPA3 take a passphrase; the rest (802.1X, WAPI, OWE ...) are not joined
_PSK_MODES = (1, 2, 3, 4, 6, 7)


def scan_rows(recs, aps=None):
    """WLAN.scan() records -> [(ssid, rssi, kind)]: strongest first, one row
    per name (its strongest access point), hidden and undecodable names left
    out. aps: a dict that gets name -> (address, channel) of that access
    point."""
    best = {}
    for r in recs:
        try:
            raw = bytes(r[0])
            ssid = raw.decode()
        except (UnicodeError, ValueError, TypeError, IndexError):
            continue
        if not ssid or "\x00" in ssid:
            continue
        try:
            rssi = int(r[3])
            auth = int(r[4])
        except (ValueError, TypeError, IndexError):
            continue
        kind = "open" if auth == 0 else ("psk" if auth in _PSK_MODES else "enterprise")
        cur = best.get(ssid)
        if cur is None or rssi > cur[1]:
            best[ssid] = (ssid, rssi, kind)
            if aps is not None:
                try:
                    b = bytes(r[1])
                    aps[ssid] = (b, int(r[2])) if len(b) == 6 else None
                except (ValueError, TypeError, IndexError):
                    aps[ssid] = None
    out = list(best.values())
    out.sort(key=lambda t: -t[1])
    return out


class WlanAp:
    http_host = "0.0.0.0"
    http_port = HTTP_PORT
    dns_port = DNS_PORT

    def __init__(self, log=None):
        self.log = log
        self.ip = AP_IP
        self.active = False
        self._ap = None
        self._sta = None
        self.sta_active = False
        self.sta_code = 0
        self.sta_pinned = False
        self._aps = {}              # name -> (address, channel) of its strongest access point

    def _wlan(self):
        if self._ap is None:
            try:
                import network
            except ImportError:
                raise OSError("no network module")
            self._ap = network.WLAN(network.AP_IF)
        return self._ap

    def mac(self):
        try:
            return bytes(self._wlan().config("mac"))
        except (OSError, ValueError, TypeError):
            return None

    def ap_start(self, ssid, password):
        from c706 import compat
        if self.sta_active:
            raise OSError("Wi-Fi is joined to a network")
        ap = self._wlan()           # OSError without a network module
        import network
        sec = getattr(network.WLAN, "SEC_WPA2", None)
        if sec is None:
            sec = getattr(network, "AUTH_WPA2_PSK", 3)
        # all in one config call (one esp_wifi_set_config), before active(True)
        ap.config(ssid=ssid, password=password, security=sec, channel=CHANNEL,
                  max_clients=MAX_CLIENTS, hidden=False)
        ap.active(True)
        t0 = compat.ticks_ms()
        while not ap.active():
            if compat.ticks_diff(compat.ticks_ms(), t0) > START_WAIT_MS:
                self.ap_stop()
                raise OSError("Wi-Fi did not start")
            compat.sleep_ms(20)
        self.active = True
        try:
            self.ip = ap.ifconfig()[0]
        except (OSError, IndexError):
            self.ip = AP_IP
        return self.ip

    def ap_stop(self):
        self.active = False
        if self._ap is None:
            return
        try:
            self._ap.active(False)
        except OSError as e:
            if self.log is not None:
                self.log("wifi: stop: %r" % (e,))

    def ap_clients(self):
        if not self.active or self._ap is None:
            return 0
        try:
            return len(self._ap.status("stations"))
        except (OSError, ValueError, TypeError):
            return 0

    # ---- station ---------------------------------------------------------------

    def _station(self):
        if self._sta is None:
            try:
                import network
            except ImportError:
                raise OSError("no network module")
            self._sta = network.WLAN(network.STA_IF)
        return self._sta

    def sta_start(self):
        from c706 import compat
        if self.active:
            raise OSError("the hotspot is on")
        sta = self._station()
        if self.sta_active:
            return
        sta.active(True)
        t0 = compat.ticks_ms()
        while not sta.active():
            if compat.ticks_diff(compat.ticks_ms(), t0) > START_WAIT_MS:
                self.sta_stop()
                raise OSError("Wi-Fi did not start")
            compat.sleep_ms(20)
        try:
            sta.config(reconnects=STA_RECONNECTS)
        except (OSError, ValueError, TypeError):
            pass
        self.sta_active = True
        self.sta_code = 0

    def sta_scan(self):
        if not self.sta_active:
            raise OSError("station is off")
        aps = {}
        rows = scan_rows(self._sta.scan(), aps)
        self._aps = aps
        return rows

    def sta_connect(self, ssid, password):
        if not self.sta_active:
            raise OSError("station is off")
        sta = self._sta
        self.sta_code = 0
        try:
            sta.disconnect()        # ends a join in progress; the driver's count restarts
        except OSError:
            pass
        # the access point the last scan heard strongest under this name: the
        # driver alone takes the first it hears
        ap = self._aps.get(ssid)
        self.sta_pinned = False
        if ap is not None:
            try:
                if password:
                    sta.connect(ssid, password, bssid=ap[0])
                else:
                    sta.connect(ssid, bssid=ap[0])
                self.sta_pinned = True
                return
            except (TypeError, ValueError):
                pass                # a port without the bssid argument
        if password:
            sta.connect(ssid, password)
        else:
            sta.connect(ssid)

    def sta_unpin(self, ssid):
        self._aps.pop(ssid, None)

    def sta_channel(self):
        if not self.sta_active or self._sta is None or self.sta_rssi() is None:
            return None
        try:
            return int(self._sta.config("channel"))
        except (OSError, ValueError, TypeError):
            return None

    def sta_status(self):
        if not self.sta_active or self._sta is None:
            return "off"
        try:
            st = self._sta.status()
        except (OSError, ValueError, TypeError):
            return "failed"
        if st == _STAT_GOT_IP:
            return "connected"
        if st == _STAT_CONNECTING:
            return "connecting"
        if st == _STAT_IDLE or st is None:
            return "idle"
        self.sta_code = st
        if st in _NO_NETWORK:
            return "no_network"
        if st in _WRONG_PASSWORD:
            return "wrong_password"
        return "failed"

    def sta_linked(self):
        return self.sta_rssi() is not None

    def sta_rssi(self):
        if not self.sta_active or self._sta is None:
            return None
        try:
            return int(self._sta.status("rssi"))
        except (OSError, ValueError, TypeError):
            return None         # not joined to an access point

    def sta_ip(self):
        if not self.sta_active or self._sta is None:
            return None
        try:
            if not self._sta.isconnected():
                return None
            return self._sta.ifconfig()[0]
        except (OSError, IndexError):
            return None

    def sta_stop(self):
        self.sta_active = False
        self.sta_pinned = False
        sta = self._sta
        if sta is None:
            return
        try:
            sta.disconnect()
        except OSError:
            pass
        try:
            sta.active(False)
        except OSError as e:
            if self.log is not None:
                self.log("wifi: station stop: %r" % (e,))

    def set_clock(self, utc):
        """Set the system clock (mbedtls checks certificate dates against it;
        nothing else on the device reads it). False when it cannot be set."""
        try:
            import machine
            import time
            t = time.gmtime(int(utc) - _epoch_offset())
            machine.RTC().datetime((t[0], t[1], t[2], t[6], t[3], t[4], t[5], 0))
            return True
        except (ImportError, OSError, ValueError, OverflowError, AttributeError):
            return False


def _epoch_offset():
    """Seconds from 1970 to the port's time epoch (2000 on the ESP32)."""
    import time
    return 946684800 if time.gmtime(0)[0] == 2000 else 0
