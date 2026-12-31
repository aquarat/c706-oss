# SPDX-License-Identifier: GPL-3.0-or-later
"""Map labels for the region pack builder (docs/design/map-labels.md).

The builder picks label anchors, text, priority and the lowest display zoom
of each label; the device only transforms anchors, collides boxes on the
screen and draws (decision 261229-150144-70, answers in 261229-172445-71).

    srcs = Sources()                       # filled by build.read_osm()
    srcs.node(osm_id, tags, x, y)          # world [0, 1) coordinates
    srcs.way(osm_id, tags, pts)
    srcs.area(area_id, tags, rings)
    items = srcs.finish()                  # chains joined, keys assigned
    per_tile = level_labels(items, lcfg, lim)   # {(tx, ty): [label]}
    encode_group(per_tile[(tx, ty)])       # the kind-2 group body

Label group (class 255, kind 2, last in the payload; docs/design/maps.md):

    body   := u8 lversion (1) | label*nfeat
    label  := u8 lclass | u8 zflags | u8 prio | varint key | point
              | [zigzag varint value] | varint len | utf8 * len
    zflags := bits 0-3 lowest display zoom - 6, bit 4 value present,
              bits 5-7 zero (reserved)
    point  := zigzag varint dx | zigzag varint dy  (cursor from (0, 0) per group)

Road names are abbreviated (Road -> Rd, ...; owner, 2026-12-29) and taken
from OSM `name` (local names, not name:en). Host-side only (CPython).
"""

