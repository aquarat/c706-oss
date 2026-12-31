# SPDX-License-Identifier: GPL-3.0-or-later
"""The .c7r route file (docs/design/companion-app.md section 5.1).

Little-endian, sectioned:

    0   4   magic "C7R1"
    4   2   format version (1)
    6   2   section count S
    8   4   file length
    12  4   CRC32 (zlib) of bytes 16..end
    16  S x 12  section table: u32 fourcc, u32 offset, u32 length
    "META"  UTF-8 JSON (name, source, created, distance_m, ascent_m, ...)
    "PNTS"  N x 16: i32 lat, i32 lon (1e-7 deg), u32 distance (dm),
            u16 elevation ((m + 500) x 5, 0xFFFF none), u8 surface, u8 flags
    "CLMB"  K x 16: u32 start index, u32 end index, u16 gain (dm),
            i16 average grade (0.1 %), i16 max grade (0.1 %), u8 category,
            u8 reserved
    "WPTS"  W x 48 (optional): i32 lat, i32 lon (1e-7 deg), u32 distance
            along the route (dm; 0xFFFFFFFF not worked out), u8 type (FIT
            course_point), u8 name length (bytes), u16 reserved (0),
            32 bytes UTF-8 name, zero padded (decision 261229-172445-73)
    (CUES / STRS: not written now; unknown sections are skipped)

RouteData holds a route in arrays (no per-point objects). write() streams
the file in two passes (CRC first) so no whole-file buffer is built; read()
reads PNTS in chunks. This module is the reference encoder: the phone app's
encoder must produce the same bytes for tests/test_route_c7r.py's fixture.
"""

from array import array
import json
import struct

MAGIC = b"C7R1"
VERSION = 1
HDR = 16
SEC = 12
PNT = 16
CLM = 16
WPT = 48
WPT_NAME = 32
WPT_NO_DIST = 0xFFFFFFFF
MAX_WPTS = 64
ELE_NONE = 0xFFFF
CHUNK = 256          # points per read / write chunk

# climb categories in CLMB (u8); score = length (m) x average grade (%)
CAT_NAMES = ("", "Cat 4", "Cat 3", "Cat 2", "Cat 1", "HC")


class FormatError(ValueError):
    pass


def ele_enc(m):
    if m is None:
        return ELE_NONE
    v = int((m + 500.0) * 5.0 + 0.5)
    if v < 0:
        return 0
    if v > 0xFFFE:
        return 0xFFFE
    return v


def ele_dec(v):
    return None if v == ELE_NONE else v * 0.2 - 500.0


def _crc(data, crc=0):
    try:
        import binascii
        return binascii.crc32(data, crc) & 0xFFFFFFFF
    except (ImportError, AttributeError):
        return None


def _fourcc(s):
    return s[0] | (s[1] << 8) | (s[2] << 16) | (s[3] << 24)


class RouteData:
    """A route in arrays: lat, lon (array 'i', 1e-7 deg), dist (array 'i',
    dm from the start), ele (array 'H', encoded), surf, flags (bytearray),
    climbs (list of (start, end, gain_dm, avg_g10, max_g10, category)),
    wpts (list of (lat, lon, dist_dm, type, name)), meta (dict)."""

    def __init__(self, n=0):
        self.n = n
        # bytearray initialisers: a raw copy on CPython and MicroPython (a
        # bytes initialiser is iterated per byte on MicroPython)
        self.lat = array("i", bytearray(4 * n))
        self.lon = array("i", bytearray(4 * n))
        self.dist = array("i", bytearray(4 * n))
        self.ele = array("H", bytearray(2 * n))
        self.surf = bytearray(n)
        self.flags = bytearray(n)
        self.climbs = []
        self.wpts = []
        self.meta = {}

    def has_elevation(self):
        e = self.ele
        for i in range(self.n):
            if e[i] != ELE_NONE:
                return True
        return False

    def elevation(self, i):
        return ele_dec(self.ele[i])

    def distance_m(self):
        return self.dist[self.n - 1] / 10.0 if self.n else 0.0


