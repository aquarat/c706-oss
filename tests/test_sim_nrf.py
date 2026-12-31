# SPDX-License-Identifier: GPL-3.0-or-later
"""nRF emulator: stock N74 behaviour (companion spec §§4-8, offline analysis,
unverified on hardware); frames decode with the device's FrameParser and drivers."""

import asyncio
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import sim  # noqa: E402

sim.setup_paths()

from c706.devices import ant_profiles, nrf, timeutil  # noqa: E402

from sim import ant_pages, nrf_emu  # noqa: E402
from sim.testing import Collector, flat_tape, make_player, run_virtual, wire  # noqa: E402

POWER_ON = b"\xE2\x02\x00\x00\x00\x01\x00\x00"


class Esp:
    """Minimal ESP side: sends frames to the emulator, parses what comes back."""

    def __init__(self, emu, w):
        self.emu = emu
        self.col = Collector(w)
        self.parser = nrf.FrameParser()
        self.frames = []

    def send(self, type_, cmd, payload):
        self.emu.from_esp(nrf.build_frame(type_, cmd, bytes(payload)))

    def poll(self):
        self.frames += self.parser.feed(self.col.take())
        return self.frames

    def of(self, cmd, sub=None):
        out = []
        for d, t, c, p in self.poll():
            if c == cmd and (sub is None or (p and p[0] == sub)):
                out.append((t, p))
        return out

    def clear(self):
        self.poll()
        self.frames = []


def setup(clock, tape=None, **kw):
    tape = tape or flat_tape()
    player = make_player(tape, clock)
    w = wire(clock)
    sensors = kw.pop("sensors", None)
    if sensors is None:
        sensors = ant_pages.default_sensors(tape, radar=True)
    emu = nrf_emu.NrfEmu(clock, player, w, sensors=sensors, **kw)
    emu.start()
    return emu, Esp(emu, w), player


def _power_on(esp, type_=2):
    esp.send(type_, 0x10, POWER_ON)


def test_mode_query_and_power_on_exchange_1156():
    async def body(clock):
        emu, esp, _ = setup(clock)
        esp.send(2, 0x01, nrf.QUERY_SLAVE_MODE)
        _power_on(esp)
        await asyncio.sleep(0.1)
        rows = [(t, c, p) for d, t, c, p in esp.poll() if c in (0x01, 0x10)]
        assert rows[0] == (4, 0x01, bytes.fromhex("24 01 FF FF 00 01 FF FF"))   # mode 1, type 04
        # reason 6 (state 5), F0, identity, page 27; no type 05 ACK
        assert rows[1] == (4, 0x10, bytes.fromhex("E2 02 00 00 FF 06 00 FF"))
        assert rows[2] == (4, 0x10, bytes.fromhex("F0 02 01 FF FF FF FF FF"))   # battery: raw 1
        assert rows[3] == (4, 0x01, bytes.fromhex("01 01 4A 00 6B 00 FF 00 38 0B"))
        assert rows[4][2][0] == 0x27
        assert not [r for r in rows if r[0] == 5]
        emu.stop()
    run_virtual(body)


def test_profile_1142_identity_and_order():
    async def body(clock):
        emu, esp, _ = setup(clock, profile="1.142")
        _power_on(esp)
        await asyncio.sleep(0.1)
        rows = [p for d, t, c, p in esp.poll() if c in (0x01, 0x10)]
        assert rows[1] == bytes.fromhex("01 01 4A 00 6B 00 FF 00 2A 0B")      # identity before F0
        assert rows[2][0] == 0xF0
        emu.stop()
    run_virtual(body)


