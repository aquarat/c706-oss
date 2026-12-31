# SPDX-License-Identifier: GPL-3.0-or-later
"""Postcodes (docs/design/postcodes.md): the conversion from the National
Grid, the .c7p table written and read back, the lookup's edge cases, what a
lookup costs in file reads, the builder on a made-up archive, and the same
lookups under the MicroPython unix port.

Two sets of numbers here come from Ordnance Survey:

- OSTN15 test points (grid and ETRS89 coordinates of ten of the forty), from
  the OSTN15 developer pack's OSTN15_TestInput_OSGBtoETRS.txt and
  OSTN15_TestOutput_OSGBtoETRS.txt. (c) Crown copyright, Ordnance Survey;
  the pack is published under the BSD licence.
- Eleven rows of Code-Point Open 2026-11 (the eastings and northings of the
  postcodes of public buildings). Contains Ordnance Survey data (c) Crown
  copyright and database right 2026. Contains Royal Mail data (c) Royal Mail
  copyright and database right 2026. Contains National Statistics data (c)
  Crown copyright and database right 2026. Open Government Licence v3.0.

Everything else is made up (postcode_helpers.ROWS)."""

import io
import math
import os
import struct
import subprocess
import zipfile

import pytest

import postcode_helpers as PH
from postcode_helpers import B, P

import osgb  # noqa: E402  (tools/postcodes, put on the path by postcode_helpers)

ROOT = PH.ROOT
MP = os.environ.get("C706_MPUNIX") or os.environ.get("MICROPYTHON") or \
    os.path.join(ROOT, "build", "mpunix", "micropython")


def metres(a, b):
    dy = (a[0] - b[0]) * 111320.0
    dx = (a[1] - b[1]) * 111320.0 * math.cos(math.radians(a[0]))
    return math.hypot(dx, dy)


# ---- the conversion ----------------------------------------------------------------

# OSTN15 test points: id, easting, northing, ETRS89 latitude, longitude
OSTN15 = [
    ("TP01", 91492.146, 11318.804, 49.92226393730, -6.29977752014),     # Isles of Scilly
    ("TP07", 639821.835, 169565.858, 51.37447025550, 1.44454730409),    # Kent
    ("TP09", 530624.974, 178388.464, 51.48936564950, -0.11992557180),   # London
    ("TP13", 474335.969, 262047.755, 52.25160951230, -0.91248956970),
    ("TP20", 422242.186, 433818.701, 53.80021519630, -1.66379168242),
    ("TP25", 424639.355, 565012.703, 54.97912273660, -1.61657685184),
    ("TP27", 319188.434, 670947.534, 55.92478265510, -3.29479219337),
    ("TP30", 267056.768, 846176.972, 57.48625000720, -4.21926398555),
    ("TP31", 9587.906, 899449.000, 57.81351838410, -8.57854456076),     # St Kilda
    ("TP40", 395999.668, 1138728.951, 60.13308091660, -2.07382822798),  # Shetland
]


def test_helmert_is_within_five_metres_of_ostn15():
    worst = 0.0
    total = 0.0
    for _id, e, n, lat, lon in OSTN15:
        d = metres(osgb.to_wgs84(e, n), (lat, lon))
        worst = max(worst, d)
        total += d
    # St Kilda is the worst of OS's forty (4.9 m), Scilly next (4.7 m); London is 1.7 m
    assert worst < 5.0 and total / len(OSTN15) < 3.0
    assert metres(osgb.to_wgs84(530624.974, 178388.464), (51.48936564950, -0.11992557180)) < 2.5


# Code-Point Open 2026-11: postcode, easting, northing; then where the
# building is (its usual published coordinates, to four decimals)
LANDMARKS = [
    ("SW1A 1AA", 529090, 179645, 51.5014, -0.1419),     # Buckingham Palace
    ("SW1A 0AA", 530268, 179545, 51.4995, -0.1248),     # Houses of Parliament
    ("WC1B 3DG", 530059, 181712, 51.5194, -0.1270),     # British Museum
    ("SW7 5BD", 526652, 179089, 51.4967, -0.1764),      # Natural History Museum
    ("YO1 7HH", 460335, 452109, 53.9623, -1.0819),      # York Minster
    ("CF10 3RB", 318052, 176583, 51.4824, -3.1811),     # Cardiff Castle
    ("EH1 2NG", 325066, 673533, 55.9486, -3.1999),      # Edinburgh Castle
    ("EH99 1SP", 326751, 673849, 55.9519, -3.1751),     # Scottish Parliament
    ("IV2 3EG", 266655, 845067, 57.4763, -4.2256),      # Inverness Castle
    ("TR19 7AA", 134340, 25043, 50.0657, -5.7132),      # Land's End
    ("ZE1 0HB", 447490, 1141413, 60.1548, -1.1456),     # Lerwick Town Hall
]


