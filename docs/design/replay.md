# Real-ride replay, soak and fault injection

The replay harness runs the unchanged app (`c706.main`, async `main(hal)` on the simulator
HAL, sim.md) over recorded rides and synthetic ones, faster than real time, injects faults on
schedule and checks what the device would have recorded against the source's own figures.
It exists to find bugs before the hardware arrives. Decision record: 261228-102549-22.

## Running it

```
tools/replay.sh convert ride.fit -o ride.tape.jsonl          # Strava streams JSON, .fit, .gpx -> tape
tools/replay.sh run ride.tape.jsonl --out /tmp/r1            # replay a tape (or a .fit/.gpx/.json)
tools/replay.sh ride ID --data DIR --out OUT                 # one recorded ride (DIR: below)
tools/replay.sh rides --data DIR --out OUT                   # every ride listed in DIR/rides.json
tools/replay.sh synth --list                                 # the synthetic scenarios
tools/replay.sh scenario powercut --out OUT                  # a synthetic ride with its faults
tools/replay.sh soak --hours 24 --out OUT                    # the long soak
tools/replay.sh mpy TAPE --out OUT [--clock utc]             # ride pipeline under MicroPython
tools/replay.sh check OUT                                    # run the checks again on OUT/result.json
```

Run options: `--faults F,...` (below), `--sensors ant|ble|both`, `--quarq`, `--no-axs`,
`--profile key=value` (rider profile, e.g. `auto_lap_m=10000`), `--rtc-offset S`,
`--rtc-unset`, `--fix-delay S` (GNSS first fix), `--drain PCT` (emulated battery %/h), `--max-gap S`, `--shots S` (screenshot interval, default
1800 s), `--mem-every S`, `--tracemalloc`, `--expect FILE` (reference figures). Exit status 1
when a check failed. Each run writes OUT/result.json (everything below), OUT/checks.txt,
screenshots and the simulated eMMC (OUT/work/sd, with the FIT files).

`--data DIR` holds `raw/<id>.streams.json` (Strava streams: time, location, distance,
altitude, velocity_smooth, heart_rate, watts, cadence, temp, moving) and `summaries.json`
(id -> Strava's summary figures, `start_local`, `lap_start_s`) and `rides.json` (id -> label,
`tz_min` the start's time zone in minutes east of UTC, optional `drain` in %/h; `rides`
replays every id listed there). None of it is in the repository: activity ids and positions
are personal data. Anyone can replay their own rides this way; the results of the author's
rides stay with the author's data.

### Privacy

Real-ride tapes, streams, outputs and screenshots hold the rider's home and routes. They
stay outside the repository (the rider's own data directory); nothing derived from them with
positions goes into goldens, fixtures, logs or docs. Committed tests use the synthetic rides
of `sim/replay_synth.py`, which copy the shape of the real ones (stops, gradients, speeds,
sensor gaps) around the simulator's default area, not their positions. The results table
below has figures only.

## How it works

| file | role |
|---|---|
| `sim/replay.py` | converter: streams / FIT / GPX -> normalised tape (60 s standing lead-in; gaps up to 60 s over which the distance stream grew are filled at 1 Hz; longer or standing gaps stay gaps, which the player replays as stops); `reference()` figures from a tape; the 1 Hz CSV for MicroPython |
| `sim/replay_run.py` | `Config`, `run(cfg)`: the simulator on a max-speed virtual clock with the device's own `UtcClock` (fed by the nRF RTC and the GNSS, rebuilt at every boot), the rider profile written to the eMMC, sensors paired (vendor list for ANT+, sensors.json for BLE), the rider's key presses (C to start after the lead-in; A at the source's lap times; hold C, D to "Save ride", C), fault injection, monitoring |
| `sim/replay_faults.py` | fault specs and the injector |
| `sim/replay_check.py` | FIT decoding (fitdecode, CRC checked) and the checks |
| `sim/replay_synth.py` | synthetic rides and scenarios, the soak ride |
| `tools/replay.py`, `tools/replay.sh` | command line; rides and their time zones come from `DIR/rides.json` |
| `tools/replay_mpy.py` | Telemetry + Ride + Recorder over the 1 Hz CSV under the MicroPython unix port |

The app sees exactly what the simulator gives it: NMEA from `sim/gnss_emu.py` at 1 Hz
(position, speed, altitude from the tape), ANT+ HR, power (or a Quarq), speed/cadence and the
SRAM AXS groupset from `sim/nrf_emu.py` (the groupset shifts from the tape's cadence and
speed, so gear-change events are recorded), BLE HR / power / CSC from `sim/ble_emu.py` with
`--sensors ble|both`, and barometric pressure from the tape's altitude (the nRF sensor
stream). The rider presses keys through the emulated nRF.

Monitoring: every 60 s virtual, app tasks that ended with an exception (the simulator tracks
every task the app creates), restarts by `c706.main`'s task supervisor (`app.supervisor`,
counted as a failure: a task that keeps failing is restarted with back-off and would
otherwise pass unseen) and the loop's exception handler; every `--mem-every` s the gc
object count after a collect (and tracemalloc of `c706` files with `--tracemalloc`).

