# Roadmap and feature backlog

What we want the firmware to do, in roughly the order we intend to build it. Status per item:
**done** (verified on a C706), **built** (works in the simulator and tests, not yet on hardware),
**in progress**, **planned**, **idea** (not yet committed to). Decisions behind items are in
`docs/decisions/`.

## M0: foundations

- **done** Repository, decision log, documentation layout, licence.
- **built** Containerised MicroPython 1.29 / ESP-IDF 5.4.2 build for the C706 (ESP32-S3, 32 MB
  DIO flash, 8 MB octal PSRAM); image 2.8 MB of the 15 MB app slot. Forgejo CI workflows written
  and their commands run locally; not yet run on the runners.
- **built** Desktop simulator: the real app on CPython over byte-level nRF and GNSS emulators,
  browser view with keys and touch, synthetic rides and GPX/FIT replay, headless screenshots.
- **built** Flash tool next to the vendor firmware (app slot only, vendor bootloader kept, backup
  and restore incl. otadata); tested against a fake flash only.
- **built** First-power-on kit: verified full-flash backup gate, on-device self-test of every
  peripheral, raw capture modes (nRF, GNSS, ANT+, BLE), host tool to collect results, persistent
  crash log — `docs/hardware/bring-up.md`, `docs/design/diag.md`.
- **built** The real firmware image boots to the app in Espressif's ESP32-S3 QEMU with a
  self-check (imports, PSRAM, pixel-identical drawing, card, settings, map tiles) —
  `docs/design/qemu.md`. CI workflow written, not yet run on the runners.
- **built** Real-ride replay, soak and fault injection (owner's Strava rides, 24 h soak, sensor
  and GNSS loss, eMMC full, power cut, clock jumps) — `docs/design/replay.md`.
- **built** Task supervision with restart and a progress-fed watchdog; start-up shows a screen
  before slow work; ride repair from a checkpoint after a power cut.
- **built** (untested on the C706) Persistent event log (2026-12-29): the console's log lines in
  `c706/logs/events.log` with uptime and UTC, written every 30 s or at once for failures, at
  ride end and power-off, rotated at 512 KB, repeats summed up; download from the Wi-Fi web
  app, the link protocol (`logs.get` `name: "events"`) or `bringup.py pull` —
  `docs/design/diag.md`.
- **built** (untested on the C706) Sensor debug log (2026-12-29, after the ride with power
  dropouts): Menu > Sensors > Sensor debug log, off by default; every ANT+ page and nRF channel
  status, the ANT manager's decisions, BLE notifications, UART health each second and GC pauses
  in `c706/logs/sensors.slg` (4 × 4 MB, about 800 KB per hour), downloads from the Wi-Fi web
  app or `bringup.py pull`, `tools/sensorlog.py` explains each gap — `docs/design/diag.md`.
- **built** Power policy: backlight dim and night level, CPU 80–240 MHz scaling, ordered
  power-off, auto power-off, save and power off at critical battery, power log —
  `docs/design/power.md`. Runtime to be measured on the device.
- **planned** Hardware bring-up on the owner's C706 (`docs/hardware/bring-up.md`).
- **planned** Act on the review findings still open in `docs/reviews/` and the prioritised list
  in `docs/research/gap-analysis.md`.

## M1: a usable bike computer

- **built** Garmin-style **data pages**: any number of pages, layouts of 1 to 10 fields, each field
  a chosen source in chosen units; on-device page editor (keys and touch).
