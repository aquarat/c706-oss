# SPDX-License-Identifier: GPL-3.0-or-later
"""Check a country's built packs before they are published
(docs/design/packs.md, "Validate"): the map pack, its elevation pack and its
routing pack are opened with the device's own readers, a sample of map tiles
is drawn with the host build of the C renderer, views are rendered at the
places of a places file, and its trips are searched with the host build of
the route search under the device's memory cap.

    .venv/bin/python tools/packs/check.py packs/ za [--places tools/packs/places/za.json] \\
        [--png shots/] [--tiles 400] [--mem 1.5] [--json result.json]

packs/ holds <id>.c7m and, when the country has them, <id>.c7d and <id>.c7n.
The places file: {"places": {"name": [lat, lon]}, "views": ["name", ...],
"trips": [["from", "to"], ...], "switch": [["from", "to", "ferry" | "steps" |
"any"], ...]}. `views` (default: every place) are rendered at zoom 11, 13 and
15; `trips` are searched with the default preferences; `switch` trips are
searched with the default and again with "Allow steps and ferries" on, and
the second route must use what the third field names.

What fails the check: a file the reader refuses; a pack whose id is not its
file name, or a routing pack whose version differs from the map pack's (an
elevation pack may keep an older version: its data is not OSM's); a tile the renderer
rejects; a view with no map; a place without an elevation; a routing pack
without node elevations; a trip that is not found in the memory given; a
route found with the default preferences that uses steps or a ferry; a route
without a climb figure. Exit status 1 when anything failed.
"""

import argparse
import json
import math
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(_HERE))
for p in (os.path.join(REPO, "src"), os.path.join(REPO, "sim", "hostmods"), REPO):
    if p not in sys.path:
        sys.path.insert(0, p)

MIB = 1 << 20
VIEW_ZOOMS = (11, 13, 15)
VIEW_W, VIEW_H = 320, 452


class Report:
    def __init__(self, log=print):
        self.log = log
        self.failed = []
        self.data = {}

    def ok(self, text):
        self.log("ok    " + text)

    def note(self, text):
        self.log("      " + text)

    def fail(self, text):
        self.failed.append(text)
        self.log("FAIL  " + text)


def crow_m(a, b):
    k = math.cos(math.radians((a[0] + b[0]) / 2.0))
    return math.hypot((b[0] - a[0]) * 111319.5, (b[1] - a[1]) * 111319.5 * k)


def _meta_checks(rep, what, meta, stem, version=None):
    if str(meta.get("id")) != stem:
        rep.fail("%s: pack id %r is not the file name %r" % (what, meta.get("id"), stem))
    if not meta.get("version"):
        rep.fail("%s: no version in the metadata" % what)
    elif version and meta["version"] != version:
        rep.fail("%s: version %s, the map pack is %s" % (what, meta["version"], version))
    for k in ("attribution", "licence"):
        if not meta.get(k):
            rep.fail("%s: no %s in the metadata" % (what, k))


# --- map ---------------------------------------------------------------------------

