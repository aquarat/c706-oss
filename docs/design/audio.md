# Sound cues (`src/c706/sound/`, `devices/es8311.py`, `hal.audio`)

Short tones for ride events, radar, navigation and device warnings through the C706's own
speaker. Decisions: 261229-084205-54 (settings, quick switch, defaults), -55 (driver, pins,
power), -56 (synthesis and queue), -57 (end of route and climb cues), 261229-180354-92 (the
Test sounds list). Hardware:
[c706-audio.md](../research/c706-audio.md) (pins from vendor firmware analysis, **unverified on
hardware**).

## Layers

```
app.sound(cue)  ->  app.audio = c706.sound.Sound   gate (settings), queue, "audio" task
                         |  renders with c706.sound.synth into a PSRAM pool (once per cue)
                         v
                    hal.audio                     device: c706.hal.device.Audio
                                                  (ES8311 over I2C0 + machine.I2S + amp GPIO8)
                                                  simulator: sim.hal_sim.SimAudio (records, WAV)
                                                  None: no speaker (tests, QEMU, AUDIO = None)
```

`hal.audio` contract: `rate` (Hz), `tail_ms` (what still plays after `play()` returns),
`open() -> bool` (clocks, codec, amplifier), `close()` (amplifier off, codec standby, I2S
released), `volume(db)`, `await play(pcm, name, stop) -> bool` (16-bit little-endian mono PCM;
returns False when `stop()` became true or the device failed). `open()` / `close()` never
raise for a missing or silent codec; `make_audio()` returns None instead.

## Cues

`c706.sound.cues.CUES`. Pitches in Hz, "+n" a gap of n ms after the note; level is per note
(soft cues 55-70 %, warnings 85-100 %); "decay" notes fade over their whole length (chimes).
Sine is soft; bright (sine + third harmonic) for warnings and radar, louder on a small speaker.

| cue | when | category | priority | pattern | ms |
|---|---|---|---|---|---|
| `start` | ride started | ride | info | rising C6 E6 G6 (1047, 1319, 1568), last fades | 310 |
| `resume` | resumed by hand | ride | info | rising E6 G6 | 205 |
| `autoresume` | auto resume | ride | info | the same, softer and shorter | 170 |
| `pause` | paused by hand | ride | info | falling G6 D6 | 215 |
| `autopause` | auto pause | ride | info | the same, softer and shorter | 170 |
| `stop` | ride saved | ride | info | falling G6 E6 C6, long last note | 440 |
| `lap` | manual or distance lap | lap | info | double A6 (1760) | 200 |
| `radar` | one more vehicle behind | radar | radar | urgent rising 1400 1800 2200, bright | 260 |
| `radar_fast` | a fast vehicle (new, or one that sped up) | radar | radar | faster and higher 1800 2200 2600 3000, bright | 260 |
| `radar_clear` | the last vehicle passed | radar clear | info | soft chime G6 then C7 fading | 250 |
| `nav_left` | a left turn: 15 s before it and at it ([routing.md](routing.md), "Turn cues") | nav | warn | tick tick + low A5 | 320 |
| `nav_right` | a right turn, the same | nav | warn | tick tick + high A6 | 320 |
| `nav_cue` | any other cue: roundabout, straight on, walk, steps, ferry | nav | warn | tick tick + middle E6 | 320 |
| `nav_arrive` | end of route, or the destination reached | nav | info | G6 G6 then long C7 | 490 |
| `nav_off` | off the route for 8 s (once per time off it) | nav | warn | E6 B5 warble twice, bright | 320 |
| `nav_ready` | a route is found (while riding), found again, or a way back is found | nav | info | soft rising E6 A6 | 235 |
| `climb` | a route climb starts | climb | info | slow low rise G5 C6 E6 | 420 |
| `summit` | its top | climb | info | high-low-high C7 G6 C7 | 360 |
| `reminder` | moving while paused / not started | reminder | info | two soft fading A5 | 500 |
| `storage` (`alert`) | storage full, not recording (any other warning) | device | warn | three D6, bright | 420 |
| `battery_low` | device battery 20 / 10 / 5 % | device | warn | E6 then C6, bright | 380 |
| `battery_critical` | battery empty, powering off | device | warn | E6 C6 E6 C6, bright | 520 |
| `gnss_lost` | GNSS fix lost during a ride | device | warn | B5 then G5, bright | 300 |
| `sensor_lost` | a sensor lost for 10 s, with its banner (once per sensor in 5 min) | sensor | info | soft low E5 C5 | 280 |
| `sensor_battery` | a sensor reports a low battery | sensor | info | soft C5 C5 | 220 |
| `key` | a key press | key | key | 12 ms C7 tick | 12 |
| `sounds_on` | sounds switched on, volume changed | (always) | info | soft C6 G6 | 180 |
| `test` | "Test tone" in Test sounds, self-test (also with sounds off) | (always) | warn | 1 kHz | 300 |

