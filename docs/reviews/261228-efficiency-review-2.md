# Hardware efficiency review, round 2 (2026-12-28)

Reviewer: review-efficiency (agent). Read-only review of the working tree on 2026-12-28. Nothing
has run on a C706, so every current and every device time below is an estimate; each says what
it rests on. Sources read: the code, the generated `build/firmware/sdkconfig`, MicroPython 1.29
under `firmware/micropython`, the ESP-IDF 5.4.2 sources of the build image, the first battery and
performance reviews, and the companion specification §§4-9.

## Summary

- A 5-hour daylight ride with HR, power, AXS and the phone connected is estimated at about
  77 mA (57-105 mA), so about 385 mAh. The pack's capacity is still unknown (battery review O1).
  Half of it is the ESP32-S3 itself, then the GNSS and the backlight at about a sixth each.
- The first review's top fixes are in the code and I found them as described: backlight
  dimming, CPU scaling 80-240 MHz, the power-off sequence, auto power-off, BLE scan back-off and
  longer sensor intervals. I checked the one assumption the CPU scaling depends on in the IDF
  source, and it holds (see "Good as is").
- New since then: the stock N74 nRF sends about 79 frames a second, not the 30 the first
  reviews assumed. That stream is now the largest CPU load (larger than the UI) and the largest
  source of garbage, and most of it carries values nothing reads (E2). It also carries an
  ambient light reading that the backlight policy does not use (E1).
- Both UARTs interrupt the CPU once per received byte, about 2,400 times a second, because of
  how MicroPython treats `timeout_char=0`. One argument fixes it (E3).
- Estimated CPU load is about a quarter of one core, twice the first review's figure. Light
  sleep while riding stays out of reach: the stock nRF stream alone leaves no gap over 13 ms.
- No finding blocks the first hardware trial. E3 and E7 are worth doing before it, because they
  decide whether the trial's power numbers can be read.

Findings: 0 blockers, 2 high, 5 medium, 6 low.

## Method and measurements

All host measurements were run on 2026-12-28. Scripts were in the review session's scratch directory, not in
the repo: `nrfbench.py`, `nrfbench2.py`, `mapreuse.py` and `simstat.py`.

- **Device factor.** Python time on the S3 at 240 MHz is taken as 60 times the unix port
  (range 40-80), C as 55 times the host, as in the performance review. Allocation figures from
  the unix port are for a 64-bit build; the device allocates about half as many bytes.
- **`tests/test_ui_mpy.py`** (passed): frames between polls allocate 0 bytes; a poll frame
  allocates 1,658 bytes on average and 3,296 at most, so about 6.6 KB/s at 4 polls a second.
- **Simulator, real app, ride running, 60 s per page** (virtual time, constant sensor values):

  | Page | px flushed/s | flushes/s | frames/s | nRF frames/s | NMEA sentences/s |
  |---|---|---|---|---|---|
  | 0: 6 cells | 68,352 | 3.1 | 7.6 | 78.7 | 27.0 |
  | 1: 8 cells | 40,000 | 2.5 | 7.6 | 78.6 | 27.0 |
  | 2: map, 2 cells | 66,677 | 1.6 | 7.6 | 78.7 | 27.0 |
  | 4: 3 cells | 104,619 | 2.4 | 7.6 | 78.7 | 27.0 |

  The backlight sat at 153 of 1023 (the 15 % dim level) and the collector ran 6 times a minute.
  The i80 bus is busy at most 10 ms a second, so redraw policy is still not where the battery
  goes.
