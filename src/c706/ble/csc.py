# SPDX-License-Identifier: GPL-3.0-or-later
"""Cycling Speed and Cadence service 0x1816 (public spec; not yet run against
a real sensor).

CSC Measurement 0x2A5B:
  flags uint8
  bit 0  wheel revolution data: cumulative wheel revolutions uint32,
         last wheel event time uint16 in 1/1024 s
  bit 1  crank revolution data: cumulative crank revolutions uint16,
         last crank event time uint16 in 1/1024 s
CSC Feature 0x2A5C uint16: bit 0 wheel data, bit 1 crank data, bit 2
multiple sensor locations.

Rollover and stop detection: c706.ble.revs. Many sensors stop notifying
while the wheel stands still; the client's 1 Hz tick then reports 0 after
3 s while the link is up, as an assumed value (PRIO_SILENT: it gives way to
a source that measures, and a wheel speed of 0 to GNSS movement; decision
261230-114800-122). Telemetry (prio 2, beats a power meter's values):
`wheel_speed` (m/s, with the sensor's wheel size), `wheel_revs_delta`,
`cadence`; battery as `bat_speed` (or `bat_cadence` for a cadence-only sensor).
"""

from c706.compat import const
from c706.ble import uuids
from c706.ble.central import PROP_READ
from c706.ble.client import MAX_RPM, MAX_SPEED, PRIO_SENSOR, PRIO_SILENT, ProfileClient
from c706.ble.revs import RevCounter

F_WHEEL = const(0x01)
F_CRANK = const(0x02)

FEAT_WHEEL = const(0x01)
FEAT_CRANK = const(0x02)
FEAT_MULTI_LOCATION = const(0x04)


def parse(data):
    """-> (wheel_revs, wheel_time, crank_revs, crank_time); absent parts None.
    A part cut short by the end of the packet is None too."""
    n = len(data)
    if n < 1:
        raise ValueError("empty CSC measurement")
    f = data[0]
    i = 1
    wr = wt = cr = ct = None
    if f & F_WHEEL:
        if i + 6 <= n:
            wr = data[i] | (data[i + 1] << 8) | (data[i + 2] << 16) | (data[i + 3] << 24)
            wt = data[i + 4] | (data[i + 5] << 8)
        i += 6
    if f & F_CRANK:
        if i + 4 <= n:
            cr = data[i] | (data[i + 1] << 8)
            ct = data[i + 2] | (data[i + 3] << 8)
        i += 4
    return wr, wt, cr, ct


def build(wheel=None, crank=None):
    """Measurement bytes: wheel=(revs, time 1/1024 s), crank=(revs, time)."""
    f = 0
    body = bytearray()
    if wheel is not None:
        f |= F_WHEEL
        r, t = wheel
        r &= 0xFFFFFFFF
        body.extend(bytes((r & 0xFF, (r >> 8) & 0xFF, (r >> 16) & 0xFF, (r >> 24) & 0xFF,
                           t & 0xFF, (t >> 8) & 0xFF)))
    if crank is not None:
        f |= F_CRANK
        r, t = crank
        body.extend(bytes((r & 0xFF, (r >> 8) & 0xFF, t & 0xFF, (t >> 8) & 0xFF)))
    return bytes((f,)) + bytes(body)


def parse_feature(data):
    if len(data) < 2:
        raise ValueError("short CSC feature")
    return data[0] | (data[1] << 8)


class CscClient(ProfileClient):
    kind = "csc"
    service = uuids.CSC
    bat_channel = "bat_speed"

    def __init__(self, conn, gatt, out, wheel_mm=2105, log=None):
        ProfileClient.__init__(self, conn, gatt, out, wheel_mm, log)
        self.features = None
        self.wheel = RevCounter(32, 1024, MAX_SPEED)
        self.crank = RevCounter(16, 1024, MAX_RPM / 60.0)
        self.speed = None
        self.cadence = None
        self.has_wheel = False
        self.has_crank = False

    async def setup(self):
        ch = self.char(uuids.CSC_MEASUREMENT)
        if ch is None:
            return False
        feat = self.char(uuids.CSC_FEATURE)
        if feat is not None and feat.can(PROP_READ):
            try:
                self.features = parse_feature(await self.conn.read(feat))
                self.has_wheel = bool(self.features & FEAT_WHEEL)
                self.has_crank = bool(self.features & FEAT_CRANK)
                if self.has_crank and not self.has_wheel:
                    self.bat_channel = "bat_cadence"
            except (OSError, ValueError):
                pass
        await self.conn.subscribe(ch, self.value)
        return True

    def value(self, data):
        try:
            wr, wt, cr, ct = parse(data)
        except ValueError:
            self.bad += 1
            return
        from c706 import compat
        now = compat.ticks_ms()
        self.rx += 1
        self.last_rx = now
        if wr is not None:
            self.has_wheel = True
            rate, dr = self.wheel.update(wr, wt, now)
            if dr:
                self.out("wheel_revs_delta", dr, PRIO_SENSOR)
            if rate is not None:
                self.speed = rate * self.wheel_m
                self.out("wheel_speed", self.speed, PRIO_SENSOR)
        if cr is not None:
            self.has_crank = True
            rate, _ = self.crank.update(cr, ct, now)
            if rate is not None:
                self.cadence = rate * 60.0
                self.out("cadence", self.cadence, PRIO_SENSOR)

    def tick(self, now):
        """Once a second, between notifications: the held rate, then 0 after
        3 s without a new revolution. Nothing was received for these values,
        so they go out as assumed (PRIO_SILENT): they neither hold the
        channel against a sensor that measures nor, for speed, stand against
        GNSS movement (c706.sensors.arbiter)."""
        if not self.conn.connected:
            return
        if self.has_wheel and self.wheel.rate is not None:
            self.wheel.tick(now)
            self.speed = self.wheel.rate * self.wheel_m
            self.out("wheel_speed", self.speed, PRIO_SILENT)
        if self.has_crank and self.crank.rate is not None:
            self.crank.tick(now)
            self.cadence = self.crank.rate * 60.0
            self.out("cadence", self.cadence, PRIO_SILENT)

    def status(self):
        out = []
        parts = []
        if self.has_wheel:
            parts.append("speed")
        if self.has_crank:
            parts.append("cadence")
        if parts:
            out.append(("Measures", " and ".join(parts)))
        return out
