# Gap analysis: what to build, in what order

Synthesis of the three competitor comparisons (2026-12-28):
`compare-wahoo-elemnt-roam.md` (roam), `compare-hammerhead-karoo.md` (karoo) and
`compare-garmin-edge-1050.md` (edge), checked against `docs/roadmap.md`,
`docs/design/companion-app.md` and `docs/decisions/index.md` on the same date. "Built" means coded
and tested in the simulator only; nothing in this firmware has run on a C706 yet.

## 1. Summary

1. Nothing is done on hardware. Everything "built" (pages, fields, graphs, FIT, ANT+, BLE, AXS, maps) is simulator-only.
2. On paper we match all three on data pages, fields and zone graphs, and we are ahead on editing pages on the device and on AXS button mapping.
3. The largest gap is navigation: route following, turn cues, climbs and re-routing. All three competitors have it; we have none.
4. The second largest is everything that goes through the phone: Strava upload, route import, notifications, music. The companion app does not exist yet.
5. Replacing the Karoo on a normal ride needs: proven hardware, the owner's sensors and AXS buttons, valid FIT files on Strava, enough battery, and basic route following.
6. Most of that can be built and checked now. Only the bring-up itself and the ANT+ and AXS confirmation need the C706.
7. Two cheap stand-ins avoid waiting for the app: a host tool that copies rides over USB and uploads them to Strava, and GPX routes copied to the device by hand.
8. A generic ESP32-S3 board, if one is to hand, can test the BLE sensor code with the owner's real HR strap and power meter, and the iPhone bond with ANCS, before the C706 arrives.
9. An ANT+ USB stick, if one is to hand, can capture the owner's AXS and Quarq broadcasts now, so the button bytes are known before bring-up.
10. Things to leave out: full on-device routing, Bluetooth headphones, SRAM-private AXS features, Firstbeat-style analytics and an add-on ecosystem on the scale of Connect IQ.

## 2. Candidate items by tier

Columns: **W/K/G** = which competitor has it (Wahoo ROAM, Karoo, Garmin Edge 1050; "R3" = ROAM 3
only, "ext" = Karoo extension or Connect IQ only). **Effort**: S under a week, M 1–3 weeks, L 1–2
months, XL more. **Now** = can it be built and verified before the hardware arrives: yes / partly
/ no. **Sources** = the comparison docs that cover it.

### 2.1 Before first ride

These are what is needed to leave the Karoo at home on a normal road or gravel ride, possibly on
a pre-loaded route.