Rules of the design: rising means going, falling means stopping; repeats mean "count this"
(lap); warnings are bright, information soft; radar is the only cue that cuts in, and every
radar cue is at most 400 ms so the next vehicle is never late. Each cue has a minimum gap
(`gap_ms`: 0.3-0.5 s for ride events, 1 min for battery / storage / GNSS / reminders, 5 and 10
min for sensors, on top of the alerts' own limit of one announced loss per sensor in 5 min,
decision 261229-091551-58; radar is limited to one vehicle tone and one clear tone per 2 s by
the radar bar).

## Settings (Menu > Sound settings; settings.json)

| key | default | meaning |
|---|---|---|
| `sounds` | `true` | master switch; off silences everything (what plays stops) |
| `sound_volume` | `"medium"` | `quiet` -36 dB, `low` -26, `medium` -16, `high` -6 (codec DAC; unverified levels) |
| `sound_radar_keep` | `false` | "Radar when sounds off": vehicle cues even with `sounds` off |
| `sound_nav` | `true` | Navigation |
| `sound_ride` | `true` | Start, pause, end |
| `sound_lap` | `true` | Laps |
| `sound_climb` | `false` | Climbs |
| `sound_radar` | `true` | Radar: vehicles |
| `sound_radar_clear` | `true` | Radar: clear |
| `sound_reminder` | `true` | Reminders |
| `sound_device` | `true` | Battery and storage (and GNSS lost) |
| `sound_sensor` | `false` | Sensors |
| `sound_keys` | `false` | Key clicks |

The menu also has "Test sounds" (below) and, when the board has no `hal.audio`, "Speaker not
available". **Quick switch:** the first item of the page menu, "Sounds On / Off": B then C on
any ride page toggles it, closes the menu and shows "Sounds off" / "Sounds on" for 2 s. A
remote button can be set to "Sounds on / off" (Menu > AXS & power > Remote buttons). The radar's
sounds also need the radar bar on (Display > Radar).

## Test sounds (Menu > Sound settings > Test sounds; `c706.ui.sound_test`)

A list for hearing every cue (decision 261229-180354-92): Volume (the `sound_volume` choice;
a change plays the last cue heard again at the new level), "Play all", then one row per cue
under the headings Ride, Navigation, Radar, Alerts and Other. Each row has the cue's plain name,
when it plays, a play mark and "Off" when its category is switched off. The names and headings
are in `c706.sound.names` (`NAMES`, `GROUPS`, `list_rows()`). Every cue in `cues.CUES` gets a
row: one missing from `NAMES` is listed under its key, and an unknown category goes under
Other. With sounds off, the first row says "Sounds are off: These play anyway for testing";
without a speaker it says "Speaker not available".

Selecting a row calls `Sound.test(name)`. "Play all" plays the cues in list order, 0.7 s apart,
selecting each row while it plays. Any key, tap or drag stops it. Leaving the list stops what
it plays.

## Gate, queue and playback (`c706.sound.Sound`)