def test_state3_charge_screen_fixture():
    async def body(clock):
        emu, esp, _ = setup(clock, power_state=3, external_power=True, charger_field=2)
        _power_on(esp, type_=1)                 # type 1 repeats the exchange too
        await asyncio.sleep(2.05)
        ctrl = esp.of(0x10, 0xE2)
        assert ctrl == [(4, bytes.fromhex("E2 02 00 00 FF 04 00 FF"))]          # reason 4
        f0 = [p[2] for t, p in esp.of(0x10, 0xF0)]
        assert f0 == [0]
        subs = [p[1] for t, p in esp.of(0x10, 0xF1)]
        assert subs and set(subs) == {0x0A}     # thermistor only: no full sensor init
        assert len(esp.of(0x00, 0x52)) == 2     # battery every second in states >= 3
        emu.stop()
    run_virtual(body)


def test_second_tick_and_no_periodic_f0():
    async def body(clock):
        emu, esp, _ = setup(clock)
        _power_on(esp)
        await asyncio.sleep(5.05)
        assert len(esp.of(0x00, 0x52)) == 5
        rtc = esp.of(0x00, 0x53)
        assert len(rtc) == 5 and all(t == 4 for t, p in rtc)
        assert len(esp.of(0x10, 0xF0)) == 1     # from the exchange only
        bat = esp.of(0x00, 0x52)[0][1]
        assert bat[1:4] == b"\xff\xff\xff" and bat[7] == 0xFF
        emu.stop()
    run_virtual(body)


def test_sensor_subtypes_rates_and_lengths():
    async def body(clock):
        emu, esp, _ = setup(clock)
        _power_on(esp)
        esp.clear()
        await asyncio.sleep(2.05)
        f1 = [p for t, p in esp.of(0x10, 0xF1)]
        n = {}
        for p in f1:
            n[p[1]] = n.get(p[1], 0) + 1
            assert len(p) == nrf.SENSOR_LEN[p[1]]
        assert 0x02 not in n                    # no gyro producer
        assert 39 <= n[0x00] <= 42 and 39 <= n[0x01] <= 42         # ~20 Hz
        assert 19 <= n[0x03] <= 21 and 18 <= n[0x04] <= 20         # ~10 / ~9.5 Hz
        assert n[0x0A] == 2                                          # 1 Hz
        esp.clear()
        esp.send(2, 0x10, b"\xE2\x02\x08\x00\x00\x00\x00\x00")    # fast
        await asyncio.sleep(2.0)
        assert len(esp.of(0x10, 0xF0)) == 1
        fast = [p for t, p in esp.of(0x10, 0xF1) if p[1] == 0x01]
        assert 97 <= len(fast) <= 101                               # ~50 Hz
        esp.clear()
        esp.send(2, 0x10, b"\xE2\x02\x08\x00\x00\x01\x00\x00")    # slow again
        await asyncio.sleep(1.0)
        assert 19 <= len([p for t, p in esp.of(0x10, 0xF1) if p[1] == 0x00]) <= 21
        emu.stop()
    run_virtual(body)


def test_device_driver_reads_battery_rtc_and_baro():
    async def body(clock):
        tape = flat_tape(alt=500.0, temp=12.25, speed=0.0)
        emu, esp, _ = setup(clock, tape, battery_pct=50.0, drain_pct_per_h=0.0)
        link = nrf.NrfLink(None, clock=clock)
        _power_on(esp)
        await asyncio.sleep(1.5)
        link.feed(esp.col.take())
        assert link.alive and link.reason == 6 and link.identity["version"] == "1.156"
        assert link.status_f0 == 1
        assert link.battery_pct == 50
        assert link.battery_mv == nrf_emu.mv_from_pct(50)
        assert abs(link.rtc_utc - clock.utc()) <= 1.5
        assert abs(link.temp_c - 12.25) < 0.011
        assert abs(nrf.baro_altitude(link.pressure_pa) - 500.0) < 0.5
        assert link.sensor_stream and link.gyro == []
        assert abs(link.accel[2] - 1.0) < 0.2                                # ~1 g at rest
        assert link.mag_raw is not None and link.mag_otp == b"\x12\x34"
        assert link.ntc_c == 12.0                                           # whole degrees
        assert link.rejects == {} and link.reserved_odd == 0
        emu.stop()
    run_virtual(body)