| # | Item | What it is | W/K/G | Effort | Now | Ours today | Depends on | Sources |
|---|---|---|---|---|---|---|---|---|
| B1 | Hardware bring-up | Work through the `devices.md` checklist: boot, REPL escape, nRF, panel, backlight, touch, eMMC, GNSS, sensor stream | n/a | L | no (scripts for each step can be written now) | planned | the device | roam, karoo, edge |
| B2 | Power/HR edge bars | Zone-coloured bars over every ride page, modelled on karoo-powerbar | K (ext) | S | yes | in progress (`ui/bars.py`) | — | karoo |
| B3 | Auto-fitting text | Field text sized to fit its cell | W/K/G | S | yes | in progress | — | roam |
| B4 | GNSS satellite diagnostic field | Satellites in view and used, fix quality | G | S | yes | in progress | — | (owner request) |
| B5 | The owner's sensors on hardware | BLE HR, BLE power, Quarq over ANT+ with zero offset and auto-zero, reconnect after dropouts | W/K/G | M | partly: the BLE half on a generic ESP32-S3 board with the real strap and meter; ANT+ needs the C706 | built | B1 | roam, karoo, edge |
| B6 | AXS gears and remote buttons confirmed | Gear display, battery levels, Function 1/2/3 page changes checked against a capture from the owner's bike | W/K/G | S once captured | partly: capture with an ANT+ USB stick now; confirm on the C706 | built, button bytes unconfirmed | B1 (or an ANT+ stick) | roam, karoo, edge |
| B7 | FIT files Strava accepts | Rides checked with Garmin's FIT SDK as well as fitdecode in CI; one simulator ride uploaded to Strava as a test; part-file recovery after power loss checked on the device | W/K/G | S | partly: validation and a test upload now; power-loss recovery on the device | built (fitdecode in tests) | Strava API credentials, the owner's go-ahead for a test upload | roam, karoo, edge |
| B8 | Rides off the device and onto Strava, without the app | Host tool that copies FIT files over USB-Serial-JTAG (raw REPL, like `mpremote cp`) and uploads new ones to Strava from the desktop | (all do it automatically) | S | yes (against the unix port and the simulator) | none | B7 | roam, karoo, edge |
| B9 | Battery and backlight basics | Backlight level and timeout, head-unit low-battery warning, a measured runtime from a bench "ride" (replay on the device) | W/K/G | M | partly: settings and UI now; measuring needs the device | none (no backlight timeout) | B1 | roam, karoo, edge |
| B10 | Breadcrumb route following | GPX/FIT course copied to the eMMC, converted on the device to `.c7r`, line on the map, distance to go, elevation profile with "you are here", off-course alert and rejoin arrow | W/K/G | M (7–10 days, companion study) | yes: simulator GPX replay, including out-and-back routes and leaving the route on purpose | built 2026-12-28 without the off-course alert and rejoin arrow (owner: not wanted without re-routing, decision 261228-134256-32) | Python reference `.c7r` encoder | roam, karoo, edge |
| B11 | Home-region map pack on the device | Build the owner's region with the existing builder and copy it by hand; measure map redraw times on the device | W/K/G | S | partly: build and render now; speed on the device | built (builder, renderer) | B1 for copying and timing | roam, karoo, edge |
| B12 | Field diagnostics | Crash ring, a log ring, sensor dropout and reconnect counters, all pulled by the B8 tool | n/a | S | yes | partly built (`diag/crashlog.py`) | — | (companion study §6 item 3) |
| B13 | The owner's Karoo pages rebuilt | Road and gravel page sets copied from the Karoo, reviewed as simulator screenshots; checked for readability in sun on the device | W/K/G | S | partly: layouts now, readability on the device | built (page editor) | B2–B4 | roam, karoo, edge |

If the first rides are on known roads, B10 could wait, but it needs no hardware, so there is no
reason to hold it back.

### 2.2 Soon after

