# SPDX-License-Identifier: GPL-3.0-or-later
"""GNSS emulator: NMEA output, $PAIR handling, power states, baud rate."""

import asyncio
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import sim  # noqa: E402

sim.setup_paths()

from sim import gnss_emu, streams  # noqa: E402
from sim.testing import Collector, flat_tape, make_player, run_virtual  # noqa: E402


def setup(clock, tape=None, **kw):
    tape = tape or flat_tape()
    player = make_player(tape, clock)
    w = streams.Wire(clock, 115200)
    g = gnss_emu.GnssEmu(clock, player, w, **kw)
    g.start()
    return g, Collector(w), player


def lines(data):
    return [ln for ln in data.decode("ascii").split("\r\n") if ln]


def cmd(g, body, baud=115200):
    g.from_esp(gnss_emu.sentence(body).encode(), baud)


def test_checksum_and_parse():
    s = gnss_emu.sentence("PAIR001,050,0")
    assert s == "$PAIR001,050,0*3E\r\n"
    assert gnss_emu.parse_sentence(s) == "PAIR001,050,0"
    assert gnss_emu.parse_sentence("$PAIR001,050,0*3F") is None


def test_parked_until_woken_then_fix():
    async def body(clock):
        g, col, _ = setup(clock, parked=True, wake_delay_s=1.0, fix_delay_s=5.0)
        await asyncio.sleep(3.0)
        assert col.take() == b""
        g.power(1)
        await asyncio.sleep(3.0)
        out = lines(col.take())
        assert out, "NMEA after waking"
        assert all(gnss_emu.parse_sentence(ln) for ln in out)
        rmc = [ln for ln in out if ln.startswith("$GNRMC")]
        assert rmc and ",V," in rmc[-1]
        await asyncio.sleep(5.0)
        rmc = [ln for ln in lines(col.take()) if ln.startswith("$GNRMC")]
        assert ",A," in rmc[-1]
        g.stop()
    run_virtual(body)


def test_nmea_once_per_second_with_all_sentence_types():
    async def body(clock):
        g, col, _ = setup(clock, parked=False, fix_delay_s=0.0)
        await asyncio.sleep(10.5)
        out = lines(col.take())
        kinds = {ln[1:6] for ln in out}
        assert {"GNRMC", "GNGGA", "GNGSA", "GPGSV", "GLGSV", "GAGSV", "GBGSV"} <= kinds
        rmc = [ln for ln in out if ln.startswith("$GNRMC")]
        assert 10 <= len(rmc) <= 11
        g.stop()
    run_virtual(body)


def test_device_parser_reads_position_speed_and_time():
    async def body(clock):
        from c706.devices.gnss import Gnss
        from c706.telemetry.store import Telemetry
        tape = flat_tape(speed=8.0, alt=321.0)
        g, col, player = setup(clock, tape, parked=False, fix_delay_s=0.0)
        tel = Telemetry(clock)
        dev = Gnss(None, tel, clock)
        await asyncio.sleep(20.2)
        dev.feed(col.take())
        s = player.sample()
        assert dev.fix
        assert abs(dev.lat - s["lat"]) < 2e-4 and abs(dev.lon - s["lon"]) < 2e-4
        assert abs(dev.speed - 8.0) < 0.05
        assert abs(dev.alt - 321.0) < 15
        assert dev.sats_view >= 20
        assert dev.bad_checksum == 0
        assert abs(dev.utc_s - clock.utc()) < 1.5
        g.stop()
    run_virtual(body)


def test_pair_acks_version_rate_and_park():
    async def body(clock):
        g, col, _ = setup(clock, parked=False, fix_delay_s=0.0)
        await asyncio.sleep(1.2)
        col.take()
        cmd(g, "PAIR021")
        cmd(g, "PAIR062,3,0")          # GSV off
        cmd(g, "PAIR867,0,0")          # vendor EPO flow: just acked
        await asyncio.sleep(0.2)
        out = lines(col.take())
        assert gnss_emu.sentence("PAIR001,021,0").strip() in out
        assert any(ln.startswith("$PAIR021,AG3352Q") for ln in out)
        assert any(ln.startswith("$PAIR001,062,0") for ln in out)
        assert any(ln.startswith("$PAIR001,867,0") for ln in out)
        await asyncio.sleep(3.0)
        assert not [ln for ln in lines(col.take()) if "GSV" in ln]
        cmd(g, "PAIR650,0")
        await asyncio.sleep(0.2)
        col.take()
        await asyncio.sleep(3.0)
        assert col.take() == b""
        g.power(1)                      # nRF wake
        await asyncio.sleep(3.0)
        assert col.take()
        g.stop()
    run_virtual(body)


def test_bad_checksum_ignored():
    async def body(clock):
        g, col, _ = setup(clock, parked=False)
        await asyncio.sleep(1.5)
        col.take()
        g.from_esp(b"$PAIR021*00\r\n")
        await asyncio.sleep(0.2)
        assert not [ln for ln in lines(col.take()) if ln.startswith("$PAIR")]
        assert g.counts["pair_bad"] == 1
        g.stop()
    run_virtual(body)


def test_baud_change_and_mismatch():
    async def body(clock):
        tape = flat_tape()
        player = make_player(tape, clock)
        w = streams.Wire(clock, 115200)
        uart = streams.SimUart(w, None)
        g = gnss_emu.GnssEmu(clock, player, w, parked=False, fix_delay_s=0.0)
        uart._on_tx = g.from_esp
        g.start()
        col = Collector(w)
        await asyncio.sleep(2.2)
        assert lines(col.take())
        uart.write(gnss_emu.sentence("PAIR864,0,0,921600").encode())
        await asyncio.sleep(0.1)
        col.take()
        await asyncio.sleep(2.0)
        data = col.take()                # module at 921600, ESP still at 115200
        assert data and b"$GNRMC" not in data
        uart.set_baud(921600)
        await asyncio.sleep(2.0)
        assert b"$GNRMC" in col.take()
        g.stop()
    run_virtual(body)


def test_loss_toggle_and_dropouts():
    async def body(clock):
        g, col, _ = setup(clock, parked=False, fix_delay_s=0.0, dropouts=[(10.0, 5.0)])
        await asyncio.sleep(5.5)
        assert ",A," in [ln for ln in lines(col.take()) if ln.startswith("$GNRMC")][-1]
        await asyncio.sleep(6.0)          # t = 11.5: inside the dropout
        assert ",V," in [ln for ln in lines(col.take()) if ln.startswith("$GNRMC")][-1]
        await asyncio.sleep(7.0)          # back after a hot start
        assert ",A," in [ln for ln in lines(col.take()) if ln.startswith("$GNRMC")][-1]
        g.loss = True
        await asyncio.sleep(2.0)
        assert ",V," in [ln for ln in lines(col.take()) if ln.startswith("$GNRMC")][-1]
        g.stop()
    run_virtual(body)


def test_hard_reset_restarts_acquisition():
    async def body(clock):
        g, col, _ = setup(clock, parked=False, fix_delay_s=4.0, wake_delay_s=0.5)
        await asyncio.sleep(6.0)
        assert g.had_fix
        g.power(2)
        await asyncio.sleep(2.0)
        col.take()
        await asyncio.sleep(1.0)
        assert ",V," in [ln for ln in lines(col.take()) if ln.startswith("$GNRMC")][-1]
        g.stop()
    run_virtual(body)
