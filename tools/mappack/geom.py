# SPDX-License-Identifier: GPL-3.0-or-later
"""Geometry for the region pack builder: Web Mercator, Douglas-Peucker,
rectangle clipping of polylines and polygons, quantisation.

Coordinates are floats in "level units": world x, y in [0, 1) times
2**zoom * 4096, so one tile is 4096 units wide and tile (tx, ty) covers
[tx*4096, (tx+1)*4096). Host-side only (CPython).
"""

import math

EXTENT = 4096
MAX_LAT = 85.05112878


def lonlat_to_world(lon, lat):
    """lon/lat in degrees -> Web Mercator world coordinates in [0, 1)."""
    lat = max(-MAX_LAT, min(MAX_LAT, lat))
    x = (lon + 180.0) / 360.0
    s = math.sin(math.radians(lat))
    y = 0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)
    return x, y


def world_to_lonlat(x, y):
    lon = x * 360.0 - 180.0
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y))))
    return lon, lat


# --- Douglas-Peucker -------------------------------------------------------

def _seg_dist2(px, py, ax, ay, bx, by):
    dx = bx - ax
    dy = by - ay
    d2 = dx * dx + dy * dy
    if d2 == 0:
        ex = px - ax
        ey = py - ay
        return ex * ex + ey * ey
    t = ((px - ax) * dx + (py - ay) * dy) / d2
    if t < 0:
        t = 0.0
    elif t > 1:
        t = 1.0
    ex = px - (ax + t * dx)
    ey = py - (ay + t * dy)
    return ex * ex + ey * ey


def simplify(pts, tol):
    """Douglas-Peucker on a list of (x, y); keeps the end points."""
    n = len(pts)
    if n <= 2 or tol <= 0:
        return list(pts)
    keep = bytearray(n)
    keep[0] = keep[n - 1] = 1
    tol2 = tol * tol
    stack = [(0, n - 1)]
    while stack:
        a, b = stack.pop()
        if b <= a + 1:
            continue
        ax, ay = pts[a]
        bx, by = pts[b]
        best = -1.0
        bi = -1
        for i in range(a + 1, b):
            px, py = pts[i]
            d = _seg_dist2(px, py, ax, ay, bx, by)
            if d > best:
                best = d
                bi = i
        if best > tol2:
            keep[bi] = 1
            stack.append((a, bi))
            stack.append((bi, b))
    return [pts[i] for i in range(n) if keep[i]]


def simplify_ring(ring, tol):
    """Simplify a closed ring (first point not repeated at the end)."""
    n = len(ring)
    if n <= 3 or tol <= 0:
        return list(ring)
    x0, y0 = ring[0]
    far = 0
    best = -1.0
    for i in range(1, n):
        dx = ring[i][0] - x0
        dy = ring[i][1] - y0
        d = dx * dx + dy * dy
        if d > best:
            best = d
            far = i
    a = simplify(ring[:far + 1], tol)
    b = simplify(ring[far:] + [ring[0]], tol)
    out = a[:-1] + b[:-1]
    return out


def ring_area(ring):
    """Signed shoelace area (y down: positive = clockwise on screen)."""
    s = 0.0
    n = len(ring)
    for i in range(n):
        x0, y0 = ring[i]
        x1, y1 = ring[(i + 1) % n]
        s += x0 * y1 - x1 * y0
    return s * 0.5


def line_length(pts):
    s = 0.0
    for i in range(1, len(pts)):
        s += math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1])
    return s


def bbox(pts):
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


# --- clipping ----------------------------------------------------------------

def clip_line(pts, x0, y0, x1, y1):
    """Clip a polyline to the rectangle; returns a list of pieces (lists of points)."""
    out = []
    cur = []
    for i in range(1, len(pts)):
        ax, ay = pts[i - 1]
        bx, by = pts[i]
        seg = _clip_seg(ax, ay, bx, by, x0, y0, x1, y1)
        if seg is None:
            if len(cur) >= 2:
                out.append(cur)
            cur = []
            continue
        (sx, sy), (ex, ey), entered, left = seg
        if entered or not cur:
            if len(cur) >= 2:
                out.append(cur)
            cur = [(sx, sy)]
        cur.append((ex, ey))
        if left:
            out.append(cur)
            cur = []
    if len(cur) >= 2:
        out.append(cur)
    return out


