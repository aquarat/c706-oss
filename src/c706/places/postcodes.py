# SPDX-License-Identifier: GPL-3.0-or-later
"""Great Britain postcodes to positions, from a postcode file (<id>.c7p) in
c706/maps (docs/design/postcodes.md; decisions 261230-195500-170,
261230-201000-171, 261230-202000-172).

    r, why = lookup(app.root, "sw1a 1aa")
    r.lat, r.lon     1e-7 degrees
    r.name           "SW1A 1AA" | "SW1A 1AA area" | "SW1A 1 area" | "SW1A area"
    r.kind           "unit" | "sector" | "district"
    why              None, or a key of MESSAGES: "shape", "none", "nodata",
                     or an area code of ABSENT ("BT")

A full postcode gives its own point. The outward code alone ("SW1A"), or
with the sector's digit ("SW1A 1"), gives the postcode of that district or
sector that lies nearest the mean of them all: a real address, so a route
has a road to end at. A postcode the source places only at its sector's
mean is marked and named "<postcode> area".

The file is opened for each lookup and closed again: four reads (the
header, the table of areas, the area's districts, the sector's postcodes),
the largest a few kilobytes, nothing kept between lookups. So a file the
installer has just put there is used at once, and none is open when the
installer replaces one.

Format (little-endian), written by tools/postcodes/build.py:

    header   64 bytes   HEADER_FMT: "C7PC", version, header length, areas,
                        districts, postcodes, offsets of the three tables
                        and of the metadata, bounds (w, s, e, n; 1e-7 deg)
    metadata JSON       id, name, version, source, attribution (the lines
                        the data's licence asks for), licence, licence_url
    areas    8 bytes    2s area ("M ", "EC"), u16 first district, u16 count
    districts 56 bytes  4s outward code ("M1  ", "EC1A"), u32 first postcode,
                        10 x u16 postcodes up to and including sector 0..9,
                        bounds (s, w, n, e), the area point (lat, lon),
                        u8 shift
    postcodes 6 bytes   u16 w0, u16 lat, u16 lon: w0 bits 0-11 the inward
                        code (digit * 400 + letter * 20 + letter, letters
                        counted in INWARD_LETTERS), bit 12 placed at the
                        sector's mean, bit 13 bit 16 of lat, bits 14-15
                        bits 16-17 of lon; lat and lon count
                        (1e-5 degrees << shift) from the district's
                        south-west corner

Areas, districts and each district's postcodes are sorted, so every step is
a search in one small block. Runs on MicroPython 1.29 and CPython 3.11+.
"""

import json
import struct

from c706 import compat

MAGIC = b"C7PC"
VERSION = 1
EXT = ".c7p"
MAPS_DIR = "c706/maps"          # beside the map packs: one entry of the catalogue
HEADER_LEN = 64
HEADER_FMT = "<4sHHHHIIIIII4i"  # 52 bytes, the rest zero
AREA_LEN = 8
AREA_FMT = "<2sHH"
DISTRICT_LEN = 56
DISTRICT_FMT = "<4sI10H6iB"
UNIT_LEN = 6
UNIT_E7 = 100                   # a count is 1e-5 degrees: 1.1 m north, 0.7 m east
F_APPROX = 0x1000
META_MAX = 4096
# the most a table can hold by the shape of a postcode: a damaged file must
# not make a lookup read megabytes (26 * 27 areas; 10 + 100 + 260 districts
# of an area; 400 inward codes of a sector)
AREAS_MAX = 702
DISTRICTS_MAX = 370
SECTOR_MAX = 400

# the letters an inward code is made of (Royal Mail uses no C I K M O V there)
INWARD_LETTERS = "ABDEFGHJLNPQRSTUWXYZ"

# areas with postcodes of this shape that no file of this project holds
ABSENT = {
    "BT": "Northern Ireland postcodes are not included",
    "GY": "Guernsey postcodes are not included",
    "JE": "Jersey postcodes are not included",
    "IM": "Isle of Man postcodes are not included",
}
MESSAGES = {
    "shape": "Not a postcode",
    "none": "No such postcode",
    "nodata": "Install the United Kingdom maps to use postcodes",
}
LICENCE_NAMES = {"OGL-UK-3.0": "OGL v3.0"}      # as Menu > About shows it
HINT = "For example SW1A 1AA, or SW1A"
MAX_LEN = 8                     # "SW1A 1AA"


def message(why):
    """The text for a refusal of lookup()."""
    return ABSENT.get(why) or MESSAGES.get(why) or MESSAGES["none"]


# ---- the text ------------------------------------------------------------------------


def _letter(c):
    return "A" <= c <= "Z"


def _digit(c):
    return "0" <= c <= "9"


def outward_ok(s):
    """True for the shape of an outward code: A9, A99, A9A, AA9, AA99, AA9A."""
    n = len(s)
    if n < 2 or n > 4 or not _letter(s[0]):
        return False
    i = 2 if _letter(s[1]) else 1
    rest = n - i
    if rest < 1 or rest > 2 or not _digit(s[i]):
        return False
    return rest == 1 or _digit(s[i + 1]) or _letter(s[i + 1])


