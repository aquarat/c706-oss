# Comparison: Hammerhead Karoo (2024 "Karoo 3") against c706-micropython-oss

Researched 2026-12-28. The Karoo covered here is the 2024 model that Hammerhead sells as "Karoo"
and reviewers call "Karoo 3", on software up to build 1.674.2593 (10 December 2026). Hammerhead is
now part of SRAM: hammerhead.io redirects to sram.com, and the release notes are published at
shop.sram.com. Our status comes from `docs/roadmap.md` and `docs/design/*.md` as of the same date.
In this document "built" means coded and tested in the simulator only. Nothing of ours has run on
a C706 yet, so every "built" item still has to be brought up on hardware.

## 1. Summary

- **Where we already match on paper (built, not yet on hardware):** configurable data pages with 1
  to 10 fields and a wide set of power, HR, lap and zone fields, plus zone-coloured background
  graphs, which the Karoo only offers as separate chart fields. We also have FIT recording with
  laps, auto-pause and auto-lap, ANT+ and BLE HR, power and speed/cadence, and Quarq zero offset.
  For SRAM AXS we have gear display, per-component batteries and the extra buttons mapped to page
  changes. Two more items are built and have no native Karoo equivalent: Di2 decoding over ANT+
  (on the Karoo this needs the third-party Ki2 extension) and an on-device "learn a button" screen.
- **Where we fall furthest short:** everything that depends on the phone or the cloud. That covers
  route sync from Strava, Komoot and RideWithGPS, turn-by-turn and re-routing, automatic Strava
  upload, notifications, music, live tracking, weather, workouts and training-metric sync. All of
  it is planned or idea, because the companion app does not exist yet. CLIMBER (climbs shown with
  or without a route) is only an idea for us. Map delivery is designed but not running: no hosting
  job and no Wi-Fi download screens. The Karoo's Android extension ecosystem has no counterpart.
- **AXS specifically:** the Karoo gets AXS through SRAM's own account sync (bikes, components,
  tyre pressure, Flight Attendant control) on top of ANT+ button control. Ours is the ANT+ route
  that Garmin and Wahoo also use. It covers what the owner uses (gears, batteries, Bonus
  Button/Blip page changes) but has never seen a real groupset.

## 2. Feature table

Legend for "ours": the status word comes from the roadmap or design doc named after it. "none"
means no doc mentions it. Gap size is measured against what this owner uses.

### Data pages and fields

| feature | theirs | ours | gap | feasible on our hardware |
|---|---|---|---|---|
| Configurable data pages | Ride profiles hold any number of pages, up to 10 fields each, edited on the device (DCR 2024) | built: any number of pages (validated to at most 12), layouts 1–10 fields, on-device page editor (roadmap M1, ui.md) | none | yes, already built |
| Field library | Large native set plus fields from extensions; 2025–26 added CLIMBER, Strava Live Segment, sunrise/sunset, lap W/kg, Next Primary Target, media and bike-bell fields | built: 100 sources in 14 categories incl. NP/IF/TSS, %FTP, W/kg, HR %max/%LTHR/%HRR, decimal zones, VAM, laps, sunrise/sunset, gears, AXS batteries (telemetry.md) | small | yes |
| Chart/graph fields | Chart-style fields; workout graph coloured by zone (1.628.2410, Apr 2026) | built: per-field background graph coloured per column by HR/power zone, or solid zone colour (roadmap M1, ui.md) | none (ours richer) | yes |
| Zone distribution fields | Power/HR zone distribution as % or time; numeric time-in-zone, double-tap cycles zones (1.620.2390, Mar 2026) | built: time in zone per zone, ride and lap (telemetry.md) | small | yes |
| Edge bar overlay (power/HR) | karoo-powerbar extension: zone-coloured bar along the top/bottom edge over every page (power, HR, speed, cadence, grade, route progress, gears…) | none for a generic bar; a radar edge bar is part of the in-progress radar item (roadmap M4) | medium | yes, a filled rectangle per tick in the C draw core |
| Three-column HUD / multi-value fields | Extensions such as Barberfish, KDouble (carousel fields) | none | small | yes |

