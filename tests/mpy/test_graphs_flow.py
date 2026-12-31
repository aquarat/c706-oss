# SPDX-License-Identifier: GPL-3.0-or-later
"""MicroPython gate for the ride graphs (c706.record.series): run by
tests/test_build_mpunix.py under the unix port (plain asserts, no pytest;
32-bit floats). A synthetic ride written there is reduced to columns equal
to a brute-force reference from the same samples, the sidecar round-trips,
and the step-by-step build gives the same columns as the blocking one."""

import sys

_here = __file__.rsplit("/", 1)[0] if "/" in __file__ else "."
_root = _here.rsplit("/", 2)[0] if _here.count("/") >= 2 else "../.."
for _p in (_root + "/src", _root + "/tests/fixtures/history"):
    if _p not in sys.path:
        sys.path.append(_p)

import os  # noqa: E402

import synthride  # noqa: E402
from c706 import compat  # noqa: E402
from c706.record import history, recorder, series  # noqa: E402

WORK = "build/mpy-graphs"
RID = "20261229-110000"


def test_columns_and_sidecar():
    compat.makedirs(WORK + "/c706/rides")
    p = WORK + "/c706/rides/" + RID + ".fit"
    n = 2400
    synthride.write(p, n)
    s = history.tail_summary(p, RID)
    size = compat.file_size(p)
    ser = series.build_all(p, RID, size, s["timer"], s["dist"])
    w = series.W
    sums = [[0] * w for _ in range(5)]
    cnts = [[0] * w for _ in range(5)]
    for t in range(n):
        hr, pwr, alt, temp, spd = synthride.sample(t)
        vals = (hr, pwr, (recorder._alt(alt) * 2 + 2) // 5 - 1000, temp * 10,
                int(spd * 1000) // 10)
        b = t * w // n
        for c in range(5):
            sums[c][b] += vals[c]
            cnts[c][b] += 1
    for c in range(5):
        col = ser.t[c]
        for i in range(w):
            want = sums[c][i] // cnts[c][i]
            assert col[i] == want, (c, i, col[i], want)
    assert series.save(WORK, RID, ser)
    back = series.load(WORK, RID, size)
    assert back is not None and back.stats == ser.stats and list(back.d[2]) == list(ser.d[2])
    b = series.Build(p, RID, size, s["timer"], s["dist"])
    steps = 0
    while b.step():
        steps += 1
    assert steps > 10 and list(b.result.t[1]) == list(ser.t[1])
    os.remove(series.path_of(WORK, RID))
    os.remove(p)
