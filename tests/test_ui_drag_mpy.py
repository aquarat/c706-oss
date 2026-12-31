# SPDX-License-Identifier: GPL-3.0-or-later
"""Drag frames under the MicroPython unix port (decision 261228-235951-45).

Runs tools/drag_bench.py with the real built-in gfx and c7map modules: a list
menu drag frame (rows cached in the ring) and a map pan frame must allocate
nothing on the MicroPython heap, and both must be far cheaper than what they
replace (redrawing the rows, rastering the map). Skipped until
tools/mpunix.sh has built build/mpunix/micropython.
"""

import json
import os
import subprocess

import pytest

import test_ui_helpers as H

ROOT = H.ROOT
MPY = os.environ.get("C706_MPUNIX", os.path.join(ROOT, "build", "mpunix", "micropython"))
BENCH = os.path.join(ROOT, "tools", "drag_bench.py")
PACK = os.path.join(H.HERE, "data", "maps", "oakham.c7m")


@pytest.mark.skipif(not os.path.exists(MPY), reason="build/mpunix/micropython not built")
@pytest.mark.skipif(not os.path.exists(PACK), reason="tests/data/maps/oakham.c7m missing")
def test_drag_frames_allocate_nothing():
    r = subprocess.run([MPY, "-c", "import gfx, c7map"], capture_output=True, text=True,
                       timeout=30)
    if r.returncode != 0:
        pytest.skip("build/mpunix/micropython was built without gfx / c7map")
    r = subprocess.run([MPY, "-X", "heapsize=16M", BENCH, PACK], capture_output=True,
                       text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    res = None
    for line in r.stdout.splitlines():
        if line.startswith("RESULT "):
            res = json.loads(line[7:])
    assert res is not None, r.stdout + r.stderr
    print(r.stdout)
    assert res["impl"] == "micropython"
    # [median us, max bytes between polls, px flushed per frame]
    assert res["menu_drag"][1] == 0, res
    assert res["map_pan"][1] == 0, res
    assert res["menu_drag"][0] * 2 < res["menu_drag_uncached"][0], res
    assert res["map_pan"][0] * 3 < res["map_raster"][0], res
    # only the rows window and the map are flushed
    assert res["menu_drag"][2] == 320 * (480 - 32 - 50)
    assert res["map_pan"][2] < 320 * 448
    # the page hint (decision 139): a pan within 2 s of a page change ends it,
    # so those pan frames are the same frames
    assert res["map_pan_after_change"][1] == 0, res
    assert res["map_pan_after_change"][2] == res["map_pan"][2], res
    # showing it flushes nothing beyond the page change's full redraw; when it
    # goes, only cells are flushed, never the screen
    assert res["page_change_hint"][2] == res["page_change_bare"][2] == 320 * 480, res
    assert res["poll_frame"][2] <= res["hint_goes"][2] < 320 * 448, res
