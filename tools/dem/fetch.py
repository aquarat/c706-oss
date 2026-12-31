#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Download the Copernicus DEM tiles covering a bounding box (public AWS
open-data buckets, no account needed).

    .venv/bin/python tools/dem/fetch.py --bbox -2.75,51.40,-2.50,51.55 -o DIR [--product 30|90]

Files keep their Copernicus names. Tiles that do not exist (open sea) are
reported and skipped. Data licence and attribution: docs/design/dem.md.
"""

import argparse
import math
import os
import sys
import urllib.error
import urllib.request

BUCKET = {30: "https://copernicus-dem-30m.s3.amazonaws.com",
          90: "https://copernicus-dem-90m.s3.amazonaws.com"}


def tile_name(lat_s, lon_w, product=30):
    res = "10" if product == 30 else "30"
    ns = "N" if lat_s >= 0 else "S"
    ew = "E" if lon_w >= 0 else "W"
    return "Copernicus_DSM_COG_%s_%s%02d_00_%s%03d_00_DEM" % (res, ns, abs(lat_s), ew, abs(lon_w))


def tiles_for(bbox):
    minlon, minlat, maxlon, maxlat = bbox
    for la in range(int(math.floor(minlat)), int(math.ceil(maxlat))):
        for lo in range(int(math.floor(minlon)), int(math.ceil(maxlon))):
            yield la, lo


def fetch(bbox, out, product=30, log=print):
    os.makedirs(out, exist_ok=True)
    got = []
    for la, lo in tiles_for(bbox):
        name = tile_name(la, lo, product)
        path = os.path.join(out, name + ".tif")
        if os.path.exists(path):
            got.append(path)
            continue
        url = "%s/%s/%s.tif" % (BUCKET[product], name, name)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "c706-dem-fetch"})
            with urllib.request.urlopen(req, timeout=120) as r, open(path + ".part", "wb") as f:
                while True:
                    b = r.read(1 << 20)
                    if not b:
                        break
                    f.write(b)
            os.replace(path + ".part", path)
            got.append(path)
            log("%s: %d bytes" % (name, os.path.getsize(path)))
        except urllib.error.HTTPError as e:
            log("%s: HTTP %d (no tile: open sea?)" % (name, e.code))
    return got


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--bbox", required=True, help="minlon,minlat,maxlon,maxlat")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--product", type=int, default=30, choices=(30, 90))
    a = ap.parse_args(argv)
    fetch([float(x) for x in a.bbox.split(",")], a.out, a.product)
    return 0


if __name__ == "__main__":
    sys.exit(main())