### Graphs and zones

| feature | theirs | ours | gap | feasible |
|---|---|---|---|---|
| HR and power zones | Zones on the profile; synced automatically from TrainingPeaks, Strava or intervals.icu (Training Metrics sync, 1.638.2460, Jun 2026) | built: zones from profile values entered on the device (telemetry.md; decision 261227-231740-13); import from Strava/intervals.icu planned in the companion app (companion-app.md §6.6) | small | yes, through the companion app |
| Elevation profile of route | Route elevation graph on the map page, zoomable; CLIMBER colours | planned with routes (roadmap M2) | large | yes |
| Ride summary | Post-ride summary with workout data (1.632.2430) and low-battery alerts (1.669.2569); review on the Dashboard with per-gear AXS stats | built: ten-total ride summary (ui.md); ride history browser planned (roadmap M1) | medium | yes; per-gear stats need a companion or web view |

### Navigation, routing and re-routing

| feature | theirs | ours | gap | feasible |
|---|---|---|---|---|
| Route sources | Strava, Komoot, RideWithGPS, TrainingPeaks routes synced through the Dashboard; GPX/FIT share sheet in the companion app; Dashboard route planner with surface preference, up to 500 waypoints (1.650.2509) | planned: GPX/FIT courses, companion import from Google/Apple Maps share sheet and files, RWGPS API (roadmap M2/M3, companion-app.md) | large | yes, via the companion app |
| Turn-by-turn | Cues in a drawer, auto POIs, surface cues incl. metal and train tracks (1.591.2272), trail cues (1.640.2470), audible cues | planned: cues computed at import, next-turn banner, cue list (companion-app.md §4.1–4.2) | large | yes; cues come from the phone router so the device needs no graph |
| Off-course and re-routing | Automatic re-routing to the nearest point on route, can be turned off per profile or in-ride; red off-route line. Whether it works with no data connection is not documented; users report it over-eager | planned: off-course alert (40 m / 10 s) and rejoin arrow; phone-assisted re-routing over BLE; on-device rejoin routing is an idea (companion-app.md §4.1, roadmap ideas) | large | partly: phone-assisted yes (needs mobile data); on-device only short rejoin searches, months of C work (companion-app.md §4.3) |
| Route to start/home, pin drop, reverse route | On-device actions; also assignable to AXS buttons | none (route reverse could be trivial once routes exist) | medium | partly: needs a router; phone-assisted or a short on-device search |
| Address search | Needs internet; failed in DCR's test; address can be sent from Apple/Google Maps via the companion app | planned: share-sheet import via companion app (companion-app.md §1) | medium | yes via the phone; no on-device geocoder |
| Breadcrumb mode | "Follow as breadcrumb" option | planned as level 1 of navigation (companion-app.md §4.1) | large | yes |
| Device-to-device sharing | Karoo Share: routes and profiles between Karoos without phone or internet (1.620.2390) | none | small | yes (BLE or Wi-Fi) |

### Maps and map delivery

| feature | theirs | ours | gap | feasible |
|---|---|---|---|---|
| Offline base map | Free worldwide OSM-based maps by continent > country > state, downloaded on the device over Wi-Fi; prompt when powered on outside downloaded areas; 64 GB storage | built: own vector pack format, builder and C renderer, heading-up/north-up, zoom (roadmap M2, maps.md); planned: monthly CI to Cloudflare R2, Wi-Fi catalogue and resumable downloads (roadmap M2; RegionDownload logic built, network layer not) | medium | yes; eMMC capacity limits how many regions fit |
| Labels and POIs | Road/place labels, POIs on map and in drawers | none: label payload reserved, not implemented (maps.md "Not done") | medium | yes, more renderer and font work |
| Topo contour lines | Downloadable map layer (1.581.2228, Sep 2025) | none | small | yes, adds pack size and builder work (DEM processing) |
| Heatmaps | Suunto heatmap layer; personal heatmap from own rides (1.652.2514, Sep 2026) | none | small | partly: personal heatmap from own FIT files yes; Suunto data is licensed |
| Trail maps | MTB trail difficulty colours (OSM), trail turn cues (1.640.2470) | none | medium (owner rides MTB) | yes, OSM `mtb:scale`/`sac_scale` tags into the pack classes |
| Map speed | Android map engine; DCR reports lag only slightly better than Karoo 2 | estimated 24–231 ms full redraw (decisions 261227-233617-01, 261227-235515-11), unmeasured on device | unknown | likely; must be measured |

