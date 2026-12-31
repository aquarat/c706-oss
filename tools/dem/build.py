#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build a .c7d elevation pack from Copernicus DEM GeoTIFF tiles.

    .venv/bin/python tools/dem/build.py SRC_DIR -o gb-rutland.c7d --id gb-rutland \
        --name Rutland --bbox -0.82,52.52,-0.43,52.76 [--res 3] [--tile 64] \
        [--version 2026-12-28] [--built UNIX] [--entry gb-rutland.json --url gb-rutland.c7d]

SRC_DIR holds Copernicus DSM COG tiles (Copernicus_DSM_COG_10_N52_00_W001_00_DEM.tif
from tools/dem/fetch.py, any file name); each is identified by its GeoTIFF
tie point, so GLO-30 (1") and GLO-90 (3") tiles both work. Needs Pillow with
libtiff (the .venv has it); no GDAL.

Per 1 x 1 degree cell touching the bounding box: the target grid has a
latitude step of --res arc-seconds and the Copernicus longitude factor for
the band (c706.dem.fmt.lon_factor). Each target sample is the mean of the
source samples in the box of the step's size centred on it (a 3 x 3 mean
from GLO-30 at 3"), rounded to whole metres. Tiles that do not touch the
bounding box are stored as no-data constants; constant tiles (sea) as
constants. --entry adds a "dem" object to a region's catalogue entry JSON
(tools/mappack/mkcatalog.py merges entries into catalog.json).

