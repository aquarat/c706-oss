# Diagnostics: self-test, captures, crash log, event log, sensor debug log, bring-up tool

Code: `src/c706/diag/` (on the device and in the simulator), `tools/bringup.py` with
`bringup_repl.py`, `bringup_summary.py`, `bringup_sim.py`, `tools/bringup.sh` (host).
Procedure for the owner: [docs/hardware/bring-up.md](../hardware/bring-up.md). Decisions:
261228-100015-24 (standalone self-test over the raw REPL), 261228-100016-24 (crash log),
261228-100017-24 (backup gate and the dev-board question), 261229-150311-60 (event log),
261229-150311-61 (getting the event log off the device), 261229-165547-79 (sensor debug log),
261229-165547-81 (getting it off the device).

Evidence: everything here is **ours**, tested on CPython against the simulator's emulators and
fake flash files, and the core under the MicroPython unix port. Nothing has run on a C706.

## Package layout

| module | contents |
|---|---|
| `c706.diag` | `run(**opts)` / `await selftest(hal, **opts)`, `capture(kind, s, **opts)` / `await acapture(hal, kind, s, ...)`, `request()` (self-test on the next boot, needs the c706_boot hook), `files(root)` |
| `diag.core` | `Rig` (NrfLink, Gnss, AntManager over taps of the HAL streams), `Screen`, `Prompter`, `Result`, `run_step`, report and breadcrumb files |
| `diag.steps` | the fourteen steps and `STEPS` (name, coroutine, time limit, needs the owner) |
| `diag.captures` | capture modes nrf / gnss / ant / ble |
| `diag.tap` | `TapStream` (stream pass-through with rx / tx callbacks), `CapFile` (size-capped text file), `NmeaStats` |
| `diag.crashlog` | persistent fault ring, reset cause, hooks |
| `diag.evlog` | persistent event log: the console's log lines buffered in RAM and appended to `c706/logs/events.log` |
| `diag.sensorlog` | sensor debug log (setting, off by default): ANT+ pages, nRF channel statuses, ANT manager decisions, BLE notifications, UART health, GC pauses in binary records to `c706/logs/sensors.slg`; decoded by `tools/sensorlog.py` |
| `diag.devhal` | `DiagHAL`: the C706 HAL built part by part (device only) |
| `diag.perf` | run-time counters over the USB console (`C706:PERF`): asyncio loop lateness, GNSS and nRF parse time |

## Self-test

`selftest()` runs without the app. On the device it builds `DiagHAL` from the same pieces as
`c706.hal.device` (UART streams, display, touch, eMMC mount, BLE) one at a time, recording a
failing part in `hal.errors` instead of stopping, and reusing `/sd` if it is already mounted
(a REPL session after the app ran). In the simulator and tests it takes the `SimHal`.

The `Rig` puts a `TapStream` under `NrfLink` and `Gnss`, adds a frame counter as the link's
first frame handler (counts and first / last time per frame kind, so periods come out: battery
300 ms, sensor stream 200 ms), a key-event list, and an `AntManager` with no storage root, so
the owner's `sensors.json` is never read or written. A watcher task records the time of the
first GNSS fix, since the GNSS step runs late.

Each step is `async def step(ctx, r)` under `asyncio.wait_for` with its own limit (system 30 s,
storage 120, nrf 20, panel 10, lcd 240, backlight 60, touch 60, keys 60, gnss 300, ant 90,
ble 30, audio 10, charging 90, crashlog 10; `timeouts={step: s}` overrides). A step that waits
on a silent device ends as `timeout` with whatever it had collected, and the next step runs.
A step stuck in a blocking C call cannot be cancelled that way, so before each step the runner
writes `<root>/c706/diag/progress.json` (`{"step": name, "done": false}`); the next run skips
a step that started and never finished (`hung_last_run` in the report; `retry_hung=True` runs
it). The host tool needs no watchdog of its own: reset the device and run again.

Statuses: pass, warn, fail, error (exception, traceback in data), timeout, skip, unconfirmed
(a visual check nobody answered). Questions: `Prompter.ask(key, text)` draws a band with the
question and "A = yes  B = no", prints `C706DIAG-ASK <key>: ...`, and waits for a click of key
A or B from the nRF or `y` / `n` on stdin (polled with `select`; the host tool forwards what
the owner types). `answers={key: "yes"}` answers in advance (tests, the simulator rehearsal);
`interactive=False` leaves them `not_asked`.

The steps and the facts they record are in the table in bring-up.md and c706.md's "How to
verify" column. Notes on a few:

- **nrf** sends the vendor's `SendCheckPowerOnReasonCmd` (type 1, `E2 02 00 .. 01`) as the
  version query; c606-oss saw the reason and the version frame come back. RTC write is not
  attempted: no command is known.
- **lcd** flushes the grid in 37-row strips, so the 4 px window rounding is exercised; the
  frame on the outermost pixels shows missing rows or columns.
- **touch** polls `TouchAxs.poll()` itself to see every record: kinds, the first 24 raw
  records, and for each non-idle record whether byte 14 is the sum of bytes 0..13, that sum
  + 2 (the c606-oss example record), or neither. That answers the open checksum question.
- **ant** opens at most three of the strongest devices, one per type, for 10 s with
  `pair()`, counts pages, then `forget()`s them. The nRF keeps its own list across ESP resets,
  so the app may afterwards report them as channels the nRF opened.
