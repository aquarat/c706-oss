#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check the CPU frequency scaling (decision 261228-105529-27) on the device.

Two parts, both described in docs/reviews/261229-soc-usage-review.md ("Measurement plan"):

  tools/dfs_check.py bench -p PORT [--ble] [--configs 240/240,240/80,80/80] [--json]
      Reboots the C706 into the REPL (the app does not start), then times the
      same work under each max/min setting through c706sys.pm_configure: a
      Python loop, the same loop right after a 30 ms sleep (the clock has
      dropped to the floor), gfx fills, blends, blits and a polyline on a PSRAM
      surface, a full-screen lcd.flush, and time.sleep_ms(20). --ble switches
      the BLE controller on first (it holds an APB lock, as in the app).
      Expect 240/80 within a few percent of 240/240 everywhere, and 80/80
      about 3x slower on the Python loop (proof that the setting took effect).
      Ends with 240/80, the app's default; a power cycle restores everything.

  tools/dfs_check.py ab power.csv [power.1.csv ...] [--capacity 1500] [--json]
      Reads the power log (c706.power, one line a minute) and compares blocks
      of "CPU power saving" on (cpu 240/80) and off (240/240). Each block's
      drain (%/h and mV/h, least squares) is compared with the mean of its
      neighbouring blocks of the other setting (A-B-A pairs), which cancels
      the slow change of the discharge curve. Prints the difference in %/h,
      mV/h and mA at the given capacities, and warns when the conditions
      (backlight, ride, fix, BLE links) differ between the two settings.

