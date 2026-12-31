# Routing on the device

Routes to a destination and back onto a route, worked out on the C706 from routing packs
(`.c7n`) on the eMMC: the phone (or a long tap on the map) names a point, the device finds the
way with the rider's road preferences, shows a preview with Go / Cancel, and re-routes when the
rider leaves the route. Decisions: 261230-114000-114 (pack format), 261230-114000-115 (search
and its hard memory cap), 261230-114000-116 (cost model and the six preferences),
261230-114000-117 (destinations, re-routing, crow-flies, cues and the link operations),
261230-125500-125 (steps and ferries, format version 2) and 261230-125600-127 (the owner's
answers to this document's open questions; "Owner decisions" at the end).

**State (2026-12-30).** Built: the pack format (version 2, with steps and ferries), the
builder, the search core in C, its device binding (`c7route`, slices on the core-0 map
worker, the 1.5 MiB cap enforced), the route's geometry and junction records in C, the
Python driver and the cost model, the navigation core (destinations, re-routing, re-joining
an imported route, straight-line guidance, turn cues with banners and tones, recent
destinations, back to start), the telemetry fields, the link operations (`nav.*`) and the
screens (preview, Menu > Navigation, the map's "Route here"); measured on the host (Greater
London, the Canary Islands, the whole United Kingdom) and on the C706 ("On the C706": the
search alone, and navigation in the running app).
Published 2026-12-30: routing packs with node elevations for the United Kingdom, the Canary
Islands and South Africa, installed by Menu > Maps with their map packs ("Packs for the
device", [packs.md](packs.md)). Designed here, not built: the phone side. Not built: the
EU countries' packs, cues for imported routes.

```
OSM .pbf ──tools/routepack/build.py──▶ region.c7n ──(same host as the map packs)──▶ eMMC
   DEM pack (.c7d) ──┘ node elevations                                               │
                                                                                     ▼
 destination (phone: nav.goto, map long tap, recent) ─▶ Router (snap, search loop) ◀─┘ tiles,
                                                          │  c7route (C): A* in one block   one read
                                                          ▼  of memory, the hard cap        each
                                         Route: points, edges, names, node elevations
                                              │ summary (preview) ─▶ Go ─▶ app.nav (in memory)
                                              └ re-route: recompute, or re-join an imported route
```

| piece | file | state |
|---|---|---|
| format constants, header, the edge attr word | `src/c706/routing/fmt.py` | built |
| pack reader (directory, one read per tile) | `src/c706/routing/pack.py` | built |
| preferences -> cost table, riding time | `src/c706/routing/profile.py` | built |
| snapping, search loop, weighted retry, the route's geometry | `src/c706/routing/router.py` | built |
| preview figures: shares, climb, profile, notes | `src/c706/routing/summary.py` | built |
| search core (C), route geometry and junction records | `firmware/cmodules/c706gfx/core/c7route.[ch]`, host twin `sim/hostmods/c7route.py` | built |
| device binding (the `Router` over a PSRAM block, slices on the core-0 worker) | `firmware/cmodules/c706gfx/mod_c7route.c`, `mod_c7map.c` (`c7map_aux_run`) | built, verified on hardware 2026-12-30 |
| turn cues from the junction records | `src/c706/routing/cues.py` | built |
| the line in the matcher's plane, re-join targets | `src/c706/routing/line.py`, `rejoin.py` | built |
| Python reference of the core (tests, MicroPython gate) | `tools/routepack/pyroute.py` | built |
| builder, tag mapping, pack writer | `tools/routepack/build.py`, `tags.py`, `netwriter.py` | built |
| measurements, route pictures | `tools/routepack/bench.py`, `preview.py`; on the device `tools/route_bench.py` (the search alone) and `tools/nav_app_bench.py` (navigation in the running app) | built |
| navigation core: requests, guidance, re-routing, cues, telemetry | `src/c706/route/guide.py`, `computed.py` (the found route as the active route), `nav.py` | built |
| preview, banner, Menu > Navigation, "Route here" | `src/c706/ui/nav_ui.py`, `ui/pages/map.py`, `maps/view.py` (`extra`, `world_at`) | built |
| link ops `nav.goto`, `nav.status`, `nav.cancel`, `nav.recent`; events | `src/c706/link/engine.py`, `device.py` | built |
| phone: share sheet, link resolution, `nav.goto` | `ios/` | designed |
| tests | `tests/test_routing_*.py`, `test_nav_guide.py`, `test_ui_nav.py`, `test_link_nav.py`, `tests/mpy/test_routing_flow.py`, `test_nav_flow.py`, fixture `tests/data/routing/` | 152 + 10 tests |

## In short

- **It fits.** A city trip is found in well under the memory there is: the search works in one
  block of 1.5 MiB of PSRAM that exists only while a route is being found (3.4 MB are free
  with the map open). Of 420 random trips in London, every one up to 2 km was found, 96 % of
  those of 2-5 km, 93-95 % up to 30 km and 86 % of 30-50 km (98 %, 96-98 % and 91 % on the
  version 2 pack). A typical 10-15 km trip closes 4,000 labels and needs 270 KB. On the C706
  (verified on hardware 2026-12-30) a trip of up to 15 km across London is found, with
  everything its preview shows, in 0.3-1.9 s with nothing else running and in about three
  times that inside the running app (12.7 km: 4.4 s), where the UI loop keeps running with
  gaps of up to 0.4 s; getting back onto a route takes 0.3 s (bench).
- **The cap is hard and fails cleanly.** A search that needs more stops with "Route too long":
  no partial route, the memory given back, crow-flies guidance offered (owner, 2026-12-30).
- **What fails is not length but obstacles.** Nearly all failures cross the Thames east of
  Tower Bridge, where the crossings are foot tunnels and a ferry. Steps and ferries are in
  the pack and are used only when the rider allows them (owner, 2026-12-30: "Allow steps and
  ferries", off by default); with the switch on every random trip up to 20 km was found at
  1.5 MiB and 95-100 % of the longer ones. With it off the Greenwich foot tunnel (lifts, no
  steps) is still walked through. See "What does not work well".
- **Packs are small.** Greater London 17.9 MB (built in 28 s), Canary Islands 13.2 MB (17 s),
  the whole United Kingdom 419 MB (10 minutes on one core, 4.9 GB of RAM), South Africa
  211 MB (4.8 minutes, 3.4 GB). Estimates for the EU countries are in "Packs for the device"
  and [packs.md](packs.md).
- **Preferences are applied at search time.** Six settings, None / Less / More, and the steps
  and ferries switch; changing one needs no pack rebuild. The default keeps to ordinary roads
  and cycle lanes, uses bigger roads only where they save a lot, and stays off gravel and
  off-road.
- **Elevation for the preview comes from the routing pack** (node heights baked in from the
  DEM at build time): the climb of the 13 London trips came out within 0-14 % of a DEM
  profile along the line, with no DEM pack needed on the device.

## Routing pack format (`.c7n`, version 2)

All integers little-endian. One file per region, next to the map pack:
`<storage_root>/c706/maps/<id>.c7n`. (`.c7r` is a route, `.c7g` a ride's graph columns,
`.c7d` elevation, `.c7m` the map; `n` for network.)

### Layout

```
header (64 bytes) | metadata JSON | pad 16 | block index (nblocks x 4) | pad 16
directory (count x 16) | pad with zeros to a multiple of 512 = data_off
per tile, in directory order: graph payload | pad 4 | shape payload | pad 4
```

### Header

| off | type | field |
|---|---|---|
| 0 | 4 bytes | magic `C7NP` |
| 4 | u16 | format version = 2 (version 1, never published, had no steps or ferries and used bit 15 of the attr word for "surface assumed") |
| 6 | u16 | header length = 64 (the metadata starts here) |
| 8 | u32 | flags: bit 0 = node elevations are set (built with a DEM); bit 1 = attr bit 10 on a road means "probably unpaved" (`FLAG_SURF_GUESS`, packs built from 2026-12-30 on; decision 261230-230000-188) |
| 12 | u32 | file size |
| 16 | 4 x i32 | bounds: min lon, min lat, max lon, max lat, `round(degrees * 1e7)` |
| 32 | u32 | build time, Unix seconds |
| 36 | u8 | tile zoom (16) |
| 37 | u8 | zero |
| 38 | u16 | number of directory blocks = ceil(count / 256) |
| 40 | u32 | metadata length |
| 44 | u32 | tile count |
| 48 | u32 | block index offset |
| 52 | u32 | directory offset |
| 56 | u32 | data offset (a multiple of 512) |
| 60 | u32 | CRC-32 (zlib polynomial) of bytes 0..59; 0 = not set |

The **block index** holds the u32 key of the first entry of each 256-entry directory block
(kept in RAM: 13 KB for the United Kingdom). A **directory entry** (16 bytes) is `u32 key,
u32 offset from data_off, u32 graph length, u32 shape length`; the shape payload follows the
graph payload's padding. Keys are Morton codes of the tile's x and y at the tile zoom, as in
the map pack, entries sorted by key, payloads in the same order. The reader loads the whole
directory while it fits 256 KB (`DIR_RAM_BYTES`: London 167 KB), else reads 4 KB blocks into
8 slots (the United Kingdom: 13 MB of directory in 3,237 blocks; a search stays inside a few
blocks because Morton order is local).

Metadata: UTF-8 JSON, keys sorted, no spaces, as the map pack's: `attribution`, `licence`
(`ODbL-1.0`), `licence_url`, `built`, `id`, `name`, `source`, `tool` (`c706-routepack 3`;
2 before the per-country rules), `version`, `zoom`, `elevation` (0 / 1), `nodes`, `edges`,
and from `c706-routepack 3` on `country` (the speed rules it was built with),
`elevation_attribution` (the elevation pack's notice, when built with one) and `margin`
(the neighbours' extracts its margin came from, "Margins").

### Tiles

Tiles are web-mercator tiles at **zoom 16** (about 380 m wide in London, 540 m in the
Canaries), the same grid as the map's zoom-15 tiles halved. A node belongs to the tile it lies
in. Positions inside a tile are **Z21 units** (the map's world units, `c706.maps.proj`: 4.6 cm
in London): 13 bits at zoom 16. (The format allows zoom 10-16; below 14 a local unit is
`1 << (14 - zoom)` Z21 units, so positions always fit 15 bits.)

**Graph payload** (what the search reads; fixed-width records, used in place):

```
0  u8  version (1)        1  u8  flags (bit 0: elevations)
2  u16 nodes N            4  u16 edge records E        6  u16 ext entries X
8  nodes  (N + 1) x 8     the last is a sentinel carrying first_edge = E
   edges  E x 8
   ext    X x 12
```

| record | fields |
|---|---|
| node (8) | `u16 x` (bits 0-14 position, bit 15: traffic signals), `u16 y` (bit 15: a barrier that slows a bicycle), `u16 first_edge` (the node's records are `first_edge .. next node's first_edge`, at most 31), `i16 elevation` in m (-32768: unknown) |
| edge (8) | `u16 target` (a node of this tile, or bit 15 set: an index into the ext table), `u16 length` in dm (at most 6553 m: the builder puts a node into longer runs), `u16 attr` (below), `u16 shape` (index into the tile's shapes; bit 15: the shape is stored from the target's end) |
| ext (12) | `i8 dx, i8 dy` (the target's tile relative to this one), `u16 node` (its index there), `u16 x, u16 y, i16 elevation` (a copy of that node's, flag bits included), `u16 0` |

Every way segment between two nodes is **two records**, one at each end, each with the
direction bits as seen from its own node, so one tile answers both "where can I go from here"
and "who can reach me". **Cross-tile edges** point at an ext entry instead of a node. The
entry carries the target's position, so the search can label a node in a tile it has not read
(the heuristic needs the position) and reads that tile only when the node is expanded: tiles
that a search only touches at their edge are never read.

**The attr word.** Bits 0-11 are the **cost index** (the search looks the edge's factor up in
a 4096-entry table built from the rider's settings; "Cost model"):

| bits | field | values |
|---|---|---|
| 0-3 | class | 0 trunk, 1 primary, 2 secondary, 3 tertiary, 4 unclassified, 5 residential, 6 living street, 7 service, 8 pedestrian street where cycling is allowed, 9 track, 10 cycleway (or a path designated for cycling), 11 path where cycling is allowed, 12 bridleway, 13 walked (the bicycle is pushed), 14 steps (the bicycle is carried), 15 a ferry that takes bicycles |
| 4-5 | traffic | 0 quiet, 1 ordinary, 2 main, 3 big (roads only; "OSM tag mapping") |
| 6-7 | cycle infrastructure on a road | 0 none, 1 shared lane or bus lane, 2 painted lane, 3 separated track |
| 8-9 | surface | 0 paved, 1 paved but rough (setts, cobbles), 2 gravel (unpaved, firm), 3 off-road (unpaved, soft or rough) |
| 10 | tow path | beside a canal, or tagged or named as one |
| 11 | cycle route | part of a signed cycle route |
| 12 | forward | riding from this node to the target is allowed |
| 13 | backward | riding from the target to this node is allowed |
| 14 | roundabout | for turn cues |
| 15 | limited | the edge lies in a piece of the network that only steps or a ferry join to the rest (a footbridge deck between two stairs, a jetty): with steps and ferries not allowed the search cannot reach it, so snapping passes it over |

**Shape payload** (read for snapping and for the found route's geometry, never by the
search):

```
varint names | (varint length | UTF-8)*names            street names of the tile, index from 1
varint shapes | (varint body length | body)*shapes
body := varint name (0: none) | varint points | (zigzag dx, zigzag dy)*points
```

A shape holds the points between an edge's two nodes (the nodes themselves are not repeated),
as deltas in local units from the node of the record that owns it; shapes are stored in the
order of the records that own them. The two records of a segment inside one tile share a
shape (the second has bit 15 of `shape` set and reads it backwards); a cross-tile segment has
a copy in each tile, so a tile never needs another to draw its edges. Shapes are simplified
(Douglas-Peucker, 1.5 m); lengths are measured before that. Names are the way's `name`,
abbreviated as on the map ("Mare St"), else its `ref` ("A10"); 40 bytes at most.

**Elevation.** With `--dem region.c7d` the builder looks every node up in the DEM pack
(`c706.dem`, bilinear, whole metres). 2 bytes per node, already in the record. What it is used
for is in "Elevation and the preview profile".

### Tile size (measured)

Greater London built at three tile zooms (format version 1), three trips searched in 1.5 MiB
(cache 937 KB, weight 1.5):

| tile zoom | pack | tiles | largest graph payload | King's Cross to Cutty Sark: reads / KB | Stratford to Battersea | Bromley South to High Barnet |
|---|---|---|---|---|---|---|
| 14 | 15.5 MB | 804 | 97.8 KB (4,005 nodes) | 22 / 900 | 41 / 1,780 (23 dropped and read again) | 56 / 1,427 (21 dropped) |
| 15 | 16.1 MB | 2,975 | 44.7 KB | 63 / 692 | 64 / 753 | 168 / 1,165 (36 dropped) |
| **16** | 17.6 MB | 10,713 | 18.5 KB (761 nodes) | 207 / 609 | 194 / 618 | 516 / 946 (none dropped) |

A search must hold nearly every tile it has touched (its open nodes are spread over the whole
searched area, not a thin ring), so the bytes a tile drags in beyond the nodes the search
wanted count against the cap. Zoom 16 reads a third less than zoom 14 and never had to read a
tile twice; it costs 14 % more pack and more, smaller reads. Memory is the scarce thing, so
zoom 16.

## OSM tag mapping (`tools/routepack/tags.py`)

`classify(tags, rules=...)` gives the attr word or nothing (the way is not stored). Access
is written for the United Kingdom and Spain. Speed limits are read per country
(`tools/routepack/countries.py`, "Per-country defaults" below; decision
261230-230000-187), and the surface of a road without a tag is guessed from the tagged roads
around it ("Surface"; decision 261230-230000-188). South Africa was checked after its first
pack ([packs.md](packs.md), "South Africa"): those two rules are the answer to what fitted
it less well than the United Kingdom.

**Forbidden, never stored:** `highway=motorway`, `motorway_link`; `motorroad=yes`;
`bicycle=no` or `use_sidepath` on a road of tertiary class or above (the A40, the Blackwall
Tunnel); `access` / `vehicle` = `no`, `private`, `customers`, `delivery`, `agricultural`,
`forestry`, `military` without a `bicycle` or `foot` tag that opens it; `construction`,
`proposed`, `platform`, `raceway`, `corridor`, `elevator` (as a way) and the like; `area=yes`
except a pedestrian square; `indoor=yes`, `footway=sidewalk` and `footway=crossing` without a
tag that says what a bicycle does there (`bicycle=yes`, `dismount` ...); paths with a
`sac_scale` beyond `hiking`; service ways `drive-through`.

**Steps and ferries** (owner, 2026-12-30; decision 261230-125500-125) are stored as classes of
their own and used only when the rider allows them ("Cost model"):

- `highway=steps`: class 14, both directions, unless `access` or `foot` closes them or
  `bicycle=no`. London: 24 km of steps.
- `route=ferry` ways (`classify_ferry`): class 15, both directions, when the ferry says it
  takes bicycles (`bicycle=yes`, `designated`, `dismount` ...) or says nothing about bicycles
  and carries vehicles (`motor_vehicle`, `motorcar` or `vehicle` = yes). A passenger boat that
  does not mention bicycles is left out (most Thames river bus legs). London: 17 ferry ways,
  41 km, among them the Woolwich Free Ferry (`bicycle=yes`, `motor_vehicle=yes`) and the
  Hammerton's, Hampton and Canary Wharf to Rotherhithe ferries.
- **The ways to a ferry:** a footway, path, pedestrian way or pier (`man_made=pier` without a
  `highway` tag) that touches a stored ferry and that the rules above leave out is kept as a
  walked way (`classify_connector`), so the ferry can be reached; not when `bicycle=no` or the
  way is private.
- `bicycle=dismount` makes a way walked whatever `foot` says: the cycle ramps onto the
  Woolwich ferry are `highway=cycleway`, `foot=no`, `bicycle=dismount`.
- **What joins the rest:** an `indoor=yes` way is stored when it carries a bicycle tag (the
  lift halls of the Greenwich foot tunnel are `indoor=yes`, `bicycle=dismount`); a pedestrian
  square (`highway=pedestrian`, `area=yes`) is stored as its outline, so the ways that end on
  it stay joined (that tunnel's north entrance opens onto one); a crossing or pavement tagged
  `bicycle=dismount` is walked. With these the Greenwich foot tunnel is walked end to end by
  its lifts (nodes, no steps): Cutty Sark to Island Gardens is 0.7 km, 550 m of it on foot,
  with the switch off.

**Access** is read from `bicycle`, then `vehicle`, then `access` (`yes`, `designated`,
`permissive`, `destination`, `official` open a way; `motor_vehicle` is ignored). **UK rights
of way** win over the highway type: `designation=public_bridleway`, `restricted_byway`,
`byway_open_to_all_traffic` make any way legal to ride; `highway=bridleway` is ridable by
default (it is in England and Wales).

| OSM | class | notes |
|---|---|---|
| `trunk`, `primary`, `secondary`, `tertiary` and their `_link`s | 0-3 | |
| `unclassified`, `road` | 4 | |
| `residential`, `living_street`, `service` | 5, 6, 7 | |
| `cycleway`; `footway` / `path` / `pedestrian` with `bicycle=designated` | 10 | |
| `footway` / `path` with `bicycle=yes` / `permissive` | 11 | |
| `pedestrian` with `bicycle=yes` | 8 | |
| `track` | 9 | |
| `bridleway` | 12 | |
| `bicycle=dismount` on anything; `pedestrian` without a cycling tag; a road closed to vehicles but open on foot | 13 walked | either direction |
| `footway` / `path` that says nothing about bicycles | not stored | `--walk all` keeps them as walked (below) |

**Walked ways.** In the UK cycling on a plain footway is not allowed, and most of them are
pavements and park paths. Keeping every one as a walked edge (`--walk all`) made the London
pack 24.1 MB instead of 17.6 MB with 38 % more nodes (measured on format version 1), and most
of the same trips needed 15-100 % more memory (Stratford to Battersea: 1,769 KB instead of
900 KB; King's Cross to Cutty Sark 1,219 against 885); the routes change little (walked edges
cost 5 times their length). Default: `--walk tagged`, only ways that say a bicycle is walked
there. The owner confirmed it (2026-12-30): plain footways stay out unless tagged as allowed
for bikes.

**Big roads by speed limit and lanes** (owner, 2026-12-30), for trunk, primary and
secondary; the speed lines are the pack's country's (decision 261230-230000-187; United
Kingdom values first):

| | traffic level |
|---|---|
| 2 or more lanes each way and above "slow"; 3 or more lanes each way at any limit | 3 big |
| "big" and faster on a trunk or primary road: 1.25 times the town limit (40 mph, 60 km/h, in the United Kingdom; 62 km/h where towns are at 50; 75 in South Africa) | 3 big |
| trunk road without a speed or lane tag | 3 big |
| "slow" or below, one lane each way: 0.69 times the town limit (20 mph; 34 km/h; 41 in South Africa) | 1 ordinary |
| "slow" or below, two lanes each way | 2 main |
| anything else (30 mph single carriageway; a secondary road at any limit with one lane each way; no tags on primary / secondary) | 2 main |

Tertiary is 1 (2 from 0.825 times the rural limit: 50 mph, 80 km/h, in the United Kingdom),
unclassified 1, residential 0 (1 from the "big" line), living street and service 0.
Limits: `maxspeed` in mph ("30 mph") or km/h (a bare number), or a word
(`maxspeed=DE:urban`), else a word in `maxspeed:type`, `source:maxspeed`, `zone:maxspeed`
or `zone:traffic` (`GB:nsl_single` 60 mph, `GB:nsl_dual` 70, `GB:zone20`, `ES:urban` 50
km/h, `DE:rural` 100, `FR:zone30`, `DE:30`, `ZA:urban` 60 ...). A road that names no limit
has none: its class decides (an untagged rural A road in the United Kingdom stays "main").
Lanes each way: `lanes` on a one-way, else `lanes:forward` / `lanes:backward`, else half of
`lanes`.

### Per-country defaults (`tools/routepack/countries.py`)

km/h; "words" are the part after `XX:` the builder reads besides `urban` and `rural`;
the lines are rounded down. Sources: the OpenStreetMap wiki, "Key:maxspeed" (its table of
implicit values, edited 2026-12-28), "Key:maxspeed:type" (2026-11-07) and "Default speed
limits", read 2026-12-30; for the countries that table does not list, the road traffic act
named. The table was written from these, not copied from any program.

| country | town | rural | other words | big | slow | tertiary main | source |
|---|---|---|---|---|---|---|---|
| United Kingdom `gb` | 48 (30 mph) | 97 (60 mph) | `GB:` words only as before: nsl_single 97, nsl_dual 113, nsl_restricted 48, motorway 113, zone20 32, zone30 48 | 60 | 33 | 80 | OSM wiki |
| Austria `at` | 50 | 100 | trunk 100, motorway 130, bicycle_road 30, living_street 7 | 62 | 34 | 82 | OSM wiki |
| Belgium `be` | 50 | 90 (Wallonia; Flanders 70, `BE-VLG:rural`; Brussels town 30, `BE-BRU:urban`) | trunk 120, motorway 120, living_street 20, cyclestreet 30, zone30 | 62 | 34 | 74 | OSM wiki |
| Bulgaria `bg` | 50 | 90 | trunk 120, motorway 140, living_street 20 | 62 | 34 | 74 | OSM wiki |
| Croatia `hr` | 50 | 90 | trunk 110, motorway 130 | 62 | 34 | 74 | Zakon o sigurnosti prometa na cestama, art. 53 |
| Cyprus `cy` | 50 | 80 | motorway 100 | 62 | 34 | 66 | Motor Vehicles and Road Traffic (speed limits) regulations |
| Czech Republic `cz` | 50 | 90 | trunk 110, motorway 130, living_street 20, pedestrian_zone 20, urban_motorway 80, urban_trunk 80 | 62 | 34 | 74 | OSM wiki |
| Denmark `dk` | 50 | 80 | motorway 130 | 62 | 34 | 66 | OSM wiki |
| Estonia `ee` | 50 | 90 | | 62 | 34 | 74 | OSM wiki |
| Finland `fi` | 50 | 80 | living_street 20 | 62 | 34 | 66 | OSM wiki |
| France `fr` | 50 | 80 | motorway 130, zone30 | 62 | 34 | 66 | OSM wiki |
| Germany `de` | 50 | 100 | living_street 7 (walking pace), bicycle_road 30, zone30 | 62 | 34 | 82 | OSM wiki |
| Greece `gr` | 50 | 90 | trunk 110, motorway 130, living_street 20 | 62 | 34 | 74 | OSM wiki |
| Hungary `hu` | 50 | 90 | trunk 110, motorway 130, living_street 20 | 62 | 34 | 74 | OSM wiki |
| Ireland `ie` | 50 | 80 (regional roads) | national 100, motorway 120, local 60 (local rural roads since 2025-02-07) | 62 | 34 | 66 | Road Traffic Act 2004 part 4, Road Traffic and Roads Act 2023 |
| Italy `it` | 50 | 90 | trunk 110, motorway 130 | 62 | 34 | 74 | OSM wiki |
| Latvia `lv` | 50 | 90 | | 62 | 34 | 74 | Ceļu satiksmes noteikumi |
| Lithuania `lt` | 50 | 90 | | 62 | 34 | 74 | OSM wiki |
| Luxembourg `lu` | 50 | 90 | motorway 130 | 62 | 34 | 74 | Code de la route, art. 139 |
| Malta `mt` | 50 | 80 | | 62 | 34 | 66 | Traffic Regulation Ordinance |
| Netherlands `nl` | 50 | 80 | trunk 100 (autoweg), motorway 130, living_street 15 (erf) | 62 | 34 | 66 | RVV 1990, art. 20-22 |
| Poland `pl` | 50 | 90 | trunk 100, motorway 140, living_street 20 | 62 | 34 | 74 | Prawo o ruchu drogowym, art. 20 |
| Portugal `pt` | 50 | 90 | trunk 100, motorway 120 | 62 | 34 | 74 | OSM wiki |
| Romania `ro` | 50 | 90 | trunk 100, motorway 130 | 62 | 34 | 74 | OSM wiki |
| Slovakia `sk` | 50 | 90 | trunk 90, motorway 130, living_street 20, motorway_urban 90 | 62 | 34 | 74 | OSM wiki |
| Slovenia `si` | 50 | 90 | trunk 110, motorway 130 | 62 | 34 | 74 | OSM wiki |
| Spain `es`, the Canaries `es-canarias` | 50 | 90 | the `ES:` words as before: trunk 100, motorway 120, zone30, zone20, living_street 20 | 62 | 34 | 74 | OSM wiki |
| Sweden `se` | 50 | 70 | | 62 | 34 | 57 | OSM wiki |
| South Africa `za` | 60 | 100 | motorway 120 | 75 | 41 | 82 | OSM wiki |
| Lesotho `ls`, Eswatini `sz` | 50 / 60 | 80 | | (in the `za` pack: South Africa's lines) | | | Road Traffic Acts, **not verified** |

A `XX:` prefix with a number (`DE:30`, `FR:zone30`) gives that number for the countries of
the table, not for `GB:`.

How much rests on tags and how much on the class default (km of way):

| | Greater London | Cumbria | Canary Islands |
|---|---|---|---|
| trunk: big / main / ordinary (share set by tags) | 619 / 177 / 87 (98 %) | 611 / 36 / 5 (100 %) | 299 / 30 / 0 (85 %) |
| primary | 252 / 683 / 473 (93 %) | 393 / 92 / 8 (100 %) | 552 / 1,050 / 15 (55 %) |
| secondary | 11 / 224 / 304 (92 %) | 1 / 590 / 9 (100 %) | 110 / 1,758 / 57 (47 %) |
| tertiary: main / ordinary | 20 / 1,582 (77 %) | 519 / 672 (63 %) | 13 / 1,518 (32 %) |

In London a third of the primary roads (473 km) are 20 mph single carriageways and count as
ordinary roads, which is what the owner wanted from this rule. In the countryside it has a
side: every A road at the national limit is "big" (Cumbria: 393 of 493 km of primary), so the
default prefers lanes and B roads there. In the Canaries half the main roads carry no limit
and fall to the class default ("main").

**One-way.** `oneway=yes` / `-1`, and roundabouts without the tag; lifted for bicycles by
`oneway:bicycle=no`, `cycleway[:left|:right|:both]=opposite*`, `cycleway:*:oneway=-1`. Walked
edges go both ways. Turn restrictions are not read ("Not done").

**Cycle infrastructure on a road:** `cycleway`, `:left`, `:right`, `:both` = `track` (3),
`lane` (2), `share_busway` / `shared_lane` (1); `bicycle_road=yes` is 3. `separate` is 0 (the
cycleway is its own way).

**Surface** (owner, 2026-12-30: gravel and off-road are their own preferences):

| group | `surface` values | without a `surface` tag |
|---|---|---|
| paved | paved, asphalt, concrete, paving_stones, chipseal, bricks, metal ... | |
| rough | sett, cobblestone, unhewn_cobblestone, wood, metal_grid, grass_paver | |
| gravel | unpaved, compacted, fine_gravel, gravel, pebblestone, hardcore ... | `tracktype` grade1, grade2 |
| off-road | ground, dirt, earth, grass, mud, sand, woodchips, rock ... | `tracktype` grade3-5; any way with `mtb:scale` above 0 |

`smoothness` bad / very_bad moves a way one group down (paved to rough, gravel to off-road);
horrible and worse is off-road. **No tag at all:** roads, cycleways, pedestrian streets and
walked ways are assumed paved; **tracks and bridleways off-road** (owner, 2026-12-30: they
stay off-road); **paths gravel**. **Probably unpaved** (decision 261230-230000-188): a
residential, unclassified or tertiary road without a tag is marked (attr bit 10, header
flag bit 1) when more than half of the tagged length of its class around its first point
is unpaved: in its zoom-11 cell (about 20 km) when that holds 20 km of tagged road of the
class, else its zoom-8 cell (about 150 km), else the pack. It stays "paved" in the shares
and costs by the gravel setting ("Cost model"). South Africa: 152,900 of the 189,000 km
without a tag are marked, none in the suburbs of Cape Town, Johannesburg, Pretoria and
Durban (Soweto: 78 of 1,447 km), most in villages; the United Kingdom 141 km (the published
pack has no flag: it routes as before). The builder's statistics (`--stats`, "km") say how much
rests on the assumption; it is not in the pack. How much (km; "assumed" in brackets with what
was assumed; measured on format version 1):

| | Greater London | Cumbria (rural) | Canary Islands |
|---|---|---|---|
| roads (trunk .. residential) | 15,744 (42 % assumed paved) | 8,163 (71 %) | 14,651 (43 %) |
| service | 4,862 (79 % paved) | 2,763 (86 %) | 3,276 (76 %) |
| cycleways | 1,470: 1,273 paved, 106 gravel, 21 off-road tagged (4 % assumed paved) | 260 (21 %) | 216 (23 %) |
| paths (cycling allowed) | 456: 228 paved, 36 gravel, 68 off-road tagged (27 %, 122 km, assumed gravel) | 87 (52 %) | 258 (18 %) |
| tracks | 393: 17 paved, 62 gravel, 75 off-road tagged (61 %, 238 km, assumed off-road) | 3,429: 496 gravel, 440 off-road tagged (71 %, 2,452 km, assumed off-road) | 11,256: 3,605 gravel, 4,585 off-road tagged (24 %, 2,678 km) |
| bridleways | 193 (36 % assumed off-road) | 1,436 (66 %, 951 km) | 0 |
| tow paths | 139: 82 paved, 25 gravel, 12 off-road tagged (12 % assumed) | 2 | 13 |

So in town little rests on assumptions where it matters (cycleways and tow paths are tagged);
in the countryside most tracks and bridleways are "off-road" only because nothing says
otherwise, which is the safe side for a road bike and wrong for some good farm tracks.

**Tow paths** (bit 10 on path classes; on roads it is "probably unpaved", and
`towpath=yes` on a road is not read): `towpath=yes`, a name with "towpath", "tow path",
"canal path" or "canal walk", or a cycleway / path / track / bridleway / walked way with at
least 60 % of
its points within about 25-50 m of a `waterway=canal` centre line (a grid of 24 m cells
around the canal). London: 139 km.

**Cycle routes** (bit 11): member ways of `route=bicycle` relations, and `lcn` / `rcn` /
`ncn` = `yes`.

**Nodes:** `highway=traffic_signals` or `crossing=traffic_signals` set the signal bit;
`barrier` = gate, lift_gate, cycle_barrier, cattle_grid ... the barrier bit; stile,
kissing_gate, turnstile, a barrier with `access=private` ... (without `bicycle=yes` or
`foot=yes`) **block**: the ways end there on both sides. Bollards are nothing.

**Canary Islands.** Limits are km/h; `ES:` speed types are read. Autopistas are
`highway=motorway` (forbidden); `trunk` roads are stored and are "big". Half the network's km
are tracks (11,256 of 29,980 km), a third of those tagged off-road: with the default the
search stays on paved roads there. The pack has 9 ferry ways (73 km, the lines between the
islands among them: a search with the switch on reaches another island only where the memory
cap allows it) and 83 km of steps.

## Builder (`tools/routepack/build.py`)

```
.venv/bin/python tools/routepack/build.py greater-london-latest.osm.pbf -o gb-london.c7n \
    --id gb-london --name "Greater London" [--dem gb-london.c7d] [--zoom 16] \
    [--walk tagged|all|none] [--bbox minlon,minlat,maxlon,maxlat] \
    [--version 2026-12-30] [--built UNIX] [--stats stats.json] [--min-piece 200] \
    [--entry gb-london.json --url gb-london.c7n] \
    [--country gb] [--margin de-from-fr.osm.pbf ...] [--no-surface-guess]
# a country from the part extracts the map pack is built from (maps.md, "Country packs"):
.venv/bin/python tools/routepack/build.py --parts work/gb -o gb.c7n --id gb \
    --name "United Kingdom" [--dem gb.c7d] ...
```

Needs `osmium` (pyosmium, in `.venv`, as the map builder); only `read_osm()` uses it.

- **One extract per pack** (a country's `.osm.pbf` from Geofabrik) is the plain case: the
  whole United Kingdom builds in one process. The published packs are built this way, with
  `--bbox` set to the map pack's box and `--dem` to the entry's elevation pack (decision
  261230-160500-147).
- **`--parts DIR`** reads the directory `tools/mappack/regions.py plan` makes (`plan.json` and
  the zoom-8 part extracts cut with `osmium extract -s smart`) one part at a time, so the
  node locations of only one part are in memory. The parts overlap by a margin and hold their
  ways whole; a way is taken from the part whose tile holds its first node, and from no
  other. Greater London cut into 4 parts gives the same pack as the single extract (443,805
  nodes, 519,170 edges, 17,897,060 bytes). For a country it gains little: the United Kingdom
  from its 135 parts took 10.6 min and 4.7 GB against 10.0 min and 4.9 GB from the extract
  (the graph fills the memory, not the node locations), and the pack differs from the
  `--bbox` build: 651 more nodes (ways are not cut at the box) and four ferry ways fewer
  (222 against 226).
- **`--entry FILE`** adds a `"net"` object to the region's catalogue entry JSON (the file
  `tools/mappack/build.py --entry` writes and `tools/dem/build.py --entry` adds `"dem"` to):
  `{"format": 2, "version", "size", "sha256", "url", "built", "elevation"}`. **The device does
  not read `"net"`,** and the published catalogue does not use it: it lists the routing pack
  among the files of its country's entry, with `"dir": "c706/maps"`, which
  `tools/mappack/mkcatalog.py scan --extra .c7n=routing:c706/maps` writes
  ([map-install.md](map-install.md), "Hosting"). The installer downloads it with the map
  pack and puts it beside it; the next search finds it, without a restart.

1. **Read** (four passes over the extract): `route=bicycle` relations (their way ids);
   tagged nodes (signals, barriers); the nodes of the ferries that take bicycles; ways with
   `highway`, `waterway=canal`, `route=ferry` or `man_made=pier`, with node positions as Z21
   units. `--bbox` keeps the parts of ways inside it. Then each `--margin` file the same
   way, keeping only the ways near the country's own ("Margins").
2. **Classify** each way (`tags.classify`, `classify_ferry`, `classify_connector`) by the
   rules of `--country` (default: the id up to its first "-"; `countries.py`), mark tow
   paths, then the roads probably unpaved (`Raw.mark_surface_guess`; `--no-surface-guess`
   leaves them out and the header flag clear, for comparisons).
3. **Cut into edges** at every node used twice (a junction or a crossing of two ways), at
   signal and barrier nodes, and every 5 km of a run without one; a loop back to its own
   start gets a node half way. A blocking barrier gives each way end its own node.
4. **Drop what cannot be reached and left:** strongly connected pieces (one-way directions
   counted; iterative Tarjan) with fewer than 200 nodes and less than 5 km of way. These are
   private estates behind gates, car parks with one-way exits onto forbidden roads, footpath
   scraps: a destination snapped there could not be routed to, and without them it snaps to
   the nearest way that can. London: 35,618 nodes of 479,423 (7.4 %; the pedestrian squares
   and walked crossings added many scraps). Islands keep their networks. Then **mark what
   only steps or a ferry join to the rest** (attr bit 15): the pieces that are that small
   once steps and ferries are left out. London: 289 edges; the Canaries 466.
5. **Elevation** per node from the DEM pack (`--dem`), looked up in rows of cells the size
   of a DEM tile rather than in graph order (2026-12-30: graph order decoded a DEM tile for
   nearly every node, 19 of the United Kingdom's 26 minutes; the same bytes in 10 minutes).
6. **Tiles:** nodes by tile, sorted by (y, x) inside it; records per node sorted by target;
   shapes simplified and delta-coded; names per tile.
7. **Write** (`netwriter.py`): tiles in Morton order.

Everything is held in flat arrays (`array`), not objects: the whole United Kingdom builds in
one process. The build is deterministic (the same bytes for the same input and arguments).

### Margins (`tools/routepack/margin.py`; decision 261230-230000-190)

A country's extract stops at its border. To find a trip across it in one pack the builder
takes a margin of the neighbours' roads:

```
.venv/bin/python tools/routepack/margin.py plan countries.json --out margin/ [--km 12]
osmium extract -c margin/margin-fr.json -s complete_ways france-261229.osm.pbf   # per neighbour
.venv/bin/python tools/routepack/build.py germany-261229.osm.pbf ... \
    --margin margin/de-from-fr.osm.pbf --margin margin/de-from-nl.osm.pbf ...
```

`countries.json` names each country's Geofabrik boundary polygon (`<extract>.poly`), extract
and box. The plan finds, for each country, the cells of 0.05 degrees within 12 km of its
outline that lie inside a neighbour's polygon and writes one box per pair of countries,
grouped by neighbour into one osmium config, so each extract is read once for all the
countries around it. The builder keeps of a margin file the ways whose first point lies in
a zoom-12 cell (about 6 km at 50 degrees) holding or touching a point of the country's own
ways, and not the ways the country's extract has itself (by OSM way id). Only the EU
extracts are at hand: the borders with Switzerland, Norway, the non-EU Balkans, Ukraine,
Belarus, Russia and the microstates have no margin.

**Licence.** A routing pack is a database derived from OpenStreetMap: © OpenStreetMap
contributors, ODbL 1.0. Publishing a pack (the R2 bucket) is distributing a derivative
database, so the pack must be offered under the ODbL too (share-alike, section 4.4) with the
attribution, and the way it was made must be available: this builder and its tag tables are in
the repository, which covers that. The metadata carries `attribution`, `licence` and
`licence_url`, and the device shows them with the map's notices
(`c706.maps.catalog.notices`). Routes computed from it are "produced works" and only need the
attribution. Node elevations add the Copernicus DEM notice ([dem.md](dem.md)).

## Search (`c7route.c`, `c706.routing.router`)

### The algorithm

A* from the start to the destination over the tile graph, with these particulars:

- **Start and end are points on edges.** `Router.snap(x, y)` finds the nearest edge in the
  point's tile (and the neighbours it is within 250 m of; then all eight; then the ring two
  tiles out, about 750 m) with one pass over the tile's edges and shapes in C. A search
  starts from the snapped edge's two end nodes with the cost of riding there (one end only on
  a one-way), and may end at either end node of the destination's edge with the cost still to
  ride. Both ends on the same edge: ridden along it, no search. The two snapped edges cost
  at most 4 times their length, whatever the settings, so a destination on an avoided road
  does not make the search flood the neighbourhood.
- **Several targets, each with a cost still to pay** (at most 64): this is what re-joining a
  route needs ("Re-routing"; `c706.routing.rejoin.targets`). The search ends when the cheapest
  label left cannot beat the best target reached. `Router.snap(x, y, near_m, wide=False)`
  snaps such a target with one tile read (the point is known to lie on the network).
- **Heuristic:** the straight-line distance to the aim point times the cheapest factor in the
  table (1.0), in integer arithmetic: the larger of the projections of (dx, dy) on 0, 22.5
  and 45 degrees, never more than the true length and at most 1.9 % less, scaled by metres
  per unit at the highest latitude of the search (plus 0.3 degrees), so it never
  overestimates.
- **Weighted** (decision 261230-114000-115): the heuristic is multiplied by 1.5. The route
  found then costs at most 1.5 times the cheapest by the rider's settings; measured, 1.3-2.1 %
  more at the median and 10 % at worst over 240 random trips, for 3 to 14 times fewer labels
  on the named trips ("The weight", under "Measured"). Without the weight a 10-15 km trip
  across London needs 2.1-2.5 MB, with it 0.6-0.9 MB.
- **Costs** are integers in dm of plain riding: `length_dm * factor / 64` from the table, plus
  30 m at a node with signals and 20 m at a slowing barrier. Elevation is not in the cost
  ("Elevation").
- Turn restrictions and turn costs are not modelled ("Not done").
- **Progress** (`Router.progress`, 0-100): the share of the first closed label's distance to
  the aim point that the nearest closed label has covered. The "Finding route" screen and
  `nav.status` show it.

### The route's points and junctions (`c7route_trace`)

The search gives the path as nodes with the ordinal of the edge taken from each. `Router`
turns it into a `Route` with one C call per run of path nodes in a tile
(`c7route.trace(graph, shape, path, ...)`, decision 261230-132500-126):

- the points of every edge taken, appended to one `array('i')` of world (x, y) units (the
  first and last edges are cut at the snapped points in Python: two edges);
- a record of 10 ints per node: its elevation, the attr word, length and name index of the
  edge taken, the index of its point, the **turn** there in whole degrees (the way in over
  its last 15 m against the way out over its first 15 m; right positive), the number of
  **other exits** a bicycle could take (ridden ways it may enter, not the way back, not a
  driveway unless the route is on one), the exit **nearest to straight ahead** and the one
  **nearest to the exit taken** as signed angles, and the exits there that **leave a
  roundabout**. Bearings come from an integer arctangent (0.3 degrees).
- The search's last node gets the destination's edge as its way out, so the turn onto the
  destination's street is a junction like any other.

`c706.routing.cues` makes the turn cues from the records ("Turn cues"); names are fetched
from the tile's shape payload by index (`c7route.name`), once per name. The Python reference
(`tools/routepack/pyroute.py`) implements `trace`, `bearing` and `name` with the same
integers; the tests compare the two on random networks and on the Oakham pack.

`c706.routing.line.geometry(pts)` puts the points into the route matcher's local metric plane
(metres east and north of the first point, as `route.geo.Local` puts the rider's fixes) and
gives the metres along the line: east is linear in world x, north is integrated per segment
with the cosine of the latitude at its middle, so no whole latitude goes through a 32-bit
float (within 0.15 m of the direct projection over 5 km).

### Memory model: one block, a hard cap

`c7route_init(mem, mem_bytes, cache_bytes, max_tiles, heap_pct, zoom)` lays everything out in
the block it is given and allocates nothing afterwards. On the device the block is a
`c7rt.Buffer` in PSRAM, made when a search starts and freed when it ends.

| part | size | at 1.5 MiB |
|---|---|---|
| context | 0.7 KB | |
| tile table: one entry per different tile a search names | 22 bytes per tile (16 + hash and order slots) | 1,920 tiles, 41 KB |
| tile cache: graph payloads as read from the file, used in place | `cache_bytes`, 5/8 of the block | 983 KB |
| open heap: `u32 f, u32 slot` | 8 bytes per entry, 15 per 100 label slots | 6,200 entries, 49 KB |
| label table: open addressing, `u32 key, u32 cost, u32 parent` | 12 bytes per slot, filled to 3/4: **16 bytes per labelled node** | 41,400 slots, 31,100 labels, 485 KB |

- A **label** is a node the search has reached: key = tile number in this search (17 bits) and
  node index (15 bits); the parent word holds the parent's slot (22 bits), which of its edges
  was taken (5 bits; hence at most 31 edges per node) and the closed flag. The path is read
  back from the parents; the edges' geometry and names come from the shape payloads
  afterwards.
- **Tiles are read one at a time, when needed.** The core never reads a file. `c7route_run`
  returns `NEED_TILE` when the label it is about to expand lies in a tile that is not in the
  cache; the driver reads that tile (one read: `NetPack.graph`), hands it over
  (`tile_put`) and calls `run` again. The cache keeps payloads in a gap-fitted arena and drops
  the least recently used tile when there is no room; a dropped tile is read again if the
  search comes back to it.
- **What a search costs:** measured over the London trips, 50-85 bytes of the block per
  closed label (50-60 for the searches that come near the cap): 17 of labels and heap, the
  rest tile cache (a tile is read whole, 30 bytes per node, for the nodes the search wanted
  from it). That ratio is why 5/8 of the block is cache.
- **At the cap** (label table full, heap full, more tiles than the table holds, or a tile
  larger than the cache): `C7ROUTE_CAP`. The driver then tries once more with the weight
  2.5 (5-24 % costlier routes on the trips measured, for a fifth to a twentieth of the
  memory); when that fails too it raises
  `RouteError("too_long")`. Nothing of a failed search is kept: `Router.result` is `None`,
  the driver drops its tiles, and `Router.close()` frees the block. Tested
  (`test_cap_fails_cleanly_and_releases_memory`, `test_every_cap_is_checked`,
  `test_weighted_retry_before_giving_up`), with guard bytes after the block on the host to
  show the core never writes outside it.

### Native module `c7route`

Device and unix port: `firmware/cmodules/c706gfx/mod_c7route.c`. Host: `sim/hostmods/c7route.py`
(ctypes over `libc706gfx.so`), the same API without the cap.

```
c7route.MEM_MAX                                   # 1572864: the cap (device and unix port)
c7route.ASYNC                                     # 1 when run() executes on the map worker
r = c7route.Router(mem_bytes, cache_bytes, max_tiles, heap_pct, zoom)
        # ValueError: over MEM_MAX, or too small; MemoryError: no such block free
r.set_costs(table, signal_dm, barrier_dm, climb_dm)   # table: array('H') of 4096 factors, 64 = 1.0; copied
r.begin(hx, hy, h_q16, keep_cache=True)               # aim point (Z21), heuristic scale; holds the worker
r.add_source(tx, ty, node, cost) / r.add_target(tx, ty, node, cost)
r.run(max_pops) -> MORE 0 | DONE 1 | NEED_TILE 2 | NO_ROUTE -1 | CAP -2 | ERR_ARGS -3 |
                   ERR_DATA -4 | ERR_CANCEL -5        # a slice, on the worker, GIL released
r.need() -> (tx, ty);  r.tile_put(tx, ty, payload) -> 0 | ERR_DATA | CAP;  r.tile_cached(tx, ty)
r.cost();  r.path(out) -> nodes (4 ints each: tx, ty, node, edge ordinal) or -needed
r.settled();  r.progress() -> 0..100
r.stats() -> dict: settled, labelled, pushes, heap_peak, tiles_put, bytes_put, tiles_seen,
             cache_peak, evictions, label_cap, heap_cap, tile_cap
r.cancel();  r.close();  r.closed()
c7route.snap(graph, shape, px, py, tile_units, table=None, skip=0)
        -> (edge, frac / 65536, dist2, x, y) | None   # skip: attr bits that rule an edge out
c7route.shape(graph, shape, edge, tile_units, out) -> (points, name index)
c7route.trace(graph, shape, path, npath, i0, ox, oy, unit_shift, tile_units, table, reach,
              pts, npts, recs) -> (nodes written, points now in pts)     # TREC ints per node
c7route.name(shape, index) -> str;  c7route.bearing(dx, dy) -> 0..359
c7route.norm(dx, dy);  c7route.tile_check(graph) -> 0 | ERR_DATA
```

`tile_put` checks a payload in full (counts against its length, edge lists in order, every
target inside the tile or the ext table) before it is used, so the search loop never reads
outside a payload; random damage to a tile is refused or searched without harm
(`test_bad_tiles_are_refused`).

### On the device (decision 261230-132500-126; verified on hardware 2026-12-30)

- **The search runs on the core-0 worker that draws the map** (decision 261230-003452-106),
  one slice per `Router.run()`: the calling thread posts the slice (`c7map_aux_run`), waits
  with the GIL released and is woken by the worker. A slice ends at its pop budget (2,000)
  or at the first tile that is not in the cache, which is what happens: about 80 labels and
  under a millisecond of search per slice on a city trip. No second task, no more stack.
- **One thing at a time; a search holds the worker; the map is drawn after.** From `begin()`
  until `run()` returns a final result, `close()`, or 500 ms without a slice, a map job that
  is posted waits and is started when the hold ends. A map job that already runs finishes
  first (the slice waits for it, at most one raster). A waiting map job that is cancelled
  ends at once (`Surface.deinit()`, the soft-reset hook). `c7map.aux_info()` gives (slices
  run, map jobs that waited, held now).
- **A slice reads only the Router's block.** `tile_put()` copies the payload into the block's
  cache with the GIL held, before the next slice is posted; the cost table is copied at
  `set_costs()`. No Python object and no buffer that a later read could overwrite is used by
  a job (the guarantee the map's tile `Arena` got in 8cbf250). While a slice runs every other
  method of that Router raises `OSError(EBUSY)`, `cancel()` and `close()` apart: `close()`
  waits until the worker has no slice of that Router (2 s at most), then frees the block.
- **A soft reset during a search** (Ctrl-D, mpremote or a raw-REPL tool; the app itself only
  uses `machine.reset()`) deletes the search thread, possibly while it waits for a slice.
  The worker's wake-up, a second soft-reset hook and `close()` are made for that
  ([maps.md](maps.md), "Core-0 raster worker"; review finding c-1; untested on the C706).
- **The 1.5 MiB cap is enforced in C:** `Router(mem_bytes)` above `c7route.MEM_MAX` raises
  `ValueError`. The block (plus the 8 KB table) comes from PSRAM when the search starts and
  goes back at `close()`: 1,605,636 bytes less PSRAM free while a Router exists, all of it
  back afterwards, also after "Route too long".
- **The driver runs in a Python thread** (`main._in_thread`, as route imports do), never on
  the UI task. Tile reads go through an 8 KB staging buffer in internal DMA-capable RAM
  (`NetPack._read`); each read returns a bytearray of its own, so a tile's payloads stay
  valid for as long as the driver holds them.
- **The cost table** (4096 u16) takes 0.43 s to make in Python on the device, so
  `profile.table()` keeps the last one; a search then opens in 9-23 ms. The navigation core
  hands the rider's preferences to `Router(prefs=)`: a Router made with the defaults and then
  given other preferences asked for two tables, so a rider with any changed preference paid
  for both at every search (review finding nav-10; the 0.8 s is the code's own figure, not
  measured again).
- **Routing packs live beside the map packs,** `<storage>/c706/maps/<id>.c7n`
  (`c706.routing.pack.packs_dir`, `list_packs`, `packs_for`: the packs whose bounds hold
  both ends of the trip, the smallest first). A pack file that is shorter than its header
  says is refused when it is opened ("Routing data error" at once); before, it opened and a
  search failed only at the first tile beyond the cut, so near trips worked and far ones did
  not (a suspicion of the independent review of 2026-12-30, confirmed).
- **A search is refused** by the navigation core while the Wi-Fi hotspot is on, while Menu >
  Maps has Wi-Fi on, its pack list open or a download running, while a route import
  converts, or when less PSRAM is free than the block plus 1 MiB ("Navigation", "A
  destination").

## Cost model (`c706.routing.profile`, decision 261230-114000-116)

Six preferences, each None / Less / More (owner, 2026-12-30), and one switch:

| preference | what falls under it | default |
|---|---|---|
| Bigger roads | roads of traffic level 3 (big) and 2 (main) | Less |
| Small roads | every other road: tertiary and below, quiet and ordinary A and B roads, pedestrian streets | More |
| Paths and tow paths | canal tow paths; park paths, tracks and bridleways open to cycling (owner, 2026-12-30: one slider for all of them) | Less |
| Cycle lanes | cycleways and paths designated for cycling (tow paths excepted); lanes and tracks on roads, by pulling the road's factor towards this one | More |
| Gravel | any way whose surface is gravel | None |
| Off-road | any way whose surface is off-road | None |
| Allow steps and ferries (switch) | flights of steps (the bicycle is carried) and ferries | off |

Motorways and ways closed to cycling are not in the pack; no setting brings them back.

**Factors** (cost per metre; 1.0 is the cheapest, which the heuristic relies on):

| | None | Less | More |
|---|---|---|---|
| big road | 16 | 4.0 | 1.0 |
| main road | 16 | 1.4 | 1.0 |
| small road | 16 | 1.6 | 1.0 (residential 1.08, living street 1.15, service 1.25, pedestrian street 1.5) |
| paths and tow paths | 16 | 1.6 | 1.0 |
| cycle lanes | 16 | 1.5 | 1.0 |
| gravel | 16 | 1.8 | 1.15 |
| off-road | 16 | 2.5 | 1.4 |
| probably unpaved (a road without a surface tag where most tagged ones around are unpaved; packs with header flag bit 1) | 2.5 | 1.3 | none |

- **A way has one road type and one surface; the stricter setting wins:** the factor is the
  larger of the two. An unpaved canal tow path is "tow paths" and "gravel": with gravel on
  None it is avoided even when tow paths are on More.
- **None is a strong avoid, not a ban** (owner, 2026-12-30): 16 times the length. Such a way
  is used only when the way round is 16 times longer or there is none, and the preview says
  so: "Uses 300 m of bigger roads", "Uses 400 m of gravel" (`summary.notes()`, from
  `profile.avoided()`). One search, no second pass, unless the search runs out of memory
  ("Destinations the search cannot reach" below).
- **Probably unpaved** (decision 261230-230000-188) is a soft cost under the gravel setting,
  never None's 16: such a road may well be paved. With gravel on None the preview says
  "1.7 km may be unpaved" (`profile.GUESS` in `avoided()`). `profile.table(prefs, guess)`
  makes the table for a pack with the flag; in older packs bit 10 on a road means nothing.

**Destinations the search cannot reach** (decision 261230-230000-189).
`Router.dest_targets()` snaps the destination to the nearest way, as before. When that way
costs more than 4 times its length (walked, or a setting's None) it also finds the nearest
way that does not, within 200 m (`Router.alt`). When the search to the nearest way fails
(out of memory, or no way) it is made once more with both as targets, the second costing
the walk between them at the walking factor; the route ends there and the preview says
"Ends 60 m from the destination". When no such way is near and the nearest is avoided
(gravel or off-road on None), a search that runs out of memory is made once more with
gravel and off-road on Less, and the preview counts what it uses against the rider's
settings ("Uses 3.6 km of gravel"). The start has the same fallback (`Router.start()`,
`Router.src_alt`; decision 261230-233000-193): a start on a pedestrian square that the
streets do not join is searched again from the nearest street ("Starts 70 m away"). A search that succeeds is never made again: every
London trip below is the route it was. Motorways are never in the pack, so a place reached
only by a motorway has no road near it or no way to it, and fails with that reason.
- **Cycle infrastructure on a road** pulls the road's factor towards the cycle-lane factor
  when that is lower: a separated track by 85 %, a painted lane by 50 %, a bus lane or shared
  lane by 25 % (the owner: lane quality is often poor). A big road with a track costs 1.45 by
  default instead of 4.0, and counts as "cycle lanes" in the preview. Cycle lanes on None
  does not make a road worse than the same road without a lane.
- **Signed cycle route:** a quarter off whatever a way costs above 1.0.
- **Rough paving** (setts, cobbles): times 1.3, no setting.
- **Walked** edges cost 5.0; no setting applies, and the preview says "130 m on foot".
- **Steps and ferries** (owner, 2026-12-30): with "Allow steps and ferries" off their factor
  is 0, which the search reads as "never used", and the edges that only they reach (attr bit
  15) are passed over when a point is snapped. With it on steps cost 20 times their length
  and a ferry 10 times (the wait and the fare), so they are taken only where the way round is
  far longer, and the preview says "Includes steps" / "Includes a ferry". The switch is
  `prefs["steps"]` in the preference dict (`profile.check`, `profile.table`).
- The factors are a first set, chosen to give sensible routes on the London trips. They are
  constants in `profile.py`; changing them needs no pack rebuild.

**Estimated time** for the preview (owner, 2026-12-30): the ridden distance at the rider's
average speed from the ride history, or at 20 km/h when there is no history
(`profile.speed_kmh`: an average outside 8-45 km/h is not believed); walked stretches and
steps at 4.4 km/h and a ferry at 5 km/h (the crossing with its wait), whatever the rider's
average. The prototype's per-road-type speeds and its 3 s per metre climbed are gone: the
history's average already has the rider's roads and hills in it.

## Measured (host, 2026-12-30)

Machine: the development machine (aarch64, 20 cores, 62 GB). OSM extracts of 2026-12-29 from
Geofabrik. Everything here is reproduced by `tools/routepack/build.py` and
`tools/routepack/bench.py`; the extracts, packs and result files are not in the repository.

### Packs

Format version 2 (steps, ferries, pedestrian squares, walked crossings):

| pack | PBF | pack | nodes / edges | tiles | graph / shapes (names) / directory | build |
|---|---|---|---|---|---|---|
| Greater London, with elevation | 131 MB | **17.9 MB** | 443,805 / 519,170 | 10,719 | 13.5 MB / 4.2 MB (1.2 MB) / 0.17 MB | **28 s** (read 18, graph 6, write 3), 0.41 GB RAM |
| Canary Islands, with elevation | 61 MB | **13.2 MB** | 210,406 / 260,433 | 16,108 | 7.2 / 5.7 (1.0) / 0.26 | **27 s**, 0.36 GB |
| Cumbria (rural), no elevation | 46 MB | 6.8 MB | 111,388 / 126,259 | 20,582 | 4.1 / 2.3 (0.2) / 0.33 | 8 s |
| **United Kingdom**, no elevation | 2.31 GB | **419 MB** | 8,383,480 / 9,572,727 | 831,204 | 278 / 126 (23) / 13.3 | **528 s** (read 299, graph 106, write 118), one process, 5.1 GB of RAM |

The published packs (2026-12-30; with elevation, `--bbox` the map pack's box, the extracts
the map packs were built from; [packs.md](packs.md)):

| pack | PBF | pack | nodes / edges | tiles | graph / shapes (names) / directory | build |
|---|---|---|---|---|---|---|
| `gb` United Kingdom | 2.31 GB (2026-12-28) | **418.8 MB** | 8,381,450 / 9,570,449 | 830,037 | 278 / 126 (23) / 13.3 | **602 s** (read 308, graph and elevation 155, write 134), 4.9 GB |
| `es-canarias` Canary Islands | 61 MB (2026-12-28) | **13.2 MB** | 210,410 / 260,458 | 16,109 | 7.2 / 5.7 (1.0) / 0.26 | **17 s**, 0.35 GB |
| `za` South Africa | 427 MB (2026-12-29) | **210.8 MB** | 3,122,005 / 4,113,172 | 466,572 | 124 / 79 (5.6) / 7.5 | **290 s** (read 100, graph and elevation 110, write 78), 3.4 GB |

South Africa's pack is half the size of its extract and needs 8 GB of RAM per GB of it:
the extract is roads and tracks (874,000 km kept, more than the United Kingdom's 819,000)
with few buildings. 154 of the United Kingdom's nodes have no elevation: all of them on
ferry lines, over cells of open sea for which Copernicus has no tile; a profile is
interpolated across them.

The United Kingdom pack was measured, not estimated: about 50 bytes per node in all (33
graph, 15 shapes and names, 2 directory). The first one was built without node elevations
(the UK DEM pack was not at hand); they add nothing to the size, the 2 bytes are in the node record
either way. For comparison the UK map pack is 673 MB and its DEM pack 27 MB. Largest tile
anywhere in the UK: 19.2 KB (761 nodes, central London). Format version 1 (no steps, ferries
or squares) was 17.6 MB for London, 13.0 MB for the Canaries and 416 MB for the UK.

### Trips in London

Default settings (steps and ferries not allowed), weight 1.5, between public landmarks.
"Memory needed" is what the search filled of its block (labels at 16 bytes, heap, tile cache,
tile table) when memory was no limit; "fits" gives the weight that found the trip in a block
of 1, 1.5 and 2 MiB. Device times: "On the C706" below.

| trip | crow km | route km | labels closed | memory needed | tiles read (KB) | host search ms | fits 1 / 1.5 / 2 MiB |
|---|---|---|---|---|---|---|---|
| Trafalgar Square to St Paul's Cathedral | 2.2 | 2.6 | 1,679 | 115 KB | 23 (85) | 0.2 | 1.5 / 1.5 / 1.5 |
| King's Cross to Elephant and Castle (across the river) | 4.3 | 5.3 | 2,423 | 184 KB | 35 (140) | 0.3 | 1.5 / 1.5 / 1.5 |
| Paddington to Camden Lock | 3.5 | 5.3 | 2,915 | 184 KB | 47 (133) | 0.3 | 1.5 / 1.5 / 1.5 |
| Hampstead Heath to Brixton (across the river) | 11.2 | 14.6 | 9,309 | 581 KB | 134 (417) | 1.1 | 1.5 / 1.5 / 1.5 |
| King's Cross to Cutty Sark, Greenwich (across the river) | 9.5 | 12.7 | 16,778 | 924 KB | 207 (640) | 2.0 | 1.5 / 1.5 / 1.5 |
| Stratford to Battersea Power Station (across the centre) | 11.8 | 15.5 | 21,025 | 1,127 KB | 233 (774) | 2.5 | 2.5 / 1.5 / 1.5 |
| Trafalgar Square to Kingston (suburbs) | 16.0 | 20.5 | 3,454 | 299 KB | 125 (230) | 0.5 | 1.5 / 1.5 / 1.5 |
| Trafalgar Square to Enfield Town (suburbs) | 16.4 | 20.5 | 7,559 | 539 KB | 186 (398) | 0.9 | 1.5 / 1.5 / 1.5 |
| Wembley Stadium to Cutty Sark | 20.4 | 27.0 | 10,803 | 778 KB | 202 (577) | 1.3 | 1.5 / 1.5 / 1.5 |
| Richmond to Stratford | 22.4 | 28.0 | 63,509 | 3,170 KB | 838 (2,123) | 7.9 | 2.5 / 2.5 / 2.5 |
| Bromley South to High Barnet (south to north) | 31.5 | 41.3 | 23,487 | 1,391 KB | 516 (980) | 2.9 | 2.5 / 1.5 / 1.5 |
| Kingston to Romford | 38.1 | 46.7 | 38,017 | 2,108 KB | 660 (1,459) | 4.7 | 2.5 / 2.5 / 1.5 |
| Uxbridge to Romford (west to east) | 45.9 | 56.2 | 15,526 | 1,050 KB | 440 (762) | 2.0 | 1.5 / 1.5 / 1.5 |

Every one of the 13 is found in 1 MiB; four of the long ones need the second weight there.
How many labels a trip closes depends on what lies between more than on its length: Richmond
to Stratford (22 km, along the river's bends) closes four times what Uxbridge to Romford
(46 km) does. The heap peaked at 3-13 % of the labels (the block has room for 20 %).

### Per-country defaults: before and after (2026-12-30)

Decisions 261230-230000-187 to -189. "Before" is the code of a63c6be with the published
pack, "after" this branch with a pack rebuilt from the same extract by the new builder.

**The United Kingdom is unchanged.** The rebuilt pack (2026-12-28 extract, `--bbox` and
`--dem` as published; 10.4 min, 4.8 GB) has the same km in every class, traffic level and
"set by a tag or by the class" cell (`--stats`, `traffic_km`), and the same road-type
shares:

| preference group | km | share |
|---|---|---|
| bigger roads: big | 46,934.7 | 5.68 % |
| bigger roads: main | 63,330.1 | 7.67 % |
| small roads | 502,657.5 | 60.85 % |
| cycle lanes | 25,300.6 | 3.06 % |
| paths and tow paths | 175,616.4 | 21.26 % |
| on foot / steps / ferries | 4,817.5 / 478.9 / 6,913.0 | |

(before and after alike). The one difference: 141 km of unclassified road (Highland estate
roads, whose tagged neighbours are mostly unpaved) are marked probably unpaved in the
rebuilt pack; the published pack has no such flag and is not rebuilt. The 13 London trips
of "Trips in London" and the 8 trips of "What the settings do" under all 11 settings (101
searches, 1.5 MiB) give the same length, climb, shares and notes three ways: the old code
with the published pack, the new code with the published pack, and the new code with the
rebuilt pack. A test (`test_the_united_kingdom_rules_are_unchanged`) runs over 100,000
combinations of class, speed value or word, lanes and direction through the old and new
rule.

**South Africa** (2026-12-29 extract; trips in the device's 1.5 MiB, "only in 64 MiB" where
1.5 was not enough; km, climb, share of bigger roads):

| trip (km as the crow flies) | default, before | default, after | bigger roads More, before | More, after |
|---|---|---|---|---|
| Cape Town station to Muizenberg station (21.2) | 32.9 km, 106 m, 3 % | 32.9 km, 106 m, 3 % | 25.1 km, 119 m, 84 % | the same |
| Cape Town station to Rhodes Memorial (4.6) | 17.3 km, 280 m, 8 % (only in 64 MiB); Uses 3.6 km of gravel; Uses 410 m of off-road | 13.0 km, 218 m, 15 %; Ends 60 m from the destination | 14.6 km, 279 m, 44 % (only in 64 MiB); Uses 3.6 km of gravel; Uses 410 m of off-road | 10.7 km, 210 m, 60 %; Ends 60 m from the destination |
| Cape Town station to Kirstenbosch, Gate 1 (7.3) | 16.4 km, 175 m, 7 % | 16.3 km, 174 m, 7 % | 12.3 km, 166 m, 92 % | the same |
| Cape Town station to Bloubergstrand (14.0) | 20.5 km, 36 m, 1 % | 20.5 km, 36 m, 1 % | 20.3 km, 37 m, 30 % | the same |
| Sea Point Pavilion to Cape Town station (4.0) | 7.7 km, 95 m, 10 % | 7.7 km, 95 m, 10 % | 7.3 km, 107 m, 18 % | the same |
| Khayelitsha station to Mitchells Plain Town Centre (5.6) | 8.5 km, 48 m, 9 % | 8.5 km, 48 m, 9 % | 7.9 km, 33 m, 40 % | 7.9 km, 33 m, 39 % |
| Park Station, Johannesburg to Nelson Mandela Square, Sandton (10.1) | 14.2 km, 121 m, 2 % | 14.2 km, 121 m, 2 % | 11.8 km, 100 m, 84 % | the same |
| Park Station, Johannesburg to Zoo Lake (4.6) | 7.2 km, 30 m, 2 % | 7.2 km, 30 m, 2 % | 6.0 km, 47 m, 59 % | the same |
| Park Station, Johannesburg to Vilakazi Street, Soweto (14.1) | 19.5 km, 101 m, 20 % | 19.5 km, 101 m, 20 % | 17.2 km, 76 m, 80 % | the same |
| Church Square, Pretoria to Union Buildings, Pretoria (2.5) | 4.0 km, 87 m, 0 % | 4.0 km, 87 m, 0 % | 3.7 km, 87 m, 14 % | the same |
| Pretoria station to Hatfield Gautrain station (5.0) | 6.6 km, 86 m, 10 % | 6.6 km, 86 m, 10 % | 6.2 km, 52 m, 46 % | the same |
| Durban City Hall to Moses Mabhida Stadium (3.3) | 5.6 km, 18 m, 16 % | 5.6 km, 18 m, 17 % | 4.4 km, 13 m, 56 % | the same |
| Durban station to uShaka Marine World (2.9) | 4.2 km, 20 m, 17 % | 4.2 km, 20 m, 17 % | 3.6 km, 11 m, 69 % | the same |
| Worcester, Church Square to Robertson, church (44.1) | 68.8 km, 460 m, 24 %; Uses 360 m of gravel | 67.7 km, 491 m, 23 % | 47.6 km, 218 m, 90 % | the same |
| Knysna Waterfront to Plettenberg Bay Central Beach (30.7) | 43.0 km, 605 m, 54 %; Uses 30 m of gravel | 43.0 km, 605 m, 30 %; Uses 30 m of gravel; 1.7 km may be unpaved | 33.6 km, 385 m, 90 % | the same |
| Midrand, Gautrain station to Centurion Gautrain station (17.0) | 26.1 km, 242 m, 23 % | 26.1 km, 242 m, 23 % | 19.6 km, 149 m, 76 % | the same |
| Stellenbosch, Die Braak to Franschhoek, Huguenot Memorial (24.6) | 35.0 km, 449 m, 53 % | 34.5 km, 439 m, 57 %; 3.4 km may be unpaved | 32.3 km, 420 m, 81 % | the same |
| Prince Albert to Oudtshoorn (43.8) | 70.8 km, 1026 m, 25 %; Uses 24.8 km of gravel | 71.8 km, 993 m, 41 %; Uses 24.8 km of gravel | 69.6 km, 992 m, 46 %; Uses 24.8 km of gravel | 71.6 km, 984 m, 45 %; Uses 24.8 km of gravel |

What changed in the pack: 708 km of primary and 193 km of trunk road went from big to main
(most of them at 60 km/h), 2,506 km of tertiary road at 80 km/h from main to ordinary;
152,904 km of road were marked probably unpaved (17.5 % of the network). The three detours
of packs.md are not shortened: on Cape Town to Muizenberg the main roads are dual
carriageways with two lanes each way (Prince George Drive, parts of Main Road: big by their
lanes) or single-carriageway "main" roads that the default's 1.4 prices above the 31 %
longer way on small streets; Worcester to Robertson's R60 and the N2 by Knysna are rural
roads at 100 km/h, big as the United Kingdom's rural A roads are (owner, "Rural A roads stay
big"). That is the owner's default profile: "Bigger roads: More" gives the short routes, as
before. Rhodes Memorial is found (decision 261230-230000-189).

### Which trip lengths fit: 420 random trips

Random pairs of points on the network inside London (box -0.42, 51.36 .. 0.16, 51.64), 60 per
band, default settings (steps and ferries not allowed). "Found" counts the retry at weight
2.5. The last column compares the weighted route's cost with the cheapest route's (weight
1.0, unlimited memory).

| crow km | labels closed: median / 90 % / max | memory needed KB: median / 90 % / max | found in 1 / 1.5 / 2 MiB | at weight 1.5 alone | cost against the cheapest: median / max |
|---|---|---|---|---|---|
| 0-2 | 120 / 567 / 1,657 | 14 / 41 / 105 | 100 / 100 / 100 % | 100 / 100 / 100 % | 1.000 / 1.097 |
| 2-5 | 678 / 2,878 / 49,414 | 63 / 169 / 2,438 | 98 / 98 / 98 % | 96 / 98 / 98 % | 1.013 / 1.084 |
| 5-10 | 1,712 / 11,674 / 55,554 | 151 / 626 / 2,704 | 96 / 96 / 98 % | 96 / 96 / 96 % | 1.019 / 1.103 |
| 10-15 | 4,047 / 23,234 / 58,590 | 269 / 1,208 / 2,833 | 95 / 96 / 96 % | 86 / 93 / 96 % | 1.023 / 1.086 |
| 15-20 | 6,620 / 28,600 / 79,533 | 455 / 1,515 / 3,789 | 91 / 98 / 100 % | 80 / 93 / 95 % | |
| 20-30 | 12,006 / 48,272 / 98,272 | 809 / 2,477 / 4,671 | 96 / 98 / 98 % | 70 / 78 / 86 % | |
| 30-50 | 13,832 / 121,699 / 306,551 | 977 / 5,936 / 14,329 | 86 / 91 / 93 % | 66 / 75 / 78 % | |

The median trip is cheap at every length. The failures are a tail of trips that need 2-14 MB.
The short ones that fail cross the Thames east of Greenwich, where there is no bridge:
Dagenham Dock to Abbey Wood is 4.7 km as the crow flies and, without steps, by Tower Bridge or
the Greenwich foot tunnel (its lifts are in the pack as plain junctions, so it is walked
through with the switch off). The Woolwich foot tunnel has stairs (`highway=steps`) and the
Woolwich ferry is a ferry: both need the switch.

**With "Allow steps and ferries" on** (steps at 20 times their length, ferries at 10), the
same 420 pairs:

| crow km | labels closed: median / 90 % / max | memory needed KB: median / 90 % / max | found in 1 / 1.5 / 2 MiB | at weight 1.5 alone |
|---|---|---|---|---|
| 0-2 | 120 / 482 / 1,658 | 14 / 41 / 105 | 100 / 100 / 100 % | 100 / 100 / 100 % |
| 2-5 | 678 / 2,902 / 17,506 | 63 / 169 / 910 | 100 / 100 / 100 % | 100 / 100 / 100 % |
| 5-10 | 1,712 / 11,712 / 37,267 | 151 / 627 / 1,794 | 98 / 100 / 100 % | 98 / 98 / 100 % |
| 10-15 | 4,050 / 21,446 / 38,834 | 269 / 1,122 / 1,911 | 100 / 100 / 100 % | 88 / 96 / 100 % |
| 15-20 | 6,632 / 26,474 / 80,038 | 455 / 1,453 / 3,801 | 100 / 100 / 100 % | 86 / 95 / 96 % |
| 20-30 | 12,043 / 48,547 / 99,167 | 810 / 2,483 / 4,702 | 98 / 98 / 100 % | 70 / 78 / 86 % |
| 30-50 | 13,843 / 122,509 / 308,176 | 978 / 5,950 / 14,360 | 95 / 96 / 100 % | 66 / 75 / 78 % |

Dagenham Dock to Abbey Wood becomes 16.3 km through the Woolwich foot tunnel ("610 m on foot;
Includes steps"). Woolwich Arsenal station to London City Airport: 15.2 km by the Greenwich
foot tunnel with the switch off, 3.4 km by the Woolwich foot tunnel with it on; with the
tunnel's steps taken out of the cost table and ferries allowed, 3.4 km by the Woolwich Free
Ferry ("Includes a ferry"): the ferry is in the pack and joined to the roads at both ends,
and the tunnel beside it is cheaper (500 m walked at 5 times against 500 m of ferry at 10).

### The weight

The same trips with the heuristic weighted 1.0 (the cheapest route), 1.5 (the default) and 2.5
(the retry), memory no limit (measured on the format version 1 pack; version 2 closes 1-5 %
more labels on these trips):

| trip | labels closed at 1.0 / 1.5 / 2.5 | memory needed KB | cost against the cheapest at 1.5 / 2.5 |
|---|---|---|---|
| King's Cross to Cutty Sark | 43,396 / 16,307 / 8,210 | 2,075 / 885 / 496 | 1.029 / 1.235 |
| Stratford to Battersea | 54,255 / 16,619 / 1,065 | 2,542 / 900 / 191 | 1.011 / 1.079 |
| Hampstead Heath to Brixton | 47,289 / 9,117 / 998 | 2,267 / 556 / 171 | 1.005 / 1.163 |
| Trafalgar Square to Kingston | 50,198 / 3,604 / 997 | 2,438 / 298 / 168 | 1.066 / 1.051 |
| Bromley South to High Barnet | 198,903 / 22,929 / 2,759 | 9,276 / 1,347 / 355 | 1.030 / 1.196 |
| Richmond to Stratford | 139,367 / 59,452 / 2,532 | 6,535 / 2,927 / 327 | 1.029 / 1.110 |

Without a weight none of these fits 2 MiB. The weight is what makes city trips fit; its price
is a route 0.5-7 % costlier by the rider's own settings (the lengths differ by under 1 km).

### Re-joining a route

The rider leaves a route and is 400-1000 m to its side; targets every 150 m (at most 30) along
the next 2 or 5 km of the route. 1.5 MiB block. (The bench's windows; the device is to use
3 km ahead and 200 m back, owner 2026-12-30: "Re-routing".)

| route, where left | window | targets | detour | rejoins the route | labels closed | memory needed | tiles read | host search ms |
|---|---|---|---|---|---|---|---|---|
| Stratford to Battersea at 6.2 km, 400 m off | 2 km | 14 | 1.47 km | 1.65 km ahead | 94 | 24 KB | 6 | 0.01 |
| the same | 5 km | 31 | 1.46 km | 1.67 km ahead | 177 | 32 KB | 8 | 0.02 |
| Stratford to Battersea at 10.8 km, 800 m off | 2 km | 14 | 1.71 km | 1.35 km ahead | 178 | 38 KB | 8 | 0.03 |
| the same | 5 km | 31 | 1.82 km | 1.39 km ahead | 581 | 63 KB | 14 | 0.07 |
| Trafalgar Square to Kingston at 10.3 km, 600 m off | 2 km | 14 | 0.83 km | 1.20 km ahead | 25 | 5 KB | 3 | 0.00 |
| the same | 5 km | 29 | 0.82 km | 1.33 km ahead | 21 | 6 KB | 3 | 0.00 |
| Bromley South to High Barnet at 12.4 km, 1000 m off | 2 km | 14 | 1.75 km | 1.95 km ahead | 355 | 30 KB | 11 | 0.04 |
| the same | 5 km | 31 | 4.50 km | 4.67 km ahead | 524 | 69 KB | 17 | 0.07 |

A re-join is a small search: tens to hundreds of labels, under 70 KB. Nearly all of its time
is snapping the targets onto the network in the driver.

### What the settings do

Share of the route's length; default first. All found with weight 1.5.

**Elephant and Castle to New Cross Gate** (4.7 km as the crow flies; the Old Kent Road, a big
road, is the straight line):

| settings | km | min at 20 km/h | bigger roads | small roads | cycle lanes | notes |
|---|---|---|---|---|---|---|
| default | 6.1 | 18 | 5 % | 68 % | 27 % | |
| bigger roads None | 6.2 | 19 | 3 % | 55 % | 40 % | Uses 110 m of bigger roads |
| bigger roads More | 5.4 | 16 | 51 % | 41 % | 8 % | |
| small roads Less | 6.0 | 18 | 5 % | 54 % | 39 % | |
| cycle lanes Less | 6.2 | 19 | 5 % | 83 % | 12 % | |
| cycle lanes None | 6.4 | 19 | 7 % | 87 % | 6 % | |

![](img/routing-bigroad.png)

*Default (magenta) and bigger roads More (dark): the Old Kent Road (A2) is taken only when
asked for.*

**Trafalgar Square to Kingston** (16 km): default 20.5 km with 4 % bigger roads, 80 % small
roads, 16 % cycle lanes; bigger roads None 21.0 km, 0 % ("Uses 70 m of bigger roads");
bigger roads More 19.0 km with 22 %; small roads Less 19.5 km with 64 % cycle lanes; gravel
More 20.6 km with 13 % gravel (through Richmond Park) instead of 0 %.

**Hanger Lane to White City** (5.2 km, along the A40, a six-lane road with a cycle track
beside it): default 6.4 km, 0 % bigger roads, 62 % cycle lanes (the track); cycle lanes None
8.2 km, 89 % small roads ("Uses 150 m of cycle lanes").

**Hackney Wick to Tottenham Hale** (5.6 km; the tow path of the River Lee Navigation is the
straight line, partly unpaved):

| settings | km | min at 20 km/h | small roads | cycle lanes | tow paths | gravel | notes |
|---|---|---|---|---|---|---|---|
| default (paths and tow paths Less, gravel None) | 7.8 | 23 | 60 % | 39 % | 0 % | 0 % | |
| paths and tow paths More (gravel None) | 7.3 | 22 | 43 % | 25 % | 31 % | 0 % | paved stretches only |
| paths and tow paths More, gravel More | 7.0 | 21 | 32 % | 18 % | 49 % | 9 % | |
| paths and tow paths None | 7.7 | 23 | 62 % | 38 % | 0 % | 0 % | |

![](img/routing-towpath.png)

*Default (magenta): roads west of the river. Paths and tow paths More and gravel More (dark):
the tow path. With gravel on None the tow path is used only where it is paved.*

**Limehouse Basin to Victoria Park** (2.8 km, the Regent's Canal, paved): default 3.4 km with
44 % tow path; paths and tow paths More 3.1 km with 81 %; None 4.0 km on roads ("Uses 160 m of
paths and tow paths").

![](img/routing-river.png)

*King's Cross to the Cutty Sark, default (magenta) and bigger roads None (dark): both cross at
Tower Bridge, the last bridge before Greenwich.*

### On the C706 (verified on hardware 2026-12-30)

`tools/route_bench.py` through `tools/repl_run.py`, from a fresh reset with the app not
running; the Greater London pack (17.9 MB) in `/sd/c706/maps`, default settings. Times in ms.
"To the route" is `Router.find()`: the C search slices on the worker (`run`), the tile reads
from the eMMC (`read`), the copies into the search's cache (`put`), the route's points and
junction records (`build`: `c7route.trace` and the tile reads for the shapes) and the Python
driver between them. "After" is what a preview needs on top: cues, the summary with its
smoothed elevation profile, the line in the matcher's plane. The table is from the build of
the device binding; run again on the build with the navigation core and screens (a85d2b4)
every "to the route" time was within 2 % of it.

| trip | km | labels closed | reads | snap both ends | to the route | of it: run / read / put / build / driver | after: summary / cues / line | all | memory needed |
|---|---|---|---|---|---|---|---|---|---|
| Trafalgar Square to St Paul's Cathedral | 2.6 | 1,679 | 40 | 54 | **174** | 12 / 88 / 4 / 69 / 1 | 48 / 8 / 15 | 0.30 s | 114 KB |
| King's Cross to Elephant and Castle | 5.3 | 2,423 | 67 | 66 | **296** | 19 / 142 / 6 / 119 / 10 | 93 / 20 / 45 | 0.52 s | 183 KB |
| Paddington to Camden Lock | 5.3 | 2,915 | 75 | 65 | **291** | 23 / 139 / 7 / 80 / 42 | 88 / 12 / 38 | 0.49 s | 184 KB |
| Hampstead Heath to Brixton | 14.6 | 9,309 | 185 | 37 | **839** | 82 / 413 / 23 / 248 / 73 | 275 / 40 / 67 | 1.26 s | 581 KB |
| King's Cross to Cutty Sark | 12.7 | 16,778 | 263 | 74 | **1,185** | 148 / 575 / 36 / 257 / 169 | 245 / 39 / 66 | 1.61 s | 924 KB |
| Stratford to Battersea Power Station | 15.5 | 21,025 | 294 | 72 | **1,407** | 194 / 667 / 42 / 315 / 189 | 312 / 44 / 72 | 1.91 s | 1,127 KB |
| Trafalgar Square to Kingston | 20.5 | 3,454 | 186 | 40 | **712** | 40 / 321 / 17 / 271 / 63 | 399 / 37 / 47 | 1.24 s | 299 KB |
| Trafalgar Square to Enfield Town | 20.5 | 7,559 | 259 | 43 | **1,039** | 74 / 505 / 27 / 339 / 94 | 410 / 52 / 84 | 1.63 s | 539 KB |
| Wembley Stadium to Cutty Sark | 27.0 | 10,803 | 284 | 42 | **1,258** | 104 / 580 / 34 / 424 / 116 | 555 / 61 / 93 | 2.01 s | 778 KB |
| Richmond to Stratford (second weight) | 27.2 | 3,123 | 698 | 70 | **3,017** | 346 / 1,492 / 123 / 493 / 563 | 564 / 72 / 129 | 3.85 s | 371 KB |
| Bromley South to High Barnet | 41.3 | 23,487 | 646 | 57 | **2,608** | 250 / 1,219 / 89 / 624 / 426 | 938 / 85 / 176 | 3.86 s | 1,371 KB |
| Kingston to Romford (second weight) | 51.4 | 18,850 | 1,082 | 51 | **4,492** | 500 / 2,100 / 163 / 798 / 931 | 1,231 / 104 / 223 | 6.10 s | 1,206 KB |
| Uxbridge to Romford | 56.2 | 15,526 | 601 | 48 | **2,434** | 173 / 1,098 / 69 / 803 / 291 | 1,391 / 106 / 232 | 4.21 s | 1,049 KB |

- **City trips up to 15 km: 0.3-1.9 s** from the destination to everything a preview shows
  (the design's estimate was 0.3-1.5 s); 20-56 km: 1.2-6.1 s. The two trips that hit the cap
  at weight 1.5 pay for both searches.
- **Half of the search is tile reads:** 2.2 ms per read of 3-4 KB (the estimate assumed 2 ms
  plus the bytes at 5 MB/s). The C search itself is 9 us per closed label (148 ms for 16,778;
  the estimate's two figures were 90 and 150 ms for that trip).
- **Building the route in C** (points, junction records) with its tile reads is 0.25 s for
  490 nodes; the first design's estimate for the Python driver alone on that trip was 0.77 s.
- **The summary's profile** (resampling the node heights to 20 m and the importer's median
  and mean smoothing, in Python) is the largest part after the search on long routes: 0.25 s
  at 12.7 km, 1.4 s at 56 km. Not optimised.
- PSRAM free: 8.06 MB before (app not running), 6.14 MB while a Router exists, the same as
  before after `close()` (the GC heap's own growth of 311 KB apart).

**Getting back onto a route** (the rider 400-1000 m to the left of the route; targets from
200 m behind to 3 km ahead every 150 m; unweighted):

| route, where left | targets | snapping them | search | labels closed | memory needed | detour | joins the route | after: summary / cues / line |
|---|---|---|---|---|---|---|---|---|
| Stratford to Battersea at 6.2 km | 22 | 134 ms (41 reads) | **182 ms** (run 16, read 92) | 1,773 | 129 KB | 2.04 km | 1.78 km ahead | 37 / 5 / 36 |
| Stratford to Battersea at 10.8 km | 22 | 167 | **144** (14, 57) | 1,671 | 110 KB | 1.51 km | 1.32 km ahead | 26 / 8 / 11 |
| Trafalgar Square to Kingston at 10.2 km | 22 | 121 | **79** (3, 30) | 266 | 24 KB | 0.81 km | 1.32 km ahead | 15 / 2 / 7 |
| Bromley South to High Barnet at 12.4 km | 22 | 138 | **134** (9, 52) | 879 | 67 KB | 2.15 km | 2.70 km ahead | 37 / 6 / 12 |

A re-join is 0.2-0.35 s of search and target snapping (0.25-0.4 s with its cues and line;
the estimate was 0.2-0.5 s). Snapping the targets took 0.45-0.66 s before they were snapped
with one tile read each (`wide=False`).

**The cap.** Dagenham Dock station to Abbey Wood station (4.7 km as the crow flies, across
the Thames where there is no bridge; default settings): `RouteError("too_long")` after 6.1 s
(both weights; 0.72 s of search, 2.6 s of reads), PSRAM free 6.14 MB while the search ran and
back to its value before afterwards; the next search (Trafalgar Square to St Paul's) found its
route in 173 ms.

**A search and a map job** (the map job: the largest tile batch of a full Trafalgar Square
view at zoom 15, 365 ms alone; the search: King's Cross to Cutty Sark, 1,232 ms alone):

- a search started while the map job ran: 1,514 ms (its first slice waited for the raster);
- a map job posted 20 slices into a search: the search took 1,402 ms, the job was held
  (`aux_info`: 1 held job, 207 slices), started when the search's last slice returned and
  was done 1,406 ms after it was posted, during the route's geometry build.

### In the running app (verified on hardware 2026-12-30)

`tools/nav_app_bench.py` through `tools/repl_run.py`: the app started as at boot (sensors and
the phone connected, the map page shown, no ride started), a fixed position put in place of
the GNSS fix, and destinations given to the navigation core as the phone's `nav.goto` would.
Build a85d2b4, default settings, the Greater London pack. The search runs in a Python thread
beside the UI loop, so it takes longer than in the bench above, where nothing else runs.

| | time | of it | UI loop: longest gap between two touch polls (median) | PSRAM free |
|---|---|---|---|---|
| the app at rest on the map page | | | 107-127 ms (40 ms) | 5.37 MB |
| King's Cross to Cutty Sark, 12.7 km: `nav.goto` to the plan | **4.4 s** (1.6 s in the bench) | snapping 0.15, the search with the route's geometry 2.2 (C slices 0.6, tile reads 1.1), summary 0.5, cues 0.06, the route object 0.55 | **245-390 ms** over six runs (41 ms); 7-14 gaps over 100 ms | 3.24 MB least |
| the preview's map (drawn on the worker) | on the screen 1.6 s after the plan | the worker's job 1.4 s | 330-350 ms (tile reads on the UI task) | |
| Go | 37 ms | then the map page's first frame with the route: 0.47 s | 515-580 ms, once | |
| off the route by 300 m and moving: to "Route updated" | 8.7 s to the search, then **3.4-3.8 s** | search 1.8-2.2, summary 0.5-0.7, route object 0.5 | 400-490 ms (53-62 ms) | 1.76 MB least |
| Dagenham Dock to Abbey Wood: "Route too long" | **10.2 s** (6.1 s in the bench) | both weights; 1,638 slices, 1,649 reads | 195-380 ms (40 ms) | 1.76 MB least, 3.37 MB before and after |
| Trafalgar Square to St Paul's, sent as the map jumps to new tiles | 0.9-1.3 s (0.3 s in the bench) | | 190-280 ms | map up to date 0.4 s after the plan |

- **The UI loop keeps running during a search**, with gaps of up to 0.25-0.4 s where the
  app at rest has 0.11-0.13 s. The longest are stretches of Python in the search thread
  (the summary's smoothing, the route object) during which the UI task waits for the
  interpreter; the search's slices and tile reads let it in between.
- **In the app a search takes about three times the bench's time**: the thread gets the
  interpreter only when the UI task gives it up. Half of the search loop is still tile reads
  (4 ms each here, 2.2 ms in the bench).
- **Found and fixed with these runs:** the preview drew its map on the UI task (one frame of
  1.2 s; now on the worker); the route object smoothed the elevation profile a second time
  and added its points to the map line one by one (1.06 s, now 0.5 s); a preview closed from
  outside its own screen ended the UI task with an error (it restarted; now closed between
  frames); "Distance to go" was empty after Go until the rider reached the route.
- **Memory.** 5.37 MB of PSRAM free before the first search, 3.37 MB at the end of the
  bench's five searches: the Python heap grew by 2 MB over the first two searches and their
  routes and kept it (MicroPython's heap does not shrink), and did not grow over the next
  three. A search is refused below 2.6 MB free (the block plus 1 MiB), so a session that
  has also grown the heap by other means could be told "Not enough memory".
- Not measured: a re-join of an imported route and the banner flow inside the app (they
  would need a ride started on the device; the re-join's search is in the bench above), the
  UI loop during a search while a ride is being recorded, anything on the road.

## Elevation and the preview profile

- **The search ignores hills.** Node heights from a 3" surface model differ by several metres
  between neighbouring junctions in a town (buildings), so a climb cost per edge would be
  noise: summed raw, the node heights of the 13 London trips give about twice the real climb
  (Trafalgar Square to Kingston: 179 m raw). `set_costs` has the `climb_dm` parameter;
  it is 0.
- **The preview's profile and climb come from the routing pack**: the heights of the nodes
  the route passes, resampled to 20 m and smoothed with the route importer's DEM smoothing
  (`route.profile.smooth_road`: 200 m median, bridging, two 100 m means). `summary.
  node_profile()` gives a `route.profile.Profile`, so the preview draws it with the existing
  profile field code and `climbs.detect` runs on it. Against a DEM profile sampled every 20 m
  along the same line (what an imported route gets), the 13 trips' climb: 33 against 34 m,
  27 / 29, 15 / 16, 49 / 51, 49 / 56, 63 / 69, 126 / 143, 115 / 117, 88 / 102, 117 / 128,
  338 / 350, 219 / 233, 203 / 214: within 0-14 %, always a little low (junctions miss the
  dips between them).
- **After Go** the route keeps this profile (it is followed from memory, not saved as a
  `.c7r`: decision 261230-134000-128): the profile field, ascent to go and the climbs come
  from the node heights, also where a DEM pack is installed.
- **A pack built without a DEM** (flag bit 0 clear) gives no profile: the preview shows
  distance, time and road types, and "No elevation data" where the profile would be. The
  builder should always be given the DEM (the catalogue job builds both from one snapshot).

## Navigation: destinations, re-routing, crow-flies (`c706.route.guide`; built)

Decisions 261230-114000-117 (the design), 261230-134000-128 (as built). The navigation core is
`app.nav.guide` (`c706.route.guide.Guide`), made by the route manager (`c706.route.nav.Nav`)
and ticked once a second after it (`Nav.step()`).

Two switches under Menu > Navigation, both on by default (owner): **Routing** (off: every
destination is guided by straight line) and **Re-routing** (off: an imported route is
followed as before, and a found route is not found again when the rider leaves it).

### A destination

```
destination ──▶ WAITING ──fix──▶ SEARCHING ──▶ PREVIEW ──Go──▶ FOLLOWING ◀────────┐
 (phone, map,     (no fix)          │             │ Cancel        │ off the route   │ new route
  recent, start,                    │ fails       ▼               ▼                 │
  postcode)                         │                                               │
                                    ▼           idle           re-route ────────────┘
                                  FAILED ──"Straight line"──┐      │ fails 3 times
 routing off / no pack ─────────────────────────────────────┤      ▼
                                                            ▼   "Off route", straight line
                                       PREVIEW (straight line) ──Go──▶ CROW
                                  FOLLOWING / CROW ── within 30 m ──▶ "Arrived" ──▶ idle
```

- **Where a destination comes from:** the phone (`nav.goto`), a long tap on the map, the
  recent list, Back to start, and a postcode typed on the device (Menu > Navigation >
  Postcode, with the United Kingdom's postcode file installed: [postcodes.md](postcodes.md)).
  Those asked for on the device go through `nav_ui.goto`; all of them through
  `guide.goto(lat, lon, name, go, source)`. A postcode's name is the postcode ("SW1A 1AA",
  or "SW1A area" for a part).
- **A request and the guidance are separate.** `guide.pending` is `waiting`, `searching`,
  `preview` or `failed`; `guide.guiding` is `following` (a found route is the app's active
  route) or `crow` (a straight line). A new request does not stop guidance that runs; Go
  replaces it, Cancel drops only the request. `guide.state` gives the request first.
- **Every change of these states is a line of the event log** (`c706.route.navlog`,
  diag.md "Event log"): the destination's source, the search with its time, settled nodes,
  memory and the route's whole kilometres, the preview, Go, Cancel and who asked, an
  off-route episode's start and end, each re-route with its outcome and the next gap, the
  arrival, and every failure with its reason. No position and no place name is written; at
  most 200 lines since the start or the last ride start. It listens to the guide's events
  and to `Guide._note()`, which the guide calls where no event says enough;
  `guide.cancel(by)` and `guide.stop(by)` take who asked (`"rider"`, or `"phone"` from the
  link's `nav.cancel`) for that line only.
- **WAITING:** no fix yet; the search starts by itself with the first one ("Waiting for GPS").
- **SEARCHING:** the packs are `routing.pack.packs_for()`: every pack whose bounds hold both
  ends, the smallest first. The bounds are rectangles, so a neighbouring country's pack can
  hold both ends and have no road at either: a search that ends with "no road" or "no way"
  in one pack is made again in the next, and the failure is shown only when the last one
  fails too (review finding nav-9; before, the smallest pack alone was asked). A re-route
  asks for the packs that hold the rider and the destination, a way back for those that
  hold the rider. Both ends are snapped (750 m), the search runs with the rider's preferences
  (`guide.prefs()` from the settings). On the C706 it runs in a thread
  (`main._in_thread`), its slices on the core-0 worker; on the simulator and in tests it runs
  inline. `job.progress` (0-100) feeds the screen and `nav.status`.
- **One search at a time** (`guide._start`; review finding nav-8): a new destination cancels
  the search that runs, a re-route's or an earlier destination's, and its own search starts
  when that one's thread has ended and its block is given back (the state is `searching`
  with `pct` 0 meanwhile; free memory is looked at then, not before). A re-route does not
  start while a cancelled search is still ending. Two searches at once would hold two
  1.5 MiB blocks, and the worker takes one job: the second answered `EBUSY`, shown as
  "Routing data error" (by reading; untested on the C706).
- **A result is used only for the route its search was started for** (nav-12): loading or
  unloading a route cancels a running re-route or way back, and one that comes back anyway
  is dropped.
- **A search is refused** with its reason on the screen: while the Wi-Fi hotspot is on
  (owner: "Wi-Fi hotspot is on" / "Turn the hotspot off to find a route."), while Menu >
  Maps has Wi-Fi on, its pack list is open or a map download runs ("Wi-Fi is on" / "Leave
  Menu > Maps to find a route."), while a route import converts ("Route import running"),
  and when less PSRAM is free than the search block plus 1 MiB or its largest free block is
  too small ("Not enough memory"). The Maps rule follows the hotspot's: the Wi-Fi driver and
  TLS take the internal RAM a search thread's stack comes from (a download leaves about
  26 KB, the stack is 16 KB), and the installer replaces pack files that a search would be
  reading. It is one rule with one text and one link value, `wifi`, for the three cases: the
  station is not off (`app.station`), or `Installer.active()` is true (between the pack
  list's opening and its closing, and while a download job runs). The other way round, the
  installer does not open and no pack is deleted while a search runs ("A route is being
  found" / "Try again when it is done"; `Installer.refusal()`, `install.searching()`), which
  includes a cancelled search whose thread has not come back (`Guide.searching()`). It was an
  unconfirmed suspicion of the independent review of 2026-12-30 and is confirmed: a
  `nav.goto` from the phone during a download started a search
  (decision 261230-172600-159).
- **PREVIEW:** a plan (`guide.plan`): the found route (`route.computed.ComputedRoute`) with
  its summary, or a straight line with its reason. "Preview" under UI.
- **Go** (`guide.go()`): the found route becomes the app's active route in memory
  (`Nav.set_computed()`): the map line, the matcher, distance and ascent to go, the profile
  field and the climbs work as for an imported route. Nothing is written to the routes
  folder; an imported route that was loaded is unloaded. Loading an imported route later ends
  the guidance to the destination.
- **What is kept** (`<storage>/c706/routes/nav.json`): the recent destinations (the last 10,
  newest first; a place within about 200 m of a listed one replaces it), the start position
  for "Back to start" (the first fix of the current ride, or where Go was first pressed
  without a ride; a new ride replaces it), and the destination being guided to.
- **After a restart with guidance running** the destination is kept as an offer
  (`guide.kept`, decision 261230-161200-156; review finding nav-3): nothing is searched, no
  loaded route is touched and the state is idle. The rider is asked once per start
  ("Continue navigation?", under UI). Continue (`guide.resume()`) finds the way again, from
  the first fix when there is none yet, and follows it without a preview. No
  (`guide.forget()`), the phone's `nav.cancel`, another destination, or loading a route
  forgets it; unanswered it is kept for the next start. A resumed destination that still
  waits for its fix or is being searched is dropped when the rider loads a route.
- **Arrived:** on the route with 30 m or less to go, or within 30 m of the destination and
  slower than 5 km/h for 5 s: the banner "Arrived" with the name, the `nav_arrive` tone, the
  `nav_arrived` link event, then idle.
- **Failures** (`guide.err`, shown by the preview screen; the link's `err` text beside):

  | key | title / text on the screen | link `err` |
  |---|---|---|
  | `too_long` | Route too long / The C706 cannot work out a route this long. | `too long` |
  | `no_route` | No way found / No way there on roads and paths open to bicycles. | `no way` |
  | `no_road` | No road near that point / Nothing to ride on within 750 m. | `no road` |
  | `hotspot` | Wi-Fi hotspot is on / Turn the hotspot off to find a route. | `hotspot` |
  | `wifi` | Wi-Fi is on / Leave Menu > Maps to find a route. | `wifi` |
  | `memory` | Not enough memory / Not enough free memory to find a route. | `memory` |
  | `busy` | Route import running / Try again when the import has finished. | `busy` |
  | `data` | Routing data error / The routing pack could not be read. | `data` |

  Every failure screen with a fix offers **Straight line** (C) beside Cancel.

### Re-routing

Off-route detection is the matcher's (`c706.route.matcher`, decision 261228-134259-32):
state `off` after five fixes in a row outside the search window (25-60 m, twice the GNSS
accuracy), `off_m` the distance to the route. On top of it (`guide._off_route`):

| | value | why |
|---|---|---|
| start a re-route when | `off` for 8 s, 40 m or more from the route (or twice the GNSS accuracy), speed >= 2 m/s | not at a café stop, not on a GNSS wobble |
| no re-route | while paused, within 20 s of the last one, while a search runs | |
| the rider is told once | "Off route" / "Finding a way back" (re-routing off, or nothing to search with here: the distance), the `nav_off` tone | one alert per episode |
| after the new route | followed at once; "Route updated" / "3.2 km to go", the `nav_ready` tone, once per episode | no preview while riding |
| the new route is not reached | found again silently, 20, 40, 80, 160, then every 320 s after the one before; after 20 s once the rider is 300 m from where the last one was searched | off the roads of the pack every new route starts out of reach |
| give up | after 3 failed searches in a row: "Off route" / "No way back found: straight line" (once per episode), a straight line on the map to the destination (to where the route was left, for an imported route); another try once the rider is 300 m further | |

- **An off-route episode** (decision 261230-161700-157; review finding nav-1) lasts from
  leaving the route until the rider is on a route again: the route itself, the new route, or
  the way back. Within one, each notice is given once with its tone once: "Off route", then
  "Route updated" (or "Way back found"), or "No way back found". The route or the way back
  that later searches of the same episode find replaces the one on the map without a banner
  or a tone (the guide's `updated` event still fires).
- **A rider off the roads of the pack** (a park path that is not in it, a new road) is off
  every new route at once: it starts on the nearest road, out of the matcher's reach. Before
  this was a search every 20 s, each with both banners and both tones. Now the gap doubles
  while no found route is reached, up to 320 s (`REROUTE_GAP_MAX_S`): searches 20, 60, 140,
  300 and 620 s after the first, then every 320 s. A rider who has moved 300 m (`RETRY_M`)
  from where the last route was searched gets the next search after the plain 20 s, because
  another road may be the nearest from there. Coming within reach of the route shown (its
  first road) ends the episode without a search: the matcher picks it up.
- An "Off route" banner still on the screen is taken down when the rider is back on a route;
  "Route updated" and "Way back found" stay their five seconds.

- **A destination's route: recompute** from the current fix to the destination with the same
  settings. A route found again starts on the nearest road, which can be out of the
  matcher's reach: until the rider is on it the distance to it is shown and the re-route rule
  above applies to it as well.
- **An imported route: re-join** (owner). Targets are points of the route from 200 m behind
  where the rider left it to 3 km ahead, every 150 m (at most 30), each snapped to the
  network and given the cost of the route still to ride from it to the end of that window;
  the search aims at the window's end. So riding back is chosen only when it is cheaper than
  any way forward, and a route is never cut short beyond the window (owner: never further
  ahead by itself). The way back is drawn as a second, hollow line in the route's colour
  (`app.detour`, `MapView.extra`); the imported route stays loaded and its matcher picks it
  up again at the join, where the detour is dropped. If the rider gets back on the route by
  another way, the detour is dropped too. On the way back the distance to go is the detour
  plus the route beyond the join, and the detour's turn cues are announced. Measured on the
  C706: 0.2-0.35 s for the targets and the search, under 130 KB ("On the C706"). The search
  runs unweighted first (weights 1.0, then 1.5): its heuristic aims at the window's end,
  which bounds every target only unweighted, and with the usual weight the target behind the
  rider won.
- **Re-routing off:** the rider is told "Off route" with the distance once; nothing is
  computed; an imported route is followed as before (progress freezes until it is met again).
- **No routing pack here, routing off, or a search refused** (the hotspot, Menu > Maps, a
  route import, memory) when the rider is told: nothing can be searched, so "Off route" gives the distance
  and promises no way back, and the straight line (to the destination, or to where an
  imported route was left) shows at once; another look once the rider is 300 m further
  (review finding nav-5). When it happens later in an episode it counts as a failed search.

Review findings fixed with this (docs/reviews/261230-external-review-triage.md): 15a (the
matcher now takes the rider's course from the movement between fixes when the GNSS heading is
not trusted, so a slow rider going the wrong way along an out-and-back route is not matched
onto the other direction), 16e (a route file replaced on storage is loaded again when it is
the active route), 17c (an error in the barometer's tick no longer stops the route manager).

### Crow-flies

A straight-line plan is made when "Routing" is off, when no routing pack holds both the
rider and the destination (automatic), and from a failure screen ("Straight line"). It is
previewed like a route (distance, the line on the map, the reason: "Routing is off", "No
routing data here", "Straight line") and needs Go. The map then draws a hollow line from the
rider to the destination, redrawn as the rider moves; distance to go, time to go and arrival
time, and the destination's distance and bearing fields work; there is no profile, no cue.
Arrival as above. It needs neither a routing pack nor memory.

### Telemetry fields (owner, 2026-12-30)

All in the page editor's "Navigation" category (`c706.telemetry.sources`), and all fed for an
imported route, a found route and a straight-line destination alike:

| field (source id) | label | channel | imported route | found route | straight line |
|---|---|---|---|---|---|
| Distance to go (`dist_to_go`) | TO GO | `route_left` | along the route (on a way back: the detour plus the route beyond the join) | along the route (before the rider has reached it: all of it plus the distance to it; after three failed re-routes: the straight line) | the straight line |
| Time to go (`time_to_go`) | | from `route_eta` | yes | yes | yes |
| Arrival time (`eta`) | ETA | `route_eta` | yes | yes | yes |
| Off-course distance (`off_route`) | OFF | `route_off` | metres to the nearest part of the route | the same | none (there is no course) |
| Distance to next turn (`dist_next`) | NEXT | `route_next` | only on a way back (to its next cue) | to the next cue | none |
| Next turn (`turn_next`) | TURN | `route_turn` | only on a way back ("Left", "Rejoin") | "Left", "Slight R", "Rbt 2", "Keep L", "Walk", "Arrive" | none |
| Distance to destination (`dest_dist`) | DEST | `dest_dist` | straight line to the route's end | straight line to the destination | the same as distance to go |
| Bearing to destination (`dest_bearing`) | DEST BRG | `dest_bearing` | compass direction of the route's end ("NE") | of the destination | of the destination |

Arrival time: the distance to go at this ride's average moving speed once that is 1.5 m/s or
more, else at the ride history's average speed, else at 20 km/h (owner). The preview's time
uses the history's average or 20 km/h for everything ridden, whatever the road, and fixed
speeds on foot (4.4 km/h) and by ferry (5 km/h) (`profile.seconds`). `turn_next`,
`dest_dist` and `dest_bearing` are new with this work; the others existed and were fed only
for imported routes (`off_route` and `dist_next` by nothing). The other route fields (ascent
to go, climb fields, the profile) work for a found route from its node elevations, and not
for a straight line.

## Turn cues (`c706.routing.cues`; built, decision 261230-134500-129)

Made when the route is built, from the junction records `c7route.trace` writes for every node
of the path ("The route's points and junctions"): the turn there, how many other exits a
bicycle could take, the other exit nearest to straight ahead, the one nearest to the exit
taken, the roundabout exits, and the edges' classes and names.

- **Angle** between the way in (the last 15 m before the node) and the way out (the first
  15 m after): under 25 degrees straight, 25-55 slight, 55-125 turn, above 125 sharp, above
  160 "Turn round"; left or right by sign.
- **A cue is written** at a junction (a node with another exit a bicycle could take) where
  the route turns more than 25 degrees, a T-junction included (the first design's rule,
  "does not take the straightest exit", gave no cue where both exits of a T are equally far
  from straight). None where a named road is followed as the straightest exit however it
  bends; none for a bend of less than 55 degrees whose side road lies more than 60 degrees
  off the line; none at a node with no other exit. Going nearly straight on while another
  exit is straighter still gives "Keep left" / "Keep right".
- **Forks:** the exit taken and another one within 35 degrees of each other and of straight:
  "Keep left" / "Keep right" (not for a side road 20 degrees or more off a named road that
  goes straight on).
- **Roundabouts** (attr bit 14): one cue where the route enters, "Roundabout, exit N",
  counting the exits passed up to the one taken, with the name of the road it leaves by;
  nothing on the roundabout.
- **Where riding ends:** "Walk" (a way the bicycle is pushed along), "Steps", "Ferry";
  "Ride" where it starts again.
- **Name:** the name of the edge after the turn, from the shape payload ("Mare St", "A10").
- **Two cues less than 15 m apart are told together**, at the first one's place: "Left,
  then right" (ahead: "Left in 150 m, then right"), with the first one's tone and the name
  of the way after the second; the `turn_next` field shows "Left, Right". Of three in a row
  the third stands alone. (Review finding nav-4: the first used to be dropped, so 5 m before
  the left turn of a staggered junction the banner and the tone said "Right".) A route
  starts with "Start" and ends with "Arrive"; those two are never joined to a turn.
- Kinds are FIT `course_point` values (left 6, right 7, straight 8, slight / sharp 19-22,
  u-turn 23) and our own from 128 (depart, arrive, roundabout with the exit number, keep
  left, keep right, rejoin, walk, ride, ferry, steps), as companion-app.md 5.1.
- A cue holds the index of its point in the route's line; `cues.place()` gives it its
  distance along the line the matcher follows.
- **Announced twice** (`guide._cues`): early, 15 s ahead at the current speed (100-300 m):
  "Left in 150 m" with the street's name; and at the turn, 4 s ahead (20-50 m): "Left".
  One banner (the next cue replaces it) and a tone: `nav_left`, `nav_right`, or `nav_cue`
  for a roundabout, straight on, walk, steps, ferry. The `dist_next` and `turn_next` fields
  show the next cue all the time.
- **Imported routes get no cues on their own line** (it is not on the graph): none are
  announced while the rider follows one. The way back onto an imported route is a found
  route and has cues, the last one "Rejoin the route". Map-matching an imported line onto
  the pack to make cues for it is possible later with the same search.

King's Cross to St Paul's Cathedral (3.3 km, 151 nodes) gives 18 cues, among them "Left,
Vernon Rise", "Right, Great Percy St", "Right, Hatton Garden", "Slight left, Ludgate Hill".

## Link protocol additions (built; `feat` tag `nav`, `proto` stays 0)

Additive to [link-protocol.md](link-protocol.md) v0, where they are specified with examples
(section 3.10, decision 261230-135000-130): the phone names a place, the device does the
rest.

| op | arguments | results |
|---|---|---|
| `nav.goto` | `lat: int, lon: int` (1e-7 degrees), `name?: text` (48 characters and 80 bytes of UTF-8 kept), `go?: bool` | `nav: text` (the state) |
| `nav.status` | | `nav: text, name?, pct?, dist?, line?, left?, err?` |
| `nav.cancel` | | |
| `nav.recent` | `offset?: uint` | `places: [{lat, lon, name, t}], next?: uint` |

States: `idle`, `waiting`, `searching` (`pct`), `preview` (`dist`; `line: true` for a
straight line), `failed` (`err`: `too long`, `no way`, `no road`, `hotspot`, `wifi`, `memory`, `busy`,
`data`), `following` (`left`), `crow` (`left`). Events: `nav {state, name?, dist?, line?,
err?}` on every change, `nav_arrived {name?}`. `go: true` skips the preview only when the
ride is stopped and no menu is open. Error `busy` from `nav.goto` while a route import
converts. Engine: `c706.link.engine` (`op_nav_*`); device side: `AppDevice.nav_*` and its
listener on the guide. Vectors: session 6 of `tests/fixtures/link/vectors.json`.

## UI (`c706.ui.nav_ui`; built, decision 261230-135500-131)

**Preview** (`PreviewScreen`, a screen over the page; takes all input):

| | | | |
|---|---|---|---|
| ![](../../tests/golden/ui/nav_preview.png) | ![](../../tests/golden/ui/nav_preview_night.png) | ![](../../tests/golden/ui/nav_searching.png) | ![](../../tests/golden/ui/nav_too_long.png) |
| a found route | night | searching | the cap |
| ![](../../tests/golden/ui/nav_no_data.png) | ![](../../tests/golden/ui/nav_hotspot.png) | ![](../../tests/golden/ui/nav_banner_ready.png) | ![](../../tests/golden/ui/nav_turn_banner.png) |
| no routing pack: a straight line | refused: hotspot | while riding: the banner first | a turn |

- Title: the destination's name ("Map point" for a long tap, "Start"). Under it the length,
  the estimated time and the climb; the map fitted to the route, north up, without labels,
  the start green and the destination red (without a map pack, and until the worker has
  drawn the tiles: the line alone); the
  elevation profile with its climbs (`route_view.draw_profile`, or "No elevation data"); the
  two largest road-type shares; then the notes ("Includes steps", "Includes a ferry", "Uses
  300 m of gravel": what a None setting had to use; "130 m on foot"), or the third share
  when there are none.
- **C or a tap on Go** starts guidance and shows the map page; **A, B or Cancel** drops the
  plan. While searching: "Finding route", a progress bar, the straight-line distance, Cancel
  only. Before the first fix: "Waiting for GPS".
- **Failures** on the same screen: the title and text of "A destination" above, a line saying
  that steps and ferries are not allowed when that may be why ("Route too long", "No way
  found"), and **C Straight line** beside Cancel.
- **A straight-line plan**: the distance, "Straight line", the line on the map, the reason
  ("No routing data here", "Routing is off"), "Distance and direction only, no turns.", Go /
  Cancel.
- **When it opens:** asked for on the device (map, recent, back to start, postcode): at
  once, and with no banner beside it (decision 261230-202000-172). From
  the phone: at once when the ride is stopped and the rider is on a page; while riding or
  with a menu open a banner comes first ("Route ready" or "Straight line ready" / "<name>:
  tap to view", 20 s, the `nav_ready` tone; a failure: its title). A tap on the banner opens
  the preview, also with the touch lock on (owner); later it is under Menu > Navigation >
  "Route ready".

**A destination kept over a restart** (`KeptOffer`, decision 261230-161200-156):

| | |
|---|---|
| ![](../../tests/golden/ui/nav_continue.png) | ![](../../tests/golden/ui/nav_banner_continue.png) |
| stopped, on a page | while riding or with a menu open |

- Asked once per start, a second after the navigation core starts. Stopped with a page
  showing: "Continue navigation?" / "To <name>", **C Continue**, **A No**; it closes after
  20 s, which is no answer. While riding or with a menu open: the banner "Continue to
  <name>?" / "Tap to answer" (20 s, the `nav_ready` tone); a tap opens the question, also
  with the touch lock on.
- Continue shows the search ("Waiting for GPS", "Finding route") and then the route is
  followed; No forgets the destination.
- Unanswered it is the first row of Menu > Navigation: "Continue to <name>".

**Map long tap:** a long press on the map (not on a zoom or re-centre button, not on a
field) asks "Route here?" (A Cancel, C Route here) and opens the preview for "Map point". The
point is the one under the finger in the view as drawn, panned or rotated
(`MapView.world_at`). With the touch lock on while riding the long tap is ignored, as other
touches are.

**Menu > Navigation** (`nav_ui.navigation_menu`, after Routes in the main menu):

| | | |
|---|---|---|
| ![](../../tests/golden/ui/menu_navigation.png) | ![](../../tests/golden/ui/menu_navigation_pref.png) | ![](../../tests/golden/ui/menu_navigation_recent.png) |

- "Continue to <name>" while a destination kept over a restart waits for an answer: opens
  the question;
- a pending request ("Route ready", "Finding route", "Waiting for GPS", "Route not found"
  with the name): opens the preview;
- while guiding: "To <name>" with the distance to go, and **Stop navigation**;
- **Recent destinations** (the last 10, with the straight-line distance from here; choosing
  one opens its preview);
- **Postcode**, while a postcode file is installed: the keyboard, then the preview
  ([postcodes.md](postcodes.md));
- **Back to start**;
- **Routing** and **Re-routing** (switches);
- **Bigger roads, Small roads, Paths and tow paths, Cycle lanes, Gravel, Off-road**: each
  opens None / Less / More with a line saying what falls under it;
- **Allow steps and ferries** (switch, off by default);
- **Reset road preferences** (the six and the steps switch; not the two switches above);
- the routing packs installed with their size, and "© OpenStreetMap contributors"; or "No
  routing data: straight lines only".

Settings (`config/settings.json`, only values that differ from the defaults are stored):

| key | default | values |
|---|---|---|
| `nav_routing` | `true` | find routes on the device; off: straight lines |
| `nav_reroute` | `true` | find a way back when off the route |
| `nav_big`, `nav_small`, `nav_paths`, `nav_cycle`, `nav_gravel`, `nav_offroad` | 1, 2, 1, 2, 0, 0 | 0 None, 1 Less, 2 More |
| `nav_steps` | `false` | allow steps and ferries |

**On the map page:** the found route is drawn as any route; the way back to an imported
route and the straight line to a destination are a second, hollow line (`MapView.extra`).

**Banners** (`App.alert`, with the navigation sounds): "Left in 150 m" / the street, then
"Left" / the street (blue edge; one banner, replaced by the next cue); "Off route" /
"Finding a way back" or the distance (red, `nav_off`); "Route updated" / "3.2 km to go" and
"Way back found" / "1.5 km to the route" (green, `nav_ready`); "Off route" / "No way back
found: straight line"; each of these once per off-route episode ("Re-routing"); "Arrived" /
the name (green, `nav_arrive`); "Route ready" and "Continue to <name>?" (above). Distances
in banners are in the rider's units (review finding nav-6): metres to 10 m and kilometres,
or feet to 50 ft below 0.2 mi and miles ("Left in 350 ft", "3.1 mi to go").

## The phone side (built 2026-12-30; the design below, with what differs)

Built in the iOS app on branch `ios-destinations` (decisions 261230-160000-150 and -151);
[ios-app.md](ios-app.md), "Destinations", is the description as built, with the link forms
read, the order they are tried in and the network requests a shared place causes. It follows
the six steps below, except:

- step 4: the looked-up position is confirmed as text (name, position, how it was found),
  not on a map (a map would load map tiles, a request the app does not make), and the
  geocoder is hinted with the centre of the map the link shows, not the phone's position
  (the app asks for no location permission);
- step 5: no "send and go" (`go`): the preview on the C706 is the confirmation;
- step 6: the Destinations tab has the waiting place, a field for a link or coordinates and
  the recent places with "Send again"; the search field and the map to drop a pin are not
  built;
- not run on an iPhone yet: the spike on real Google and Apple shares of step 3 is still to
  do, with the built parser.

The owner's flow: share a location from Google Maps (or Apple Maps) to the app; the app sends
the destination; the C706 routes. The phone never routes.

1. **Share sheet.** The share extension that exists for route files
   (decision 261229-082555-53) also accepts `public.url` and `public.plain-text` and looks for
   a place. It keeps the item in the App Group inbox as today; the app sends it when it next
   has the link (a destination is small enough to send from the background when the BLE link
   is up).
2. **Coordinates from the link, without a network where possible:**
   - Google Maps long links: `@lat,lng,zoom` is the viewport, not the place; the place is
     `!3d<lat>!4d<lng>` in `data=`, or `?q=lat,lng`, `?query=lat,lng`, `/place/lat,lng`,
     `ll=`; documented `https://www.google.com/maps/search/?api=1&query=lat,lng`.
   - Apple Maps: `ll=lat,lng` (a pin), `coordinate=lat,lng`, `q=` with `sll=`; the unified
     URLs' `coordinate=`.
   - A `geo:lat,lng` URI and bare "lat, lng" text.
3. **Short links** (`maps.app.goo.gl/...`, `goo.gl/maps/...`, `maps.apple/p/...`): one HTTPS
   request following redirects, reading only the final URL (and stopping at Google's consent
   page host, whose `continue=` parameter holds the long URL). Needs a network; companion-app.md
   1.1 lists the risks (the format is undocumented and can change; to be captured from real
   shares in a first spike).
4. **No coordinates in the link** (a place shared by name, a `cid=` or `ftid=` link): geocode
   the shared text (the place's name and address, which Google puts beside the link) with
   `CLGeocoder.geocodeAddressString`, biased to the device's last position (`region`), and
   show the result on a small map to confirm before sending. `CLGeocoder` needs a network and
   is rate-limited by Apple; one request per share is well inside it.
5. **Send:** `nav.goto` with the coordinates and the place's name (the share's title, or the
   geocoder's). The app shows the device's state from the `nav` event: "Finding route",
   "Ready on the C706: 7.8 km", or the failure in the device's words.
6. **In the app:** a Destinations screen with the phone's own recent places, a search field
   (MapKit local search), a map to drop a pin, and "Send to C706". The device's recents come
   from `nav.recent`.

The share extension cannot talk to the device itself (no Bluetooth in extensions): it
writes to the inbox and the app sends. If the app is not running, iOS starts it on the next
BLE event from the bonded C706 (state restoration, as ride sync relies on); otherwise the
destination goes when the rider opens the app. The extension's confirmation says which.

## Phased plan

| phase | what | where | size |
|---|---|---|---|
| 0 (done) | pack format, builder, C core on the host, driver, cost model, measurements, tests | | |
| 1 (done) | `mod_c7route.c` (the `Router` over its own block, slices on the core-0 worker), `c7route` in the unix port, the same tests under MicroPython, `tools/route_bench.py` on the device | firmware | first numbers on a C706: "On the C706" |
| 2 (done) | navigation: the guide's states, the search thread, the found route as the active route in memory, crow-flies, the preview screen, map long tap, Menu > Navigation, recents and Back to start, `nav.goto` / `nav.status` / `nav.cancel` / `nav.recent` with vectors | `src/c706/route`, `ui`, `link` | |
| 3 (done) | re-routing: triggers on the matcher, recompute, re-join of imported routes, banners, sounds, turn cues with their two fields | `src/c706/route`, `ui` | a cue list page and cues stored in `.c7r` (CUES / STRS) are not built |
| 4 (done, not run on an iPhone) | phone: share-sheet places, link parsing, short links, CLGeocoder fallback, Destinations screen, against link-protocol.md 3.10 | `ios/` | a check with real Google and Apple shares on the iPhone is next |
| 5 | packs in the catalogue (an extra file per region under `files`, `"dir": "c706/maps"`: `mkcatalog.py scan --extra .c7n=routing:c706/maps`; the installer downloads it with the map pack), the monthly build job (UK in one process: 9 min, 5 GB) | tools, CI | small |

Not planned: a two-level graph or phone-side planning for long routes (the owner: long routes
from scratch are not the use case; the cap fails loudly instead).

## What does not work well, and what is not feasible

- **Trips round a long obstacle fail at the cap however short they are.** 2 % of random
  2-5 km trips in London with the default settings; they cross the Thames east of Greenwich,
  and all of them are found with "Allow steps and ferries" on (the Woolwich foot tunnel's
  stairs, the Woolwich ferry). The owner chose the switch, off by default (2026-12-30): a
  rider who wants those crossings turns it on.
- **Very long or winding trips** (the 30-50 km band: 14 % fail at 1.5 MiB) get "Route too
  long". By the owner's ruling that is accepted.
- **Hills are not in the cost.** The elevation data is too coarse at junction scale to choose
  between two streets by climb. A flatter route is not preferred.
- **Turn restrictions** (no right turn) are not read; one-way streets are. A route may ask
  for a turn that is banned for cars and, by the letter, for bicycles.
- **The big-road rule in the countryside:** all A roads at the national limit are "big", so
  the default goes round them on lanes; right for some riders, a long way round for others.
  "Bigger roads More" is the answer today.
- **Untagged tracks and bridleways are treated as off-road** (61-71 % of track km): with the
  default they are avoided, including the good ones.
- **Weighted search:** the route is not the cheapest by the settings, only within 1-3 %
  of it typically (10 % at worst over 240 random trips; up to 24 % when the retry weight was
  needed). Two searches of the same trip give the same route; a small change of start can
  give a visibly different one.
- **Ferries:** only those that say they take bicycles or carry vehicles; a ferry's timetable
  and fare are not known (one flat cost of 10 times its length). **Lifts** are used where
  they are nodes joining two ways (the Greenwich foot tunnel), not where they are ways.
  **Places closed at night** (parks, tow paths with `opening_hours`) are not known to be
  closed.
- **Imported routes get no cues** on their own line (only on a way back to them) and
  re-join only where a routing pack covers them. A way back joins the route's line where a
  road of the pack meets it; a route drawn off the mapped roads is joined at the nearest
  road.
- **A found route is not kept over a restart**, only its destination, and that as an offer
  the rider has to accept: the route found again from where the rider then is can differ.
- **The preview's map comes a moment after the rest of the screen:** its tiles are drawn on
  the core-0 worker (a `MapView` with a canvas of its own, freed when the preview closes);
  until they are there the route's line is shown on the map's background colour. Drawn on
  the UI task the map of a route across London stopped the UI loop for 1.2 s (verified on
  hardware 2026-12-30), which is why it is not.
- **Not feasible on this hardware:** address search on the device (no keyboard worth the
  name, no geocoding data): destinations come from the phone, the map or the recent list.
  Routing a 100 km ride from scratch: an estimate from the 30-50 km band, where one trip in
  ten already needs over 5 MB.
- **"Route too long" takes its time:** both weights are tried before the search gives up,
  6 s on the trip measured, 10 s inside the running app.
- **A search is slower in the app than alone** (three times: "In the running app"), and the
  UI loop has gaps of 0.25-0.5 s while one runs and when its route is first drawn. The
  summary's profile smoothing and the route object are plain Python in the search thread;
  moving them to C is the next step if this is felt on the road.

## Tests

`.venv/bin/python -m pytest tests/test_routing_*.py tests/test_nav_guide.py tests/test_ui_nav.py
tests/test_link_nav.py -q` (152 tests, about 2 s), plus the 7 of
`tests/mpy/test_routing_flow.py` and the 6 of `tests/mpy/test_nav_flow.py` under the
MicroPython unix port:

- `test_routing_tags.py`: what is forbidden, access overrides, classes, walked ways and the
  `--walk` modes, UK rights of way, big roads by speed limit and lanes, mph / km/h / speed
  types, one-way and contraflow, infrastructure, surfaces and every default, tow paths, cycle
  routes, names, node flags; steps as carried stretches, ferries that take bicycles and those
  that do not, the ways to a ferry, indoor ways, pedestrian squares, walked crossings.
- `test_routing_build.py`: edges cut at junctions only, shapes and names round trip in the C
  core and the reference, simplification, long runs and loops, tiles and cross-tile edges at
  zooms 13-16, signal / barrier / blocking nodes, pieces that cannot be reached and left,
  tow paths beside a canal, elevation from a DEM, header and directory (CRC, blocks),
  determinism, a build from `tests/data/maps/tiny.osm` with pyosmium, the Oakham fixture; a
  ferry, its jetty and steps read from an `.osm` file with `--stats` and `--entry`; what only
  steps reach is marked and an island beyond a ferry is not; a country read from overlapping
  parts takes each way once; a ferry line with its points 60 km apart.
- `test_routing_search.py`: the C core against the Python reference on six random networks
  with random settings (same snaps, same cost, the same answer to "no way") and on 56 trips
  across the Oakham fixture; the weighted bound; the heuristic never above the true length
  (this found a rounding error in its constants); one-way streets; a class with factor 0;
  the default against a big road, a main road, More and None; None with a reported fallback,
  also when it is the only way; every one of the six settings moving the route; the order of
  the levels over all 4096 cost indexes; stricter-of-two for an unpaved tow path; lanes and
  tracks on roads; signals; the cap (clean failure, no route kept, block freed, the router
  usable again), every other cap, the weighted retry, tiles read one at a time with a small
  cache giving the same route, the cache kept between searches, damaged tiles, cancel,
  snapping (also from the next tile), route geometry, re-join targets, the summary and its
  profile; steps and ferries not used unless allowed and dear when they are (C core and
  reference), "Includes steps" / "Includes a ferry", snapping past what only steps reach.
- `test_routing_cues.py`: `c7route.trace` against the Python reference on random networks
  and the Oakham pack (records and points equal), the integer bearing against `atan2`, a
  point buffer that grows; cues on hand-made towns: none straight through junctions, bends
  and past driveways, turns named after the street turned into, T-junctions, the turn onto
  the destination's street, forks, roundabout exit numbers, walked stretches, steps and
  ferries, merging; the line in the matcher's plane against the direct projection.
- `test_routing_search.py` also: the search's progress (C and reference agree), re-join
  targets (the window, the costs owed, the route's end), and the unweighted re-join being
  the cheapest of all targets.
- `tests/mpy/test_routing_flow.py`: under MicroPython with 32-bit floats, over the unix
  port's native `c7route` (the device's binding) and over `pyroute`: the pack reader with
  its staged bytearray reads, the cost table, the driver giving the host C core's cost and
  length on the Oakham pack, the same points, junction records and cues from both, the
  binding's cap (`MEM_MAX`), `close()` and its errors, the slices going through the map
  worker's entry (`c7map.aux_info`). (It caught `Exception.__init__`,
  which MicroPython does not have.)
- `test_nav_guide.py` (28 tests, the navigation core over the Oakham pack with a small app):
  a destination found, previewed and followed; waiting for the first fix; bad coordinates;
  the straight line without a pack, with routing off and after a failure; the hotspot
  refusal; "Route too long" keeping nothing; no road near the point; "send and go" only when
  idle; a new request beside running guidance; ten recent places, newest first, the same
  place once; back to start, over a restart and replaced by the next ride; a destination
  kept over a restart offered once, followed on the rider's yes, forgotten on No, a cancel
  or another destination; the estimated time from the ride history; progress, the two announcements
  of a turn with their tones, arrival; leaving the route recomputes it (the thresholds, the
  20 s gap, "Route updated"); nothing while stopped or with re-routing off; three failed
  searches and the retry 300 m on; an imported route re-joined within the window, the detour
  dropped at the join; an imported route as before with re-routing off; loading a route ends
  guidance; the eight telemetry fields as page sources and their values for a found route, a
  straight line and an imported route with a way back; the distance to go before the
  route is reached.
- `test_ui_nav.py` (21 tests, the real app with the test HAL, 19 golden images in
  `tests/golden/ui/nav_*.png` and `menu_navigation*.png`): the preview with Go by key and by
  tap, Cancel, the night theme, without a map pack; the waiting and searching screens; the
  cap with "Straight line"; the hotspot refusal; no routing data; while riding the banner
  first and its tap under the touch lock; a failure as a banner; the turn banner replaced by
  the next; Menu > Navigation with its switches, a preference's list, the reset; recent
  destinations, Stop navigation and Back to start; the map's long tap to the point under the
  finger, not on a button, not under the touch lock; the straight line drawn on the map page;
  the question about a kept destination when stopped, its banner while riding, its menu row,
  Continue before the first fix, No, and a route loaded beside it.
- `test_link_nav.py` (20 tests): link-protocol.md "Tests".
- `tests/mpy/test_nav_flow.py` (6 tests under the MicroPython unix port, native `c7route`):
  destination, preview, follow, cues and arrival; a re-route; the straight line and the
  destination kept and offered after a restart; names cut at a character, a damaged time,
  feet and miles; the event log's "nav:" lines.
- `test_navlog.py` (17 tests): the navigation's lines in the event log (diag.md, "Tests").
- `test_triage_nav.py`: the tests of review findings 15a, 16e and 17c pass without their
  `xfail` mark.
- `test_fable_review_nav.py` (54 tests) and `test_fable_review_c.py` (7): the findings of the
  independent review of 2026-12-30 (docs/reviews/261230-fable-review.md), all without an
  `xfail` mark now. Navigation: one "Off route" per episode, the back-off schedule (20, 40,
  80, 160, 320 s), the 300 m rule, a new episode after the new route was reached, the same
  for a way back, "No way back found" once; a route loaded beside a kept destination; the
  staggered junction and `cues.place()`; no promise without a pack, with routing off, the
  hotspot on or outside the pack; units; names in bytes; one search at a time with a model
  of the device's thread (a re-route cancelled for a destination, two destinations, cancel,
  memory looked at when the waiting search starts); two overlapping packs; the cost table
  kept; a damaged time; a way back for a replaced route; no search while Wi-Fi is on for
  Menu > Maps, its pack list is open or a download runs, and the installer kept out until a
  cancelled search's thread has ended; a pack that is cut short. C track: a second map view waiting for the worker
  and both canvases right, one view not cancelling or collecting another's batch, the cache
  size wrap in `c7route_init`, the staging buffer given back, the route's ends with 32-bit
  floats (under the unix port), a wild shape delta refused.
- Fixture: `tests/data/routing/oakham.c7n` (84 KB; `tests/data/routing/README.md`).

## Not done

- The phone side ("The phone side"); the EU countries' packs ("Packs for the device").
- Cues for imported routes (map-matching the line onto the pack); a list of the cues ahead;
  cues written into a `.c7r`; saving a found route as a route file.
- A destination's bearing against the heading as an arrow field (`dest_bearing` is a compass
  direction); a pin on the map at the destination.
- Review findings about routes left open (docs/reviews/261230-external-review-triage.md): 15b,
  16a, 16b, 16c, 16d, 16f, 16g, 17a, 17b.
- Turn restrictions, turn costs, opening hours, lifts mapped as ways, ferry timetables.
- The route's elevation profile smoothed in C (the largest cost after the search on long
  routes, and the longest stretch the UI loop waits for); reading several tiles per eMMC
  read (reads are half of a search); the search thread's priority below the UI task's.
- Dead-end flags in the pack (edges that lead only into a cul-de-sac need not be searched
  unless the destination is there): an estimated quarter fewer labels in suburbs.
- A two-way search; packs built in parts for machines with less than 5 GB (`--parts` reads
  in parts but still holds the whole graph: 4.7 GB for the United Kingdom).
- A search over two packs (a trip from one country's pack into the next beyond the margin
  fails with "Ends in different packs", decision 261230-230000-190); margins on the borders
  with countries that have no extract here (Switzerland, Norway, the non-EU Balkans,
  Ukraine, Belarus, Russia, the microstates). (Routing packs are opened for one search
  only; the builder's `--entry` still writes a `"net"` object, which nothing on the device
  reads. Overlapping boxes: `packs_for` gives every pack that holds both ends, the smallest
  first, and the search goes on to the next when one has no road at an end or no way
  between them, review finding nav-9.)
- Per-country access rules (cycling on footways and tracks, `bicycle=use_sidepath` in
  Germany and the Netherlands): the access tables are still the United Kingdom's.
- Map-matching an imported route onto the pack (cues for imported routes, better re-joins).

## Packs for the device (owner, 2026-12-30)

The owner wants packs for the United Kingdom, the EU countries (the Canary Islands included)
and South Africa. The first three are built and published (2026-12-30: `gb`, `es-canarias`,
`za`; sizes under "Measured", the runbook and the plan for the EU countries with sizes per
country in [packs.md](packs.md)). The 27 EU countries, South Africa with Lesotho and
Eswatini and the Canary Islands again are built and checked (2026-12-31, packs.md "The
second set": routing packs 2.3 MB for Malta to 940 MB for Germany and 929 MB for France,
5.5 GB for the 27; 0.09 to 0.47 of the extract), on the host since 2026-12-31. One pack per country, from the country's Geofabrik
extract (`build.py SRC --bbox BOX --dem PACK`).

Measured: United Kingdom 419 MB from a 2.31 GB extract (0.18 of the extract's size), Greater
London 17.9 MB from 131 MB (0.14), the Canary Islands 13.2 MB from 61 MB (0.22), Cumbria
6.8 MB from 46 MB (0.15). The share depends on how much of an extract is buildings and land
use (not read) against roads and tracks, so the estimates below, at the United Kingdom's 0.18
of the extract sizes Geofabrik listed on 2026-12-30, could be a third lower for countries with
complete building data (France, the Netherlands) and a fifth higher where tracks dominate:

| pack | extract | estimate |
|---|---|---|
| United Kingdom | 2.2 GB | 419 MB (measured) |
| Germany | 4.6 GB | 830 MB |
| France | 4.8 GB | 860 MB |
| Italy | 2.1 GB | 380 MB |
| Poland | 2.0 GB | 360 MB |
| Spain | 1.4 GB | 250 MB; the Canary Islands alone 13.2 MB (measured) |
| Netherlands | 1.3 GB | 235 MB |
| Sweden | 1.0 GB | 180 MB |
| Czech Republic | 913 MB | 165 MB |
| Austria | 781 MB | 140 MB |
| Finland | 746 MB | 135 MB |
| Belgium | 670 MB | 120 MB |
| Denmark | 477 MB | 85 MB |
| Portugal | 412 MB | 75 MB |
| Ireland and Northern Ireland | 402 MB | 70 MB |
| Slovakia, Greece, Romania, Hungary, Slovenia | 301-335 MB each | 55-60 MB each |
| Lithuania, Croatia, Bulgaria | 173-215 MB each | 30-40 MB each |
| Latvia, Estonia | 120-136 MB | 22-25 MB each |
| Luxembourg, Cyprus, Malta | 9-46 MB | 2-8 MB each |
| South Africa | 407 MB | 75 MB estimated; **211 MB measured** (0.49 of the extract) |

All 27 EU countries together: about 4.4 GB by this estimate (3-5 GB), against 6.5 GB of eMMC
that also holds the map packs (the UK map pack alone is 673 MB): the packs are per country,
installed like map packs, not all at once.

Build cost, from the United Kingdom's (10 minutes on one core with elevation, 4.9 GB of RAM
for 2.31 GB): about 2.1 bytes of RAM per byte of extract in one process, so Germany and
France need about 11 GB each; `--parts` saves 4 % of that. South Africa needed 8 bytes per
byte: the estimate holds for extracts that are mostly buildings, as Europe's are. A pack must stay under 4 GiB
(FAT32); the largest estimate is a quarter of that. Tag defaults were written for the UK and
Spain: access defaults of other countries (bridleways, tracks) need checking before their
packs are published ("OSM tag mapping"; South Africa's check is in packs.md).

## Owner decisions (2026-12-30)

The ten questions this document ended with, and the owner's answers (decision
261230-125600-127):

1. **Steps and ferries:** used only if the rider explicitly allows them, with a switch "Allow
   steps and ferries", default off. Both are in the pack; with the switch on they are used at
   a high cost; the preview says "Includes steps" or "Includes a ferry". Built ("OSM tag
   mapping", "Cost model").
2. **"Tow paths":** the slider also covers park paths, tracks and bridleways and is labelled
   "Paths and tow paths". Built.
3. **Memory:** a 1.5 MiB search block with one retry (weight 1.5, then 2.5), then "Route too
   long" (Cancel, plus the crow-flies option). A route search is refused while the Wi-Fi
   hotspot is on, with a clear message. Built ("Navigation", "UI").
4. **Plain footways** stay out unless tagged as allowed for bikes. As built.
5. **Rural A roads** stay "big". As built.
6. **Tracks and bridleways with no surface tag** count as off-road. As built.
7. **A destination or new route arriving while riding** shows a banner first; tapping it
   opens the preview. Built ("UI").
8. **Re-joining an imported route** aims for the next 3 km (plus 200 m back) and never skips
   further ahead by itself. Built ("Re-routing").
9. **Estimated time** uses the ride-history average speed, or 20 km/h when there is no
   history ("Cost model"). Navigation telemetry fields (distance remaining, time remaining,
   arrival time, off-course distance, the next turn, bearing and distance to the destination)
   work for imported routes, computed routes and crow-flies destinations alike. Built
   ("Telemetry fields").
10. **Packs:** the United Kingdom, the EU countries (the Canaries included) and South Africa
    ("Packs for the device").
