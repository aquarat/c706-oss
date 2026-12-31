# SPDX-License-Identifier: GPL-3.0-or-later
"""Sunrise and sunset (NOAA solar calculator equations, Meeus low-accuracy
series), good to about a minute.

Ported from c606-oss main/sun.c (GPL-3.0-or-later, c606-oss authors). Changes:
day numbers are kept as integers so the result is exact with MicroPython's
single-precision floats on the ESP32 (a Julian date does not fit in a
float32), and the last position is held by the caller (Sun.set_position)
instead of NVS.
"""

import math

from c706.compat import const

POLAR_NIGHT = const(-1)
NORMAL = const(0)
POLAR_DAY = const(1)

_D2R = math.pi / 180.0
_R2D = 180.0 / math.pi


def compute(day_unix, lat, lon):
    """(rise_utc, set_utc, flag) for the UTC day holding day_unix.

    flag is NORMAL, POLAR_DAY or POLAR_NIGHT (rise/set None for the last two).
    """
    day = int(day_unix) // 86400
    midnight = day * 86400
    # Julian centuries since J2000.0 at 12:00 UTC of that day (exact integer days)
    T = (day - 10957) / 36525.0
    L0 = math.fmod(280.46646 + T * (36000.76983 + T * 0.0003032), 360.0)
    M = 357.52911 + T * (35999.05029 - 0.0001537 * T)
    e = 0.016708634 - T * (0.000042037 + 0.0000001267 * T)
    Mr = M * _D2R
    C = (math.sin(Mr) * (1.914602 - T * (0.004817 + 0.000014 * T))
         + math.sin(2 * Mr) * (0.019993 - 0.000101 * T) + math.sin(3 * Mr) * 0.000289)
    omega = (125.04 - 1934.136 * T) * _D2R
    lam = (L0 + C - 0.00569 - 0.00478 * math.sin(omega)) * _D2R
    eps0 = 23.0 + (26.0 + (21.448 - T * (46.815 + T * (0.00059 - T * 0.001813))) / 60.0) / 60.0
    eps = (eps0 + 0.00256 * math.cos(omega)) * _D2R
    decl = math.asin(math.sin(eps) * math.sin(lam))
    y = math.tan(eps / 2) * math.tan(eps / 2)
    L0r = L0 * _D2R
    eot = 4.0 * _R2D * (y * math.sin(2 * L0r) - 2 * e * math.sin(Mr)
                        + 4 * e * y * math.sin(Mr) * math.cos(2 * L0r)
                        - 0.5 * y * y * math.sin(4 * L0r) - 1.25 * e * e * math.sin(2 * Mr))
    phi = lat * _D2R
    cos_ha = (math.cos(90.833 * _D2R) - math.sin(phi) * math.sin(decl)) / (math.cos(phi) * math.cos(decl))
    if cos_ha >= 1.0:
        return (None, None, POLAR_NIGHT)
    if cos_ha <= -1.0:
        return (None, None, POLAR_DAY)
    ha = math.acos(cos_ha) * _R2D
    noon_min = 720.0 - 4.0 * lon - eot
    rise = midnight + int(round((noon_min - ha * 4.0) * 60.0))
    sset = midnight + int(round((noon_min + ha * 4.0) * 60.0))
    return (rise, sset, NORMAL)


class Sun:
    """Today's sunrise/sunset at the last known position, cached per local day."""

    def __init__(self):
        self.lat = None
        self.lon = None
        self._day = None
        self._clat = 0.0
        self._clon = 0.0
        self._res = (None, None, NORMAL)

    def set_position(self, lat, lon):
        if lat is None or lon is None:
            return
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            self.lat = lat
            self.lon = lon

    def has_position(self):
        return self.lat is not None

    def today(self, utc, tz_min=0):
        """(rise, set, flag) for the local calendar day of utc, or None."""
        if utc is None or self.lat is None:
            return None
        tz = int(tz_min) * 60
        local_day = (int(utc) + tz) // 86400
        if self._day != local_day or abs(self._clat - self.lat) > 0.05 \
                or abs(self._clon - self.lon) > 0.05:
            local_noon = local_day * 86400 - tz + 43200
            self._res = compute(local_noon, self.lat, self.lon)
            self._day = local_day
            self._clat = self.lat
            self._clon = self.lon
        return self._res

    def is_day(self, utc, tz_min=0):
        r = self.today(utc, tz_min)
        if r is None:
            return None
        if r[2] == POLAR_DAY:
            return True
        if r[2] == POLAR_NIGHT:
            return False
        return r[0] <= utc < r[1]
