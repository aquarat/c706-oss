# SPDX-License-Identifier: GPL-3.0-or-later
"""Byte-level emulation of the C706's nRF coprocessor (stock N74 application).

Speaks the UART frame protocol (frames built and parsed with
c706.devices.nrf, the same helpers the device driver uses). Behaviour follows
the companion specification, docs/research/c706-companion-spec.md §§4-8
(offline analysis of N74 1.142 and 1.156, 2026-12-28; nothing here is
verified on this unit's wire). profile "1.156" (default, the owner's
version) or "1.142" (regression profile): they differ in the identity bytes,
the ANT close status (4 in 1.156, 5 in 1.142) and power state 6.

Power states (spec §5): 1 standby (ESP off), 2 reset sequence, 3 external-power
start (charge screen), 4 reduced power, 5 full run, 6 (1.156) pending reduced
power. The UART runs in states 3 and 5 only.

nRF -> ESP (type 04 unless noted, stock padding)
  00 'R'  second tick, states >= 3: `52 FF FF FF <mV LE16> <pct> FF`
  00 'S'  second tick: `53 FF ss mm hh day month0 year1900`, type 05 on the
          first tick after an accepted set
  10 F0   `F0 02 <raw> FF FF FF FF FF` on the power-on exchange, charger state
          changes, cable events and control 08 only (raw 0 charging/full, 1 no
          charge; raw 1 also while plugged when the charger reads field 0)
  10 F1   samples by subtype, full run (state 5) only: 00 magnetometer 10 bytes
          and 01 accelerometer 8 bytes at ~20 Hz (~50 Hz after E2 02 08 = 0),
          03 temperature/pressure 8 bytes ~10 Hz, 04 light 6 bytes ~9.5 Hz;
          0A thermistor 4 bytes every second in states >= 3. No 02 (gyro).
  10 49   keys `49 <key LE16> FF FF FF <event+0x8000 LE16>`: 1 click on release,
          4 at ~1.26 s then every 240 ms, 5 release (alone for 1.19-1.26 s presses)
  10 E2   power-on reason `E2 02 00 00 FF <4|6> 00 FF` (state 3: 4, state 5: 6)
  01 01   identity `01 01 4A 00 6B 00 FF 00 <38|2A> 0B` (1.156 | 1.142)
  01 24   mode reply `24 01 <echo LE16> 00 01 FF FF` (application; never a loader)
  01 27   `27 addr[6] len name`, synthetic (zero address, "74_0")
  01 17   ANT status `17 type numLo numHi trans st FF FF`: 3 tracking (after the
          first data page), 4 lost (event 08), close (event 07) 4 in 1.156 / 5 in
          1.142; an open on a tracked channel answers 3 again
  <type>  ANT+ data pages of tracked channels (sim.ant_pages)
  10 F3   scan results `F3 03 type numLo numHi trans rssi 01`, terminal with flag 0

ESP -> nRF, handled
  01 24 01          mode query -> mode reply
  10 E2 02 00 v     1: power-on exchange (any request type; repeats every time):
                    closes the ANT channels and the scan, then reason, F0,
                    identity, page 27 (1.142 order: identity before F0);
                    0: power off (ESP off; state 5 -> 1); 3: reduced power
  10 E2 02 07 / 09  GNSS power / display module power
  10 E2 02 08 v     sensor rate: 0 fast, 1 slow; emits F0
  00 53 ..          clock set, month one-based, refused below 2025-04-01 05:35:38
  01 17 .. action   0 open, 1 close (type 0 closes all but 7F)
  10 E1 02 sel T    ANT scan for T s (at least 5; 0 stops)
  type 2 cmd <ANT device type>  page to a sensor (not 7F)
  01 24 00 (handoff), 01 25 / 26 (diagnostic files): ignored. The emulator
  never produces a loader response.

Keys and power (spec §5): long A (first hold) in state 1 starts the ESP when
the battery is above 5 %; in state 3 it starts the full run; B+C held ~2.93 s
after both report a hold enters state 2 (UART stops), and long A there resets
the nRF (modelled: ANT reset, back to state 5, ESP restarted through
on_hw_reset). Holding all five keys does nothing.

Charger (spec §6): set_external_power(on), charger_field (1/2 charging, 3 full,
0 idle, None failed read), charge_permission. One charge sample per second
while powered; the falling edge reports the cached state first.

C606-derived options (c606-oss, measured on a C606, not on a C706):
  - kill_window_s: a channel opened less than this after a power-on exchange
    is killed at the nRF's next 5 s tick; a second kill (or a close inside the
    window) leaves the ANT stack silent until ant_reset();
  - periodic_status: every 5 s a status 4 for each known channel.

remote_press(fs, kind) presses an AXS controller button on the emulated
groupset (sim.ant_pages.AxsGroupset; AXS/Quarq agent).
"""

import asyncio
import math
import time as _time

from c706.devices import timeutil
from c706.devices.nrf import (ACCEL_COUNTS_PER_G, ACCEL_RAW_MAX, IDENTITY_1142, IDENTITY_1156,
                              RTC_MIN_UNIX, FrameParser, build_frame)

