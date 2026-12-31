# External review triage (2026-12-30)

Reviewer: a triage agent with seven sub-agents, asked by the owner to check an outside report
against the code. The report, "C706 can silently lose a ride", is an outside written report,
made after reading the repository and running its own probes on `integration` at 9459ba1. It is treated here as 32 numbered findings holding 133
separate claims, not as fact. This triage is against `integration` at bf51e54 (seven commits
later: the map tile cache fix 8cbf250, lower map density 46ea1c3, the music page button fix).

Method: each claim was located in the code at bf51e54, then run where the host allows it: CPython
with the simulator HAL and the test helpers (`sim/replay_faults.py`, `sim/replay_check.py` with
fitdecode, `tests/test_ui_helpers.py`), the MicroPython unix port (single-precision floats, as on
the ESP32) and the host C library. The report's own inputs were used where it gives them. The
rest was read: all Swift (no Swift toolchain on this host), the device-only C (`mod_c7map.c`,
`mod_lcd.c`) and `c706_boot.py` paths that need the unit. Nothing ran on a C706 or an iPhone.
The probe scripts are in the triage session's scratch directory, not in the repo; what is worth
keeping is in `tests/test_triage_*.py`.

"Confirmed (reproduced)" means a probe or test showed it; "confirmed (by reading)" means the
code is as described; "needs hardware" means the effect depends on the unit. Line numbers are
at bf51e54. Paths without a directory are under `src/c706/`.

## Verdict

**Most of the report holds; its headline and its release call are stronger than the evidence.**

- 104 of the 133 claims are confirmed (77 reproduced, 27 by reading), 9 are partly right, 17
  describe recorded design, 2 are wrong and 1 was fixed after the report's commit. The report's
  figures were matched exactly in many reproductions. It is a good review: about three quarters
  of what it confirmed is new to the project.
- **"Can silently lose a ride" is overstated.** No claim reproduces as a lost ride in ordinary
  riding. Every loss path needs a fault first: storage that fails and comes back at the moment
  of Save (01), an exception inside the FIT writer (02), a failed in-place rewrite at Save (03),
  a hand-edited profile (08), or a Bluetooth sensor whose link stays up while it sends nothing
  with the wheel turning (06). While storage is failing the rider is told: a lasting "Not
  recording: storage error" alert with a sound and a struck record mark. The report's "Preserve
  what works" paragraph also checks out (pause, a 25 s write outage and a power cut lose
  nothing), which agrees with the owner's long ride that recorded and synced.
- **What is true in the headline:** after such a fault the unit can say "Ride saved" over a file
  with no records (01a, 08c), over a file an independent FIT reader refuses (02, 03), and at a
  critical-battery shutdown whatever happened (04a). The message is not checked against the
  file. That is cheap to fix and worth fixing first.
- **Is "hold the next rider release" justified?** Not as a stop on the owner's own riding, and
  not for three of the report's fourteen "release blockers": the map worker (12) is memory-safe
  apart from one allocation check, the phone index (13) leaves the ride on the device, and the
  Strava queue (14) is not in the current build. It is justified in a narrow form before the
  firmware goes to another rider: steps 1 to 4 of the fix order below (GNSS time as an integer,
  a save result that can be trusted, a FIT writer that cannot shift its own file, a clock
  correction that keeps the original). Those are three small changes and one medium one.
- **The most likely fault in real riding was not on the report's blocker list.** The GNSS parser
  handed the clock a float; in single precision that is today's date in 128 s steps, so on the
  unit GNSS time, the nRF RTC set from it and ride timestamps can be up to 64 s off, and a ride
  that loses its fix before Save gets a needless whole-file rewrite (the path of finding 03).
  The report listed it under 21 as "float precision simulated"; it reproduces on the real
  single-precision runtime (21d). The fix is one line and one test expectation, step 1 below;
  whether the unit shows it needs one look at the clock field or a FIT file from the C706.
- About 25 of the confirmed claims repeat findings of the internal reviews of 2026-12-28 (or
  roadmap items) that are still open (reliability R1, R5, R7, R9, R10, R11, R14, R16; UX 2 U2 to U4, U7, U8, U14;
  first-flash F4, F9; hardware/software HS2, HS3, HS9). The report cites none of them.

## Counts

| Classification | Claims |
|---|---|
| Confirmed (reproduced) | 77 |
| Confirmed (by reading) | 27 |
| Partly right | 9 |
| Not reproducible or incorrect | 2 |
| Already fixed | 1 (27b, commit 8cbf250) |
| By design (decision or design doc) | 17 |
| Total | 133 |

Of the 113 confirmed or partly right claims, 20 concern ride data (lost, at risk or
misreported), 2 safety-relevant alerts (both radar), 30 wrong numbers and 56 annoyances
(battery drain included); the other 5 are a trigger, a privacy matter, a part of another claim
and two with nothing to fix.

## Recommended fix order

Sizes: S under a day, M a few days, L more. Each step names the claims it closes; their tests
are in the tables under "Findings".

