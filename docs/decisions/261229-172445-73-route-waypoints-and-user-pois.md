# Route waypoints in .c7r (WPTS) and the rider's POIs in pois.json

- Status: accepted
- Decided by: agent (map labels implementation, on the owner's answer b.3 in 261229-172445-71)
- Date: 2026-12-29

## Context

The owner wants user POIs on the map: points created in the companion app, and points that
arrive with routes from platforms such as Strava (GPX waypoints, FIT course points; friends
add cafe stops this way). For v1 the device should draw the waypoints that come with a route
and define its storage format and an upload hook as far as is cheap. Until now the GPX
reader skipped `<wpt>` and the FIT reader skipped course points (no turn cues,
261228-134256-32).

## Decision

- **Reading:** `GpxReader(on_point, on_wpt)` passes each `<wpt>` (lat, lon, `<name>`, a kind
  from `<sym>` / `<type>` words: water, toilet, summit, danger, first aid, repair, food, shop;
  character references such as `&#233;` decoded); `read_fit(f, on_point, on_cpt)` passes
  course points (message 32: position, type, name). The converter keeps at most 64, and of
  FIT course points only places: turns, forks, climb categories, segment and distance
  markers, sharp curves and navaids are left out.
- **Storage:** a new optional `.c7r` section `WPTS`, W x 48 bytes: `i32 lat, i32 lon (1e-7 deg),
  u32 distance along the route (dm; 0xFFFFFFFF not worked out yet), u8 type (FIT
  course_point), u8 name length, u16 0, 32 bytes UTF-8 name` (cut at a character). Files
  without waypoints are byte-for-byte as before; older firmware skips the unknown section.
- **Map:** the loaded route's waypoints are `app.route_marks`: a disc in the route colour
  with a white edge and a symbol, drawn over the route like the position arrow; the name is a
  label of the label pass (tier 0, beside the disc, clear of the route).
- **User POIs:** `<root>/c706/pois.json`, `{"version": 1, "pois": [{"lat", "lon", "name",
  "kind", "id"?}]}` (1e-7 degree integers, names up to 40 characters, at most 500), written
  atomically; `GET /api/pois` and `PUT /api/pois` (the whole list, at most 64 KB, validated)
  over the Wi-Fi hotspot. Loaded at start and after an upload as `app.user_pois` and drawn by
  the label pass only (a purple symbol disc with the name, tier 1), so they cost nothing per
  frame.

## Why

Fixed-size records need no parser on the device and allow lookups by index; the distance
field is reserved so "distance to the cafe stop" can come later without a format change.
Drawing user POIs in the label pass keeps them out of the per-frame path whatever their
number.

## Not done

- The companion app side (creating, editing, syncing POIs; a link protocol op for them).
- Distances of waypoints along the route, a waypoint list, alerts when approaching one.
