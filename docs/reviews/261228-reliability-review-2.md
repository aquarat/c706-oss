# Reliability and data safety review, round 2 (2026-12-28)

Reviewer: review-reliability (agent), read-only. Working tree on commit 88374bb plus the
uncommitted stock-nRF and crash-log changes.

Scope: ways the device can lose a ride, corrupt data, hang, crash-loop or drain the battery
unexpectedly. Ride recording and recovery, the task supervisor and watchdog, start-up
degradation, the link protocol and sync, the Strava queue in the iOS app, settings writes, NVS
bonds, the shutdown path and the documented crash-loop policy of `c706_boot`.

Method: read `src/c706/record/`, `main.py`, `power.py`, `app.py`, `config.py`, `compat.py`,
`hal/`, `link/`, `ble/bonds.py`, `devices/nrf.py`, the ANT and GNSS readers, `ios/Packages`,
`c706_boot.py` and the vendored MicroPython sources the claims depend on
(`extmod/vfs_fat.c`, `vfs_fat_file.c`, `ports/esp32/main.c`, `machine_rtc.c`). Ran 80 existing
tests (`test_replay_fixes`, `test_replay_e2e`, `test_robust_supervision`, `test_robust_device`,
`test_link_engine`, `test_power_shutdown`, `test_record_fit`): all pass. Wrote ten probes
against the real modules on CPython and on the MicroPython unix port (`build/mpunix`); they are
in the reviewer's scratch directory, not in the repo, and their results are quoted below. The
crash-log code (`diag/crashlog.py`, `c706sys`) was not reviewed (in progress elsewhere);
`c706_boot` is reviewed as a policy only.

"Verified (run)" means a probe reproduced it; "verified (code)" means read only; "needs
hardware" means the code is as described and the effect depends on the unit.

## Summary

| Severity | Count | IDs |
|---|---|---|
| Blocker for the first hardware trial | 0 | |
| High | 3 | R1 to R3 |
| Medium | 9 | R4 to R12 |
| Low | 6 | R13 to R18 |

No blocker: nothing here stops a tethered first trial, and the degraded starts I tried (no
storage, read-only storage, `c706` being a file, truncated or wrong-typed JSON) all reach the
UI. R1 to R5 and R7 are worth doing before the unit is ridden. Three themes:

1. The clock. This firmware never writes the nRF RTC, so "the clock stepped during the ride"
   is the normal case for a ride started before the first fix, and that case rewrites the
   whole FIT file in place at the moment the ride is saved (R1, R9).
2. One bad byte or one exception reaches too far: a non-UTF-8 byte in a config file stops
   every start (R2), an exception in a frame callback takes the keys away (R4), an exception
   inside a FIT message write makes the rest of the file unreadable (R5).
3. Power-off and the crash-loop policy assume that the nRF cuts power and that failures
   come before the first frame (R3, R7).

## Findings

### High

**R1. Saving a ride whose clock stepped rewrites the whole file in place, and that is the
usual case because the RTC is never set.**