### Faults

`kind[:arg[:arg2]]@start[+duration]`, times in virtual seconds (tape time):

| fault | what happens |
|---|---|
| `antdrop:hr\|power\|speed` | the ANT+ sensor goes silent, comes back after the duration |
| `bledrop:hr\|power\|csc\|all` | BLE peripheral away (link loss), back after the duration |
| `gnssloss` | no fix for the duration; `gnsscold` cold restart; `gnssreset` hard reset by the nRF line |
| `nmeadup`, `nmeagarble` | every NMEA sentence twice; noise, truncated, bad-checksum and 300-byte lines each second |
| `nrfdup`, `nrfgarble` | every nRF frame twice; noise, a frame with a broken byte and a cut frame every 0.5 s |
| `bleflood:hr\|power:HZ` | notifications at HZ (the rider's own values) from a connected BLE sensor |
| `emmcfull`, `writeerr` | file writes and opens fail with ENOSPC for the duration; one EIO on the next write |
| `powercut:OFF_S` | RAM lost, half of the pending FIT buffer written (a torn write), nRF/GNSS/BLE off for OFF_S, boot (the `.fit.part` is recovered), the rider starts a new ride 45 s later |

Clock faults are run options: `--rtc-offset 3600 --fix-delay 360` (RTC an hour fast, GNSS
time only after 6 minutes: the clock steps back mid-ride), `--rtc-unset` (a never-set RTC).

### Checks (sim/replay_check.py)

No crash, no dead or restarted app task, no loop error, no ride-listener or recorder error; the ride
started and was saved with the keys; one FIT file per ride (plus one per power cut), no
`.fit.part` left; every file decodes with its CRC checked; record timestamps never go back
or repeat; laps add up to the session (distance, timer) and match the lap presses; records =
timer seconds; AXS gear changes recorded; totals against the reference with these
tolerances (relative or absolute, whichever is larger):

| figure | reference | tolerance | why that much |
|---|---|---|---|
| elapsed | span of the source recording | 0.5 % or 30 s | start and end presses are 2-7 s off the source's |
| timer | Strava moving time | 4 % or 120 s | different moving rules (device: auto-pause 1.5 / 2.0 km/h) |
| distance | Strava distance | 2 % or 50 m | wheel sensor from the speed stream vs Strava's GPS distance |
| ascent | Strava elevation gain | 15 % or 30 m | device hysteresis 2 m on the smoothed baro; Strava's own algorithm |
| HR avg / max | Strava | 2 bpm | |
| power avg | Strava average watts | 5 % or 5 W | |
| power max | stream maximum | 20 % or 30 W | a one-sample spike is smeared by 4 Hz pages and the 1 Hz tick |
| NP | from the stream (30 s rolling, 4th power) | 4 % or 5 W | |
| cadence avg | Strava | 3 rpm | |
| calories | Strava (power rides) | 15 % or 50 kcal | device: kJ x 1.01; Strava's factor differs |
| max speed | Strava | 5 % or 0.5 m/s | |
| gc objects | first hour to the end | <= 3000 objects | |

`mpy` runs the ride pipeline under build/mpunix/micropython (single-precision floats, the
MicroPython allocator) and CPython on the same CSV: timer, records and laps must be equal,
sums within 0.2 %, free heap after a collect must not fall by more than 8 KB after the first
third of the ride, record timestamps must increase.

## Results

The harness has been run on the author's own recorded rides (road, mountain, gravel and
MTB rides from under two minutes to over a day, with ANT+ and BLE sensors, a Quarq, the AXS
groupset, lap presses and injected faults); their figures stay with that data. No ride
crashed, no task died, every file decoded with its CRC, no timestamp repeated or went back,
and records equalled timer seconds; the failures the comparison showed are the behaviour
findings below. Under MicroPython (`tools/replay.sh mpy`, ride pipeline only) timer, records
and laps equalled CPython's on every ride. To replay your own rides, put them in a data
directory as described under "Running it" and run `tools/replay.sh rides --data DIR --out OUT`.

