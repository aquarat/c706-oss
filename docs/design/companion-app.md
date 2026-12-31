# Companion app: design study

Status: study, nothing built. Proposal records: `docs/decisions/261227-225652-01-companion-app-proposal.md`,
then `docs/decisions/261227-231744-01-on-phone-routing-and-testflight.md`. The owner's answers
are in `261227-231103-01-companion-owner-answers.md`.

**Update (follow-up, sections 8 and 9):** the owner wants no dedicated routing server. Valhalla
then runs inside the app (through valhalla-mobile), on routing tiles built by CI from the same
OSM snapshot as the device's map packs and served from a static file host. Where sections 1–7
say "self-hosted Valhalla server", read "Valhalla on the phone". Section 9 describes the
TestFlight and CI layout to copy from the owner's other iOS projects.

This study covers a phone companion app for the C706 firmware: how routes get from an iPhone
to the device, what the app is built with, how it talks to the device, how far navigation
should go (breadcrumb, turn cues, re-routing), a route file format, a protocol sketch, and
which other features are worth building. It builds on decisions 261227-224543-04 (map region
packs over Wi-Fi) and 261227-224543-05 (AMS/ANCS, no audio relay), and on what the rowing
computer's sync app learned (the author's earlier project: its sync-app notes 01, 02, 08 and
13, firmware decisions D32, D42–D47, D73, D83, D84).

Claims are tagged where it matters: **verified** (read in a primary source, linked),
**reported** (forum posts or third-party tools), **estimate** (our arithmetic), **to test**
(needs a spike on a real iPhone or a real C706).

## Summary

- **Route import:** the phone never gets route geometry from Google Maps or Apple Maps. Both
  share a URL that names stops and a travel mode. The app parses the stops and routes them
  again with an OpenStreetMap-based bicycle router it controls (recommended: a self-hosted
  Valhalla, which also map-matches cue-less GPX files and returns manoeuvres). GPX, FIT, TCX
  and KML files arrive through the share sheet or Files. Ride with GPS's API gives the best
  input (track, elevation and cue points). Google's Routes API and Apple's MKDirections are
  ruled out by their terms, not their cost.
- **App:** native SwiftUI with CoreBluetooth, a share extension, document types for route
  files, `bluetooth-central` background mode with state restoration, iOS 18 minimum. A PWA
  cannot work on iOS (no Web Bluetooth in Safari, no share target, no background), and the
  rowing project's Bluefy route was the source of its worst BLE hangs.
- **Transport:** BLE GATT for control, settings, routes, A-GNSS data and rides (plan for 20–40
  kB/s with MicroPython; a route takes seconds, a long ride 10–30 s). Wi-Fi, fetched by the
  device itself, for map packs and firmware. The phone's link is the same bonded link that AMS
  and ANCS use. One protocol (rowing-style CBOR control plus framed bulk) runs over BLE and
  over TCP; the TCP side serves the desktop simulator and the iOS Simulator, which has no
  Bluetooth.
- **Navigation:** the key insight holds. Turn cues can be computed on the phone or server at
  import time and shipped with the route, so the device needs no routing graph for
  turn-by-turn on a planned route. Recommended order: breadcrumb with off-course alerts, then
  cues from the router's manoeuvres, then **phone-assisted re-routing** (the device asks the
  phone for a detour over BLE). On-device routing is feasible only for short rejoin searches,
  in C, at a cost of two to three months; it is not recommended now.

## 1. Route import on iOS

### 1.1 What Google Maps shares

Google Maps' share sheet on iOS hands over a **URL** (a `maps.app.goo.gl/...` short link, with
some text around it), not a file and not geometry. The short link redirects to a long
`https://www.google.com/maps/dir/...` URL. **To test:** dump real shares in Stage 0, because
nothing official documents the redirect target or the share payload.

