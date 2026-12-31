# SPDX-License-Identifier: GPL-3.0-or-later
"""The self-test (c706.diag) against the simulator's emulated nRF, GNSS,
panel, touch, BLE radio and ANT+ sensors, on virtual time."""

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


class AutoYes:
    """answers= for the prompter: every question answered `a`."""

    def __init__(self, a="yes", special=None):
        self.a = a
        self.special = special or {}

    def __contains__(self, k):
        return True

    def __getitem__(self, k):
        return self.special.get(k, self.a)


def _world(clock, tmp_path, **kw):
    s = Simulator(flat_tape(900), clock, workdir=str(tmp_path), app="demo", **kw)
    s.nrf.start()
    s.gnss.start()
    return s


async def _owner(s, lines):
    """Plays the owner: touches the targets and presses the keys when asked."""
    from c706.diag import steps
    done = set()
    while True:
        text = "\n".join(lines)
        if "touch start" in text and "touch" not in done:
            done.add("touch")
            await asyncio.sleep(0.5)
            for (x, y) in steps.TARGETS:
                s.touch.press(x, y)
                await asyncio.sleep(0.2)
                s.touch.release()
                await asyncio.sleep(0.1)
        if "keys start" in text and "keys" not in done:
            done.add("keys")
            await asyncio.sleep(0.5)
            for i in range(5):
                await s.nrf.click(i, 0.1)
                await asyncio.sleep(0.1)
            await s.nrf.click(2, 2.0)     # "hold any key for 2 s": first hold ~1.26 s, then repeats
        await asyncio.sleep(0.1)


def _selftest(tmp_path, owner=True, answers=None, sim_kw=None, **opts):
    out = {}

    async def body(clock):
        s = _world(clock, tmp_path, **(sim_kw or {}))
        lines = []
        task = asyncio.ensure_future(_owner(s, lines)) if owner else None
        import c706.diag as D
        rep = await D.selftest(s.hal, log=lines.append,
                               answers=AutoYes() if answers is None else answers,
                               host_utc=int(clock.utc()), gnss_fix_s=60, ant_scan_s=10,
                               ant_open_s=6, ble_scan_s=4, emmc_test_mb=1, **opts)
        if task is not None:
            task.cancel()
        out["report"] = rep
        out["lines"] = lines
        out["sim"] = s
        await s.shutdown()
    run_virtual(body)
    return out


def _steps(rep):
    return dict((st["name"], st) for st in rep["steps"])


def test_full_selftest_in_the_simulator(tmp_path):
    out = _selftest(tmp_path)
    rep = out["report"]
    st = _steps(rep)
    want_pass = ("system", "storage", "nrf", "panel", "lcd", "backlight", "touch", "keys",
                 "gnss", "ant", "ble", "charging")
    for name in want_pass:
        assert st[name]["status"] == "pass", (name, st[name])
    assert st["audio"]["status"] == "skip"
    f = rep["facts"]
    assert f["nrf_fw"] == "1.156" and f["nrf_power_on_reason"] == 6     # emulator: N74 1.156, state 5
    assert f["nrf_bad_crc"] == 0 and f["nrf_frames"] > 50
    assert 900 <= f["battery_period_ms"] <= 1100                         # one report a second
    assert abs(f["rtc_offset_s"]) <= 2
    assert f["sensor_stream"] is True and 0.9 < f["accel_norm_g"] < 1.1
    assert f["gnss_baud"] == 115200 and f["gnss_fix_ms"] is not None
    assert any(t.endswith("RMC") for t in f["gnss_types"])
    assert f["ant_scan_ok"] is True and f["ant_found"]["heart rate"] == 1
    assert sum(f["ant_pages"].values()) > 0
    assert f["ble_devices"] >= 3
    assert f["keys_clicked"] == ["A", "B", "C", "D", "E"] and 200 <= f["key_repeat_ms"] <= 300
    assert f["touch_ok"] is True
    assert f["lcd_colours_ok"] and f["lcd_grid_ok"] and f["lcd_text_ok"] and f["backlight_ok"]
    assert f["emmc_mounted"] is True and f["emmc_write_kBps"] > 0
    # the report is on the "eMMC" and printed
    root = os.path.join(str(tmp_path), "sd", "c706", "diag")
    with open(os.path.join(root, "last-selftest.json")) as fh:
        saved = json.load(fh)
    assert saved["facts"] == rep["facts"]
    assert any(ln.startswith("C706DIAG-REPORT {") for ln in out["lines"])
    with open(os.path.join(root, "progress.json")) as fh:
        assert json.load(fh)["done"] is True
    # the panel shows the summary at the end
    assert out["sim"].panel.flushes > 10


