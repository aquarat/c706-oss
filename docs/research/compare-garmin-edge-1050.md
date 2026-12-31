# Comparison: Garmin Edge 1050 versus c706-micropython-oss

Research date: 2026-12-28. Garmin side: the Edge 1050 (announced June 2024) on its current
firmware (stable 33.22 of November 2026; 34.11 beta, December 2026, contents unknown). Our side:
this repository's docs as of the same date. Remember that **"built" means coded and tested in the
simulator only; nothing in this firmware has run on a real C706 yet.** Source numbers in square
brackets point to section 5.

## 1. Summary

- **Where we already match the classic Garmin model:** configurable data pages with layouts of 1
  to 10 fields, about 100 data sources in 14 categories (including Garmin-style extras: NP, IF,
  TSS, %FTP, W/kg, decimal HR zone, lap and last-lap fields), zone-coloured graph fields, FIT
  recording with laps, auto-pause and auto-lap, ANT+ and BLE sensors, Quarq zero offset, and SRAM
  AXS gears, batteries and remote buttons mapped to page changes. All of this is **built**, not
  done. Our remote-button mapping (single/double/long on every Function button) is already
  broader than what Garmin users report working on the 1050, where only ANT+ Functions 1-4 save
  [A6].
- **Where we fall furthest short:** everything that needs a route, a phone or a server.
  Navigation (route following, turn cues, re-routing, ClimbPro), the companion app with Strava
  sync, phone notifications, live tracking, incident detection, group riding, hazards, weather,
  Strava Live Segments, an add-on platform like Connect IQ, and all of Garmin's Firstbeat
  training analytics (training status, load, stamina, Power Guide, suggested workouts). Most of
  these are only **planned** or **idea** for us, and some need services we do not run.
- The hardware is not the main limit. Apart from Garmin Pay (no NFC), the 3.5" 1000-nit screen
  and Garmin's proprietary services, nearly every gap is software we have not written.

## 2. Feature table