Synthetic scenarios (`tools/replay.sh scenario NAME`, all checks pass): short 92 s, alpine
1.2 h (15 s wall), stops 3 h (33 s), midnight 6.9 h (70 s; the file is named after the local
start before midnight and the records run on through it), mtb 1.3 h, sensorfaults,
blefaults, linefaults (no UART overrun, every garbled line dropped), storagefaults (all 2404
records kept), powercut (two files; no record lost here because a sync had just run, the
end-to-end test cuts mid-buffer and loses at most 10 s plus the torn message),
clockjump, clockunset. About 4 minutes for all of them.

24 h soak (`tools/replay.sh soak --hours 24`: riding blocks, climbs and descents, stops
from 20 s to 15 min, paused gaps up to 30 min): 24.7 h replayed in 295 s, all checks pass;
79764 records = timer seconds, 569 km, 25360 gear events, FIT 2.6 MB (104 KB per elapsed
hour); gc objects 104968 after the first hour, 104995 at 24 h (+1 per hour: the harness's
own memory samples), +160 at the end for the summary screen. With `--tracemalloc` (30 min
wall) the memory allocated from `c706` files grew from 548 KB (start) and 713 KB (1 h) to
1138 KB at 24 h, about 18 KB per riding hour, failing the 256 KB bound: the map's ridden track
(`app.track`, a point every 2 running seconds, 8 bytes each in one growing array: 39882
points, 319 KB). Reported below.

## Bugs found and fixed

1. **A transient write error ended the recording** (`src/c706/record/recorder.py`,
   `fit.py`). One failed append (eMMC full, I/O error) aborted the file: the rest of the ride
   was lost and nothing told the rider. Now the messages stay in RAM, the file position goes
   back to the end of the last good write and the next sync retries; the file is given up only
   past 64 KB unwritten. Scenario `storagefaults` (one EIO, then 5 min of a full eMMC): all
   2404 records kept. Tests: `test_replay_fixes.py` (transient errors, the RAM cap, a write
   that fails half way).
2. **Repeated timestamps after a clock step** (`recorder.py`). With the RTC an hour fast and
   the GNSS time arriving 6 minutes in, the recorder held the last timestamp until the clock
   caught up: 1502 of 1804 records had the same timestamp and the file read as 5 minutes. Now
   records follow a tick-based timeline, and at the end the file is shifted onto the clock
   (`fit.retime`) and named after the corrected start; a ride started without any time gets
   its real date the same way. Scenario `clockjump`; tests in `test_replay_fixes.py` and
   `test_replay_e2e.py`.
