# SPDX-License-Identifier: GPL-3.0-or-later
"""Progress along a route: which point of the route the rider is at.

    m = Matcher(lat, lon, dist_dm)         # route arrays (route.c7r.RouteData)
    m = Matcher(None, None, None, xy=(x, y, d, local))   # a line already in the local
                                           # plane (a found route: routing.line.geometry)
    along = m.update(lat_e7, lon_e7, heading, speed, acc)   # once per fix
    m.state: 'none' (never matched), 'on', 'off' (left the route)
    m.along: metres along the route (kept while off the route)

How (docs/design/routes.md, "Progress"):
- Route points are projected once to a local metric plane (geo.Local); a
  grid of CELL m squares lists the segments passing through each square
  (a dict of arrays: about 2000 squares for 200 km).
- On the route: only segments in a window from BACK m behind to AHEAD m
  (more after missed fixes) ahead of the last position are searched, so the
  other leg of an out-and-back, the second pass of a figure-of-eight and
  the end of a loop are never taken for the current one. Nearest segment
  within the tolerance wins; among segments within TIE_M of the nearest the
  earliest wins. When moving, segments pointing more than HEADING_MAX away
  from the GNSS course are skipped (the return leg on the same road). Below
  HEADING_MIN_SPEED the receiver's course is not trusted; the rider's own
  course over the last COURSE_M metres of fixes is used instead, so a slow
  way back along the same road is not matched to the way out (external
  review 261230, finding 15a).
- MISS_N fixes in a row without a segment in the window: off the route.
- Off the route (or before the first match): segments near the fix from the
  grid, heading-filtered; the first one at or ahead of the last position
  (minus REJOIN_BACK) is taken, else the nearest in distance along; it must
  be confirmed by CONFIRM consecutive fixes before the matcher locks on.
"""

from array import array
import math

from c706.route import geo

CELL = 200.0
BACK = 40.0
AHEAD = 300.0
TIE_M = 5.0
TOL_MIN = 25.0
TOL_MAX = 60.0
HEADING_MIN_SPEED = 2.5      # m/s
HEADING_MAX = 75.0
MISS_N = 5
REJOIN_BACK = 200.0
CONFIRM = 2
COURSE_M = 8.0               # the rider's course is taken over this much movement