@pytest.mark.parametrize("row", LANDMARKS, ids=[r[0] for r in LANDMARKS])
def test_a_public_buildings_postcode_lands_on_the_building(row):
    pc, e, n, lat, lon = row
    # a postcode's point is one address of the postcode: within the building
    # or its grounds (Edinburgh Castle's is 105 m from the castle's centre)
    assert metres(osgb.to_wgs84(e, n), (lat, lon)) < 120


# ---- the table ---------------------------------------------------------------------

def test_the_table_reads_back(tmp_path):
    path = str(tmp_path / "gb.c7p")
    data = PH.write(path)
    h, meta = P.read_meta(path)
    assert h.size() == len(data) and (h.n_areas, h.n_districts, h.n_units) == (9, 15, len(PH.ROWS))
    assert meta["id"] == "gb" and meta["version"] == "2026-01-02"
    assert meta["postcodes"] == len(PH.ROWS)
    got = dict((pc, (la, lo, approx)) for pc, la, lo, approx in B.dump(path))
    assert len(got) == len(PH.ROWS)
    for pc, lat, lon, approx in PH.ROWS:
        la, lo, ap = got[pc]
        r = P.find_in(path, *pc.split(" "))
        assert (r.lat, r.lon, r.approx) == (la, lo, approx) and ap == approx
        if pc.startswith("ZZ2"):
            # a district 2.2 degrees high and 4.5 wide: stored in 2e-5 degree steps
            assert abs(la - round(lat * 1e7)) <= 200 and abs(lo - round(lon * 1e7)) <= 200
        else:
            assert la == round(lat * 1e5) * 100 and lo == round(lon * 1e5) * 100
    # the file's bounds are those of its postcodes (w, s, e, n)
    assert h.bounds_e7 == (-75000000, 514995000, -130000, 582000000)
    # districts in the order the lookup searches them, each area's together
    order = []
    for pc, _la, _lo, _a in B.dump(path):
        o = pc.split(" ")[0]
        if o not in order:
            order.append(o)
    assert order == ["E1", "E10", "E1W", "E2", "EC1A", "EH1", "EH99", "EN1", "LE15", "M1",
                     "M11", "SW1A", "W1A", "ZZ1", "ZZ2"]


def test_the_committed_fixture_is_the_helpers_table():
    with open(PH.FIXTURE, "rb") as f:
        assert f.read() == PH.encode(), "run tests/postcode_helpers.py"


def test_the_same_table_gives_the_same_bytes():
    rows = list(PH.ROWS)
    a = PH.encode(rows)
    rows.reverse()
    assert PH.encode(rows) == a


def test_the_record_layout(tmp_path):
    """The numbers of the format, as docs/design/postcodes.md gives them."""
    assert struct.calcsize(P.HEADER_FMT) == 52 and P.HEADER_LEN == 64
    assert struct.calcsize(P.AREA_FMT) == 6 and P.AREA_LEN == 8
    assert struct.calcsize(P.DISTRICT_FMT) == 53 and P.DISTRICT_LEN == 56
    assert P.UNIT_LEN == 6 and len(P.INWARD_LETTERS) == 20
    assert P.inward_code("0AA") == 0 and P.inward_code("9ZZ") == 3999
    assert P.inward_text(P.inward_code("5LN")) == "5LN"
    for c in "CIKMOV":
        assert P.inward_code("1A" + c) == -1 and P.inward_code("1" + c + "A") == -1
    path = str(tmp_path / "gb.c7p")
    data = PH.write(path)
    h = P.Header(data[:64])
    assert data[:4] == b"C7PC" and h.meta_off == 64 and h.area_off % 8 == 0
    assert h.district_off == h.area_off + 8 * h.n_areas
    assert h.unit_off == h.district_off + 56 * h.n_districts
    assert data[h.area_off:h.area_off + 2] == b"E "
    assert data[h.district_off:h.district_off + 4] == b"E1  "


# ---- the text ----------------------------------------------------------------------

