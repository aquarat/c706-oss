# Routes go to the device as GPX / FIT source files and are converted there

- Status: accepted
- Decided by: agent (phone route upload, branch phone-routes)
- Date: 2026-12-29

## Context

The companion study (`companion-app.md` 5.2, proposed record 261227-225652-01) sketched
`route.put` carrying a finished `.c7r` that the phone compiles, and `routes.md` left
`store.add_c7r` as the entry point for it. The phone has no `.c7r` encoder yet. The device
already converts GPX and FIT courses copied over USB (`route/convert.py`, DEM elevation, climbs),
and the owner wants to send routes from the iPhone now (Strava GPX export, FIT courses, files
from any app).

## Decision

`route.put` sends the **source file** (GPX, FIT course or FIT activity) and the device converts it
with the same code as for USB copies; the source is kept in `c706/routes` like a copied file,
so the USB import does not offer it again. `fmt: "c7r"` is accepted too and goes through
`store.add_c7r`, for a phone-side encoder later. The protocol stays additive (`proto` 0,
`feat` tag `routes`).

## Why

- One converter, one set of tests and goldens; the phone needs no port of it now.
- Elevation from the device's DEM packs and climb detection with the device's settings come for
  free.
- A GPX of a 100 km route is about 0.8-1 MB against a `.c7r` of roughly 30-100 KB, so the upload
  takes longer (about 20-50 s at the planned 20-40 kB/s; `link-protocol.md` 11) and the device
  spends an estimated 30-60 s converting (in a thread, off the UI task). Acceptable for a route
  loaded before a ride; a phone-side encoder can cut both later without a protocol change.

## Consequences

- The upload carries up to 16 MiB; the device needs room for the file and its conversion.
- When the phone encoder exists, it sends `fmt: "c7r"`; nothing else changes.
