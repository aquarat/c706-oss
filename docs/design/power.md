# Power

How the firmware saves battery and how it powers off. Code: `src/c706/power.py` (policy, the
power-off sequence, menus), `src/c706/devices/gnss.py` (park, power mode), `src/c706/devices/nrf.py`
(power-off frame), `src/c706/hal/device.py` (`cpu_pm`, `usb_host`, `power_off_now`, `park_gnss`),
`firmware/cmodules/c706sys/` (ESP-IDF calls), `tools/power_summary.py` (log summary). Decisions
261228-105528-27 (backlight), -105529-27 (CPU), -105530-27 (power-off, auto-off, battery),
-105531-27 (GNSS ALP, power log), 261228-212656-42 (power source model, low-voltage protection).
Source of the findings: `docs/reviews/261228-battery-review.md` and, for F0 and charging,
`docs/research/c706-companion-spec.md` §6.

Nothing here has run on a C706. Every current figure is the review's estimate.

## Structure

`App.__init__` creates `app.power = PowerPolicy(app)`. The app calls it in four places:

| Call | From | Does |
|---|---|---|
| `power.apply(force=True)` | `App.apply_backlight()` | writes the level for the current state |
| `power.note_input(ev)` | `App.handle()` | restarts the dim and auto-off timers, undims |
| `power.tick(now)` | `App.frame()` | wake on new banners/popups/ride events every frame; the rest once a second |
| `power.shutdown(app, sleep)` | `App.power_off()` | the ordered power-off sequence |

The timers, auto power-off and battery actions run on `hal.board` "c706" and "sim"; on other
HALs (unit tests) only the level computation runs unless `app.power.enabled` is set. CPU scaling
runs on "c706" only.

## Backlight (review H1)

- **Boot:** `hal.start()` no longer overwrites a level the app set while the panel was not ready
  (device and simulator HAL). The policy also re-applies the level when `display.ready` changes.
- **Levels** (settings, percent): `backlight` (day, 60), `backlight_night` (30, used between
  sunset and sunrise when `auto_night` is on, never above the day level), `backlight_dim` (15,
  never above the active level). 0..1023 on the LEDC = percent × 1023 / 100. The day and the
  night level have a floor of 5 % (`config.BACKLIGHT_MIN`): the menu's lowest step, a stored
  lower value loads as 5, and the policy applies it to whatever is set. At 0 the unit was
  dark with no key to light it, for the day level (finding 24d) and from sunset to sunrise
  for the night level (independent review 261230 sens-5; that review left the night floor
  to the owner, and it was added as the smaller harm: to allow 0 again, lower the range of
  `backlight_night` in `config.SETTINGS_RANGES` and the check in `PowerPolicy.target()`).
  The dimmed level may be 0: any key undims.
- **Timeout:** `backlight_timeout` (15 s; 0 = always on) without input or alert → dim. Any key,
  touch or remote event undims and still acts (the dimmed screen is readable). New banners and
  popups, ride start / pause / resume / stop / lap and `app.power.wake(reason)` (for turn cues)
  undim too. No dimming while a popup is open. The rider's B-hold "off" stays off until a key or
  touch.
- **Night:** `telemetry.sun` at the last GNSS position seen this power-on and the profile's time
  zone; no position → day. No light sensor is known (review O3).
- **PWM at 80 MHz:** LEDC 20 kHz 10-bit on `LEDC_AUTO_CLK`, which picks the APB clock; APB stays
  80 MHz at every CPU frequency the policy allows (below).

## CPU (review H2)

`c706sys.pm_configure(max_mhz=240, min_mhz=80, light_sleep=False)` through `hal.cpu_pm(240, 80)`,
applied in the policy's first one-second tick (setting `cpu_power_save`, default on; off = 240/240).
No main.py change is needed. Why this is safe, from the ESP-IDF 5.4.2 sources in the build image:

