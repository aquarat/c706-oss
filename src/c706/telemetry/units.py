# SPDX-License-Identifier: GPL-3.0-or-later
"""Formatting of values per quantity and unit.

format(quantity, value, unit, profile) -> (text, suffix). value is in base
units (see telemetry.store); unit is one of UNITS[quantity] or None for the
default (default_unit: metric or imperial from the profile, the profile's
clock style). A missing value gives ('--', suffix).

Widths are kept stable where it helps the display: speed always has one
decimal, distance two decimals below 100 km/mi and one above, durations are
m:ss below an hour then h:mm:ss, clock HH:MM.
"""

from c706.telemetry import zones

UNITS = {
    "speed": ("km/h", "mph", "min/km", "min/mi", "m/s"),
    "distance": ("km", "mi", "m"),
    "altitude": ("m", "ft"),
    "power": ("W", "W/kg", "%FTP", "zone"),
    "hr": ("bpm", "%max", "%LTHR", "%HRR", "zone"),
    "cadence": ("rpm",),
    "temperature": ("C", "F"),
    "energy": ("kcal", "kJ"),
    "grade": ("%",),
    "percent": ("%",),
    "count": ("",),
    "duration": ("auto", "h:mm:ss", "mm:ss"),
    "clock": ("auto", "24h", "12h"),
    "gears": ("index", "teeth"),
    "ratio": ("",),
    "balance": ("L/R",),
    "heading": ("compass", "deg"),
    "vspeed": ("m/h", "ft/h"),
    "text": ("",),
}

# imperial defaults (first unit of the quantity otherwise)
_IMPERIAL = {
    "speed": "mph",
    "distance": "mi",
    "altitude": "ft",
    "temperature": "F",
    "vspeed": "ft/h",
}

_SUFFIX = {
    "km/h": "km/h", "mph": "mph", "min/km": "/km", "min/mi": "/mi", "m/s": "m/s",
    "km": "km", "mi": "mi", "m": "m", "ft": "ft",
    "W": "W", "W/kg": "W/kg", "%FTP": "%FTP", "zone": "Z",
    "bpm": "bpm", "%max": "%max", "%LTHR": "%LTHR", "%HRR": "%HRR",
    "rpm": "rpm", "C": "\u00b0C", "F": "\u00b0F", "kcal": "kcal", "kJ": "kJ",
    "%": "%", "": "", "auto": "", "h:mm:ss": "", "mm:ss": "", "24h": "", "12h": "",
    "index": "", "teeth": "", "L/R": "L/R", "compass": "", "deg": "\u00b0",
    "m/h": "m/h", "ft/h": "ft/h",
}

MPS_TO_KMH = 3.6
MPS_TO_MPH = 2.2369363
M_PER_MI = 1609.344
M_TO_FT = 3.2808399
KCAL_TO_KJ = 4.184

NONE_TEXT = "--"

_COMPASS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")


def default_unit(quantity, profile=None):
    if quantity == "clock":
        return profile.clock if profile is not None else "24h"
    if profile is not None and profile.units == "imperial":
        u = _IMPERIAL.get(quantity)
        if u is not None:
            return u
    us = UNITS.get(quantity)
    return us[0] if us else ""


def suffix(unit):
    return _SUFFIX.get(unit, unit)


def _int(v):
    # round half away from zero, without "-0"
    r = int(v + 0.5) if v >= 0 else -int(-v + 0.5)
    return "%d" % r


_FIXFMT = ("%.0f", "%.1f", "%.2f", "%.3f")


def _fix(v, d):
    s = _FIXFMT[d] % v
    if s[0] == "-" and float(s) == 0.0:
        s = s[1:]
    return s


