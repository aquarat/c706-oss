# Routes and climbs

Routes copied to the device (GPX or FIT courses over USB), uploaded from the phone's browser
over the Wi-Fi hotspot ([wifi-admin.md](wifi-admin.md)), or sent from the phone or the desktop
tool with `route.put` over the device link are converted on the device to `.c7r`, drawn on the
map, followed for progress, and
used for distance and ascent to go, the route profile, climbs and the climb list. Without a
route, a live climb is tracked from the barometric altitude. No turn cues and no off-course
alerts: owner decision, 261228-134256-32-routes-without-cues-or-off-course-alerts.md.
Elevation for routes without any comes from DEM packs ([dem.md](dem.md)).

| piece | file |
|---|---|
| `.c7r` read / write (reference encoder) | `src/c706/route/c7r.py` |
| GPX reader (streamed), FIT course reader | `src/c706/route/gpx.py`, `fitcourse.py` |
| conversion GPX / FIT -> `.c7r` | `src/c706/route/convert.py` |
| profile: resampling, smoothing, ascent | `src/c706/route/profile.py` |
| climb detection, tracker | `src/c706/route/climbs.py` |
| live climb without a route | `src/c706/route/live.py` |
| progress matcher | `src/c706/route/matcher.py` |
| routes folder, index.json, `import_file` / `add_c7r` for uploads | `src/c706/route/store.py` |
| receiving a source file over the Wi-Fi hotspot | `src/c706/route/upload.py` |
| route upload over the link (`route.put`) | `src/c706/link/upload.py`, `engine.py` ([link-protocol.md](link-protocol.md) 3.9) |
| route manager `app.nav`, 1 Hz task | `src/c706/route/nav.py` |
| profile and climb fields | `src/c706/ui/route_view.py` |
| Routes menu, climb list | `src/c706/ui/route_menu.py` |
| host tool (convert, info, profile image) | `tools/route.py` |
| tests | `tests/test_route_*.py`, `tests/test_climb_*.py`, `tests/mpy/test_route_flow.py`, goldens `tests/golden/route/`, fixtures `tests/data/route/` |

Hooks in shared files (small): `app.py` (`app.nav`, `_init_nav`), `main.py` (the supervised
`nav` task), `config.py` (settings `climb_auto`, `climb_size`), `telemetry/sources.py`
(sources below), `ui/pages/data.py` (`make_cell` for the two fields), `ui/pageedit.py` (the
chooser offers them only where they fit), `ui/settings.py` (Menu > Routes),
`maps/catalog.py` (the region's `dem` object, recovery of `.c7d` swaps).

## Files on the eMMC

`<root>/c706/routes/`: the copied sources (`*.gpx`, `*.fit`, kept), the converted
`<id>.c7r`, and `index.json`, written atomically:

```json
{"active":"hills-loop","routes":[{"ascent":276,"climbs":2,"created":1767261600,
 "distance":12345,"elevation":"source","file":"hills-loop.c7r","id":"hills-loop",
 "name":"Hills loop","sha256":"<64 hex>","src":"Hills Loop.gpx","src_size":48211,"src_mtime":1767261000}],
 "version":1}
```

The id comes from the file name (lower case, `-` for anything else, numbered when taken). A
source whose size or modification time changed since its import shows up as new again and is
re-imported under the same id (review finding 16g, decision 261230-231100-183): one `stat` per
file, no hashing. The time is kept in whole seconds as the file system gives it (FAT: 2 s
steps), so an edit copied back within 2 s of the one imported is not seen unless its size
changed. A time of 0 or less (a clock never set) is not kept, and an entry without
`src_mtime` (imported before it was kept, or with no readable time) or a file whose time
cannot be read now is judged by its size alone, as before. A file whose time alone changed
(copied again unchanged) is imported again: one conversion, the same id. Uploaded sources also carry `src_sha256` (hex), by which `route.put` finds a file sent
twice.

### Files from outside the folder (link, Wi-Fi)

`store.import_file(root, path, name, dem=None) -> (True, id) | (False, reason)` is the one entry
point for a route file that arrived from outside `c706/routes` (decision 261229-082555-52):

- the format from `name`'s extension (`.gpx`, `.fit`, `.c7r`), else from the first bytes
  (`C7R1`, `.FIT` at byte 8, `<gpx` / `<?xml`);
- GPX / FIT: moved into the folder as `store.source_name(name, fmt)` (folders stripped, ASCII
  letters, digits, space and `-_.()` kept, anything else `_`, at most 48 characters plus the
  extension; the Wi-Fi upload uses the same rule, so a file sent either way gets the same name)
  and converted by `import_steps`; a file that does not convert is removed again, so it is not
  offered as new. An earlier source of the same name waits as `<name>.keep` while the new file
  converts and is put back when it does not, so a failed replacement leaves the route and its
  source as they were (a `.keep` found alone after a power cut is put back by the next import
  of that name);
- `.c7r`: checked and indexed by `store.add_c7r(root, path, name=None, replace=None)` (header,
  sections, CRC, distances; `ValueError` for a bad file).

`import_file_steps(...)` is the same as a generator (progress 0..1) for callers that yield,
and `store.ImportJob` holds one conversion's state (`converting` with progress, `done` with
the id, `failed` with a plain reason). On the running app, uploads go through
`app.nav.start_import_file(path, name, job)` into the one import queue (below).

