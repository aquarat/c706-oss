# Map region packs, downloaded over Wi-Fi

- Status: accepted (delivery); the pack format is specified in `docs/design/maps.md`
- Decided by: owner (delivery, 2026-12-27), agent (format proposal)
- Date: 2026-12-27

## Context

The owner wants a map page with an optional route, and automatic loading of map data like Wahoo
ELEMNT and Hammerhead Karoo. The ESP32-S3 has Wi-Fi. c606-oss renders Mapsforge `.map` files,
which are general-purpose and need a lot of decoding work per tile.

## Decision

- Maps are **region packs**: one file per region, built on a host (and in CI) from OpenStreetMap
  extracts, hosted as static files with a JSON catalogue.
- The device lists the catalogue over home Wi-Fi, downloads chosen regions to the eMMC, resumes
  interrupted downloads, verifies a hash and swaps the file in atomically. Updates are checked the
  same way. Copying a pack over USB mass storage also works.
- The pack format is our own and is designed for the device's renderer: pre-projected, pre-
  simplified, pre-styled vector tiles with a sorted tile index (see `docs/design/maps.md`).
  Reading plain Mapsforge files (as c606-oss does) may be added later for compatibility.

## Why

The owner chose Wi-Fi delivery. A format that does the expensive work (projection,
simplification, style classification, clipping) at build time leaves only integer decoding and
rasterisation on the device, which is what a small CPU does well.

## Consequences

We need a pack builder tool (host-side Python), a place to host packs, and a catalogue format.
Where packs are hosted is an open owner question (proposed in `docs/design/maps.md`).
