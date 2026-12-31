# SPDX-License-Identifier: GPL-3.0-or-later
"""Profile clients: the part shared by every BLE sensor profile.

A client sits on one `c706.ble.central.Connection` whose GATT table has been
discovered, subscribes to what it needs in `setup()`, parses values in its
notification callbacks and publishes telemetry through
`out(channel, value, prio)` - the same callback the ANT+ decoders use, so
the sensor manager arbitrates both radios the same way (higher prio wins
while it is fresh; `wheel_revs_delta` adds revolutions to one cumulative
`wheel_revs`).

    cl = make_clients(conn, gatt, out, wheel_mm)    # one per service found
    for c in cl: await c.setup()
    c.tick(now)                                      # about once a second

Battery (0x180F) and device information (0x180A) are handled here too:
`read_info(conn, gatt)` and `Battery`.
"""

from c706.compat import const
from c706.ble import uuids
from c706.ble.central import PROP_NOTIFY, PROP_READ

# Same numbers as c706.devices.ant_profiles, so mixed ANT+/BLE setups compare.
PRIO_FROM_POWER = const(1)   # cadence / speed derived from a power meter
PRIO_SENSOR = const(2)       # dedicated speed / cadence sensor
PRIO_POWER = const(3)        # power meter power
PRIO_HR = const(1)           # a heart-rate sensor (above a trainer's heart rate, prio 0)
PRIO_SILENT = const(-1)      # assumed while the sensor sends nothing (sensors.arbiter.SILENT)

MAX_POWER = const(3000)
MAX_RPM = const(250)
MAX_SPEED = 40.0             # m/s


class ProfileClient:
    kind = "sensor"
    service = None
    bat_channel = None

    def __init__(self, conn, gatt, out, wheel_mm=2105, log=None):
        self.conn = conn
        self.gatt = gatt
        self.out = out
        self.wheel_m = wheel_mm / 1000.0
        self.log = log
        self.rx = 0              # values received
        self.bad = 0             # values that did not parse
        self.last_rx = None

    def _log(self, msg):
        if self.log is not None:
            self.log(msg)

    def char(self, u):
        return self.gatt.char(self.service, u)

    async def setup(self):
        return True

    def tick(self, now):
        pass

    def set_wheel_mm(self, mm):
        self.wheel_m = mm / 1000.0

    def status(self):
        """Values for the sensor detail screen: list of (label, text)."""
        return []


def _str(b):
    try:
        return bytes(b).decode("utf-8").rstrip("\x00").strip()
    except (UnicodeError, ValueError):
        return "".join(chr(x) if 32 <= x < 127 else "?" for x in b).strip()


INFO_CHARS = (
    (uuids.MANUFACTURER_NAME, "manufacturer"),
    (uuids.MODEL_NUMBER, "model"),
    (uuids.SERIAL_NUMBER, "serial"),
    (uuids.HARDWARE_REV, "hw_rev"),
    (uuids.FIRMWARE_REV, "fw_rev"),
    (uuids.SOFTWARE_REV, "sw_rev"),
)


async def read_info(conn, gatt, timeout_ms=2000):
    """Device information strings that the peer offers: dict name -> text."""
    out = {}
    svc = gatt.service(uuids.DEVICE_INFO)
    if svc is None:
        return out
    for u, name in INFO_CHARS:
        ch = svc.char(u)
        if ch is None or not ch.can(PROP_READ):
            continue
        try:
            out[name] = _str(await conn.read(ch, timeout_ms))
        except OSError:
            pass
    return out


def parse_battery(data):
    """Battery Level 0x2A19: uint8 percent (0..100). None when out of range."""
    if len(data) < 1 or data[0] > 100:
        return None
    return data[0]


class Battery:
    """Battery service: read once, then notifications when the peer offers them."""

    def __init__(self, conn, gatt, on_level):
        self.conn = conn
        self.gatt = gatt
        self.on_level = on_level
        self.level = None

    def _value(self, data):
        v = parse_battery(data)
        if v is not None:
            self.level = v
            self.on_level(v)

    async def setup(self):
        ch = self.gatt.char(uuids.BATTERY, uuids.BATTERY_LEVEL)
        if ch is None:
            return False
        if ch.can(PROP_READ):
            try:
                self._value(await self.conn.read(ch))
            except OSError:
                pass
        if ch.can(PROP_NOTIFY):
            try:
                await self.conn.subscribe(ch, self._value)
            except OSError:
                pass
        return True

    async def refresh(self):
        ch = self.gatt.char(uuids.BATTERY, uuids.BATTERY_LEVEL)
        if ch is not None and ch.can(PROP_READ):
            self._value(await self.conn.read(ch))
        return self.level


# ---- profile registry -------------------------------------------------------
#
# Each entry: kind (sensor kind id, also the sensors.json "kind"), label (UI),
# service (the GATT service that makes a device this kind), factory
# (callable(conn, gatt, out, wheel_mm, log) -> ProfileClient, or None for a
# kind that only identifies devices), match (callable(advert) -> bool, for
# devices that do not advertise the service; None = by service UUID), rank
# (lower first when a device offers several kinds: it is listed as the
# lowest-ranked one). Other modules (c706.ble.axs, c706.ble.quarq) call
# register() at import; the sensor manager imports them when they exist.

PROFILES = []


class Profile:
    def __init__(self, kind, label, service, factory, match=None, rank=50, bat_channel=None):
        self.kind = kind
        self.label = label
        self.service = uuids.canon(service) if service is not None else None
        self.factory = factory
        self.match = match
        self.rank = rank
        self.bat_channel = bat_channel


def register(kind, label, service, factory, match=None, rank=50, bat_channel=None):
    """Add (or replace, by kind) a profile. Returns the Profile."""
    p = Profile(kind, label, service, factory, match, rank, bat_channel)
    for i in range(len(PROFILES)):
        if PROFILES[i].kind == kind:
            PROFILES[i] = p
            break
    else:
        PROFILES.append(p)
    PROFILES.sort(key=lambda q: q.rank)
    return p


def profile(kind):
    for p in PROFILES:
        if p.kind == kind:
            return p
    return None


def classify(advert):
    """The Profile an advertiser belongs to (lowest rank that matches), or None."""
    for p in PROFILES:
        if p.match is not None:
            if p.match(advert):
                return p
        elif p.service is not None and p.service in advert.services:
            return p
    return None


def label(kind):
    p = profile(kind)
    return p.label if p is not None else kind


def make_clients(conn, gatt, out, wheel_mm=2105, log=None):
    """A client for every registered profile whose service the table offers."""
    lst = []
    for p in PROFILES:
        if p.factory is None or p.service is None or not gatt.has(p.service):
            continue
        lst.append(p.factory(conn, gatt, out, wheel_mm, log))
    return lst


def _power(conn, gatt, out, wheel_mm, log):
    from c706.ble import cps
    return cps.CyclingPowerClient(conn, gatt, out, wheel_mm, log)


def _csc(conn, gatt, out, wheel_mm, log):
    from c706.ble import csc
    return csc.CscClient(conn, gatt, out, wheel_mm, log)


def _hr(conn, gatt, out, wheel_mm, log):
    from c706.ble import hrs
    return hrs.HeartRateClient(conn, gatt, out, wheel_mm, log)


register("power", "Power", uuids.CYCLING_POWER, _power, rank=10, bat_channel="bat_power")
register("csc", "Speed/cadence", uuids.CSC, _csc, rank=20, bat_channel="bat_speed")
register("hr", "Heart rate", uuids.HEART_RATE, _hr, rank=30, bat_channel="bat_hr")
