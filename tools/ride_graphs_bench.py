# SPDX-License-Identifier: GPL-3.0-or-later
"""Cost of a ride's graph columns (c706.record.series) for a long ride.

    build/mpunix/micropython -X heapsize=8M tools/ride_graphs_bench.py [HOURS] [WORKDIR]
    .venv/bin/python tools/ride_graphs_bench.py [HOURS] [WORKDIR]

Writes a synthetic ride of HOURS (default 7; tests/fixtures/history/
synthride.py, one record per second) into WORKDIR (default
build/graphs-bench), then times the whole reduction in steps (Build.step:
BLOCK bytes each), the slowest step, the sidecar's size, writing it and
reading it back, and the heap the build holds (MicroPython). Prints one
line and a "RESULT {json}" line. docs/design/telemetry.md ("Ride graphs")
has the numbers and the device estimate.
"""

import gc
import json
import sys
import time

MPY = sys.implementation.name == "micropython"
if MPY:
    _here = sys.argv[0].rsplit("/", 1)[0] if "/" in sys.argv[0] else "."
    ROOT = _here + "/.."
else:
    import os
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT + "/src")
sys.path.insert(0, ROOT + "/tests/fixtures/history")

import synthride  # noqa: E402
from c706 import compat  # noqa: E402
from c706.record import history, series  # noqa: E402


def us():
    if MPY:
        return time.ticks_us()
    return int(time.perf_counter() * 1e6)


def main():
    hours = float(sys.argv[1]) if len(sys.argv) > 1 else 7.0
    work = sys.argv[2] if len(sys.argv) > 2 else "build/graphs-bench"
    rid = "20261229-110000"
    compat.makedirs(work + "/c706/rides")
    p = work + "/c706/rides/" + rid + ".fit"
    synthride.write(p, int(hours * 3600))
    size = compat.file_size(p)
    s = history.tail_summary(p, rid)
    gc.collect()
    free0 = gc.mem_free() if MPY else 0
    t0 = us()
    b = series.Build(p, rid, size, s["timer"], s["dist"])
    steps = 0
    worst = 0
    held = 0
    while True:
        a = us()
        more = b.step()
        d = us() - a
        if d > worst:
            worst = d
        steps += 1
        if MPY and steps == 50:
            gc.collect()
            held = free0 - gc.mem_free()
        if not more:
            break
    t1 = us()
    ser = b.result
    a = us()
    series.save(work, rid, ser)
    t2 = us()
    back = series.load(work, rid, size)
    t3 = us()
    assert back is not None and back.stats == ser.stats
    res = {"impl": sys.implementation.name, "hours": hours, "records": ser.records,
           "fit_bytes": size, "steps": steps, "build_ms": (t1 - t0) // 1000,
           "worst_step_us": worst, "sidecar_bytes": len(ser.to_bytes()),
           "save_us": t2 - a, "load_us": t3 - t2, "build_heap_bytes": held}
    print("%s: %d records (%d KB) in %d steps, %d ms, slowest step %d us; sidecar %d B, "
          "save %d us, load %d us; build holds %d B" % (
              res["impl"], res["records"], size // 1024, steps, res["build_ms"], worst,
              res["sidecar_bytes"], res["save_us"], res["load_us"], held))
    print("RESULT " + json.dumps(res))


main()