- **audio** probes the touch bus (I2C0) for the ES8311, reads its id registers 0xFD / 0xFE,
  and when the id is `83 11` and `device.AUDIO` is set, plays the "test" cue (1 kHz, 0.3 s) at
  -30 dB through `device.Audio` on the pins from the vendor image (fact `audio_tone`; the
  owner listens: the step does not ask). Pins and plan: docs/research/c706-audio.md.
- **charging** records the nRF F0 byte with USB attached (`usb_host`, set by the host tool),
  or with `charge_cycle=True` asks the owner to plug and unplug a charger (no computer).

Report (`<root>/c706/diag/selftest-<stamp>.json` and `last-selftest.json`, also printed as one
line after `C706DIAG-REPORT `): `stamp`, `board`, `fw`, `opts`, `hal_errors`, `host_utc`,
`hung_last_run`, `steps` [{name, status, ms, data, notes}], `facts` {key: value}, `asked`,
`counts`, `ms`, `path`. About 8 KB for a full simulator run. Positions are rounded to 0.01°.

`tools/bringup_summary.py` maps facts to the claims in c706.md (21 checks: flash, PSRAM,
partitions, display, 4 px windows, backlight, touch, touch checksum, keys, nRF link, battery,
RTC, IMU, GNSS, eMMC, USB, audio, ANT+, BLE, nRF firmware version, charging byte), each
confirmed / contradicted / found / not tested with a one-line detail.

## Captures

`capture(kind, seconds, **opts)`; files in `<root>/c706/diag/cap/<kind>-<stamp>.txt`, `#` lines
are comments, `<ms>` counts from the start of the capture. Without storage the lines are
printed after `C706DIAG-CAP <kind> `.

| kind | cap | lines | options |
|---|---|---|---|
| nrf | 4 MB | `<ms> < hex` received, `<ms> > hex` sent (raw chunks; `tools/bringup.py decode-nrf` reframes and names them) | - |
| gnss | 4 MB | `<ms> <sentence>`, `<ms> ! hex` (non-text), `<ms> > text` (sent), `# baud n` | - |
| ant | 2 MB | `P <type> hex` page, `> cXX hex` sent (opens, scans, pages to sensors), `S hex` channel status, `R hex` scan result, `E <type> <kind> <data>` decoder event, `# zero request sent` | `types` (34, 11), `nums` {type: device}, `calibrate`, `scan_s` |
| ble | 1 MB | JSON per advert change (addr, type, rssi, name, adv / rsp hex), then a JSON GATT dump per target (services, characteristics, props, CCCD, descriptors, values, text) | `targets` (names or addresses) |

`CapFile` flushes every 64 lines or 2 s and writes `# cap of N bytes reached` when full;
`CAPS` holds the defaults, `cap=` overrides.

## Getting files off the device

Through the MicroPython raw REPL on the USB-Serial-JTAG port (`tools/bringup_repl.py`): this
firmware has no USB mass storage (`MICROPY_HW_ENABLE_USBDEV 0`, TinyUSB MSC not built). Files
are read in 768-byte pieces printed as base64 and checked against a SHA-256 computed on the
device. `listdir` walks a directory recursively. The serial layer is pyserial if installed,
else termios; DTR and RTS stay low at open.

Getting a clean REPL: Ctrl-C stops the app (KeyboardInterrupt → c706_boot → REPL), then
`c706_boot.request_repl(); machine.reset()` boots once into the REPL without starting the app,
and the tool reopens the port.

## Host tool

`tools/bringup.py` (run through `tools/bringup.sh`): backup, verify-backup, flash, restore,
selftest, capture, pull, summary, decode-nrf, crashlog, firstday (see its `--help` and
bring-up.md).

- **backup** reads 0..32 MB with esptool twice (`flash.make_tool`, so `--fake-flash` works),
  needs two identical SHA-256s (a third read when the first two differ), keeps one `full.bin`,
  splits bootloader, partition table and every partition from it, records otadata's slot and
  each app's version strings in `manifest.json`.
- **flash** refuses without a backup that verifies, and when the device's first
  `table_base + 0xC00` bytes differ from the backup (`--other-device` overrides), then calls
  `tools/flash.py flash` with its backup directory inside the vendor backup.
- **restore** writes `ota_0` + `otadata` (default), `--full` adds `ota_1`, `nvs`, `phy_init`,
  `coredump`; `--everything --yes-everything` writes `full.bin` from 0. Reads back and compares
  every written region unless `--no-verify`.
- **selftest / capture --sim** run in the simulator in-process with an emulated owner
  (`bringup_sim.py`).

## Crash log

`<root>/c706/logs/crash.ring` on the eMMC: two 512-byte state copies (written alternately, so
a torn write leaves the other) and 32 slots of 2 KB. When the eMMC is not mounted, the vendor's
64 KB `coredump` partition (data / coredump, 0x10000 + 0x10000; checked before use; this
firmware configures no core dump to flash): blocks 0 / 1 state, 14 one-block records, each
write an erase + program of one 4 KB block. Otherwise RAM only.

A record is `C7CL <seq> <len> <crc16>\n` + JSON, zero padded; a bad CRC or header reads as
empty. JSON: seq, kind (reset, panic, exception, task, low_memory, note), msg, boot, up_ms,
utc, tb (traceback, trimmed from the front to fit), data, sup (suppressed since the previous
record), mem (free heap). The state holds boot (count), boots per cause, clean, cause, fw (the
running image: `app` version, `mpy` build, `elf` = first 16 hex digits of the ELF SHA-256),
last (heartbeat: uptime, UTC, free GC heap, free and lowest free internal RAM `ifree` /
`imin`, battery from the sampler), sup_total, flash_seq (last coredump-ring record imported).