- **nRF frame path on the unix port**, one second of stock traffic fed one frame per read:

  | Traffic | Frames, bytes per s | Time per s | Allocated per s |
  |---|---|---|---|
  | Axes at 20 Hz (stock default) | 73, 1,184 | 1.30 ms | 32.7 KB |
  | Axes at 50 Hz (after `E2 02 08 .. 00`) | 133, 2,204 | 1.92 ms | 60.7 KB |
  | 20 Hz, with the CRC in C and unread subtypes dropped early | same | 0.59 ms | 20.6 KB |
  | 50 Hz, same variant | same | 0.72 ms | 31.4 KB |

  `nrf.crc16_xmodem` in Python costs 0.072 us per byte, `c7rt.crc16_xmodem` 0.014 us.

## Where the battery goes: 5-hour ride (estimates)

Scenario: daylight, a data page, HR strap over BLE, Quarq and AXS over ANT+, the phone connected
for media, GNSS at 1 Hz in normal mode, recording, the default settings (backlight 60 %, dimmed
to 15 % after 15 s). Currents are at the battery, with the 3.3 V rail counted as through an LDO,
as in the first review. Datasheet figures are the ones the first review cites (ESP32-S3
datasheet tables 5-8 and 5-9, Quectel LC76G); I had no network access to re-read them.

| Subsystem | mA | Share | Basis |
|---|---|---|---|
| ESP32-S3 cores, 80-240 MHz scaling, about 24 % of one core busy | 36 (29-43) | 47 % | WAITI 22.0 / 36.1 mA at 80 MHz, one core active 51.2 / 65.9 mA at 240 MHz; busy share from the table below |
| PSRAM and flash traffic | 4 (3-6) | 5 % | first review |
| GNSS, default constellations | 12 (8-15) | 16 % | first review |
| Backlight: 15 % dimmed, 60 % for 15 s after each key, banner or lap (taken as 8 % of the time) | 12 (7-20) | 16 % | first review's 30-70 mA at 70 %, PWM linear |
| Panel logic and touch controller | 5 (3-8) | 6 % | first review |
| BLE radio events: phone at 30 ms, HR at 150-250 ms | 3 (2-5) | 4 % | 33 + 5 events a second at 0.5-1 ms each |
| nRF: two ANT+ channels, axes at 20 Hz, UART at 1.3 KB/s | 3 (2-4) | 4 % | estimate; part unverified |
| eMMC, charger, gauge, regulators | 1.5 | 2 % | estimate |
| **Total** | **77 (57-105)** | | **385 mAh (285-525) in 5 h** |

Not in the total: the BLE PHY staying powered between radio events (E4). The datasheet gives no
figure for that state.

**Where the CPU time goes** (ms of one core per second at 240 MHz, estimates):

| Work | ms/s | Basis |
|---|---|---|
| nRF frames, 79 a second | 80 (50-105) | 1.30 ms measured on the unix port, times 60 |
| UI: 4 poll frames and 3.6 other frames | 50 (25-80) | performance review's frame table |
| NMEA, 1.1 KB/s | 21 (15-28) | performance review |
| Touch: 25-30 polls of 5 I2C transactions | 20 (15-30) | estimate |
| `ride.tick`, recorder, nav | 20 (15-25) | performance review |
| About 150 task resumptions a second | 18 (15-20) | 0.118 ms each (rowing lessons D51) |
| Collection every 10 s | 10 (5-15) | 50-150 ms each (performance review M1) |
| BLE events, ANT+ decoders | 8 (5-10) | estimate |
| **Total** | **about 240 (190-290)** | UART interrupts (E3) come on top |

Ten percent of a core costs about 2.9 mA (51.2 mA active at 240 MHz against 22.0 mA idle at
80 MHz).

## Biggest wins, ranked (estimates)

1. **Backlight at 0 in daylight**, driven by the nRF's light reading (E1): 6-15 mA.
2. **GNSS adaptive low power**: 4-7 mA. The setting exists and is untested; it needs an accuracy
   comparison on a ride before it can be the default.
3. **BLE modem sleep** (E4): unknown, perhaps 2-10 mA. A three-line sdkconfig trial at the bench.
4. **Less CPU work**: nRF frames (E2), per-byte interrupts (E3), touch (E8), polling tasks
   (E9), GSV (E10): 4-8 mA together.