def test_link_reaches_ready_against_the_emulator():
    async def body(clock):
        emu, esp, _ = setup(clock)

        class Uart:
            async def read(self, n):
                await asyncio.sleep(0.02)
                return esp.col.take() or b""

            def write(self, b):
                emu.from_esp(b)
        link = nrf.NrfLink(Uart(), clock=clock)
        t = asyncio.ensure_future(link.run())
        await asyncio.sleep(1.0)
        assert link.mode == 1 and link.phase == "guard" and emu.exchanges == 1
        await asyncio.sleep(8.0)
        assert link.phase == "ready" and emu.exchanges == 1
        t.cancel()
        emu.stop()
    run_virtual(body)


def test_battery_drains():
    async def body(clock):
        emu, esp, _ = setup(clock, battery_pct=80.0, drain_pct_per_h=36.0)
        await asyncio.sleep(100.0)
        assert 78.8 < emu.battery_pct < 79.2
        emu.stop()
    run_virtual(body)


def _f0s(esp):
    return [p[2] for t, p in esp.of(0x10, 0xF0)]


def test_charger_transitions_f0_raw():
    async def body(clock):
        emu, esp, _ = setup(clock, battery_pct=50.0, drain_pct_per_h=0.0)
        _power_on(esp)
        await asyncio.sleep(0.1)
        assert _f0s(esp) == [1]                       # on battery
        esp.clear()
        emu.charger_field = 2
        emu.set_external_power(True)                  # event 07: cached state first
        await asyncio.sleep(1.1)
        assert _f0s(esp) == [1, 0] and emu.state == 5
        esp.clear()
        emu.charger_field = 0                         # idle charger at 50 %: raw 1 while plugged
        await asyncio.sleep(1.1)
        assert _f0s(esp) == [1] and emu.external_power
        esp.clear()
        emu.charger_field = None                      # failed read, permission: raw 0
        await asyncio.sleep(1.1)
        assert _f0s(esp) == [0]
        esp.clear()
        emu.charger_field = 3                         # full: state 2 after > 60 samples, raw 0
        await asyncio.sleep(62.5)
        assert emu.charge_state == 2 and _f0s(esp) == [0]
        esp.clear()
        emu.charger_field = 2
        await asyncio.sleep(1.1)
        esp.clear()
        emu.set_external_power(False)                 # falling edge: cached 0, then 1
        await asyncio.sleep(1.1)
        assert _f0s(esp) == [0, 1] and emu.state == 5
        emu.stop()
    run_virtual(body)


def test_unplug_in_state3_powers_off_and_plug_in_state1_starts_charge_screen():
    async def body(clock):
        emu, esp, _ = setup(clock, power_state=3, external_power=True)
        ev = []
        emu.on_power_off = lambda: ev.append("off")
        emu.on_power_on = lambda: ev.append("on")
        emu.set_external_power(False)
        await asyncio.sleep(0.1)
        assert emu.state == 1 and not emu.esp_on and ev == ["off"]
        emu.set_external_power(True)
        await asyncio.sleep(0.1)
        assert emu.state == 3 and emu.esp_on and ev == ["off", "on"]
        _power_on(esp)
        await asyncio.sleep(0.1)
        assert esp.of(0x10, 0xE2)[-1][1][5] == 4
        emu.stop()
    run_virtual(body)


def test_keys_click_hold_release():
    async def body(clock):
        emu, esp, _ = setup(clock)
        await emu.click(2, 0.2)
        await asyncio.sleep(0.05)
        frames = [p for t, p in esp.of(0x10, 0x49)]
        assert frames == [bytes.fromhex("49 02 00 FF FF FF 01 80")]
        esp.clear()
        await emu.click(3, 1.8)            # 4 at 1.26 s, then every 0.24 s, 5 on release
        await asyncio.sleep(0.05)
        keys = [(p[1], p[6]) for _, p in esp.of(0x10, 0x49)]
        assert keys[0] == (3, 4) and keys[-1] == (3, 5)
        assert [e for _, e in keys].count(4) == 3
        esp.clear()
        await emu.click(1, 1.22)           # between 1.19 and 1.26 s: release 5 alone
        await asyncio.sleep(0.05)
        assert [(p[1], p[6]) for _, p in esp.of(0x10, 0x49)] == [(1, 5)]
        esp.clear()
        await emu.click(4, 0.03)           # shorter than five scans: ignored
        await asyncio.sleep(0.05)
        assert esp.of(0x10, 0x49) == []
        emu.stop()
    run_virtual(body)