- `boot()` counts the boot. If the previous run left a panic record (next section), it writes
  one `panic` record. Otherwise it writes a `reset` record, unless this was a power-on after a
  clean shutdown. A power-on after an unclean shutdown reads "power lost without a clean
  shutdown (battery, brown-out or key reset)". Both carry the previous run's last heartbeat,
  its boot number (`crashed_boot`) and `fw`. Watchdog, panic and brown-out need
  `esp_reset_reason()`: `machine.reset_cause()` folds brown-out into power-on and panic into
  hard reset (ports/esp32/modmachine.c), hence the C accessor below. On the eMMC, `boot()`
  first copies coredump-ring records it has not seen (at most 8, `[flash] ` prefix).
- Rate limit: at most 8 records in a burst, then one more per 30 s. The same kind and message
  again within 60 s is suppressed. Suppressed records are only counted. Panic, reset and
  give-up records are forced through.
- `monitor(sample)` checks memory every 5 s. It writes one `low_memory` record when the GC
  heap falls below 48 KB (re-armed above 96 KB), and one when the IDF's internal RAM falls
  below 16 KB (`c706sys.heap_info()`, re-armed above 32 KB). The first heartbeat comes after
  5 s, then one every 60 s on the eMMC or every 600 s on flash.
- `install(loop)` sets the asyncio exception handler (tasks nobody awaits), and
  `guard(coro, name)` wraps a task. `record_exception(e, kind, where)` never raises; it opens a
  log on `/sd`, or else on flash, if none is open (for c706_boot's except branch).
- `note_fallback(msg)` (c706_boot) writes a note, plus any waiting panic record, to the open
  log, or else to `/sd` or the coredump partition. It never raises.

`tools/bringup.py crashlog` decodes a ring pulled over the raw REPL, a local file, or the
coredump partition read with esptool (`--flash`). For a panic record it prints the reason,
PC, task, backtrace and last heartbeat. It also prints an `xtensa-esp32s3-elf-addr2line
-pfiaC -e <elf> <PCs>` command and runs it when that tool is on the PATH (it is in the build
container). The ELF is `--elf`, `build/firmware/micropython.elf` or
`firmware/out/c706-micropython.elf`, chosen by matching the record's SHA prefix. When none
matches, the tool says so.

### Native crashes

Decision 261228-213515-44. The rowing computer had only the reset reason and an RTC
breadcrumb; this adds the crash itself.

A panic leaves a 312-byte record in RTC slow memory (`RTC_NOINIT_ATTR`, magic `C7PN`,
CRC-32). The causes covered are a CPU exception (LoadProhibited and the rest), abort(), a
failed assert, the FreeRTOS stack-overflow hook, the interrupt watchdog, and the task
watchdog (machine.WDT panics). The record survives the panic reset and is lost at power-on.
`firmware/cmodules/c706sys/mod_c706sys.c` fills it in two stages, through `-Wl,--wrap` options
in its `micropython.cmake`:

1. `panicHandler` / `xt_unhandled_exception`, the IDF's panic entry points. IRAM only, and
   the flash cache may still be off: PC, EXCCAUSE, EXCVADDR, SP, core, flags (PANIC_RSN
   pseudo-cause, abort). One entry only: the first core in, and for an interrupt watchdog
   only the offending core.
2. `esp_panic_handler_feed_wdts`, the first thing MicroPython's own `esp_panic_handler`
   wrapper calls, once the cache is on: up to 32 backtrace PCs (the walk the console's
   `Backtrace:` line prints), the task running on each core, the abort / assert /
   stack-overflow text, esp_timer uptime and the first 8 bytes of the ELF SHA-256.

`crashlog.parse_panic()` decodes the record (layout and flags checked against the C source by
`tests/test_crash_panic.py`). `crashlog.boot()` writes it as one `panic` record, for example
`LoadProhibited at 0x42009371 in mp_task (reset: panic)`. The record's data holds reason,
exccause, pc, excvaddr, sp, core, task, other_task, details, bt, bt_corrupt / bt_more, elf,
elf_match, up_ms, count (panics since the last read), cause, crashed_boot and last. Then
`boot()` clears the RTC copy, except on the RAM store, where the record waits for a boot with
storage.

c706sys also has `crash_read()`, `crash_clear()`, `heap_info()`, `app_elf_sha()` (all 64
digits) and the test hook `crash_test(kind, 0xC706)` (abort, assert, load, store, divzero,
intwdt, stack). The test hook is for the REPL only; the firmware never calls it.

Not captured: other tasks' stacks, the heap, anything after a power loss. No IDF core dump is
configured. The `coredump` partition stays the ring's no-card fallback.

## Event log

`<root>/c706/logs/events.log` (`c706.diag.evlog`, decision 261229-150311-60): the lines the
firmware prints to the USB console ("ant: ...", "phone: ...", "nrf: ...", "touch: ...",
"ble: ...", "sensors: ...", "crashlog: ...", "task ... failed") kept on the eMMC as well, so a
ride leaves more behind than the crash ring and the one-a-minute power log. Plain text, one
line per message:

```
<uptime s>.<ms> <UTC ISO 8601, or - before any time source> <tag>: <message>
5012.345 2026-12-29T15:03:11Z phone: disconnected h3 after 4021 s (by the peer or link loss; encrypted True)
```

- **Where lines come from:** `main._log` (the device HAL's `hal.log`, so every driver, the
  sensor manager, the phone link, hal.ble, the crash log and task supervision), the Wi-Fi
  hotspot's own log, the power-off sequence ("power: powering off (reason)"), the ride
  ("ride: started (type road)", "ride: type emtb, set by a paired ANT+ sensor (device type
  20)" or "... set by the rider" when the ride's type changes, "ride: ended"; a sensor is
  named by its radio and ANT+ device type, never by its number or address;
  [ebike.md](ebike.md)) and the navigation ("nav: ...", below). Each start
  writes "evlog: start, firmware <version>"
  first; up to 24 lines logged before the log opened (storage mount, BLE availability) follow
  it. `device_main()` opens the log right after the HAL (before the crash log, whose boot
  lines then go in).