def _mmss(s):
    s = int(s + 0.5)
    return "%d:%02d" % (s // 60, s % 60)


def _hmmss(s):
    s = int(s + 0.5)
    return "%d:%02d:%02d" % (s // 3600, (s // 60) % 60, s % 60)


def _distance(v, div):
    x = v / div
    return _fix(x, 2) if x < 99.995 else _fix(x, 1)


def format(quantity, value, unit=None, profile=None):  # noqa: A001
    if unit is None or unit == "":
        unit = default_unit(quantity, profile)
        if unit == "auto" and quantity == "clock":
            unit = "24h"
    if quantity == "clock" and unit == "auto":
        unit = profile.clock if profile is not None else "24h"
    suf = suffix(unit)
    if value is None:
        return (NONE_TEXT, suf)
    try:
        return _format(quantity, value, unit, profile, suf)
    except (TypeError, ValueError, ZeroDivisionError, AttributeError):
        return (NONE_TEXT, suf)


def _format(q, v, unit, profile, suf):
    if q == "speed":
        if unit == "km/h":
            return (_fix(v * MPS_TO_KMH, 1), suf)
        if unit == "mph":
            return (_fix(v * MPS_TO_MPH, 1), suf)
        if unit == "m/s":
            return (_fix(v, 1), suf)
        # pace
        d = 1000.0 if unit == "min/km" else M_PER_MI
        if v < 0.5:
            return (NONE_TEXT, suf)
        p = d / v
        if p >= 6000:
            return (NONE_TEXT, suf)
        return (_mmss(p), suf)
    if q == "distance":
        if unit == "km":
            return (_distance(v, 1000.0), suf)
        if unit == "mi":
            return (_distance(v, M_PER_MI), suf)
        return (_int(v), suf)
    if q == "altitude":
        return (_int(v * M_TO_FT if unit == "ft" else v), suf)
    if q == "power":
        if unit == "W/kg":
            w = profile.weight_kg if profile is not None else 0
            return (_fix(v / w, 1), suf) if w else (NONE_TEXT, suf)
        if unit == "%FTP":
            f = profile.ftp if profile is not None else 0
            return (_int(v * 100.0 / f), suf) if f else (NONE_TEXT, suf)
        if unit == "zone":
            z = zones.zone_of("power", v, profile) if profile is not None else None
            return (NONE_TEXT if z is None else "%d" % z, suf)
        return (_int(v), suf)
    if q == "hr":
        if unit == "%max":
            m = profile.max_hr if profile is not None else 0
            return (_int(v * 100.0 / m), suf) if m else (NONE_TEXT, suf)
        if unit == "%LTHR":
            m = profile.lthr if profile is not None else 0
            return (_int(v * 100.0 / m), suf) if m else (NONE_TEXT, suf)
        if unit == "%HRR":
            if profile is None or profile.max_hr <= profile.resting_hr:
                return (NONE_TEXT, suf)
            r = (v - profile.resting_hr) * 100.0 / (profile.max_hr - profile.resting_hr)
            return (_int(r if r > 0 else 0), suf)
        if unit == "zone":
            z = zones.zone_frac("hr", v, profile) if profile is not None else None
            if z is None:
                return (NONE_TEXT, suf)
            return ("%d.%d" % (int(z), int((z - int(z)) * 10)), suf)
        return (_int(v), suf)
    if q == "cadence" or q == "percent" or q == "count":
        return (_int(v), suf)
    if q == "grade":
        return (_int(v), suf)
    if q == "temperature":
        return (_int(v * 1.8 + 32 if unit == "F" else v), suf)
    if q == "energy":
        return (_int(v * KCAL_TO_KJ if unit == "kJ" else v), suf)
    if q == "duration":
        if v < 0:
            v = 0
        if unit == "h:mm:ss":
            return (_hmmss(v), suf)
        if unit == "mm:ss":
            return (_mmss(v), suf)
        return (_mmss(v) if v < 3599.5 else _hmmss(v), suf)
    if q == "clock":
        tz = profile.tz_min * 60 if profile is not None else 0
        t = int(v + tz) % 86400
        h = t // 3600
        m = (t // 60) % 60
        if unit == "12h":
            ap = "am" if h < 12 else "pm"
            h = h % 12
            if h == 0:
                h = 12
            return ("%d:%02d" % (h, m), ap)
        return ("%02d:%02d" % (h, m), suf)
    if q == "gears":
        # (front idx, rear idx, front teeth, rear teeth)
        if unit == "teeth" and len(v) >= 4 and v[2] and v[3]:
            return ("%d/%d" % (v[2], v[3]), suf)
        return ("%d-%d" % (v[0], v[1]), suf)
    if q == "ratio":
        return (_fix(v, 2), suf)
    if q == "balance":
        r = int(v + 0.5)
        if r < 0 or r > 100:
            return (NONE_TEXT, suf)
        return ("%d/%d" % (100 - r, r), suf)
    if q == "heading":
        if unit == "deg":
            return (_int(v % 360), suf)
        return (_COMPASS[int((v % 360) / 45.0 + 0.5) % 8], suf)
    if q == "vspeed":
        return (_int(v * M_TO_FT if unit == "ft/h" else v), suf)
    return (str(v), suf)