What the long URL is known to contain (**reported**, from parsers of the undocumented
format such as
[google-maps-data-parameter-parser](https://packagist.org/packages/richarddobron/google-maps-data-parameter-parser)
and [@oklinov/google-maps-data-ast](https://npmjs.org/package/@oklinov/google-maps-data-ast)):

- path segments after `/dir/`: the ordered stops, as place names or `lat,lng`;
- `@lat,lng,zoom`: the viewport;
- `data=!4m...`: a protobuf-like string with, per stop, a place feature id and coordinates
  (`!1d<lng>!2d<lat>`), the travel mode (`!3e1` is commonly reported as bicycling, `!3e0`
  driving, `!3e2` walking, `!3e3` transit) and any dragged via points from the desktop site.

There is **no route polyline** in the URL. The route Google showed cannot be recovered. It
can only be approximated by routing the same stops again. The documented URL form,
`https://www.google.com/maps/dir/?api=1&origin=..&destination=..&waypoints=a|b&travelmode=bicycling`
([Maps URLs](https://developers.google.com/maps/documentation/urls/get-started)), may also
arrive and is easy to parse.

Practical risks: Google can change the `data=` encoding without notice; in the EU and UK a
cookieless redirect may land on a consent page (**to test**); stops without coordinates need
geocoding. Commercial apps that do exactly this exist (for example
[Map2Route](https://apps.apple.com/app/map2route/id6738019894), "takes as input a Google Maps
direction link and outputs a GPX file which follows those directions"), which suggests the
approach is workable.

### 1.2 What Apple Maps shares

Apple Maps shares a `maps.apple.com` URL, plus plain text, and for places a
`com.apple.mapkit.map-item` item on some iOS versions (**reported**,
[forum](https://developer.apple.com/forums/thread/805396),
[iOS 26 thread](https://developer.apple.com/forums/thread/801805)). Directions URLs come in
two forms (**verified**):

- legacy `?saddr=..&daddr=..&dirflg=..` (no waypoints);
- unified Maps URLs from iOS 18.4: `https://maps.apple.com/directions?source=..&destination=..&waypoint=..&mode=cycling`,
  with `waypoint` repeated per stop and `mode` one of `driving`, `walking`, `transit`,
  `cycling` ([Adopting unified Maps URLs](https://developer.apple.com/documentation/mapkit/unified-map-urls)).

Again no geometry. iOS 18 custom routes (hiking/walking) cannot be exported as GPX
(**reported**). The share extension should accept `public.url` and `public.plain-text` (and
pull the URL out of the text), not only `public.vcard`.

### 1.3 Turning stops into a track: routing services

| Option | Bicycle | Waypoints | Cost | Can the result go to the C706? |
|---|---|---|---|---|
| Google Routes API (Compute Routes) | yes | yes | Essentials: 10,000 free/month, then $5 per 1,000 ([pricing](https://developers.google.com/maps/billing-and-pricing/pricing)) | **No.** Maps Service Terms §20.2: "must not use Google Maps Content from the Routes API in conjunction with a non-Google map"; §20.3: lat/lng may be cached for at most 30 days ([terms](https://cloud.google.com/maps-platform/terms/maps-service-terms)). A route drawn over our own basemap and kept on the device breaks both. |
| Apple MapKit `MKDirections` | `.cycling` exists since iOS 14 ([doc](https://developer.apple.com/documentation/mapkit/mkdirectionstransporttype)); coverage is limited to regions with Apple cycling directions, and an iOS 26 report says it returned an automobile route ([forum](https://developer.apple.com/forums/thread/836096)) | no (chain legs) | free, rate-limited per device | **No (as we read it).** The developer agreement's Apple Maps attachment limits Map Data to display "only on an Apple map" (quoted in [this forum thread](https://developer.apple.com/forums/thread/845191); confirm against the current agreement). `MKRoute.Step` does carry instructions and per-step polylines ([doc](https://developer.apple.com/documentation/mapkit/mkroute/step)), so it would otherwise fit. |
| Valhalla (open source, OSM) | `bicycle` costing: `bicycle_type` road/hybrid/cross/mountain, `use_roads`, `use_hills`, `avoid_bad_surfaces` | yes | free, self-hosted | **Yes** (ODbL data, attribution). Returns manoeuvres with `instruction`, `street_names`, `begin_shape_index`, polyline6 shape ([route API](https://valhalla.github.io/valhalla/api/route/api-reference/)). `trace_route` map-matches a GPS track and returns "the same outputs as a route action", manoeuvres included ([map matching](https://valhalla.github.io/valhalla/api/map-matching/)). |
| BRouter (open source, OSM, MIT) | the best-regarded bike profiles, elevation-aware | yes | free; public server at brouter.de or self-hosted (Java, small) | **Yes.** Turn instructions ("voice hints") are written into GPX in several dialects via `turnInstructionMode` ([voice hints](https://zod.github.io/brouter/features/voicehints.html)); no street names. |
| openrouteservice (hosted, OSM) | cycling-regular/road/mountain/electric | yes | free key, about 2,000 directions/day ([plans](https://openrouteservice.org/plans/)) | Yes. A no-server fallback. |
| GraphHopper (hosted) | bike profiles | yes (5 locations on the free plan) | free plan 500 credits/day, non-commercial ([pricing](https://www.graphhopper.com/pricing/)) | Yes for the open-source engine; check the hosted terms. |
| OSRM | car-focused public demo; bike needs self-hosting with a custom profile | yes | self-hosted | Yes, but weakest bike support of the group. |

**Recommendation:** one self-hosted **Valhalla** container with bicycle costing, built from the
OSM extracts for the regions the owner rides, plus elevation tiles. It covers both jobs in one
engine: routing stops from a Google or Apple link, and map-matching a cue-less GPX (Strava,
Komoot) to get manoeuvres. Use the public BRouter server or openrouteservice while
prototyping, and keep the router behind one small interface in the app so BRouter can be
swapped in if its profiles route better. Estimate: a country-sized Valhalla build needs a few
GB of disk and a few GB of RAM to build; serving is light. Where it runs is an owner question.

Geocoding stops that arrive as names only: use the coordinates in the Google `data=` block
when present; otherwise geocode with Valhalla's companion services, Nominatim, or Apple's
geocoder (check Apple's terms for the last; only a point leaves it, not a route).

Tell the rider in the preview that the route was "re-planned with OpenStreetMap from the
stops in the link" and may differ from what Google or Apple showed. A shaping problem has a
simple fix: add a stop in Google Maps and share again.

### 1.4 Files and service APIs

- **Files through the share sheet or Files:** declare document types for GPX
  (`com.topografix.gpx`), TCX, FIT and KML, with "open in place" support, so "Share → C706" and
  "Open in" work for files from any app without the share extension.
- **Ride with GPS** has the richest data. `GET /api/v1/routes/{id}.json` returns
  `track_points` (`x` lon, `y` lat, `d` distance, `e` elevation) and `course_points` (`t` cue
  type, `n` cue text, `i` track index); `.fit`/`.tcx` exports carry the cues as course points
  ([API](https://ridewithgps.com/api/v1/doc/endpoints/routes.md)). OAuth. Import RWGPS cues as
  they are.
- **Strava:** route GPX/TCX export has existed in the API since 2018
  ([changelog](https://developers.strava.com/docs/changelog/)); GPX has no cues, so map-match
  it. Creating an API app needs a Strava subscription; new apps start in single-player mode
  (only the developer's account), default 200 requests per 15 min and 2,000 per day
  ([getting started](https://developers.strava.com/docs/getting-started/)). Enough for one
  rider.
- **Komoot:** no public API. GPX export (geometry only, region must be unlocked) from the app
  or website ([support](https://support.komoot.com/hc/articles/10115477099674)) and then Share
  or Files to our app. The tools that use Komoot's internal API are unofficial and break
  ([example](https://github.com/matthias-hi/komoot-export)); do not build on them.
- **Garmin Connect / others:** FIT course or GPX through Files.

### 1.5 Recommended pipeline

```
 input                      normalise                     enrich                  compile & send
 ───────────────────────    ──────────────────────────    ────────────────────    ──────────────────
 Google link ─┐             resolve short link             route stops with        simplify (2–3 m)
 Apple link  ─┼─ stops ──── parse stops + mode ─────────── Valhalla bicycle ─┐    elevation, climbs
              │             geocode names                                    │    merge cues
 GPX/KML (no cues) ─ track ─────────────────────────────── trace_route ──────┤──► .c7r file
 RWGPS API / FIT / TCX ─ track + cues ──────────────────── keep cues ────────┤    preview on map
 GPX with no network ─────────────────────────────────── geometry-only cues ┘    queue → BLE send
```

1. The share extension (or document open) receives a URL or file and writes a job into the
   App Group container.
2. Normalise to "stops + mode" or "track (+ cues)".
3. Enrich: route stops, or map-match a cue-less track; keep cues that came with the input.
   With no network, fall back to geometry-only cues flagged as approximate (sharp bends only).
4. Compile to `.c7r` (section 5): simplify, attach elevation, compute cumulative distance and
   climbs, merge cues and names.
5. Preview (distance, ascent, profile, cue list) on a map. MapKit is fine here: it draws our
   OSM-derived line on an Apple map, which is what Apple's terms allow.
6. Send over BLE now if the device is connected; otherwise leave it in the outbox and send on
   the next connection (the app is relaunched in the background by CoreBluetooth state
   restoration, section 2).

## 2. App technology

| | Native SwiftUI + CoreBluetooth | PWA (Web Bluetooth) | Capacitor/Flutter/React Native |
|---|---|---|---|
| BLE on iOS | full CoreBluetooth | **none in Safari**; only third-party browsers such as Bluefy | native plugin |
| Share target | share extension | **not supported** on iOS ([WebKit bug 194593](https://bugs.webkit.org/show_bug.cgi?id=194593), open since 2019) | needs a native Swift extension anyway |
| Background BLE | `bluetooth-central` + state restoration | none | via native code |
| Link-layer pairing control | iOS pairs when an encrypted characteristic is read | none (rowing had to add app-layer auth) | native |
| Second platform | no | yes | yes |

The rowing computer's experience with the PWA path on iOS (Bluefy):

- D83: the OS reported "connected" while the app hung because a GATT discovery or CCCD write
  never completed, and Web Bluetooth gave no timeouts. The fix was per-step deadlines, a
  visible connect trace and one subscription retry.
- D84: the control point declared notify and indicate. iOS subscribed to indications and then
  dropped every notified response. The fix was to declare only notify. This applies to a
  native app too.
- A Bluefy `navigator.bluetooth` without `getAvailability` broke the BLE plugin (commit
  329f3fc7).
- D73: Web Bluetooth cannot read the MTU. iOS negotiated 185, not 247. The fix was for the
  device to report `maxFrame`.
- The rowing team's own Capacitor plan (`sync-app/docs/12`) found that the web account
  surface (same-origin cookies) had to change before a shell could sign in at all.

What worked there and is worth copying: one protocol document with shared test vectors in
both repositories, a pure protocol engine on the device that runs under CPython, a simulator
transport so the app could be built without hardware, CBOR control messages, paged lists,
resumable bulk transfers with CRC32 and deflate-raw, and `maxFrame` reported by the device.

**Recommendation: native SwiftUI + CoreBluetooth, iOS 18 minimum.** The owner rides with an
iPhone, and CI on a macOS runner with Xcode builds and signs the app, so the cross-platform
argument does not apply. Structure:

- **App target** (SwiftUI): device screen, routes, rides, pages editor, settings.
- **Share extension target**: accepts `public.url`, `public.plain-text`, GPX/TCX/FIT/KML
  (`NSExtensionActivationRule` for web URLs and files). It parses the input, shows the
  preview, and writes the job to the App Group. Do the routing call in the extension when it
  is quick; keep heavy work and the BLE send in the main app. Extensions are short-lived and
  memory-limited, and cannot launch their containing app. Whether CoreBluetooth works well
  from a share extension is **to test**; the outbox design does not depend on it.
  *As built (2026-12-29, decision 261229-082555-53):* the extension takes GPX / FIT files and
  links only, writes one entry per item into the App Group's `RouteInbox` (no parsing, preview
  or routing in the extension), and the app sends the files over BLE on its next connection;
  a Strava route link is kept with "use Export GPX" advice. Since 261229-205643-103 the app
  loads a kept or pasted Strava route link through strava.com's own GPX export in a web view
  (no API key); the extension still only keeps the link.
- **Swift packages:** `C706Protocol` (CBOR codec, framing, ops; tested against the same JSON
  vectors as the firmware), `C706Route` (parsers, simplification, cue merge, `.c7r` encoder),
  `C706Transport` (BLE and TCP behind one protocol), `Integrations` (Strava, RWGPS, router).
- **Background:** `bluetooth-central` background mode and
  `CBCentralManagerOptionRestoreIdentifierKey`. A pending `connect()` does not time out on
  iOS, so the app can wait for the device to appear. iOS relaunches the app for BLE events
  after the system terminated it, but not after a force-quit
  ([Core Bluetooth background processing](https://developer.apple.com/library/archive/documentation/NetworkingInternet/Conceptual/CoreBluetooth_concepts/CoreBluetoothBackgroundProcessingForIOSApps/PerformingTasksWhileYourAppIsInTheBackground.html)).
  This lets rides download after a ride and queued routes go out without opening the app.
- **Discovery and pairing:** AccessorySetupKit (iOS 18) gives a system picker and limits the
  app to its own accessory ([AccessorySetupKit](https://developer.apple.com/documentation/accessorysetupkit));
  plain CoreBluetooth scanning is the fallback.
- **Development:** the iOS Simulator has no Bluetooth, so the TCP transport to the desktop
  simulator (`sim/`) is the development and UI-test path, as the rowing app's WebSocket
  transport was. CI on a macOS runner with Xcode: build, unit tests, simulator tests against a
  headless firmware simulator, and optionally upload to TestFlight (the App Store Connect key
  is a CI secret; keep it out of logs).

## 3. Transport to the device

### 3.1 BLE: realistic throughput

- **Measured on the rowing computer** (ESP32-S3, MicroPython `aioble`, notifications,
  macOS central): **24.9 KB/s**, limited by the central's connection interval rather than
  pacing (`sync-app/docs/02`, finding 7). The same work found the NimBLE mbuf pool runs dry
  (ENOMEM) after about 12 queued notifications and needs a resend loop.
- **iPhone:** connection parameters are chosen by iOS; only the accessory can request them
  (Apple DTS, [forum](https://developer.apple.com/forums/thread/774300)). Apple's
  [Accessory Design Guidelines](https://developer.apple.com/accessories/Accessory-Design-Guidelines.pdf)
  accept a 15 ms minimum interval when the peripheral asks (from memory of the guidelines; check
  the current edition). Tuned native
  firmware reportedly gets 400–1,200 kbit/s (50–150 kB/s) with 2M PHY and data length
  extension, varying by iPhone model and iOS version
  ([forum](https://developer.apple.com/forums/thread/770717)).
- **MicroPython gaps:** there is no peripheral-side connection-parameter-update call in the
  Python API (only `_IRQ_CONNECTION_UPDATE` and central-side `gap_connect` intervals), and **L2CAP
  connection-oriented channels are "not ESP32"** in MicroPython's docs
  ([bluetooth docs](https://docs.micropython.org/en/latest/library/bluetooth.html)). Apple
  recommends L2CAP (`CBL2CAPChannel`) for bulk transfers, and NimBLE supports it, so enabling
  it would mean MicroPython port work.

**Plan for 20–40 kB/s** over GATT notify and write-without-response (estimate). Worth one
small C addition early: a binding for NimBLE's `ble_gap_update_params` so the device can
request 15 ms. L2CAP is not worth it for v1. The largest regular BLE payload is a ride of
under 1 MB, which takes under a minute even at the low end.

| Payload | Typical size (estimate) | BLE at 25 kB/s | Transport |
|---|---|---|---|
| Time, settings, page config, commands | < 4 KB | < 1 s | BLE |
| Route, 200 km, ~13k points × 16 B + cues | ~200 KB raw, ~100 KB deflated | 4–8 s | BLE |
| A-GNSS EPO archive (Airoha, per c606-oss) | 168 KB | ~7 s | BLE from the phone, or Wi-Fi by the device |
| Ride FIT, 3 h at 1 Hz (~35 B/record) | ~400 KB, ~150–200 KB deflated | 6–16 s | BLE |
| Firmware image | 2–4 MB | 1.5–3 min | Wi-Fi by the device; BLE as fallback |
| Map region pack | 50–500 MB | hours | Wi-Fi by the device only (decided) |

### 3.2 Wi-Fi

- **Device on home Wi-Fi, fetching for itself** (already decided for maps): best for map packs
  and firmware. The app's job is to provision credentials over the encrypted BLE link and to
  choose what to fetch.
- **Phone and device on the same network:** the phone could pull large files over TCP from
  the device (Bonjour `_c706._tcp`). iOS asks for local-network permission the first time the
  app connects. Useful later for a backlog of rides; not needed for v1.
- **Device as a soft AP**, joined with `NEHotspotConfiguration`: works but is fiddly. iOS may
  leave a network that has no internet, `joinOnce` behaves differently than expected, and
  there are reports of "system denied configuration" errors
  ([TN3111](https://developer.apple.com/documentation/technotes/tn3111-ios-wifi-api-overview),
  [forum](https://developer.apple.com/forums/thread/848895)). Keep it as a possible "trip mode"
  for loading a map pack from the phone away from home. Not v1.
- **Wi-Fi Aware:** ESP-IDF supports NAN on the ESP32 family
  ([esp_nan](https://docs.espressif.com/projects/esp-idf/en/latest/esp32s3/api-reference/network/esp_nan.html)).
  Whether iOS's Wi-Fi Aware works with a plain ESP32 accessory is unknown. Watch it; do not plan
  on it.
- **Coexistence:** the ESP32-S3 time-shares one 2.4 GHz radio between Wi-Fi and BLE
  ([coexistence](https://docs.espressif.com/projects/esp-idf/en/stable/esp32s3/api-guides/coexist.html)).
  Running both at once slows both and costs internal RAM (c606-oss had to move mbedTLS
  allocations to PSRAM). Do not run a big BLE transfer during a map download. Keep the BLE link
  up so AMS/ANCS keep working.

### 3.3 One link with AMS and ANCS

AMS and ANCS run on the same LE link and bond as the companion service. The device is the
peripheral and a GATT client of the phone's ANCS/AMS. The app is a GATT client of the
device's service over the same physical link, because iOS multiplexes apps and system services
on one connection. Consequences:

- **One bond, made once.** Mark the companion characteristics as encrypted (MicroPython
  `_FLAG_*_ENCRYPTED`), so the first read makes iOS pair. Use LE Secure Connections with
  **numeric comparison**: the C706 has a screen and buttons, so it shows the six digits and the
  rider confirms on both sides. (Built as **passkey entry** instead: the C706 shows the digits
  and the rider types them on the iPhone; decision 261228-133017-31.) That gives MITM protection and removes the rowing app's
  application-layer token over BLE. Persist keys through `_IRQ_GET_SECRET`/`_IRQ_SET_SECRET`
  on the eMMC.
- **Reuse the link.** The app calls `retrieveConnectedPeripherals(withServices:)` before
  scanning. iOS normally reconnects a bonded accessory that uses ANCS (**to test**).
- **Forget means both sides.** A stale bond on either side makes every encrypted reconnect time
  out (rowing D35, finding 5). The device's "Forget phone" clears keys, and the app tells the
  rider to forget the device in iOS Settings too.
- **GATT caching.** iOS caches the GATT table of bonded devices. When firmware changes the
  table, the device must send the Service Changed indication, or iOS keeps stale handles. Keep
  the companion service table stable and versioned.
- **Declare only what is used** (D84), size every writable characteristic's buffer explicitly
  (rowing finding 6: MicroPython's 20-byte default truncated writes silently), bound the MTU
  exchange, and report `maxFrame` (D73).
- ANCS needs the rider to allow "Share System Notifications" for the device in iOS Bluetooth
  settings ([ANCS spec](https://developer.apple.com/library/archive/documentation/CoreBluetooth/Reference/AppleNotificationCenterServiceSpecification/Introduction/Introduction.html)).

## 4. Breadcrumb, turn-by-turn, re-routing

### 4.1 Levels

1. **Breadcrumb.** The route line drawn over the region-pack basemap (or over a plain
   background when no pack covers the area), with own position and heading, distance done and
   to go, an elevation profile with "you are here", an off-course alert (more than about 40 m
   from the line for more than about 10 s, scaled by GNSS accuracy) and a rejoin arrow to the
   nearest point ahead. Progress is tracked as an index along the route, searched in a window
   ahead of the last index so out-and-back and figure-of-eight routes do not jump. Needs no
   routing data at all.
2. **Turn-by-turn on the planned route.** Cue points computed at import (Valhalla manoeuvres,
   BRouter voice hints, RWGPS course points, FIT/TCX course points) shipped in the route file.
   On the device: next-turn banner with arrow, street name and a countdown, alerts at distances
   scaled by speed (e.g. 250 m and 50 m), a beep through the ES8311 once it works, a cue list
   page, climb list. When off course, cues pause and resume on rejoin.
3. **Phone-assisted re-routing.** When the rider stays off course, the device sends an event
   (position, heading, route id, last index) over BLE. The app, woken in the background by
   the notification, asks the router for a path to a rejoin point 1–2 km ahead on the route (or
   to the finish), compiles a short detour `.c7r` with cues, and sends it back (10–30 KB, 1–2 s).
   iOS gives a backgrounded app about 10 s per BLE event (extendable briefly), enough for one
   HTTPS request. Needs mobile data.
4. **On-device re-routing.** Needs a routable graph and a router on the device.
5. **On-device routing to any destination.** Adds address search (geocoding data and text
   entry on a five-key device with touch).

### 4.2 The key insight: cues at import time

It holds. Every source the app handles either brings cues (RWGPS, FIT/TCX courses) or can have
them generated by the router that produced or map-matched the geometry (Valhalla `route` and
`trace_route`, BRouter voice hints). The device only needs "at track index *i*, do *x*, called
*name*". Garmin and Wahoo work the same way for courses with course points. The roadmap's idea
of cues from geometry alone is a weak fallback. Geometry cannot tell a bend in the road from a
turn at a junction, or show "straight on" where the main road turns away. Keep it only for
offline imports, marked approximate.

What the device still has to do well: robust progress tracking along the route, cue timing at
speed, and recovering when the rider rejoins the route at a different point.

### 4.3 On-device routing: size and feasibility

(2026-12-30: measured since, with our own pack format and search, in [routing.md](routing.md):
the UK is 416 MB, a city trip needs 0.1-0.9 MB, 50-85 bytes per node searched. The
estimates below are the study's.)

**Data size** (verified file sizes on [brouter.de/segments4](http://brouter.de/brouter/segments4/),
dated 2026-12-27; BRouter's 5°×5° `.rd5` segment files are made of 1/32° micro-tiles):

- Great Britain and Ireland plus northern France and Benelux: W5_N50 140 MB, E0_N50 80 MB,
  W10_N50 44 MB, W5_N55 27 MB, W10_N55 6 MB, about **300 MB**.
- Dense central Europe: E5_N45 255 MB, E10_N45 200 MB, E5_N50 183 MB, E0_N45 129 MB,
  E10_N50 126 MB, about **890 MB** for five tiles.
- Southern Africa (sparser): E25_S30 31 MB, E30_S30 24 MB, E25_S35 16 MB, E15_S35 11 MB.

So a country's routable graph is a few hundred MB, which fits easily on the 8 GB eMMC.
Storage is not the obstacle.

**CPU and RAM (estimates):**

- A rejoin search within a few km explores 10,000–50,000 nodes. At about 24 B of search state
  per node, that is 0.25–1.2 MB of PSRAM plus a few micro-tiles read from eMMC. In C at 240 MHz
  this is roughly 1–5 s, mostly decoding. Feasible.
- A 100 km route explores hundreds of thousands to a few million nodes with A*, so 5–50 MB of
  state. That is beyond the 8 MB PSRAM budget (which also holds framebuffers, map tile caches
  and the MicroPython heap) unless the search is bidirectional with very compact state, and it
  would take tens of seconds to minutes. Marginal at best.
- It must be C. MicroPython bytecode would be 50–100× slower.
- Data path: either our own compact graph built by the pack builder (ODbL, our format, more
  build work), or a C port of BRouter's `.rd5` decoder (MIT licence, but the format is
  documented only by its Java code).

### 4.4 Effort and difficulty

Effort is in focused working days for an agent-assisted developer, not counting waiting for
bench time. These are estimates.

| Step | Device | Phone/server | Difficulty | Main risks |
|---|---|---|---|---|
| 0. Spikes: native iPhone ↔ C706 bond + ANCS + custom service on one link; throughput; dump real Google/Apple shares | 2–3 d | 2–3 d | low | iOS bonding quirks, which the spike exists to find |
| 1. Breadcrumb + import pipeline + BLE route upload | 7–10 d (route reader, map overlay, progress, off-course, profile) | 12–18 d (app shell, transport, share extension, parsers, Valhalla, compiler, preview) | low–moderate | parsing Google's undocumented URLs; progress on overlapping routes |
| 2. Turn cues from import | 4–6 d (banner, countdown, cue list, audio hook) | 3–5 d (cue normalisation, map-matching path) | moderate | cue timing at speed; cue quality from map-matching |
| 3. Phone-assisted re-routing | 3–5 d | 5–8 d (background wake, detour compile) | moderate–high | iOS background limits, no mobile data |
| 4. On-device rejoin routing | 40–60 d (graph format and builder, C router, memory tuning, tests) | — | high | PSRAM budget, eMMC latency, profile quality |
| 5. On-device routing to any destination | +30–60 d on top of 4 (long-route memory, geocoding, input UI) | — | very high | it may not fit at all |

**Verdict.** Breadcrumb is easy and should come first. Turn-by-turn on a planned route is not
much harder than breadcrumb once cues ride along in the route file, and that is the part the
owner thought might be hard: it is not. Re-routing is as hard as the owner thinks if it has to
happen on the device. Phone-assisted re-routing gives most of the benefit for a few weeks of
work, because the phone is in the rider's pocket anyway. Revisit on-device rejoin routing only
if phone-assisted re-routing fails in practice (poor mobile coverage on usual rides).

**Staged plan:** 0 spikes → 1 breadcrumb + import → 2 cues → (rides, settings, A-GNSS from
section 6) → 3 phone-assisted re-route → 4 only if needed.

## 5. Route file format and protocol sketch

### 5.1 Route file `.c7r` (little-endian, sectioned)

Designed for the device: fixed-size point records for binary search by distance and random
access, with no XML parsing on the device. Compression happens on the wire (deflate-raw, as
rowing D42), not in the file. The device also needs a slow GPX → `.c7r` importer in
`src/c706/nav/` for routes copied over USB (roadmap M2). The same Python code serves as the
reference encoder for tests, and the Swift encoder must match its fixtures.

```
0   4   magic "C7R1"
4   2   format version (1)
6   2   section count S
8   4   file length
12  4   CRC32 (zlib) of bytes 16..end
16  S × 12  section table: u32 fourcc, u32 offset, u32 length

"META"  UTF-8 JSON: {name, source ("google"|"apple"|"rwgps"|"gpx"...), profile, created (unix),
        distance_m, ascent_m, descent_m, bbox [minlat, minlon, maxlat, maxlon] (1e-7 deg),
        cues_quality ("router"|"source"|"geometry"|"none")}
"PNTS"  N × 16: i32 lat (1e-7 deg), i32 lon (1e-7 deg), u32 distance from start (dm),
        u16 elevation ((m + 500) × 5, i.e. 0.2 m steps, 0xFFFF = none),
        u8 surface class (0 unknown, 1 paved, 2 compacted, 3 unpaved, 4 path), u8 flags
"CUES"  M × 12: u32 point index, u32 distance (dm), u8 type, u8 modifier
        (roundabout exit number, or 0), u16 string offset in STRS (0xFFFF = none)
"STRS"  NUL-terminated UTF-8 strings (street names, cue text)
"CLMB"  K × 16 (optional): u32 start index, u32 end index, u16 gain (dm),
        i16 average grade (0.1 %), i16 max grade (0.1 %), u8 category, u8 reserved
"WPTS"  W × 48 (optional, added 2026-12-29, decision 261229-172445-73): i32 lat, i32 lon,
        u32 distance along the route (dm, 0xFFFFFFFF unknown), u8 type (FIT course_point),
        u8 name length, u16 0, 32 bytes UTF-8 name; the route's waypoints (routes.md)
```

- Cue `type` uses FIT's `course_point` values (generic 0, summit 1, valley 2, water 3, food 4,
  danger 5, left 6, right 7, straight 8, first aid 9, slight/sharp left/right 19–22,
  u-turn 23, ...), so FIT and TCX courses map one to one
  ([FIT course file](https://developer.garmin.com/fit/file-types/course/)). Our own types start
  at 128: depart, arrive, roundabout (exit in `modifier`), keep left, keep right, rejoin.
- Size (estimate): 200 km simplified to 2–3 m tolerance gives about 13,000 points, about 210 KB,
  roughly half that deflated. Unknown sections are skipped, so new ones (POIs, segments) do not
  break old firmware.
- On load the device keeps PNTS memory-mapped or read in chunks, projects visible points to
  the basemap's coordinate system per frame (align with `docs/design/maps.md` when it lands),
  and builds a coarse grid index in RAM for the off-course search.
- Device-side index: `<root>/c706/routes/index.json` (id, name, distance, ascent, created,
  sha256), written atomically like `pages.json`.
- **Implemented (2026-12-28, 261228-134301-32-c7r-details-fixed.md):** the reference encoder
  is `src/c706/route/c7r.py` (the importer is `src/c706/route/`, not `nav/`). Settled details:
  META is canonical JSON (sorted keys, no spaces, non-ASCII as `\uXXXX`, integers only) with
  three more keys, `elevation` ("source" | "dem" | "none"), `points_in`, `tool`; PNTS
  elevations are the smoothed profile and distances run along the original line; CLMB
  category 0 none, 1 Cat 4, 2 Cat 3, 3 Cat 2, 4 Cat 1, 5 HC; CUES and STRS are not written
  while there are no turn cues (owner, 261228-134256-32). `tests/data/route/tiny.c7r` pins the
  bytes. Details: [routes.md](routes.md).

### 5.2 Protocol: one engine, two transports

Reuse the rowing protocol's shape, which is proven on an ESP32-S3 with MicroPython:

- **GATT:** one custom 128-bit service with `ctrl` (write-without-response + **notify only**),
  `bulk` (write-without-response + notify) and `status` (read + notify), all requiring
  encryption; plus Device Information (0x180A) and Battery (0x180F).
- **Control:** CBOR maps `{id, op, ...}` → `{id, ok, ...}` or `{id, ok: false, err}`. A response
  never exceeds one frame: lists are paged with `next`, and anything bigger goes to bulk.
- **Bulk:** `seq:u16 | flags:u8 | payload`, credits/acks every N chunks, resume by offset,
  CRC32 over the whole object, optional `codec: "deflate-raw"`. Phone → device writes use
  `canSendWriteWithoutResponse` flow control on iOS.
- **TCP** (simulator, iOS Simulator, later LAN fast path): the same frames as
  `u8 channel (1 ctrl, 2 bulk) | u16 length | frame`. Over TCP the link layer gives no
  security, so the device mints a 32-byte key over the bonded BLE link and TCP sessions use
  HMAC challenge-response. The simulator uses a fixed development key.

Ops (v0 unless marked):

| op | args | result / notes |
|---|---|---|
| `info` | — | fw, protocol version, board, serial, battery, storage free, `maxFrame`, features, recording state |
| `time.set` | `{unix_ms, tz_offset_s, tz}` | sent by the app on every connection |
| `route.list` | `{offset?}` | page of `{id, name, dist, ascent, created}` + `next?` |
| `route.put` | `{name, size, crc32, codec?, replace?}` | `{xfer, offset}`; bulk follows; resumable |
| `route.done` | `{xfer}` | validates CRC and sections → `{id}` |
| `route.start` / `route.del` | `{id}` | make active / delete |

*As built (2026-12-29, `link-protocol.md` 3.9):* `route.put {name, size, sha256, fmt?}` sends the
GPX / FIT **source** and the device converts it (decision 261229-082555-50); `route.commit`
replaces `route.done` and the conversion is polled with `route.job`; uploads use device acks
(7.1). `route.start` is not built (the device's Routes menu and "Navigate now" load a route).
| `ride.list` | `{offset?}` | page of `{id, start, duration, dist, size, synced}` |
| `ride.get` | `{id, offset, codec?}` | bulk FIT; refuses only the live ride |
| `ride.ack` / `ride.del` | `{id}` | mark synced to phone / delete |
| `cfg.get` | `{doc: "pages"\|"profile"\|"settings"\|"sensors"}` | bulk JSON with `rev` |
| `cfg.put` | `{doc, base_rev, size, crc32}` + bulk | rejects on `rev` conflict; validated by the same code as the device UI |
| `gnss.ref` | `{unix_ms, lat, lon, acc_m}` | approximate time and position for the GNSS (Airoha `$PAIR` commands, to confirm) |
| `gnss.epo` | `{size, crc32}` + bulk | the c606-oss validator checks the archive, then `$PAIR471` injection |
| `wifi.add` / `wifi.list` / `wifi.del` | `{ssid, psk}` | encrypted link only; never logged |
| `maps.status` / `maps.want` | `{ids}` | device downloads chosen packs itself on Wi-Fi |
| `logs.get` | `{offset, codec?}` | debug log ring |
| `evt` (device → app, on `status`) | `{kind: "ride_saved"\|"reroute"\|"low_storage", ...}` | wakes a backgrounded app |
| `fw.status/begin/finish/apply/abort` (later) | as rowing `docs/13` | signed images into the other OTA slot (vendor table: two 15 MB slots) |
| `fw.fetch` (later) | `{url, sha256, version}` | preferred: device downloads over Wi-Fi |

## 6. Other companion features, ranked

Ranked by value to a rider against effort, after the route import that justifies the app.

1. **Ride download and upload** (Strava first; also intervals.icu or RWGPS; also "Share FIT").
   It removes the USB cable from every ride. Strava's API app needs a subscription and stays in
   single-player mode for one rider. Keep the client secret off the device; on the phone,
   either accept it in a personal build or use a small OAuth broker like the rowing project's.
   Uploading straight from the device over home Wi-Fi is possible later but would put OAuth
   tokens on the device. Medium effort.
2. **Time sync and A-GNSS on every connection.** Invisible, cheap, and a large cut in time to
   first fix. The phone fetches the EPO archive (c606-oss documents the vendor endpoint; it is
   unofficial, so proxy and cache it, as the rowing app did) and the device takes it over BLE.
   At home the device can fetch it over Wi-Fi itself. Low effort.
3. **Debug logs and status** (`logs.get`, `info`). The rowing project's lifeline during
   bring-up. Low effort; build early.
4. **Page editor.** Edit `pages.json` on the phone: pick a layout, then sources, units and
   styles per cell, with a schematic preview using the layout definitions. Much nicer than
   editing on five keys. Medium effort; it depends on the source registry being exported as
   JSON from `src/c706/telemetry/` so the app does not hard-code it.
5. **Map region picker and Wi-Fi provisioning.** Choose regions on a map from the pack
   catalogue, see installed packs and sizes, send `maps.want`, enter Wi-Fi credentials once.
   Low–medium effort (the catalogue format comes from `maps.md`).
6. **Rider profile and settings** (FTP, max HR, LTHR, weight, zones, units), with an optional
   import of zones from Strava or intervals.icu. Low effort.
7. **Firmware update.** The app checks the release manifest and tells the device to fetch over
   Wi-Fi, with BLE as fallback. Medium–high effort. It depends on the signed-image and rollback
   work, which is firmware-side.
8. **Sensor management** (list paired ANT+/BLE sensors, rename, wheel size, power meter
   calibrate). Pairing itself happens near the bike on the device, so the app adds less here.
   Low–medium effort.
9. **Phone-assisted re-routing** (section 4, step 3). High value once cues exist, but it
   depends on everything above.
10. **Later ideas:** live tracking (the phone shares position, the device adds power and HR),
    route search inside the app (a small route planner on the self-hosted router), a lock
    screen Live Activity with ride stats.

## 7. Open questions for the owner

- Where to run the routing server (Valhalla, self-hosted), and for which regions.
- Apple developer account, TestFlight or direct installs, minimum iOS (proposed 18).
- Strava API app (needs the owner's subscription) and whether an OAuth broker is wanted.
- Whether the A-GNSS feed is proxied by our own server or fetched straight from the vendor
  endpoint.

Answered by the owner (`261227-231103-01`): TestFlight distribution, structured like the other
iOS projects; a Strava API app exists and its credentials come later as CI secrets; the app
must send A-GNSS data; no dedicated routing server if feasible (section 8).

## 8. Routing without a server

The owner asked: "what does hosting [Valhalla] involve? … could we … include Valhalla's routing
logic in the phone app? This would likely need the phone app to have a map region downloader
function, which could double up as a source for the map translator for the computer's maps.
This means no dedicated remote server if feasible." They added: "I doubt this is feasible, but
we may be able to re-use valhalla's code or logic in our app directly."

**Short answer: it is feasible, and less work than running a server.** Valhalla already runs
offline on iOS through the valhalla-mobile Swift package. CI builds the routing tiles from the
same OSM extract as the device's map packs and puts both on a static file host. The phone
downloads routing tiles for the regions it needs; the device downloads its own packs over
Wi-Fi. Nobody runs a server process. A static file host is still needed.

### 8.1 What self-hosting Valhalla involves

1. **Build tiles** from an OSM `.osm.pbf` extract with `valhalla_build_config` and
   `valhalla_build_tiles`, optionally adding elevation (SRTM/Copernicus) so bicycle costing
   can use grades and routes get heights
   ([getting started](https://valhalla.github.io/valhalla/mjolnir/getting_started_guide)).
   Then `valhalla_build_extract` packs the tile directory into one tar that the runtime can
   memory-map.
2. **Serve them** with `valhalla_service` (HTTP, needs prime_server) behind TLS, on a machine
   reachable from the phone over mobile data.
3. **Update** by rebuilding from a fresh extract (Geofabrik updates daily), say monthly, and
   swapping the tile set atomically. Keep the server and tile build on the same Valhalla
   version: the tile format is tied to the code.

Sizes and costs. Extract sizes are **verified** on Geofabrik (2026-12-27):
[county](https://download.geofabrik.de/europe/united-kingdom/england.html) Surrey 42 MB,
Devon 57 MB, Greater London 125 MB;
[Great Britain](https://download.geofabrik.de/europe.html) 2.1 GB; Germany 4.6 GB;
Europe 33.4 GB. Valhalla's own guide gives the scaling figures
([CLAUDE.md in the repository](https://github.com/valhalla/valhalla/blob/master/CLAUDE.md)):
output "~PBF size + 10% (~95 GiB for planet)", "~7 hours on m8gd.8xlarge (32 vCPU, 128 GiB,
NVMe)", an intermediate `way_node.bin` of "~110 GiB" for the planet. Planet builds reportedly
peak at 40.6 GB RSS on a 64 GB machine
([discussion](https://github.com/valhalla/valhalla/discussions/3879)), and "service runtime
needs much less memory than the build"
([docker-valhalla](https://github.com/gis-ops/docker-valhalla/discussions/90)). Scaling by
extract size (**estimate**):

| Region | PBF | Tiles (≈ PBF + 10%) | Build RAM | Build time, 8 arm64 cores | Temporary disk |
|---|---|---|---|---|---|
| County | 40–130 MB | 50–140 MB | < 2 GB | 1–3 min | < 1 GB |
| Great Britain | 2.1 GB | ~2.3 GB | 3–6 GB | 20–40 min | ~10 GB |
| Europe | 33.4 GB | ~37 GB | 16–30 GB | 6–12 h | ~120 GB |

Elevation adds data too: about 30–40 one-degree SRTM tiles cover Great Britain's land,
roughly 100 MB raw (**estimate**). A hosted server is then a small VM (2 cores, 2–4 GB RAM)
with a public HTTPS endpoint, TLS, monitoring and monthly rebuilds. None of this is needed if
the router runs on the phone.

Prebuilt tiles: nobody publishes current Valhalla tiles for free. A maintainer wrote "I don't
think anyone uploads these publicly for the whole planet"
([discussion](https://github.com/valhalla/valhalla/discussions/3879)); one old community
planet upload (2022) exists. Interline sells daily planet tilepacks (from $624/month,
[tilepacks](https://www.interline.io/valhalla/tilepacks/)). So we build our own.

### 8.2 Engines that can run on an iPhone

| Engine | On iOS today | Licence | Size / data | Verdict |
|---|---|---|---|---|
| **Valhalla via [valhalla-mobile](https://github.com/Rallista/valhalla-mobile)** | yes: Swift package that "builds valhalla as a static iOS or shared Android library"; `route`, `trace_route`, `trace_attributes`, `height` and `sources_to_targets` all run on-device against downloaded tiles; wraps Valhalla 3.9.2 through Rallista's fork; builds with vcpkg | MIT; runtime dependencies are permissive (Boost BSL-1.0, protobuf BSD-3, lz4 BSD, zlib, vendored rapidjson and date, MIT) | the Android AAR is 16.2 MB for all ABIs ([Maven](https://repo1.maven.org/maven2/io/github/rallista/valhalla-mobile/0.6.1/)); estimate 10–20 MB added to the iOS app. Tiles ≈ PBF + 10% | **Use this** |
| [Ferrostar](https://stadiamaps.github.io/ferrostar/route-providers.html) | a navigation UI/SDK, "not a routing engine"; supports Valhalla HTTP APIs and custom (local) route providers | BSD-3 | — | not needed: we navigate on the C706, not the phone |
| OsmAnd native core | yes, in OsmAnd's own iOS app; a large C++ core (rendering, search, routing) | GPLv3 "with an exception": publishing apps built on it "to any Application stores" needs OsmAnd's written permission ([licence](https://docs.osmand.net/docs/legal/license)) | own OBF data | **No:** the licence blocks TestFlight distribution without permission, and there is no stand-alone routing library |
| Organic Maps / CoMaps routing | yes, inside their apps (the iOS app is ~150 MB) | code Apache 2.0 ([CoMaps](https://wiki.openstreetmap.org/wiki/CoMaps)); Organic Maps map data has a custom licence | routing sections live in their `.mwm` files, made by their generator | **No:** routing is woven into a monolithic core (indexer, geometry, platform layers) and its data format; extracting it means forking the whole core |
| GraphHopper | Java; [graphhopper-ios](https://github.com/graphhopper/graphhopper-ios) used j2objc and stopped around 1.0; "offline routing is no longer officially supported" | Apache 2.0 | own graph | **No:** not maintained on iOS |
| BRouter | Java, Android app/service only | MIT | rd5 segments, ~300 MB for Britain and Ireland (section 4.3) | **No** iOS build; its profiles are a useful reference for costing |

Performance on a phone is not published for any of them. **Estimates** for Valhalla on a
recent iPhone: a 100 km bicycle route in 0.2–1 s; map-matching a 100 km GPX in 1–3 s. Memory
is set by the tile cache (`mjolnir.max_cache_size`, set it to 100–200 MB on a phone) plus the
memory-mapped tile tar, which the system can page out. **To test in the Stage 0 spike**,
including inside the share extension, whose memory limit is much lower than the app's. If the
extension cannot route, it queues the job and posts a local notification that opens the app.

### 8.3 The owner's middle options

**(a) Link parts of Valhalla's C++ into the app.** Valhalla is one `libvalhalla` built from
about ten modules: midgard (geometry), baldr (tile format, graph reader), sif (costing), loki
(snapping locations to the graph), thor (path algorithms, including bidirectional A*), odin
(manoeuvres and narrative text), meili (map matching), skadi (elevation), tyr (request and
response handling, and the embedded `actor_t` API), and mjolnir (tile building, not needed on
the phone). The runtime modules pass one protobuf `Api` message between them and all depend
on baldr and midgard, plus Boost (configuration via `property_tree`, headers), protobuf, lz4
and zlib, and the vendored rapidjson/date. The heavy build-only dependencies (sqlite,
spatialite, luajit, GEOS) belong to mjolnir and drop out with `ENABLE_DATA_TOOLS=OFF`. Other
switches: `ENABLE_SERVICES`, `ENABLE_HTTP`, `ENABLE_TOOLS`, `ENABLE_PYTHON_BINDINGS`
([building](https://valhalla.github.io/valhalla/start/building/)).
- Carving out only baldr + sif + thor + odin + loki saves little: they are most of the runtime
  anyway, and tyr is the glue that makes them usable. That is what valhalla-mobile already
  ships.
- **Effort:** using valhalla-mobile as it is, 4–6 days. Our own iOS build of upstream
  `libvalhalla` (vcpkg, iOS triplets, xcframework, the `actor_t` API from a small Objective-C++
  shim) as a fallback if valhalla-mobile stalls: 1–2 weeks.
- **Licence:** MIT and permissive dependencies. Any app licence works; ship the notices.
- **Risks:**
  - valhalla-mobile has one small maintainer group, and its fork lags upstream.
  - The tiles must be built with the same Valhalla version as the library in the app. CI pins
    one version for both.
  - First-time xcframework builds through vcpkg are long; build them once and pin the
    artefact (section 9).

**(b) Reimplement the pieces in Swift on a graph format of our own.** The graph would be
built in CI from the same PBF as the device packs, on the same tiling.
- **What it takes:**
  - a bicycle-only graph builder in Python (pyosmium): edges with length, class, surface, bike
    infrastructure, oneway (and `oneway:bicycle`), access, grade from a DEM, name and shape;
  - bicycle costing in the spirit of Valhalla's `sif` bicycle costing and BRouter's trekking
    profile;
  - bidirectional A*. A 100 km route expands up to about a million nodes; in Swift that is
    0.1–0.5 s and 30–100 MB (estimate);
  - manoeuvre generation: cue at junctions where the turn angle against the straightest
    continuation exceeds about 30°, where the route leaves the main continuation (higher
    class or same name) even if it is straight, roundabout exits, forks; merge short
    manoeuvres; suppress mere name changes;
  - map matching for cue-less GPX imports (an HMM in the style of Valhalla's meili).
- **Effort (estimate):**
  - graph builder: 2–3 weeks;
  - router and costing: 2–3 weeks;
  - manoeuvres good enough to trust at speed: 3–4 weeks;
  - map matching: 2–3 weeks;
  - tuning against real routes: 2–4 weeks;
  - total **3–4 months**.
- **Licence:** our own code, so any licence; porting Valhalla or BRouter logic closely keeps
  their MIT notices.
- **Risks:** route and cue quality. Odin alone holds years of junction edge cases.
- **Gains:**
  - a bike-only graph smaller than Valhalla's all-modes tiles (estimate 300–600 MB for
    Britain, about BRouter's size);
  - one tiling shared with the device's packs;
  - a format the C706 could read later for on-device rejoin routing (section 4.3, step 4).
    That is the one strong argument for (b), and only if step 4 is ever pursued.

**(c) Other embeddable engines.** See the table in 8.2:
- GraphHopper: Java, no maintained iOS port.
- OsmAnd: GPLv3 with an app-store permission clause; no stand-alone routing library.
- Organic Maps/CoMaps: Apache 2.0, but routing cannot be separated from their core and `.mwm`
  pipeline without forking it.
- BRouter: Java, Android only.
None of them beats valhalla-mobile on effort, licence or size.

**Licence note for the app** (its licence is still open). Everything recommended here is MIT
or more permissive, so the app can be GPL-3.0-or-later like the firmware or a permissive
licence. Keep GPL code by third parties (c606-oss ports, OsmAnd) out of the app, because App
Store terms and the GPL do not mix well for code we do not own. The owner's own code carries
no such problem. The routing tiles and packs are derived from OSM: "© OpenStreetMap
contributors" attribution in the app and on the device, and they are ODbL produced works if
published.

### 8.4 Where the data comes from: one CI job for both

Phone-built tiles are **not feasible**:
- the phone would download the whole PBF (2.1 GB for Great Britain);
- it would need Valhalla's data tools (sqlite, spatialite, luajit, GEOS) in the app;
- intermediate files are several times the PBF;
- the build takes 3–6 GB of RAM and tens of minutes of CPU;
- iOS gives background processing tasks minutes, mostly while charging, with no guarantee.

**CI-built tiles are feasible** on a CI runner with 16 GiB of memory (estimate above):
- a county or a country such as Great Britain builds comfortably;
- Europe in 16 GiB is marginal (RAM peaks and about 120 GB of temporary disk), so start with
  the countries actually ridden.
- To avoid seams between downloads, build **one** graph for the whole covered area (osmium
  merge of the extracts) and cut the finished tile directory into download regions by tile
  id. Separately built neighbouring regions disagree on their border tiles.

**Device packs from the same job, or translated on the phone?** Compared:

| | Built in the same CI job | Translated on the phone |
|---|---|---|
| Phone CPU and battery | none | parse vector data, project, simplify, style, clip for hundreds of MB |
| Phone storage | routing tiles only | routing tiles + source data + output pack |
| Source data | the PBF the job already has | Valhalla tiles hold only routable edges (no water, landuse, buildings, place labels), so the phone would download a second general source anyway (an OSM extract or a vector-tile archive) |
| Getting the pack to the C706 | the device downloads it over home Wi-Fi itself (decided in 261227-224543-04): ~0.5–2 MB/s, 100 MB in 1–4 min (estimate) | phone to device: BLE at ~25 kB/s means **over an hour per 100 MB**; Wi-Fi needs the same LAN or the device's soft AP, both fiddly (section 3.2) |
| Consistency | route line and basemap from the same OSM snapshot | two snapshots unless coordinated |

**Build them in the same CI job.** What the region downloader in the app can double up as is
the **picker and catalogue**, not the bytes. The rider chooses regions once in the app; the app
downloads routing tiles for those regions and sends `maps.want` so the C706 fetches the
matching packs itself. One catalogue lists both artefact types per region, with sizes, SHA-256,
the OSM timestamp and the Valhalla version.

### 8.5 Recommendation and effort

- **Pipeline:**
  - a monthly scheduled CI workflow downloads the Geofabrik extracts for
    the covered countries and merges them with osmium;
  - from that one PBF it builds the Valhalla tiles (pinned Valhalla version, with elevation),
    split into regions and compressed for download, and the device region packs (the pack
    builder from 261227-224543-04);
  - it writes the catalogue and uploads everything to a static host.
- **App:** valhalla-mobile linked in; a router interface whose implementations are the local
  Valhalla (default) and any HTTP Valhalla (development); a region download manager (resume,
  SHA-256, atomic swap, the tile tar memory-mapped).
- **Effort (estimate):**
  - CI tile and catalogue job: 3–5 days;
  - valhalla-mobile integration and the xcframework in CI: 4–6 days;
  - region picker and download manager shared with the device packs: 3–5 days;
  - total about **2–3 weeks**, replacing the server setup in section 1.3.
- **What "no dedicated server" still requires:** a static HTTPS file host for the catalogue,
  routing tiles and packs. It must allow anonymous reads, or reads with a token the app and the
  device can hold, and HTTP range requests for resuming. A forge's package registry that needs
  sign-in is not a good fit for the device. An object store such as Cloudflare R2 fits.
  Expected volume: a few GB for Britain and up to about 40 GB for Europe. The host choice is
  the same open question as for the map packs.
- A-GNSS still needs a source (the owner requires the app to send it). The app fetches the
  vendor EPO archive directly, or a small scheduled CI job mirrors it to the static host every
  few hours. Either way it is still only static hosting.

## 9. TestFlight and CI

The app is an XcodeGen project (`ios/project.yml`) with local Swift packages, the app target
and a share extension in one App Group. CI runs the Swift package tests and an unsigned
Simulator build on every change (`ios/scripts/ci.sh`). Signing for TestFlight uses an App
Store Connect API key and an Apple Distribution certificate held as CI secrets
(`ios/scripts/ci-signing.py`, `ios/scripts/testflight.sh`). How to build and sign your own
copy: `docs/design/ios-app.md`, "Building and signing your own copy".

## Sources

- Google: [Maps URLs](https://developers.google.com/maps/documentation/urls/get-started),
  [iOS URL scheme](https://developers.google.com/maps/documentation/urls/ios-urlscheme),
  [pricing](https://developers.google.com/maps/billing-and-pricing/pricing),
  [Maps Service Terms, Routes API §20](https://cloud.google.com/maps-platform/terms/maps-service-terms),
  [data parameter parser](https://packagist.org/packages/richarddobron/google-maps-data-parameter-parser).
- Apple: [unified Maps URLs](https://developer.apple.com/documentation/mapkit/unified-map-urls),
  [MKDirectionsTransportType](https://developer.apple.com/documentation/mapkit/mkdirectionstransporttype),
  [MKRoute.Step](https://developer.apple.com/documentation/mapkit/mkroute/step),
  [MKDirections cycling report](https://developer.apple.com/forums/thread/836096),
  [Map Data display terms discussion](https://developer.apple.com/forums/thread/845191),
  [share item types from Maps](https://developer.apple.com/forums/thread/805396),
  [iOS throughput and L2CAP advice](https://developer.apple.com/forums/thread/774300),
  [throughput figures](https://developer.apple.com/forums/thread/770717),
  [TN3111 Wi-Fi APIs](https://developer.apple.com/documentation/technotes/tn3111-ios-wifi-api-overview),
  [soft AP reports](https://developer.apple.com/forums/thread/848895),
  [AccessorySetupKit](https://developer.apple.com/documentation/accessorysetupkit),
  [Core Bluetooth background](https://developer.apple.com/library/archive/documentation/NetworkingInternet/Conceptual/CoreBluetooth_concepts/CoreBluetoothBackgroundProcessingForIOSApps/PerformingTasksWhileYourAppIsInTheBackground.html),
  [ANCS](https://developer.apple.com/library/archive/documentation/CoreBluetooth/Reference/AppleNotificationCenterServiceSpecification/Introduction/Introduction.html),
  [WebKit share target bug](https://bugs.webkit.org/show_bug.cgi?id=194593).
- Routing: [Valhalla route API](https://valhalla.github.io/valhalla/api/route/api-reference/),
  [Valhalla map matching](https://valhalla.github.io/valhalla/api/map-matching/),
  [BRouter segments](http://brouter.de/brouter/segments4/),
  [BRouter algorithm](https://brouter.de/brouter/algorithm.html),
  [BRouter voice hints](https://zod.github.io/brouter/features/voicehints.html),
  [openrouteservice plans](https://openrouteservice.org/plans/),
  [GraphHopper pricing](https://www.graphhopper.com/pricing/).
- Services: [Ride with GPS routes API](https://ridewithgps.com/api/v1/doc/endpoints/routes.md),
  [Strava getting started](https://developers.strava.com/docs/getting-started/),
  [Strava changelog](https://developers.strava.com/docs/changelog/),
  [Komoot export](https://support.komoot.com/hc/articles/10115477099674),
  [Map2Route](https://apps.apple.com/app/map2route/id6738019894).
- Device side: [MicroPython bluetooth](https://docs.micropython.org/en/latest/library/bluetooth.html),
  [ESP-IDF coexistence](https://docs.espressif.com/projects/esp-idf/en/stable/esp32s3/api-guides/coexist.html),
  [ESP-IDF Wi-Fi Aware](https://docs.espressif.com/projects/esp-idf/en/latest/esp32s3/api-reference/network/esp_nan.html),
  [FIT course file](https://developer.garmin.com/fit/file-types/course/), c606-oss
  `docs/AGNSS.md` (EPO archive format and `$PAIR471`).
- On-phone routing (section 8): [valhalla-mobile](https://github.com/Rallista/valhalla-mobile),
  [its Maven artefacts](https://repo1.maven.org/maven2/io/github/rallista/valhalla-mobile/0.6.1/),
  [Valhalla build options](https://valhalla.github.io/valhalla/start/building/),
  [Valhalla planet figures](https://github.com/valhalla/valhalla/blob/master/CLAUDE.md),
  [prebuilt tiles discussion](https://github.com/valhalla/valhalla/discussions/3879),
  [build specs discussion](https://github.com/gis-ops/docker-valhalla/discussions/90),
  [Interline tilepacks](https://www.interline.io/valhalla/tilepacks/),
  [Ferrostar route providers](https://stadiamaps.github.io/ferrostar/route-providers.html),
  [OsmAnd licence](https://docs.osmand.net/docs/legal/license),
  [CoMaps](https://wiki.openstreetmap.org/wiki/CoMaps),
  [graphhopper-ios](https://github.com/graphhopper/graphhopper-ios),
  [Geofabrik Europe](https://download.geofabrik.de/europe.html),
  [Geofabrik England](https://download.geofabrik.de/europe/united-kingdom/england.html).