- **built** (owner, 2026-12-28; branch `drag-scroll`, untested on the device) Menus that scroll
  with a drag on the touch screen, following the finger, with a fling and rest on a row; rows are
  rendered once into an off-screen ring and copied at the drag offset (owner's idea); key
  navigation unchanged. The map pans by dragging (snapshot frames, re-centre button and 20 s
  timeout). Decision 261228-235951-45, `docs/design/ui.md` ("Drag scrolling and map panning").
- **built** Field sources: speed, distance, times, clock, HR, power (instant, 3/10/30 s, lap, avg,
  max, NP, kJ, W/kg, %FTP), cadence, altitude, grade, VAM, ascent/descent, temperature, battery,
  zones, time in zone, laps, calories, sunrise/sunset, gears, balance.
- **built** **Background graphs** coloured per column by HR/power zone, or a **solid zone colour**
  block, or plain, per field.
- **built** ANT+ decoding (HR, power, speed/cadence, shifting, Di2, radar) through the nRF.
- **built, untested on hardware** Ride types (Road, Gravel, Mountain bike, E-bike, E-mountain
  bike, Indoor) with nothing asked at power-on or at the start: a default in Menu > Ride, a
  paired sensor that carries a type (an e-bike's sensor, or any bike-mounted sensor given one
  in its menu) sets the ride's once it has been present for 30 s of riding, the rider can
  change it during the ride and afterwards in Menu > Rides (the FIT file is rewritten by a
  journaled copy). FIT sport / sub_sport per type; indoor rides take speed and distance from
  the wheel and carry no positions. `docs/design/ebike.md`, decisions 261230-182000-160 to
  -162. Open: what Strava and Garmin Connect make of each type (first uploads). A trainer's
  own speed and distance for indoor rides: built from FE-C pages 16 and 25 (decision
  261230-231300-185), untested on a trainer.
- **built, unverified on the radio** E-bike over ANT+ LEV (device type 20): battery, assist
  mode, range, motor share, the bike's speed and odometer as fields, FIT record fields, a
  status icon, a low-battery notice (`docs/design/ebike.md`, decision 261230-182500-165). The
  stock nRF has no channel for device type 20 by the offline analysis, so the channel may
  never open: the bench steps with the owner's bike are in ebike.md. The ride type works
  without it, through the bike's ANT+ speed/cadence or power sensor.
- **built** ANT+ preferred to BLE between two sources of the same kind, BLE as the fallback
  (owner, decision 261230-182300-163); one meter alone is read exactly as before.
- **idea** Several paired ANT+ sensors of one type with the channel handed to whichever is
  there (two bikes with ANT+ power meters): today a second one replaces the first.
- **built** Calmer sensor notifications: a loss is announced after 10 s, once per sensor in
  5 min, the banner and its sound together (owner report, 2026-12-29; `docs/design/ui.md`,
  decision 261229-091551-58).
- **built** BLE sensors on the ESP32 (heart rate, cycling power incl. balance and zero offset,
  speed/cadence, battery), one sensor manager over ANT+ and BLE with auto-reconnect and source
  priority, sensors menu (search, pair, detail, calibrate) — `docs/design/ble.md`.
- **built** SRAM AXS over ANT+: gears, component batteries, remote buttons (Function 1/2/3
  single/double/long) mapped to actions such as page changes, learn mode, "Record ANT+ pages"
  capture; Quarq over ANT+ with zero offset and auto-zero — `docs/design/axs-controls.md`.
  Needs a capture from the owner's bike to confirm the button bytes.
- **built** Optional zone-coloured **HR bar** under the status bar and **power bar** near the bottom
  edge, each with a value label, per-page hide; text that steps down in size before shortening;
  condensed digits sized per row; recording-state banners, alerts, touch lock while riding,
  colour-vision-safe zone colours, first-run setup — `docs/design/ui.md`.
- **built** A quieter **status bar** (owner request, 2026-12-30; decisions 261230-131900-139 to
  -141): the page position shows for 2 s under the bar after a page change instead of sitting in
  it; the battery is the percentage with a small battery mark, or the gauge alone (Display >
  Battery); every icon in one 16 px box at an even pitch. Not seen on a C706 yet.
- **built** **GNSS diagnostic field**: sky plot, per-satellite SNR bars (L1/L5), fix type,
  DOPs, estimated accuracy, TTFF; adapts to the cell size — `docs/design/gnss-view.md`.
- **built** GNSS NMEA parsing, Airoha wake/init, baud probing; GSV every fix with a sky view,
  every 5th with the IN VIEW field, off otherwise; GLL, VTG, ZDA off; the receiver's output
  watched and its configuration sent again after a restart, rate-limited (decisions
  261230-034619-110, 261231-155600-198, -199). **planned** A-GNSS data source
  (from the companion app, and over Wi-Fi).
- **built** **GNSS page** (a page type, not a default page): sky plot by constellation, the
  error drawn to scale from the receiver's GST ellipse, DOPs, per-constellation counts, L1 /
  L5 C/N0 columns; GST every fix; **constellation switches** in Menu > GNSS, set with
  `$PAIR066` and read back (decisions 261231-142900-195 to -197); GPS + Galileo + BeiDou by
  default (decision 261231-155600-200) — `docs/design/gnss-page.md`. **planned** TTFF per
  constellation set; current per set needs a meter on the battery (the C706 cannot measure
  it); L1-only mode.
- **built** Ride recording to FIT with crash recovery, laps, auto-pause (resumes at 2 km/h, no
  distance while paused), auto-lap, ride summary.
- **built** (untested on the C706) Ride history (2026-12-29): a summary record per ride in
  `c706/rides/history.bin`, written at save and worked out in the background for older rides
  (from the FIT session, or the records); Menu > Rides (list, a ride's summary, totals for
  week / month / year, delete with confirmation); the end-of-ride summary uses the same rows;
  figures and totals on the Wi-Fi web app's Rides tab — `docs/design/telemetry.md` "Ride
  history", `docs/design/ui.md`.
- **built** (untested on the C706) Ride graphs (2026-12-29): heart rate, power, elevation,
  temperature and speed of a past ride, from its summary's "Graphs" rows, by ride time or
  distance, zone colours, a reading line; columns made in one pass over the FIT records and
  cached per ride — `docs/design/telemetry.md` "Ride graphs". **planned** summary fields in the link protocol's
  `ride.list` for the phone app; per-lap detail; training load (CTL/ATL) from the stored TSS.
- **built** "Ride paused" warning when moving after a manual pause (no auto-resume) and a
  "Moving, ride not started" reminder (decision 261228-130853-30).
- **built** Colour-vision palettes (standard, red-green, blue-yellow, high contrast) for every
  colour that carries meaning, checked by simulated colour-vision deficiency (decision
  261228-130854-30).
- **idea** Our own nRF firmware for full ANT+ control, installed and recovered through the
  vendor's ESP32 → nRF update path only (`docs/research/nrf-own-firmware.md`); waiting on a
  reverse-engineering study of the update path and bootloader.
- **built** Settings and rider profile as JSON on the eMMC.
- **planned** USB mass-storage mode for copying rides, routes and maps.

## M2: maps and navigation

- **built** Map region pack format, builder (from OSM extracts) and C renderer; map page with
  heading-up/north-up, zoom, ridden track. **built** north indicator on the map (turns with a
  heading-up map; a tap switches Heading up / North up, saved to the page) and the OSM
  attribution moved off the map to the page menu, Menu > About and the web app (decisions
  261229-150617-64, -65; owner feedback after a 7-hour ride). Full redraws estimated on the S3 at
  ~24 ms rural, ~70 ms small town, 127–231 ms in a city centre for the rasteriser alone
  (decisions 261227-233617-01, 261227-235515-11); about 300–370 ms for a whole Bristol z15
  redraw once Python, LCD flush and tile reads are counted (`docs/design/maps.md`); to be
  measured on the device.
- **built** Map page back at once after a page switch: the retained canvas shows in the first
  frame (about 50 ms instead of 0.55-0.6 s in central London), the current map follows in the
  next pass (decision 261229-204911-100). **open** the first visit after boot (about 1.7 s
  estimated): prepare at start-up or in idle time, for the owner to decide.
- **built** Sea areas on the map (OSM water polygons, class 0 drawn as water; open sea left
  out of the pack and filled from all-sea parent tiles) and country packs built in parts:
  `gb` (United Kingdom, 673 MB, DEM 27 MB) and `es-canarias` (Canary Islands, 16 MB, DEM 1 MB),
  built 2026-12-29, not yet on the device (decisions 261229-181500-97, -98;
  `docs/design/maps.md`, "Sea areas", "Country packs"). Open: free space for 718 MB and about
  2 h of USB copying at 99 KB/s (owner). **built** (2026-12-30) packs open lazily (their
  cache and directories only once a view meets their box, given back when out of view), and
  several packs in one view draw every pack's areas before any pack's lines (decision
  261230-230000-191).
- **built** (2026-12-30) **The first country packs, published**: `gb` United Kingdom
  (1,119 MB), `es-canarias` Canary Islands (31 MB) and `za` South Africa (531 MB), each a
  map pack, an elevation pack and a routing pack with node elevations, on the pack host
  with their catalogue; built, checked (`tools/packs/check.py`: readers, tiles and views
  drawn, trips found in the device's 1.5 MiB, steps and ferries only with the switch) and
  verified from the public address, and installed from there by the device's own installer
  on the host (CPython and the MicroPython unix port, a transfer killed and resumed) —
  `docs/design/packs.md` (the runbook and the measured sizes and times), decisions
  261230-160500-147, -148. **Open** for the owner: the liability sentence of the Copernicus
  licence in the host's `LICENCE.txt` (dem.md); Lesotho and Eswatini, blank in `za`; the
  host answers a stale `If-Range` with 206 (map-install.md). **built** (2026-12-31) the
  second set, built, checked and **on the host** (2026-12-31):
  the 27 EU countries, South Africa again with Lesotho and Eswatini, the Canary Islands
  again, beside the unchanged United Kingdom entry (packs.md, "The second set"; decision
  261230-233000-192), with per-country speed rules, roads probably
  unpaved, destinations reached from the nearest road, margins of the neighbours' roads
  (decisions 261230-230000-187 to -191, 261230-233000-193). **Open**: per-country access
  rules (cycling on footways and tracks). **Accepted as they are** (owner, 2026-12-31;
  decision 261231-092500-194): no margin on borders with countries without a pack, no search
  over two packs.
- **planned** A job that rebuilds the packs (and the phone's routing tiles) about every six
  months and uploads them to Cloudflare R2 (owner, 2026-12-30: "regenerating them every 6
  months would be fine"; decision 261230-133000-138). **built** the catalogue generator for
  it: `tools/mappack/mkcatalog.py scan` writes `catalog.json` and the upload folder from a
  folder of built packs (map, elevation and extra files per country; decision
  261230-132700-135); done by hand for the first set, following packs.md.
- **built** (2026-12-30; on the C706 the screens, station mode, a scan, the memory, the
  owner's join, real downloads from the host, their cancel and "Finish later" with its
  resume are verified, a whole install and a power-off during a download are not) **Map
  installer**, Menu > Maps: the
  C706 joins a Wi-Fi network (password on an on-screen keyboard, networks saved), lists the
  catalogue's packs by region with size, date and state, shows the storage before a download,
  downloads over HTTPS with resume, retries and a hash check, and deletes packs; cancel
  removes the partial files, a dropout or power loss keeps them for "Resume download"; the map
  shows new packs without a restart — `docs/design/map-install.md`, decisions
  261230-132500-133 to -138. The catalogue's default address is the R2 bucket
  (`https://c706-packs.aquarat.co.uk/catalog.json`; setting `map_catalog_url`), which holds
  the catalogue and the first packs since 2026-12-30. Since the 2026-12-30 review (decision
  261230-164500-153): the partial file is synced as it grows and closed at power-off, HTTPS
  only, routing packs (`.c7n`) install into `c706/maps`; the installer and a route search
  keep each other out (decision 261230-172600-159). **Download speed** (verified on hardware
  2026-12-30, decisions 261230-204700-167 to 261230-204900-169): the owner's first download
  ran at 9 KB/s because the unit had joined the far one of two access points with one name;
  the station now joins the strongest of its scan, the TCP window is 32 segments and the
  file is written in whole sectors: about 300 KB/s in the app on the owner's network (the
  UK map in about 35 minutes), with Bluetooth left on; the job records where its time goes
  in the event log and the download screen shows the signal. Open: a whole pack installed
  from the host and a power-off during a download on the C706; a download with a phone
  connected; a storage check on the device that frees lost clusters (map-install.md, "Not
  done").
- **built** Map labels: place, road (upright, abbreviated), water and peak names, cycling POIs,
  the route's waypoints and the rider's POIs, at most 8 per map, under the route, per-page
  On / Fewer / Off (`docs/design/map-labels.md`, decisions 261229-172445-71 to -73). Next:
  measure on the device; rotated / curved road names and Latin Extended-A if needed; the
  companion app's POI management.
- **built** Routes: GPX / FIT courses imported on the device to `.c7r`, route menu, line on the
  map, progress matcher (loops, out-and-back, rejoin), distance and ascent to go —
  `docs/design/routes.md`. Off-course alerts and a way back come with "Routing on the device"
  below; an imported route's own line has no turn cues. **built** route upload from the phone's
  browser over the Wi-Fi hotspot (`route.upload`), and over the device link (`route.put` of GPX /
  FIT, converted on the device, "Route loaded" with "Navigate now", decisions 261229-082555-50
  to -52); USB copies and both uploads share one import queue (decision 261229-092757-59).
  **planned** re-elevating a route when a DEM pack arrives later, the route line without a map
  pack.
- **built** (2026-12-30: the device side; the phone side and the packs are next) **Routing
  on the device**: a destination from the phone, a long tap on the map or the
  recent list, a route found on the C706 from routing packs (`.c7n`), a preview with Go /
  Cancel, re-routing (recompute to a destination, re-join an imported route), crow-flies
  fallback, turn cues; six road preferences None / Less / More (bigger roads, small roads,
  paths and tow paths, cycle lanes, gravel, off-road) and the switch "Allow steps and
  ferries" applied at search time; a hard memory cap that fails with "Route too long" —
  `docs/design/routing.md`, decisions 261230-114000-114 to -117, 261230-125500-125,
  261230-125600-127 (the owner's answers to the design's ten questions).
  **built** the pack format (version 2: steps and ferries in the pack, used only when the
  rider allows them) and builder (Greater London 17.9 MB, Canary Islands 13.2 MB, United
  Kingdom 419 MB; per country, or from the map pack's part extracts), the search core in C
  with its host build, the driver and cost model in `src/c706/routing`, measurements on
  London (98 % of random 2-5 km trips and 96-98 % of 5-30 km trips found in 1.5 MiB, 100 %
  up to 20 km with steps and ferries allowed). **built** the device binding `c7route`
  (decision 261230-132500-126): search slices on the core-0 map worker (a search holds the
  worker, the map is drawn after), the 1.5 MiB cap enforced in C, the route's points and
  junction records built in C, turn cue generation; verified on hardware 2026-12-30: trips up
  to 15 km across London in 0.3-1.9 s with everything a preview shows, a re-join in 0.3 s,
  "Route too long" with the memory given back. **built** the navigation core
  (`c706.route.guide`, decisions 261230-134000-128 and -129): destinations, the found route
  followed from memory, re-routing (recompute to a destination, a way back onto an imported
  route within 3 km), straight-line guidance when routing is off, there is no pack, or the
  rider chooses it after a failure, turn banners and tones for found routes, recent
  destinations, back to start, the search refused while the hotspot is on; the telemetry
  fields (distance and time to go, arrival time, off-course distance, next turn and its
  distance, distance and bearing to the destination) for imported routes, found routes and
  straight lines; the link operations `nav.goto`, `nav.status`, `nav.cancel`, `nav.recent`
  (link-protocol.md 3.10, decision 261230-135000-130); the screens (decision
  261230-135500-131): the preview with Go / Cancel, a banner first while riding, Menu >
  Navigation, the map's long tap "Route here?". Verified on hardware 2026-12-30 in the
  running app (decision 261230-150500-132): 12.7 km across London from `nav.goto` to the
  preview in 4.4 s, the UI loop running throughout with gaps of up to 0.4 s; not ridden yet.
  **built** (2026-12-30, branch `ios-destinations`; not run on an iPhone): the phone's
  share-sheet places against the link operations (M3, "Companion app destinations").
  **built** (2026-12-30; simulator and the MicroPython unix port, not run on the C706)
  **Postcodes**: Menu > Navigation > Postcode with the United Kingdom maps installed; a
  postcode, its outward code or a sector typed on the keyboard becomes a destination named
  by it, from a 10 MB postcode file (`gb.c7p`: 1.75 million Great Britain postcodes from OS
  Code-Point Open, Open Government Licence v3.0) that is an extra file of the `gb` entry on
  the pack host; an installed unit fetches only that file. Northern Ireland is not
  included (no open source for it) — `docs/design/postcodes.md`, decisions
  261230-195500-170 to 261230-202000-172.
  **done** (2026-12-31) the EU countries' packs, checked and on the host
  (`docs/design/packs.md`). **planned** turn cues for imported routes.
- **built** Elevation (DEM) packs from Copernicus DEM, 3 arc-second by default (owner, 261228-181031-03), per map region;
  elevation for routes that lack it, barometer calibration at ride start —
  `docs/design/dem.md`. **built** DEM attribution in Menu > About and on the web app's Device
  tab (decision 261229-150617-64). **built** (2026-12-30) the first three countries'
  elevation packs are on the pack host (`za` 130 MB: the whole box, half of it neighbours).
- **built** Climbs: detection on routes, route profile field, climb field/page during a climb
  (profile ahead coloured by grade, distance and ascent to the top), climb list; live grade and
  ascent without a route. The climb page is a default page (after the map), "Switch to climb
  page" is an option, and D / E holds set the chart scale (261228-181031-01).
- **built** (untested on the C706) Wi-Fi hotspot with a web app (Menu > Phone > Wi-Fi hotspot,
  Menu > Routes > Upload from phone): the iPhone joins by QR code and, in Safari with no app,
  uploads GPX / FIT routes (converted by the device's import), navigates or deletes them,
  downloads and deletes FIT rides, and sees battery, storage, packs, A-GNSS and the logs —
  `docs/design/wifi-admin.md` (decisions 261229-083222-47 .. 261229-083226-47).
  **planned** map and elevation pack and EPO uploads through the page.
- **built** Wi-Fi station: saved networks, the map catalogue and resumable pack downloads
  (the map installer above). **planned** ride upload and A-GNSS data over the same station.

## M3: phone integration (iPhone)

- **built** BLE peripheral role beside the sensor central: passkey pairing (DisplayOnly, LE
  Secure Connections) in a 2-minute "Pair phone" window, bond keys in NVS, one link reserved
  for the phone — `docs/design/ble.md`.
- **built** (untested on the C706) Phone link recovery after the owner's ride (2026-12-29):
  advertising re-issued every 10 s, the link checked against the stack every 2 s, stale and
  orphan links dropped, the BLE IRQ handler protected, every connect / disconnect (with who
  ended it) and advertising change logged — `docs/design/ble.md` "Phone link recovery". To
  confirm on the next ride from `events.log`.
- **built** **Music** through Apple Media Service: now playing, play/pause/next/previous from
  the music page or AXS buttons with on-screen feedback, a low-priority track-change popup —
  `docs/design/media.md`.
- **planned** Notifications (calls, messages) through ANCS, as a banner (banner UI built).
- **built** Device link protocol v0 over GATT and TCP (info, time.set, ride list/get/ack/del,
  logs, ride_saved event) with test vectors — `docs/design/link-protocol.md`; desktop tool
  `tools/c706sync.py` to pull rides over TCP or USB and upload them to Strava —
  `docs/design/sync.md`.
- **built** Route upload in the link protocol (2026-12-29): `route.list`, `route.put` with
  device-paced credits and resume, `route.commit`, `route.job`, `route.del`, vectors; the device
  converts GPX / FIT with its USB-import code off the UI task and announces the route; desktop
  `c706sync.py route-push` / `route-list` / `route-del`. BLE throughput not measured (estimate
  10-50 s for a 100 km GPX plus 30-60 s of conversion).
- **built** (packages tested on Linux; app not yet compiled) Companion app under `ios/`: device
  connection, automatic ride sync, Strava upload with a persistent retry queue, Share FIT —
  `docs/design/ios-app.md`. Needs the macOS runner, Strava credentials and TestFlight set-up
  (App ID `uk.co.aquarat.mp-oss-cycling-computer`, 261228-181031-02; Strava credentials in the
  build accepted, 261228-181031-04; the Strava client is deferred by the owner, 261228-181031-09).
- **built** (packages tested on Linux; app and extension not yet compiled) Companion app
  routes: Routes tab (device routes with delete, files waiting or sent), GPX / FIT document
  picker, "Open in" document types, share extension `.share` with the App Group
  `group.uk.co.aquarat.mp-oss-cycling-computer` (the owner creates it in the portal), Strava
  route links kept with "use Export GPX" advice (Strava client deferred) —
  `docs/design/ios-app.md`, decision 261229-082555-53.
- **built** (package logic tested on Linux; app not yet compiled or run) Companion app route
  links: the Routes + menu ("Strava route link…", "GPX or FIT file…"); Strava route and
  `strava.app.link` links loaded through strava.com's own GPX export in an in-app web view
  signed in once (no API key), links to GPX / FIT files downloaded, "Load from Strava" on kept
  links — `docs/design/ios-app.md`, decision 261229-205643-103.
- **built** (package logic tested on Linux; app not yet compiled) Companion app ride files
  while the Strava client is deferred (owner, 2026-12-29): "Save or Share FIT File" for one,
  several or all rides as `C706 2026-12-29 0715.fit` (share sheet: Save to Files, AirDrop), a
  copy of each ride in the Files app (On My iPhone > C706 > Rides, setting on by default), an
  optional folder (e.g. iCloud Drive) every ride is copied to, Strava UI hidden without
  credentials — `docs/design/ios-app.md`, decisions 261229-175639-89 to -91.
- **built** (2026-12-30, branch `ios-destinations`; package logic tested on Linux and against
  the simulator's link, app and extension built by the macOS runner; not run on an iPhone)
  Companion app destinations: a place shared from
  Google Maps, Apple Maps or another app (share extension: links, text, vCard, map item) or
  pasted in the app is resolved on the phone (the link's own position, short links followed
  on the map sites only, Apple's geocoder for a name, with the rider's confirmation) and sent
  with `nav.goto`; one place waits when the C706 is away; the Destinations tab shows the
  C706's `nav` state in plain words with Cancel, and the recent destinations of the C706 and
  the phone with "Send again". Ride list: "Saved with gaps" (`gaps`), and a ride merged on
  the C706 takes the place of its parts (`parts`) in the list, the Files copy and a picked
  folder — `docs/design/ios-app.md` "Destinations", decisions 261230-160000-150 to -152. To
  check on an iPhone: what Google Maps and Apple Maps really hand to the extension, real
  short links, the geocoder.
- **built** (2026-12-30, branch `ios-summary`; package logic tested on Linux against the
  device's own results, app built by the macOS runner; not run on an iPhone) Companion app
  ride summary like the C706's: worked out on the phone from the FIT file (a Swift FIT
  reader, the device's summary, graph and totals rules ported and compared value for value on
  fixtures written with the device's code), the figures in the device's order, a map (Apple
  Maps tiles, can be turned off), graphs with Swift Charts and the rider's zones, time in
  zones, totals by week (from Monday), month, year and all rides, per ride type; units and
  zones from the C706 over the new `profile.get`; ride types in the Rides tab; a ride whose
  type was changed on the C706 checked by an ack, fetched again and replaced with the app's
  own copies; pull to refresh, a first-launch pairing text, Dynamic Type and VoiceOver
  labels — `docs/design/ios-app.md` "Ride summary", decisions 261230-222000-177 to -179.
  Not built: changing the type from the phone (`ride.settype`), the Strava rule for a
  changed ride.
- **planned** Companion app, later: a map to drop a pin and a place search for destinations,
  "send and go", the Strava rule for merged rides (with the Strava client),
  directions links from Google/Apple Maps as routes,
  offline routing with valhalla-mobile on downloaded regions, a phone-side `.c7r` encoder,
  A-GNSS push, page editor, map region picker (`docs/design/companion-app.md`).
- **not possible on this hardware** Bluetooth audio relay from phone to headphones: needs
  Bluetooth Classic, which the C706 lacks (decision 261227-224543-05).

## M4: safety and awareness

- **built** ANT+ radar bar (decision 261229-070000-46): approaching vehicles on a 20 px strip
  along the right or left edge (Display > Radar; on, right by default), only while vehicles are
  reported, amber / red by threat, a 2.5 s green clear, hidden when the radar is lost. The
  radar byte layout is from public descriptions and **unverified against a real radar**; its
  sounds ("radar", "radar_fast", "radar_clear") go through the sound cues below.
- **built, untested on hardware** Sound cues through the C706's own ES8311 codec and speaker
  (docs/design/audio.md; decisions 261229-084205-54 to -57): pins from vendor firmware analysis
  (I2S0 BCLK 46, WS 44, DOUT 43, amplifier GPIO8; docs/research/c706-audio.md), synthesised
  tones for ride state, laps, radar, end of route, climbs, reminders, battery / storage / GNSS,
  sensors and key clicks; a master switch (first page-menu item, B then C; remote action),
  volume, a "radar when sounds off" option and one switch per category under Menu > Sound
  settings. Sound settings > Test sounds plays every cue (also those switched off), one row
  each with its name and when it plays, a "Play all" and the volume beside them (decision
  261229-180354-92), for judging which sounds need to change. Next: the self-test tone on the
  unit, then volume levels and each cue by ear with Test sounds.
- **idea** Direction prompts from the phone where an API allows it.

## Ideas, unsorted

- Fixes from the independent review of the 2026-12-30 change set,
  [reviews/261230-fable-review.md](reviews/261230-fable-review.md): 1 high, 14 medium and 25 low
  findings, five small ones fixed on its branch. First: a map download that keeps its partial
  file through a power-off (net-1), a kept destination that does not replace a loaded route
  (nav-3), one "Off route" per episode (nav-1), packs over HTTPS only (net-2), one folder for
  routing packs (net-7). Each open finding with a test is a strict xfail in
  `tests/test_fable_review_*.py`.
  - **built** (2026-12-30, branch `fix-review-nav`; host tests and the firmware build, nothing
    run on the C706) every `nav-*` and `c-*` finding, c-1 and c-3 by reading: a kept
    destination is offered, off-route episodes with a back-off, one search at a time, the
    next pack when one has no road, two close turns told together, a second map view waiting
    for the worker, the soft reset during a search. To check on the unit: the list at the
    top of the review's summary.
  - **built** (2026-12-30, branch `fix-review-net-ride`; host tests on CPython and on the
    unix port's FatFs and mbedtls, nothing run on the C706) every `net-*`, `ride-*` and
    `sens-*` finding but two: a map download's partial file synced as it grows and closed at
    power-off, HTTPS only, the catalogue's sizes and names checked, a ride repair that reads
    past damage and keeps the original, `atomic_write` and the rides folder through a power
    cut inside FAT's replace and rename, record positions from the fix's integers, an
    auto-pause held against GNSS drift, the climb kept through an altitude gap, the night
    level's floor of 5 %.
  - **built** (branch `merge-review-fixes`): the two branches merged; a route search beside
    Menu > Maps has one refusal, "Wi-Fi is on" (decision 261230-172600-159). **Open:**
    sens-7 (a flat unit on a charger without a USB host: the owner's, decision 144) and
    sens-8 (new: a restarted wheel counter near its wrap can add a false distance; a strict
    xfail, left for a decision).
  - **built** (branch `xfail-cleanup`, 2026-12-30; host tests, nothing run on the C706):
    sens-8, with GNSS as the witness for a wheel gap when it followed the wheel before it
    (decision 261230-220200-175). sens-7 was closed by the owner (decision 164).
- Fixes from the external review of 2026-12-30, in the order of
  [reviews/261230-external-review-triage.md](reviews/261230-external-review-triage.md) (104 of
  its 133 claims confirmed; first: GNSS time as an integer, a "Ride saved" that is checked
  against the file, a FIT writer that packs before it commits, a clock correction that keeps
  the original). Each open finding with a test is a strict xfail in `tests/test_triage_*.py`
  (decision 261230-110000-118).
  - **built, untested on the C706** (branch `fix-ride-file`, 2026-12-30): those first four
    (decisions 261230-114500-119 to -121) and the rest of the ride-file, recorder, clock and
    storage findings: failed repairs announced, discards that stay discarded, the unmount
    waiting for the repair thread, non-finite profile numbers, session and lap start times,
    the link's ride counts. The `gaps` flag in the iOS app: built on branch
    `ios-destinations` (2026-12-30, decision 261230-160000-152). The two questions
    left for the owner were answered on 2026-12-30 (next item).
  - **built, untested on the C706** (branch `ride-merge`, 2026-12-30): the owner's answers.
    The parts of a ride that was recorded into more than one file stay separate files and
    Menu > Rides merges them into one standard FIT activity (01b, 01c; decisions
    261230-135000-142, 261230-135100-143): offered on a ride's detail for the ride next to
    it, and as a prompt after a recovered ride; one confirmation with both rides and the gap;
    the merged file read back and swapped in under a journal; history, totals, graph cache
    and the link's index follow. Charging while riding stays possible: the charge mode after
    a charger start is not built (30a; decision 261230-135200-144), the 2 s sync stays. The
    save note (0xFF06) stays in partial parts and is absent from merged files
    (261230-135300-145). Unreadable parts (`.fit.bad`) are listed in Menu > Rides and in the
    web app. Open: the merge's time on the device; import of merged and partial files into
    Strava and Garmin Connect; the iOS app's Strava rule for merged rides (its handling of
    `parts` in the lists and folders is built on branch `ios-destinations`, decision
    261230-160000-152); the owner's
    view of the critical-battery rule with a power bank and of Ctrl-C on the USB console
    during a ride (power.md, "Charger start").
  - **built, untested on the C706** (branch `fix-sensors-alerts`, 2026-12-30): steps 5 to 9
    for sensors, radar, the GNSS reader and stale positions, auto-pause, wheel gaps, the
    critical battery, profile values, the map worker, alerts, touch lock, set-up, start-up
    and idle (decisions 261230-114800-122, 261230-115800-123, 261230-121200-124; 42 of the
    77 marks removed). Open from those steps: 19c, 20b, 22d, 31c to 31e; the routes (15 to
    17) wait for the routing design.
  - Both are merged on branch `merge-fixes` (2026-12-30): 62 of the 77 marks removed, 15 open
    (15a, 16b, 16c, 16e to 16g, 17a to 17c, 19c, 20b, 22d, 22d', 31c, 31d). One profile check
    serves 08a, 08b and 25b: not finite or out of range is refused, at load and at edit.
  - **built, untested on the C706** (branch `xfail-cleanup`, 2026-12-30): the leftover marks.
    Route import: a missing coordinate, a GPX file cut short, a failed replacement that kept
    no source (16b, 16c, 16f); points added where the elevation profile needs them (17a,
    17b); one wheel size per ANT+ sensor (19c, decision 261230-220000-173); work, averages
    and zone time by the time between ticks (20b, decision 261230-220100-174); one partial
    file per hotspot upload (31c); `route.job` for the session's own upload (31d, decision
    261230-220300-176). **Open, the owner's:** 16g (a same-size edit of a copied file; the
    recommendation is to keep the modification time with the size) and 22d, 22d' (they
    change what a single power meter reports).
- SoC bench trials from [reviews/261229-soc-usage-review.md](reviews/261229-soc-usage-review.md):
  LCD pixel clock above 20 MHz, flush and UART framing on core 0, BLE modem sleep then a
  40 MHz floor; and the rest of the CPU-scaling measurement plan (step 1, `tools/dfs_check.py
  bench`, ran on 2026-12-30). Code and rodata executed from PSRAM and the 32 KB instruction
  cache were tried on 2026-12-30. Neither was adopted, for its RAM cost (decisions
  261230-025824-108, -109). The 32 KB cache is worth another try once 16 KB of internal RAM
  is freed, for example with Python thread stacks in PSRAM.
- Over-the-air firmware updates over Wi-Fi (signed images into the second app slot).
- Workouts (structured intervals with target zones).
- Turn cues and off-course alerts: built with on-device re-routing (M2, "Routing on the
  device"); cues for imported routes are still to do.
- Light control (ANT+ lights, device type 35).
- Indoor trainer control (ANT+ FE-C, device type 17; its speed, cadence, power and heart rate
  are read: decision 261230-231300-185). BLE FTMS trainers.
- Phone app: changing a ride's type from the phone (a `ride.settype` op on the device;
  ios-app.md, "Ride summary"). Ride types in the Rides tab and re-fetching a ride changed on
  the device: built (2026-12-30, branch `ios-summary`).
- On-device rejoin routing: built in M2 ("Routing on the device", 2026-12-30).