### Climbs (CLIMBER, ClimbPro-style)

| feature | theirs | ours | gap | feasible |
|---|---|---|---|---|
| Climb detection on a route | CLIMBER pop-up drawer: profile coloured by gradient, grade, distance to top; thresholds All / Medium+Large / Large only (min 400 m, 3 %); configurable fields (1.548.2092, 1.559.2149) | idea: "Climb detection on routes (ClimbPro-like)" (roadmap ideas); a static climbing data page is built (ui.md default page 5) | large | yes: needs routes with elevation first |
| Climbs without a route | Predictive Path (since 2022) guesses the road ahead and shows climbs on free rides | none | large | partly: needs a road graph and elevation on the device; our packs hold drawing geometry, not routing topology or elevation |
| Climbs on the web planner | CLIMBER on Dashboard (1.620.2390) | none (companion app could show them) | small | yes, in the app |
| Climb pacing | 7Climb extension (pacing assistant) | none | small | yes |

### Sensors

| feature | theirs | ours | gap | feasible |
|---|---|---|---|---|
| HR, power, speed/cadence | ANT+ and BLE, sensor pool per ride profile | built: ANT+ via nRF and BLE on the ESP32, one manager, source priority, auto-reconnect (roadmap M1, ble.md) | none on paper | yes |
| Power meter calibration | Calibrate from sensor details | built: Quarq zero offset over ANT+ and BLE, auto-zero toggle (axs-controls.md) | none | yes |
| SRAM AXS gears and batteries | Signed-in SRAM account syncs AXS bikes and components ("AXS Bike Sync"); graphical gear field; battery per component, low banner; reworked "configure gearing" screen (1.674.2593) | built: gears, per-component batteries, low-battery banner, gear-change FIT events, chainring/cassette presets chosen by hand (axs-controls.md) | small (unverified) | yes over ANT+; account sync and teeth from the groupset no (private) |
| SRAM AXS buttons | Configure Controls: per Bonus Button/Blip, short/long and both-buttons combo; Karoo actions incl. swipe pages, lap, bell, skip interval, zoom, navigate home/start, drop pin, media, plus extension actions; Blips short press only | built: Function 1/2/3 single/double/long mapped to next/prev page, page N, lap, start/pause, zoom, backlight, music, dismiss; learn screen and ANT+ page capture (axs-controls.md); button bytes unconfirmed | small (unverified) | yes; depends on the vendor nRF forwarding page 2 |
| Shimano Di2 | Not native (Shimano withdrew it in 2022); Ki2 extension restores gears, battery, mode, hood buttons | built: Di2 decoding over ANT+ (roadmap M1) | none (ours ahead, if it works) | yes |
| Tyre pressure | Zipp AXS wheel sensors / Quarq TyreWiz, live and in ride review | none | medium | yes: ANT+ tyre pressure profile via the nRF, if it forwards it |
| Flight Attendant suspension | Full control from Control Center (1.628.2410) | none | none for this owner (not listed) | no: SRAM private AXS link |
| Radar | All ANT+ rear-view radars; tones, mute, alert improvements (1.559.2149, 1.658.2535) | in progress: decoder and status channel built, byte layout unverified; edge bar and audible alert still to come (roadmap M4) | medium | yes |
| Lights | ANT+ smart lights with auto control | idea (roadmap ideas, ANT+ type 35) | medium | yes over ANT+ (needs the nRF to transmit) |
| E-bike | ANT+ LEV: assist level, range, motor output, battery | none (type 17/35 recognised only) | small | yes over ANT+ LEV |
| Smart trainer | ANT+ FE-C: ERG target power, resistance, simulated grade | idea (roadmap ideas, FE-C) | small (outdoor rider) | yes over ANT+ |
| Core body temperature | ANT+ CORE sensor native | none | small | yes (ANT+ or BLE) |
| Other sensors via extensions | Moxy muscle oxygen, hDrop sweat, GoPro (ClipRide), Cycliq cameras, Garmin/ANT+ remotes (KRemote) | none; ANT+ Controls remotes need channel-master mode (axs-controls.md "Not done") | small | partly: BLE profiles yes; ANT+ master mode unknown on the vendor nRF |

