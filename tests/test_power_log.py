# SPDX-License-Identifier: GPL-3.0-or-later
"""The on-device power log (battery review M6), tools/power_summary.py, and
the c706sys C module wiring (H2, diag hook 5)."""

import csv
import io
import os
import re
import sys

import pytest

import test_ui_helpers as H
from c706 import power as PW

ROOT = H.ROOT
sys.path.insert(0, os.path.join(ROOT, "tools"))
import power_summary  # noqa: E402

needs_gfx = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built")


@needs_gfx
def test_log_line_every_minute(tmp_path):
    app = H.make_app(tmp_path, settings={"backlight_timeout": 90})
    app.power.enabled = True
    H.settle(app)
    path = os.path.join(str(tmp_path), PW.LOG_FILE)
    for k in range(int(185 * 4)):
        app.clock.advance(250)
        app.tel.put("battery", 80)
        app.tel.put("battery_mv", 3950)
        app.tel.put("fix", 3)
        app.frame()
    with open(path) as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 3 and app.power.log_lines == 3
    r = rows[0]
    assert r["mv"] == "3950" and r["pct"] == "80" and r["ext"] == "0" and r["ride"] == "stopped"
    assert r["f0"] == "" and r["f0_age_s"] == "" and r["charge"] == "unknown" and r["supply"] == ""
    assert r["bl_state"] == "on" and int(r["bl"]) == 60 * 1023 // 100 and r["fix"] == "3"
    assert int(r["frames"]) > 100
    assert rows[1]["bl_state"] == "dim" and int(rows[1]["up_s"]) - int(r["up_s"]) == 60
    app.settings.set("power_log", False)
    for k in range(int(65 * 4)):
        app.clock.advance(250)
        app.frame()
    assert app.power.log_lines == 3


@needs_gfx
def test_log_rotates(tmp_path, monkeypatch):
    monkeypatch.setattr(PW, "LOG_MAX", 400)
    app = H.make_app(tmp_path)
    for _ in range(8):
        assert app.power.write_log()
    root = str(tmp_path)
    assert os.path.exists(os.path.join(root, PW.LOG_OLD))
    with open(os.path.join(root, PW.LOG_FILE)) as f:
        assert f.readline() == PW.LOG_HEADER
    app.root = None
    assert app.power.write_log() is False


def _csv(rows):
    out = io.StringIO()
    out.write(PW.LOG_HEADER)
    for r in rows:
        out.write(",".join(str(x) for x in r) + "\n")
    return out.getvalue()


def test_power_summary(tmp_path):
    rows = []
    # run 1: 3 h, 90 -> 60 %, half of it dimmed; then a restart, run 2 on USB
    for k in range(181):
        pct = 90 - k // 6
        state = "on" if k < 90 else "dim"
        rows.append((1767261600 + 60 * k, 60 * k, 4000 - k, pct, 0, 613 if state == "on" else 153,
                     state, "240/80", "running", 3, "normal", 3, 0, 1, 480, 300,
                     1, 60 * k, 0, "no_charge", "", -2, ""))
    for k in range(10):
        # run 2: a charger without a USB host (fresh raw F0 0); the first minutes are not
        # confirmed yet (ext 0) but still left out of the rates (charge=charging)
        rows.append((1767300000 + 60 * k, 60 * k, 3800 + k, 59, 1 if k > 2 else 0, 613, "on",
                     "240/80", "stopped", 0, "normal", 0, 0, 0, 480, 10,
                     0, 60 * k, 0, "charging", "charger" if k > 2 else "", 10, ""))
    p = tmp_path / "power.csv"
    p.write_text(_csv(rows))
    s = power_summary.summarise([str(p)], caps=(1500,))
    assert len(s["runs"]) == 2
    assert "ext_rule" not in s["runs"][0]
    r = s["runs"][0]
    assert r["hours"] == 3.0 and r["pct"] == [90, 60] and r["pct_per_h"] == 10.0
    assert r["ma"] == {1500: 150.0} and r["mv_per_h"] == 60.0
    assert s["runs"][1]["note"] == "fewer than two samples on battery"
    st = s["by_state"]["bl_state"]
    assert st["on"]["hours"] == 1.5 and st["dim"]["hours"] == 1.5
    out = io.StringIO()
    power_summary.print_text(s, out)
    txt = out.getvalue()
    assert "150.0 mA at 1500 mAh" in txt and "2 power-on run(s)" in txt
    assert power_summary.main([str(p), "--json"]) == 0


OLD_HEADER = ("utc,up_s,mv,pct,ext,bl,bl_state,cpu,ride,fix,gnss_mode,ble_links,ble_scan,"
              "ant_open,frames,flushes,f0\n")


def test_power_summary_reads_old_logs_with_a_note(tmp_path):
    """Logs from before 2026-12-28: ext=1 came from "any non-zero F0", which the stock ESP
    reads as "No Charge" (companion spec §6); the summary says so."""
    out = io.StringIO()
    out.write(OLD_HEADER)
    for k in range(5):
        out.write(",".join(str(x) for x in (1767261600 + 60 * k, 60 * k, 3900, 80 - k, 0, 613,
                                            "on", "240/80", "stopped", 0, "normal", 0, 0, 0,
                                            480, 10, 0)) + "\n")
    p = tmp_path / "old.csv"
    p.write_text(out.getvalue())
    s = power_summary.summarise([str(p)], caps=(1500,))
    r = s["runs"][0]
    assert r["pct"] == [80, 76] and "old ext rule" in r["ext_rule"]
    txt = io.StringIO()
    power_summary.print_text(s, txt)
    assert "old ext rule" in txt.getvalue()


# ---- c706sys (firmware/cmodules/c706sys) ---------------------------------------

FW = os.path.join(ROOT, "firmware")


def _read(*p):
    with open(os.path.join(FW, *p)) as f:
        return f.read()


def test_c706sys_is_wired_into_the_firmware_only():
    top = _read("cmodules", "micropython.cmake")
    assert "c706sys/micropython.cmake" in top
    mk = _read("cmodules", "c706gfx", "host", "mpunix", "micropython.mk")
    assert "c706sys" not in mk and "c706sys" not in _read("Makefile")
    src = _read("cmodules", "c706sys", "mod_c706sys.c")
    assert "SPDX-License-Identifier: GPL-3.0-or-later" in src
    assert "#if defined(ESP_PLATFORM)" in src
    for name in ("pm_configure", "pm_get", "reset_reason", "usb_host", "RESET_NAMES"):
        assert "MP_QSTR_%s)" % name in src


def test_c706sys_reset_names_match_the_crash_log():
    from c706.diag import crashlog
    src = _read("cmodules", "c706sys", "mod_c706sys.c")
    block = src[src.index("c706sys_reset_names_obj = {"):]
    block = block[:block.index("};")]
    names = tuple(re.findall(r"MP_QSTR_(\w+)\)", block))
    assert names == crashlog.IDF_REASONS


def test_device_hal_power_members_without_c706sys():
    from c706.hal import device
    h = device.DeviceHAL.__new__(device.DeviceHAL)
    h.log = None
    assert h.usb_host() is False                # no c706sys on the host
    assert h.cpu_pm(240, 80) is False