def _jstr(s):
    out = ['"']
    for ch in s:
        o = ord(ch)
        if ch == '"' or ch == "\\":
            out.append("\\" + ch)
        elif o < 0x20 or o > 0x7E:
            if o > 0xFFFF:
                o -= 0x10000
                out.append("\\u%04x\\u%04x" % (0xD800 + (o >> 10), 0xDC00 + (o & 0x3FF)))
            else:
                out.append("\\u%04x" % o)
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def dumps(v):
    """Canonical JSON: keys sorted, no spaces, non-ASCII escaped, floats
    rounded to ints, so CPython and MicroPython give the same bytes."""
    if v is None:
        return "null"
    if v is True:
        return "true"
    if v is False:
        return "false"
    if isinstance(v, int):
        return "%d" % v
    if isinstance(v, float):
        return "%d" % int(round(v))
    if isinstance(v, str):
        return _jstr(v)
    if isinstance(v, (list, tuple)):
        return "[" + ",".join([dumps(x) for x in v]) + "]"
    if isinstance(v, dict):
        ks = sorted(v.keys())
        return "{" + ",".join([_jstr(str(k)) + ":" + dumps(v[k]) for k in ks]) + "}"
    raise TypeError("cannot encode %r" % (v,))


def _meta_bytes(meta):
    return dumps(meta).encode()


def wpt_name(name):
    """A waypoint name as stored: at most WPT_NAME bytes of UTF-8, cut at a
    character boundary."""
    b = (name or "").encode()
    if len(b) <= WPT_NAME:
        return b
    # drop the last character when it does not fit whole
    j = WPT_NAME
    while j > 0 and (b[j] & 0xC0) == 0x80:
        j -= 1
    return b[:j]


def _wpts_bytes(rd):
    out = bytearray(WPT * len(rd.wpts))
    for i in range(len(rd.wpts)):
        la, lo, d, t, name = rd.wpts[i]
        nb = wpt_name(name)
        struct.pack_into("<iiIBBH", out, i * WPT, la, lo, d, t & 255, len(nb), 0)
        out[i * WPT + 16:i * WPT + 16 + len(nb)] = nb
    return bytes(out)


def _chunks(rd, meta_b):
    """Bytes after the 16-byte header: section table, then the sections."""
    secs = [(b"META", len(meta_b)), (b"PNTS", rd.n * PNT)]
    if rd.climbs:
        secs.append((b"CLMB", len(rd.climbs) * CLM))
    if rd.wpts:
        secs.append((b"WPTS", len(rd.wpts) * WPT))
    off = HDR + SEC * len(secs)
    tab = bytearray(SEC * len(secs))
    for i in range(len(secs)):
        struct.pack_into("<III", tab, i * SEC, _fourcc(secs[i][0]), off, secs[i][1])
        off += secs[i][1]
    yield bytes(tab)
    yield meta_b
    buf = bytearray(PNT * CHUNK)
    i = 0
    n = rd.n
    while i < n:
        k = n - i if n - i < CHUNK else CHUNK
        for j in range(k):
            p = i + j
            struct.pack_into("<iiIHBB", buf, j * PNT, rd.lat[p], rd.lon[p], rd.dist[p],
                             rd.ele[p], rd.surf[p], rd.flags[p])
        yield bytes(buf[:k * PNT]) if k < CHUNK else bytes(buf)
        i += k
    if rd.climbs:
        cb = bytearray(CLM * len(rd.climbs))
        for i in range(len(rd.climbs)):
            c = rd.climbs[i]
            struct.pack_into("<IIHhhBB", cb, i * CLM, c[0], c[1], c[2], c[3], c[4], c[5], 0)
        yield bytes(cb)
    if rd.wpts:
        yield _wpts_bytes(rd)
    return


def _nsec(rd):
    return 2 + (1 if rd.climbs else 0) + (1 if rd.wpts else 0)


def encode(rd):
    """The whole file as bytes (tests and tools; the device uses write())."""
    meta_b = _meta_bytes(rd.meta)
    body = b"".join(list(_chunks(rd, meta_b)))
    crc = _crc(body) or 0
    return struct.pack("<4sHHII", MAGIC, VERSION, _nsec(rd), HDR + len(body), crc) + body


def write(path, rd):
    """Write rd to path (not atomically: write to a temp path and rename)."""
    meta_b = _meta_bytes(rd.meta)
    crc = 0
    total = HDR
    for c in _chunks(rd, meta_b):
        total += len(c)
        v = _crc(c, crc)
        crc = v if v is not None else 0
    f = open(path, "wb")
    try:
        f.write(struct.pack("<4sHHII", MAGIC, VERSION, _nsec(rd), total, crc))
        for c in _chunks(rd, meta_b):
            f.write(c)
    finally:
        f.close()
    return total


def _read_exact(f, n):
    b = f.read(n)
    if b is None or len(b) != n:
        raise FormatError("truncated")
    return b


