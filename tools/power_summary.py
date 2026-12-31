#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Summarise the on-device power log (<root>/c706/logs/power.csv, written by
c706.power once a minute) into drain rates and current estimates.

    tools/power_summary.py power.csv [power.1.csv ...] [--capacity 1500] [--json]

The log has no current sensor, so current comes from the battery gauge:
mA = capacity_mAh x (percent dropped / 100) / hours. The gauge moves in 1 %
steps, so a segment needs about an hour (or more) of data before its figure
means much; the voltage slope is printed as a second, independent view.
Without --capacity the estimate is given for 1200, 1500 and 2000 mAh (the
pack is unknown, battery review O1).

Output:
  - one block per power-on (a run of lines whose up_s keeps growing): length,
    start and end percent and voltage, %/h, mV/h, mA estimates, mean backlight;
  - drain by state over all runs: for each backlight state (on/dim/night/off),
    ride state, GNSS mode and CPU setting, the time spent in it and the %/h
    measured over the minutes spent in it (pairs of consecutive samples in the
    same state, on battery only).
Samples with any sign of external power are left out of every rate: ext=1
(a confirmed supply), usb=1, or charge=charging (fresh nRF F0 raw 0). Logs
written before 2026-12-28 have no `supply` column; their ext=1 came from the
old rule (USB host or any non-zero F0), and raw F0 1 means "No Charge" to the
stock ESP (companion spec §6), so ext there may mark battery time as external
and is reported as "old ext rule" in the output.
"""

import argparse
import csv
import json
import sys

DEFAULT_CAPS = (1200, 1500, 2000)


def _num(v):
    if v is None or v == "":
        return None
    try:
        return float(v)
    except ValueError:
        return None


def read_rows(paths):
    rows = []
    for p in paths:
        with open(p, newline="") as f:
            for r in csv.DictReader(f):
                for k in ("utc", "up_s", "mv", "pct", "bl", "frames", "flushes", "ble_links",
                          "ant_open"):
                    r[k] = _num(r.get(k))
                r["old_ext"] = "supply" not in r
                r["ext"] = r.get("ext") == "1" or r.get("usb") == "1" or \
                    r.get("charge") == "charging"
                rows.append(r)
    return rows


def split_runs(rows):
    """Lists of rows, one per power-on (up_s drops when the unit restarted)."""
    runs = []
    cur = []
    last = None
    for r in rows:
        up = r["up_s"]
        if cur and (up is None or last is None or up < last):
            runs.append(cur)
            cur = []
        cur.append(r)
        last = up
    if cur:
        runs.append(cur)
    return runs


def _ma(pct_per_h, caps):
    return dict((c, round(c * pct_per_h / 100.0, 1)) for c in caps)


def run_summary(run, caps):
    bat = [r for r in run if not r["ext"] and r["pct"] is not None and r["up_s"] is not None]
    out = {"samples": len(run), "start_up_s": run[0]["up_s"], "end_up_s": run[-1]["up_s"]}
    bls = [r["bl"] for r in run if r["bl"] is not None]
    out["mean_backlight"] = round(sum(bls) / len(bls), 1) if bls else None
    if any(r.get("old_ext") for r in run):
        out["ext_rule"] = "old ext rule: F0 non-zero counted as external power"
    if len(bat) < 2:
        out["note"] = "fewer than two samples on battery"
        return out
    a = bat[0]
    b = bat[-1]
    hours = (b["up_s"] - a["up_s"]) / 3600.0
    out["hours"] = round(hours, 3)
    out["pct"] = [a["pct"], b["pct"]]
    out["mv"] = [a["mv"], b["mv"]]
    if hours <= 0:
        return out
    rate = (a["pct"] - b["pct"]) / hours
    out["pct_per_h"] = round(rate, 2)
    if a["mv"] is not None and b["mv"] is not None:
        out["mv_per_h"] = round((a["mv"] - b["mv"]) / hours, 1)
    out["ma"] = _ma(rate, caps)
    if hours < 1.0:
        out["note"] = "under an hour: the 1 % gauge steps dominate"
    return out


def by_state(runs, keys=("bl_state", "ride", "gnss_mode", "cpu")):
    """For each key and value: seconds spent and percent dropped over them."""
    acc = {}
    for run in runs:
        for a, b in zip(run, run[1:]):
            if a["ext"] or b["ext"] or a["up_s"] is None or b["up_s"] is None:
                continue
            if a["pct"] is None or b["pct"] is None:
                continue
            dt = b["up_s"] - a["up_s"]
            if dt <= 0 or dt > 600:
                continue
            drop = a["pct"] - b["pct"]
            for k in keys:
                v = a.get(k) or "-"
                d = acc.setdefault(k, {}).setdefault(v, [0.0, 0.0])
                d[0] += dt
                d[1] += drop
    out = {}
    for k in acc:
        out[k] = {}
        for v in sorted(acc[k]):
            secs, drop = acc[k][v]
            h = secs / 3600.0
            out[k][v] = {"hours": round(h, 3),
                         "pct_per_h": round(drop / h, 2) if h > 0 else None}
    return out


def summarise(paths, caps=DEFAULT_CAPS):
    rows = read_rows(paths)
    runs = split_runs(rows)
    return {"files": list(paths), "rows": len(rows), "capacities_mah": list(caps),
            "runs": [run_summary(r, caps) for r in runs], "by_state": by_state(runs)}


def print_text(s, out=sys.stdout):
    w = out.write
    w("%d samples in %d power-on run(s); capacities assumed: %s mAh\n"
      % (s["rows"], len(s["runs"]), ", ".join(str(c) for c in s["capacities_mah"])))
    for i, r in enumerate(s["runs"]):
        w("\nrun %d: %d samples" % (i + 1, r["samples"]))
        if "hours" in r:
            w(", %.2f h on battery, %s -> %s %%, %s -> %s mV" % (
                r["hours"], r["pct"][0], r["pct"][1], r["mv"][0], r["mv"][1]))
        w("\n")
        if "pct_per_h" in r:
            w("  drain %.2f %%/h" % r["pct_per_h"])
            if "mv_per_h" in r:
                w(", %.1f mV/h" % r["mv_per_h"])
            w("; estimate %s\n" % ", ".join("%s mA at %d mAh" % (r["ma"][c], c) for c in r["ma"]))
        if r.get("mean_backlight") is not None:
            w("  mean backlight %.0f / 1023\n" % r["mean_backlight"])
        if r.get("note"):
            w("  note: %s\n" % r["note"])
        if r.get("ext_rule"):
            w("  note: %s\n" % r["ext_rule"])
    w("\ndrain by state (on battery):\n")
    for k in s["by_state"]:
        for v, d in s["by_state"][k].items():
            rate = "-" if d["pct_per_h"] is None else "%.2f %%/h" % d["pct_per_h"]
            w("  %-9s %-10s %7.2f h  %s\n" % (k, v, d["hours"], rate))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("files", nargs="+", help="power.csv (and older power.1.csv first)")
    ap.add_argument("--capacity", type=float, action="append",
                    help="pack capacity in mAh (repeatable); default 1200, 1500, 2000")
    ap.add_argument("--json", action="store_true", help="print JSON instead of text")
    a = ap.parse_args(argv)
    caps = tuple(int(c) for c in a.capacity) if a.capacity else DEFAULT_CAPS
    s = summarise(a.files, caps)
    if a.json:
        json.dump(s, sys.stdout, indent=1)
        sys.stdout.write("\n")
    else:
        print_text(s)
    return 0


if __name__ == "__main__":
    sys.exit(main())
