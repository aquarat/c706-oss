# SPDX-License-Identifier: GPL-3.0-or-later
"""GPX / FIT -> .c7r, on the device (routes copied over USB) and in
tools/route.py (the same code is the reference for the phone app).

    c = Converter(src_path, dem=dem_set)       # dem: c706.dem DemSet or None
    for progress in c.steps(): ...             # 0.0 .. 1.0; yields often
    rd = c.rd                                  # c7r.RouteData
    c7r.write(dst, rd)
    convert(src_path, dst_path, dem) -> RouteData   # all at once

Steps (docs/design/routes.md, "Import"):
1. read points (gpx.GpxReader or fitcourse.read_fit), dropping repeats closer
   than MIN_SPACING_M; past MAX_RAW points every other point is dropped;
2. cumulative distance per point (local metric segments, geo.seg_m);
3. elevation profile every profile.step_for(total) m: from the file's
   elevations when at least half the points have one (smoothed as 'track'),
   else sampled from the DEM along the route (smoothed as 'dem'), else none;
4. climbs on the smoothed profile (route.climbs);
5. Douglas-Peucker simplification to TOLERANCE_M in a local metric plane,
   keeping the points nearest to climb starts and tops; then points added
   on the original line at each climb's start and top and wherever the
   profile rebuilt from the kept points would be more than ELE_TOL_M off
   (the same Douglas-Peucker on the profile against distance);
6. PNTS: kept and added points with their distance along the original line
   and the profile's elevation there; CLMB from the climbs; META with the totals;
   WPTS: the file's waypoints (GPX <wpt>, FIT course points other than
   turns), at most c7r.MAX_WPTS, drawn on the map with their names
   (decision 261229-172445-73).
"""

from array import array

from c706.route import c7r, climbs as CL, geo, profile as PR

MIN_SPACING_M = 1.0
TOLERANCE_M = 2.0
ELE_TOL_M = 1.0             # the profile built from the kept points stays this close
KNOT_MIN_M = 1.0            # no point is added this close to another
MAX_RAW = 100000
MAX_POINTS = 60000          # after simplification (PNTS of 960 KB)
NO_ELE = -100000.0
CHUNK = 4096
TOOL_VERSION = 1

# FIT course_point types that are turn instructions or markers, not places:
# left, right, straight, forks, slight / sharp turns, u-turn, climb
# categories, segment start / end, distance and mile markers, sharp curve,
# navaid (no turn cues: decision 261228-134256-32)
SKIP_CPT = (6, 7, 8, 10, 11, 12, 13, 14, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 30, 34,
            42, 50)


class ConvertError(ValueError):
    pass


