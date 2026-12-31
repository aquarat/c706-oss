# SPDX-License-Identifier: GPL-3.0-or-later
"""Write a region pack (.c7m). Layout in docs/design/maps.md."""

import hashlib
import json
import os
import struct
import sys
import zlib

_HERE = os.path.dirname(os.path.abspath(__file__))
_SRC = os.path.join(os.path.dirname(os.path.dirname(_HERE)), "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from c706.maps import fmt  # noqa: E402


def deflate_raw(data, level=9):
    c = zlib.compressobj(level, zlib.DEFLATED, -15, 9)
    return c.compress(data) + c.flush()


def write_pack(path, levels, meta, bounds, built, deflate=False, buffer=128, labels=False):
    """levels: list of (cfg, tiles) with cfg {"zoom","zmin","zmax"} and tiles
    {(x, y): payload bytes}. bounds: (min_lon, min_lat, max_lon, max_lat).
    labels: the payloads carry label groups (header flag FLAG_LABELS).
    Returns stats dict."""
    meta_b = json.dumps(meta, sort_keys=True, separators=(",", ":")).encode("utf-8")
    nlev = len(levels)
    levels_off = fmt.HEADER_LEN
    meta_off = levels_off + nlev * fmt.LEVEL_LEN
    pos = meta_off + len(meta_b)
    pos = (pos + 15) & ~15

    data = bytearray()
    seen = {}
    lev_recs = []
    sections = []
    stats = {"levels": [], "raw_bytes": 0, "stored_bytes": 0, "dedup_tiles": 0}
    flags = fmt.FLAG_LABELS if labels else 0
    for cfg, tiles in levels:
        keys = sorted(tiles.keys(), key=lambda t: fmt.morton(t[0], t[1]))
        entries = []
        lraw = 0
        lstored = 0
        for (x, y) in keys:
            raw = tiles[(x, y)]
            if not raw:
                continue
            lraw += len(raw)
            h = hashlib.sha1(raw).digest()
            if h in seen:
                off, ln = seen[h]
                stats["dedup_tiles"] += 1
            else:
                body = raw
                ln = len(raw)
                if deflate and len(raw) > 64:
                    c = deflate_raw(raw)
                    if len(c) < len(raw) * 0.9:
                        body = c
                        ln = len(c) | fmt.LEN_DEFLATE
                        flags |= fmt.FLAG_DEFLATE
                off = len(data)
                data += body
                seen[h] = (off, ln)
                lstored += len(body)
            entries.append((fmt.morton(x, y), off, ln))
        per = fmt.BLOCK_ENTRIES
        nblocks = (len(entries) + per - 1) // per
        index_off = pos
        index = b"".join(struct.pack("<I", entries[i * per][0]) for i in range(nblocks))
        pos += len(index)
        pos = (pos + 15) & ~15
        dir_off = pos
        dirb = b"".join(struct.pack("<III", k, o, ln) for k, o, ln in entries)
        pos += len(dirb)
        pos = (pos + 15) & ~15
        xs = [t[0] for t in keys] or [0]
        ys = [t[1] for t in keys] or [0]
        lev = fmt.Level(bytes(fmt.LEVEL_LEN))
        lev.zoom = cfg["zoom"]
        lev.zmin = cfg["zmin"]
        lev.zmax = cfg["zmax"]
        lev.count = len(entries)
        lev.dir_off = dir_off
        lev.nblocks = nblocks
        lev.index_off = index_off
        lev.per_block = per
        lev.x0, lev.y0, lev.x1, lev.y1 = min(xs), min(ys), max(xs), max(ys)
        lev_recs.append(lev)
        sections.append((index_off, index))
        sections.append((dir_off, dirb))
        stats["levels"].append({"zoom": cfg["zoom"], "tiles": len(entries), "raw": lraw,
                                "stored": lstored, "dir": len(dirb) + len(index)})
        stats["raw_bytes"] += lraw
        stats["stored_bytes"] += lstored
    data_off = (pos + 511) & ~511
    size = data_off + len(data)
    if size >= 1 << 32:
        raise ValueError("pack larger than 4 GiB (FAT32 limit)")
    b = bounds
    bounds_e7 = tuple(int(round(v * 1e7)) for v in (b[0], b[1], b[2], b[3]))
    head = fmt.pack_header(flags, size, bounds_e7, int(built), nlev, buffer, meta_off,
                           len(meta_b), levels_off, data_off)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(head)
        for lev in lev_recs:
            f.write(lev.pack())
        f.write(meta_b)
        for off, blob in sections:
            f.write(b"\0" * (off - f.tell()))
            f.write(blob)
        f.write(b"\0" * (data_off - f.tell()))
        f.write(data)
    os.replace(tmp, path)
    stats["size"] = size
    return stats


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(1 << 20)
            if not b:
                break
            h.update(b)
    return h.hexdigest()