| # | Item | What it is | W/K/G | Effort | Now | Ours today | Depends on | Sources |
|---|---|---|---|---|---|---|---|---|
| S1 | Companion app core | SwiftUI app shell, CBOR control plus bulk protocol over TCP (simulator, iOS Simulator) and BLE, encrypted bond with numeric comparison, `info`, `time.set`, `logs.get` | W/K/G | L | partly: everything over TCP against the simulator now; BLE bonding on an ESP32-S3 board and the iPhone, then on the C706 | none (study only) | protocol server in the firmware; TestFlight template | roam, karoo, edge |
| S2 | Ride sync and automatic Strava upload in the app | `ride.list/get/ack`, Strava upload from the phone, also "Share FIT" | W/K/G | M | yes over TCP against the simulator | built 2026-12-28 (device side, desktop tool, app packages tested on Linux; app not yet compiled on macOS) | S1, B7 | roam, karoo, edge |
| S3 | Route import in the app | Share sheet and Files (GPX/FIT/TCX), RWGPS API, Google/Apple Maps links routed again with valhalla-mobile, compiled to `.c7r` and sent with `route.put` | W/K/G | L | yes (iOS Simulator over TCP); Google share payloads need a real iPhone | planned | S1, B10, routing tiles (S7) | roam, karoo, edge |
| S4 | Turn-by-turn on a planned route | Cues from the route file (router manoeuvres or FIT/TCX/RWGPS course points), next-turn banner with countdown, cue list, cues pause off course | W/K/G | M (device 4–6 d, phone 3–5 d) | yes: device side with FIT/TCX course points in the simulator, before the app exists | later (owner 2026-12-28: only useful with dynamic re-routing) | B10; S3 for cues on routes with none | roam, karoo, edge |
| S5 | Climbs on a route | Climb list and profile coloured by grade, distance and ascent to the top (ClimbPro/CLIMBER/Summit), from the `CLMB` section or computed on the device | W/K/G | M | yes | built 2026-12-28, with DEM elevation packs | B10 | roam, karoo, edge |
| S6 | Retrace / reverse route | Follow the loaded route or the ridden track backwards | W/K | S | yes | none | B10 | roam, karoo |
| S7 | Monthly CI pack build to R2 | One job builds device packs and phone routing tiles from one OSM snapshot and uploads them to R2 | W/K/G (they ship maps) | M | yes | planned (decisions 261227-233617-01, 261227-231744-01) | R2 credentials; CI runners green (S8) | roam, karoo, edge |
| S8 | CI running on the Forgejo runners | The existing workflows actually run: tests, MicroPython gate, firmware image, simulator screenshot goldens | n/a | S | yes | written, never run on the runners | — | (roadmap M0) |
| S9 | Wi-Fi: saved networks, catalogue, downloads | Provisioning, map catalogue screen, resumable region downloads over Wi-Fi | W/K/G | M | partly: network layer against CPython sockets in the simulator; Wi-Fi on an ESP32-S3 board or the C706 | catalogue and download logic built, network layer not | S7 | roam, karoo, edge |
| S10 | Ride profiles | Road and gravel/MTB profiles, each with its own pages, auto-pause and auto-lap settings, sensors and alerts | R3/K/G | M | yes | none (one page set) | — | roam, karoo, edge |
| S11 | iPhone notifications (ANCS) | Calls and messages as the existing banner | W/K/G | M | partly: an ANCS emulator in the simulator now; the real thing on an ESP32-S3 board or the C706 | planned (banner built) | the bond from S1 | roam, karoo, edge |
| S12 | Music control (AMS) | Now playing and controls on the music page and from AXS buttons | W/K | M | partly, as S11 | planned (page built against a stub) | the bond from S1 | roam, karoo, edge |
| S13 | Time sync and A-GNSS | Time and approximate position on every connection; EPO archive from the app or fetched over Wi-Fi, through our own cache | W/K/G | S–M | partly: the EPO proxy and app side now; injection on the device | parser and `$PAIR` commands built; data source planned | S1 or S9 | roam, edge |
| S14 | Custom ride alerts | Time, distance, HR/power zone, fuelling and auto-pause banners, with snooze | W/K/G | S–M | yes | none (banners exist) | — | roam, karoo, edge |
| S15 | Audio | ES8311 speaker: turn, lap, alert and radar tones, then a bell on a remote button | W/K/G | M | partly: the codec driver and tone logic now; the pins might be found in a vendor firmware dump; otherwise on the device | planned, pins unknown | B1 or the pins | roam, karoo, edge |
| S16 | Radar finished | Verify the byte layout, draw the edge bar, add tones. Only if the owner rides with a radar | W/K/G | S–M | partly: bar and tones in the simulator now; the layout needs a real radar (an ANT+ stick will do) | in progress | a radar; S15 for tones | roam, karoo, edge |
| S17 | Ride history browser | List of past rides on the device with their summaries | W/K/G | S | yes | built 2026-12-29 (Menu > Rides: list, summaries, totals, delete; decision 261229-165631-76) | — | roam, karoo, edge |
| S18 | USB mass storage | The eMMC as a USB disk, switching TinyUSB on at run time and setting the PHY mux back before reset | R3/K/G | M | no (PHY mux behaviour is a device question) | planned | B1 | roam, edge |

### 2.3 Later

