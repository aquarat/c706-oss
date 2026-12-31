# SPDX-License-Identifier: GPL-3.0-or-later
"""Replay real or synthetic rides through the real app on the simulator.

    tools/replay.sh convert IN -o OUT.tape.jsonl [--start-utc S]
    tools/replay.sh run TAPE --out DIR [--faults F,...] [--sensors ant|ble|both]
                        [--profile key=value ...] [--expect expect.json]
    tools/replay.sh ride ID --data DIR --out DIR [run options]
    tools/replay.sh rides --data DIR --out DIR [--only ID,...] [run options]
    tools/replay.sh synth NAME -o OUT.tape.jsonl         (names: tools/replay.sh synth --list)
    tools/replay.sh scenario NAME --out DIR [run options] (a synthetic ride plus its faults)
    tools/replay.sh soak --hours 24 --out DIR
    tools/replay.sh mpy TAPE --out DIR      (the ride pipeline under the MicroPython unix port)
    tools/replay.sh check OUT               (run the checks again on OUT/result.json)

IN for convert/run: Strava streams JSON, .fit, .gpx or a tape (.jsonl).
`ride` reads DIR/raw/<ID>.streams.json and DIR/summaries.json (Strava's
summary figures, the reference). Exit status 1 when a check failed.
docs/design/replay.md has the details; real-ride tapes and outputs hold
positions: keep --data and --out outside the repository.
"""

import argparse
import calendar
import datetime
import json
import os
import shutil
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import sim  # noqa: E402

sim.setup_paths()

from sim import replay, replay_check, replay_run, replay_synth  # noqa: E402
from sim import tape as tapemod  # noqa: E402

# Real rides are personal data: their ids and labels live in <data>/rides.json
# next to the streams, never in the repository. Format:
#   {"<activity id>": {"label": "...", "tz_min": 120, "drain": 3.0}, ...}
# tz_min is the start's time zone in minutes east of UTC; drain (optional) is
# the emulated battery drain in %/h for rides longer than the battery lasts.
def rides_meta(data):
    path = os.path.join(data, "rides.json")
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        return json.load(f)


def start_utc_of(local_iso, tz_min):
    d = datetime.datetime.fromisoformat(local_iso)
    return calendar.timegm(d.timetuple()) - tz_min * 60


def expect_from_summary(s, tape):
    """Reference figures: Strava's summary first, the tape's own for the rest."""
    ref = replay.reference(tape)
    e = dict(ref)
    e["source"] = "strava+tape"
    meta = tape.header.get("meta") or {}
    # elapsed: the recording's span (Strava's lap elapsed times add up to more)
    e["elapsed_s"] = meta.get("source_duration_s", ref["elapsed_s"])
    if s:
        e["moving_s"] = s.get("moving_time", ref["moving_s"])
        e["distance_m"] = s.get("distance", ref["distance_m"])
        if s.get("elevation_gain") is not None:
            e["ascent_m"] = s["elevation_gain"]
        if s.get("average_heartrate") is not None:
            e["hr_avg"] = s["average_heartrate"]
        if s.get("max_heartrate") is not None:
            e["hr_max"] = s["max_heartrate"]
        if s.get("has_device_watts") and s.get("average_watts") is not None:
            e["power_avg"] = s["average_watts"]
        if s.get("average_cadence") is not None and ref.get("cadence_avg") is not None:
            e["cadence_avg"] = s["average_cadence"]
        if s.get("calories") and s.get("has_device_watts"):
            e["calories"] = s["calories"]
        if s.get("max_speed") is not None:
            e["speed_max"] = s["max_speed"]
        e["strava"] = s
    e["reference_from_tape"] = ref
    # the emulated AXS groupset shifts from the cadence at the speed
    e["gears"] = tape.has("speed") and tape.has("cadence")
    return e


