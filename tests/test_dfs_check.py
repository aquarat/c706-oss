# SPDX-License-Identifier: GPL-3.0-or-later
"""tools/dfs_check.py: the device bench code (run here on CPython, with the
host gfx core when it is built) and the power-log A/B analysis
(review 261229-soc-usage-review, "Measurement plan")."""

import io
import os
import sys

import test_ui_helpers as H

sys.path.insert(0, os.path.join(H.ROOT, "tools"))
import dfs_check as D  # noqa: E402
import power_summary  # noqa: E402

COLS = ("utc,up_s,mv,pct,ext,bl,bl_state,cpu,ride,fix,gnss_mode,ble_links,ble_scan,"
        "ant_open,frames,flushes,f0,f0_age_s,usb,charge,supply,mv_trend,low")


def _log(tmp_path, blocks, ma=None, mv_per_pct=7.0):
    """A power log: blocks of (cpu, hours, pct_per_h), one line a minute,
    the percent as the gauge reports it (whole numbers)."""
    lines = [COLS]
    t = 0
    exact = 95.0
    for cpu, hours, rate in blocks:
        for _ in range(int(hours * 60)):
            pct = int(exact)
            mv = int(3600 + exact * mv_per_pct)
            lines.append("%d,%d,%d,%d,0,150,dim,%s,stopped,3d,normal,1,0,1,600,30,1,5,0,"
                         "no_charge,,0," % (t, t, mv, pct, cpu))
            t += 60
            exact -= rate / 60.0
    p = tmp_path / "power.csv"
    p.write_text("\n".join(lines) + "\n")
    return str(p)


def test_ab_finds_the_difference(tmp_path):
    # 6 %/h with power saving on, 6.6 %/h off: 0.6 %/h = 9 mA at 1500 mAh
    path = _log(tmp_path, [("240/80", 2, 6.0), ("240/240", 2, 6.6), ("240/80", 2, 6.0),
                           ("240/240", 2, 6.6), ("240/80", 2, 6.0)])
    s = D.ab(power_summary.read_rows([path]), caps=(1500,))
    assert s["pairs"] == 2
    assert len(s["blocks"]) == 5
    assert abs(s["diff_pct_per_h"] - 0.6) < 0.25
    assert abs(s["diff_ma"][1500] - 9.0) < 4.0
    assert abs(s["diff_mv_per_h"] - 0.6 * 7.0) < 2.0
    out = io.StringIO()
    D.print_ab(s, out)
    assert "off minus on" in out.getvalue()


def test_ab_without_pairs_and_short_blocks(tmp_path):
    path = _log(tmp_path, [("240/80", 0.8, 6.0)])
    s = D.ab(power_summary.read_rows([path]))
    assert s["pairs"] == 0
    assert "diff_pct_per_h" not in s
    assert any("under 1 h" in w for w in s["warnings"])
    out = io.StringIO()
    D.print_ab(s, out)
    assert "no pairs" in out.getvalue()


def test_ab_skips_external_power(tmp_path):
    path = _log(tmp_path, [("240/80", 2, 6.0), ("240/240", 2, 6.6), ("240/80", 2, 6.0)])
    text = open(path).read().splitlines()
    # mark the middle of the 240/240 block as on a confirmed supply
    for i in range(150, 200):
        f = text[i].split(",")
        f[4] = "1"
        text[i] = ",".join(f)
    open(path, "w").write("\n".join(text) + "\n")
    s = D.ab(power_summary.read_rows([path]), min_hours=0.2)
    assert [b["cpu"] for b in s["blocks"]] == ["240/80", "240/240", "240/240", "240/80"]


def test_device_code_runs_and_reports(capsys):
    ns = {}
    exec(compile(D.device_code([(240, 240), (240, 80)]), "dfs_bench", "exec"), ns)
    out = capsys.readouterr().out
    res = D.parse_bench(out)
    assert [(c["max"], c["min"]) for c in res["configs"]] == [(240, 240), (240, 80)]
    for c in res["configs"]:
        assert c["loop_us"] > 0
        assert len(c["wake_loop_us"]) == 2
        if H.HAVE_GFX:
            assert c["fill_us"] > 0 and c["blit_us"] > 0 and c["polyline_us"] > 0
    table = D.bench_table(res)
    assert "loop_us" in table and "240/80" in table


def test_parse_bench_needs_the_marker():
    try:
        D.parse_bench("nothing here\n")
    except ValueError:
        return
    raise AssertionError("no error without the marker")