class Converter:
    def __init__(self, src, dem=None, name=None, created=None):
        self.src = src
        self.dem = dem if dem is not None and len(dem) else None
        self.name = name
        self.created = created
        self.rd = None
        self.climbs = []
        self.profile = None
        self.elev_source = "none"
        self.raw_points = 0
        self._lat = array("i")
        self._lon = array("i")
        self._ele = array("f")
        self.wpts = []            # (lat_e7, lon_e7, type, name)

    # ------------------------------------------------------------ reading

    def _wpt(self, la, lo, name, kind):
        if kind in SKIP_CPT or len(self.wpts) >= c7r.MAX_WPTS:
            return
        self.wpts.append((la, lo, kind, name or ""))

    def _add(self, la, lo, ele, dist=None):
        if la is None:            # GPX: track points replace route points
            self._lat = array("i")
            self._lon = array("i")
            self._ele = array("f")
            return
        n = len(self._lat)
        if n:
            if geo.seg_m(self._lat[n - 1], self._lon[n - 1], la, lo) < MIN_SPACING_M:
                return
            if n >= MAX_RAW:
                self._halve()
        self._lat.append(la)
        self._lon.append(lo)
        self._ele.append(NO_ELE if ele is None else ele)

    def _halve(self):
        for arr in (self._lat, self._lon, self._ele):
            n = len(arr)
            k = 0
            for i in range(0, n, 2):
                arr[k] = arr[i]
                k += 1
            while len(arr) > k:
                arr.pop()

    def _kind(self):
        s = self.src.lower()
        if s.endswith(".fit"):
            return "fit"
        return "gpx"

    def _read_steps(self):
        import os
        try:
            size = os.stat(self.src)[6] or 1
        except OSError:
            raise ConvertError("cannot open the file")
        kind = self._kind()
        f = open(self.src, "rb")
        try:
            if kind == "fit":
                from c706.route.fitcourse import FitError, read_fit
                try:
                    nm = read_fit(f, self._add, self._wpt)
                except FitError as e:
                    raise ConvertError("FIT: %s" % (e,))
                if self.name is None and nm:
                    self.name = nm
                yield 0.4
            else:
                from c706.route.gpx import GpxReader
                r = GpxReader(lambda a, b, c: self._add(a, b, c), self._wpt)
                done = 0
                while True:
                    b = f.read(CHUNK)
                    if not b:
                        break
                    r.feed(b)
                    done += len(b)
                    yield 0.4 * done / size
                r.close()
                if not r.ended:
                    # cut short (a USB copy that did not finish): half a route
                    # imported as "Route loaded" is worse than none (external
                    # review 261230 finding 16c)
                    raise ConvertError("the GPX file is incomplete")
                if self.name is None and r.name:
                    self.name = r.name
        finally:
            f.close()
        self.source = kind
        if len(self._lat) < 2:
            raise ConvertError("no route points in the file")

    # ------------------------------------------------------------ steps

    def steps(self):
        for p in self._read_steps():
            yield p
        lat = self._lat
        lon = self._lon
        ele = self._ele
        n = len(lat)
        self.raw_points = n
        # 2. distances (m, cumulative)
        dist = array("f", bytearray(4 * n))
        d = 0.0
        for i in range(1, n):
            d += geo.seg_m(lat[i - 1], lon[i - 1], lat[i], lon[i])
            dist[i] = d
            if not i % 2000:
                yield 0.4 + 0.05 * i / n
        total = d
        if total < 10.0:
            raise ConvertError("route shorter than 10 m")
        # 3. elevation profile
        step = PR.step_for(total)
        known = 0
        for i in range(n):
            if ele[i] != NO_ELE:
                known += 1
        prof = None
        if known * 2 >= n:
            raw = PR.resample(dist, ele, total, step, NO_ELE)
            if raw is not None:
                prof = PR.smooth_road(raw, step, "track")
                self.elev_source = "source"
        elif self.dem is not None:
            raw = None
            for v in self._dem_steps(dist, total, step):
                if isinstance(v, float):
                    yield v
                else:
                    raw = v
            if raw is not None:
                prof = PR.smooth_road(raw, step, "dem")
                self.elev_source = "dem"
        yield 0.75
        # 4. climbs
        keep_d = []
        if prof is not None:
            self.profile = PR.Profile(prof, step, total)
            self.climbs = CL.detect(prof, step)
            for c in self.climbs:
                keep_d.append(c.start)
                keep_d.append(c.end)
        yield 0.8
        # 5. simplify
        keep = self._simplify(dist, keep_d)
        yield 0.9
        # 5b. points on the line where the profile needs them (climb ends,
        # bends of the profile): elevation lives in the kept points only
        # (external review 261230 findings 17a, 17b)
        extra = self._profile_knots(dist, keep) if self.profile is not None else []
        yield 0.95
        # 6. route data: kept points and the added ones, in distance order
        idx = [i for i in range(n) if keep[i]]
        if len(idx) + len(extra) > MAX_POINTS:
            raise ConvertError("route too long (%d points)" % (len(idx) + len(extra)))
        rd = c7r.RouteData(len(idx) + len(extra))
        minla = maxla = lat[0]
        minlo = maxlo = lon[0]
        P = self.profile
        k = 0
        x = 0
        for i in idx:
            while x < len(extra) and extra[x] < dist[i]:
                self._put_between(rd, k, dist, extra[x])
                k += 1
                x += 1
            rd.lat[k] = lat[i]
            rd.lon[k] = lon[i]
            rd.dist[k] = int(dist[i] * 10.0 + 0.5)
            rd.ele[k] = c7r.ele_enc(P.at(dist[i])) if P is not None else c7r.ELE_NONE
            k += 1
        while x < len(extra):                  # none: the last point is the route's end
            self._put_between(rd, k, dist, extra[x])
            k += 1
            x += 1
        for k in range(rd.n):
            if rd.lat[k] < minla:
                minla = rd.lat[k]
            if rd.lat[k] > maxla:
                maxla = rd.lat[k]
            if rd.lon[k] < minlo:
                minlo = rd.lon[k]
            if rd.lon[k] > maxlo:
                maxlo = rd.lon[k]
        for c in self.climbs:
            # the points at the start and the top (kept or added above)
            a = _nearest(rd.dist, c.start * 10.0)
            b = _nearest(rd.dist, c.end * 10.0)
            if b <= a:
                continue
            g = int(c.gain * 10.0 + 0.5)
            rd.climbs.append((a, b, g if g < 65535 else 65535, int(round(c.grade * 10.0)),
                              int(round(c.max_grade * 10.0)), c.cat))
        up, down = PR.ascent(P.ele) if P is not None else (0.0, 0.0)
        meta = {"name": self.name or _base(self.src), "source": self.source,
                "distance_m": int(total + 0.5), "ascent_m": int(up + 0.5),
                "descent_m": int(down + 0.5), "bbox": [minla, minlo, maxla, maxlo],
                "cues_quality": "none", "elevation": self.elev_source,
                "points_in": n, "tool": TOOL_VERSION}
        if self.created is not None:
            meta["created"] = int(self.created)
        for la, lo, kind, name in self.wpts:
            rd.wpts.append((la, lo, c7r.WPT_NO_DIST, kind, name))
        rd.meta = meta
        self.rd = rd
        yield 1.0

    def _dem_steps(self, dist, total, step):
        """Yields progress floats, then the raw DEM profile (array 'f') or None."""
        lat = self._lat
        lon = self._lon
        n = len(lat)
        m = int(total / step) + 2
        vals = [None] * m
        j = 0
        got = 0
        dem = self.dem
        for k in range(m):
            x = k * step
            if x > total:
                x = total
            while j < n - 2 and dist[j + 1] < x:
                j += 1
            d0 = dist[j]
            d1 = dist[j + 1]
            f = (x - d0) / (d1 - d0) if d1 > d0 else 0.0
            if f < 0.0:
                f = 0.0
            if f > 1.0:
                f = 1.0
            la = lat[j] + int((lat[j + 1] - lat[j]) * f)
            lo = lon[j] + int((lon[j + 1] - lon[j]) * f)
            v = dem.elevation(la, lo)
            if v is not None:
                got += 1
            vals[k] = v
            if not k % 200:
                yield 0.45 + 0.3 * k / m
        if got * 2 < m:
            yield None
            return
        dd = [k * step for k in range(m)]
        yield PR.resample(dd, vals, (m - 1) * step, step)

    def _put_between(self, rd, k, dist, d):
        """Point k of rd: the place d m along the original line (on it, so
        the route's shape does not change)."""
        lat = self._lat
        lon = self._lon
        j = _index_at(dist, d, False)
        if j > len(lat) - 2:
            j = len(lat) - 2
        d0 = dist[j]
        d1 = dist[j + 1]
        f = (d - d0) / (d1 - d0) if d1 > d0 else 0.0
        rd.lat[k] = lat[j] + int(round((lat[j + 1] - lat[j]) * f))
        rd.lon[k] = lon[j] + int(round((lon[j + 1] - lon[j]) * f))
        rd.dist[k] = int(d * 10.0 + 0.5)
        P = self.profile
        rd.ele[k] = c7r.ele_enc(P.at(d)) if P is not None else c7r.ELE_NONE

    def _profile_knots(self, dist, keep):
        """Distances (m, sorted) of points to add so that the profile built
        again from the kept points' elevations (route.nav: linear between
        points, resampled every step) is within ELE_TOL_M of this one, and
        so that every climb starts and ends on a point of its own."""
        P = self.profile
        ele = P.ele
        step = P.step
        total = P.total
        n = len(dist)
        have = [dist[i] for i in range(n) if keep[i]]
        add = []
        for c in self.climbs:
            for d in (c.start, c.end):
                if 0.0 < d < total:
                    j = _nearest(have, d)
                    if abs(have[j] - d) >= KNOT_MIN_M:
                        add.append(d)
        knots = sorted(have + add)
        stack = [(knots[i], knots[i + 1]) for i in range(len(knots) - 1)]
        while stack:
            da, db = stack.pop()
            k0 = int(da / step) + 1
            k1 = int(db / step)
            if k1 * step >= db:
                k1 -= 1
            if k1 < k0 or db - da < 2 * KNOT_MIN_M:
                continue
            ea = P.at(da)
            eb = P.at(db)
            g = (eb - ea) / (db - da)
            best = ELE_TOL_M
            bk = -1
            for k in range(k0, k1 + 1):
                e = ele[k] - (ea + g * (k * step - da))
                if e < 0.0:
                    e = -e
                if e > best:
                    best = e
                    bk = k
            if bk < 0:
                continue
            d = bk * step
            if d - da < KNOT_MIN_M or db - d < KNOT_MIN_M:
                continue
            add.append(d)
            stack.append((da, d))
            stack.append((d, db))
        add.sort()
        return add

    def _simplify(self, dist, keep_d):
        lat = self._lat
        lon = self._lon
        n = len(lat)
        L = geo.Local(lat[0], lon[0])
        x = array("f", bytearray(4 * n))
        y = array("f", bytearray(4 * n))
        for i in range(n):
            x[i] = L.x(lon[i])
            y[i] = L.y(lat[i])
        keep = bytearray(n)
        keep[0] = 1
        keep[n - 1] = 1
        for d in keep_d:
            keep[_nearest(dist, d)] = 1
        tol2 = TOLERANCE_M * TOLERANCE_M
        # run Douglas-Peucker between consecutive forced points
        a = 0
        for b in range(1, n):
            if keep[b]:
                _dp(x, y, a, b, tol2, keep)
                a = b
        return keep