def _inward_ok(s):
    return len(s) == 3 and _digit(s[0]) and _letter(s[1]) and _letter(s[2])


def parse(text):
    """What a typed text can mean: [(outward, inward)] in the order to try,
    inward "" for a district, one digit for a sector, three characters for a
    postcode; None when it has not the shape of any. Case and spaces do not
    matter, except that one space says where the outward code ends."""
    parts = text.upper().split()
    for p in parts:
        for c in p:
            if not (_letter(c) or _digit(c)):
                return None
    s = "".join(parts)
    if s == "GIR0AA":               # the one postcode of its own shape
        return [("GIR", "0AA")]
    if len(parts) == 2 and outward_ok(parts[0]) and \
            (_inward_ok(parts[1]) or (len(parts[1]) == 1 and _digit(parts[1]))):
        return [(parts[0], parts[1])]
    n = len(s)
    if n >= 5:
        if _inward_ok(s[n - 3:]) and outward_ok(s[:n - 3]):
            return [(s[:n - 3], s[n - 3:])]
    out = []
    if outward_ok(s):
        out.append((s, ""))
    if n >= 3 and _digit(s[n - 1]) and outward_ok(s[:n - 1]):
        out.append((s[:n - 1], s[n - 1]))       # "M15": M15, else sector 5 of M1
    return out or None


def area_of(outward):
    """The area an outward code belongs to: its leading letters."""
    return outward[:2] if len(outward) > 1 and _letter(outward[1]) else outward[:1]


def inward_code(inward):
    """The number an inward code is stored as; -1 when no file can hold it."""
    a = INWARD_LETTERS.find(inward[1])
    b = INWARD_LETTERS.find(inward[2])
    if a < 0 or b < 0:
        return -1
    return (ord(inward[0]) - 48) * 400 + a * 20 + b