def test_owner_answers_no_and_no_answer(tmp_path):
    out = _selftest(tmp_path, owner=False, steps=("nrf", "panel", "lcd", "keys"),
                    answers=AutoYes("yes", {"lcd_grid": "no", "lcd_colours": "timeout"}),
                    keys_s=2)
    st = _steps(out["report"])
    assert st["lcd"]["status"] == "fail"
    assert any("grid" in n for n in st["lcd"]["notes"])
    assert out["report"]["facts"]["lcd_grid_ok"] is False
    assert "lcd_colours_ok" not in out["report"]["facts"]
    assert st["keys"]["status"] == "fail"          # interactive, nobody pressed


def test_non_interactive_leaves_visual_checks_unconfirmed(tmp_path):
    out = _selftest(tmp_path, owner=False, answers={}, interactive=False,
                    steps=("nrf", "panel", "lcd", "backlight"))
    st = _steps(out["report"])
    assert st["nrf"]["status"] == "pass" and st["panel"]["status"] == "pass"
    assert st["lcd"]["status"] == "unconfirmed" and st["backlight"]["status"] == "unconfirmed"


def test_a_hanging_step_times_out_and_the_rest_runs(tmp_path, monkeypatch):
    from c706.diag import steps

    async def hang(ctx, r):
        r.data["got_here"] = True
        await asyncio.sleep(3600)

    table = list(steps.STEPS)
    i = [n for n, *_ in table].index("storage")
    table[i] = ("storage", hang, 5, False)
    monkeypatch.setattr(steps, "STEPS", tuple(table))
    out = _selftest(tmp_path, owner=False, steps=("system", "storage", "nrf"))
    st = _steps(out["report"])
    assert st["storage"]["status"] == "timeout" and st["storage"]["data"]["got_here"]
    assert st["system"]["status"] == "pass" and st["nrf"]["status"] == "pass"


def test_a_step_that_hung_last_run_is_skipped_next_time(tmp_path):
    root = os.path.join(str(tmp_path), "sd", "c706", "diag")
    os.makedirs(root)
    with open(os.path.join(root, "progress.json"), "w") as fh:
        json.dump({"step": "storage", "done": False}, fh)
    out = _selftest(tmp_path, owner=False, steps=("system", "storage"))
    st = _steps(out["report"])
    assert out["report"]["hung_last_run"] == "storage"
    assert st["storage"]["status"] == "skip" and st["system"]["status"] == "pass"


def test_dead_nrf_and_gnss(tmp_path):
    """Nothing answers on the UARTs: those steps fail, the rest still runs."""
    out = {}

    async def body(clock):
        s = Simulator(flat_tape(300), clock, workdir=str(tmp_path), app="demo")
        # emulators not started and the wires disabled: a dead link
        s.nrf.esp_off()
        s.gnss_wire.enabled = False
        import c706.diag as D
        out["rep"] = await D.selftest(s.hal, log=lambda m: None, answers=AutoYes(),
                                      steps=("system", "nrf", "keys", "gnss", "ant", "ble"),
                                      gnss_first_s=8, gnss_fix_s=0, ble_scan_s=2,
                                      timeouts={"ant": 3})
        await s.shutdown()
    run_virtual(body)
    st = _steps(out["rep"])
    assert st["nrf"]["status"] == "fail" and out["rep"]["facts"]["nrf_alive"] is False
    assert st["gnss"]["status"] == "fail" and st["keys"]["status"] == "fail"
    assert st["ant"]["status"] == "fail"
    assert st["system"]["status"] == "pass" and st["ble"]["status"] == "pass"
