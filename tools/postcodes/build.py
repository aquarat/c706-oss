#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build the postcode file of Great Britain (gb.c7p) from Ordnance Survey's
Code-Point Open (docs/design/postcodes.md; the format is in
src/c706/places/postcodes.py).

    .venv/bin/python tools/postcodes/build.py --work DIR -o DIR/packs/gb.c7p
    .venv/bin/python tools/postcodes/build.py --zip codepo_gb.zip -o gb.c7p
    .venv/bin/python tools/postcodes/build.py --dump gb.c7p        # every postcode, as text

Without --zip the current release is downloaded from the OS Downloads API
into --work (no account or key; the MD5 the API gives is checked) and kept
there, so a second run reads the file it has. Neither the download nor the
output may be inside this repository: the data is not part of it (decision
261230-195500-170). The output's name is <region id>.c7p, the name the
catalogue installs it under beside <region id>.c7m (--id, default the
output's stem).

What goes in: every postcode with a position (positional quality 10 to 60).
Postcodes with none (quality 90, eastings and northings 0) are left out;
those placed at their sector's mean (quality 60) are marked. Eastings and
northings become WGS84 by tools/postcodes/osgb.py and are stored to 1e-5
degrees. The attribution lines are taken from the download's own
Doc/licence.txt and the version from its Doc/metadata.txt (the copyright
date), so the same download always gives the same bytes.

After writing, the file is read back: every postcode decoded and compared
with its source, and one in 200 looked up with the device's own code.
"""

import argparse
import csv
import hashlib
import io
import json
import math
import os
import struct
import sys
import time
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
for _p in (HERE, os.path.join(REPO, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import osgb  # noqa: E402
from c706.places import postcodes as P  # noqa: E402

API = "https://api.os.uk/downloads/v1/products/CodePointOpen"
ZIP_NAME = "codepo_gb.zip"
LICENCE = "OGL-UK-3.0"
LICENCE_URL = "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/"
NAME = "Great Britain postcodes"
SOURCE = "Ordnance Survey Code-Point Open"
NO_POSITION = 90
SECTOR_MEAN = 60


def _inside_repo(path):
    p = os.path.realpath(path)
    return p == REPO or p.startswith(os.path.realpath(REPO) + os.sep)


def _get(url, timeout=120):
    req = urllib.request.Request(url, headers={"User-Agent": "c706-postcodes-build"})
    return urllib.request.urlopen(req, timeout=timeout)


def md5_file(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        while True:
            b = f.read(1 << 20)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def download(work, log=print):
    """The current Code-Point Open CSV archive in work/; -> (path, release)."""
    os.makedirs(work, exist_ok=True)
    with _get(API) as r:
        release = str(json.load(r).get("version") or "")
    with _get(API + "/downloads") as r:
        items = json.load(r)
    item = None
    for it in items:
        if it.get("format") == "CSV" and it.get("area") == "GB":
            item = it
    if item is None:
        raise ValueError("the OS Downloads API lists no CSV file for Great Britain")
    path = os.path.join(work, ZIP_NAME)
    if os.path.exists(path) and md5_file(path) == item["md5"]:
        log("%s: release %s, already here" % (path, release))
        return path, release
    with _get(item["url"], 600) as r, open(path + ".part", "wb") as f:
        while True:
            b = r.read(1 << 20)
            if not b:
                break
            f.write(b)
    if md5_file(path + ".part") != item["md5"]:
        raise ValueError("%s: the download's MD5 is not the one the API gives" % path)
    os.replace(path + ".part", path)
    log("%s: release %s, %d bytes" % (path, release, os.path.getsize(path)))
    return path, release


def attribution(zf):
    """The acknowledgement lines of the archive's own Doc/licence.txt."""
    text = zf.read("Doc/licence.txt").decode("cp1252")
    lines = [ln.strip() for ln in text.splitlines() if ln.strip().startswith("Contains ")]
    want = ("Ordnance Survey", "Royal Mail", "National Statistics")
    if len(lines) != len(want):
        raise ValueError("Doc/licence.txt has %d acknowledgement lines, not three: read it "
                         "and the licence again before publishing" % len(lines))
    for ln, w in zip(lines, want):
        if not ln.startswith("Contains %s data \u00a9" % w):
            raise ValueError("unexpected acknowledgement line: %r" % ln)
    if "ordnancesurvey.co.uk/opendata/licence" not in text:
        raise ValueError("Doc/licence.txt no longer names the OS OpenData licence")
    return lines


def version_of(zf):
    """The archive's copyright date as YYYY-MM-DD."""
    for ln in zf.read("Doc/metadata.txt").decode("cp1252").splitlines():
        if ln.strip().upper().startswith("COPYRIGHT DATE"):
            d = ln.split(":", 1)[1].strip()
            if len(d) == 8 and d.isdigit():
                return "%s-%s-%s" % (d[:4], d[4:6], d[6:])
    raise ValueError("Doc/metadata.txt has no COPYRIGHT DATE")


def read_rows(zf):
    """(postcode, quality, easting, northing) of every row of the archive."""
    names = sorted(n for n in zf.namelist()
                   if n.lower().startswith("data/csv/") and n.lower().endswith(".csv"))
    if not names:
        raise ValueError("no Data/CSV/*.csv in the archive")
    for name in names:
        with zf.open(name) as f:
            for r in csv.reader(io.TextIOWrapper(f, "ascii", newline="")):
                yield r[0], int(r[1]), int(r[2]), int(r[3])


def split(postcode):
    """("SW1A", "1AA") from the archive's text; ValueError for another shape."""
    s = "".join(postcode.upper().split())
    out, inw = s[:-3], s[-3:]
    if not P.outward_ok(out) or P.parse(s) != [(out, inw)]:
        raise ValueError("unexpected postcode %r" % postcode)
    if P.inward_code(inw) < 0:
        raise ValueError("%r: an inward letter the format has no code for" % postcode)
    return out, inw


def collect(rows):
    """{outward: [(inward code, lat q, lon q, approx)]} with positions in
    1e-5 degrees, and the counts."""
    districts = {}
    stats = {"rows": 0, "left_out": 0, "sector_mean": 0}
    seen = set()
    for pc, q, e, n in rows:
        stats["rows"] += 1
        if q == NO_POSITION or (e == 0 and n == 0):
            stats["left_out"] += 1
            continue
        out, inw = split(pc)
        if (out, inw) in seen:
            raise ValueError("%s is listed twice" % pc)
        seen.add((out, inw))
        lat, lon = osgb.to_wgs84(e, n)
        approx = q == SECTOR_MEAN
        if approx:
            stats["sector_mean"] += 1
        districts.setdefault(out, []).append(
            (P.inward_code(inw), int(round(lat * 1e5)), int(round(lon * 1e5)), approx))
    return districts, stats


def _pad(s, n):
    return (s + " " * n)[:n].encode("ascii")


def _district(code, units, first):
    """(the 56-byte entry, the unit records, bounds in 1e-5 deg) of one district."""
    units.sort()
    lat0 = min(u[1] for u in units)
    lon0 = min(u[2] for u in units)
    span_la = max(u[1] for u in units) - lat0
    span_lo = max(u[2] for u in units) - lon0
    shift = 0
    while (span_la + (1 << shift >> 1)) >> shift >= 1 << 17 or \
            (span_lo + (1 << shift >> 1)) >> shift >= 1 << 18:
        shift += 1
    half = (1 << shift) >> 1
    recs = bytearray()
    ends = [0] * 10
    pos = []
    for code_in, la, lo, approx in units:
        dla = (la - lat0 + half) >> shift
        dlo = (lo - lon0 + half) >> shift
        w0 = code_in | (P.F_APPROX if approx else 0) | ((dla >> 16) << 13) | ((dlo >> 16) << 14)
        recs += struct.pack("<HHH", w0, dla & 0xFFFF, dlo & 0xFFFF)
        ends[code_in // 400] += 1
        pos.append((lat0 + (dla << shift), lon0 + (dlo << shift)))
    for i in range(1, 10):
        ends[i] += ends[i - 1]
    # the area point: the postcode nearest the mean of them all
    mla = sum(p[0] for p in pos) / len(pos)
    mlo = sum(p[1] for p in pos) / len(pos)
    k = math.cos(math.radians(mla / 1e5))
    rep = min(pos, key=lambda p: (p[0] - mla) ** 2 + ((p[1] - mlo) * k) ** 2)
    s = min(p[0] for p in pos)
    w = min(p[1] for p in pos)
    n = max(p[0] for p in pos)
    e = max(p[1] for p in pos)
    u = P.UNIT_E7
    entry = struct.pack(P.DISTRICT_FMT, _pad(code, 4), first, *ends,
                        lat0 * u, lon0 * u, n * u, e * u, rep[0] * u, rep[1] * u, shift)
    return entry + bytes(P.DISTRICT_LEN - len(entry)), bytes(recs), (s, w, n, e), shift


def encode(districts, meta):
    """The file's bytes."""
    areas = {}
    for code in districts:
        areas.setdefault(_pad(P.area_of(code), 2), []).append(code)
    area_tab = bytearray()
    dist_tab = bytearray()
    units = []
    first = 0
    nd = 0
    bounds = None
    shifts = 0
    for akey in sorted(areas):
        codes = sorted(areas[akey], key=lambda c: _pad(c, 4))
        area_tab += struct.pack(P.AREA_FMT, akey, nd, len(codes)) + b"\0\0"
        for code in codes:
            entry, recs, b, shift = _district(code, districts[code], first)
            dist_tab += entry
            units.append(recs)
            first += len(recs) // P.UNIT_LEN
            nd += 1
            shifts += 1 if shift else 0
            bounds = b if bounds is None else (min(bounds[0], b[0]), min(bounds[1], b[1]),
                                               max(bounds[2], b[2]), max(bounds[3], b[3]))
    meta = dict(meta)
    meta["postcodes"] = first
    meta["districts"] = nd
    mj = json.dumps(meta, sort_keys=True, ensure_ascii=False).encode("utf-8")
    if len(mj) > P.META_MAX:
        raise ValueError("metadata too long")
    meta_off = P.HEADER_LEN
    area_off = meta_off + len(mj)
    area_off += -area_off % 8
    district_off = area_off + len(area_tab)
    unit_off = district_off + len(dist_tab)
    u = P.UNIT_E7
    head = struct.pack(P.HEADER_FMT, P.MAGIC, P.VERSION, P.HEADER_LEN, len(areas), nd, first,
                       area_off, district_off, unit_off, meta_off, len(mj),
                       bounds[1] * u, bounds[0] * u, bounds[3] * u, bounds[2] * u)
    out = bytearray(head + bytes(P.HEADER_LEN - len(head)))
    out += mj
    out += bytes(area_off - len(out))
    out += area_tab
    out += dist_tab
    for r in units:
        out += r
    return bytes(out), {"areas": len(areas), "districts": nd, "postcodes": first,
                        "coarser": shifts}


def dump(path):
    """(postcode, lat e7, lon e7, approx) of every record of a file, in order."""
    with open(path, "rb") as f:
        h = P.Header(f.read(P.HEADER_LEN))
        f.seek(h.district_off)
        tab = f.read(h.n_districts * P.DISTRICT_LEN)
        f.seek(h.unit_off)
        for i in range(h.n_districts):
            d = struct.unpack_from(P.DISTRICT_FMT, tab, i * P.DISTRICT_LEN)
            code = d[0].decode().strip()
            n = d[11]
            buf = f.read(n * P.UNIT_LEN)
            for j in range(n):
                c, la, lo, approx = P._unit(buf, j, d[12], d[13], d[18])
                yield "%s %s" % (code, P.inward_text(c)), la, lo, approx


def verify(path, districts, log=print):
    """Read the file back against what went in; ValueError when it differs.
    -> the largest rounding of a stored position, in metres."""
    want = {}
    for code in districts:
        for c, la, lo, approx in districts[code]:
            want["%s %s" % (code, P.inward_text(c))] = (la, lo, approx)
    n = 0
    worst = 0.0
    for pc, la, lo, approx in dump(path):
        w = want.pop(pc, None)
        if w is None:
            raise ValueError("%s read back but was not written" % pc)
        dy = (la / 100.0 - w[0]) * 1.1132
        dx = (lo / 100.0 - w[1]) * 1.1132 * math.cos(math.radians(la / 1e7))
        worst = max(worst, math.hypot(dx, dy))
        if approx != w[2]:
            raise ValueError("%s: the sector-mean mark differs" % pc)
        if n % 200 == 0:
            out, inw = pc.split(" ")
            r = P.find_in(path, out, inw)
            if r is None or r.lat != la or r.lon != lo:
                raise ValueError("%s: the lookup does not give the stored position" % pc)
        n += 1
    if want:
        raise ValueError("%d postcodes were not read back" % len(want))
    if worst > 8.0:
        raise ValueError("a stored position is %.1f m from its source" % worst)
    h = P.Header(open(path, "rb").read(P.HEADER_LEN))
    if h.size() != os.path.getsize(path):
        raise ValueError("the file's length is not the header's")
    if worst:
        log("read back: %d postcodes; a stored position is at most %.2f m from the converted "
            "one rounded to 1e-5 degrees" % (n, worst))
    else:
        log("read back: %d postcodes, each the converted position rounded to 1e-5 degrees" % n)
    return worst


def build(zip_path, out_path, rid, release="", log=print):
    t0 = time.time()
    with zipfile.ZipFile(zip_path) as zf:
        lines = attribution(zf)
        version = version_of(zf)
        districts, stats = collect(read_rows(zf))
    meta = {"id": rid, "name": NAME, "version": version, "source": SOURCE,
            "attribution": lines, "licence": LICENCE, "licence_url": LICENCE_URL,
            "datum": "WGS84, by Helmert transformation from OSGB36",
            "left_out": stats["left_out"], "sector_mean": stats["sector_mean"]}
    if release:
        meta["release"] = release
    data, counts = encode(districts, meta)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path + ".tmp", "wb") as f:
        f.write(data)
    os.replace(out_path + ".tmp", out_path)
    log("%s: version %s, %d postcodes in %d districts of %d areas, %d bytes (%.1f MB)" % (
        out_path, version, counts["postcodes"], counts["districts"], counts["areas"],
        len(data), len(data) / 1048576))
    log("left out (no position): %d; at their sector's mean: %d; districts stored coarser "
        "than 1e-5 degrees: %d" % (stats["left_out"], stats["sector_mean"], counts["coarser"]))
    for ln in lines:
        log("  " + ln)
    verify(out_path, districts, log)
    log("sha256 %s; %.0f s" % (hashlib.sha256(data).hexdigest(), time.time() - t0))
    return meta


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--work", help="folder for the download (outside the repository)")
    ap.add_argument("--zip", help="a Code-Point Open CSV archive already downloaded")
    ap.add_argument("--release", default="", help="the OS release name of --zip (2026-11)")
    ap.add_argument("-o", "--out", help="the file to write, <region id>.c7p")
    ap.add_argument("--id", help="region id (default: the output's stem)")
    ap.add_argument("--dump", metavar="FILE", help="print every postcode of a .c7p file")
    a = ap.parse_args(argv)
    if a.dump:
        for pc, la, lo, approx in dump(a.dump):
            print("%s,%.5f,%.5f%s" % (pc, la / 1e7, lo / 1e7, ",sector mean" if approx else ""))
        return 0
    if not a.out or not (a.zip or a.work):
        ap.error("-o and one of --work or --zip are needed")
    for p in (a.out, a.work):
        if p and _inside_repo(p):
            ap.error("%s is inside the repository: the data is kept out of it" % p)
    try:
        release = a.release
        zp = a.zip
        if not zp:
            zp, release = download(a.work)
        rid = a.id or os.path.basename(a.out)[:-len(P.EXT)]
        if not a.out.endswith(P.EXT) or os.path.basename(a.out) != rid + P.EXT:
            ap.error("the output is named <region id>%s" % P.EXT)
        build(zp, a.out, rid, release)
    except (ValueError, OSError, KeyError, zipfile.BadZipFile) as e:
        print("error: %s" % e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