- `esp_pm/pm_impl.c`: per-core "rtos" CPU_FREQ_MAX locks are released by the idle hook and taken
  on the next interrupt: running code gets 240 MHz, idle time 80 MHz. The APB_FREQ_MAX mode is
  80 MHz on the S3, so the BLE controller's lock (held while modem sleep is off) does not keep
  the CPU at 240.
- APB is 80 MHz for CPU 80/160/240 MHz; only XTAL-derived frequencies (40 and below) lower it.
  `pm_configure` refuses anything but 80/160/240.
- UART: MicroPython's `machine.UART` uses `UART_SCLK_XTAL` on the S3 (`machine_uart.c`), so baud
  rates do not depend on APB at all; the IDF driver also takes an APB lock while transmitting.
  No board-config change was needed.
- i80 LCD: `LCD_CLK_SRC_DEFAULT` = `PLL_F160M`, a `NO_LIGHT_SLEEP` lock per transfer.
- I2C (touch) and SDMMC (eMMC) take APB locks during transfers; APB is constant anyway.

c706sys also has `pm_get()`, `reset_reason()` with `RESET_NAMES` (same names as
`crashlog.IDF_REASONS`; `crashlog.reset_cause()` already uses it) and `usb_host()`.

Frame work at the new clock (verified on hardware 2026-12-30, `tools/dfs_check.py bench`;
review 261229-soc-usage-review "Status"): at 240/80 the Python loop, fill, blend, blit and
polyline run within 0.3 % of 240/240, and the 80/80 loop is 3.0 x slower, so the setting
takes effect. `lcd.flush` is 9 % slower at 240/80 (full screen 16.7 -> 18.3 ms), probably
because the CPU drops to 80 MHz between bands.

Not verified: the current saved, BLE stability, switch overhead.

## GNSS (review M3)

- `Gnss.park()`: `$PAIR650,0` (backup/RTC mode with no timer). No ack on success. The nRF GPS
  power-on at boot wakes it, as before.
- Setting `gnss_power`: `normal` (default) / `save`. `request_power_mode()` makes `run()` send
  `$PAIR732,0|1` (adaptive low power) after the baud lock; `.power_mode` is the acknowledged mode,
  `.power_mode_result` the last result. Requirements and source: decision 261228-105531-27
  (Quectel LC76G protocol spec V1.1, 2.3.53). Untested on the AG3352Q.
- No band setting: the protocol has no L1/L5 selection, and whether this receiver tracks L5 is
  open (review O3).
- NMEA trim (decision 261231-155600-198): GLL, VTG, ZDA off, GSV off unless a sky view or the
  IN VIEW field is on screen; 779 to 462 bytes/s from the receiver (verified on hardware
  2026-12-31). GSA stays (the fix dimension, DOPs and used flags). The current saved is not
  measured: the C706 has no current sensing (below).
- Constellations: GPS + Galileo + BeiDou by default (decision 261231-155600-200). Its current
  against every system is not measurable on the C706; Quectel's figures are in gnss-page.md
  ("Which systems"). No saving is claimed.

## Power source (decision 261228-212656-42)

What changed on 2026-12-28 and why: the policy used to treat `hal.usb_host()` or **any non-zero
nRF F0 byte** as external power, and that suppressed the critical shutdown, the battery banners
and the idle power-off, and set the log's `ext` column. The companion specification (§6, offline
analysis of N74 1.156 and N73 1.967, 2026-12-28; unverified on this unit) found that the stock ESP
reads raw F0 **0 as "Chargeing" (charging or full)** and **any other value as "No Charge"**, that
raw 1 also occurs while plugged in, and that the nRF sends F0 only on charge-state events, the
power-on exchange and control 08. The old rule came from c606-oss ("0 on battery") and was the
wrong way round for the C706: on battery, raw 1 could stop the critical shutdown. The old belief
is kept only as history here; no code path uses it.

The policy now keeps four observations apart, none of which alone proves a cable:

