# SPDX-License-Identifier: GPL-3.0-or-later
"""MicroPython gate for postcodes: run by tests/test_build_mpunix.py under
the unix port (plain asserts, no pytest; 32-bit floats, small integers of
31 bits). c706.places.postcodes reads the committed made-up table
(tests/data/postcodes/test.c7p, written by tests/postcode_helpers.py) with
integers only and gives the positions the CPython tests check
(tests/test_postcodes.py)."""

import sys

_here = __file__.rsplit("/", 1)[0] if "/" in __file__ else "."
_root = _here.rsplit("/", 2)[0] if _here.count("/") >= 2 else "../.."
if _root + "/src" not in sys.path:      # pytest on CPython also collects this file
    sys.path.append(_root + "/src")

from c706.places import postcodes as P  # noqa: E402

FILE = _root + "/tests/data/postcodes/test.c7p"


def _find(text):
    for o, i in P.parse(text):
        r = P.find_in(FILE, o, i)
        if r is not None:
            return r
    return None


def test_header_and_metadata():
    h, meta = P.read_meta(FILE)
    assert (h.n_areas, h.n_districts, h.n_units) == (9, 15, 31)
    assert meta["id"] == "gb" and meta["licence"] == "OGL-UK-3.0"
    assert h.bounds_e7 == (-75000000, 514995000, -130000, 582000000)
    f = open(FILE, "rb")
    f.seek(0, 2)
    assert f.tell() == h.size()
    f.close()


def test_full_postcodes():
    for text, lat, lon in (("SW1A 1AA", 515014000, -1419000), ("sw1a1aa", 515014000, -1419000),
                           (" sw1a  1aa ", 515014000, -1419000), ("W1A 1AA", 515186000, -1438000),
                           ("M1 1AE", 534835000, -22312000), ("EC1A 1BB", 515246000, -1120000),
                           ("e1w1aa", 515070000, -650000), ("EH99 1SP", 559519000, -31751000),
                           ("ZZ1 9ZZ", 570200000, -50400000)):
        r = _find(text)
        assert r is not None and (r.lat, r.lon) == (lat, lon), text
        assert r.kind == "unit" and not r.approx
    r = _find("ZZ1 2AB")
    assert r.name == "ZZ1 2AB area" and r.approx
    # a district stored in 2e-5 degree steps: within 2e-5 degrees
    r = _find("ZZ2 0AB")
    assert abs(r.lat - 575000100) <= 200 and abs(r.lon + 42000300) <= 200


def test_partial_codes():
    r = _find("SW1A")
    assert r.name == "SW1A area" and (r.lat, r.lon) == (515034000, -1276000)
    r = _find("LE15 6")
    assert r.name == "LE15 6 area" and (r.lat, r.lon) == (526690000, -7290000)
    assert _find("M11").name == "M11 area" and _find("M1 1").name == "M1 1 area"
    assert _find("M15").name == "M1 5 area" and _find("zz11").name == "ZZ1 1 area"
    # the widest district: sums and squares stay exact
    r = _find("ZZ2 0")
    assert r.name == "ZZ2 0 area" and r.kind == "sector"


def test_refusals():
    for text in ("SW1A 1AB", "SW1A 9AA", "XX1 1AA", "GIR 0AA", "E1 6AC", "ZZ3", "W1B"):
        assert _find(text) is None, text
    for text in ("", "E", "SW1A 1A", "SW1A-1AA", "1AA", "HELLO"):
        assert P.parse(text) is None, text
    assert P.message("BT") == "Northern Ireland postcodes are not included"
    assert P.message("none") == "No such postcode"
    assert P.message("nodata") == "Install the United Kingdom maps to use postcodes"
    assert P.lookup(_root + "/tests/data/postcodes/nothing-here", "SW1A 1AA") == (None, "nodata")
    assert P.lookup(None, "SW1A 1AA") == (None, "nodata")
    assert P.lookup(None, "SW1A 1A") == (None, "shape")


def test_a_lookup_allocates_little():
    """Bytes of heap a lookup takes, counted with the collector off: the
    blocks it reads and a few small objects (the device has megabytes)."""
    try:
        import gc
        gc.mem_alloc
    except (ImportError, AttributeError):
        return                          # CPython
    for text in ("SW1A 1AA", "LE15 6", "SW1A"):
        o, i = P.parse(text)[0]
        P.find_in(FILE, o, i)
        gc.collect()
        gc.disable()
        before = gc.mem_alloc()
        P.find_in(FILE, o, i)
        used = gc.mem_alloc() - before
        gc.enable()
        assert used < 6000, (text, used)
