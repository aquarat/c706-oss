# SPDX-License-Identifier: GPL-3.0-or-later
"""GNSS emulator sky: sentences and signal ids, slow satellite motion, C/N0
against elevation, DOPs from geometry, urban canyon, tunnel, cold start and
TTFF, read back through the device parser."""

import asyncio
import math

import test_gnss_helpers as H

from c706.devices import gnss as G
from sim import gnss_emu


def bodies(lines):
    out = []
    for ln in lines:
        b = gnss_emu.parse_sentence(ln)
        assert b is not None, ln
        out.append(b)
    return out


def test_sentences_signal_ids_and_gst():
    r = H.Rig(fix_delay_s=0.0).step(3)
    bs = bodies(r.lines)
    sig = {}
    for b in bs:
        if b[2:5] == "GSV":
            sig.setdefault(b[:2], set()).add(b.rsplit(",", 1)[1])
    assert sig["GP"] == {"1", "8"} and sig["GA"] == {"7", "1"} and sig["GB"] == {"1", "5"}
    assert sig["GL"] == {"1"} and sig["GQ"] == {"1"}
    assert "GQGSV,1,1,00,1" in bs                            # QZSS is not above Oakham
    assert sum(1 for b in bs if b.startswith("GNGST,")) == 1
    gsa = [b for b in bs if b.startswith("GNGSA")]
    assert sorted(b.rsplit(",", 1)[1] for b in gsa) == ["1", "2", "3", "4", "5"]
    assert r.dev.bad_checksum == 0 and r.dev.sky.bad == 0
    tokyo = H.Rig(fix_delay_s=0.0, lat=35.68, lon=139.77).step(2)
    assert any(b.startswith("GQGSV") for b in bodies(tokyo.lines))
    assert tokyo.dev.sky.find(G.SYS_QZSS, 7) >= 0           # the QZSS GEO


def test_satellites_move_slowly():
    r = H.Rig(fix_delay_s=0.0).step(2)
    a = {(d["sys"], d["prn"]): (d["el"], d["az"]) for d in r.dev.sky.snapshot()}
    r.step(60)
    b = {(d["sys"], d["prn"]): (d["el"], d["az"]) for d in r.dev.sky.snapshot()}
    common = [k for k in a if k in b and a[k][0] is not None and b[k][0] is not None]
    assert len(common) > 25
    for k in common:
        de = abs(a[k][0] - b[k][0])
        da = abs((a[k][1] - b[k][1] + 180) % 360 - 180)
        assert de <= 2 and (da <= 3 or a[k][0] > 80), (k, a[k], b[k])
    moved = 0
    r.step(1800)
    c = {(d["sys"], d["prn"]): (d["el"], d["az"]) for d in r.dev.sky.snapshot()}
    for k in common:
        if k not in c or abs(c[k][0] - a[k][0]) > 5:
            moved += 1
    assert moved > len(common) // 2


def test_cn0_follows_elevation():
    r = H.Rig(fix_delay_s=0.0).step(5)
    hi = []
    lo = []
    for d in r.dev.sky.snapshot():
        if d["snr"][0] is None or d["el"] is None:
            continue
        (hi if d["el"] >= 50 else lo if d["el"] <= 20 else []).append(d["snr"][0])
    assert hi and lo
    assert sum(hi) / len(hi) - sum(lo) / len(lo) > 6
    assert 20 <= min(lo) and max(hi) <= 55


def test_dops_from_geometry():
    r = H.Rig(fix_delay_s=0.0).step(3)
    d = r.dev
    assert d.hdop == d.gsa_hdop and 0.3 < d.hdop < 1.5
    assert abs(d.pdop ** 2 - d.hdop ** 2 - d.vdop ** 2) < 0.05
    # fewer satellites, worse geometry
    p = gnss_emu.dops([(80, 0), (20, 0), (20, 120), (20, 240)])
    q = gnss_emu.dops([(30, 0), (35, 10), (40, 20), (45, 30)])
    assert p[1] < q[1]
    assert gnss_emu.dops([(10, 0), (20, 30)]) is None
    p3 = gnss_emu.dops([(30, 0), (30, 120), (30, 240)])
    assert p3[2] == 99.0 and p3[1] > 0