- **Navigation** (`c706.route.navlog`; `main` attaches it to `app.nav.guide` when the log is
  open): one "nav: ..." line for each state change of the navigation core, written through
  `evlog.log()` like the ride's two lines. A line is fixed words, counters and the failure
  titles of `c706.route.guide`: **no position, no place name**, and no distance other than
  the length of a route or a straight line in whole kilometres.

  | what happened | line |
  |---|---|
  | a destination, by its source | `nav: destination set by a long tap on the map`, `... set by the phone` (`, to follow at once` when the phone asked for Go), `... set from the recent places`, `... set to the start`, `nav: kept destination continued` |
  | a kept destination (decision 261230-161200-156) | `nav: kept destination offered`, `nav: kept destination dropped` (the rider's No, a route loaded), `... dropped by the phone` |
  | no fix yet | `nav: waiting for a position fix` |
  | a destination's search | `nav: search started`, then `nav: search finished in 4412 ms, 18234 settled, 612 KB, 13 km`, `nav: search failed in 812 ms: No way found` or `nav: search cancelled after 300 ms` |
  | a search that may not start | `nav: search refused: Wi-Fi hotspot is on` (also `Wi-Fi is on`, `Route import running`, `Not enough memory`) |
  | a plan to preview | `nav: preview ready: route, 13 km`, `nav: preview ready: straight line, 4 km (no routing data here)` (also `routing is off`, `chosen after a failed search`) |
  | Go | `nav: go from the preview, following the route`, `nav: go without a preview, ...` (the phone's Go when stopped, a kept destination), each also with `straight line` |
  | Cancel | `nav: cancelled by the rider (searching)` or `by the phone`, with the request's state (`waiting`, `searching`, `preview`, `failed`); `nav: guidance stopped by the rider` / `by the phone`; `nav: guidance ended, a route was loaded or unloaded`; `nav: request dropped, a route was loaded` |
  | an off-route episode begins | `nav: off the route to the destination`, `nav: off the imported route` (`, re-routing is off`) |
  | a re-route, a way back | `nav: re-route 2 found in 3100 ms, 9012 settled, 420 KB, 11 km, next not before 40 s` (the number counts the routes found in the episode that the rider has not reached; the gap is the back-off), `nav: way back 1 found in ...`, `nav: re-route not found in 900 ms: No way found, 2 in a row`, `nav: re-route search cancelled after 300 ms`, `nav: re-route result not used, the route changed` |
  | nothing to search with | `nav: no search for a way back: Wi-Fi hotspot is on` (also `no routing data here`, `routing is off`, and the refusals above), once per reason and episode |
  | the straight line after failures | `nav: no way back found, straight line shown`, once per episode |
  | the episode ends | `nav: back on a route after 95 s` (seconds since the off-route line), `nav: off-route episode over after 95 s, the guidance or the route ended` |
  | arrival | `nav: arrived` |

  "KB" is what the search filled of its 1.5 MiB block, from the router's counters (routing.md,
  "Memory model"); a failed search has no counters. The reasons are the titles the rider sees
  (routing.md, "Failures"). Every event has its own wording, so the repeat rule below folds
  only an event that itself repeats more than three times a minute (re-routes are 20 s apart
  at least). A found re-route is one line (no "started" line), a destination's search two.
  **Cap:** 200 "nav:" lines since the start or since the last ride started, whichever is
  later; the next line is `nav: 200 lines logged, no more until the next ride starts`, and
  the next ride start writes `nav: 37 lines were not logged` and counts from there again.
  Where it listens: the guide's own events (`state`, `ready`, `failed`, `updated`, `arrived`,
  `offer`) and one hook, `Guide._note()`, at eight places where no event says enough (the
  source in `goto()`, a search started and come back, who cancelled or stopped, an off-route
  episode's start and end, a re-route that failed). Both are wrapped by the guide
  (`guide.listener_error` keeps the last error): a failing log cannot stop guidance. Nothing
  runs between events; a line is formatted when its event happens.
- **Cost:** `log()` copies the line into one fixed 8 KB `bytearray` and returns; it never
  touches the eMMC, so the UI, the BLE pump and the radio drivers never wait for storage. The
  `evlog` task looks once a second and writes the buffer with one open / append / close when
  its oldest line is 30 s old, when 4 KB are buffered, or within a second of an urgent line
  (one naming a failure, an error, a panic or crash, an exception, the watchdog or power-off).
  Under the MicroPython unix port (tests/mpy/test_evlog_flow.py): about 220 bytes allocated per
  logged line, 140 per suppressed repeat, under 100 per idle tick, 350 per write. A full
  buffer drops new lines and the next write says how many ("evlog: N lines dropped (buffer
  full)"). A failed write keeps the buffer and tries again after 60 s.
- **Flushed:** when a ride ends (ride listener in `main`), before power-off
  (`DeviceHAL.power_off_ready()` calls `evlog.close()` before the unmount, which also writes
  the counts of pending repeats), and before every download of `events.log`.
- **Rotation:** at 512 KB `events.log` becomes `events.1.log` (the older one is deleted), so at
  most about 1 MB stays. Not while a download reads the files (`hold()` / `release()`); the
  file may then grow past the limit until the next write after it.
- **Repeats:** lines that differ only in their digits share a shape ("touch: 57 bad polls",
  "touch: 61 bad polls"). Three per shape pass in a 60 s window; the rest are counted and,
  once the window ends, written as the last one with "[N more like this in 60 s]". 16 shapes
  are tracked (the one whose window began longest ago gives way).
- **Lines that repeat while nothing changes** (`c706.logfold.Fold`, decision
  261230-182600-166). The rule above only catches lines that come faster than three a
  minute. A radio that searches for a sensor which is not there, or a phone that comes and
  goes, writes the same line about once a minute for hours: on the owner's unit five ANT+
  channels without their sensors wrote 6,948 "open" and "channel ended" lines in a few hours
  and pushed the ride's lines towards the rotation. Those callers now fold at the source:
  - **ANT+ channels** (`AntManager`): every change of a sensor's state is logged (open after
    pairing or after the nRF closed its channels, connected, lost, closed, forgotten). A
    search that ends without the sensor logs its first end ("ant: Power channel ended
    (status 4), opening again in 1 s"), then one line an hour with the number left out
    ("... opening again in 60 s [59 more like this in the last 60 min]"); the reopen after
    each end is not logged. When the sensor is heard again: "ant: Power connected (after 37
    searches that ended without it)". Five absent sensors cost about ten lines an hour.
  - **The phone link** (`PhoneLink`): "connected", "disconnected" and the advertising lines
    pass four times an hour per kind (the kind includes bonded, encrypted and the reason for
    the end, so a link that differs is logged); after that one line an hour with the count.
    Refusals, pairing, recoveries and errors are not folded.
  - A line that is logged after folded ones ends "[N more like this in the last M min]".