Legend for "ours": the status word as in `docs/roadmap.md` (done / built / in progress / planned
/ idea) or **none** when no doc mentions it, then the doc that says so. Docs: `roadmap` =
docs/roadmap.md, `ui` / `telemetry` / `maps` / `ble` / `axs` / `devices` / `companion` =
docs/design/*.md.

### 2.1 Data pages and fields (the "classic Garmin" model)

| Feature | Theirs | Ours | Gap | Feasible on our hardware |
|---|---|---|---|---|
| Data screens per profile | Several data screens per activity profile, added and edited on the device (Activity Profiles > Data Screens), drag to reorder or delete [G2] | built: any number of pages, up to 12 (`ui`, "Menus and settings") | none | yes |
| Fields per screen and layouts | 1 to 10 fields per screen according to reviewers (Garmin gives no official figure); +/- to change the layout, tap two fields to swap them, hold a field to change it [G2] | built: layouts 1, 2, 3, 3t, 4, 5, 6, 7, 8, 10, a picker with thumbnails, long press on a field to edit it, move earlier/later (`ui`) | none; Garmin has a tap-to-swap gesture | yes |
| Field catalogue | About 19 categories: cadence, cycling dynamics, distance, eBike, elevation, force, gears, graphical, HR, lights, MTB, navigation, other, power, smart trainer, speed, stamina, timer, workouts [A3] | built: 100 sources in 14 categories (`telemetry`, "Sources"); navigation fields are placeholders until routes exist | small (no eBike, stamina, cycling dynamics, lights or trainer fields) | yes |
| Graph and gauge fields | Graphical fields (power and HR zone bars, 10 s/30 s power graphs since 11.17), animated graphs and gauges (13.13), compass and map fields [G4, G5] | built: per-field background graph coloured by zone, solid zone colour, plain; window 30-600 s (`ui`, "Field cells") | small (no gauges, compass or mini-map field) | yes |
| Data Field Alternates | A backup field appears when its sensor drops (33.22, Nov 2026) [G6, A10] | partly built: speed falls back from the wheel sensor to GNSS, altitude from the barometer to GNSS (`telemetry`, "Fused channels"); there is no general per-field alternate | small | yes |
| Overview screens | Glances and widgets on the home screen, swipe-up Climb/Navigation/Strava panels at three heights, swipe-down controls menu [A3, G1] | none (status page and page menu only, `ui`) | medium | yes |
| Editing from the phone | Data screens and profiles editable in Garmin Connect; settings carry over from an older Edge [G3, G7] | planned: companion page editor, ranked 4th (`companion`, section 6) | medium | yes |
| Connect IQ (third-party fields, apps, widgets) | Connect IQ store, API level 6.0; about 10 CIQ fields per ride before the per-activity developer-field limit is hit (forum report); since 31.29 fields start with the timer [A12, G6] | none | large: the owner relies on Karoo add-ons today | partly: MicroPython could load sandboxed user modules from the eMMC, but RAM, a sandbox, an API and a store are all work |

### 2.2 Navigation, routing and re-routing

| Feature | Theirs | Ours | Gap | Feasible |
|---|---|---|---|---|
| Follow a course (breadcrumb, off-course alert) | Courses from Garmin Connect, Strava, Komoot (RideWithGPS not confirmed for the 1050); off-course warning [G3, G7] | planned: load GPX/FIT/companion routes, draw on the map, distance to go, off-course warning (`roadmap` M2; `companion` 4.1) | large | yes |
| Turn-by-turn prompts | Turn prompts with voice through the speaker; reviewers complain that prompts cover the data fields [G3] | planned: cues computed at import on the phone, next-turn banner (`roadmap` M2, `companion` 4.1) | large | yes; the device needs no routing graph |
| On-device route creation | Create routes on the touchscreen, popularity-based Trendline routing, road/gravel/MTB ride types, round trips (not confirmed), pin-drop from Apple Maps; reviewers found it slow (about 15 min for a 50 km route) [G1, G3, G9] | none: planning happens on the phone, with Valhalla running on the iPhone (`companion`, proposed) | large on the device; medium once the app exists | partly: a full router on the ESP32 is impractical (`companion` 4.3); phone planning is the plan |
| Re-routing when off course | Recalculates on the device; road.cc found it sometimes sends you back to the original route instead of rejoining later [G3] | idea: phone-assisted detours over BLE (`companion` 4.1 step 3, ranked 9th); on-device rejoin search only if that falls short (`roadmap` "Ideas") | large | partly: needs the phone and mobile data |
| Address and POI search | "Where To?" search; road.cc found address search unreliable [G3] | none | medium | partly: on the phone yes; our packs have no labels or POIs yet (`maps` "Not done") |
| Course sharing between devices | Garmin Share sends courses and timing gates device to device [G1, G6] | none | small | partly (over BLE through the phone) |

### 2.3 Maps and map delivery

| Feature | Theirs | Ours | Gap | Feasible |
|---|---|---|---|---|
| Basemap | Garmin Cycle Maps preloaded for the region, with Trailforks MTB trails worldwide; surface type and unpaved alerts [G9] | built: our own vector region packs and a C renderer, heading-up or north-up, zoom, ridden track, day and night (`maps`, `ui`) | medium: no labels, sea polygons, surface type or trail data (`maps` "Not done") | yes (OSM has surface and MTB tags) |
| Map delivery | Map Manager on the device downloads and updates over Wi-Fi; 64 GB storage [G1, G9] | planned: catalogue and resumable downloads coded (`maps` "Catalogue and downloads"), but the Wi-Fi screens and the monthly R2 CI job are planned (`roadmap` M2) | medium | yes (8 GB eMMC holds GB at an estimated 200-350 MB) |
| Map speed | Reviewers report 1-2 s redraws when panning or zoomed out [G3] | built: estimated 24-231 ms per full redraw on the S3, not yet measured (`roadmap` M2) | unknown until measured | yes |

### 2.4 Climbs

| Feature | Theirs | Ours | Gap | Feasible |
|---|---|---|---|---|
| ClimbPro on a course | Climb list, profile, remaining distance and ascent per climb [G9] | planned: climb profile for routes (`roadmap` M2); "climb detection on routes (ClimbPro-like)" is an idea (`roadmap` "Ideas") | large | yes (elevation can come from the route file or a DEM at import) |
| Climbs without a course | ClimbPro detects climbs on the fly; free-climb ETA (30.18); Climb Explore shows nearby climbs; auto climb/descent on by default for Enduro (32.20) [G6, G9] | none (a climbing data page with altitude graph, grade, ascent and VAM is built, `ui` default page 5) | medium | partly: needs elevation data in the map packs |
| Live climb challenges | Live climb leaderboards in GroupRide [G1] | none | small | partly (needs a server) |

### 2.5 Sensors

| Feature | Theirs | Ours | Gap | Feasible |
|---|---|---|---|---|
| HR, power, speed/cadence over ANT+ and BLE | Yes, both radios; Rally/Vector pedals with cycling dynamics [G8] | built: ANT+ through the nRF, BLE on the ESP32, one sensor manager with source priority and auto-reconnect (`ble`, `devices`) | small (no cycling-dynamics metrics such as power phase or platform centre offset) | yes |
| Power meter calibration (Quarq) | Sensors > meter > Calibrate [A4] | built: zero offset over ANT+ (and over BLE as a fallback), auto-zero toggle (`axs`) | none | yes |
| SRAM AXS gear display and batteries | Gears field category (gear, combo, ratio, gear battery); tooth counts are typed in under Sensor Details (SRAM's own page); gear-ratio analysis (29.22) [A1, A3, G6] | built: gears, ratio, teeth from chainring and cassette presets, per-component batteries, shift failures, FIT gear events (`axs`, `telemetry`) | none | yes; untested on a real groupset |
| AXS remote buttons (Blips, Bonus Buttons, MultiClic) | In the AXS app set "ANT+ Function n", then on the Edge "Set ANT+ Function" to page change, map, bell, lap and so on. Forum reports: Functions 5-8 do not save, and combo-press mappings break later edits [A1, A5, A6] | built: Functions 1/2/3 with single, double and long press mapped to any action, learn mode, capture tool (`axs`); the button bytes need a capture from the owner's bike | none, and possibly ahead | yes |
| Shimano Di2 | Di2 battery, shift mode, extra buttons can trigger the bell [A3, G1] | built: Di2 decoding over ANT+ (`roadmap` M1); Di2 buttons as actions not described | small | yes |
| Campagnolo, eBikes | Campagnolo 13-speed presets (13.13); Shimano STEPS and Bosch Smart System eBikes (31.29) [G5, G6] | none | small for this owner | partly: ANT+ LEV is public; Bosch is proprietary |
| Smart trainer control | FE-C and Bluetooth trainers with a Smart Trainer field category [G8, A3] | idea: FE-C (`roadmap` "Ideas"; `devices` "Not done") | medium | yes (FE-C over ANT+ needs a controlling channel; FTMS over BLE is easier) |
| Garmin Edge Remote / ANT+ Controls | Remote: press for the next page, hold for the previous one, lap, timer [A7] | none: needs the head unit as channel master, which the vendor nRF may not support (`axs` "Not done") | small (AXS buttons cover it) | partly, unknown |
| Tyre pressure (TyreWiz), core temperature (CORE) | No native fields; TyreWiz only through Connect IQ fields, which users struggled to find for the 1050 [A8] | none | small | yes (TyreWiz and CORE use BLE/ANT+) |
| Other Garmin accessories | inReach remote, Extended Display (a watch as a second screen), tempe temperature sensor [G8] | none | small | partly (tempe over ANT+ yes; Garmin's proprietary links no) |

### 2.6 Radar, lights and camera

| Feature | Theirs | Ours | Gap | Feasible |
|---|---|---|---|---|
| Rear radar | Varia radar bar on every page: icons sized by vehicle, orange or red glow by threat, tones; a radar screen with 5 fields; follows light/dark mode (31.29). Third-party ANT+ radars such as the Magene L508 also work [A9, A13, G6] | in progress: ANT+ radar decoder and channels built from public descriptions (byte layout unverified); the edge bar and audible alert are not built (`roadmap` M4; `devices`) | medium | yes |
| Lights | Varia light network: auto on, modes (Auto, High Visibility, Individual), light fields (battery, beam angle, mode) [A9] | idea: ANT+ light control, device type 35 (`roadmap` "Ideas") | medium | yes (the ANT+ lighting profile is public) |
| Radar camera (RCT715) | Camera controls on the Edge: photo, save clip, film ride [A9] | none | small | partly (the control link is Garmin's) |

### 2.7 Training

| Feature | Theirs | Ours | Gap | Feasible |
|---|---|---|---|---|
| Structured workouts | From Garmin Connect, TrainingPeaks (not confirmed for the 1050) and Daily Suggested Workouts (adapt to race events; can be turned off since 32.20); a new workout page is due Q1 2027 [A14, G6, G13] | idea: workouts with target zones (`roadmap` "Ideas") | large | yes |
| Plans and coaching | Garmin Coach event plans; Garmin Cycling Coach adaptive and Challenger plans (33.22) [G6, A10] | none | medium | partly: a plan needs a phone or server side |
| FTP and thresholds | FTP and lactate threshold detected automatically; changelog 11.17 dropped a legacy FTP test [G4] | built: FTP, LTHR and max HR entered by hand in the rider profile (`ui`, `telemetry`) | medium | yes (auto FTP from a power history is maths on the device or phone) |
| Ride load numbers | Training load and load focus, training status, recovery time, VO2 max, heat and altitude acclimation, cycling ability against course demands (Firstbeat). Training Readiness: not found in any 1050 source [G1, G9] | built: IF, TSS, NP, kJ per ride (`telemetry`); no cross-ride load, status or VO2 max | large | partly: CTL/ATL from saved rides is easy; Firstbeat's models are proprietary |
| Real-time stamina | Stamina, potential, estimated distance and time, a stamina bar; needs HR, VO2 max and 2-3 weeks of power [A14] | none | medium | partly (we would need our own model) |
| Power Guide | Power targets along a saved course from FTP, stamina, wind and (since 29.22) altitude [A14, G6] | none | medium | yes once routes exist |
| Smart fuelling, hydration | Smart fuelling alerts (29.22) [G6] | none | small | yes |
| MTB metrics | Grit, Flow, jump metrics, ForkSight, trail difficulty, Enduro/Downhill profiles, 5 Hz GPS (28.20) [G5, G6] | none | medium for gravel/MTB | partly: the IMU stream exists (`devices`), but metrics need models and testing |

### 2.8 Alerts and safety

| Feature | Theirs | Ours | Gap | Feasible |
|---|---|---|---|---|
| Incident detection | Accelerometer-based, also off-road; 30 s countdown, then a text and email with your location through the phone; does not call emergency services [A15, G6] | none | large | partly: the IMU stream exists (only after a power-key hold at power-on, per hardware notes); sending a message needs the companion app |
| LiveTrack | Live position page shared through Garmin Connect; 24 h cutoff fixed in 33.22 [G6, A16] | idea: "live tracking (the phone shares position, the device adds power and HR)" (`companion` section 6, later ideas) | large | partly (needs the app and a server) |
| GroupRide and messaging | Join by code or nearby: messages, rider positions on the map, crash alerts to the group, live climb leaderboards; group averages (29.22); Garmin Messenger texting (33.22) [A15, G1, G6] | none | medium | partly (needs a server and the phone's data link) |
| Crowdsourced hazards | Five hazard types reported and confirmed by riders, alerts on the route [A15, G1] | none | small | partly (needs a shared database) |
| Bell, voice alerts | Electronic bell through the speaker, mappable to AXS or Di2 buttons; double-tap shortcut and voice safety alerts (29.22) [A17, G6] | planned: audio cues through the ES8311 codec and speaker; pins not yet known (`roadmap` M4). The vendor firmware already has a bell (hardware notes) | medium | yes once the audio pins are found |
| Bike alarm | Motion alarm while parked [G10] | none | small | yes (IMU plus speaker) |
| Ride alerts | HR, power, time, distance and other alerts (standard Edge; not checked on 1050 sources) | none: "no auto-pause or zone-change banners" (`ui` "Not done"); banners exist | medium | yes |

### 2.9 Phone and connectivity

| Feature | Theirs | Ours | Gap | Feasible |
|---|---|---|---|---|
| Companion app | Garmin Connect for iOS and Android: sync, settings, courses, stats [G1] | planned: native SwiftUI iPhone app, nothing built (`companion`; decision 261227-225652-01 proposed) | large | yes |
| Notifications | Smart notifications; replies on Android only; Messenger since 33.22 [G6] | planned: ANCS (banner UI built) (`roadmap` M3) | medium | yes |
| Music control | Not confirmed for the 1050 | planned: AMS music page (page built against a stub) (`roadmap` M3) | none or ahead | yes |
| Weather | Forecast, plus a weather radar and wind map since 29.22 [G6] | none | medium | yes (through the phone, or over Wi-Fi) |
| Ride upload: Strava and others | Automatic sync through Garmin Connect to Strava, TrainingPeaks and others [G1] | planned: ride sync and Strava upload in the companion app (`roadmap` M3); Wi-Fi ride upload (`roadmap` M2) | large | yes |
| Route import from Strava, Komoot, RideWithGPS | Synced routes from all three partners (RideWithGPS not confirmed for the 1050) [G3] | planned: share-sheet GPX/FIT import, RideWithGPS API noted as the best input (`companion` 1.4-1.5) | large | yes |
| Strava Live Segments | Needs a Strava subscription; only on Strava routes until a promised "any route" update in Q1 2027; reviewers say Karoo's is better [G11, G13] | none | medium | partly: needs Strava's partner programme, not only code |
| Firmware updates | Over Wi-Fi, and over BLE from the phone since 13.13 [G5] | idea: signed OTA over Wi-Fi (`roadmap` "Ideas"); flash over USB today (`roadmap` M0) | medium | yes |
| A-GNSS / fast first fix | Short-term ephemeris for faster lock (28.20) [G5] | built: EPO upload and time assist in the GNSS driver; planned: the data source from the app and over Wi-Fi (`roadmap` M1, `devices`) | small | yes |

### 2.10 Recording

| Feature | Theirs | Ours | Gap | Feasible |
|---|---|---|---|---|
| FIT activity | FIT with full sensor and device detail, developer fields for Connect IQ | built: FIT with records, laps, session, per-sensor device_info, gear events, crash recovery (`telemetry`); no developer fields, user or bike profile yet | small | yes |
| Laps, auto-pause, auto-lap | Standard Edge features (manual laps, auto-pause, auto-lap by distance or position) | built: manual and distance auto-lap, auto-pause (`telemetry`); no lap by position | small | yes |
| Segments | Strava Live Segments, Garmin segments, timing gates (28.20) [G5, G13] | none | medium | partly (own segments yes; Strava's need a partnership) |
| Ride history | History and totals on the device and in Connect | built: Menu > Rides (list, each ride's summary, week / month / year totals, delete; 2026-12-29); planned: USB mass storage (`roadmap` M1) | small | yes |

### 2.11 Setup, UX and battery

| Feature | Theirs | Ours | Gap | Feasible |
|---|---|---|---|---|
| Activity and bike profiles | Several activity profiles (road, gravel, MTB, Enduro, Downhill, indoor), each with its own screens and settings [G2, G5] | none: one page set and one rider profile (`ui`) | medium for road plus gravel/MTB | yes |
| Controls | 3.5" touch plus 3 buttons (power, start/stop, lap) [G1] | built: 320x480 touch plus 5 buttons, every function on keys as well (`ui`, decision 261227-232629-14) | none; we are better for gloves and rain | yes |
| Screen and readability | 3.5" 480x800 transmissive LCD, 1000 nits, auto-brightness; glare in dappled light [G1, G3] | built: day and night themes, digits auto-fit up to 200 px; no auto day/night or backlight timeout (`ui` "Not done"); sunlight look unverified | medium | partly: the panel is smaller and dimmer, which we cannot change |
| Themes | Light and dark modes [G6] | built: day and night themes (`ui`) | none (auto switch missing) | yes |
| Battery | Claimed 20 h, 60 h in battery saver; DC Rainmaker measured about 20 h at default brightness and about 30 h at 20-30 % [G1] | none: no power modes yet; the C706's real draw under our firmware is unknown | unknown, probably medium | yes (backlight, GNSS and scan duty are ours to tune) |
| Setup on the device | Tutorials, guided setup, transfer of settings from an older Edge [G3, G7] | built: menus for everything on the device (`ui`) | small | yes |

### 2.12 Other notable

| Feature | Theirs | Ours | Gap | Feasible |
|---|---|---|---|---|
| Garmin Pay | NFC payment from the swipe-down menu; few UK banks [A18] | none | small for riding | no: no NFC on the C706 |
| Satellite messaging | inReach remote support [G10] | none | small | no (Garmin's proprietary link) |
| Openness | Closed firmware; Connect IQ is the extension route | GPL firmware the owner controls, with a simulator (`README`) | ours is ahead | yes |

## 3. Top 15 gaps for this owner

The owner rides road and gravel/MTB, uses BLE HR and power, AXS buttons for pages, a Quarq, an
iPhone and Strava, and today uses a Karoo with add-on apps. Ranked by what matters most. Before
any of these comes the bring-up on the real C706: none of the built work counts until it runs on
the device (`roadmap` M0, `devices` bring-up checklist).

| # | Gap | Why it matters | Effort |
|---|---|---|---|
| 1 | Route following: breadcrumb, off-course alert, distance to go | Basic for any ride off familiar roads; everything in navigation builds on it | M |
| 2 | Companion app with Strava upload | Otherwise every ride needs a cable; the owner uses Strava | L |
| 3 | Route import from Strava, Komoot and RideWithGPS through the app | How the owner plans rides now; the Garmin and Karoo both do it | M (after 2) |
| 4 | Turn-by-turn cues computed at import | Lets the owner ride a route without watching the line | M |
| 5 | ClimbPro-style climbs on a route | Among the most used Garmin features on hilly road and gravel rides | M |
| 6 | Radar bar and alerts | Decoder done; the bar and tones are the visible part and a safety feature | S |
| 7 | iPhone notifications (ANCS) | Calls and messages without taking the phone out; the banner already exists | M |
| 8 | Map delivery over Wi-Fi with labels | The map works only with hand-copied packs and has no names | M |
| 9 | Ride alerts and audio (HR, power, fuelling, turn beeps) | Needs the speaker pins found first; many features want sound | M |
| 10 | Add-on platform like Connect IQ or Karoo extensions | The owner relies on add-ons today; without it every extra must be built in | XL |
| 11 | Phone-assisted re-routing | Garmin and Karoo re-route on the device; ours needs the phone and data | L |
| 12 | Structured workouts with import from TrainingPeaks or intervals.icu | Indoor and outdoor intervals with targets on the screen | M |
| 13 | Activity profiles (road, gravel, MTB) with their own pages | The owner rides all three and wants different pages for each | S |
| 14 | Incident detection and live tracking through the app | Safety on solo gravel and MTB rides | L |
| 15 | Training load across rides (CTL/ATL from TSS) and a stamina-like estimate | Garmin's daily-use training metrics; we only have per-ride TSS | M |

Just outside the 15: light control (S-M), Strava Live Segments (blocked by partnership more than
effort), OTA updates (M), a phone page editor (M), weather (S-M), battery saver modes (M).

## 4. What they do that this hardware cannot

- **Garmin Pay:** the C706 has no NFC as far as we know.
- **Screen:** a 3.5" 480x800 panel at 1000 nits against our 320x480; fewer pixels per field and
  probably dimmer in full sun.
- **Storage headroom:** 64 GB against our 8 GB eMMC. That is enough for our compact packs, but
  not for Garmin-style preloaded continent maps with routing data on the device.
- **Full on-device routing:** possible only as short rejoin searches on an ESP32-S3 with 8 MB
  PSRAM (`companion` 4.3). Address search and route planning stay on the phone.
- **Garmin's own services:** Trendline popularity data, the hazard database, GroupRide, LiveTrack
  servers, Messenger, inReach, Firstbeat models, Garmin Share and RCT715 camera control. These
  are not hardware limits, but they would need our own servers or proprietary protocols.
- **ANT+ Controls remotes (Edge Remote):** may not work if the vendor nRF firmware cannot act
  as channel master; unknown until tested (`axs` "Not done").
- Bluetooth audio is not a difference: the Edge has no Bluetooth Classic audio either.

## 5. Sources

Garmin and SRAM (primary):

- [G2] Garmin Edge 1050 owner's manual, data screen pages (manual v9, Nov 2026; pages undated):
  https://www8.garmin.com/manuals/webhelp/GUID-08ACA9FC-DEE6-4C8D-8A95-F62181C512E9/EN-US/GUID-58CCEE56-34BF-44F4-ACCF-B81F6D716CA9.html
  and .../GUID-1BDAFDBC-FBD8-4466-A4D4-5EEEB600A438.html
- [A3] 1050 manual, data fields (categories, gears, power, stamina):
  .../GUID-53FC7978-187F-4E53-AA33-04853F86B05F.html and .../GUID-D55C4084-492C-4403-91C1-2EB6BE0F78F6.html
- [G8] 1050 manual, wireless sensors: .../GUID-09801A97-361B-4675-AD3A-6ACE25854DB3.html
- [A4] 1050 manual, calibrating a power meter: .../GUID-1F1DDABC-9130-4D19-8184-FA0C6981A251.html
- [A9] 1050 manual, radar screen: .../GUID-5C284661-F849-4B62-9567-629B6A33A846.html; camera
  controls: .../GUID-DDC1971D-F5F9-4CBB-BDD6-74902E9A4BF2.html; Varia lights manual:
  https://www8.garmin.com/manuals/webhelp/variabikelights/EN-US/GUID-4BCC3315-68A2-42E4-8D74-A37ABFB2BFB4.html
- [A12] 1050 manual, Connect IQ: .../GUID-5B6D4B3E-EB70-4869-9D65-3D382A21083A.html; Connect IQ
  compatible devices (API 6.0): https://developer.garmin.com/connect-iq/compatible-devices/
- [A14] 1050 manual, real-time stamina: .../GUID-7AF5563D-FD32-4DB6-94CE-9631E044E3CD.html;
  Power Guide: .../GUID-62E9EA93-7721-4ECB-91CE-5900580BB73C.html; daily suggested workouts:
  .../GUID-AFECC098-0B34-4913-9944-66E8DAF64039.html
- [A15] 1050 manual, incident detection: .../GUID-F109FB24-B55D-49D2-B388-D042E7FBA965.html;
  GroupRide: .../GUID-8CDED376-8692-4B78-ADE2-E4BE9BC64D38.html
- [A17] 1050 manual, bell: .../GUID-935F156A-3D3A-4476-A364-3A858FB889E0.html
- [A7] Garmin Edge Remote instructions:
  https://www8.garmin.com/manuals/webhelp/edgeremote/EN-US/Edge_Remote_Instructions_EN-US.pdf
- [G9] Garmin AU launch blog, 26 Jun 2024: https://www.garmin.com/en-AU/blog/?p=3023
- [G5] Garmin forum change logs: 13.13 (8 May 2025)
  https://forums.garmin.com/sports-fitness/cycling/f/edge-1050/411087/edge-1050-series-version-13-13---live ;
  28.20 (21 Aug 2025) .../419691/edge-1050-series-version-28-20---100 ; 12.17
  .../404203/edge-1050-series-version-12-17---20
- [G6] Garmin forum change logs: 29.22 (7 Nov 2025) .../425461/edge-1050-sw-29-22 ; 30.18 (12 Feb
  2026) .../430991/edge-1050-sw-30-18 ; 31.29 (22 May 2026) .../436650/edge-1050-sw-31-29 ;
  Garmin feature-update PDFs, Aug 2025 and Nov 2025:
  https://www8.garmin.com/wearables/PDF/WearablesSoftwareUpdate/2025/August2025.pdf ,
  https://www8.garmin.com/wearables/PDF/WearablesSoftwareUpdate/2025/November2025.pdf
- [A1] SRAM, pairing a bike computer with eTap AXS (undated, ©2026):
  https://www.sram.com/en/sram/road/campaigns/pairing-your-bike-computer-with-SRAM-etap-axs-components
- [A18] Garmin Pay bank list: https://www.garmin.com/en-PH/garminpay/banks/ ; the5krunner on UK
  bank support, 12 Jul 2024:
  https://the5krunner.com/2024/07/12/garmin-pay-support-high-street-bank-cashback-paypal-account/

Forums (user reports, unverified by Garmin):

- [A5] ANT+ functions missing for AXS Force:
  https://forums.garmin.com/sports-fitness/cycling/f/edge-1050/428528/not-seeing-ant-functions-in-the-sram-axs-force-shifting-sensor
- [A6] ANT+ Control Function 5 and up do not save:
  https://forums.garmin.com/sports-fitness/cycling/f/edge-1050/417988/bug-or-limitation-of-garmin-1050-ant-control-function-5-and-up ;
  combo-press bug: .../415327/bug-axs-functions-error-after-configuring-axs-blip-combo-press
- [A8] No TyreWiz field on the 1050:
  https://forums.garmin.com/sports-fitness/cycling/f/edge-1050/377546/no-tyrewiz-data-field-on-the-edge-1050-in-iq-connect
- [A12] Connect IQ field limits: https://forums.garmin.com/sports-fitness/cycling/f/edge-1050/403131/iq-datafields-not-loading-50-of-the-time

Reviews and news (secondary):

- [G1] DC Rainmaker, Edge 1050 in-depth review, 25 Jun 2024:
  https://dcrainmaker.com/2024/06/garmin-edge-1050-in-depth-review-brilliance-battery.html
- [G3] road.cc review, 8 Sep 2024: https://road.cc/content/review/garmin-edge-1050-310155
- [G7] BikeRadar review, 11 Sep 2024:
  https://www.bikeradar.com/reviews/technology/bike-computers/garmin-edge-1050-review
- [G4] Notebookcheck on beta 11.17, 4 Nov 2024:
  https://www.notebookcheck.net/Garmin-releases-extensive-Edge-1050-bike-computer-update-with-dozens-of-bug-fixes-and-new-features.913275.0.html
- [G12] BikeRadar on the November 2025 updates, 18 Nov 2025:
  https://www.bikeradar.com/news/garmin-software-updates-november-2025
- garminrumors on 32.20, Aug 2026:
  https://garminrumors.com/garmin-releases-edge-1050-850-and-550-stable-software-version-32-20/
- [A10] the5krunner, Edge 1050/1040 gain Edge 1060 features (beta 33.13), 23 Oct 2026:
  https://the5krunner.com/2026/10/23/quick-read-edge-1050-and-1040-gain-edge-1060-features/
- [G13] the5krunner, Edge 1060 features on older Edges, 30 Oct 2026 (updated 20 Dec 2026):
  https://the5krunner.com/2026/10/30/edge-1060-features-older-edges/
- [A16] [G10] garminnews on stable 33.22, 18 Nov 2026:
  https://www.garminnews.com/garmin-drops-fresh-stable-update-33-22-for-edge-1050-850-and-550-new-features-bug-fixes/ ;
  the5krunner spec page: https://the5krunner.com/specs/garmin/edge-1050/
- [G11] Velo on the December 2026 update (Google Maps pin-drop, Messenger), 1 Dec 2026:
  https://velo.outsideonline.com/road/road-gear/garmin-edge-update-google-maps-messenger/
- [A13] Magene L508 radar: ANT+ directory https://www.thisisant.com/directory/l508-radar-tail-light ;
  the5krunner review, 11 Jan 2023: https://the5krunner.com/2023/01/11/magene-l508-review-smart-radar-tail-light/

Not checked: GPLama and DesFit reviews; the full 1050 manual PDF (too large to fetch); Garmin's
product page (404 at the time). Unconfirmed for the 1050: maximum number of data screens,
Training Readiness (probably absent), TrainingPeaks and RideWithGPS sync, music control,
round-trip routing, the Connect IQ memory limits.