from sim import ant_pages

TYPE_QUERY = 1
TYPE_SET = 2
TYPE_EVENT = 4
TYPE_ONCE = 5

ST_CONNECTED = 3
ST_NOT_CONNECTED = 4
ST_SEARCH_TIMEOUT = 5      # 1.142's channel-closed status

PROFILES = {
    "1.156": {"identity": IDENTITY_1156, "close_status": 4, "state6": True, "f0_first": True},
    "1.142": {"identity": IDENTITY_1142, "close_status": 5, "state6": False, "f0_first": False},
}

CONNECT_DELAY_S = 1.5
SEARCH_TIMEOUT_S = 25.0          # the ANT search timeout: not established for N74
SCAN_S = 0.01                    # key scan period, 0xA4 RTC ticks
CLICK_MIN_S = 0.05               # five settled scans
LONG_ONLY_RELEASE_S = 1.19       # 119-121 scans: release 5 alone
LONG_PRESS_S = 1.26              # first hold at scan 126
REPEAT_S = 0.24                  # holds at 126, 150, ...
CHORD_KEYS = frozenset((1, 2))   # B + C
CHORD_S = 2.93                   # after recognition ((RTC delta >> 4) > 3000)
STATE6_S = 1.0                   # 0x4000-tick one-shot timer, 1.156
POWER_ON_MIN_PCT = 5             # full start refused at <= 5 %
FIELD3_SAMPLES = 60
AXIS_SLOW_S = 0x333 / 16384.0    # ~20 Hz
AXIS_FAST_S = 0x148 / 16384.0    # ~50 Hz
BARO_S = 0x666 / 16384.0         # ~10 Hz
LIGHT_S = 0x6B8 / 16384.0        # ~9.5 Hz
ANT_SEND_TYPES = (0x0B, 0x11, 0x22, 0x23, 0x28, 0x78, 0x79, 0x7A, 0x7B, 0x80)
# scan end marker: flag 0 (the real terminal payload is not established; variants
# such as F3 03 FF FF FF FF FF 00 or a short frame can be passed as scan_terminator)
SCAN_TERMINATOR = bytes((0xF3, 0x03, 0, 0, 0, 0, 0, 0))
CLOSE_ORDER = (0x0B, 0x11, 0x22, 0x28, 0x78, 0x79, 0x7A, 0x7B, 0x80, 0x23)

# kept for callers of the old names
LONG_PRESS = LONG_PRESS_S
HW_RESET_HOLD_S = CHORD_S
POWER_ON_HOLD_S = LONG_PRESS_S


def mv_from_pct(pct):
    # the stock gauge table's points (companion spec section 6: 0 % = 3000 mV,
    # 25 % = 3547, 50 % = 3811, 75 % = 4007, 100 % = 4320; a 4.35 V cell;
    # review 261228-hwsw-review-2 HS5). The filter's slew is not modelled.
    pts = ((0, 3000), (25, 3547), (50, 3811), (75, 4007), (100, 4320))
    pct = max(0.0, min(100.0, pct))
    for (p0, v0), (p1, v1) in zip(pts, pts[1:]):
        if pct <= p1:
            return int(v0 + (v1 - v0) * (pct - p0) / (p1 - p0))
    return pts[-1][1]


def pressure_from_alt(alt, qnh=101325.0):
    """Inverse of the standard-atmosphere formula the app uses (exponent 0.1903)."""
    return qnh * (1.0 - alt / 44330.0) ** (1.0 / 0.1903)


def _s16(v, lim=32767):
    v = int(round(v))
    v = max(-lim - 1, min(lim, v))
    return v & 0xFFFF


def _le16(v):
    return bytes((v & 0xFF, (v >> 8) & 0xFF))


class Channel:
    def __init__(self, devtype, num, trans, timeout_s, now):
        self.devtype = devtype
        self.req_num = num
        self.req_trans = trans
        self.timeout_s = timeout_s
        self.state = "search"         # search | connected | lost | closed | timeout | killed
        self.sensor = None
        self.opened_at = now
        self.lost_at = None
        self.doomed = False
        self.gen = 0
        self.pages = 0
        self.task = None

    def live(self):
        return self.state in ("search", "connected", "lost")


