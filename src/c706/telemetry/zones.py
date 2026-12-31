# SPDX-License-Identifier: GPL-3.0-or-later
"""Heart-rate and power zones, and their colours.

Zone models (boundaries from the profile, see telemetry.profile):
  'hr'     zones 0..5. Zone z covers [bound[z-1], bound[z]) of the reference
           (max HR, or LTHR with hr_zone_mode 'lthr'); zone 0 is below
           zone 1 (resting), zone 5 is open-ended.
  'power'  zones 0..7. Zone 0 is 0 W (not pedalling); zones 1..7 are the
           Coggan levels: below 55 % FTP, 55-75, 75-90, 90-105, 105-120,
           120-150, above 150.
zone_of() counts the bounds at or below the value, as c606-oss health.c
(health_hr_zone, health_pwr_zone) does with its lower-bound tables.

Colours: the zone colours live in the UI, per colour-vision palette
(c706.ui.palette.ZONES, decision 261228-130854-30), turned into RGB565 and
text inks by c706.ui.theme (zone_palette(), zone_inks(), Theme.zone_line /
zone_fill / zone_ink; decision 261228-110637-26, which supersedes the colour
part of 261227-231740-13). This module only says which zone a value is in.
"""

from c706.compat import const

HR_ZONES = const(5)
POWER_ZONES = const(7)


NAMES = {
    "hr": ("Rest", "Warm up", "Easy", "Aerobic", "Threshold", "Maximum"),
    "power": ("Coasting", "Recovery", "Endurance", "Tempo", "Threshold",
              "VO2max", "Anaerobic", "Neuromuscular"),
}


def count(kind):
    """Number of zones above zone 0."""
    return HR_ZONES if kind == "hr" else POWER_ZONES


def hr_reference(profile):
    return profile.lthr if profile.hr_zone_mode == "lthr" else profile.max_hr


def bounds_abs(kind, profile):
    """Zone bounds in bpm or W (list of floats), or None if not set up."""
    if kind == "hr":
        ref = hr_reference(profile)
        bounds = profile.hr_zones
    elif kind == "power":
        ref = profile.ftp
        bounds = profile.power_zones
    else:
        return None
    if not ref:
        return None
    return [b * ref for b in bounds]


def zone_of(kind, value, profile):
    """Zone index of value (bpm or W), 0 = below zone 1; None without data."""
    if value is None or kind is None:
        return None
    if kind == "hr":
        ref = hr_reference(profile)
        if not ref or value <= 0:
            return None if not ref else 0
        f = value / ref
        z = 0
        for b in profile.hr_zones:
            if f >= b:
                z += 1
        return z
    if kind == "power":
        if value <= 0:
            return 0
        ref = profile.ftp
        if not ref:
            return None
        f = value / ref
        z = 1
        for b in profile.power_zones:
            if f >= b:
                z += 1
        return z
    return None


def zone_frac(kind, value, profile):
    """Zone with the position inside it, e.g. 3.4 (Garmin's HR zone field).

    Zone 5 (HR) / 7 (power) use the width of the zone below to extend.
    """
    z = zone_of(kind, value, profile)
    if z is None:
        return None
    b = bounds_abs(kind, profile)
    if b is None:
        return float(z)
    # lower and upper bound of zone z in absolute units
    if kind == "hr":
        lo = b[z - 1] if z >= 1 else 0.0
        hi = b[z] if z < len(b) else b[-1] + (b[-1] - b[-2])
    else:
        if z == 0:
            return 0.0
        lo = b[z - 2] if z >= 2 else 0.0
        hi = b[z - 1] if z - 1 < len(b) else b[-1] + (b[-1] - b[-2])
    if hi <= lo:
        return float(z)
    f = (value - lo) / (hi - lo)
    if f < 0:
        f = 0.0
    if f > 0.99:
        f = 0.99
    return z + f