def run_args(ap):
    ap.add_argument("--out", required=True)
    ap.add_argument("--workdir", default=None, help="simulated eMMC (default OUT/work)")
    ap.add_argument("--faults", default="", help="comma-separated faults (sim/replay_faults.py)")
    ap.add_argument("--sensors", choices=("ant", "ble", "both"), default="ant")
    ap.add_argument("--quarq", action="store_true")
    ap.add_argument("--no-axs", action="store_true")
    ap.add_argument("--profile", action="append", default=[], metavar="KEY=VALUE")
    ap.add_argument("--rtc-offset", type=float, default=0.0, help="nRF RTC error (s)")
    ap.add_argument("--rtc-unset", action="store_true", help="nRF RTC never set")
    ap.add_argument("--drain", type=float, default=None,
                    help="emulated battery drain %%/h (default 4, or the ride's own)")
    ap.add_argument("--fix-delay", type=float, default=8.0, help="GNSS first-fix time (s)")
    ap.add_argument("--start-at", type=float, default=None, help="press start at (virtual s)")
    ap.add_argument("--shots", type=float, default=1800.0, help="screenshot every (s), 0 = none")
    ap.add_argument("--mem-every", type=float, default=1800.0)
    ap.add_argument("--tracemalloc", action="store_true")
    ap.add_argument("--expect", default=None, help="JSON with reference figures/options")
    ap.add_argument("--max-gap", type=float, default=replay.RESAMPLE_MAX_GAP_S,
                    help="fill moving gaps up to this long at 1 Hz (ride/rides; 1 = never)")
    ap.add_argument("-v", "--verbose", action="store_true")


def _profile(items):
    out = {}
    for it in items:
        k, v = it.split("=", 1)
        try:
            v = json.loads(v)
        except ValueError:
            pass
        out[k] = v
    return out


def do_run(tape, a, expect, name):
    out = a.out
    work = a.workdir or os.path.join(out, "work")
    if os.path.isdir(work):
        shutil.rmtree(work)
    os.makedirs(out, exist_ok=True)
    prof = _profile(a.profile)
    if a.no_axs:
        expect["gears"] = False
    if expect.get("tz_min") is not None and "tz_min" not in prof:
        prof["tz_min"] = expect["tz_min"]
    cfg = replay_run.Config(tape, work, out=out, faults=a.faults, sensors=a.sensors,
                            quarq=a.quarq, axs=not a.no_axs, profile=prof,
                            rtc_offset_s=a.rtc_offset, rtc_unset=a.rtc_unset,
                            drain_pct_per_h=(a.drain if a.drain is not None
                                             else expect.get("drain", 4.0)),
                            gnss_fix_delay_s=a.fix_delay, start_at=a.start_at,
                            shots_every_s=a.shots, mem_every_s=a.mem_every,
                            tracemalloc=a.tracemalloc, verbose=a.verbose,
                            laps_at=expect.get("laps_at") or ())
    t0 = time.monotonic()
    res = replay_run.run(cfg)
    rows, figs = replay_check.check(res, expect)
    res["checks"] = [list(r) for r in rows]
    res["figures"] = figs
    res["name"] = name
    res["expect"] = expect
    with open(os.path.join(out, "result.json"), "w") as f:
        json.dump(res, f, indent=1, default=str)
    text = replay_check.format_rows(rows)
    with open(os.path.join(out, "checks.txt"), "w") as f:
        f.write(text + "\n")
    print("== %s: %.0f s of ride in %.0f s wall" % (name, res["virtual_s"], time.monotonic() - t0))
    print(text)
    return 0 if not replay_check.failed(rows) else 1


def load_ride(data, rid, max_gap=replay.RESAMPLE_MAX_GAP_S):
    with open(os.path.join(data, "summaries.json")) as f:
        sums = json.load(f)
    s = sums.get(rid)
    meta = {"label": rid, "tz_min": 0}
    meta.update(rides_meta(data).get(rid, {}))
    su = start_utc_of(s["start_local"], meta["tz_min"]) if s and s.get("start_local") else None
    raw = replay.load_input(os.path.join(data, "raw", "%s.streams.json" % rid), su, meta["label"])
    tp = replay.normalise(raw, resample_max_gap_s=max_gap)
    e = expect_from_summary(s, tp)
    e["tz_min"] = meta["tz_min"]
    if meta.get("drain") is not None:
        e["drain"] = meta["drain"]
    # the source's lap presses (or auto laps) become lap presses (key A)
    lead = tp.header["meta"]["lead_in_s"]
    e["laps_at"] = [lead + x for x in (s or {}).get("lap_start_s") or []]
    e["laps"] = len(e["laps_at"]) + 1
    return tp, e, meta