def test_key_events_through_device_driver():
    async def body(clock):
        emu, esp, _ = setup(clock)
        link = nrf.NrfLink(None, clock=clock)
        got = []
        link.add_key_handler(lambda i, e: got.append((i, e)))
        await emu.click(0, 0.1)
        await emu.click(4, 1.6)
        await asyncio.sleep(0.05)
        link.feed(esp.col.take())
        assert got == [(0, 1), (4, 4), (4, 4), (4, 5)]
        emu.stop()
    run_virtual(body)


def _open(esp, devtype, num=0, trans=0):
    esp.send(2, 0x01, bytes((0x17, devtype, num & 0xFF, num >> 8, trans, 0, 0x19, 0)))


def _close(esp, devtype, num=0, trans=0):
    esp.send(2, 0x01, bytes((0x17, devtype, num & 0xFF, num >> 8, trans, 1, 0, 0)))


def test_ant_open_connects_data_before_status_and_pages_decode():
    async def body(clock):
        emu, esp, player = setup(clock)
        _power_on(esp)
        await asyncio.sleep(9.0)               # outside the post-power-on window
        esp.clear()
        _open(esp, 120)
        _open(esp, 11)
        _open(esp, 121)
        await asyncio.sleep(6.0)
        frames = esp.poll()
        st = esp.of(0x01, 0x17)
        conn = {p[1]: p for t, p in st if p[5] == 3}
        assert set(conn) == {120, 11, 121}
        assert conn[120][2:5] == bytes((0x39, 0x30, 1)) and conn[120][6:8] == b"\xff\xff"
        # the first data page precedes status 3 on every channel
        for dt in (120, 11, 121):
            i_data = min(i for i, f in enumerate(frames) if f[2] == dt)
            i_st = min(i for i, f in enumerate(frames) if f[2] == 0x01 and f[3][0] == 0x17
                       and f[3][1] == dt and f[3][5] == 3)
            assert i_data < i_st
        outs = {}

        def out(ch, v, prio=0):
            outs[ch] = v
        hr = ant_profiles.HeartRate(out)
        pw = ant_profiles.BikePower(out)
        sc = ant_profiles.SpeedCadence(out, wheel_m=2.105)
        n = {120: 0, 11: 0, 121: 0}
        for d, t, c, p in frames:
            now = clock.ticks_ms()
            if c == 120:
                hr.page(p, now)
            elif c == 11:
                pw.page(p, now)
            elif c == 121:
                sc.page(p, now)
            else:
                continue
            n[c] += 1
        for c in n:                             # ~4 Hz for ~4.5 s
            assert 14 <= n[c] <= 22, n
        assert outs.get("hr") == 140
        assert outs.get("power") == 200
        emu.stop()
    run_virtual(body)


def test_speed_cadence_values_match_tape():
    async def body(clock):
        emu, esp, _ = setup(clock)
        _power_on(esp)
        await asyncio.sleep(9.0)
        _open(esp, 121)
        await asyncio.sleep(2.0)
        esp.clear()
        outs = {}
        sc = ant_profiles.SpeedCadence(lambda ch, v, prio=0: outs.__setitem__(ch, v), wheel_m=2.105)
        for _ in range(40):
            await asyncio.sleep(0.25)
            for d, t, c, p in esp.poll():
                if c == 121:
                    sc.page(p, clock.ticks_ms())
            esp.frames = []
        assert abs(outs["wheel_speed"] - 8.0) < 0.6
        assert abs(outs["cadence"] - 90) < 8
        emu.stop()
    run_virtual(body)