| Predicate | Inputs | Values |
|---|---|---|
| `f0(now)` | `NrfLink.status_f0`, `status_f0_ms`, `battery_ms`, `alive`, `phase` | `(raw, age_ms, fresh)`. Fresh: there is a receive time, the link is up (`alive`, phase not "unknown" or "loader") and has sent a frame within `LINK_SILENT_MS` (15 s). No age limit while the link keeps reporting, because stock sends F0 only on events. Without `status_f0_ms` (an older nrf.py) F0 is never fresh. |
| `usb_host()` | `hal.usb_host()` (c706sys: a host sends frames) | True / False / None (no such call) |
| `charge_state(now)` | `f0()` | "charging" (fresh raw 0: charging or full), "no_charge" (fresh non-zero), "unknown" (missing or stale) |
| `supply(now)` | all of the above, `battery_mv`, `mv_trend()` | "usb" (USB host present), "charger" (fresh raw 0 and a fresh voltage that rises by ≥ 8 mV over the trend window, or is ≥ 4250 mV and not falling by 3 mV or more), None = not confirmed (may still be plugged in) |

`mv_trend()` is the mean of the newest three minus the oldest three voltage points (one every 5 s,
2 min window); None with under 30 s of history. A charger without data lines (raw 0, no USB host)
is confirmed only by the voltage. Raw 0 with a steady voltage under 4250 mV, raw 1, stale or
missing F0: not confirmed. `external_power()` is kept as a name for `supply() is not None`.

## Battery and auto power-off (review H4)

- Warnings: one "Battery low / N % left" banner at 20, 10 and 5 % (setting `alert_battery`),
  each once until the gauge rises 5 points; one banner when several thresholds are passed at once.
  Quiet only while a supply is confirmed. Stock suppresses its warnings on raw 0 alone; here a
  stale or wrong raw 0 (for example the 0 that stock may send just after unplugging) must not hide
  a warning, so raw 0 alone does not.
- Critical (does not depend on F0 or the USB host):
  - each distinct battery report counts once (its receive time comes from the telemetry age);
    a voltage outside 2500..4600 mV is ignored and the gauge percent is used instead;
  - a report is low when the nRF's gauge is ≤ `CRIT_PCT` 5 % (stock powers off at 1-5 %) or the
    filtered voltage is ≤ `CRIT_MV` 3100 mV (an independent floor: the stock gauge table puts 0 %
    at 3000 mV, 25 % at 3547, 100 % at 4320, a 4.35 V cell; companion spec section 6, review
    261228-hwsw-review-2 HS5); a report with the gauge ≥ `CRIT_RELEASE_PCT` 8 % and the voltage
    ≥ `CRIT_RELEASE_MV` 3200 mV ends the run; reports in between neither count nor end it;
  - it completes after `CRIT_HOLD_MS` 30 s with ≥ `CRIT_SAMPLES` 10 low reports and at least
    three in four low, both counted over the run's newest `CRIT_WINDOW` 40 reports, and the
    newest report low and fresh. A run with no low report left among those 40 is over, and
    its reports do not weigh on the next run. Missing or stale telemetry pauses the run
    (neither completes nor ends it) and is never read as a supply. Before (external review
    261230 finding 04c) the counts covered the whole run and never aged: one low report and
    two minutes of in-between reports held the shutdown up for 359 more low reports, even at
    3000 mV. This refines the "three in four of its reports" of decision 261228-212656-42;
  - the power-off deadline is set before the ride is saved and the banner shown, so a
    banner or sound that raises cannot leave the unit on (finding 04g); a banner raised
    while the shutdown is under way is shown at once, not queued behind one that outlasts
    the 5 s (`App._queue`, finding 04b);
  - then: the ride is saved through `App.finish_ride(True)` (a UI failure there still leaves the
    ride stopped), banner "Battery empty / Ride saved. Powering off.", `App.power_off()` 5 s later.
    The first sentence is `App.save_line()`, the recorder's save result: "Ride saved with gaps.",
    "Ride kept, not finished." or "Ride not saved." when that is what is on storage (external
    review 04a, decision 261230-121500-120);
  - only a confirmed supply with a fresh voltage above `CRIT_FLOOR_MV` 3050 mV and a known trend
    that is not falling (by `TREND_DOWN_MV` 3 mV over 2 min: the nRF's filter moves the reported
    voltage at most about 5 mV down in that window) defers it (`crit` = "deferred"). A falling
    voltage (charger connected but not charging, e.g. raw 1 while plugged) or ≤ 3050 mV powers
    off anyway.