5. **Phone link interval** (E5): 1-3 mA.

Together about 20-30 mA, which would bring the ride to roughly 50-55 mA.

**Out of reach with the stock nRF: light sleep.** The IDF's own BLE power example lists an
ESP32-S3 at 17.9 mA in modem sleep and 3.3 mA with automatic light sleep on the main crystal
(`examples/bluetooth/nimble/power_save/README.md` in the build image). Here the nRF sends a frame
every 13 ms on average and cannot be told to stop (spec §4: control 08 only switches 20 and
50 Hz), the asyncio loop waits one tick at a time (`ports/esp32/mpconfigport.h:350-357`), and the
backlight PWM runs from the APB clock. So idle at 80 MHz is the floor. Batching the sensor stream
is one thing an own nRF firmware could offer (`docs/research/nrf-own-firmware.md`).

## Findings

### High

**E1. The nRF reports ambient light and the driver decodes it, but the backlight policy does not
use it. High.**

- Evidence: `src/c706/devices/nrf.py:985-986` stores `light_raw` from `F1 04` (about 9.5 Hz,
  spec §7). Nothing outside `nrf.py` and `diag/` reads it. `src/c706/power.py:170-184` picks the
  level from the settings, the dim timer and sunset only. `docs/design/power.md:42` still says
  "No light sensor is known". `src/c706/config.py:116` keeps the dimmed level at 15 %.
- On the bike: in full sun the backlight stays at 15 % all ride and goes to 60 % for 15 s after
  every key and banner, an estimated 12 mA, on a panel the owner believes is transflective. In a
  tunnel or under heavy cloud before sunset the level does not rise, because only the clock
  decides "night".
- Fix:
  - At the trial, log the reading to `power.csv` (E7) while doing the readability check in
    `docs/hardware/bring-up.md`, to find the raw values for sun, shade, dusk and dark.
  - Then add a rule with hysteresis: bright for 10 s means dimmed level 0 and a lower day
    level; dark means the night level whatever the clock says. Keep the sunset rule when the
    stream is missing or stale (`sensor_ms`).
  - One sample a second is enough (see E2).
- Verified in code: the reading is decoded and unused. Needs hardware: that the sensor at 0x29
  answers on this unit, its scale, the thresholds, and whether the panel reads without light.

**E2. The nRF sensor stream is the largest CPU load and the largest source of garbage, and over
half of its frames carry values nothing reads. High.**

- Evidence:
  - `nrf.py:304-331`: every frame's CRC is computed byte by byte in Python (lines 319-322), then
    a tuple and a `bytes` payload are built (327-328). `c7rt.crc16_xmodem` exists (performance
    review L3) and `nrf.py` does not use it; `record/fit.py:57` does use its FIT counterpart.
  - `nrf.py:943-992`: accelerometer, magnetometer, light and thermistor frames are decoded into
    lists and floats (973, 983-984). No code outside `nrf.py` and `diag/` reads `accel`,
    `mag_raw`, `light_raw` or `ntc_c`. Only the barometer frames (10 Hz) feed telemetry.
  - `nrf.py:996-1000` and `gnss.py:1052-1056` read with `uart.read(256)`, a new buffer each time.
  - Measured (above): 1.30 ms per second of traffic on the unix port, so an estimated 80 ms a
    second on the S3, 5-10 % of a core, and 115 ms at the 50 Hz rate. 32.7 KB/s allocated on
    the 64-bit port, against 3.9 KB/s for `ride.tick`, 1.7-3.1 KB/s for frames and 6 KB/s for
    GNSS in the performance review. The real app adds the ANT+ decoders to this.
- On the bike: about 2 mA for the whole ride (estimate), and twice the garbage the 10 s
  collection was planned for, so each collection pause is longer.
