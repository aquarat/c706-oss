# SPDX-License-Identifier: GPL-3.0-or-later
"""Stress the asynchronous MapView (core-0 raster worker, decision
261230-003452-106) with random pans, turns, zooms and cancels, and check
every finished canvas against a synchronous core-1 render of the same view.

On the device, from a fresh boot with the app not running:

    python tools/repl_run.py /dev/cu.usbmodem1101 tools/map_race_stress.py --idle 120 \\
        --prefix "ROUNDS = 40"

Under the unix port or CPython (c7map.ASYNC 0: post() runs inline) only the
code paths run:

    build/mpunix/micropython -X heapsize=16M tools/map_race_stress.py PACK

The view (VIEW below: east London, heading up, zoom 13, night theme, labels
on) moves the way the map page moves it: a render per UI pass, the job
polled every pass with an 8 ms sleep, renders at other pan offsets after a
random number of passes (small moves keep the job, large ones cancel it),
zoom and heading changes, pan snapshots (begin_pan / pan_frame), collections
and temporary surfaces (their finalisers run on the device). At each
checkpoint the job is let finish and the canvas is compared with the
synchronous render of the job's own geometry: the 16 px cells that are all
background on the worker's canvas but mostly map on the synchronous one are
counted ("holes"). The worker's batch results below 0 are counted too, with
whether cancel() asked for them.

Lines: "R {json}" per checkpoint with holes and every 10 rounds, one
summary line, then DONE.
"""

import gc
import sys

try:
    from time import sleep_ms, ticks_ms, ticks_diff
except ImportError:
    import time as _t

    def sleep_ms(ms):
        _t.sleep(ms / 1000)

    def ticks_ms():
        return int(_t.monotonic() * 1000)

    def ticks_diff(a, b):
        return a - b

MPY = sys.implementation.name == "micropython"
if not MPY:
    import os
    _root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, _root + "/sim/hostmods")
    sys.path.insert(0, _root + "/src")

import json  # noqa: E402

import c7map  # noqa: E402
import gfx  # noqa: E402
from c706.maps import proj, style  # noqa: E402
from c706.maps.pack import Pack  # noqa: E402
from c706.maps.view import MapView  # noqa: E402

try:
    ROUNDS  # noqa: B018 - set by --prefix
except NameError:
    ROUNDS = 30
try:
    SEED  # noqa: B018
except NameError:
    SEED = 1
VIEW = (51.5435, -0.0235, 13, 273.0)    # Hackney Wick
W = 320
H = 351
M = 48
THEME = "night"
CELL = 16


class _Rng:
    """xorshift32: the same sequence on MicroPython and CPython."""

    def __init__(self, seed):
        self.s = (seed * 2654435761) & 0xFFFFFFFF or 1

    def next(self):
        s = self.s
        s ^= (s << 13) & 0xFFFFFFFF
        s ^= s >> 17
        s ^= (s << 5) & 0xFFFFFFFF
        self.s = s
        return s

    def below(self, n):
        return self.next() % n

    def uniform(self, a, b):
        return a + (b - a) * (self.next() / 4294967296.0)


class Probe:
    """c7map with the worker's batch results counted (cancel() noted)."""

    def __init__(self, real):
        self.real = real
        self.asked = False        # cancel() since the last post
        self.neg = 0              # results < 0 not asked for
        self.neg_asked = 0
        self.posts = 0
        self.job_negs = 0         # of the current MapView job

    def __getattr__(self, n):
        return getattr(self.real, n)

    def post(self, *a):
        self.asked = False
        self.posts += 1
        return self.real.post(*a)

    def cancel(self):
        self.asked = True
        return self.real.cancel()

    def result(self):
        rc = self.real.result()
        if rc is not None and rc < 0:
            if self.asked:
                self.neg_asked += 1
            else:
                self.neg += 1
                self.job_negs += 1
                out({"case": "neg", "rc": rc, "info": list(self.real.job_info())})
        return rc


def out(d):
    print("R " + json.dumps(d))


def holes(a, b, bg):
    """16 px cells all background in a but with at least half their rows
    showing map in b."""
    w = a.width
    h = a.height
    ma = memoryview(a.buffer())
    mb = memoryview(b.buffer())
    row = bytes((bg & 255, bg >> 8)) * CELL
    n = 0
    for cy in range(0, h - CELL + 1, CELL):
        for cx in range(0, w - CELL + 1, CELL):
            o = 2 * (cy * w + cx)
            allbg = True
            for r in range(CELL):
                p = o + 2 * w * r
                if ma[p:p + 2 * CELL] != row:
                    allbg = False
                    break
            if not allbg:
                continue
            k = 0
            for r in range(CELL):
                p = o + 2 * w * r
                if mb[p:p + 2 * CELL] != row:
                    k += 1
            if k >= CELL // 2:
                n += 1
    return n