class Matcher:
    def __init__(self, lat, lon, dist_dm, xy=None):
        if xy is not None:
            x, y, d, L = xy
            n = len(x)
            self.n = n
            self.local = L
            self.x = x
            self.y = y
            self.d = d
        else:
            n = len(lat)
            self.n = n
            self.local = L = geo.Local(lat[0], lon[0])
            self.x = x = array("f", bytearray(4 * n))
            self.y = y = array("f", bytearray(4 * n))
            self.d = d = array("f", bytearray(4 * n))
            for i in range(n):
                x[i] = L.x(lon[i])
                y[i] = L.y(lat[i])
                d[i] = dist_dm[i] / 10.0
        self.total = d[n - 1] if n else 0.0
        self._cx = None           # where the rider's own course was last taken from
        self._cy = None
        self._course = None       # degrees, from the movement between fixes
        self._grid()
        self.state = "none"
        self.along = None
        self.seg = -1
        self.off_m = None
        self.miss = 0
        self._pend = None
        self._pend_n = 0
        self.checks = 0           # segment distance computations (cost figure)

    # ------------------------------------------------------------ grid

    def _grid(self):
        x = self.x
        y = self.y
        n = self.n
        minx = maxx = x[0] if n else 0.0
        miny = maxy = y[0] if n else 0.0
        for i in range(n):
            if x[i] < minx:
                minx = x[i]
            if x[i] > maxx:
                maxx = x[i]
            if y[i] < miny:
                miny = y[i]
            if y[i] > maxy:
                maxy = y[i]
        self.gx0 = minx - CELL
        self.gy0 = miny - CELL
        lists = {}
        half = CELL * 0.5
        for k in range(n - 1):
            ax = x[k]
            ay = y[k]
            bx = x[k + 1]
            by = y[k + 1]
            ln = math.sqrt((bx - ax) * (bx - ax) + (by - ay) * (by - ay))
            steps = int(ln / half) + 1
            last = -1
            for s in range(steps + 1):
                t = s / steps
                key = self._key(ax + (bx - ax) * t, ay + (by - ay) * t)
                if key != last:
                    lst = lists.get(key)
                    if lst is None:
                        lst = []
                        lists[key] = lst
                    if not lst or lst[-1] != k:
                        lst.append(k)
                    last = key
        grid = {}
        for key in lists:
            grid[key] = array("i", lists[key])
        self.grid = grid

    def _key(self, px, py):
        return int((py - self.gy0) / CELL) * 32768 + int((px - self.gx0) / CELL)

    def _near(self, px, py, r):
        """Segment indices from the grid squares within r of (px, py)."""
        out = []
        cx0 = int((px - r - self.gx0) / CELL)
        cx1 = int((px + r - self.gx0) / CELL)
        cy0 = int((py - r - self.gy0) / CELL)
        cy1 = int((py + r - self.gy0) / CELL)
        for cy in range(cy0, cy1 + 1):
            for cx in range(cx0, cx1 + 1):
                lst = self.grid.get(cy * 32768 + cx)
                if lst is not None:
                    for k in lst:
                        if k not in out:
                            out.append(k)
        return out

    # ------------------------------------------------------------ geometry

    def _proj(self, k, px, py):
        """(squared distance, metres along the route) of the nearest point of segment k."""
        self.checks += 1
        ax = self.x[k]
        ay = self.y[k]
        dx = self.x[k + 1] - ax
        dy = self.y[k + 1] - ay
        l2 = dx * dx + dy * dy
        qx = px - ax
        qy = py - ay
        t = 0.0
        if l2 > 0.0:
            t = (qx * dx + qy * dy) / l2
            if t < 0.0:
                t = 0.0
            elif t > 1.0:
                t = 1.0
        ex = qx - t * dx
        ey = qy - t * dy
        return ex * ex + ey * ey, self.d[k] + t * (self.d[k + 1] - self.d[k])

    def _dir_ok(self, k, heading):
        if heading is None:
            return True
        dx = self.x[k + 1] - self.x[k]
        dy = self.y[k + 1] - self.y[k]
        if dx * dx + dy * dy < 9.0:
            return True
        return geo.angle_diff(geo.bearing(dx, dy), heading) <= HEADING_MAX

    def _index_at(self, v):
        d = self.d
        lo = 0
        hi = self.n - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if d[mid] <= v:
                lo = mid
            else:
                hi = mid - 1
        return lo

    # ------------------------------------------------------------ update

    def update(self, lat_e7, lon_e7, heading=None, speed=None, acc=None):
        if self.n < 2 or lat_e7 is None or lon_e7 is None:
            return self.along
        px = self.local.x(lon_e7)
        py = self.local.y(lat_e7)
        tol = TOL_MIN
        if acc is not None and acc * 2.0 > tol:
            tol = acc * 2.0 if acc * 2.0 < TOL_MAX else TOL_MAX
        hd = heading if (speed is not None and speed >= HEADING_MIN_SPEED) else None
        # the rider's own course from the movement between fixes
        if self._cx is None:
            self._cx = px
            self._cy = py
        else:
            mx = px - self._cx
            my = py - self._cy
            if mx * mx + my * my >= COURSE_M * COURSE_M:
                self._course = geo.bearing(mx, my)
                self._cx = px
                self._cy = py
        if hd is None:
            hd = self._course
        if self.state == "on":
            r = self._window(px, py, tol, hd, speed)
            if r is not None:
                self.miss = 0
                self._set(r)
                return self.along
            self.miss += 1
            if self.miss < MISS_N:
                return self.along
            self.state = "off"
            self._pend = None
        r = self._rejoin(px, py, tol, hd)
        if r is None:
            self._pend = None
            self._pend_n = 0
            if self.state == "off":
                self.off_m = self._nearest_m(px, py)
            return self.along
        p = self._pend
        if p is not None and -REJOIN_BACK <= r[1] - p[1] <= AHEAD + 50.0:
            self._pend_n += 1
        else:
            self._pend_n = 1
        self._pend = r
        if self._pend_n >= CONFIRM:
            self.state = "on"
            self.miss = 0
            self._pend = None
            self._pend_n = 0
            self._set(r)
        return self.along

    def _set(self, r):
        d2, along, k = r
        self.along = along
        self.seg = k
        self.off_m = math.sqrt(d2)

    def _window(self, px, py, tol, hd, speed):
        back = self.along - BACK
        ahead = AHEAD + self.miss * (speed if speed else 10.0) * 1.5
        k0 = self._index_at(back)
        k1 = self._index_at(self.along + ahead)
        if k1 >= self.n - 1:
            k1 = self.n - 2
        tol2 = tol * tol
        best = -1.0
        res = []
        for k in range(k0, k1 + 1):
            d2, al = self._proj(k, px, py)
            if d2 > tol2 or not self._dir_ok(k, hd):
                continue
            res.append((d2, al, k))
            if best < 0.0 or d2 < best:
                best = d2
        if best < 0.0:
            return None
        lim = math.sqrt(best) + TIE_M
        lim *= lim
        pick = None
        for r in res:
            if r[0] <= lim and (pick is None or r[1] < pick[1]):
                pick = r
        return pick

    def _rejoin(self, px, py, tol, hd):
        tol2 = tol * tol
        cands = []
        for k in self._near(px, py, tol):
            d2, al = self._proj(k, px, py)
            if d2 <= tol2 and self._dir_ok(k, hd):
                cands.append((d2, al, k))
        if not cands:
            return None
        ref = self.along
        pick = None
        if ref is None:
            for c in cands:
                if pick is None or c[1] < pick[1]:
                    pick = c
            return pick
        for c in cands:
            if c[1] >= ref - REJOIN_BACK and (pick is None or c[1] < pick[1]):
                pick = c
        if pick is None:
            for c in cands:
                if pick is None or abs(c[1] - ref) < abs(pick[1] - ref):
                    pick = c
        return pick

    def _nearest_m(self, px, py):
        """Distance to the route from the grid squares within 1 km, None if farther."""
        best = None
        for k in self._near(px, py, 1000.0):
            d2, _al = self._proj(k, px, py)
            if best is None or d2 < best:
                best = d2
        return math.sqrt(best) if best is not None else None

    def off_distance(self, lat_e7, lon_e7):
        """Metres from a position to the route, None beyond 1 km."""
        return self._nearest_m(self.local.x(lon_e7), self.local.y(lat_e7))

    def left(self):
        """Metres to the end of the route, None before the first match."""
        if self.along is None:
            return None
        v = self.total - self.along
        return v if v > 0.0 else 0.0