3. **Speed spike from a wheel creeping past the event-time wrap, BLE** (`src/c706/ble/revs.py`).
   A wheel turning less than once per 64 s while the sensor keeps notifying wrapped the
   16-bit 1/1024 s event time: one revolution over a wrapped 0.1 s read as 21 m/s. The
   revolutions are now counted and the rate starts again from that event. Found through the
   same bug on the ANT+ side (below); test in `test_replay_fixes.py`.
4. **A recovered file's laps did not add up** (`recorder.py`, `_Rebuild`). After a power
   cut on a ride with lap presses, the rebuilt last lap (and the session) were measured from
   their first record instead of from the previous lap's end (the records carry the ride's
   distance), so the laps came to a few metres less than the session; also the elapsed time
   now runs to the last message. Found by a replay with a Quarq, BLE + ANT+ sensors and a
   power cut; test in `test_replay_fixes.py`.
5. Harness-side: the converter lost distance on a smart-recorded ride (a sample every 20 s;
   gaps filled only when the speed at both ends was high); it now fills gaps over which the
   distance stream grew.

6. **Speed spike from the event-time wrap, ANT+** (`src/c706/devices/ant_profiles.py`,
   `EventRate.update`; second round). A replay showed a max speed far above the ride's
   real one: a wheel turning once in more than 64 s wrapped the 1/1024 s event time, and one
   revolution over the wrapped 79 ticks read as 12.96 rev/s. An event more than 62 s after the
   previous one now counts its revolutions with rate 0. Test in `test_replay_fixes.py`.
7. **BLE: reconnect scan and connection intervals** (battery review M1, M2), **scan results
   parsed outside the IRQ** (performance review M4), **repair from a checkpoint** (performance
   review H1): second round, see the status notes in `docs/reviews/` and ble.md / telemetry.md.

## Bugs reported to other owners

1. **`UtcClock` gives the time in 128 s steps on MicroPython** (`src/c706/hal/base.py`,
   HAL owner; passed to the power agent). `utc()` adds `age / 1000.0` to the integer GNSS / network time; in single
   precision a 2026 date only has 128 s resolution, so with a fix the clock is wrong by up to
   two minutes and stands still for 128 s at a time. Reproduction: `tools/replay.sh mpy TAPE
   --clock utc` (UtcClock fed `set_gnss(utc)` every second): "clock utc wrong 4500 s" of 4535
   under MicroPython, 0 under CPython; or `UtcClock(ticks=...)`, `set_gnss(1782028801, True)`,
   `utc()` -> 1782028800.0. Fix: integer arithmetic (`self._gnss + age // 1000`, likewise for
   net and the no-fix path) or return an int. The recorder now ignores float UTC on MicroPython
   for corrections, so the FIT is not damaged, but laps, the UI clock and sunrise use it.
   Fixed in two steps: `UtcClock` got integer arithmetic, and on 2026-12-30 the GNSS parser
   stopped handing it a float epoch (the second source of the same fault, external review
   finding 21d; decision 261230-114500-119).
2. **The rider is not told when recording fails** (UI owner). Nothing reads
   `Recorder.error` / `write_errors` / `lost`; a full eMMC or a lost file should show a banner
   (and the Status page).
3. **Nothing happens at a flat battery** (app / UI owner). A replay of a ride longer than the
   battery lasts (the emulator drains 4 %/h) ran its last hours at 0 % with no warning and no
   save; on the device the nRF cuts power at some voltage and the ride is recovered only at
   the next boot, minus up to 10 s. Suggest a warning at 10 % / 5 % and saving the ride (or at
   least `Recorder.close()`) at a critical level. Second round: handled; such a replay now
   ends with the ride saved and the unit off, and `tools/replay.py` takes a ride's emulated
   drain from `rides.json` (`--drain`; the 24 h soak uses 3 %/h).