def test_parse():
    full = [("SW1A", "1AA")]
    for t in ("SW1A 1AA", "sw1a1aa", " sw1a  1aa ", "Sw1A\t1aA", "S W 1 A 1 A A", "SW1A1AA "):
        assert P.parse(t) == full, t
    assert P.parse("W1A 1AA") == [("W1A", "1AA")]
    assert P.parse("M1 1AE") == [("M1", "1AE")] and P.parse("m11ae") == [("M1", "1AE")]
    assert P.parse("EC1A 1BB") == [("EC1A", "1BB")]
    assert P.parse("M60 2LA") == [("M60", "2LA")] and P.parse("B1 1BB") == [("B1", "1BB")]
    assert P.parse("GIR 0AA") == [("GIR", "0AA")] and P.parse("gir0aa") == [("GIR", "0AA")]
    # the outward code alone, or with the sector
    assert P.parse("SW1A") == [("SW1A", "")] and P.parse("m1") == [("M1", "")]
    assert P.parse("SW1A 1") == [("SW1A", "1")] and P.parse("M1 5") == [("M1", "5")]
    # without the space it can be a district or a district's sector: both, in that order
    assert P.parse("M11") == [("M11", ""), ("M1", "1")]
    assert P.parse("SW1A1") == [("SW1A", "1")] and P.parse("E1W3") == [("E1W", "3")]
    assert P.parse("EH991") == [("EH99", "1")]
    for bad in ("", " ", "E", "1", "11", "1AA", "SW1A 1A", "SW1A 1AAA", "SW1A-1AA", "SW1A.1AA",
                "SW1A 1AA!", "HELLO", "SW", "SW1AA", "S1A1 1AA", "SWW1 1AA", "SW1A 11A",
                "SW1A AAA", "É1 1AA", "SW1A1AA1", "GIR 0A", "A1A1A"):
        assert P.parse(bad) is None, bad
    assert P.area_of("M1") == "M" and P.area_of("EC1A") == "EC" and P.area_of("W1A") == "W"


# ---- the lookup --------------------------------------------------------------------

@pytest.fixture
def root(tmp_path):
    PH.install(tmp_path)
    return str(tmp_path)


def test_a_full_postcode_gives_its_point(root):
    for t in ("SW1A 1AA", "sw1a1aa", " sw1a  1aa "):
        r, why = P.lookup(root, t)
        assert why is None and (r.lat, r.lon) == (515014000, -1419000)
        assert r.name == "SW1A 1AA" and r.kind == "unit" and not r.approx
    for t, lat, lon in (("W1A 1AA", 515186000, -1438000), ("m1 1ae", 534835000, -22312000),
                        ("EC1A 1BB", 515246000, -1120000), ("E1 6AN", 515200000, -750000),
                        ("e1w1aa", 515070000, -650000), ("E10 5AA", 515680000, -130000),
                        ("EH99 1SP", 559519000, -31751000), ("zz1 9zz", 570200000, -50400000)):
        r, why = P.lookup(root, t)
        assert why is None and (r.lat, r.lon) == (lat, lon), t
        assert r.name == " ".join(P.parse(t)[0])


def test_a_postcode_at_its_sectors_mean_is_named_an_area(root):
    r, why = P.lookup(root, "ZZ1 2AB")
    assert why is None and r.name == "ZZ1 2AB area" and r.approx and r.kind == "unit"


def test_an_outward_code_gives_the_postcode_nearest_the_middle(root):
    r, why = P.lookup(root, "sw1a")
    assert why is None and r.name == "SW1A area" and r.kind == "district"
    # the mean of the four is 51.5015, -0.1338: SW1A 2AA is 480 m from it, the next 500 m
    assert (r.lat, r.lon) == (515034000, -1276000)
    r, why = P.lookup(root, "M1")
    assert r.name == "M1 area" and (r.lat, r.lon) == (534830000, -22330000)
    r, why = P.lookup(root, "LE15")
    assert r.name == "LE15 area" and (r.lat, r.lon) == (526700000, -7300000)
    # one postcode in the district: that one
    r, why = P.lookup(root, "W1A")
    assert r.name == "W1A area" and (r.lat, r.lon) == (515186000, -1438000)