- **Secrets:** callers do not log the Wi-Fi password, the API token, passkeys or bond keys.
  As a second line of defence a line naming a password, token, passkey, secret, PSK, LTK or
  IRK keeps only the text up to that word, followed by "<redacted>".
- **Getting it:** the Wi-Fi web app's Device tab (`/api/logs/events.log`, and
  `/api/logs/events.1.log` when there is one; [wifi-admin.md](wifi-admin.md)); the link
  protocol's `logs.get` with `name: "events"` or `"events.1"` (link-protocol.md 3.6);
  `tools/bringup.py pull` (it copies `c706/logs`). Lines from the last 30 s before a hard
  reset or power cut are lost (only an orderly power-off or a ride end writes at once).
- No setting turns it off (the owner wants it during rides); `EventLog(enabled=False)` exists
  for a later setting.

## Sensor debug log

`<root>/c706/logs/sensors.slg` (`c706.diag.sensorlog`, decision 261229-165547-79): the raw
evidence for sensor dropouts, recorded on a normal ride. Off by default; Menu > Sensors >
Sensor debug log (setting `sensor_log`) switches it at once, and `main.main` starts it after
the drivers when the setting is on. The event log keeps a "sensorlog: on" / "off" line.

**What goes in**

- Every frame the ANT manager is handed (`AntManager.handle`, before any check): data pages
  (device type and the 8 bytes) and nRF channel status frames (`17 type num trans status`), so
  a page the manager then discards is in the log as well as the reason.
- The ANT manager's decisions (`AntManager.slog`, `EV_*` in sensorlog.py): open queued (with
  the fails so far), open sent to the nRF, close queued / sent, connected by status 3,
  connected by data, lost by status 4 or by silence (with the data's age), ended by a status or
  the search deadline (with the reopen delay), a reopen pulled in to 3 s while moving,
  bindings expired (teardown), pages sent to a sensor (first two bytes), scans, and every
  `counts` key (early, stray, id_mismatch, dup3, report4, bad_status, stale_pages, tx_refused,
  tx_dropped, ...) with the device type.
- BLE sensor notifications and indications (`Central.slog` in the pump task: connection
  handle, value handle, up to 64 bytes; the phone's are left out) and a line per subscription
  (handle, value handle, characteristic UUID).
- HEALTH once a second: nRF frames, bad CRCs, bytes the parser dropped, expired partial
  frames and handler errors since the last one, reader statistics (`NrfLink.rx_stats`: reads,
  largest read, most bytes still waiting in the UART ring after a read through the stream's
  `any()`, longest time between two reads), the ANT task's longest oversleep of its 50 ms tick
  (event-loop lag), BLE notifications and BLE queue drops, records the log dropped, the ANT TX
  queue length.
- `gc.collect()` of `main.gc_task` with its duration (collections MicroPython starts by
  itself at the threshold are not seen; they show as loop lag).
- From the arbiter (`Arbiter.slog`, `c706.sensors.arbiter`) for `power`, `cadence` and `hr`:
  a value accepted 2.5 s or more after the one before (the length of the telemetry gap, to the
  millisecond), and a value refused while the owner's was 2 s or older (the owner's age).
- A text line when `power`, `cadence` or `hr` goes stale or fresh (checked once a second), with
  the value's age and the arbiter's owner, priority and the owner's age; every 60 s one line per ANT sensor (state,
  standby, pages, losses, opens, fails, quick reopens, data age); "start, firmware ...", the
  nRF profile and link phase at start; "stop", "power off".

**Format.** A file starts with `C7SL 01 00 00 00`; records follow, little-endian, each
`<kind u8> <dt u16> ...` with dt the ms since the previous record:

