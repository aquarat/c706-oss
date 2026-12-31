# Native iOS companion app; routes re-planned on OSM with cues computed at import

- Status: proposed
- Decided by: agent (companion study)
- Date: 2026-12-27

## Context

The owner needs a companion app, at minimum to get routes onto the C706. For example, a route
shared from Google Maps on an iPhone goes to the app and then to the device. The owner rides
with an iPhone, has a macOS CI runner that can build and sign iOS apps, and asked whether
anything beyond a breadcrumb map is within reach. Related records: 261227-224543-04 (map region
packs over Wi-Fi) and 261227-224543-05 (AMS/ANCS). The full study is
`docs/design/companion-app.md`.

## Decision (proposed default)

- **App:** native SwiftUI + CoreBluetooth, iOS 18 minimum, with a share extension, document
  types for GPX/TCX/FIT/KML, and `bluetooth-central` background mode with state restoration.
  No PWA: iOS Safari has no Web Bluetooth and no share target, and the rowing computer's
  Bluefy path caused its iOS hangs (D83, D84).
- **Route import:** Google Maps and Apple Maps share URLs with stops and a travel mode, not
  geometry. The app parses the stops and routes them again with a self-hosted Valhalla
  (bicycle costing, OSM data), which also map-matches cue-less GPX files and returns
  manoeuvres. Ride with GPS cue points and FIT/TCX course points are used as they are. Google's
  Routes API and Apple's MKDirections are not used, because their terms forbid showing their
  routes on a non-Google or non-Apple map and limit how long the data may be kept.
- **Navigation, staged:** (1) breadcrumb over the region-pack basemap with off-course alerts
  and distance to go; (2) turn cues computed at import time and shipped in the route file, so
  the device needs no routing graph; (3) phone-assisted re-routing over BLE. On-device routing
  is deferred.
- **Transport:** BLE GATT for control, settings, time, A-GNSS, routes and rides (rowing-style
  CBOR control, framed resumable bulk, notify-only characteristics, all encrypted, on the same
  bond as AMS/ANCS, paired by numeric comparison on the C706's screen). The device fetches map
  packs and firmware over Wi-Fi itself. The same protocol also runs over TCP for the desktop
  simulator and the iOS Simulator.
- **Route file:** sectioned little-endian `.c7r` (fixed 16-byte points with distance and
  elevation, 12-byte cues with FIT course-point types, string table, optional climbs).

## Why

Turn-by-turn on a planned route costs little once cues travel with the route. Re-routing on an
ESP32-S3 is feasible only for short rejoin searches in C (estimate: two to three months), while
the phone in the rider's pocket can re-route over BLE in a few weeks of work. A native app is
the only iOS option with BLE, a share target and background reconnects, and the owner can
build and sign it.

## Consequences

- Firmware: a companion BLE service and protocol engine (pure Python, CPython-tested, with JSON
  test vectors shared with the app), bonding key storage, a small C binding to request a 15 ms
  connection interval, a `.c7r` reader and a GPX importer in `src/c706/nav/`.
- A routing server must be hosted. The study lists the open owner questions: where it runs
  and for which regions, Apple account and distribution, a Strava API app (needs a
  subscription), and A-GNSS feed proxying.
- Roadmap M2 "turn-by-turn from the route's geometry" becomes "turn cues from the importing
  router, geometry as fallback", and M3 gains the companion app items. The coordinator should
  update `docs/roadmap.md` and `docs/decisions/index.md` if the owner accepts.
