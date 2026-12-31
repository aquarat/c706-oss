# Independent review of the 2026-12-30 change set

Reviewer: independent review session (agent), branch `fable-review` from `integration` 7bde96d.
No device work; nothing pushed.

Scope: everything on `integration` that is not on `main` (bf51e54): the review fixes, the status
bar, the map installer, the ride merge, routing and navigation, and the merges themselves; plus
the changes of earlier in the day that were already on `main` and had no independent review
(the core-0 map worker, the tile cache fix, the GSV rate, the lower map density, the music page).

Method: five tracks, each read by its own reviewer and re-checked here: `ride` (ride file,
repair, clock correction, merge), `net` (installer, HTTPS client, catalogue, Wi-Fi), `nav`
(routing and navigation above the C core, link ops, tools, documents), `c` (the C core, the
worker, lifetimes), `sens` (sensor, alert, power and UI fixes, status bar, the earlier changes).
The merges were read from their combined diffs. Probes ran on CPython with the simulator HAL,
on the MicroPython unix port (32-bit floats, the firmware's own FatFs and mbedtls) and on the
host C library with ASan and UBSan. The probes are in the reviewer's scratch directory; the
cheap ones are in the repository as tests (`tests/test_fable_review_*.py`). Finding ids carry
their track (`net-1`), as the tests' xfail reasons do.

"Reproduced" means a test or script showed it; "by reading" means the code is as described and
it could not be run here (device-only code, or it needs the unit).

## Verdict

**Recording a ride with this build: yes, after a tethered first start.** Nothing found loses or
corrupts a ride in normal use. The stop, the clock correction, the repair and the merge swap were
cut at every filesystem step, and again at every step of the recovery, with no case where the
original was gone and the replacement incomplete. The 24 h soak and all synthetic replay
scenarios pass (`C706_REPLAY_LONG=1`, 16 passed). A lone power meter behaves as on `main`,
second for second.

Three conditions:

1. **The merged tree has not run on the unit.** Routing was measured on build a85d2b4 and the
   installer on its own branch; for the merge of the two with the ride merge (7bde96d) the
   repository records no hardware run, and the ride merge is "untested on the C706" by its own
   decision records. Start it tethered first: boot, free internal RAM with the map page
   open, start and save a short ride, open Menu > Maps and Menu > Navigation once.
2. **Navigation is a trial, not something to rely on yet.** Fix nav-3 and nav-1 first, or ride
   with Menu > Navigation > Re-routing off and no destination left over from an earlier session.
   (Both are fixed on `fix-review-nav`; not on the unit until that build is flashed.)
   Its UI-loop gaps during a search have not been measured while a ride records (routing.md says
   so itself).
3. **Do not install maps over Wi-Fi until net-1 is fixed.** A power-off or reset during a
   download empties the partial file and loses its space on the storage for good. That does not
   touch a ride today, but the storage that fills up is the one rides are written to.
   **Met on branch `fix-review-net-ride`** (net-1 fixed, tested on the firmware's FatFs; not
   yet run on the unit: "Fixes after the review" at the end).

Fix before a ride that uses the feature:

| Before | Fix | Size |
|---|---|---|
| any map download on the unit | net-1: flush the partial file as it grows; stop the download in `power_off()` (done) | about 15 lines |
| a ride with navigation | nav-3: a kept destination must not replace a route loaded before the first fix | 3 lines |
| a ride with navigation | nav-1: one "Off route" per episode and a back-off while the new route never matches | about 10 lines |
| publishing a catalogue | net-2 (HTTPS only), net-7 (the routing folder) (both done) | about 6 lines, text |

Owner rules: steps and ferries only with the switch, gravel and off-road None by default, and
rides never refused for a charger all hold. **"HTTPS only for packs" does not hold** (net-2).
"Cancel deletes, a dropout keeps" fails in two corners (net-1, net-4). "Don't change the way
the power meter behaves" holds for one meter; with two sources decision 122 changes what is
shown (question 1 below). After the fixes (the end of this document) "HTTPS only" and "cancel
deletes, a dropout keeps" hold; the power-meter question is unchanged and still the owner's.
*Note, 2026-12-30: "Don't change the way the power meter behaves" was said about negative
power on the power bar only, not as a rule for power meters; it is not an owner rule to check
a build against (decision 261230-231200-184).*

## Summary

**Open after the fixes (branch `merge-review-fixes`, 2026-12-30: `fix-review-nav` and
`fix-review-net-ride` merged; nothing run on the C706):**

| Finding | Why it is open |
|---|---|
| sens-7 (Low) | **closed by the owner's decision** (2026-12-30, decision 261230-182400-164): a unit at or below 5 % still powers off while charging, "because the charger might not be fast enough to charge the device". No code change; not to be "fixed" |
| sens-8 (Low, new) | a suspicion confirmed by the fix session and left for a decision: a restarted wheel counter near its wrap can add a false distance; **fixed** on branch `xfail-cleanup` (decision 261230-220200-175: GNSS is the witness when it followed the wheel before the gap) |

Every other finding is fixed, c-1 and c-3 by reading (device-only C). Parts the fix sessions
left open on purpose, each said at its finding:

- net-1: no repair of clusters already lost on the device (FatFs has none);
- nav-9: a small pack with a road within 750 m of a place in the neighbouring pack still
  wins (it needs the packs' outlines, not rectangles);
- ride-5: lap and session positions still pass through floats (up to 0.4 m);
- sens-5: fixed as an agent's choice the owner can reverse (question 6);
- "Unconfirmed": the rename cross-link is not covered for the route store, the log rotations
  and a second cut inside the recovery; `getaddrinfo` blocking the loop is confirmed and not
  changed; a GNSS cold-start date in the future still fails the certificate check.

| Severity | Count | Ids |
|---|---|---|
| Blocker for a ride | 0 | |
| High | 1 | net-1 (fixed) |
| Medium | 14 | nav-3 (fixed), nav-1 (fixed), sens-4 (fixed), ride-4 (fixed), net-2 (fixed), net-3 (fixed), net-7 (fixed), c-1 (fixed by reading), nav-4 (fixed), nav-8 (fixed), nav-9 (fixed), c-2 (fixed), sens-3 (fixed), sens-1 (fixed) |
| Low | 25, and sens-8 added by the fixes | ride-1 (fixed), ride-2 (fixed), ride-3 (fixed), ride-5 (fixed for records), ride-6 (fixed), ride-8 (fixed), net-4 (fixed), net-5 (fixed), net-6 (fixed), nav-2 (fixed), nav-5 (fixed), nav-6 (fixed), nav-7 (fixed), nav-10 (fixed), nav-11 (fixed), nav-12 (fixed), c-3 (fixed by reading), c-4 (fixed), c-5 (fixed), c-6 (fixed), c-7 (fixed), sens-2 (fixed), sens-5 (fixed, an agent's choice), sens-6 (fixed), sens-7 (closed by the owner's decision 261230-182400-164), sens-8 (fixed, an agent's choice: decision 261230-220200-175) |

**Status of the `nav` and `c` tracks (branch `fix-review-nav`, 2026-12-30):** every `nav-*`
and `c-*` finding is fixed, each with its test's mark removed; c-1 and c-3 are device-only C
and are fixed by reading (the firmware image builds; nothing was run on the unit: the owner
was riding with it). Two of the unconfirmed suspicions were in these tracks and are confirmed
and closed ("Unconfirmed" below). Decisions 261230-161200-156 (a kept destination is
offered), 261230-161700-157 (off-route episodes) and 261230-163600-158 (names in bytes).
Still to do on the unit: the checks listed under c-1, a ride off the routing network (nav-1),
a start with a kept destination (nav-3), and the route preview opened from the map page
while its map is still drawing (c-2).

**Status of the `net`, `ride` and `sens` tracks (branch `fix-review-net-ride`, 2026-12-30;
the list is the section "Fixes after the review" at the end):** every `net-*`, `ride-*` and
`sens-*` finding is fixed except sens-7 (kept, and since closed, by the owner's decision: 261230-182400-164) and sens-8, which is new (Low:
a suspicion confirmed and left open). Decisions 261230-164500-153 (the installer),
261230-164500-154 (the ride repair) and 261230-161000-155 (auto-pause with a quiet sensor).
Tested on CPython and the MicroPython unix port; untested on the C706.

**Where the two branches met** ("The merge of the two fix branches" at the end): both closed
the suspicion that a route search and the map installer do not exclude each other, each with
its own text for the search's refusal. There is one now (decision 261230-172600-159).

## Findings

### High

**net-1. A power-off or power loss during a map download empties the partial file and loses its
clusters for good.** Reproduced.

- Evidence: `maps/catalog.py:562-576` (`RegionDownload.write()` never syncs; the only syncs are
  in `abort()` and `finish()`); FatFs writes a file's size and first cluster to its directory
  entry only on sync or close. `App.power_off()` (`app.py:930`) stops a ride merge but not an
  install job, and `hal/device.py:529` unmounts with the `.part` still open.
- Run on the unix port's FatFs (the firmware's oofatfs) over a RAM disk: 8,388,608 bytes
  received; after the cut the `.part` is 0 bytes, the resume offset 0, and 8.4 MB of the volume
  belong to no file (filling the volume confirms it). An unmount with the file open gives the
  same. Test: `test_power_loss_on_fat_keeps_the_partial_file_and_loses_no_space`.
- Consequence: the download starts again from 0, and up to 673 MB (the UK pack) stays allocated
  to nothing. "Partial downloads > delete" frees none of it and the firmware has no repair for
  lost clusters. Repeated, the storage fills until neither maps nor rides fit.
- Likelihood: medium to high. A UK download takes 28 to 49 minutes by decision 134's figures;
  the rider's own power-off is enough.
- Why the tests missed it: `test_power_loss_resumes_with_new_objects`
  (`tests/test_install_engine.py:521-527`) has its child process call `f.flush()` every 10 ms
  ("what a card would have by now"). The firmware never does. Decision 136 says a power loss
  keeps the partial file.
- Fix (about 15 lines, low risk): a `RegionDownload.sync()` that flushes, called from
  `Job._transfer` every 1 to 4 MB; end the install job in `App.power_off()` before the unmount.
  Space already lost needs a format or a PC's file system check.
- **Fixed** (decision 261230-164500-153; map-install.md "Power loss"). The partial file is
  synced after its first chunk and every 1 MB, `App.power_off()` stops the job first, and a
  resume starts at the size read back from the storage. On the unix port's FatFs (FAT16, and
  FAT32 with a partition table), cut after every sector write of a 5.2 MB transfer (10,423
  cuts): the file has the size of its last sync, at most 1 MB behind; 4 of the cuts leave one
  cluster allocated to nothing, the others none; FAT32's free count can read up to 1 MB high.
  Not built: a repair of lost clusters on the device (FatFs has none; the residue is listed in
  map-install.md). The existing test's own `flush()` is gone. Untested on the C706.

### Medium

**nav-3. A destination kept over a restart replaces the route the rider loads before the first
fix.** Reproduced (`test_a_route_loaded_before_the_first_fix_is_not_replaced_by_a_saved_destination`).

- Evidence: `route/guide.py:276-283` (`_load` asks again for the kept destination, to go without
  a preview), `:661-682` (`route_changed` leaves that request), `:465`.
- Scenario: guidance was still on at the last power-off (arrival needs 30 m; stopping 50 m short
  never clears it). Next ride: the rider loads a GPX route indoors, the first fix arrives, the
  route is unloaded, the index's `active` cleared, and the unit guides to the old destination.
- Fix: in `route_changed()`, drop a pending request whose source is `restart` and save. 3 lines.
- **Fixed** (branch `fix-review-nav`, decision 261230-161200-156): a kept destination is an
  offer ("Continue navigation?"), never a request that starts by itself; loading a route
  forgets it, and drops one the rider resumed that is not followed yet. The test has both
  shapes (unanswered, resumed) and lost its mark; question 3 stays open for the owner, with
  the options in the decision.

**nav-1. Off the routing network, a new search every 20 s, each with banners and tones.**
Reproduced on CPython and the unix port (17 searches, 17 "Off route" and 17 "Route updated" in
340 s; test `test_one_off_route_banner_while_the_rider_stays_off_the_network`).

- Evidence: `guide.py:959` (`_rerouted` resets `_off_told`), `:848-865`, `:912-914` (only the
  20 s gap limits it). A rider more than 40 m from any way in the pack (a park footway: plain
  footways are left out; a new road) is off every new route at once.
- Each re-route is 3.4 to 3.8 s of search with UI gaps of 0.4 to 0.5 s and a 1.5 MiB block by
  routing.md's own figures, not measured while a ride records.
- Contradicts decision 129 and routing.md ("one alert per episode"). `tests/test_nav_guide.py:
  404-408` asserts the repeat and never counts banners.
- Fix: no second announcement within an episode; back off (20, 40, 80 s) while the new route has
  never matched. About 10 lines. Until then: Re-routing off.
- **Fixed** (branch `fix-review-nav`, decision 261230-161700-157): an episode lasts until the
  rider is on a route again; "Off route", "Route updated" / "Way back found" and "No way back
  found" are each given once in it with their tone; the gap between searches doubles from
  20 s to 320 s while no found route is reached, and is 20 s again once the rider has moved
  300 m. The same held for a way back to an imported route ("Way back found" every 20 s) and
  for "No way back found" (again at every 300 m). `tests/test_nav_guide.py` now counts the
  banners. The run of the finding: 3 searches, one of each banner in 120 s.

**sens-4. A real stop with a quiet BLE speed sensor no longer stays auto-paused through GNSS
drift. Fixed.** Reproduced (`test_stop_with_a_quiet_ble_speed_sensor_stays_paused_through_gnss_drift`).
The assumed zero now gives way only to GNSS travel: 3 m/s or more, or 2 km/h or more with 25 m
of ground covered (decision 261230-161000-155). The 5 s and 8 s bursts give no resume and no
distance; a sensor that goes silent while the bike moves still never pauses the ride. A
failed sensor and a start from a stop resume in about 6 s at 11 km/h, about 15 s at 9 km/h.

- Evidence: `sensors/arbiter.py:96-100` (decision 122) drops the sensor's assumed zero whenever
  `gnss_speed` is 2 km/h or more; after 4 s `speed` is the GNSS drift.
- A 240 s stop with drift of 0.8 m/s for 5 s in every 30: 7 auto-resumes, 29 s and 11 m counted
  as riding; with 8 s bursts 53 s and 34 m. On `main`: none. ANT+ sensors are not affected (they
  keep sending a measured zero).
- Decision 122 calls this "delays an auto-pause by a few seconds".
- Fix (10 to 15 lines): drop the assumed zero only on stronger evidence (GNSS above the
  threshold for several seconds and 20 to 30 m moved), or a higher threshold while auto-paused.

**ride-4. The full-scan repair keeps a ride only up to its first unreadable byte and removes the
original. Fixed.** Reproduced (two tests in `tests/test_fable_review_ride.py`). The full repair
now copies message by message, goes on past a damaged region, reads its copy back and keeps a
damaged original as `<name>.fit.bad`; the repair from a checkpoint is read back as well
(decision 261230-164500-154, `tests/test_ride_repair_salvage.py`).

- Evidence: `record/recorder.py:1403-1428` (`_repair_full` removes the part after writing the
  prefix, or when the scan found no record); the `.bad` rule at 1411-1418 applies only when no
  message parses at all. New today: `_repair_done` (1244-1252) sends a file that was closed
  whole and read back at Save down this path after deleting its checkpoint.
- A 3,600-record part with one record's header byte flipped: damage at record 1800 leaves 1,800
  records and no original; damage at record 0 leaves nothing. With a checkpoint the tail repair
  keeps the bytes but lists a file that `fit.check` refuses (a repaired file is never read back,
  against decision 120's wording).
- Likelihood: low (needs a damaged byte). Consequence: the rest of a ride that was on storage.
- Fix (about 10 lines): when more than 4096 bytes lie beyond the last good message, rename the
  original to `.fit.bad` instead of removing it (the merge has this rule as `TORN`).

**net-2. Packs are fetched over plain HTTP in three ways.** Reproduced, three test cases.

- Evidence: `maps/install.py:756` (`client.get(f.url, ...)` without `secure_only`);
  `catalog._join_url` takes any absolute URL and any `base`. With the catalogue served over
  HTTPS, an absolute `http://` pack URL, an `http://` base, and a 302 from HTTPS to HTTP each
  ended "installed" with the pack requested over plain HTTP.
- `tests/test_wifi_client.py:297` says "allowed for hashed files": deliberate, and against the
  owner's rule, decision 134 and map-install.md ("no plain fallback").
- Consequence: the content is still checked against the SHA-256 from the HTTPS catalogue. The
  rule is broken, and a catalogue can make the unit send requests to any `http://` host,
  the rider's own network included. A `map_catalog_url` that is itself `http://` is accepted,
  and then nothing is authenticated (only `settings.json` can set it).
- Fix (about 6 lines): `secure_only=True` for the files of an HTTPS catalogue; refuse other
  schemes in `url` and `base` then.
- **Fixed** (decision 261230-164500-153; the owner's rule wins, question 4). No request goes
  to an address that is not `https://`: the catalogue's own, a file's `url`, `base`, a
  redirect; each ends with a plain message. An `http://` `map_catalog_url` is refused too.
  The one plain request left is the `Date` lookup of a device with no time; it now sets only
  the TLS stack's clock, and the device's clock comes from the catalogue's HTTPS answer.

**net-3. The catalogue's folder deny list is passed on FAT by case or a trailing dot. Fixed.**
Reproduced with the real installer on FatFs: three extra files of one region replaced
`c706/config/settings.json`, `c706/config/pages.json` and a ride's `.fit`; deleting the pack
then removed all three. `safe_dir()` now compares in lower case without trailing dots (commit
below). Still open by design: `c706/maps` is an allowed folder, so a catalogue can name
`installed.json` or another region's pack; an allowlist of names would close that.
**That part is fixed too:** in `c706/maps` an extra file must be `<region id>.<ext>` with an
extension other than `.c7m`, `.c7d`, `.json`, and no two files of a catalogue may go to one
place on the device (compared as FAT does).

**net-7. The documented upload command puts routing packs where the router does not look.**
By reading, with a test (`test_documented_folder_for_routing_packs_is_the_one_the_router_reads`).

- `docs/design/map-install.md:305`, maps.md, decision 135, the `mkcatalog.py` help and
  `tests/install_helpers.py` say `--extra .c7n=routing:c706/routing`; `routing/pack.py:28`
  reads `c706/maps` (routing.md agrees). routing.md also has the builder writing a `"net"`
  object that the device does not read. The two branches each chose a scheme.
- Consequence: an upload job written from map-install.md publishes routing packs that install,
  verify and are never found. Nothing is broken today: the live catalogue has no `files`.
- Fix: one folder, in text (question 5).
- **Fixed** (decision 261230-164500-153): `c706/maps` in map-install.md, maps.md, routing.md,
  the `mkcatalog.py` help, the tests and `tools/map_install_check.py`. The installer also
  finishes an interrupted swap of a `.c7n` there and counts one copied over USB as part of its
  map pack. A test installs the Oakham routing pack through the installer and finds it with
  `routing.pack.pack_for` at once (the router lists the folder at every search).

**c-1. A soft reset during a route search leaves the worker notifying a deleted task.** By
reading (device-only code).

- Evidence: `mod_c7map.c:332-334` (`xTaskNotifyGive(s_aux_waiter)`), `:501-512`, `:412-424`;
  patch 0003 runs the quiesce before `mp_bluetooth_deinit()`, which releases the GIL, so the
  search thread can post a slice after the quiesce and is then deleted while waiting.
- Consequence: a panic or heap damage at the reset, or every later search failing with
  `EBUSY` ("data") until the next reset, and a 5 s wait in the Router's finaliser.
- Reach: Ctrl-D, mpremote or a raw-REPL tool while a search runs. The app only uses
  `machine.reset()`, so a rider cannot reach it; the benches and sync tools can.
- Fix (about 15 lines): wake the waiter through a semaphore, not a task handle; run the board
  hook again after `mp_thread_deinit()`.
- **Fixed by reading** (the code is compiled only for the ESP32-S3; the image builds; not run
  on the unit): the semaphore; a second hook after `mp_thread_deinit()` (patch 0004,
  `c7map_worker_threads_ended()`) that lets the slice end and frees the worker; and
  `Router.close()` asks the worker whether a slice of that Router is posted
  (`c7map_aux_active`) instead of waiting for a busy mark the deleted thread cannot clear.
  To check on the unit: Ctrl-D during a long search, then a search after the restart, and
  `c7rt.heap()` before and after.

**nav-4. A turn less than 15 m before the next is dropped: a staggered junction announces the
second turn.** Reproduced (`test_a_staggered_junction_announces_the_first_turn`): 5 m before a
left turn the banner and tone say "Right". `routing/cues.py:77, 218-224`. Fix: keep the first
cue ("Left, then right"). About 10 lines. **Fixed:** the first cue is kept at its place with
the second as its `then`: "Left in 100 m, then right", "Left, then right", the `nav_left`
tone, the name of the way after the second.

**nav-8. A destination sent while a re-route search runs starts a second search beside it.**
Reproduced as a model of the device's ordering; the outcome on the unit is by reading.
`guide.py:390-417` (`_drop_request` cancels only `dest` jobs; `_begin` does not look for a
running one). On the unit the second `Router` gets `EBUSY` from the worker, shown as "Routing
data error", or two 1.5 MiB blocks are held. Fix: cancel the running job in `_begin` and wait
for it. About 12 lines. **Fixed** (`Guide._start`): the running search is cancelled and the
new one starts when its thread has come back; the same for two destinations in a row and
for a re-route beside a destination's search that is still ending; free memory is checked
when the waiting search starts. Host tests with a model of the thread; untested on the unit.

**nav-9. The smallest pack whose rectangle holds both ends is used even when it has no road at
either.** Reproduced with two overlapping packs: "No road near that point", and a route once
only the larger pack is installed. `routing/pack.py:302, 311-323`. Latent until neighbouring
country packs ship. Fix: on `no_road`, try the next pack. About 10 lines. **Fixed:**
`packs_for()` lists every pack that holds the ends, smallest first, and the search goes on
to the next on "no road" or "no way"; a re-route now asks for packs that hold the rider and
the destination (it asked for the rider's place only). Still open: a small pack with a road
within 750 m of a place that lies in the neighbour snaps to that road and wins; that needs
the packs' real outlines, not rectangles.

**c-2. The route preview's map view shares the tile cache and the worker with the map page and
does not wait for it.** Reproduced with the fake worker (`test_a_second_view_waits_for_the_
worker_before_it_fetches`); the screen is by reading. `ui/nav_ui.py:469`, `maps/view.py:634-659`.
The preview fetches into the shared cache while the page's batch is on the worker, gets
`EBUSY` and shows the route on a blank background. An overwrite of payloads the worker reads
was not reproduced in 351 tries, and `c7map.c` bounds every read: wrong pixels at worst.
Fix: wait for an idle worker before the fetch (2 lines, see "Not applied" below).
**Fixed:** `MapView.poll()` fetches only while the worker is idle. The reason it was not
applied (a view that is not polled may never collect its job) is met by an owner mark: a
finished batch is not "busy", a view collects and cancels only its own batch, and a job that
lost the worker to another view starts its canvas again. Host tests with the fake worker
(both canvases equal to those of a view alone); the screen on the unit is untested.

**sens-3. Total ascent drops its reference at every gap of all altitude sources. Fixed.** Reproduced
(`test_ascent_is_kept_across_a_short_gap_in_altitude`): a 300 m climb on the barometer with a
4 s gap every 30 s counts 177 m (298 m on `main`). `telemetry/ride.py:530-540`, from the fix of
finding 22c. Fix: keep `_alt_ref` when the same source returns. 3 to 5 lines.
Ascent is now counted on a copy of the smoothed altitude that is kept through a gap of the same
source (298 m in the test); grade and VAM still stop and start again (22c), and a source
switch, a ride started in a gap and a barometer calibration still start the reference again.

**sens-1. The display retry ended at the error it is there for. Fixed.** `_start_hal` took
`MemoryError` from `lcd.init()` since finding 25a; `_retry_display` still caught `OSError`
only, so a second failure left a dark unit for the session. Its own test used a display that
came up at the first retry.

### Low

- **ride-1. `compat.atomic_write` is not atomic on FAT** (`extmod/vfs_fat.c:247-253`: rename
  onto a name is unlink, then rename). Reproduced for the ride index: a cut between the two
  left no `index.json`, every ride unsynced again. **Fixed for the index** (it reads
  `index.json.tmp` when the main file is missing). Open: `settings.json`, `profile.json`, the
  BLE bonds, the link keys and the sensor store use the same call with no fallback; the same
  three lines in `compat.read_text` would cover them all. **Fixed for every user:**
  `compat.read_text` reads `<path>.tmp` when the name gives nothing, and the next
  `atomic_write` gives the temp file its name first. Cut at every step for settings, pages,
  profile, sensors, link keys, bonds and the route index (`tests/test_atomic_write_users.py`)
  and after every block write on the firmware's FatFs (`tests/test_fat_rename.py`).
- **ride-2. Fixed.** "Ride not saved / Nothing was recorded" while an earlier part of the same ride is
  kept and recovered at the next start (`recorder.py:719-723`). Reproduced; wording only. The
  result is now "partial" with that part: "Ride not finished", "0:00:40 of 0:03:20 kept. The
  file is finished at the next start."
- **ride-3. Fixed.** The start-up repair's thread and a ride that is on share one pack buffer per
  message type (`fit.py:149-169`, `recorder.py:1321-1339`). By reading for the thread switch;
  the test injects it. A message in one file can carry the other's values. Very unlikely.
  The repair's writers now pack in their own copies of the message types
  (`recorder._RepairWriter`); the live ride allocates nothing more.
- **ride-5. Fixed for records.** Positions reach the FIT file through 32-bit floats: up to 1.6 m in longitude
  (reproduced on the unix port). Decision 119 covered time only. Records now take the fix in
  integers from the GNSS driver (`Recorder.position`, `fit.semicircles_e7`), exact to a
  semicircle; the float conversion no longer adds its own 1.2 m. Lap and session start and end
  positions still come from the float channels (`ride.Acc`): up to 0.4 m at 52 degrees.
- **ride-6. Fixed.** The full-scan repair holds the file twice in memory: a 6 h part fails with 1.3 MB
  free ("Ride not recovered" at every start, and a `.tmp` left). Older code, now also reached
  from the journaled path. It now reads and writes in 4 KB pieces (a 6 h part in a 400 KB heap
  on the unix port) and removes its `.tmp` on any failure (decision 261230-164500-154).
- **ride-8. Fixed.** A finished part that is shorter than its header says merges without a notice
  (962 of 1,200 records) against decision 143 ("a damaged part stops the merge"). The merge now
  refuses it before anything is written: "<id>.fit is damaged".
- **net-4.** Cancel pressed during the attempt that gives up keeps the partial files and says
  "Resume download continues it" (`install.py:599-602`). Reproduced. About 6 lines.
  **Fixed:** a batch that ends for any reason with Cancel pressed ends as cancelled and its
  partial files go.
- **net-5. Fixed.** A region id could hold a NUL, a backslash or control characters; with a NUL
  FatFs cut the name and the clean-up removed `installed.json`.
- **net-6.** Negative sizes are accepted (the free-space plan can be made to pass on a full
  storage); `"size": 1e999` ends the catalogue task and the screen stays at "Getting the map
  list"; the number of regions is unbounded (a 512 KB catalogue takes 5.6 MB of heap).
  **Fixed:** a size is a whole number of bytes, zero or more; at most 512 regions; whatever a
  catalogue holds, the screen ends in "The map list could not be read".
- **nav-2. Fixed.** Cancel after a restart left the destination in `nav.json`.
- **nav-5. Fixed.** Without a routing pack, leaving an imported route says "Finding a way back", then
  "No way back found"; no search runs. Now "Off route" with the distance, and the straight
  line at once; the same with routing switched off or a search refused.
- **nav-6. Fixed.** Turn banners and "to go" ignore imperial units. Feet (to 50 ft) below
  0.2 mi and miles now, for the turn, "Off route", "Route updated" and "Way back found".
- **nav-7. Fixed** (decision 261230-163600-158). The 48-character name limit is in characters:
  a name in 3-byte characters makes `nav.status` and `nav.recent` answer `too big` at the
  smallest frame, and its `nav` event is dropped. link-protocol.md promises "at least one
  row per page". A name is now kept to 48 characters and 80 bytes of UTF-8, cut at a
  character: the largest reply with a name is 144 bytes of the 160.
- **nav-10. Fixed.** Preferences other than the defaults build the 4096-entry cost table twice
  per search (about 0.8 s on the unit by the code's own figure). The navigation core gives
  the preferences to `Router(prefs=)`: one table, and none for a second search with the same
  preferences.
- **nav-11. Fixed.** A `t` in `nav.json` that is not a number makes `nav.recent` answer
  `internal`. Read as 0, in the guide and again in the engine.
- **nav-12. Fixed.** A way back found for a route the rider has since replaced is attached to
  the new route. Loading or unloading a route now cancels the search, and a result is used
  only for the route it was started for.
- **c-3. Fixed** (by reading, with c-1). Waits counted in ticks of 10 ms: 5 s in
  `router_close`, 20 s (GIL held) in `job_stop_raw`, up to 40 s in the quiesce against a 30 s
  watchdog. Only a stuck worker or c-1 gets there. Use `pdMS_TO_TICKS()`. Now 2 s each, in
  milliseconds; the two soft-reset hooks together wait 6 s at most.
- **c-4 (and nav-13). Fixed.** `NetPack.close()` keeps its 8 KB internal DMA buffer until the
  collector runs, after every search. `maps/pack.py` gives its own back at once. Now freed
  in `close()` and when opening fails (untested on the unit; `maps.pack.Pack` does the same
  there).
- **c-5. Fixed.** `c7route_init` accepts a cache size that wraps its 32-bit sum (ASan: heap
  overflow in `tile_put`). Not reachable on the unit (32-bit integers, negatives refused);
  the host and the 64-bit unix port accept it. The size test is now made in 64 bits.
- **c-6. Fixed.** With 32-bit floats a found route's first and last points round to 16 world
  units (about 0.5 m) and one near-duplicate point is added. Only the offset goes through a
  float now; the unix port gives the same points as CPython.
- **c-7. Fixed.** Signed overflow in `c7route_snap` on a corrupt shape payload (UBSan). Wrong
  numbers, then a "data" failure; no memory error. A delta that takes a point more than
  2^24 units from its tile is refused as data, in `c7route_snap`, `c7route_shape` and
  `c7route_trace` (the same sum in all three); the new test runs clean under ASan and UBSan.
- **sens-2. Fixed.** Since finding 25e, a restart the app asks for within 60 s of its start counts as
  a failed start: three in a row (USB maintenance, the self-test, the installer's restart) and
  the next start stays in the REPL. `c706_boot.request_repl()`, `request_diag()` and the new
  `planned_reset()` (called by `hal.reset()`) now clear the count; a start that fails without
  asking still counts.
- **sens-5. Fixed (an agent's choice the owner can reverse, question 6).** Night level 0 % still gives a unit no key lights (24d floored the day level only;
  auto night is on by default). The night level now has the day level's floor of 5 %: the
  menu starts there, a stored 0 loads as 5, and the policy applies the floor. The dimmed level
  may still be 0 (a key undims). power.md says how to allow 0 again.
- **sens-6. Fixed.** The unmount waits for the ride repair's thread only; the route import's thread
  does not set `storage_busy`. By reading. The import's thread step now sets `hal.import_busy`
  (its own flag, so the two writers cannot clear each other's) and `storage_idle()` waits for
  both. The route search's thread (`route/guide.py`) only reads and is not waited for.
- **sens-7.** A flat unit on a charger without a USB host powers off 31 s into a ride.
  Reproduced; known and kept by decision 144. Listed because it touches the charging rule.
  **Closed by the owner's decision, 2026-12-30** (261230-182400-164): "If it's below 5% and
  charging it should turn off because the charger might not be fast enough to charge the
  device." The behaviour is wanted; no code change.

### Unconfirmed

- A cut inside FatFs's `f_rename` can cross-link two names; the sweep or the repair then frees
  the chain of the file that survives. The merge is the exposed case (its parts are already
  removed). Needs fault injection at the block device. **Confirmed and fixed for the rides
  folder and `atomic_write`.** On the firmware's FatFs over a RAM disk, cut after every block
  write: with two or more other files in the folder the rename is two writes and both names
  lie on one chain between them. The ride saved a moment before (the rename at Save) and a
  merged ride were then 9,582 and 8,004 bytes of the next file written. `recorder.unshare`
  (first at start) and `compat.unshare` separate such names by copy; about 55 and 65 further
  cuts inside that recovery per folder layout all end with the ride whole. Not covered:
  renames in the route store and the log rotations; a second cut between
  the two removals inside the recovery (decision 261230-164500-154, second part;
  architecture.md, "Files on the data volume"). **The map installer's swap is fixed too:**
  cut after every sector write of the rename that installs a finished file (137 cuts on
  FAT16, 177 on FAT32, ten folder layouts), 3 cuts left the pack and its `.part` on one
  chain; the old recovery renamed one onto the other and the pack was damaged by the next
  file written. A pack is too large to copy apart at start-up, so both names are removed
  together and the pack is fetched again (`catalog.finish_swap`; map-install.md "Power
  loss").
- `socket.getaddrinfo` blocks the loop: with dead DNS on a joined network, up to about 21 s
  against the 30 s watchdog. **Confirmed by reading, not changed.** MicroPython's
  `asyncio.open_connection` calls it in line (`extmod/asyncio/stream.py:103`, "TODO this is
  blocking!"); lwIP in the pinned ESP-IDF tries each server 4 times with waits of 1, 1, 2 and
  3 s (`DNS_MAX_RETRIES`, `dns.c`), 7 s per server and up to 3 servers. The UI stands still
  for that long at every attempt while DNS is dead; the watchdog is not reached. A fix
  (one lookup per session, or the lookup in a thread) needs the unit.
- A route search and the installer do not exclude each other: neither `Guide._refused()` nor
  `Installer.refusal()` looks at the other, so a search can read a `.c7n` the installer is
  replacing, and a search thread's 16 KB stack can be asked for while a download has about
  26 KB of internal RAM left. **Confirmed and fixed, from both sides** (the `nav` track
  found it with a test: with the installer's Wi-Fi on, a destination was searched for; the
  `net` track by reading: a destination from the phone can arrive while the pack list is
  open). As merged (decision 261230-172600-159): `Guide._refused()` answers `wifi` ("Wi-Fi
  is on" / "Leave Menu > Maps to find a route.", link `err` `wifi`) while the Wi-Fi station
  is on, the installer's pack list is open or a download runs; the installer does not open,
  nor delete a pack, while a search runs or the thread of a cancelled one has not come back
  ("A route is being found" / "Try again when it is done"). The `net` branch's own text for
  the first half ("Maps are being installed", link error `busy`) was dropped in the merge:
  one text and one link value. Tests `test_no_search_while_wifi_is_on_for_the_map_installer`,
  `test_a_route_search_and_the_map_installer_exclude_each_other`,
  `test_a_cancelled_search_keeps_the_map_installer_out_until_its_thread_ends`. The memory
  figure is by reading; not measured.
- A wheel sensor that restarts inside a silence of under 64 s with its count near the wrap can
  pass a false distance of up to 40 m/s times the gap (the old 100-revolution cap is gone).
  **Confirmed, and fixed on branch `xfail-cleanup` (sens-8; decision 261230-220200-175:
  with GNSS speed following the wheel in the seconds before the gap and a fix all through
  it, a returning count above twice what GNSS saw plus 20 m gives the GNSS distance; on a
  trainer or in a tunnel the count stands).** Reproduced through the ANT+ decoder, the arbiter and the ride
  (`test_a_restarted_wheel_counter_adds_no_distance_at_a_standstill`, strict xfail): a speed
  sensor at count 65,236, silent for 40 s at a standstill with a fix and restarted from 0,
  adds 631 m. The bounds: ANT+ speed sensors (16-bit count) only when the count is within
  1,000 revolutions of its wrap (the decoder drops larger steps), so about 1.5 % of restarts
  that fall in a silence of 4 to 64 s, and at most 999 revolutions (2.1 km); an ANT+ wheel-torque
  power meter (8-bit count) at every such restart, at most 255 revolutions (537 m); BLE
  sensors not at all (32-bit wheel counts: the step is refused, and a reconnect starts a
  new baseline). A silence over 64 s is a new baseline. Decision 124 names this bound and
  accepted it. Not fixed: nothing in the sensor's data tells a restarted count from one that
  survived the gap. With a fix, GNSS could be the witness (refuse a count far above the GNSS
  distance of the gap), but a trainer by a window has a fix that never moves and a healthy
  sensor whose dropouts would then lose their distance; telling those apart needs the two
  sources' agreement before the gap as state in the ride. Left for a decision.
- A truncated `.c7n` opens (the header's size is not compared with the file) and fails only
  when a search needs a tile past the cut. **Confirmed and fixed** on `fix-review-nav`: with
  90 % of the Oakham pack a trip of 4 km was found and one of 6 km failed with "Routing data
  error". `NetPack` now compares the file's size with the header's and refuses the pack when
  it is opened (test `test_a_routing_pack_that_is_cut_short_is_refused_when_opened`).
  (A pack the installer put there could not be cut short: size and SHA-256 are checked
  before the swap. The check is for packs copied by other means.)
- GNSS time without a fix sets the clock for certificate dates; if the module's cold-start date
  is 2020 or later, a first use indoors fails with a certificate error. **Confirmed by
  reading and fixed for dates in the past:** `gnss.py` passes any RMC date from 2020 on to
  the clock without a fix, `hal.clock.utc()` returns it when nothing better exists
  (`gnss_nofix`), and the installer then counted the clock as set, so the `Date` lookup was
  never tried. A time before 2026-12-01 is now no time (`install.CLOCK_FLOOR`). A cold-start
  date in the future would still fail.

## One-line fixes applied

Each in its own commit, with its test's xfail mark removed:

| Finding | Change |
|---|---|
| net-3 | `maps/catalog.py` `safe_dir()`: the folder name is compared in lower case without trailing dots |
| net-5 | `maps/catalog.py` `Region`: the id has to pass `_plain_name()` |
| nav-2 | `route/guide.py` `cancel()`: saves after dropping a request |
| sens-1 | `main.py` `_retry_display()`: takes any exception, as `_start_hal` |
| ride-1 | `link/store.py` `_index()`: reads `index.json.tmp` when `index.json` is missing or unreadable |

Not applied although small, because they change behaviour on the unit that cannot be checked
here: the worker wait in `MapView.poll()` (c-2: a view that is not polled may never collect
its job), `NetPack.close()` freeing its buffer (c-4), `pdMS_TO_TICKS` (c-3), the C check of
c-5, and the night level's floor (sens-5: the owner's choice). (The first four were applied
later on `fix-review-nav`, still without the unit: see each finding.)

## Tests added

`tests/test_fable_review_ride.py`, `_net.py`, `_nav.py`, `_sens.py`, `_c.py`: one test per
reproduced finding, `xfail(strict=True)` with the finding in the reason (decision
261230-110000-118), each checked once with `--runxfail` to fail on its own assertion. The
tests of the five fixes above pass and have lost their marks.

Gate (`tools/test.sh`) on this branch: 2656 passed, 21 skipped, 44 xfailed, and 226 passed in
the MicroPython gate. On `integration` 7bde96d before the review: 2640 passed, 21 skipped,
12 xfailed, 226 passed. The 32 new xfails are this review's open findings.

On `fix-review-nav` (from `integration` b5a175b, 2026-12-30), `tools/test.sh --san`: 2728
passed, 17 skipped, 29 xfailed, and 226 passed in the MicroPython gate. The 15 marks that are
gone are nav-1, nav-3 to nav-12, c-2, c-4, c-5 and c-6 (c-1, c-3 and c-7 had no marked test;
c-7 has a test now). The tests that load the C library also pass under ASan and UBSan, and
the ESP32-S3 image builds; it was not flashed.

## Checked and found sound

- **The merges.** No function, method or dictionary key defined twice in `src`, `sim`, `tools`
  or `tests`; the decision index matches the files (no duplicate, none missing); the manual
  resolutions in `app.py`, `main.py`, `power.py`, `ui/settings.py`, `config.py`, `hal/base.py`,
  `maps/pack.py`, `link/store.py` and `route/guide.py` keep both sides. One thing fell between
  two branches: net-7.
- **Power cuts in the ride paths.** Open, write, flush, sync, close, rename and remove wrapped,
  with loss of unsynced appends, torn writes and FAT's two-step rename; a cut at every step of a
  stop with a clock step (29 steps), a plain stop (16), an urgent stop (17), a recording ride
  (up to 167), a merge (54), and again at every step of the recovery (up to 1,557 points): no
  bad state, no journal applied twice with damage, recovery never raised.
- **The save result.** `fit.Check` reads the header CRC, the declared size, every message
  boundary and the file CRC from a new handle; truncation and flipped bytes are refused. A 6 h
  ride is about 620 KB; the check is estimated under 1 s on the unit, against a 30 s watchdog.
- **FIT content.** 16 clock scenarios (no clock, steps both ways, midnight, negative time zone)
  and 60 random merges decoded with fitdecode, CRC on: consistent times, totals and laps;
  overlapping parts refused. Check, retime, repair and a merge of two 3 h rides run in a 320 KB
  heap on the unix port.
- **Power meter.** The same stream through `main` and `integration`: zero differing seconds
  for one meter (BLE or ANT+) in power, average, NP, kJ and the recorded value.
- **Wheel gaps.** 1,600 fuzzed rides: no double counting; the under-count falls from about
  17 % to 0.5 to 2 %.
- **Critical battery, stale positions, radar expiry, profile numbers, the page hint and the
  status bar, the GSV rate, the music page**: as their commits say. Of 79 xfail marks at the
  triage, 67 were removed: 65 with the test body unchanged, two rewritten to the shape of
  their fix (the unmount wait, the clock correction of decision 121) and not weakened. The 126
  goldens changed by the status bar differ only in its rows.
- **TLS.** Under the unix port's mbedtls with the firmware's store: a valid chain accepted;
  self-signed, unknown CA, wrong host, expired and not-yet-valid refused; no path without
  verification. `tools/mkcerts.py --check` reproduces `certs.py` (118 roots, none expired).
- **Wi-Fi credentials.** In NVS only; not in logs, the web API, the link or the goldens; no
  network name, MAC or token in today's diff.
- **Downloads.** Size and SHA-256 checked before the swap; wrong lengths, stalls, a full
  storage and a changed file on the server handled; cancel and dropout told apart except net-4.
- **The hotspot web app's new endpoints** (`.fit.bad` download and delete) serve only names
  the folder lists.
- **Steps and ferries, gravel and off-road.** 400 random trips on a pack with steps and ferry
  edges: none used or snapped to with the switch off, on the C core, the Python reference and
  the unix port; defaults agree in the settings, the profile, the link and the menu.
- **The C search.** 1.44 million mutated tile payloads and 600 corrupted pack files under ASan
  and UBSan: no memory error, no hang (only c-7). 1,272 routes equal to the Python reference in
  cost, path and records; the cap returned "too long" 429 times with nothing written past the
  block. 319 existing C-facing tests pass under the sanitizers.
- **The worker, one view.** Canvas and tiles held by the root pointer until the result is
  collected; the slice reads only the Router's own block; the worker touches no Python object.
- **Link ops `nav.*`.** NaN, infinity, wrong types, junk CBOR and a 5,000-character name are
  refused or cut; nothing raises out of the session.
- **The routing pack format.** A reader written from routing.md matches the builder byte for
  byte on four packs.

Covered only by reading (compiled out on the host and the unix port): the worker task, every
GIL release, the wait loops, the `heap_caps` branches, all of `mod_lcd.c`.

## Documents against the code

- link-protocol.md: the name limit is characters, not bytes, and "at least one row per page"
  fails for such names (nav-7); `left` is given before the rider reaches the route (its length
  plus the distance to it), where the table says "absent until the first fix on the route";
  `LINK_ERR` has "no pack", which is never sent and is not in the `err` table. **All three
  put right** on `fix-review-nav`: the limit (nav-7), the table's text for `left`, and the
  unused "no pack" entry is gone.
- map-install.md and decisions 134 to 136: "no plain fallback" (net-2), "a power loss keeps
  the partial file" (net-1), the deny list (net-3, fixed), the routing folder (net-7);
  maps.md says `catalog.recover()` runs at boot, it runs when the installer is opened.
  (All corrected with the fixes: the documents now say what the code does.)
- routing.md and decision 129: "one alert per episode" (nav-1); the preview time "scaled by
  road type" is one speed. **Both put right** on `fix-review-nav` (nav-1; routing.md now says
  one speed for everything ridden).
- Decisions 106, 126 and maps.md: "nothing runs on freed memory after a soft reset" holds for
  map jobs, not for a search slice (c-1); "every method but cancel raises EBUSY" (`close()`
  waits); waits called "well under 10 ms" are 5 s and 20 s (c-3). **Put right** in maps.md
  and routing.md with c-1 and c-3; the two decision records stand as written.
- Decision 126 gives 1.2 s for the 12.7 km search, decision 132 quotes the same bench at 1.6 s.
- Hardware figures: routing.md "On the C706" and "In the running app", decisions 126 and 132
  and the installer's "verified on the C706" lines have no kept bench output in the repository;
  they could not be re-checked.
- `compat.py:264, 293` ("never a mix"), decision 124 ("for any gap"; the decoder drops deltas
  of 1,000 or more), decision 122's consequences (sens-4), build.md on 25e (sens-2).

## Disagreements with decisions, not defects

- Decision 113: unclassified lanes are hidden at zoom 13 and below, so routes and the preview
  ("small roads 69 %") lie over blank ground there.
- Decision 128: a kept destination resumes after any restart, days later, with no preview.
  (Changed by decision 261230-161200-156: it is offered and needs the rider's yes.)
- Decision 132: 1 MiB of spare PSRAM beside the search block. routing.md has the Python heap
  growing by 2 MB over the first searches and keeping it. If it grows like that from the
  3.4 MB free while riding, less is left than the 2.6 MB a search asks for, and later
  re-routes are refused ("Not enough memory", then the straight line). Not measured with a
  ride on.
- Decision 134: the unauthenticated HTTP `Date` also becomes the clock's "net" source, which
  outranks the RTC for six hours and is trusted for GNSS aiding. (Changed with net-2: that
  date now sets only the TLS stack's clock; the device's clock takes the `Date` of the
  catalogue's HTTPS answer. Decision 261230-164500-153.)
- Decision 143: the merge confirmation does not say that a part is already synced; a phone that
  has uploaded it gets the outing twice.

## Open questions for the owner

1. **Power meter with a second source.** With one meter nothing changed. With a BLE meter that
   goes silent while connected and an ANT+ meter still sending, `main` could show 0 W for the
   rest of the silence (it depended on timing); now the live meter takes over after 3 s. The
   same for cadence, and "Zero offset" no longer targets the silent meter. Is that inside
   "don't change the way the power meter behaves"?
   *Answered by the owner, 2026-12-30: with two sources of the same kind the ANT+ one is
   preferred and BLE is the fallback (decision 261230-182300-163); a single meter behaves
   exactly as before, which is tested against the arbiter as it was.*
   *Note, 2026-12-30: the quoted sentence was about negative power on the power bar only
   (decision 261230-231200-184); the question's premise does not hold, decision 163's answer
   stands.*
2. **A flat unit on a charger without a USB host** still powers off 31 s into a ride
   (decision 144 keeps this). Wanted?
   *Answered by the owner, 2026-12-30: yes (decision 261230-182400-164; sens-7 closed).*
3. **A destination kept over a restart:** should it expire, or ask first? (Built as "ask
   first, never start by itself" on `fix-review-nav`, decision 261230-161200-156, which lists
   what to change for an expiry or for resuming inside the same ride.)
   *Answered by the owner, 2026-12-30: "Continue to sounds good": it stays an offer
   (decision 156 confirmed).*
4. **Plain HTTP for packs whose hash came over HTTPS:** the code allows it on purpose. Your rule
   says HTTPS only; confirm that the rule wins. *Answered: the rule wins (net-2 fixed).*
5. **Routing packs: `c706/maps` or `c706/routing`?** The router reads the first, the installer's
   documents name the second. *Answered: `c706/maps` (net-7 fixed).*
6. **Night level 0 %:** floor it at 5 % like the day level? *Done as an agent's choice (sens-5);
   power.md says how to allow 0 again.*
7. **The first run of the merged build on the unit:** who does the tethered check, and should
   the hardware figures' bench output be kept in the repository from now on?

## Fixes after the review (branch `fix-review-net-ride`, 2026-12-30)

A fix session took the `net`, `ride` and `sens` tracks; the `nav` and `c` tracks are on branch
`fix-review-nav`. Each finding above has its own note; this is the list. No device work: every
"fixed" here is tested on CPython and on the MicroPython unix port (its FatFs and mbedtls), and
untested on the C706.

| Finding | Status | Commit |
|---|---|---|
| net-1 (High) | fixed: the partial file synced as it grows, closed at power-off, resume from the file's size | 8fcbe3a, 3701ba9 |
| net-2 | fixed: HTTPS only; the one plain `Date` request sets the TLS clock only | 0262e4d |
| net-3 (the part left open) | fixed: names in `c706/maps`, no two files for one place | 09dcc1a |
| net-4 | fixed | 8fcbe3a |
| net-6 | fixed | 09dcc1a |
| net-7 | fixed: `c706/maps` | d08548d |
| ride-1 (the other users) | fixed centrally in `compat`; the POI file reads through it too | ca9335c, bbb5db3 |
| ride-2 | fixed | 5ec097a |
| ride-3 | fixed | f4ecfba |
| ride-4 | fixed: the original kept as `.fit.bad`, records salvaged past the damage | 4222e0e |
| ride-5 | fixed for records; lap and session positions still pass through floats (up to 0.4 m) | 06b098e |
| ride-6 | fixed (the repair streams) | 4222e0e |
| ride-8 | fixed | 24b8e0f |
| sens-2 | fixed | 59ef09e |
| sens-3 | fixed | 4bb0e46 |
| sens-4 | fixed (decision 261230-161000-155) | b90a3c3 |
| sens-5 | fixed as an agent's choice: the night level has the day level's 5 % floor | 508ebbe |
| sens-6 | fixed | 74f2864 |
| sens-7 | closed by the owner's decision, 2026-12-30 (261230-182400-164): wanted, no code change | |
| sens-8 (new, Low) | fixed on branch `xfail-cleanup` (decision 261230-220200-175); was open: a restarted wheel counter near its wrap can add a false distance | 27c2970 |

The "Unconfirmed" list, for these tracks:

| Suspicion | Outcome |
|---|---|
| a cut inside FatFs's rename cross-links two names | confirmed on the firmware's FatFs; fixed for the rides folder and `atomic_write` (separated by copy), and for the installer's swap (both names removed, the pack fetched again). Open: the route store, the log rotations, a second cut inside the recovery |
| `getaddrinfo` blocks the loop | confirmed by reading (7 s per DNS server, up to 21 s, at every attempt); not changed |
| a route search and the installer do not exclude each other | confirmed by reading; fixed (2d27d6f). The search's refusal is `fix-review-nav`'s "Wi-Fi is on" (link `err` `wifi`) since the merge, not this branch's "Maps are being installed" (`busy`) |
| a restarted wheel counter | confirmed (sens-8); fixed on branch `xfail-cleanup` |
| a truncated `.c7n` opens | not possible for a pack the installer put there; otherwise the `nav` track's (fixed there: `NetPack` refuses it when it is opened) |
| GNSS time without a fix as the certificate clock | confirmed by reading; fixed for dates before 2026-12-01 (0262e4d) |

New decision records: 261230-164500-153 (the installer), 261230-164500-154 (the ride repair,
and names that share clusters after a rename), 261230-161000-155 (auto-pause with a quiet
sensor).

Gate (`tools/test.sh`) on the branch: 2822 passed, 18 skipped, 28 xfailed, and 227 passed in
the MicroPython gate; before, on `integration` b5a175b: 2656 passed, 21 skipped, 44 xfailed,
226 passed. Of the 44 marks, 17 were removed with their fixes (9 `net`, 4 `ride`, 4 `sens`)
and one was added (sens-8); the 28 left are the 27 of other tracks and earlier reviews, and
sens-8. The firmware image builds in the pinned container.

Still open for the owner: question 7 above (questions 1, 2 and 3 were answered on
2026-12-30, see there), and the first run on the unit. For
the map installer that run should include a real download, a power-off during it and "Resume
download" (map-install.md, "The owner's checks").

## The merge of the two fix branches (branch `merge-review-fixes`, 2026-12-30)

`fix-review-net-ride` merged into `integration` (ffbc8aa, which holds `fix-review-nav`, the
iPhone destinations and the packs tooling). No device work; the image builds and was not
flashed. What the two sessions had done twice, or differently:

| Where | `fix-review-nav` | `fix-review-net-ride` | Merged |
|---|---|---|---|
| a route search beside Menu > Maps | refused while the station is on or a download runs: `wifi`, "Wi-Fi is on" / "Leave Menu > Maps to find a route.", link `err` `wifi` | refused while the pack list is open or a download runs: `maps`, "Maps are being installed" / "Try again when Menu > Maps is closed.", link `err` `busy` | one reason, `wifi`, with the nav branch's text and link value, for the station, the open pack list and a download (decision 261230-172600-159) |
| the installer beside a route search | left to the other session | the pack list does not open and no pack is deleted while `Guide.job` is set: "A route is being found" | the net branch's, asking `Guide.searching()`: a cancelled search counts until its thread has come back (the nav branch's `_thread`, finding nav-8) |
| `guide.LINK_ERR` | the unused "no pack" removed, `wifi` added | `maps` added (sent as `busy`) | the nav branch's; no `maps` |
| a `.c7n` that is cut short | `NetPack` refuses it when it is opened | not possible for a pack the installer put there; "the `nav` track's" | both true: fixed |
| the routing pack's folder in the documents (net-7) | `c706/maps` came with the packs tooling | `c706/maps`, and "the device does not read `"net"`" | one text in routing.md and map-install.md |
| `If-Range` at the packs' host | (packs tooling) measured on the host: not honoured, the SHA-256 check catches a spliced part | map-install.md listed it as relied on and honoured | the measurement stands |
| `compat.py` | `clip_text` | `read_text` with its `.tmp` and `.cp` fallbacks, `unshare`, the `atomic_write` recovery | all of them |

Not changed, seen while merging: the deletion of a pack asks for a running search when its
row is tapped and not again when "Delete" is confirmed, so a search that starts while the
question is on the screen is not seen (decision 261230-172600-159, "Consequences").

Open findings: none of this review's. sens-8 was fixed on branch `xfail-cleanup` (decision
261230-220200-175); sens-7 was closed by the owner's decision on 2026-12-30:
261230-182400-164.

Gate (`tools/test.sh --san`) on the merged tree, with the firmware image built: 2902 passed,
17 skipped, 13 xfailed, and 227 passed in the MicroPython gate (before the image was built,
four tests of the build waited for it: 2898 passed, 21 skipped). Of the 44 marks on `integration` b5a175b, 15 went with the
`nav` and `c` fixes and 17 with the `net`, `ride` and `sens` fixes; sens-8 was added. The 13
left are sens-8 and 12 of the earlier external review (`tests/test_triage_*.py`), none of
this review's other findings.