def read_header(f, size=None):
    """(sections {fourcc: (offset, length)}, crc, total) from an open file at 0."""
    h = _read_exact(f, HDR)
    magic, ver, ns, total, crc = struct.unpack("<4sHHII", h)
    if magic != MAGIC:
        raise FormatError("not a .c7r file")
    if ver != VERSION:
        raise FormatError("unsupported .c7r version %d" % ver)
    if size is not None and total != size:
        raise FormatError("file length %d, header says %d" % (size, total))
    if ns > 64:
        raise FormatError("too many sections")
    tab = _read_exact(f, SEC * ns)
    secs = {}
    for i in range(ns):
        cc, off, ln = struct.unpack_from("<III", tab, i * SEC)
        if off < HDR + SEC * ns or off + ln > total:
            raise FormatError("section out of the file")
        name = bytes((cc & 255, (cc >> 8) & 255, (cc >> 16) & 255, (cc >> 24) & 255))
        secs[name] = (off, ln)
    return secs, crc, total


def check_crc(path, total=None, crc=None):
    """True when the stored CRC matches (or the port has no crc32)."""
    f = open(path, "rb")
    try:
        if crc is None:
            _s, crc, total = read_header(f)
        f.seek(HDR)
        left = total - HDR
        c = 0
        buf = bytearray(4096)
        mv = memoryview(buf)
        while left > 0:
            n = f.readinto(buf)
            if not n:
                return False
            if n > left:
                n = left
            v = _crc(mv[:n], c)
            if v is None:
                return True
            c = v
            left -= n
        return c == crc
    finally:
        f.close()


def read(path, check=True, points=True):
    """RouteData from a file. check: verify the CRC first. points=False reads
    META and CLMB only (index rebuilds)."""
    try:
        import os
        size = os.stat(path)[6]
    except (ImportError, OSError):
        size = None
    f = open(path, "rb")
    try:
        secs, crc, total = read_header(f, size)
        if b"META" not in secs or b"PNTS" not in secs:
            raise FormatError("META or PNTS missing")
        off, ln = secs[b"META"]
        f.seek(off)
        try:
            meta = json.loads(_read_exact(f, ln).decode())
        except ValueError:
            raise FormatError("META is not JSON")
        if not isinstance(meta, dict):
            raise FormatError("META is not an object")
        off, ln = secs[b"PNTS"]
        if ln % PNT:
            raise FormatError("PNTS length")
        n = ln // PNT
        rd = RouteData(n if points else 0)
        rd.meta = meta
        rd.npoints = n
        if points:
            f.seek(off)
            i = 0
            buf = bytearray(PNT * CHUNK)
            mv = memoryview(buf)
            while i < n:
                k = n - i if n - i < CHUNK else CHUNK
                got = f.readinto(mv[:k * PNT])
                if got != k * PNT:
                    raise FormatError("truncated")
                for j in range(k):
                    la, lo, d, e, s, fl = struct.unpack_from("<iiIHBB", buf, j * PNT)
                    p = i + j
                    rd.lat[p] = la
                    rd.lon[p] = lo
                    rd.dist[p] = d
                    rd.ele[p] = e
                    rd.surf[p] = s
                    rd.flags[p] = fl
                i += k
        if b"CLMB" in secs:
            off, ln = secs[b"CLMB"]
            f.seek(off)
            b = _read_exact(f, ln - ln % CLM)
            for i in range(ln // CLM):
                c = struct.unpack_from("<IIHhhBB", b, i * CLM)
                if c[0] < c[1] < n:
                    rd.climbs.append((c[0], c[1], c[2], c[3], c[4], c[5]))
        if b"WPTS" in secs:
            off, ln = secs[b"WPTS"]
            f.seek(off)
            k = ln // WPT
            if k > MAX_WPTS:
                k = MAX_WPTS
            b = _read_exact(f, k * WPT)
            for i in range(k):
                la, lo, d, t, nl, _r = struct.unpack_from("<iiIBBH", b, i * WPT)
                if nl > WPT_NAME:
                    nl = WPT_NAME
                o = i * WPT + 16
                try:
                    name = str(b[o:o + nl], "utf-8")
                except UnicodeError:
                    name = ""
                rd.wpts.append((la, lo, d, t, name))
    finally:
        f.close()
    if check and not check_crc(path, total, crc):
        raise FormatError("CRC mismatch")
    if points:
        d = rd.dist
        for i in range(1, rd.n):
            if d[i] < d[i - 1]:
                raise FormatError("distances go back")
    return rd
