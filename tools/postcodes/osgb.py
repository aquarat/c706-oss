# SPDX-License-Identifier: GPL-3.0-or-later
"""British National Grid (OSGB36) eastings and northings to WGS84 latitude
and longitude, by the seven-parameter Helmert transformation.

    lat, lon = osgb.to_wgs84(easting, northing)      # degrees

Method and constants: Ordnance Survey, "A guide to coordinate systems in
Great Britain" (the Transverse Mercator formulae of annex C, the Helmert
parameters of section 6.6, which OS gives for WGS84 to OSGB36; their
negatives are used for this direction, as the guide says). OS states about
5 m for it; the definitive transformation is OSTN15, a 1 km grid of shifts.

Measured against OSTN15 (docs/design/postcodes.md, "Positions"): over every
located postcode of Code-Point Open 2026-11 the difference is 1.7 m in the
mean and 4.7 m at most (the Isles of Scilly), and 4.9 m at most over OS's 40
OSTN15 test points (St Kilda; tests/test_postcodes.py holds ten of them). A
postcode's point is one building among a street's worth of addresses and the
unit's own GNSS is good to a few metres, so this is enough and the builder
needs no second data set.

CPython only (double precision floats); not for the device.
"""

import math

# Airy 1830 (OSGB36) and GRS80 (WGS84, ETRS89)
_AIRY_A = 6377563.396
_AIRY_B = 6356256.909
_GRS80_A = 6378137.0
_GRS80_B = 6356752.3141

# National Grid: true origin 49 N 2 W, false origin 400 km west and 100 km north
_F0 = 0.9996012717
_LAT0 = math.radians(49.0)
_LON0 = math.radians(-2.0)
_E0 = 400000.0
_N0 = -100000.0

# Helmert, OSGB36 -> WGS84: metres, parts per million, arc seconds
_TX = 446.448
_TY = -125.157
_TZ = 542.060
_S = -20.4894e-6
_RX = math.radians(0.1502 / 3600.0)
_RY = math.radians(0.2470 / 3600.0)
_RZ = math.radians(0.8421 / 3600.0)


def _meridian_arc(lat, a, b):
    n = (a - b) / (a + b)
    n2 = n * n
    n3 = n2 * n
    d = lat - _LAT0
    s = lat + _LAT0
    return b * _F0 * (
        (1 + n + 1.25 * n2 + 1.25 * n3) * d
        - (3 * n + 3 * n2 + 2.625 * n3) * math.sin(d) * math.cos(s)
        + (1.875 * n2 + 1.875 * n3) * math.sin(2 * d) * math.cos(2 * s)
        - (35.0 / 24.0) * n3 * math.sin(3 * d) * math.cos(3 * s))


def grid_to_osgb36(e, n):
    """Latitude and longitude on the Airy ellipsoid, in radians."""
    a = _AIRY_A
    b = _AIRY_B
    e2 = (a * a - b * b) / (a * a)
    lat = (n - _N0) / (a * _F0) + _LAT0
    for _i in range(20):
        m = _meridian_arc(lat, a, b)
        if abs(n - _N0 - m) < 1e-5:
            break
        lat += (n - _N0 - m) / (a * _F0)
    sl = math.sin(lat)
    nu = a * _F0 / math.sqrt(1 - e2 * sl * sl)
    rho = a * _F0 * (1 - e2) * (1 - e2 * sl * sl) ** -1.5
    eta2 = nu / rho - 1
    t = math.tan(lat)
    t2 = t * t
    t4 = t2 * t2
    t6 = t4 * t2
    sec = 1 / math.cos(lat)
    vii = t / (2 * rho * nu)
    viii = t / (24 * rho * nu ** 3) * (5 + 3 * t2 + eta2 - 9 * t2 * eta2)
    ix = t / (720 * rho * nu ** 5) * (61 + 90 * t2 + 45 * t4)
    x = sec / nu
    xi = sec / (6 * nu ** 3) * (nu / rho + 2 * t2)
    xii = sec / (120 * nu ** 5) * (5 + 28 * t2 + 24 * t4)
    xiia = sec / (5040 * nu ** 7) * (61 + 662 * t2 + 1320 * t4 + 720 * t6)
    d = e - _E0
    d2 = d * d
    return (lat - vii * d2 + viii * d2 * d2 - ix * d2 * d2 * d2,
            _LON0 + x * d - xi * d * d2 + xii * d * d2 * d2 - xiia * d * d2 * d2 * d2)


def _to_xyz(lat, lon, a, b):
    e2 = (a * a - b * b) / (a * a)
    sl = math.sin(lat)
    nu = a / math.sqrt(1 - e2 * sl * sl)
    return (nu * math.cos(lat) * math.cos(lon), nu * math.cos(lat) * math.sin(lon),
            (1 - e2) * nu * sl)


def _from_xyz(x, y, z, a, b):
    e2 = (a * a - b * b) / (a * a)
    p = math.sqrt(x * x + y * y)
    lat = math.atan2(z, p * (1 - e2))
    for _i in range(10):
        sl = math.sin(lat)
        nu = a / math.sqrt(1 - e2 * sl * sl)
        new = math.atan2(z + e2 * nu * sl, p)
        if abs(new - lat) < 1e-12:
            lat = new
            break
        lat = new
    return lat, math.atan2(y, x)


def to_wgs84(e, n):
    """(latitude, longitude) in degrees for a National Grid point in metres."""
    lat, lon = grid_to_osgb36(e, n)
    x, y, z = _to_xyz(lat, lon, _AIRY_A, _AIRY_B)
    k = 1 + _S
    x2 = _TX + k * x - _RZ * y + _RY * z
    y2 = _TY + _RZ * x + k * y - _RX * z
    z2 = _TZ - _RY * x + _RX * y + k * z
    lat, lon = _from_xyz(x2, y2, z2, _GRS80_A, _GRS80_B)
    return math.degrees(lat), math.degrees(lon)
