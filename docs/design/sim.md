# Simulator

The desktop simulator runs the unchanged app package (`src/c706`) on CPython against a
simulated HAL. The nRF coprocessor and the GNSS receiver are emulated at the byte level:
the app's own frame parser, ANT+ decoders, key handling and NMEA parser see the same bytes
as on the C706. A ride tape drives the world (position, speed, heart rate, power, cadence,
temperature, altitude). The screen is the real C drawing core built for the host
(`build/host/libc706gfx.so`, decision 261227-231500-01).

## Running it

```
tools/sim.sh                                   # builds the host library, then the browser UI
                                               # on http://127.0.0.1:8000/
tools/sim.sh --tape ride.fit --speed 10        # replay a FIT (or .gpx, or a .jsonl tape)
tools/sim.sh --radar --gnss-dropout 600:30     # add a rear radar (the radar bar shows its cars),
                                               # lose GNSS at 10:00 for 30 s
tools/sim.sh --gnss-condition 300:120:urban    # urban canyon from 5:00 for 2 minutes
tools/sim.sh --quarq                           # the ANT+ power meter is a Quarq
tools/sim.sh --no-axs --ble-sensors ''         # no AXS groupset, no BLE sensors
tools/sim.sh --headless --duration 300 --screenshot-every 60 --out /tmp/shots --script "10:C"
.venv/bin/python -m sim.run --help             # every option
```

Without `--tape` a synthetic 60-minute ride is generated. The simulated eMMC is
`sim/workdir/sd` (gitignored; `--workdir` picks another). On first start the simulator
writes the vendor's `CONFIG/sensor_list.json` there listing the emulated ANT+ sensors, as a
C706 coming from the vendor firmware has it, so the app pairs them on its first run
(`--no-paired-sensors` skips this).

The world by default (`sim.world.Simulator` arguments in brackets): ANT+ HR, power and
speed/cadence for the fields the tape carries, an SRAM AXS groupset when the tape has speed
(`axs=True`; paired through the vendor list; `--no-axs`), and three emulated BLE sensors, HR,
power and speed/cadence (`ble_sensors=("hr", "power", "csc")`; discoverable, not paired: pair
them in Sensors -> Search; `--ble-sensors hr,power` picks, `--ble-sensors ''` none). `--quarq`
(`quarq=True`) makes the ANT+ power meter a Quarq (crank torque pages, zero offset answers).
`hal.ble` exists whatever the flags (an emulated radio, empty without BLE sensors).

### Browser page

- The screen at 1x or 2x, drawn from screen rectangles as the app flushes them; the
  backlight level dims it.
- Keys A..E around the device outline. Positions follow published photos of the C706 (three
  keys on the left edge, two on the bottom edge either side of the USB-C port) and the
  vendor key map (B is "the button at the lower left corner"); A is top left. The order of
  D and E on the left edge is a guess (E above D, as up above down in menus).
