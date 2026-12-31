# SPDX-License-Identifier: GPL-3.0-or-later
"""Advertising data: AD structure parser and the merged view of one advertiser.

An advertising (or scan response) payload is a sequence of AD structures
`<len> <type> <len-1 bytes>`. Parsed types: flags 0x01, service UUID lists
0x02..0x07, short / complete name 0x08 / 0x09, TX power 0x0A, service data
0x16 / 0x20 / 0x21, appearance 0x19, manufacturer data 0xFF. A truncated
structure ends the parse (what came before it is kept).

`Advert` merges the advertisement and the scan response of one address;
it is reparsed only when a payload changed, so repeated results for the same
sensor cost a dict lookup and an RSSI update.
"""

from c706.ble import uuids

# adv_type values of the MicroPython scan result IRQ
ADV_IND = 0
ADV_DIRECT_IND = 1
ADV_SCAN_IND = 2
ADV_NONCONN_IND = 3
SCAN_RSP = 4

AD_FLAGS = 0x01
AD_NAME_SHORT = 0x08
AD_NAME = 0x09
AD_TX_POWER = 0x0A
AD_SVC_DATA16 = 0x16
AD_SVC_DATA32 = 0x20
AD_SVC_DATA128 = 0x21
AD_APPEARANCE = 0x19
AD_MANUFACTURER = 0xFF

# appearance values (Bluetooth assigned numbers, category << 6 | sub)
APPEARANCE_HR = 0x0340          # heart rate sensor (0x0341 belt)
APPEARANCE_CYCLING = 0x0480     # cycling: 0x0481 computer, 0x0482 speed, 0x0483 cadence,
                                # 0x0484 power, 0x0485 speed and cadence


def addr_str(addr):
    """6 address bytes (MicroPython order, most significant first) -> 'aa:bb:..'."""
    return ":".join("%02x" % b for b in addr)


def addr_bytes(s):
    """'aa:bb:cc:dd:ee:ff' -> 6 bytes."""
    parts = s.split(":")
    if len(parts) != 6:
        raise ValueError("bad address")
    return bytes(int(p, 16) for p in parts)


def fields(data):
    """Yield (ad_type, payload bytes) for each complete AD structure."""
    i = 0
    n = len(data)
    while i < n:
        ln = data[i]
        if ln == 0:
            break
        if i + 1 + ln > n:
            break
        yield data[i + 1], bytes(data[i + 2:i + 1 + ln])
        i += 1 + ln


def _uuid_list(p, size, out):
    for j in range(0, len(p) - size + 1, size):
        u = uuids.from_le(p[j:j + size])
        if u not in out:
            out.append(u)


class Advert:
    """What one advertiser has sent so far."""

    def __init__(self, addr_type, addr):
        self.addr_type = addr_type
        self.addr = bytes(addr)
        self.key = addr_str(self.addr)
        self.rssi = None
        self.seen_ms = None
        self.connectable = False
        self.adv = b""
        self.rsp = b""
        self.name = None
        self.services = []
        self.appearance = None
        self.tx_power = None
        self.flags = None
        self.manufacturer = []      # [(company id, bytes)]
        self.service_data = []      # [(uuid, bytes)]
        self.count = 0
        self._queued = False        # waiting in the Central's queue

    def update(self, adv_type, data, rssi, now_ms=None):
        """Feed one scan result; returns True when the parsed content changed."""
        self.count += 1
        self.rssi = rssi
        self.seen_ms = now_ms
        if adv_type == SCAN_RSP:
            if data == self.rsp:
                return False
            self.rsp = bytes(data)
        else:
            self.connectable = adv_type in (ADV_IND, ADV_DIRECT_IND)
            if data == self.adv:
                return False
            self.adv = bytes(data)
        self._parse()
        return True

    def _parse(self):
        name = None
        short = None
        svcs = []
        mfr = []
        sdata = []
        self.appearance = None
        self.tx_power = None
        self.flags = None
        for payload in (self.adv, self.rsp):
            for t, p in fields(payload):
                if t == AD_FLAGS and p:
                    self.flags = p[0]
                elif t in (0x02, 0x03):
                    _uuid_list(p, 2, svcs)
                elif t in (0x04, 0x05):
                    _uuid_list(p, 4, svcs)
                elif t in (0x06, 0x07):
                    _uuid_list(p, 16, svcs)
                elif t == AD_NAME:
                    name = _text(p)
                elif t == AD_NAME_SHORT:
                    short = _text(p)
                elif t == AD_TX_POWER and p:
                    self.tx_power = p[0] - 256 if p[0] & 0x80 else p[0]
                elif t == AD_APPEARANCE and len(p) >= 2:
                    self.appearance = p[0] | (p[1] << 8)
                elif t == AD_MANUFACTURER and len(p) >= 2:
                    mfr.append((p[0] | (p[1] << 8), p[2:]))
                elif t == AD_SVC_DATA16 and len(p) >= 2:
                    sdata.append((uuids.from_le(p[0:2]), p[2:]))
                elif t == AD_SVC_DATA32 and len(p) >= 4:
                    sdata.append((uuids.from_le(p[0:4]), p[4:]))
                elif t == AD_SVC_DATA128 and len(p) >= 16:
                    sdata.append((uuids.from_le(p[0:16]), p[16:]))
        self.name = name if name is not None else short
        self.services = svcs
        self.manufacturer = mfr
        self.service_data = sdata
        # service data also says which service a device offers
        for u, _ in sdata:
            if u not in svcs:
                svcs.append(u)

    def has_service(self, u):
        return uuids.canon(u) in self.services

    def matches(self, services=None, names=None):
        """Scan filter: any listed service, or a name starting with any listed prefix.
        No filters: everything matches."""
        if not services and not names:
            return True
        if services:
            for u in services:
                if u in self.services:
                    return True
        if names and self.name:
            for n in names:
                if self.name.startswith(n):
                    return True
        return False


def _text(p):
    try:
        return p.decode("utf-8")
    except (UnicodeError, ValueError):
        return "".join(chr(b) if 32 <= b < 127 else "?" for b in p)


def build(name=None, services=(), appearance=None, flags=0x06, manufacturer=None,
          service_data=()):
    """Advertising payload (for the simulator and tests; later the phone link)."""
    out = bytearray()

    def ad(t, p):
        out.append(len(p) + 1)
        out.append(t)
        out.extend(p)

    if flags is not None:
        ad(AD_FLAGS, bytes((flags,)))
    s16 = bytearray()
    s128 = bytearray()
    for u in services:
        b = uuids.to_le(u)
        if len(b) == 2:
            s16.extend(b)
        else:
            s128.extend(b)
    if s16:
        ad(0x03, s16)
    if s128:
        ad(0x07, s128)
    if appearance is not None:
        ad(AD_APPEARANCE, bytes((appearance & 0xFF, appearance >> 8)))
    for u, d in service_data:
        b = uuids.to_le(u)
        ad(AD_SVC_DATA16 if len(b) == 2 else AD_SVC_DATA128, bytes(b) + bytes(d))
    if manufacturer is not None:
        cid, d = manufacturer
        ad(AD_MANUFACTURER, bytes((cid & 0xFF, cid >> 8)) + bytes(d))
    if name:
        ad(AD_NAME, name.encode("utf-8"))
    return bytes(out)