## Import (`convert.Converter`)

1. Read points: GPX `<trkpt>` (track points win over `<rtept>`), coordinates parsed from the
   text exactly into 1e-7 degree integers (a point with a missing or empty `lat` or `lon` is
   skipped as a bad point, never read as 0 degrees), `<ele>` when present; FIT record messages
   (semicircles converted with integer arithmetic, `enhanced_altitude` or `altitude`) and the
   course name. Repeats closer than 1 m are dropped; past 100,000 points every other one. A
   GPX file without its closing `</gpx>` is cut short and refused ("the GPX file is
   incomplete"); a FIT file that ends before its last message is refused ("truncated").
2. Distance per point from local metric segments.
3. Elevation profile at 20 m (coarser for routes over 80 km, at most 4000 samples): from the
   file when at least half the points have elevation (smoothed: 60 m median, two 60 m means),
   else sampled from the DEM packs every step along the line (smoothed: 200 m median, tunnel
   and viaduct bridging above 15 %, two 100 m means; [dem.md](dem.md) has the measurements),
   else none.
4. Climbs on the profile (rules below).
5. Douglas-Peucker to 2 m, keeping the points at climb starts and tops. Then points are added
   on the original line (so the shape does not change) at each climb's start and top and
   wherever the profile the device builds again from the kept points (linear between points,
   resampled every step) would be more than 1 m off: the same Douglas-Peucker on the profile
   against distance. A straight road with rollers kept two points and lost its whole ascent
   on loading, and a climb whose ends fell on one kept point was dropped (external review
   261230, 17a and 17b); the 12 km test route now has 38 points where it had 26.
6. PNTS (distance along the original line, profile elevation at each point), CLMB, META,
   and WPTS: the file's waypoints (GPX `<wpt>` with `<name>` and a kind from `<sym>` /
   `<type>`; FIT course points other than turns, forks, climb categories, segment and distance
   markers, sharp curves and navaids), at most 64 (decision 261229-172445-73). Nav hands them
   to the map as `app.route_marks` ([map-labels.md](map-labels.md)).

**One import queue** (decision 261229-092757-59). Every route file goes through `app.nav`:

| source | how it gets there | call |
|---|---|---|
| USB copy | the rider picks Menu > Routes > "Import N new files" | `nav.start_import(names=None)` (`store.import_steps` on the file in place) |
| Wi-Fi upload | `route.upload` writes `<name>.<n>.part` (one per upload) in the routes folder; the queue moves it into place | `nav.start_import_file(up.path, name)` |
| link `route.put` | `link.upload` writes `routes/.upload/<sha>-<size>.part`, checked at `route.commit` | `nav.start_import_file(path, name, job, fmt, sha256)` |