- Keyboard: a b c d e or 1-5; Esc = A, Space/Enter = C, Right/Down = D, Left/Up = E; p
  toggles the tape; `[` `]` `\` = AXS Function 1 / 2 / 3 single press, with Shift a long
  press, with Alt a double press (by key position, so other keyboard layouts work too).
  Mouse on the screen = touch (press, drag, release).
- Tape: play/pause, speed 1x-60x (scales all time, see below), seek slider.
- Sensors: drop HR, power, speed/cadence, radar; GNSS signal on/off; GNSS sky (clear, urban
  canyon, tunnel), cold start and a line with the emulated sky; battery level.
- BLE sensors: a checkbox per emulated BLE sensor (present / away, with its state:
  advertising, linked, away); built from the status, so it lists what the world has.
- AXS remote: Function 1, 2, 3 x single, double, long (greyed out without a groupset).
- Screenshot (PNG of the panel), restart app (soft reset), hardware reset (as the B+C chord
  followed by a long A: ANT reset and app restart), power off / power on.
- Status: app, virtual time and UTC, panel, nRF frame counts, ANT channel states, BLE
  peripherals and links, GNSS state, UART overruns; the app's traceback if it crashed; the
  simulator log.

WebSocket controls added for these (protocol in `sim/server.py`):
`{"t":"bledrop","kind":"hr|power|csc|all","on":bool}` -> `Simulator.ble_drop()`,
`{"t":"remote","fs":1..8,"kind":"single|double|long"}` -> `Simulator.remote_press()` ->
`NrfEmu.remote_press(fs, kind)`, and `{"t":"gnss_condition","kind":"clear|urban|tunnel|cold"}`
-> `Simulator.gnss_condition()` -> `GnssEmu.set_condition()`. The status message has `ble` (`Radio.status()`) and `axs`
(whether the world has a groupset).

### Headless mode

`--headless` runs without a server, as fast as the CPU allows (unless `--speed` is given),
for `--duration` virtual seconds. It writes `shot-<sec>.png` every `--screenshot-every`
seconds, `final.png` and `summary.json` (the status above plus the log) into `--out`, and
exits 1 when the app crashed. `--script` feeds input at virtual times:
`"10:C,65:A:1.0,120:tap:160:240,200:swipe:300:200:20:200,300:drop:hr,400:gnssloss,500:pause"`
(key click, key held 1 s, tap, swipe, sensor drop / `restore`, `gnssloss` / `gnssok`,
`pause` / `play`), `bledrop:hr` / `blerestore:hr` (or `all`), and `axs:<fs>[:kind]`, an AXS
button press (`axs:2` = Function 2 single, `axs:1:long`; a bad item is logged and skipped),
and `gnss:clear|urban|tunnel|cold`, the live GNSS condition.
`summary.json` also has the `ble` and `axs` sections of the status.

## How it works

```
 tape (JSONL) -> TapePlayer --sample()--> NrfEmu ----frames----> Wire --> hal.nrf_uart  --> app
                     |                     ^  ANT+ pages (ant_pages)       hal.nrf_uart.write -> NrfEmu
                     +------------------> GnssEmu ---NMEA----> Wire --> hal.gnss_uart --> app
 browser <-WebSocket-- Server <-- Panel.gram <-- hal.display.flush(x, y, w, h) <-- app
          --keys-->    NrfEmu.key_down/up      --touch--> hal.touch