| kind | bytes | fields |
|---|---|---|
| SYNC `A5 5A C7 53` | 16 | ticks u32, UTC s u32 (0 unknown), chunk length u32 (0 inside a chunk); no dt |
| 01 PAGE | 12 | ANT device type, 8 page bytes |
| 02 STATUS | 8 | type, number u16, transmission type, status |
| 03 ANT | 7 | event code, device type, arg u16 |
| 04 BLE | 7 + n | connection handle, value handle u16, n, n bytes |
| 05 HEALTH | 31 | 14 × u16 (`H_NAMES`) |
| 06 GC | 5 | ms u16 |
| 07 TEXT | 4 + n | n, UTF-8 |

Every chunk written starts with SYNC; another SYNC follows a dt that would not fit 16 bits.
When the bytes at a chunk's end are not the next SYNC, the chunk was cut short (power cut):
the decoder keeps its records up to the next SYNC and drops the one cut in half. After a
restart ticks go back, which the decoder takes as a new segment.

**Cost** (decision 261229-165547-79, `tools/sensorlog_bench.py`, four ANT+ sensors at 4 Hz):
802 KB per hour (about 5.6 MB for 7 hours; the four files hold about 20 hours). A record is a
few byte stores into the current buffer: no allocation (tests/mpy/test_sensorlog_flow.py). On
the MicroPython unix port (arm64 host) the receive path per page went from 16.0 to 18.1 µs;
not measured on the ESP32-S3.

**Writing.** Two 32 KB buffers outside the GC heap (`maps.arena.buffer`: PSRAM on the
device), taken the first time the log is switched on and kept. The task wakes every second,
adds HEALTH, and when 16 KB are buffered or the oldest record is 30 s old swaps the buffers and
appends the full one in 4 KB writes (open / append / close each), yielding between them; new
records go to the other buffer meanwhile. Before a chunk's first piece the file is rotated
when the chunk would take it past 4 MB (`sensors.slg` → `.1` → `.2` → `.3`, the oldest goes),
except while a download holds it. Ride end (`main._evlog_ride`), power-off
(`DeviceHAL.power_off_ready`), switching it off and a download write everything at once. A
full buffer drops records (counted in HEALTH); a failed write loses that chunk (counted) and
the next one is tried after 60 s.

**Reading it.** `tools/sensorlog.py FILES|DIR` (the pulled `c706/logs` or the downloaded files,
any order) prints per sensor the pages, rate, median interval and gaps over 1, 2 and 3 s (and a
1-2 / 2-3 / 3-4 / 4-5 / 5-10 / >10 s histogram), the UART and GC totals, and for every gap over
`--gap` (2.5 s) the records from 1 s before to 0.5 s after it, the other sensors' pages and
the UART frames during it, how close the other channels' pages sat to the missing channel's
expected slots (radio windows colliding), and a one-line reading: nRF silent, every ANT+
channel stopped, only this channel stopped while the UART and the others went on, pages
arrived but were discarded, UART errors, an event-loop stall or a long collection. It also
lists each sensor's pages by page number (count, longest interval) and every telemetry gap the
arbiter saw (power, cadence, HR), saying whether pages of the sensor arrived during it and
how many values the arbiter refused: pages arriving while power is stale point at the decoder
or the arbiter, not the radio.
`--dump [--from S --to S]` prints every record. `--coast` lists an ANT+ power meter's
coasts (runs of 3 s or more of pages 0x10, 0x11 or 0x12 with the event count still, or 0x10
with power 0), the cadence bytes in each and whether the byte was 0 after 3 s: the evidence
review finding 22d' waits for (decision 261230-231400-186).

**Getting it:** the Wi-Fi web app's Device tab (`/api/logs/sensors.slg` .. `sensors.3.slg`,
decision 261229-165547-81, [wifi-admin.md](wifi-admin.md)); `tools/bringup.py pull` (it copies
`c706/logs`). Not over the link protocol.

## Run-time counters

`c706.diag.perf` measures the running app in a normal boot, with no bench wrappers (added for
the GNSS stall of performance review L2, 2026-12-30). `C706:PERF` on the USB console
(`c706.main.maint_command`, allowed during a ride: it only reads counters) prints one line
`PERF {json}` for the window since the last query and starts the next window.

- **Loop lateness:** the first query starts a probe task that sleeps 10 ms and records how late
  it woke (`lag_p50`, `lag_p90`, `lag_max`, ms; the newest 2048 samples of the window). The
  probe stops by itself 10 minutes after the last query, so a unit with no host asking pays
  nothing.
- **Parsers:** `Gnss` and `NrfLink` keep `busy_us` (time `reader()` spent in `feed()`) and
  `busy_max_us`; `Gnss` also `line_max_us` (the longest single line in `process()`), `reads` and
  `read_bytes`. Two `ticks_us()` calls per UART read and per NMEA line, always on.
- **Also:** frames drawn, `gc_task` runs and its longest collection, `gc.mem_free()`, whether a
  ride repair thread runs (`app.repairing`).

`tools/perf_watch.py PORT --seconds 120 --every 5` resets the unit through the raw REPL, sends
nothing until the app is up (it boots from `c706_boot` as on a ride), then queries every 5 s,
prints the reports with the console lines and a summary, and leaves the app running.

## Hook points

All are wired (2026-12-28). They were checked in the code; 3 and 6 also ran in QEMU with real
panics, and none has run on a C706:

