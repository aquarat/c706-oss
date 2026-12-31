# The ride summary is worked out on the phone from the FIT file, with the device's rules; the map uses Apple Maps tiles; the type stays read-only

- Status: accepted
- Decided by: owner (the request: "being able to see a similar ride summary in the iOS app
  would be nice, similar to what's on the C706"; the brief: computed on the phone, Swift
  Charts, Apple Maps tiles acceptable for the owner's own phone, no analytics); agent (iOS
  summary session, branch `ios-summary`) for the rest
- Date: 2026-12-30

## Context

The phone holds every ride's FIT file. The C706 shows a summary of each ride (Menu > Rides:
the figures in an order the owner chose, graphs of heart rate, power, elevation, temperature
and speed, totals by week from Monday with moving time; decisions 261229-165631-75 to -77,
261229-172517-84, -85). The link carries no summary figures, no units and no zones
(`ride.list` rows have start, duration and distance only).

## Decision

- **Computed on the phone** from the stored FIT file, by a new pure-Swift package
  `C706Rides` (no dependencies; tested on Linux): a FIT reader for any FIT file (both byte
  orders, compressed timestamps, developer fields stepped over, arrays, the CRC), and ports of
  the device's `history.from_session` / `Derive` (with `recorder._Rebuild` for a file without
  a session), `units.format`, `summary.tiles` / `head_texts`, `series.Build` and
  `History.totals`, with the same rounding.
- **Checked against the device's own code:** `tests/fixtures/ride_summary/` holds FIT files
  written with the device's code (a 50 min ride through the recorder, every ride type, a file
  with the save note, a merged file, one with developer fields and a big-endian definition, one
  without a session) and `expected.json` with the device's results for them;
  `make_fixtures.py` makes both, `tests/test_ride_summary_fixtures.py` keeps them in step with
  the device code, and the Swift tests compare value for value (figures, texts, graph
  columns, totals).
- **Same figures, same order, same words** as the device's screen; the phone adds the time in
  zones (from the file's session), a map, and totals per ride type.
- **Units and zones from the C706's profile** over a new op `profile.get`
  (261230-222000-177); before it was read, or with firmware without it: units from the
  phone's region (US imperial; UK miles and feet with °C; else metric) and no zones on the
  graphs, with a sentence saying why.
- **The map** is MapKit's SwiftUI `Map` with the track as a polyline, points of interest off,
  no user location, no search or geocoding: the only requests are Apple Maps' own (tiles of
  the area shown, MapKit's configuration). Settings has "Show ride maps" (on) to turn it off.
  Indoor rides and files without positions show no map.
- **Charts with Swift Charts**, drawn from the same 268 columns as the device's graphs, with
  the device's value range; a touch shows the reading line's time, value and distance.
- **A summary cache** (`summaries.json` next to the ride index), valid while a file keeps its
  size and modification time, so the list and the totals do not parse every file at launch.
- **The ride type is shown and not editable** on the phone: the device owns it (decision
  261230-182200-162) and the link has no op to change it. What one would need: `ride.settype
  {ride, type}` running `retype.Job` on the device, answering once the journaled copy is in
  place, then `ride_changed` as after an edit on the device.

## Why

- The FIT file is the truth on both sides; computing from it needs no change to `ride.list`
  and works for rides synced before this build. Porting the device's code instead of using
  Apple's or a library's rules is what makes "similar to the C706" exact, and the fixtures make
  it testable.
- Units and zones are the rider's settings on the device; the phone's region is only a
  fallback, and guessed zones would contradict the device's own graphs.
- Apple's tiles are the only way to draw a map with MapKit; the owner accepted them for the
  owner's phone, and the switch keeps the choice with the rider.

## Consequences

- When the device's summary rules change, `make_fixtures.py` must be run again, and the
  Swift tests show where the phone no longer matches.
- The route name the C706 shows in a summary is not in the FIT file and is not shown on the
  phone.
- Untested on an iPhone (the app builds on the macOS runner only).
