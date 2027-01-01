# SPDX-License-Identifier: GPL-3.0-or-later
"""The sky table and the GNSS view under the MicroPython unix port (32-bit
floats, the real gfx binding) and CPython: the same NMEA from the emulator
gives the same table, texts and pixels, and the MicroPython heap use per
epoch and per unchanged poll is measured. Skipped until tools/mpunix.sh has
built build/mpunix/micropython."""

import json
import os
import subprocess
import sys

import pytest

import test_gnss_helpers as H

ROOT = H.ROOT
SRC = os.path.join(ROOT, "src")
HOSTMODS = os.path.join(ROOT, "sim", "hostmods")
MPY = os.environ.get("C706_MPUNIX", os.path.join(ROOT, "build", "mpunix", "micropython"))

SCRIPT = r'''
import sys
sys.path.insert(0, sys.argv[1])
if sys.argv[3] != "-":
    sys.path.insert(0, sys.argv[3])
import json
import gc
from c706.compat import ManualClock
from c706.telemetry.store import Telemetry
from c706.devices import gnss as G

MPY = sys.implementation.name == "micropython"
epochs = []
cur = []
for ln in open(sys.argv[2]):
    ln = ln.strip()
    if not ln:
        epochs.append(cur)
        cur = []
    else:
        cur.append(ln.encode() + b"\r\n")

clock = ManualClock(1767261600, 1000)
tel = Telemetry(clock)
g = G.Gnss(None, tel, clock=clock)
res = {}
alloc = []
for k in range(len(epochs)):
    clock.advance(1000)
    lines = epochs[k]
    if MPY and k >= len(epochs) - 5:
        gc.collect()
        gc.disable()
        a0 = gc.mem_alloc()
    for ln in lines:
        g.feed(ln)
    if MPY and k >= len(epochs) - 5:
        alloc.append(gc.mem_alloc() - a0)
        gc.enable()
s = g.snapshot()
res["sats"] = [[d["letter"], d["prn"], d["el"], d["az"], d["snr"], d["used"]] for d in s["sats"]]
for key in ("fix", "fix_label", "sats_used", "sats_view", "sats_tracked", "multiband", "cycle",
            "acc_method"):
    res[key] = s[key]
for key in ("hdop", "pdop", "vdop", "acc_m", "ttff_s"):
    res[key] = s[key]
res["alloc_epoch"] = max(alloc) if alloc else 0
res["epoch_lines"] = len(epochs[-1])

try:
    import gfx
except ImportError:
    gfx = None
if gfx is not None:
    from c706.ui import theme, layouts, gnss_view
    from c706.ui.text import Fonts

    class P:
        units = "metric"

    class App:
        pass
    app = App()
    app.fonts = Fonts()
    app.clock = clock
    app.tel = tel
    app.profile = P()
    app.gnss = g
    surf = gfx.Surface(320, 480)
    crc = []
    texts = []
    pal = 0
    for th in ("day", "night"):
        app.theme = theme.get(th)
        for name in ("1", "2", "6", "10"):
            r = layouts.cells(name)[0]
            surf.fill(0)
            v = gnss_view.GnssView(app, {"src": "gnss_sky"}, r)
            v.poll()
            v.draw(surf)
            b = surf.buffer()
            h = 0
            for i in range(0, len(b), 7):
                h = (h * 31 + b[i]) & 0xFFFFFF
            crc.append(h)
            texts.append(list(v._texts(g)))
        # the GNSS page (c706.ui.pages.gnss)
        from c706.ui.pages import gnss as gnss_page
        surf.fill(0)
        pv = gnss_page.GnssPageView(app, {"type": "gnss"}, layouts.CONTENT_Y, layouts.CONTENT_H)
        pv.poll()
        pv.draw(surf)
        b = surf.buffer()
        h = 0
        for i in range(0, len(b), 7):
            h = (h * 31 + b[i]) & 0xFFFFFF
        crc.append(h)
        texts.append([list(t) for t in pv.head_texts(g)] + [list(pv.acc_texts(g))])
    res["pixels"] = crc
    res["texts"] = texts
    if MPY:
        gc.collect()
        gc.disable()
        a0 = gc.mem_alloc()
        for i in range(50):
            clock.advance(10)
            v.poll()
        res["alloc_poll50"] = gc.mem_alloc() - a0
        gc.enable()
        gc.collect()
        gc.disable()
        a0 = gc.mem_alloc()
        v.dirty = True
        v.poll()
        v.draw(surf)
        res["alloc_draw_text"] = gc.mem_alloc() - a0
        app.theme = theme.get("day")
        v = gnss_view.GnssView(app, {"src": "gnss_sky"}, layouts.cells("1")[0])
        v.poll()
        v.draw(surf)
        gc.collect()
        a0 = gc.mem_alloc()
        v.dirty = True
        v.poll()
        v.draw(surf)
        res["alloc_draw_full"] = gc.mem_alloc() - a0
        gc.enable()
        gc.collect()
        gc.disable()
        a0 = gc.mem_alloc()
        for i in range(50):
            clock.advance(10)
            pv.poll()
        res["alloc_page_poll50"] = gc.mem_alloc() - a0
        gc.enable()
        pv.invalidate()
        pv.poll()
        pv.draw(surf)                   # the theme changed: its shades are made once
        gc.collect()
        a0 = gc.mem_alloc()
        pv.invalidate()
        pv.poll()
        pv.draw(surf)
        res["alloc_page_draw"] = gc.mem_alloc() - a0
        gc.collect()
        a0 = gc.mem_alloc()
        clock.advance(1000)
        pv.poll()
        pv.draw(surf)                   # a new second: the header only
        res["alloc_page_head"] = gc.mem_alloc() - a0
print(json.dumps(res))
'''


