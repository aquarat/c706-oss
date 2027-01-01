# Telemetry and recording

What `src/c706/compat.py`, `src/c706/telemetry/` and `src/c706/record/` do, how they fit the
contract in architecture.md ("Telemetry model"), how to test them and what is missing.

## Modules

| module | contents |
|---|---|
| `compat` | `ticks_ms/ticks_diff/ticks_add/sleep_ms` with the port's wrap period (2^30 on the ESP32, 2^62 on the 64-bit unix port, 2^30 emulated on CPython), `const`, a `micropython` stand-in on CPython, `SystemClock`, `ManualClock` (tests, tapes; integer UTC), `Monotonic` (non-wrapping ms), `utc_now()` (an int on MicroPython), files: `join`, `exists`, `isdir`, `file_size`, `makedirs`, `listdir`, `remove`, `rename` (replaces the target), `fsync`, `atomic_write` (temp + fsync + rename), `read_text` (falls back to what an interrupted replace left), `unshare` (two names a cut rename left on one cluster chain; architecture.md, "Files on the data volume"), `listdir_sizes` (names and sizes in one directory pass: `os.ilistdir` on the device) |
| `telemetry.store` | `Telemetry(clock)`, `History`, `CHANNELS`, `NO_DATA` |
| `telemetry.ride` | `Ride(tel, profile)`, `Acc` (ride/lap accumulators), calorie and distance helpers |
| `telemetry.sources` | `SOURCES` registry, `Source`, `CATEGORIES` |
| `telemetry.units` | `UNITS`, `format()`, `default_unit()`, `suffix()` |
| `telemetry.zones` | `zone_of()`, `zone_frac()`, `bounds_abs()`, `NAMES` (colours: `c706.ui.theme`) |
| `telemetry.profile` | `Profile` (`load`, `save`, `set`, `age`), `DEFAULTS`, `default_hr_zones()`, `profile_path()` |
| `telemetry.sun` | `compute()`, `Sun` (cached per local day) |
| `record.fit` | FIT `Mesg`, `Writer`, `crc16`, `header`, `scan` (raw mode: message bytes and field list, no dict), `find_message` (a message's fields from a file's tail), `Check` / `check` (a finished file read back, in steps or at once), `retime` |
| `record.recorder` | `Recorder(tel, ride, root)`, `recover(root)`, `repair()`, `list_rides()` |
| `record.series` | ride graphs: `Build` (columns from the records, in steps), `Series`, the `.c7g` sidecar (`load`, `save`, `drop`, `sweep`), `GRAPHS` (the one ride in RAM) |
| `record.history` | ride summaries: `History` (the catalog `history.bin`), `get(root)`, `tail_summary()`, `from_acc()`, `Derive` (summary from the records), `pack` / `unpack`, `bad_files()` / `remove_bad()` (unreadable parts) |
| `record.merge` | `Merge(root, ids)` (rides that are parts of one outing into one FIT activity, in steps), `part_info()`, `linked()`, `recover(root)` (a merge cut by a power loss), `settle()` |

Ported from c606-oss (GPL-3.0-or-later): `stats.c`, `health.c`, `ride.c`, `trip.c`, parts of
`tracklog.c` (in `telemetry/ride.py`), `sun.c` (`telemetry/sun.py`), `fit.c`/`fit.h`
(`record/fit.py`), `tracklog.c` message layout (`record/recorder.py`). Each file header says what
was changed.

## Store

One `Telemetry` holds the latest value, timestamp (ticks) and timeout of every channel. `get()`
returns `None` once a value is older than its channel's timeout; `expire()` (run by every
`Ride.tick()`) clears old values so that a ticks wrap cannot make a week-old value look fresh.
Unknown channels are created on first `put()` with a 5 s timeout. `put()` and `sample()` store
into preallocated lists/arrays; the only objects created are the values the producers pass in.

Channels and timeouts (`store.CHANNELS`, 0 = never stale): `hr` 5 s; `power`, `cadence`,
`balance`, `torque_eff`, `pedal_smooth` 3 s; `wheel_speed`, `wheel_revs`, `speed` 4 s;
`gnss_speed`, `lat`, `lon`, `heading`, `gnss_alt`, `baro_alt`, `alt` 3 s; `sats`, `hdop`,
`pressure`, `grade` 5 s; `temp`, `gears` 10 s; `battery`, `battery_mv`, `charging` 15 s; radar
(`radar`, `radar_range`, `radar_speed`, `radar_targets`: a tuple of (range m, closing speed m/s,
threat 1 approaching / 2 fast, side), nearest first; read by the radar bar, `ui/radar.py`)
3 s; route values 10 s; `wheel_mm`, `gear_counts`, sensor batteries (`bat_*`), `music`,
`music_state`, `utc` never. An e-bike's own values (ANT+ LEV, [ebike.md](ebike.md)):
`ebike_battery`, `ebike_range`, `ebike_odo` 10 s; `ebike_assist`, `ebike_mode` ((level,
index of the mode or 0, modes or 0)), `ebike_assist_pct` 5 s; `ebike_speed` 4 s.

`tel.indoor` (set by the ride while its type is Indoor): `speed` does not fall back to
`gnss_speed`.

Fused channels: `speed` follows `wheel_speed` and falls back to `gnss_speed` once the speed
sensor has been silent for its timeout; `alt` follows `baro_alt`, falling back to `gnss_alt`.
A connected BLE speed sensor that sends nothing is read as a standing wheel only while GNSS
shows no movement; with `gnss_speed` at 2 km/h or more its assumed 0 is not put, so
`wheel_speed` times out and `speed` is the GNSS speed (ble.md, "Arbitration"; decision
261230-114800-122).
Producers put the raw channels; putting `speed`/`alt` directly also works (tapes).

`gears` is `(front index, rear index, front teeth, rear teeth)`, 1-based, teeth 0 when unknown.
Shifting (AXS, axs-controls.md): `bat_axs_<rd|fd|left|right|...>` (% per component),
`shift_batteries` (tuple of (key, name, %, volts, status text)) and `shift_failures` ((rear,
front)) never go stale (`axs.define_channels`).
`balance` is the right pedal's share in % (ANT+ power page 0x10 with the right-pedal bit).

History rings (600 samples, filled at 1 Hz by `tel.sample(profile)` from `Ride.tick()`, whatever
the timer state): `hr` (scale 1, HR zones), `power` (1, power zones), `cadence` (1), `speed`
(100, cm/s), `alt` (2, 0.5 m), `temp` (10), `grade` (10). Missing samples are `NO_DATA`
(-32768). `History.mean(n)` gives the 3/10/30 s power; `minmax(n)` the graph range.

## Ride

`Ride.tick()` once a second, in this order: expire stale channels; distance step; smoothed
altitude; auto-pause decision; elapsed time (any state but stopped); accumulation of the ride
and the current lap (running only); grade and VAM; `tel.put('grade')`; `tel.sample()`; the
`tick` event; auto lap.