def _dp(x, y, a, b, tol2, keep):
    stack = [(a, b)]
    while stack:
        a, b = stack.pop()
        if b - a < 2:
            continue
        ax = x[a]
        ay = y[a]
        dx = x[b] - ax
        dy = y[b] - ay
        L2 = dx * dx + dy * dy
        best = -1.0
        bi = -1
        for i in range(a + 1, b):
            px = x[i] - ax
            py = y[i] - ay
            if L2 > 0.0:
                t = (px * dx + py * dy) / L2
                if t < 0.0:
                    t = 0.0
                elif t > 1.0:
                    t = 1.0
                qx = px - t * dx
                qy = py - t * dy
            else:
                qx = px
                qy = py
            d2 = qx * qx + qy * qy
            if d2 > best:
                best = d2
                bi = i
        if best > tol2:
            keep[bi] = 1
            stack.append((a, bi))
            stack.append((bi, b))


def _index_at(arr, v, up):
    """Index of the last element <= v (up=False) or first >= v (up=True)."""
    lo = 0
    hi = len(arr) - 1
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if arr[mid] <= v:
            lo = mid
        else:
            hi = mid - 1
    if up and arr[lo] < v and lo < len(arr) - 1:
        lo += 1
    return lo


def _nearest(arr, v):
    i = _index_at(arr, v, False)
    if i + 1 < len(arr) and abs(arr[i + 1] - v) < abs(arr[i] - v):
        return i + 1
    return i


def _base(path):
    n = path.rsplit("/", 1)[-1]
    i = n.rfind(".")
    return n[:i] if i > 0 else n


def convert(src, dst=None, dem=None, name=None, created=None):
    c = Converter(src, dem, name, created)
    for _p in c.steps():
        pass
    if dst is not None:
        c7r.write(dst, c.rd)
    return c.rd