def main(argv=None):
    ap = argparse.ArgumentParser(prog="tools/replay.sh", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("convert")
    c.add_argument("input")
    c.add_argument("-o", "--output", required=True)
    c.add_argument("--start-utc", type=float, default=None)
    c.add_argument("--lead-in", type=float, default=replay.LEAD_IN_S)
    c.add_argument("--csv", default=None)
    r = sub.add_parser("run")
    r.add_argument("tape")
    run_args(r)
    rd = sub.add_parser("ride")
    rd.add_argument("id")
    rd.add_argument("--data", required=True)
    run_args(rd)
    rs = sub.add_parser("rides")
    rs.add_argument("--data", required=True)
    rs.add_argument("--only", default="")
    run_args(rs)
    sy = sub.add_parser("synth")
    sy.add_argument("name", nargs="?")
    sy.add_argument("-o", "--output")
    sy.add_argument("--list", action="store_true")
    sc = sub.add_parser("scenario")
    sc.add_argument("name")
    run_args(sc)
    so = sub.add_parser("soak")
    so.add_argument("--hours", type=float, default=24.0)
    run_args(so)
    mp = sub.add_parser("mpy")
    mp.add_argument("tape")
    mp.add_argument("--out", required=True)
    mp.add_argument("--micropython", default=os.path.join(ROOT, "build", "mpunix", "micropython"))
    mp.add_argument("--profile", action="append", default=[], metavar="KEY=VALUE")
    mp.add_argument("--clock", choices=("manual", "utc"), default="manual",
                    help="utc: the device's UtcClock fed with GNSS time each second")
    ck = sub.add_parser("check", help="check a finished replay again (OUT/result.json)")
    ck.add_argument("out")
    a = ap.parse_args(argv)

    if a.cmd == "check":
        with open(os.path.join(a.out, "result.json")) as f:
            res = json.load(f)
        rows, figs = replay_check.check(res, res["expect"])
        print(replay_check.format_rows(rows))
        return 0 if not replay_check.failed(rows) else 1
    if a.cmd == "convert":
        raw = replay.load_input(a.input, a.start_utc)
        tp = replay.normalise(raw, a.lead_in)
        tapemod.save(a.output, tp)
        if a.csv:
            replay.write_csv(tp, a.csv)
        print("wrote %s: %d records, %.0f s" % (a.output, len(tp.records), tp.duration))
        return 0
    if a.cmd == "synth":
        if a.list or not a.name:
            for n in sorted(replay_synth.SCENARIOS):
                print("%-14s %s" % (n, replay_synth.SCENARIOS[n]["about"]))
            return 0
        tp = replay_synth.scenario_tape(a.name)
        tapemod.save(a.output, tp)
        print("wrote %s: %d records, %.0f s" % (a.output, len(tp.records), tp.duration))
        return 0
    if a.cmd == "mpy":
        return run_mpy(a)
    if a.cmd == "run":
        raw = replay.load_input(a.tape)
        tp = raw if raw.header.get("meta", {}).get("lead_in_s") is not None else replay.normalise(raw)
        e = replay.reference(tp)
        if a.expect:
            with open(a.expect) as f:
                e.update(json.load(f))
        return do_run(tp, a, e, os.path.basename(a.tape))
    if a.cmd == "ride":
        tp, e, meta = load_ride(a.data, a.id, a.max_gap)
        return do_run(tp, a, e, "%s %s" % (a.id, meta["label"]))
    if a.cmd == "rides":
        ids = [x for x in a.only.split(",") if x] or list(rides_meta(a.data))
        base = a.out
        rc = 0
        for rid in ids:
            if not os.path.exists(os.path.join(a.data, "raw", "%s.streams.json" % rid)):
                print("== %s: no streams, skipped" % rid)
                continue
            tp, e, meta = load_ride(a.data, rid, a.max_gap)
            a.out = os.path.join(base, rid)
            a.workdir = None
            rc |= do_run(tp, a, e, "%s %s" % (rid, meta["label"]))
        return rc
    if a.cmd == "scenario":
        sc_ = replay_synth.SCENARIOS[a.name]
        tp = replay_synth.scenario_tape(a.name)
        e = replay.reference(tp)
        e.update(sc_.get("expect") or {})
        if not a.faults:
            a.faults = ",".join(sc_.get("faults") or ())
        for k, v in (sc_.get("profile") or {}).items():
            a.profile.append("%s=%s" % (k, json.dumps(v)))
        for k, v in (sc_.get("run") or {}).items():
            setattr(a, k, v)
        return do_run(tp, a, e, "scenario " + a.name)
    if a.cmd == "soak":
        tp = replay_synth.soak_tape(a.hours)
        e = replay.reference(tp)
        e["check_totals"] = True
        e["drain"] = 3.0          # 24 h on the emulated battery (4 %/h empties it in 23 h)
        return do_run(tp, a, e, "soak %g h" % a.hours)
    return 2


def run_mpy(a):
    """The telemetry + recording pipeline over the tape under MicroPython
    (tools/replay_mpy.py), with gc.mem_free() sampled; compares with CPython."""
    raw = replay.load_input(a.tape)
    tp = raw if raw.header.get("meta", {}).get("lead_in_s") is not None else replay.normalise(raw)
    os.makedirs(a.out, exist_ok=True)
    csv = os.path.join(a.out, "tape.csv")
    replay.write_csv(tp, csv)
    script = os.path.join(ROOT, "tools", "replay_mpy.py")
    src = os.path.join(ROOT, "src")
    results = {}
    for name, exe in (("micropython", a.micropython), ("cpython", sys.executable)):
        if name == "micropython" and not os.path.exists(exe):
            print("no MicroPython unix port at %s (tools/mpunix.sh)" % exe)
            continue
        d = os.path.join(a.out, name)
        if os.path.isdir(d):
            shutil.rmtree(d)
        os.makedirs(d)
        t0 = time.monotonic()
        p = subprocess.run([exe, script, src, csv, d, str(int(tp.start_utc or 1782028800)), a.clock,
                            json.dumps(_profile(a.profile))],
                           capture_output=True, text=True, timeout=3600)
        wall = time.monotonic() - t0
        if p.returncode != 0:
            print("%s failed:\n%s%s" % (name, p.stdout[-2000:], p.stderr[-2000:]))
            return 1
        res = None
        for line in p.stdout.splitlines():
            if line.startswith("RESULT "):
                res = json.loads(line[7:])
        res["wall_s"] = round(wall, 1)
        results[name] = res
    with open(os.path.join(a.out, "mpy_result.json"), "w") as f:
        json.dump(results, f, indent=1)
    rc = 0
    for name, res in results.items():
        mem = [m for m in res.get("mem_free") or [] if m[1] is not None]
        drift = None
        if len(mem) >= 3:
            later = [m[1] for m in mem[len(mem) // 3:]]
            drift = later[0] - min(later)
        fit = None
        try:
            fit = replay_check.decode(res["path"])
        except Exception as e:  # noqa: BLE001
            print("%s: FIT does not decode: %r" % (name, e))
            rc = 1
        dup = None
        if fit:
            ts = [r[0] for r in fit["records"]]
            dup = sum(1 for x, y in zip(ts, ts[1:]) if y <= x)
        res["record_ts_not_increasing"] = dup
        print("== %s: %d s ridden in %.1f s wall, timer %.0f s, %.0f m, %d records, "
              "mem_free drift %s bytes, FIT %s, clock %s wrong %s s, record timestamps "
              "not increasing %s" % (
                  name, res["seconds"], res["wall_s"], res["timer"], res["dist"], res["records"],
                  drift, "ok" if fit else "bad", res.get("clock"), res.get("utc_wrong_s"), dup))
        if dup:
            print("FAIL %s: %d record timestamps repeat or go back" % (name, dup))
            rc = 1
        if drift is not None and drift > 8192:
            print("FAIL %s: free heap fell by %d bytes after the first third" % (name, drift))
            rc = 1
    if "micropython" in results and "cpython" in results:
        m = results["micropython"]
        c = results["cpython"]
        for k in ("timer", "elapsed", "records", "laps"):
            if m[k] != c[k]:
                print("FAIL %s differs: micropython %s, cpython %s" % (k, m[k], c[k]))
                rc = 1
        for k in ("dist", "kcal", "asc", "pavg", "np", "hr"):
            if m[k] is not None and c[k] is not None and abs(m[k] - c[k]) > max(1.0, 0.002 * abs(c[k])):
                print("FAIL %s differs: micropython %s, cpython %s" % (k, m[k], c[k]))
                rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