def inward_text(code):
    return "%d%s%s" % (code // 400, INWARD_LETTERS[(code // 20) % 20], INWARD_LETTERS[code % 20])


# ---- the file ------------------------------------------------------------------------


class Header:
    def __init__(self, b):
        if len(b) < HEADER_LEN or b[:4] != MAGIC:
            raise ValueError("not a postcode file")
        (_m, self.version, hlen, self.n_areas, self.n_districts, self.n_units,
         self.area_off, self.district_off, self.unit_off, self.meta_off, self.meta_len,
         w, s, e, n) = struct.unpack_from(HEADER_FMT, b, 0)
        if self.version != VERSION or hlen != HEADER_LEN:
            raise ValueError("postcode file version %d" % self.version)
        if self.n_areas > AREAS_MAX:
            raise ValueError("postcode file tables")
        self.bounds_e7 = (w, s, e, n)

    def size(self):
        """The length the file must have."""
        return self.unit_off + self.n_units * UNIT_LEN


def read_meta(path):
    """(Header, metadata dict) of a postcode file."""
    f = open(path, "rb")
    try:
        h = Header(f.read(HEADER_LEN))
        if h.meta_len > META_MAX:
            raise ValueError("postcode file metadata")
        f.seek(h.meta_off)
        meta = json.loads(f.read(h.meta_len))
    finally:
        f.close()
    if not isinstance(meta, dict):
        raise ValueError("postcode file metadata")
    return h, meta


def files(root):
    """Paths of the postcode files on the storage whose header reads and
    whose length is right, by name."""
    out = []
    if root is None:
        return out
    d = compat.join(root, MAPS_DIR)
    for name, size in compat.listdir_sizes(d):
        if not name.endswith(EXT):
            continue
        path = compat.join(d, name)
        try:
            f = open(path, "rb")
            try:
                h = Header(f.read(HEADER_LEN))
            finally:
                f.close()
        except (OSError, ValueError):
            continue
        if h.size() == size:
            out.append(path)
    return out


def installed(root):
    return len(files(root)) > 0


def notices(root):
    """[(attribution lines, licence, licence url)] of the installed files."""
    out = []
    for path in files(root):
        try:
            meta = read_meta(path)[1]
        except (OSError, ValueError):
            continue
        a = meta.get("attribution")
        if isinstance(a, str):
            a = [a]
        if not isinstance(a, list) or not a:
            continue
        n = ([str(x) for x in a], str(meta.get("licence", "")), str(meta.get("licence_url", "")))
        if n not in out:
            out.append(n)
    return out


class Result:
    def __init__(self, lat, lon, name, kind, approx=False):
        self.lat = lat
        self.lon = lon
        self.name = name
        self.kind = kind
        self.approx = approx


def _unit(buf, i, lat0, lon0, shift):
    """(inward code, lat, lon, approx) of record i of a block of postcodes."""
    w0, la, lo = struct.unpack_from("<HHH", buf, i * UNIT_LEN)
    la |= ((w0 >> 13) & 1) << 16
    lo |= (w0 >> 14) << 16
    return (w0 & 0xFFF, lat0 + (la << shift) * UNIT_E7, lon0 + (lo << shift) * UNIT_E7,
            (w0 & F_APPROX) != 0)


def _nearest_mean(buf, n, lat0, lon0, shift):
    """The postcode of a block that lies nearest the mean of the block's:
    (lat, lon). Longitude counts as 5/8 of latitude (cos 51 to 60 degrees
    is 0.63 to 0.5), enough to pick one. Bytes are read one by one: no
    object is made per postcode."""
    sla = 0
    slo = 0
    j = 0
    for i in range(n):
        h = buf[j + 1]
        sla += buf[j + 2] | (buf[j + 3] << 8) | (((h >> 5) & 1) << 16)
        slo += buf[j + 4] | (buf[j + 5] << 8) | ((h >> 6) << 16)
        j += UNIT_LEN
    mla = sla // n
    mlo = slo // n
    best = 0
    bd = -1
    j = 0
    for i in range(n):
        h = buf[j + 1]
        # in 16-count steps: the squares stay small integers on the device
        dla = ((buf[j + 2] | (buf[j + 3] << 8) | (((h >> 5) & 1) << 16)) - mla) >> 4
        dlo = (((buf[j + 4] | (buf[j + 5] << 8) | ((h >> 6) << 16)) - mlo) * 5) >> 7
        d = dla * dla + dlo * dlo
        if bd < 0 or d < bd:
            bd = d
            best = i
        j += UNIT_LEN
    u = _unit(buf, best, lat0, lon0, shift)
    return u[1], u[2]


def find_in(path, outward, inward):
    """Look one meaning up in one file. -> Result or None. OSError or
    ValueError when the file cannot be read."""
    f = open(path, "rb")
    try:
        h = Header(f.read(HEADER_LEN))
        # the area
        area = area_of(outward)
        key = (area + " ")[:2].encode()
        f.seek(h.area_off)
        tab = f.read(h.n_areas * AREA_LEN)
        lo = 0
        hi = len(tab) // AREA_LEN
        first = -1
        while lo < hi:
            mid = (lo + hi) // 2
            k = tab[mid * AREA_LEN:mid * AREA_LEN + 2]
            if k == key:
                _k, first, count = struct.unpack_from(AREA_FMT, tab, mid * AREA_LEN)
                break
            if k < key:
                lo = mid + 1
            else:
                hi = mid
        tab = None
        if first < 0 or len(outward) > 4:
            return None
        if count > DISTRICTS_MAX:
            raise ValueError("postcode file tables")
        # the district
        key = (outward + "   ")[:4].encode()
        f.seek(h.district_off + first * DISTRICT_LEN)
        blk = f.read(count * DISTRICT_LEN)
        lo = 0
        hi = len(blk) // DISTRICT_LEN
        d = None
        while lo < hi:
            mid = (lo + hi) // 2
            k = blk[mid * DISTRICT_LEN:mid * DISTRICT_LEN + 4]
            if k == key:
                d = struct.unpack_from(DISTRICT_FMT, blk, mid * DISTRICT_LEN)
                break
            if k < key:
                lo = mid + 1
            else:
                hi = mid
        blk = None
        if d is None:
            return None
        lat0 = d[12]
        lon0 = d[13]
        shift = d[18]
        if inward == "":
            return Result(d[16], d[17], outward + " area", "district", True)
        # the sector's postcodes
        s = ord(inward[0]) - 48
        start = d[1 + s] if s > 0 else 0
        n = d[2 + s] - start
        if n <= 0:
            return None
        if n > SECTOR_MAX:
            raise ValueError("postcode file tables")
        f.seek(h.unit_off + (d[1] + start) * UNIT_LEN)
        buf = f.read(n * UNIT_LEN)
        if len(buf) != n * UNIT_LEN:
            raise ValueError("postcode file is short")
    finally:
        f.close()
    if len(inward) == 1:
        la, lo = _nearest_mean(buf, n, lat0, lon0, shift)
        return Result(la, lo, "%s %s area" % (outward, inward), "sector", True)
    code = inward_code(inward)
    lo = 0
    hi = n
    while lo < hi:
        mid = (lo + hi) // 2
        c = struct.unpack_from("<H", buf, mid * UNIT_LEN)[0] & 0xFFF
        if c == code:
            u = _unit(buf, mid, lat0, lon0, shift)
            name = "%s %s" % (outward, inward)
            return Result(u[1], u[2], name + " area" if u[3] else name, "unit", u[3])
        if c < code:
            lo = mid + 1
        else:
            hi = mid
    return None


def lookup(root, text):
    """(Result, None), or (None, why) with why a key for message()."""
    meanings = parse(text)
    if meanings is None:
        return None, "shape"
    paths = files(root)
    if not paths:
        return None, "nodata"
    for outward, inward in meanings:
        for path in paths:
            try:
                r = find_in(path, outward, inward)
            except (OSError, ValueError):
                continue
            if r is not None:
                return r, None
    area = area_of(meanings[0][0])
    if area in ABSENT:
        return None, area
    return None, "none"