### Training

| feature | theirs | ours | gap | feasible |
|---|---|---|---|---|
| Structured workouts | Synced from TrainingPeaks, TrainerRoad, intervals.icu, Xert and the public API; workout drawer, targets, power smoothing, Next Primary Target field, skip interval from AXS | idea: "Workouts (structured intervals with target zones)" (roadmap ideas) | large | yes |
| Training metrics sync | FTP, zones, weight synced from TrainingPeaks/Strava/intervals.icu (1.638.2460) | planned: profile import from Strava/intervals.icu in the companion app (companion-app.md §6.6) | medium | yes |
| FTP test | WattRamp extension | none | small | yes |
| Training load / recovery | None native (DCR criticism); AI Endurance (HRV) and Xert extensions | TSS and IF per ride built (telemetry.md); no load model | small | yes, a CTL/ATL model over the ride history |
| Virtual rival | KGhost extension | none | small | yes |

### Alerts and safety

| feature | theirs | ours | gap | feasible |
|---|---|---|---|---|
| Custom alerts | One-time, repeating or event-based per profile, with snooze (1.600.2303, Dec 2025; 1.613.2351) | none; no zone-change or auto-pause banners (ui.md "Not done") | medium | yes |
| Audio | Loud beeper; per-profile audio for turns, intervals, radar, segments, notifications, e-bike; digital bike bell; alerts to Bluetooth headphones | planned: audio cues via ES8311 codec, pins unknown (roadmap M4) | medium | partly: speaker/buzzer yes; headphones no (no Bluetooth Classic; no LE Audio on the S3) |
| Incident/crash detection | Not native; SAiFELY extension (1.620.2390) | none | small | partly: IMU is there; alerting someone needs the phone app |
| Live tracking | Via the companion app's data: link every 30 s, auto-share by email at ride start, 24 h links (1.585.2249) | idea (companion-app.md §6.10) | medium | yes via the phone |
| Low-battery alerts | Head unit and SRAM components, also post-ride | built for AXS components (axs-controls.md); head-unit alert not documented | small | yes |

### Phone and connectivity

| feature | theirs | ours | gap | feasible |
|---|---|---|---|---|
| Notifications | Messages, calls, voicemail, other apps, per profile; dismiss only on the phone | planned: ANCS, banner UI built (roadmap M3) | medium | yes (ANCS needs no app) |
| Music control | Play/pause/skip/volume, needs companion app running; assignable to AXS buttons (1.585.2249, Oct 2025) | planned: music page built against a stub, AMS backend (roadmap M3); remote-button music actions built (axs-controls.md) | small | yes (AMS needs no app) |
| Weather / wind | Extensions: Headwind (relative wind, forecast), Epic Ride Weather, myWindsock | none | medium | partly: needs forecast data from the phone over BLE or Wi-Fi |
| Ride upload | Automatic to Dashboard, Strava, TrainingPeaks, intervals.icu, Apple Health (1.608.2316) | planned: companion app ride sync and Strava upload (roadmap M3) | large | yes |
| Companion app | iOS and Android: sync, routes, workouts, live tracking, notifications, media, APK sideload, firmware notices | planned: native SwiftUI iPhone app (roadmap M3, companion-app.md) | large | yes |
| Add-on apps / SDK | karoo-ext Android SDK (Apache-2.0): data types, custom field views, alerts, beeper, sensors, bonus actions for buttons; Extension Library (SRAM licence) plus APK sideload; dozens of extensions | none: the firmware is open source, but there is no plug-in API | large | partly: MicroPython could load `.py`/`.mpy` plug-ins from the eMMC, within the RAM budget |
| Firmware updates | Over Wi-Fi, about every two weeks | idea: signed OTA over Wi-Fi (roadmap ideas) | medium | yes (two app slots) |