def sample_entries(pack, li, n):
    """About n (x, y) of level li, spread evenly over its directory."""
    from c706.maps import fmt
    lev = pack.levels[li]
    if not lev.count:
        return []
    step = max(1, lev.count // n)
    out = []
    i = 0
    while i < lev.count:
        b = i // lev.per_block
        if lev.dir is not None:
            blk = lev.dir
            j = i
        else:
            blk = pack._block(li, b)
            j = i - b * lev.per_block
        k = fmt.struct.unpack_from("<I", blk, j * fmt.ENTRY_LEN)[0]
        out.append(fmt.unmorton(k))
        i += step
    return out


def check_map(rep, path, places, views, png_dir, ntiles):
    import c7map
    import gfx
    from c706.maps import style
    from c706.maps.pack import Pack
    from c706.maps.view import MapView
    stem = os.path.basename(path)[:-4]
    try:
        pack = Pack(path)
    except Exception as e:
        rep.fail("map: %s does not open: %r" % (path, e))
        return None
    meta = pack.meta
    _meta_checks(rep, "map", meta, stem)
    rep.ok("map: format %d, version %s, %d bytes, bounds %.4f %.4f %.4f %.4f, labels %s, sea %s"
           % (pack.header.version, meta.get("version"), os.path.getsize(path),
              pack.bounds[0], pack.bounds[1], pack.bounds[2], pack.bounds[3],
              "yes" if meta.get("labels") else "no", "yes" if pack.sea else "no"))
    rep.note("source: %s" % meta.get("source"))
    surf = gfx.Surface(256, 256)
    levels = []
    for li, lev in enumerate(pack.levels):
        st = style.table(pack.classes, lev.zoom, "day")
        bad = feats = n = 0
        for x, y in sample_entries(pack, li, ntiles):
            data = pack.tile(li, x, y)
            n += 1
            rc = c7map.render(surf, data, st, 0, 0, 4096) if data is not None else -2
            if rc < 0:
                bad += 1
                if bad <= 3:
                    rep.fail("map: tile %d/%d/%d is rejected by the renderer (%d)"
                             % (lev.zoom, x, y, rc))
            else:
                feats += rc
        levels.append({"zoom": lev.zoom, "tiles": lev.count, "sampled": n, "bad": bad})
        (rep.fail if bad else rep.ok)("map: z%d %d tiles, %d sampled, %d rejected, %d features "
                                      "decoded" % (lev.zoom, lev.count, n, bad, feats))
    mv = MapView([pack], gfx, c7map)
    view = gfx.Surface(VIEW_W, VIEW_H)
    shots = []
    for name in views:
        lat, lon = places[name]
        blank = len(rep.failed)
        for zoom in VIEW_ZOOMS:
            mv.render(view, 0, 0, VIEW_W, VIEW_H, lat, lon, zoom, labels=8)
            row = {"place": name, "zoom": zoom, "tiles": mv.tiles_drawn,
                   "features": mv.features, "labels": mv.labels_placed}
            shots.append(row)
            if mv.tiles_drawn <= 0 or mv.features <= 0:
                rep.fail("map: no map at %s, zoom %d" % (name, zoom))
            if png_dir:
                from sim import png
                os.makedirs(png_dir, exist_ok=True)
                fn = "%s-%s-z%d.png" % (stem, "".join(
                    c if c.isascii() and c.isalnum() else "-" for c in name.lower()), zoom)
                png.save(os.path.join(png_dir, fn), view.buffer(), VIEW_W, VIEW_H)
        if len(rep.failed) > blank:
            continue
        rep.ok("map: %s drawn at zoom %s: %s features, %s labels" % (
            name, "/".join(str(z) for z in VIEW_ZOOMS),
            "/".join(str(r["features"]) for r in shots[-len(VIEW_ZOOMS):]),
            "/".join(str(r["labels"]) for r in shots[-len(VIEW_ZOOMS):])))
    rep.data["map"] = {"size": os.path.getsize(path), "version": meta.get("version"),
                       "levels": levels, "views": shots}
    pack.close()
    return meta.get("version")


# --- elevation -----------------------------------------------------------------------

def check_dem(rep, path, places, version):
    from c706.dem.pack import DemPack
    stem = os.path.basename(path)[:-4]
    try:
        dem = DemPack(path)
    except Exception as e:
        rep.fail("elevation: %s does not open: %r" % (path, e))
        return
    # the elevation pack is Copernicus data, not of the OSM snapshot: one kept
    # from an earlier build of the entry (the same bytes, the same name on the
    # host, nothing to download again) may carry an older version
    _meta_checks(rep, "elevation", dem.meta, stem, None)
    if version and dem.meta.get("version") != version:
        rep.note("elevation: version %s kept beside the map pack's %s" % (
            dem.meta.get("version"), version))
    rep.ok("elevation: format %d, %d\" grid, %d bytes" % (
        dem.header.version, dem.header.lat_step // 100, os.path.getsize(path)))
    rep.note("source: %s" % dem.meta.get("source"))
    got = []
    for name in sorted(places):
        e = dem.elevation(places[name][0], places[name][1])
        if e is None:
            rep.fail("elevation: no height at %s" % name)
        else:
            got.append("%s %d m" % (name, int(e + 0.5)))
    if got:
        rep.ok("elevation: " + ", ".join(got))
    rep.data["dem"] = {"size": os.path.getsize(path)}
    dem.close()


# --- routing ---------------------------------------------------------------------------

def find(pack, a, b, mem, prefs):
    """One search as the device runs it (the block of `mem` bytes, the
    weighted retry). -> dict: ok, reason, summary, route, snap distances."""
    import c7route
    from c706.maps import proj
    from c706.routing import summary
    from c706.routing.router import Router, RouteError
    out = {"ok": False, "reason": ""}
    r = Router(pack, c7route, mem_bytes=mem)
    try:
        r.set_prefs(prefs)
        sa = r.start(*proj.world(a[0], a[1]))
        # the destination as the device takes it: the nearest way, and the
        # nearest ridable one when that is walked or avoided
        tb = r.dest_targets(*proj.world(b[0], b[1]))
        sb = tb[0][0] if tb else None
        out["snap_m"] = (sa.dist_m if sa else None, sb.dist_m if sb else None)
        if sa is None or sb is None:
            raise RouteError("no_road")
        for _ in r.find(sa, tb, None, False):
            pass
        route = r.result
        out["ok"] = True
        out["route"] = route
        out["summary"] = summary.summarise(route, r.prefs)
    except RouteError as e:
        out["reason"] = e.reason
    finally:
        r.close()
    return out


def kinds_text(s):
    from c706.routing import summary
    out = []
    for k in summary.KINDS + summary.SURFACES[1:]:
        v = s.share(k)
        if v >= 0.5:
            out.append("%s %d %%" % (k, int(v + 0.5)))
    return ", ".join(out)


def _classes(route):
    from c706.routing import fmt as F
    return set(a & F.CLS_MASK for a in route.e_attr)


def _trip_row(name, a, b, res):
    row = {"trip": name, "crow_km": round(crow_m(a, b) / 1000.0, 2), "ok": res["ok"],
           "reason": res["reason"]}
    if res["ok"]:
        s = res["summary"]
        row.update({"km": round(s.length_m / 1000.0, 2), "min": int(s.seconds / 60 + 0.5),
                    "climb_m": None if s.ascent_m is None else int(s.ascent_m + 0.5),
                    "kinds": kinds_text(s), "notes": s.notes(),
                    "weight": res["route"].epsilon,
                    "steps_m": int(s.steps_m), "ferry_m": int(s.ferry_m),
                    "snap_m": [None if v is None else int(v) for v in res["snap_m"]]})
    return row


def _trip_line(row):
    if not row["ok"]:
        return "%s (%.1f km): not found (%s)" % (row["trip"], row["crow_km"], row["reason"])
    return "%s: %.1f km for %.1f km, %d min, climb %s m, weight %.1f; %s%s" % (
        row["trip"], row["km"], row["crow_km"], row["min"],
        "-" if row["climb_m"] is None else row["climb_m"], row["weight"], row["kinds"],
        "; " + "; ".join(row["notes"]) if row["notes"] else "")


def check_net(rep, path, places, trips, switch, mem, version):
    from c706.routing import fmt as F
    from c706.routing import profile
    from c706.routing.pack import NetPack
    stem = os.path.basename(path)[:-4]
    try:
        pack = NetPack(path)
    except Exception as e:
        rep.fail("routing: %s does not open: %r" % (path, e))
        return
    meta = pack.meta
    _meta_checks(rep, "routing", meta, stem, version)
    rep.ok("routing: format %d, %d bytes, %d tiles, %s nodes, %s edges" % (
        pack.header.version, os.path.getsize(path), pack.count, meta.get("nodes"),
        meta.get("edges")))
    rep.note("source: %s" % meta.get("source"))
    if not pack.elevation:
        rep.fail("routing: the pack has no node elevations (built without --dem)")
    rows = []
    for src, dst in trips:
        a, b = places[src], places[dst]
        res = find(pack, a, b, mem, profile.DEFAULT)
        row = _trip_row("%s to %s" % (src, dst), a, b, res)
        rows.append(row)
        if not res["ok"]:
            rep.fail("routing: " + _trip_line(row))
            continue
        cls = _classes(res["route"])
        if F.CLS_STEPS in cls or F.CLS_FERRY in cls:
            rep.fail("routing: %s uses steps or a ferry with the switch off" % row["trip"])
        elif pack.elevation and row["climb_m"] is None:
            rep.fail("routing: %s has no climb figure" % row["trip"])
        else:
            rep.ok("routing: " + _trip_line(row))
    on = dict(profile.DEFAULT)
    on[profile.STEPS] = 1
    for src, dst, need in switch:
        a, b = places[src], places[dst]
        off = find(pack, a, b, mem, profile.DEFAULT)
        row = _trip_row("%s to %s, switch off" % (src, dst), a, b, off)
        rows.append(row)
        if off["ok"] and (F.CLS_STEPS in _classes(off["route"])
                          or F.CLS_FERRY in _classes(off["route"])):
            rep.fail("routing: %s uses steps or a ferry" % row["trip"])
        else:
            rep.ok("routing: " + _trip_line(row))
        res = find(pack, a, b, mem, on)
        row = _trip_row("%s to %s, switch on" % (src, dst), a, b, res)
        rows.append(row)
        if not res["ok"]:
            rep.fail("routing: " + _trip_line(row))
            continue
        s = res["summary"]
        used = {"ferry": s.ferry_m > 0, "steps": s.steps_m > 0,
                "any": s.ferry_m > 0 or s.steps_m > 0}.get(need, False)
        (rep.ok if used else rep.fail)("routing: " + _trip_line(row) + (
            "" if used else " (expected: %s)" % need))
    rep.data["net"] = {"size": os.path.getsize(path), "nodes": meta.get("nodes"),
                       "edges": meta.get("edges"), "trips": rows}
    pack.close()


def check(packs_dir, region, places_file=None, png_dir=None, ntiles=400, mem=1.5, log=print):
    """-> Report."""
    rep = Report(log)
    cfg = {}
    if places_file:
        with open(places_file) as f:
            cfg = json.load(f)
    places = dict((k, tuple(v)) for k, v in (cfg.get("places") or {}).items())
    views = cfg.get("views") or sorted(places)
    mp = os.path.join(packs_dir, region + ".c7m")
    if not os.path.exists(mp):
        rep.fail("map: %s is missing" % mp)
        return rep
    version = check_map(rep, mp, places, views, png_dir, ntiles)
    dp = os.path.join(packs_dir, region + ".c7d")
    if os.path.exists(dp):
        check_dem(rep, dp, places, version)
    else:
        rep.note("no elevation pack (%s)" % dp)
    np_ = os.path.join(packs_dir, region + ".c7n")
    if os.path.exists(np_):
        check_net(rep, np_, places, cfg.get("trips") or [], cfg.get("switch") or [],
                  int(mem * MIB), version)
    else:
        rep.note("no routing pack (%s)" % np_)
    return rep


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("packs", help="folder of built packs")
    ap.add_argument("id", help="region id (<id>.c7m ...)")
    ap.add_argument("--places", help="places file (views and trips)")
    ap.add_argument("--png", help="folder for the rendered views")
    ap.add_argument("--tiles", type=int, default=400, help="tiles sampled per level")
    ap.add_argument("--mem", type=float, default=1.5, help="search memory, MiB")
    ap.add_argument("--json", help="write the figures here")
    a = ap.parse_args(argv)
    rep = check(a.packs, a.id, a.places, a.png, a.tiles, a.mem)
    if a.json:
        with open(a.json, "w") as f:
            json.dump(rep.data, f, indent=1, sort_keys=True)
            f.write("\n")
    if rep.failed:
        print("%s: %d check%s failed" % (a.id, len(rep.failed),
                                          "" if len(rep.failed) == 1 else "s"))
        return 1
    print("%s: all checks passed" % a.id)
    return 0


if __name__ == "__main__":
    sys.exit(main())