The queue converts one file at a time in a task; on the device each step runs in a thread
(`main._in_thread`) with its own DEM file handles, never on the UI task. `hal.import_busy`
is True while a step is in its thread, so a power-off, reset or USB maintenance waits for
the step (at most 5 s) before storage is unmounted. A file already
waiting is not queued twice, and files waiting are not counted as new in the menu. State for
the front-ends: `nav.importing` (name, progress; the menu row "Importing <name>" and the
hotspot screen), `nav.queued` (waiting names), `nav.failed` (name -> reason until it imports;
the web page), `nav.job` (the latest conversion started: the link's `route.job`), `nav.busy()`
(running or waiting: the link answers `busy` to `route.put` / `route.commit`, the hotspot
does not stop for idleness). Files from outside (Wi-Fi, link) that do not convert are removed
(`store.import_file_steps`); a USB copy that fails stays where the rider put it.

When the queue runs dry the app says so once: for one new route, with the ride stopped and no
menu or popup open, a "Route loaded" popup with the route's name offers "Navigate now" (loads
it) or "Later" (closes by itself after 20 s); otherwise a "Route loaded" banner with the name.
Several new routes give one "Routes loaded" banner with the count. Each failure gives a
"Route not imported" banner with the file name and the reason.

Uploads over the hotspot (`route.upload`): `begin(root, name, size, free)` makes the name safe
(`store.source_name`, `.gpx` / `.fit` only), refuses over 16 MB or with less than 1 MB left
free, and opens a partial file of the upload's own, `<name>.<n>.part`, in the routes folder
(ignored by `pending()`; partial files of the name left by an earlier start are removed);
`write()` the pieces, `commit()` syncs and closes it and leaves it as `up.path` for the
import queue, which moves it into place at its turn (replacing a file of that name, whose
import then replaces the old route), `abort()` removes it. Two uploads of one name at once
each keep their own bytes and are converted in turn, the later replacing the earlier
(external review 261230 finding 31c).

Measured on a recorded day-long ride (about 15,500 points), MicroPython unix port on the
development machine: 1.8 s with the file's elevation, 0.9 s with DEM (3"), 1,786 points kept;
loading the `.c7r` and building the matcher and map path 25 ms. On the ESP32-S3 an estimated
30-60 s for the import (in a thread) and under a second to load.

## The .c7r file

As in [companion-app.md](companion-app.md) section 5.1, with the details of
261228-134301-32-c7r-details-fixed.md: canonical META JSON (`elevation`, `points_in`, `tool`
added), CLMB categories 0 (none) to 5 (HC), no CUES / STRS now. `tests/data/route/tiny.c7r`
pins the bytes for the phone app's encoder; MicroPython writes the same bytes
(`tests/mpy/test_route_flow.py`).

`WPTS` (optional, decision 261229-172445-73): W x 48 bytes, `i32 lat, i32 lon` (1e-7 degrees),
`u32` distance along the route in dm (0xFFFFFFFF: not worked out; the converter writes that
for now), `u8` type (FIT course_point: 0 generic, 1 summit, 3 water, 4 food, 5 danger, 9 first
aid, 39 toilet, ...), `u8` name length, `u16` 0, 32 bytes of UTF-8 name zero padded (cut at a
whole character). Written only when the route has waypoints, so other files keep their bytes;
read up to 64 entries; older firmware skips the section.

## Progress (`matcher.Matcher`)

261228-134259-32-route-progress-matcher.md: a monotone search window (40 m back, 300 m ahead,
growing after missed fixes) with a heading filter, five missed fixes = off the route (progress
frozen, the profile marker grey, nothing else), and a grid search with confirmation to rejoin
or to start mid-route. Out-and-back (legs 10 m apart), loops, figures of eight, leaving and
rejoining ahead or behind, a 2.4 km GNSS gap and 8 m GNSS noise are tested.

Below the speed at which the GNSS heading is trusted (2.5 m/s) the heading filter uses the
rider's own course, taken from the movement between fixes 8 m apart (`COURSE_M`), so a slow
ride home along an out-and-back route is not matched onto the way out (review finding 15a).
`Matcher(xy=...)` takes a line already in a local metric plane (a route found on the device,
[routing.md](routing.md)); `off_distance(lat, lon)` is the distance from any position to the
route.

Cost: 12,000-point winding route, 35 segment checks per fix; 26 µs per fix on CPython, 110 µs on
the MicroPython unix port, an estimated 3-4 ms on the ESP32-S3 (x30); building the grid 48 ms
on the unix port (about 1.5 s estimated on the device, once per load).

