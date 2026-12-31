# SPDX-License-Identifier: GPL-3.0-or-later
"""Real-ride replay, part 1: recordings -> ride tapes, and reference figures.

Inputs (load_input):
  - Strava activity streams as JSON: an object of stream name -> list
    (time, location [[lat, lon]...], distance, altitude, velocity_smooth,
    heart_rate, watts, cadence, temp, moving), as the Strava API's
    "key_by_type" streams return them;
  - a FIT or GPX file from a bike computer (sim.ingest);
  - a ride tape (.jsonl).

normalise() turns any of them into a tape the simulator replays faithfully:

  - a standing lead-in (default 60 s) at the first position, so the device
    boots, finds the satellites and connects its sensors before the rider
    presses start, as on a real ride; t = 0 of the recording becomes
    t = lead_in_s;
  - gaps up to `resample_max_gap_s` (default 60 s) during which the rider
    kept moving (smart recording every 20 s, GPS hiccups) are filled at 1 Hz
    by linear interpolation; longer gaps, and gaps with the rider standing,
    stay gaps, which sim.tape.TapePlayer replays as a stop (speed, power,
    cadence 0) when longer than 10 s;
  - values are kept as recorded, spikes included (a 2100 W power spike and a
    248 rpm cadence reading are real sensor output the device must survive).

reference() gives the figures a replay is checked against when the source
summary (Strava's) lacks one: distance from the speed stream, moving time
(speed >= 0.5 m/s), average/maximum HR, power, cadence without zeros,
normalised power (30 s rolling mean of the 1 Hz moving seconds, 4th-power
mean), ascent with 2 m hysteresis.

The tapes made from real rides hold the owner's positions: keep them out of
the repository (docs/design/replay.md, "Privacy").

    python -m sim.replay convert IN -o OUT.tape.jsonl [--start-utc S] [--lead-in 60]
"""

import argparse
import json
import math
import os

from sim import tape as tapemod

STREAM_FIELDS = (("altitude", "alt"), ("velocity_smooth", "speed"), ("heart_rate", "hr"),
                 ("watts", "power"), ("cadence", "cadence"), ("temp", "temp"))
LEAD_IN_S = 60.0
RESAMPLE_MAX_GAP_S = 60.0
MOVING_SPEED = 1.0          # m/s at both ends of a gap that is filled in


def from_streams(d, name="strava", start_utc=None):
    """Strava streams (dict of lists) -> Tape (t from the time stream)."""
    t = d.get("time")
    if not isinstance(t, list) or not t:
        raise tapemod.TapeError("streams have no time stream")
    n = len(t)
    loc = d.get("location") or d.get("latlng")
    moving = d.get("moving")
    recs = []
    last_t = None
    for i in range(n):
        ti = t[i]
        if ti is None:
            continue
        ti = float(ti)
        if last_t is not None and ti <= last_t:
            continue                # duplicate or backwards sample
        last_t = ti
        r = {"t": ti}
        if isinstance(loc, list) and i < len(loc) and loc[i] and loc[i][0] is not None:
            r["lat"] = float(loc[i][0])
            r["lon"] = float(loc[i][1])
        for key, field in STREAM_FIELDS:
            arr = d.get(key)
            if isinstance(arr, list) and i < len(arr) and arr[i] is not None:
                r[field] = float(arr[i])
        if isinstance(moving, list) and i < len(moving):
            r["moving"] = bool(moving[i])
        dist = d.get("distance")
        if isinstance(dist, list) and i < len(dist) and dist[i] is not None:
            r["dist"] = float(dist[i])
        recs.append(r)
    header = {"v": 1, "kind": "c706-tape", "name": name, "source": "strava-streams",
              "start_utc": start_utc, "meta": {"samples": len(recs)}}
    return tapemod.Tape(header, recs)


def _moved(a, b):
    """Did the rider move between samples a and b? The distance stream
    (>= 0.3 m/s over the gap; a source device that paused shows no distance
    over its pause), else Strava's moving flag of the later sample, else the
    speed at both ends."""
    if a.get("dist") is not None and b.get("dist") is not None:
        return (b["dist"] - a["dist"]) >= 0.3 * (b["t"] - a["t"])
    if b.get("moving") is not None:
        return bool(b["moving"])
    return (a.get("speed") or 0.0) >= MOVING_SPEED and (b.get("speed") or 0.0) >= MOVING_SPEED


