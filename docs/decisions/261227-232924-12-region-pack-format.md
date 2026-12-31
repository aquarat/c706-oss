# Region pack format: pre-styled vector tiles at stored zooms 8, 11, 13, 15

- Status: accepted
- Decided by: agent (maps builder session), within the owner's choice in 261227-224543-04
- Date: 2026-12-27

## Context

261227-224543-04 chose our own region pack format, built on a host or in CI and drawn by the
device's C renderer, and left the format to `docs/design/maps.md`. The device must draw a
320x452 view in well under 150 ms; c606-oss spent about 240 ms per C606 view (240x292) on
Mapsforge data, most of it decoding and styling.

## Decision

- One file per region: a 64-byte header, a level table, JSON metadata (attribution, licence,
  class names), per level a block index (first key of every 256 directory entries, kept in RAM)
  and a directory sorted by Morton key, then the tile payloads in the same order. A lookup is
  a RAM binary search, one 3 KB directory block read (cached), and one payload read.
- Stored zooms 8, 11, 13 and 15 (Web Mercator), serving display zooms up to 10, 11-12, 13-14
  and 15-18 by over-zooming; never under-zoomed except below zoom 8.
- Tile payloads: features grouped by style class in draw order, already clipped (lines at the
  tile edge, areas with an 8-unit buffer), simplified per level (Douglas-Peucker), quantised to
  4096 units per tile, delta + zigzag varints with a cursor that runs across a group. The
  device looks up nothing per feature: a class id indexes an 8-byte style record.
- 21 classes (water and land-use areas, waterways, track/path/cycleway, road classes, railway);
  buildings and farmland are optional (`--with`) because buildings alone are about two thirds
  of an urban pack at zoom 15.
- Per-tile raw deflate is allowed by the format (flag in the directory entry) but off by
  default: it saves 8-17 % on our test regions, which does not justify inflating on the device.
- Exact byte layout and builder rules in `docs/design/maps.md`, so a second implementation
  (for example on the phone) can produce identical bytes; `tests/data/maps/tiny.c7m` is the
  conformance vector.

## Why

Measured on Rutland and Bristol: the C decode is 5-10 % of the instructions of a full redraw;
the rest is rasterising. Sizes: Rutland 630 KB, Bristol 1.5 MB (4.1 MB with buildings).

## Consequences

The pack builder (`tools/mappack/`) owns classification and simplification; changing the style
of a class on the device needs no rebuild, adding or splitting a class does. A format change
bumps the header version and the catalogue's `format`.
