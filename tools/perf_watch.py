# SPDX-License-Identifier: GPL-3.0-or-later
"""Watch the C706 app's run-time counters in a normal boot (c706.diag.perf).

    python tools/perf_watch.py PORT [--seconds 120] [--every 5] [--no-reset]
                                    [--json-out FILE]

Resets the device through the raw REPL (machine.reset()) and then sends
nothing until the app is up, so the app boots as it does on a ride: from
c706_boot, with no bench wrappers. Then it sends C706:PERF every --every
seconds and prints each "PERF {json}" report with the time since the reset,
along with the console lines. --no-reset attaches to an app already running.
At the end it prints a summary (medians and worst cases over the windows) and
leaves the app running.

Host side only (pyserial or termios; tools/bringup_repl.py).
"""

import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bringup_repl as R  # noqa: E402


def reopen(port):
    for _ in range(80):
        try:
            return R.Serial(port)
        except Exception:      # noqa: BLE001 - the port comes back after a reset
            time.sleep(0.25)
    raise SystemExit("serial port did not come back")


def summary(reports, skip_s=0.0):
    rs = [r for t, r in reports if t >= skip_s and r.get("lag_n")]
    if not rs:
        return {}

    def col(k):
        return sorted(r[k] for r in rs if r.get(k) is not None)

    out = {"windows": len(rs), "from_s": skip_s}
    for k in ("lag_p50", "lag_p90", "lag_max", "gnss_pct", "gnss_max_ms", "gnss_line_max_ms",
              "nrf_max_ms"):
        v = col(k)
        if v:
            out[k] = {"median": v[len(v) // 2], "max": v[-1]}
    w = sum(r["win_ms"] for r in rs)
    out["gnss_pct_overall"] = round(sum(r.get("gnss_ms", 0) for r in rs) * 100.0 / w, 1) if w else None
    out["gnss_bytes_per_s"] = round(sum(r.get("gnss_bytes", 0) for r in rs) * 1000.0 / w) if w else None
    out["gnss_sentences_per_s"] = round(sum(r.get("gnss_sentences", 0) for r in rs) * 1000.0 / w, 1) \
        if w else None
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("port")
    ap.add_argument("--seconds", type=float, default=120.0)
    ap.add_argument("--every", type=float, default=5.0)
    ap.add_argument("--first", type=float, default=4.0, help="first query this long after reset")
    ap.add_argument("--skip", type=float, default=0.0, help="leave windows before this out of the summary")
    ap.add_argument("--no-reset", action="store_true")
    ap.add_argument("--json-out")
    a = ap.parse_args(argv)
    if not a.no_reset:
        t = reopen(a.port)
        r = R.RawRepl(t, print)
        r.enter()
        t.write(b"import machine\r\nmachine.reset()\r\n\x04")
        time.sleep(0.3)
        t.close()
        time.sleep(2.0)
    t = reopen(a.port)
    t0 = time.time()
    nxt = t0 + a.first
    reports = []
    buf = b""
    while time.time() - t0 < a.seconds:
        if time.time() >= nxt:
            t.write(b"C706:PERF\r\n")
            nxt += a.every
        d = t.read(4096, 0.1)
        if not d:
            continue
        buf += d
        while b"\n" in buf:
            line, buf = buf.split(b"\n", 1)
            s = line.decode("utf-8", "replace").rstrip()
            el = time.time() - t0
            i = s.find("PERF {")
            if i >= 0:
                try:
                    rep = json.loads(s[i + 5:])
                except ValueError:
                    print("%6.1f bad %s" % (el, s))
                    continue
                reports.append((el, rep))
                print("%6.1f PERF %s" % (el, json.dumps(rep, sort_keys=True)))
            elif s:
                print("%6.1f %s" % (el, s))
    t.close()
    sm = summary(reports, a.skip)
    print("SUMMARY " + json.dumps(sm, sort_keys=True))
    if a.json_out:
        with open(a.json_out, "w") as f:
            json.dump({"reports": reports, "summary": sm}, f, indent=1)


if __name__ == "__main__":
    main()