def _lerp_rec(a, b, t):
    f = (t - a["t"]) / (b["t"] - a["t"])
    r = {"t": t}
    for k in tapemod.FIELDS:
        va = a.get(k)
        vb = b.get(k)
        if va is not None and vb is not None:
            r[k] = va + (vb - va) * f
        elif va is not None and f < 0.5:
            r[k] = va
        elif vb is not None and f >= 0.5:
            r[k] = vb
    if "moving" in a:
        r["moving"] = True
    r["filled"] = True
    return r


def normalise(tape, lead_in_s=LEAD_IN_S, resample_max_gap_s=RESAMPLE_MAX_GAP_S):
    """Lead-in, 1 Hz filling of moving gaps, t from 0. Returns a new Tape."""
    src = tape.records
    if not src:
        raise tapemod.TapeError("empty tape")
    t0 = src[0]["t"]
    out = []
    filled = 0
    prev = None
    for r in src:
        r = dict(r)
        r["t"] = round(r["t"] - t0 + lead_in_s, 3)
        if prev is not None:
            dt = r["t"] - prev["t"]
            if 1.0 < dt <= resample_max_gap_s and _moved(prev, r):
                k = 1
                while prev["t"] + k < r["t"] - 1e-6:
                    out.append(_lerp_rec(prev, r, prev["t"] + k))
                    filled += 1
                    k += 1
        out.append(r)
        prev = r
    first = src[0]
    if lead_in_s > 0:
        stand = {"t": 0.0}
        for k in ("lat", "lon", "alt", "hr", "temp"):
            if first.get(k) is not None:
                stand[k] = first[k]
        for k in ("speed", "power", "cadence"):
            if first.get(k) is not None:
                stand[k] = 0.0
        stand["lead_in"] = True
        out.insert(0, stand)
    header = dict(tape.header)
    meta = dict(header.get("meta") or {})
    meta.update({"lead_in_s": lead_in_s, "filled": filled,
                 "resample_max_gap_s": resample_max_gap_s,
                 "source_duration_s": src[-1]["t"] - t0})
    header["meta"] = meta
    su = tape.start_utc
    header["start_utc"] = (su - lead_in_s) if su is not None else None
    return tapemod.Tape(header, out)


def load_input(path, start_utc=None, name=None):
    """Strava streams JSON, .fit, .gpx or .jsonl -> raw Tape (not normalised)."""
    low = path.lower()
    if low.endswith(".json"):
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
        return from_streams(d, name or os.path.basename(path), start_utc)
    from sim import ingest
    tp = ingest.read_any(path)
    if start_utc is not None:
        tp.header["start_utc"] = start_utc
    if name:
        tp.header["name"] = name
    return tp


# ---- reference figures ---------------------------------------------------------

def _seconds(tape):
    """1 Hz samples over the tape, as the player gives them (gaps > 10 s are
    stops: speed/power/cadence 0, HR and position held)."""
    recs = tape.records
    ts = tape.ts
    if not recs:
        return
    j = 0
    end = int(math.floor(ts[-1]))
    for sec in range(int(math.ceil(ts[0])), end + 1):
        while j + 1 < len(recs) and ts[j + 1] <= sec:
            j += 1
        a = recs[j]
        if j + 1 >= len(recs):
            yield sec, a, False
            continue
        b = recs[j + 1]
        dt = b["t"] - a["t"]
        if dt > 10.0:
            yield sec, a, True
            continue
        f = (sec - a["t"]) / dt if dt > 0 else 0.0
        r = {}
        for k in tapemod.FIELDS:
            va = a.get(k)
            vb = b.get(k)
            if va is None:
                r[k] = None
            elif vb is None:
                r[k] = va if f < 0.5 else None
            else:
                r[k] = va + (vb - va) * f
        yield sec, r, False


