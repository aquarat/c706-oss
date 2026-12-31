# SPDX-License-Identifier: GPL-3.0-or-later
"""Heart Rate service 0x180D: measurement 0x2A37 parser and client.

Heart Rate Measurement (Bluetooth Heart Rate Service 1.0, public spec):
  flags uint8
    bit 0   heart rate value format: 0 uint8, 1 uint16 (bpm)
    bit 1   sensor contact detected
    bit 2   sensor contact feature supported
    bit 3   energy expended present: uint16 kJ (cumulative)
    bit 4   RR intervals present: one or more uint16 in 1/1024 s
  heart rate (uint8 or uint16), energy (uint16, if flagged), RR... (to the end)

A truncated packet keeps what is complete (heart rate first; an RR interval
needs both bytes); a packet without a whole heart rate value raises ValueError.
Telemetry: `hr` (bpm), `rr` (ms, one put per interval), `bat_hr` via the
battery service. Energy and contact are kept on the client.
"""

from c706.ble import uuids
from c706.ble.client import PRIO_HR, ProfileClient

FLAG_HR16 = 0x01
FLAG_CONTACT = 0x02
FLAG_CONTACT_SUPPORTED = 0x04
FLAG_ENERGY = 0x08
FLAG_RR = 0x10


def parse(data):
    """-> (hr bpm, contact (None = not supported, else bool), energy kJ or None,
    list of RR intervals in ms)."""
    n = len(data)
    if n < 2:
        raise ValueError("short HR measurement")
    f = data[0]
    i = 1
    if f & FLAG_HR16:
        if n < 3:
            raise ValueError("short HR measurement")
        hr = data[1] | (data[2] << 8)
        i = 3
    else:
        hr = data[1]
        i = 2
    contact = None
    if f & FLAG_CONTACT_SUPPORTED:
        contact = bool(f & FLAG_CONTACT)
    energy = None
    if f & FLAG_ENERGY:
        if i + 2 <= n:
            energy = data[i] | (data[i + 1] << 8)
        i += 2
    rr = []
    if f & FLAG_RR:
        while i + 2 <= n:
            v = data[i] | (data[i + 1] << 8)
            rr.append((v * 1000 + 512) >> 10)
            i += 2
    return hr, contact, energy, rr


def build(hr, contact=None, energy=None, rr_1024=()):
    """Measurement bytes (simulator, tests). rr_1024: RR intervals in 1/1024 s."""
    f = 0
    out = bytearray()
    if hr > 255:
        f |= FLAG_HR16
    if contact is not None:
        f |= FLAG_CONTACT_SUPPORTED
        if contact:
            f |= FLAG_CONTACT
    if energy is not None:
        f |= FLAG_ENERGY
    if rr_1024:
        f |= FLAG_RR
    out.append(f)
    if hr > 255:
        out.append(hr & 0xFF)
        out.append(hr >> 8)
    else:
        out.append(hr)
    if energy is not None:
        out.append(energy & 0xFF)
        out.append((energy >> 8) & 0xFF)
    for v in rr_1024:
        out.append(v & 0xFF)
        out.append((v >> 8) & 0xFF)
    return bytes(out)


LOCATIONS = ("Other", "Chest", "Wrist", "Finger", "Hand", "Ear lobe", "Foot")


class HeartRateClient(ProfileClient):
    kind = "hr"
    service = uuids.HEART_RATE
    bat_channel = "bat_hr"

    def __init__(self, conn, gatt, out, wheel_mm=2105, log=None):
        ProfileClient.__init__(self, conn, gatt, out, wheel_mm, log)
        self.hr = None
        self.contact = None
        self.energy_kj = None
        self.location = None
        self.rr_count = 0

    async def setup(self):
        ch = self.char(uuids.HR_MEASUREMENT)
        if ch is None:
            return False
        loc = self.char(uuids.BODY_SENSOR_LOCATION)
        if loc is not None:
            try:
                b = await self.conn.read(loc)
                if b and b[0] < len(LOCATIONS):
                    self.location = LOCATIONS[b[0]]
            except OSError:
                pass
        await self.conn.subscribe(ch, self.value)
        return True

    def value(self, data):
        try:
            hr, contact, energy, rr = parse(data)
        except ValueError:
            self.bad += 1
            return
        self.rx += 1
        self.contact = contact
        if energy is not None:
            self.energy_kj = energy
        if contact is False and hr == 0:
            return               # strap off the skin
        if 0 < hr < 255:
            self.hr = hr
            self.out("hr", hr, PRIO_HR)
        for v in rr:
            if 200 <= v <= 3000:
                self.rr_count += 1
                self.out("rr", v, 0)

    def status(self):
        out = []
        if self.contact is not None:
            out.append(("Skin contact", "Yes" if self.contact else "No"))
        if self.location:
            out.append(("Location", self.location))
        if self.energy_kj is not None:
            out.append(("Energy", "%d kJ" % self.energy_kj))
        return out
