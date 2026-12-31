# C706 bring-up: the first day

The owner's procedure for the day the Magene C706 arrives: back up the vendor firmware, flash
ours, run the self-test, take the captures the open questions need, send the results back, and
how to go back to the vendor firmware. Every tool here has run only against the simulator and
fake flash files (tests in `tests/test_diag_*.py`); nothing has touched a C706 yet.

Design and formats: [docs/design/diag.md](../design/diag.md). Hardware facts being checked:
[c706.md](c706.md) (its "How to verify" column names the step for each row).

## What you need

- The C706, charged, and its USB-C cable to the computer.
- This repository with `.venv` set up: `python3 -m venv .venv && .venv/bin/pip install esptool pytest pillow`
  (esptool brings pyserial). `tools/bringup.sh` runs `tools/bringup.py` with that venv.
- The firmware image `firmware/out/c706-micropython.bin` (`tools/build.sh`).
- For the sensor parts: an ANT+ / BLE heart-rate strap, the bike with the SRAM AXS groupset and
  the Quarq, the AXS app on the phone, and nRF Connect on the iPhone.
- A window or outdoors for the GNSS fix (5-10 minutes with the laptop nearby).

The serial port is the C706's own USB (USB-Serial-JTAG): `/dev/ttyACM0` on Linux,
`/dev/cu.usbmodem*` on macOS. Below it is written as `PORT`.

## Before it arrives: rehearse in the simulator

```
tools/bringup.sh selftest --sim             # the whole self-test against the emulators
tools/bringup.sh capture ant --sim --seconds 60   # AXS + Quarq capture against the emulated bike
tools/bringup.sh summary backups/bringup-out/<stamp>/report.json
```

The simulator answers every question with "yes" and plays the touches and key presses, so this
shows the flow and the output, not anything about the hardware.

## Day one

### 0. Keep the vendor data

Before anything else, with the vendor firmware still running, sync your rides to the Onelap
app (or check they are on Strava) and note the vendor firmware version shown in its settings.
Do **not** look for a USB disk mode to copy the eMMC: the companion spec (section 11) found the
vendor's mass-storage export only in factory handling, the same menus that can start an nRF
update, and the stock app writes to the card itself. Our firmware never formats the eMMC and
writes only under `/c706/` (review 261228-first-flash-review-2 F5).

### 1. Back up the whole flash

```
tools/bringup.sh backup -p PORT
```