def test_every_power_on_exchange_tears_down_channels():
    async def body(clock):
        emu, esp, _ = setup(clock, kill_window_s=0)
        for k in range(3):
            _power_on(esp)
            await asyncio.sleep(9.0)
            _open(esp, 120)
            await asyncio.sleep(2.0)
            assert emu.channels[120].state == "connected"
        esp.clear()
        _power_on(esp, type_=1)
        await asyncio.sleep(1.0)
        assert emu.channels[120].state == "closed" and emu.exchanges == 4
        assert not esp.of(120)                  # no pages after the teardown
        emu.stop()
    run_virtual(body)


def test_ant_kill_rule_and_silence_c606_option():
    async def body(clock):
        emu, esp, _ = setup(clock)
        _power_on(esp)
        await asyncio.sleep(0.5)
        _open(esp, 120)                         # too early: connects, then killed
        await asyncio.sleep(3.0)
        assert emu.channels[120].state == "connected"
        await asyncio.sleep(3.0)                # the 5 s tick passed
        assert emu.channels[120].state == "killed"
        assert emu.kills == 1 and not emu.ant_silent
        _open(esp, 11)                          # still inside the window: second kill
        await asyncio.sleep(6.0)
        assert emu.ant_silent
        esp.clear()
        _open(esp, 120)
        await asyncio.sleep(6.0)
        assert not esp.of(0x01, 0x17) and not esp.of(120)
        emu.ant_reset()                         # hardware reset clears it
        _open(esp, 120)
        await asyncio.sleep(3.0)
        assert emu.channels[120].state == "connected"
        emu.stop()
    run_virtual(body)


def test_ant_device_manager_waits_out_the_window():
    """The AntManager (with NrfLink's guard) never gets killed."""
    async def body(clock):
        from c706.devices.ant import AntManager
        from c706.telemetry.store import Telemetry
        emu, esp, _ = setup(clock)
        tel = Telemetry(clock)

        class Uart:
            def __init__(self):
                self.col = esp.col

            async def read(self, n):
                await asyncio.sleep(0.02)
                return self.col.take() or b""

            def write(self, b):
                emu.from_esp(b)
        link = nrf.NrfLink(Uart(), tel, clock, None, None)
        ant = AntManager(link, tel, None, clock, 2105, None)
        ant.sensors = []
        from c706.devices.ant import Sensor
        for s in emu.sensors[:2]:
            ant.sensors.append(Sensor(ant, s.devtype, s.num, s.trans, paired=True))
        t1 = asyncio.ensure_future(link.run())
        t2 = asyncio.ensure_future(ant.run())
        await asyncio.sleep(25.0)
        assert emu.kills == 0 and not emu.ant_silent and emu.exchanges == 1
        assert tel.get("hr") == 140
        assert tel.get("power") == 200
        t1.cancel()
        t2.cancel()
        emu.stop()
    run_virtual(body)


def test_periodic_status_only_with_c606_option():
    async def body(clock):
        for periodic in (False, True):
            emu, esp, _ = setup(clock, periodic_status=periodic)
            _power_on(esp)
            await asyncio.sleep(9.0)
            _open(esp, 120)
            await asyncio.sleep(2.0)
            esp.clear()
            await asyncio.sleep(5.0)
            st = [p for t, p in esp.of(0x01, 0x17)]
            assert any(p[1] == 120 and p[5] == 4 for p in st) == periodic
            assert emu.channels[120].state == "connected"
            emu.stop()
    run_virtual(body)