class NrfEmu:
    def __init__(self, clock, player, to_esp, sensors=(), gnss=None, panel=None,
                 battery_pct=92.0, drain_pct_per_h=4.0, sensor_stream=True,
                 kill_window_s=7.0, fw=None, qnh_pa=101325.0, log=None,
                 profile="1.156", power_state=5, external_power=False, charger_field=2,
                 periodic_status=False, search_timeout_s=SEARCH_TIMEOUT_S,
                 scan_terminator=SCAN_TERMINATOR):
        self.clock = clock
        self.player = player
        self.wire = to_esp
        self.sensors = list(sensors)
        self.gnss = gnss
        self.panel = panel
        self.battery_pct = float(battery_pct)
        self.drain_pct_per_h = drain_pct_per_h
        self.sensor_stream = sensor_stream
        self.kill_window_s = kill_window_s
        self.profile = profile
        self.prof = PROFILES[profile]
        ident = bytearray(self.prof["identity"])
        if fw is not None:                       # (hw, secondary, primary) override
            ident[7:10] = bytes(fw)
        self.identity = bytes(ident)
        self.qnh_pa = qnh_pa
        self.periodic_status = periodic_status
        self.search_timeout_s = search_timeout_s
        self.scan_terminator = bytes(scan_terminator)
        self.log = log or (lambda msg: None)
        self.parser = FrameParser()
        self.baud = 115200
        self.garbled_rx = 0
        # callbacks set by the simulator
        self.on_power_off = None      # the nRF switched the ESP off
        self.on_power_on = None       # the nRF switched the ESP on
        self.on_hw_reset = None       # nRF reset: the ESP restarts
        # power state
        self.state = power_state
        self.esp_on = power_state in (3, 5)
        self.external_power = bool(external_power)
        self.charger_field = charger_field
        self.charge_permission = True
        self._field3 = 0
        self._unplug_pending = False
        self.charge_state = self._charge_eval()
        self.sensor_fast = False
        self.events = []              # nRF state-machine events (bounded)
        self.transitions = []         # (from, event, to), bounded
        self.exchanges = 0
        self.esp_power_on_at = None   # last power-on exchange of this ESP boot
        # ANT
        self.channels = {}            # devtype -> Channel
        self.known = {}               # devtype -> (num, trans), kept across ESP resets
        self.kills = 0
        self.ant_silent = False
        self.scan_until = None
        self.scan_gen = 0
        # keys
        self.keys_down = {}           # idx -> (t_down_virtual, task, real_time)
        self.long_sent = set()
        self.swallow = set()          # presses whose release is not reported
        self._chord_task = None
        # traffic
        self.rx_frames = []           # last frames from the ESP (type, cmd, payload), bounded
        self.ant_tx = []              # pages the ESP sent to sensors
        self.counts = {"tx": 0, "rx": 0, "keys": 0, "pages": 0, "f0": 0}
        self._last_speed = 0.0
        self._last_imu_t = None
        self._tasks = []
        self._start = clock.monotonic()
        self.rtc_offset_s = 0.0
        self.rtc_valid = True
        self._rtc_once = False
        self._next_tick = self._start + 1.0

    # ---- wiring -----------------------------------------------------------

    def now(self):
        return self.clock.monotonic()

    def uart_running(self):
        return self.esp_on and self.state in (3, 5)

    def send(self, type_, cmd, payload):
        if not self.uart_running():
            return
        self.wire.put(build_frame(type_, cmd, bytes(payload), 0xF1))
        self.counts["tx"] += 1

    def from_esp(self, data, baud=115200):
        """Bytes written by the app to hal.nrf_uart."""
        if not self.uart_running():
            return
        if baud != self.baud:
            self.garbled_rx += len(data)
            return                    # garbage at the wrong rate: no frame parses
        for dir_, type_, cmd, p in self.parser.feed(data):
            self.counts["rx"] += 1
            self.rx_frames.append((type_, cmd, bytes(p)))
            if len(self.rx_frames) > 200:
                del self.rx_frames[:100]
            try:
                self._handle(type_, cmd, bytes(p))
            except Exception as e:     # the emulator must not die on odd input
                self.log("nrf emu: error handling frame: %r" % (e,))

    def esp_boot(self):
        """The ESP (re)started: per-boot state of the link resets. From standby
        (the simulator powering the device back on) the nRF runs again."""
        if self.state == 1:
            self._set_state(3 if self.external_power else 5, 0x0E)
        self.esp_on = True
        self.wire.enabled = True
        self.esp_power_on_at = None
        self.parser.reset()

    def esp_off(self, standby=True):
        """The ESP loses power. standby (the simulator's power button): the nRF
        ran its output shutdown and is in standby (state 1), so a long A starts
        the ESP again."""
        if standby and self.state != 1:
            self._release_all_keys()
            self._teardown()
            self._set_state(1, 0x04)
        self.esp_on = False
        self.wire.enabled = False
        self.wire.clear()

    def start(self):
        loop = asyncio.get_running_loop()
        for coro in (self._second_tick_loop(), self._axis_loop(), self._baro_loop(),
                     self._light_loop(), self._ant_tick_loop()):
            self._tasks.append(loop.create_task(coro))

    def stop(self):
        for t in self._tasks:
            t.cancel()
        for ch in self.channels.values():
            if ch.task:
                ch.task.cancel()
        if self._chord_task is not None:
            self._chord_task.cancel()

    # ---- power state machine (spec §5) --------------------------------------

    def _set_state(self, new, ev):
        old = self.state
        self.state = new
        self.transitions.append((old, ev, new))
        if len(self.transitions) > 100:
            del self.transitions[:50]
        self.log("nrf emu: state %d -(%02X)-> %d" % (old, ev, new))

    def event(self, ev):
        """Post one state-machine event (hex IDs of spec §5)."""
        self.events.append(ev)
        if len(self.events) > 200:
            del self.events[:100]
        s = self.state
        if ev == 0x02:                                   # long A / service path
            if s == 1:
                if self.battery_pct <= POWER_ON_MIN_PCT:
                    self.log("nrf emu: power on refused at %.1f %%" % self.battery_pct)
                    return
                self._set_state(5, ev)
                self._esp_power(True)
            elif s == 3:
                self._set_state(5, ev)
            elif s == 2:
                self._nrf_reset()
        elif ev == 0x01:                                 # key callback
            if s == 4:
                self._set_state(5, ev)
        elif ev == 0x03:                                 # power value 1
            if s in (3, 5):
                self._exchange()
        elif ev == 0x04:                                 # power value 0
            if s == 5:
                self._teardown()
                self._set_state(1, ev)
        elif ev == 0x05:                                 # power value 3
            if s == 5:
                self._teardown()
                if self.prof["state6"]:
                    self._set_state(6, ev)
                    asyncio.get_running_loop().create_task(self._state6_timer())
                else:
                    self._set_state(4, ev)
        elif ev == 0x10:
            if s == 6:
                self._set_state(4, ev)
        elif ev == 0x0A:                                 # B+C chord
            if s in (1, 3, 4, 5):
                self._teardown()
                self._set_state(2, ev)
        elif ev in (0x06, 0x07, 0x08):                   # external power / charge states
            if s == 1:
                self._set_state(3, ev)
                self._esp_power(True)
            elif s == 5 or (s == 3 and ev == 0x08):
                self._report_f0()
        elif ev == 0x09:                                 # power gone or charge state 1
            if s == 3:
                self._teardown()
                self._set_state(1, ev)
                self._esp_power(False)
            elif s == 5:
                self._report_f0()

    async def _state6_timer(self):
        await asyncio.sleep(STATE6_S)
        self.event(0x10)

    def _esp_power(self, on):
        if on and not self.esp_on:
            self.log("nrf emu: ESP on")
            self.esp_boot()
            if self.on_power_on:
                self.on_power_on()
        elif not on and self.esp_on:
            self.log("nrf emu: ESP off")
            self._release_all_keys()
            self.esp_off(standby=False)
            if self.on_power_off:
                self.on_power_off()

    def _teardown(self):
        """Common teardown: radios closed, scan stopped, key state cleared."""
        self._close_all(report=False)
        self.scan_gen += 1
        self.scan_until = None

    def _nrf_reset(self):
        """SYSRESETREQ: the nRF restarts; modelled as ANT reset and full start."""
        self.log("nrf emu: nRF reset")
        self.ant_reset()
        self._set_state(5, 0x0E)
        self._release_all_keys()
        if self.on_hw_reset:
            self.on_hw_reset()
        else:
            self.esp_boot()

    # ---- charger (spec §6) ----------------------------------------------------

    def _charge_eval(self):
        if not self.external_power:
            self._field3 = 0
            return 1
        f = self.charger_field
        if f in (1, 2):
            self._field3 = 0
            return 0
        if f == 3:
            self._field3 += 1
            return 2 if self._field3 > FIELD3_SAMPLES else 0
        self._field3 = 0
        if self.charge_permission and (f is None or self.battery_pct >= 99):
            return 0
        return 1

    def f0_raw(self):
        return 0 if self.charge_state in (0, 2) else 1

    def _report_f0(self):
        self.counts["f0"] += 1
        self.send(TYPE_EVENT, 0x10, bytes((0xF0, 0x02, self.f0_raw(), 0xFF, 0xFF, 0xFF, 0xFF, 0xFF)))

    def _charge_sample(self):
        old = self.charge_state
        new = self._charge_eval()
        self.charge_state = new
        if new != old:
            self.event({0: 0x06, 1: 0x09, 2: 0x08}[new])

    def set_external_power(self, on):
        """Cable in (P0.30 rising, event 07) or out (falling, event 09 at once,
        reported with the cached charge state; the next sample updates it)."""
        on = bool(on)
        if on == self.external_power:
            return
        self.external_power = on
        if on:
            self.charge_permission = True
            self._field3 = 0
            self.event(0x07)
        else:
            self._unplug_pending = True
            self.event(0x09)

    # ---- ESP -> nRF -------------------------------------------------------

    def _handle(self, type_, cmd, p):
        n = len(p)
        if cmd == 0x10 and n == 8 and p[0] == 0xE2:
            self._ctrl(type_, p)
        elif cmd == 0x10 and n == 8 and p[0] == 0xE1 and p[1] == 0x02:
            self._scan(p[2], p[3] | (p[4] << 8))
        elif cmd == 0x01 and n >= 6 and p[0] == 0x17:
            if p[5] == 0x00:
                self._open(p[1], p[2] | (p[3] << 8), p[4])
            elif p[5] == 0x01:
                self._close(p[1])
        elif cmd == 0x01 and n >= 4 and p[0] == 0x24:
            if p[1] == 0x01:
                self.send(TYPE_EVENT, 0x01, bytes((0x24, 0x01, p[2], p[3], 0x00, 0x01, 0xFF, 0xFF)))
            else:
                self.log("nrf emu: handoff request ignored (no loader is emulated)")
        elif cmd == 0x01 and n >= 1 and p[0] in (0x25, 0x26):
            self.log("nrf emu: diagnostic file page ignored")
        elif cmd == 0x00 and n == 8 and p[0] == 0x53:
            self._rtc_set(p)
        elif type_ == TYPE_SET and n == 8 and cmd in ANT_SEND_TYPES:
            self._ant_page_to_sensor(cmd, p)
        else:
            self.log("nrf emu: unhandled frame t%d c%02X %s" % (type_, cmd, p.hex()))

    def _ctrl(self, type_, p):
        grp, id_, val = p[1], p[2], p[5]
        if grp != 0x02:
            self.log("nrf emu: ctrl E2 %02X %02X" % (grp, id_))
            return
        if id_ == 0x00:
            if val == 1:
                self.event(0x03)
            elif val == 0:
                self.log("nrf emu: power-off requested")
                self._release_all_keys()
                self._esp_power(False)
                self.event(0x04)
            elif val == 3:
                self.event(0x05)
        elif id_ == 0x07:
            if self.gnss is not None:
                self.gnss.power(val)
        elif id_ == 0x08:
            if val in (0, 1):
                self.sensor_fast = val == 0
                self._report_f0()
        elif id_ == 0x09:
            if self.panel is not None:
                self.panel.module_power(val)
        else:
            self.log("nrf emu: ctrl E2 02 %02X val %d" % (id_, val))

    def _exchange(self):
        """Power-on exchange (0x3888e): every request repeats it, and every
        time it closes the mapped ANT set and the scan first."""
        self.exchanges += 1
        self._teardown()
        self.esp_power_on_at = self.now()
        reason = 4 if self.state == 3 else 6
        self.send(TYPE_EVENT, 0x10, bytes((0xE2, 0x02, 0x00, 0x00, 0xFF, reason, 0x00, 0xFF)))
        if self.prof["f0_first"]:
            self._report_f0()
            self.send(TYPE_EVENT, 0x01, self.identity)
        else:
            self.send(TYPE_EVENT, 0x01, self.identity)
            self._report_f0()
        self.send(TYPE_EVENT, 0x01, b"\x27" + bytes(6) + b"\x04" + b"74_0")

    def _rtc_set(self, p):
        ss, mm, hh, dd, mon1, yy = p[2], p[3], p[4], p[5] & 0x1F, p[6], p[7]
        if not (1 <= mon1 <= 12 and 1 <= dd <= 31 and hh <= 23 and mm <= 59 and ss <= 59
                and yy >= 124):
            self.log("nrf emu: clock set refused")
            return
        t = timeutil.unix_from_civil(1900 + yy, mon1, dd, hh, mm, ss)
        if timeutil.civil_from_unix(t)[2] != dd or t < RTC_MIN_UNIX:
            self.log("nrf emu: clock set refused")
            return
        # the calendar holds t now; the next tick increments it before it
        # reports (t + 1); +0.5 keeps the floor in send_rtc away from an edge
        to_tick = max(0.0, self._next_tick - self.now())
        self.rtc_offset_s = t + 1.5 - (self.clock.utc() + to_tick)
        self.rtc_valid = True
        self._rtc_once = True

    # ---- ANT --------------------------------------------------------------

    def _ant_send(self, type_, cmd, payload):
        if self.ant_silent:
            return
        self.send(type_, cmd, payload)

    def _status(self, devtype, num, trans, st):
        self._ant_send(TYPE_EVENT, 0x01, bytes((0x17, devtype, num & 0xFF, (num >> 8) & 0xFF,
                                                trans & 0xFF, st, 0xFF, 0xFF)))

    def _end_channel(self, ch, state):
        ch.state = state
        ch.gen += 1
        if ch.task is not None:
            ch.task.cancel()
            ch.task = None

    def _closed(self, ch, state):
        """Event 07 (channel closed): 4 in 1.156, 5 in 1.142."""
        num = ch.sensor.num if ch.sensor is not None else ch.req_num
        trans = ch.sensor.trans if ch.sensor is not None else ch.req_trans
        self._end_channel(ch, state)
        self._status(ch.devtype, num, trans, self.prof["close_status"])

    def _close_all(self, report=True):
        for ch in list(self.channels.values()):
            if ch.live():
                if report:
                    self._closed(ch, "closed")
                else:
                    self._end_channel(ch, "closed")

    def _match(self, devtype, num, trans):
        for s in self.sensors:
            if s.devtype != devtype:
                continue
            if num and s.num != num:
                continue
            if trans and s.trans != trans:
                continue
            return s
        return None

    def _in_kill_window(self):
        return (self.kill_window_s and self.esp_power_on_at is not None
                and self.now() - self.esp_power_on_at < self.kill_window_s)

    def _open(self, devtype, num, trans):
        if self.ant_silent or devtype not in ANT_SEND_TYPES + (0x7F,):
            return
        old = self.channels.get(devtype)
        if old is not None and old.live():
            if old.state == "connected" and old.sensor is not None:
                # already tracking: answers 3 with the requested identifiers
                self._status(devtype, num, trans, ST_CONNECTED)
            return
        ch = Channel(devtype, num, trans, self.search_timeout_s, self.now())
        ch.doomed = bool(self._in_kill_window())
        self.channels[devtype] = ch
        ch.task = asyncio.get_running_loop().create_task(self._channel_loop(ch, ch.gen))

    def _close(self, devtype):
        if self.ant_silent:
            return
        if devtype == 0:
            for t in CLOSE_ORDER:
                ch = self.channels.get(t)
                if ch is not None and ch.live():
                    self._closed(ch, "closed")
        else:
            ch = self.channels.get(devtype)
            if devtype == 0x7F:
                return                    # generic close excludes channel 12
            if ch is not None and ch.live():
                self._closed(ch, "closed")
            self.known.pop(devtype, None)
        if self._in_kill_window():
            self.log("nrf emu: channel closed inside the post-power-on window: ANT goes silent")
            self.ant_silent = True

    async def _channel_loop(self, ch, gen):
        num, trans = ch.req_num, ch.req_trans
        deadline = ch.opened_at + ch.timeout_s
        while ch.gen == gen:
            s = self._match(ch.devtype, num, trans)
            if s is not None and s.present(self.player.sample()):
                await asyncio.sleep(CONNECT_DELAY_S)
                if ch.gen != gen:
                    return
                if not s.present(self.player.sample()):
                    continue
                ch.sensor = s
                ch.state = "connected"
                num, trans = s.num, s.trans
                self.known[ch.devtype] = (s.num, s.trans)
                # the data page goes out directly, the status is scheduled
                self._page(ch, s)
                self._status(ch.devtype, s.num, s.trans, ST_CONNECTED)
                while ch.gen == gen:
                    await asyncio.sleep(s.period)
                    if ch.gen != gen:
                        return
                    if not s.present(self.player.sample()):
                        ch.state = "lost"
                        ch.lost_at = self.now()
                        deadline = ch.lost_at + ch.timeout_s
                        self._status(ch.devtype, s.num, s.trans, ST_NOT_CONNECTED)
                        break
                    self._page(ch, s)
                continue
            if self.now() >= deadline:
                self._closed(ch, "timeout")
                return
            await asyncio.sleep(0.25)

    def _page(self, ch, s):
        self._ant_send(TYPE_EVENT, ch.devtype, s.page(self.now(), self.player.sample()))
        ch.pages += 1
        self.counts["pages"] += 1

    def _ant_page_to_sensor(self, devtype, page):
        self.ant_tx.append((devtype, bytes(page)))
        if len(self.ant_tx) > 100:
            del self.ant_tx[:50]
        ch = self.channels.get(devtype)
        if ch is not None and ch.state == "connected" and ch.sensor is not None:
            ch.sensor.receive(page)

    def _scan(self, selector, seconds):
        if self.ant_silent:
            return
        self.scan_gen += 1
        gen = self.scan_gen
        if seconds == 0:
            self.scan_until = None
            self._scan_end()
            return
        seconds = max(5, seconds)
        self.scan_until = self.now() + seconds + 1
        asyncio.get_running_loop().create_task(self._scan_run(gen, selector, seconds + 1))

    @staticmethod
    def _scan_type(s):
        return 0x80 if s.devtype == 0x01 else s.devtype     # type 01 is listed as 80

    def _scan_match(self, s, selector):
        if s.dropped or s.num == 0 or s.trans == 6:
            return False
        if selector == 0x00:
            return True
        return self._scan_type(s) == selector

    async def _scan_run(self, gen, selector, seconds):
        t0 = self.now()
        for i, s in enumerate(self.sensors):
            await asyncio.sleep(max(0.0, t0 + 1.0 + 0.4 * i - self.now()))
            if gen != self.scan_gen:
                return
            if not self._scan_match(s, selector):
                continue
            rssi = (-40 - 4 * i) & 0xFF
            self._ant_send(TYPE_EVENT, 0x10, bytes((0xF3, 0x03, self._scan_type(s), s.num & 0xFF,
                                                     s.num >> 8, s.trans, rssi, 0x01)))
        await asyncio.sleep(max(0.0, t0 + seconds - self.now()))
        if gen == self.scan_gen:
            self.scan_until = None
            self._scan_end()

    def _scan_end(self):
        # terminal report; its real payload is not established (spec §8)
        self._ant_send(TYPE_EVENT, 0x10, self.scan_terminator)

    async def _ant_tick_loop(self):
        while True:
            await asyncio.sleep(5.0)
            self.ant_tick()

    def ant_tick(self):
        """C606-derived 5 s tick: the post-power-on kill rule, periodic status."""
        for ch in list(self.channels.values()):
            if ch.doomed and ch.live():
                self._end_channel(ch, "killed")
                self.kills += 1
                self.log("nrf emu: channel %d killed at the 5 s tick (opened %.1f s after power-on)"
                         % (ch.devtype, ch.opened_at - (self.esp_power_on_at or 0)))
                if self.kills >= 2:
                    self.log("nrf emu: repeated kills: ANT stack silent until a hardware reset")
                    self.ant_silent = True
        if self.periodic_status:
            for devtype, (num, trans) in sorted(self.known.items()):
                self._status(devtype, num, trans, ST_NOT_CONNECTED)

    def ant_reset(self):
        """nRF power cycle / reset: the ANT stack starts clean."""
        for ch in self.channels.values():
            self._end_channel(ch, "closed")
        self.channels = {}
        self.kills = 0
        self.ant_silent = False
        self.scan_until = None
        self.scan_gen += 1

    def sensor(self, devtype):
        for s in self.sensors:
            if s.devtype == devtype:
                return s
        return None

    # ---- AXS/Quarq agent: remote buttons of the emulated AXS groupset ------

    def remote_press(self, fs=2, kind="single"):
        """Press a controller button assigned to ANT+ Function `fs` on the
        emulated AXS groupset (kind 'single' | 'double' | 'long'). Returns
        False when the world has no groupset."""
        s = self.sensor(ant_pages.T_SHIFTING)
        if s is None or not hasattr(s, "press"):
            return False
        s.press(int(fs), kind)
        self.log("nrf emu: AXS function %d %s" % (int(fs), kind))
        return True

    # ---- periodic frames --------------------------------------------------

    async def _second_tick_loop(self):
        """The second tick (0x39a5c): calendar, battery, thermistor, charge check."""
        last = self.now()
        while True:
            self._next_tick = self.now() + 1.0
            await asyncio.sleep(1.0)
            now = self.now()
            self.battery_pct = max(0.0, self.battery_pct - self.drain_pct_per_h * (now - last) / 3600.0)
            last = now
            self.second_tick()

    def second_tick(self):
        if self.external_power or self._unplug_pending:
            self._unplug_pending = False
            self._charge_sample()
        self.send_rtc()
        if self.state >= 3 and self.state != 6:
            mv = mv_from_pct(self.battery_pct)
            pct = int(math.ceil(self.battery_pct))
            self.send(TYPE_EVENT, 0x00, bytes((0x52, 0xFF, 0xFF, 0xFF, mv & 0xFF, mv >> 8, pct, 0xFF)))
            temp = self._sample("temp", 20.0)
            c = int(temp) * 100                      # truncated to whole degrees first
            self.send(TYPE_EVENT, 0x10, bytes((0xF1, 0x0A)) + _le16(_s16(c)))

    def send_rtc(self):
        # rtc_offset_s: the nRF RTC runs this far from true UTC (replay fault
        # injection; the real RTC can be minutes off); rtc_valid False: a
        # never-set RTC, which reports a date in 2000
        if self.rtc_valid:
            tm = _time.gmtime(int(math.floor(self.clock.utc() + self.rtc_offset_s + 1e-6)))
        else:
            tm = _time.gmtime(946684800 + int(self.now() - self._start))
        type_ = TYPE_ONCE if self._rtc_once else TYPE_EVENT
        self._rtc_once = False
        self.send(type_, 0x00, bytes((0x53, 0xFF, tm.tm_sec % 60, tm.tm_min, tm.tm_hour,
                                      tm.tm_mday, tm.tm_mon - 1, tm.tm_year - 1900)))

    def _sample(self, key, default):
        v = self.player.sample().get(key)
        return default if v is None else v

    def _stream_on(self):
        return self.sensor_stream and self.state == 5 and self.uart_running()

    async def _axis_loop(self):
        while True:
            await asyncio.sleep(AXIS_FAST_S if self.sensor_fast else AXIS_SLOW_S)
            if self._stream_on():
                self.send_axes()

    async def _baro_loop(self):
        while True:
            await asyncio.sleep(BARO_S)
            if self._stream_on():
                self.send_baro()

    async def _light_loop(self):
        while True:
            await asyncio.sleep(LIGHT_S)
            if self._stream_on():
                # dual-channel light sensor, x11 (units uncalibrated)
                self.send(TYPE_EVENT, 0x10, bytes((0xF1, 0x04, 0x26, 0x02, 0x00, 0x00)))

    def send_axes(self):
        s = self.player.sample()
        now = self.now()
        speed = s.get("speed") or 0.0
        dt = AXIS_SLOW_S if self._last_imu_t is None else max(1e-3, now - self._last_imu_t)
        self._last_imu_t = now
        along = (speed - self._last_speed) / dt
        self._last_speed = speed
        hd = math.radians(s.get("heading") or 0.0)
        # magnetometer: unsigned raw axes around mid-scale, synthetic OTP bytes
        mag = (32768 + 2000.0 * math.cos(hd), 32768 + 2000.0 * math.sin(hd), 32768 + 500.0)
        pm = bytearray((0xF1, 0x00))
        for v in mag:
            u = max(0, min(0xFFFF, int(v)))
            pm += _le16(u)
        pm += b"\x12\x34"
        self.send(TYPE_EVENT, 0x10, bytes(pm))
        # accelerometer: signed 14-bit counts at the provisional scale
        vib = 0.02 + 0.01 * speed
        w = math.sin(now * 37.0)
        g = ACCEL_COUNTS_PER_G
        ax = along / 9.81 * g
        ay = vib * w * g
        az = (1.0 + vib * math.cos(now * 23.0)) * g
        pa = bytearray((0xF1, 0x01))
        for v in (ax, ay, az):
            pa += _le16(_s16(v, ACCEL_RAW_MAX))
        self.send(TYPE_EVENT, 0x10, bytes(pa))

    def send_baro(self):
        temp = self._sample("temp", 20.0)
        alt = self._sample("alt", 0.0)
        pa = pressure_from_alt(alt, self.qnh_pa)
        p001 = int(pa * 100.0) & 0xFFFFFFFF
        t001 = _s16(int(temp * 100.0))
        self.send(TYPE_EVENT, 0x10, bytes((0xF1, 0x03, t001 & 0xFF, t001 >> 8, p001 & 0xFF,
                                           (p001 >> 8) & 0xFF, (p001 >> 16) & 0xFF, p001 >> 24)))

    # ---- keys (spec §5 five-key interpreter) --------------------------------

    def _key_frame(self, idx, evt):
        if self.state not in (3, 5):
            return
        self.counts["keys"] += 1
        e = evt + 0x8000
        self.send(TYPE_EVENT, 0x10, bytes((0x49, idx, 0x00, 0xFF, 0xFF, 0xFF, e & 0xFF, e >> 8)))

    def _key_event(self, idx):
        # 1.156: every key callback but long A posts 01 (it only acts in state 4)
        self.event(0x01)

    def key_down(self, idx, real_time=True):
        """A key went down. real_time: hold timing in wall-clock time (browser)."""
        if idx in self.keys_down or not 0 <= idx <= 4:
            return
        task = asyncio.get_running_loop().create_task(self._key_hold(idx, real_time))
        self.keys_down[idx] = (self.now(), task, real_time)

    def key_up(self, idx):
        ent = self.keys_down.pop(idx, None)
        if ent is None:
            return
        t0, task, real_time = ent
        task.cancel()
        if idx in self.swallow:
            self.swallow.discard(idx)
            self.long_sent.discard(idx)
            return
        held = self.now() - t0
        if idx in self.long_sent:
            self.long_sent.discard(idx)
            self._key_frame(idx, 5)
        elif held >= self._span(LONG_ONLY_RELEASE_S, real_time):
            self._key_frame(idx, 5)
        elif held >= self._span(CLICK_MIN_S, real_time):
            self._key_frame(idx, 1)
            self._key_event(idx)

    def _release_all_keys(self):
        for idx in list(self.keys_down):
            ent = self.keys_down.pop(idx)
            ent[1].cancel()
        self.long_sent.clear()

    def _span(self, seconds, real_time):
        return self.clock.real_to_virtual(seconds) if real_time else seconds

    async def _key_hold(self, idx, real_time):
        await asyncio.sleep(self._span(LONG_PRESS_S, real_time))
        if idx not in self.keys_down:
            return
        self.long_sent.add(idx)
        first = True
        while idx in self.keys_down:
            self._key_frame(idx, 4)
            if first:
                first = False
                if idx == 0:
                    was_off = not self.esp_on
                    was = self.state
                    self.event(0x02)            # long A (no row in states 4 and 5)
                    if (was_off and self.esp_on) or was == 2:
                        self.swallow.add(idx)   # the booting ESP does not see the release
                        return
                else:
                    if self.state == 4:
                        self._key_event(idx)
                    self._chord_check()
            await asyncio.sleep(self._span(REPEAT_S, real_time))

    def _chord_check(self):
        if set(self.keys_down) == CHORD_KEYS and CHORD_KEYS <= self.long_sent:
            if self._chord_task is None or self._chord_task.done():
                rt = self.keys_down[1][2]
                self._chord_task = asyncio.get_running_loop().create_task(self._chord(rt))

    async def _chord(self, real_time):
        await asyncio.sleep(self._span(CHORD_S, real_time))
        if set(self.keys_down) == CHORD_KEYS:
            self.log("nrf emu: B+C chord: reset sequence (state 2)")
            self.event(0x0A)

    async def click(self, idx, hold_s=0.1):
        """Scripted press (virtual time): ignored below 0.05 s, click below 1.19 s,
        release alone up to 1.26 s, hold from 1.26 s."""
        self.key_down(idx, real_time=False)
        await asyncio.sleep(max(0.01, hold_s))
        self.key_up(idx)

    # ---- status -----------------------------------------------------------

    def status(self):
        chans = {}
        for t, ch in self.channels.items():
            chans[str(t)] = {"state": ch.state, "pages": ch.pages,
                             "num": ch.sensor.num if ch.sensor else ch.req_num}
        return {
            "esp_on": self.esp_on,
            "profile": self.profile,
            "state": self.state,
            "external_power": self.external_power,
            "f0": self.f0_raw(),
            "battery_pct": round(self.battery_pct, 1),
            "battery_mv": mv_from_pct(self.battery_pct),
            "ant_silent": self.ant_silent,
            "kills": self.kills,
            "channels": chans,
            "known": sorted(self.known),
            "scanning": self.scan_until is not None,
            "keys_down": sorted(self.keys_down),
            "counts": dict(self.counts),
            "sensors": [{"type": s.devtype, "name": s.name, "num": s.num, "dropped": s.dropped}
                        for s in self.sensors],
        }