def nmea_file(tmp):
    rig = H.Rig(fix_delay_s=24.0)
    path = os.path.join(tmp, "epochs.txt")
    with open(path, "w") as f:
        for _ in range(40):
            rig.step(1)
            for ln in rig.lines:
                f.write(ln.strip() + "\n")
            f.write("\n")
    assert rig.dev.fix_type == 3
    return path


def run(cmd, tmp, data, hostmods):
    script = os.path.join(tmp, "s.py")
    with open(script, "w") as f:
        f.write(SCRIPT)
    out = subprocess.run(cmd + [script, SRC, data, hostmods], capture_output=True, text=True,
                         timeout=120)
    assert out.returncode == 0, out.stderr + out.stdout
    return json.loads(out.stdout.strip().splitlines()[-1])


@pytest.mark.skipif(not os.path.exists(MPY), reason="MicroPython unix port not built")
def test_same_table_texts_and_pixels_on_micropython(tmp_path):
    data = nmea_file(str(tmp_path))
    a = run([MPY, "-X", "heapsize=8m"], str(tmp_path), data, "-")
    b = run([sys.executable], str(tmp_path), data, HOSTMODS)
    for k in ("sats", "fix", "fix_label", "sats_used", "sats_view", "sats_tracked", "multiband",
              "cycle", "acc_method"):
        assert a[k] == b[k], k
    for k in ("hdop", "pdop", "vdop", "acc_m", "ttff_s"):
        assert abs(a[k] - b[k]) <= 1e-4 * max(1.0, abs(b[k])), (k, a[k], b[k])
    assert b["fix_label"] == "3D" and b["multiband"] and len(b["sats"]) > 25
    if "pixels" in a and "pixels" in b:
        assert a["texts"] == b["texts"]
        assert a["pixels"] == b["pixels"]
        # no heap use by polls of an unchanged view or page
        assert a["alloc_poll50"] == 0, a["alloc_poll50"]
        assert a["alloc_page_poll50"] == 0, a["alloc_page_poll50"]
    # parsing one epoch of ~25 sentences allocates only the numbers it reads
    assert a["alloc_epoch"] < 4000, a["alloc_epoch"]
    print("MicroPython heap: epoch %d B (%d sentences), 50 polls %s B, text draw %s B, full draw %s B,"
          " page draw %s B, page header %s B"
          % (a["alloc_epoch"], a["epoch_lines"], a.get("alloc_poll50"),
             a.get("alloc_draw_text"), a.get("alloc_draw_full"), a.get("alloc_page_draw"),
             a.get("alloc_page_head")))
