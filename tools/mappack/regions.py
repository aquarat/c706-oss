# SPDX-License-Identifier: GPL-3.0-or-later
"""Build a country-sized region pack in parts (docs/design/maps.md, "Country
packs"). build.py holds a whole extract in memory (about 25 bytes of RAM per
byte of PBF), so a country is cut into parts of one zoom-8 tile each, built
in parallel, and the parts' tiles are merged into one pack. Every tile is
built in exactly one part (the part's zoom-8 tile covers all its
descendants), from an extract that reaches a margin beyond the part, so a
part's tiles are complete.

    # 1. plan: the parts and osmium extract configs (3 extracts each: one
    #    config with all 135 parts of the UK ran out of 30 GB, and runs of 10
    #    were killed at 26 GB for five EU countries)
    .venv/bin/python tools/mappack/regions.py plan --bbox -8.7,49.8,1.8,60.9 \\
        --dir work/gb --pbf united-kingdom-latest.osm.pbf
    # 2. cut the extracts (osmium-tool, in a container), one run per config,
    #    as the plan prints:
    osmium extract -c work/gb/extracts-00.json -s smart --overwrite united-kingdom-latest.osm.pbf
    # 3. build the parts and write the pack
    .venv/bin/python tools/mappack/regions.py build --dir work/gb -o gb.c7m --id gb \\
        --name "United Kingdom" --sea water_polygons.shp --jobs 5 \\
        [--version 2026-12-28] [--built UNIX] [--entry gb.json --url gb.c7m]

A part with no OSM data (open sea, or land outside the extract) still gets
its sea areas. Options match build.py's (labels on, default classes).
"""

import argparse
import json
import math
import os
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import build as B  # noqa: E402
import classes as C  # noqa: E402
import geom as G  # noqa: E402
import labels as L  # noqa: E402
import packwriter as W  # noqa: E402

PART_ZOOM = B.PART_ZOOM
MARGIN = 0.05            # degrees of extract beyond each part
BATCH = 3                # extracts per osmium run (10 were killed at 26 GB, packs.md)


def tile_lonlat(x, y, z):
    """North-west corner (lon, lat) of tile x, y at zoom z."""
    n = 1 << z
    lon = x / n * 360.0 - 180.0
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n))))
    return lon, lat


def parts_for(bbox, z=PART_ZOOM):
    """[(x, y)] of the zoom-z tiles meeting bbox, rows north to south."""
    ax, ay = G.lonlat_to_world(bbox[0], bbox[3])
    bx, by = G.lonlat_to_world(bbox[2], bbox[1])
    n = 1 << z
    return [(x, y) for y in range(int(ay * n), int(by * n) + 1)
            for x in range(int(ax * n), int(bx * n) + 1)]


def part_bbox(x, y, margin=MARGIN, z=PART_ZOOM):
    lon0, lat1 = tile_lonlat(x, y, z)
    lon1, lat0 = tile_lonlat(x + 1, y + 1, z)
    return (lon0 - margin, lat0 - margin, lon1 + margin, lat1 + margin)


def part_name(x, y):
    return "part-%d-%d.osm.pbf" % (x, y)