- Fix, in order of effort:
  1. Use `c7rt.crc16_xmodem` in `FrameParser._scan` and `build_frame`.
  2. In `_scan`, after the CRC, count and skip `10/F1` subtypes 00 and 01, and all but one 04
     a second, before building the payload. Keep the per-subtype time stamps.
  3. Read into one preallocated buffer (`StreamReader.readinto`) and reuse the output list.
  4. Later: a C scanner (`c7rt.nrf_scan`) that returns frame offsets.
  Steps 1 and 2 alone measured 0.59 ms per second (55 % less) and 20.6 KB/s. Add a unix-port
  test of time and allocation per second of stock traffic, like `tests/test_ui_mpy.py`.
- Verified in code and by measurement on the unix port. Needs hardware: the real frame rate of
  this unit's N74 1.156, and the device factor.

### Medium

**E3. Both UARTs raise one interrupt per received byte. Medium.**

- Evidence: `src/c706/hal/device.py:84-85` opens the UARTs with `timeout=0, timeout_char=0`.
  `firmware/micropython/ports/esp32/machine_uart.c:444-451` then computes `rx_timeout = 0` and
  calls `uart_set_rx_full_threshold(uart, 1)`. The IDF default is 120 bytes with a 10-symbol
  timeout (`esp_driver_uart/src/uart.c:70-72`). `timeout_char` is used nowhere else in that file.
- On the bike: 1.3 KB/s from the nRF plus 1.1-2.0 KB/s of NMEA gives 2,400-3,300 interrupts a
  second (4,300 at the 50 Hz axis rate). Each one wakes core 1 from idle and, with frequency
  scaling on, switches 80 to 240 MHz and back. At an assumed 15-30 us each that is 4-10 % of a
  core, 1-3 mA. It is also the most frequent wake source by a factor of ten, so it will distort
  any measurement of the CPU scaling at the trial.
- Fix: pass `timeout_char=2` in `UartStream`. The FIFO threshold then stays at 120 and a
  2-symbol gap ends a burst: about one interrupt per nRF frame and ten per NMEA burst, roughly
  100 a second. Reads stay non-blocking (`timeout=0`).
- Watch at the trial: `FrameParser.dropped` / `bad_crc` and GNSS `bad_checksum`. The FIFO has 8
  bytes of headroom above the threshold, 0.7 ms at 115200 baud. If bytes are lost, add a
  `c706sys` call that sets the threshold to 64.
- Verified in code: the threshold of 1. Needs hardware: the cost per interrupt.

**E4. The BLE controller never sleeps between radio events, and the radio is switched on at boot
whether or not anything will use it. Medium.**

- Evidence: `build/firmware/sdkconfig:863` has `# CONFIG_BT_CTRL_MODEM_SLEEP is not set`. In
  `components/bt/controller/esp32c3/bt.c` the PHY is enabled when the controller starts (line
  1982) and disabled only in the sleep path (1121-1122) or when the controller stops.
  `src/c706/phone/link.py:445` and `SensorManager.run()` (`sensors/manager.py:933-941`) call
  `ble.start()` at every boot.
- On the bike: with the phone and one strap connected the radio has work for about 3 % of the
  time and stays powered for the rest. A rider with ANT+ sensors only and no bonded phone runs
  the controller all ride for nothing.
- Fix:
  - At the bench, compare the current with `CONFIG_BT_CTRL_MODEM_SLEEP=y`,
    `CONFIG_BT_CTRL_MODEM_SLEEP_MODE_1=y` and `CONFIG_BT_CTRL_LPCLK_SEL_MAIN_XTAL=y` (the IDF's
    `sdkconfig.40m.esp32s3`), light sleep still off. Check link stability with three sensors
    and the phone over an hour.
  - Do not power the radio when there is no bonded phone, no paired BLE sensor and no pairing or
    search screen open.