def test_urban_canyon_degrades_the_fix():
    good = H.scenario("good")
    poor = H.Rig(fix_delay_s=0.0, conditions=[(0.0, 1000.0, "urban")]).step(10)
    gs = good.dev.snapshot()
    ps = poor.dev.snapshot()
    assert ps["fix_label"] == "3D"
    assert ps["sats_used"] < gs["sats_used"] - 5
    assert ps["acc_m"] > 2.5 * gs["acc_m"]
    axis = poor.player.s["heading"] % 180
    for s in ps["sats"]:
        if s["used"] and s["el"] < 40:
            d = abs(s["az"] % 180 - axis)
            assert min(d, 180 - d) <= 26, s


def test_tunnel_loses_everything_then_hot_start():
    r = H.Rig(fix_delay_s=5.0, conditions=[(20.0, 30.0, "tunnel")]).step(19)
    assert r.dev.fix_type == G.FIX_3D
    ttff = r.dev.ttff_s
    r.step(3)                                   # in the tunnel
    s = r.dev.snapshot()
    assert s["fix"] == G.FIX_NONE and s["sats_used"] == 0 and s["sats_tracked"] == 0
    assert len(s["sats"]) > 20                  # still listed, no C/N0
    r.step(12)                                  # > 10 s in: nothing listed any more
    assert r.dev.sky.n == 0 and r.emu.last["sats_view"] == 0
    r.step(19)                                  # out at 50 s, hot start 1.5 s
    assert r.dev.fix_type == G.FIX_3D
    assert r.dev.ttff_s == ttff                 # TTFF is the first fix only


def test_scripted_cold_start_with_ttff():
    r = H.Rig(fix_delay_s=6.0, conditions=[(10.0, 0.0, "cold")]).step(9)
    assert r.dev.fix_type == G.FIX_3D
    r.step(1)                                   # the cold start happens in this epoch
    r.dev.restart_ttff()                        # what the app's restart command does
    r.step(4)
    s = r.dev.snapshot()
    assert s["fix"] == G.FIX_NONE
    tracked = [d for d in s["sats"] if d["snr"][0]]
    assert tracked and all(d["el"] is None and d["az"] is None for d in tracked)
    r.step(4)
    s = r.dev.snapshot()
    assert s["fix"] == G.FIX_3D and 5.0 <= s["ttff_s"] <= 7.0
    assert all(d["el"] is not None for d in s["sats"] if d["snr"][0])


def test_acquisition_strong_satellites_first():
    r = H.Rig(fix_delay_s=30.0).step(8)
    s = r.dev.snapshot()
    tracked = [d for d in s["sats"] if d["snr"][0]]
    untracked = [d for d in s["sats"] if not d["snr"][0]]
    assert tracked and untracked and s["fix"] == G.FIX_NONE
    assert (sum(d["el"] for d in tracked) / len(tracked)
            > sum(d["el"] for d in untracked) / len(untracked))
    assert s["ttff_s"] is None and s["acq_s"] == 7.0


def test_live_condition_and_pair_controls():
    r = H.Rig(fix_delay_s=0.0).step(2)
    r.emu.set_condition("urban")
    r.step(3)
    assert r.emu.last["condition"] == "urban"
    r.emu.set_condition("open")
    r.emu._command(gnss_emu.sentence("PAIR062,8,0").strip())     # GST off
    # GPS, Galileo, BeiDou (a set the C706's receiver takes; GPS + GLONASS +
    # Galileo is refused, decision 261231-197)
    r.emu._command(gnss_emu.sentence("PAIR066,1,0,1,1,0,0").strip())
    r.step(5)
    bs = bodies(r.lines)
    assert not any(b.startswith("GNGST") or b.startswith("GLGSV") for b in bs)
    assert r.dev.acc_method == "HDOP"
    assert r.dev.sky.n == len([d for d in r.dev.sky.snapshot() if d["sys"] != "GLONASS"])


def test_wake_to_fix_on_virtual_time():
    from sim import streams
    from sim.testing import Collector, flat_tape, make_player, run_virtual

    async def body(clock):
        from c706.telemetry.store import Telemetry
        player = make_player(flat_tape(), clock)
        w = streams.Wire(clock, 115200)
        emu = gnss_emu.GnssEmu(clock, player, w, parked=True, fix_delay_s=12.0)
        emu.start()
        col = Collector(w)
        dev = G.Gnss(None, Telemetry(clock), clock)
        emu.power(1)
        for _ in range(20):
            await asyncio.sleep(1.0)
            dev.feed(col.take())
        emu.stop()
        return dev

    dev = run_virtual(body)
    assert dev.fix_type == G.FIX_3D and 10.0 <= dev.ttff_s <= 13.5
    assert dev.bad_checksum == 0 and dev.sky.multiband and math.isfinite(dev.est_acc)