## The route manager (`app.nav`)

`Nav(app)` loads the route marked active in `index.json`; `load(id)`, `unload()`, `delete(id)`.
`app.route` is the loaded route's `overlay.Path`, which the map page draws under the ridden
track and above the roads (`MapView.render`). The supervised `nav` task calls `tick()` once a
second: baro calibration ([dem.md](dem.md)), the live climb, then, with a route matched and
a new fix since the tick before:

| channel | meaning | source (Navigation) |
|---|---|---|
| `route_left` | m to the end | `dist_to_go` "Distance to go" |
| `route_asc_left` | m of ascent to the end | `asc_to_go` "Ascent to go" |
| `route_eta` | UTC s at the moving average speed (>= 1.5 m/s) | `eta`, `time_to_go` |
| `route_along` | m done along the route | (none) |
| `climb_left`, `climb_asc_left` | to the top of the current climb | `climb_to_top`, `climb_asc_to_top` |

**Without a fix** (external review 261230 findings 07b and 07c, decision
261230-115800-123): `App.position_e7()` gives the driver's integer position only while the
`lat` channel is fresh (3 s after the last valid fix), and a fix feeds the matcher once. A
tick with no position, or with the fix of the tick before, updates nothing: the match and
the climb state are kept, arrival is not judged, and the channels above are not put again,
so "Distance to go" and the arrival time show no value 10 s after the last fix and come back
with the next one. One fix repeated no longer counts as the two fixes that confirm a match
or "End of route".

`Nav.step()` is `tick()` followed by the navigation core's tick (`app.nav.guide`,
`c706.route.guide`: destinations, re-routing, turn cues, the other navigation channels
`route_off`, `route_next`, `route_turn`, `dest_dist`, `dest_bearing`, and `route_eta` before
the ride has a moving average; [routing.md](routing.md), "Navigation"). `set_computed(route)`
makes a route found on the device the active route without a file; `clear_route()` drops it.
With "Re-routing" on, a rider who leaves an imported route gets a way back onto it within
the next 3 km, drawn as a second line (`app.detour`). A route file replaced on storage while
it is the active route is loaded again by the import queue (review finding 16e); an error in
the barometer's tick no longer stops the route's progress (17c).

Settings (Menu > Routes): "Climbs shown" (`climb_size`: all / medium and large / large only)
and "Switch to climb page" (`climb_auto`, off): when a climb of the route starts the app
shows the first page with a climb field, and goes back to the previous page after the top if
the rider has not changed page (no switch while a menu or popup is open).

The climb page (decision 261228-181031-01): the default pages have one, fourth, after the map
(layout 2: the climb field above the route profile), so the rider can page to it at any time;
the automatic switch is the option above. On a page with either field, holding D or E (the
side keys) changes the charts' scale: D in, E out, one step on the hold and one every 450 ms
while held; a click still changes the page. The steps are the fixed scales (climb: 500 m,
1, 2, 5, 10 km ahead; profile: 5, 10, 20, 50, 100 km from a tenth of it behind the rider) and
the automatic one (the rest of the climb, the whole climb before it, or the whole route),
sorted by the length they show now, so the automatic scale sits where it belongs (a 1.7 km
rest of climb between 1 and 2 km). A fixed climb scale shows the road past the top (the top
as a line with its elevation, later climbs coloured too); the window stops at the route's
end. "Scale 2 km" shows in the chart for 2 s after each step, also at the ends. The page menu
offers the same as "Climb scale" and "Profile scale". The scale is the field's `scale` key in
pages.json, written when the page is left or a choice is made (only when it changed). Without
a route the climb field says "A climb shows here when the road rises" until the live climb
starts.

## Climbs

Rules (261228-134258-32-climb-detection-rules.md): at least 500 m, 3 % and a score (length x
grade) of 1500; dips up to max(10, min(40, 15 % of the gain)) m and flats up to 1 km merged;
gentle approaches cut; max grade over 200 m; category from the score (Cat 4 8000 ... HC
80000).