- Auto power-off: ride stopped, no input and no movement (speed ≥ 1 km/h counts as movement) for
  `auto_off_min` minutes (15; 0 = never), no confirmed supply → a 30 s "Powering off" popup (any
  key or "Keep on" cancels; "Power off" or the timeout powers off). Movement, a setting change or
  a confirmed supply closes it. A popup that has been open for the whole idle time (a
  confirmation nobody answered) is closed unanswered and the warning shows in its place; it
  used to keep the unit on (external review 261230 finding 29a). Raw F0 1 on battery does not hold it off any more. Requests to
  the Wi-Fi hotspot's web app count as input for this timer (`keep_awake()`, which leaves the
  backlight alone; [wifi-admin.md](wifi-admin.md)).
- Charging icon: the policy puts telemetry `charging` = True once a second while
  `charge_state()` is "charging", None otherwise (stock shows its icon only for raw 0). The status
  bar draws the icon only for True; unknown draws nothing. The status page's "charging" text reads
  the same channel (raw 0 also means full).

## Power-off sequence (review H3)

`shutdown(app, sleep)` runs, each step bounded and allowed to fail:

0. audio (only with `hal.audio`): the sound queue emptied, amplifier off, codec standby, I2S
   released (`c706.sound.Sound.close`), so the speaker does not pop as the rails fall
1. GNSS `$PAIR650,0`, 100 ms
2. ANT+: `AntManager.close_all()` (deliberate closes, so the manager does not reopen a channel
   after its backoff), then 30 ms per closed channel (at most 300 ms), then the manager's
   queue is pumped every 100 ms until every close is out (at most 4 s: the closes are 500 ms
   apart and `close_all()` itself sends only the first; hwsw review 2 HS9, external review
   261230 finding 30b); with an older manager
   without it, a close frame for every sensor searching or connected, 30 ms apart (none during
   the nRF hold-off)
3. backlight 0, DISPOFF (on an LCD bus that stopped after a transfer timeout `lcd.display()`
   raises `OSError`, as `lcd.flush()` does, and the sequence goes on: it used to wait for the
   stuck queue before storage was unmounted; external review 261230 finding 11b, by reading,
   untested on the C706)
4. BLE radio off
5. `hal.power_off_ready()`: waits for a ride repair step or a route import step still
   writing in its thread (`hal.storage_idle()`, at most 5 s; external review 11a,
   independent review 261230 sens-6), then crash-log clean flag,
   `os.sync()`, unmount
6. nRF power-off `E2 02 00 .. 00`, again after 500 ms

Waits only happen on the device (`compat.sleep_ms`); about 1 s in all (up to 5 s more while a
ride repair is writing). The crash-loop path in
c706_boot uses `device.power_off_now()`, which parks the GNSS and turns the backlight off first.

## Charger start (nRF state 3): a ride is allowed, its file synced every 2 s (external review 30a; HS2, F4)

**Owner, 2026-12-30 (decision 261230-135200-144):** charging while riding stays possible
("a cyclist doing a long ride might want to charge the device while cycling"). A ride is never
refused, stopped or discouraged because the unit was started by a charger or runs on one. The
*charge mode* that this section used to design (a charge screen on reason 4, no sensors, no
recorder and no ride until a hold of A) **is not built, by that decision**. What is kept is
the protection of the ride file.