Reads all 32 MB twice through esptool (the ROM loader works over USB while the vendor firmware
runs; c606-oss did the same), compares the SHA-256 of the two reads, and reads a third time if
they differ. It refuses to go on unless two reads agree. The verified image is split into the
bootloader, the partition table and every partition, with `manifest.json` (offsets, sizes,
SHA-256s, which slot otadata selects, the vendor app's version strings), under
`backups/vendor-<stamp>/` (gitignored). Expect several minutes per read (not measured).

```
tools/bringup.sh verify-backup              # re-checks every file against the manifest
```

Copy `backups/vendor-<stamp>/` somewhere off this computer as well. It contains the vendor
firmware: keep it private and out of the repository.

### 2. Flash

```
tools/bringup.sh flash -p PORT
```

Refuses unless a verified backup exists and the device's bootloader and partition table match
it. Then it runs `tools/flash.py flash`, which writes the image into the OTA slot the vendor
firmware is **not** running from (`ota_1` on the owner's C706, where the vendor N73 1.967 runs
from `ota_0` and `ota_1` was erased), adds one `otadata` entry that selects it, reads `otadata`
back, and resets (decision 261228-181031-05). The vendor application is not touched. It also
keeps its own backup of the slot it wrote and of `otadata` in `backups/vendor-<stamp>/flashpy/`.

Going back to the vendor firmware is then a single `otadata` write (see "Going back" below);
the stock bootloader boots `ota_0` again.

Watch the console if you like (`.venv/bin/python -m serial.tools.miniterm PORT 115200`): the
first lines are `c706: starting app in 1000 ms; Ctrl-C for the REPL`. If the app fails three
times the device stays in the REPL; that is fine for the next step.

### 3. Power-cycle properly

The IMU / barometer stream only starts when the nRF sees its own power-on gesture. Power the
C706 off (hold key A, confirm "Off"; or if the app is not running, use a forced restart:
the Magene manual says hold both bottom keys for about 20 s until it beeps; the stock nRF's
own chord is B+C held about 3 s, then a long A (companion spec section 5, unverified on
this unit). Holding all keys does nothing on N74 1.156) and power it on again by holding
key A **with the USB cable unplugged**, then plug the cable in once the app runs.

Why unplugged: switched on with the cable in, the stock nRF may start in its charger state
(state 3, power-on reason 4) instead of the full run (state 5, reason 6). In state 3 the GNSS
rail and the full sensor set stay off, and pulling the cable makes the nRF cut the outputs at
once, mid-write, without a shutdown (companion spec sections 5 and 6; reviews
261228-hwsw-review-2 HS2, first-flash-review-2 F4). The console shows `nrf: power-on reason
4` or `6`; with 4, unplug, power off and start again as above. The app runs as usual in
state 3 and a ride can be recorded there (owner, decision 261230-135200-144: no charge mode);
it only syncs the ride file every 2 s instead of 10 (power.md, "Charger start").

### 4. Self-test

```
tools/bringup.sh selftest -p PORT
```

The tool interrupts the app, reboots into a clean REPL (`c706_boot.request_repl()`), runs
`c706.diag.run()` and streams its progress. Questions appear on the C706's screen and in the
terminal: **key A = yes, key B = no**, or type `y` / `n` and Enter in the terminal. About 5 to
8 minutes. The steps, each with its own time limit:

| step | what it does | what you do |
|---|---|---|
| system | versions, CPU clock, flash size, PSRAM, partitions, flash and PSRAM speed, reset cause | - |
| storage | eMMC mount, size, free space, vendor folders, write / read / 8 KB random read speed (8 MB test file, deleted) | - |
| nrf | handshake, frame and CRC counts, version query, battery, RTC against the computer's clock, status byte, IMU / baro stream | - |
| panel | panel reset through the nRF, LCD init, touch init | - |
| lcd | colour bars, four ramps, 1 px grid with a red frame (flushed in odd strips), every font | answer each question |
| backlight | five brightness levels | answer |
| touch | five circles | touch each circle |
| keys | five boxes A..E | click every key once, then hold one for 2 s |
| gnss | baud rate, first sentence, sentence types, time to fix, satellites | (a fix needs sky) |
| ant | waits out the 8 s rule, scans 20 s, opens up to three sensors for 10 s | wake a sensor (wear the strap, spin a crank) |
| ble | 8 s scan: names, signal, services | - |
| audio | looks for the ES8311 at 0x18 on the touch bus, reads its id, then plays a 1 kHz tone for 0.3 s at -30 dB on the pins from the vendor image (listen for it; `docs/research/c706-audio.md`) | - |
| charging | records raw F0, its age, `usb_host()`, battery mV and percent, each on its own (F0 meaning: companion spec §6, unverified on this unit) | answer whether a cable is in |
| crashlog | what the crash log holds | - |

At the end the screen shows each step's result. The report is saved on the device
(`/sd/c706/diag/selftest-<stamp>.json`), pulled to `backups/bringup-out/<stamp>/`, and the
tool prints the summary against c706.md: each claim **confirmed**, **contradicted**, **found**
(an open question answered) or **not tested**.

If the self-test stops (the device hangs inside a step and nothing more is printed for a few
minutes): reset the ESP only, over USB (`.venv/bin/python -m esptool --chip esp32s3 -p PORT
chip_id` resets it afterwards), or use the forced restart above, and run the same command
again. The step that hung is
skipped and reported as "hung in the previous run"; `--retry-hung` runs it anyway. Run single
steps with `--steps nrf,keys`, leave some out with `--skip gnss`.

### 5. GNSS fix outdoors

At a window or outside, with the laptop:

```
tools/bringup.sh selftest -p PORT --steps gnss --gnss-fix-s 600
tools/bringup.sh capture gnss -p PORT --seconds 900
```

The report rounds the position to about 1 km; the raw NMEA capture holds the exact position,
so take it somewhere you do not mind sharing.

### 6. Captures, in this order

Each capture writes `/sd/c706/diag/cap/<kind>-<stamp>.txt` on the device (size-capped: nRF and
GNSS 4 MB, ANT+ 2 MB, BLE 1 MB) and the tool pulls it afterwards. The file is written on the
device, so you may unplug the USB cable during a capture; plug it back in and run
`tools/bringup.sh pull -p PORT`. The tool on the computer stops with a lost-port error when you
unplug; that is expected. Wait until the capture's time is over before `pull`: `pull` starts
with Ctrl-C, which ends a running capture (the file keeps all but the last 2 s). (Untested: that MicroPython's console output does not stall the
capture while no USB host is attached; the captures print only a start and an end line.)

1. **nRF link, 2 minutes:** `tools/bringup.sh capture nrf -p PORT --seconds 120`. While it
   runs: click and hold each key; unplug the USB cable for 20 s and plug it back in (charging
   status byte); at the end, only if you want to see the nRF's reset chord, hold B+C for
   about 3 s, then hold A, with a stopwatch (the capture ends there; the timing is a
   hypothesis from the companion spec). Answers: key frames, the F0 status byte with and without the charger,
   the nRF version, the sensor stream.

   **Power and charging, captured together.** The firmware no longer reads a non-zero F0 as
   "external power": per the companion spec (§6, offline analysis of N74 1.156, 2026-12-28;
   unverified on this unit) the stock ESP shows "Chargeing" (charging or full) for raw 0 and
   "No Charge" for other values, and raw 1 can occur while plugged in. To check that on this
   unit, run one `capture nrf -p PORT --seconds 600` (it holds every F0 and battery frame with
   its time) and note the wall clock time of every cable event:
   1. on battery, 2 min: expect raw 1 (or no F0 at all: it is sent only on events);
   2. plug in a **charger without data lines** (wall adapter), 3 min: F0 and the voltage trend;
   3. unplug, 1 min; plug into the **computer**, 3 min: F0 and the voltage;
   4. if the battery is near full: leave it until F0 stays 0 with a steady voltage (full);
   5. unplug and note how long until F0 changes (stock may send 0 then 1).
   Write down for each phase: raw F0 and when it arrived, battery mV and percent, and the cable
   events. Then repeat steps 1-3 with the normal firmware running and Power log on (Menu >
   Power), one minute per log line, and pull `/sd/c706/logs/power.csv`: its `usb`, `charge`,
   `supply`, `mv_trend` and `low` columns show what the policy concluded in each phase (the
   capture runs without the app, so it has no `usb_host()` reading). That decides whether the 4250 mV "full"
   level, the +8 / -3 mV per 2 min trend and the low-voltage thresholds (docs/design/power.md) fit this
   pack. A USB meter in the cable gives the charging current, which nothing on the device
   measures.
2. **Heart-rate strap:** already covered by the self-test's `ant` and `ble` steps (wear it).
3. **AXS buttons** (docs/design/axs-controls.md, "Bring-up checklist"): first in the AXS app
   update the groupset firmware and assign the extra buttons to ANT+ Function 1 (left) and 2
   (right). Then:
   ```
   tools/bringup.sh capture ant -p PORT --types 34 --seconds 300
   ```
   Wake the derailleur. When the terminal says the capture is running: shift through the
   cassette once, then press each extra button short, long and double, with a few seconds
   between presses, and say aloud / note the order. The file shows every page 1 / 2 / 3 / 0x52
   and the decoded button events.
4. **Quarq zero:** bike still, cranks horizontal, no weight on the pedals.
   ```
   tools/bringup.sh capture ant -p PORT --types 11 --seconds 180
   ```
   A manual zero request goes out 15 s after the meter connects and again every 60 s; the
   answers (0xAC / 0xAF and the offset) are in the file. Then pedal for 30 s to capture power
   pages (0x10 / 0x12 / 0x13).
5. **AXS and Quarq together, as on a ride:** `tools/bringup.sh capture ant -p PORT --seconds 300`
   (default types 34 and 11), pedal and shift. Check in the file which page numbers arrive
   (80/81/82 common pages, 0x10/0x12/0x13, AXS 1/2/3/0x52), whether identical pages repeat at
   the channel rate or are deduplicated, and whether the zero request in step 4 got an answer
   (the only evidence that the nRF can transmit to a sensor). If a second HR strap or power
   meter is to hand, open both and see whether their pages can be told apart (c706.md, "Open
   questions").
6. **BLE adverts and GATT:** `tools/bringup.sh capture ble -p PORT --seconds 30 --targets "<name>,<name>"`
   with the names of the derailleur, the Quarq and the strap as nRF Connect shows them. No
   bonding is attempted. Also take an nRF Connect export of the derailleur (advert and GATT
   table, without bonding), as axs-controls.md asks.
7. The app's own checks in axs-controls.md, "Bring-up checklist" steps 2-7 (pairing, gears,
   batteries, Learn a button, Power meter zero) with the normal firmware.

### 7. Crash log

```
tools/bringup.sh crashlog -p PORT
```

This pulls `/sd/c706/logs/crash.ring` over the raw REPL and prints every record with the boot
counts per reset cause. Records cover resets other than a clean power-on, native crashes,
Python exceptions with tracebacks, task deaths and restarts, low GC heap or internal RAM,
watchdog stalls, a degraded start (phone services unavailable, display or nRF not up) and the
boot logic giving up on the app. The hooks are wired (docs/design/diag.md, "Hook points").

A native crash (panic, abort, assert, stack overflow, interrupt or task watchdog) shows up on
the next start as one `panic` record, for example
`LoadProhibited at 0x42009371 in mp_task (reset: panic)`. Under it are the exception cause,
PC, the task on each core, the abort text, up to 32 backtrace addresses, uptime, the boot
number that crashed, the last heartbeat (battery, free memory) and the ELF SHA prefix. To
turn the addresses into source lines, use the ELF of the image that crashed:

```
tools/bringup.sh crashlog -p PORT --elf firmware/out/c706-micropython.elf
```

The tool checks the ELF against the record's SHA prefix and warns when they differ. It
prints the `xtensa-esp32s3-elf-addr2line` command, and runs it when that tool is on the
PATH; otherwise run the command in `tools/build.sh --shell`. Keep the ELF of every image you
flash (`firmware/out/` holds the latest).

Without a card (or when the boot logic gave up before the app mounted it), records go to the
64 KB `coredump` partition. Read it with `tools/bringup.sh crashlog --flash -p PORT`. The next
start with the card copies them into the ring as `[flash] ...`.

A panic record waits in RTC memory until the app writes it to the card, and is lost if the
battery is removed or runs flat first. The self-test's `crashlog` step reports a waiting record
(`pending_panic`). Untested on a C706: the panic path ran only in QEMU (2026-12-28).

### 7a. Event log

`/sd/c706/logs/events.log` (and `events.1.log`) holds the app's log lines with uptime and UTC
(docs/design/diag.md, "Event log"). `tools/bringup.sh pull -p PORT` copies it with the rest
of `c706/logs`; without a cable, the Wi-Fi web app's Device tab downloads it. The last 30 s
before a hard reset or a power cut may be missing (a power-off from the menu or the key writes
everything). After a ride with the phone, look for `phone:` and `ble:` lines: who ended each
link and after how long, "advertising ..." changes and failures, "no bond keys for ...",
"IRQ handler error", "second central ... refused" (docs/design/ble.md, "Phone link recovery").

### 8. Send it back

Zip `backups/bringup-out/` (reports, captures, crash log, event log). Do not send `backups/vendor-*`.
Look through the GNSS capture first if the position matters to you.

## Owner checks in person

Things only a person holding the unit can judge. Note the answers in the bring-up notes
(`backups/bringup-out/`) and tell the agent that owns the setting.

1. **Panel readability and the backlight** (is the panel transflective? The owner believes
   so; untested, c706.md "Open questions"). With the day theme on a data page and the map
   page (Display > Theme; Display > Backlight and the dimmed and night levels below it):
   - in direct sunlight, at arm's length on the bars: backlight off (0 %), at the dimmed level
     (15 %) and at 60 %. Readable with it off? Do colours (zone colours, the amber pause
     frame, the map route) still read, or only black and white?
   - in shade or overcast: the same three levels;
   - at night: the night level (30 %) and the dimmed level, day and night themes; is 15 %
     enough to read the speed at a glance, is anything glaring?
   - all of it once with Display > Colour vision on "High contrast".

   What the answers decide (`config.SETTINGS_DEFAULTS`, decisions 261228-105528-27 and
   261228-130854-30): readable in sun with the backlight off means a "backlight off in
   daylight" option (dimmed level 0 between sunrise and sunset, using the sun times the
   power policy already computes) and a lower default `backlight_dim`, a large battery
   gain; not readable in sun keeps the dim-not-off rule. Shade and night results set the
   defaults of `backlight_dim`, `backlight_night` and `backlight_timeout`. Colours lost in
   sun would make the high-contrast palette (or a stronger day palette) the default.