def test_reopen_tracked_channel_loss_and_close_status():
    async def body(clock):
        for profile, close_st in (("1.156", 4), ("1.142", 5)):
            emu, esp, _ = setup(clock, profile=profile)
            _power_on(esp)
            await asyncio.sleep(9.0)
            _open(esp, 120)
            await asyncio.sleep(2.0)
            assert emu.channels[120].state == "connected"
            esp.clear()
            _open(esp, 120, 0x3039, 1)              # open on a tracked channel: 3 again
            await asyncio.sleep(0.1)
            assert [p[5] for t, p in esp.of(0x01, 0x17)] == [3]
            assert emu.channels[120].state == "connected"
            esp.clear()
            emu.sensor(120).dropped = True          # strap off: RX fail, status 4
            await asyncio.sleep(1.0)
            assert emu.channels[120].state == "lost"
            assert [p[5] for t, p in esp.of(0x01, 0x17)] == [4]
            esp.clear()
            await asyncio.sleep(2.0)
            assert not esp.of(120)
            emu.sensor(120).dropped = False         # back: data, then 3
            await asyncio.sleep(2.5)
            assert emu.channels[120].state == "connected"
            assert [p[5] for t, p in esp.of(0x01, 0x17)] == [3]
            esp.clear()
            emu.sensor(120).dropped = True
            await asyncio.sleep(27.0)               # search deadline: channel closed (event 07)
            assert emu.channels[120].state == "timeout"
            assert [p[5] for t, p in esp.of(0x01, 0x17)] == [4, close_st]
            esp.clear()
            emu.sensor(120).dropped = False
            _open(esp, 120)
            await asyncio.sleep(2.0)
            _close(esp, 120)                        # host close: event 07
            await asyncio.sleep(0.1)
            assert [p[5] for t, p in esp.of(0x01, 0x17)] == [3, close_st]
            assert emu.channels[120].state == "closed"
            emu.stop()
    run_virtual(body)


def test_search_timeout_without_sensor():
    async def body(clock):
        for profile, st_want in (("1.156", 4), ("1.142", 5)):
            emu, esp, _ = setup(clock, profile=profile)
            _power_on(esp)
            await asyncio.sleep(9.0)
            esp.clear()
            _open(esp, 17)                          # no trainer in the world
            await asyncio.sleep(26.0)
            st = [p for t, p in esp.of(0x01, 0x17) if p[1] == 17]
            assert [p[5] for p in st] == [st_want]
            emu.stop()
    run_virtual(body)


def test_scan_results():
    async def body(clock):
        emu, esp, _ = setup(clock)
        _power_on(esp)
        await asyncio.sleep(9.0)
        esp.clear()
        esp.send(2, 0x10, bytes((0xE1, 0x02, 0x00, 5, 0, 0xFF, 0, 0)))
        await asyncio.sleep(6.5)
        res = [p for t, p in esp.of(0x10, 0xF3)]
        found = {(p[2], p[3] | (p[4] << 8)) for p in res if p[7]}
        assert (120, 0x3039) in found and (11, 2001) in found and (40, 4001) in found
        assert res[-1][7] == 0                  # scan end marker (payload unverified)
        esp.clear()
        esp.send(2, 0x10, bytes((0xE1, 0x02, 120, 5, 0, 0xFF, 0, 0)))   # type filter
        await asyncio.sleep(6.5)
        res = [p for t, p in esp.of(0x10, 0xF3) if p[7]]
        assert res and all(p[2] == 120 for p in res)
        # a power-on exchange stops a running scan without a terminator
        esp.clear()
        esp.send(2, 0x10, bytes((0xE1, 0x02, 0x00, 30, 0, 0xFF, 0, 0)))
        await asyncio.sleep(1.5)
        _power_on(esp)
        await asyncio.sleep(31.0)
        res = [p for t, p in esp.of(0x10, 0xF3)]
        assert len(res) == 2 and all(p[7] == 1 for p in res) and emu.scan_until is None
        emu.stop()
    run_virtual(body)