- **States:** `stopped`, `running`, `paused` (manual), `autopaused`. Auto-pause after 3 s below
  `auto_pause_kmh` (1.5), resume above `auto_resume_kmh` (2.0, owner decision
  261228-130852-30; ride.c used 3.0) and never below the pause speed; nothing, distance
  included, accumulates while paused; a manual pause is never auto-resumed (the UI warns
  when moving, ui.md "Alerts"); no auto-pause without a speed reading (ride.c). Switching
  `auto_pause` off during an auto-pause resumes the ride on the next tick, whatever the
  speed (external review 261230 finding 09a; it used to stay auto-paused until C was pressed
  twice). Profile file version 2 moves a stored old default 3.0 to 2.0. A BLE speed sensor
  that is quiet at a stop holds the pause against GNSS drift: its assumed zero gives way
  only to GNSS travel (speed and ground covered; ble.md "Arbitration", decision
  261230-161000-155).
- **Distance** (trip.c, gap rules of decision 261230-121200-124): new wheel revolutions ×
  `wheel_mm` (sensor's own value first: the size of the sensor whose revolutions are counted,
  decision 261230-220000-173); `wheel_speed` × dt only for a wheel source that
  sends no revolution count; GNSS haversine steps (dropped below 2 km/h and above 200 m) for
  a rider without a wheel sensor. Stored in integer mm.
  - The revolution baseline is kept while the sensor has been heard within the last 64 s
    (`REVS_KEEP_MS`), not dropped when `wheel_revs` goes stale after 4 s, so the count of a
    gap in reception is used when the sensor is heard again (the ANT+ decoder reports it for
    any gap, the BLE one for gaps up to its event-time wrap of 62 s), and the first
    revolutions after a stop are not lost. After a longer silence the next count is a new
    baseline (the sensor may have restarted its counter). A counter that restarts inside a
    shorter silence near its wrap reads as a count that survived (independent review 261230
    sens-8: up to 2.1 km for an ANT+ speed sensor, 537 m for a wheel-torque power meter;
    BLE counts are 32-bit and not affected). **GNSS is the witness** for such a gap
    (decision 261230-220200-175) when its speed saw at least half of the wheel's movement
    in at least 5 of the last 10 moving seconds before the gap (`Ride._witness`: +1 a
    second that agrees, -2 one that does not) and it kept its fix all through the gap: a
    returning count above twice what GNSS saw of the gap (the larger of its positions and
    its speed × time) plus 20 m is refused, and the gap counts the GNSS distance. Without a
    witness (a trainer by a window: the fix never moves; a tunnel) the count stands.
  - Revolutions that would mean more than 40 m/s over the time since the count last moved
    (plus 1 s for late pages) add no distance (`ride.wheel_refused` counts them). The
    decoders refuse such a speed but keep the revolutions (ble.md).
  - While a wheel sensor that was there is not heard, GNSS steps are **kept back** for 15 s
    after it was last heard (`WHEEL_HOLDOFF_MS`), then counted, the kept ones included. When
    the sensor is heard again, the gap's distance is the wheel's count if that covers at
    least half of what GNSS saw of the gap, else the GNSS distance, less what GNSS had
    already added. Either way the gap is counted once and none of it is dropped; before,
    gaps of 4 to 15 s lost their distance (external review 261230 finding 19a). The kept-back GNSS distance starts when the wheel last moved if the sensor went
    silent within 8 s of that (the store holds its last values for 4 s), and at the silence
    otherwise (a stop, then a sensor that sleeps: no GNSS drift is added).
- **Times:** timer (running), elapsed (since start, pauses included), moving (running and
  ≥ 0.5 m/s), all integer ms from measured tick intervals.
- **Averages** are per running second (a tick counts its seconds, decision
  261230-220100-174): HR (non-zero), cadence without zeros (`cadence_avg`) and
  with zeros (`cadence_avg0`), power with zeros (`power_avg`) and without (`power_avg_nz`).
  Average speed = distance / timer time; `speed_avg_moving` uses moving time.
- **NP:** 30-sample rolling mean of running seconds with power, 4th-power running mean, 4th root.
  IF = NP / FTP, TSS = t × NP × IF / (FTP × 3600) × 100.
- **Calories** (health.c): power W / 990 kcal/s; else Keytel 2005 from HR, weight, age (35 if
  no birth year), sex (paper sign for the female weight term); else MET by speed × weight.
- **Ascent/descent:** hysteresis on the smoothed altitude (EMA 0.3 baro, 0.15 GNSS), 2 m with
  the barometer, 6 m with GNSS only. **Grade:** altitude change over the newest ≥ 30 m base line
  within the last 30 s, clamped ±40 %, kept while standing (the store times it out).
  **VAM:** altitude change over the last 30 s, m/h, while moving. When every altitude source
  is stale (3 s) the smoothed altitude is dropped: grade, VAM and ascent stop instead of
  running on the last value, and the grade base line starts again when altitude returns
  (external review 261230 finding 22c). Ascent and descent are counted on a second copy of
  the smoothed altitude (`Ride._alt_c`) that is kept through such a gap: when the same
  source returns, the filter goes on from its value before the gap, so what was climbed
  since the last counted step and during the gap is counted, and a first noisy GNSS value
  is smoothed like any other. Before, the reference was dropped at every gap: a 300 m climb
  with a 4 s gap every 30 s counted 177 m (independent review 261230 sens-3). The copy and
  the reference start again at the first altitude of a ride started in a gap, when the
  source changes (barometer to GNSS altitude or back: the offset between the two is not a
  climb), and at a barometer calibration (`Ride.altitude_reset()`).
- **Time in zone:** per running second, HR zones 0..5 and power zones 0..7, ride and lap.
- **Per-second sums** (work, the sums and counts behind the averages, calories, zone times,
  NP): a tick's samples count for the whole seconds of running time since the tick before,
  rounded on the running total and at most `TICK_CAP_MS` (5 s) a tick: one second a tick in
  normal running, two after a tick 2 s late (decision 261230-220100-174; external review
  261230 finding 20b: late ticks gave 7 kJ for 13 kJ).
- **Laps:** manual `lap()`, auto lap every `auto_lap_m` (overshoot carried into the next lap),
  and a final lap at `stop()`. Two `Acc` objects swap at each lap (`prev_lap`, `lap_acc`), so
  laps allocate nothing; listeners read `ride.prev_lap` on the `lap` event.
- **Events** to `ride.listeners` as `fn(event, ride)`: `start`, `pause`, `resume`, `autopause`,
  `autoresume`, `lap`, `tick`, `type`, `stop`. Exceptions are caught and kept in `listener_error`.
- **Ride type** (`ride.types`, a `ridetype.Selector`; [ebike.md](ebike.md), decisions
  261230-182000-160 and 261230-182100-161): the profile's `ride_type` at the start; a paired
  sensor that carries a ride type sets it once it has been present (`ride.votes`, set by the
  app to `SensorManager.ride_votes`, asked once per running second while the default still
  stands); `ride.set_type(key)` is the rider's choice. A change emits `type`. Nothing is
  asked, and with no typed sensor the tick does no more than read one attribute.