1. **Boot option**, `firmware/boards/MAGENE_C706/modules/c706_boot.py`: `_FLAG_DIAG = 0x02`,
   `request_diag()` sets it; `start()` clears it and runs `c706.diag.run(charge_cycle=True)`
   instead of the app (returns `"diag"`), right after the REPL-request branch. Its `except`
   branch around `device_main()` calls `_record(e, "device_main")`, which is
   `crashlog.record_exception(e, "app", where)`.
2. **Key at power-on**, `src/c706/hal/device.py`: `DIAG_KEY = 4`; `DeviceHAL._boot_key` takes
   key E held within `SAFE_WINDOW_MS` of the nRF answering and calls the module's
   `request_diag(hal)` (`c706_boot.request_diag()`, `power_off_ready()`, `machine.reset()`).
   `DeviceHAL.power_off_ready()` calls `crashlog.get().clean_shutdown()` before the unmount.
3. **App start**, `src/c706/main.py`: `device_main()` builds the HAL, then
   `crashlog.open_log(hal.storage_root, hal.clock, _log).boot()` (a failure is printed, the
   app still runs). `main()` calls `crashlog.install(loop)` when a log is open, and on the
   device starts `cl.monitor(...)` with the battery sampler. Tasks are not wrapped in
   `guard()`: the `Supervisor` in main.py writes a `task` record for every exception before
   restarting the task (architecture.md, "Tasks").
4. **Menu entry**, `src/c706/ui/settings.py` `selftest_prompt`: Menu > "Self-test (restarts)",
   refused during a ride, confirmed with C; it checks for `c706_boot.request_diag` first, then
   saves settings and calls `hal.power_off_ready()` before `c706.diag.request()`; "Not
   available in this build" without the hook.
5. **Raw reset reason**, `firmware/cmodules/c706sys/mod_c706sys.c` (power round):
   `c706sys.reset_reason()` plus `c706sys.RESET_NAMES` (same names as `crashlog.IDF_REASONS`,
   checked by `tests/test_power_log.py`). `crashlog.reset_cause()` uses it when present.
6. **Panic capture**, `firmware/cmodules/c706sys/` ("Native crashes" above). It is read by
   `crashlog.boot()` in hook 3.
7. **Giving up**, `c706_boot.start()`. After MAX_FAILS failed starts (Python exceptions or
   native crashes), and at the crash-loop power-off, `_note(msg)` calls
   `crashlog.note_fallback(msg)`.
8. **Non-fatal notes**, `src/c706/main.py`: `register_phone_services()` records "phone services
   unavailable: ..." (also in `app.phone_error`). `Watchdog.check()` records "watchdog: no UI
   frame for 10 s, feeds withheld" once per stall, before the 30 s task watchdog resets the
   unit. The Supervisor's `task` record and `_start_hal`'s notes were already there.

## Tests

`.venv/bin/python -m pytest tests/test_diag_*.py -q`: 36 tests, about 5 s (2026-12-28, arm64
host; the MicroPython test about 2 s of that).

- `test_diag_selftest.py`: the whole self-test against the simulator with an emulated owner
  (every step passes, facts: nRF 0.42.11, reason 4, battery every 300 ms, RTC offset 0, 5 Hz
  stream, 115200 baud and a fix, ANT+ scan and pages, three BLE devices, five keys and a
  250 ms repeat, touch targets, LCD answers); "no" and unanswered questions; non-interactive
  runs; a hanging step times out and the next ones run; the breadcrumb skip; a dead nRF and
  GNSS.
- `test_diag_capture.py`: nRF raw capture decoded on the host (key frame, power-on command);
  the cap; GNSS lines; ANT+ with the emulated AXS groupset and Quarq (page 2 button events,
  zero request out, 0xAC answer, calibration event, channel status); BLE adverts and GATT dumps
  of the emulated strap and power meter; printing without storage.
- `test_diag_crashlog.py`: wrap-around and reopen, torn record, rate limit and suppressed
  counts, boot causes and clean shutdown, traceback trimming, the flash store on a fake
  partition, RAM store, task deaths through `guard` and the loop handler, low memory.
- `test_diag_bringup.py`: flash refused without a backup, backup → verify → flash → restore
  on a 32 MB fake flash (vendor running from ota_1, restored), corrupt backup, another device,
  a flaky read and a third read, no two reads agreeing, `--full` restoring a clobbered
  coredump, `--everything` confirmation, raw REPL list / get / SHA / delete on an exec()
  stand-in, the self-test over the REPL with a stub, summary verdicts, `selftest --sim` end to
  end, crash log decoding, nRF frame names.
- `test_diag_mpy.py`: crash ring, taps, cap file, a short self-test on `NullHAL` with a
  scripted nRF and a timed-out step, under the MicroPython unix port.
- `test_crash_panic.py` (13 tests): the record layout, flags and version against
  `mod_c706sys.c`. Parsing a LoadProhibited, an abort with its text, a stage-1-only interrupt
  watchdog record and a task-watchdog record. Damaged and foreign records. `boot()` writing
  one `panic` record and clearing it (RAM store: kept). The give-up note and its panic going to
  the coredump ring and being imported once. Low internal RAM and the heartbeat's
  `ifree`/`imin`. The self-test's `crashlog` step with a waiting and a logged panic.
- `test_crash_boot.py`: c706_boot's give-up notes (after Python exceptions, after native
  crashes, at the crash-loop power-off; a failing crash log does not stop the policy); the
  watchdog stall note; the "phone services unavailable" note.
- `test_crash_bringup.py`: `bringup.py crashlog` printing a panic record, the matching ELF and
  the addr2line command; a non-matching ELF is flagged.
