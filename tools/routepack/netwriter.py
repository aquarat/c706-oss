# SPDX-License-Identifier: GPL-3.0-or-later
"""Write a routing pack (.c7n). Layout in docs/design/routing.md."""

import json
import os
import struct
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_SRC = os.path.join(os.path.dirname(os.path.dirname(_HERE)), "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from c706.routing import fmt as F  # noqa: E402


def _pad4(n):
    return (n + 3) & ~3


def write_pack(path, tiles, meta, bounds, built, zoom, flags=0):
    """tiles: {(tx, ty): (graph bytes, shape bytes)}; bounds in degrees
    (min lon, min lat, max lon, max lat). Returns a stats dict."""
    meta_b = json.dumps(meta, sort_keys=True, separators=(",", ":")).encode("utf-8")
    keys = sorted(tiles.keys(), key=lambda t: F.morton(t[0], t[1]))
    entries = []
    pos = 0
    for k in keys:
        graph, shape = tiles[k]
        entries.append((F.morton(k[0], k[1]), pos, len(graph), len(shape)))
        pos += _pad4(len(graph)) + _pad4(len(shape))
    data_len = pos
    per = F.BLOCK_ENTRIES
    nblocks = (len(entries) + per - 1) // per
    index = b"".join(struct.pack("<I", entries[i * per][0]) for i in range(nblocks))
    dirb = b"".join(struct.pack("<IIII", *e) for e in entries)
    index_off = (F.HEADER_LEN + len(meta_b) + 15) & ~15
    dir_off = (index_off + len(index) + 15) & ~15
    data_off = (dir_off + len(dirb) + 511) & ~511
    size = data_off + data_len
    if size >= 1 << 32:
        raise ValueError("pack larger than 4 GiB (FAT32 limit)")
    bounds_e7 = tuple(int(round(v * 1e7)) for v in bounds)
    head = F.pack_header(flags, size, bounds_e7, int(built), zoom, nblocks, len(meta_b),
                         len(entries), index_off, dir_off, data_off)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(head)
        f.write(meta_b)
        f.write(b"\0" * (index_off - f.tell()))
        f.write(index)
        f.write(b"\0" * (dir_off - f.tell()))
        f.write(dirb)
        f.write(b"\0" * (data_off - f.tell()))
        for k in keys:
            for blob in tiles[k]:
                f.write(blob)
                f.write(b"\0" * (_pad4(len(blob)) - len(blob)))
    os.replace(tmp, path)
    return {"size": size, "dir_bytes": len(dirb) + len(index), "data_off": data_off}