Neither part needs the device for anything but `bench`; `ab` only reads files.
"""

import argparse
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import power_summary  # noqa: E402

MARK = "DFSBENCH "
DEFAULT_CONFIGS = ((240, 240), (240, 80), (80, 80))

# Runs on the device (MicroPython, raw REPL). Also runs on CPython for the
# tests: every device module is optional and each part records why it was
# skipped. CONFIGS and BLE are prepended by the host.
DEVICE_CODE = r'''
import time, gc, json
try:
    _tus = time.ticks_us
    _tdiff = time.ticks_diff
    _sleep_ms = time.sleep_ms
except AttributeError:
    _tus = lambda: int(time.perf_counter() * 1000000)
    _tdiff = lambda a, b: a - b
    _sleep_ms = lambda ms: time.sleep(ms / 1000)
try:
    import c706sys
except ImportError:
    c706sys = None
try:
    import gfx
except ImportError:
    gfx = None
try:
    import lcd
except ImportError:
    lcd = None

def _loop(n):
    s = 0
    for i in range(n):
        s += i
    return s

def _t(fn, *a):
    t0 = _tus()
    fn(*a)
    return _tdiff(_tus(), t0)

def _best(fn, *a):
    return min([_t(fn, *a) for _ in range(5)])

def _median_max(v):
    v = sorted(v)
    return [v[len(v) // 2], v[-1]]

res = {"configs": [], "notes": []}
ble = None
if BLE:
    try:
        import bluetooth
        ble = bluetooth.BLE()
        ble.active(True)
        res["ble"] = True
    except Exception as e:
        res["notes"].append("ble: %r" % (e,))
surf = src = None
if gfx is not None:
    try:
        surf = gfx.Surface(320, 480)
        src = gfx.Surface(320, 480)
        src.fill(0x07E0)
    except Exception as e:
        res["notes"].append("gfx: %r" % (e,))
        surf = None
lcd_ok = False
if lcd is not None and surf is not None:
    try:
        lcd.init()
        lcd_ok = True
    except Exception as e:
        res["notes"].append("lcd: %r" % (e,))
try:
    from array import array
    pts = array("h", [0] * 400)
    for k in range(200):
        pts[2 * k] = 10 + (k * 3) % 300
        pts[2 * k + 1] = 10 + (k * 7) % 460
except ImportError:
    pts = None

for mx, mn in CONFIGS:
    c = {"max": mx, "min": mn}
    if c706sys is not None:
        try:
            c706sys.pm_configure(mx, mn)
            c["pm"] = list(c706sys.pm_get())
        except Exception as e:
            c["pm_error"] = repr(e)
    else:
        c["pm"] = None
    _sleep_ms(200)
    gc.collect()
    c["loop_us"] = _best(_loop, 20000)
    w = []
    for _ in range(20):
        _sleep_ms(30)
        w.append(_t(_loop, 2000))
    c["wake_loop_us"] = _median_max(w)
    s = []
    for _ in range(10):
        s.append(_t(_sleep_ms, 20))
    c["sleep20_us"] = _median_max(s)
    if surf is not None:
        c["fill_us"] = _best(surf.fill, 0x001F)
        c["blend_us"] = _best(surf.blend_rect, 0, 0, 320, 480, 0xF800, 128)
        c["blit_us"] = _best(surf.blit, src, 0, 0)
        try:
            c["polyline_us"] = _best(lambda: surf.polyline(pts, 0xFFFF, width=4))
        except Exception as e:
            c["polyline_error"] = repr(e)
    if lcd_ok:
        f = []
        for _ in range(5):
            f.append(lcd.flush(surf, 0, 0, 320, 480))
        c["flush_full_ms"] = min(f)
        f = []
        for _ in range(10):
            f.append(lcd.flush(surf, 0, 100, 160, 60))
        c["flush_cell_ms"] = min(f)
    res["configs"].append(c)

if c706sys is not None:
    try:
        c706sys.pm_configure(240, 80)
    except Exception:
        pass
if ble is not None:
    try:
        ble.active(False)
    except Exception:
        pass
print("DFSBENCH " + json.dumps(res))
'''


def device_code(configs, ble=False):
    return "CONFIGS = %r\nBLE = %r\n" % ([list(c) for c in configs], bool(ble)) + DEVICE_CODE


def parse_bench(out):
    for ln in out.splitlines()[::-1]:
        if ln.startswith(MARK):
            return json.loads(ln[len(MARK):])
    raise ValueError("no %r line in the device output" % MARK)


METRICS = ("loop_us", "wake_loop_us", "sleep20_us", "fill_us", "blend_us", "blit_us",
           "polyline_us", "flush_full_ms", "flush_cell_ms")


def _first(v):
    return v[0] if isinstance(v, list) else v


def bench_table(res):
    """Text table: one row per metric, one column per configuration, and the
    ratio of each column to the first (240/240)."""
    cfgs = res["configs"]
    names = ["%d/%d" % (c["max"], c["min"]) for c in cfgs]
    lines = ["%-14s" % "metric" + "".join("%16s" % n for n in names)]
    for m in METRICS:
        if not any(m in c for c in cfgs):
            continue
        base = _first(cfgs[0].get(m))
        row = "%-14s" % m
        for c in cfgs:
            v = c.get(m)
            if v is None:
                row += "%16s" % "-"
                continue
            txt = "/".join(str(round(x, 2)) for x in v) if isinstance(v, list) else str(round(v, 2))
            if base:
                txt += " (%.2fx)" % (_first(v) / base)
            row += "%16s" % txt
        lines.append(row)
    for c in cfgs:
        if c.get("pm") is not None or c.get("pm_error"):
            lines.append("%d/%d: pm_get %s %s" % (c["max"], c["min"], c.get("pm"),
                                                  c.get("pm_error", "")))
    for n in res.get("notes", []):
        lines.append("note: " + n)
    return "\n".join(lines)


def run_bench(a):
    import bringup
    configs = [tuple(int(x) for x in s.split("/")) for s in a.configs.split(",")]
    r = bringup.open_repl(a, echo=print)
    out, err = r.exec_stream(device_code(configs, a.ble), idle_timeout=300)
    r.exit()
    if err.strip():
        print(err.strip(), file=sys.stderr)
    res = parse_bench(out)
    if a.json:
        json.dump(res, sys.stdout, indent=1)
        sys.stdout.write("\n")
    else:
        print(bench_table(res))
    return 0


# ---- power log A/B -------------------------------------------------------------------


def _slope(xs, ys):
    """Least-squares slope dy/dx, or None with under two distinct x."""
    n = len(xs)
    if n < 2:
        return None
    mx = sum(xs) / n
    my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx <= 0:
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx


def _mean(v):
    v = [x for x in v if x is not None]
    return sum(v) / len(v) if v else None


def blocks(rows):
    """Consecutive on-battery samples with the same `cpu` value, split at
    restarts and at samples on external power."""
    out = []
    for run in power_summary.split_runs(rows):
        cur = []
        for r in run:
            ok = (not r["ext"] and r.get("cpu") and r["up_s"] is not None
                  and r["pct"] is not None)
            if cur and (not ok or r.get("cpu") != cur[0].get("cpu")):
                out.append(cur)
                cur = []
            if ok:
                cur.append(r)
        if cur:
            out.append(cur)
    res = []
    for b in out:
        if len(b) < 2:
            continue
        hrs = [(r["up_s"] - b[0]["up_s"]) / 3600.0 for r in b]
        if hrs[-1] <= 0:
            continue
        pct = _slope(hrs, [r["pct"] for r in b])
        mvs = [(h, r["mv"]) for h, r in zip(hrs, b) if r["mv"] is not None]
        mv = _slope([h for h, _ in mvs], [v for _, v in mvs]) if len(mvs) >= 2 else None
        res.append({
            "cpu": b[0]["cpu"],
            "hours": hrs[-1],
            "pct_per_h": -pct if pct is not None else None,
            "mv_per_h": -mv if mv is not None else None,
            "bl": _mean([r["bl"] for r in b]),
            "ble_links": _mean([r["ble_links"] for r in b]),
            "ride": sorted(set(r.get("ride") or "-" for r in b)),
            "fix": sorted(set(r.get("fix") or "-" for r in b)),
        })
    return res


def ab(rows, on="240/80", off="240/240", caps=power_summary.DEFAULT_CAPS, min_hours=0.5):
    bl = [b for b in blocks(rows) if b["hours"] >= min_hours]
    pairs = []
    for i, b in enumerate(bl):
        if b["cpu"] != off:
            continue
        nb = [bl[j] for j in (i - 1, i + 1) if 0 <= j < len(bl) and bl[j]["cpu"] == on]
        if not nb:
            continue
        d = {"hours": b["hours"]}
        for k in ("pct_per_h", "mv_per_h"):
            m = _mean([n[k] for n in nb])
            d[k] = b[k] - m if b[k] is not None and m is not None else None
        pairs.append(d)
    out = {"blocks": bl, "pairs": len(pairs), "on": on, "off": off}
    for k in ("pct_per_h", "mv_per_h"):
        v = [p[k] for p in pairs if p[k] is not None]
        if v:
            m = sum(v) / len(v)
            se = (math.sqrt(sum((x - m) ** 2 for x in v) / (len(v) - 1) / len(v))
                  if len(v) > 1 else None)
            out["diff_" + k] = round(m, 3)
            out["se_" + k] = round(se, 3) if se is not None else None
    if "diff_pct_per_h" in out:
        out["diff_ma"] = dict((c, round(c * out["diff_pct_per_h"] / 100.0, 1)) for c in caps)
    warn = []
    for key, tol in (("bl", 20.0), ("ble_links", 0.5)):
        a = _mean([b[key] for b in bl if b["cpu"] == on])
        b_ = _mean([b[key] for b in bl if b["cpu"] == off])
        if a is not None and b_ is not None and abs(a - b_) > tol:
            warn.append("%s differs between the settings (%.1f vs %.1f)" % (key, a, b_))
    for key in ("ride", "fix"):
        vals = set()
        for b in bl:
            vals.update(b[key])
        if len(vals) > 1:
            warn.append("%s changed during the test: %s" % (key, ", ".join(sorted(vals))))
    if any(b["hours"] < 1.0 for b in bl):
        warn.append("blocks under 1 h: the gauge's 1 %% steps dominate their %%/h; "
                    "use the mV/h difference or longer blocks")
    out["warnings"] = warn
    return out


def print_ab(s, out=sys.stdout):
    w = out.write
    w("%d block(s), %d A-B-A pair(s) (%s against %s)\n" % (len(s["blocks"]), s["pairs"],
                                                         s["off"], s["on"]))
    for b in s["blocks"]:
        w("  cpu %-8s %5.2f h  %s %%/h  %s mV/h  backlight %s\n" % (
            b["cpu"], b["hours"],
            "-" if b["pct_per_h"] is None else "%.2f" % b["pct_per_h"],
            "-" if b["mv_per_h"] is None else "%.1f" % b["mv_per_h"],
            "-" if b["bl"] is None else "%.0f" % b["bl"]))
    if "diff_pct_per_h" in s:
        w("off minus on: %+.2f %%/h (se %s), " % (s["diff_pct_per_h"], s["se_pct_per_h"]))
        w("%s; " % ", ".join("%+.1f mA at %d mAh" % (v, c) for c, v in s["diff_ma"].items()))
    if "diff_mv_per_h" in s:
        w("%+.1f mV/h (se %s)\n" % (s["diff_mv_per_h"], s["se_mv_per_h"]))
    elif "diff_pct_per_h" in s:
        w("\n")
    if not s["pairs"]:
        w("no pairs: alternate the setting (Menu > Power > CPU power saving) in blocks\n")
    for x in s["warnings"]:
        w("warning: %s\n" % x)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("bench", help="timings under each max/min setting (device)")
    b.add_argument("-p", "--port", required=True)
    b.add_argument("--configs", default=",".join("%d/%d" % c for c in DEFAULT_CONFIGS))
    b.add_argument("--ble", action="store_true", help="BLE controller on during the bench")
    b.add_argument("--json", action="store_true")
    s = sub.add_parser("ab", help="power-log A/B of CPU power saving on and off")
    s.add_argument("files", nargs="+")
    s.add_argument("--capacity", type=float, action="append")
    s.add_argument("--min-hours", type=float, default=0.5)
    s.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "bench":
        return run_bench(a)
    caps = tuple(int(c) for c in a.capacity) if a.capacity else power_summary.DEFAULT_CAPS
    res = ab(power_summary.read_rows(a.files), caps=caps, min_hours=a.min_hours)
    if a.json:
        json.dump(res, sys.stdout, indent=1)
        sys.stdout.write("\n")
    else:
        print_ab(res)
    return 0


if __name__ == "__main__":
    sys.exit(main())
