# Maps

Offline vector maps for the map page: region packs built on a host (or in CI) from
OpenStreetMap extracts, downloaded to the eMMC over Wi-Fi or copied over USB, and drawn by a
small C renderer. Decisions: 261227-224543-04 (packs over Wi-Fi, owner), 261227-232924-12
(pack format), 261227-232925-12 (hosting, proposed), 261229-181500-97 (sea areas),
261229-181500-98 (the UK and Canary Islands packs, country builds in parts),
261230-160500-147 (the first published set). Building, checking and publishing a country
step by step: [packs.md](packs.md).

```
OSM .pbf ──tools/mappack/build.py──▶ region.c7m ──(static host, catalog.json)──▶ eMMC
                                                                                  │
  MapView.render ◀── Pack (LRU of payloads) ◀───────────────────────────────────────┘
      │  c7map.render_tiles (C: decode + transform + clip)  ─▶ c7gfx polyline/fill (C)
      └─ route / track: c7map.polyline;  position arrow: gfx
```

| piece | file |
|---|---|
| format constants, header parsing | `src/c706/maps/fmt.py` |
| pack reader, tile reads in file order | `src/c706/maps/pack.py` |
| tile cache outside the GC heap (`Arena`, `buffer()`) | `src/c706/maps/arena.py` |
| projection (integer world units) | `src/c706/maps/proj.py` |
| styles (day, night) | `src/c706/maps/style.py` |
| route / track overlays | `src/c706/maps/overlay.py` |
| `MapView` | `src/c706/maps/view.py` |
| catalogue, downloads | `src/c706/maps/catalog.py` |
| tile renderer (C) | `firmware/cmodules/c706gfx/core/c7map.[ch]`, binding `mod_c7map.c`, host twin `sim/hostmods/c7map.py` |
| builder, inspector, preview, bench | `tools/mappack/` (`build.py`, `classes.py`, `geom.py`, `labels.py`, `sea.py`, `regions.py`, `encode.py`, `packwriter.py`, `mkcatalog.py`, `mapdump.py`, `preview.py`, `bench.py`) |
| labels, waypoints, user POIs | `src/c706/maps/labels.py`, `marks.py`, `userpois.py` ([map-labels.md](map-labels.md)) |
| tests | `tests/test_maps_*.py`, data in `tests/data/maps/`, goldens in `tests/golden/maps/` |

## Region pack format (`.c7m`, version 1)

All integers little-endian. Offsets are from the start of the file. Files stay below 4 GiB
(FAT32 limit; the writer refuses larger ones).

### Layout

```
header (64 bytes) | level table (nlevels x 32) | metadata JSON | pad to 16
per level: block index (nblocks x 4) | pad 16 | directory (count x 12) | pad 16
pad with zeros to a multiple of 512 = data_off | tile payloads
```

### Header

| off | type | field |
|---|---|---|
| 0 | 4 bytes | magic `C7MP` |
| 4 | u16 | format version = 1 |
| 6 | u16 | header length = 64 |
| 8 | u32 | flags: bit 0 = some tiles are raw-deflate compressed; bit 1 = tile payloads end with a label group ([map-labels.md](map-labels.md)) |
| 12 | u32 | file size |
| 16 | 4 x i32 | bounds: min lon, min lat, max lon, max lat, `round(degrees * 1e7)` |
| 32 | u32 | build time, Unix seconds |
| 36 | u8 | number of levels (at most 8) |
| 37 | u8 | log2 of the tile extent = 12 (4096 units per tile) |
| 38 | u16 | area buffer in tile units (8) |
| 40 | u32 | metadata offset |
| 44 | u32 | metadata length |
| 48 | u32 | level table offset (64) |
| 52 | u32 | data offset (start of tile payloads, a multiple of 512) |
| 56 | u32 | CRC-32 (zlib polynomial) of bytes 0..55; 0 = not set |
| 60 | 4 bytes | zero |

### Level record (32 bytes each, increasing zoom)

| off | type | field |
|---|---|---|
| 0 | u8 | stored zoom |
| 1 | u8 | lowest display zoom this level is meant for |
| 2 | u8 | highest display zoom this level is meant for |
| 3 | u8 | zero |
| 4 | u32 | tile count |
| 8 | u32 | directory offset |
| 12 | u32 | number of directory blocks = ceil(count / 256) |
| 16 | u32 | block index offset |
| 20 | u32 | entries per block = 256 |
| 24 | 4 x u16 | min x, min y, max x, max y of the level's tiles (0 when empty) |

The **block index** holds the u32 key of the first entry of each 256-entry block; the reader keeps
it in RAM (4 bytes per 256 tiles: 12 KB for a million tiles). A **directory entry** (12 bytes) is
`u32 key, u32 offset from data_off, u32 length`; bit 31 of the length marks a raw-deflate
payload (RFC 1951, no zlib header). Keys are Morton codes: bit i of x goes to bit 2i, bit i of y
to bit 2i+1 (x, y < 65536). Entries are sorted by key, and payloads are written in the same
order, so neighbouring tiles are near each other in the file. Identical payloads are stored
once (several entries share an offset).

Lookup: binary search the block index for the last block whose first key <= key, read that
block (3 KB, cached), binary search it, read the payload. One or two reads per tile. The device
reader (since 2026-12-28) loads whole level directories into RAM at open while they fit 1 MB
(`DIR_RAM_BYTES`), so a lookup there reads nothing; see "Tile I/O and memory".

### Metadata

UTF-8 JSON, keys sorted, no spaces (`json.dumps(m, sort_keys=True, separators=(",", ":"))`,
non-ASCII escaped as `\uXXXX`):

```json
{"attribution":"\u00a9 OpenStreetMap contributors","built":"2026-12-27T23:20:00Z",
 "classes":[["land_residential",1],["land_industrial",1],...,["motorway",0]],
 "enabled":["coastline","cycleway",...],"id":"gb-rutland","licence":"ODbL-1.0",
 "licence_url":"https://www.openstreetmap.org/copyright","name":"Rutland",
 "source":"rutland-latest.osm.pbf (2026-12-26T21:21:21Z)","tool":"c706-mappack 1",
 "version":"2026-12-27"}
```

`classes` lists every class id in order with its kind (0 line, 1 area), so the device styles a
pack by class name; `enabled` lists the classes the builder included. Packs with labels add
`"labels": {"v": 1, "classes": [label class names in id order]}`. Packs with sea areas
(below) start `classes` with `["water",1]` (the sea, class 0), list `sea` in `enabled` and add
`"sea": {"v": 1, "class": 0, "tile": "<hex of the all-sea payload>"}`.

### Tile payload

Tile-local coordinates: 4096 units per tile edge, origin at the tile's top-left (north-west)
corner, x east, y south. Lines stop at the tile edge; areas extend 8 units past it.

```
payload := u8 version (1) | varint ngroups | group*            groups in increasing class
group   := u8 class | u8 kind | varint nfeat | varint nbytes | body (nbytes bytes)
line    := varint npts (>= 2) | point*npts                       kind 0
area    := varint nrings (>= 1) | (varint npts (>= 3) | point*npts)*nrings     kind 1
point   := varint zigzag(x - cx) | varint zigzag(y - cy); then (cx, cy) = (x, y)
```

- `varint`: unsigned LEB128 (7 bits per byte, low group first, high bit = more), at most 5 bytes.
- `zigzag(v)` = `2v` for v >= 0, `-2v - 1` for v < 0.
- The cursor (cx, cy) starts at (0, 0) at the start of each group and runs on across its
  features and rings.
- Area rings: the first is the outer ring, the rest are holes; rings are implicitly closed (the
  first point is not repeated); orientation is not normalised (the renderer fills even-odd).
- Kind 2 is the label group: class 255, last in the payload, layout in
  [map-labels.md](map-labels.md) ("In the pack"). The renderer never reaches it (class 255 is
  above every style class); renderers skip groups of unknown kinds by `nbytes`.