- Evidence: `record/recorder.py:546-559` (stop: `w.close()`, checkpoint removed, then
  `fit.retime(self.path, off)`, then the rename); `record/fit.py:345-403` (`retime` reads the
  whole file into `bytes`, copies it into a `bytearray`, walks every message in Python, then
  writes the whole buffer back through `open(path, "r+b")`); `hal/base.py:75-79` ("the RTC can
  be minutes off and cannot be written yet"); `NrfLink.set_rtc` (`devices/nrf.py:667`) has no
  caller; an RTC below the stock minimum is not a time source at all (`nrf.py:884-887`).
- Scenario: the unit has run only this firmware for a few days (a 20 ppm crystal is 1.7 s a
  day off; the recorder's slack is 2.5 s), or its battery once ran flat. The rider presses
  start before the first fix. The fix arrives, the clock steps, and at the end of a 5 h ride
  the save does a 520 KB read, a second 520 KB copy, a Python loop over 18,000 records and a
  520 KB in-place write, inside the key handler, with the asyncio loop blocked. The same code
  runs in the critical-battery shutdown (`power.py:505-518`), when the supply is weakest. A
  power cut or brown-out inside the rewrite leaves a `.part` that is half shifted.
- Verified (run): a 600 s ride with no clock until second 60, write cut half way through
  `retime`: the next start "recovers" `20000101-000000.fit` with a CRC that checks and a
  timestamp step of -835,343,999 s at record 305. No decoder will make a ride of it.
  The stall time and the heap behaviour of two file-sized blocks on a 12 h ride need
  hardware; the uncaught `MemoryError` (`recorder.py:557` catches `OSError`, `ValueError`,
  `IndexError`) would leave the ride as a `.part` that the full repair then also reads whole.
- Fix: (1) set the nRF RTC from GNSS or phone time when they differ by more than 2 s
  (`set_rtc` and its confirmation exist; add it to the self-test), so the step becomes rare;
  (2) make `retime` streaming and safe: copy to `<name>.fit.tmp` in 4 KB blocks while
  shifting, fsync, rename, remove the `.part`, one block per loop turn or in `_in_thread`;
  (3) write the pending offset into the checkpoint so an interrupted retime is redone
  rather than half applied (see R9).
- Status 2026-12-30: fixed. (1) landed in 5100280, and GNSS time is an integer now, so a
  lost fix no longer looks like a step (decision 261230-114500-119). (2) and (3): the
  correction is a streamed copy that is read back before it takes the file's place, with a
  journal in the checkpoint sidecar; it is put off to the next start in the critical-battery
  shutdown (decision 261230-124500-121; external review 03). It still runs on the UI task at
  Save; its time on the C706 is unmeasured.

**R2. A byte that is not UTF-8, or a read error, in any config file stops every start.**

- Evidence: `compat.py:274-283` (`read_text` catches `OSError` from `open` only; `f.read()`
  is unguarded); every loader calls it outside its `try`: `config.py:355-362` (settings,
  pages), `telemetry/profile.py:122`, `sensors/store.py:47`, `controls.py:337`,
  `devices/axs.py:158`, `devices/ant.py:1022`, `ble/central.py:462` (reached from
  `hal/device.py:233-239`, which catches `OSError` and `AttributeError`). The same call in
  `route/store.py:44` switches routes off for the session and in `link/store.py:137` makes
  every `ride.list` fail.
- Scenario: a forced reset during a write cross-links a cluster, or a sector goes bad, and
  `settings.json` now holds a few bytes of something else. `App()` raises `UnicodeError`,
  `c706_boot` counts three failed starts and stops in the REPL, then powers off after ten
  minutes. A reset repeats that. The rider cannot fix it without a computer, and the ride
  recorder never starts.
- Verified (run): six files (`settings`, `pages`, `profile`, `sensors`, `controls`,
  `drivetrain`) each stop `App()` on CPython with `UnicodeDecodeError`; the MicroPython 1.29
  unix build raises `UnicodeError` from `open(p).read()` on the same bytes. Truncated JSON,
  a JSON list, `null`, NUL bytes and wrong types in the same files do not stop `App()`.
- Fix: `read_text` returns `None` on `OSError` or `ValueError` from the read (one place).
  Then give `device_main` a last resort: if `App(hal)` raises, log it and build the app again
  with `storage_root` treated as absent for configuration (defaults in RAM, rides still
  recorded), with a banner "Settings unreadable: defaults in use".

**R3. After an intended power-off the ESP32 stays on in the REPL if the nRF does not cut
power.**

- Evidence: `app.py:658-666` (`powered_off = True`, then `power.shutdown`); `power.py:749-754`
  (the power-off frame twice, nothing checks the result); `c706_boot.py:304-306` ("app exited;
  REPL", `_to_repl()` without `crash_loop`); `c706_boot.py:163-174` (the timer then feeds the
  watchdog for ever; the 10 min power-off exists only after a crash loop). `nrf.py:602-607`:
  with the nRF in its loader the frame is not sent at all.
- Scenario: the power-off frame is from the C606 and the companion spec, not from our unit.
  If stock N74 1.156 ignores it in some state, or the frame is lost, the screen is dark, the
  GNSS is parked, storage is unmounted, and the ESP32 idles at 80 MHz until the cell is
  empty. To the rider the unit is off. The same may follow a power-off with a charger
  attached, if the nRF keeps the rail up.
- Also: `App.power_off()` calls `finish_ride(True)` unguarded (`app.py:659-660`). If the
  summary snapshot or screen raises, `powered_off` is never set and the unit cannot be
  switched off while a ride is on. `PowerPolicy.critical()` already guards the same call
  (`power.py:510-515`).
- Verified (code). Whether the nRF always cuts power needs hardware.
- Fix: when the app exits on purpose, `c706_boot` repeats the power-off frame every few
  seconds and, if the ESP is still running after 30 s without a USB host, enters deep sleep
  (the crash-loop `power_off()` already does both). With a USB host, keep the REPL. Guard
  `finish_ride` in `power_off()` as `critical()` does.

### Medium

**R4. One exception in a frame callback stalls the nRF reader, and the keys go with it.**

- Evidence: `devices/nrf.py:689-691` (`feed` calls `handle_frame` for each parsed frame with
  no `try`); `nrf.py:702-704` and `929-941` (ANT manager, key, hold and boot-key callbacks run
  inside it); `devices/ant.py:819-822` (`page_tap` and `decoder.page` unguarded);
  `main.py:89-123` (the Supervisor restarts the reader after 0.1 to 5 s and only resets the
  back-off after 60 s without a failure). The frames parsed after the failing one in the same
  chunk are dropped.
- Scenario: a decoder, a shift handler or the remote-control mapper raises on a page from one
  of the owner's sensors, four times a second. The reader spends its time in back-off, the
  8 KB ring can fill, and key presses, which travel in the same stream, are lost. The ride
  cannot be paused or ended and the unit cannot be switched off (the power key is an nRF
  frame too).
- Verified (run): with a frame handler that raises on a 4 Hz page and one key click a
  second, 2 of 60 clicks reached the app in a minute (17 reader restarts, longest gap 25 s);
  60 of 60 without it. I did not find a real trigger: 120,000 random and edge-value pages
  through `AntManager` and the decoders, and 60,000 mutated checksum-valid NMEA sentences
  through `Gnss.feed`, raised nothing on CPython. App-level callbacks, `MemoryError` and
  MicroPython-only differences are not covered by that.
- Fix: catch per frame in `NrfLink.feed` (count, rate-limited crash-log record, carry on),
  and around each callback list so one handler cannot starve the key handlers. Do the same
  per sentence in `Gnss.feed`. Keep the Supervisor for what is left.

**R5. An exception between a FIT message's header byte and its body makes the rest of the
file unreadable, and nothing reports it.**

- Evidence: `record/fit.py:188-196` (`write` emits the header byte, then calls `mesg.pack`
  and emits the body; a new definition is emitted in two steps too);
  `recorder.py:478-498` (`on_event` handles `OSError` only); `telemetry/ride.py:265-272`
  (`_emit` swallows every other exception into `ride.listener_error`, which only the replay
  harness reads).
- Scenario: one allocation fails while a record is packed late in a long ride (or a value of
  the wrong type reaches `pack`). The header byte is already in the buffer. Every later
  message is shifted by one byte. The recorder shows no error, the ride is saved as a normal
  `.fit`, and Strava rejects it.
- Verified (run): one `MemoryError` in `Mesg.pack` at record 100 of 300: `lost False, error
  None, write_errors 0`; our own `fit.scan` stops at record 100 with no session, and the
  reference decoder fails with an EOF error.
- Fix: in `Writer.write` pack first, then append header and body in one `extend` (same for a
  definition, setting `_local` only after it). In `Recorder.on_event` catch `Exception`,
  count it, write a crash-log record, and treat repeated failures like write errors so the
  "Not recording" alert shows.
- Status 2026-12-30: fixed. `Writer.write` packs first and takes back a message it could not
  add whole; the recorder counts every exception (`write_errors`, `dropped`), the save result
  is "partial" and five failures in a row raise the alert (external review 02, decision
  261230-121500-120). No crash-log record is written: the exception still reaches
  `ride.listener_error`.

**R6. `atomic_write` is remove-then-rename on the eMMC, and no loader looks at the temp
file.**

- Evidence: `compat.py:231-239`, `258-271` (the docstring says "either the old file or the new
  one"); MicroPython `extmod/vfs_fat.c:247-253` (`f_rename`, on `FR_EXIST` remove the
  destination and rename again). `config.py:9-10` knows about the remove.
- Scenario: a cut between the remove and the second rename leaves only `<name>.json.tmp`
  (complete and synced). The next start finds no file and uses defaults for whichever one was
  being saved: settings (first-run setup again), pages, paired sensors, the rider profile
  (FTP, zones, wheel), or the ride index (every ride unsynced). The window is a few
  milliseconds per save, but saves happen at power-off and on every `ride.ack`.
- Verified (code, vendored source).
- Fix: in `read_text` (or one `load_json` helper) fall back to `<path>.tmp` when `<path>` is
  missing and the temp file parses, and finish the rename. Correct the docstring.

**R7. The crash-loop policy only counts failures before the first frame.**

- Evidence: `main.py:376-392` (`mark_ok` after the first full render); `c706_boot.py:93-97`
  (clears the count), `273`, `285-292` (only Python exceptions take the `FRESH_FAIL_MS`
  path); `main.py:575-586` (the watchdog is armed after `hal.start()` returned). Brown-out
  resets are logged and nothing else (`diag/crashlog.py`).
- Scenario A: something faults a few seconds after the first frame on every start: a NimBLE
  assert when the bonded phone reconnects, a panic in a C path, a brown-out when the
  backlight and radios load a tired cell. Each start draws a frame, clears the count and
  resets again, without limit, until the cell is deeply discharged. The low-voltage shutdown
  needs 30 s of samples and never gets them.
- Scenario B: a hang before `hal.start()` returns (card mount, panel, `App()`): no watchdog
  is armed yet, so the unit sits with a blank screen until the battery is empty.
- Verified (code). In progress by another agent; reviewed as documented.
- Fix: clear the count only after 60 s of uptime (the constant exists). Count watchdog,
  panic and brown-out resets from `c706sys.reset_reason()`; after two brown-outs in a row
  power off instead of starting. Arm a 60 s watchdog in `c706_boot.start()` before the import
  and let the app re-arm it. On the third failure start once in a safe mode (default
  settings and pages, no BLE, no map) before giving up to the REPL.
- Status (2026-12-30, external review fixes): scenario A's first part is done: `mark_ok()`
  clears the count only after 60 s of running, and a run that ends on purpose clears it
  (finding 25e). Counting reset reasons, the early watchdog and the safe mode: open.

**R8. A full eMMC loses the rest of the ride, and nothing ever frees space.**

- Evidence: `recorder.py:46`, `484-498` (64 KB of pending messages, about 37 min at 29 bytes
  a second, then the file is given up); `507-519` (a new file every 30 s);
  `fit.py:172-181` (`Writer.__init__` opens, then writes the header; on failure the handle is
  not closed); `app.py:647-652` (one warning, at ride start, below 16 MB). No code deletes
  rides: `ride.del` is not used by the app and there is no history screen.
- Scenario: the volume fills two hours into a ride. From then on everything is lost; at the
  stop the pending buffer is dropped as well. `tests/test_replay_fixes.py:77-99` shows this
  is the designed result (10 to 20 of 200 records kept).
- Verified (run, MicroPython unix port on a full FAT volume): `open(name, "wb")` succeeds,
  the 14-byte header write fails with ENOSPC, and the empty `.fit.part` stays: one more
  every 30 s (360 in three hours), each to be scanned and removed at the next start.
- Fix: at ride start and on the first ENOSPC, free space by deleting the oldest rides marked
  synced in `rides/index.json`, then `power.1.csv` and old captures, down to a floor (say
  64 MB); say so in a banner. Close the file in `Writer.__init__` on failure and remove the
  empty `.part`. Repeat the free-space check every few minutes during a ride.
- Status 2026-12-30: `Writer.__init__` closes the handle and removes the empty `.part`; the
  end of such a ride is "Ride not saved", or "Ride saved with gaps" / "Ride not finished" with
  what was kept (decision 261230-121500-120). Freeing space is open.

**R9. Recovered rides keep the wrong clock, and session and lap start times are wrong after
a clock step.**

- Evidence: `recorder.py:580-585` (the checkpoint has no clock offset), `913-936` (`repair`
  never calls `retime`); `recorder.py:205`, `233` (`start_time` comes from `Acc.start_utc`,
  which is clock time, while every other timestamp is on the file's timeline, and `retime`
  then shifts both by the same offset).
- Verified (run): (a) no clock at start, time arrives at 60 s, power cut: recovered as
  `20000101-000000.fit`, first record in 2000; with an RTC 90 s slow the file stays 90 s off.
  (b) same rides ended normally: no clock at start gives a session `start_time` equal to
  the end of the ride and lap `start_time` values 835,344,000 s in the future for every lap
  begun after the step; an RTC 90 s slow gives laps that start 90 s late.
- Scenario: every ride started before the first fix on a unit whose RTC is off or unset
  (R1). Lap tables are shifted; a recovered ride lands in the year 2000, and a second one
  with the same start second may be refused by Strava as a duplicate.
- Fix: the recorder keeps its own timeline value at the start of the ride and of each lap
  and writes those; the checkpoint carries the current clock offset and `repair` applies it.
- Status 2026-12-30: (b) is fixed: session and lap start times come from the recorder's
  timeline (external review 21a, 21b). (a) is open: a ride cut by a power loss after its clock
  stepped is recovered on its old timeline; only a correction that was due at Save is
  journaled (decision 261230-124500-121).

**R10. A UI that fails on every frame cannot be told to power off or end the ride.**

- Evidence: `main.py:134-150` (`ui_restart` clears `app.popup` from the second failure in a
  row); `app.py:889-908` (input is handled before the render that fails);
  `power.py:530-533` (the auto-off warning is a popup: "cancelled" when it is gone);
  `mod_lcd.c:202` (after one transfer timeout `lcd.flush` raises for ever).
- Scenario: the LCD bus dies mid-ride. Recording goes on, which is right. But "Power off"
  and "End ride" are popups, cleared at the next restart five seconds later, before they can
  be confirmed; auto power-off is cancelled the same way. The watchdog is fed (frames
  count, back-off counts). The unit runs until the battery is critical.
- Verified (code).
- Fix: after three failed frames with `OSError` from the flush, mark the display not ready
  (the app then skips flushes instead of raising) and retry `lcd.init()` with the existing
  back-off; keep popups; let a 5 s hold of A save the ride and power off without a popup.

**R11. iOS: an unreadable ride index silently moves the store to a temporary folder; one
failing ride blocks the sync of all later ones.**

- Evidence: `ios/C706App/AppModel.swift:56-57` (`try? RideStore(dir) ?? try! RideStore(tmp)`);
  `RideStore.swift:85-92` (any decode error throws from `init`; `RideRecord` uses synthesised
  `Codable`, so a later non-optional field makes old indexes undecodable);
  `SyncEngine.swift:77-81`, `95-99`, `113` (only "recording" and "not found" are skipped;
  any other error, including `crc mismatch` on the "stored before" ack, ends the sync).
- Scenario A: an app update adds a field, or the index is damaged. The app starts with an
  empty list, forgets the pending Strava uploads, downloads rides into a folder iOS may
  purge, and acknowledges them. The device now says "synced" for rides whose only other
  copy can vanish. The device file is still there (`ride.del` is unused), but it is no
  longer offered.
- Scenario B: one old ride answers `io` or `crc mismatch` on every connection. Rides are
  taken oldest first, so no newer ride ever reaches the phone.
- Verified (code). The Strava queue itself reads well: a lost response leads to a duplicate
  answer that is treated as done, processing uploads are polled and not re-sent, rejected
  files wait for "Upload again", and state is saved after every step.
- Fix: decode the index tolerantly (per-record `try`, optional fields with defaults, move a
  bad file aside as `index.bad`), rebuild missing records from the FIT files in the folder,
  and never acknowledge from a store outside Application Support. In `syncRide` catch
  `LinkError.device` per ride, record it in `skipped`, and continue.

**R12. MicroPython erases the vendor's `nvs` partition when it cannot initialise it.**

- Evidence: `firmware/micropython/ports/esp32/main.c:245-249` (`nvs_flash_init()`; on
  `NO_FREE_PAGES` or `NEW_VERSION_FOUND`, `nvs_flash_erase()`); decision 261228-181031-05
  says we use the vendor's `nvs` for bonds and that its data is in the backup, not that the
  first boot may erase it. `ble/bonds.py:68-73`, `170-179`: a failed save (NVS full, blob over
  4096 bytes) only increments `save_errors`.
- Scenario: the vendor's 16 KB NVS has no free page for IDF 5.4.2. Our first boot erases it:
  the vendor's `Res1Page11` configuration blob (byte 3 is the hardware variant,
  `c606-oss-HARDWARE.md:423`) is gone, and "one otadata write to go back" no longer restores
  the unit; the `nvs` image from the backup is needed too. Separately: a bond that could not
  be saved is lost at the next reset, the phone still believes it is bonded, and reconnects
  fail until the rider removes the device on the phone.
- Verified (code). Whether either happens needs hardware.
- Fix: remove the erase for this board (a board hook or a small patch: log and run without
  NVS), and note in the bring-up guide to compare the `nvs` partition with the backup after
  the first boot. Show a banner when a bond save fails.

### Low

**R13. Tick references older than 6.2 days go negative.** `hal/device.py:280-300`: the
boot-key handler stays registered and its window test is `ticks_diff(now, alive_ms) > 3000`;
between 6.2 and 12.4 days of uptime that is false again, so the first hold of B (the
backlight gesture) resets into the REPL and a hold of E into the self-test.
`power.py:525-527`: `last_input` and `last_move` wrap the same way, so auto power-off stops
working for six days. Uptime that long happens on a charger, where auto-off is disabled.
Verified (code). Fix: latch `_boot_key_done` when the window has passed; use
`compat.Monotonic` for long-lived references.

**R14. Remaining unguarded start-up paths.** `main.py:486-507` catches `OSError` only, but
`lcd.init()` can raise `MemoryError` (`mod_lcd.c:129`), which ends the app and counts as a
failed start. `hal/device.py:278` and `touch_axs.py:111`: an `OSError` from `esd_enable()`
leaves touch dead for the session. `hal/device.py:265-272`: the panel reset frame is sent
once, when the nRF answers or after 1.5 s without an answer, and is not repeated when the
link comes alive later; if the nRF ignores it before the exchange the screen stays dark
(needs hardware). `devices/gnss.py:1062-1072`: the reader is an unsupervised child task of
`run()`; if it dies, `run()` keeps sleeping and GNSS stays dead until a reset. Fix: catch
`Exception` in `_start_hal`, redo the panel reset on the first accepted reason, supervise the
GNSS reader directly.

Status (2026-12-30, external review fixes): the GNSS reader part is fixed in
`devices/gnss.py`: `reader()` and `feed()` catch, count and log an exception and carry on
(a read error costs the bytes in hand, a parse error one sentence, the per-sentence catch
of R4 for this reader), and `run()` starts the reader again if its task ends
(`tests/test_gnss_reader.py`, external review 261230 finding 07a). `_start_hal` catches any
exception from `hal.start()` (finding 25a), and a touch controller that missed its first
probe is probed again (25f). The panel reset when the nRF answers late is open.

**R15. Repair edge cases.** `recorder.py:1014-1024`: a `.part` whose header cannot be read
and that has no checkpoint is deleted, whatever its size; rename it to `.bad` instead.
`_repair_full` reads the whole file and copies its body (two file-sized blocks); a
`MemoryError` is logged and the file is tried again at every start, never listed for sync.
`main.py:265-286`: an exception other than `OSError`, `ValueError`, `IndexError` or
`MemoryError` ends the repair task, and since files are taken in name order the same file
blocks all later ones at every start. `finish_ride(False)` after a failed stop leaves a
`.part`, so a discarded ride comes back as "Ride recovered". Verified (code). Fix: stream
the full repair in blocks; catch `Exception` per file; remove the `.part` on discard.
Status 2026-12-30: the discard part is fixed (`Recorder.discard()`, external review 10a and
10b, decision 261230-121500-120). A `.part` with an unreadable header and more than 4 KB is
kept as `.fit.bad`; `repair_steps` catches every exception but `MemoryError` per file; a file
kept unrepaired is announced ("Ride not recovered", external review 25h). Open: the full
repair still reads the whole file into memory.

**R16. Link details.** `link/store.py:278-305`: `ride.ack` and `ride.del` accept a missing
`crc32`, so a client can mark a ride synced, then delete it, without proving it has the
bytes; require the CRC for both (the iOS app sends it). `link/engine.py:391-396`: `ride.del`
aborts a transfer of that ride in the calling session only; with a BLE and a TCP session the
other one keeps reading a deleted file (FatFs is built with `FF_FS_LOCK 0`). The phone-link
tasks from `register_phone_services` run unsupervised (`main.py:570-571`): one exception
ends sync until a reset. Verified (code).

**R17. A reset during a ride still ends the ride.** UX review M7 is open: the cut-off file
is repaired and "Ride recovered" is shown, but the ride is not continued, so a watchdog reset
at hour three gives two activities. The checkpoint already holds the accumulators needed to
continue.

**R18. No memory figures are kept.** `c7rt.heap()` exists, but neither `power.csv` nor the
crash-log monitor records free heap or the largest free block, and the 24 h soak runs on
CPython. A slow leak or fragmentation on the device would first show as R1 or R5. Fix: add
`gc.mem_free()` and `c7rt.heap()` to the power log line.

## Earlier findings in this area

| Finding | State now |
|---|---|
| Performance H1 (repair before the first screen) | Fixed: checkpoints, background thread. The full-scan fallback still reads the whole file (R15). |
| Performance H4 (no task supervision) | Fixed. Gap: per-frame isolation in the readers (R4). |
| Performance L7 (fsync and eMMC latency unmeasured) | Open, needs hardware. The sync still runs in the stats task every 10 s. |
| UX H1 (failed recording silent) | Fixed for `OSError`. Other exceptions are still silent (R5). 2026-12-30: counted too, and the end of the ride is worded from a save result read back from the file (decision 261230-121500-120). |
| UX M7 (reset mid-ride ends the ride) | Open (R17). |
| Battery M5 (crash fallback leaves the unit on) | Fixed for the crash loop. Open for the intended power-off (R3) and for resets after the first frame (R7). |
| Battery H4 (low-battery shutdown) | Fixed. It depends on 30 s of uptime, which a brown-out loop does not give (R7). |

## What the tests cover, and what they do not

Covered and passing: a torn append at a power cut and repair from the checkpoint; repair
without a checkpoint; transient write errors and the RAM cap; partial writes; clock steps
forward and back with a normal stop; laps and pauses in recovered files; supervisor back-off,
watchdog feed rules, repair in steps and in a thread, start with a failed `hal.start`; link
ack and delete with CRC, resume after a dropped link, delete during a transfer in the same
session, index rebuild, no storage; shutdown order.

Not covered:

- A power cut during the stop sequence: inside `retime`, between `close` and the rename,
  during an in-place tail repair, during `_copy_prefix`.
- A clock step followed by a power cut (R9), and `start_time` of sessions and laps after a
  step.
- A cut between the remove and the rename of `atomic_write`; a leftover `.tmp`.
- Config files with invalid UTF-8 or read errors (R2); `main()` end to end with
  `storage_root` None (the app-level probe passes, `main()` was not run that way).
- An exception in a frame, key or shift callback under the Supervisor (R4); an exception
  inside `Writer.write` (R5).
- A really full FAT volume (the fault injector fails `open`; FatFs fails the first write).
- The app exiting with the nRF still powering the ESP32 (R3); resets after `mark_ok` (R7).
- Uptime past the tick wrap (R13). Heap behaviour on MicroPython over hours (R18).
- The iOS store with an old or damaged index; a sync where one ride fails every time (R11).

## Needs hardware to confirm

1. The nRF cuts power on `E2 02 00 00 00 00 00 00` in every state, with and without a cable (R3).
2. The RTC set frame is accepted and reported back, and the drift per day (R1).
3. Time and peak heap of `retime` and of a full repair on a 5 h file; eMMC sync latency.
4. `nvs_flash_init()` on the vendor partition; the size of a bond blob with a phone (R12).
5. The panel reset when the nRF answers late (R14).
6. Brown-out behaviour near empty: reset reason, whether the first frame is reached (R7).
7. Whether the eMMC keeps sector writes whole across a power cut; recovery assumes it does.

## Good as is

- The `.part` plus two-slot checkpoint design holds up: reading it through, an interrupted
  tail repair, a torn checkpoint and a repeated repair lose no records. Checkpoints are
  written only when nothing is pending, so offset and CRC always describe synced bytes.
- Failed appends keep their messages and retry; a partial write is a prefix of whole
  messages and repair accepts it.
- A ride is deleted over the link only when acknowledged or forced, a live ride is refused,
  and the phone acknowledges only after an atomic write and a size and CRC check.
- Start-up without storage, with read-only storage and with malformed JSON reaches the UI
  with defaults; the recorder says "Ride not saved" with the reason.
- The parsers are hard to upset: 180,000 fuzzed ANT+ pages and NMEA sentences raised nothing.
- The critical-battery path saves the ride before any UI work.