def main(paths):
    rng = _Rng(SEED)
    packs = [Pack(p) for p in paths]
    probe = Probe(c7map)
    av = MapView(packs, gfx, probe, canvas_margin=M)
    sv = MapView(packs, gfx, c7map, canvas_margin=M, async_raster=False)
    av.reserve = sv.reserve = ((252, 8, 60, 60), (252, 84, 60, 60), (8, 8, 60, 60),
                               (243, 284, 60, 60), (0, 307, 120, 44))
    bg = style.colour(THEME, "background")
    surf = gfx.Surface(W, H)
    oracle = gfx.Surface(W + 2 * M, H + 2 * M)
    rec = {}
    orig_end = av._job_end

    def job_end(j):
        rec["geo"] = j.geo
        rec["negs"] = probe.job_negs
        probe.job_negs = 0
        return orig_end(j)
    av._job_end = job_end
    out({"case": "start", "async": getattr(c7map, "ASYNC", 0), "rounds": ROUNDS,
         "free": gc.mem_free() if MPY else 0})
    lat, lon, zoom, head = VIEW
    k = proj.scale(zoom)
    pan = [0, 0]
    total_holes = 0
    bad = 0
    checks = 0
    t0 = ticks_ms()

    def frame():
        av.render(surf, 0, 0, W, H, lat, lon, zoom, heading=head, theme=THEME, pan_x=pan[0],
                  pan_y=pan[1], labels=8)

    def passes(n):
        for _ in range(n):
            if av.poll():
                frame()
            surf.fill_rect(0, 360 - H, 40, 1, 0)
            sleep_ms(8)

    for rnd in range(ROUNDS):
        if rnd and rnd % 10 == 0:
            out({"case": "progress", "round": rnd, "bad": bad, "neg_unasked": probe.neg})
        for step in range(6 + rng.below(10)):
            a = rng.below(10)
            k = proj.scale(zoom)
            if a < 4:
                # a drag released: within the margin or beyond it
                d = 20 if rng.below(2) else 160
                pan[0] += int(rng.uniform(-d, d) / k)
                pan[1] += int(rng.uniform(-d, d) / k)
            elif a == 4:
                zoom = 13 + rng.below(3)
            elif a == 5:
                head = (273.0 + 3 * rng.below(3)) % 360
            elif a == 6:
                pan = [0, 0]
            elif a == 7:
                if av.begin_pan():
                    for i in range(4):
                        av.pan_frame(surf, i * 7, i * 5)
                        passes(1)
            elif a == 8:
                gc.collect()
            else:
                t = gfx.Surface(40 + rng.below(40), 20)     # as text.ink_box
                t.fill(0)
                if hasattr(t, "deinit") and rng.below(2):
                    t.deinit()
                t = None
            frame()
            passes(rng.below(25))
        # checkpoint: let the job finish and show the canvas
        for _ in range(400):
            if not av.pending:
                break
            passes(1)
        frame()
        if av.pending or not av.reused:
            out({"case": "not_done", "round": rnd, "pending": av.pending})
            bad += 1
            continue
        if "geo" not in rec or av._ckey is None:
            continue
        g = rec["geo"]
        oracle.clear_clip()
        oracle.fill(bg)
        sv._tiles_and_labels(oracle, 0, 0, g[0], g[1], g[2], g[3], g[4], g[5], g[6], g[7], g[8],
                             g[9], g[10], None, g[11], g[12])
        oracle.clear_clip()
        hn = holes(av._canvas, oracle, bg)
        checks += 1
        if hn:
            bad += 1
            total_holes += hn
            out({"case": "holes", "round": rnd, "cells": hn, "zoom": g[6], "negs": rec["negs"],
                 "tiles": av.tiles_drawn, "labels": av.labels_placed})
    out({"case": "end", "checks": checks, "bad": bad, "holes": total_holes,
         "neg_unasked": probe.neg, "neg_cancelled": probe.neg_asked, "posts": probe.posts,
         "s": ticks_diff(ticks_ms(), t0) // 1000})
    av.close()
    surf.deinit()
    oracle.deinit()
    print("DONE")


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1]:
        main(sys.argv[1:])
    else:
        try:
            from c706.hal.device import mount_storage
            mount_storage()
        except Exception as e:  # noqa: BLE001 - a bench
            print("mount", e)
        import os
        d = "/sd/c706/maps"
        main([d + "/" + n for n in sorted(os.listdir(d)) if n.endswith(".c7m")])