- An area feature has at most 2000 points counting all rings plus 1 for the outer ring and 2
  per hole when it has holes; a line at most 2000 points. (The renderer's buffer is 2048.)

Example: class 3, one line group with features (0,0)-(10,0) and (10,5)-(4,5):
`01 01 03 00 02 0A | 02 00 00 14 00 02 00 0A 0B 00`.

### Stored levels and classes

| stored zoom | display zooms | Douglas-Peucker tolerance (units) | min area (px² at the stored zoom) | min line length (px) |
|---|---|---|---|---|
| 8 | up to 10 | 3 | 12 | 1 |
| 11 | 11-12 | 5 | 6 | 1 |
| 13 | 13-14 | 5 | 4 | 0.5 |
| 15 | 15-18 | 3 | 2 | 0.25 |

(16 units = 1 px at the stored zoom.) `Pack.level_for(zoom)` picks the highest stored zoom <=
the display zoom; below the lowest level it uses the lowest.

Classes in draw order (id = position); the levels each appears in; OSM tags in
`tools/mappack/classes.py`:

| id | class | kind | levels | main tags |
|---|---|---|---|---|
| 0 | land_residential | area | 11 13 15 | landuse=residential |
| 1 | land_industrial | area | 11 13 15 | landuse=industrial, commercial, retail, railway, garages |
| 2 | land_farm (optional) | area | 13 15 | landuse=farmland, farmyard, orchard, vineyard, plant_nursery |
| 3 | green | area | 11 13 15 | parks, gardens, pitches, golf, grass, meadow, cemetery, allotments, heath, scrub, wetland |
| 4 | wood | area | 8 11 13 15 | natural=wood, landuse=forest (zoom 8: 8x the min area) |
| 5 | water | area | 8 11 13 15 | natural=water/bay, waterway=riverbank/dock, landuse=reservoir/basin |
| 6 | building (optional) | area | 15 | building=* |
| 7 | coastline | line | all | natural=coastline |
| 8 | stream | line | 13 15 | waterway=stream, drain, ditch |
| 9 | river | line | all (zoom 8: rivers only) | waterway=river, canal |
| 10 | track | line | 13 15 | highway=track |
| 11 | path | line | 13 15 | highway=path, footway, bridleway, steps |
| 12 | railway | line | all (8: main rail; 11: no service tracks) | railway=rail, light_rail, narrow_gauge, tram, subway, monorail, funicular |
| 13 | cycleway | line | 11 13 15 | highway=cycleway; path/footway/bridleway with bicycle=designated |
| 14 | service | line | 15 | highway=service |
| 15 | minor | line | 11 13 15 | residential, unclassified, living_street, road, pedestrian |
| 16-20 | tertiary, secondary, primary, trunk, motorway | line | 11+ (primary..motorway: all; zoom 8 without _link) | highway=* and *_link |

Never included: `area=yes` highways, highway=proposed/construction/abandoned/platform/raceway.
Service..motorway are adjacent so the renderer can draw their casings as one run.

### Sea areas (decision 261229-181500-97)

With `--sea water_polygons.shp` the builder adds the sea from the OSM-derived water polygons
of https://osmdata.openstreetmap.de/ (`water-polygons-split-4326`: the sea between the
coastlines, split into 1 x 1 degree pieces that overlap by 0.0005 degrees; ODbL, © OpenStreetMap
contributors, so the pack's notice stays the OSM one). The sea is **class 0**, drawn under
everything, and the table above moves up by one (land_residential is 1, motorway 21). The
metadata names class 0 `"water"`, so firmware that predates sea areas styles it like inland
water. Packs built without `--sea` keep the ids above, byte for byte.

- Sea pieces are simplified like other areas but the outer ring is never dropped by size;
  islands (holes) under the level's minimum area are.
- **All-sea tiles:** a tile the sea covers completely (one clipped piece equal to the tile
  with its buffer, or overlapping rectangular pieces that cover it) is one rectangle
  `(-8,-8) (4104,-8) (4104,4104) (-8,4104)`: the payload `01 01 00 01 01 0D 01 04 0F 0F A0 40 00
  00 A0 40 9F 40 00`, stored once in the file. Clipping stops as soon as a piece covers a whole
  range of tiles, so open sea costs nothing per tile.
- **Tiles left out:** the first level (zoom 8) stores every tile of the box. A higher level
  stores an all-sea tile only when its parent tile (the previous level's tile containing it)
  is not all sea. A tile with any land, line or label is always stored. So all-sea tiles sit
  only in the coastal ring of parent tiles: the UK pack stores 28,088 all-sea zoom-15 tiles
  of 570,672, out of 1.71 million tiles in its box.
- **Reading:** `Pack.is_sea(li, x, y)` is True for a missing tile whose nearest stored ancestor
  (lower levels, highest first) is the all-sea payload (read and compared once, then known by
  its file offset); `MapView` draws `Pack.sea` (the payload from the metadata) for such tiles,
  and `Pack.tile_range(li)` widens a level's tile range to the pack's first level so open sea
  beyond the stored tiles is reached. Missing land tiles (nothing in them) still draw as
  background.
- **Older firmware** draws stored sea in the water colour and left-out sea as background:
  open sea outside the coastal parent tiles looks like land there, as before sea areas.

## Builder (`tools/mappack/build.py`)

```
.venv/bin/python tools/mappack/build.py extract.osm.pbf -o gb-rutland.c7m --id gb-rutland \
    --name Rutland [--with building,land_farm] [--deflate] [--bbox minlon,minlat,maxlon,maxlat] \
    [--version 2026-12-27] [--built UNIX] [--entry gb-rutland.json --url gb-rutland.c7m] \
    [--sea water-polygons-split-4326/water_polygons.shp] [--no-labels]
.venv/bin/python tools/mappack/regions.py plan|build ...   # country packs, below
.venv/bin/python tools/mappack/mkcatalog.py -o catalog.json gb-*.json nl.json
.venv/bin/python tools/mappack/mapdump.py pack.c7m [--classes | --deflate | --tile 15/x/y]
.venv/bin/python tools/mappack/preview.py pack.c7m -o view.png --lat .. --lon .. --zoom 15 [--heading 30] [--theme night]
.venv/bin/python tools/mappack/bench.py pack.c7m [--zooms 10,12,15] [--grid 5]
```

Needs `osmium` (pyosmium 4.x, installed in `.venv`; only `read_osm()` uses it). Rutland (2 MB
PBF) builds in 2 s, Bristol (13 MB) in 12 s; memory grows with the extract (everything is held
in RAM), so country builds need a CI machine with several GB or a split by area (not done).

The steps are written so a second implementation (for example in Swift on the phone) can
produce the same bytes. `tools/mappack/geom.py` and `build.py` are the reference; this list
describes them, and `tests/data/maps/tiny.c7m` (built from `tiny.osm` with the arguments in
`tests/data/maps/README.md`) pins the result. All arithmetic is IEEE double.

1. **Read.** Ways with tags, node locations as degrees. Areas from the osmium multipolygon
   assembler (closed ways and type=multipolygon relations): per outer ring, that ring then its
   inner rings, each without the repeated closing point. Feature id: `(0, way id)` for lines,
   `(1, osmium area id)` for areas (`2 * way id` or `2 * relation id + 1`).
2. **Classify** (`classes.classify`): lines in `LINE_PRIORITY` order, areas in `AREA_PRIORITY`
   order, first match wins; footway/path/bridleway with `bicycle=designated` are cycleways.
3. **Project:** `x = (lon + 180) / 360`, `y = 0.5 - ln((1 + s) / (1 - s)) / (4 pi)` with
   `s = sin(lat * pi / 180)`, lat clamped to +-85.05112878; level units `X = x * 2^z * 4096`.
4. **Per level**, features sorted by (class id, feature id), classes not in the level and
   features failing `LEVEL_FILTERS` skipped:
   - lines: drop if the length < `min_len * 16` units; Douglas-Peucker with the level's
     tolerance (iterative; the farthest point from the chord, the first on ties, is kept when its
     distance exceeds the tolerance);
   - areas: drop if the outer ring's absolute shoelace area < `min_area * 256 * AREA_SCALE`;
     drop holes under `min_area * 256`; rings simplified by splitting at the point farthest from
     the first point (first on ties) and running Douglas-Peucker on both halves.
5. **Tile:** the tile range of the bounding box (areas grown by the 8-unit buffer) is split
   recursively in halves along its longer side (x when equal; `mid = (t0 + t1) // 2`), clipping
   the geometry to each half (grown by the buffer) before recursing, and to the tile at the
   leaves. Lines: Liang-Barsky per segment, a new piece starting where the line enters the box.
   Areas: Sutherland-Hodgman per ring against x >= x0, x <= x1, y >= y0, y <= y1 in that
   order; an outer ring with < 3 points drops the feature, holes with < 3 points are dropped.
   With `--bbox`, tiles outside the box's tile range at that level are not written.
6. **Per tile, per class** (classes ascending, pieces in feature-id order, each feature's pieces
   in the order step 5 produced them): quantise to tile-local integers with `floor(v - origin +
   0.5)`, dropping consecutive repeats (and for rings a last point equal to the first); lines
   with < 2 points are dropped. Lines: join pieces whose ends meet where exactly two piece ends
   share a point (`merge_lines`: for each unused piece in order, extend forward, then backward),
   then drop exactly collinear middle points lying between their neighbours, then split lines
   longer than 2000 points into pieces sharing their end points. Areas: drop collinear points
   per ring the same way (rings with < 3 points as in step 5), then split features over the
   point limit into quarters of the tile area (recursively, re-quantising).
   With `--sea`: sea features (class 0) come first; their outer rings skip the size filter; a
   clipped piece covering a whole range of tiles (in the recursion of step 5) or overlapping
   rectangular pieces covering a tile (after it) mark those tiles all sea instead of emitting
   pieces; the tile range is also cut to the box before clipping (`--bbox` or a part).
7. **Labels** (unless `--no-labels`): the label group of the tile ([map-labels.md](map-labels.md),
   "Builder steps"), appended after the geometry groups; a tile with only labels is written.
8. **Encode** groups (classes ascending) as above; tiles with no groups are not written. With
   `--sea`: an all-sea tile with other groups gets the rectangle as its class-0 group; an
   all-sea tile with nothing else is written on the first level, and on the others only when
   its parent tile is not such a tile (levels are built in increasing zoom).
9. **Write:** levels in increasing zoom, tiles sorted by Morton key, payload deduplication by
   identical bytes (first occurrence stored); with `--deflate`, a payload over 64 bytes is stored
   deflated (zlib level 9, raw, window 2^15, memLevel 9) when that is under 90 % of its size.

## Country packs (`tools/mappack/regions.py`, decision 261229-181500-98)

`build.py` holds the whole extract in Python objects, about 25 bytes of RAM per byte of PBF
(Canary Islands: 61 MB PBF, 1.5 GB), so the 2.3 GB UK extract cannot be built in one go.
`regions.py` cuts the region box into **parts of one zoom-8 tile** each (1.4 degrees of
longitude; 135 parts for the UK box), builds the parts in parallel processes and merges their
tiles into one pack. Every tile of every level belongs to exactly one part (a zoom-8 tile
contains all its descendants), and each part's extract reaches 0.05 degrees beyond it
(`osmium extract -s smart`: complete ways and multipolygons), so the part's tiles are
complete. All-sea parents are always in the same part as their children. A part with no OSM
data (open sea, Ireland, France) still gets its sea. The merged pack matches a whole build
except that rings may start at another vertex (`test_parts_cover_each_tile_once...`).

```
R=work/gb; SHP=water-polygons-split-4326/water_polygons.shp
.venv/bin/python tools/mappack/regions.py plan --bbox=-8.7,49.8,1.8,60.9 --dir $R \
    --pbf united-kingdom-latest.osm.pbf          # writes plan.json, extracts-00..13.json
# osmium-tool in a container (an image with Fedora's osmium-tool package), once per config:
podman run --rm --userns=keep-id -v $PWD:$PWD:z -w $PWD osmium \
    osmium extract -c $R/extracts-00.json -s smart --overwrite united-kingdom-latest.osm.pbf
.venv/bin/python tools/mappack/regions.py build --dir $R -o gb.c7m --id gb \
    --name "United Kingdom" --sea $SHP --jobs 6 --version 2026-12-28 --entry gb.json --url gb.c7m
```

One osmium config with all 135 extracts was killed at 30 GB; ten extracts per run take 25 s
each (14 runs, 5.4 minutes for the UK). A run of ten is not small either: South Africa's
were killed under a 12 GB limit and passed under 26 GB (osmium's id sets grow with how far
apart the parts' node ids lie, not with the extract). Measured on the development machine
(20 cores, 62 GB; UK and Canary Islands 2026-12-29, South Africa 2026-12-30):

| step | UK (2.3 GB PBF) | Canary Islands (61 MB PBF) | South Africa (427 MB PBF) |
|---|---|---|---|
| extracts | 5.4 min, 3.0 GB of part files (largest: central London, 313 MB) | not needed (`build.py`) | 2.1 min in 15 runs, 143 parts, 499 MB (largest: Durban, 55 MB) |
| build | 13.5 min wall with 6 jobs (16 min with 5), 82 min CPU; largest part 6.8 min, 5.2 GB RAM | 89 s, 1.5 GB RAM | 2.8 min with 6 jobs, 17 min CPU; largest part 105 s, 1.3 GB RAM |
| DEM (`tools/dem/build.py`, 3") | 55 s | 6 s | 3.7 min (195 one-degree cells, all land) |

That is 35 to 39 CPU-minutes per GB of extract for the map pack.

## Catalogue and downloads

`catalog.json` (built by `mkcatalog.py`, parsed by `c706.maps.catalog.parse`):

```json
{"catalog": 1, "generated": "2027-01-01T03:00:00Z",
 "attribution": "\u00a9 OpenStreetMap contributors", "licence": "ODbL-1.0",
 "licence_url": "https://www.openstreetmap.org/copyright",
 "groups": ["United Kingdom and Ireland", "Europe", "Africa"],
 "regions": [{"id": "gb", "name": "United Kingdom", "group": "United Kingdom and Ireland",
              "version": "2027-01-01", "format": 1,
              "bounds": [-8.7, 49.8, 1.8, 60.9], "size": 672674792, "labels": 1,
              "sha256": "<64 hex>", "url": "gb-2027-01-01.c7m",
              "built": "2027-01-01T02:41:00Z",
              "dem": {"format": 1, "version": "2027-01-01", "res_arcsec": 3, "size": 28311552,
                      "sha256": "<64 hex>", "url": "gb-2027-01-01.c7d",
                      "attribution": "...", "licence": "..."},
              "files": [{"kind": "routing", "dir": "c706/maps", "name": "gb.c7n",
                         "version": "2027-01-01", "size": 100663296, "sha256": "<64 hex>",
                         "url": "gb-2027-01-01.c7n"}]}]}
```

`url` may be relative to the catalogue URL. Regions with an unknown `format` are ignored. The
device keeps packs in `<storage_root>/c706/maps/<id>.c7m`, and the routing pack beside it
(`<id>.c7n`, `"dir": "c706/maps"`: the folder `c706.routing.pack` reads).

**What the device refuses** (2026-12-30, fable review net-2 and net-6, decision
261230-164500-153): an address that is not `https://` once `base` and the catalogue's own
address are applied, for the map, the `dem` or any extra file ("The map list names an address
that is not HTTPS": the whole catalogue, not only that entry); a `size` that is not a whole
number of bytes, zero or more (negative, a fraction, infinity, text: the region is refused,
a bad `dem` or extra file is left out); more than 512 regions. `catalog.parse(...,
secure=True)` is the device's call; without `secure` (the tools) addresses are not checked.

**Additions to format 1** (2026-12-30, decision 261230-132700-135; all optional, `"catalog"`
stays 1, parsers that do not know them ignore them):

| where | key | meaning |
|---|---|---|
| top | `groups` | group names in display order; groups not listed follow by name, entries without a group come last under "Other" |
| top | `base` | where the files are when not beside the catalogue: absolute, or relative to the catalogue's URL; a relative `url` is joined to it |
| region | `group` | the heading the entry is listed under |
| region | `files` | extra files installed and removed with the entry, after the map and the DEM |
| file | `kind` | what it is (`routing` ...); free text other than `map` and `dem`. The installer does not interpret it |
| file | `dir` | folder on the device, relative to the storage root: under `c706/`, at most three levels below, names of letters, digits, `-`, `_`, `.`; not `c706/config`, `rides`, `logs`, `diag`, `routes` |
| file | `name` | the file's name in `dir`; default `<region id>` plus the extension of `url`. Not ending `.part`, `.state`, `.tmp` |
| file | `size`, `sha256`, `url` | as for the map pack |
| file | `version`, `format` | optional: default the region's version; `format` is kept for the consumer |
| file | `attribution`, `licence`, `licence_url` | optional, for people who read the catalogue: the notice of a file whose data is not the map's (the postcode file: a list of lines, [postcodes.md](postcodes.md)). The device does not read them here; it reads the installed file's metadata |

A bad extra file is left out and the region stays usable (as a bad `dem`). One entry is the
map pack, its DEM and its extra files: the installer ([map-install.md](map-install.md))
downloads them in that order, records them in `c706/maps/installed.json` and deletes them
together.

`tools/mappack/mkcatalog.py scan packs/ --out upload/ [--extra .c7n=routing:c706/maps]
[--extra .c7p=postcodes:c706/maps] [--groups groups.json] [--base URL] [--link]` writes the
catalogue from a folder of built
packs: id, name, version, bounds, `built`, `labels` and any attribution or licence that
differs from the catalogue's come from each pack's metadata, size and SHA-256 from the file;
`<id>.c7d` beside a pack becomes its `dem` (with the DEM's own attribution and licence), each
`<id><ext>` named by `--extra` an extra file. Groups come from `--groups` (`{"groups": [...],
"regions": {id: group}}`) or from the country code the id starts with (`gb`, `ie`: United
Kingdom and Ireland; European codes: Europe; `za`: Africa). `upload/` gets `catalog.json` and
a copy (or with `--link` a hard link) of every file under the name the catalogue uses,
`<id>-<version><ext>`; a file already there with other content is refused, so a rebuilt pack
needs a new version. The result is checked by parsing it as the device does. The older mode
(`mkcatalog.py -o catalog.json entry.json ...` over the entries `build.py --entry` writes)
still works.

An extra file has the map pack's version, except a postcode file (`.c7p`): its version is
its own, read from the file, so its name on the host follows the postcode data's releases.
`mkcatalog.py add catalog.json packs/gb.c7p --extra .c7p=postcodes:c706/maps --out upload/`
adds one extra file to a catalogue that exists and changes nothing else in it but
`generated`: for a file that comes later than its entry's packs, without the other packs at
hand. A unit with the entry installed then shows it as "Update" and fetches that file
alone.

**Several packs on the device** (decision 261230-230000-191): the map page opens every
`.c7m` in that folder **lazily** (`Pack(path, lazy=True)`): the header, level table and
metadata are read and the file is closed. A pack's 512 KB tile cache, its directories (up to
1 MB, 12 bytes a tile of the lower levels), the 96 KB directory-block cache and the 8 KB
staging buffer are made at its first lookup, when a view meets its box, and given back when
no view has met it for 12 renders (`MapView.release_idle`, only with the raster worker idle
and last used by that view). Per pack that is about 0.6 MB (a small country) to 1.7 MB at
most; the United Kingdom's holds 1.16 MB. With about 3.4 MB free while riding, two or three
packs fit at once, so packs that are not near are not open: 27 installed countries cost
nothing until met. A pack whose memory cannot be had when it is met gets the memory of the
packs this render has not met, then is left out of that render (`packs_left_out`; the
older rule left it out of the list, external review 261230 finding 27a).
`MapView` draws every pack whose box meets the view, in folder order. **Where two or more
meet the view it draws in two passes**: the area classes (land use, wood, water and the sea,
buildings) of every pack, then the lines (coast, rivers, railways, paths, roads) of every
pack, with labels collected in the second pass; so a neighbour's sea, which each pack stores
over its whole box, or a wood that crosses the border, never covers the other pack's roads,
piers or coast, whatever the order. One pack: one pass. Labels appear once (one per key). Keep one pack per area: `gb` replaces `gb-london`. The web
app lists installed packs by their metadata `name` ("United Kingdom") with the size, and the
map data notices of all packs without repeats (the sea polygons are OSM data, so `gb` and
`es-canarias` give one "© OpenStreetMap contributors" notice; the DEM packs one Copernicus
notice). A region may also carry a `"dem"`
object (elevation pack `<id>.c7d`, downloaded with the same `RegionDownload`; `Region.dem`,
[dem.md](dem.md)).

Network layer contract (`RegionDownload`, no networking in this package):

```python
from c706.maps import catalog
cat = catalog.parse(body, base_url=catalog_url)
regions = catalog.choose(cat, lat=lat, lon=lon)          # covering regions, smallest first
todo = catalog.updates(cat, catalog.installed(maps_dir)) # installed packs with a new version
catalog.recover(maps_dir, any_file=True)                  # when the installer opens: finish an interrupted swap
dl = catalog.RegionDownload(region, maps_dir)
if not dl.space_ok(): ...                                 # free space for the rest + 1 MB
hdrs = dl.request_headers()                               # {"Range": "bytes=N-"} when resuming
status, resp_headers = http_get(region.url, hdrs)
dl.begin(status, resp_headers)    # 206 + matching Content-Range resumes, 200 restarts
for chunk in body: dl.write(chunk)
path = dl.finish(before_swap=close_pack)   # size + sha256 verified, then renamed into place
# on a network error: dl.abort(); a later RegionDownload resumes from <id>.c7m.part
```

Resuming re-hashes the partial file once (sha256 state cannot be saved). A catalogue entry
with a different hash or size than the partial file's state discards it. The swap writes the
state file with `verified: true` before renaming, so `recover()` can finish it after a power
loss. The caller closes the old `Pack` in `before_swap` and reopens afterwards
(`MapView.set_packs`).

`RegionDownload` additions for the installer (2026-12-30): `rehash_pending()` /
`rehash_step(buf)` hash a partial file again in steps before the request (the loop keeps
running; `begin()` still does it in one go when they were not called), a resume on the same
object keeps the running hash, a write error leaves what reached the file to be hashed again,
and `discard()` removes the partial file and its state. `recover(dir, any_file=True)` finishes
interrupted swaps of extra files too (the installer calls it that way for every folder,
`c706/maps` included, where the routing packs are).

`RegionDownload.write()` syncs the partial file after its first chunk and then every
`catalog.SYNC_BYTES` (1 MB), and `abort()` reads the file's size back, so a resume starts at
what the medium holds ([map-install.md](map-install.md), "Power loss").

Hosting: the Cloudflare R2 bucket `https://c706-packs.aquarat.co.uk/` (owner,
261227-233617-01; HTTPS only), filled about every six months (owner, decision 261230-133000-138) with the folder `mkcatalog.py scan`
writes. The device's side is [map-install.md](map-install.md) ("Hosting" there lists what
the bucket must do). Since 2026-12-30 it holds the first set, `gb`, `es-canarias` and `za`,
each with its elevation and routing pack ([packs.md](packs.md)).

## Native module `c7map`

Device: `mod_c7map.c` over `core/c7map.c`; host: `sim/hostmods/c7map.py` (ctypes, same API).

```
c7map.render(surface, tile, style, ox8, oy8, scale_q16, cos_q14=16384, sin_q14=0) -> int
c7map.render_tiles(surface, tiles, origins, style, scale_q16, cos_q14, sin_q14) -> int
      tiles: list of payloads (bytes-like or None), at most c7map.MAXTILES (32);
      origins: array('i') of x8, y8 per tile (screen position of tile unit (0, 0), 1/256 px)
c7map.polyline(surface, pts, start, count, cx, cy, ox8, oy8, k_q24, cos_q14, sin_q14,
               colour, width8) -> int
      pts: array('i') of world x, y (Z21 units); (cx, cy) is drawn at (ox8, oy8);
      k_q24: screen px per world unit * 2^24; width8: width in 1/256 px
c7map.labels(tiles, origins, scale_q16, cos_q14, sin_q14, zoom, x0, y0, x1, y1, out, n) -> n
      label records (c7map.LREC = 9 ints) of the tiles' label groups appended to out
      (array('i')) from record n on; map-labels.md ("On the device")
c7map.stats() -> (groups, features, points, lines_drawn, polys_drawn, culled, errors)
c7map.STYLE_LEN (8), c7map.MAXTILES (32), c7map.LREC (9), c7map.NO_VALUE

# the core-0 raster worker (decision 261230-003452-106, "Core-0 raster worker" below)
c7map.post(surface, tiles, origins, style, scale_q16, cos_q14, sin_q14, fill=-1) -> None
      render_tiles' arguments; starts the job on the worker and returns at once (OSError
      EBUSY while one runs). fill >= 0 fills the surface's clip rectangle first. The clip
      at the time of the call applies.
c7map.busy() -> bool          a posted job runs
c7map.result() -> int | None  the finished job's count (as render_tiles; -3 cancelled),
                              once; None while it runs or when there is nothing to collect
c7map.cancel()                the running job stops at its next feature
c7map.wait(timeout_ms=-1) -> bool   blocks (GIL released) until no job runs
c7map.job_info() -> (rc, us, core, features, points, stack_free)   the last job
c7map.aux_info() -> (slices, held_jobs, held)   route search slices run on the worker, map
                              jobs that waited for a search, 1 while a search holds it
c7map.ASYNC                   1 on the device; 0 on the unix port and the host twin, where
                              post() renders at once and busy() is never true
```

- `scale_q16`: screen px per tile unit * 65536 (4096 = a tile drawn 256 px wide).
- Rotation: screen = origin + R * scale * (u, v), R = [[c, -s], [s, c]] with c, s in Q14 (y down,
  so a positive angle turns clockwise). Heading-up uses the angle -heading.
- Style table: 8 bytes per class id: u16 colour, u16 casing colour, u8 width in 1/8 px (0 = do not
  draw), u8 casing width in 1/8 px (0 = none), u8 flags (0), u8 0.
- Return: features decoded, or -2 when a payload is malformed (drawing stops for that tile; the
  decoder never reads past the payload). -1 (bad arguments) raises `ValueError`.
- Drawing: classes in id order across all tiles of the call; a run of adjacent line classes with
  casings draws all casings first. Lines go through `c7_polyline_fx` (sub-pixel, round caps
  and joins) after clipping each segment to the clip rectangle grown by the width (integer
  Liang-Barsky with Q30 parameters), so off-screen geometry costs only its transform; lines of
  1.25 px or less are drawn as 1 px sub-pixel Wu hairlines (`c7_hairline_fx`,
  `C7MAP_THIN_W8`), several times cheaper (`C7MAP_HAIRLINE_SNAP=1` snaps them to pixel centres
  as before 2026-12-27). The tile transform rotates first and scales with one 32x32-bit
  multiply per axis (no 64-bit multiplies on the S3). Areas: all rings into one
  `c7_fill_poly_fx` call, holes joined to the outer ring by bridge edges that cancel under the
  even-odd rule; areas whose transformed bounding box misses the clip are skipped.
- No allocation. The working state (a 2048-point buffer, 16 KB, and tables for 32 tiles) is a
  `c7map_ctx_t`: `c7map_render` / `c7map_polyline` use one static context (`C7MAP_BUF_ATTR`
  can place it in PSRAM), so only the UI task calls them; `c7map_render_ctx` /
  `c7map_polyline_ctx` take the caller's (the worker has its own), and a context's `cancel`
  flag stops a render at the next feature (`C7MAP_ERR_CANCEL`, -3).

## Python API (`c706.maps`)

```python
from c706.maps import open_dir, maps_dir, proj, style
from c706.maps.pack import Pack, read_meta
from c706.maps.view import MapView
from c706.maps.overlay import Path

packs = open_dir(maps_dir(hal.storage_root), cache_bytes=512 * 1024)
mv = MapView(packs, canvas_margin=48)          # gfx / c7map modules imported by default
route = Path(gpx_points)                        # (lat, lon) pairs; projected once
track = Path(); track.append(lat, lon)          # grows during the ride
mv.render(surface, 0, 28, 320, 452, lat, lon, zoom, heading=hdg, track=track, route=route,
          theme='day')                          # returns tiles drawn (0: no map data here)
```

- `MapView.render(surface, x, y, w, h, lat, lon, zoom, heading=None, track=None, route=None,
  theme='day', heading_up=True, pan_x=0, pan_y=0, labels=0, marks=None, pois=None)`: zoom
  6..18, fractional allowed. `labels` > 0 draws at most that many labels into the tile canvas
  (decision 261229-172445-72), clear of `MapView.reserve` (screen rectangles) and the route;
  `marks` (the route's waypoints) are discs over the route, `pois` (the rider's) labels;
  after a render `labels_placed` and `label_us` ([map-labels.md](map-labels.md)). With a heading and
  `heading_up`, the map turns so the heading points up and the position sits at 65 % of the
  height (`heading_anchor`); the heading is quantised to 3 degrees (`heading_step`) and the arrow
  shows the remainder. Without a heading, a dot marks the position. Draw order: background,
  tiles, route (magenta, 4 px), track (blue, 3 px), arrow. `route` / `track` may also be plain
  sequences of (lat, lon) (wrapped and cached by identity and length). After a render:
  `tiles_drawn`, `features`, `reused`, and `rot`, the rotation the map was drawn with in
  degrees (the quantised heading; 0 north up), which the map page's north indicator follows
  (decision 261229-150617-65; north on the screen is `(360 - rot) % 360` degrees clockwise
  from up). `MapView.extra` (an `overlay.Path` or None) is a second line drawn hollow after
  the route (the way back onto a route, the straight line to a destination:
  [routing.md](routing.md)); `show_position = False` leaves the arrow out (the route
  preview); `world_at(sx, sy, pan_x, pan_y)` gives the world point under a screen point of
  the last render (the map's long tap); `release()` is `close()` plus freeing the canvases,
  for a view that is not used again.
- **Panning reuse:** with `canvas_margin=m`, tiles are drawn into an off-screen canvas of (w+2m) x
  (h+2m) and blitted; while the position moves less than m px with the same zoom, heading step
  and theme, a frame is a blit plus overlays and no tile is decoded. At m = 48 the canvas takes
  456 KB (PSRAM); riding at 25 km/h at zoom 16 that is a full redraw about every 9 s.
- **Return to a retained canvas** (decision 261229-204911-100): `render(..., rot_tol=d)` keeps
  the canvas's rotation when the heading's step is within d degrees of it (a blit, no tile
  decoded); `render(..., stale_ok=True)` shows a canvas that no longer covers the view (moved
  beyond the margin but less than a view, turned more than `rot_tol`, other labels) as long as
  zoom, theme, view size and packs match: shifted for the position, drawn with its own rotation
  (`rot`), route, track, marks and arrow for that geometry, the map background where it has no
  pixels; `stale` is then True and the caller renders again. The map page uses both on the first
  render after `enter()` (`docs/design/ui.md`, "Pages").
- **Canvas on the worker** (decision 261230-003452-106): when `c7map.ASYNC` is 1 (the device)
  and `canvas_margin > 0`, `MapView(..., async_raster=None)` draws the canvas on the core-0
  worker. `render()` then never waits for tiles: when the canvas does not cover the view it
  starts (or keeps) a job for it and shows the previous canvas meanwhile, as the stale frame
  above (any zoom, rotation or theme, the same view size, anchor and packs; background when
  there is none or it lies a view away); `pending` and `stale` are True. `poll()` advances the job one step per
  call, so a UI pass runs between the steps that take time on core 1: fetch a batch and post
  it (payloads are read while the worker is idle, so `Pack.fetch` never overwrites a payload
  it reads); read that batch's labels on core 1 while core 0 draws it; collect the worker's
  result; at the end run the label pass and swap the new canvas in (a second canvas surface,
  `_back`). It returns True then, and the caller renders again. A job whose canvas would still cover the view (small moves) is
  kept; anything else cancels it. `cancel()`, `close()` (also waits), `invalidate()` and
  `set_packs()` drop it; `job_ms` is the last job's wall time. A batch whose result is below 0
  although the job was not cancelled (a malformed payload, or the worker stopped by a memory
  release) is counted in `raster_errors` and the canvas is drawn again once, with the packs'
  tile caches emptied (`Pack.drop_cache()`); a second failure keeps what was drawn, as the
  synchronous path does. `begin_pan()` pans what the last render showed. The unix port and CPython keep the synchronous path
  (`async_raster=False` there, and for any `MapView` that asks for it).
- **Pan** (decision 261228-235951-45): `pan_x, pan_y` (Z21 units) put the view centre that far
  from the position; tiles and overlays are drawn around the centre and the arrow at the
  position (`arrow_xy` after a render: its pixel, clipped when off the view). The canvas reuse
  compares view centres, so a pan inside the margin is a blit. For a drag:
  `begin_pan()` composes the last render's canvas with route, track and arrow into a snapshot
  surface of the canvas size (allocated once, 456 KB at m = 48; False without a canvas);
  `pan_frame(surface, ddx, ddy)` draws the view with its content moved ddx / ddy px from that
  snapshot (blit at an offset, the map background where it has no pixels; integers only, no
  allocation); `pan_exposed(ddx, ddy)` says whether background shows;
  `screen_to_world(ddx, ddy)` gives the pan change for a screen drag at the last render's zoom
  and rotation (inverse rotation, so heading-up and north-up are both right). The map page
  renders with the new pan on release (ui.md, "Drag scrolling and map panning"). Measured
  under the MicroPython unix port (Oakham pack): pan frame 133 us and 0 bytes against 1042 us
  for a raster; on the S3 about 25-28 ms, most of it the flush of the map rectangle.
- `Pack(path, cache_bytes, dir_ram=DIR_RAM_BYTES, lazy=False)`: `levels`, `classes`, `meta`, `bounds`,
  `level_for(zoom)`, `fetch(level, coords, out)` (a batch; misses read in file order; returns
  how many coords it handled), `seeks_back`, `read_bytes`, `dir_bytes`,
  `tile(level, x, y)` (payload or None, cached), `find()`, `reads`, `loaded_bytes`, `close()`;
  lazily opened packs: `loaded`, `ensure()` (made at the first `find` / `fetch` / `is_sea`),
  `release()` (cache, directories, staging buffer and file given back), `loads`, `used`;
  for packs with sea areas `sea` (the all-sea payload, else None), `is_sea(level, x, y)` and
  `tile_range(level)` ("Sea areas" above).
- `proj.world(lat, lon)` with two ints takes 1e-7 degrees (`Gnss.lat_e7` / `lon_e7`) and is
  exact on 32-bit floats (integer longitude, the latitude remainder below 5e6 is exact in a
  float32); `MapView.render` and `Path.append` pass ints through. Float degrees on the device
  are already rounded to float32 (about 4e-6 degrees, 4 units in y at 52 degrees: the 13 %
  pixel difference QEMU found), so callers that have the integers should pass them.
- `proj`: positions are integer **Z21 units** (world pixels at zoom 21, 2^29 per world, 7.5 cm at
  the equator). `world(lat, lon)` is exact to about one unit even with MicroPython's 32-bit
  floats: longitude goes through integer arithmetic, latitude through a table of whole-degree
  values plus a 4th-order series (< 1 m error up to 75 degrees). `latlon(x, y)`, `scale(zoom)`
  (px per unit), `meters_per_pixel(lat, zoom)`, `tile_of(x, y, level_zoom)`.
- `Path`: points in blocks of 512 (`overlay.Points`: one `array('i')` of 1026 ints allocated
  once per block, with the next block's first point in the last slot so runs join); a 24 h
  track is 85 blocks of 4 KB and never one large realloc (review M2). At `max_points` (65,536,
  36 h at one point per 2 s) it drops every other point and goes on. `extend_world(vals)`
  appends a whole `array('i')` of world x, y values a block at a time (a route found on the
  device: [routing.md](routing.md)). Draw a range with
  `t.pts.pieces(start, count)` (one `c7map.polyline` per block). Per integer zoom a thinned
  copy (same block storage, points closer than 1 px dropped) with bounding boxes per 32 points, so `render` transforms only the chunks
  near the view (in C). Three zooms are cached; `append` updates them. The least recently
  used copy is dropped before a fourth zoom's copy is built, not after (external review
  261230 finding 27c).
- `style.table(class_names, zoom, theme)` builds the style bytes; widths interpolate between
  per-class anchors (e.g. motorway 1.5 px at 8, 3 at 12, 5 at 15, 10 at 18); casings from zoom
  14 (minor and service from 15); classes below their minimum zoom get width 0.
  Overview density (decision 261230-090000-113): residential streets (`minor`), tracks and
  streams from zoom 14, cycleways from 13; a hidden class costs no decoding (its groups are
  skipped by length).
  `style.colour(theme, key)` for `background`, `route`, `track_line`, `arrow`, `arrow_edge`.
- The attribution "© OpenStreetMap contributors" (ODbL 1.0, section 4.3) is not drawn on the
  map: the map page's menu, Menu > About and the web app's Device tab show it (decision
  261229-150617-64). `c706.maps.catalog.notices(metas)` gives `(attribution, licence name,
  licence url)` from pack or catalogue metadata (`attribution`, `licence`, `licence_url`)
  without repeats, the OSM notice (`OSM_ATTRIBUTION`, `OSM_LICENCE`, `OSM_LICENCE_URL`) when
  none has one; `Catalog` keeps the catalogue's `licence` and `licence_url` too.

## Sizes

Measured (default classes, no deflate, without labels; with buildings and farmland in
brackets). Labels add 7.9 % (Rutland) to 8.5 % (Bristol), 6.9 % deflated
([map-labels.md](map-labels.md), "Measured"):

| region | PBF | pack | z8 / z11 / z13 / z15 bytes |
|---|---|---|---|
| Rutland (382 km², rural) | 1.96 MB | 630 KB (771 KB) | 1.6 K / 45 K / 171 K / 399 K |
| Bristol (110 km² city + estuary) | 13.4 MB | 1.46 MB (4.10 MB) | 1.6 K / 99 K / 405 K / 1.15 M |
| `tests/data/maps/oakham.c7m` (8 x 5 km) | | 152 KB with labels (142 KB without) | |

About 3 bytes per point. In urban Bristol buildings are 68 % of the zoom-15 data. Raw deflate
per tile saves 8-17 % (`mapdump.py --deflate`), so it is off by default.

Built 2026-12-29 (default classes, labels, sea areas, no deflate; OSM of 2026-12-28; decision
261229-181500-98):

| pack | PBF | pack | z8 / z11 / z13 / z15 bytes | z8 / z11 / z13 / z15 tiles |
|---|---|---|---|---|
| `gb` United Kingdom (box -8.7, 49.8 .. 1.8, 60.9) | 2.31 GB | 673 MB | 1.1 M / 41 M / 175 M / 448 M | 133 / 4,482 / 41,478 / 570,672 |
| `es-canarias` Canary Islands (-18.25, 27.55 .. -13.3, 29.5) | 61 MB | 16.3 MB | 30 K / 652 K / 4.2 M / 11.4 M | 8 / 377 / 1,200 / 9,236 |
| `gb-london` (the first pack, -1.0, 50.7 .. 0.75, 52.15, no labels) | 442 MB | 88 MB | | 6 / 143 / 2,059 / 31,887 |
| `za` South Africa (16.3, -35.0 .. 33.0, -22.0; built 2026-12-30, OSM of 2026-12-29) | 427 MB | 190 MB | 0.5 M / 13.7 M / 45 M / 123 M | 123 / 5,158 / 61,293 / 546,622 |

South Africa's pack is 0.45 of its extract (the UK's 0.29, the Canaries' 0.27): the extract
has few buildings, which the pack leaves out, and 870,000 km of roads and tracks. Lesotho
and Eswatini lie in its box and are blank: Geofabrik's extract stops at the border.

UK zoom 15 by class: green 84 MB, wood 67 MB, paths 44 MB, service roads 40 MB, minor roads
36 MB, streams 30 MB, residential 27 MB, inland water 22 MB, tracks 19 MB, the rest under 8 MB
each; the sea is 11 MB over all levels. Of the 1.71 million zoom-15 tiles in the UK box,
570,672 are stored, 28,088 of them all sea; most of the 1.14 million left out are open sea
(the rest land outside the extract: Ireland, France), which at 12 bytes of directory each
would have added up to 14 MB. Directories: zoom 8-13 553 KB (in RAM at open), zoom 15 6.7 MB (block
reads). Largest tiles: two zoom-11 tiles in central London over 128 KB (146 KB; the same as in
`gb-london`), zoom 13 at most 84 KB, zoom 15 46 KB.

The pack is about twice the estimate below, mostly because the countryside's green, wood,
paths and streams at zoom 15 are denser than in Rutland.

Estimates (before the build): **Great Britain** about 200-350 MB without buildings, from the measured
densities (Rutland 0.9 KB/km² of extract bounding box, Bristol 5.6 KB/km²) over 209,000 km²
with 6-10 % urban, cross-checked with pack/PBF ratios of 0.11-0.32 against a 1.9-2 GB PBF;
buildings would add roughly 200-300 MB (about 14 bytes per building). **Netherlands** about
100-150 MB without buildings (dense roads, cycleways and water on 34,000 km²), plus about
150 MB with its roughly 11 million buildings.

## Performance

**On the C706 (verified on hardware, 2026-12-29, firmware a999bdf, packs `gb` and
`es-canarias` on the eMMC):** full `MapView.render` of 320x452 with labels (cap 8), warm, run
from the REPL with the app stopped: Trafalgar Square z15 367 ms (8 labels), Brighton z14 309 ms
(8), Edinburgh z15 310 ms (8), Las Palmas z15 384 ms (8), Teide z13 70 ms (1); about 5 MB of
heap free with both packs open. Copying the packs over USB with `tools/c706push.py` ran at
208 KB/s (673 MB in 53 min, SHA-256 checked on the device).

Host (Apple M1 Max, aarch64, 3.0 GHz) times of `MapView.render` for a full 320x452 redraw,
`tools/mappack/bench.py`, 25 view centres per zoom, warm tile cache (median / max ms). "Before"
is the gfx core as committed at cc75045, "after" the renderer of 2026-12-27
(`261227-235515-11-faster-map-rasteriser.md`), both measured in the same session:

| zoom | Bristol before | Bristol after | Rutland before | Rutland after |
|---|---|---|---|---|
| 11 | 1.26 / 1.52 | 0.90 / 1.10 | 0.55 / 0.99 | 0.37 / 0.66 |
| 12 | 1.25 / 2.32 | 1.01 / 1.74 | 0.31 / 0.73 | 0.25 / 0.51 |
| 13 | 1.01 / 3.34 | 0.76 / 2.52 | 0.23 / 0.72 | 0.20 / 0.56 |
| 14 | 0.61 / 2.47 | 0.48 / 1.98 | 0.18 / 0.52 | 0.14 / 0.39 |
| 15 | 0.58 / 2.49 | 0.44 / 1.94 | 0.12 / 0.58 | 0.11 / 0.45 |
| 16 | 0.22 / 1.48 | 0.18 / 1.14 | 0.07 / 0.40 | 0.06 / 0.32 |
| 17 | 0.14 / 0.80 | 0.12 / 0.61 | 0.04 / 0.38 | 0.04 / 0.29 |

With a cold cache (file reads included) add 10-30 %. These include the Python side of
`MapView` (tile selection, origins), which is small.

Instruction counts (`valgrind --tool=callgrind --toggle-collect=c7map_render .venv/bin/python
tools/mappack/bench.py PACK --view LAT,LON,ZOOM[,HEADING]`; packs built from the Geofabrik
Bristol and Rutland extracts as in "Sizes", kept out of git; Bristol centre 51.4545,-2.5879
(`bristol.c7m`, with buildings `bristol-full.c7m`, heading 30), Oakham 52.6705,-0.7270 and
rural Rutland 52.64,-0.62 in `rutland.c7m`):

| view | before | after | est. ESP32-S3 before | after |
|---|---|---|---|---|
| Bristol centre z12 | 17.5 M | 14.2 M | ~156 ms | ~127 ms |
| Bristol centre z13 | 22.2 M | 17.0 M | ~199 ms | ~152 ms |
| Bristol centre z15 | 28.6 M | 18.8 M | ~255 ms | ~168 ms |
| Bristol centre z15 with buildings, heading-up | 35.8 M | 25.9 M | ~319 ms | ~231 ms |
| Oakham (small town) z15 | 11.2 M | 7.9 M | ~100 ms | ~70 ms |
| rural Rutland z13 | 3.4 M | 2.7 M | ~31 ms | ~24 ms |

(History of the first version: Bristol z13 44.0 M, 33.8 M with lines <= 1.25 px as hairlines,
22.2 M with casings from zoom 14.)

The device estimate assumes 1.5 Xtensa instructions per aarch64 instruction and 0.7
instructions per cycle at 240 MHz with the framebuffer in PSRAM, i.e. about 9 ns per counted
instruction. It is not measured and could be off by a factor of two either way. The "after"
estimates are pessimistic: several changes remove work that costs little on aarch64 but a lot
on the S3 and so do not show in the host count — 64-bit multiplies per row in the line
rasteriser and per point in the tile transform (library calls on Xtensa), soft-float `double`
arithmetic in the segment clipper, and two 64-bit divisions per hairline segment.

Where the time goes now (Bristol z15, 18.8 M): the coverage rasteriser of `c7_polyline_fx`
63 % (per-pixel distance and coverage about two thirds of it, the rest per row and segment and
the row flush), hairlines 5 %, polygon fill 5 %, segment collection and setup 6 %, c7map
decode/transform/clip about 15 %. Tile file reads: a cold z13 view in Bristol loads about
145 KB (4 tiles); at the 4.5-6.9 MB/s c606-oss measured with `read()` into an internal DMA
buffer that adds 20-35 ms, much more through a stdio-buffered or non-fast-seek FAT path
(c606-oss survey, eMMC section).

What changed (details in `docs/design/gfx.md`): the cap rim's square root (a quarter of the
old cost) comes from a normalised table; fully covered cap pixels skip it; the start cap of a
segment that continues a polyline is not evaluated (it is the previous segment's end-cap disc);
per-row maths is 32-bit, from along/across values kept per segment; segment set-up is reused
across 16-row bands; polygons toggle a 16-row bit set per band instead of falling back to
per-row 64-bit divisions when more than 32 edges cross a band; hairlines are sub-pixel. Golden
images: every change except the hairlines moves at most a few isolated pixels by one blend
step; sub-pixel hairlines move hairline pixels by up to half a pixel (invisible at 1:1).

So: rural and small-town views fit the 150 ms target; dense city centres at zoom 12-15 are
estimated at 130-230 ms of raster on a full redraw. Those are the C raster only. With the XIP /
instruction-cache allowance (x1.2-1.5), the Python side (about 4 ms), the flush of the map area
(16 ms) and, for cold tiles, the I/O below, a full redraw is about 105-127 ms in Oakham and
300-370 ms in central Bristol with buildings (method and the other pages in gfx.md, "Frame time
on the device"; all estimates). What keeps it usable: the canvas reuse above (full
redraws only on zoom change, heading step change or after moving 48 px), and the caching of
payloads. Further levers: measuring on the device first (the estimate's error bars are wider
than the remaining gains), dropping casings, raising the hairline threshold, or building
buildings only where asked.

## Core-0 raster worker (decision 261230-003452-106)

The map canvas is rasterised on a FreeRTOS task pinned to core 0 (`mod_c7map.c`, priority 5,
below the BT controller and Wi-Fi; 6 KB stack in internal RAM; its `c7map_ctx_t` and job
record, 20 KB, in PSRAM), so the UI task on core 1 keeps sampling touch, handling keys and
drawing while a 300 ms city view is drawn. The task touches no Python object and never takes
the GIL; `c7map.post()` copies what it needs and keeps the surface and payload objects
referenced from a root pointer until `result()` collects the job. What `MapView` does with it
is in "Python API" above (`async_raster`, `poll()`); the map page polls every UI pass.

Rules the worker relies on:
- One job at a time; `post()` while one runs raises `OSError(EBUSY)`.
- The canvas a job draws into is not touched from Python until the job is collected (the
  label pass and the swap come after); `MapView` keeps a second canvas for it.
- `Pack.fetch` may overwrite earlier batches' payloads in the `Arena` ring (never its own
  batch's: "Tile I/O and memory"), so the next batch is fetched only when the worker is idle. Label records are read from the same payloads on core 1 while the
  worker draws them (read only).
- **Two views, one worker and one tile cache** (the map page's view and the route preview's
  share `app.map_packs`; independent review 261230, finding c-2). A view fetches tiles only
  while the worker is idle, whoever posted the batch that runs: until then its job waits
  (`pending`) and nothing is read. `view._owner` records whose batch the worker last took; a
  view collects (`result()`) and cancels only its own batch, and a job that finds the worker
  was used by another view since its last batch starts its canvas again, because the
  payloads it still holds (the labels to collect) may have been overwritten. A view that is
  not polled (the map page under the preview) does not block the other one: a finished batch
  is not "busy", and it is drawn again when the page is back. Before, the preview fetched
  into the cache while the page's batch was on the worker, `post()` answered `EBUSY` and the
  preview showed the route on a blank background.
- The job record and the worker's context are allocated together at the first `post()`: both
  or neither. A refused allocation frees the one that succeeded and raises `MemoryError`,
  and the next `post()` starts again (external review 261230 finding 12a: the pointers used
  to be stored before the check, so a retry could run a job with no context, or leak one.
  Fixed by reading; the allocation failure itself is untested on the C706).
- An exception in `MapView.poll()` drops the job through `cancel()`, so a batch that is
  still on the worker is cancelled and drained before the next render fetches tiles
  (finding 12b).
- `Surface.deinit()`, `c7rt.Buffer.deinit()` and their finalisers cancel and wait for a job
  using that memory; the soft reset does the same before the heap is swept
  (`firmware/patches/0003-esp32-board-end-soft-reset-hook.patch`, `c706_board_end_soft_reset`).
- Waits that only guard against a wedged worker are bounded in milliseconds (2 s for a
  cancelled map job, 2 s for a search slice), not in ticks. A tick is 10 ms, so the loops
  that counted 2,000 and 500 ticks were 20 s and 5 s, and the soft-reset hook could wait
  40 s against the 30 s watchdog (independent review 261230, finding c-3).

**Route search slices** (decision 261230-132500-126, [routing.md](routing.md) "On the
device") use the same task: `c7map_aux_run(fn, arg)` (C only, `mod_gfx.h`) runs one bounded
piece of C work on the worker and wakes the caller, which waited with the GIL released. The
worker does one thing at a time. While a route search holds the worker (`c7map_aux_hold`,
from the search's start to its final result, or 500 ms without a slice) a posted map job is
not started; it is drawn when the search ends. A waiting job that is cancelled ends at once,
so the rules above hold unchanged. `c7map.aux_info()` gives (slices run, map jobs that
waited for a search, 1 while a search holds the worker). Verified on hardware 2026-12-30: a
map job posted during a 1.4 s search was held and done 1,406 ms after it was posted; a search
started while a 365 ms map job ran took 0.28 s longer.

**A soft reset during a search** (independent review 261230, finding c-1; fixed by reading,
untested on the C706). The hook of patch 0003 runs first, but `mp_bluetooth_deinit()` after
it releases the GIL: the search's Python thread runs again and can post another slice, and
`mp_thread_deinit()` then deletes that thread while it waits. Three things keep that
harmless:

- the worker wakes the waiting thread through a semaphore, not through its task handle (a
  notification to a deleted task is undefined);
- a second hook after `mp_thread_deinit()`
  (`firmware/patches/0004-esp32-board-threads-ended-hook.patch`,
  `MICROPY_BOARD_SOFT_RESET_THREADS_ENDED`, `c7map_worker_threads_ended()`) lets the slice
  end and sets the worker free; before, the slice state stayed "done" and every later search
  answered `EBUSY` until the next hard reset;
- `Router.close()` and its finaliser ask the worker whether a slice of that Router is still
  posted (`c7map_aux_active`) instead of waiting for the Router's own busy mark, which the
  deleted thread can no longer clear (that wait was 5 s at every such reset). If a slice
  were still running after 2 s, the block is left allocated rather than freed under it.

Measured on the C706 (verified on hardware 2026-12-30; `tools/map_core0_bench.py` from the raw
REPL with the app stopped, packs `gb` and `es-canarias`, the 416 x 548 canvas of a full
320 x 452 map, warm tiles, ms):

| view | core 1 (`render_tiles`) | worker, core 1 asleep | worker, core 1 polling in Python | worker, core 1 running a Python loop |
|---|---|---|---|---|
| Trafalgar z15, heading 30 | 355 | 364 | 405 | 380 |
| Brighton z14 | 290 | 299 | 332 | 315 |
| Edinburgh z15, heading 300 | 274 | 283 | 315 | 295 |
| Las Palmas z15 | 326 | 334 | 373 | 350 |

- Same pixels as the core-1 render. The worker's PSRAM context costs about 3 %; core 1 busy
  on PSRAM costs it up to 12 %. Core 1 slows down while the worker runs: a Python loop by
  4-5 %, a PSRAM blit loop by 19 %.
- `MapView.render` with labels (cap 8) driven as the page does (a `poll()` per pass, 8 ms
  sleeps): longest gap between passes 8-9 ms with warm tiles (11-65 ms when the first batch's
  tiles were read from the eMMC, on core 1), longest `poll()` 9-16 ms (the label pass; 46-70 ms
  cold), first frame 27-55 ms (the previous canvas moved for the view), the new map on the
  screen after 373-480 ms (synchronous: 309-384 ms during which the UI waited). The worker's
  stack kept about 2 KB unused.
- Splitting one render across both cores: decision 261230-003452-107 (not done).

Stress check: `tools/map_race_stress.py` (`tools/repl_run.py PORT tools/map_race_stress.py
--prefix "ROUNDS = 40"`) drives an asynchronous `MapView` around Hackney Wick (zoom 13-15,
heading 273-279, night theme, labels) the way the page does: renders at other pan offsets after
a random number of 8 ms passes (small moves keep the job, large ones cancel it), zoom and heading
changes, pan snapshots, collections and temporary surfaces. At each checkpoint it lets the job
finish and counts the 16 px cells that are all background on the worker's canvas but mostly map
on a synchronous render of the job's geometry, and the batch results below 0 that `cancel()`
did not ask for. Verified on hardware (2026-12-30), packs `gb` and `es-canarias`: on the
firmware before the fix (bfc63a6) 3 of 30 checkpoints had holes (20-242 cells, whole tiles)
and 8 batches returned -2; with the fix (8cbf250) the same run had none (0 of 30, 170 posts,
47 cancelled), nor did a run of 120 rounds with another seed (871 posts, 236 cancelled,
286 s). The app then started normally (touch found, no traceback).

In the running app (`tools/map_core0_app_bench.py`, 2026-12-30, the default map page with
two fields, warm renders of the same four views; bench on the owner's desk: phone bonded and
reconnecting every few seconds, ANT+ sensors absent, GNSS indoors) the longest UI frame
during a map render was:

| | Trafalgar | Brighton | Edinburgh | Las Palmas |
|---|---|---|---|---|
| synchronous (`MapView(async_raster=False)`), frame with the render | 955-1014 ms | 432-572 | 565-806 | 533-649 |
| worker, longest frame | 344-449 | 251-324 | 314-368 | 304-352 |
| worker: label collection / label pass (core 1, separate passes) | 114-211 / 194-286 | 22-41 / 74-148 | 96-153 / 143-202 | 22-36 / 126-171 |

The request itself (the previous canvas shown, the first batch posted) took 23-60 ms. The
label collection and the label pass are Python on core 1 and now the longest pieces; in this
app they ran about ten times slower than in the REPL bench above (a large, busy heap and other
tasks). The new map took 1.9-3.2 s to appear, because the asyncio loop itself was late by
0.5-0.9 s at the median, map or no map: `gnss.feed` took 7.8 s of the first 16 s after start,
up to 0.72 s for one 256-byte read (the same on firmware a999bdf, without the worker). That
starvation is the GNSS parser's (review L2), not the map's, and is open.

Correction (2026-12-30, gnss-stall session, decision 261230-034619-111): those in-app numbers
were taken with the bench's 10 ms GIL probe thread running, and on this port
`time.sleep_ms(10)` busy-waits up to one 10 ms FreeRTOS tick holding the GIL, so the thread
held the GIL most of the time and every Python step of the app ran 50-60 times slower; the
GNSS "starvation" was that too. The same bench without the probe (now the default;
`BENCH_GIL_PROBE = True` turns it on), firmware be205fa (GSV every 5 fixes, decision
261230-034619-110), same desk, warm renders of the same four views (verified on hardware
2026-12-30):

| | Trafalgar | Brighton | Edinburgh | Las Palmas |
|---|---|---|---|---|
| worker, longest frame | 53-59 ms | 47-48 | 50-84 | 50-96 |
| label collection / label pass | 24-30 / 14-15 | 5-7 / 8 | 15-20 / 11-12 | 6 / 10-50 |
| new map on the screen | 361-490 | 398-402 | 361-455 | 350-375 |

The asyncio loop was 6-10 ms late at the median during them. Swiping back to the map after a
move: the page back in about 200 ms, its first frame 84-152 ms, the current map 478-497 ms
after the swipe.

**Firmware 168a50a** (`MapView` advances one step per UI pass) was measured with
`tools/app_state_bench.py` (verified on hardware 2026-12-30). Conditions: the same desk, both
packs open, and later a 168 km route loaded and a ride recording. Worker job times (`job_ms`),
warm, median of 9:

| view | job, warm | job, cold | redrawn until shown |
|---|---|---|---|
| London z15 | 350 ms | 424 ms | 425 ms |
| Brighton z14 | 265 ms | | 383 ms |
| Edinburgh z15 | 240 ms | | 377 ms |
| Las Palmas z15 | 253 ms | | 316 ms |

The map page's first frame on a return while riding took 72 ms. The first entry to the map
page took 1.0-1.1 s, most of it opening the packs.

PSRAM free in that state was 3.37 MB, and internal RAM 66 KB.

A 32 KB instruction cache or code run from PSRAM made the jobs 25-30 % shorter. Neither was
adopted, because of their RAM cost (decisions 261230-025824-108 and -109).

## Tile I/O and memory (2026-12-28)

Review H2 / M1: cold tiles were read in row order (backward seeks: FatFs walks the cluster chain
from the start of the file on each one without fast seek), inside the frame, into GC-heap
buffers that the SD driver bounces sector by sector, and the 512 KB payload cache sat in the
scanned GC heap. Now (decisions 261228-104226-28 and -104227-28):

- **File order.** `MapView` sorts a view's tiles by Morton key (the payload order) when there
  are more than 32, and `Pack.fetch()` reads each batch's misses in ascending offset, with
  directory lookups in RAM. Identical payloads (shared offsets) are read once.
- **Directories in RAM.** Level directories (12 bytes per tile) are loaded at open, in file
  order, while they fit `DIR_RAM_BYTES` (1 MB per pack, lowest zoom first); other levels keep
  3 KB block reads cached in 32 slots. Rutland: 18 KB; a country pack's z15 level does not fit
  and uses the slots.
- **Cache outside the GC heap.** Payloads live in an `Arena`: one `c7rt.Buffer` (PSRAM, not
  scanned by the collector) used as a ring; the oldest payload is overwritten first and an
  entry used while in the older half is copied to the head. An entry that starts within its
  own length of the head (a copy there would overwrite itself) becomes the newest where it is,
  and the older entries before it are dropped. Views handed out stay valid until the next
  `fetch()`. A batch reads at most a quarter of the ring (`Pack.budget_share`; a batch can be
  shorter than 32 tiles), and every store of a batch is checked against the bytes it already
  handed out (`Arena.writes()` / `span()`): a store that would overwrite one ends the batch
  before the later of the two tiles. Payloads over a quarter of the ring are not cached.
- **Overwritten payloads (fixed 2026-12-30).** Until then `Arena._refresh` left such an entry
  where it was, just ahead of the head, after `get()` had handed out its view; the batch's next
  miss was stored over it, so the tile was drawn from another tile's bytes (the renderer
  rejects the payload: result -2, nothing of that tile drawn) while other tiles of the view
  were fine. With London's 50-85 KB z13 tiles in the 512 KB ring this happened every few
  views; the owner saw two tiles missing on the map page for a minute, until the re-centre
  drew the view again. The synchronous path read the same payloads (25 bad payloads in 715
  batches of random east-London views on the host before the fix, none after); the worker
  path made it last because its canvas is kept while the view stays inside it. Found with
  `tools/map_race_stress.py` (below) and `tests/test_map_page_race.py`.
- **DMA staging.** On the device raw payloads are read through an 8 KB internal DMA buffer
  (`c7rt.Buffer(8192, 1)`) and copied into the cache, so the SD driver does one transfer per
  chunk instead of one bounce per sector (c606-oss: 1.2 MB/s bounced, 4.5-6.9 MB/s into
  internal DMA RAM).
- **Fast seek.** `firmware/patches/0002-oofatfs-fastseek-readonly.patch` turns on FatFs fast
  seek for files opened `"rb"` (a cluster link map built at open; up to 2047 fragments), on the
  existing `machine.SDCard` + `VfsFat` path. Decision 261227-232436-15's option 2 (an IDF
  `esp_vfs_fat_sdmmc_mount` with `CONFIG_FATFS_USE_FASTSEEK`) was evaluated and not taken:
  MicroPython's `open()` cannot reach the IDF VFS without a POSIX VFS layer, and two FatFs
  instances on one card would corrupt it; the patch gives the same seek behaviour without a
  second mount. `machine.SDCard` stays the only path, so there is nothing to fall back from.

Measured:

| what | before | after |
|---|---|---|
| 6 cold views of `oakham.c7m` (34 tiles): reads / backward seeks (CPython, `Pack` counters) | 36 / 5 | 30 / 0 |
| 200 random 4 KB reads in a 24 MB file on a FAT RAM disk, 4 KB clusters (unix port): block reads | 3831 (2249 if sorted) | 1800 |
| same, time on this host | 5.1 ms | 0.35 ms |
| 100 random seeks in a 6 MB file (`tests/test_robust_mpy.py`) | 425 block reads | 200 |
| `gc.collect()`, 2.4 MB live in a 4 MB heap, + 512 KB cache (unix port) | 1.23-1.27 ms (`bytearray`) | 1.10-1.12 ms (`c7rt.Buffer`) |
| 24 h track (43,200 points) append, unix port | | 545 ms total, no allocation over 4 KB |

Without fast seek a backward seek in a 300 MB pack with 4 KB clusters walks up to 600 FAT
sectors; with it the cost is independent of the offset. The cluster size of the C706's eMMC
is unknown (review question 6). The cold-tile cost on the device is estimated at 25-40 ms for a
Bristol z13 view (145 KB), not measured.

## Tests

`.venv/bin/python -m pytest tests/test_maps_*.py -q` (about 0.5 s):

- `test_maps_format.py`: varint/zigzag, exact payload bytes, payload round trip, malformed
  payloads, Morton keys, pack write/read with several directory blocks, deduplication,
  deflated tiles, number of file reads per lookup, LRU budget, `level_for`, header checks
  (magic, CRC, version), every tile of the test pack decodes.
- `test_maps_build.py`: line and polygon clipping (crossing, leaving and re-entering, on edges,
  corners, holes), Douglas-Peucker bounds, quantisation, tiling (pieces meet exactly at tile
  edges, area buffers), line merging, point limits, classification, casing-run class order,
  determinism, and the end-to-end build of `tiny.osm` compared byte for byte with `tiny.c7m`.
- `test_maps_proj.py`: projection against a double-precision reference (77 points, also with
  float32-rounded inputs), round trips, tiles, overlay thinning, chunk boxes and ranges.
- `test_maps_catalog.py`: parsing, relative URLs, rejection of bad entries, region choice, and the
  download state machine against a fake server: one go, resume with Range, server ignoring
  Range, checksum mismatch, wrong resume offset, overlong body, a new catalogue version
  discarding an old partial file, swap hook, power-loss recovery, installed versions and updates.
- `test_maps_io.py`: the arena (FIFO, refresh of a working set, random use never corrupts),
  directories in RAM (no reads per lookup, same answers as block reads), `fetch` in file
  order and split batches that stay valid, block-stored tracks and their decimation, a long
  track drawn across blocks, the 1e-7 degree projection. `test_robust_mpy.py` runs the same
  under the MicroPython unix port, plus the FAT fast seek patch on a RAM disk.
- `test_maps_sea.py`: the shapefile reader and ring grouping, rectangle cover, sea as class 0
  with shifted ids and islands as holes, all-sea tiles and the parent rule, the metadata and
  old-firmware styling, `Pack.is_sea` / `tile_range` (and under the MicroPython unix port),
  rendering of open sea, islands and older firmware, country builds in parts against a whole
  build, the region plan. Fixture `brighton.c7m` (seafront, pier and 5 km of sea).
- `test_maps_labels.py`: builder labels (abbreviations, anchors, chains, POIs, encoding, tile
  cap), the C collector (round trip, zoom gate, culling, rotation, capacity, bad payloads),
  the renderer ignoring label groups, placement (cap, priority, kept labels, keys, reserved
  boxes, the route mask, POI layouts), MapView with labels (cap, labels off identical, canvas
  reuse and stability, route marks, user POIs, packs without labels).
- `test_maps_render.py` (host C library): four golden views of `oakham.c7m` (z15 day, z13
  heading-up night with route and track, z17.4 over-zoom with north-up arrow, z11), three
  with labels (z16 heading-up, z15 night with a route and a waypoint, z12) and three of
  `brighton.c7m` with sea (z15 seafront with labels, z13 heading-up night, z16 offshore), single-tile
  scale and rotation, hidden classes, truncated and random payloads, far-away coordinates and
  huge scales, overlay clipping of far points, style widths, canvas reuse on small pans, empty
  views, the view rectangle. Regenerate goldens with
  `.venv/bin/python tests/test_maps_render.py --update` after an intended rendering change
  (they also change when the gfx core's rasteriser changes).
- Panning: `tests/test_ui_drag.py` (pan frames against renders with the matching pan offset,
  north-up and heading-up, the arrow following the finger, background beyond the snapshot, no
  raster during pan frames, the map page) and `tests/test_ui_drag_mpy.py` (no allocation in a
  pan frame under the unix port).
- Returning to a retained canvas: `tests/test_ui_map_return.py` (`rot_tol`, `stale_ok`, the map
  page's first frame and the render after it; decision 261229-204911-100).
- The core-0 worker: `tests/test_map_core0.py` (a fake worker: same pixels as the synchronous
  path, the previous canvas shown meanwhile, cancel and supersede, no fetch or post while a job
  runs, random pans over a small tile cache posting only whole tiles, a failed batch redrawing
  the canvas once) and `tests/test_map_page_race.py` (random drags, rests, flicks, page
  changes, zoom taps, re-centres, GNSS updates and job completions on the map page; once idle
  the panel, modelled from the display's flushes, shows the synchronous render of the shown
  canvas for the current view, and with a small cache only whole tiles are posted).
- `test_maps_io.py` also: a refresh at the head keeps the view, random batches over a moving
  working set hand out only the tiles' own bytes (with and without the quarter budget).

The modules also import and render under the MicroPython unix port (`build/mpunix/micropython`
with the built-in gfx and c7map; checked by hand with a smoke script, and by
`tests/test_build_mpunix.py` for imports).

## Not done

- Measured device timings; the numbers above are estimates.
- Prefetching the ring of tiles around the view from an idle task (review H2 "M"). The
  raster runs on the core-0 worker ("Core-0 raster worker"), but cold tile reads from the eMMC
  still run in the UI task (20-200 ms per batch measured inside a UI pass).
- The map page passing `Gnss.lat_e7` / `lon_e7` (UI owner).
- Labels: built ([map-labels.md](map-labels.md)); rotated / curved road names, Latin
  Extended-A in the label fonts and device timings are not done.
- Country builds run on one machine (UK: 5 min of extracts and 13.5 min of build on 20 cores,
  5 GB per job); the six-monthly job that does it unattended is not built
  ([packs.md](packs.md) is the runbook it would follow). (Opening packs lazily: done,
  decision 261230-230000-191; device timings of the two-pass draw along a border and of a
  pack made again after release are not measured on hardware.)
- Elevation packs are all opened by `Nav.dem_set` (an index and a 64 KB cache each, in the
  heap); not lazy.
- The map page itself (UI), the scale bar and zoom controls; auto-zoom by speed
  (c606-oss `map_zoom.c`) belongs with the UI.
- GCJ-02 handling for China.