On recorded mountain rides (barometric profile) the rules find the big climbs a rider would
name, and the DEM alone (the route as Google Maps would give it) finds the same ones with
their gain within a few per cent; a climb with a dip the DEM has and the barometer does not
can come out split in two.

## Climb and profile fields (`ui/route_view.py`)

Two large data fields that draw themselves (the pattern of `gnss_view.py`), offered in the
field chooser only where they fit:

| mode | min cell | profile field | climb field |
|---|---|---|---|
| full | 280 x 180 | to go and ascent to go, whole-route profile with elevation and distance labels, climb numbers, "you are here" | "Climb 2/5", category, distance and ascent to the top (large), current and average grade, the rest of the climb coloured by grade |
| graph | 150 x 96 | the two numbers, profile | one line of numbers, the rest of the climb |
| text | 90 x 40 | to go, ascent to go | to the top, grades |

Layouts 1, 2 and the wide cell of 3t are full; 3 to 8, the narrow cells of 3t and the
full-width map strip are graph; 10 and the narrow map cells are text. Before a climb the climb
field shows the next one ("Next climb in 3.2 km", its length, gain and grade); with no route,
the live climb ("Climbing": distance and gain so far, average and current grade). **Without
a route nothing is known about the road ahead, so there is no distance or ascent to the
top**; the full field says "No route: no distance to the top". With no climb it shows the
current grade. A climb that ends at the end of the route is over once "End of route" was given
(the position never passes the last point), with the "summit" sound. When a live climb ends
its look-back window starts again, the ring cursor included; before, samples of the climb
just ended could start a second "climb" on the way down (external review 261230 findings 18b
and 18a).

Colours: climbs by grade band (< 3, 3-6, 6-9, 9-12, >= 12 %) from `palette.grade_rgb()` (the
colour-vision palettes of decision 261228-130854-30), the rest of the profile grey, the part
ridden paler. The bands step in lightness, and the numbers carry the meaning.

Redraw: `poll()` compares an int key (marker column, distance in 100 m, state; for the climb
field the climb, 10 m to the top, half-percent grade) and draws only on change. Drawing the full
profile is one 1-px column fill per column: 1.0 ms on CPython, 0.95 ms on the MicroPython unix
port with the real gfx (an estimated 25-40 ms on the ESP32-S3, then the flush), poll 10-40 µs
there.

Climb list: Menu > Routes > Climbs on this route (number, where it starts, category, length,
gain, grade).

## Tests

`.venv/bin/python -m pytest tests/test_route_*.py tests/test_climb_*.py tests/test_dem_*.py -q`
(about 4 s): `.c7r` bytes and checks, GPX / FIT readers at every chunk size, conversion with
and without elevation (DEM from synthetic terrain), simplification bounds, the matcher
scenarios and its cost, store and nav (channels, restart, auto page, import task, no
storage), uploads (`tests/test_link_routes.py`: `import_file`, `source_name`, the upload
import with its popup and banner, one queue for USB / Wi-Fi / link files, a failed upload
removed; `tests/test_wifi_*.py` for the hotspot's side), climb rules, smoothing, the live climb, the chart scale (`test_climb_scale.py`:
step order, windows, label, D / E holds on the default page, menu, pages.json), the field goldens (`C706_UPDATE_GOLDEN=1`
rewrites them; mismatches go to `build/route-actual/`), and `tests/mpy/test_route_flow.py`
under the MicroPython unix port. Synthetic routes only; recorded rides were used privately
(scratch scripts) for the figures above.

## Not done

- Turn cues on an imported route's own line (they exist for routes found on the device and
  for the way back onto an imported route: [routing.md](routing.md), decision
  261230-134500-129). Off-course alerts and re-routing are built there.
- Measured device timings (all ESP32-S3 figures are estimates from the unix port x30).
- The route on a map page without map packs (the map page shows "No map data"); the ridden
  part of the route is not drawn differently on the map.
- Re-converting a route when a DEM pack arrives after its import (delete and copy again).
- `Ride.altitude_reset()` instead of touching `Ride._alt_s` (request to the telemetry owner).
- Elevation of FIT courses is taken as recorded; course points are not read.
- The phone app's `.c7r` encoder (uploads send the GPX / FIT source; decision
  261229-082555-50).
