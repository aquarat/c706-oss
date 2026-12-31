# SPDX-License-Identifier: GPL-3.0-or-later
"""The .c7r route file: exact bytes of a small route (the fixture the phone
app's encoder must match), round trips, CRC and structure checks, canonical
META JSON, unknown sections skipped."""

import os
import struct

import pytest

import test_route_helpers as H  # noqa: F401  (sys.path)

from c706.route import c7r

FIXTURE = os.path.join(H.DATA, "tiny.c7r")


def tiny():
    rd = c7r.RouteData(4)
    pts = [(526675000, -6966000, 0, 120.0), (526676000, -6965000, 1371, 121.4),
           (526680000, -6960000, 7542, None), (526690000, -6950000, 22000, 130.2)]
    for i, (la, lo, d, e) in enumerate(pts):
        rd.lat[i] = la
        rd.lon[i] = lo
        rd.dist[i] = d
        rd.ele[i] = c7r.ele_enc(e)
    rd.surf[1] = 1
    rd.flags[2] = 4
    rd.climbs = [(0, 3, 102, 46, 61, 0)]
    rd.meta = {"name": "Tiny \u00e9 route, \"q\"", "source": "gpx", "distance_m": 2200,
               "ascent_m": 10, "descent_m": 0, "bbox": [526675000, -6966000, 526690000, -6950000],
               "cues_quality": "none", "elevation": "source", "created": 1767261600}
    return rd


def test_fixture_bytes_are_stable(tmp_path):
    b = c7r.encode(tiny())
    if os.environ.get("C706_UPDATE_GOLDEN") == "1" or not os.path.exists(FIXTURE):
        os.makedirs(H.DATA, exist_ok=True)
        with open(FIXTURE, "wb") as f:
            f.write(b)
    with open(FIXTURE, "rb") as f:
        assert f.read() == b
    p = tmp_path / "t.c7r"
    c7r.write(str(p), tiny())
    assert p.read_bytes() == b


def test_header_and_sections():
    b = c7r.encode(tiny())
    magic, ver, ns, total, crc = struct.unpack_from("<4sHHII", b)
    assert magic == b"C7R1" and ver == 1 and ns == 3 and total == len(b)
    names = [b[16 + 12 * i:20 + 12 * i] for i in range(ns)]
    assert names == [b"META", b"PNTS", b"CLMB"]
    off, ln = struct.unpack_from("<II", b, 16 + 4)
    meta = b[off:off + ln]
    # canonical: sorted keys, no spaces, non-ASCII escaped
    assert meta.startswith(b'{"ascent_m":10,"bbox":[526675000,-6966000,')
    assert b"\\u00e9" in meta and b'\\"q\\"' in meta and b'":' in meta and b'": ' not in meta


def test_round_trip(tmp_path):
    p = str(tmp_path / "r.c7r")
    c7r.write(p, tiny())
    rd = c7r.read(p)
    t = tiny()
    assert rd.n == 4 and list(rd.lat) == list(t.lat) and list(rd.dist) == list(t.dist)
    assert rd.elevation(2) is None and abs(rd.elevation(1) - 121.4) < 0.11
    assert rd.surf[1] == 1 and rd.flags[2] == 4
    assert rd.climbs == [(0, 3, 102, 46, 61, 0)]
    assert rd.meta["name"] == t.meta["name"]


def test_ele_encoding_limits():
    assert c7r.ele_enc(None) == 0xFFFF and c7r.ele_dec(0xFFFF) is None
    assert c7r.ele_enc(-600) == 0 and c7r.ele_enc(20000) == 0xFFFE
    for m in (-500.0, 0.0, 8848.8, 123.4):
        assert abs(c7r.ele_dec(c7r.ele_enc(m)) - m) <= 0.1


def test_crc_and_structure_errors(tmp_path):
    b = bytearray(c7r.encode(tiny()))
    p = tmp_path / "bad.c7r"
    bad = bytearray(b)
    bad[-20] ^= 0x55
    p.write_bytes(bytes(bad))
    with pytest.raises(c7r.FormatError, match="CRC"):
        c7r.read(str(p))
    p.write_bytes(bytes(b[:-3]))
    with pytest.raises(c7r.FormatError):
        c7r.read(str(p))
    bad = bytearray(b)
    bad[0:4] = b"GPX1"
    p.write_bytes(bytes(bad))
    with pytest.raises(c7r.FormatError, match="not a .c7r"):
        c7r.read(str(p))
    bad = bytearray(b)
    struct.pack_into("<H", bad, 4, 2)
    p.write_bytes(bytes(bad))
    with pytest.raises(c7r.FormatError, match="version"):
        c7r.read(str(p))


def test_unknown_section_is_skipped(tmp_path):
    rd = tiny()
    meta_b = c7r.dumps(rd.meta).encode()
    body = list(c7r._chunks(rd, meta_b))
    # rebuild with an extra "POIS" section at the end
    tab = bytearray(body[0])
    n = len(tab) // 12 + 1
    shift = 12
    newtab = bytearray()
    for i in range(n - 1):
        cc, off, ln = struct.unpack_from("<III", tab, i * 12)
        newtab += struct.pack("<III", cc, off + shift, ln)
    rest = b"".join(body[1:])
    extra = b"hello"
    end = 16 + len(newtab) + 12 + len(rest)
    newtab += struct.pack("<III", c7r._fourcc(b"POIS"), end, len(extra))
    payload = bytes(newtab) + rest + extra
    import binascii
    hdr = struct.pack("<4sHHII", b"C7R1", 1, n, 16 + len(payload), binascii.crc32(payload))
    p = tmp_path / "x.c7r"
    p.write_bytes(hdr + payload)
    got = c7r.read(str(p))
    assert got.n == 4 and got.climbs == rd.climbs


def test_dumps_is_canonical():
    assert c7r.dumps({"b": [1, 2.6], "a": None, "c": True, "d": "x\ny"}) == \
        '{"a":null,"b":[1,3],"c":true,"d":"x\\u000ay"}'
    assert c7r.dumps("\U0001F6B2") == '"\\ud83d\\udeb2"'


def test_meta_only_read(tmp_path):
    p = str(tmp_path / "m.c7r")
    c7r.write(p, tiny())
    rd = c7r.read(p, points=False)
    assert rd.n == 0 and rd.npoints == 4 and rd.meta["distance_m"] == 2200