### Recording

| feature | theirs | ours | gap | feasible |
|---|---|---|---|---|
| FIT recording | FIT with sensors; ride-loss bugs fixed in 2025–26 (1.591.2272, 1.628.2410) | built: FIT with crash recovery, device_info per sensor, gear events (telemetry.md) | none on paper | yes |
| Laps, auto-pause, auto-lap | Manual, auto-lap incl. by location, auto-pause | built: manual, auto-lap by distance, auto-pause (telemetry.md) | small (no lap by time or location) | yes |
| Live segments | Strava Live Segments with fields (1.573.2195) | none | medium | partly: needs Strava segment data via the phone (Strava API terms apply) |
| Ride history | On device and Dashboard | built: Menu > Rides and the web app's Rides tab (2026-12-29) | medium | yes |

### Setup and UX

| feature | theirs | ours | gap | feasible |
|---|---|---|---|---|
| Ride profiles | Several profiles, each with pages, sensors, alerts, audio, battery mode | none: one rider profile and one page set (ui.md) | medium (road vs gravel/MTB) | yes |
| Configuration | On device and Dashboard (web) | built: on-device editor; planned: phone page editor (companion-app.md §6.4) | small | yes |
| Input | 3.2" 480x800 touch, five buttons, Rain Lock | 320x480 touch and five keys, gestures (decision 261227-232629-14) | small | yes |
| Themes | Light/dark UI, ambient light sensor drives brightness | built: day/night themes; no automatic switching or backlight timeout (ui.md "Not done") | small | partly: no ambient light sensor known; sunset-based switching yes |
| Readability | DCR: least readable of three in sun, fingerprint magnet | unknown until on hardware | unknown | unknown |

### Battery and power modes

| feature | theirs | ours | gap | feasible |
|---|---|---|---|---|
| Runtime | 3,200 mAh; claimed 15 h default, about 30 h battery save, about 35 h advanced savers; DCR measured 11–13 h | unmeasured | unknown | unknown until bring-up |
| Power modes | Battery Save: screen off until triggers (laps, climbs, alerts), brightness cap 45 %, slower processing option | none (no backlight timeout yet, ui.md) | medium | yes: backlight and CPU frequency control are available |

### Other notable

| feature | theirs | ours | gap | feasible |
|---|---|---|---|---|
| Hardware | 2 GHz, 4 GB RAM, 64 GB, Android 12, dual-band GNSS, Wi-Fi, IP67, 118 g | ESP32-S3, 8 MB PSRAM, 32 MB flash, eMMC, multi-band GNSS, Wi-Fi | n/a | n/a |
| Openness | Closed OS; SDK for add-ons; account sign-in required for many features | GPL firmware, no account, no cloud dependency | ours ahead | n/a |
| Component wear | WearTracker extension | none | small | yes |

## 3. Top gaps for this owner

Effort: S under a week, M a few weeks, L one to two months, XL more.

1. **Hardware bring-up of sensors and AXS** (everything above is unverified): until this is done the owner cannot ride it. M (needs the bike; axs-controls.md checklist).
2. **Route following with turn-by-turn**: the owner navigates on the Karoo today; breadcrumb, cues from import and an off-course alert are the minimum. L.
3. **Companion app with route import and sync** (Strava, Komoot, RWGPS, share sheet): routes reach the Karoo with no effort today. L.
4. **Automatic Strava upload**: without it every ride needs a cable. M (part of the app).
5. **Map delivery** (R2 CI job, Wi-Fi catalogue and download screens): the renderer is useless without packs. M.
6. **Re-routing** (phone-assisted first): the Karoo does it without being asked; road and gravel detours happen. L.
7. **CLIMBER-style climbs on routes**: a feature Karoo owners lean on; it needs routes first. M (route-free prediction: L/XL).
8. **AXS button actions beyond paging** (lap, bell, zoom, media, skip interval, both-button combo) confirmed on the real groupset: the owner relies on button control. S once captures exist.
9. **Edge power/HR bar overlay** (karoo-powerbar equivalent): the owner uses add-on overlays; it is cheap on our draw core. S.
10. **Phone notifications and music** (ANCS/AMS): the Karoo does both now; ours needs no app. M.
11. **Audio alerts through the speaker/buzzer** (turns, radar, alerts, bell): navigation and radar depend on sound. M (pins unknown).
12. **Radar finished and verified on a real unit**: a safety item the Karoo does well. S–M.
13. **Ride profiles** (road, gravel, MTB with their own pages and sensors): the owner rides several disciplines. M.
14. **Weather/headwind field via the phone**: a popular extension category. M.
15. **Structured workouts with intervals.icu/TrainingPeaks sync and training-metric sync**: the Karoo shows today's workout without effort. L.

