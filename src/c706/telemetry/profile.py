# SPDX-License-Identifier: GPL-3.0-or-later
"""Rider profile: <root>/c706/config/profile.json.

Fields (defaults in DEFAULTS):
  max_hr, resting_hr, lthr       bpm
  ftp                            W
  weight_kg, height_cm, bike_weight_kg
  birth_year (0 = unknown, age 35 assumed), sex ('m' | 'f')
  hr_zone_mode                   'max' (% of max HR, Garmin default) | 'lthr'
  hr_zones    upper bounds of HR zones 0..4 as fractions of the reference
              (max HR or LTHR); zone 5 has no upper bound
  power_zones upper bounds of power zones 1..6 as fractions of FTP; zone 7 has
              no upper bound; zone 0 is 0 W (not pedalling)
  units 'metric' | 'imperial'; clock '24h' | '12h'; tz_min (local - UTC, min)
  wheel_mm      wheel circumference for speed sensors without their own
  auto_pause, auto_pause_kmh, auto_resume_kmh
                pause below 1.5 km/h, resume above 2.0 km/h (owner decision
                261228-130852-30; c606-oss resumed above 3.0, which kept a
                rider pushing the bike paused). A version 1 file that still
                holds the old default 3.0 is moved to 2.0 when loaded.
  auto_lap_m    0 = off
  ride_type     the type a ride gets when nothing else sets it: 'road' |
                'gravel' | 'mtb' | 'ebike' | 'emtb' | 'indoor'
                (c706.telemetry.ridetype; Menu > Ride > Default ride type)
Zone defaults follow c606-oss health.c: Garmin %max HR 50/60/70/80/90,
%LTHR 68/85/90/95/100, Coggan %FTP 55/75/90/105/120/150.
"""

import json

from c706 import compat

HR_ZONES_MAX = (0.50, 0.60, 0.70, 0.80, 0.90)
HR_ZONES_LTHR = (0.68, 0.85, 0.90, 0.95, 1.00)
POWER_ZONES_FTP = (0.55, 0.75, 0.90, 1.05, 1.20, 1.50)

VERSION = 2      # 2: auto_resume_kmh default 3.0 -> 2.0 (decision 261228-130852-30)
OLD_RESUME_KMH = 3.0

DEFAULTS = {
    "version": VERSION,
    "max_hr": 185,
    "resting_hr": 60,
    "lthr": 165,
    "ftp": 200,
    "weight_kg": 75.0,
    "height_cm": 178,
    "bike_weight_kg": 9.0,
    "birth_year": 0,
    "sex": "m",
    "hr_zone_mode": "max",
    "hr_zones": list(HR_ZONES_MAX),
    "power_zones": list(POWER_ZONES_FTP),
    "units": "metric",
    "clock": "24h",
    "tz_min": 0,
    "wheel_mm": 2105,
    "auto_pause": True,
    "auto_pause_kmh": 1.5,
    "auto_resume_kmh": 2.0,
    "auto_lap_m": 0,
    "ride_type": "road",
}

# keys whose JSON value must be a list of numbers of a given length
_LISTS = {"hr_zones": 5, "power_zones": 6}
_ZONE_MAX = 10.0        # a zone boundary (a fraction of max HR, LTHR or FTP): at most this
# numbers: the largest value taken (the smallest is 0, a time zone apart). Wider
# than the menus' ranges, so a value set by hand in profile.json is kept; narrow
# enough that no sum in the ride overflows a float32 (a weight of 1e30 is finite
# on CPython and infinite times anything on the device).
_MAX = {
    "max_hr": 255, "resting_hr": 255, "lthr": 255, "ftp": 5000,
    "weight_kg": 400.0, "height_cm": 300, "bike_weight_kg": 100.0,
    "birth_year": 2200, "tz_min": 840, "wheel_mm": 5000,
    "auto_pause_kmh": 100.0, "auto_resume_kmh": 100.0, "auto_lap_m": 1000000,
}
_TZ_MIN = -720
_CHOICES = {
    "sex": ("m", "f"),
    "hr_zone_mode": ("max", "lthr"),
    "units": ("metric", "imperial"),
    "clock": ("24h", "12h"),
    "ride_type": ("road", "gravel", "mtb", "ebike", "emtb", "indoor"),
}