import math
import os
import struct
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_SRC = os.path.join(os.path.dirname(os.path.dirname(_HERE)), "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

LVERSION = 1
LABEL_CLASS = 255          # the group's class byte (after every geometry class)
KIND_LABEL = 2
MIN_ZOOM = 6               # zflags store zmin - 6 (6..21)
MAX_TEXT = 48              # bytes of UTF-8 per label (cut at a character)
SPACING_PX = 384           # road / river anchors about this far apart on screen
ANCHOR_ZCAP = 17           # no denser anchors above this display zoom
TILE_CAP = 96              # labels per tile and level at most (lowest prio dropped)
FIT_PAD = 12               # a road carries its name when longer than text + this

# Label classes: the device styles them by name (src/c706/maps/labels.py),
# so the names are the contract, the ids only index meta "labels.classes".
CLASSES = [
    "place_city", "place_town", "place_village", "place_suburb", "place_hamlet",
    "road_major", "road_minor", "road_ref", "water_line", "water_area", "peak",
    "poi_water", "poi_toilets", "poi_bike_shop", "poi_bike_repair", "poi_cafe", "poi_pub",
]
CLASS_ID = dict((n, i) for i, n in enumerate(CLASSES))

# Lowest display zoom per class (the builder raises it when a label does not fit)
ZMIN = {
    "place_city": 8, "place_town": 10, "place_village": 12, "place_suburb": 14,
    "place_hamlet": 14, "road_major": 14, "road_minor": 15, "road_ref": 10,
    "water_line": 13, "water_area": 11, "peak": 13,
    "poi_water": 15, "poi_toilets": 15, "poi_bike_shop": 15, "poi_bike_repair": 15,
    "poi_cafe": 15, "poi_pub": 16,
}

PLACES = {"city": "place_city", "town": "place_town", "village": "place_village",
          "suburb": "place_suburb", "quarter": "place_suburb", "neighbourhood": "place_hamlet",
          "hamlet": "place_hamlet"}
PLACE_POP = {"place_city": 100000, "place_town": 10000, "place_village": 1000,
             "place_suburb": 5000, "place_hamlet": 100}

# highway -> (road rank 0 = most important, ref zmin or None)
ROADS = {
    "motorway": (0, 10), "trunk": (1, 10), "primary": (2, 12), "secondary": (3, 13),
    "tertiary": (4, 14), "motorway_link": (5, None), "trunk_link": (5, None),
    "primary_link": (5, None), "secondary_link": (5, None), "tertiary_link": (5, None),
    "residential": (6, None), "unclassified": (6, None), "living_street": (7, None),
    "road": (7, None), "pedestrian": (7, None), "cycleway": (8, None),
}
WATERWAYS = {"river": 0, "canal": 1}

# The suffix word of a road name -> its abbreviation (owner, 2026-12-29: "Road"
# -> "Rd", "Street" -> "St", "Lane" -> "Ln", "Avenue" -> "Ave", etc.). Only the
# last word (or the word before a trailing compass word) is shortened, so
# "Park Road" becomes "Park Rd" and "Lane End" stays as it is.
ABBREV = {
    "Road": "Rd", "Street": "St", "Lane": "Ln", "Avenue": "Ave", "Drive": "Dr",
    "Close": "Cl", "Crescent": "Cres", "Court": "Ct", "Place": "Pl", "Square": "Sq",
    "Terrace": "Terr", "Gardens": "Gdns", "Grove": "Gr", "Boulevard": "Blvd",
    "Highway": "Hwy", "Parade": "Pde", "Mews": "Mews",
}
COMPASS = {"North": "N", "South": "S", "East": "E", "West": "W"}


def abbreviate(name):
    """Shorten a road name's suffix: 'High Street' -> 'High St',
    'London Road North' -> 'London Rd N', 'Hauptstraße' -> 'Hauptstr.'."""
    words = name.split(" ")
    if len(words) >= 3 and words[-1] in COMPASS and words[-2] in ABBREV:
        words[-1] = COMPASS[words[-1]]
        words[-2] = ABBREV[words[-2]]
        return " ".join(words)
    if len(words) >= 2 and words[-1] in ABBREV:
        words[-1] = ABBREV[words[-1]]
        return " ".join(words)
    w = words[-1]
    for suf in ("straße", "strasse"):
        if len(w) > len(suf) and w.endswith(suf):
            words[-1] = w[:-len(suf)] + "str."
            return " ".join(words)
    if w in ("Straße", "Strasse") and len(words) >= 2:
        words[-1] = "Str."
        return " ".join(words)
    return name


def clip_text(s):
    """At most MAX_TEXT bytes of UTF-8, cut at a character boundary."""
    s = " ".join(s.split())
    b = s.encode("utf-8")
    if len(b) <= MAX_TEXT:
        return s
    return b[:MAX_TEXT].decode("utf-8", "ignore")


# --- text widths (the device font's advances) ---------------------------------

_ADV = {}


def _advances(font):
    adv = _ADV.get(font)
    if adv is None:
        mod = __import__("c706.fonts." + font, None, None, ("DATA",))
        data = mod.DATA
        n = struct.unpack_from("<H", data, 10)[0]
        adv = {}
        for i in range(n):
            cp, _off, _w, _h, _xo, _yo, a = struct.unpack_from("<IIBBbbB", data, 16 + 16 * i)
            adv[cp] = a
        _ADV[font] = adv
    return adv


def text_width(s, font="ui14"):
    adv = _advances(font)
    q = adv.get(ord("?"), 8)
    return sum(adv.get(ord(c), q) for c in s)


# --- sources -------------------------------------------------------------------

class Item:
    """A label source after Sources.finish(): a point or a chain of points.

    kind 'pt': pts = [(x, y)] (world [0, 1)); 'line': pts = polyline.
    prio 0..255 (0 most important); zmin: lowest display zoom; value: int or
    None (peak elevation, m); size: for water areas, sqrt(area) in world units
    (the label shows once that is wider than its text)."""
    __slots__ = ("cls", "text", "kind", "pts", "prio", "zmin", "value", "key", "sort",
                 "size", "ref_text", "ref_zmin")

    def __init__(self, cls, text, kind, pts, prio, zmin, value=None, sort=None, size=None):
        self.cls = cls
        self.text = text
        self.kind = kind
        self.pts = pts
        self.prio = prio
        self.zmin = zmin
        self.value = value
        self.key = 0
        self.sort = sort
        self.size = size
        self.ref_text = None
        self.ref_zmin = None


def _int(v):
    try:
        return int(float(str(v).replace(",", "").split(";")[0].strip()))
    except (TypeError, ValueError):
        return None


def _ele(v):
    if v is None:
        return None
    s = str(v).strip().lower().replace(",", ".")
    for suf in (" m", "m"):
        if s.endswith(suf):
            s = s[:-len(suf)].strip()
    try:
        return int(round(float(s)))
    except ValueError:
        return None


def poi_class(tags):
    """The cycling POI class of a node or area's tags, or None."""
    if tags.get("access") in ("private", "no", "customers") and tags.get("amenity") == "toilets":
        return None
    a = tags.get("amenity")
    if a == "drinking_water" and tags.get("drinking_water") != "no":
        return "poi_water"
    if tags.get("man_made") == "water_tap" and tags.get("drinking_water") == "yes":
        return "poi_water"
    if a == "toilets":
        return "poi_toilets"
    if tags.get("shop") == "bicycle":
        return "poi_bike_shop"
    if a == "bicycle_repair_station":
        return "poi_bike_repair"
    if a == "cafe":
        return "poi_cafe"
    if a == "pub":
        return "poi_pub"
    return None


POI_PRIO = {"poi_water": 10, "poi_toilets": 20, "poi_bike_shop": 30, "poi_bike_repair": 40,
            "poi_cafe": 50, "poi_pub": 60}


def label_point(rings):
    """A point inside an area for its label: the centroid of the outer ring
    when it lies inside the area, else the middle of the widest stretch of
    the horizontal line through the bounding box's centre."""
    outer = rings[0]
    a = 0.0
    cx = cy = 0.0
    n = len(outer)
    for i in range(n):
        x0, y0 = outer[i]
        x1, y1 = outer[(i + 1) % n]
        f = x0 * y1 - x1 * y0
        a += f
        cx += (x0 + x1) * f
        cy += (y0 + y1) * f
    if a != 0:
        cx /= 3.0 * a
        cy /= 3.0 * a
        if _inside(rings, cx, cy):
            return cx, cy
    ys = [p[1] for p in outer]
    y = (min(ys) + max(ys)) / 2.0
    xs = []
    for r in rings:
        m = len(r)
        for i in range(m):
            x0, y0 = r[i]
            x1, y1 = r[(i + 1) % m]
            if (y0 <= y) != (y1 <= y):
                xs.append(x0 + (y - y0) * (x1 - x0) / (y1 - y0))
    xs.sort()
    best = None
    for i in range(0, len(xs) - 1, 2):
        w = xs[i + 1] - xs[i]
        if best is None or w > best[0]:
            best = (w, (xs[i] + xs[i + 1]) / 2.0)
    if best is None:
        return outer[0]
    return best[1], y


def _inside(rings, x, y):
    c = False
    for r in rings:
        m = len(r)
        for i in range(m):
            x0, y0 = r[i]
            x1, y1 = r[(i + 1) % m]
            if (y0 <= y) != (y1 <= y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
                c = not c
    return c


class Sources:
    """Collects label sources while the extract is read; finish() joins road
    and river ways into chains and numbers the labels' keys."""

    def __init__(self):
        self.points = []           # Item (kind 'pt')
        self.ways = {}             # (family, text) -> [(osm id, rank, highway, pts, ref)]

    def node(self, oid, tags, x, y):
        name = tags.get("name")
        pl = tags.get("place")
        if pl in PLACES and name:
            cls = PLACES[pl]
            pop = _int(tags.get("population"))
            if pop is None or pop < 0:
                pop = PLACE_POP[cls]
            prio = max(0, 200 - int(12 * math.log(pop + 1, 2)))
            self.points.append(Item(cls, clip_text(name), "pt", [(x, y)], prio, ZMIN[cls],
                                    sort=(0, oid)))
            return
        if tags.get("natural") in ("peak", "volcano") and name:   # Teide is a volcano
            ele = _ele(tags.get("ele"))
            prio = 100 - min(100, ele // 10) if ele is not None and ele > 0 else 110
            z = ZMIN["peak"] if ele is not None else 15
            self.points.append(Item("peak", clip_text(name), "pt", [(x, y)], prio, z, ele,
                                    sort=(0, oid)))
            return
        cls = poi_class(tags)
        if cls is not None:
            self._poi(cls, name, x, y, (0, oid))

    def _poi(self, cls, name, x, y, sort):
        z = ZMIN[cls]
        self.points.append(Item(cls, clip_text(name or ""), "pt", [(x, y)],
                                POI_PRIO[cls] - (5 if name else 0), z, sort=sort))

    def area(self, aid, tags, rings):
        cls = poi_class(tags)
        if cls is not None:
            x, y = label_point(rings)
            self._poi(cls, tags.get("name"), x, y, (1, aid))
            return
        name = tags.get("name")
        if not name:
            return
        if tags.get("natural") == "water" or tags.get("landuse") == "reservoir":
            area = 0.0
            for i, r in enumerate(rings):
                v = abs(_shoelace(r))
                area += v if i == 0 else -v
            if area <= 0:
                return
            x, y = label_point(rings)
            size = math.sqrt(area)
            # bigger lakes first; 1 world unit = 40,075 km at the equator
            prio = max(0, 120 - int(8 * math.log(1 + size * 4.0e7, 2)))
            self.points.append(Item("water_area", clip_text(name), "pt", [(x, y)], prio,
                                    ZMIN["water_area"], sort=(1, aid), size=size))

    def way(self, oid, tags, pts):
        hw = tags.get("highway")
        if hw in ROADS:
            name = tags.get("name")
            ref = tags.get("ref")
            ref = clip_text(ref.replace(";", " / ")) if ref else ""
            if name:
                key = ("road", abbreviate(clip_text(name)))
            elif ref:
                key = ("ref", ref)
            else:
                return
            self.ways.setdefault(key, []).append((oid, ROADS[hw][0], hw, pts, ref))
            return
        ww = tags.get("waterway")
        if ww in WATERWAYS and tags.get("name"):
            key = ("water", clip_text(tags["name"]))
            self.ways.setdefault(key, []).append((oid, WATERWAYS[ww], ww, pts, ""))

    def finish(self):
        """-> list of Item, keys assigned (deterministic)."""
        items = []
        for key in sorted(self.ways):
            family, text = key
            name = text if family != "ref" else ""
            ways = sorted(self.ways[key], key=lambda w: w[0])
            for chain, rank, hw, ref in _chains(ways):
                length = _length(chain)
                lm = length * 40075016.0   # metres at the equator; only for priority
                bonus = min(9, int(math.log(1 + lm / 100.0, 2)))
                if family == "water":
                    cls = "water_line"
                    prio = 20 + 10 * rank + 9 - bonus
                    it = Item(cls, name, "line", chain, prio, ZMIN[cls], sort=key)
                else:
                    if rank <= 4 and name:
                        cls = "road_major"
                    else:
                        cls = "road_minor" if name else "road_ref"
                    prio = [0, 10, 20, 40, 60, 70, 100, 110, 130][rank] + 9 - bonus
                    zr = ROADS.get(hw, (0, None))[1]
                    it = Item(cls, name or ref, "line", chain, prio,
                              ZMIN[cls] if name else (zr or 15), sort=key)
                    if name and ref and zr is not None:
                        it.ref_text = ref       # shown below zoom 15 instead of the name
                        it.ref_zmin = zr
                items.append(it)
        items.extend(self.points)
        # keys: one per (class family, text) for roads and rivers, so the
        # device draws a long road's name once per view; one per object else
        names = sorted(set(it.text for it in items if it.kind == "line"))
        nid = dict((n, i) for i, n in enumerate(names))
        k = len(names)
        rest = sorted([it for it in items if it.kind != "line"],
                      key=lambda it: (it.cls, it.sort))
        for it in items:
            if it.kind == "line":
                it.key = nid[it.text]
        for it in rest:
            it.key = k
            k += 1
        return items


def _shoelace(r):
    s = 0.0
    n = len(r)
    for i in range(n):
        x0, y0 = r[i]
        x1, y1 = r[(i + 1) % n]
        s += x0 * y1 - x1 * y0
    return s * 0.5


def _length(pts):
    s = 0.0
    for i in range(1, len(pts)):
        s += math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1])
    return s


def _chains(ways):
    """Join ways that meet end to end where exactly two ends meet (the same
    rule as build.merge_lines) -> [(points, best rank, its highway value,
    the ref of the best-ranked way that has one)]."""
    pieces = [list(w[3]) for w in ways]
    ranks = [w[1] for w in ways]
    hws = [w[2] for w in ways]
    refs = [w[4] for w in ways]
    ends = {}
    for i, p in enumerate(pieces):
        for e in (p[0], p[-1]):
            ends.setdefault(e, []).append(i)
    used = [False] * len(pieces)
    out = []
    for i in range(len(pieces)):
        if used[i]:
            continue
        used[i] = True
        cur = pieces[i]
        best = (ranks[i], hws[i])
        bref = (ranks[i], refs[i]) if refs[i] else None
        for forward in (True, False):
            while True:
                pt = cur[-1] if forward else cur[0]
                lst = ends[pt]
                if len(lst) != 2:
                    break
                cand = [k for k in lst if not used[k]]
                if len(cand) != 1:
                    break
                j = cand[0]
                q = pieces[j]
                used[j] = True
                if (ranks[j], hws[j]) < best:
                    best = (ranks[j], hws[j])
                if refs[j] and (bref is None or (ranks[j], refs[j]) < bref):
                    bref = (ranks[j], refs[j])
                if forward:
                    cur = cur + (q[1:] if q[0] == pt else q[::-1][1:])
                else:
                    cur = (q[:-1] if q[-1] == pt else q[::-1][:-1]) + cur
        if len(cur) >= 2:
            out.append((cur, best[0], best[1], bref[1] if bref else ""))
    return out


# --- per level -----------------------------------------------------------------

def _at(pts, cum, d):
    """The point at distance d along a polyline (cum: cumulative lengths)."""
    lo = 0
    hi = len(cum) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if cum[mid] <= d:
            lo = mid
        else:
            hi = mid
    seg = cum[hi] - cum[lo]
    t = (d - cum[lo]) / seg if seg > 0 else 0.0
    x0, y0 = pts[lo]
    x1, y1 = pts[hi]
    return x0 + (x1 - x0) * t, y0 + (y1 - y0) * t


def _anchors(pts, z0, zcap, width_px):
    """[(x, y, zmin)] along a chain: the middle once the chain is longer than
    its text at display zoom z (from z0), then midpoints of halves, quarters,
    ... each from the zoom at which they are SPACING_PX apart on the screen
    (up to zcap)."""
    cum = [0.0]
    for i in range(1, len(pts)):
        cum.append(cum[-1] + math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]))
    length = cum[-1]
    if length <= 0:
        return []
    out = []
    zfit = None
    for z in range(z0, zcap + 1):
        if length * 256.0 * (1 << z) >= width_px + FIT_PAD:
            zfit = z
            break
    if zfit is None:
        return []
    out.append(_at(pts, cum, length / 2.0) + (zfit,))
    # depth j adds the odd multiples of length / 2^(j+1) (1/4 and 3/4, then
    # 1/8, 3/8, ...), from the zoom at which neighbouring anchors are
    # SPACING_PX apart on the screen
    j = 1
    while j <= 12:
        den = 1 << (j + 1)
        z = zfit
        while z <= zcap and length * 256.0 * (1 << z) < SPACING_PX * den:
            z += 1
        if z > zcap:
            break
        for m in range(1, den, 2):
            out.append(_at(pts, cum, length * m / den) + (z,))
        j += 1
    return out