- `test_crash_mpy.py`: parse, `boot()`, `note_fallback()` and the flash import under the
  MicroPython unix port.
- `test_diag_evlog.py`: `main._log` and the hotspot's log feed the event log, lines from
  before it opened, a ride end and `DeviceHAL.power_off_ready()` writing it (with the repeat
  count), rotation held during a download, redaction, a failed write retried.
- `test_navlog.py` (17 tests) and `test_navigation_log_lines` in `tests/mpy/test_nav_flow.py`
  (MicroPython gate): the "nav:" lines of the real navigation core on the Oakham pack, word
  for word: a destination from each source, a search found, failed, refused and cancelled, no
  fix, previews, Go, Cancel by the rider and through the link's `nav.cancel` (whose replies
  and events are unchanged), an off-route episode with two re-routes and the arrival, three
  failed re-routes and the straight line, nothing to search with, re-routing off, a way back
  onto an imported route, a kept destination offered, dropped and continued; no line holds a
  position or a destination's name; the cap and its reset at a ride start; a log that raises
  leaves the guidance and the other listeners alone; through `main._evlog_nav` a whole trip is
  in `events.log` with no line folded.
- `tests/mpy/test_evlog_flow.py` (MicroPython gate and CPython): the line format and the
  flush policy, repeats summed up, rotation, a full buffer, and allocation budgets per
  logged line, per suppressed repeat and per idle tick.
- `test_sensorlog.py`: every record kind written and decoded, a full buffer, a power cut in
  the middle of a chunk, writes in 4 KB pieces with records arriving meanwhile and a cut-short
  write finished by `flush()`, rotation over four files (held during a download), the firmware
  path (nRF frames through `NrfLink` and `AntManager`: pages, statuses, channel events, a
  discarded page), reader statistics and a CRC error over the real reader, BLE notifications
  over the emulated radio, GC notes, telemetry lines, the setting through `App.set_setting`,
  and `tools/sensorlog.py` on a 60 s synthetic ride with a 4 s power gap (rates, histogram,
  the gap, its status 4, the other sensors and the verdict). `test_wifi_hotspot.py`: the
  download.
- `tests/mpy/test_sensorlog_flow.py` (MicroPython gate and CPython): records on the unix
  port's file system, rotation, no allocation per record, and the receive path allocating the
  same with the log attached.

QEMU (2026-12-28, MAGENE_C706_QEMU with a card). The driver lives outside the repo for now: it
calls `tools/qemu.py`'s `start_qemu` / `to_repl` / `RawRepl`, runs `c706sys.crash_test(kind,
0xC706)` at the REPL, waits for the reboot and the app start, then reads the ring.
- load, store, divzero, abort, assert and stack each gave a `panic` record on the card at
  the next start, with `reset: panic` (the reset hint survives QEMU's reset). The backtrace
  PCs were identical to the console's `Backtrace:` line every time. The task was `mp_task`, or
  `c706crash` for the stack overflow. The abort / assert / stack-overflow text was there, and
  `elf_match` was true.
- addr2line on the first PCs gave `c706sys_crash_test` (mod_c706sys.c:409), then
  `fun_builtin_2_call`, `mp_call_function_n_kw` and `mp_execute_bytecode`.
- Three panics without `mark_ok()` (the QEMU display never comes up) ended in c706_boot's
  give-up. The note and the waiting assert record went to the coredump ring, and the next app
  start imported both as `[flash]` records.
- intwdt: QEMU does not emulate the timer-group watchdogs, so nothing fires; machine.WDT
  does not fire either (docs/design/qemu.md).

## Not done / not verified

- Sensor debug log: not run on a C706. The per-page time and the eMMC write time of a 4 KB
  piece on the device are not measured; `any()` on the device's UART (bytes in the RX ring) is
  MicroPython's `UART.any()`, untested here.

- Nothing has run on a C706 or on any ESP32: `DiagHAL`, the I2C scan, `esp32.Partition` reads,
  `select.poll` on stdin in the raw REPL, the raw REPL timing over USB-Serial-JTAG, the port
  coming back after `machine.reset()`, esptool full-flash read time.
- The audio tone is not confirmed by an answer from the owner; no RTC write (command unknown),
  no Wi-Fi step.
- The hook points are wired but none has run on a C706. In QEMU (2026-12-28) the app's crash
  log was opened on the card and, without a card, on the coredump partition, and held the
  boot and the app's notes ([qemu.md](qemu.md)). Panics were captured as above. Untested: the
  brown-out, interrupt-watchdog and task-watchdog paths (QEMU fires none of them), the key-E
  start and the menu entry.
- Panic capture on silicon: whether a panic taken with the flash cache off (in a flash
  operation) still gets its stage-2 fields; whether both cores entering together for an
  interrupt watchdog record the offending core; and RTC slow memory keeping the record across
  a brown-out reset.
- Image size (2026-12-28): c706sys grew by about 2.0 KB of code and data (302 B of it IRAM),
  plus 312 B of RTC slow memory. Frozen crashlog / c706_boot / main grew by about 3.8 KB.
  The whole image went from 2,843,232 to 2,852,000 bytes, which includes other work in the
  tree at the same time.
- The self-test runs without the app, so the app's task watchdog is not armed: a step blocked
  inside C (an I2C or SD call that never returns) is only handled by reset + breadcrumb.
- ANT+ open test uses `pair()` / `forget()`; whether `forget()`'s close right after a short
  open upsets the nRF is unknown (the vendor closes only when re-pairing).