```

| file | role |
|---|---|
| `sim/clock.py` | `SimClock` and the virtual-time asyncio loop (decision 261227-232530-16) |
| `sim/streams.py` | `Wire` (one UART direction: 8N1 timing at the baud rate, 4 KB receive buffer with overrun count, garbled bytes on a baud mismatch) and `SimUart` (the HAL's byte stream) |
| `sim/hal_sim.py` | `SimHal`, `Panel` (panel memory, module power, backlight), `SimDisplay`, `SimTouch`, `SimHalClock` |
| `sim/nrf_emu.py` | nRF coprocessor |
| `sim/ant_pages.py` | ANT+ sensors: HR, power, speed/cadence (121, or 122 + 123), radar, SRAM AXS groupset, Quarq (axs-controls.md) |
| `sim/ble_emu.py` | BLE radio (`bluetooth.BLE` stand-in under `hal.ble`) and HR / power / speed-cadence peripherals (ble.md) |
| `sim/gnss_emu.py` | Airoha AG3352Q: NMEA and `$PAIR` |
| `sim/tape.py`, `sim/synth.py`, `sim/ingest.py` | ride tapes, the synthetic ride, GPX/FIT import |
| `sim/world.py` | `Simulator`: builds and wires everything, runs and restarts the app |
| `sim/server.py`, `sim/web/` | browser front end (decision 261227-232531-16) |
| `sim/run.py` | command line, headless mode, input scripts |
| `sim/demo.py` | stand-in app used when `c706.main` cannot be imported (`--app demo`) |
| `sim/png.py` | RGB565 to PNG, standard library only |
| `sim/testing.py` | helpers for the tests |
| `sim/replay*.py` | real-ride replay, faults, checks, synthetic rides (replay.md) |

### Time

All time is virtual (`sim/clock.py`): the asyncio loop, `c706.compat.ticks_ms()` and
`utc_now()` (patched at app boot, restored at shutdown), `hal.clock`, the nRF RTC frames,
NMEA times and the tape position. The speed control scales all of it, so at 60x the app
sees a minute pass every second, with timers in the right order. UTC at start is the
tape's `start_utc` (`--real-utc` uses the wall clock). Headless max-speed mode jumps from
timer to timer: 600 s of ride with the real app and four ANT sensors took 1.6 s and 46 MB
(measured 2026-12-27 on the development machine). Key hold timing from the browser is
measured in wall-clock time, so a human click stays a click at 60x.

### HAL

`SimHal` has the members of `c706/hal/base.py`: `board = "sim"`, `safe_mode = False`,
`ble` a `c706.ble.central.Central` over the emulated radio (`SimHal.radio()`, one per
simulator, kept across reboots; the `Central` is rebuilt after each reboot from the freshly
imported `c706`, as the device starts a fresh stack), `net` a `SimNet` (the hotspot's access
point on loopback: the web app on `127.0.0.1:8706` in the browser mode, `--wifi-port`; no DNS
responder; [wifi-admin.md](wifi-admin.md); and the station calls of the map installer: a
scan finds `SimNet.networks`, a join with the right password "connects" and downloads then use
the host's network, [map-install.md](map-install.md)), `storage_root` always set. `await hal.start(link)` does what the device
HAL does: a bounded wait (1.5 s) for the nRF, the panel reset pulse through it
(`link.reset_panel()`), then the display is ready; the backlight (716 unless given) is
switched on after the first flush. Flushes before `start` are dropped (counted as
`not_ready`), a backlight level set before it is kept for after the first flush, and
`display.power(on)` darkens the glass without losing the panel memory. `hal.clock.utc()`
always returns an int from the virtual clock; `set_rtc`, `set_gnss` and `set_net` are
recorded only, since the emulators already send that same time.

### The app

`Simulator` imports `c706.main` and awaits `run(hal)` if it is a coroutine function,
otherwise `main(hal)` (today `run` wraps `asyncio.run(main(hal))`). Every task the app
creates is tracked (context variable + task factory), so a soft reset (`hal.reset()`), a
nRF reset (B+C chord, then long A) and power off/on cancel the app and start it again with
freshly imported `c706` modules, as a reboot would. The emulators keep running across
those resets, as the nRF does (it keeps its ANT device list and battery state).
`hal.reset()` raises `sim.hal_sim.SimReset` (a `BaseException`) to unwind the app.

### nRF emulator

Frames are built and parsed with `c706.devices.nrf.build_frame` / `FrameParser`. The
emulator follows the stock nRF application as the companion spec describes it
(`docs/research/c706-companion-spec.md` §§4-8, offline analysis of N74 1.142/1.156,
2026-12-28; **unverified on hardware**). `NrfEmu(profile="1.156")` is the default (the
owner's version); `profile="1.142"` differs in the identity bytes (`... 2A 0B`), the order
identity-before-F0 in the exchange, status 5 for a closed channel, and no power state 6.
Decision record 261228-213904-41.

Power states: `power_state` 5 (full run, default) or 3 (external-power start: charge
screen, reason 4, no full sensor init); 1 standby (ESP off), 2 reset sequence, 4 reduced
power, 6 (1.156) pending reduced power. The UART runs in states 3 and 5 only. `NrfEmu.state`,
`events` and `transitions` record them.

nRF to ESP (type 04, stock `FF` padding): the **second tick** sends the RTC report
`53 FF ss mm hh day month0 year1900` (`rtc_offset_s` runs it off true UTC, `rtc_valid = False`
reports a never-set RTC dated 2000; replay.md), in states 3 and 5 the battery `52 FF FF FF mV
pct FF` (percent drains, default 4 %/h, mV from a Li-ion curve) and the thermistor `F1 0A`
(whole degrees ×100). `F0 02 <raw> FF ..` only on the exchange, charger events and
`E2 02 08`. In state 5 the sensors run at their own rates: `F1 00` magnetometer (10 bytes,
raw unsigned axes from the heading, synthetic OTP `12 34`) and `F1 01` accelerometer (8 bytes,
14-bit counts at the provisional 1024 per g, from speed changes and road vibration) at
~20 Hz (~50 Hz after `E2 02 08 .. 00`, back with `.. 01`), `F1 03` temperature / pressure
(×100, truncated; pressure from the tape's altitude through the inverse of the app's
standard-atmosphere formula, `--qnh`) at ~10 Hz, `F1 04` light (6 bytes) at ~9.5 Hz. No
`F1 02` (no gyro producer in N74). Keys `49 <key LE16> FF FF FF <event + 0x8000 LE16>`: click
on release (presses under 50 ms ignored), first hold 4 at 1.26 s then every 240 ms, 5 on
release, 5 alone for a 1.19–1.26 s press; no double-click event is generated.

ESP to nRF: the mode query `24 01 ..` gets `24 01 <echo> 00 01 FF FF` (application; the
emulator never produces a loader response, and ignores the handoff `24 00` and the diagnostic
pages `25`/`26`). Power-on `E2 02 00 .. 01`, of either request type, runs the **exchange
every time**: it closes every ANT channel and the scan, then sends the reason (4 in state 3,
6 in state 5), F0, the identity `01 01 4A 00 6B 00 FF 00 38 0B` (1.156) and a synthetic page
`27` (zero address, name "74_0"); no type-05 ACK. Power-off (`.. 00`) switches the ESP off
(state 5 → 1; hold key A ~1.3 s to start it, refused at ≤ 5 %); `.. 03` enters reduced power
(5 → 6 → 4 after 1 s in 1.156, 5 → 4 in 1.142; a key brings state 4 back to 5). GNSS power
(`E2 02 07`: 0 off, 1 wake, 2 rail cycle), display module power (`E2 02 09`: 0 off, 1 on, 2
reset pulse; flushes in the 120 ms after a reset pulse are dropped and counted), clock set
`00/53` (month one-based; refused below 2025-04-01 05:35:38 or for a date that does not exist;
the next report is type 05 and one second ahead), ANT channel open / close (action byte 0 /
1; type 0 closes all), ANT scan `E1 02 selector T` (selector 00 any, else a device type; at
least 5 s, number 0 and trans 6 skipped, type 01 listed as 80; results until T + 1 s, then the
terminator `scan_terminator` (default `F3 03 00 ..`; an exchange stops the scan without one) whose real payload is not
known), pages sent to sensors (a power meter answers a calibration request `01 AA` with
`01 AC`).

Charger (spec §6 table): `set_external_power(on)` and `charger_field` (1/2 charging, 3 full,
0 idle, None a failed read), `charge_permission`. One charge sample per second while powered:
field 1/2 → raw 0; field 3 → raw 0, internal state 2 after more than 60 samples; field 0 →
raw 1 below 99 % (so raw 1 while plugged in), a failed read → raw 0 with permission. A cable
event reports F0 at once with the cached state, the next sample corrects it (unplug: 0 then 1).
In state 3 an unplug shuts the outputs (ESP off, state 1); in state 1 a plug starts state 3
(ESP on, reason 4).

Reset (spec §5): B+C held, ~2.93 s after both report a hold, enters state 2 (UART stopped);
a long A then resets the nRF, modelled as ANT reset, state 5 and `on_hw_reset` (the simulator
restarts the app). Holding all five keys does nothing. The manual's 20 s forced restart is
not modelled. The browser's "Hardware reset" button keeps restarting the app with an ANT reset.

ANT: a channel tracks 1.5 s after it is opened when a matching sensor exists (device number 0
= wildcard); the first data page goes out before status 3 (stock schedules the status, sends
data directly). Status `17 type numLo numHi trans st FF FF`: 4 when the sensor goes quiet
(RX fail, the channel searches again; pages stop), data then 3 when it comes back, and after
the search timeout (25 s, not established for N74) the channel closes with 4 in 1.156 or 5 in
1.142, as does a host close. An open on a tracked channel answers 3 and keeps tracking; an
open on a searching channel is ignored.

C606-derived options (c606-oss hardware notes on a C606): `kill_window_s` (`--kill-window`,
default 7 s): a channel opened that soon after a power-on exchange is killed at the next 5 s
tick, and the second kill (or a close inside the window) silences the ANT stack until a
hardware reset; the app's 8 s guard avoids it (tested). `periodic_status=True`: every 5 s a
status 4 for every known channel (off by default; unconfirmed for N74).

### ANT+ pages

| sensor | device number | pages |
|---|---|---|
| HR (120) | 12345, trans 1 | page 4 (previous/last beat time, beat count, HR), toggle bit every 4 messages, background pages 2/3 at messages 64..67 of every 68 |
| power (11) | 2001, trans 5 | 0x10 (event count, cadence, accumulated and instantaneous power); 0x50/0x51 every 121st message |
| speed/cadence (121) | 3001 | combined page, wheel 2.105 m |
| cadence (122), speed (123) | 3101, 3201 | page 0 plus background 1/2/3, with `--separate-speed-cadence` |
| radar (40) | 4001 | 0x30/0x31 targets: synthetic cars every ~45 s closing at 3..14 m/s (above 10 m/s "fast"), with `--radar`; the app's radar bar shows them (`tests/test_sim_e2e.py`); byte layout from public descriptions of the profile, not checked against a real radar |

Event times and revolution counts are integrated from the tape at the sensor's channel
period and wrap as on the wire. Sensors exist only for the fields the tape carries.

### GNSS emulator

Starts parked (as the vendor firmware leaves the module) until the nRF wake command
(`--gnss-awake` skips this), first sentences `--gnss-wake-delay` (1 s) after waking, first
fix after `--gnss-fix-delay` (8 s). At 1 Hz, aligned to UTC seconds: `$GNRMC`, `$GNGGA`,
one `$GNGSA` per constellation (with the NMEA 4.10 system id), GSV per talker and signal
(L1 and L5 lists with signal ids) and `$GNGST`. Without a fix RMC has status V and empty
position fields.

The sky is computed each epoch from circular orbits: GPS 32 satellites in 6 planes (55 deg,
26 560 km), GLONASS 24 in 3 planes (64.8 deg), Galileo 24 in 3 planes (56 deg), BeiDou 24
MEO + 3 IGSO + 4 GEO, QZSS 3 inclined geosynchronous + 1 GEO. Phases are fixed at
2026-01-01, so pass times are not the real ones; counts, geometry and motion are. Over
Oakham it lists about 37 satellites above 5 deg (11 GPS, 9 GLONASS, 9 Galileo, 8 BeiDou),
over Tokyo about 43 with QZSS. C/N0 = 27 + 21 sqrt(sin el) dB-Hz plus a per-satellite bias
of -2..+2 dB and AR(1) noise (sd 0.8 dB); L5 about 2 dB below L1, on GPS IIF / III
satellites, all Galileo, BeiDou-3 and QZSS. Used in the fix: elevation >= 10 deg and C/N0
>= 28. PDOP / HDOP / VDOP from the used satellites (one clock); 3 used = 2D. Position noise
HDOP x 2.5 m (dual band; 4 m single band), GST from the same numbers. Acquisition brings
satellites in strongest first; after a cold start elevation and azimuth stay empty until
the fix.

Conditions, scripted by tape time with `--gnss-condition START:DUR:KIND` (repeatable;
`GnssEmu(conditions=[(start, duration, kind)])`, `Simulator(gnss_conditions=...)`) or set
live with `Simulator.gnss_condition(kind)` -> `GnssEmu.set_condition`:

- `urban`: below 40 deg only satellites within 25 deg of the street axis (the rider's
  heading) are in line of sight; half of the others are not tracked, half come in 12 dB
  weaker by reflection and are not used; position noise x3.
- `tunnel`: no signal; satellites are listed without C/N0 for 10 s, then GSVs are empty; a
  hot start 1.5 s after the signal returns.
- `cold`: a cold start (almanac and fix lost) at START, TTFF = `--gnss-fix-delay`.
- `clear` (live only; `open` in `set_condition`): back to open sky (a scripted window still
  applies).

Dropouts (`--gnss-dropout START:DUR` in tape seconds, or the GNSS toggle) remove all
signals; the fix comes back 1.5 s after the signal (hot start). The browser page has a "GNSS
sky" choice (Clear sky / Urban canyon / Tunnel) and a "Cold start" button
(`{"t":"gnss_condition","kind":"clear|urban|tunnel|cold"}`) with a one-line summary of the
emulated sky (fix, used / in view, HDOP, PDOP); scripts use `gnss:urban`, `gnss:clear`,
`gnss:cold`. The status has `gnss.condition` and `gnss.sky` (fix, used, in view, DOPs).
Details and tests: docs/design/gnss-view.md.

`$PAIR` commands are acked with `$PAIR001,<cmd>,0`; handled: 002/003, 004-007 restarts, 021
version, 050 fix interval, 062 per-sentence rate (`$PAIR062,8,n` for GST), 066
constellations (five systems), 650 park, 864 baud rate (the ESP then has to follow with
`set_baud`; until it does, it reads garbage). Bad checksums are ignored.

## Ride tapes

JSONL. First line a header, then one object per sample:

```
{"v":1,"kind":"c706-tape","name":"synthetic loop","source":"synth","start_utc":1782028800.0,"meta":{...}}
{"t":0.0,"lat":52.6675,"lon":-0.6966,"alt":110.0,"speed":1.04,"hr":65,"power":131,"cadence":86,"temp":18.0}
```

| field | unit |
|---|---|
| `t` | seconds since the start of the tape, non-decreasing |
| `lat`, `lon` | degrees WGS84 |
| `alt` | m above sea level |
| `speed` | m/s |
| `hr` | bpm |
| `power` | W |
| `cadence` | rpm |
| `temp` | degC |

A missing or `null` field means no data at that moment: the sensor sends nothing. Other
keys are kept and ignored. The player interpolates linearly between samples; a gap of more
than 10 s reads as a stop at the earlier sample (recordings paused by auto-pause). A paused
tape means the rider stands still where it stopped (speed, power, cadence 0; HR,
position, altitude held); seeking moves the rider (the app sees a jump in position).

- `python -m sim.ingest ride.fit -o ride.tape.jsonl` (fitdecode, `record` messages) and
  `python -m sim.ingest ride.gpx -o ...` (trkpt plus Garmin TrackPointExtension hr, cad,
  atemp, and `<power>`; speed from the positions). `--tape` also takes .fit/.gpx directly.
- `python -m sim.synth -o ride.tape.jsonl --minutes 60 --seed 1`: laps of a 10 km loop
  centred on Oakham, inside the maps test pack's bounds (`tests/data/maps/oakham.json`); the
  loop is a smooth closed shape, not real roads. Per lap: an 85 m and a 40 m climb with
  descents (coasting below -3.5 %); on the first lap three stops (35 s, 150 s, 45 s) so
  auto-pause triggers; warm-up, steady riding, 5 x 2 min intervals at 122 % FTP, cool-down;
  speed from a power/grade/drag model; HR follows power with lag; byte-reproducible per
  seed.

## Tests

`.venv/bin/python -m pytest tests/test_sim_*.py -q` (63 tests, about 4 s):

- `test_sim_nrf.py` (32 tests, about 1.5 s): mode reply and the 1.156 exchange (reason 6,
  F0, identity, page 27, no ACK), the 1.142 profile, the state 3 fixture (reason 4, F0 0,
  thermistor only), the second tick and no periodic F0, F1 subtypes with their lengths and
  rates at both sensor-rate settings, battery/RTC/sensors decoded by
  `c706.devices.nrf.NrfLink` (no rejects), `NrfLink` reaching phase ready against the
  emulator, charger transitions (raw 1 on battery, cached-then-sampled cable events, raw 1
  while plugged at field 0, failed read, full, unplug 0 then 1), unplug in state 3 and plug in
  state 1, key timings (click, hold at 1.26 s, 5 alone, ignored taps), ANT pages decoded by
  `c706.devices.ant_profiles` (HR, power, speed/cadence values match the tape) with data
  before status 3, teardown on every exchange, the C606 kill rule and periodic-status
  options, reopen on a tracked channel, loss / return / close status per profile, search
  timeout per profile, scans with a type filter, power off/on by key and the 5 % refusal, the
  B+C reset chord (all five keys do nothing), reduced power with state 6, clock set with
  one-based month and the type 05 reply, no loader response, the device's `AntManager`
  connecting without kills, radar pages through the radar decoder.
- `test_sim_gnss.py`: NMEA through `c706.devices.gnss.Gnss` (position, speed, altitude,
  time, satellites, no checksum errors), parking and waking, `$PAIR` acks, baud change and
  mismatch, dropouts, hard reset.
- `test_sim_tape.py`: tape round trip, interpolation, gaps, pause/seek/loop, the synthetic
  ride's features, GPX and FIT import (the FIT file is written with `c706.record.fit`).
- `test_sim_clock.py`: virtual time at max and scaled speed, `c706.compat` following it,
  UART timing, buffer overrun and ordering.
- `test_sim_hal.py`: HAL contract members (`hal.ble` a Central over the world's radio with
  the three default BLE sensors), display readiness and backlight after `start`, 4 px
  rounding into the panel memory, soft reset, power off and power on by key A.
- `test_sim_server.py`: HTTP routes (the page has the BLE and AXS controls), WebSocket
  handshake, full-screen rectangles rebuilt from the stream, keys, touch and controls over
  the socket, including BLE drop / restore and AXS presses (event count and press bytes on
  the emulated groupset; bad function sets and press types ignored).
- `test_sim_e2e.py`: a 90 s headless ride with `c706.main` (ride started with key C):
  three ANT channels connected, GNSS fix, no kills or overruns, screenshots written, the
  default world's groupset and BLE sensors in `summary.json`, `axs:` script items pressed
  and bad ones logged; the `--ble-sensors ''`, `--no-axs`, `--quarq` flags; and an app
  restart after which the app reconnects its sensors without kills. Skipped when
  `c706.main` or the host library is missing.
- BLE and AXS end to end in the simulator: `tests/test_sensors_sim.py`, `test_axs_sim.py`,
  `test_ble_hal.py`.

The browser protocol was also checked with node's standard `WebSocket` and
`DecompressionStream` against a running simulator (screen rebuilt, key D changed page).
The page itself has not been exercised in a browser by an automated test.

## Not done

- Wi-Fi (`hal.net`) is `None`; no phone (AMS/ANCS) emulation; the BLE emulator has no
  peripheral-role peer (a phone connecting to us).
- The browser page's BLE and AXS controls were checked through the WebSocket protocol and
  `node --check`, not clicked in a browser by an automated test.
- The touch controller is not emulated at the I2C level; `hal.touch.read()` returns the
  mouse position directly (the AXS15231 handshake is device-only code).
- The charger model has no USB host flag, no 85 % limit after `E2 02 08 .. 00`, no thermal
  inhibition and no battery charge-up; the gauge filter of spec §6 is not reproduced (the
  percentage only drains). No pressure-filter start-up delay, no BLE `F2` pages, no ANT
  channel 12 (`7F`) beyond accepting an open. No sound card: `hal.audio` is `SimAudio`, which
  records each cue and can write it as a WAV file (`--wav DIR`). No Di2 sensor, no trainer (FE-C).
- Every nRF detail above comes from offline analysis, not from this unit's wire.
- EPO/AGNSS uploads are acked but their content is not checked; `$PAIR` replies other than
  the ack and the 021 version line are not produced.
- Map region packs are not copied into the workdir; copy one into the simulated eMMC by
  hand for the map page.
- Pausing the whole simulation (as opposed to the rider stopping) is not offered.