def level_labels(items, lcfg, lim=None):
    """{(tx, ty): [(lclass, zmin, prio, key, ux, uy, value, text)]} for one
    stored level; ux, uy in tile units (0..4095)."""
    z = lcfg["zoom"]
    band0 = max(lcfg["zmin"], MIN_ZOOM)
    band1 = lcfg["zmax"]
    if band1 < MIN_ZOOM:
        return {}
    n = 1 << z
    world = float(n * 4096)
    out = {}

    def put(cls, zmin, prio, key, x, y, value, text):
        if text == "" and not cls.startswith("poi_"):
            return
        ux = x * world
        uy = y * world
        tx = int(ux // 4096)
        ty = int(uy // 4096)
        if not (0 <= tx < n and 0 <= ty < n):
            return
        if lim and not (lim[0] <= tx <= lim[2] and lim[1] <= ty <= lim[3]):
            return
        qx = int(math.floor(ux - tx * 4096 + 0.5))
        qy = int(math.floor(uy - ty * 4096 + 0.5))
        qx = min(max(qx, 0), 4095)
        qy = min(max(qy, 0), 4095)
        out.setdefault((tx, ty), []).append((CLASS_ID[cls], zmin, prio, key, qx, qy, value,
                                             text))

    for it in items:
        if it.kind == "pt":
            zmin = max(it.zmin, band0)
            if it.size is not None:
                # water areas: once the area is about as wide as its name
                w = text_width(it.text)
                zz = zmin
                while zz <= band1 and it.size * 256.0 * (1 << zz) < w:
                    zz += 1
                zmin = zz
            if zmin > band1:
                continue
            x, y = it.pts[0]
            put(it.cls, zmin, it.prio, it.key, x, y, it.value, it.text)
            continue
        # chains: the ref below zoom 15 where a road has one, else the name
        text = it.text
        cls = it.cls
        z0 = it.zmin
        if it.ref_text is not None and band1 < 15:
            text = it.ref_text
            cls = "road_ref"
            z0 = it.ref_zmin
        z0 = max(z0, band0)
        if z0 > band1:
            continue
        w = text_width(text)
        for x, y, zm in _anchors(it.pts, z0, min(band1, ANCHOR_ZCAP), w):
            put(cls, zm, it.prio, it.key, x, y, None, text)
    for k in out:
        lst = out[k]
        # labels seen at lower zooms first: the cap drops the most detailed
        lst.sort(key=lambda r: (r[1], r[2], r[3], r[4], r[5]))
        if len(lst) > TILE_CAP:
            del lst[TILE_CAP:]
    return out


# --- encoding ------------------------------------------------------------------

def _varint(out, v):
    if v < 0:
        raise ValueError("negative varint")
    while v >= 0x80:
        out.append((v & 0x7F) | 0x80)
        v >>= 7
    out.append(v)


def _zz(v):
    return v << 1 if v >= 0 else ((-v) << 1) - 1


def encode_group(labels):
    """The kind-2 group (header included) for a tile's labels, or b''."""
    if not labels:
        return b""
    body = bytearray([LVERSION])
    cx = cy = 0
    for cls, zmin, prio, key, x, y, value, text in labels:
        zf = (min(max(zmin, MIN_ZOOM), MIN_ZOOM + 15) - MIN_ZOOM) | (0x10 if value is not None
                                                                     else 0)
        body.append(cls)
        body.append(zf)
        body.append(min(max(prio, 0), 255))
        _varint(body, key)
        _varint(body, _zz(x - cx))
        _varint(body, _zz(y - cy))
        cx = x
        cy = y
        if value is not None:
            _varint(body, _zz(value))
        b = text.encode("utf-8")
        _varint(body, len(b))
        body += b
    out = bytearray([LABEL_CLASS, KIND_LABEL])
    _varint(out, len(labels))
    _varint(out, len(body))
    return bytes(out + body)


def decode_group(body, nfeat):
    """-> [(lclass, zmin, prio, key, x, y, value, text)] (tools and tests)."""
    from encode import get_varint, unzigzag
    if not body or body[0] != LVERSION:
        return []
    pos = 1
    cx = cy = 0
    out = []
    for _ in range(nfeat):
        cls = body[pos]
        zf = body[pos + 1]
        prio = body[pos + 2]
        pos += 3
        if zf & 0xE0:
            raise ValueError("reserved label flags")
        key, pos = get_varint(body, pos)
        dx, pos = get_varint(body, pos)
        dy, pos = get_varint(body, pos)
        cx += unzigzag(dx)
        cy += unzigzag(dy)
        value = None
        if zf & 0x10:
            v, pos = get_varint(body, pos)
            value = unzigzag(v)
        n, pos = get_varint(body, pos)
        text = bytes(body[pos:pos + n]).decode("utf-8")
        pos += n
        out.append((cls, (zf & 15) + MIN_ZOOM, prio, key, cx, cy, value, text))
    if pos != len(body):
        raise ValueError("label group length mismatch")
    return out