def np_of(samples):
    """Normalised power of a 1 Hz list (30 s rolling mean, 4th-power mean)."""
    if len(samples) < 30:
        return None
    s = 0.0
    acc = 0.0
    n = 0
    for i, p in enumerate(samples):
        s += p
        if i >= 30:
            s -= samples[i - 30]
        if i >= 29:
            m = s / 30.0
            acc += m ** 4
            n += 1
    return (acc / n) ** 0.25 if n else None


def reference(tape, start_s=None):
    """Figures from the tape itself, from `start_s` (default: after the lead-in)."""
    if start_s is None:
        start_s = (tape.header.get("meta") or {}).get("lead_in_s", 0.0)
    dist = 0.0
    moving = 0
    hr = []
    pw = []
    pw_moving = []
    cad_nz = []
    alt_s = None
    alt_ref = None
    asc = 0.0
    spd_max = 0.0
    elapsed = 0
    for sec, r, stop in _seconds(tape):
        if sec < start_s:
            continue
        elapsed += 1
        spd = 0.0 if stop else (r.get("speed") or 0.0)
        dist += spd
        if spd > spd_max:
            spd_max = spd
        mv = spd >= 0.5
        if mv:
            moving += 1
        h = r.get("hr")
        if h and mv:
            hr.append(h)
        p = r.get("power")
        if p is not None:
            p = 0.0 if stop else p
            pw.append(p)
            if mv:
                pw_moving.append(p)
        c = r.get("cadence")
        if c and not stop and c > 0:
            cad_nz.append(c)
        a = r.get("alt")
        if a is not None:
            alt_s = a if alt_s is None else alt_s + 0.3 * (a - alt_s)
            if alt_ref is None:
                alt_ref = alt_s
            elif alt_s >= alt_ref + 2.0:
                asc += alt_s - alt_ref
                alt_ref = alt_s
            elif alt_s <= alt_ref - 2.0:
                alt_ref = alt_s
    return {
        "elapsed_s": elapsed, "moving_s": moving, "distance_m": dist,
        "speed_max": spd_max,
        "hr_avg": sum(hr) / len(hr) if hr else None, "hr_max": max(hr) if hr else None,
        "power_avg": sum(pw_moving) / len(pw_moving) if pw_moving else None,
        "power_max": max(pw) if pw else None, "np": np_of(pw_moving),
        "cadence_avg": sum(cad_nz) / len(cad_nz) if cad_nz else None,
        "ascent_m": asc,
    }


# ---- 1 Hz CSV for the MicroPython pipeline replay ------------------------------

CSV_FIELDS = ("t", "lat", "lon", "alt", "speed", "hr", "power", "cadence", "temp")


def write_csv(tape, path):
    """The tape as the player would give it at each second (stops applied),
    for tools/replay_mpy.py (no JSON parsing of large files on MicroPython)."""
    n = 0
    with open(path, "w") as f:
        f.write(",".join(CSV_FIELDS) + "\n")
        for sec, r, stop in _seconds(tape):
            vals = [str(sec)]
            for k in CSV_FIELDS[1:]:
                v = r.get(k)
                if stop and k in ("speed", "power", "cadence") and v is not None:
                    v = 0.0
                if v is None:
                    vals.append("")
                elif k in ("lat", "lon"):
                    vals.append("%.7f" % v)
                else:
                    vals.append("%.2f" % v)
            f.write(",".join(vals) + "\n")
            n += 1
    return n


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m sim.replay")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("convert", help="recording -> normalised ride tape")
    c.add_argument("input")
    c.add_argument("-o", "--out", required=True)
    c.add_argument("--start-utc", type=float, default=None)
    c.add_argument("--lead-in", type=float, default=LEAD_IN_S)
    c.add_argument("--max-gap", type=float, default=RESAMPLE_MAX_GAP_S)
    c.add_argument("--name", default=None)
    c.add_argument("--csv", default=None, help="also write the 1 Hz CSV for replay_mpy")
    a = ap.parse_args(argv)
    raw = load_input(a.input, a.start_utc, a.name)
    tp = normalise(raw, a.lead_in, a.max_gap)
    tapemod.save(a.out, tp)
    print("wrote %s: %d records, %.0f s, %d filled" % (a.out, len(tp.records), tp.duration,
                                                       tp.header["meta"]["filled"]))
    if a.csv:
        write_csv(tp, a.csv)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