| # | Item | What it is | W/K/G | Effort | Now | Ours today | Depends on | Sources |
|---|---|---|---|---|---|---|---|---|
| L1 | Phone-assisted re-routing | Device reports leaving the route; the backgrounded app returns a detour `.c7r` | W/K/G (on the device) | L | partly: protocol and detour compile over TCP; iOS background wake on a real iPhone | idea | S3, S4 | roam, karoo, edge |
| L2 | Phone page and settings editor | Edit `pages.json`, profile and zones in the app, from an exported source registry | W/K/G | M | yes | planned | S1 | roam, karoo, edge |
| L3 | Training-metric sync | FTP, max HR, LTHR, weight and zones from Strava or intervals.icu | K/G | S | yes | planned | S1 | karoo, edge |
| L4 | Structured workouts | FIT workouts from intervals.icu or TrainingPeaks; targets, interval alerts, skip from AXS | W/K/G | L | yes | idea | S1; S15 for beeps | roam, karoo, edge |
| L5 | Map labels and POIs | Street and place names, a few POI types, in the pack and renderer | W/K/G | L | yes | none (payload reserved) | — | roam, karoo, edge |
| L6 | Trail difficulty and surface in packs | OSM `mtb:scale`, `sac_scale` and `surface` mapped to pack classes and colours | K/G | M | yes | none | S7 | karoo, edge |
| L7 | Sea polygons, contour lines | Filled land/sea; topo lines from a DEM | W/K | S / M | yes | none | S7 | roam, karoo |
| L8 | Weather and headwind field | Forecast and relative wind sent by the phone | K (ext)/G | M | yes over TCP | none | S1 | karoo, edge |
| L9 | Live tracking | The phone shares position with power and HR from the device | W/K/G | M–L | partly (needs a server or a share service) | idea | S1 | roam, karoo, edge |
| L10 | Incident detection | IMU crash detection, countdown, message sent by the phone | K (ext)/G | L | partly: detection on recorded IMU data; the IMU only streams after a power-key hold at boot, which needs solving on the device | none | S1, IMU stream | roam, karoo, edge |
| L11 | Firmware updates over Wi-Fi | Signed images into the other app slot, fetched by the device | W/K/G | M | partly: signing and manifest now; slot switching on the device | idea | S9 | roam, karoo, edge |
| L12 | Training load across rides | CTL/ATL/TSB from per-ride TSS over the ride history | K (ext)/G | S | yes | none (per-ride TSS built) | S17 | roam, karoo, edge |
| L13 | Small plug-in API | `.py`/`.mpy` data fields loaded from the eMMC, within a RAM budget | K/G | L | yes | none | — | karoo, edge |
| L14 | Small field and UX extras | Field alternates when a sensor drops, more or fewer fields on a page while riding, lap by time or position, automatic day/night by sunset | W/K/G | S each | yes | partly (speed and altitude fall back) | — | roam, karoo, edge |
| L15 | Tyre pressure, CORE, lights | ANT+/BLE TyreWiz and CORE fields; ANT+ light control if the vendor nRF can transmit | W/K/G | S–M each | partly | none / idea | B1 for the nRF question | roam, karoo, edge |
| L16 | Personal heatmap | Layer drawn from the owner's own FIT files | K | M | yes | none | S17 | karoo |
| L17 | Route to start through the phone | A route home from the current position, asked of the phone's router | W/K | S after L1 | partly | none | L1 | roam, karoo |

### 2.4 Probably not

| Item | W/K/G | Why not |
|---|---|---|
| Full on-device routing, address and POI search | R3/K/G | 8 MB PSRAM and an S3 CPU: long routes do not fit (companion study §4.3). Short on-device rejoin searches are 2–3 months of C; revisit only if L1 fails in practice. |
| Climbs without a route (Freeride, Predictive Path, free ClimbPro) | W/K/G | Needs a road graph and elevation on the device; our packs hold drawing geometry only. L–XL. |
| Bluetooth headphones for alerts | K | No Bluetooth Classic or LE Audio on the S3 (decision 261227-224543-05). |
| SRAM-private AXS features (Bike Sync, Flight Attendant, teeth from the groupset) | K | SRAM licence and an encrypted link, not code we can write. |
| Connect IQ / Karoo-scale app ecosystem | K/G | No store or community; L13 covers the owner's own add-ons. |
| Firstbeat-style analytics (stamina, VO2 max, training status, Power Guide) | G | Proprietary models; poor value next to Strava and intervals.icu. |
| MTB dynamics (Grit, Flow, jumps) | G | Needs models and a lot of testing for little use. |
| Strava Live Segments | W/K/G | Strava partner programme, not code. |
| GroupRide, hazards, Messenger, Garmin Share, Karoo Share | K/G | Need servers or a fleet of other devices. |
| Smart trainer control, e-bike (LEV) | W/K/G | The owner rides outdoors; FE-C also needs the nRF to transmit. |
| Spoken prompts in many languages | R3/G | Depends on the speaker; tones are enough. |
| Ambient-light auto brightness | R3/K/G | No light sensor known; sunset switching is in L14. |
| Garmin Pay, inReach, radar camera control | G | No NFC; proprietary links. |
| ANT+ Controls remotes (Edge Remote) | K/G | Needs channel-master mode on the vendor nRF (unknown); the AXS buttons cover it. |
| Android companion app | W/K/G | iPhone only by decision. |

