# Map labels

Status: **built 2026-12-29** (place, road, water and peak names, cycling POIs, route
waypoints, the rider's POIs; upright text). Decisions: 261229-150144-70 (the study, superseded),
261229-172445-71 (the owner's answers), 261229-172445-72 (labels as built), 261229-172445-73
(route waypoints and user POIs). Background: [maps.md](maps.md) (pack format, renderer, canvas
reuse, panning), [gfx.md](gfx.md) (fonts), [routes.md](routes.md) (`.c7r`), decisions
261228-235951-45 (drag panning) and 261229-070000-46 (radar bar).

Owner (2026-12-29): "The map lacks labels for streets and features, it could be nice to have
this, but for performance we may want to draw these separately?"

## In short

- **Separate data, pass and cadence.** Labels are one group at the end of each tile payload
  (the tile renderer never reaches it), read by their own C entry point (`c7map.labels`) and
  placed and drawn by their own pass, only when the tile canvas is redrawn.
- **Drawn into the tile canvas, under the route.** Canvas reuse, the drag-pan snapshot and the
  radar bar's `uncover` carry the labels at no cost; the route and track, drawn over the canvas
  on every frame, stay on top (owner, answer a), and labels keep clear of the route line.
- **Placed at build time, collided at run time.** The pack builder picks anchors, text,
  priority and the lowest display zoom; the device transforms anchors, collides boxes on the
  screen and draws text.
- **At most 8 labels on a map page** (4 with "Fewer"; owner, answer e): the highest-priority
  ones that fit, never more, and the same ones while the map moves (labels placed last time are
  tried first).
- **Upright text**, also heading up: a halo twin of the font in the map background colour, then
  the text. Road names sit on their road (or just beside it when the route covers it). POIs are
  white symbols on coloured discs with the name beside them.
- **Cost:** packs +8-9 % (Rutland +7.9 %, Bristol +8.5 %; +6.9 % deflated); a canvas render
  +0.06-0.34 ms on the MicroPython unix port (Oakham, Bristol), estimated 3-27 ms on the S3
  against 105-370 ms of tile raster; nothing on reuse, drag or uncover frames.

| piece | file |
|---|---|
| builder: sources, chains, anchors, encoding | `tools/mappack/labels.py` (called by `build.py`; `--no-labels`) |
| inspector | `tools/mappack/mapdump.py --labels [--tile z/x/y]` |
| collector (C) | `c7map_labels` in `firmware/cmodules/c706gfx/core/c7map.c`, binding `mod_c7map.c`, host twin `sim/hostmods/c7map.py` |
| placement and drawing | `src/c706/maps/labels.py` (`Labeller`, `RouteMask`, styles) |
| into the map | `src/c706/maps/view.py` (`render(..., labels=, marks=, pois=)`, `reserve`, `imperial`) |
| waypoints, user POIs | `src/c706/maps/marks.py`, `src/c706/maps/userpois.py`; `.c7r` WPTS in `src/c706/route/c7r.py` |
| fonts | `ui14h`, `ui16bh`, `ui18bh`, `icons` from `tools/fontbuild.py` |
| the setting | map page `"labels"` (`src/c706/ui/pages/map.py`, `pageedit.py`, `config.py`) |
| bench | `tools/label_bench.py` (CPython or the unix port) |
| tests | `tests/test_maps_labels.py`, `tests/test_route_waypoints.py`, `tests/test_ui_map_labels.py`, `tests/mpy/test_labels_flow.py`, goldens `tests/golden/maps/oakham_*labels*.png` |

## What is labelled

| class | from (display zoom) | tier | font | source (OSM) |
|---|---|---|---|---|
| `place_city`, `place_town` | 8, 10 | 1 | ui18b | `place=city/town` nodes; priority by `population` |
| `poi_water`, `poi_toilets`, `poi_bike_shop`, `poi_bike_repair` | 15 | 2 | symbol, ui14 | `amenity=drinking_water` (not `drinking_water=no`), `man_made=water_tap` + `drinking_water=yes`; `amenity=toilets` (not private); `shop=bicycle`; `amenity=bicycle_repair_station`; nodes or areas (label point inside the area) |
| `place_village` | 12 | 3 | ui16b | `place=village` |
| `peak` | 13 (15 without `ele`) | 3 | ui14, brown | named `natural=peak` or `natural=volcano` (Teide, 2026-12-29): "▲ Name 294 m" (feet with imperial units) |
| `road_major`, `road_ref` | 14; refs 10-14 | 3 | ui14; refs on a plate | named motorway .. tertiary; `ref` below zoom 15 where a road has one, and for roads with only a ref |
| `poi_cafe`, `poi_pub` | 15, 16 | 4 | symbol, ui14 | `amenity=cafe`, `amenity=pub` |
| `road_minor` | 15 | 5 | ui14 | named residential, unclassified, living street, road, pedestrian, links, cycleway |
| `water_line`, `water_area` | 13; lakes 11 | 5 | ui14, blue | named `waterway=river/canal`; named `natural=water`, `landuse=reservoir` once the area is as wide as its name |
| `place_suburb`, `place_hamlet` | 14 | 6 | ui14, grey | `place=suburb/quarter`, `place=hamlet/neighbourhood` |
| route waypoints | any | 0 | symbol over the route, name ui14 | the loaded route's WPTS (below) |
| user POIs | any | 1 | purple symbol, ui14 | `c706/pois.json` (below) |

Texts are OSM `name` (local names; owner, answer d), at most 48 bytes of UTF-8. Road names are
abbreviated by their suffix word (owner, answer c): Road Rd, Street St, Lane Ln, Avenue Ave,
Drive Dr, Close Cl, Crescent Cres, Court Ct, Place Pl, Square Sq, Terrace Terr, Gardens Gdns,
Grove Gr, Boulevard Blvd, Highway Hwy, Parade Pde, plus a trailing compass word (London Road
North: London Rd N) and German -straße / Straße (Hauptstr., Lange Str.). Only the last word is
shortened, so Park Road becomes Park Rd and Lane End stays. Service roads, tracks, paths and
streams are not labelled.

## In the pack

The format stays 1. A pack with labels has header flag bit 1 (`FLAG_LABELS`), metadata
`"labels": {"v": 1, "classes": [names in id order]}` and catalogue entries `"labels": 1`.
Every tile payload with labels ends with one group of class 255, kind 2:

```
group  := u8 255 | u8 2 | varint nfeat | varint nbytes | body
body   := u8 lversion (1) | label*nfeat
label  := u8 lclass | u8 zflags | u8 prio | varint key | point
          | [zigzag varint value] | varint len | utf8*len
zflags := bits 0-3: lowest display zoom - 6; bit 4: value present; bits 5-7: 0 (reserved:
          a reader stops at a label with any of them set)
point  := zigzag varint dx | zigzag varint dy   (tile units 0..4095, cursor from (0, 0))
```

- `lclass` indexes `labels.classes`; the device styles classes by name and skips names it does
  not know. `prio` 0 is most important. `value` is a peak's elevation in metres.
- `key`: one per text for roads and rivers (all anchors of "Mill Rd" share it, so the device
  names a road once per view), one per object otherwise; numbered over the whole pack.
- Each label is stored in the one tile holding its anchor, in every level whose display band it
  is shown in (z8: up to 10, z11: 11-12, z13: 13-14, z15: 15-18); `zmin` is raised to the
  level's lowest display zoom. Labels are ordered by (zmin, prio, key, x, y), at most 96 per
  tile and level (the most detailed are dropped first). Texts are inline: the collector gets
  each text's offset in one walk, and few texts repeat within a tile.

**Builder steps** (`labels.py`; a second implementation can follow them):

1. Read: tagged nodes (places, peaks, POIs), named highway and waterway ways, areas with POI
   tags or named water (label point: the outer ring's centroid when it lies inside the area,
   else the middle of the widest stretch of the horizontal line through the bounding box's
   centre).
2. Chains: ways with the same (family, text) joined where exactly two ends meet (as
   `merge_lines`); a chain's class comes from its best-ranked way, its ref from the
   best-ranked way that has one.
3. Anchors per level: the chain's middle from the first zoom at which the chain is longer than
   its text width (ui14 advances read from `src/c706/fonts/ui14.py`) plus 12 px; then the
   points at 1/4 and 3/4, 1/8, 3/8, ... each from the zoom at which neighbouring anchors are
   384 px apart, up to z17.
4. Priority: places 200 - 12 log2(population + 1); roads by class (0 motorway .. 130 cycleway)
   less up to 9 for length; rivers 20, canals 30; peaks 100 - ele / 10; POIs 10 (water) .. 60
   (pubs), 5 less when named; lakes by area.
5. Encode and append the group to the tile's payload (`encode.encode_tile` takes it as a
   pre-encoded kind-2 group).

Old firmware: `c7map_render` consumes groups only while their class is at most the class it is
drawing (21 classes), so it never reaches class 255 and draws new packs exactly as before
(`test_renderer_ignores_label_groups`, and the old goldens of `test_maps_render.py` are
unchanged with the labelled `oakham.c7m`). New firmware with an old pack: `Pack.flags_labels`
is false and no label work is done.

## On the device

```
canvas render (zoom, 3 degree heading step, theme, moved > 48 px, pan release, labels setting):
  fill bg -> per batch of <= 32 tiles: c7map.render_tiles, then c7map.labels (C: candidates
             into one array('i')), texts decoded in Python before the next fetch
  -> Labeller.place (route mask, reserved boxes, cap) -> Labeller.draw into the canvas
every map frame (<= 1 Hz): blit canvas -> route -> track -> waypoint discs -> arrow -> buttons
drag frame / radar uncover: blit of the snapshot / canvas, labels included
```

```
c7map.labels(tiles, origins, scale_q16, cos_q14, sin_q14, zoom, x0, y0, x1, y1, out, n) -> n
    out: array('i'), c7map.LREC (9) ints per label from record n on: x, y (px), class, prio,
    key, value (c7map.NO_VALUE when none), index of the tile in tiles, offset and length of
    the text in that payload. Labels with zmin <= zoom whose anchor lands in [x0, x1) x
    [y0, y1) after the tile transform. A malformed payload adds nothing; an unknown label
    group version adds nothing. No allocation.
```

**Placement** (`Labeller.place`):

- Candidates are ranked by (tier, placed last time, the builder's priority, key); labels placed
  last time come first within their tier, in the order they were placed, so the same view gives
  the same labels in the same places, and a label stays while it still fits.
- A label must lie wholly inside the visible view (the canvas less its margin) at render time,
  3 px clear of every label already placed and of the reserved boxes: the map page's zoom and
  re-centre buttons, the north indicator and the scale bar (`MapView.reserve`), the position
  arrow (32 px square) and the route waypoint discs.
- The route line is rasterised into 8 px cells (its width plus 3 px); no label may touch them.
  Road and river names try their anchor, then 18 px above or below, then beside it; place and
  lake names their point, then above or below; POI names right, then left of the symbol, then
  the symbol alone; waypoint names right, left, above, below the disc.
- One label per key and one per text (decision 261229-175517-95): keys are per chain name, so
  the refs of differently named chains ("A23" on London Road, on Preston Road and on an
  unnamed stretch) carry different keys; the text check names a road number, a street, a river
  or a place once per view. The best-ranked instance wins (a label placed last time first), so
  the choice is as stable as before. POI symbols and waypoint names are not merged by text
  (two cafes may share a name).
- POI symbols from the pack (cafes, pubs, toilets, drinking water, bike shops, repair stands):
  at most 2 of one kind and at most half the cap in all, 4 of 8 or 2 of 4 (owner: "Cap them at
  4", decision 261229-180439-96), so names get at least the other half when there are names
  in view. When there are fewer names the free slots stay empty: at most 4 symbols, full stop.
  Route waypoint names and the rider's own POIs are not counted (and not limited per kind):
  the rider chose them.
- At most `cap` labels: 8 ("labels" absent or "on"), 4 ("few"), none ("off").

**Drawing**: text in the halo font in `label_halo` (the map background), then the text font in
the class colour (`style.py`: `label_road`, `label_place`, `label_minor`, `label_water`,
`label_peak`, `label_mark`, `label_ref`, `ref_fill`, `ref_edge`, `poi_water`, `poi_toilets`,
`poi_bike`, `poi_food`, `poi_user`, `poi_symbol`, `poi_edge`; day and night). POIs: a 10 px disc
with a 1 px edge and the white symbol (`icons`: cafe, pub, water, toilets, bike, repair, flag,
peak, danger, star). Refs: text on a white rounded plate with a grey edge. Peaks: "▲" and the
name with the height.

**The setting**: per map page, `"labels"` in pages.json: absent = on (at most 8), `"few"` (4),
`"off"`. The page menu's "Map labels" and the page editor's "Labels" (On / Fewer / Off).

## Route waypoints and user POIs

(Decision 261229-172445-73; owner, answer b.3.)

- **Waypoints of a route**: GPX `<wpt>` (name; kind from `<sym>` / `<type>`) and FIT course
  points other than turns are kept by the converter (at most 64) in the `.c7r` section `WPTS`
  ([routes.md](routes.md)). When the route is loaded, `app.route_marks` holds them: a disc in the
  route colour with a white edge and the symbol, drawn over the route like the arrow (it would
  be cut by the route line otherwise), and the name as a label of tier 0.
- **The rider's POIs**: `<root>/c706/pois.json` (`c706.maps.userpois`): `{"version": 1, "pois":
  [{"lat", "lon", "name", "kind", "id"?}]}`, 1e-7 degree integers, names up to 40 characters,
  kind a FIT course_point type, at most 500. `GET /api/pois` and `PUT /api/pois` (whole list,
  at most 64 KB) over the Wi-Fi hotspot ([wifi-admin.md](wifi-admin.md)). Loaded at start and
  after an upload as `app.user_pois`, drawn by the label pass only (tier 1, purple disc), so
  they cost nothing per frame.

## Measured

Pack size (default classes, built 2026-12-29 from the Geofabrik extracts of 2026-12-26 in the
scratch area; not committed):

| region | without labels | with labels | change | label bytes at z15 |
|---|---|---|---|---|
| Rutland | 630,420 | 680,525 | +7.9 % | 9.9 % of the level |
| Bristol | 1,599,078 | 1,735,066 | +8.5 % | 10.1 % |
| Bristol, `--deflate` | 1,462,795 | 1,563,543 | +6.9 % | |
| `tests/data/maps/oakham.c7m` | 142,392 | 152,188 | +6.9 % | |

Most labels in one tile: Rutland 39, Bristol 96 (the cap) at z15. Builder time grows by about
50 % (the extra Python per tagged node and named way).

Label pass, `tools/label_bench.py` under the MicroPython unix port (arm64 host), 320 x 452 view
with a 48 px canvas margin, 9 centres x north up and heading up 30 degrees, warm cache, median
microseconds:

| view | canvas render, no labels | with labels | label pass (place + draw) | candidates (max) | placed |
|---|---|---|---|---|---|
| Oakham z13 | 1323 | 1468 | 102 | 17 (18) | 7 |
| Oakham z15 | 2553 | 2818 | 154 | 33 (39) | 8 |
| Oakham z16 | 1279 | 1458 | 131 | 12 (28) | 8 |
| Oakham z17 | 616 | 680 | 42 | 3 (18) | 3 |
| Bristol centre z13 | 6401 | 6554 | 109 | 33 (38) | 8 |
| Bristol centre z15 | 5462 | 5798 | 207 | 102 (134) | 8 |
| Bristol centre z16 | 2398 | 2673 | 154 | 46 (73) | 8 |

So a canvas render costs 0.06-0.34 ms more with labels (collection, text decoding, placement,
drawing). At gfx.md's x40-80 for Python on the S3 that is about 3-27 ms per canvas render,
against 105-370 ms of tile raster; reuse, drag and uncover frames cost nothing extra
(`test_labels_ride_with_the_canvas_and_stay_while_panning`; `test_ui_drag_mpy.py` still finds no
allocation in a pan frame). None of this is measured on a C706. The Python side is mostly the
per-candidate text decoding; if it shows on the device, decoding only the best-ranked 4 x cap
candidates is the first lever.

Legibility: screenshots of Oakham (day heading-up, night with a route and a waypoint, z12)
and Bristol (z13 night, z15, z17) were checked on the host at 1:1; sunlight readability of
14 px text with a 1 px halo on the C706 panel is untested.

Dense centres (London pack, 2026-12-29): at Trafalgar Square z15, 144 candidates (113 cafes
and pubs, 13 toilets, 3 drinking water, 2 bike shops, 9 major road names, 3 minor, London)
gave London, 2 drinking water, 2 toilets, 2 bike shops and one street name (Victoria
Embankment) before the symbol cap; with it (decision 261229-180439-96): London, 2 drinking
water, 2 toilets, Victoria Embankment, Shaftesbury Ave and Strand. The bike shops drop out
because water and toilets rank first in the tier. Where names are scarce the cap leaves slots
empty (Heathrow z15: 4 symbols and one street, 5 of 8); views with many symbols and few
names are rare (10 of 4,000 sampled z15 tiles of the London pack had 5 or more POIs and at
most 3 names), and rural views sampled had 0-1 candidates at all, so no map goes empty.

## Not done

- Measured device timings.
- Rotated or curved road names (the study's v2 / v3; decision 261229-172445-72 says why upright
  first); ref shields in road-number colours.
- Latin Extended-A in the label fonts (Welsh ŵ ŷ, most of Europe): names with other characters
  draw `?` for them; the builder does not report them yet.
- Fewer labels at speed (owner: not needed).
- Waypoint distances along the route (the WPTS field is reserved), a waypoint list, alerts.
- The companion app's POI management and a link protocol op for POIs.
- Labels at z18 are sparse (anchors stop getting denser at z17).

## The study (2026-12-29, before the owner's answers)

Other units (from `docs/research/compare-*.md`): Wahoo ROAM v2 has no street names; the ROAM 3
has "map layers with street names" and POIs with on-device search; Karoo shows road and place
labels with POIs on the map; the Garmin Edge 1050 ships a labelled cycle map with POI search.
How they place labels heading up is not recorded; check on a real unit if one is to hand.

Counted with pyosmium on `se.osm.pbf` (bbox -1.05,50.65 to 0.80,52.20, the extract the 87.7 MB
`gb-london.c7m` was built from): 425,865 named road ways; 9 cities, 260 towns, 1,936 villages;
729 peaks (335 with `ele`); 4,128 rivers, 917 canals, 2,509 named lakes; cafés 12,076, toilets
3,123, drinking water 1,189, bike shops 575, repair stations 161. The study estimated +7.8 MB
(+9 %) for that pack; the built packs above confirm the ratio. 16 of the 445,709 names checked
use characters beyond Latin-1.

Options the study weighed and the owner's answers settled: labels on top of the route (costs
the label pass on every frame and covers the line being followed; answer a: under), a pack-wide
string table (saves about 2 MB on SE England; answer f: not needed), `name:en` (answer d: no),
a speed rule (answer g: no). The study's 4 px occupancy bitmap became boxes plus an 8 px route
mask once the cap made per-view counts small.