def test_a_sector_gives_the_postcode_nearest_its_middle(root):
    r, why = P.lookup(root, "ZZ1 1")
    assert why is None and r.name == "ZZ1 1 area" and r.kind == "sector"
    assert (r.lat, r.lon) == (570010000, -50010000)
    assert P.lookup(root, "zz11")[0].name == "ZZ1 1 area"       # no district ZZ11
    r, why = P.lookup(root, "LE15 6")
    assert r.name == "LE15 6 area" and (r.lat, r.lon) == (526690000, -7290000)
    r, why = P.lookup(root, "SW1A 0")
    assert (r.lat, r.lon) == (514995000, -1248000)
    # "M11" is the district when there is one, "M1 1" always the sector
    assert P.lookup(root, "M11")[0].name == "M11 area"
    assert P.lookup(root, "M1 1")[0].name == "M1 1 area"
    assert P.lookup(root, "M15")[0].name == "M1 5 area"         # no district M15 here


def test_refusals(root):
    def why(t):
        r, w = P.lookup(root, t)
        assert r is None
        return P.message(w)
    for t in ("SW1A 1AB", "SW1A 9AA", "SW1A 3", "SW2", "SW1B 1AA", "XX1 1AA", "M2 1AE",
              "W1B", "E1 6AM", "E1 6AC", "GIR 0AA", "gir0aa", "ZZ3", "ZZ1 0", "Q1 1AA"):
        assert why(t) == "No such postcode", t
    for t in ("", "E", "SW1A 1A", "SW1A-1AA", "HELLO", "1AA"):
        assert why(t) == "Not a postcode", t
    for t in ("BT1 1AA", "bt7", "BT71 6", "bt11aa"):
        assert why(t) == "Northern Ireland postcodes are not included", t
    assert why("JE2 3AB") == "Jersey postcodes are not included"
    assert why("GY1 1AA") == "Guernsey postcodes are not included"
    assert why("IM1 1AA") == "Isle of Man postcodes are not included"


def test_an_area_the_file_holds_is_looked_up_before_it_is_called_absent(tmp_path):
    PH.install(tmp_path, [("BT1 1AA", 54.6, -5.93, False)])
    r, why = P.lookup(str(tmp_path), "BT1 1AA")
    assert why is None and r.name == "BT1 1AA"
    assert P.message(P.lookup(str(tmp_path), "BT2 1AA")[1]) == \
        "Northern Ireland postcodes are not included"


def test_without_a_file(tmp_path):
    root = str(tmp_path)
    assert not P.installed(root) and P.files(root) == [] and P.notices(root) == []
    assert not P.installed(None)
    r, why = P.lookup(root, "SW1A 1AA")
    assert r is None and P.message(why) == "Install the United Kingdom maps to use postcodes"
    # the shape is looked at first: nothing is said about maps for a typing mistake
    assert P.message(P.lookup(root, "SW1A 1A")[1]) == "Not a postcode"


def test_a_damaged_file_is_not_a_postcode_file(tmp_path):
    root = str(tmp_path)
    path = PH.install(tmp_path)
    data = open(path, "rb").read()
    assert P.files(root) == [path]
    for bad in (data[:-6], data + b"\0", b"C7PX" + data[4:], data[:40],
                data[:4] + b"\x02\x00" + data[6:], b""):
        with open(path, "wb") as f:
            f.write(bad)
        assert P.files(root) == [] and not P.installed(root)
        assert P.lookup(root, "SW1A 1AA")[1] == "nodata"
    # tables larger than any postcode table can be are refused, not read
    big = bytearray(data)
    big[8:10] = (60000).to_bytes(2, "little")             # 60,000 areas
    with open(path, "wb") as f:
        f.write(bytes(big))
    assert P.files(root) == []
    h = P.Header(data[:64])
    for off, what in ((h.area_off + 4, "SW1A 1AA"),      # 65,535 districts in area "E "
                      (h.district_off + 8, "E1 0AA")):    # 65,535 postcodes in sector 0
        big = bytearray(data)
        big[off:off + 2] = b"\xff\xff"
        with open(path, "wb") as f:
            f.write(bytes(big))
        with pytest.raises(ValueError):
            P.find_in(path, "E1", "0AA")
        assert P.lookup(root, "E1 0AA")[1] == "none", what
    # another file beside it is used; a second file is asked when the first has no such code
    PH.install(tmp_path, [("ZZ9 9ZZ", 50.0, -5.0, False)], name="aa.c7p")
    with open(path, "wb") as f:
        f.write(data)
    assert [os.path.basename(p) for p in P.files(root)] == ["aa.c7p", "gb.c7p"]
    assert P.lookup(root, "ZZ9 9ZZ")[0].lat == 500000000
    assert P.lookup(root, "SW1A 1AA")[0].lat == 515014000


