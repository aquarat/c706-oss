# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared by the postcode tests (not a test module): a small made-up
postcode table written as a .c7p file by the builder's own encoder.

The positions are invented for the tests (round figures near well-known
public buildings, and a fictional area "ZZ"); nothing here is taken from
Code-Point Open. tests/data/postcodes/test.c7p is this table as a file, for
the tests that run under MicroPython (test_postcodes.py checks the two
agree)."""

import importlib.util
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(ROOT, "src"), os.path.join(ROOT, "tools", "postcodes")):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _load(name, path):
    """tools/postcodes/build.py under a name of its own (tools/mappack and
    tools/routepack have a build.py too)."""
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


B = _load("postcodes_build", os.path.join(ROOT, "tools", "postcodes", "build.py"))

from c706.places import postcodes as P  # noqa: E402

FIXTURE = os.path.join(ROOT, "tests", "data", "postcodes", "test.c7p")

# (postcode, latitude, longitude, placed at its sector's mean)
ROWS = [
    ("SW1A 0AA", 51.49950, -0.12480, False),    # Houses of Parliament
    ("SW1A 1AA", 51.50140, -0.14190, False),    # Buckingham Palace
    ("SW1A 1BA", 51.50180, -0.14100, False),
    ("SW1A 2AA", 51.50340, -0.12760, False),
    ("W1A 1AA", 51.51860, -0.14380, False),     # Broadcasting House
    ("EC1A 1BB", 51.52460, -0.11200, False),
    ("E1 6AN", 51.52000, -0.07500, False),
    ("E1W 1AA", 51.50700, -0.06500, False),
    ("E10 5AA", 51.56800, -0.01300, False),
    ("E2 8AA", 51.53100, -0.07600, False),
    ("EN1 1AA", 51.65200, -0.08100, False),
    ("M1 1AE", 53.48350, -2.23120, False),
    ("M1 1AD", 53.48300, -2.23300, False),
    ("M1 5AN", 53.47430, -2.24350, False),
    ("M11 1AA", 53.47900, -2.18000, False),
    ("EH1 2NG", 55.94860, -3.19990, False),     # Edinburgh Castle
    ("EH99 1SP", 55.95190, -3.17510, False),    # Scottish Parliament
    # Oakham, on the test network of tests/data/routing/oakham.c7n
    ("LE15 6HP", 52.66000, -0.72000, False),
    ("LE15 6AA", 52.66900, -0.72900, False),
    ("LE15 6AB", 52.67000, -0.73000, False),
    ("LE15 6DR", 52.67100, -0.72600, False),
    ("LE15 7AA", 52.68300, -0.74000, False),
    # a fictional area: sectors, a sector-mean postcode, a district wider
    # than 17 bits of 1e-5 degrees (stored coarser)
    ("ZZ1 1AA", 57.00000, -5.00000, False),
    ("ZZ1 1AB", 57.00100, -5.00100, False),
    ("ZZ1 1ZZ", 57.00200, -5.00300, False),
    ("ZZ1 2AA", 57.01000, -5.02000, False),
    ("ZZ1 2AB", 57.00500, -5.01000, True),
    ("ZZ1 9ZZ", 57.02000, -5.04000, False),
    ("ZZ2 0AA", 56.00000, -7.50000, False),
    ("ZZ2 0AB", 57.50001, -4.20003, False),
    ("ZZ2 5XY", 58.20000, -3.00000, False),
]
META = {"id": "gb", "name": "Test postcodes", "version": "2026-01-02", "source": "made up",
        "attribution": ["Made-up positions for the tests.", "Not Ordnance Survey data."],
        "licence": "OGL-UK-3.0",
        "licence_url": "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/"}
# what the builder puts in a real file (the lines of Code-Point Open's licence.txt)
OS_LINES = ["Contains Ordnance Survey data \u00a9 Crown copyright and database right 2026.",
            "Contains Royal Mail data \u00a9 Royal Mail copyright and database right 2026.",
            "Contains National Statistics data \u00a9 Crown copyright and database right 2026."]


def districts(rows=ROWS):
    out = {}
    for pc, lat, lon, approx in rows:
        o, i = B.split(pc)
        out.setdefault(o, []).append(
            (P.inward_code(i), int(round(lat * 1e5)), int(round(lon * 1e5)), approx))
    return out


def encode(rows=ROWS, meta=None):
    return B.encode(districts(rows), dict(META, **(meta or {})))[0]


def write(path, rows=ROWS, meta=None):
    """Write the table as a postcode file; -> its bytes."""
    data = encode(rows, meta)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    return data


def install(root, rows=ROWS, meta=None, name="gb.c7p"):
    """Put the table on a storage root as c706/maps/<name>; -> the path."""
    path = os.path.join(str(root), "c706", "maps", name)
    write(path, rows, meta)
    return path


if __name__ == "__main__":          # regenerate the committed fixture
    write(FIXTURE)
    print(FIXTURE, os.path.getsize(FIXTURE))