- This is the battery review's L4, still open, raised because BLE is now on from boot.
- Verified in code: the configuration and the PHY path. Needs hardware: the saving.

**E5. The phone link keeps the connection interval iOS chose for the whole ride. Medium.**

- Evidence: `docs/design/ble.md:114-116` and `:442-443` record that MicroPython 1.29 cannot ask
  for other parameters after connecting; `extmod/nimble/modbluetooth_nimble.c` has no call to
  `ble_gap_update_params`. `phone/link.py` asks for nothing.
- On the bike: at a typical 30 ms that is 33 radio events a second for five hours, an estimated
  2-3 mA, to carry a track title every few minutes.
- Fix: a small C call (in `c706sys` or a patch) for `ble_gap_update_params`. After the media
  client attaches, ask for 120-150 ms with a peripheral latency of 4 and a 5 s timeout. That
  is inside Apple's accessory rules as I remember them (interval times latency plus one at most
  2 s, timeout at most 6 s); check the current guideline text. Ask for a short interval again
  for a ride transfer.
- Verified in code: no update is requested. Needs hardware: what iOS grants and uses by default.

**E6. Heading-up map: GNSS course noise defeats the tile canvas reuse. Medium.**

- Evidence: `src/c706/maps/view.py:109-110` rounds the heading to 3 degrees with no hysteresis
  and puts it in the canvas key (`:149`). `src/c706/ui/pages/map.py:214-216` passes the raw
  heading on every redraw. Heading-up is the default (`map.py:134`).
- Measured on the host, 240 s on a straight road at 25 km/h, 120 redraws:

  | Case | Full rasters | Reused |
  |---|---|---|
  | North-up | 9 | 111 |
  | Heading-up, course in the middle of a 3-degree bin, noise 0.5 degrees | 12 | 108 |
  | Heading-up, course at a bin edge, noise 0.5 degrees | 57 | 63 |
  | Heading-up, noise 1.0 degree | 33-62 | 58-87 |

- On the bike: a full raster of the larger canvas is an estimated 100-120 ms in a small town
  (1.75-2.1 ms on the host) and several times that in a city. It happens every 4 s instead of
  every 25 s: 1-3 mA while the map page is shown, and a key pressed during it waits.
- Fix: keep the previous rounded heading until the course is more than one step away from it,
  low-pass the course over 3-5 s in `MapPage`, and add a noisy-course case to
  `tests/test_maps_render.py`.
- Verified by measurement on the host. Needs hardware: real course noise and raster times.

**E7. The trial cannot say how busy the CPU is, how long collections take or whether UART bytes
were lost. Medium.**

- Evidence: the `power.csv` header (`power.py:100-101`) has none of these. `main.py:467-482`
  records `gc_ms`, `gc_max_ms` and `gc_runs` and nothing reads them. `FrameParser.dropped`,
  `bad_crc` and GNSS `bad_checksum` are read only by the self-test (`diag/steps.py`).
  `CONFIG_PM_PROFILING` is off and `c706sys.pm_get()` returns only the configuration.
- On the bike: after the first ride the log gives percent per hour and nothing that separates
  the CPU from the backlight or the GNSS. Whether frequency scaling works at all cannot be told.
- Fix: add columns for the longest collection and the count, GC heap used, internal RAM free
  and lowest (`c706sys.heap_info()`), nRF frames / dropped / bad CRC, NMEA sentences / bad
  checksums, mean light reading, and the connection interval of each BLE link. For CPU load,
  count idle-hook calls per core in `c706sys`, or build the trial image with
  `CONFIG_PM_PROFILING=y` and expose the time spent in each frequency mode.
- Verified in code. This completes the battery review's M6 and the performance review's M3.

### Low