def plan(bbox, d, pbf, margin=MARGIN):
    os.makedirs(d, exist_ok=True)
    parts = parts_for(bbox)
    cfg = {"directory": os.path.abspath(d), "extracts": []}
    for x, y in parts:
        b = part_bbox(x, y, margin)
        cfg["extracts"].append({"output": part_name(x, y),
                                "bbox": [round(v, 6) for v in b]})
    ex = cfg["extracts"]
    configs = []
    for i in range(0, len(ex), BATCH):
        name = os.path.join(d, "extracts-%02d.json" % (i // BATCH))
        with open(name, "w") as f:
            json.dump({"directory": cfg["directory"], "extracts": ex[i:i + BATCH]}, f, indent=1)
        configs.append(name)
    with open(os.path.join(d, "plan.json"), "w") as f:
        json.dump({"bbox": list(bbox), "pbf": os.path.abspath(pbf), "zoom": PART_ZOOM,
                   "margin": margin, "parts": parts}, f, indent=1)
    return parts, configs


def _build_part(args):
    d, x, y, bbox, sea_path, enabled = args
    t0 = time.time()
    path = os.path.join(d, part_name(x, y))
    srcs = L.Sources()
    feats = []
    if os.path.exists(path):
        feats, _b, _s = B.read_osm(path, enabled, srcs)
    items = srcs.finish()
    nosm = len(feats)
    if sea_path:
        import sea as S
        feats += S.read_shp(sea_path, part_bbox(x, y, 0.01))
    levels = B.build_levels(feats, bbox=bbox, labels=items, sea=bool(sea_path),
                            part=(x, y, x, y))
    return (x, y, [(cfg["zoom"], tiles) for cfg, tiles in levels], nosm,
            time.time() - t0)


def pbf_source(path):
    """'name (replication timestamp)' of an OSM file, as build.read_osm gives."""
    src = os.path.basename(path)
    try:
        import osmium
        r = osmium.io.Reader(path, osmium.osm.osm_entity_bits.NOTHING)
        stamp = r.header().get("osmosis_replication_timestamp", "")
        r.close()
        if stamp:
            src += " (" + stamp + ")"
    except Exception:
        pass
    return src


def build(d, out, region_id, name, sea_path=None, jobs=4, version=None, built=None,
          entry=None, url="", log=print):
    with open(os.path.join(d, "plan.json")) as f:
        pl = json.load(f)
    bbox = tuple(pl["bbox"])
    enabled = C.default_enabled()
    work = [(d, x, y, bbox, sea_path, enabled) for x, y in pl["parts"]]
    # biggest extracts first, so the long ones do not finish last
    work.sort(key=lambda w: -(os.path.getsize(os.path.join(d, part_name(w[1], w[2])))
                              if os.path.exists(os.path.join(d, part_name(w[1], w[2]))) else 0))
    merged = dict((lc["zoom"], {}) for lc in C.LEVELS)
    t0 = time.time()
    if jobs > 1:
        import multiprocessing
        ctx = multiprocessing.get_context("fork")
        pool = ctx.Pool(jobs, maxtasksperchild=1)
        results = pool.imap_unordered(_build_part, work)
    else:
        pool = None
        results = (_build_part(w) for w in work)
    done = 0
    for x, y, levels, nosm, secs in results:
        done += 1
        for z, tiles in levels:
            m = merged[z]
            for k, v in tiles.items():
                if k in m:
                    raise ValueError("tile %d/%d/%d built twice" % (z, k[0], k[1]))
                m[k] = v
        log("part %d/%d (%d, %d): %d features, %s tiles, %.0f s" % (
            done, len(work), x, y, nosm, "/".join(str(len(t)) for _z, t in levels), secs))
    if pool is not None:
        pool.close()
        pool.join()
    log("parts built in %.0f s" % (time.time() - t0))
    levels = [(lc, merged[lc["zoom"]]) for lc in C.LEVELS]
    built = built if built is not None else int(time.time())
    version = version or time.strftime("%Y-%m-%d", time.gmtime())
    source = pbf_source(pl["pbf"])
    if sea_path:
        source += "; " + B.sea_source(sea_path)
    meta = B.make_meta(region_id, name, version, source, built, enabled, True, bool(sea_path))
    stats = W.write_pack(out, levels, meta, bbox, built, buffer=B.AREA_BUFFER, labels=True)
    for ls in stats["levels"]:
        log("z%d: %d tiles, %d bytes stored, directory %d bytes" % (
            ls["zoom"], ls["tiles"], ls["stored"], ls["dir"]))
    log("wrote %s: %d bytes (%d deduplicated tiles) in %.0f s" % (
        out, stats["size"], stats["dedup_tiles"], time.time() - t0))
    if entry:
        e = B.catalog_entry(region_id, name, version, bbox, stats, out, url, meta["built"], True)
        with open(entry, "w") as f:
            json.dump(e, f, indent=1, sort_keys=True)
            f.write("\n")
    return stats


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--bbox", required=True)
    p.add_argument("--dir", required=True)
    p.add_argument("--pbf", required=True)
    p.add_argument("--margin", type=float, default=MARGIN)
    b = sub.add_parser("build")
    b.add_argument("--dir", required=True)
    b.add_argument("-o", "--out", required=True)
    b.add_argument("--id", required=True)
    b.add_argument("--name", required=True)
    b.add_argument("--sea")
    b.add_argument("--jobs", type=int, default=4)
    b.add_argument("--version")
    b.add_argument("--built", type=int)
    b.add_argument("--entry")
    b.add_argument("--url", default="")
    a = ap.parse_args(argv)
    if a.cmd == "plan":
        parts, configs = plan(B.parse_box(a.bbox), a.dir, a.pbf, a.margin)
        print("%d parts; now cut the extracts:" % len(parts))
        for c in configs:
            print("  osmium extract -c %s -s smart --overwrite %s" % (
                os.path.abspath(c), os.path.abspath(a.pbf)))
        return 0
    build(a.dir, a.out, a.id, a.name, a.sea, a.jobs, a.version, a.built, a.entry, a.url)
    return 0


if __name__ == "__main__":
    sys.exit(main())