Just outside the 15: custom alerts (S), battery save with backlight timeout (S–M), live tracking (M), tyre pressure (M), trail-difficulty map colours (M), OTA updates (M), ride history (M).

## 4. What the Karoo does that this hardware cannot

- **Bluetooth headphones** for alerts and audio: needs Bluetooth Classic (or LE Audio), which the
  ESP32-S3 lacks (decision 261227-224543-05).
- **A general app platform**: arbitrary Android apps (Ki2, Xert, AI Endurance, camera control
  apps) running beside the ride app in 4 GB of RAM. A small MicroPython plug-in API is possible;
  a comparable ecosystem is not.
- **SRAM-private integrations**: AXS Bike Sync through the SRAM account, Flight Attendant control,
  gear teeth read from the groupset and the encrypted AXS BLE link. These need SRAM's licence, not
  hardware; for us they are out of reach either way.
- **Fully offline on-device routing and address search at Karoo scale**: 8 MB PSRAM and the S3's
  CPU make a full routing graph and geocoder impractical (companion-app.md §4.3). Short rejoin
  searches remain possible.
- **Ambient-light auto brightness**: no light sensor is known on the C706.
- **Screen density**: 480x800 at 3.2" against our 320x480; fewer fields fit at a given font size.
- Licensed map data such as Suunto heatmaps is a matter of data licences, not hardware.

## 5. Sources

Accessed 2026-12-28 unless noted.

Primary (Hammerhead/SRAM):