def test_notices_are_the_files_own_lines(tmp_path):
    PH.install(tmp_path, meta={"attribution": PH.OS_LINES})
    assert P.notices(str(tmp_path)) == [(
        PH.OS_LINES, "OGL-UK-3.0",
        "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/")]


class _Counting:
    """open() for the module under test: counts what a lookup reads."""

    def __init__(self):
        self.opens = 0
        self.reads = []

    def __call__(self, path, mode="r"):
        self.opens += 1
        return _File(open(path, mode), self)


class _File:
    def __init__(self, f, c):
        self.f = f
        self.c = c

    def read(self, n=-1):
        b = self.f.read(n)
        self.c.reads.append(len(b))
        return b

    def seek(self, *a):
        return self.f.seek(*a)

    def close(self):
        self.f.close()


def test_a_lookup_is_a_few_small_reads(tmp_path, monkeypatch):
    """The largest table the format allows for one lookup: 100 districts in
    an area, 400 postcodes in a sector."""
    rows = []
    for d in range(1, 100):
        rows.append(("B%d 1AA" % d, 52.0 + d * 0.001, -1.9, False))
    k = 0
    for a in P.INWARD_LETTERS:
        for b in P.INWARD_LETTERS:
            rows.append(("B50 7%s%s" % (a, b), 52.4 + k * 0.00001, -1.8 + k * 0.00002, False))
            k += 1
    PH.install(tmp_path, rows)
    root = str(tmp_path)
    for text, name in (("B50 7ZZ", "B50 7ZZ"), ("B50 7", "B50 7 area"), ("B50", "B50 area"),
                       ("B50 7AC", None)):
        c = _Counting()
        monkeypatch.setattr(P, "open", c, raising=False)
        r, why = P.lookup(root, text)
        monkeypatch.delattr(P, "open")
        assert (r.name if r else None) == name
        # the folder's files are checked (a header each), then the file is
        # opened once: header, areas, the area's districts, the sector
        assert c.opens == 2 and len(c.reads) <= 5, (text, c.reads)
        assert max(c.reads) <= 100 * P.DISTRICT_LEN and sum(c.reads) < 9000, (text, c.reads)
    assert P.lookup(root, "B50 7")[0].lat == 524020000      # the middle of the 400


# ---- the builder -------------------------------------------------------------------

LICENCE_TXT = ("ORDNANCE SURVEY DATA LICENCE\r\n\r\nYour use of data is subject to terms at "
               "www.ordnancesurvey.co.uk/opendata/licence.\r\n\r\n" + "\r\n".join(PH.OS_LINES)
               + "\r\n")
METADATA_TXT = "ORDNANCE SURVEY\nPRODUCT: OS CODE-POINT_03.02\nCOPYRIGHT DATE: 20261019\n"
CSV_A = ('"SW1A 1AA",10,529090,179645,"E92000001","","","","",""\n'
         '"SW1A 0AA",10,530268,179545,"E92000001","","","","",""\n'
         '"SW1A 9ZZ",90,0,0,"E92000001","","","","",""\n'
         '"SW1A 2AB",60,530000,179900,"E92000001","","","","",""\n')
CSV_B = '"EH1 2NG",10,325066,673533,"S92000003","","","","",""\n'


def archive(tmp_path, licence=LICENCE_TXT, extra=""):
    path = str(tmp_path / "codepo_gb.zip")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("Data/CSV/sw.csv", CSV_A + extra)
        z.writestr("Data/CSV/eh.csv", CSV_B)
        z.writestr("Doc/licence.txt", licence.encode("cp1252"))
        z.writestr("Doc/metadata.txt", METADATA_TXT)
    return path


def test_the_builder_on_a_made_up_archive(tmp_path):
    zp = archive(tmp_path)
    out = str(tmp_path / "sd" / "c706" / "maps" / "gb.c7p")
    log = []
    meta = B.build(zp, out, "gb", "2026-11", log.append)
    h, m = P.read_meta(out)
    assert m["id"] == "gb" and m["version"] == "2026-10-19" and m["release"] == "2026-11"
    assert m["attribution"] == PH.OS_LINES and m["licence"] == "OGL-UK-3.0"
    assert m["left_out"] == 1 and m["sector_mean"] == 1 and m["postcodes"] == 4
    assert meta["version"] == "2026-10-19" and h.n_units == 4 and h.n_districts == 2
    root = str(tmp_path / "sd")
    r = P.lookup(root, "SW1A 1AA")[0]
    lat, lon = osgb.to_wgs84(529090, 179645)
    assert abs(r.lat - lat * 1e7) <= 50 and abs(r.lon - lon * 1e7) <= 50
    assert P.lookup(root, "SW1A 9ZZ")[1] == "none"              # no position: left out
    assert P.lookup(root, "SW1A 2AB")[0].name == "SW1A 2AB area"
    assert P.lookup(root, "EH1 2NG")[0].name == "EH1 2NG"
    assert any(ln.startswith("read back: 4 postcodes") for ln in log)
    # the same archive gives the same bytes
    first = open(out, "rb").read()
    B.build(zp, out, "gb", "2026-11", log.append)
    assert open(out, "rb").read() == first


