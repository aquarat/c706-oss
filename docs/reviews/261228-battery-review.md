# Battery efficiency review (2026-12-28, commit fbe2950)

Reviewer: review-battery. Read-only review of `fbe2950`. Nothing has run on a C706 yet, so the
current figures below are estimates built from datasheets and from simulator measurements of
display and storage traffic. Every hardware inference says how confident it is.

## Summary

- **As committed, a typical ride is estimated at about 120 mA (range 90-190 mA). That is
  roughly 1.5 to 2 times what the vendor firmware must average to reach the ~20 h a reviewer
  measured.** The battery capacity is not known (it is not in docs/hardware, c606-oss, the
  reviews or the spec pages), so we cannot give runtime as one number. It is about 11 h on a
  1500 mAh pack, against the vendor's 17-25 h claim, so this is a regression.
- The two biggest costs are a backlight that never times out (and starts at 70 %, ignoring the
  user's setting) and a CPU clock fixed at 240 MHz. The build already has `CONFIG_PM_ENABLE=y`,
  but nothing calls `esp_pm_configure` with a lower minimum frequency. MicroPython's
  `machine.freq()` sets min = max.
- The asyncio loop does not busy-poll. With UARTs that have no fd it wakes once per FreeRTOS
  tick (100 Hz) and spends most of its time in WAITI. Light sleep is not viable while riding:
  the nRF sends keys and battery frames on a UART every ≤300 ms, and the GNSS streams NMEA.
- **Top changes by expected saving:** (1) backlight timeout, plus auto and night levels:
  20-60 mA; (2) dynamic frequency scaling down to 80 MHz: ~10 mA; (3) back off the BLE
  reconnect scan and ANT re-search for paired sensors that are absent: 0-10 mA; (4) BLE
  connection intervals of 100-250 ms instead of 30-50 ms: 3-5 mA; (5) GNSS power-save (ALP)
  mode as an option: 4-7 mA. Together they bring the estimate to about 60 mA, which is at or
  above the vendor's level.
- **Standby risks:** power-off does not park the GNSS (the vendor sends `$PAIR650,0`), there is
  no idle auto power-off, and the REPL fallback after a crash never powers off.

## Current budget, typical ride

The scenario is a 3-4 h daylight road ride: data page in front, HR, power and speed/cadence
sensors over BLE, an AXS groupset over ANT+, GNSS tracking at 1 Hz, recording, no phone link,
no Wi-Fi. Currents are mA drawn from the battery. Because the regulator topology is unknown,
the rail current is counted as battery current (as through an LDO). A buck converter would cut
the 3.3 V loads by about 15-20 %.

| Subsystem | As committed | After the top fixes | Basis |
|---|---|---|---|
| ESP32-S3 digital, 240 MHz fixed, ~85-90 % of the time in WAITI | 38-50 (**45**) | 28-38 (**33**), DFS with 80 MHz idle | ESP32-S3 datasheet v2.2, Table 5-9: WAITI 32.9 / 47.6 mA at 240 MHz and 22.0 / 36.1 mA at 80 MHz (Typ1: all peripheral clocks off, Typ2: all on); single core active at 240 MHz is 51.2 / 65.9 mA. The ~10-15 % busy share of one core is an estimate (below). |
| PSRAM and flash traffic | 3-6 (**4**) | 3-5 (**4**) | Estimate. Table 5-9 note 3: flash access adds ~10 mA in 2-line mode. The note under Table 5-10 gives 140 µA for 8 MB octal PSRAM in light sleep, so the active figure here is an estimate. |
| BLE: 3 sensor links at the 30-50 ms default | 4-7 (**5**) | 1-2 (**1.5**) at 100-250 ms | Table 5-8: RX 93 mA, TX 193 mA at +9 dBm (the build's default). Estimate of 0.5-1 ms of radio per connection event. |
| BLE reconnect scan while any paired sensor is absent | +6 | +1 | `SCAN_SLOW` 30 ms of every 300 ms = 10 % × ~60 mA RX over idle |
| GNSS AG3352Q, default constellations, 1 Hz | 8-15 (**12**) | 4-8 (**6**) in ALP mode | Quectel LC76G spec V1.1 (AG3352 modules): PB variant (AG3352Q, 1.8 V) 15 mA / 27 mW tracking and 7.5 mA / 13.5 mW ALP; AB variant 36 mA at 3.3 V; GPS+GLONASS only is 14.5 mA (PB). |
| nRF: ANT+ channels open, IMU/baro, UART | 1-3 (**2**) | 1-3 (**2**) | Estimate. Nordic nRF52832 radio RX ~5.4 mA (DC/DC, 3 V) at a low duty cycle. The nRF part on the C706 is not identified. |
| ANT+ re-search for an absent paired sensor | +3-5 | +0.5 | Estimate: a search is near-continuous RX on the nRF |
| Panel logic and touch controller | 3-8 (**5**) | 3-8 (**5**) | Estimate (AXS15231 has no published figure) |
| Backlight at 716/1023 (70 %) | 30-70 (**45**) | 5-15 (**8**): 15 s timeout by day, wakes on events | Unknown panel. 3.5" 320x480 modules list 120-150 mA at full for six LEDs (4D Systems 4DLCD-35-320-480) and 40 mA (Orient AFK320480A0). PWM is roughly linear. |
| eMMC: fsync every 10 s, idle in between | <0.5 | <0.5 | Estimate; measured 5-6 fsyncs a minute in the simulator |
| Charger, gauge, regulator quiescent | ~1 | ~1 | Estimate |
| **Total, all sensors present** | **~120 (90-190)** | **~60 (45-90)** | |
| Extra if one paired BLE and one ANT sensor are absent (second bike) | +9-11 | +1.5 | |

The rowing-computer project (the author's unpublished notes on that project, "Power") measured
110-195 mA total on a similar ESP32-S3 and MicroPython stack with a display. That matches the
as-committed estimate.

**Where the CPU time goes (estimate, 240 MHz):** about 4 poll frames a second, at 5-12 ms of C
drawing plus 2-5 ms of Python each. About 4 other frames a second, at ~1-2 ms each. Touch at
30 Hz (I2C blocks on a semaphore, so the CPU is mostly idle). NMEA parsed byte by byte in
Python, at about 1.5-2 KB/s and ~20 sentences a second (c606-oss HARDWARE.md). nRF frames with
CRCs computed in Python (~30 frames a second). BLE notifications. The map, when shown: 70-230
ms per full redraw (estimate in docs/design/maps.md). That comes to 100-150 ms of busy time a
second, or 10-15 % of one core, which leaves room for an 80 MHz floor.

**Display traffic, measured in the simulator.** Working tree, real app, synthetic ride at
virtual 1×, 55 s per page:

| Page | px flushed/s | flushes/s | i80 bus time at 20 MHz | PSRAM read for flush |
|---|---|---|---|---|
| 1: 6 cells (power graph, solid HR) | 152 552 | 6.3 | 15 ms/s (1.5 %) | 298 KB/s |
| 2: 8 plain cells | 99 886 | 5.6 | 10 ms/s | 195 KB/s |
| 3: map, no map data | 29 323 | 0.9 | 3 ms/s | 57 KB/s |
| 4: 3 graph cells | 188 160 | 3.9 | 19 ms/s | 368 KB/s |
| 5: climb page | 56 203 | 1.6 | 6 ms/s | 110 KB/s |
| 1 with the backlight off (B hold) | 125 544 | 5.2 | 13 ms/s | 245 KB/s |

Touch was read 30.3 times a second on every page; the app ran ~8.3 frames a second. Bus and
PSRAM duty stay under 2 %, so redraw policy is not where the battery goes. The script
(`flushstat.py`) was in the review session's scratch directory, not in the repo.

### Runtime implied

Runtime uses 90 % of nominal capacity as usable.

| Capacity (unknown) | As committed, 120 mA | After fixes, 60 mA | Vendor average needed for ~20 h |
|---|---|---|---|
| 1200 mAh | 9 h | 18 h | 54 mA |
| 1500 mAh | 11 h | 22 h | 68 mA |
| 2000 mAh | 15 h | 30 h | 90 mA |

Battery life figures: 17-25 h claimed ([the5krunner spec page](https://the5krunner.com/specs/magene/c706/),
[Cycling Weekly](https://www.cyclingweekly.com/reviews/computers-gps-watches/magene-c706-bike-computer-review-flagship-hardware-fledgling-software)).
Cycling Weekly measured ~20 h in 24-32 °C with a radar and power meters connected. Halfords
lists up to 25 h and All4Cycling up to 28 h.

## Findings

### High

**H1. Backlight: no timeout, no auto or night policy, and the boot level ignores the user's
setting.** `src/c706/hal/device.py:58,242`, `src/c706/app.py:94,321-326`,
`src/c706/main.py:127-134`, `docs/design/ui.md` "Not done" (no backlight timeout).

- `App.__init__` applies the setting (default 60 % = 613) while the display is not ready, so
  it is stored as `pending_level`. `main()` then awaits `hal.start()`, which overwrites
  `pending_level` with `BACKLIGHT_DEFAULT = 716`, and nothing re-applies the setting. Verified
  in the simulator: a 20 s headless run ends with `panel.backlight = 716` while
  settings.backlight is 60 (`sim/hal_sim.py:243,312` copies the device). A user who lowers the
  brightness gets 70 % again after every boot.
- The backlight then stays on for the whole ride. Only B-hold toggles it, and every key wakes
  it.
- **Why it matters:** the backlight is the largest single load: an estimated 30-70 mA at 70 %,
  about 40 % of the budget. Commercial units with transflective or MIP displays run unlit by
  day. The vendor's 17-25 h is hard to reach with a lit TFT unless the backlight is low or
  timed out. c606-oss found the related CC700 Pro panel transflective, and the C706's has not
  been checked (survey, "Display").
- **Fix:**
  - After `hal.start()` call `app.apply_backlight()`, or have `start()` leave `pending_level`
    alone when one is already set. Add a sim test asserting that the panel level equals the
    setting.
  - Add a "Backlight" setting: always on / 5 s / 15 s (default by day on a transflective panel)
    / 30 s / 1 min. The backlight turns on for keys, touch, banners (lap, notification,
    alerts), popups and ride start and stop.
  - Use a separate night level, chosen from `telemetry/sun.py` sunset and sunrise (the source
    already exists), and keep the light day theme at night unless the user picks night.
  - Read the ambient light sensor if we find it. The spec pages mention one; nobody knows where
    it is (open question).
- **Severity:** high. **Effort:** S for the boot bug and the timeout, M for auto and night.
- **Confidence:** high that the code behaves this way. The current is an estimate until we
  measure it.

Status (2026-12-28): fixed in `src/c706/hal/device.py`, `sim/hal_sim.py` (start() keeps the
app's level), `src/c706/power.py` (timeout to a dimmed level, default 15 s → 15 %, never off;
night level from telemetry.sun; wake on input, banners, popups, ride events, `power.wake()`),
`src/c706/app.py`, `src/c706/config.py`, `src/c706/ui/settings.py`; tests
`tests/test_power_policy.py`, `tests/test_power_sim.py`; decision 261228-105528-27. The light
sensor is still unknown; dim level and timeout await O2.

**H2. The CPU runs at 240 MHz all the time; dynamic frequency scaling is built in but never
configured.**

- **Where:**
  - `firmware/boards/MAGENE_C706/mpconfigboard.cmake:15` pulls in `sdkconfig.240mhz`.
  - The generated `build/firmware/sdkconfig` has `CONFIG_PM_ENABLE=y` (from MicroPython's
    `sdkconfig.base:43`), but `# CONFIG_PM_DFS_INIT_AUTO is not set`,
    `CONFIG_FREERTOS_HZ=100` and `# CONFIG_FREERTOS_USE_TICKLESS_IDLE is not set`.
  - `firmware/micropython/ports/esp32/modmachine.c:119-123`: `machine.freq(f)` calls
    `esp_pm_configure` with `max_freq_mhz = min_freq_mhz = f, light_sleep_enable = false`, so
    Python cannot ask for DFS.
- **Why it matters:** the loop sits in WAITI ~85-90 % of the time (see the loop note under
  L1). At 240 MHz, WAITI is 32.9-47.6 mA; at 80 MHz it is 22.0-36.1 mA (Table 5-9). That
  saves ~10-11 mA, the second-largest item, at no cost in drawing speed, because bursts still
  run at 240 MHz.
- **Fix:** add a one-line native call that runs
  `esp_pm_configure(&(esp_pm_config_t){.max_freq_mhz = 240, .min_freq_mhz = 80, .light_sleep_enable = false})`,
  for example `lcd.pm(240, 80)` in `mod_lcd.c`. Alternatively set
  `CONFIG_PM_DFS_INIT_AUTO=y` (that picks XTAL, 40 MHz, as the minimum, which is too low:
  below). Call it from `device_main()` after the HAL is built. Record a decision.
  - **Floor at 80 MHz, not 40.** The UART driver holds an `ESP_PM_APB_FREQ_MAX` lock
    (`esp_driver_uart/src/uart.c:1802`), so APB stays at 80 MHz and the UART baud rates and
    LEDC 20 kHz (`LEDC_AUTO_CLK`) are unaffected. `esp_lcd` i80 takes its own PM lock only per
    transfer (`esp_lcd_panel_io_i80.c:501-509`). A 40 MHz floor would halve APB and break
    those.
  - Then measure the frame times. A blocking I2C or flush call releases the CPU on a
    semaphore, so it does not keep the clock high.
- **Severity:** high. **Effort:** S.
- **Confidence:** medium-high on the saving (datasheet figures). The S3 in this unit has
  embedded PSRAM, which the datasheet says may add current.

Status (2026-12-28): fixed in `firmware/cmodules/c706sys/` (new device-only module:
`pm_configure`, `pm_get`, `reset_reason`, `RESET_NAMES`, `usb_host`), `src/c706/hal/device.py`
(`cpu_pm`), `src/c706/power.py` (applies 240/80 at start-up, setting `cpu_power_save`);
decision 261228-105529-27. The IDF sources confirm the review's reasoning (APB stays 80 MHz;
the BLE APB lock maps to 80 MHz on the S3; `machine.UART` uses XTAL). Not measured.

**H3. Power-off leaves the GNSS (and possibly the nRF's ANT channels) running.**
`src/c706/app.py:388-398`, `src/c706/hal/device.py:261-273`, `src/c706/devices/gnss.py`
(HEAD has no park or off call), `docs/hardware/c706.md` (GNSS row).

- The vendor parks the AG3352Q in RTC mode with `$PAIR650,0` before switching off, and wakes it
  at boot through the nRF (`E2 02 07 .. 01`). c606-oss HARDWARE.md says "the vendor never sends
  'on' at boot; the module is already powered". That suggests the GNSS supply is not cut when
  the nRF switches the ESP32 off.
- Our `power_off()` syncs and unmounts, then sends the nRF power-off. It does not park the GNSS
  (`$PAIR650,0`) or switch it off (`E2 02 07 .. 00`), and it does not close ANT channels, turn
  off the backlight or send DISPOFF.
- **Why it matters:** if the GNSS rail stays up, a unit that is "off" keeps tracking at
  27-119 mW, about 8-15 mA. That empties a battery in roughly 4-8 days on a shelf. The vendor
  unit holds charge for weeks, and the first NMEA taking about 1 minute after boot (c606-oss)
  fits the receiver waking from RTC mode.
- **Fix:**
  1. In `App.power_off()`, before `devices.power_off()`, send `$PAIR650,0` (or
     `gps_power(0)`), close the ANT channels, set the backlight to 0 and send `lcd.display(0)`.
  2. If the ESP32 is still running 2-3 s after the power-off command (the nRF may keep it
     powered while charging), go to a low-power holding state: backlight off, `machine.freq(80)`,
     and only the key handler running.
  3. Measure the off current once with a meter on the battery lead.
- **Severity:** high if the inference holds, medium otherwise. **Effort:** S.
- **Confidence:** low-medium: it is inferred from the vendor's behaviour and has not been
  measured.

Status (2026-12-28): fixed in `src/c706/power.py` (`shutdown()`: GNSS `$PAIR650,0` → ANT+
close → backlight 0 + DISPOFF → BLE off → sync/unmount → nRF power-off twice, all bounded),
`src/c706/devices/gnss.py` (`park()`), `src/c706/devices/nrf.py` (`POWER_OFF_FRAME`),
`src/c706/hal/device.py` (`power_off_now` parks the GNSS too), `src/c706/app.py`; tests
`tests/test_power_shutdown.py`, `tests/test_power_sim.py`; decision 261228-105530-27. Fix 2
(holding state while charging) is deferred: the ESP returns to c706_boot with the display off
until O4 is measured.

**H4. No idle auto power-off and no low-battery shutdown.** The app, `docs/design/ui.md` and
`docs/roadmap.md` have nothing for either.

- A unit left on after a ride, or switched on in a bag, runs at ~70-120 mA until it is empty.
  The rowing-computer lessons record the same failure ("A hung firmware drew about 26 mA" and
  could not be switched off).
- Commercial units switch off after 10-30 minutes stopped with no input and no movement.
- There is no shutdown on low voltage either. The nRF reports mV every 300 ms, but nothing acts
  on it, so a ride ends in a brownout instead of a saved file. Boot recovery saves all but the
  last 10 s, so data mostly survives.
- **Fix:**
  - When the ride state is `stopped`, there has been no key or touch for N minutes (default 15),
    speed is under 1 km/h and USB is not powering the unit: show a 30 s "Powering off" popup
    with a cancel key, then `power_off()`.
  - When the battery stays at or below a voltage threshold for 30 s (to be set from the pack;
    "cut off on voltage, never on gauge percentage", rowing lessons D117): finish and save the
    ride, then power off.
  - Find out whether `status_f0` really is the charger state; until then, treat it as
    unconfirmed.
- **Severity:** high. **Effort:** S-M.

Status (2026-12-28): fixed in `src/c706/power.py`: auto power-off after `auto_off_min`
(15) minutes stopped, idle, still and not on USB/charger, with a 30 s cancelable popup;
"Battery low" at 20/10/5 %; at ≤ 3400 mV for 30 s the ride is saved through
`App.finish_ride(True)` and the unit powers off 5 s later. Tests `tests/test_power_policy.py`,
`tests/test_power_sim.py` (sim battery drain: ride saved, GNSS parked, ESP off); decision
261228-105530-27. 3400 mV is assumed until the pack is known; status F0 is still unconfirmed.

### Medium

**M1. The BLE reconnect scan runs at 10 % duty for as long as any paired BLE sensor is
missing.**

- **Where:** `src/c706/sensors/manager.py:682-691` (started whenever `_missing()` is
  non-empty, never stopped or slowed), `src/c706/ble/central.py:110-112`
  (`SCAN_SLOW = (300000, 30000)`).
- **Why it matters:** riders often have sensors paired from another bike, or an HR strap they
  are not wearing. The radio then receives 10 % of the time all ride: about 6 mA
  (Table 5-8 RX 93 mA, minus ~33 mA idle, × 10 %). That is about 5 % of runtime for nothing.
- **Fix:**
  - Keep 10 % for the first 2-5 minutes after boot or after a link drops (fast reconnect
    matters then).
  - After that, drop to about 2 %: a 30 ms window every 1.28-1.5 s. For a sensor that has not
    been seen at all during this power-on, go to a 30 s scan every 5 minutes.
  - A "Search again" action on the sensor screen restores the fast scan.
- **Severity:** medium. **Effort:** S.

Status (2026-12-28): not handled in the power round; moved to the replay round (owner of
`src/c706/sensors/` and `src/c706/ble/`).

Status (2026-12-28, replay agent): done in `sensors/manager.py` and `ble/central.py`
(owners may now ask for an (interval, window) duty). While a paired BLE sensor is missing
the scan is continuous for 30 s after boot, a lost link or `SensorManager.wake_reconnect()`,
then 10 % to 5.5 min, then a 3 s window at 50 % every minute (2.5 %). The sensor list and
detail screens wake it (through `paired()` / `detail()`); pages that need a kind can call
`wake_reconnect(kind)` (not wired: UI code). Measured in the simulator (1 h ride on BLE
sensors, HR strap absent all ride, power meter away 2 min at 31 min): receiver time 5.3 % of
the ride (196 s of 3684 s) against 10.0 % before; it tends to 2.5 % on longer rides. The power
meter reconnected after its drop. Test: `tests/test_replay_fixes.py`.

**M2. BLE sensor links use NimBLE's 30-50 ms connection interval with latency 0.**

- **Where:** `src/c706/sensors/manager.py:724` calls `ble.connect()` without intervals.
  MicroPython falls back to `BLE_GAP_INITIAL_CONN_ITVL_MIN/MAX`, which are 30 ms and 50 ms
  (`modbluetooth_nimble.c:1251-1252`, `ble_gap.h:113-122`).
- **Why it matters:** HR notifies at 1 Hz, CSC at 1-2 Hz and CPS at 1-4 Hz. A 40 ms interval
  means 25 radio events a second per link instead of 4-10. With 3-4 links that is an
  estimated 3-5 mA. Peripherals may request other parameters, which NimBLE accepts, so the real
  saving depends on the sensors (confidence medium).
- **Fix:**
  - Pass `min_interval_us`/`max_interval_us` per sensor kind in `_connect()`: HR and CSC
    150-250 ms, power 100-150 ms. AXS and other control links stay at the default.
  - Log the final `conn.interval_ms` on the sensor detail screen so it can be checked on real
    sensors.
  - Optionally lower the default TX power from +9 dBm
    (`CONFIG_BT_CTRL_DFT_TX_POWER_LEVEL_P9`) to 0-3 dBm; sensors are under a metre away. This
    saves little (TX peak 193 vs 176 mA, at a low duty cycle).
- **Severity:** medium. **Effort:** S.

Status (2026-12-28): not handled in the power round; moved to the replay round.

Status (2026-12-28, replay agent): `_connect()` asks for 150-250 ms (HR, CSC, speed,
cadence) and 100-150 ms (power); AXS, Quarq control and unknown kinds keep the default. The
emulator now grants the requested maximum: connection events 10.4 /s for power + CSC (65.5 /s
at 30 ms before), 14.4 /s with HR, power and CSC all linked; the replay checks still pass on
BLE sensors. Not done: the interval on the detail screen (UI goldens; `Connection.interval_ms`
holds it), TX power. Real sensors may ask for other parameters: check on hardware.

**M3. No GNSS power mode or output configuration.**

- **Where:** `src/c706/devices/gnss.py` at HEAD (`run()` at line 444) sends nothing to the
  receiver.
- **Why it matters:**
  - The AG3352 family's ALP (adaptive low power) mode is listed at about half the tracking
    power: 15 → 7.5 mA on the PB variant (AG3352Q), 10 → 5.5 mA on PA (LC76G spec V1.1). That
    is 4-7 mA.
  - Dropping constellations is not worth it: GPS+GLONASS only is 14.5 mA against 15 mA.
  - Default NMEA is ~20 sentences a second, mostly GSV. Every byte is parsed in a Python loop
    (`Gnss.process`) and causes UART interrupts. That is about 1 % of one core at 240 MHz and
    about 3 % at an 80 MHz floor.
- **Multi-band:** the AG3352Q tracks L1, E1 and B1 only (the LC76G sheet lists no L5), even
  though the product pages say "L1+L5". So there is no multi-band cost to manage (open
  question O3).
- **Fix:**
  - Offer a "GNSS: normal / power saving" setting that sends the ALP mode command. Take the
    `$PAIR` number from Quectel's LC76G protocol specification and check it against the
    module's `$PAIR001` ack.
  - Default to normal until accuracy has been compared on a ride.
  - Turn off GSV, GSA, VTG and GLL with `$PAIR062,<type>,0` except while the GNSS status
    screen is open (it needs satellites in view).
  - Keep 1 Hz.
- **Severity:** medium. **Effort:** S-M.
- **Confidence:** medium. The module figures are for Quectel LC76G modules built on this
  chip, not for the C706's board.

Status (2026-12-28): power-save option fixed in `src/c706/devices/gnss.py`
(`request_power_mode`, `$PAIR732,0|1`, ack recorded) and `src/c706/power.py` (setting
`gnss_power`, default normal, menu "Power saving (untested)"). Command from the Quectel
LC26G(AB)&LC76G&LC86G GNSS Protocol Specification V1.1, 2.3.53 (ALP: 1 Hz, normal navigation
mode, GPS+GLONASS+Galileo+BDS(+QZSS) or GPS+GLONASS(+QZSS)). That protocol has no L1/L5
selection, so no band setting. Tests `tests/test_power_shutdown.py`; decision
261228-105531-27. Deferred: GSV/GSA rate reduction (shared with the performance review M3).

**M4. The map page rasterises the full map about every 1-2 s while riding; canvas reuse is
built but switched off.**

- **Where:**
  - `src/c706/ui/pages/map.py:67`: `MapView(packs)` uses the default `canvas_margin=0`
    (`src/c706/maps/view.py:31`), so `view.reused` is never true.
  - `map.py:137-146` redraws after a 3 px move or a 5° heading change; the default orientation
    is `heading` (`config.py:64`).
- **Why it matters:** at z15, 3 px is about 10 m, so a rider at 25 km/h triggers a redraw every
  ~1.4 s. GNSS course jitter of a few degrees triggers more. Each redraw is 70-230 ms of CPU at
  240 MHz (estimate, docs/design/maps.md). That is 5-15 % of a core, about 1-3 mA, and it keeps
  the CPU at its maximum frequency once DFS is on.
- **Fix:**
  - Pass `canvas_margin` (the 48 px the design describes).
  - Low-pass the heading or require a 10-15° change at under ~3 m/s, and use the GNSS course
    only above walking speed.
  - Consider north-up as the default: then only a pan blit is needed until the 48 px margin
    runs out.
- **Severity:** medium. **Effort:** S.

**M5. The crash fallback leaves the unit on forever.**

- **Where:** `firmware/boards/MAGENE_C706/modules/c706_boot.py:129-138`. After `MAX_FAILS`
  failures, or after the app exits, the board sits in the REPL.
- **Why it matters:** in that state the panel is still on and the GNSS is probably still
  powered, nobody sends an nRF power-off, and the nRF never powers off on its own from a key
  (survey, "Hardware reset"). A crash mid-ride with the unit in a bag empties the battery.
- **Fix:**
  - If no USB-Serial-JTAG host is connected (or no REPL input arrives) within ~2 minutes, send
    the nRF power-off frame. This needs a frozen copy of `build_frame`.
  - Before that, park the GNSS (H3).
  - Keep the REPL indefinitely while USB is attached.
- **Severity:** medium. **Effort:** S.

Status (2026-12-28): the crash-loop timeout is in c706_boot (robustness round: 10 min, then
`device.power_off_now()`). The power round added the pieces it calls: `c706sys.usb_host()`
(USB-Serial-JTAG start-of-frame monitor) and a GNSS park plus backlight off in
`device.power_off_now()`. c706_boot still imports `c7rt.usb_host()`, which does not exist: it
must import `c706sys` instead, or the unit powers off after 10 min even with USB attached.

**M6. No on-device power logging, so none of this can be checked.**

- **Where:** nothing in `src/c706/` records `battery_mv` over time.
- **Why it matters:** the rowing-computer lesson is "Measure first". A power log every 60 s
  with cumulative counters is what found their 110-195 mA. The figures in this review are
  estimates with wide error bars, and the backlight and GNSS figures are the least certain.
- **Fix:**
  - Append one line a minute to `<root>/c706/log/power.csv`: UTC, `battery_mv`, %,
    backlight level, CPU busy %, flushed px, BLE links and scan state, ANT channels, GNSS fix
    and mode, ride state. Measure CPU busy % from the time in `ui_task` against wall time, or
    by sampling the IDF idle hook if exposed.
  - Do a one-off bench measurement per subsystem (backlight 0/50/100 %, GNSS on and parked,
    BLE scan on and off) with a supply on the battery leads.
  - Reuse the existing `--drain` in the simulator only for the UI, not as a model.
- **Severity:** medium. **Effort:** S.

Status (2026-12-28): fixed in `src/c706/power.py` (setting `power_log`, on; one line a minute
to `<root>/c706/logs/power.csv`: battery mV/%, external power, backlight level and state, CPU
setting, ride, fix, GNSS mode, BLE links/scan, ANT+ channels, frames and flushes per minute,
status F0; rotated at 512 KB) and `tools/power_summary.py` (%/h, mV/h and mA estimates per
power-on and per state); tests `tests/test_power_log.py`; decision 261228-105531-27. CPU busy %
is not logged (frames per minute instead); the bench measurement is still to do.

### Low

**L1. Touch is polled at 30 Hz all the time.**

- **Where:** `src/c706/app.py:37,593-602` (HEAD); measured at 30.3 reads a second on every
  page.
- **Why it matters:** each poll is a 3-step I2C handshake (~0.3-0.4 ms at 400 kHz) and wakes
  the VM. That is cheap (well under 1 mA), but it is also the most frequent periodic job.
- **Fix:** poll at about 10 Hz while there is no contact and at 30 Hz from the first contact
  until 1 s after lift-off. First-touch latency becomes ≤100 ms. Keep polling while the
  backlight is off, because touch wakes it.
- **Severity:** low. **Effort:** S.

*How the loop waits.* This is not a defect, only how the loop behaves. MicroPython's
`select.poll` cannot block on a UART: it has no fd, and `machine.UART` only wakes the main task
when an IRQ is registered (`machine_uart.c:160,195`). So the asyncio loop waits in
`MICROPY_EVENT_POLL_HOOK`'s `ulTaskNotifyTake(pdFALSE, 1)` (`mpconfigport.h:350-357`) and
wakes 100 times a second. That costs ~20-50 µs per wake, about 0.5 % of the CPU. It is
compatible with DFS. It does rule out tickless light sleep, as does the UART traffic.

**L2. Searches for absent ANT+ sensors are reopened forever.**

- **Where:** `src/c706/devices/ant.py:24,62,350,401`. A search timeout (status 5) reopens the
  channel at once, "like the vendor".
- **Why it matters:** the vendor does the same, so this is not a regression. It is still near-
  continuous nRF RX for every absent paired sensor (estimate 3-5 mA, confidence low).
- **Fix:** after N timeouts without a single connection during this power-on, reopen every
  5 minutes, or only when the sensor screen is open or a ride starts. A newly worn HR strap
  then takes up to 5 minutes to appear.
- **Severity:** low-medium. **Effort:** S.

**L3. Graph cells redraw the whole cell at 4 Hz although their history moves at 1 Hz.**

- **Where:** measured on page 4: 188 kpx/s.
- **Why it matters:** the cost is i80 bus time (1.9 %) and C drawing, under 1 mA.
- **Fix:** only if the device's frame times show it is needed. Redraw the graph at 1 Hz and
  repaint only the value's bounding box at 4 Hz over a cached graph strip.
- **Severity:** low. **Effort:** M.

**L4. BLE controller modem sleep is off.**

- **Where:** `build/firmware/sdkconfig`: `# CONFIG_BT_CTRL_MODEM_SLEEP is not set`,
  `CONFIG_RTC_CLK_SRC_INT_RC=y`.
- **Why it matters:** with modem sleep the controller can gate its baseband between connection
  events. The saving with DFS only is probably small (estimate 1-3 mA, low confidence).
  Light sleep is not an option (H2 and L1), so this is not urgent.
- **Fix:** try `CONFIG_BT_CTRL_MODEM_SLEEP=y` with the main XTAL as the low-power clock
  (`CONFIG_BT_CTRL_LPCLK_SEL_MAIN_XTAL`). Measure, and check BLE link stability over a long
  ride.
- **Severity:** low. **Effort:** S to try.

**L5. Wi-Fi has no power policy yet, because the feature is not built.**

- **Where:** decisions 261227-224543-04 and -12 cover map packs over Wi-Fi.
- **Why it matters:** S3 Wi-Fi draws 88 mA in RX and up to 340 mA peak in TX (Table 5-7). One
  region pack download can cost as much as an hour of riding.
- **Fix:** write it into the design before the code:
  - Wi-Fi only on an explicit user action or while on USB power (once `status_f0` is confirmed
    as charger state).
  - Never during a running ride.
  - `esp_wifi_set_ps(WIFI_PS_MIN_MODEM)` while associated, and radio off as soon as the
    transfer ends.
  - Downloads resume, so they can stop and start with the charger.
- The same goes for the phone peripheral role that is planned in `main.register_phone_services`:
  fast advertising for 30 s after power-on or a disconnect, then ≥1 s intervals; and once
  connected, ask the phone for a long interval (and latency) outside of sync.
- **Severity:** low now, high once built. **Effort:** S (design text).

**L6. 16 KB instruction cache.**

- **Where:** `CONFIG_ESP32S3_INSTRUCTION_CACHE_16KB=y`.
- **Why it matters:** the VM and the C drawing code run from flash through a 16 KB icache.
  Moving to 32 KB would cut flash fetches (about 10 mA while accessing, Table 5-9 note 3) and
  speed up the C paths.
- **Fix:** try 32 KB in the IDF cache settings and measure frame time and internal RAM left.
  The 64 KB data cache was chosen for LCD DMA and stays.
- **Severity:** low. **Effort:** S to try.

## Good as is

- **Partial redraws:** dirty rectangles with 4 px rounding. The measured bus and PSRAM duty is
  1.5-2 % at most (table above), so frame-rate policy is not a battery problem.
- **Flush path:**
  - Bounce buffers sit in internal DMA RAM.
  - `lcd.flush` waits on a semaphore rather than spinning (`mod_lcd.c:225-229`).
  - `esp_lcd` takes its PM lock only for each transfer, so the flush path is already compatible
    with DFS.
- **Recorder:** messages are buffered in RAM, with one fsync every 10 s and at each event
  (`recorder.py:343,452`). That is about 2 small sector writes per 10 s, negligible against
  everything else, and it bounds the data lost to a power cut.
- **GNSS:** stays at 1 Hz (not raised to 10 Hz). Day theme is the default (light background,
  readable without the backlight if the panel is transflective).
- **Map:** redraws at most once a second and only when the view changed (M4 is about the
  thresholds and canvas reuse, not the rule).
- **BLE:** the reconnect scan is passive and slow (10 %), not the 50 % search duty. The search
  scan stops when the search screen is left (`sensors_menu.py:184-186`). The radio stays off
  until the sensor manager starts it.
- **Off state:** off means the nRF cuts the ESP32's power, which is better than any ESP32 sleep
  mode. Deep sleep is only needed as a fallback (H3).
- **asyncio loop:** it does not busy-poll. Periodic tasks run at 1-20 Hz and pace by deadline
  (`stats_task`).
- **ANT+:** the 8 s ANT hold-off avoids the "silent ANT until hardware reset" state, which would
  otherwise cost a reboot and a re-search.

## Open questions for the owner

- **O1.** What is the battery capacity? Please open the unit and read the cell label, or
  measure it with a full discharge at a known load. Nothing we have says. Runtime estimates
  scale with it, from 9 to 15 h as committed.
- **O2.** Is the C706 panel transflective, like the CC700 Pro's? The light theme with the
  backlight at 0, in daylight, would answer it. It decides whether a 15 s backlight timeout is
  acceptable on a ride. If it is not transflective, the backlight must stay on, and the main
  levers become level, auto-brightness and night dimming, with a saving of 15-30 mA instead of
  35-40.
- **O3.** Where is the ambient light sensor (nRF stream, ESP ADC, panel IC)? Which GNSS part is
  on our unit (`$PAIR021` banner), and does it really have no L5, given the marketing says
  L1+L5?
- **O4.** Does the nRF cut the GNSS supply at power-off, and does it keep the ESP32 powered
  while charging after a power-off command? A one-off current measurement with the unit off
  answers both (H3).
- **O5.** Which defaults do you want:
  - Backlight timeout: 15 s by day? Always on at night?
  - Idle auto power-off: 15 minutes?
  - GNSS power saving: off by default?
  - Back-off for absent sensors: fast for the first 5 minutes, then slow?
- **O6.** Is a power log on the eMMC (M6) fine to ship on by default (one line a minute, under
  1 MB a month)?

Sources: ESP32-S3 Series Datasheet v2.2, Tables 5-7 to 5-10
(documentation.espressif.com/esp32-s3_datasheet_en.pdf). Quectel LC76G Series GNSS
Specification V1.1 (quectel.com). 4D Systems 4DLCD-35-320-480 and Orient AFK320480A0
datasheets for the backlight range. Nordic nRF52832 radio figures (assumed part). The battery
life figures are linked under "Runtime implied".