- Karoo software release notes index, shop.sram.com, pages 1–3: https://shop.sram.com/blogs/change-logs , https://shop.sram.com/blogs/change-logs?page=2 , https://shop.sram.com/blogs/change-logs?page=3
- 1.585.2249 (2 Oct 2025), media player, live tracking auto-share: https://shop.sram.com/blogs/change-logs/karoo-software-build-version-1-585-2249
- 1.581.2228 (4 Sep 2025), Topo Lines: https://shop.sram.com/blogs/change-logs/karoo-software-build-version-1-581-2228
- 1.571.2185 (10 Jul 2025), audio alerts, Xert: https://shop.sram.com/blogs/change-logs/karoo-software-build-version-1-571-2185
- 1.591.2272 (30 Oct 2025), surface cues: https://shop.sram.com/blogs/change-logs/karoo-software-build-version-1-591-2272
- 1.600.2303 (11 Dec 2025), custom alerts: https://shop.sram.com/blogs/change-logs/karoo-software-build-version-1-600-2303
- 1.620.2390 (19 Mar 2026), Karoo Share, CLIMBER on Dashboard, SAiFELY/Moxy/ClipRide/7Climb: https://shop.sram.com/blogs/change-logs/karoo-software-build-version-1-620-2390
- 1.628.2410 (16 Apr 2026), Flight Attendant, WearTracker: https://shop.sram.com/blogs/change-logs/karoo-software-build-version-1-628-2410
- 1.638.2460 (25 Jun 2026), Training Metrics sync: https://shop.sram.com/blogs/change-logs/karoo-software-build-version-1-638-2460
- 1.640.2470 (9 Jul 2026), Trail Maps: https://shop.sram.com/blogs/change-logs/karoo-software-build-version-1-640-2470
- 1.650.2509 (20 Aug 2026), Extension Library developer flow, battery save fix: https://shop.sram.com/blogs/change-logs/karoo-software-build-version-1-650-2509
- 1.665.2548 (15 Oct 2026; the page body shows only a GPS fix): https://shop.sram.com/blogs/change-logs/karoo-software-build-version-1-665-2548
- SRAM, Karoo AXS integration: https://www.sram.com/en/learn/hammerhead/technologies/axs-integration
- SRAM, Karoo tech tips (radar, audio alerts, CLIMBER thresholds, extensions, sideloading): https://www.sram.com/en/learn/road/how-to-guides/karoo-tech-tips
- SRAM, Karoo routing and resources: https://www.sram.com/en/learn/road/how-to-guides/karoo-routing-and-resources
- karoo-ext SDK (Apache-2.0): https://github.com/hammerheadnav/karoo-ext
- Hammerhead support articles (the site refused automated fetches; content taken from search snippets): AXS controls https://support.hammerhead.io/hc/en-us/articles/25672636525979 , CLIMBER https://support.hammerhead.io/hc/en-us/articles/25602163627163-Karoo-OS-CLIMBER , Battery Save https://support.hammerhead.io/hc/en-us/articles/28074792847515-Karoo-OS-Battery-Save-Mode , Smart trainer https://support.hammerhead.io/hc/en-us/articles/25559624673179-Karoo-OS-Smart-Trainer-Integration , radar https://support.hammerhead.io/hc/en-us/articles/25605408318107-Karoo-OS-Rearview-Radar-Integration , personal heatmaps https://support.hammerhead.io/hc/en-us/articles/55308018624155-Karoo-OS-Personal-Heatmaps , extensions https://support.hammerhead.io/hc/en-us/articles/31150180125083-Hammerhead-Extensions
- Hammerhead product specification list (3.2" 480x800, IP67): https://www.hammerhead.io/pages/product-specification-list (via search snippet)
- CORE, pairing with Karoo: https://help.corebodytemp.com/hc/en-us/articles/34647648958482-Hammerhead (via search snippet)

Secondary:

- DC Rainmaker, Karoo 3 in-depth review (May 2024): https://dcrainmaker.com/2024/05/hammerhead-new-karoo-3-review-upgrade.html
- DC Rainmaker, CLIMBER without a route (Mar 2022): https://www.dcrainmaker.com/2022/03/hammerhead-updated-climbr-functionality-no-longer-requires-route.html
- the5krunner, 35-hour battery mode (31 Oct 2024): https://the5krunner.com/2024/10/31/hammerhead-karoo-gets-35-hour-battery-life-mode/
- the5krunner, Headwind and Powerbar (2 May 2025): https://the5krunner.com/2025/05/02/hammerhead-headwind-and-other-new-additions-with-the-latest-extensions/
- the5krunner, Karoo 3 SDK and Ki2 (22 Nov 2024): https://the5krunner.com/2024/11/22/karoo-3-sdk-di2-ki2-inbound-as-hammerhead-gives-the-green-light-to-a-new-sdk/
- BikeRadar, free apps for the Karoo (3 Feb 2025): https://www.bikeradar.com/features/tech/free-apps-fix-big-issues-with-hammerhead-karoo
- BikeRadar, Karoo 3 review: https://www.bikeradar.com/reviews/training/gps-computers/cycle-computers/hammerhead-karoo-3-review
- Ki2: https://github.com/valterc/ki2
- karoo-powerbar: https://github.com/timklge/karoo-powerbar
- karoo-headwind: https://github.com/timklge/karoo-headwind
- Karoo KRemote: https://github.com/lockevod/Karoo-KRemote
- Cycliq, AXS button actions on Karoo: https://support.cycliq.com/en-US/configuring-sram-axs-button-actions-6876837
- Hammerhead community, Force E1 shows only "AXS Action" (user report): https://support.hammerhead.io/hc/en-us/community/posts/49838184673691
- Hammerhead community, re-routing behaviour (user reports, several years): https://support.hammerhead.io/hc/en-us/community/posts/18663299562523