def test_the_builder_refuses_what_it_does_not_know(tmp_path):
    out = str(tmp_path / "gb.c7p")
    for text in (LICENCE_TXT.replace(PH.OS_LINES[1] + "\r\n", ""),
                 LICENCE_TXT.replace("Royal Mail data", "Other data"),
                 LICENCE_TXT.replace("opendata/licence", "other/terms")):
        with pytest.raises(ValueError):
            B.build(archive(tmp_path, text), out, "gb", log=lambda s: None)
    for extra in ('"SW1A 1AA",10,1,1,"","","","","",""\n',        # listed twice
                  '"SW1A 1AC",10,529090,179645,"","","","","",""\n',  # a letter with no code
                  '"SW1A1 1AA",10,529090,179645,"","","","","",""\n'):
        with pytest.raises(ValueError):
            B.build(archive(tmp_path, extra=extra), out, "gb", log=lambda s: None)


def test_the_builder_keeps_the_data_out_of_the_repository(tmp_path, capsys):
    zp = archive(tmp_path)
    with pytest.raises(SystemExit):
        B.main(["--zip", zp, "-o", os.path.join(ROOT, "tests", "data", "gb.c7p")])
    with pytest.raises(SystemExit):
        B.main(["--work", os.path.join(ROOT, "build", "codepoint"), "-o", str(tmp_path / "gb.c7p")])
    with pytest.raises(SystemExit):
        B.main(["--zip", zp, "-o", str(tmp_path / "postcodes.c7p"), "--id", "gb"])
    capsys.readouterr()
    assert B.main(["--zip", zp, "-o", str(tmp_path / "gb.c7p")]) == 0
    out = capsys.readouterr().out
    assert "4 postcodes in 2 districts of 2 areas" in out and PH.OS_LINES[1] in out
    assert B.main(["--dump", str(tmp_path / "gb.c7p")]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 4 and lines[0].startswith("EH1 2NG,55.94")
    assert lines[3].startswith("SW1A 2AB,51.50") and lines[3].endswith(",sector mean")


# ---- MicroPython -------------------------------------------------------------------

SCRIPT = """
import sys
sys.path.insert(0, %r)
from c706.places import postcodes as P
root = %r
for t in %r:
    r, why = P.lookup(root, t)
    if r is None:
        print(t, "|", why, "|", P.message(why))
    else:
        print(t, "|", r.name, r.lat, r.lon, r.kind, r.approx)
print(P.notices(root))
"""
TEXTS = ["SW1A 1AA", "sw1a1aa", " sw1a  1aa ", "W1A 1AA", "M1 1AE", "EC1A 1BB", "GIR 0AA",
         "SW1A", "SW1A 1", "M11", "M1 1", "M15", "ZZ1 2AB", "ZZ1 1", "ZZ2 0AB", "ZZ2", "LE15 6",
         "BT1 1AA", "JE2 3AB", "SW1A 1AB", "E1 6AC", "SW1A 1A", "", "SW1A-1AA", "XX1 1AA"]


@pytest.mark.skipif(not os.access(MP, os.X_OK), reason="no MicroPython unix port")
def test_micropython_gives_the_same_answers(tmp_path):
    PH.install(tmp_path)
    root = str(tmp_path)
    want = io.StringIO()
    for t in TEXTS:
        r, why = P.lookup(root, t)
        if r is None:
            print(t, "|", why, "|", P.message(why), file=want)
        else:
            print(t, "|", r.name, r.lat, r.lon, r.kind, r.approx, file=want)
    print(P.notices(root), file=want)
    code = SCRIPT % (os.path.join(ROOT, "src"), root, TEXTS)
    r = subprocess.run([MP, "-X", "heapsize=2m", "-c", code], capture_output=True, text=True,
                       timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout == want.getvalue()