def test_scan_terminator_shape_is_configurable():
    async def body(clock):
        term = bytes.fromhex("F3 03 FF FF FF FF FF 00")
        emu, esp, _ = setup(clock, scan_terminator=term)
        _power_on(esp)
        await asyncio.sleep(9.0)
        esp.clear()
        esp.send(2, 0x10, bytes((0xE1, 0x02, 0x00, 1, 0, 0xFF, 0, 0)))   # 1 s: clamped to 5
        await asyncio.sleep(5.5)
        assert esp.of(0x10, 0xF3)[-1][1] != term
        await asyncio.sleep(0.6)
        assert esp.of(0x10, 0xF3)[-1][1] == term
        emu.stop()
    run_virtual(body)


def test_power_off_and_on_by_key():
    async def body(clock):
        emu, esp, _ = setup(clock)
        events = []
        emu.on_power_off = lambda: events.append("off")
        emu.on_power_on = lambda: events.append("on")
        esp.send(2, 0x10, b"\xE2\x02\x00\x00\x00\x00\x00\x00")
        await asyncio.sleep(0.1)
        assert events == ["off"] and not emu.esp_on and emu.state == 1
        esp.clear()
        await asyncio.sleep(1.0)
        assert not esp.poll()                   # nothing reaches a switched-off ESP
        await emu.click(1, 2.0)                 # not the power key
        assert events == ["off"]
        await emu.click(0, 1.0)                 # too short for the first hold
        assert events == ["off"]
        await emu.click(0, 1.5)
        assert events == ["off", "on"] and emu.esp_on and emu.state == 5
        emu.stop()
    run_virtual(body)


def test_power_on_refused_on_empty_battery():
    async def body(clock):
        emu, esp, _ = setup(clock, power_state=1, battery_pct=4.0, drain_pct_per_h=0.0)
        assert not emu.esp_on
        await emu.click(0, 1.5)
        assert emu.state == 1 and not emu.esp_on
        emu.stop()
    run_virtual(body)


def test_reset_chord_is_b_plus_c_then_a():
    """Replaces the old all-keys reset (c606-oss assumption). Spec §5: the N74
    reset chord is B+C (remembered events [0,4,4,0,0], ~2.93 s after both hold,
    event 0A -> state 2); a later long A requests the system reset. The C706
    manual's 20 s two-bottom-keys forced restart is separate and not modelled."""
    async def body(clock):
        emu, esp, _ = setup(clock)
        resets = []
        emu.on_hw_reset = lambda: resets.append(clock.monotonic())
        # all five keys: no chord
        for k in range(5):
            emu.key_down(k, real_time=False)
        await asyncio.sleep(6.0)
        for k in range(5):
            emu.key_up(k)
        assert emu.state == 5 and resets == []
        # B+C
        emu.ant_silent = True
        emu.key_down(1, real_time=False)
        emu.key_down(2, real_time=False)
        await asyncio.sleep(1.26 + 2.8)
        assert emu.state == 5
        await asyncio.sleep(0.3)
        assert emu.state == 2 and not emu.uart_running()
        emu.key_up(1)
        emu.key_up(2)
        esp.clear()
        await asyncio.sleep(2.0)
        assert not esp.of(0x00, 0x52)           # UART stopped in state 2
        assert resets == []
        await emu.click(0, 1.5)                 # long A: system reset
        assert len(resets) == 1 and emu.state == 5 and not emu.ant_silent
        emu.stop()
    run_virtual(body)


def test_reduced_power_state6_in_1156_and_direct_in_1142():
    async def body(clock):
        for profile, mid in (("1.156", 6), ("1.142", 4)):
            emu, esp, _ = setup(clock, profile=profile)
            esp.send(2, 0x10, b"\xE2\x02\x00\x00\x00\x03\x00\x00")
            await asyncio.sleep(0.1)
            assert emu.state == mid and not emu.uart_running()
            if mid == 6:
                await emu.click(2, 0.2)         # no transition from 6
                assert emu.state == 6
            await asyncio.sleep(1.0)
            assert emu.state == 4
            await emu.click(2, 0.2)             # key event 01: back to the full run
            assert emu.state == 5 and emu.uart_running()
            emu.stop()
    run_virtual(body)