- **Indoor** (the type Indoor): `tel.indoor` is set, so `speed` is the wheel's or nothing;
  the distance step gets no position (no GNSS steps); the ride's and the laps' start and end
  positions stay empty; auto-pause and moving time follow the wheel speed, or, without one,
  power and cadence (pedalling counts as moving, 3 s without either pause the ride).
- `ride.get(name)` names: see `Ride.names()` (ride_time, elapsed, moving_time, distance,
  speed_avg, ..., lap_*, prev_lap_*). `ride.sun` gives sunrise/sunset at the last position.

## Sources, units, zones, profile

`SOURCES` has 122 sources in 15 categories (the category "E-bike": battery, assist mode,
range, motor share, an estimate of the motor's power, the bike's speed and odometer, from an
e-bike's ANT+ LEV sensor, [ebike.md](ebike.md)), including everything in architecture.md plus
Garmin-style extras: power 10 s/30 s, avg power without zeros, IF, TSS, work (kJ), %FTP, W/kg,
power zone, time in zone, balance and average balance, torque effectiveness, pedal smoothness,
HR %max / %LTHR / %HRR / zone (with Garmin's decimal zone, e.g. 3.4), avg moving speed, VAM,
avg cadence with/without zeros, lap and last-lap time/distance/speed/power/NP/HR/cadence/ascent,
moving time, time of day, sunrise, sunset, time to sunset, max/min altitude, temperature
avg/max/min, kcal/h, gears, gear teeth, gear ratio, front gear, rear gear, shifting/sensor
batteries, SRAM AXS batteries (`bat_axs`: the lowest component from `shift_batteries`;
`bat_axs_rd` / `_fd` / `_left` / `_right`; `shift_batteries` as text, "RD 80 FD 80 L 50 R 80"),
shift failures (rear + front), satellites,
radar count/range, heading, distance/time to go, ETA, distance to next turn and the turn
itself (`turn_next`, text), off-course distance, distance and bearing to the destination
(`dest_dist`, `dest_bearing`), music. The navigation values are put by the route manager and
the navigation core (`c706.route.nav`, `c706.route.guide`) for imported routes, found routes
and straight-line destinations alike; which field shows what in each case is the table in
[routing.md](routing.md), "Telemetry fields".

Zone-unit sources (`hr_zone`, `power_zone`, `hr_pct_max` ...) return bpm/W, so
`zones.zone_of(src.zone, value)` colours them, and restrict `src.units` to the one unit that
converts. `src.default_unit(profile)` is the unit to use when a field has none; it differs from
`units.default_unit(quantity)` for these sources and for `kj` (kJ first).

`units.format()` covers km/h, mph, min/km, min/mi, m/s; km, mi, m; m, ft; W, W/kg, %FTP, zone;
bpm, %max, %LTHR, %HRR, zone; °C, °F; kcal, kJ; durations `auto` (m:ss under an hour, then
h:mm:ss), `h:mm:ss`, `mm:ss`; clock 24 h / 12 h (suffix am/pm) in the profile's `tz_min`;
gears `2-11` or `50/17`; ratio; balance `48/52`; heading compass or degrees; VAM m/h, ft/h.
Missing or bad values give `('--', suffix)`.

Zones: decision record 261227-231740-13; their colours are in `c706.ui.theme` (decision 261228-110637-26). Profile defaults: max HR 185, resting 60,
LTHR 165, FTP 200 W, 75 kg, metric, 24 h, UTC, wheel 2105 mm, auto-pause on, auto lap off.
Unknown keys in `profile.json` are kept; invalid values fall back to the current value.
Numbers are checked where they come in (`profile._check`, external review 261230 findings
08a, 08b and 25b: an infinite weight stopped the ride tick before a record was written and an
infinite maximum HR stopped the start): a value that is not finite (JSON takes `1e999`, which
loads as infinity), is
negative (a time zone apart) or lies above its key's limit (`_MAX`: weight 400 kg, heart
rates 255, FTP 5000 W, wheel 5000 mm, time zone -720 to 840 min, wider than the menus'
ranges) is refused, not clamped, and so is a zone list with such an entry. The menus set
values through `Profile.set(key, value)`, which runs the same check and saves only a value
that was taken. The ride's calorie step also gives no calories, instead of raising, when a
value cannot be turned into a number (finding 08b): an estimate cannot cost the second's
record.

## Recording

`Recorder` writes the FIT activity as the ride goes (decision record 261227-231739-13):
file_id (activity, manufacturer 255 development, product 706, product name "C706 MP OSS",
decision 270101-120500-204), file_creator,
device_info (creator), zones_target (max HR, LTHR, FTP, calc types), sport (cycling), timer
events, one record per running second (timestamp, lat, lon, distance, altitude, speed, HR,
cadence, power, temperature, grade, left/right balance), lap per lap (times, distance,
calories, avg/max speed, HR, cadence, power, ascent/descent, trigger, NP, work, max/min
altitude, avg grade, temperature, moving time, balance, time in HR/power zone), session (the same
plus num_laps, TSS, IF, FTP, end position) and activity. Without a clock the timestamps start at
2000-01-01 (as c606-oss) and the file is named `20000101-...`.

**Ride type** ([ebike.md](ebike.md), decision 261230-182000-160). The sport message (with the
type's label as its name), every lap and the session carry the FIT sport / sub_sport of the
ride's type: cycling with road, gravel_cycling, mountain, e_bike_fitness, e_bike_mountain or
indoor_cycling (before: cycling / generic and "Ride", which still reads as "no type"). When
the type changes during the ride the sport message at the head is changed in place
(`fit.Writer.patch`, the CRC by its linearity, no read-back) and a checkpoint is written; the
repair takes the type from the head. An indoor ride's records carry no position. Seconds in
which an e-bike's values are in telemetry are written with a second record layout
(`RECORD_E`, local message 12): the same fields, then 117 ebike_travel_range, 118
ebike_battery_level, 119 ebike_assist_mode, 120 ebike_assist_level_percent. To change the
type of a finished ride: `c706.record.retype` (ebike.md, "Changing the type after the ride").

**Positions** (fable review 261230 ride-5). The `lat` and `lon` channels are floats, and a
float on the device has 24 bits: its step is 0.4 m at 52 degrees and 1.7 m at 180. A record
therefore takes its position from `Recorder.position`, a function the app sets to
`App.position_e7()`: the fix in 1e-7 degrees as the GNSS driver parsed it, converted to
semicircles in integers (`fit.semicircles_e7`, exact to the nearest semicircle, 9 mm). The
integers are used only while they are within 2000 units (22 m) of the float channels, so a
provider that lags or has no fix leaves the channels to the record. `fit.semicircles(deg)`,
the float path, converts the whole degrees in integers and only the fraction as a float (one
single-precision product used to round to 128 semicircles, 1.2 m, beyond 90 degrees of
longitude). Measured on the unix port over the whole range of longitudes: the worst error
went from 2.47 m to 1.53 m on the float path (what is left is the float itself) and is 0 on
the integer path. Still through the float channels: the start and end positions of laps and
the session (`ride.Acc`, telemetry contract), and positions rebuilt by the repair. Both ends
of the range stay inside the field: 180 degrees east would be 2^31 and 2^31 - 1 means
"invalid", so the value is held at 2^31 - 2.

Timestamps (decision 261228-102549-22) follow a ride timeline: the clock's UTC at the start,
advanced by the tick counter, following the clock within 2.5 s and ignoring a larger step (RTC
wrong until the GNSS time arrives), so records never repeat, go back or leap. A record always
gets a later second than the record before it: after a step back inside the 2.5 s (or a tick
that came early) the file stays ahead of the clock by that much instead of repeating a second
(external review 21c); events between records take no second of their own. The `start_time`
of the session and of each lap is the timeline's value at the ride's start and at the lap
before (`_ride_t0`, `_lap_t0`; for a file opened again mid-ride: its start minus the time
elapsed until then), not the clock's, so a clock that arrives late or steps cannot put a start
after its end or shift it twice (21a, 21b; reliability review R9). At the end a file
whose timeline still disagrees with the clock is moved onto it and named after the corrected
start (a ride started without any clock gets its real date this way). The correction never
touches the only copy (decision 261230-124500-121): `fit.retime(src, dst, offset)` writes a
corrected copy in 4 KB pieces, `recorder.apply_shift` reads it back (`fit.check`), renames it
to the final name and then removes the original; a journal slot in the checkpoint sidecar
(`{"done": 1, "shift": s, "final": name}`) is written first, so a power cut or an error at
any point ends, at the next start, with the corrected file (`repair` makes the correction
again from the original, once; if that fails the file is listed as it is). In the
critical-battery shutdown (`Recorder.urgent`) only the journal is written. With integer GNSS
time (decision 261230-114500-119) the correction needs a real step of the clock. A failed
append (eMMC full, I/O error) keeps the messages in RAM and the next sync retries; past 64 KB
unwritten the ride goes on without a file (`Recorder.lost`), the .part recovered at boot.

Syncs are `sync_s` recorded seconds apart: `SYNC_S` 10, and `CHARGE_SYNC_S` 2 while the unit
runs from a charger start (`App.charge_started()`: the nRF may cut the supply the moment the
cable is pulled; power.md, "Charger start").

Checkpoint (performance review H1): after every sync `<file>.fit.ckpt` gets, in one of two
alternating CRC-checked slots, the data offset on the medium, its CRC, the defined local
messages and the ride's total and lap accumulators (about 760 bytes). `repair()` then scans
only what follows the offset and writes the end messages in place, and reads the finished
file back (`fit.check`, one pass in 4 KB pieces; nothing is listed that was not read back:
decision 261230-121500-120). A ride repaired this way starts at the file's first
timestamp and counts elapsed time from there to its last record (it counted that second twice:
external review 21e). Without a valid checkpoint, when more than 128 KB or more than 4 KB of
unreadable bytes follow the checkpoint, or when the file does not read back, the full repair
does it (below). `recover_async(root, profile)` is the same for a background task, and
`repair_steps(paths, profile)` yields after each file; `c706.main.recover_task` runs one
step at a time after the first full frame (each step in a thread on the device) and stops
between files at power-off. The sidecar is `<name>.fit.ckpt`; it is removed after the file has
its final name. `repair_steps` catches every exception but
`MemoryError` per file, so one bad file does not block the ones after it. `recover_task` tells
the rider about files that were kept unrepaired ("Ride not recovered", `app.recover_failed`;
external review 25h), about a ride whose damaged original was kept beside it ("Ride recovered
in part", "<name>: damaged file kept") and tells the history about each repaired ride
(`History.found`), so an open Rides list shows it (25g).

**The full repair** (`_repair_full`, decision 261230-164500-154; fable review 261230 ride-4,
ride-6). `fit.Salvage` reads the `.part` in 4 KB pieces, message by message; each message is
copied as it is to `<name>.fit.tmp` under the definition it was read with, the lap, session
and activity the file lacks are added from the records, and the copy is read back
(`fit.check`) before it is renamed to `<name>.fit`. No buffer grows with the file: a 6 h part
(627 KB) is repaired in a 400 KB heap on the unix port, modules included (it used to hold the
file twice and failed with 1.3 MB free). Measured there for that part: 0.9 s for the full
repair, 7 ms for the repair from a checkpoint with its read-back. Untested on the C706.

- *What a message must be:* a normal header (no compressed timestamp, no developer fields);
  a definition whose fields have known base types and whole sizes; a data message under a
  definition. A timestamp is at most 60 s before and 7 days after the one before it and not
  before 2000, and after the file's head (everything before the first event, record, lap or
  session) every data message has one. The recorder writes nothing else.
- *Past a damaged region:* where that fails the reader searches forward byte by byte for four
  such messages in a row (fewer when they end exactly at the end of the data) whose times
  continue from the last good message, each record a later second than the record before.
  It goes on there. A local number without a definition (the definition was in the damaged
  region), or with one that leads nowhere, is read with the layout this firmware writes
  (`LOCAL_MESGS`). The message right before the damage is left out as well: the damage may
  have begun inside it, and nothing in a FIT message says so. If nothing readable follows, that
  last message is kept (the torn end a power cut leaves).
- *A head that is gone:* when the first message found is not the file_id, the copy starts with
  a file_id, file_creator, device_info and sport of its own, dated by that message.
- *The session:* a session message found in the file is kept (a file closed whole and damaged
  later keeps the ride's own totals); an activity message without one is dropped and both are
  written again from the records.
- *What it cannot do:* see a changed byte inside a message whose neighbours still read (FIT has
  no check per message; the copy then carries it and gets a new file CRC); find messages again
  after a region in which the time jumped back by more than 60 s or forward by more than
  7 days; read a file of another writer's layouts once their definitions are lost.
- *The original:* removed only when nothing of it was left out. When bytes were skipped inside
  the file, more than 4 KB at its end could not be read, the file header is damaged or the copy
  does not read back, the `.part` is renamed to `<name>.fit.bad`: the repair does not try it
  again, Menu > Rides > Unreadable parts lists it and the web app offers it for download. A
  `.part` without any record is removed when it is 4 KB or smaller and kept as `.bad` when
  larger (reliability review R15). A storage error or `MemoryError` during the copy removes
  the `.tmp` and leaves the `.part` for the next start.
- A file the recorder closed whole with a clock correction left to do (the journal) that no
  longer reads back goes the same way, and the correction is then made on the repaired file.

`fit.Mesg.pack` fills the one buffer of its message type and `Writer.write` takes the bytes
from it afterwards. The repair runs in its own thread on the device while a ride that is on
packs the same types, so the repair's writers (`recorder._RepairWriter`) pack in copies of
the types they use, made per repaired file (fable review 261230 ride-3); the merge runs in
steps on the loop's thread and shares the recorder's. While a repair step runs in its thread `hal.storage_busy` is
True and the thread clears it itself: `hal.power_off_ready()` waits for it before the unmount
(`storage_idle`, at most 5 s; external review 11a).
`recorder.sweep(root)` (once at start, `c706.main.sweep_rides`) removes what
a power cut can leave beside the rides: `.fit.new` (a corrected copy), `.fit.tmp` (a repair's
copy), `.fit.mrg` (a merged ride that was not read back yet; "Merging rides" below) and
checkpoints whose `.part` has gone. Before it, `merge.recover(root)` finishes a merge whose
journal was written. Before both, `recorder.unshare(root)` separates names that a cut inside a
rename left on the same clusters (decision 261230-164500-154; architecture.md, "Files on the
data volume"): `<id>.fit` with `<id>.fit.part`, `.fit.tmp`, `.fit.new` or `.fit.mrg`,
`<id>.fit.bad` with `<id>.fit.part`, and any file with its `.tmp`, whenever the two have the
same size. Without it the steps that follow removed one of the two names and with it the
clusters of the other: the ride just saved, or a merged ride whose parts were already gone.
It runs first because every later step removes or renames. `tests/test_fat_rename.py` cuts
the rename at Save and the rename of a merge after each block write on the firmware's FatFs,
then cuts the start after it the same way (about 55 and 65 cuts per folder layout): the ride
reads back whole every time, and is lost without the separation.

`last_path` is cleared when a ride starts (it names this ride's file once it is finished).
Without a file (it could not be opened, or was given up after errors) the recorder tries a
new one at the next lap or after 30 ridden seconds (`reopens`), but not at the lap that ends
the ride (external review 01a: that file held the totals and no record); that file's session
carries the whole ride's totals, and the ride's failed-write count carries on into it. The
two files stay two rides until the rider merges them (owner, decision 261230-135000-142;
"Merging rides" below). A
volume that opens a file and refuses its header leaves no empty `.part` behind
(`fit.Writer`).

**Save result** (decision 261230-121500-120). The end of a ride leaves a `SaveResult` in
`Recorder.result`: `state`, `path` (the finished file), `part` (an unfinished file that is
kept), `records` (in the kept file), `seconds` (recorded by the ride: one record each) and
`reason`.

| state | means | on storage |
|---|---|---|
| `complete` | read back whole (`fit.check`) and a record for every recorded second | `<id>.fit` |
| `partial` | less than the ride, or not finished | `<id>.fit` with a save note, or `<id>.fit.part` (+ `.ckpt`) for the repair at the next start |
| `failed` | nothing kept (no file could be written, or not one record) | nothing |
| `discarded` | the rider's choice (`Recorder.discard()` before `ride.stop()`) | nothing: file, checkpoint and earlier parts removed |

- A ride whose last file holds no record (opened again after storage errors, ended before
  its next second) is `partial` when an earlier file of the ride was kept with records:
  `part` names that file (it used to read "Ride not saved / Nothing was recorded"; fable
  review 261230 ride-2).

- `fit.check(path)` reads the file in 4 KB pieces: header and header CRC, declared size
  against the file size, every message (a data message needs a definition; the last one ends
  at the last data byte), file CRC; it returns (records, sessions) and raises `ValueError`
  for a file a reader would refuse. Nothing is renamed to `.fit` that did not pass.
  `fit.Check(path)` is the same pass in steps (`step()`, `progress()`), for the merge's
  read-back between frames; both step over developer fields in definitions.
- A partial file carries a **save note** before its session: message 0xFF06 (manufacturer
  specific) with the records in the file, the seconds recorded, the failed writes and a magic
  value; `fit.save_note(tail)` reads it. Complete files do not have it, and neither does a
  merged file. It stays in a part that is not merged because no standard FIT field or event
  says "fewer records than the session describes" where the end of the file is read
  (decision 261230-135300-145; import of such a file into Strava and Garmin Connect is
  untested).
- An exception that is not an `OSError` (a message that could not be built: an allocation
  failure, a value of the wrong type) is counted in `write_errors` and `dropped` and raised
  on to `ride.listener_error`. `fit.Writer.write` packs the body first and takes back what
  it added when adding fails, so a message is in the buffer whole or not at all and the file
  stays readable (reliability review R5, external review 02a; before, the header byte went in
  first and every later message was shifted by one byte). Such a ride ends "partial".
  `STALL_N` (5) failures in a row set `Recorder.stalled`: `App.recording_ok()` is then False
  and the storage alert reads "Not recording: ride file error" until a record is written
  again.
- `App.finish_ride` words the summary from the result (`save_texts`); the critical-battery
  banner uses `save_line`.
- During a ride `App.recording_ok()` is False, and the storage alert shows, when the recorder
  has no file (`lost`, "Not recording: storage error"), cannot build its messages (`stalled`,
  "... ride file error"), or when the ride runs and its tick is being called but no second
  has reached the recorder for 5 s ("... ride timer error": a failure inside the tick before
  the record, external review 08c).

Sensors and shifting (decision 261228-011037-19):

- `device_info` per connected sensor at the start (after sport) and again before the session,
  from `Recorder.devices` (the app sets it to `SensorManager.fit_devices()`): device index 1..
  kept per sensor for the file; ANT+ sensors with `source_type` antplus,
  `antplus_device_type` (the ANT+ device type), `ant_device_number`, `ant_transmission_type`,
  `ant_network`, manufacturer / product / serial / software (x100) / hardware version from
  common pages 0x50 / 0x51, `battery_voltage` and `battery_status` from 0x52; BLE sensors with
  `source_type` bluetooth_low_energy, `ble_device_type` (hr 1, power 2, csc 3, speed 4,
  cadence 5), manufacturer mapped from the device information name (Garmin, Wahoo, Quarq,
  SRAM, Stages, Polar ... `recorder.FIT_MANUFACTURERS`), numeric serials, firmware "a.b.c" as
  a.b; `product_name` (BLE model, else the sensor's name, 19 characters) and `battery_level` %.
  An AXS groupset gets one more `device_info` per component battery (rear / front derailleur,
  shifters: volts, status, %); its own entry has the lowest %.
- Gear changes (`AntManager.add_shift_handler`, wired by the app): `event` 42
  `front_gear_change` / 43 `rear_gear_change`, event type marker, `data` = FIT
  `gear_change_data` (rear gear number, rear teeth, front gear number, front teeth, one byte
  each, 0 unknown; teeth from the `gears` channel, i.e. the configured drivetrain). Both
  events at one timestamp when both derailleurs moved; buffered like records.

## Ride history

`c706.record.history` keeps one summary per finished ride (decision 261229-165631-75) in
`<root>/c706/rides/history.bin`: a 16-byte header (`C7H1`, record size) and 104-byte records,
sorted by id after a rewrite, appended otherwise. A summary (the dict the screens and the web
app use, base units):

| key | from the FIT session | notes |
|---|---|---|
| `id`, `size` | file name, file size | |
| `start`, `tz` | start_time (2); activity local_timestamp - timestamp | `tz` in minutes; from the id (local start) rounded to 15 min when the activity has no offset (repaired files) |
| `elapsed`, `timer`, `moving` | 7, 8, 59 | s |
| `dist`, `ascent`, `descent` | 9, 22, 23 | m |
| `speed_avg`, `speed_max` | 14, 15 | m/s |
| `power_avg`, `power_max`, `np`, `work` | 20, 21, 34, 48 | W, kJ; None without a power meter |
| `hr_avg`, `hr_max`, `cad_avg`, `cad_max` | 16, 17, 18, 19 | |
| `kcal`, `laps`, `tss`, `if` | 11, 26, 35, 36 | kcal None when 0 |
| `route` | (not in the file) | the route loaded at the ride's end or start, 24 bytes |
| `alt_max`, `temp_avg`, `temp_max` | 50, 57, 58 | m, degC; `ext` False (and these None) for records written before they existed (decision 261229-172517-86) |
| `partial` | | True: rebuilt from the records (no session message) |
| `gaps` | the save note (message 0xFF06) | True: the file holds less than the ride recorded (catalog flag 4); the totals are the whole ride's. False for a merged ride: its totals are its records' |
| `type` | sport, sub_sport (5, 6) | the ride type key (`road`, `gravel`, `mtb`, `ebike`, `emtb`, `indoor`), None for cycling / generic; bits 8..11 of the record's flags, so the record size is unchanged and records written before ride types read as None. `History.set_type(id, key)` follows a rewritten file (its size does not change, so a load would not see it) |

- **Save:** `App.finish_ride` reads the summary back from the finished file
  (`tail_summary`: session and activity in the last 4 KB), adds the route name, shows it
  ("Ride saved", or "Ride saved with gaps" for a partial file) and appends its record
  (`History.add`). A ride that was not saved, or whose file is not finished yet, is
  summarised from the ride's accumulators (`from_acc`, the same rounding as the session) and
  gets no record: an unfinished file enters the history once the repair has finished it.
- **Load** (`hold()`): one directory pass, then records of vanished files dropped, duplicates
  reduced to the last, records whose file size changed and rides without a record queued;
  the catalog is rewritten atomically when anything was dropped or out of order. A damaged
  catalog is rebuilt from the files (its `.tmp` is tried first).
- **Backfill** (`step(budget_ms)`): one queued ride per step from its session; a file without
  a session is scanned `BLOCK` (1 KB) per step through `recorder._Rebuild`. The newest rides
  are done first. `c706.main.history_task` runs the steps once per start (20 s after the
  ride repair, 30 ms of work then 50 ms of pause); Menu > Rides runs 15 ms per frame while
  open; the web app's ride list up to 5 s.
- **Totals** (`totals(now, tz)`): rides, distance, moving time and ascent for this week (from
  Monday), month, year and all rides, each ride in its own local time; cached per change and
  day.
- `forget(rid)` drops a record; `RideStore.remove()` (device delete, web delete, link
  `ride.del`) calls it.
- `neighbours(rid)` gives the summaries of the rides right before and after one (the merge
  offers of a ride's detail).
- **Unreadable parts:** the directory pass of a load also collects the `<name>.fit.bad` files
  the repair kept: files it could not read at all, and the damaged originals of rides it
  could read in part (`History.bad`, `history.scan(root)`, `bad_files(root)`); `remove_bad(root,
  name)` deletes one and nothing else. Menu > Rides lists them and the web app offers them for
  download (decision 261230-135000-142).

## Merging rides

`c706.record.merge` (decisions 261230-135000-142, 261230-135100-143, 261230-135300-145).
A ride that was recorded into more than one file (a storage fault and a new file mid-ride; a
power cut or restart, the repair, and a new ride after it) is two or more finished rides. The
recorder is not changed; `Merge(root, ids, hist, store)` makes one FIT activity of them when
the rider asks (ui.md, "Ride history").

**The merged file.**

| from | what |
|---|---|
| first part only | file_id, file_creator, device_info, zones_target, sport |
| one ride type in every place | the sport message, the copied and the written laps and the session carry the merged ride's type: the first e-bike type among the parts when a part has one, else the first part's type that is set (`ridetype.merged`, decision 261230-182200-162); parts without a type merge as they are |
| every part, bytes as written | records, events (timer, gear changes), laps, any other message (developer data ids and field descriptions included) |
| written at each join | timer `stop_all` at the part's last timestamp if its timer was running; a lap (trigger `session_end`) for records after its last lap message; timer `start` before the next part's first record if that part has none |
| written again | a lap whose `start_time` lies before its file's first timestamp (the first lap of a file opened again mid-ride): from that file's records, with ascent, descent, calories and zone times as the lap's own less those of the laps already written that ended after it began (its earlier pieces; the last 16 laps are remembered) |
| dropped | every part's session and activity, the save note (0xFF06), and from the second part on the first-part-only messages |
| written at the end | one session, one activity |

- **Definitions.** A part's definition is written when a data message under it is written
  and the local number's definition in force differs: parts with different record layouts,
  and the events, laps and session added here (the recorder's layouts and local numbers),
  redefine local numbers as FIT allows. A definition with developer fields is copied whole.
  Big-endian definitions and compressed-timestamp headers stop the merge ("was not written
  by this device").
- **Distance.** Records carry the ride's distance; the merged file has one rising count
  (offsets patched in the copied bytes). A part whose session began before the file did
  carries on its ride's count: its offset is the distance written before that ride began
  (so it does not matter whether that ride's earlier file was merged in the same go or
  before). Any other part counts from zero again, and is added to what came before, when its
  first record is within 100 m and below the last distance of the part before; otherwise it
  keeps the offset in force. The count never goes back.
- **Lap numbers.** `message_index` is renumbered from 0 across the file.
- **Session.** Totals from the records through `recorder._Rebuild`: timer time (a second per
  record), moving time, distance, average and maximum speed, heart rate, cadence, power,
  normalised power (the 30 s window runs on over a join as over a pause), work, altitude
  range, average grade, temperature, left / right balance, start and end position. Elapsed
  time from the first to the last timestamp. Ascent, descent, calories and time in zones are
  the sums of the laps in the file (the records cannot give them; a lap written here from
  records takes ascent from a 3 m hysteresis and calories from power). TSS and IF from the
  FTP of the parts (session field 45, else zones_target). The activity's local time offset
  is the first one a part gives, else the id's (`tz_from_id`).
- **What a gap is.** Between two parts the timer is stopped. Seconds the ride went on without
  a file are in elapsed time and not in timer time; distance ridden then is in the total.
- **Checks.** Every part must be a finished ride (no `.part`), start after the part before it
  ended ("These rides overlap in time"), parse to its end, and, when it is a finished file
  of ours, match its CRC ("... is damaged"). A file that is shorter than the size in its
  header (a finished file whose end is gone) is refused the same way, in the plan, before
  anything is written (fable review 261230 ride-8). A cut-off file (no size in its header) may end
  in at most 4 KB that does not parse; more, and it is damaged in the middle and refused.
  Free space for the parts' sizes plus 64 KB is checked before anything is written. Before
  the swap the parts are checked again (still there, the same size).

**Steps and memory.** `step()` returns True while work is left: the plan (two small reads
per part: `part_info`), then 512 bytes of a part per step (about 17 records), the session,
4 KB of the read-back per step (`fit.Check`), the swap. `progress()` is 0..0.8 while copying
and 0.8..1 while reading back. RAM: the block, an output buffer written at 4 KB, the totals
(two `Acc`), one reused record dict.

**The swap** (journaled like the clock correction, decision 261230-124500-121):

1. `<id>.fit.mrg` is written, synced and read back: whole, one session, as many records as
   were copied. Anything wrong up to here: the `.mrg` is removed, the parts are untouched,
   `state` is "failed" and `error` says why.
2. `merge.json` (the id, the parts, the merged file's size and record count, the route name)
   is written atomically.
3. The `.mrg` is renamed to `<id>.fit`; the parts are removed.
4. `settle()`: the parts' history records and graph sidecars go, the merged ride gets its
   history record (the first part's route name that has one), the link's index drops the
   parts and lists the merged ride unsynced with `parts` (link-protocol.md). Doing it twice
   changes nothing.
5. The journal is removed.

`merge.recover(root)` runs at the next start before the ride repair, and before another
merge is planned (a journal is never written over: one merge at a time). With a journal: the
merged file, under its name or still a `.mrg`, must be the one the journal names (its size,
and its record count read back with `fit.check`); then it is given its name, the remaining
parts are removed, `settle()` runs and the journal is removed. Otherwise the journal (and a
`.mrg`) go and no part is touched. Without a journal `recorder.sweep` removes a leftover
`.mrg`. An error during step 3 leaves `state` "pending": the next start finishes it.

**The id** is `<first part's start>-N`: N above the -N of every part with that start, without
a file, and not an id the link's index knows (its rides and the ids merged rides replaced).
A merged ride never has the id of a part, and a merge of a merged ride does not return to an
id that was used, so a phone that holds any of them sees a new ride.

`part_info(root, rid)` reads the first 512 and the last 4,096 bytes of a ride: its first
timestamp, its session's end and start, and `early` (the session began before the file: a
file opened again mid-ride). `linked(a, b)` is True when b's ride began inside a.

## Ride graphs

`c706.record.series` (decision 261229-172517-84) turns a finished ride's records into the
columns of its graphs: heart rate, power, elevation, temperature, speed, `W` = 268 columns (the
graph screen's plot), each the mean of its records, by ride time (record i is second i of
riding: the recorder writes one record per running second) and by distance (the record's
distance over the ride's), plus per channel the minimum, mean and maximum of all records and,
per column, the other axis (for the reading line). Stored as int16: bpm, W, 0.5 m, 0.1 degC,
cm/s; `NO_DATA` where a column has nothing.

- `Build(path, rid, size, timer, dist)`: `step()` opens the file, then reads 2 KB of records
  per step through `fit.scan(..., raw=True)` (six fields unpacked by a per-definition plan),
  then makes one channel's columns per step. `progress()` is the share of the file read.
- Sidecar `<root>/c706/rides/graphs/<id>.c7g` (6.5 KB): "C7G1", W, channel mask, FIT size,
  records, N, distance, stats, then the columns. Used while the FIT size and W match;
  `RideStore.remove()` deletes it, `main.history_task` sweeps those of vanished rides.
- `GRAPHS.want(root, summary)` loads the sidecar or starts a build; `step(budget_ms)` works on
  it and saves the sidecar when done. A ride's summary in Menu > Rides calls it 10 ms per
  frame; the graph screen 25 ms per frame at the touch rate.
- Temperature is recorded: the barometer's temperature (nRF `F1 03`, 0.01 degC) goes to the
  `temp` channel and FIT record field 13 in whole degrees (so its graph steps by 1 degC). The
  sensor is inside the case; how far it reads from the air temperature in sun or after
  charging is unverified on the C706.

Measured (`tools/ride_graphs_bench.py`, MicroPython unix port, arm64 host, 2026-12-29,
synthetic 7-hour ride: 25 200 records, 714 KB): 365 steps, 124 ms in all (CPython 86 ms), a
median step of 0.3 ms, the slowest 1.9 ms; the build holds 26 KB of heap; the sidecar saves
in 0.8 ms and loads in 0.15 ms; a 1-hour ride 19 ms. On the device (30-80x): about 4-10 s of
work once per 7-hour ride, 10-25 ms a step, then a few ms per opening.

Measured (MicroPython unix port, arm64 host, 2026-12-29; the device is roughly 30-80x slower,
not measured): a summary from the session 0.1 ms; a 1-hour file without a session (105 KB)
104 steps of 1.2 ms; 500 records inserted 12 ms; totals over 500 rides 1.2 ms.

## Tests

`.venv/bin/python -m pytest tests/test_telemetry_*.py tests/test_record_*.py -q`
(123 tests, 1.5 s). Ride types, the indoor rules, the type changed in place and after the
ride, e-bike records: `tests/test_ride_type.py`, `tests/test_ride_retype.py` and
`tests/mpy/test_ridetype_flow.py` (the list is in [ebike.md](ebike.md), "Tests"). `tests/test_record_sensors.py`: the gear / AXS battery / shift failure
sources, and a ride with an ANT+ power meter (common pages), an AXS groupset (gears, two
component batteries) and a BLE power meter whose FIT, decoded with fitdecode, has the three
gear-change events with gear numbers and teeth and ten sensor `device_info` messages with the
expected fields at start and end. A synthetic 2-hour ride (warm-up, 5 intervals, a 60 s stop, a 300 m climb
and descent) checks timer and auto-pause, averages against the fed data, NP against a reference
implementation, distance from wheel and from GNSS (within 0.5 %), ascent/descent (±5 m), grade
(10 % ± 0.5) and VAM, time in zone per second, calories from power/HR/speed, auto and manual
laps summing to the ride, rolling power, memory growth over 3000 ticks (< 4 KB, tracemalloc),
sunrise/sunset for London. FIT output is decoded with `fitdecode` (CRC checked) and the session
fields Strava uses are compared with the ride. Recovery is tested after a simulated power cut
(RAM buffer lost), a torn last message, an empty file and a finished file with an unpatched
header. `tests/test_telemetry_mpy.py` imports every module under `build/mpunix/micropython`
(single-precision floats) and runs a 20-minute ride with recording there and under CPython:
times, laps, zones and records are identical, sums agree within 0.2 %, at most 3 formatted
fields differ in a last digit, and the MicroPython FIT decodes.

`tests/test_ride_history.py`: the session summary equals the ride's totals (power, laps, TSS,
UTC offset), no power figures without power, the records scan of a file cut before its
session (within 1 of every total), a file that is not FIT, pack / unpack with missing values,
route names cut between characters, offsets from the id, backfill newest first and kept, a
torn append, duplicates, vanished and changed files (route kept), a damaged catalog and the
`.tmp` fallback, forget with and without the records loaded, rides being recorded left out,
totals across week / month / year boundaries and time zones, the app saving a summary with
its route, a discarded ride, a failed summary write caught up later, and
`main.history_task`. `tests/mpy/test_history_flow.py` runs the summary, scan and catalog under
the MicroPython unix port.

`tests/test_ride_merge.py`: two parts with a gap (structure, events, laps, the tail readers),
three parts, in one go and by repeating (the same records, laps, events and session), a ride
split by a storage fault (distance not added twice, its first lap written again, ascent and
calories the ride's own, no save note), parts with another record layout, with a developer
field (read back with fitdecode) and without a session, a ride without power; in every case
the session against the union of the records and the sum of the laps. The guards (overlap,
one ride, a `.part`, a damaged part, no space, a write error, cancel, a copy that does not
read back) leave the folder as it was. A power cut at each stage of the swap (while copying,
before and after the journal, after the rename, between the parts, before the journal goes),
a torn copy under a journal, a bad journal, an error in the rename. History and week totals
before and after, a catalog rebuilt from the files, graph sidecars, the link's index, the new
id, and memory that does not grow with the ride. From a review of the first version: one lap
across three files and a second ride's second file, in one go and by repeating; a lap that
ended where the fault began; ids never used again and `parts` handed on; a later merge that
finishes an earlier one instead of writing over its journal; a part that changed during the
merge; a failed last write; a cut between the removal of the parts and the bookkeeping; a
cut-off part damaged in the middle; a journal that names another ride. `tests/mpy/test_merge_flow.py` runs a merge
in steps, a cut after the journal and the heap check under the MicroPython unix port.

`tests/test_ride_repair_salvage.py` (the full repair): one damaged byte at the first, second,
a middle and the last-but-one record, at the last record (a torn end: no `.bad`), in the
record definition's header and in one of its field sizes, a damaged file header, a zeroed
head; three 512-byte blocks of zeros, of 0xFF, of random bytes and of an older ride's records
(nothing from a block reaches the copy); a file unreadable from the middle on; 300 KB of
random bytes (no message is made from them); with a checkpoint: a damaged header byte and a
changed value before it, a sound file, a long unreadable end; the journaled file damaged in
the middle (salvaged and corrected); a copy that does not read back, a storage error during
the copy, a power cut after the copy got its name; the notice; and a 6 h part, sound and
damaged, repaired under the MicroPython unix port in a 400 KB heap. Every repaired file is
read back with `fit.check` and decoded with fitdecode (CRC on).

`tests/test_ride_graphs.py`: the columns and stats of a synthetic ride equal a brute-force
reference from its samples, the distance and other-axis columns, a short ride (gaps filled),
missing channels, a stop (no columns for it), a ride without distance, a file that is not
FIT, the sidecar (built once, loaded, stale, damaged, swept, removed with the ride), the rows a
summary offers, and the screens (ui.md). `tests/mpy/test_graphs_flow.py` checks the columns
against the reference and the sidecar under the MicroPython unix port; `test_ui_mpy.py` draws
a saved ride's heart-rate graph there with the same pixels as CPython. Synthetic rides come
from `tests/fixtures/history/synthride.py`.

`tests/fixtures/ride_summary/` holds the device's own figures for a set of small FIT files,
for a phone that works out a ride's summary from the synced file (the iOS app's FIT reader):
`make_fixtures.py` (`.venv/bin/python tests/fixtures/ride_summary/make_fixtures.py` from the
repository root) records synthetic rides near 0 N 0 E through the real recorder (a 53-minute
road ride with laps, an auto pause, a manual pause, zones and TSS; one short ride per ride
type and one without a type, e-bike records with fields 117..120, an indoor ride without
positions), a ride saved with gaps (save note), a merge of two rides, a file with developer
fields, a big-endian definition and local numbers defined again, and a cut-off recording given
a valid CRC but no session; `expected.json` has, per file, the history record Menu > Rides
shows, the summary tiles in metric and imperial, the heading, the graph channels, the graph
columns (`series.Build`, W = 268), counts from an independent reader, the zone times, and
`fit.check`'s answer; `History.totals` cases across the change to summer time in Europe/London
(29 March 2026), the turn of the year 2026/2027, a ride late on Sunday that is Monday in UTC,
and missing figures; and the `profile.get` answer (link-protocol.md 3.11).
`tests/test_ride_summary_fixtures.py` regenerates them into a temporary folder and fails when
the committed files differ, and cross-checks the counts with fitdecode.

## Measured

On the MicroPython unix port on the arm64 host (much faster than the ESP32-S3; expect roughly
30-80x slower on the device, not measured): `tick()` including the FIT record 0.08 ms, `put()`
0.7 µs, formatting one source 4.5 µs, free heap unchanged after a 1-hour ride (416 bytes
difference). FIT size about 105 KB per riding hour; the CRC of a 1-hour file takes 15 ms there.

Merging two parts of 2.5 h each (18,000 records, 523 KB) there: 0.55 s in 1,159 steps (0.39 s
copying, 5 ms reading back), the longest step 5 ms; live heap between steps 16 KB, the same
for two 5-minute parts. CPython: 0.44 s. Untested on the C706: an estimate of 15 to 55 s of
work for that ride, done 25 ms per frame, plus reading the 0.5 MB twice and writing it once.

## Not done

- Device timing on the ESP32-S3; the RAM used by `SOURCES` and the module objects on the device.
- Ride types: no upload of any type to Strava or Garmin Connect has been made; the time a
  type change of a finished ride takes on the device (the copy walks every message in
  Python); a trainer's own speed and distance for indoor rides are built (FE-C pages 16 and
  25, decision 261230-231300-185) and untested on a trainer.
- user_profile, bike_profile and course in the FIT file (c606-oss writes them); developer
  fields. The sensor `device_info` and gear events have not been checked in Garmin Connect or
  Strava yet, only with fitdecode.
- Odometer and persisted last position for sunrise/sunset before the first fix (c606-oss keeps
  it in NVS).
- Calories and time in zone of a repaired file come only from what the records hold.
- Ride history: the step times on the device; per-lap detail and best efforts are not kept.
- Merging: the time on the device; import of a merged file, and of a partial part with its
  save note, into Strava and Garmin Connect (fitdecode and `fit.Check` accept both); sensor
  `device_info` from the second part on; a "make this one part standard" rewrite for a
  partial part that has no other part.