2. **iPhone pairing and music (AMS)** (docs/design/ble.md "Phone link", media.md; all
   untested on hardware). With the normal firmware and the console open
   (`tools/bringup.sh repl -p PORT` or the USB log), the iPhone's Bluetooth on, music playing:
   1. Menu > Phone > Pair phone. On the iPhone, Settings > Bluetooth: does "C706" appear
      under Other Devices within 10 s? (If not, note it: the ANCS / AMS solicitations in the
      advertisement are what iOS lists accessories by.) Tap it: does the iPhone ask for a
      code, and does the C706 show six digits that pair when typed? The C706 shows "Phone
      paired"; the iPhone may ask to allow notifications (ANCS, not used yet).
   2. Within 5 s the status bar shows the phone icon and the music page the track, artist,
      album, progress and volume. Skip a track on the iPhone: the popup with the new title
      shows on a data page (about 3.5 s) and not on the music page.
   3. Controls: the music page's buttons, then Menu > AXS & power > Remote buttons >
      Function 2 > Double press > "Music next track" (and Function 1 > Double press > "Music
      previous track", a Long press > "Music play / pause"), then the AXS buttons while
      riding: each press shows "Next track" / "Pause" and the iPhone follows within a
      second. Volume - / + on the music page change the iPhone's volume.
   4. Reconnect after a reboot: power the C706 off and on (or reset it). Does the iPhone
      reconnect by itself within 30 s, without a pairing prompt, and media return? Then walk
      out of range for a minute and back: does it reconnect (the C706 advertises at 417.5 ms
      after 30 s)?
   5. Keys in internal flash (NVS): after the reboot the log shows
      `phone: connected ... (bonded True)`, and `c706/config/ble_secrets.json` on the eMMC
      holds no keys (`"secrets": []` or no file).
   6. Long titles: a podcast or classical track with a long title. The music page and the
      popup show it shrunk, then with an ellipsis; nothing else breaks.
   7. Coexistence: with the HR strap, the power meter and the AXS groupset connected, run
      the phone link for 30 minutes of riding (or spinning on a trainer): sensor dropouts
      (Status > Sensors), music key latency, and battery drop compared with a ride without
      the phone. Also open Sensors > Search for sensors (50 % scan duty) while music
      plays: does the phone link stay up?
   8. Forget phone (Menu > Phone > Forget phone), then forget "C706" on the iPhone, and
      pair again. Also: forget only on the iPhone and let it reconnect: the C706 shows
      "Phone pairing refused" and stays unpaired until Pair phone.
   9. Service Changed: after flashing a build whose companion service table changed, does
      the companion app see the new characteristics without forgetting the device? (The
      log says "service changed sent".)
   Note what fails and the log lines around it; tell the phone-link agent.

3. **Wi-Fi hotspot and the web app** (docs/design/wifi-admin.md; all untested on hardware).
   The iPhone with Wi-Fi on, a GPX exported from Strava (route > Export GPX) and a FIT course
   saved in Files; the HR strap and power meter connected; home Wi-Fi in range for step 3.
   1. Menu > Phone > Wi-Fi hotspot. Within 2 s the screen shows two QR codes, `C706-XXXX`, a
      password and `http://192.168.4.1/`. Point the iPhone Camera at code 1: does it offer
      "Join network C706-XXXX", and does joining work? (Else type the password in Settings >
      Wi-Fi and note it.) The screen says "1 phone joined" within a few seconds.
   2. Code 2 (or type the address in Safari): the page loads with the Routes tab. Does any
      captive-portal sheet appear? (It should not.) Settings > Wi-Fi: is `C706-XXXX` ticked,
      with or without "No Internet Connection" under it?
   3. Leave the phone on the page for 3 minutes with home Wi-Fi in range: does it stay on
      `C706-XXXX`? (The C706 answers the iPhone's connectivity check as the internet would,
      decision 261229-083223-47; if the phone moves to home Wi-Fi, that is the thing to
      report.)
   4. Choose GPX or FIT files: pick the GPX and the FIT course together. Progress bars while
      sending, then "Converting... N %" (the C706's screen shows the same), then both in the
      list with distance and ascent. Time a large route (100 km +): how long does the
      conversion take, and do the C706's screen and sensor readings stay live meanwhile?
      Navigate one: the map page shows the route line; Stop and Delete work.
   5. Rides: the list shows the recorded rides with date, distance and time. Download one:
      does Safari offer to download, and does the file land in Files > Downloads as `.fit`?
      Upload it to Strava from the Strava app (or strava.com in Safari later): accepted?
      Delete a ride not yet synced: the page asks twice; it is gone afterwards.
   6. Device tab: firmware, battery, storage free, map and elevation packs, A-GNSS. Download
      the crash log: in it, find the line `wifi: hotspot on (C706-XXXX), heap (...) -> (...)`
      and send the two tuples (internal free, internal largest, PSRAM free, PSRAM largest:
      the hotspot's RAM cost, decision 261229-083225-47).
   7. Sensors while the hotspot runs: do the BLE sensors keep reporting (heart rate, power)?
      Any dropouts in Status > Sensors during uploads?
   8. Stopping: key A on the C706 ends it; the iPhone leaves the network within a minute.
      Start it again: a new password (the old QR code no longer joins), and the old page tab
      says to reload. "Stop hotspot" in the page closes the C706's screen with a banner.
      Leave it unused for 10 minutes: it stops by itself ("Stopped after 10 minutes without
      use"). Start a ride, pause it, open the hotspot (it asks first), then ride off: it stops
      with "The ride started moving".
   9. Power: the power log (Menu > Power > Power log on) with the hotspot running for 5
      minutes, then stopped: the current difference, and back to the baseline after stopping
      (radio off)?
   Note what fails, the page's messages and the crash log; tell the Wi-Fi admin agent.

## Loading routes

The quickest way: Menu > Phone > Wi-Fi hotspot (or Menu > Routes > Upload from phone) and the
web app in the phone's browser (check 3 above, docs/design/wifi-admin.md). Without a phone,
copy GPX or FIT files to `/sd/c706/routes/` with `tools/c706push.py` (below) and use Menu >
Routes > "Import N new files".

## Loading maps, elevation and A-GNSS data

The device has no USB disk mode. `tools/c706push.py` copies files onto the eMMC over the USB
console: it opens the port once (on macOS that resets the ESP), stops the app in c706_boot's
start window, mounts `/sd`, receives the files in CRC-checked chunks into `<name>.part`, checks a
SHA-256 computed on the device, renames into place and resets back into the app. Run it again
to resume an interrupted copy. Put all files in one run (each run is one reset):

```
.venv/bin/python tools/c706push.py --serial PORT [--dry-run] \
    epo.bin:/sd/c706/gnss/epo.bin \
    gb-london.c7d:/sd/c706/maps/gb-london.c7d \
    gb-london.c7m:/sd/c706/maps/gb-london.c7m
```

- Map packs (`*.c7m`) and elevation packs (`*.c7d`) go in `/sd/c706/maps/`; every pack there is
  opened, so keep one pack per area (tools/mappack, tools/dem; docs/design/maps.md, dem.md).
- `/sd/c706/gnss/epo.bin` is the vendor's A-GNSS archive; the GNSS task loads the set valid now
  after start-up (docs/design/devices.md, GNSS). It expires after about 14 days.
- The app can also be stopped from Menu > USB maintenance, or by sending the line `C706:REPL`
  on the console while no ride runs.

## Going back to the vendor firmware

```
tools/bringup.sh restore -p PORT --otadata-only   # the usual way: 8 KB, boots the untouched vendor ota_0
tools/bringup.sh restore -p PORT            # ota_0 + otadata from the verified backup
tools/bringup.sh restore -p PORT --full     # also ota_1, nvs, phy_init, coredump
tools/bringup.sh restore -p PORT --everything --yes-everything   # the whole 32 MB image
```

Each restore checks the backup against its manifest, refuses if the device's bootloader and
table differ from the backup (except `--everything`), writes, reads the written regions back
and compares them, and resets. `ota_0` + `otadata` puts back the slot the vendor had selected,
so the vendor boots as before. Use `--full` if the vendor firmware complains about its
settings, or after our crash log fell back to the `coredump` partition (it only does when the
eMMC does not mount). `--everything` also rewrites the bootloader and partition table: only if
those were damaged.

If our firmware crash-loops: it stops in the REPL after three failed starts; esptool still
reaches the ROM loader over USB either way (the console stays on USB Serial/JTAG), so
`restore` works at any time. `tools/flash.py restore --from
backups/vendor-<stamp>/flashpy/backup-<stamp>.json` writes back the slot our image went into
and `otadata` as they were, so the vendor firmware in `ota_0` boots again. Only `otadata`
matters for that; the vendor slot was never written.

## Testing on an ESP32-S3 dev board first?

An ESP32-S3-DevKitC style board with an N16R8 module (16 MB quad flash, 8 MB octal PSRAM, about
£10-15) and the heart-rate strap.

What it would validate:

- MicroPython 1.29 with our C modules and frozen `src/c706` booting on an S3 with octal PSRAM:
  the GC heap and the PSRAM surfaces really fit, PSRAM speed.
- The start-up policy (`c706_boot`: Ctrl-C window, `request_repl`, three-failure REPL) and the
  REPL over the native USB-Serial-JTAG port, so the whole `tools/bringup.py` REPL path (raw
  REPL, file pull, self-test streaming, answers from the terminal).
- The BLE central over real NimBLE: IRQ tuples and timing, scan filters, connect, discovery,
  notifications, RR intervals from a real strap, reconnect and the bond store. This is the
  largest body of code written only against an emulator, so the best return.
- The self-test runner on hardware where most parts are missing: every step must end with
  fail / timeout and the rest still run; a breadcrumb skip after a forced hang.
- The crash log on real FAT (an SD card on SDMMC, or a `coredump` partition in the dev board's
  table), real reset causes (`machine.reset()`, a WDT, a panic from a test module), and the
  raw reset-reason accessor once it exists.

What it would not validate:

- Anything behind the nRF: keys, battery, RTC, IMU / baro, ANT+ (no nRF, no ANT radio), and
  the 8 s rule.
- The AXS15231 panel and touch on the i80 8-bit bus (a parallel 8080 ILI9488 module could
  exercise the LCD_CAM path, but it is another panel), the backlight pin, the eMMC (an SD card
  behaves differently), the Airoha GNSS, the ES8311.
- The C706's vendor bootloader, its 32 MB DIO flash settings and its partition table. The dev
  board needs its own board definition (16 MB QIO flash, its own table and bootloader), so the
  image is not the one the C706 runs.

Recommendation: worth it if it can arrive at least a few days before the C706, for BLE, the
boot path and the tooling; leave the display and the nRF to the C706. If the C706 is due within
a few days, skip the dev board and use the simulator rehearsal above. The board definition
would be a small job for the build owner (decision record 261228-100017-24 lists it as open).