**E8. Touch is polled 25-30 times a second all ride, also while touch is locked. Low.**
`src/c706/app.py:1009-1018` polls on every loop turn; each poll is five I2C transactions
(`devices/touch_axs.py:133-165`). While the ride runs above 3 km/h, `touch_locked()`
(`app.py:859-867`) throws the result away unless the map's buttons are in use. Estimated 15-30 ms
of CPU a second, under 1 mA. Fix: 4 Hz while locked or dimmed, 10 Hz idle, 30 Hz from the first
contact until 1 s after lift-off. Open since the battery review (L1) and the performance review
(L4). Verified in code.

**E9. Four tasks poll on a timer where an event would do. Low.**
`gc_task` wakes 33 times a second to see whether a frame was drawn (`main.py:469-475`).
`AntManager.run` pumps an empty queue 20 times a second (`devices/ant.py:1117-1129`).
`PhoneLink.run` ticks 10 times a second and, while a bonded phone is away, builds the
advertising payloads on every tick (`phone/link.py:301-314`, `341-351`;
`ble/peripheral.py:151-167`). The sensor manager ticks 4 times a second
(`sensors/manager.py:945-947`). Together about 65 of the 150 task resumptions a second. Fix:
collect from `ui_task` right after a frame; let the ANT+ pump wait for a queue event or its next
deadline; tick the phone link once a second with cached payloads. Verified in code.

**E10. GSV and GSA are still sent every second and every NMEA byte is walked in Python. Low.**
`src/c706/devices/gnss.py:499-529`. `set_nmea_rate()` exists (`gnss.py:1173-1177`) and nothing
calls it. GSV is about 60 % of the bytes (performance review L2). Fix: after the baud lock send
`$PAIR062,3,5` and `$PAIR062,2,5`, and restore every fix while the GNSS screen is open. That
halves the NMEA parsing (about 10 ms a second) and the GNSS UART traffic. Open since the battery
review (M3). Untested on the AG3352Q.

Status (2026-12-30, gnss-stall session): GSV done (decision 261230-034619-110): `$PAIR062,3,5`
after the baud lock, `,1` while a sky view is on screen; verified on hardware, NMEA 1.6 to
0.8 KB/s, the parser 6.2 % to 2.5 % of a core. GSA stays at every fix (four sentences, the fix
dimension and DOPs).

**E11. The bond document is rewritten to NVS on every phone reconnection. Low.**
`BondStore.add_phone()` sets `dirty` even when nothing changed (`src/c706/ble/bonds.py:225-236`);
`PhoneLink.on_encrypted()` calls it on each encrypted connection (`phone/link.py:137-149`);
`SecretStore.set()` does the same for an unchanged key (`ble/central.py:499-509`); the pump then
saves (`central.py:822-836`). Each save writes a 0.7-2 KB blob into the vendor's 16 KB `nvs`
partition. Wear is not a concern (an estimated page erase per 3-4 saves, spread over three
pages), but each write stops the Python task while the flash cache is off, about 45 ms when a
page is erased, and the partition's free space is unknown. Fix: set `dirty` only on a change, and
log the NVS free entries at boot. Verified in code; free space needs hardware.

**E12. An absent paired ANT+ sensor is searched for 30 s in every 90 s, for ever. Low.**
`src/c706/devices/ant.py:92`, `101`, `605-614`. Better than the continuous search the battery
review found (L2), but still about a third of the time in receive on the nRF for each such
sensor, an estimated 1.5-2 mA. Fix: after 10 minutes without the sensor, search 30 s in every
5 minutes; the sensor screen and a ride start restore the fast cycle. Needs hardware: the nRF's
own search time-out.

**E13. No way to switch the GNSS off for indoor rides. Low.**
`gnss_power` offers only normal and save (`src/c706/config.py:120`, `137`). On a trainer the
receiver searches for the whole session at acquisition current, an estimated 12-20 mA. Fix: a
third choice "off" that parks the receiver (`Gnss.park()`) and wakes it through the nRF.

## Earlier findings still open