What is known comes from the companion specification's offline analysis of the stock nRF
firmware (§5, §6; N74 1.156). **None of it is verified on this unit.**

- External power on a switched-off unit takes the nRF from state 1 to 3. It powers the ESP with
  a reduced sequence: no GNSS rail, no full sensors. The power-on exchange answers reason 4
  (`nrf.REASON_CHARGE`); a start with key A answers 6. (c706.md notes that reason 4 was seen
  at a manual start on another C706, so the reason alone may not prove a charger start.)
- In state 3 the nRF shuts its outputs down at once when the cable is pulled, or when the
  charge state changes to "no charge" with the cable in: the ESP loses power with no warning
  and no shutdown sequence.
- A long press of A in state 3 makes the nRF go to state 5 by itself, with the full start
  sequence: it pulses the panel reset and switches the GNSS on, under the running app.
- After "Power off" with the cable in, the nRF is expected to start the ESP again in state 3.

The firmware treats reason 4 like 6: the whole ride UI runs and a ride can be started. The
case the owner named is a power bank on a long ride; when the unit was switched on by plugging
it in, unplugging it later may end the ride with a power cut.

**What the firmware does.**

1. One predicate, `App.charge_started()`: the last power-on reason is 4. Nothing but the
   recorder's sync interval reads it.
2. While a ride is on in that state the ride file is synced every `CHARGE_SYNC_S` 2 s instead
   of 10 (`App._ride_sync_interval`, checked at the start of a ride and at every pause, resume
   and lap; an event-log line at the start), so a pulled cable costs at most 2 s. Tested with
   a copy of the storage taken mid-ride (`tests/test_record_save_result.py`). The cost when
   reason 4 turns out to be a normal start on some unit: an fsync and a checkpoint every 2 s.
3. After such a cut the start-up repair finishes the file ("Ride recovered"). The ride the
   rider records next is offered for a merge with it: "This ride is in 2 parts" at its end,
   and "Merge with previous ride" in Menu > Rides (decision 261230-135000-142, telemetry.md
   "Merging rides").

