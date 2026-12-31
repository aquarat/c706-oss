# Wahoo ELEMNT ROAM compared with c706-micropython-oss

Research for the C706 firmware (2026-12-28), from public sources (list at the end). "Ours"
statuses come from `docs/roadmap.md` and the design docs at the same date: **built** means coded
and tested in the simulator only; nothing has run on a C706 yet.

**Which ROAM.** The ELEMNT ROAM v2 (September 2022) is no longer Wahoo's current ROAM. The
**ROAM 3** was announced on 8 April 2025 and went on sale on 6 May 2025 (£399.99 / $449.99). It
moved the ROAM onto the ELEMNT ACE software platform and the new **Wahoo app**. ROAM v2 stays
on the older **ELEMNT app** and has had only maintenance releases since 2025: TRACKR radar
support (May 2025), a music-control page toggle, and bug fixes, the last on 15 April 2026. DC
Rainmaker reported that v2 units will not get the new platform's features. Wahoo says older
units will move to the Wahoo app eventually but has given no date. The table describes the ROAM
v2 and marks features that only the ROAM 3 has with **(R3)**.

What the ROAM 3 adds over v2: a 2.8" **320x480 transflective touchscreen** with 16 M colours
(v2: 2.7", 240x400 per a reader quoting Wahoo's spec, 64 colours, buttons only), a speaker with
spoken turn prompts and a digital bell, 64 GB storage and 2 GB RAM, a claimed 25 h battery (v2:
17 h), bike/workout profiles, a status bar instead of LEDs (the LEDs were removed), on-device
search and routing to addresses and POIs, map layers with street names, Komoot Live Sync (May
2026), USB access to FIT files (March 2026), and CORE / FLOWBIO / hDrop / Tymewear sensors (June
and July 2026).

## Summary

- The ROAM 3's screen has the same size class and the **same 320x480 resolution** as the C706,
  and it is also transflective. Its pages are a direct benchmark for our layouts.
- We already match or exceed it in what we have built: configurable data pages, edited **on the
  device** (on ROAM v2 only the phone app edits pages; reviewers say the ROAM 3 cannot change a
  field by touch); zone-coloured **graph fields** (no Wahoo source shows a graph field); FIT
  recording with laps, auto-pause and auto-lap; ANT+ and BLE sensors with AXS gears, batteries
  and bonus buttons; Di2; and the basic radar decode. "Built" is the key caveat: none of it has
  run on the hardware.
- We fall furthest short in **navigation**, which Wahoo is known for: route sync from Strava,
  Komoot and RWGPS, turn-by-turn, Back on Track / Route to Start / Retrace, and climbs (Summit).
  We have none of it; the companion study and roadmap plan it.
- The other large gaps all depend on the **phone link and companion app**, which do not exist
  yet: notifications, music, Live Track, automatic Strava upload, workouts from TrainingPeaks and
  TrainerRoad, and setup on the phone. Map delivery over Wi-Fi is also still only planned; the
  pack format, builder and renderer are built.
- Wahoo does **not** have weather, built-in incident detection (only the Specialized ANGi helmet
  sensor), an app store or SDK, or e-bike support. Those are not gaps against the ROAM, though
  the owner's Karoo has add-on apps.

## Feature table

Legend for "ours": status, then the doc that says so (`roadmap` = docs/roadmap.md, design docs
by file name). Gap: none / small / medium / large. Feasible: on the C706 hardware as fixed.

### Data pages and fields

| feature | theirs | ours | gap | feasible |
|---|---|---|---|---|
| Configurable data pages | Up to 11 fields on a workout page, 6 on the map page and 9 on the elevation page (R3 support article); set up in the phone app | built: any number of pages (capped at 12), layouts of 1–10 fields, map pages with 0–4 fields (ui.md "Screen layout", "Files") | none | yes |
| Where pages are edited | v2: phone app only. R3: Wahoo app, plus more settings on the device; reviewers found no way to change a field by touch | built: on-device page editor with keys and touch, long press on a field to edit it (ui.md "Menus"); app editor planned (companion-app.md) | none (ours better on the device; the app side is missing) | yes |
| Zoom in/out field count while riding | Side buttons show more or fewer fields; fields are ordered by priority | none: fixed layout per page; you change page instead | small | yes |
| Field catalogue | Usual power, HR, speed, cadence, time, elevation, navigation, gears, sensor and battery fields; R3 adds respiration and core temperature | built: 100 sources in 14 categories incl. NP, IF, TSS, W/kg, %FTP, balance, TE/PS, VAM, gears, AXS batteries (telemetry.md "Sources") | none for the owner's sensors | yes |
| Auto-fit large digits, day/night theme | Fixed type sizes; backlight auto/low/med/high (R3) | built: auto-fit digit fonts up to 200 px, day/night themes (ui.md "Field cells"); no automatic day/night switch | none | yes |
| Status display | v2: LED strips (zones, navigation, radar). R3: status bar that changes colour and flashes for alerts | built: status bar with sensor icons, GNSS and battery (ui.md "Screen layout"); no LEDs on the C706 | small (no alert flashes yet) | yes (draw on screen edges) |

### Graphs and zones

| feature | theirs | ours | gap | feasible |
|---|---|---|---|---|
| HR/power graph fields | No source shows a graph data field; elevation profile page and workout graph | built: background graphs coloured by zone per column, 30–600 s window (ui.md "Field cells") | none (ours ahead) | yes |
| Zone colours | v2: LEDs and field colours by HR/power zone; zone colours overrode workout targets (DCR) | built: solid zone-colour cell, decimal zone (telemetry.md; decision 261227-231740-13) | none | yes |
| Elevation profile of route | Elevation page with a "you are here" profile | planned: climb profile with routes (roadmap M2); the climbing page shows a 10 min altitude graph (built) | large | yes |

### Navigation, routing and re-routing

| feature | theirs | ours | gap | feasible |
|---|---|---|---|---|
| Route sync from services | Strava, Komoot, RWGPS, Trailforks, Singletracks, MTB Project sync automatically through the app; Komoot Live Sync updates the route mid-ride (R3, May 2026) | planned: companion app imports via the share sheet and the RWGPS API (companion-app.md §1) | large | yes (through the phone) |
| Route from Google/Apple Maps share | R3: share a route from Google or Apple Maps (Cyclingnews could not make it work) | planned: share-sheet import, stops re-routed with Valhalla on the phone (companion-app.md §1.1–1.5) | large | yes |
| GPX/FIT file import | Through the app; Cyclingnews (July 2025) found direct GPX import in the Wahoo app did not work properly | planned: GPX / FIT courses (roadmap M2) | large | yes |
| Breadcrumb + off-course warning | Yes, with a cue sheet. One R3 forum thread reports no off-route indication | planned (roadmap M2; companion-app.md §4.1 level 1) | large | yes |
| Turn-by-turn | Turn alerts over any page with arrow and distance; v2 beeps, R3 speaks prompts in 12 languages | planned: cues computed at import, next-turn banner (companion-app.md §4.1 level 2) | large | yes (cues precomputed; voice depends on the speaker) |
| Re-routing: Back on Track | On the device: routes back to the nearest point of the route ahead; reviewers say it sometimes leads back to where you left | planned: phone-assisted detour over BLE (companion-app.md §4.1 level 3); on-device rejoin is an idea (roadmap "Ideas") | large | partly (phone-assisted yes; on-device only short rejoins, 2–3 months of C work per the study) |
| Route to Start / Retrace | On the device: shortest route to the start, or back along the ridden track | none (Retrace would only need the stored track) | large / medium | Retrace yes; Route to Start only through the phone |
| Route to address / POI / saved location | v2: needs the phone. R3: search on the device, saved locations (Home, Work), pins set in the app, OSM POIs | none (companion-app.md §4.1 level 5 calls this out of scope) | large | partly (route on the phone, send to the device) |
| Routing engine | On the device (R3 has 2 GB RAM); loading long routes takes tens of seconds | planned on the phone: valhalla-mobile on downloaded regions (decision 261227-231744-01, proposed) | large | yes on the phone; no for full routing on 8 MB PSRAM |

### Maps and map delivery

| feature | theirs | ours | gap | feasible |
|---|---|---|---|---|
| Offline vector maps | Stored on the device (32 GB v2, 64 GB R3); a home region preloaded | built: own region pack format, builder and C renderer, heading-up/north-up, zoom, ridden track (maps.md; roadmap M2) | small (not on hardware) | yes |
| Map download | Regions over Wi-Fi, picked in the app; Netherlands ~300 MB (DCR 2022) | planned: Wi-Fi catalogue and resumable downloads from R2, monthly CI builds (roadmap M2; maps.md "Catalogue") | medium | yes |
| Street names, POIs | R3: map layers for street names, POIs, Strava and Summit segments; v2 has no street names | none: label payload reserved, not built (maps.md "Not done") | medium | yes (font rendering is the cost) |
| Pinch zoom / pan | R3: pinch and pan; tiles take 3–5 s to load when panning hard | built: +/- buttons and zoom mode; no pan (ui.md "Key map") | small | yes |
| Sea / land areas | Yes | none: coastlines drawn as lines only (maps.md) | small | yes |

### Climbs (Summit)

| feature | theirs | ours | gap | feasible |
|---|---|---|---|---|
| Climbs on a loaded route | Summit Segments: climb page and profile, gradient-coloured chevrons on the map, automatic page change; filter all/medium/large | idea: climb detection on routes (roadmap "Ideas") | large | yes (precompute on the phone at import) |
| Climbs without a route | Summit Freeride (v2, app 1.68+): flags climbs ahead from map elevation data (≥ 400 m at 3 % or ≥ 250 m at 7 %) | none | large | partly: needs elevation in our packs and a heading guess at junctions |
| Strava Live Segments | Yes: countdown, PR/KOM target, map layer | none | large | partly: needs Strava's segment API, which needs a subscription; segment sync through the phone |

### Sensors

| feature | theirs | ours | gap | feasible |
|---|---|---|---|---|
| HR, power, speed/cadence (ANT+ and BLE) | Yes; prefers BLE and cannot force ANT+ (the5krunner) | built: both radios, source priority, auto-reconnect, power balance, zero offset, calibration (ble.md; devices.md) | none (ours lets you choose the radio) | yes |
| Quarq power meter | Generic ANT+ power with calibration | built: ANT+ with zero offset and auto-zero, BLE zeroing fallback (axs-controls.md) | none | yes |
| SRAM AXS gears and batteries | Yes | built over ANT+, needs a capture from the owner's bike (axs-controls.md) | small | yes |
| AXS bonus buttons | Change pages and control lights and music from shifter blips (June 2026 fix for unresponsive bonus buttons) | built: Function 1/2/3 single/double/long mapped to actions (axs-controls.md); unconfirmed on air | small | yes |
| Shimano Di2 | Yes, incl. Synchro Shift | built (ANT+ device type 128; devices.md) | small | yes |
| Radar | ANT+ radar, Wahoo TRACKR radar (May 2025 on v2); LEDs (v2) or flashing status bar (R3) | in progress: decoder and status channel built, byte layout unverified, no edge bar or sound yet (roadmap M4; devices.md) | medium | yes |
| Smart lights | ANT+ lights, controllable from bonus buttons | idea (roadmap "Ideas", ANT+ type 35 recognised only) | medium | partly: depends on whether the vendor nRF firmware sends acknowledged control messages |
| Smart trainer control | ANT+ FE-C and KICKR: ERG, resistance, KICKR Climb and Headwind | idea (FE-C recognised only; roadmap "Ideas") | medium (low priority for the owner) | partly: FE-C needs nRF transmit support; BLE FTMS is possible on the ESP32 |
| Tyre pressure | SRAM TyreWiz (DCR 2022, v2) | none | small | yes (ANT+ TPMS through the nRF, unverified) |
| Core temperature, sweat, ventilation | R3 only: CORE, FLOWBIO, hDrop, Tymewear (June/July 2026) | none | small | yes (BLE profiles) |
| Muscle oxygen | Moxy (ANT+) | none | small | yes |
| GoPro control | Yes (R3; v2 reports mixed) | none | small | yes (GoPro's BLE API) |
| E-bike (LEV) | Not documented | none | none | yes |
| Specialized ANGi crash sensor | Shows ANGi's crash countdown and lets you cancel it | none | small | yes (BLE) |

### Training

| feature | theirs | ours | gap | feasible |
|---|---|---|---|---|
| Structured workouts | From TrainingPeaks, TrainerRoad (3 days ahead), Today's Plan, Xert, SYSTM, Best Bike Split; interval alerts | idea (roadmap "Ideas") | large | yes (FIT workout files through the phone) |
| Training plans | Calendar plans sync to the device; SYSTM plans need the Wahoo Pro tier | none | medium | yes (through the phone) |
| FTP test | 4DP and Half Monty tests in SYSTM on an indoor trainer; no outdoor test on the device documented | none | small | yes |
| Training load / fitness / recovery | In the Wahoo app (Core/Pro tiers, late 2025): Dimensional Training Load, Training Capacity, Fitness Score, Recovery Response; not on the device | built on the device: IF, TSS, time in zone, kJ (telemetry.md); nothing across rides | small (the owner has Strava) | yes |

### Alerts and safety

| feature | theirs | ours | gap | feasible |
|---|---|---|---|---|
| Incident/crash detection | None built in; only via the ANGi helmet sensor | none | none | yes (IMU on the nRF; needs the phone to send a message) |
| Live tracking | Live Track through the phone app; links expire after 12 h | none | medium | yes (relayed by the companion app; no cellular on the C706) |
| Custom alerts | Time, distance, lap, sensor battery, ride status, interval and segment alerts; 3 volume levels | built: lap banner and notification banner (ui.md "Popups"); no custom alerts, no auto-pause or zone banners | medium | yes |
| Audible alerts / bell | v2 beeper; R3 speaker with voice prompts and a double-tap digital bell | planned: audio through the ES8311 codec, pins unknown (roadmap M4) | medium | partly: depends on finding the speaker path |

### Phone and connectivity

| feature | theirs | ours | gap | feasible |
|---|---|---|---|---|
| Call/text/email notifications | Yes (iOS and Android) | planned: ANCS, banner UI built (roadmap M3) | medium | yes |
| Music control | Yes, on a music page and from bonus buttons; one R3 reviewer could not get Spotify control to work | planned: AMS; music page built against a stub (roadmap M3; ui.md "Pages") | medium | yes |
| Weather | None (the5krunner) | none | none | partly (through the phone) |
| Ride upload | Automatic over Wi-Fi or the phone to Strava, TrainingPeaks, RWGPS, Komoot, Today's Plan, Xert, Relive, Dropbox | planned: ride sync and Strava upload by the app, Wi-Fi upload (roadmap M2, M3) | large | yes |
| Companion app | ELEMNT app (v2) / Wahoo app (R3) on iOS and Android: pairing, pages, profiles, routes, maps, integrations, firmware, Live Track | planned: iPhone-only SwiftUI app; nothing built (companion-app.md "Status: study") | large | yes (iPhone only) |
| Firmware updates | Over Wi-Fi or through the app | idea: OTA into the second app slot (roadmap "Ideas"); flash tool over USB built | medium | yes |
| Third-party apps / SDK | None (no app store; the owner's Karoo has one) | none as a plugin API; the firmware is open source MicroPython | none vs Wahoo | yes |
| A-GNSS | Phone and Wi-Fi supply assistance; DCR saw a 2 min first fix once (2022); about 10 s on R3 | planned: EPO from the app or Wi-Fi; parser built (roadmap M1; devices.md "GNSS") | medium | yes |
| USB file access | R3: FIT files over USB (March 2026) | planned: USB mass storage (roadmap M1) | small | yes |

### Recording

| feature | theirs | ours | gap | feasible |
|---|---|---|---|---|
| FIT recording | Yes, multi-band GNSS, barometer | built: FIT with crash recovery, per-sensor device_info, gear-change events (telemetry.md "Recording") | none | yes |
| Laps, auto-lap, auto-pause | Yes; auto lap distances in whole units only on R3 | built (telemetry.md "Ride") | none | yes |
| Segments | Strava Live Segments, Summit Segments | none | large | partly (see Climbs) |
| Ride history on the device | Yes | built: Menu > Rides (list, summaries, totals, delete; 2026-12-29) | small | yes |

### Setup and UX

| feature | theirs | ours | gap | feasible |
|---|---|---|---|---|
| Profiles | v2: none (DCR). R3: bike/workout profiles (pages, alerts, zones, auto lap/pause, GPS), made on the device or in the app | none: one rider profile and one page set (ui.md "Menus") | medium (road vs gravel/MTB matters to the owner) | yes |
| Pre-ride check | R3: Ready to Ride dashboard (profile, route, workout, sensors and their batteries) | built in part: Status screen and sensor icons (ui.md) | small | yes |
| Touch vs buttons | v2: 6 buttons, no touch. R3: touch plus buttons; touch fails when wet and is over-sensitive between pages | built: 5 keys plus touch gestures (decision 261227-232629-14); touch feel untested | none on paper | yes |
| Setup without a phone | Needs the app for setup and pairing (QR code on R3) | built: everything set on the device | none (ours ahead) | yes |
| Readability | R3: transflective, colours muted, needs backlight in shade; v2 64 colours | built: RGB565 day/night themes; transflective look not checked (ui.md "Not done") | unknown until hardware | yes |
| Languages | 12 device/voice languages incl. Polish (July 2026) | English only | small (not needed by the owner) | yes |

### Battery and power modes

| feature | theirs | ours | gap | feasible |
|---|---|---|---|---|
| Battery life | v2: 17 h claimed. R3: 25 h claimed, 15–20 h tested with auto backlight, about 20 h with the backlight off (the5krunner) | unknown: no device timings or current draw measured | unknown | partly: ESP32-S3 plus LCD; depends on the backlight and sleep work |
| Power modes | No named modes; settings that save power (backlight auto/off, notifications, segments, Live Track) | none: no backlight timeout, no auto backlight (ui.md "Not done") | medium | yes (ambient light sensor on the C706 unknown) |

### Other

| feature | theirs | ours | gap | feasible |
|---|---|---|---|---|
| GNSS | Dual-band GPS, GLONASS, Galileo, BeiDou, QZSS | built: NMEA parsing for the Airoha multi-band receiver (devices.md) | none on paper | yes |
| Simulator / testing | — | built: desktop simulator with replay (sim.md) | n/a | — |
| Vendor support | Maintenance releases; v2 only bug fixes since 2025 | owner-maintained | — | — |

## Top gaps for this owner

Ordered by importance for a road and gravel/MTB rider with AXS, Quarq, an iPhone and Strava who
is used to a Karoo. Effort: S days, M 1–3 weeks, L 1–2 months, XL more.

1. **Hardware bring-up**: every "built" feature is unproven until it runs on the C706, and
   battery life is unknown. L.
2. **Route following with off-course alert** (breadcrumb, distance to go): the base of any
   navigation, and needs no routing data. M.
3. **Companion app core** (bonding, route upload, ride download): the route, upload,
   notification and music features all wait on it. XL.
4. **Turn-by-turn cues** computed at import, with a next-turn banner and alerts: Wahoo's main
   strength, and the owner rides unfamiliar gravel routes. L.
5. **Automatic Strava upload** of rides (through the app, or Wi-Fi as a fallback): today a ride
   only leaves the device by USB, and USB mass storage is also unbuilt. M (after 3).
6. **Route import from Strava, Komoot, RWGPS and files**: that is where the owner's routes live.
   M per source.
7. **Phone-assisted re-routing** (Back on Track) plus Retrace on the device: a missed turn on
   gravel is common. Retrace S–M; re-routing L.
8. **Climbs on a route** (Summit-style climb list, profile and chevrons, precomputed on the
   phone): the elevation profile page alone is a large share of the value. M–L.
9. **Wi-Fi map pack downloads** and the monthly CI pack build to R2: without them maps need a
   manual copy. M.
10. **Bike/activity profiles** (road vs gravel/MTB page sets, auto-pause and auto-lap settings):
    the ROAM 3 has them and the owner rides both. M.
11. **Audible alerts** through the ES8311 (turns, radar, laps), and later voice prompts and a
    bell: depends on finding the speaker pins. M.
12. **Radar finished**: verify the byte layout, draw the edge bar, add sound. Safety matters on
    the road. S–M once a radar is at hand.
13. **iPhone notifications (ANCS)**: the banner already exists. M.
14. **Music control (AMS)**: the page already exists. M.
15. **Map labels** (street names, place names) and POIs: needed to make turn cues readable on
    the map. L.

Just outside the list: structured workouts (L), Live Track through the app (M–L), OTA updates
(M), Summit Freeride without a route (L), Strava Live Segments (L, API access limits).

## What they do that this hardware cannot do (or only partly)

- **Full on-device routing** to an address or POI with search: the ROAM 3 has 2 GB RAM against
  our 8 MB PSRAM. Short rejoin searches are possible in C; anything else needs the phone.
- **16 M colours**: the LCD path is RGB565 (65 k colours). The resolution is the same.
- **Spoken prompts and a loud bell** are possible only if the ES8311 speaker path is loud
  enough; the pins and the speaker's quality are unknown.
- **Android companion app and Bluetooth Classic**: out of scope (iPhone only) or impossible (no
  Bluetooth Classic). Neither matters against the ROAM, which also uses BLE.
- **Smart trainer and light control** depend on the vendor nRF firmware sending ANT+ control
  messages, which is unverified. BLE FTMS for trainers is possible on the ESP32.
- **Live Track without a phone** is not possible on either device; both need a phone, since
  neither has cellular.
- **Wind sensor** (ELEMNT ACE only): no such hardware on the C706 or the ROAM.

## Sources

Fetched 2026-12-28 unless noted. Wahoo's support site (support.wahoofitness.com) refused
automated fetches (HTTP 403). Statements attributed to its release-note and support pages come
from search-result snippets and from the5krunner's release tracker, not from reading the pages.

- BikeRadar, "Wahoo's new Roam and Bolt bike computers…", 8 April 2025:
  https://www.bikeradar.com/news/new-wahoo-roam-bolt-2025
- DC Rainmaker, "Wahoo BOLT 3 & ROAM 3 Hands-On", 10 April 2025:
  https://dcrainmaker.com/2025/04/wahoo-bolt3-roam-3-hands-on-details-comparison-to-ace.html
- DC Rainmaker, "Wahoo ELEMNT ROAM V2 (2022) In-Depth Review", 4 October 2022:
  https://dcrainmaker.com/2022/10/elemnt-computer-review.html
- the5krunner, "Wahoo Roam 3 Review", 28 May 2025 (page modified 20 November 2026):
  https://the5krunner.com/2025/07/09/wahoo-roam-3-review/
- the5krunner, Wahoo Roam 3 spec page and software release tracker, updated 22 December 2026:
  https://the5krunner.com/specs/wahoo/roam-3/
- the5krunner, "Wahoo's new 4DP metrics explained", 3 November 2025:
  https://the5krunner.com/2025/11/03/wahoo-4dp-new-metrics-dtl-stl-ltl-explained/
- Cyclingnews, "Wahoo Elemnt Roam v3 Review", 25 July 2025:
  https://www.cyclingnews.com/reviews/wahoo-elemnt-roam-v3-review
- Bicycle Retailer, Wahoo sensor integration announcement, 2 June 2026:
  https://bicycleretailer.com/announcements/2026/05/29/wahoo-updates-elemnt-computers-native-next-generation-sensor-integration
- Wahoo, ELEMNT integrations page (undated): https://uk.wahoofitness.com/devices/bike-computers/elemnt-integrations
- Wahoo support (search snippets only): ROAM v2 firmware release notes
  https://support.wahoofitness.com/hc/en-us/articles/7943991399186 ; ROAM 3 release notes
  https://support.wahoofitness.com/hc/en-us/articles/26243388642194 ; Routes on ACE/BOLT 3/ROAM 3
  https://support.wahoofitness.com/hc/en-us/articles/22710659712658 ; Live Track
  https://support.wahoofitness.com/hc/en-us/articles/24743760966034 ; Customize workout profiles
  and pages https://support.wahoofitness.com/hc/en-us/articles/22709892604306 ; Summit
  https://support.wahoofitness.com/hc/en-us/articles/22862453573906
- BikeRadar, "Summit Freeride" news (undated in snippet): https://www.bikeradar.com/news/wahoo-summit-freeride/
- BikeRadar, Wahoo app subscription tiers (2026): https://www.bikeradar.com/news/wahoo-app-new-subscription-tiers
- Review snippets (search results only): 220 Triathlon ROAM 3 review
  https://www.220triathlon.com/wahoo-elemnt-roam-3-review ; Singletracks ROAM V3 review
  https://www.singletracks.com/?p=710136 ; Wahoo forum "Roam 3 no indication when off route?"
  https://wahoox.forum.wahoofitness.com/t/roam-3-no-indication-when-off-route/31247
- Not found: a DC Rainmaker in-depth ROAM 3 review (only the hands-on), and an official
  ROAM 3 field list or any documentation of a graph data field.
