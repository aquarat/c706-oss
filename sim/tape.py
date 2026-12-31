# SPDX-License-Identifier: GPL-3.0-or-later
"""Ride tapes: the JSONL format and the player that replays one.

Format (docs/design/sim.md, "Ride tapes"): the first line is a header

    {"v": 1, "kind": "c706-tape", "name": "...", "source": "synth|gpx|fit",
     "start_utc": 1782025200.0, "meta": {...}}

and every following line one sample

    {"t": 12.0, "lat": 43.73, "lon": 7.42, "alt": 61.5, "speed": 8.3,
     "hr": 142, "power": 210, "cadence": 88, "temp": 18.5}

t: seconds since the start of the tape (non-decreasing); lat/lon: degrees
WGS84; alt: m; speed: m/s; hr: bpm; power: W; cadence: rpm; temp: degC.
A missing or null field means "no data at that moment" (the sensor sends
nothing). Optional extra keys are kept and ignored by the player ("lap": true
marks a lap press in the source recording).

The player keeps a tape position that advances with virtual time while
playing. `sample()` interpolates linearly between records; a gap longer than
`gap_s` between two records reads as a stop (speed, power and cadence 0 at
the earlier record's position). Paused, the rider stands still where the tape
stopped.
"""

import bisect
import json
import math

FIELDS = ("lat", "lon", "alt", "speed", "hr", "power", "cadence", "temp")
EARTH_R = 6371008.8


class TapeError(Exception):
    pass


class Tape:
    def __init__(self, header, records):
        self.header = header or {"v": 1, "kind": "c706-tape"}
        self.records = records
        self.ts = [r["t"] for r in records]
        for a, b in zip(self.ts, self.ts[1:]):
            if b < a:
                raise TapeError("tape times go backwards at t=%s" % b)

    @property
    def duration(self):
        return self.ts[-1] if self.ts else 0.0

    @property
    def start_utc(self):
        v = self.header.get("start_utc")
        return float(v) if isinstance(v, (int, float)) else None

    def has(self, field):
        for r in self.records:
            if r.get(field) is not None:
                return True
        return False


def load(path):
    header = None
    recs = []
    with open(path, "r", encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError as e:
                raise TapeError("%s:%d: %s" % (path, n, e))
            if not isinstance(obj, dict):
                raise TapeError("%s:%d: not an object" % (path, n))
            if "t" not in obj:
                if header is None and not recs:
                    header = obj
                continue
            recs.append(obj)
    if not recs:
        raise TapeError("%s: no records" % path)
    return Tape(header, recs)


def save(path, tape):
    with open(path, "w", encoding="utf-8") as f:
        f.write(json.dumps(tape.header, separators=(",", ":")) + "\n")
        for r in tape.records:
            f.write(json.dumps(r, separators=(",", ":")) + "\n")


def haversine(lat1, lon1, lat2, lon2):
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_R * math.asin(min(1.0, math.sqrt(a)))


def bearing(lat1, lon1, lat2, lon2):
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


def _lerp(a, b, f):
    if a is None:
        return None
    if b is None:
        return a if f < 0.5 else None
    return a + (b - a) * f


class TapePlayer:
    """Replays a tape against a SimClock."""

    def __init__(self, tape, clock, loop=False, gap_s=10.0, playing=True):
        self.tape = tape
        self.clock = clock
        self.loop = loop
        self.gap_s = gap_s
        self.playing = playing
        self.pos = 0.0
        self._last = clock.monotonic()
        self.ended = False
        self._heading = 0.0
        self._cache_at = None
        self._cache = None

    # ---- control ----------------------------------------------------------

    def _advance(self):
        now = self.clock.monotonic()
        dt = now - self._last
        self._last = now
        if not self.playing or dt <= 0:
            return
        self.pos += dt
        d = self.tape.duration
        if self.pos >= d:
            if self.loop and d > 0:
                self.pos = self.pos % d
            else:
                self.pos = d
                self.ended = True

    def play(self):
        self._advance()
        self.playing = True
        self.ended = self.pos >= self.tape.duration and not self.loop

    def pause(self):
        self._advance()
        self.playing = False

    def seek(self, pos):
        self._advance()
        self.pos = max(0.0, min(float(pos), self.tape.duration))
        self.ended = False
        self._cache_at = None

    def position(self):
        self._advance()
        return self.pos

    # ---- sampling ---------------------------------------------------------

    def _at(self, pos):
        recs = self.tape.records
        ts = self.tape.ts
        i = bisect.bisect_right(ts, pos) - 1
        if i < 0:
            return dict(recs[0]), False
        if i >= len(recs) - 1:
            return dict(recs[-1]), False
        a = recs[i]
        b = recs[i + 1]
        dt = b["t"] - a["t"]
        if dt > self.gap_s:
            return dict(a), True            # a stop in the source recording
        f = (pos - a["t"]) / dt if dt > 0 else 0.0
        out = {"t": pos}
        for k in FIELDS:
            out[k] = _lerp(a.get(k), b.get(k), f)
        return out, False

    def sample(self):
        """Current rider state: dict with FIELDS plus heading (deg), moving (bool)."""
        self._advance()
        now = self.clock.monotonic()
        if self._cache_at == now:
            return self._cache
        s, stopped = self._at(self.pos)
        for k in FIELDS:
            s.setdefault(k, None)
        if stopped or not self.playing or self.ended:
            for k in ("speed", "power", "cadence"):
                if s.get(k) is not None:
                    s[k] = 0.0
        # heading from the track around the position
        if s.get("lat") is not None and self.playing:
            a, _ = self._at(max(0.0, self.pos - 2.0))
            b, _ = self._at(min(self.tape.duration, self.pos + 2.0))
            if None not in (a.get("lat"), a.get("lon"), b.get("lat"), b.get("lon")):
                if haversine(a["lat"], a["lon"], b["lat"], b["lon"]) > 1.0:
                    self._heading = bearing(a["lat"], a["lon"], b["lat"], b["lon"])
        s["heading"] = self._heading
        s["moving"] = (s.get("speed") or 0.0) > 0.3
        s["pos"] = self.pos
        self._cache_at = now
        self._cache = s
        return s
