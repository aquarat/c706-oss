# SPDX-License-Identifier: GPL-3.0-or-later
"""Capture modes (c706.diag.captures) against the simulator."""

import asyncio
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import sim  # noqa: E402

sim.setup_paths()

from sim.testing import flat_tape, run_virtual  # noqa: E402
from sim.world import Simulator  # noqa: E402


def _capture(tmp_path, kind, seconds, during=None, sim_kw=None, **opts):
    out = {}

    async def body(clock):
        s = Simulator(flat_tape(900), clock, workdir=str(tmp_path), app="demo", **(sim_kw or {}))
        s.nrf.start()
        s.gnss.start()
        import c706.diag as D
        task = asyncio.ensure_future(during(s)) if during else None
        lines = []
        out["res"] = await D.acapture(s.hal, kind, seconds, log=lines.append, **opts)
        out["lines"] = lines
        if task is not None:
            task.cancel()
        await s.shutdown()
    run_virtual(body)
    path = out["res"]["path"]
    if path:
        with open(path) as fh:
            out["text"] = fh.read()
    return out


def test_nrf_capture_raw_both_ways_and_decodes(tmp_path):
    async def keys(s):
        await asyncio.sleep(3)
        await s.nrf.click(3, 0.1)

    out = _capture(tmp_path, "nrf", 6, during=keys)
    res = out["res"]
    assert res["error"] is None and res["dropped"] == 0
    assert res["path"].startswith(os.path.join(str(tmp_path), "sd", "c706", "diag", "cap", "nrf-"))
    rx = [ln for ln in out["text"].splitlines() if " < " in ln]
    tx = [ln for ln in out["text"].splitlines() if " > " in ln]
    assert rx and tx
    # the host decoder finds the key frame and the power-on command
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import bringup
    frames = bringup.decode_nrf_text(out["text"])
    assert any(f["dir"] == "<" and f["cmd"] == 0x10 and f["payload"][:5] == "49 03" for f in frames)
    assert any(f["dir"] == ">" and f["payload"].startswith("E2 02 00 00 00 01") for f in frames)


def test_capture_cap_stops_early(tmp_path):
    out = _capture(tmp_path, "nrf", 30, cap=2000)
    res = out["res"]
    assert res["bytes"] <= 2100 and res["dropped"] > 0
    assert "cap of 2000 bytes reached" in out["text"]


def test_gnss_capture_lines(tmp_path):
    out = _capture(tmp_path, "gnss", 15)
    nmea = [ln for ln in out["text"].splitlines() if "$G" in ln]
    assert len(nmea) > 20
    assert any("RMC" in ln for ln in nmea)
    assert "# baud 115200" in out["text"]


def test_ant_capture_axs_buttons_and_quarq_zero(tmp_path):
    async def owner(s):
        await asyncio.sleep(30)
        for kind in ("single", "long", "double"):
            s.remote_press(1, kind)
            await asyncio.sleep(2)

    out = _capture(tmp_path, "ant", 45, during=owner, sim_kw={"quarq": True}, scan_s=8)
    text = out["text"]
    assert out["res"]["error"] is None
    assert "# open 34 device" in text and "# open 11 device" in text
    pages34 = [ln for ln in text.splitlines() if " P 34 " in ln]
    assert any(ln.split(" P 34 ")[1].startswith("02") for ln in pages34)     # AXS event page
    assert " E 34 button (1, 'single')" in text
    assert "# zero request sent" in text
    assert any(" > c0B 01 AA" in ln for ln in text.splitlines())             # page to the meter
    assert any(" P 11 01 AC" in ln for ln in text.splitlines())               # its answer
    assert " E 11 calibration" in text
    assert " S 17 22" in text                                                 # channel status


def test_ble_capture_adverts_and_gatt_dump(tmp_path):
    out = _capture(tmp_path, "ble", 4, targets=("HRM-Dual", "c7:06:b1:e0:00:02", "nothing"))
    docs = [json.loads(ln) for ln in out["text"].splitlines() if ln.startswith("{")]
    adverts = [d for d in docs if "adv" in d]
    assert len(set(d["addr"] for d in adverts)) == 3
    gatt = [d for d in docs if "gatt" in d]
    hr = [d for d in gatt if d["gatt"] == "HRM-Dual"][0]
    uu = [s["uuid"] for s in hr["services"]]
    assert any("180d" in u.lower() for u in uu)
    chars = [c for s in hr["services"] for c in s["chars"]]
    assert any(c.get("text") for c in chars)                                  # device information
    pm = [d for d in gatt if d["gatt"] == "c7:06:b1:e0:00:02"][0]
    assert any("1818" in s["uuid"].lower() for s in pm["services"])
    assert [d for d in gatt if d["gatt"] == "nothing"][0]["error"] == "not seen"


def test_capture_without_storage_prints(tmp_path):
    out = {}

    async def body(clock):
        s = Simulator(flat_tape(60), clock, workdir=str(tmp_path), app="demo")
        s.nrf.start()
        s.hal.storage_root = None
        import c706.diag as D
        lines = []
        out["res"] = await D.acapture(s.hal, "nrf", 2, log=lines.append)
        out["lines"] = lines
        await s.shutdown()
    run_virtual(body)
    assert out["res"]["path"] is None
    assert any(ln.startswith("C706DIAG-CAP nrf ") and " < A5" in ln for ln in out["lines"])