def default_hr_zones(mode):
    return list(HR_ZONES_LTHR if mode == "lthr" else HR_ZONES_MAX)


def profile_path(root):
    return compat.join(root, "c706/config/profile.json")


class Profile:
    """Attribute bag over DEFAULTS. Unknown keys in the file are kept."""

    def __init__(self, values=None):
        self._extra = {}
        for k in DEFAULTS:
            v = DEFAULTS[k]
            if isinstance(v, list):
                v = list(v)
            setattr(self, k, v)
        if values:
            self.update(values)

    def update(self, values):
        for k in values:
            v = values[k]
            if k in DEFAULTS:
                v = _check(k, v)
                if v is not None:
                    setattr(self, k, v)
            else:
                self._extra[k] = v

    def set(self, key, value):
        """An edit (the menus): the value goes through the same check as a
        value from the file. True when it was taken; False leaves the current
        value, as update() does."""
        if key in DEFAULTS:
            value = _check(key, value)
            if value is None:
                return False
        setattr(self, key, value)
        return True

    def to_dict(self):
        d = {}
        for k in self._extra:
            d[k] = self._extra[k]
        for k in DEFAULTS:
            d[k] = getattr(self, k)
        d["version"] = VERSION
        return d

    def age(self, utc=None):
        """Age in years, or 35 when the birth year or the date is unknown."""
        if not self.birth_year or not utc:
            return 35
        year = 1970 + int(utc // 31556952)
        a = year - self.birth_year
        return a if 0 < a < 120 else 35

    @classmethod
    def load(cls, path):
        """Profile from path; defaults for a missing or unreadable file."""
        text = compat.read_text(path)
        p = cls()
        if text:
            try:
                d = json.loads(text)
            except ValueError:
                d = None
            if isinstance(d, dict):
                p.update(d)
                old = d.get("version", 1)
                if isinstance(old, int) and old < 2 and p.auto_resume_kmh == OLD_RESUME_KMH:
                    # the old default, written because to_dict() stores every key
                    p.auto_resume_kmh = DEFAULTS["auto_resume_kmh"]
        return p

    def save(self, path):
        d = path.rsplit("/", 1)[0] if "/" in path else ""
        if d:
            compat.makedirs(d)
        compat.atomic_write(path, json.dumps(self.to_dict()))


def _finite(v):
    """False for an infinity or a NaN (JSON takes 1e999, which loads as inf)."""
    return not isinstance(v, float) or v - v == 0.0


def _check(k, v):
    """Validated value for key k, or None to keep the current one. A number
    that is not finite or lies outside 0.._MAX[k] is refused, never clamped:
    a damaged file gives the default, not a guess. An infinite weight stopped
    the ride tick before a record was written, an infinite maximum HR stopped
    the start (external review 261230 findings 08a, 08b and 25b)."""
    dv = DEFAULTS[k]
    if k in _LISTS:
        if not isinstance(v, list) or len(v) != _LISTS[k]:
            return None
        out = []
        prev = 0.0
        for x in v:
            if isinstance(x, bool) or not isinstance(x, (int, float)) or not _finite(x) \
                    or x <= prev or x > _ZONE_MAX:
                return None
            out.append(float(x))
            prev = x
        return out
    if k in _CHOICES:
        return v if v in _CHOICES[k] else None
    if isinstance(dv, bool):
        return bool(v) if isinstance(v, (bool, int)) else None
    if isinstance(dv, (int, float)):
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return None
        if not _finite(v):
            return None
        if v < 0 and k != "tz_min":           # a time zone west of Greenwich is negative
            return None
        hi = _MAX.get(k)
        if hi is not None and v > hi:
            return None
        if k == "tz_min" and v < _TZ_MIN:
            return None
        return float(v) if isinstance(dv, float) else int(v)
    return v
