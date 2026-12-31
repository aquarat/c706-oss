# Map labels as built: upright text, C collector, at most 8, kept first

- Status: accepted
- Decided by: agent (map labels implementation, on the owner's answers 261229-172445-71)
- Date: 2026-12-29

## Context

The owner answered the label study's questions (261229-172445-71): labels under the route, a
cap of 8 per map page, abbreviations, local names, pack size secondary, stable while panning.
`docs/design/map-labels.md` describes the design; this record lists the choices made while
building it that differ from or settle the study.

## Decision

- **Pack (format stays 1):** one label group (class 255, kind 2) last in each tile payload,
  header flag bit 1 (`FLAG_LABELS`), metadata `"labels": {"v": 1, "classes": [...]}`,
  catalogue entries `"labels": 1`. Each label carries its text inline (no per-tile string
  list: one walk gives the text's offset, and few strings repeat within a tile): `u8 class, u8
  zflags (zmin - 6, bit 4 value), u8 prio, varint key, point, [zigzag value], varint len, utf8`.
  Label classes: places (city, town, village, suburb, hamlet), `road_major`, `road_minor`,
  `road_ref`, `water_line`, `water_area`, `peak`, and the cycling POIs (`poi_water`,
  `poi_toilets`, `poi_bike_shop`, `poi_bike_repair`, `poi_cafe`, `poi_pub`). `--no-labels`
  builds packs without them.
- **Road names upright, not rotated (the study's v2 as straight rotated text is not built).**
  A road's name is drawn horizontally, centred on an anchor on the road (or just above, below
  or beside it when the route covers it). With a heading-up map turning in 3 degree steps,
  rotated 14 px text would re-render at a new angle on every step and read worse on this
  panel; upright labels need no new drawing primitive and no glyph-run cache. Anchors sit on
  joined same-name chains: the middle once the chain is longer than its text, then quarter,
  eighth, ... points from the zoom at which they are 384 px apart on the screen (up to z17).
  Rotated or curved text stays possible later (the format has free flag bits).
- **Collection in C, placement in Python.** `c7map.labels()` walks a batch's label groups,
  filters by zoom, transforms the anchors and culls them to the view, writing 9 ints per label
  into one preallocated array (no allocation in C); Python decodes the texts of the
  candidates, sorts and places. The study's occupancy bitmap is replaced by a list of boxes
  (at most 8 placed plus the reserved controls) and an 8 px route mask.
- **The cap and its order.** At most 8 labels (4 with "Fewer"), all of them wholly inside the
  visible view at render time. Candidates are tried in (tier, kept, priority, key) order: tier
  0 route waypoint names, 1 towns and cities and user POIs, 2 drinking water, toilets, bike
  shops and repair stands, 3 villages, peaks, major road names and refs, 4 cafes and pubs, 5
  other road names, rivers and lakes, 6 suburbs and hamlets. One label per key (a road or
  river is named once per view) and at most 2 symbols of one POI kind (six toilets in a town
  centre would otherwise hide every street). The first 8 that fit are drawn, never more.
- **Stable while panning.** Labels are placed only when the tile canvas is redrawn (zoom,
  3 degree heading step, theme, after moving 48 px, pan release); canvas reuse, drag frames
  and the radar bar's uncover reuse the canvas with its labels. Labels placed last time are
  tried first within their tier, in the order they were placed, so the same view gives the
  same labels in the same places and a label stays while it still fits.
- **Fonts:** halo twins `ui14h`, `ui16bh`, `ui18bh` (glyphs grown by one pixel all round) and
  an `icons` font of 10 symbols drawn by `tools/fontbuild.py`; +60 KB of flash.
- **Setting:** per map page, `"labels": "few"` or `"off"` in pages.json (absent = on); the
  page menu's "Map labels" and the page editor's "Labels" (On / Fewer / Off). One setting per
  page like the orientation, so a zoomed-out overview page can differ from a riding page.
- **Fewer labels at speed:** not built (owner, answer g).

## Why

The owner's cap makes per-view label counts small, so the cost is dominated by candidate
handling, which the C collector keeps to a few hundred microseconds on the unix port
(maps.md, "Labels"). Upright text keeps the per-label work to two `text()` calls.

## Consequences

- Packs grow about 8-9 % (Rutland +7.9 %, Bristol +8.5 %); old firmware draws new packs as
  before (the renderer never reaches class 255); new firmware draws old packs without labels.
- Measured on the MicroPython unix port: +0.14-0.38 ms per canvas render, estimated 6-30 ms on
  the ESP32-S3 at the usual x40-80 (unmeasured on the device).
- Curved and rotated road names, ref shields with route-number colours, and Latin
  Extended-A in the label fonts are left for later (map-labels.md, "Not done").