1. **GNSS time as an integer (S).** `devices/gnss.py` `_rmc`: build the epoch as
   `days * 86400 + int(tod)`, so the clock, the nRF RTC set from it and the FIT timeline get
   whole seconds, as `hal.clock.utc()` is documented to return (architecture.md, "Telemetry
   model"). `tests/test_devices_gnss.py::test_rmc_time_sets_utc_clock_and_southern_western_hemisphere`
   expects the half second of `095853.50` in the `utc` channel and has to change with it.
   Closes 21d and removes the needless rewrite that exposes 03. **Done** on branch
   `fix-ride-file` (decision 261230-114500-119; the owner accepts GNSS time without a fraction
   of a second).
2. **A save result that is true (S).** The recorder reports how many records reached the file
   and whether close and the clock correction succeeded; `App.finish_ride` and
   `PowerPolicy.critical` word the summary and the banner from that ("Ride saved", "Ride saved
   with gaps", "Ride not saved"). No file is opened by the end-of-ride lap. Closes 01a, 02b,
   03b, 04a, 08c. Files: `record/recorder.py`, `app.py`, `power.py`, `ui/pages/summary.py`.
   **Done** on branch `fix-ride-file` (decision 261230-121500-120): `Recorder.result`, read
   back with `fit.check`; also 10a and 10b (discard before the stop), and the result in the
   history and the link rows (`gaps`). The save note (message 0xFF06) that carries `gaps`
   was reviewed for import compatibility on branch ride-merge (decision 261230-135300-145):
   it stays in a partial part, because no standard FIT field says it where the file's end is
   read; a merged file has none (timer events mark the gap, totals from the records). Import
   of either into Strava and Garmin Connect is untested.
3. **FIT writer packs before it commits (S).** `Writer.write` builds the whole message, then
   adds the header byte, size and CRC; the recorder's listener counts every exception, not only
   `OSError`. Closes 02a (reliability R5). Files: `record/fit.py`, `record/recorder.py`.
   **Done** on branch `fix-ride-file`: a message is in the buffer whole or not at all; five
   failed messages in a row raise the "Not recording" alert.
4. **Clock correction into a second file (M).** `fit.retime` streams to `<name>.tmp`, checks it,
   then replaces; an error keeps the original; no correction in the critical-battery shutdown.
   Closes 03a, 03c (the rest of reliability R1). Files: `record/fit.py`, `record/recorder.py`,
   `power.py`. **Done** on branch `fix-ride-file` (decision 261230-124500-121): the copy is
   `<name>.fit.new`, read back before the rename; a journal in the checkpoint sidecar lets the
   next start finish or repeat it; `power.py` is not changed (the app tells the recorder).
5. **Silent Bluetooth sensors (S to M).** A zero inferred from silence does not renew its hold
   on a source and does not auto-pause a ride while GNSS or another sensor shows movement.
   Closes 06a, 06b. Files: `ble/csc.py`, `ble/cps.py`, `sensors/arbiter.py`,
   `telemetry/ride.py`. **Done** on branch `fix-sensors-alerts` (decision 261230-114800-122).
6. **Radar decoder and tone (S).** Age each page half, clear range and speed with the last
   vehicle, retry the fast tone after the 2 s gap. Closes 05a, 05b, 05d. The byte layout still
   needs a capture from a real radar. Files: `devices/ant_profiles.py`, `devices/ant.py`,
   `ui/radar.py`. **Done** on branch `fix-sensors-alerts` (decision 261230-115800-123).
7. **GNSS reader and stale positions (S).** Guard and supervise the reader loop; route fields
   end with the fix; arrival needs two distinct fixes. Closes 07a to 07c. Files:
   `devices/gnss.py`, `route/nav.py`, `app.py`. **Done** on branch `fix-sensors-alerts`
   (decision 261230-115800-123).
8. **Numbers, one small change each (S each, about two days together):** auto-pause switched
   off while auto-paused (09a); wheel gaps and refused spikes (19a, 19b); lap and session start
   times, a small step back, the repair's elapsed second (21a, 21b, 21c, 21e); loss
   announcements, grade without altitude, crank-torque cadence (22a to 22d); finite profile
   values (08a, 25b); the live climb's cursor and a climb that ends with the route (18a, 18b);
   the critical-battery counters (04c, 04g); Discard removes the part file too (10b).
   **Done**, but for 22d (open, the owner's; *done 2026-12-30 on branch `last-three`, see
   the note at 22d*): 21a to 21e and 10b on branch `fix-ride-file`,
   the others on branch `fix-sensors-alerts` (wheel gaps: decision 261230-121200-124; 08a and
   25b on both, the wider check kept).
9. **Start-up, shutdown and idle (S each):** `MemoryError` at `hal.start` (25a), a failure soon
   after the first frame still counted (25e), touch retried after a failed first probe (25f),
   failed repairs shown (25h), shutdown waits for a repair (11a), a forgotten confirmation or
   USB maintenance still powers off (29a, 30e), every ANT+ channel closed (30b), the map
   worker's allocation check and drain (12a, 12b), `open_packs` (27a'), the hotspot's transfer
   slot and idle timer (31a, 31b), the cold checksum (28c), and `tools/test.sh` building the
   unix port before pytest (see "The report's other sections"). **Done**: 25h, 11a, 28c and
   `tools/test.sh` on branch `fix-ride-file`, the others on branch `fix-sensors-alerts`.
10. **Needs a design decision or belongs with other work (M each):** one ride identity across
   reopened files and partial status in history (01b, 01c: **decided by the owner 2026-12-30
   and built** on branch ride-merge: the files stay separate and Menu > Rides merges them,
   decisions 261230-135000-142 and 261230-135100-143); the matcher on a slow way back and
   progress across a restart (15a, 15b: with the routing design); route import checks and
   elevation through simplification (16, 17); per-sensor wheel size (19c); time-weighted work
   and zone time (20b); End ride from an auto-pause (09b, with UX 2 U2); the banner over the
   radar strip (05f). Branch `xfail-cleanup` (2026-12-30): 16b, 16c, 16f, 17a, 17b, 19c
   (decision 261230-220000-173) and 20b (decision 261230-220100-174) built; 16g left for the
   owner.
11. **iOS (S each, when the app is next built):** finite background task and sync on foreground
    (32a, 32b), Forget (32d), the unreadable index (13a, 13b: reliability R11); the Strava queue
    bound to an athlete before the client ships (14a).
12. **On the bench:** power removal after a charger start (30a: HS2, F4; the charge mode is
    not built, owner's decision 261230-135200-144, so the bench now measures what such a ride
    loses), GNSS parking (30c),
    power-off with a dead LCD bus (11b), a hang before the watchdog (25d), and 21d on the real
    build (the clock field against a watch, before and after its fix).

## One-line fixes made on this branch

The task allowed a one-line, obviously safe fix. Two were made, in a commit of their own after
the triage commit; their tests carry no xfail mark.

| Finding | Fix | Test |
|---|---|---|
| 20a | `telemetry/ride.py` `Ride.start()`: a new normalised-power ring per ride | `test_triage_ride.py::test_normalised_power_starts_clean_on_the_second_ride` |
| 24e | `telemetry/profile.py` `_check`: a negative `tz_min` is kept | `test_triage_ui.py::test_negative_time_zone_survives_a_reload` |

Tried and taken out again: 21d (`devices/gnss.py:750`, `+ int(tod)`). It makes both 21d tests
pass, on CPython and on the unix port, but an existing test pins the fractional second in the
`utc` channel, so it is not "obviously safe" without the owner (step 1 above).

After the owner's go-ahead ("you can go ahead with all fixes as you see fit") eight of the
eleven below were applied on branch `fix-sensors-alerts`: 18a, 22a, 04g (in `_battery`, not in
`critical()`), 25a, 27a', 12b, 31b and 11b. Not applied there: 22d (the owner's "don't
change the way the power meter behaves"), 16b (with the routing design) and 32d (iOS).
*Note, 2026-12-30: that sentence of the owner's was about negative power on the power bar
only, not a rule for power meters (decision 261230-231200-184); 22d is fixed on branch
`last-three` (decision 261230-231300-185).*

Seen and left for the owner (each one or two lines, each changes a behaviour or touches C):
`route/live.py:61,83` reset `_i` with `_k` (18a); `ui/alerts.py:258` treat "connecting" as lost
(22a); `devices/ant_profiles.py:441` publish the 0x12 page's cadence byte (22d);
`power.py` `critical()` set `off_at` before `notify` (04g); `main.py` `_start_hal` catch
`Exception` (25a); `ui/pages/map.py:113` add `MemoryError` (27a'); `maps/view.py:640-641` call
`self.cancel()` (12b); `wifi/api.py:275` guard the transfer slot (31b); `route/geo.py:33` refuse
an empty coordinate (16b); `mod_lcd.c` `lcd_display` return when `s_dead` (11b);
`BLELink.swift` `forget()` clear `wanted` (32d).

## Findings

Columns: classification (R reproduced, C confirmed by reading, P partly right, D by design,
X not reproducible or incorrect, F already fixed); severity (loss: ride data loss, alert:
safety-relevant alert, numbers: wrong numbers, annoy: annoyance); likelihood in real riding;
effort. Tests are in `tests/test_triage_<file>.py`, named by file below. A table gets a
**Status** column once one of its findings is fixed; a row without a status is open. A status
names the branch of its fix where a table holds fixes from both branches (04, 08, 11, 25, 30);
one that names none is from `fix-ride-file` in tables 01 to 03, 10, 21 and 28 and from
`fix-sensors-alerts` in the others.

### Release blockers in the report (01 to 14)

**01. Reopening storage can invent a successful ride.** Tests in `recorder`.

| ID | Claim | Class | Evidence | Severity | Likelihood | Effort | Status |
|---|---|---|---|---|---|---|---|
| 01a | The end-of-ride lap reopens a missing writer; the file has no records and full totals; Save says "Ride saved" | R | `record/recorder.py:504-519, 627-628, 538-561`; `app.py:689-696` (title from `last_path` only). Probe through `App.finish_ride`: 0 records, 0 laps, session 112 m / 15 s. `test_ride_without_a_record_is_not_called_saved` | loss (already lost to the fault; the defect is the message) | low: storage must fail and work again exactly at Save | S | **Fixed** (branch fix-ride-file, decision 261230-121500-120): no file is opened by the end-of-ride lap; the save result is read back from the file, so this ride ends "Ride not saved" |
| 01b | A retry mid-ride saves part of the ride and reports it complete | R | Outage 0 to 30 s of 100 s: 40 records, session 100 s / 792 m, `write_errors` 0, `lost` False. Whole-ride totals are in `docs/design/telemetry.md:158-161`. `test_reopened_file_keeps_the_rides_error_count` | numbers | low: a transient eMMC fault | M | **Fixed in part** (decision 261230-121500-120): the ride's failed-write count carries on into the new file, the result is "partial" ("Ride saved with gaps", what was recorded), and the file carries a save note that the history (`gaps`) and the link rows show. **Closed by the merge tool** (owner, decision 261230-135000-142, branch ride-merge): the parts stay separate files as they are written, and Menu > Rides merges them into one standard FIT file whose totals are those of its records (261230-135100-143; `tests/test_ride_merge.py::test_reopened_file_and_its_first_part`). Until the rider merges them, the later file still carries the whole ride's totals, its note and "Part of the ride is not in the file" |
| 01c | 20 good s, 2,400 s full, space at Save: the new file and the recovered prefix are both counted | R | `record/history.py:738-790`. `test_ride_split_by_a_storage_fault_is_counted_once` (240 s credited for 220) | numbers (20 s) | rare | M with 01b | **Fixed for this case**: no file is opened at Save, so only the recovered part is counted (20 s, for 220 ridden). A file opened again mid-ride still overlaps the part recovered before it until the two are merged: the merge (owner, decision 261230-135000-142) leaves one history record, and the week's totals count the outing once (`test_history_and_totals_after_a_merge`) |

Wrong in the report: not silent during the outage (`app.py:751-768`, `ui/alerts.py:198-212`,
`ui/statusbar.py:130`); nothing in the firmware frees space, so "space restored at Save" has no
cause other than a transient fault; "70 points" is 40 (the retry is every 30 s). Related: UX
review H1 (fixed for `OSError` only), reliability R8.

**02. A single packing error can ruin the entire FIT.** Tests in `recorder`. Repeats reliability
R5, open.

| ID | Claim | Class | Evidence | Severity | Likelihood | Effort | Status |
|---|---|---|---|---|---|---|---|
| 02a | Header byte and CRC are committed before the body is packed; one `MemoryError` at tick 9 of 30 leaves a file fitdecode refuses | R (CPython and unix port) | `record/fit.py:188-196`. fitdecode: "local message 9 not defined"; `tail_summary` still reads the session, so history looks normal. `test_one_failed_pack_keeps_the_file_decodable` | loss (importers refuse the file) | low: an exception inside `pack` (allocation failure late in a long ride, a wrong-typed value) | S | **Fixed** (branch fix-ride-file): `Writer.write` packs the body before it adds anything and takes back what it added when adding fails (reliability R5); `tests/test_record_save_result.py` injects the failure in the body, the buffer and a first message, also on the unix port |
| 02b | 29 records counted, no write error, exception swallowed | R | `record/recorder.py:478-481` (`OSError` only), `telemetry/ride.py:265-272`. `test_one_failed_pack_is_reported` | loss, silent | as 02a | S | **Fixed** (decision 261230-121500-120): every exception in the recorder's listener is counted in `write_errors` and raised on; the save result is "partial" |

**03. Clock correction can destroy the only valid copy.** Tests in `recorder`. Repeats
reliability R1; its first part (setting the nRF RTC from GNSS) landed in 5100280.

| ID | Claim | Class | Evidence | Severity | Likelihood | Effort | Status |
|---|---|---|---|---|---|---|---|
| 03a | `retime` rewrites the finished file in place; a half-write leaves a failing CRC | R | `record/fit.py:397-455` (`open(path, "r+b")` at 449). 300 s ride, +3,600 s step, write cut half way: CRC error. `test_failed_clock_correction_leaves_a_valid_file` | loss (the only copy is invalid; records still readable by a tolerant parser) | low per ride, and lower with 21d fixed: the clock must really step during the ride | M | **Fixed** (branch fix-ride-file, decision 261230-124500-121): `fit.retime(src, dst)` writes a corrected copy, `apply_shift` reads it back and renames it before the original is removed; a journal slot in the checkpoint covers a power cut. `tests/test_record_clock_shift.py`: write errors and cuts at four points of the copy, between the rename and the removal, and before the journal is removed |
| 03b | The error is ignored, the file promoted, success shown; boot repairs only parts | R | `record/recorder.py:557-559` (`except: pass`, then the rename) | as 03a | as 03a | S | **Fixed** (decision 261230-124500-121, decision 261230-121500-120): a failed correction leaves the original as a `.part` with its journal ("Ride saved / Its times are corrected at the next start"); the next start tries once more, then lists the file as it is |
| 03c | The correction also runs in the critical-battery shutdown | C | `power.py:522-536` to `finish_ride` to `fit.retime` | loss | low | S | **Fixed** (decision 261230-124500-121): `Recorder.urgent` (the power policy's reason is "battery") writes the journal only; the next start makes the correction |

**04. Critical battery protection.** Tests in `power`.

| ID | Claim | Class | Evidence | Severity | Likelihood | Effort | Status |
|---|---|---|---|---|---|---|---|
| 04a | "Ride saved. Powering off." after a save that failed | R | `power.py:522-535`; the summary underneath says "Ride not saved". UX 2 U14, open. `test_critical_banner_does_not_claim_a_save_that_failed` | annoy (wrong message) | low | S | **Fixed** (branch fix-ride-file, decision 261230-121500-120): the banner's first sentence is `App.save_line()` (one line changed in `power.py`) |
| 04b | A 6 s banner can hide the 5 s warning | R | `app.py:505-517` queues a keyless note behind an ordinary banner. `test_critical_banner_shows_over_another_banner` | annoy | low | S | **Fixed** (branch fix-sensors-alerts): a banner raised during the critical shutdown is shown at once (`App._queue`) |
| 04c | One low report, then 120 in-between reports, needs 359 more lows, even at 3,000 mV | R | `power.py:455-465` (`low_n >= 3 * mid_n`, counters never age): 359 against 31. At one report a second that is 6 min late. `test_critical_shutdown_is_not_held_up_by_old_in_between_reports` | loss at risk (a brown-out before the save still leaves the part file and its 10 s checkpoint) | low to medium: the gauge touches 5 %, sits at 6-7 %, then falls | S | **Fixed** (branch fix-sensors-alerts): the counts are taken over the run's newest 40 reports, and a run with no low report left among them is over |
| 04d | The voltage floor only limits deferral after qualification | C | `CRIT_FLOOR_MV` only in `defer_critical`, `power.py:467-475` | part of 04c | | S | Part of 04c; the floor still only limits deferral |
| 04e | Missing reports can join unrelated lows | D | decision 261228-212656-42; `test_power_source.py::test_missing_voltage_pauses_the_run_and_percent_fallback` | | | |
| 04f | A USB host suppresses warnings and idle-off | D | decisions 261228-212656-42, 261228-181031-08 | | | |
| 04g | The deadline depends on rendering | P | The deadline is checked before the render and the save is synchronous. What holds: `off_at` is set after `notify()` (`power.py:536-538`), so a banner that raises repeats `critical()` and never powers off. `test_failing_banner_does_not_cancel_the_critical_power_off` | annoy | rare | S | **Fixed** (branch fix-sensors-alerts): the deadline is set in `_battery` before `critical()` runs |

**05. Radar.** Tests in `sensors`. The byte layout is still unverified against a real radar
(05h, recorded in decision 46 and the roadmap).

| ID | Claim | Class | Evidence | Severity | Likelihood | Effort | Status |
|---|---|---|---|---|---|---|---|
| 05a | After a 25 m target expired, an empty page for the other four slots revives it and repeats the fast warning | R | `devices/ant_profiles.py:678-706`: each page rewrites its four slots, `publish()` reads all eight, nothing ages a half; `devices/ant.py:253` keeps the decoder across a rebind. `test_radar_expired_vehicle_is_not_revived_by_the_other_page` | alert (false fast tone) | low: over 3 s without a radar page, then page 0x31 before 0x30 | S | **Fixed** (branch fix-sensors-alerts): the decoder drops the four targets of a page not heard for 3 s (decision 261230-115800-123); `test_devices_ant.py::test_radar_page_half_expires_three_seconds_after_its_last_page` |
| 05b | Clearing can leave 25 m displayed | R, narrower | `ant_profiles.py:705`: only the "VEH DIST" field, for at most 3 s; the bar clears at once. `test_radar_range_goes_with_the_last_vehicle` | numbers | high for that field with a radar | S | **Fixed**: `radar_range` and `radar_speed` are cleared with the last vehicle |
| 05c | Missing radar is not told from a positive clear | X | Already so: `ui/radar.py:201-210`, decision 46, `tests/test_ui_radar.py` | | | |
| 05d | A vehicle that turns fast within 2 s of the first tone never gets the fast tone | R | `ui/radar.py:212-215, 243-249`: tried once, dropped by the 2 s gap, not retried; the strip still turns red. `test_radar_fast_escalation_inside_the_tone_gap_still_sounds` | alert (missed fast tone) | medium with a radar | S | **Fixed**: a fast tone held back by the gap sounds when the gap ends; `test_ui_radar.py::test_fast_tone_inside_the_gap_sounds_when_the_gap_ends` |
| 05e | The strip clips labels and digits | D | decision 261229-070000-46 and the goldens. The record argues the right side only; on the left the strip covers caption letters and part of a leading digit | annoy | | M for a gutter |
| 05f | An 84 px banner can cover the nearest marker | D | decision 46 ("Banners and popups are drawn over the strip"); `tests/test_ui_radar.py::test_banner_stays_on_top_of_the_strip`. The tone still plays. Worth the owner's second look | alert if revisited | | S to M |
| 05g | Menus hide the strip | D | decision 46; the sound still runs | | | |
| 05h | The packet layout needs real traces | C | `ant_profiles.py:656`, `docs/design/devices.md:217` | | | | Open: needs a capture from a real radar |

**06. Silent BLE sensors.** Tests in `sensors`. New.

| ID | Claim | Class | Evidence | Severity | Likelihood | Effort | Status |
|---|---|---|---|---|---|---|---|
| 06a | A speed/cadence link that is up but silent: inferred zeros beat GNSS 10 m/s and 90 rpm, and the ride auto-pauses | R, through the BLE emulator, sensor manager, arbiter and ride tick | `ble/csc.py:137-147` publishes rate 0 at priority 2 each second; `sensors/arbiter.py:51` lets the owner renew itself; `telemetry/ride.py:577-597`. Auto-pause 5 s after the last notification; no records while the link stays up; the "Auto pause" banner and cue do show. `test_silent_ble_speed_sensor_does_not_pause_a_moving_ride`, `test_silent_ble_cadence_sensor_gives_way_to_the_power_meter` | loss (records, distance and track stop) | low: a BLE sensor that stays connected and stops notifying with the wheel turning; ANT+ is not affected | S to M | **Fixed** (branch fix-sensors-alerts): values from a silent sensor are assumed, give way to a source that measures, and a standing wheel to GNSS movement (decision 261230-114800-122). Also `tests/test_sensors_silent.py` |
| 06b | Stale BLE power beats fresh ANT+ 200 W "in one task order" | R, timing-dependent | `ble/cps.py:376-382`; the arbiter's hold equals the 3 s silence rule. ANT+ at 4 Hz always took over; at 1 Hz BLE held 0 W in 8 of 20 phases. `test_silent_ble_power_meter_gives_way_to_live_ant_power` | numbers (power 0, recorded) | low: two power sources paired and the BLE one silent | S | **Fixed** with 06a: the assumed 0 W no longer renews the hold |

The zero after silence is deliberate for sensors that go quiet at a standstill
(`docs/design/ble.md:190`); the defect is that it outranks live sources.

**07. GNSS reader and stale positions.** Tests in `nav`.

| ID | Claim | Class | Evidence | Severity | Likelihood | Effort | Status |
|---|---|---|---|---|---|---|---|
| 07a | One UART exception stops the reader for good while its parent carries on | R (both runtimes) | `devices/gnss.py:1099-1110` has no guard; `run` (1117-1135) never looks at the reader task; `main.py:210` supervises `run` only. Reliability R14 and R4's per-sentence catch, open. `test_gnss_reader_survives_one_uart_exception` | loss (no position or GNSS distance for the rest of the ride) | rare: an exception from `uart.read` or `feed`; a `MemoryError` is the realistic one | S | **Fixed** (branch fix-sensors-alerts): `reader()` and `feed()` catch, count and log, `run()` restarts a reader that ended; `tests/test_gnss_reader.py` |
| 07b | One fix 6 m from the finish, then void sentences: arrival confirmed | R | `app.py:854-863` returns the last `lat_e7`, which a void RMC never clears, so one fix meets the two-fix rule (`route/nav.py:490-495`). `test_one_fix_then_void_does_not_confirm_arrival` | annoy (one false "End of route") | rare | S | **Fixed**: no position once `lat` is stale, and a fix feeds the matcher once (decision 261230-115800-123) |
| 07c | Two minutes later guidance still says 6 m; ETA moves on | R | `route/nav.py:496-504` puts `route_left` and `route_eta` every tick from the last position. `test_route_progress_stops_without_a_fix` | numbers | medium: any GNSS outage with a route loaded | S | **Fixed** by expiry, the shape its test assumed: the route fields are put only with a new fix and go stale after 10 s; `tests/test_route_stale_fix.py`. Dead reckoning from wheel distance is left to the routing design |

Wrong in the report: the loss is shown elsewhere (map "Waiting for GNSS" after 3 s, "GNSS
signal lost" after 10 s); only the route fields stay live.

**08. A healthy screen can mask a stopped recorder.** Tests in `ride`. New; same family as UX
review H1 and reliability R10.

| ID | Claim | Class | Evidence | Severity | Likelihood | Effort | Status |
|---|---|---|---|---|---|---|---|
| 08a | Both runtimes accept weight `1e999` | R (both) | `telemetry/profile.py:162-167`. `test_profile_refuses_a_weight_that_is_not_finite` | trigger for 08b | rare: a hand-edited or damaged `profile.json`; the menu clamps 30-200 kg and no interface writes the profile | S | **Fixed** (both branches; the merge keeps the wider check of fix-sensors-alerts): `profile._check` refuses a number that is not finite (inf, nan) or out of range, in the zone lists too, at load and at edit (`Profile.set`); `tests/test_profile_validation.py`; checked on the unix port |
| 08b | With wheel speed alone the calorie step raises before recording | R | `telemetry/ride.py:499-504` raises before the sums and the "tick" event. `test_ride_records_despite_an_infinite_weight` | loss (whole ride) | rare (needs 08a and no power meter) | S to M | **Fixed** (both branches): the weight no longer loads (08a), and the calorie step gives 0 instead of raising (fix-sensors-alerts). The tick still computes before it tells the recorder; another failure there raises the alert of 08c (fix-ride-file) |
| 08c | 44 restarts in 20 s, watchdog fed, zero records, no warning | P | 9 restarts with the real back-off (the report sped the retries up); ride time and distance stay at 0, so the screen is not healthy-looking. The rest holds through the App and Supervisor: no records, `recording_ok()` True, no banner, "Ride saved" over a FIT with no records (`main.py:55, 101-135`, `app.py:751-761, 689-699`). The watchdog watching UI frames only is decision 261228-104225-28. `test_a_ride_without_records_is_not_called_saved` | loss | low: any exception in `Ride.tick` before the emit, every second | M | **Fixed** (branch fix-ride-file, decision 261230-121500-120): a ride without a record ends "Ride not saved / Nothing was recorded" and leaves no file; during the ride, five seconds without a recorded second while the tick is being called raise the alert "Not recording: ride timer error" (`App._ticks_stopped`). The watchdog is unchanged (decision 261228-104225-28) |

**09. Auto-pause.** Tests in `ride`. New (UX 2 U1 is fixed; U2 is open).

| ID | Claim | Class | Evidence | Severity | Likelihood | Effort | Status |
|---|---|---|---|---|---|---|---|
| 09a | Switching auto-pause off while auto-paused leaves the ride auto-paused | R | `telemetry/ride.py:581-584` returns before the resume branch; the "Ride paused" reminder covers manual pauses only (`ui/alerts.py:231`). `test_switching_auto_pause_off_while_auto_paused_resumes` | loss (until C is pressed twice) | low to medium: the setting is changed at a standstill, which is when the menu is used | S | **Fixed** (branch fix-sensors-alerts): an auto-paused ride resumes on the next tick once the setting is off |
| 09b | Holding C from AUTO lets the ride resume and record behind the End ride dialog | R | `app.py:662-669`, `telemetry/ride.py:594-597`: 3 records and 25 m added. No test: the wanted behaviour meets UX 2 U2 and is the owner's choice | numbers (seconds and metres) | medium: needs over 2 km/h with the dialog up | S | Open: the owner's choice (with UX 2 U2) |

**10. Discard.** Tests in `ride`. New (UX 2 U15 "discard ends without a word" is open).

| ID | Claim | Class | Evidence | Severity | Likelihood | Effort | Status |
|---|---|---|---|---|---|---|---|
| 10a | Stop publishes `ride_saved` before the deletion | P | The event goes out, but carries an id and a size only, and the file is removed in the same call (`app.py:678-687`, `link/device.py:44-56`). No ride data is exposed. `test_discard_does_not_announce_ride_saved` | annoy | every discard with a phone connected | S | **Fixed** (branch fix-ride-file, decision 261230-121500-120): `Recorder.discard()` runs before the ride stops; no `ride_saved` event |
| 10b | A failed rename leaves a 20-point part that boot recovers | R, and wider | Also with no rename fault when the recorder gave up after storage errors: Discard removes `last_path` only, never the `.fit.part` or `.ckpt` (`app.py:684-687`, `record/recorder.py:478-496, 558`). `test_discard_after_a_failed_rename_leaves_nothing_to_recover` | annoy, with a privacy edge (a discarded ride returns and syncs) | low: a storage fault plus Discard | S to M | **Fixed** (decision 261230-121500-120): the discard removes the open file, its checkpoint and every earlier part of the ride |
| 10c | A failed unlink is ignored | R | `compat.py:255-260`, `app.py:685-687` | as 10b | rare | S | **Fixed in part**: a file that cannot be removed is reported (`SaveResult.part`, banner "Ride not removed"). Open, the owner's choice: whether to keep trying (the file is recovered as a ride at the next start) |

**11. Shutdown.** Tests in `power`.

| ID | Claim | Class | Evidence | Severity | Likelihood | Effort | Status |
|---|---|---|---|---|---|---|---|
| 11a | A repair thread can outlive storage shutdown | C (ordering run with stand-ins) | `main.py:372-387` checks `powered_off` between files only; `power.shutdown()` does not wait for `app.repairing` (`power.py:787`). Needs hardware for the write after unmount. `test_shutdown_waits_for_a_running_ride_repair` | loss at risk (the part file and checkpoint stay for the next start) | rare | S | **Fixed** (branch fix-ride-file), in the HAL and not in `power.shutdown` (the test was rewritten, as foreseen): the repair thread clears `hal.storage_busy` itself and `hal.power_off_ready()` waits for it (`storage_idle`, at most 5 s) before every unmount, a reset and USB maintenance included. A repair longer than that is still cut; its `.part` stays. The write after an unmount still needs the unit |
| 11b | After an LCD transfer timeout, power-off can block before unmount | C, needs hardware | `mod_lcd.c:267-273` sets `s_dead`; `lcd_display` (320-326) has no check; `power.py:771-776` calls it before storage and the power-cut frame. Result: watchdog reset 30 s later; the ride is already closed | annoy, battery | rare: a dead LCD bus first | S (C) | **Fixed** by reading (branch fix-sensors-alerts): `lcd_display` raises `OSError` on a stopped bus, which `power.shutdown()` takes. Compiled in the firmware build; untested on the C706 |
| 11c | A permanent flush failure feeds the watchdog with no warning | D | decision 261228-104225-28 (with its open question); reliability R10, open | | | |

**12. The map worker.** Test in `maps_link`. The worker is merged (decision 261230-003452-106),
not pending as the report says. No C changed since the report's commit.

| ID | Claim | Class | Evidence | Severity | Likelihood | Effort | Status |
|---|---|---|---|---|---|---|---|
| 12a | A partial allocation leaves a job without context; a retry can dereference NULL or leak | C (device-only) | `firmware/cmodules/c706gfx/mod_c7map.c:382-391` publishes `s_job` and `s_wctx` before the NULL check; `run_job` uses `s_wctx` at 274-277 | loss (a reset mid-ride) | very low: about 20 KB refused by PSRAM and internal RAM at the first map job | S | **Fixed** (branch fix-sensors-alerts): `worker_init` publishes both blocks or neither and frees a partial allocation. Compiled in the unix port; the device path (`C7MAP_WORKER`) is untested until the firmware is built and run |
| 12b | An exception after posting drops the job while native code reads its arena | R, consequence overstated | `maps/view.py:639-642` clears `_job` without cancel or drain. Not a memory fault: the root pointer keeps the buffers (`mod_c7map.c:454`) and parser reads are bounds-checked (`core/c7map.c:36-53, 67-83`). `test_exception_while_a_batch_is_posted_drains_the_worker` | annoy (one refused or wrong frame) | low: a `MemoryError` in label collection | S | **Fixed**: `poll()` drops the job through `cancel()` |
| 12c | Stop times out after 2,000 ticks; teardown can free active buffers | C, no reachable path found | `mod_c7map.c:326-337` (20 s); cancel is checked per feature and every loop is bounded by the payload | loss in theory | negligible | S | Open: no reachable path found |

**13. "Synced" without a durable phone copy (iOS).** By reading. Repeats reliability R11 and
R16, open.

| ID | Claim | Class | Evidence | Severity | Likelihood | Effort |
|---|---|---|---|---|---|---|
| 13a | An unreadable index becomes an empty library or a temporary store | C | `ios/Packages/C706Sync/Sources/C706Sync/RideStore.swift:89-92`, `ios/C706App/AppModel.swift:90-93` | loss (the phone copy; the device file stays) | low now; certain at the first index change with a required field | S to M |
| 13b | Retry trusts the index and the length | C | `SyncEngine.swift:95-100` | as 13a | needs the file gone with its row kept | S |
| 13c | Device ACK is global; deletion never automatic | D | decisions 261228-132925-33, 261228-133310-34, 261229-172517-78 | | | |

The normal path is sound: FIT written atomically, then the index, then `ride.ack`.

**14. Strava queue (iOS).** By reading. Applies only to a build with Strava credentials; the
client is deferred (decision 261228-181031-09) and its UI hidden (261229-175639-89).

| ID | Claim | Class | Evidence | Severity | Likelihood | Effort |
|---|---|---|---|---|---|---|
| 14a | Every download is queued with no athlete; connecting uploads all waiting rides | C | `RideStore.swift:185-187`, `AppModel.swift:561-567`, `UploadQueue.swift:82-93` | privacy (old rides to whichever account connects) | none today; certain once the client ships | S to M |
| 14b | A failed first poll repeats the POST and may duplicate | P | The POST repeats (`StravaClient.swift:261-265`); no duplicate follows, because the same `external_id` gets Strava's "duplicate" answer, recorded as done (decision 261228-133311-34) | annoy | rare | S |

### High priority in the report (15 to 25)

**15. Route progress.** Test in `nav`. New; belongs with the routing design in progress.

| ID | Claim | Class | Evidence | Severity | Likelihood | Effort |
|---|---|---|---|---|---|---|
| 15a | A 1 km out-and-back ridden home at 2 m/s ends "on", 0 m done, 2 km left | R (exact figures); **fixed on the routing branch** (the matcher takes the rider's course from the movement between fixes when the GNSS heading is not trusted) | `route/matcher.py:186` drops the heading below 2.5 m/s; 225-251 searches 40 m back and gives ties to the earlier segment. Not covered by decision 261228-134259-32. `test_slow_way_back_on_the_same_road_keeps_progress` | numbers, and no "End of route" | low to medium: coincident legs and under 9 km/h from the turn; corrects itself in about 7 s once faster | M |
| 15b | After a restart on a repeated square 2,250 m becomes 280 m | R | a new `Matcher` takes the earliest candidate (`matcher.py:263-267`); nothing stores progress | numbers | rare: a reset ends the ride anyway today (R17) | M |

**16. Route import.** Tests in `nav`. New.

| ID | Claim | Class | Evidence | Severity | Likelihood | Effort |
|---|---|---|---|---|---|---|
| 16a | Two 100 m segments 10 km apart become 10.1 km | R | `route/convert.py:76-92`: segment ends are not seen | numbers | low | S |
| 16b | A missing longitude turns 200 m into a route through longitude 0 | R; **fixed** (branch `xfail-cleanup`: `parse_e7` refuses an empty number, the point is skipped) | `route/geo.py:33` (`parse_e7("")` is 0), `route/gpx.py:206-207`. `test_gpx_point_without_longitude_is_not_longitude_zero` | numbers | rare: damaged files | S |
| 16c | Truncation silently halves a course | P; **fixed** (branch `xfail-cleanup`: a GPX file without `</gpx>` is refused, "the GPX file is incomplete") | GPX only (`route/gpx.py:132-134`); a truncated FIT is refused (`route/fitcourse.py:43`). `test_truncated_gpx_is_refused` | numbers | low: a USB copy cut short; link uploads are checked by SHA-256 | S |
| 16d | The source FIT's CRC is not checked | R | stated in `route/fitcourse.py:17-18`; one flipped byte gives 82 km for 4 km | numbers | rare | S |
| 16e | A replacement leaves the old course active under the same id | P; **fixed on the routing branch** (the import queue loads the active route again when its file was replaced) | The same id is decision 261229-082555-52; the gap is that the loaded route keeps its old form until "Navigate now" or a restart (`route/nav.py:360-405`). `test_replaced_route_is_not_left_loaded_in_its_old_form` | numbers | low | S |
| 16f | An invalid replacement erases the kept GPX | R; **fixed** (branch `xfail-cleanup`: the earlier source waits as `<name>.keep` and is put back; decided by the owner's rule of decision 261230-164500-154, keep the original) | `route/store.py:317, 326`. `test_failed_replacement_keeps_the_earlier_source_file` | annoy | low | S |
| 16g | Equal-size edits escape detection | R; **fixed** (branch `last-three`, owner: "Your suggestion sounds good"; decision 261230-231100-183: `src_mtime` kept with `src_size`, either changing re-imports; an unreadable or unset time leaves the size alone); the documented rule (`docs/design/routes.md:48-49`); **open, for the owner** (branch `xfail-cleanup`: the test assumes that a source file edited on a computer to the same length is imported again; no rule of the owner's covers it. Recommendation: keep the file's modification time with its size at import (`src_mtime`) and treat either changing as a new file: one `stat` per file, which the size check already does, and FAT's 2 s resolution is enough for a USB copy; no hashing at every list) | `route/store.py:97-118`. `test_same_size_edit_of_a_copied_file_is_pending` | annoy | rare: USB copies | S |

**17. Elevation.** Tests in `nav`. New.

| ID | Claim | Class | Evidence | Severity | Likelihood | Effort |
|---|---|---|---|---|---|---|
| 17a | Both ends of a detected climb land on one vertex and the climb is dropped | R; **fixed** (branch `xfail-cleanup`: a point is added on the line at each climb's start and top) | `route/convert.py:222-227`. `test_climb_on_a_sparse_route_is_kept` | numbers | low: sparse source points | M with 17b |
| 17b | 88 m of ascent in the metadata, zero after reload | R (exact); **fixed** (branch `xfail-cleanup`: points are added on the line until the rebuilt profile is within 1 m of the converter's) | elevation is kept per kept point (`convert.py:214`), the profile rebuilt from those (`route/nav.py:87-98`). A winding road loses about 1 %, a dead-straight road with rollers 18 %. `test_ascent_survives_the_simplification` | numbers | low on real roads | M |
| 17c | A truncated terrain pack throws before matching | R; **fixed on the routing branch** (the barometer's tick is guarded in `Nav.tick`) | `dem/pack.py:101-106`; `route/nav.py:471-473` calls the barometer calibration first, unguarded (stopped, or the first 120 s of a ride). `test_truncated_dem_pack_does_not_stop_route_progress` | numbers | rare | S |

**18. Climb and map cues.** Tests in `nav`.

| ID | Claim | Class | Evidence | Severity | Likelihood | Effort | Status |
|---|---|---|---|---|---|---|---|
| 18a | A stale ring cursor shows climbing on the flat | R | `route/live.py:61, 83` clear `_k` but not `_i`. `test_live_climb_does_not_restart_from_old_samples` | annoy (display only) | medium: short climbs early in a ride | S | **Fixed** (branch fix-sensors-alerts): the ring cursor is reset with the count |
| 18b | An uphill finish stays on climb 0 with no summit | R | `route/climbs.py:188`. `test_route_ending_at_a_summit_finishes_the_climb` | annoy | low to medium | S | **Fixed** in `Nav.tick`: after "End of route" a climb that ends at the route's end is over |
| 18c | A 90° turn does not refresh the north-up arrow | R (lost heading by reading) | `ui/pages/map.py:328-351`: heading redraws only in heading-up. `test_north_up_map_redraws_for_a_turn` | annoy | low: 9 m of travel at the default zoom | S | **Fixed**: a turn of 20 degrees redraws a north-up map |
| 18d | During an asynchronous zoom the scale differs from the tiles shown | D | decision 261230-003452-106: for one job, 350-490 ms | | | |

Seen on the way, not in the report: `LiveClimb` keeps a climb on for 0.6 to 1.2 km of flat road
after the top, because the smoothed altitude creeps up and each small rise counts as a new high
(`route/live.py:70-72`).

**19. Wheel distance.** Tests in `sensors`. New.

| ID | Claim | Class | Evidence | Severity | Likelihood | Effort | Status |
|---|---|---|---|---|---|---|---|
| 19a | A 7 s gap loses the gap's distance despite recovered counters and GNSS | R (80 m here) | `telemetry/ride.py:404-417` drops the revolution baseline after 4 s; 431 holds GNSS steps off for 15 s (documented, `docs/design/telemetry.md:73-75`). Gaps of 4 to 15 s lose the whole gap. `test_wheel_gap_keeps_the_distance` | numbers (distance short) | medium with a speed sensor that drops out for seconds | S | **Fixed** (branch fix-sensors-alerts): the baseline is kept and the gap is counted once, by the wheel's count or by GNSS (decision 261230-121200-124); `tests/test_ride_wheel_gaps.py` |
| 19b | A refused 126.3 m/s spike still adds 126.3 m | R | `devices/ant_profiles.py:282-289`, `ble/revs.py:86`, `ride.py:410`. `docs/design/ble.md:192-193` keeps the revolutions on purpose. `test_refused_wheel_spike_adds_no_distance` | numbers (one-off) | rare | S | **Fixed** in the ride: revolutions that would mean more than 40 m/s add no distance; the decoders still keep them |
| 19c | Editing standby bike B's wheel changes active bike A's speed | R (12 for 10 m/s) | `sensors/manager.py:658-676`, `devices/ant.py:505-510`: one wheel size for every ANT+ decoder. `test_standby_wheel_size_leaves_the_active_sensor_alone` | numbers (20 %) | low: two ANT+ speed sources with different sizes | S to M | **Fixed** (branch `xfail-cleanup`, decision 261230-220000-173): each ANT+ sensor has its own size; `wheel_mm` is that of the sensor whose revolutions are counted; `tests/test_sensors_wheel_size.py` |

**20. Training metrics.** Tests in `ride`. New.

| ID | Claim | Class | Evidence | Severity | Likelihood | Effort | Status |
|---|---|---|---|---|---|---|---|
| 20a | Normalised power, IF and TSS leak from the ride before | R (the report's numbers); **fixed on this branch** | `telemetry/ride.py:284` zeroed the sum and not the ring. Worse than reported: ten minutes at 250 W after a 200 W ride gave NP 50 | numbers (page, FIT session, history) | high: any second ride with a power meter without a power-off | S |
| 20b | Late ticks under-count work and zone time (7 kJ for 13 kJ) | R (the report's numbers) | `telemetry/ride.py:495-508, 538-550`: one sample per tick. `test_work_and_zone_time_follow_the_time_between_ticks` | numbers | low: ticks well over 1 s apart; decision 111 measured 5 ms median lateness | S to M | **Fixed** (branch `xfail-cleanup`, decision 261230-220100-174): a tick counts the whole seconds since the tick before, at most 5; `tests/test_ride_time_weighted.py` |
| 20c | Field evidence: 720 of 16,344 records without power | C, quoted fairly | decisions 261229-165547-79, -80. Not evidence for 20a or 20b: those records are sensor pages going quiet | | | |

**21. Clock and recovery timelines.** Tests in `recorder`. 21a and 21b repeat reliability R9.

| ID | Claim | Class | Evidence | Severity | Likelihood | Effort | Status |
|---|---|---|---|---|---|---|---|
| 21a | Late UTC puts the ride's start at its finish | R | `record/recorder.py:205, 233`. `test_start_time_of_a_ride_started_without_a_clock` | numbers (`start_time`) | low: no time source at all at the start | S | **Fixed** (branch fix-ride-file): the session and lap `start_time` are the recorder's timeline at the ride's start and at the lap before, moved with the records by the clock correction |
| 21b | A corrected lap is shifted twice | R | +90 s step: laps 2 and 3 start 90 s late. `test_lap_start_times_after_a_clock_step` | numbers | low | S | **Fixed** (with 21a) |
| 21c | A -2 s step gives 18 distinct timestamps for 20 records | R | `recorder.py:400-414`; against decision 261228-102549-22 ("timestamps never repeat"). `test_small_step_back_repeats_no_timestamp` | numbers | low to medium | S | **Fixed**: a record always gets a later second than the one before; after a step back inside the slack the file stays ahead of the clock by the step |
| 21d | Single precision gives -64/+63 s on adjacent RMC seconds | R on the unix port (real float32, not simulated); untested on the C706 | `devices/gnss.py:735, 750` builds the epoch from a float; `hal/base.py:139` expects ints. With a right RTC and a fix all ride, FIT times were +22 s and -38 s off in two runs; losing the fix 10 s before Save caused a needless `retime` (the rewrite of 03). `test_gnss_time_reaches_the_clock_as_an_integer`, `test_ride_times_under_single_precision_floats` | numbers (clock, file name, FIT times, the nRF RTC set from GNSS) | high on the unit | S | **Fixed** (decision 261230-114500-119): GNSS time is whole seconds, the clock setters store ints, `route_eta` is built from ints; `tests/mpy/test_utc_int_flow.py` checks it on the unix port. Still untested on the C706 |
| 21e | A checkpoint plus tail records counts one elapsed second twice | R | `recorder.py:771-783, 852`. `test_repair_from_a_checkpoint_counts_elapsed_once` | numbers (1 s) | every recovered ride | S | **Fixed**: a repair from a checkpoint counts from the file's first timestamp to the last record, once |

**22. Loss indicators.** Tests in `sensors`. 22e repeats UX 2 U3.

| ID | Claim | Class | Evidence | Severity | Likelihood | Effort | Status |
|---|---|---|---|---|---|---|---|
| 22a | A failed reconnect erases the loss timer | R (BLE only) | `ui/alerts.py:258`. `test_failed_reconnect_keeps_the_loss_announcement` | annoy (missed banner; the icon shows it) | medium at marginal range | S | **Fixed**: `connecting` keeps the loss timer |
| 22a' | Simultaneous losses share a banner | R | `ui/alerts.py:270`, `app.py:509`: one key "sensor". `test_two_sensors_lost_together_are_both_announced` | annoy | medium: an nRF link restart loses several at once | S | **Fixed**: one banner key per sensor |
| 22b | Void RMC still shows 3D / 2.4 m | R, only without a newer GGA | `devices/gnss.py:976`; the diagnostic field only, no position is published. `test_void_rmc_without_gga_reports_no_fix` | annoy | rare | S | **Fixed**: a GGA quality older than 2.5 s is not a fix once RMC says void |
| 22c | Grade and vertical speed stay live without altitude | R | `telemetry/ride.py:443-451, 599-640`: a live 0 %. `test_grade_stops_without_altitude` | numbers | rare: barometer and GNSS altitude both gone | S | **Fixed**: with every altitude source stale the smoothed altitude is dropped |
| 22d | Crank-torque pages drop an explicit cadence byte | R; **fixed** (branch `last-three`, decision 261230-231300-185: the byte is published when not 0xFF, at the meter's cadence priority; the owner's "don't change the way the power meter behaves" was about negative power on the power bar only, decision 261230-231200-184, so the reading below is withdrawn) | `devices/ant_profiles.py:441`. `test_crank_torque_page_cadence_byte_is_published` | numbers (no cadence) | low: a meter sending 0x12 without 0x10 | S | Open: left for the owner ("don't change the way the power meter behaves"); one line. Re-read on branch `xfail-cleanup`: it is not about which source gives cadence (decision 261230-182300-163 already ranks a cadence sensor's priority 2 above a meter's priority 1), it changes what a single meter reports: such a meter would report a cadence where it reports none. Recommendation: publish the 0x12 byte when it is not 0xFF, at the meter's priority, as the 0x10 page does |
| 22d' | Repeated standard power pages freeze cadence | R; **open, waiting for a sensor debug log** (owner, 2026-12-30: record a coast first; decision 261230-231400-186 gives the steps and `tools/sensorlog.py --coast`; the "as 22d" reason below does not hold, decision 261230-231200-184) | `ant_profiles.py:391-393` against 407. `test_repeated_standard_power_event_stops_cadence` | numbers | unknown: needs a sensor debug log of a coasting meter | S | Open: as 22d (a single meter's cadence while coasting would change), and it needs a sensor debug log of a coasting meter. Recommendation: record one first; zero the cadence after the 3 s that zero the power only if a meter is seen repeating its old cadence byte |
| 22e | No first-fix notice; the lost text names a speed sensor that may not exist | C (text reproduced) | `ui/alerts.py:292, 297`. `test_gnss_lost_text_names_the_speed_sensor_only_with_one` | annoy | high for the text | S | **Fixed** for the lost text; no first-fix notice yet (U3) |

**23. Prompts and touch lock.** Tests in `ui`.

| ID | Claim | Class | Evidence | Severity | Likelihood | Effort | Status |
|---|---|---|---|---|---|---|---|
| 23a | "Press C" over the menu toggles Sounds | R | `ui/alerts.py:225-234` (quiet for a popup, not a menu), `ui/menu.py:445-446`. `test_press_c_prompt_means_c_starts_the_ride` | annoy | low | S | **Fixed**: the reminders are held back while a menu is open |
| 23b | B during a lap banner closes it, so the next C pauses | R | `app.py:947-950`; two decisions meet (261228-110639-26, 261229-084205-54). No test: which wins is the owner's choice | annoy | medium-low | S | Open: the owner's choice between two decisions |
| 23c | Zoom mode takes the lap, start and finish keys | D | decision 261227-232629-14; UX 2 U7, open | | | |
| 23d1 | Touch "Off" permits menu taps | D | decision 261228-110638-26 | | | |
| 23d2 | Touch "Off" permits a moving tap on Save after the pause | R | `app.py:663-669, 1069-1077`: the lock holds only while running. UX 2 U4, open. `test_touch_off_ignores_a_tap_on_save_while_moving` | loss at risk (a ride ended early; the file is saved) | low: the popup open in rain | S | **Fixed** for `touch_ride` "off": the lock holds for the whole ride; the rest of U4 is open |
| 23e | Missing speed unlocks touch | R | `app.py:1076-1077`. `test_touch_stays_locked_when_the_speed_reading_is_lost` | annoy | medium for GNSS-only riders | S | **Fixed**: without a speed reading the lock stays as it was |
| 23f | "Map buttons only" permits drag | D | decision 261228-235951-45 | | | |

**24. Set-up and finish.** Tests in `ui`.

| ID | Claim | Class | Evidence | Severity | Likelihood | Effort | Status |
|---|---|---|---|---|---|---|---|
| 24a | Set-up is marked done before it is shown | R | `app.py:185-192`. UX 2 U8, open. `test_setup_cut_short_is_offered_again` | annoy | low | S | **Fixed**: `setup_done` is saved when the list is left |
| 24b | Set-up does not teach the keys; touch alone cannot run a ride | P | no key line in `ui/setup.py:51-64`; key-only ride commands are decision 261227-232629-14 | annoy | first use | S | Open (set-up text; with U8) |
| 24c | No Done / Skip, no way to reopen | X | "Done" at `ui/setup.py:63`, A and B leave, and it reopens from Menu > Rider profile > "First-run setup" (`ui/settings.py:171`) | | | |
| 24d | Backlight 0 persists through wake | R | `ui/settings.py:190-191` (`lo=0`), `power.py:178-192`. `test_a_key_lights_the_screen_after_backlight_zero` | annoy (a dark unit) | low | S | **Fixed**: the day level has a floor of 5 %; the menu offers 10 to 100 |
| 24e | Time zone -300 min reloads as 0 | R (both runtimes); **fixed on this branch** | `telemetry/profile.py:165-166` refused every negative number; a phone's `time.set` set it again | numbers (clock, ride id, local times, day edges) | certain west of Greenwich until the phone connects | S |
| 24f | End ride: A resumes a ride paused by hand; the arming delay is not shown | R | `ui/popups.py:268-269`, `app.py:659-662` | annoy | low | S | Open: no test; the wanted behaviour of A in the popup is the owner's |
| 24g | Status rows ignore imperial units; no named sensor-battery warning | C | `ui/pages/status.py:170-183`; the icon is decision 261228-011038-19 | annoy | imperial riders | S | Open |

**25. Boot and repair.** Tests in `power`.

| ID | Claim | Class | Evidence | Severity | Likelihood | Effort | Status |
|---|---|---|---|---|---|---|---|
| 25a | DMA exhaustion ends the start | R (stand-in; C by reading) | `mod_lcd.c:128-130` raises `MemoryError`; `main.py:635-643` catches `OSError`. Reliability R14, open. `test_hal_start_memory_error_is_recorded_not_fatal` | annoy (no app; rides untouched) | rare | S | **Fixed** (branch fix-sensors-alerts): `_start_hal` catches any exception |
| 25b | An invalid maximum HR ends the start | P | only a non-finite number (`1e999` raises `OverflowError`, `telemetry/profile.py:164`). `test_profile_with_a_non_finite_max_hr_loads` | annoy (to the REPL) | rare: a hand-edited profile | S (with 08a) | **Fixed** with 08a (both branches) |
| 25c | Two resets, then the recovery console | D | decision 261227-232028-10 | | | |
| 25d | The HAL starts before the watchdog | C | `main.py:756` before 773. First-flash F9, reliability R7 B, open | annoy (blank unit) | rare; needs hardware | M |
| 25e | A crash after the first render resets the streak for ever | R | `main.py:444-460`, `c706_boot.py:110-114`. Reliability R7 A, open. `test_failure_soon_after_the_first_frame_is_still_counted` | annoy, battery | low | S | **Fixed** (branch fix-sensors-alerts): `mark_ok()` clears the count only after 60 s of running; a run that ends on purpose clears it |
| 25f | One touch-bus error at start, then no read in 10,000 polls | R | `touch_axs.py:108-112`, `hal/device.py:208-220`: `fault` is never set; decision 261229-182000-83 covers a controller that was up. Keys still work. `test_touch_that_missed_its_first_probe_is_retried` | annoy | low | S | **Fixed** (branch fix-sensors-alerts): a controller that never answered is probed again every 10 s |
| 25g | "Ride recovered" over an open, empty Rides list | R | `record/history.py:463-467`. `test_recovered_ride_shows_in_an_open_rides_list` | annoy | low | S | **Fixed** (branch fix-ride-file): `recover_task` tells the history (`History.found`), which queues the ride for an open list |
| 25h | Failed repairs are not shown | C | `main.py:296-303`: a crash-log note only; the part file is in neither Rides nor the phone list | loss (a ride the rider cannot see) | low | S | **Fixed** (branch fix-ride-file): a `.part` the repair leaves on storage is announced ("Ride not recovered / <name>: kept on the device") and listed in `app.recover_failed`; an unreadable one over 4 KB is kept as `.fit.bad` (reliability R15). Listed since branch ride-merge (decision 261230-135000-142): Menu > Rides > "Unreadable parts" (date, size, delete) and the web app (download, delete) |

### Efficiency and sync in the report (26 to 32)

**26. Cold map entry.** By reading. The project's own open item, with the project's own
figures (`docs/design/maps.md:750-752, 770-771`; decision 261229-204911-100; roadmap M2 "open:
the first visit after boot", "idea: open packs lazily").

| ID | Claim | Class | Evidence | Severity | Likelihood | Effort |
|---|---|---|---|---|---|---|
| 26a | First map entry 1.0-1.1 s, mostly opening two packs | C | `ui/pages/map.py:100-115, 177-196, 356-358` | annoy | once per boot | S (open at start-up) to M (lazy) |
| 26b | A short touch can vanish in that time; keys are buffered | C | touch is polled by the UI task; keys arrive over the buffered nRF UART | annoy | as 26a | with 26a |

**27. Map and track memory.** Tests in `maps_link`.

| ID | Claim | Class | Evidence | Severity | Likelihood | Effort | Status |
|---|---|---|---|---|---|---|---|
| 27a | Each pack keeps a 512 KiB arena plus up to 1 MiB of directories; no total cap | D | decision 261229-181500-98; `docs/design/maps.md:331-332`. The arithmetic is right | | | |
| 27a' | Partial opens are not handled | R | `ui/pages/map.py:113` catches `OSError` and `ValueError`; one pack short of memory loses every pack and raises on each map frame. `test_open_packs_keeps_the_packs_that_fit` | annoy (no map) | low: more packs than the two installed | S | **Fixed**: `open_packs` also skips a pack that raises `MemoryError` |
| 27b | Deflated tiles are budgeted by stored bytes and overwrite each other in a batch | F | commit 8cbf250 ("Keep map tile payloads valid for the whole fetch batch"). Probe with six compressible tiles a batch: 324 of 1,697 wrong payloads at 9459ba1, none at bf51e54 | | | |
| 27c | A zoom change on a long track builds a fourth copy before eviction | R; 2.63 MiB is the worst case (65,536 points, four zooms) | `maps/overlay.py:200-218`. `test_track_zoom_copy_is_evicted_before_the_next_is_built` | annoy (a `MemoryError` in the map render is caught) | low | S | **Fixed**: the least recently used copy is dropped first |
| 27d | Route selection builds the matcher synchronously | C | `route/nav.py:201-213`; `docs/design/routes.md:122-125` estimates under a second on the S3 | annoy | every route load | M |

**28. Transfers beside sensors and FIT writes.** Tests in `maps_link`.

| ID | Claim | Class | Evidence | Severity | Likelihood | Effort | Status |
|---|---|---|---|---|---|---|---|
| 28a | The 64-event BLE queue can evict sensor notifications | D | decision 261229-150311-62; `docs/design/ble.md:112-117`; `tests/test_ble_robust.py::test_queue_keeps_link_events_and_requeues_dropped_adverts`. It fills only while the loop is stalled | | | |
| 28b | The status task lists and sorts the rides every 30 s, phone or not | R | `link/gatt.py:174-183`, `link/store.py:131-143, 219-228`. 1.4 ms for 1,000 rides on the host; unmeasured on the unit. `test_status_refresh_without_a_phone_does_not_list_the_rides_again` | annoy | noticeable only with hundreds of rides | S | **Fixed** (branch fix-ride-file): `RideStore.counts()` keeps its answer until a ride is saved, repaired, acknowledged or removed, and for at most 10 min |
| 28c | A cold ACK or delete checksum runs without yielding | R | `link/store.py:245-250`. A normal sync is warm (`link/engine.py:582`). `test_cold_ride_ack_checksum_yields` | annoy (one stall of the file's read time) | low | S | **Fixed**: `RideStore.crc()` yields between 4 KB pieces by default |
| 28d | Checkpoint writes are synchronous | C | `record/recorder.py:575`; performance review L7, open | annoy | every 10 s | |

**29. Menus and idle.** Test in `power`.

| ID | Claim | Class | Evidence | Severity | Likelihood | Effort | Status |
|---|---|---|---|---|---|---|---|
| 29a | An open confirmation defeats the 15 min idle power-off | R | `power.py:556` needs no popup; "USB maintenance?", "Forget sensor?", "Delete this ride?" have no timeout. `test_open_confirmation_does_not_block_auto_power_off` | annoy, battery | low | S | **Fixed**: a popup open for the whole idle time is closed unanswered |
| 29b | It also defeats dimming | D | `docs/design/power.md:39` | | | |
| 29c | The sensor list renews the reconnect scan: 900 against 75 scan seconds in 15 min | P | the figures are exact, and it is the stated intent (`sensors/manager.py:405`); the menu timeout or auto power-off ends it | annoy, battery | low | S |
| 29d | Search renews ANT+ discovery | D | `sensors/manager.py:917-918`: the search screen is open | | | |

**30. Power removal and wake.** Tests in `power`. The report calls this a hypothesis.

| ID | Claim | Class | Evidence | Severity | Likelihood | Effort | Status |
|---|---|---|---|---|---|---|---|
| 30a | Unplugging a charge-started unit could cut power; the boot reason is not used | C, needs hardware | `devices/nrf.py:819-826`: `link.reason` is read only by the self-test. HS2, F4, open | loss (a cut with no shutdown; recovery to the last checkpoint) | unknown until traced | M | **Designed** (power.md, "Charger start"); **built** without hardware (branch fix-ride-file): `App.charge_started()` and a 2 s sync of the ride file in that state (a pulled cable then costs at most 2 s). The charge mode (no ride in state 3, start with a hold of A) **is not built, by the owner's decision** (261230-135200-144, 2026-12-30: charging while riding stays possible; a ride is never refused for a charger). A ride cut by a pulled cable is recovered and can be merged with the ride recorded after it. The bench steps in power.md stay, to learn what a ride started in state 3 lacks |
| 30b | ANT+ closes stay queued | R | two channels: one close goes out (`devices/ant.py:571-584`, `power.py:748-755`). HS9, open. `test_shutdown_closes_every_ant_channel` | annoy, battery | rare: only if the nRF does not cut power | S | **Fixed** (branch fix-sensors-alerts): the shutdown pumps the ANT+ queue until every close is out |
| 30c | GNSS parking is unconfirmed | C, needs hardware | `devices/gnss.py:1183-1188`. HS3, open | annoy, battery | low | S |
| 30d | Soft-off listens for key A about 1.5 s per 65 s | D | decision 261228-181031-06 | | | |
| 30e | USB maintenance without a host never powers off | R (boot stand-in) | `c706_boot.py:330-333`. `test_maintenance_repl_powers_off_without_a_usb_host` | annoy, battery | low | S | **Fixed** (branch fix-sensors-alerts): the requested REPL powers off after 10 min without a USB host |

**31. Hotspot and route jobs.** Tests in `maps_link`. New.

| ID | Claim | Class | Evidence | Severity | Likelihood | Effort | Status |
|---|---|---|---|---|---|---|---|
| 31a | Refused requests renew the idle timer | R | `wifi/api.py:84` before the Host and token checks. `test_refused_requests_do_not_restart_the_idle_time` | annoy, battery | low | S | **Fixed**: `touch()` after the Host and token checks |
| 31b | A download can clear another upload's progress | R, worse: the upload fails | one `hs.transfer` slot (`wifi/api.py:270-285, 349-358`): HTTP 500 and the partial file removed. `test_a_download_does_not_fail_an_upload_in_progress` | annoy (a retry works) | low | S | **Fixed**: each request keeps its own transfer record |
| 31c | Same-name uploads share a part file | R | `route/upload.py:71-74, 94-102`. `test_two_uploads_of_one_name_do_not_share_the_partial_file` | annoy | very low | S | **Fixed** (branch `xfail-cleanup`): one partial file per upload, `<name>.<n>.part`, moved into place by the import queue at its turn; the test waits for both requests and is strict again; `tests/test_route_upload_parts.py` |
| 31d | A Wi-Fi conversion can replace a failed link job before it is polled | R (device side; iOS by reading) | `route.job` is the latest conversion from any source (`docs/design/link-protocol.md:355`). `test_route_job_reports_the_sessions_own_upload` | annoy (a route shown as sent that is not there) | very low | M | **Fixed** (branch `xfail-cleanup`, decision 261230-220300-176): after a `route.commit` the session's `route.job` is that upload's conversion |
| 31e | Wi-Fi is not stopped before unmount | C | `power.py:701-800` has no hotspot step | annoy | low | S | Open |

**32. A connected iPhone can stop syncing.** By reading; none of it has run on an iPhone
(`docs/design/ios-app.md:384-389`).

| ID | Claim | Class | Evidence | Severity | Likelihood | Effort |
|---|---|---|---|---|---|---|
| 32a | Background time spans an endless loop with empty expiry handlers | C | `ios/C706App/AppModel.swift:165-166, 172-184` | annoy (sync stops until the app is opened; rides wait on the device) | likely whenever the phone is locked while connected | S |
| 32b | A lost `ride_saved` or one failing ride strands later rides | C | `AppModel.swift:169, 175-178`, `SyncEngine.swift:76-82, 113`. Reliability R11 B | annoy | medium over months | S to M |
| 32c | Another client's ACK hides rides after a reinstall | C | `SyncEngine.swift:76`; the hotspot page and `c706sync.py` still fetch them | annoy | low | S to M |
| 32d | Forget can reconnect at once | C | `BLELink.swift:215-221, 343` | annoy | every Forget while connected | S |
| 32e | Failed media attachment is not retried on the link | C | `phone/link.py:246-247`, `phone/ams.py:221-258` | annoy (music page dead until reconnect) | low to medium | S |

## Confirmed findings ranked

By severity, then likelihood. "Open" tests are the strict xfails.

| Rank | Finding | Severity | Likelihood | Effort | Status |
|---|---|---|---|---|---|
| 1 | 21d float GNSS epoch: clock and FIT times up to 64 s off, needless rewrite at Save | numbers, and raises 03's exposure | high on the unit (untested there) | S | Fixed (`fix-ride-file`) |
| 2 | 01a, 08c, 04a, 03b "Ride saved" not checked against the file | loss, misreported | low (after a fault) | S | Fixed (`fix-ride-file`) |
| 3 | 02 a failed pack shifts the rest of the FIT | loss | low | S | Fixed (`fix-ride-file`) |
| 4 | 03a, 03c clock correction rewrites the only copy in place | loss | low | M | Fixed (`fix-ride-file`) |
| 5 | 06a a silent BLE speed sensor auto-pauses a moving ride | loss | low | S to M | Fixed (`fix-sensors-alerts`) |
| 6 | 05d, 05a radar fast tone missed, expired vehicle revived | alert | medium / low with a radar | S | Fixed (`fix-sensors-alerts`); the byte layout is unverified against a real radar |
| 7 | 20a normalised power leaks between rides | numbers | high | S | Fixed with the triage |
| 8 | 24e negative time zone lost | numbers | certain west of Greenwich | S | Fixed with the triage |
| 9 | 07a GNSS reader stops on one exception; 07c stale route fields | loss / numbers | rare / medium | S | Fixed (`fix-sensors-alerts`) |
| 10 | 09a auto-pause switched off while auto-paused | loss | low to medium | S | Fixed (`fix-sensors-alerts`) |
| 11 | 19a wheel gaps of 4 to 15 s lose distance | numbers | medium with a speed sensor | S | Fixed (`fix-sensors-alerts`) |
| 12 | 04c critical-battery qualification held up to 6 min | loss at risk | low to medium | S | Fixed (`fix-sensors-alerts`) |
| 13 | 08a, 08b, 25b non-finite profile values | loss / annoy | rare | S | Fixed (both branches) |
| 14 | 25h, 10b failed repairs unseen; discarded rides that return | loss / annoy | low | S | Fixed (`fix-ride-file`) |
| 15 | 30a power removal after a charger start | loss | unknown, needs hardware | M | The ride file's part built (`fix-ride-file`: synced every 2 s); the charge mode is not built, by the owner's decision (261230-135200-144); a cut ride is recovered and can be merged (`ride-merge`) |
| 16 | 21a, 21b, 21c, 21e, 22c, 22d, 19b, 19c, 20b, 06b, 01b, 01c | numbers | low | S to M | Fixed: 21a, 21b, 21c, 21e (`fix-ride-file`), 22c, 19b, 06b (`fix-sensors-alerts`). 01b, 01c: in part (`fix-ride-file`), closed by the merge tool (`ride-merge`, owner's decision 261230-135000-142). 19c, 20b (`xfail-cleanup`, decisions 261230-220000-173 and -174). Open: 22d (the owner's: it changes what a single meter reports). *2026-12-30: 22d fixed on branch `last-three` (decisions 261230-231200-184, the owner's rule's real scope, and -185)* |
| 17 | 15, 16, 17 route progress, import and elevation | numbers | low to medium | M | 15a, 16e, 17c fixed with the routing work; 16b, 16c, 16f, 17a, 17b fixed (`xfail-cleanup`). Open: 15b, 16a, 16d, 16g (the owner's). *2026-12-30: 16g fixed on branch `last-three` (decision 261230-231100-183)* |
| 18 | 12a map worker allocation check; 11a repair against unmount | loss at risk | very low | S | Fixed: 12a (`fix-sensors-alerts`, untested on the C706), 11a (`fix-ride-file`) |
| 19 | 32a, 32b, 13a, 13b iOS sync and index | annoy / phone copy | likely / low | S to M | Open: iOS |
| 20 | The rest of 04, 10, 18, 22 to 25, 27 to 31 | annoy | low | S each | See the tables |

## Feature gaps the report names

Competitors were not evaluated.

| What the report says is missing | Roadmap or decision |
|---|---|
| Re-routing on a detour, turn cues, off-course warning, rejoin arrow | deferred by decision 261228-134256-32; roadmap M2 "Routes" and "Ideas"; design under way on branch `routing-design` |
| Voice turn prompts | "probably not" (`docs/research/gap-analysis.md`); tones are built |
| Climb forecast without a course | not planned; live grade and ascent without a route are built (roadmap M2 "Climbs") |
| Live tracking, incident alerts | ideas in gap-analysis (L9, L10); not in the roadmap |
| Group rides, hazards, device-to-device sharing | "probably not" (gap-analysis) |
| Guided workouts | idea (roadmap "Ideas": Workouts) |
| Trainer control (FE-C), lights | ideas (roadmap "Ideas"); device types recognised only |
| Bike or sensor profiles, named page presets | not in the roadmap (gap-analysis S10) |
| GPS-off indoor mode | not in the roadmap; efficiency review 2 E13, open |
| Training load across rides | planned (roadmap M1 "Ride graphs": CTL/ATL) |
| Firmware update over Wi-Fi | idea (roadmap "Ideas") |
| Saved networks, ride upload over Wi-Fi, map catalogue | planned (roadmap M2 "Wi-Fi") |
| Call and message notifications | planned (roadmap M3) |
| A battery runtime figure | "Runtime to be measured on the device" (roadmap M0 "Power policy") |
| Hiding the two fields that are never fed (`dist_next`, `off_route`) | kept on purpose by decision 261228-134256-32 (`telemetry/sources.py:339-340`) |
| The route line without a map pack; re-elevating a route when a DEM pack arrives | planned (roadmap M2 "Routes") |
| USB map install (mass storage); region packs over Wi-Fi | planned (roadmap M1, M2) |

## The report's other sections

- **Snapshot lineage:** correct. 9459ba1 contains 38e34ae, cbc64ce and efa2459 at 80, 13 and 10
  commits.
- **"Preserve what works":** holds. Pause ride: 30 distinct records, 30 s timer, 92 s elapsed,
  valid CRC (224 m with the repo's position feed, not 240 m). A 25 s write outage keeps all 100
  points (`tests/test_replay_fixes.py::test_transient_write_error_loses_no_records`). A cut at
  27 s recovers 20 s.
- **"Local operation is a strength":** the spot checks hold (the browser FIT download leaves
  the sync flag alone, `wifi/api.py:345-359`; iOS writes FIT and index before the ACK).
- **"Keep the measured gains":** every figure matches decisions 108, 110, 111 and the SoC
  review. One basis for its "verify actual frequency": `power.py:281-287` never retries a
  refused `cpu_pm`, and `power.csv` logs the requested pair.
- **"What passed":** a clean checkout does skip the tests that need the unix port, because
  `tools/test.sh` runs pytest (step 2) before it builds the binary (step 3), and step 3 runs
  only `tests/test_build_mpunix.py`. This triage's first run in a fresh worktree gave 1,855
  passed and 53 skipped; with the binary in place 22 skip, so 31 tests ran only then (the
  report counted 42 at its commit). CI is always a clean checkout. Fix (S): build the unix
  port before step 2. **Done** on branch `fix-ride-file`: `tools/test.sh` builds the binary
  before pytest and passes its path to the tests. The simulator does skip the device watchdog and the threaded repair, as
  `main.py:23-33` says. The iOS SimLink tests tolerate zero rides, but
  `tools/ios-test.sh:62-69` seeds two, and a successful ACK with rides is covered by
  `SyncTests.swift` and `tests/test_link_engine.py`.

## What the report got wrong

1. **The headline.** No ride is lost silently in ordinary use; each case starts with a fault,
   and a storage fault is announced while it lasts. The false "Ride saved" afterwards is real.
2. **Three blockers that are not.** 12: the worker is merged, memory-safe when a job is dropped
   (12b), with no path found to the teardown race (12c); only the allocation check (12a) can
   crash. 13: needs the phone's index to fail first, and the device keeps the ride. 14: not in
   the current build, and no duplicate activity can follow (14b).
3. **Recorded design presented as defects (17 claims):** the radar strip's clipping, the banner
   over it and its absence under menus (261229-070000-46); joining lows across missing reports
   and the USB-host rules (261228-212656-42, 261228-181031-08); the watchdog fed by UI frames
   (261228-104225-28); three starts then the REPL (261227-232028-10); zoom mode's keys
   (261227-232629-14); touch in menus and map drag under the lock (261228-110638-26,
   261228-235951-45); the global ride ACK (261228-132925-33, 261228-133310-34,
   261229-172517-78); per-pack memory (261229-181500-98); the BLE queue's eviction order
   (261229-150311-62); the scale during an asynchronous zoom (261230-003452-106); the soft-off
   listen window (261228-181031-06); no dimming under a popup and searching while the sensor
   list is open (design docs and code comments, no decision record).
4. **Two claims that are wrong:** missing radar is already told from a clear (05c); set-up has
   Done, can be left with A or B and can be reopened (24c).
5. **Accelerated or inexact figures:** 44 restarts in 20 s is 9 with the real back-off (08c);
   "70 points" is 40 (01b); "invalid maximum HR" is only a non-finite number (25b); truncation
   is silent for GPX only (16c).
6. **Understated:** 21d is real on single-precision floats, likely on every ride, and feeds 03;
   31b fails the upload; 10b needs no rename fault; 20a lasts the whole later ride.
7. **Out of date:** 27b was fixed in 8cbf250 after the report's commit.
8. **Uncited repeats:** 02 (R5), 03 (R1), 13 (R11, R16), 21a/b (R9), 25 (R7, R14, F9), 30 (HS2,
   HS3, HS9, F4), 22e (U3), 23 (U4, U7), 24a (U8), 04a (U14), 26 (roadmap) were already written
   down in `docs/reviews/` or the roadmap.

## Not checked

- Nothing ran on a C706 or an iPhone. Device-only: whether the nRF cuts power in every state
  (30a), a write after unmount (11a), the dead-panel hang (11b), a hang before the watchdog
  (25d), the map worker's allocation failure (12a), 21d on the real build.
- All Swift is by reading: no toolchain on this host.
- Radar claims rest on a byte layout that has not been checked against a real radar.
- Device cost of 28b, 28c and a route load (27d): host figures and the docs' estimates only.

## Tests

Fixes made after the triage are marked in the rows above ("**Fixed**" in the last column)
and their tests have lost the xfail mark; the counts below are those of the triage itself.

`tests/test_triage_recorder.py`, `_ride.py`, `_power.py`, `_sensors.py`, `_nav.py`,
`_maps_link.py`, `_ui.py`: 80 tests. 77 are `xfail(strict=True)` with a reason naming the
finding, each checked with `--runxfail` to fail on its intended assertion; they pass the suite
today and fail it when a fix lands, which is the cue to remove the mark (decision
261230-110000-118). 2 belong to the two fixes above and pass; 1 checks the navigation
helpers. No test was added where the wanted behaviour is the owner's choice (09b, 10c, 15b,
16a, 16d, 23b) or needs the unit or Swift.

Branch `fix-sensors-alerts` (sensors, radar, GNSS reader, auto-pause, power, profile, UI)
removed 42 of the 77 marks with their fixes; the "Status" columns above say which. Its 35
remaining marks are the ride-file findings fixed on branch `fix-ride-file` (01 to 04a, 08c,
10, 11a, 21, 25g, 28b, 28c), the route findings left for the routing design (15 to 17), and
19c, 20b, 22d, 22d', 31c and 31d, which are open. New tests beside the marked ones:
`test_sensors_silent.py`, `test_ride_wheel_gaps.py`, `test_gnss_reader.py`,
`test_route_stale_fix.py`, `test_profile_validation.py`.

Branch `fix-ride-file` (ride file, recorder, clock, storage, link ride counts) removed 23 of
the 77 marks; three of them (08a, 08b, 25b) are among the 42 above. New tests beside the
marked ones: `test_record_save_result.py`, `test_record_clock_shift.py`,
`test_record_timeline.py`, `tests/mpy/test_save_flow.py`, `tests/mpy/test_utc_int_flow.py`.

With both merged (branch `merge-fixes`) 62 marks are gone and 15 remain, all open: 15a, 16b,
16c, 16e, 16f, 16g, 17a to 17c (the routing design), 19c, 20b, 22d, 22d', 31c and 31d.

Tests that assume the shape of the fix, to be rewritten by a fix that takes another: 07c
(asserts the route fields expire; a fix that dead-reckons from wheel distance differs), 11a
(assumes the shutdown waits through the `sleep_ms` hook), 18c (calls `MapPage._need_map`).
16f and 16g state a behaviour the owner may not want (keeping the earlier source file, noticing
a same-size edit); delete those two if so. Branch `xfail-cleanup`: 16f is fixed under the
owner's rule "keep the original" (decision 261230-164500-154: a failed operation does not
destroy what was there); 16g is left for the owner (no stated rule covers it; the
recommendation is in the 16g row above).

Branch `xfail-cleanup` (2026-12-30): of the 12 marks left in `tests/test_triage_*.py` (16b,
16c, 16f, 16g, 17a, 17b, 19c, 20b, 22d twice, 31c, 31d) 9 are removed with their fixes:
16b, 16c, 16f (under the owner's rule of decision 261230-164500-154), 17a, 17b, 19c
(decision 261230-220000-173), 20b (decision 261230-220100-174), 31c (its mark had been made
non-strict; the test now waits for both uploads and has no mark) and 31d (decision
261230-220300-176). Three remain, all the owner's: 16g and the two of 22d (the rows give
the recommendations). With sens-8 of the independent review (decision 261230-220200-175)
the suite goes from 13 marks to 3.

Branch `last-three` (2026-12-30, the owner's rulings): 16g fixed (decision
261230-231100-183) and 22d fixed (decisions 261230-231200-184 and -185: the owner's "don't
change the way the power meter behaves" was about negative power on the power bar only; every
value a sensor sends is used, under decision 163's precedence). 22d' stays the one mark: it
needs a sensor debug log of a coasting meter, and its test carries the owner's steps
(decision 261230-231400-186). The suite goes from 3 marks to 1.

Routing branch (2026-12-30): 15a, 16e and 17c are fixed and their tests in
`tests/test_triage_nav.py` no longer carry the mark. Left open of findings 15 to 17: 15b
(progress after a restart on a repeated course), 16a, 16b, 16c, 16d, 16f, 16g (route import
checks), 17a, 17b (climb and ascent lost by the simplification); the navigation core does not
touch the importer.