Format: docs/design/dem.md, src/c706/dem/fmt.py.
"""

import argparse
import array
import hashlib
import json
import math
import os
import struct
import sys
import time
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "src"))

from c706.dem import fmt  # noqa: E402

TOOL = "c706-dem 1"
LICENCE = "Copernicus DEM licence (GLO-30 Public / GLO-90)"
LICENCE_URL = ("https://dataspace.copernicus.eu/explore-data/data-collections/"
               "copernicus-contributing-missions/collections-description/COP-DEM")


def read_tif(path):
    """(lat_n, lon_w, lat_step_deg, lon_step_deg, w, h, array('f')) of a GeoTIFF."""
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = None
    im = Image.open(path)
    tags = im.tag_v2
    tp = tags.get(33922)
    sc = tags.get(33550)
    if tp is None or sc is None:
        raise ValueError("%s: no GeoTIFF tie point / pixel scale" % path)
    w, h = im.size
    if im.mode != "F":
        im = im.convert("F")
    a = array.array("f")
    a.frombytes(im.tobytes())
    if sys.byteorder != "little":
        a.byteswap()
    # Copernicus: RasterPixelIsPoint, tie point = first sample
    return tp[4], tp[3], sc[1], sc[0], w, h, a


def index_sources(src):
    """{(lat_s, lon_w): path} of the GeoTIFFs in src (a dir or a list of files)."""
    files = []
    if isinstance(src, str) and os.path.isdir(src):
        for n in sorted(os.listdir(src)):
            if n.lower().endswith((".tif", ".tiff")):
                files.append(os.path.join(src, n))
    else:
        files = list(src)
    out = {}
    from PIL import Image
    for p in files:
        im = Image.open(p)
        tp = im.tag_v2.get(33922)
        if tp is None:
            continue
        lat_n = int(round(tp[4]))
        lon_w = int(round(tp[3]))
        out[(lat_n - 1, lon_w)] = p
        im.close()
    return out


def cell_dims(lat_s, res):
    f = fmt.lon_factor(lat_s)
    return int(round(3600 / (res * f))), int(round(3600 / res)), f


def resample_cell(src, lat_s, lon_w, res, tile, rows_rng=None, cols_rng=None):
    """(nx, ny, lon factor, rows): target samples of one cell (lists of ints),
    computed only in rows_rng x cols_rng (others 0)."""
    lat_n, lon0, dlat, dlon, w, h, a = src
    src_res = dlat * 3600.0
    nx, ny, f = cell_dims(lat_s, res)
    rlo, rhi = rows_rng or (0, ny)
    clo, chi = cols_rng or (0, nx)
    rr = res / src_res
    rc = (res * f) / (dlon * 3600.0)
    if abs(rr - round(rr)) > 1e-6 or abs(rc - round(rc)) > 1e-6 or rr < 1 or rc < 1:
        raise ValueError("cell %d,%d: target step not a multiple of the source's" % (lat_s, lon_w))
    rr = int(round(rr))
    rc = int(round(rc))
    hr = rr // 2
    hc = rc // 2
    rows = []
    for r in range(ny):
        row = [0] * nx
        rows.append(row)
        if not rlo <= r < rhi:
            continue
        sr = r * rr
        r0 = max(0, sr - hr)
        r1 = min(h - 1, sr + hr)
        for c in range(clo, chi):
            sc = c * rc
            c0 = max(0, sc - hc)
            c1 = min(w - 1, sc + hc)
            s = 0.0
            k = 0
            for y in range(r0, r1 + 1):
                o = y * w
                for x in range(c0, c1 + 1):
                    v = a[o + x]
                    if v == v and -1000.0 < v < 9000.0:
                        s += v
                        k += 1
            row[c] = int(math.floor(s / k + 0.5)) if k else 0
    return nx, ny, f, rows


def encode_tile(rows, nx, ny, tr, tc, t):
    """(constant or None, payload bytes or None) of tile (tr, tc)."""
    vals = [0] * (t * t)
    for y in range(t):
        r = min(tr * t + y, ny - 1)
        row = rows[r]
        o = y * t
        for x in range(t):
            vals[o + x] = row[min(tc * t + x, nx - 1)]
    first = vals[0]
    if all(v == first for v in vals):
        return first, None
    res = fmt.predict_encode(vals, t)
    for v in res:
        if not -32767 <= v <= 32767:
            raise ValueError("residual out of int16 range")
    raw = struct.pack("<%dh" % len(res), *res)
    co = zlib.compressobj(9, zlib.DEFLATED, -fmt.WBITS, 9)
    return None, co.compress(raw) + co.flush()


def build(src, out, bbox, res=3, tile=64, pack_id="region", name=None, version=None,
          built=None, log=print, source_label=None):
    """Write the pack; returns a dict of figures (size, cells, tiles ...).
    src: a folder (or list) of GeoTIFFs, or {(lat_s, lon_w): read_tif()-like
    tuple} for synthetic data (tests); source_label then names the source."""
    sources = src if isinstance(src, dict) else index_sources(src)
    minlon, minlat, maxlon, maxlat = bbox
    built = int(built if built is not None else time.time())
    version = version or time.strftime("%Y-%m-%d", time.gmtime(built))
    cells = []
    for la in range(int(math.floor(minlat)), int(math.ceil(maxlat))):
        for lo in range(int(math.floor(minlon)), int(math.ceil(maxlon))):
            if (la, lo) in sources:
                cells.append((la, lo))
            else:
                log("cell %d,%d: no source tile (sea or missing): no data" % (la, lo))
    cells.sort()
    lat_step = int(round(res * 100))
    tiles = []          # (constant or None, payload)
    cell_recs = []
    products = set()
    for la, lo in cells:
        t0 = time.time()
        s = sources[(la, lo)]
        srcd = s if isinstance(s, tuple) else read_tif(s)
        products.add("GLO-30" if srcd[2] * 3600 < 2 else "GLO-90")
        nx, ny, f = cell_dims(la, res)
        tx = (nx + tile - 1) // tile
        ty = (ny + tile - 1) // tile
        dlat = res / 3600.0
        dlon = res * f / 3600.0
        need = {}
        for tr in range(ty):
            # tile box in degrees (sample positions), one sample of margin
            north = la + 1 - (tr * tile - 1) * dlat
            south = la + 1 - ((tr + 1) * tile) * dlat
            for tc in range(tx):
                west = lo + (tc * tile - 1) * dlon
                east = lo + ((tc + 1) * tile) * dlon
                need[(tr, tc)] = not (east < minlon or west > maxlon or north < minlat
                                      or south > maxlat)
        trs = [k[0] for k in need if need[k]]
        tcs = [k[1] for k in need if need[k]]
        rows = None
        if trs:
            rows = resample_cell(srcd, la, lo, res, tile,
                                 (min(trs) * tile, min(ny, (max(trs) + 1) * tile)),
                                 (min(tcs) * tile, min(nx, (max(tcs) + 1) * tile)))[3]
        first = len(tiles)
        for tr in range(ty):
            for tc in range(tx):
                if not need[(tr, tc)]:
                    tiles.append((fmt.NO_DATA, None))
                else:
                    tiles.append(encode_tile(rows, nx, ny, tr, tc, tile))
        lon_step = int(round(res * f * 100))
        cell_recs.append(struct.pack("<hhHHHHI", la, lo, nx, ny, lon_step, tx, first))
        log("cell %d,%d: %dx%d, %d tiles, %.1f s" % (la, lo, nx, ny, tx * ty, time.time() - t0))
    meta = {
        "id": pack_id, "name": name or pack_id, "version": version,
        "built": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(built)),
        "source": "Copernicus DEM %s" % "+".join(sorted(products)) if products else "none",
        "res_arcsec": res, "z": "m, rounded, EGM2008 heights", "tool": TOOL,
        "licence": LICENCE, "licence_url": LICENCE_URL,
        "attribution": fmt.ATTRIBUTION if "GLO-90" not in products
        else fmt.ATTRIBUTION.replace("WorldDEM-30", "WorldDEM-90"),
        "attribution_short": fmt.ATTRIBUTION_SHORT,
    }
    if source_label is not None:
        meta["source"] = source_label
        meta["attribution"] = meta["attribution_short"] = meta["licence"] = source_label
        meta.pop("licence_url")
    meta_b = json.dumps(meta, sort_keys=True, separators=(",", ":")).encode()
    meta_off = fmt.HEADER_LEN
    cell_off = meta_off + len(meta_b)
    cell_off += (-cell_off) % 4
    tile_off = cell_off + len(cell_recs) * fmt.CELL_LEN
    data_off = tile_off + len(tiles) * fmt.TILE_ENTRY
    entries = bytearray()
    payloads = []
    off = data_off
    for const, payload in tiles:
        if payload is None:
            entries += struct.pack("<iI", const, 0)
        else:
            entries += struct.pack("<II", off, len(payload))
            payloads.append(payload)
            off += len(payload)
    size = off
    b = (int(round(minlon * 1e7)), int(round(minlat * 1e7)), int(round(maxlon * 1e7)),
         int(round(maxlat * 1e7)))
    hdr = fmt.build_header(size, b, built, tile, lat_step, meta_off, len(meta_b), cell_off,
                           len(cell_recs), tile_off)
    with open(out + ".tmp", "wb") as fo:
        fo.write(hdr)
        fo.write(meta_b)
        fo.write(b"\0" * (cell_off - meta_off - len(meta_b)))
        for c in cell_recs:
            fo.write(c)
        fo.write(entries)
        for p in payloads:
            fo.write(p)
    os.replace(out + ".tmp", out)
    nconst = sum(1 for t in tiles if t[1] is None)
    return {"size": size, "cells": len(cell_recs), "tiles": len(tiles), "const_tiles": nconst,
            "meta": meta}


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def add_entry(entry_path, pack_path, url, version, res):
    """Add / replace the "dem" object of a region entry JSON (mkcatalog input)."""
    with open(entry_path) as f:
        e = json.load(f)
    e["dem"] = {"format": fmt.VERSION, "version": version, "res_arcsec": res,
                "size": os.path.getsize(pack_path), "sha256": sha256(pack_path), "url": url}
    with open(entry_path + ".tmp", "w") as f:
        json.dump(e, f, sort_keys=True, indent=1)
    os.replace(entry_path + ".tmp", entry_path)
    return e


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("src", help="folder of Copernicus GeoTIFF tiles")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--id", required=True)
    ap.add_argument("--name")
    ap.add_argument("--bbox", required=True, help="minlon,minlat,maxlon,maxlat")
    ap.add_argument("--res", type=int, default=3, choices=(1, 2, 3, 4, 6))
    ap.add_argument("--tile", type=int, default=64)
    ap.add_argument("--version")
    ap.add_argument("--built", type=int)
    ap.add_argument("--entry", help="region entry JSON to add the dem object to")
    ap.add_argument("--url", help="URL of the pack for --entry (default: file name)")
    a = ap.parse_args(argv)
    bbox = [float(x) for x in a.bbox.split(",")]
    r = build(a.src, a.out, bbox, a.res, a.tile, a.id, a.name, a.version, a.built)
    print("%s: %d bytes, %d cells, %d tiles (%d constant)" % (
        a.out, r["size"], r["cells"], r["tiles"], r["const_tiles"]))
    if a.entry:
        add_entry(a.entry, a.out, a.url or os.path.basename(a.out), r["meta"]["version"], a.res)
    return 0


if __name__ == "__main__":
    sys.exit(main())
