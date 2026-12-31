# SPDX-License-Identifier: GPL-3.0-or-later
"""Inspect a region pack (.c7m).

    .venv/bin/python tools/mappack/mapdump.py pack.c7m              # header, levels, meta
    .venv/bin/python tools/mappack/mapdump.py pack.c7m --classes    # bytes per class and level
    .venv/bin/python tools/mappack/mapdump.py pack.c7m --tile 15/16301/10812   # decode one tile
    .venv/bin/python tools/mappack/mapdump.py pack.c7m --deflate    # what raw deflate would save
    .venv/bin/python tools/mappack/mapdump.py pack.c7m --labels     # label counts and bytes
    .venv/bin/python tools/mappack/mapdump.py pack.c7m --labels --tile 15/16301/10812
"""

import argparse
import json
import os
import sys
import zlib

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
_SRC = os.path.join(os.path.dirname(os.path.dirname(_HERE)), "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

import encode as E  # noqa: E402
import labels as L  # noqa: E402
from c706.maps import fmt  # noqa: E402
from c706.maps.pack import Pack  # noqa: E402


def iter_tiles(pack, li):
    """Yield (x, y, payload) for every tile of level li in directory order."""
    lev = pack.levels[li]
    for b in range(lev.nblocks):
        blk = pack._block(li, b)
        for i in range(len(blk) // fmt.ENTRY_LEN):
            k, _off, _ln = fmt.struct.unpack_from("<III", blk, i * fmt.ENTRY_LEN)
            x, y = fmt.unmorton(k)
            yield x, y, pack.tile(li, x, y)


def summary(pack, out):
    h = pack.header
    out.write("format %d, %d bytes, flags %#x, built %d, buffer %d\n" % (
        h.version, h.file_size, h.flags, h.built, h.buffer))
    out.write("bounds %.5f %.5f %.5f %.5f\n" % pack.bounds)
    for i, lev in enumerate(pack.levels):
        out.write("level %d: z%d (display %d..%d) %d tiles, x %d..%d y %d..%d, %d dir blocks\n" % (
            i, lev.zoom, lev.zmin, lev.zmax, lev.count, lev.x0, lev.x1, lev.y0, lev.y1,
            lev.nblocks))
    m = dict(pack.meta)
    m["classes"] = ",".join(c[0] for c in m.get("classes", []))
    out.write(json.dumps(m, indent=1, sort_keys=True) + "\n")


def class_stats(pack, out):
    names = pack.classes
    for li, lev in enumerate(pack.levels):
        per = {}
        total = 0
        for _x, _y, data in iter_tiles(pack, li):
            total += len(data)
            for cls, kind, feats in E.decode_tile(data):
                if kind == E.KIND_POINT:
                    continue
                e = per.setdefault(cls, [0, 0, 0])
                e[0] += len(feats)
                npts = 0
                for f in feats:
                    if kind == E.KIND_LINE:
                        npts += len(f)
                    else:
                        npts += sum(len(r) for r in f)
                e[1] += npts
                e[2] += len(E.encode_group(cls, kind, feats))
        out.write("z%d: %d bytes in %d tiles\n" % (lev.zoom, total, lev.count))
        for cls in sorted(per):
            f, p, b = per[cls]
            out.write("  %-18s %7d features %9d points %9d bytes (%.2f B/pt)\n" % (
                names[cls] if cls < len(names) else str(cls), f, p, b, b / max(p, 1)))


def deflate_stats(pack, out):
    for li, lev in enumerate(pack.levels):
        raw = 0
        comp = 0
        for _x, _y, data in iter_tiles(pack, li):
            raw += len(data)
            c = zlib.compressobj(9, zlib.DEFLATED, -15, 9)
            comp += min(len(data), len(c.compress(data) + c.flush()))
        out.write("z%d: raw %d, deflated %d (%.0f%%)\n" % (lev.zoom, raw, comp,
                                                           100.0 * comp / max(raw, 1)))


def _lnames(pack):
    lm = pack.meta.get("labels") or {}
    return lm.get("classes") or []


def label_stats(pack, out):
    """Labels per level and class: count, bytes of the label groups, the
    most labels in one tile."""
    names = _lnames(pack)
    for li, lev in enumerate(pack.levels):
        per = {}
        gbytes = 0
        most = 0
        total = 0
        for _x, _y, data in iter_tiles(pack, li):
            total += len(data)
            for _cls, kind, feats in E.decode_tile(data):
                if kind != E.KIND_POINT:
                    continue
                gbytes += len(L.encode_group(feats))
                most = max(most, len(feats))
                for f in feats:
                    per[f[0]] = per.get(f[0], 0) + 1
        out.write("z%d: %d label bytes of %d (%.1f%%), most in a tile %d\n" % (
            lev.zoom, gbytes, total, 100.0 * gbytes / max(total, 1), most))
        for c in sorted(per):
            out.write("  %-16s %7d\n" % (names[c] if c < len(names) else str(c), per[c]))


def dump_tile(pack, spec, out, labels=False):
    z, x, y = (int(v) for v in spec.split("/"))
    li = [i for i, lev in enumerate(pack.levels) if lev.zoom == z]
    if not li:
        out.write("no level z%d\n" % z)
        return 1
    data = pack.tile(li[0], x, y)
    if data is None:
        out.write("no tile %s\n" % spec)
        return 1
    out.write("tile %s: %d bytes\n" % (spec, len(data)))
    for cls, kind, feats in E.decode_tile(data):
        if kind == E.KIND_POINT:
            names = _lnames(pack)
            out.write("  labels: %d\n" % len(feats))
            for c, zmin, prio, key, ux, uy, value, text in feats if labels else feats[:5]:
                out.write("    %-14s z%-2d prio %3d key %6d (%4d, %4d)%s %s\n" % (
                    names[c] if c < len(names) else c, zmin, prio, key, ux, uy,
                    "" if value is None else " value %d" % value, ascii(text)))
            continue
        name = pack.classes[cls] if cls < len(pack.classes) else str(cls)
        out.write("  class %d %s kind %d: %d features\n" % (cls, name, kind, len(feats)))
        for f in feats[:3]:
            pts = f if kind == E.KIND_LINE else f[0]
            out.write("    %d pts: %s%s\n" % (len(pts), pts[:4], " ..." if len(pts) > 4 else ""))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("pack")
    ap.add_argument("--classes", action="store_true")
    ap.add_argument("--deflate", action="store_true")
    ap.add_argument("--tile")
    ap.add_argument("--labels", action="store_true")
    a = ap.parse_args(argv)
    pack = Pack(a.pack, cache_bytes=1 << 16)
    out = sys.stdout
    rc = 0
    if a.tile:
        rc = dump_tile(pack, a.tile, out, a.labels)
    elif a.labels:
        label_stats(pack, out)
    elif a.classes:
        class_stats(pack, out)
    elif a.deflate:
        deflate_stats(pack, out)
    else:
        summary(pack, out)
    pack.close()
    return rc


if __name__ == "__main__":
    sys.exit(main())