def _clip_seg(ax, ay, bx, by, x0, y0, x1, y1):
    """Liang-Barsky. Returns (start, end, start_was_clipped, end_was_clipped) or None."""
    dx = bx - ax
    dy = by - ay
    t0 = 0.0
    t1 = 1.0
    for p, q in ((-dx, ax - x0), (dx, x1 - ax), (-dy, ay - y0), (dy, y1 - ay)):
        if p == 0:
            if q < 0:
                return None
        else:
            r = q / p
            if p < 0:
                if r > t1:
                    return None
                if r > t0:
                    t0 = r
            else:
                if r < t0:
                    return None
                if r < t1:
                    t1 = r
    s = (ax + t0 * dx, ay + t0 * dy) if t0 > 0 else (ax, ay)
    e = (ax + t1 * dx, ay + t1 * dy) if t1 < 1 else (bx, by)
    return s, e, t0 > 0, t1 < 1


def clip_ring(ring, x0, y0, x1, y1):
    """Sutherland-Hodgman clip of a closed ring to the rectangle."""
    def clip_edge(pts, inside, cross):
        if not pts:
            return pts
        out = []
        prev = pts[-1]
        pin = inside(prev)
        for p in pts:
            cin = inside(p)
            if cin:
                if not pin:
                    out.append(cross(prev, p))
                out.append(p)
            elif pin:
                out.append(cross(prev, p))
            prev = p
            pin = cin
        return out

    def xcross(xc):
        def f(a, b):
            t = (xc - a[0]) / (b[0] - a[0])
            return (xc, a[1] + t * (b[1] - a[1]))
        return f

    def ycross(yc):
        def f(a, b):
            t = (yc - a[1]) / (b[1] - a[1])
            return (a[0] + t * (b[0] - a[0]), yc)
        return f

    pts = list(ring)
    pts = clip_edge(pts, lambda p: p[0] >= x0, xcross(x0))
    pts = clip_edge(pts, lambda p: p[0] <= x1, xcross(x1))
    pts = clip_edge(pts, lambda p: p[1] >= y0, ycross(y0))
    pts = clip_edge(pts, lambda p: p[1] <= y1, ycross(y1))
    return pts


def clip_polygon(rings, x0, y0, x1, y1):
    """Clip a polygon (outer ring first, then holes). None if nothing is left."""
    outer = clip_ring(rings[0], x0, y0, x1, y1)
    if len(outer) < 3:
        return None
    res = [outer]
    for h in rings[1:]:
        c = clip_ring(h, x0, y0, x1, y1)
        if len(c) >= 3:
            res.append(c)
    return res


# --- quantisation ------------------------------------------------------------

def quantise(pts, ox, oy, closed):
    """Level units -> integer tile-local units relative to (ox, oy); drops repeats."""
    out = []
    lx = ly = None
    for x, y in pts:
        qx = int(math.floor(x - ox + 0.5))
        qy = int(math.floor(y - oy + 0.5))
        if qx == lx and qy == ly:
            continue
        out.append((qx, qy))
        lx = qx
        ly = qy
    if closed and len(out) > 1 and out[0] == out[-1]:
        out.pop()
    return out


def drop_collinear(pts, closed):
    """Remove exactly collinear middle points (common after clipping and rounding)."""
    if len(pts) < 3:
        return pts
    out = [pts[0]]
    n = len(pts)
    for i in range(1, n - 1 if not closed else n):
        a = out[-1]
        b = pts[i]
        c = pts[(i + 1) % n]
        if (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]) == 0:
            # b lies on the line a-c; keep it only if it is not between them
            if min(a[0], c[0]) <= b[0] <= max(a[0], c[0]) and min(a[1], c[1]) <= b[1] <= max(a[1], c[1]):
                continue
        out.append(b)
    if not closed:
        out.append(pts[-1])
    return out