**Withdrawn (not built, owner's decision):** the charge screen on reason 4, not starting the
GNSS prober, ANT+, the sensors and the recorder there, refusing a ride, leaving that mode with
the long A, and ending a power-off with the cable in on a charge screen.

**Nothing else treats a charger as "not riding"** (checked in the code, 2026-12-30):

- Idle power-off (`PowerPolicy._auto_off`): only with the ride stopped; running, paused and
  auto-paused rides are never switched off for idleness. A confirmed supply only holds it
  back further.
- Backlight (`target()`, the dim rule) and the sound cues: no supply or cable condition. The
  low-battery banner and its cue are silenced while a supply is confirmed.
- Sensors, ANT+, BLE, the GNSS, the recorder, auto-pause and the alerts: no such condition.
- USB: there is no mass-storage mode (`MICROPY_HW_ENABLE_USBDEV` 0) and the eMMC is unmounted
  only at power-off. A USB host counts as a confirmed supply ("Power source" above) and
  changes nothing else. Menu > USB maintenance, Menu > Self-test and the console's
  `C706:REPL` / `C706:DIAG` refuse while a ride is on.

**Left as designed, and they touch this case** (reported to the owner, decision
261230-135200-144; not changed here):

- The critical-battery shutdown (decision 261228-212656-42) saves the ride and powers off when
  the battery reads low for 30 s unless a supply is confirmed with a voltage that is not
  falling. A power bank is confirmed by a voltage that rises 8 mV (about 40 s at the rate the
  nRF's filter allows) or stands at 4,250 mV; one plugged in at or below 5 % can come too
  late. A computer is confirmed at once. **Confirmed by the owner, 2026-12-30** (decision
  261230-182400-164): "If it's below 5% and charging it should turn off because the charger
  might not be fast enough to charge the device." This is wanted, not a defect to fix
  (independent review 261230, sens-7, closed by that decision).
- Ctrl-C on the USB console interrupts the app for the REPL also during a ride (`c706_boot`:
  "app interrupted; REPL"); the ride's `.part` is recovered at the next start.
- In state 3 the stock nRF leaves the GNSS rail and the full sensor set off (above). A ride
  started there may have no GNSS and no barometer; the firmware neither raises them nor says
  so, and a hold of A (which takes the nRF to state 5) opens "Power off?" when no ride is on.

**Needs the unit**, in this order (to learn what a ride started in state 3 lacks and loses,
not to gate it):

1. Plug the switched-off unit into a charger: does our firmware start, and with which reason
   (event log, self-test `nrf`)? The same with a power bank without data lines and with a
   laptop. Which reason does a start with key A give on this unit?
2. Started that way, start a ride and pull the cable: does the supply go at once? At the next
   start: the reset cause in the crash log, the recovered ride and how many seconds it lacks.
3. Does any frame (F0, a key event) arrive before the cut, and how long before? That would
   allow a flush.
4. Long A in that state: the panel (inverted, blank?), the reason that follows a new exchange,
   the GNSS rail.
5. "Power off" with the cable in: does the unit come back in state 3?
6. Twenty pulls during writes, then a file-system check of the eMMC on a computer.
7. A power bank plugged in during a ride that was started on the battery (state 5): does
   pulling it leave the unit running? This is the owner's case and is expected to be safe;
   it has not been seen.

## Power log (review M6)

Setting `power_log` (on): every 60 s one line to `<root>/c706/logs/power.csv`, header
`utc,up_s,mv,pct,ext,bl,bl_state,cpu,ride,fix,gnss_mode,ble_links,ble_scan,ant_open,frames,flushes,f0,f0_age_s,usb,charge,supply,mv_trend,low`;
rotated to `power.1.csv` at 512 KB (about 3.5 days of riding). `ext` is 1 only for a confirmed
supply; `f0` raw byte, `f0_age_s` seconds since it arrived, `usb` 1/0/empty, `charge`
charging/no_charge/unknown, `supply` usb/charger/empty, `mv_trend` mV over 2 min, `low` the
low run (`run:N`, `low:N`, `deferred:N`, empty when none). Logs from before 2026-12-28 have no
`supply` column and their `ext=1` used the old rule (any non-zero F0), so they may mark battery
time as external; the summary prints "old ext rule" for them.

    tools/power_summary.py power.1.csv power.csv --capacity 1500

prints per power-on: hours on battery, % and mV at both ends, %/h, mV/h, mA at the given
capacities (1200/1500/2000 mAh when not given), mean backlight; and %/h per backlight state, ride
state, GNSS mode and CPU setting. Lines with `ext=1`, `usb=1` or `charge=charging` are left out.
The gauge moves in 1 % steps, so a figure needs an hour or more.

## Menus

Display: Backlight timeout, Dimmed level, Night level, Night level after sunset. Main menu →
Power: battery reading, Auto power off, GNSS power, CPU power saving, Power log.

## Tests

`.venv/bin/python -m pytest tests/test_power_*.py -q` (2026-12-28: 57 tests, about 1 s), plus
`tests/mpy/test_power_flow.py` under the MicroPython unix port (the gate; it also checks that raw
F0 0, 1 and missing do not block the critical shutdown, and USB-host deferral until the voltage
falls).

- `test_power_source.py`: F0 raw / age / freshness and charge state (0, 1, other, event-driven
  value kept while the link reports), stale F0 (link silent, restart or loader phase, no receive
  time), USB host separate from F0, a charger without a USB host confirmed only by a rising or
  full and steady voltage; low voltage powering off with raw F0 0, 1, missing and stale; stale raw
  0 not confirming a charger; charger connected but not charging (raw 0 or 1 with a falling
  voltage) and USB host with raw 1 (steady defers, falling wins, floor); hysteresis, the
  three-in-four rule and the sample count; one held report counts once; missing voltage pauses
  the run; gauge fallback; ride saved before the power-off; idle power-off not blocked by raw 1
  on battery and held by a confirmed charger; banners quiet only on a confirmed supply (not on raw
  0 alone); charging icon only for
  fresh raw 0; log columns.
- `test_power_policy.py`: boot level, dim and wake by key and touch, no-timeout, dim never
  brighter, banners and ride events wake, rider "off" kept, night level from sunset, auto-off
  warning / cancel / power-off and its conditions (recording, moving, USB host, raw F0 1 no longer
  holding it, setting), battery banners and re-arming, critical shutdown with the ride saved,
  short sags ignored, CPU calls only on "c706", GNSS mode requests, menus, settings clamps.
- `test_power_shutdown.py`: sequence order and total wait, missing parts, vendor power-off
  frame, `power_off_now` / `park_gnss`, `$PAIR650,0*25`, `$PAIR732` ack / rejection, run() sending
  the mode after the baud lock.
- `test_power_sim.py`: the real app in the simulator: boot level 40 % (not 716), dim, wake by a
  key; battery at 3.2 % draining 1 %/min while recording: "Battery low", "Battery empty", ride
  saved as .fit, GNSS parked, ESP switched off by the nRF emulator.
- `test_power_log.py`: log lines and rotation, the summary tool (new columns, a charger run left
  out of the rates, old logs flagged), c706sys wiring (firmware only, reset names equal the crash
  log's), DeviceHAL members without c706sys.

## Not done / not verified

- No measurement: every mA figure is the review's estimate. Bench steps: backlight 0/15/50/100 %,
  GNSS on / ALP / parked, BLE scan on / off, CPU 240 vs 80-240, with a supply on the battery leads.
- CPU scaling: the estimated saving is about 8 mA (7-10), +11 % runtime on a typical ride
  (docs/reviews/261229-soc-usage-review.md, Question 2). Its measurement plan uses
  `tools/dfs_check.py`: `bench -p PORT` times the same work at 240/240, 240/80 and 80/80, and
  `ab power.csv` compares log blocks with "CPU power saving" on and off.
- `CRIT_PCT` 5 %, `CRIT_MV` 3100 mV, the 3200 / 3050 mV release and floor, `FULL_MV` 4250 mV,
  the +8 / -3 mV per 2 min trend and the 15 % dim level are derived from the stock gauge table
  and filter limits (companion spec section 6), not measured (review O1, O2). They need the pack's
  curve under load and while charging, measured on this unit.
- F0 semantics are from the companion spec's offline analysis, not from this unit's wire. Not
  known: how often F0 arrives in practice, whether raw 1 appears while plugged in on this unit,
  whether the 85 % control-08 limit is active, and how the voltage report behaves while charging
  (the stock gauge does not decrease in charge state 0).
- Whether the nRF cuts the GNSS supply at power-off, and whether the ESP32 stays powered while
  charging after the power-off command (O4). Spec §11: in nRF state 3 a cable alone does not keep
  the ESP running; a change to "no charge" can run the nRF's shutdown.
- `usb_host()` with a charger that has no data lines reads False (handled: the charger case
  above); a host that stops sending frames (laptop asleep) also reads False.
- No charging current measurement exists; "rising voltage" stands in for it.
- BLE scan back-off and connection intervals (M1, M2) are in the replay round's area.
- Touch polling rate (L1), BLE modem sleep (L4): not changed. The instruction cache (L6):
  32 KB was tried on the device and not adopted (decision 261230-025824-108: map jobs 25-30 %
  shorter, but 16 KB less internal RAM, too little with the hotspot on after map use).
- The map is rendered only while the map page shows (decision 261229-204911-100): no background
  re-render of its canvas on other pages (it would be a 0.3-0.6 s burst at 240 MHz each time,
  and the touch panel is not polled during it).