def test_rtc_set_month_one_based_and_type05():
    async def body(clock):
        emu, esp, _ = setup(clock)
        await asyncio.sleep(0.5)
        esp.clear()
        esp.send(2, 0x00, bytes.fromhex("53 FF 00 3A 0C 11 09 7E"))   # 2026-09-17 12:58:00
        await asyncio.sleep(2.0)
        rtc = esp.of(0x00, 0x53)
        assert rtc[0] == (5, bytes.fromhex("53 FF 01 3A 0C 11 08 7E"))   # month0 8, one ahead
        assert rtc[1] == (4, bytes.fromhex("53 FF 02 3A 0C 11 08 7E"))
        link = nrf.NrfLink(None, clock=clock)
        link.feed(nrf.build_frame(rtc[1][0], 0, rtc[1][1]))
        assert link.rtc_utc == timeutil.unix_from_civil(2026, 9, 17, 12, 58, 2)
        esp.clear()
        esp.send(2, 0x00, bytes.fromhex("53 FF 00 00 00 01 03 7D"))   # 2025-03-01: below minimum
        esp.send(2, 0x00, bytes.fromhex("53 FF 00 00 00 1E 02 7E"))   # 30 February
        await asyncio.sleep(1.0)
        t, p = esp.of(0x00, 0x53)[0]
        assert t == 4 and p[7] == 0x7E and p[6] == 8
        emu.stop()
    run_virtual(body)


def test_no_loader_response_is_manufactured():
    async def body(clock):
        emu, esp, _ = setup(clock)
        esp.clear()
        esp.send(2, 0x01, bytes.fromhex("24 00 FF 00 00 FF 00 FF"))   # handoff request
        esp.send(2, 0x01, bytes.fromhex("25 13 10 00 00 00 00 00"))   # diagnostic page
        await asyncio.sleep(0.5)
        assert not esp.of(0x01)
        emu.stop()
    run_virtual(body)


def test_panel_and_gnss_power_commands():
    class Panel:
        vals = []

        def module_power(self, v):
            self.vals.append(v)

    class Gnss:
        vals = []

        def power(self, v):
            self.vals.append(v)

    async def body(clock):
        p = Panel()
        g = Gnss()
        emu, esp, _ = setup(clock, panel=p, gnss=g)
        esp.send(2, 0x10, b"\xE2\x02\x09\x00\x00\x02\x00\x00")
        esp.send(2, 0x10, b"\xE2\x02\x07\x00\x00\x01\x00\x00")
        await asyncio.sleep(0.1)
        assert p.vals == [2] and g.vals == [1]
        emu.stop()
    run_virtual(body)


def test_wrong_baud_frames_are_not_understood():
    async def body(clock):
        emu, esp, _ = setup(clock)
        emu.from_esp(nrf.build_frame(2, 0x10, POWER_ON), baud=9600)
        await asyncio.sleep(0.5)
        assert not esp.of(0x10, 0xE2)
        assert emu.garbled_rx > 0
        emu.stop()
    run_virtual(body)


def test_radar_pages_decode():
    outs = {}
    dec = ant_profiles.Radar(lambda ch, v, prio=0: outs.__setitem__(ch, v))
    r = ant_pages.Radar(seed=1, mean_gap_s=5.0)
    s = {"speed": 8.0}
    t = 0.0
    seen = 0
    for _ in range(400):
        t += r.period
        dec.page(r.page(t, s), int(t * 1000))
        if outs.get("radar"):
            seen += 1
            rng = outs["radar_range"]
            assert 0 <= rng <= 63 * 3.125
    assert seen > 20


def test_virtual_time_is_fast():
    async def body(clock):
        emu, esp, _ = setup(clock)
        await asyncio.sleep(600.0)
        emu.stop()
        return emu.counts["tx"]
    t0 = time.monotonic()
    n = run_virtual(body)
    assert n > 20000
    assert time.monotonic() - t0 < 10.0