4. **The ridden track grows without bound** (`app.py` `_track_tick`, `maps/overlay.Path`;
   UI / maps owner). One point per 2 running seconds in a single `array("i")`: 320 KB after a
   24 h soak, and each append past the capacity reallocates the whole array, which on the
   device needs one free block that large late in a long ride. Suggest thinning the stored
   track (e.g. drop every other point past 20000) or chunked storage. Reproduction:
   `tools/replay.sh soak --hours 24 --tracemalloc --out OUT`. Addressed by the maps owner
   during this session (`maps/overlay.py`: fixed 512-point blocks, every other point dropped
   past 65536 points); the soak figures above predate it and the soak has not been re-run
   since.

## Findings that are behaviour, not bugs (owner decisions)

- **Auto-pause at walking pace drops distance.** The band from c606-oss (pause below
  1.5 km/h, resume above 3.0 km/h) kept the timer paused while a rider pushed the bike at
  1.5-3 km/h, and distance is only counted while running: on rides with long walking
  sections the device recorded a good deal less timer and distance than Strava's moving
  figures. **Decided** (owner, 261228-130852-30): resume above 2.0 km/h, and nothing, distance
  included, counts while auto-paused (as Garmin). With it the replayed timer equals the
  tape's own moving time; the rest of the gap to Strava lies in recording gaps longer than
  60 s, which the converter replays as stops.
- **Ascent undercounts on rolling terrain** against Strava: 2 m hysteresis on the EMA(0.3)
  baro altitude comes within a few per cent on mountain rides but undercounts by 10-15 % on
  flat or rolling ones; on the same altitude streams 1 m hysteresis comes within 2-8 %
  (computed offline). Not changed: the replay's baro is noise-free (the tape's altitude);
  the real sensor's noise decides the hysteresis. Measure it on the hardware first.
- **Power holds for up to 3 s after the pedalling stops** (`ant_profiles` STALE_MS, by design
  for event-synchronous meters). A sprint ending in a stop adds 3 s at the last value.
- **Calories** are power-based (kJ x 1.01) when a power meter is paired, even if it reads 0
  for hours (a meter that died half way: Strava used HR and gave more than twice the
  device's figure).

## Not covered

- Device timing: the ESP32-S3 is 30-80x slower than the host; a replay at device speed
  (QEMU) is not done. Frame times, GC pauses and UART overruns under load are not measured.
- The MicroPython run covers the ride pipeline only, not the UI, drivers or asyncio.
- Real sensor noise (baro, GNSS jitter beyond the emulator's random walk), real ANT+ / BLE
  radio behaviour, multipath; the emulators' fidelity limits are in sim.md.
- Navigation, maps on the ride page during replay (no region pack in the workdir), phone
  link, Wi-Fi.
- Strava's own moving-time and elevation algorithms are not reproduced; the tolerances
  absorb them.

## Nightly job

The default suite runs only `tests/test_replay_*.py` that are fast (about 7 s for the
end-to-end ones). CI nightly: `C706_REPLAY_LONG=1 .venv/bin/python -m pytest
tests/test_replay_long.py -q` (every scenario and the 24 h soak: about 10 minutes on the
development machine; `--tracemalloc` makes a replay several times slower), plus
`tools/replay.sh mpy` on the soak tape. Recorded rides run where their data is:
`C706_REPLAY_DATA=DIR` adds them to the long tests.

## Tests

`tests/test_replay_convert.py` (converter, reference figures, CSV), `test_replay_synth.py`
(scenarios, soak tape, fault specs, storage faults, line noise), `test_replay_e2e.py` (the app
over short synthetic rides: laps and auto-pause, a power cut with recovery, a clock step,
line / sensor / write faults), `test_replay_fixes.py` (regressions for the bugs above),
`test_replay_long.py` (opt-in).
