# Device drivers and the C706 HAL

Code: `src/c706/devices/` (shared by the device and the simulator), `src/c706/hal/`
(`base.py` contract and helpers, `device.py` for the C706), `firmware/cmodules/c706gfx/mod_lcd.c`.
Protocol facts: `docs/hardware/c706.md`. Ported code names its c606-oss source file in its
header (GPL-3.0-or-later).

Evidence words used below: **c606-oss hw** = the behaviour was measured on a C706 (or C606)
by c606-oss and we port it unchanged; **public spec** = written from public ANT+ / NMEA
descriptions, never run against real hardware; **ours** = our own design, tested only on the
host. Nothing here has run on our unit yet.

## nRF link (`devices/nrf.py`)

Target: the stock nRF application **N74 1.156** (the owner's version); 1.142 is a regression
profile. Evidence word **companion spec** = docs/research/c706-companion-spec.md, offline
analysis of N74 1.142/1.156 (2026-12-28), **unverified on this unit's wire**. Decision record
261228-213904-41.

- **Framing.** `crc16_xmodem`, `build_frame`, `FrameParser` as in architecture.md. The CRC
  reproduces the vendor's precomputed panel-reset frame
  (`A5 0C 6F F1 02 10 E2 02 09 00 00 02 00 00 7A 3C`, **c606-oss hw**) and all 24 golden
  vectors of the companion spec §9 plus the 1.156 identity vector. The parser accepts sync A5,
  mark 6F, type 1..5, 5 ≤ N ≤ `max_n` (application limit `APP_MAX_N` 0x84; a loader trace
  needs `FrameParser(max_n=TRACE_MAX_N)`, never the runtime link) and a good CRC; anything
  else drops one byte and resyncs. A partial frame older than 250 ms (N74's 0x1000-tick
  assembly timeout) is dropped when the next bytes arrive and, with it, hold a whole candidate
  that is not a valid frame (`expired`). One they complete, or that is still too short to
  judge, stays (`late`): the parser's time is when the reader got the bytes, not when they
  crossed the wire (they wait in the UART ring while the event loop is busy), so a frame split
  between two reads around a stall is not lost (decision 261229-165547-80). **companion spec**,
  late rule **ours**
- **Reader statistics** (only while the sensor debug log is on, `rx_stats`): `rx_reads`,
  `rx_max_read`, `rx_max_pending` (the stream's `any()` after a read), `rx_max_gap` (ms between
  two reads); the log reads and resets the maxima once a second ([diag.md](diag.md) "Sensor
  debug log").
- **Phases.** `NrfLink.phase`: `unknown` → `app` (mode reply `24 01 echo 00 01 FF FF`, type
  04) → `reason` (valid reason reply) → `guard` (identity and F0 seen, or 1 s later) →
  `ready` (8 s after the last accepted reason); `loader` on a mode reply with mode 0. `alive`
  is True from `reason` on and False in `loader`; `ready()` (alias `ant_ready()`) is True in
  `ready`. A reason is accepted without the mode reply. A valid reason is exactly
  `E2 02 00 00 FF <reason LE16> FF`, type 04, reason 4 (state 3, charge screen), 6 (state 5,
  manual start) or 5 (accepted by N73 as manual); anything else is rejected and counted
  (`rejects["reason"]`, `rejects["ctrl"]`; the C606's type-05 `E2 02 01` ACK no longer makes
  the link alive). Identity (`01/01`, exactly 10 bytes) and F0 are validated on their own and
  accepted in either order, before or after the reason. **companion spec**
- **Handshake.** Mode query once, 50 ms, then power-on plus GNSS wake (`E2 02 07 .. 01`) every
  second until a valid reason; after ten tries the period doubles up to 30 s and after
  `HANDSHAKE_MAX_TRIES` (16, about 100 s) it stops (`handshake_gave_up`, `last_diag`); a later
  reason is still accepted. It returns at once when a reason was already accepted (a
  supervisor restart never repeats the exchange) or in `loader`. Retries after the first are
  skipped (`handshake_suppressed`) while ANT traffic arrived in the last 2 s or `radio_busy()`
  says links are live: every power-on exchange closes the nRF's ANT channels and BLE links
  (spec §5). `request_exchange(force=False)` is the only other way to ask for one and refuses
  while radios are active; `send()` logs a power-on request sent while radios are active.
  Late sensor or ANT frames never start a handshake. **companion spec**, retry policy **ours**
- **Exchanges and restarts.** Every accepted reason restarts the 8 s guard and, after the
  first, runs `add_restart_handler` callbacks `cb(solicited)` (the ANT manager drops its
  bindings). A reason more than 3 s after our last power-on request is a peer restart
  (`peer_restarts`, `last_diag`): the pending clock set becomes `invalidated` and key hold state
  is cleared. `exchanges`, `alive_ms` (first reason) and `reason_ms` (last) are kept.
- **Loader.** On a loader indication `send()` refuses everything except the mode query
  (`tx_refused`), `send_ant()`/`power_on()`/`set_rtc()` return False, the handshake stops,
  `loader_seen` and `last_diag` are set and `add_loader_handler` callbacks run. Nothing starts
  an update. A later mode 1 or reason leaves `loader`.
- **Identity.** `identity = {boot (p[1] bit 7), address (low 7 bits), node (LE16), manufacturer
  (LE16), config, hw, fw_raw (p[8], p[9]), version_k (100·p[9] + p[8]), version ("1.156")}`;
  `fw` keeps the older `(hw, p[8], p[9])` tuple for existing callers. Stock: node 0x4A,
  manufacturer 0x6B, version 1.156 (`... 38 0B`) or 1.142 (`... 2A 0B`).
- **Freshness.** `last_rx_ms`, `battery_ms` (`00/52`), `status_f0_ms` (`10/F0`), `rtc_ms`,
  `identity_ms`, `sensor_ms[subtype]`; `fresh(what, max_ms=None)` with `"link"` (3 s),
  `"battery"`, `"f0"` (5 s), `"rtc"` (3 s) or an F1 subtype (2 s). Values stay after silence;
  their age tells. `status_f0` is the raw byte (0 charging or full, 1 no charge; spec §6): its
  interpretation is power.py's.
- **Battery** `52 FF FF FF mV LE16 pct FF`, exactly 8 bytes, mV ≤ 5000 (`battery` telemetry
  only for pct ≤ 100). Reserved bytes other than FF are counted (`reserved_odd`), not
  rejected.
- **RTC.** Reports `53 FF ss mm hh day month0 year1900` (month zero-based, day masked to 5
  bits), type 04 or 05; a date that does not exist or a time below the stock minimum
  2025-04-01 05:35:38 UTC (`RTC_MIN_UNIX`, a never-set clock) does not reach `hal.clock`.
  `set_rtc(t)` sends type 02 `53 FF ss mm hh day month1 year1900` (month one-based) after the
  same minimum check and only when alive; `rtc_set_state` becomes `confirmed` when a report
  within 3 s matches (±2 s; `rtc_set_acked` when it was the one-shot type 05), `mismatch`
  when the type 05 shows another time, `unconfirmed` after 3 s without a match. Nothing in
  the app calls `set_rtc` yet. **companion spec**
- **Keys** `49 keyLo keyHi FF FF FF evtLo evtHi`, exactly 8 bytes, key = LE16 ≤ 4, event =
  LE16 − 0x8000 in {1 click, 2 double click, 4 hold/repeat, 5 release}; others are rejected.
  A 5 may arrive without a 4. `add_key_handler(cb)` handlers get a double click as two
  clicks (c706.input has no double-click action); `add_key_handler(cb, raw=True)` gets every
  code; `add_hold_handler(cb)` fires once per hold, on its first 4, for actions that must not
  repeat. `key_held`, `key_holds` per key. Releases survive a reader task restart (the parser
  and key state live in the link). **companion spec**; the replayed N74 timings (first hold
  ~1.26 s, repeats ~240 ms, 5 alone for 1.19–1.26 s presses) are not measured on hardware.
- **Sensors** (`F1`, lengths include page and subtype, exact): 00 magnetometer 10 bytes →
  `mag_raw` (three unsigned LE16) and `mag_otp` (2 bytes, as sent); 01 accelerometer 8 bytes
  → `accel_raw` (signed 14-bit counts, out-of-range rejected) and `accel` in g at the
  provisional `ACCEL_COUNTS_PER_G` 1024 (`accel_scale_verified` False); 03 temperature s16
  / pressure LE32, both ×100, 8 bytes → `temp_c`, `pressure_pa` and telemetry `temp`,
  `pressure`, `baro_alt` (standard atmosphere against `qnh_pa`, used by dem/baro.py), only
  when −40…85 °C and 30–120 kPa; 04 light u32, 6 bytes → `light_raw`; 0A thermistor s16
  centidegrees, 4 bytes → `ntc_c` (no telemetry channel). F1 02 (gyro) has no producer in
  N74: rejected (`rejects["sensor_gyro"]`), `gyro` stays an empty list and `gyro_available`
  False. Units are inferred (`sensor_verified` False). `sensor_stream` is True after any
  00/01/03/04 sample (the thermistor also comes in state 3). **companion spec**
- **Other pages.** `01/27` (address and name: identifying) and `01/25`/`26` (diagnostic files)
  are counted (`name_pages`, `diag_pages`), never logged or acknowledged. Unknown frames are
  logged as hex (first 50, 12 bytes), rejected ones too (first 30).
- **Commands.** `power_on`, `power_off`, `gps_power(v)`, `panel_power(v)`, `reset_panel()`
  (pulse, then 150 ms), `sensor_rate(fast)` (`E2 02 08`; in N74 it also gates the inferred 85 %
  charge limit, so the app does not use it), `set_rtc(t)`, `request_exchange(force)`. All
  return False when nothing was sent. `ctrl_frame(id, val)`, `POWER_OFF_FRAME`,
  `reason_frame(r)`, `identity_frame(p)`, `mode_reply_frame(m)` build frames without a link.
  `power_off()` is the last step of `c706.power.shutdown()` ([power.md](power.md)).
- **ANT guard in code:** `send_ant()` refuses (returns False, sends nothing) until phase
  `ready`, 8 s after the last accepted reason; `ready()` / `wait_ant_ready()` tell callers.
  The guard itself is **c606-oss hw** (C606); the companion spec keeps it for
  interoperability.

## ANT+ (`devices/ant.py`, `devices/ant_profiles.py`)

Manager (`AntManager(link, tel, root, clock, wheel_mm, log, profile=None)`): one live
channel binding per device type, a bounded transmit queue (50 ms between commands, 500 ms
after a close), the channel rules in "ANT channel handling" below. Telemetry with source
priority: a dedicated speed/cadence sensor beats a power meter's cadence or wheel speed
and an e-bike's own speed; power page 0x10 beats 0x12 beats 0x11; the lower source takes
over after 3 s of silence; an FE-C trainer's power and heart rate rank below a power meter
and a heart-rate sensor (decision 261230-231300-185). Device types with a decoder: 11 power,
17 trainer (FE-C pages 16 and 25), 20 light electric vehicle (an e-bike's system: `LightEV`, [ebike.md](ebike.md); the
stock nRF has no channel for the type by the offline analysis, see there), 34 shifting, 35
light (common pages only), 40 radar, 120 heart rate, 121 / 122 / 123 speed and cadence, 128
Di2. Log lines: every state change of a sensor; a search that keeps ending without its
sensor logs its first end and then one line an hour with the number left out
([diag.md](diag.md), decision 261230-182600-166). A sensor whose open the nRF never answers
(no status, no data, after two opens) is said once: "ant: E-bike: the nRF has not answered
an open for device type 20", and its detail row "Radio" says so.
**ours** for the priorities. While the sensor debug log is on (`slog`, [diag.md](diag.md)
"Sensor debug log") `handle()` gives it every frame before any check, and the channel
decisions below (open, close, connected, lost, ended, pulled in, teardown, pages sent, scans,
every `counts` key) go to it as events; `loop_lag_max` is the `run()` task's longest
oversleep of its 50 ms tick.

### ANT channel handling (stock N74 1.156; ANT agent, 2026-12-28)

Evidence: the companion spec (`docs/research/c706-companion-spec.md` §4, §8, §9; offline
analysis of N74 1.156, 2026-12-28), **unverified on hardware**. The C606 rules this replaces
("status 5 reopens forever", "a channel kept across an ESP reset is tracked", binding by the
status low byte) were **c606-oss hw** on a C606 and do not fit the C706's stock nRF.
Decision record 261228-212120-43.

Wire (type 2 from the ESP, type 4 from the nRF):

| frame | layout | handling |
|---|---|---|
| open / close `01/17` | `17 type numLo numHi trans action 19 00`, action 0 open, 1 close (type 0 closes all) | full 16-bit number; `19 00` is padding stock does not read |
| status `01/17` | `17 type numLo numHi trans status FF FF` | full number `p[2] \| p[3] << 8` and trans compared with the binding; another identity is ignored (`counts["id_mismatch"]`) |
| data `04/<type>` | 8 raw ANT bytes, no device number | belongs to the type's one live binding; Di2 arrives as `80` |
| scan `10/E1` | `E1 02 selector TL TH FF 00 00`, duration LE16, 0 stops | selector 00 wildcard, 80 secondary network, 22 shifting, else a type; duration at least 5 s (stock clamps) |
| scan result `10/F3` | `F3 03 type numLo numHi trans rssi flag` | flag 1, RSSI signed, type 01 listed as 80; number 0, trans 0 or 6, unknown types and flags rejected (`scan_bad`) |

Rules:

- **Link readiness.** Nothing is sent unless `NrfLink.ready()` (phase "ready"; on an older
  link `ant_ready()`, the 8 s guard), and nothing while `NrfLink.phase` is "loader". A refused
  send stays queued (`tx_refused`). The queue holds 24 commands; when full the oldest page to a
  sensor is dropped (`tx_dropped`), never a channel command.
- **Bindings expire** on every power-on exchange (`NrfLink.add_restart_handler`, else a change
  of `exchanges` / `reason_ms` / `alive_ms`), on the loader indication and when the link stops
  being ready: the stock exchange closes every channel and stops discovery (spec §5). Status
  and data before the link is ready are dropped (`early`); wanted channels are opened again
  when it is. Scan results are not expected to survive an exchange.
- **One binding per type.** Of several paired sensors of one type the first in
  sensors.json is *active*; the others are `standby` (shown as not connected, detail row
  "Channel: Used by …"). `activate()` (sensor manager `activate(id)`) closes the active one and
  opens the other. Data is never attributed to a standby sensor.
- **Open.** The binding starts when the open frame is sent. Data from then on belongs to it,
  also before status 3 (stock's schedule sends the first data frame first); status 3 confirms
  it. A status 3 for our full identity on a channel we have not opened in this epoch is
  adopted, not opened again; an open is never sent for a channel that is connected or
  searching. A wildcard binding (number 0) learns the full identity from status 3 and saves it.
- **Status.** 3 while tracking is counted (`dup3`), not a fresh sample. 4 with data younger
  than 3 s is a report (`report4`). In **1.156** (default) 4 is either tracking loss or a
  closed channel: on a connected channel with stale data it is a loss (the nRF searches;
  deadline 30 s), while opening or searching it means closed. In **1.142** (`profile`, or
  `NrfLink.identity["version"] == "1.142"`) 4 is only a loss and 5 is the close.
- **Closure is tracked apart from loss.** An intentional close (`forget`, re-pair, `activate`,
  `close_all()`) never reopens; its 4 (1.156) or 5 (1.142) only confirms it. A closed channel we
  did not ask for, an open with no status 3 or data within 30 s, or a search past its deadline
  reopens after a backoff of 1, 2, 5, 10, 30, 60 s (then every 60 s), capped at 3 s while the bike moves (speed above 1 m/s; a reopen scheduled further out is pulled in when riding starts). The cap covers at most 6 quick reopens per sensor until it is heard again, then the normal backoff resumes: on the owner's ride (2026-12-29) power showed "--" for a few seconds about every 20 s, which matches one ~15 s search plus 3 s, and an open search is suspected (not yet confirmed from the log) of costing the other channels messages. On the owner's C706 (2026-12-28) a search for a sleeping sensor ends after about 15 s. A connected channel with no
  data for 10 s (or 3 s after a status 4) counts as lost.
- **Scans** end on a terminator (flag 0 with any padding, an all-zero identity, or a frame
  shorter than 8 bytes; raw bytes kept in `scan_end_raw`), a type-0 status 4/5, a teardown, or the
  host deadline T + 1 s + 2 s, which also sends a stop. Results after the end are not listed.
- **Calibration** (`send_page` with `01 AA` / `01 AB` to the power meter): one request in
  flight per meter for 15 s or until an answer; `ant_bridge.calibrate()` sends once, never
  repeats after a timeout, and accepts only an answer that arrives after the request through the
  same sensor and the same binding (`bind_gen`). The spec's synthetic `01 AC … FE FF` decodes
  as success with offset −2 (tests). Radar, light and FE-C pages are passed on raw (`page_tap`);
  no control pages are sent to them.

Counters: `ant.counts` (`early`, `stray`, `id_mismatch`, `dup3`, `report4`, `bad_status`,
`stale_pages`, `tx_refused`, `tx_dropped`, `scan_bad`, `scan_late`, `scan_ends`, `teardowns`,
`cal_refused`). `ant.busy()` is True while a channel is open or opening or a scan runs (for
`NrfLink.radio_busy`).

Tests: `tests/test_ant_channels.py` (golden frames from spec §9, two HR straps sharing a low
byte, data before status, status 4 after close and after loss in 1.156 and 5 in 1.142, intentional
close, backoff, silent channel and search deadline, scan validation, terminators and deadline,
exchange teardown, host-only reset, fallback link and loader phase, queue bound, AXS page 02
repeat → one Function 2 press and the page-70 request for 0x52, Quarq zero / auto-zero payloads,
fresh-answer and no-repeat rules, raw radar/light/FE-C pages), `tests/test_ant_mpy.py` (the same
rules under the MicroPython unix port and CPython, identical results), and
`tests/test_devices_ant.py`.

Not verified: everything above against a real C706 wire. In particular the actual end-of-scan
payload, whether stock re-sends status periodically (H's 5 s duplicate status, unconfirmed),
the stock search timeout (unknown; hence the host deadlines), and AXS / Quarq / radar replies.

Decoders (all with rollover-safe deltas):

| type | pages | channels | evidence |
|---|---|---|---|
| 120 HR | toggle bit (paged vs legacy), every page HR + beat time/count, RR from page 4 or count +1, pages 2/3/7 | `hr`, `rr` (ms), `bat_hr` | page 4 / HR: c606-oss hw; RR and 2/3/7: public spec |
| 121/122/123 speed, cadence | event time / revolutions, 3 s stop -> 0, value held between events | `cadence`, `wheel_speed` (m/s), `wheel_revs` (cumulative), `wheel_mm` | c606-oss hw |
| 11 power | 0x10 (avg power from accumulated / events, balance, cadence), 0x11 wheel torque, 0x12 crank torque (each with its cadence byte when not 0xFF, else 0x12's from the event period; 0 after 3 s without an event: review finding 22d, decision 261230-231300-185), 0x13 TE/PS | `power`, `cadence`, `balance`, `torque_eff(_l/_r)`, `pedal_smooth(_l/_r)`, `wheel_speed` | 0x10 layout c606-oss hw; the rest public spec |
| 34 shifting | page 1 gears and totals, page 0x52 batteries per component; SRAM AXS pages 2-5, 0x4E/0x4F in `devices/axs.py` ([axs-controls.md](axs-controls.md)) | `gears` (front, rear, teeth when the drivetrain is set), `gear_counts`, `bat_shift`, `bat_axs_*`, `shift_batteries`, `shift_failures`, `bat_shift_v` | page 1 / 0x52 ported from shifting.c (vendor RE); the rest spec paraphrases |
| 128 Di2 | page 0 gears + %, 0x11 counts, request `80 08 FF 00 ..` every 10 s until counts known | `gears`, `gear_counts`, `bat_shift` | ported from shifting.c (vendor RE) |
| 40 radar | 0x30 / 0x31 targets: threat 2 bits, side 2 bits, range 6 bits x 3.125 m, closing speed 4 bits x 3.04 m/s | `radar` (count), `radar_range`, `radar_speed` (nearest; cleared with the last vehicle), `radar_targets` (shown by the radar bar, `ui/radar.py`, decision 261229-070000-46). The four targets of a page not heard for 3 s are dropped before the list is built (decision 261230-115800-123) | **public spec, byte layout untested** |
| 17 FE-C trainer | 16 general (speed 1/1000 m/s, heart rate with its source), 25 trainer data (cadence, power from accumulated / events, 0 after 3 s without an event) | `wheel_speed`, `cadence` (prio 1, below a dedicated sensor), `power`, `hr` (prio 0, below a power meter and a heart-rate sensor) | **public spec, untested** (decision 261230-231300-185) |
| 35 light | recognised; common pages only | — | — |

Common pages 0x50 / 0x51 / 0x52 fill `decoder.manufacturer`, `.model`, `.hw_rev`, `.sw_rev`,
`.serial`, `.batt_v`, `.batt_status` (`batt_text()`), `.op_time_s`. A sensor that numbers
several batteries in page 0x52 (both pedals of a power meter) shows the worst one (decision
261230-231300-185).

Shift events: `ant.add_shift_handler(cb)`, `cb(front, rear, front_changed, rear_changed)`;
the app passes them to the recorder's FIT gear-change events (telemetry.md).

Hooks for the sensor manager (c706.sensors, docs/design/ble.md):

```
ant.set_publisher(fn)     fn(sensor, ch, value, prio) gets every decoder value instead of the
                          priority rule above (wheel_revs_delta as it is); None restores it
ant.set_saver(fn)         fn() -> bool runs wherever the manager would save (pair, forget,
                          first-run import) instead of writing its own file; None restores it
```

### Pairing interface (for the UI)

```
ant.ready()                         ANT commands allowed (link phase "ready")
ant.scan(seconds=30, selector=0) -> bool   False before ready(); at least 5 s
ant.stop_scan()
ant.scanning, ant.scan_done, ant.scan_end ("terminator" | "status" | "deadline" | "stop" | "teardown")
ant.scan_results                    [ScanResult], strongest first, deduplicated by type/number/trans
  .dev_type .num .trans .rssi (dBm) .paired .label ("Heart rate") .name ("Heart rate 6898")
ant.pair(dev_type, num, trans) -> bool    / ant.pair_result(result)   replaces the active one
ant.activate(dev_type, num, trans) -> bool   give the type's channel to another paired sensor
ant.forget(dev_type, num=None, trans=None) -> bool   a standby sensor of the type takes over
ant.close_all() -> int              intentional close of every channel (shutdown)
ant.find(dev_type)                  the sensor that owns the type's channel
ant.sensor_list()                   [Sensor], paired first, then channels we did not open
  .dev_type .num .trans .paired .active .state ('idle' | 'searching' | 'connected' |
  'timeout' | 'standby') .label .name .pages .age_ms(now) .decoder
ant.set_wheel_mm(mm)                from profile.wheel_mm: for sensors without a size of their own
ant.set_wheel_mm(mm, type, num, trans)  one paired sensor's own size (0: the above);
                                    decision 261230-220000-173
ant.wheel_of(sensor)                the size that sensor's decoder uses
```

All calls return at once; commands go out through the queue. Persistence:
`<root>/c706/config/sensors.json`
`{"version": 1, "imported": true, "sensors": [{"type": 120, "num": 6898, "trans": 1}]}`,
written atomically; `num` is the full 16-bit number (no stored low-byte numbers exist: the old
status path never saved). On the first run (no file) the vendor's `<root>/CONFIG/sensor_list.json`
is imported once (ANT entries with `Switch` set, at most 8). The manager's `run()` task waits
for `ready()`, opens the active paired sensors, then pumps the queue and ticks once a second.

### Sensors over both radios (BLE agent, 2026-12-28)

The UI does not use this interface directly any more: `app.sensors` is
`c706.sensors.manager.SensorManager` (docs/design/ble.md, "Sensor manager"), one list of
ANT+ and BLE sensors. It keeps AntManager as the owner of the ANT+ channels and uses the two
hooks above: `set_publisher` (values go through one cross-radio priority rule, the same rules
as `_accept` plus "equal priority from another source does not take over") and `set_saver`
(sensors.json is now version 2 and also holds BLE sensors; ANT+ entries keep their version 1
keys, so `load()` above is unchanged). Calibration uses `BikePower.zero_request()` and
`send_page()` (AXS/Quarq work).

### Other sensor documents

| topic | document |
|---|---|
| BLE: `hal.ble` (Central over NimBLE), HR / Cycling Power / CSC profiles, the sensor manager over both radios, sensors.json v2, the sensor screens, the BLE emulator | [ble.md](ble.md) |
| SRAM AXS on ANT+ (device type 34 pages 1-5, 0x4E/0x4F, 0x52 per component), remote buttons (`c706.controls`), the AXS & power menus, Quarq calibration over ANT+ and BLE, the emulated groupset and Quarq | [axs-controls.md](axs-controls.md) |

## GNSS (`devices/gnss.py`, `devices/gnss_aid.py`)

- Baud probing 115200, 921600, 460800, 230400, 9600, rotating every 2 s until a sentence
  with a valid checksum; then fixed. **c606-oss hw** (115200 on the C706)
- Parser over a preallocated line buffer and field index arrays; RMC, GGA, GSA, GSV, GST, VTG
  from any talker; `$PAIR001` acks. With `trim` (the app) GLL, VTG and ZDA are turned off and
  GSV comes only while a view shows satellites or their count; the driver watches the output
  and sends its configuration again when the receiver lost it (decisions 261231-155600-198,
  -199; [gnss-view.md](gnss-view.md)). Channels: `lat`, `lon`, `gnss_alt`, `gnss_speed`,
  `heading`, `fix` (0 / 2 / 3), `sats`, `sats_view`, `hdop`, `pdop`, `vdop`, `fix_type`,
  `gnss_acc`, `ttff`, `utc`; `hal.clock.set_gnss(t, fix)`. The time is whole seconds as an
  int: the fraction of the RMC time is dropped, because a float32 epoch has 128 s steps
  (decision 261230-114500-119; until 2026-12-30 the parser added the seconds of day as a
  float, which put the clock, the nRF RTC set from it and FIT times up to 64 s off on the
  unit: external review finding 21d). Coordinates are computed in
  integers (`lat_e7`, `lon_e7`) because MicroPython floats are 32-bit (~0.4 m resolution in
  `lat`/`lon`). **public spec** (NMEA 4.11) for GSV signal ids and GST.
- Sky table `gnss.sky` (GNSS diagnostic view work, 2026-12-28): 64 satellites in preallocated
  arrays (system, number, elevation, azimuth, C/N0 on L1 and L5, used, last cycle), aged per
  GSV cycle; `sats_view` no longer adds a dual-band receiver's L1 and L5 lists; fix type
  (No fix / 2D / 3D / DGPS / RTK / DR), accuracy from GST or HDOP x 3 m, TTFF, `snapshot()`.
  `set_nmea_rate(kind, rate)` ($PAIR062; GST = 8 assumed, not sent by default). GSV every 5
  fixes, every fix while a sky view is shown, and its satellites parsed only then
  (`want_sky()`, `sky_on_demand`, decision 261230-110; verified on hardware 2026-12-30). Details,
  the assumptions about the AG3352Q's output and the diagnostic field:
  [gnss-view.md](gnss-view.md). **ours**, untested on the C706.
- **The reader survives exceptions** (reliability review 2 R14 and R4; external review 261230
  finding 07a). `reader()` catches an exception from `uart.read()` or `feed()`: the half
  sentence in the buffer is dropped, `read_errors` counts it, and it reads again after 100 ms
  (a `MemoryError` collects first). `feed()` catches an exception from parsing one sentence
  (`parse_errors`), so the other sentences of the same read are still parsed. Both keep
  `last_error` and log the first three of their kind and every 100th ("gnss: read error 1:
  OSError(5)"). `run()` starts the reader again if its task ever ends. Before, one exception
  ended the reader for good while `run()` carried on, with no position for the rest of the
  ride. Tests: `tests/test_gnss_reader.py`.
- `feed()` copies through a memoryview and `_num()` parses without a tuple: an epoch of 27
  sentences allocates 3.2 KB on MicroPython (was about 6.8 KB).
- `command(body)` waits for `$PAIR001,<cmd>,<res>` (1 = still processing; 4 s timeout),
  one command at a time; `assist_time(utc)` (PAIR590, refuses times before 2024),
  `upload_epo(set)` (32 x PAIR471, stops at the first rejection), `vendor_init()` (the
  vendor's 867/866/490/491 flow; not called by default), `wake()` / `hard_reset()` through
  the nRF. Wake from the vendor's RTC parking happens through NrfLink's GPS-on command.
- Power (battery review fixes, 2026-12-28): `park()` sends `$PAIR650,0` (backup mode, no ack)
  at power-off; `request_power_mode("normal" | "save")` makes `run()` send `$PAIR732,0|1`
  (adaptive low power) after the baud lock, `.power_mode` / `.power_mode_result` record the
  answer. Source: Quectel LC76G protocol spec V1.1 (2.3.46, 2.3.53). Untested on the C706;
  [power.md](power.md).
- `gnss_aid.select_gps(archive, utc)` validates the vendor A-GNSS archive and picks the
  newest valid 6-hour GPS set (ported from epo.c with its tests); `select_gps_steps()` is
  the same check as a generator that yields after each of the 60 sets. The vendor's binary
  0x4B0..0x4B2 packets are not implemented (format unknown).
- **EPO from the eMMC at start** (2026-12-28): `Gnss(..., epo_path=gnss_aid.epo_path(root))`
  (`<root>/c706/gnss/epo.bin`, the vendor archive as downloaded, about 168 KB, valid for
  15 days from its download day in 60 sets of 6 h). After the baud lock `run()` starts
  `assist_from_file()` as its own task: it does nothing once the receiver has a fix; waits
  (1 s steps, at most `EPO_WAIT_S` = 120 s) for a time, preferring `hal.clock` with a GNSS fix
  or network time, then the receiver's own RMC date and time without a fix (it keeps time
  while parked), then after `EPO_RX_TIME_S` = 20 s the nRF RTC; reads the file in 16 KB
  pieces and selects the set with a yield per set (unix port: 13 ms for the whole archive,
  so about 0.4 s on the S3 spread over 60 steps, estimate); sends `$PAIR590` only with GNSS
  or network time (the RTC can be over an hour off, c606-oss survey; the receiver's own time
  needs none), then the 32 `$PAIR471` records. `.epo_state` is one of "no file", "bad file",
  "expired", "fix first", "no time", "sent", "partial", "error"; `.epo_sent`,
  `.epo_expires`, `.epo_time` ("clock", "receiver", "rtc"). It never raises into the GNSS
  task. Whether the AG3352Q accepts `$PAIR471` without a `$PAIR590` first, and the effect on
  time to first fix, are **untested on the C706**. The file gets there over USB
  (`tools/c706push.py`) for now; a download task would write the same path. Tests:
  `tests/test_gnss_epo_file.py` (CPython and the unix port).

## Touch (`devices/touch_axs.py`)

AXS15231 at 0x3B: probe, firmware version (3 tries, > 0x12), ESD firmware enable; each poll
the 3-step handshake with preallocated buffers; record checksum, lift-off, 1:1 coordinates.
A poll fails on a bus error or a status other than 0x00 (nothing new) / 0x05; more than 56
failures in a row count as an ESD event (`esd_events`), as in c606-oss. No 0x05 for 10 s
(`STUCK_MS`; an idle controller sends a record about every 650 ms, measured on the owner's
C706, 2026-12-29) is a stuck event (`stuck_events`). Both call `on_esd`; on the device that sets
`hal.touch.fault` and `c706.main.touch_recover_task` resets the panel and touch through the nRF,
starts the LCD and touch again and redraws (at most once per 60 s, five times per boot; decision
261229-182000-83). A controller that did not answer the probe at start (`hal.touch.dev` None)
is probed again every 10 s by the same task, without the panel reset (external review 261230
finding 25f; it used to stay dead until the next start). **c606-oss hw**, cadence and stuck controller **verified on hardware
(2026-12-29)**, recovery untested. Note: the example
record in c606-oss-HARDWARE.md fails its own checksum rule (sum 0x54, logged 0x56); the code
follows c606-oss's working implementation (sum of bytes 0..13).

## LCD (`mod_lcd.c`)

`lcd.init()`, `lcd.flush(surface, x, y, w, h)` (blocking, 4 px rounding, returns ms as a
float), `lcd.backlight(level)` (LEDC 10-bit 20 kHz on GPIO10, timer 3 / channel 7 to stay
clear of `machine.PWM`), `lcd.display(on)`. i80 8-bit bus {4, 38, 5, 48, 6, 47, 7, 11}, DC 40,
WR 3, CS 2, RD 39 held high, 20 MHz, `swap_color_bytes`, INVOFF after init. Flushes copy
24-row bands into two 15 KB internal DMA buffers, one window per band, copy overlapping DMA
(decision 261227-232457-15). Compiled and linked in the firmware build of 2026-12-27; not run.

## HAL (`hal/base.py`, `hal/device.py`)

`base.py`: the contract as a docstring, `round_rect`, `UtcClock` (GNSS fix > network (6 h) >
RTC + learned GNSS offset > GNSS date without fix; port of utc.c; every time an int of whole
seconds, the setters convert what they are given: decision 261230-114500-119), `ByteStream`,
`NullHAL`. `device.py`: UART streams (nRF UART2 42/41, GNSS UART0 1/0, asyncio
`StreamReader`), display (PSRAM surface + `lcd`), touch, clock, eMMC at `/sd` via
`machine.SDCard` + `VfsFat` at 40 MHz with 20 MHz fallback, never formatted (decision
261227-232436-15), GPIO43/44 high, `hal.ble` = `make_ble(root)`: `c706.ble.central.Central`
over `bluetooth.BLE()` with bond keys in `<root>/c706/config/ble_secrets.json`, radio off until
the sensor manager starts it, `None` without a `bluetooth` module (ble.md). **untested on the
C706**

UART RX rings (`NRF_RXBUF`, `GNSS_RXBUF` in `device.py`; internal RAM, outside the GC heap)
are sized to ride out a 4 s stall of the Python side (a long GC, a map redraw, a FIT write) at
the worst expected byte rate, plus 50 % (review 261228-performance M3). **ours**, rates from
the sources above, not measured on a C706:

| port | worst rate | 4 s | ring | TX |
|---|---|---|---|---|
| nRF, UART2 115200 | about 1.0 KB/s (8 ANT+ sensors at 4 Hz in ~20 B frames, sensor stream 5 Hz, battery 3.3 Hz, scan bursts); with the N74 rates of the companion spec about 1.6 KB/s (axes 2 × 20 Hz, baro 10 Hz, light 9.5 Hz ≈ 1.0 KB/s plus ANT), 2.7 KB/s after `sensor_rate(True)` | 4 KB (6.5 KB at N74 rates) | **6 KB** (short at N74 rates: open) | 1 KB |
| GNSS, UART0 | about 2.0 KB/s at 1 Hz with every GSV (1.1 KB/s with the default sentence set; review estimate) | 8 KB | **12 KB** | 1 KB |

Before: 1 KB and 4 KB, which held only 2 to 3.5 s. The two rings cost 13 KB more internal RAM.
A ring that overflows drops bytes: the nRF parser resyncs on the next A5 and loses a frame
(keys travel on this link too), the NMEA parser drops the sentence with a bad checksum.
The app does not log `FrameParser.dropped` / `bad_crc` yet (the self-test's nrf step reports
them).

Boot order in `await hal.start(link)` (with `link.run()` already a task): wait up to 1.5 s
for the nRF -> panel reset `E2 02 09 .. 02` + 150 ms -> `lcd.init()` -> touch init; the
backlight comes on after the first flush, at the level the app set before (the user's
setting), or `BACKLIGHT_DEFAULT` when it set none (battery review H1). Optional power members
(not in the base contract): `cpu_pm(max, min)` and `usb_host()` through the device-only
`c706sys` module, `power_off_now()` / `park_gnss()` for the path without the app
([power.md](power.md)). **REPL key:** holding **key B** (index 1, the free
lower-left key) so that the nRF reports a long press within 3 s after it first answers calls
`c706_boot.request_repl()` and resets; the next boot stays in the REPL. The app calls
`device.mark_ok()` (→ `c706_boot.mark_ok()`) once running. RTC memory is left to c706_boot.

## Tests

`tests/test_devices_{nrf,ant,gnss,touch,hal}.py` (CRC check value, vendor frame, captured
frames, resync, the 8 s rule across the ticks wrap, handshake, every decoder with rollover,
pairing flow and persistence, the publisher / saver hooks, NMEA with published checksums, baud
probing, PAIR590 / PAIR471 / EPO selection ported from c606-oss's C tests, touch handshake
against a fake I2C, clock priorities) and `tests/test_devices_mpy.py`, which runs one scenario
under the MicroPython unix port (32-bit floats) and CPython and requires identical results.
62 tests, < 1 s. `device.make_ble()` is tested in `tests/test_ble_hal.py`.

nRF link against the companion spec (nrf agent, 2026-12-28): `tests/test_nrf_golden.py` (the
24 §9 vectors and the 1.156 identity vector checked against the spec text, the spec's own
offline check: CRC, `build_frame` round trip, bytewise feed, every two-part split (406),
corrupt CRC, concatenated stream; every payload bit flip rejected, noise between frames, the
250 ms partial-frame timeout, application vs trace length limit, and NrfLink's reading of every
nRF→ESP vector) and `tests/test_devices_nrf.py` (phases across the ticks wrap, reason without
mode reply, identity/F0 in four orders, invalid reasons, identity layout and boot flag, loader
indication, handshake retry bound, no repeat once alive, retries skipped during ANT traffic,
late packets, exchange and peer restart, exchange refused while radios are busy, freshness,
RTC month conventions, minimum time, leap day, set confirmation / mismatch / unconfirmed,
key LE16 and event codes, double click, hold handler, release across a reader task restart,
sensor subtypes and lengths, baro plausibility and telemetry, per-subtype freshness, name and
diagnostic pages kept out of the log; the C606 captures stay as a separate fixture). 45 tests,
about 1 s. `tests/test_devices_mpy.py` covers phases, identity, F0, sensors and the double click
under MicroPython.

## Not done

- FE-C control (resistance, simulation) and pages other than 16 and 25; BLE FTMS
  (docs/design/ble.md); light control, radar head-unit pages; the crank torque frequency page
  0x20 (SRM: power needs the offset from calibration).
- IMU stream verification on the C706: accelerometer counts per g and axis signs, magnetometer
  OTP use and alignment, light units, pressure filter start-up (spec §7). Nothing calls
  `set_rtc` yet (a GNSS-to-nRF clock sync would). The nRF RX ring is short for the N74 sensor
  rates (table above). `c706.input` has no double-click action (a 2 arrives as two clicks).
- auto GNSS hard reset, EPO binary packets.
- GNSS: L2 / E5b / B2I / B3 / E6 signals are not kept in the sky table (gnss-view.md).
- IDF FATFS mount in C (planned if map reads are slow, decision 261227-232436-15).

## Bring-up checklist (when the owner's C706 arrives)

1. **Boot and REPL:** flash, watch the USB-Serial-JTAG console; Ctrl-C window works; key B
   held after power-on reboots into the REPL. Reset: the N74 chord is B+C (~4.4 s, then long
   A); the manual's forced restart is both bottom keys for 20 s (companion spec §5). Record
   which keys those are physically and what each does.
2. **nRF:** log shows "power-on reason 6" (manual start; 4 from the charge screen), the mode
   reply, "identity ... version 1.156" and F0; `link.rejects` stays empty; battery mV / %
   plausible and once a second; RTC frames set `hal.clock` (compare with real UTC); try
   `set_rtc()` and check `rtc_set_state` becomes "confirmed" and the next report is type 05.
   Press each key: click, hold (first 4 after ~1.26 s, repeats ~240 ms), release (5), a
   1.2 s press (5 alone?), a fast double tap (two 1s or one 2?).
3. **Panel:** after `reset_panel()` + `lcd.init()`, a full-screen colour test pattern; check
   colours (byte swap) and that 4-px windows draw where expected. Time
   `lcd.flush(s, 0, 0, 320, 480)` (expect ~16-20 ms) and a 40 x 40 flush.
4. **Backlight:** levels 0, 100, 716, 1023 visibly differ; no flicker at 20 kHz.
5. **Touch:** fw version > 0x12 logged; corners read about (0, 0) and (319, 479); check the
   record checksum rule (sum of bytes 0..13) against live records; watch `bad` / `esd_events`.
6. **eMMC:** mounts at 40 MHz (else 20 MHz; else enable the SDMMC internal pull-ups in a board
   patch); list `/sd`; write and read back a 10 MB file; measure sequential MB/s and 50
   random 8 KB reads in a 200 MB file (decision 261227-232436-15 threshold ~2 ms each).
7. **GNSS:** "NMEA at 115200 baud" within a minute of the nRF GPS-on; outdoor fix;
   `fix`, `sats`, `hdop`, `utc` sane; RTC offset learned. Try `assist_time()` after a network
   sync (expect `$PAIR001,590,0`). Log a minute of raw NMEA outdoors and indoors: GSV signal
   ids (L1 / L5), whether GST appears and whether `set_nmea_rate(8, 1)` turns it on, what
   GSV says with nothing in view; compare `gnss.snapshot()` with the log (gnss-view.md).
8. **Sensor stream:** in the full run (state 5), F1 00/01 at ~20 Hz, 03 at ~10 Hz, 04 at
   ~9.5 Hz, 0A once a second, no 02; `link.rejects` has no `sensor_len`. Six static poses for
   `accel_raw` counts per g and signs (set `ACCEL_COUNTS_PER_G`); a known pressure for
   `pressure_pa`; a reference thermometer for `temp_c` and `ntc_c`; dark / daylight
   `light_raw`.
9. **ANT+:** confirm nothing is sent before the link is ready; scan finds a strap and the
   number in the list matches the strap's full number; capture the actual end-of-scan payload
   (`ant.scan_end_raw`); pair, reboot (ESP only): the exchange closes the channel and the manager
   opens it again after the guard; walk out of range and back (loss, status 4, reopen backoff);
   forget closes it and nothing reopens; check whether status repeats every 5 s. Then a power
   meter (0x10 balance, 0x12/0x13 if it sends them), speed/cadence, and any radar (verify the
   0x30/0x31 layout against a real Varia before trusting it).
10. **GPIO43/44:** check nothing misbehaves with them driven high; if in doubt build with
    `DeviceHAL(aux_high=False)` (c606-oss does not drive them on the C706).
11. **F0 status byte:** log it (with `status_f0_ms`, mV, % and the cable state) while plugging
    and unplugging the charger, charging, full, and with a charger but no USB host
    ([power.md](power.md)).
