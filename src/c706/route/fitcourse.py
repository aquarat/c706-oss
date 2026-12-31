# SPDX-License-Identifier: GPL-3.0-or-later
"""FIT course (or activity) reader: positions, altitude and distance of the
record messages, and the course name.

    read_fit(f, on_point, on_cpt=None) -> name or None
    on_point(lat_e7, lon_e7, ele_m or None, dist_m or None)
    on_cpt(lat_e7, lon_e7, name or "", type)     course points, when given

Only what a route needs is decoded: global message 20 (record) fields 0
position_lat, 1 position_long (semicircles), 2 altitude (u16, /5 - 500),
5 distance (u32, cm), 78 enhanced_altitude (u32, /5 - 500), and message 31
(course) field 5 name. Definition messages (little or big endian), developer
fields and compressed-timestamp headers are handled; everything else is
skipped by size. Course points (message 32: 2 position_lat, 3 position_long,
5 type, 6 name) go to on_cpt when given; the caller keeps the ones that are
not turns as waypoints (no turn cues, decision 261228-134256-32). The CRC is
not checked (the file came over USB or a checked link).
"""

import struct

_BASE_SIZE = {0x00: 1, 0x01: 1, 0x02: 1, 0x83: 2, 0x84: 2, 0x85: 4, 0x86: 4,
              0x07: 1, 0x88: 4, 0x89: 8, 0x0A: 1, 0x8B: 2, 0x8C: 4, 0x0D: 1,
              0x8E: 8, 0x8F: 8, 0x90: 8}


class FitError(ValueError):
    pass


class _Reader:
    def __init__(self, f, limit):
        self.f = f
        self.left = limit
        self.buf = b""
        self.pos = 0

    def take(self, n):
        if self.pos + n > len(self.buf):
            want = n - (len(self.buf) - self.pos)
            more = self.f.read(max(want, 4096))
            if not more or len(more) < want:
                raise FitError("truncated")
            self.buf = self.buf[self.pos:] + more
            self.pos = 0
        b = self.buf[self.pos:self.pos + n]
        self.pos += n
        self.left -= n
        return b


def _semi_e7(v):
    # semicircles -> 1e-7 degrees, integer arithmetic (exact on 32-bit floats)
    neg = v < 0
    if neg:
        v = -v
    r = (v * 1800000000 + (1 << 30)) >> 31
    return -r if neg else r


def read_fit(f, on_point, on_cpt=None):
    h = f.read(12)
    if len(h) < 12 or h[8:12] != b".FIT":
        raise FitError("not a FIT file")
    hsize = h[0]
    if hsize > 12:
        f.read(hsize - 12)
    data_size = struct.unpack_from("<I", h, 4)[0]
    r = _Reader(f, data_size)
    defs = {}
    name = None
    while r.left > 0:
        hdr = r.take(1)[0]
        if hdr & 0x80:
            local = (hdr >> 5) & 3
            d = defs.get(local)
            if d is None:
                raise FitError("data before its definition")
            _data(r, d, on_point, on_cpt)
            continue
        local = hdr & 15
        if hdr & 0x40:
            fixed = r.take(5)
            big = fixed[1] == 1
            gnum = struct.unpack_from(">H" if big else "<H", fixed, 2)[0]
            nf = fixed[4]
            fields = []
            raw = r.take(3 * nf)
            for i in range(nf):
                fields.append((raw[3 * i], raw[3 * i + 1], raw[3 * i + 2]))
            dev = 0
            if hdr & 0x20:
                nd = r.take(1)[0]
                draw = r.take(3 * nd)
                for i in range(nd):
                    dev += draw[3 * i + 1]
            defs[local] = (gnum, big, fields, dev)
            continue
        d = defs.get(local)
        if d is None:
            raise FitError("data before its definition")
        v = _data(r, d, on_point, on_cpt)
        if v is not None:
            name = v
    return name


def _cpt(r, fields, dev, e, on_cpt):
    lat = lon = None
    kind = 0
    name = ""
    for num, size, base in fields:
        b = r.take(size)
        if num == 2 and size == 4:
            v = struct.unpack(e + "i", b)[0]
            if v != 0x7FFFFFFF:
                lat = v
        elif num == 3 and size == 4:
            v = struct.unpack(e + "i", b)[0]
            if v != 0x7FFFFFFF:
                lon = v
        elif num == 5 and size == 1:
            kind = b[0] if b[0] != 0xFF else 0
        elif num == 6 and base == 0x07:
            s = bytes(b)
            z = s.find(b"\x00")
            if z >= 0:
                s = s[:z]
            try:
                name = s.decode()
            except UnicodeError:
                name = ""
    if dev:
        r.take(dev)
    if lat is not None and lon is not None:
        on_cpt(_semi_e7(lat), _semi_e7(lon), name, kind)


def _data(r, d, on_point, on_cpt=None):
    gnum, big, fields, dev = d
    e = ">" if big else "<"
    if gnum == 32 and on_cpt is not None:
        _cpt(r, fields, dev, e, on_cpt)
        return None
    if gnum != 20 and gnum != 31:
        n = dev
        for fd in fields:
            n += fd[1]
        r.take(n)
        return None
    lat = lon = None
    alt = None
    ealt = None
    dist = None
    name = None
    for num, size, base in fields:
        b = r.take(size)
        if gnum == 31:
            if num == 5 and base == 0x07:
                s = bytes(b)
                z = s.find(b"\x00")
                if z >= 0:
                    s = s[:z]
                try:
                    name = s.decode()
                except UnicodeError:
                    name = None
            continue
        if num == 0 and size == 4:
            v = struct.unpack(e + "i", b)[0]
            if v != 0x7FFFFFFF:
                lat = v
        elif num == 1 and size == 4:
            v = struct.unpack(e + "i", b)[0]
            if v != 0x7FFFFFFF:
                lon = v
        elif num == 2 and size == 2:
            v = struct.unpack(e + "H", b)[0]
            if v != 0xFFFF:
                alt = v / 5.0 - 500.0
        elif num == 78 and size == 4:
            v = struct.unpack(e + "I", b)[0]
            if v != 0xFFFFFFFF:
                ealt = v / 5.0 - 500.0
        elif num == 5 and size == 4:
            v = struct.unpack(e + "I", b)[0]
            if v != 0xFFFFFFFF:
                dist = v / 100.0
    if dev:
        r.take(dev)
    if gnum == 31:
        return name
    if lat is not None and lon is not None:
        on_point(_semi_e7(lat), _semi_e7(lon), ealt if ealt is not None else alt, dist)
    return None