## 3. Suggested order for the next sessions

The aim is that when the C706 arrives, bring-up is the only unknown left, and each bring-up step
has a script and an expected result ready.

1. **Finish the in-progress work** (B2–B4) and get **CI running on the Forgejo runners** (S8),
   with simulator screenshot goldens, so everything after this is checked on every push.
2. **Recording to Strava without the app** (B7, B8, B12): Garmin FIT SDK validation in CI, the
   USB copy-and-upload host tool tested against the unix port and the simulator, log pulling in
   the same tool. One real Strava test upload once the owner approves it and the credentials are
   available.
3. **Breadcrumb route following** (B10) with the Python `.c7r` reference encoder and the GPX
   importer on the device, tested in the simulator on real GPX routes (loop, out-and-back,
   deliberate detour). Then the **device side of turn cues** (S4) from FIT/TCX course points and
   **climbs on a route** (S5), which need no app.
4. **Pages and power settings** (B13, B9 software side): rebuild the Karoo page sets, add backlight
   timeout and the low-battery warning, and write the bench "ride" script that will measure
   runtime on the device. Build the home region pack (B11).
5. **Bring-up kit** (B1 prep): one host script per checklist step, with pass/fail output. If an
   ESP32-S3 board is to hand, run the BLE central against the owner's HR strap and power meter
   (B5). If an ANT+ USB stick is to hand, capture the AXS buttons and Quarq (B6).
6. **Companion app core over TCP** (S1, S2): the protocol server in the firmware, the SwiftUI shell
   in `ios/`, ride sync and Strava upload, all tested against the desktop simulator from the iOS
   Simulator. Then the monthly pack and routing-tile job to R2 (S7) and route import (S3).
7. **When the device arrives:** B1, then B5, B6, B9 measurement, B11 copy and timing, B7
   power-loss test, a short ride, then the iPhone bond, ANCS and AMS (S11, S12) and the audio pins
   (S15).

Sessions 1–6 need no C706. The ANCS/AMS emulator in the simulator (for S11, S12) and the
ride profiles (S10) can fill any gaps between them.

## 4. Where we are ahead or different by design

- **Pages are edited on the device**, with keys and touch; on the ROAM only the app can change a
  field. Any field can carry a **zone-coloured background graph**; the Karoo and Edge have
  separate chart fields, and no source shows a graph field on the ROAM.
- **AXS remote buttons**: single, double and long press on every Function button, plus a learn
  screen. Garmin users report Functions 5–8 do not save.
- **Di2 over ANT+** without an extension (the Karoo needs Ki2).
- **Five physical keys and touch**, every function on keys: better with gloves and in rain than
  the Edge's three buttons or touch-first designs.
- **The radio is the rider's choice**: Quarq over ANT+ by default with a BLE zeroing fallback;
  Wahoo prefers BLE and cannot force ANT+.
- **Open and offline**: GPL firmware, no account, no cloud dependency. Routing runs on the phone
  (valhalla-mobile), not on a server. Maps are our own packs on R2.
- **A desktop simulator runs the real app**, so most features can be built and tested before
  hardware, and regressions are caught in CI.