| Finding | State |
|---|---|
| Battery M3: GNSS output rates | ALP option present, untested; GSV reduction not done (E10) |
| Battery M4, performance H3: map redraws | Canvas margin is now 48 px (`map.py:33`, `105`); heading-up still redraws (E6) |
| Battery M6: power log | Present; CPU load, collection time, heap and UART errors missing (E7) |
| Battery L1, performance L4: touch rate | Open (E8) |
| Battery L2: ANT+ re-search | Reduced to a third of the time (E12) |
| Battery L4: BLE modem sleep | Open (E4) |
| Battery L5: Wi-Fi power rules | No Wi-Fi code yet; the rules are still not in `docs/design/power.md` |
| Battery L6, performance M5: 16 KB instruction cache, `IRAM_ATTR` loops | Open, left for the bench |
| Performance L3: CRC in C | Done for FIT; not used by `nrf.py` (E2) |
| Performance L5: PSRAM memory test, 1 s Ctrl-C window | Open |
| Performance L7: eMMC sync latency | Unmeasured |
| Battery O1: pack capacity | Unknown |

Documentation that no longer matches the code: `docs/design/devices.md:338` and the docstring at
`src/c706/hal/device.py:7` give the nRF ring as 6 KB; the code has 8 KB (`device.py:75`).
`docs/design/power.md:42` says no light sensor is known (E1).

## Good as is

- **CPU scaling works with BLE on.** The controller holds an `APB_FREQ_MAX` lock all the time.
  On the S3 that mode maps to 80 MHz (`esp_pm/pm_impl.c:452-455`; only the original ESP32 maps
  it to 240), so idle time does drop to 80 MHz. `docs/design/power.md` is right about this.
- **UART rings are in internal RAM.** With `CONFIG_UART_ISR_IN_IRAM=y` the driver allocates
  them with `MALLOC_CAP_INTERNAL` (`uart.c:49`, `1791`): 8 + 12 + 2 KB.
- **Memory placement.** Framebuffer and map canvas in PSRAM, 64-byte aligned
  (`mod_gfx.c:152`); LCD bounce buffers and the tile read buffer in internal DMA RAM
  (`mod_lcd.c:125`, `mod_c7rt.c:48`); tile cache outside the GC heap.
- **Flush path.** Dirty rectangles, a semaphore wait, the GIL released, at most 10 ms of bus
  time a second in the simulator.
- **eMMC writes.** One FIT sync and one checkpoint every 10 s (`record/recorder.py:563-566`,
  `696-716`), one power-log line and one crash-log heartbeat a minute: about 2,000-3,500 sector
  writes an hour, far below any wear limit for an 8 GB part (estimate). The crash log is being
  changed by another agent and was read only as work in progress.
- **BLE.** Reconnect scan backs off to 2.5 %; HR, speed and cadence ask for 150-250 ms, power
  for 100-150 ms (`sensors/manager.py:66-78`); scan results are copied without allocating.
- **Backlight, power-off, auto-off and the low-voltage path** are as the first review asked.
- **Wi-Fi** is never started: no code under `src/c706` imports `network`.
- **DEM**: read only for the barometer calibration (ten lookups, once per power-on,
  `dem/baro.py`) and at route import, which runs in a thread. Nothing per second while riding.

## Needs hardware to confirm

1. The pack's capacity, and every current in the budget: bench steps for backlight 0 / 15 / 60 %,
   GNSS normal / ALP / parked, BLE off / idle / linked, CPU 240 fixed against 80-240.
2. E1: the light reading in sun, shade and dark, and whether the panel reads unlit.
3. E3: interrupt rate and CPU load before and after `timeout_char=2`; no lost bytes.
4. E4: current and link stability with BLE modem sleep.
5. E5: the interval iOS uses, and whether it grants a longer one.
6. E2 and the CPU table: `time.ticks_us()` around the nRF feed, a poll frame and a collection.
7. E11: free entries in the vendor's NVS partition.
