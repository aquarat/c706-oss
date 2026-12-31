# SPDX-License-Identifier: GPL-3.0-or-later
"""Convert GPX and FIT recordings into ride tapes.

    python -m sim.ingest ride.fit -o ride.tape.jsonl
    python -m sim.ingest ride.gpx -o ride.tape.jsonl

GPX: trkpt lat/lon/ele/time plus the Garmin TrackPointExtension (hr, cad,
atemp) and <power> extensions; speed is derived from the positions. FIT:
`record` messages via fitdecode (position, enhanced_altitude/altitude,
enhanced_speed/speed, heart_rate, power, cadence, temperature).
"""

import argparse
import datetime
import os
import xml.etree.ElementTree as ET

from sim import tape as tapemod

SEMI = 180.0 / 2 ** 31


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _iso(s):
    s = s.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    d = datetime.datetime.fromisoformat(s)
    if d.tzinfo is None:
        d = d.replace(tzinfo=datetime.timezone.utc)
    return d.timestamp()


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _finish(points, name, source):
    """points: list of dicts with 'utc' and tape fields -> Tape."""
    points = [p for p in points if p.get("utc") is not None]
    points.sort(key=lambda p: p["utc"])
    if not points:
        raise tapemod.TapeError("no timed points")
    t0 = points[0]["utc"]
    recs = []
    prev = None
    for p in points:
        r = {"t": round(p["utc"] - t0, 3)}
        if prev is not None and r["t"] == prev["t"]:
            continue
        for k in tapemod.FIELDS:
            v = p.get(k)
            if v is not None:
                r[k] = round(v, 7) if k in ("lat", "lon") else round(v, 2)
        if r.get("speed") is None and prev is not None and None not in (
                r.get("lat"), prev.get("lat")):
            dt = r["t"] - prev["t"]
            if 0 < dt <= 10:
                d = tapemod.haversine(prev["lat"], prev["lon"], r["lat"], r["lon"])
                r["speed"] = round(d / dt, 2)
        recs.append(r)
        prev = r
    if len(recs) > 1 and recs[0].get("speed") is None and recs[1].get("speed") is not None:
        recs[0]["speed"] = recs[1]["speed"]
    header = {"v": 1, "kind": "c706-tape", "name": name, "source": source,
              "start_utc": t0, "meta": {"points": len(recs)}}
    return tapemod.Tape(header, recs)


def read_gpx(path):
    root = ET.parse(path).getroot()
    points = []
    for el in root.iter():
        if _local(el.tag) != "trkpt":
            continue
        p = {"lat": _num(el.get("lat")), "lon": _num(el.get("lon"))}
        for ch in el.iter():
            n = _local(ch.tag)
            if n == "ele":
                p["alt"] = _num(ch.text)
            elif n == "time":
                p["utc"] = _iso(ch.text)
            elif n == "hr":
                p["hr"] = _num(ch.text)
            elif n == "cad":
                p["cadence"] = _num(ch.text)
            elif n in ("power", "PowerInWatts"):
                p["power"] = _num(ch.text)
            elif n in ("atemp", "temp"):
                p["temp"] = _num(ch.text)
            elif n == "speed":
                p["speed"] = _num(ch.text)
        points.append(p)
    return _finish(points, os.path.basename(path), "gpx")


def read_fit(path):
    import fitdecode
    points = []
    with fitdecode.FitReader(path) as fr:
        for frame in fr:
            if not isinstance(frame, fitdecode.FitDataMessage) or frame.name != "record":
                continue

            def get(name):
                if frame.has_field(name):
                    return frame.get_value(name)
                return None

            ts = get("timestamp")
            if ts is None:
                continue
            if isinstance(ts, datetime.datetime):
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=datetime.timezone.utc)
                utc = ts.timestamp()
            else:
                utc = float(ts) + 631065600.0       # FIT epoch 1989-12-31
            p = {"utc": utc}
            la = get("position_lat")
            lo = get("position_long")
            if la is not None and lo is not None:
                p["lat"] = la * SEMI
                p["lon"] = lo * SEMI
            alt = get("enhanced_altitude")
            p["alt"] = alt if alt is not None else get("altitude")
            spd = get("enhanced_speed")
            p["speed"] = spd if spd is not None else get("speed")
            p["hr"] = get("heart_rate")
            p["power"] = get("power")
            p["cadence"] = get("cadence")
            p["temp"] = get("temperature")
            for k in list(p):
                if k != "utc" and p[k] is not None:
                    p[k] = _num(p[k])
            points.append(p)
    return _finish(points, os.path.basename(path), "fit")


def read_any(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".gpx":
        return read_gpx(path)
    if ext == ".fit":
        return read_fit(path)
    if path.endswith(".jsonl"):
        return tapemod.load(path)
    raise tapemod.TapeError("unknown input type: %s" % path)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m sim.ingest", description=__doc__.split("\n")[0])
    ap.add_argument("input")
    ap.add_argument("-o", "--out", required=True)
    a = ap.parse_args(argv)
    t = read_any(a.input)
    tapemod.save(a.out, t)
    print("wrote %s: %d records, %.0f s" % (a.out, len(t.records), t.duration))


if __name__ == "__main__":
    main()