`cue(name)` checks, in order: a known cue; `sounds` (or `sound_radar_keep` for a vehicle cue);
the category; the cue's gap; a `hal.audio`. Outcomes land in `history` (last 16, `(name,
outcome)`: queued, off, category, rate, none, busy, full, dropped, stale, play, fail, test,
unknown).

`test(name)` (the Test sounds list) skips the master switch, the category and the gap, changes
no setting and leaves `last` (the gaps of real cues) alone. It needs a known cue and a
`hal.audio`, and goes through the queue like any cue. A real cue of higher priority cuts it
short, and a playing real cue finishes first. A new test play replaces a waiting one and cuts a
playing one short. `testing()` names the test play that is being prepared, plays or waits, and
`stop_test()` ends it. Queue entries are `[priority, seq, name, ticks, test]`. At most one test
play waits, so the queue can hold five.

The queue holds at most four cues, highest priority first (radar 3, warn 2, info 1, key 0),
oldest first within one; the same cue is never queued twice, a vehicle cue and the clear chime
replace each other, cues older than 3 s are dropped, a key click is dropped when anything
plays or waits. A cue of higher priority than the one playing sets a stop flag that `play()`
checks between its 512-byte writes (about 16 ms each at 16 kHz), so radar starts within about
80 ms.

The `audio` task (supervised, `c706.main`) waits on an `asyncio.Event` while nothing is queued
and the device is closed. For a cue it opens `hal.audio` if needed (a failed open is not tried
again for 60 s), sets the volume when it changed, renders the cue if it is not in the pool
(`synth.steps`, a loop turn every 256 samples), and plays it. 1.5 s after the last cue ended it
closes the device: amplifier, codec and I2S clocks off between cues. Power-off closes it first
(`power.shutdown`, step `audio`).

Synthesis (`synth.py`): integer wavetable oscillator (256 entries, 24-bit phase), 4 ms attack,
12 ms release, peaks at 205/256 of full scale (about -2 dBFS); the codec applies the volume, so
the pool (96 KB outside the GC heap, `maps.arena.buffer`) keeps cues across volume changes and
is emptied and refilled when a new cue does not fit. All cues together are about 8.2 s (264 KB
at 16 kHz); a ride with the defaults uses a handful of them.

## Device driver (`c706.hal.device.Audio`, `c706.devices.es8311`)

`device.AUDIO = {"i2s": 0, "sck": 46, "ws": 44, "sd": 43, "pa": 8, "rate": 16000}` (decision
-55). `make_audio(i2c)` reads the ES8311 chip id on the touch bus (I2C0) after the touch
controller is up; anything other than `83 11` leaves `hal.audio` None. `open()`: `machine.I2S`
TX, 16-bit MONO, 2 KB DMA, as an asyncio `StreamWriter`; codec start (slave, MCLK from BCLK x8,
16-bit I2S, DAC up, soft-muted at minimum volume); volume; unmute; amplifier on (high, low,
high with interrupts off, as the vendor); the first `play()` sends 20 ms of silence first.
`close()`: mute, amplifier off, codec standby (the vendor's stop sequence), I2S released.
GPIO45 (codec ASDOUT, VDD_SPI strap) is never touched.

## Simulator and tests

`sim.hal_sim.SimAudio` records every played cue (`played`: name, samples, dB, completed),
takes the cue's virtual time in 512-byte steps (so pre-emption and idle behave as on the
device), and with `python -m sim.run --wav DIR` writes each cue as a WAV file.

Tests: `tests/test_sound.py` (cue table, synthesis, gate, queue and pre-emption on virtual
time, idle close, failed open, pool refill, settings.json, quick switch from the menu and the
remote, the Sounds menu, ride / lap / end cues, key clicks, the sensor-loss cue with its
banner, power-off, the ES8311 sequence on a fake bus, the pin map, route end and climb cues);
`tests/test_sound_test_menu.py` (Test sounds: rows match `cues.CUES` and a new cue appears,
test plays pass the gate while `App.sound()` still obeys it, a second test play cuts the first
short, real cues keep their order, Play all on virtual time, key / tap stop, volume replay,
day and night goldens `menu_sound_test_*`); `tests/test_sound_mpy.py` and
`tests/mpy/test_sound_flow.py` (under MicroPython: rendering
allocates 352 bytes for 8.3 KB of PCM, a muted cue 32 bytes, samples within 4 LSB of CPython's,
the task plays, pre-empts and closes on MicroPython's asyncio).

## Not done

- Nothing is verified on the unit: pins, amplifier pulse, levels, latency, render time on the
  ESP32, current draw. The plan is in c706-audio.md.
- Turn and off-course cues wait for routes with turn data (decision 261228-134256-32).
- No status-bar mark while sounds are off; no per-cue volume.
