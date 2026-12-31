# Elevation data (DEM)

Terrain heights for routes that arrive without elevation (Google Maps imports) and for the
barometer calibration at the ride start. Decision
261228-134257-32-copernicus-dem-3-arcsec-packs.md (source, format, resolution);
261228-134300-32-baro-calibration-from-dem.md (calibration).

```
Copernicus GeoTIFF tiles ──tools/dem/fetch.py──▶ build host ──tools/dem/build.py──▶ <id>.c7d
   (AWS open data, no account)                                  (catalogue "dem" object) │
                                                                                          ▼
          route import (convert.Converter) ◀── DemSet.elevation(lat, lon) ◀── c706/maps/<id>.c7d
          baro calibration (dem.baro)      ◀──┘
```

| piece | file |
|---|---|
| format constants, header, predictor | `src/c706/dem/fmt.py` |
| reader: `DemPack`, `DemSet`, bilinear lookups, tile cache | `src/c706/dem/pack.py` |
| catalogue entry, installed packs, updates | `src/c706/dem/catalog.py` (+ hook in `maps/catalog.py`) |
| barometer calibration | `src/c706/dem/baro.py` |
| fetch tiles, build packs | `tools/dem/fetch.py`, `tools/dem/build.py` |
| tests | `tests/test_dem_pack.py`, `tests/test_dem_baro.py`, `tests/data/route/tiny.c7d` |

## Source and licence

Copernicus DEM GLO-30 (1 arc-second) and GLO-90 (3 arc-seconds), from the public buckets
`copernicus-dem-30m` and `copernicus-dem-90m` (AWS open data). Free worldwide under the
Copernicus DEM licence
(https://dataspace.copernicus.eu/explore-data/data-collections/copernicus-contributing-missions/collections-description/COP-DEM).
Our packs are derived (resampled, rounded), so they carry the notice for modified data:

> produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space
> GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved

(WorldDEM-90 for GLO-90 builds). The pack's metadata holds it (`attribution`) and a short form
for screens (`attribution_short`, "Elevation: Copernicus DEM © DLR, Airbus").

**Checked against the licence text on 2026-12-30** (the licence for the GLO-30 instance as
Sentinel Hub's documentation hosts it, three pages; the GLO-90 notice on the Copernicus Data
Space page above):

- Article 4 grants reproduction, distribution, communication to the public and adaptation,
  free of charge, worldwide.
- Article 6(b): the notice for adapted data is the one above, word for word (with
  WorldDEM-90 for GLO-90). In our packs and in the catalogue's `dem` objects.
- **Article 6(c): whoever distributes the data, modified or not, must add this sentence to
  "a licence or any legal warning or notice covering their distribution": "The
  organisations in charge of the Copernicus programme by law or by delegation do not incur
  any liability for any use of the Copernicus WorldDEM-90".** Open: the pack host's
  `LICENCE.txt` does not carry it, and elevation packs (and routing packs, whose node
  elevations are this data) are public there since 2026-12-30. It is one sentence in that
  file; the pack metadata and the device's notices could carry it from the next build.
- Article 6(d): nothing may suggest that Copernicus, ESA or Airbus endorse the project.
- Article 6(e): those we pass the right to distribute on to are bound by the same.

Alternatives considered (SRTM, terrain tiles, FABDEM, ASTER, ALOS) are in the decision record.

Copernicus is a surface model: heights include buildings and trees, and a road on a bridge or
in a tunnel is not at terrain height. The route profile smoothing handles most of it (below).

## The .c7d format (version 1)

Little-endian. `header (64) | metadata JSON | cell table | tile table | tile payloads`.

| off | type | field |
|---|---|---|
| 0 | 4 bytes | magic `C7DM` |
| 4 | u16 | version 1 |
| 6 | u16 | header length 64 |
| 8 | u32 | flags (0) |
| 12 | u32 | file size |
| 16 | 4 x i32 | bounds of the region: min lon, min lat, max lon, max lat (1e-7 deg) |
| 32 | u32 | build time (Unix s) |
| 36 | u16 | tile edge T in samples (64) |
| 38 | u16 | latitude step in 1/100 arc-second (300 = 3") |
| 40 | u32, u32 | metadata offset, length |
| 48 | u32, u32 | cell table offset, cell count |
| 56 | u32 | tile table offset |
| 60 | u32 | CRC-32 of bytes 0..59 (0 = not set) |

**Cell** (16 bytes, one 1 x 1 degree square, sorted by latitude then longitude): i16 south
latitude, i16 west longitude, u16 nx (samples per row), u16 ny (rows), u16 longitude step
(1/100 arc-second), u16 tiles per row, u32 index of its first tile. Sample (r, c) is at
latitude south + 1 - r x lat step, longitude west + c x lon step (row 0 on the north edge;
the south edge is the next cell's row 0; pixel is point, as the Copernicus tiles). The
longitude step is the latitude step times Copernicus's factor: 1 below 50 degrees, 1.5 to 60,
2 to 70, 3 to 80, 4 to 85, 6 above (so cells are 1200 x 1200 at 3" below 50 degrees, 800 x 1200 in
Britain).

**Tile entry** (8 bytes): u32 offset, u32 length. Length 0: the offset field is an i32
constant for the whole tile, -32768 = no data (outside the region's box, or open sea cells
Copernicus has no tile for are simply absent). Otherwise a raw-deflate stream (window 2^13)
of T x T int16 residuals, row-major from the cell's north-west corner; sample = left + up -
up_left + residual (first row: left; first column: up). Edge tiles are padded by repeating the
last sample. Heights are whole metres (EGM2008).

Lookups: the cell table stays in RAM (16 bytes per square degree); a tile entry is read (8
bytes) when its tile is needed; a decoded tile is 8 KB; an LRU of 8 tiles (64 KB). Bilinear
between the four samples around the position, across tile and cell edges (rows of the cell
below and columns of the cell to the east are used; at a latitude band edge each row is
interpolated on its own longitude grid).

## Building packs

```
.venv/bin/python tools/dem/fetch.py --bbox -2.74,51.39,-2.50,51.55 -o tiles90 --product 90
.venv/bin/python tools/dem/build.py tiles90 -o gb-bristol.c7d --id gb-bristol --name Bristol \
    --bbox -2.7347,51.3961,-2.5095,51.5456 --res 3 --entry gb-bristol.json --url gb-bristol.c7d
```

`build.py` reads the GeoTIFFs with Pillow's libtiff (deflate, floating-point predictor; no
GDAL, no container), identifies each by its tie point, takes the mean of the source samples
in a box of the target step around each target sample (3 x 3 from GLO-30 at 3"; GLO-90 at 3"
is copied), rounds to metres, stores tiles outside the box as no-data constants, and adds a
`"dem"` object to the region's catalogue entry JSON (`tools/mappack/mkcatalog.py` copies it
into `catalog.json`). Pure Python: that island at 1" builds in 8 s, at 3" in 2.5 s on the
development machine; a country is minutes (numpy would cut that; not needed yet).

## Catalogue and download

A region entry may carry:

```json
"dem": {"format": 1, "version": "2026-12-28", "res_arcsec": 3, "size": 43137,
        "sha256": "<64 hex>", "url": "gb-bristol-2026-12-28.c7d"}
```

`maps.catalog.Region.dem` is then a `dem.catalog.DemEntry`, which has what `RegionDownload`
uses, so the network layer downloads `<id>.c7d` next to `<id>.c7m` with the same resume,
size and SHA-256 checks and power-loss recovery (`catalog.recover` handles `.c7d.state`). An
entry in an unknown format or with bad fields leaves the map region usable without DEM.
`dem.catalog.installed(maps_dir)` and `updates(cat, have, map_have)` list what to fetch.
`Nav.dem_changed()` reopens the packs after a download. The device's installer
([map-install.md](map-install.md)) downloads a region's `.c7d` right after its map pack, and
`tools/mappack/mkcatalog.py scan` adds the `dem` object for every `<id>.c7d` it finds beside a
map pack. The elevation packs of the first three entries are on the pack host since
2026-12-30 ([packs.md](packs.md)); a job that builds and uploads them unattended is not built.

## Resolution: size against climb accuracy

Sizes (pack bytes; 1 m quantisation; lookups against bilinear on the raw GLO-30 at 2000
random points):

| region | 1" | 2" | 3" | error vs raw 1" (rms / p95), 1" / 3" |
|---|---|---|---|---|
| Bristol map region (city, 260 km² box) | 194 KB | 75 KB | 43 KB | 0.19 / 0.36 m; 1.78 / 3.81 m |
| a mountainous island | 2.53 MB | 744 KB | 421 KB | 0.13 / 0.31 m; 1.64 / 3.36 m |

That is about 0.7 KB per km² of land at 1" and 0.12-0.16 KB at 3": Great Britain about 150 MB
at 1" and 30-45 MB at 3" (estimates), against 200-350 MB of map pack.

Built for the region packs (decision 261229-181500-98), from GLO-90, 3", 2026-12-29, on the
development machine (pure Python):

| pack | box | cells | size | build |
|---|---|---|---|---|
| `gb.c7d` (United Kingdom) | -8.7, 49.8 .. 1.8, 60.9 | 93 | 27.4 MB | 55 s, 104 MB RAM |
| `es-canarias.c7d` (Canary Islands) | -18.25, 27.55 .. -13.3, 29.5 | 12 | 0.97 MB | 6 s |
| `gb-london.c7d` (London and South East, the first pack) | -1.0, 50.7 .. 0.75, 52.15 | 6 | 1.6 MB | |
| `za.c7d` (South Africa, 2026-12-30) | 16.3, -35.0 .. 33.0, -22.0 | 195 | 129.8 MB | 3.7 min, 0.25 GB RAM; 195 source tiles (781 MB) fetched in 66 s |

South Africa's is five times the United Kingdom's: twice the cells, full 1200 x 1200 cells
below 50 degrees where Britain's are 800 x 1200, and land in nearly all of them (0.46 bytes
per sample over the box against 0.31), half of it Namibia, Botswana, Zimbabwe, Mozambique,
Lesotho and Eswatini.

The UK box also holds most of Ireland and a strip of northern France (the format stores
boxes, not outlines); the open sea is constant tiles. Fetch: `tools/dem/fetch.py --bbox ...
--product 90`: 93 GLO-90 source tiles for the UK box (179 MB), 12 for the Canaries (6 MB);
open-sea squares have none.

Climb accuracy, on test rides (the route's line from the recording,
elevation from the DEM as for a Google Maps import, compared with the recorded barometric
profile; both smoothed as the importer does): the total ascent from the DEM came within
about 5 % of the recorded one at 1", 2" and 3", with a 200 m grade error of 1.2-1.6 % rms. Before
tunnel and viaduct bridging one ride's DEM profile had 4.2 % grade error and 46-62 % "max
grades" (the road under ridges); before it the envelope approach was tried and dropped (it
widened dips). GLO-90 gave the same figures as our 3" from GLO-30 to 0.01 %. The same climbs
are found at every resolution. So 3" is the default.

Smoothing for DEM profiles (`route.profile.smooth_road(.., "dem")`): 200 m running median
(short bridges, cuttings, single buildings), `excursions()` (a stretch that leaves the
road's level steeper than 15 % and comes back within 2 km to a level reachable at 15 % is
replaced by a straight line: tunnels, viaducts), two 100 m running means. A real ramp
steeper than 15 % that ends in a flat comes out spread over a longer stretch (same gain).

## Barometer calibration

`dem.baro.BaroCal`, run by the nav task: with a DEM height at the position, a 3D fix with HDOP
<= 2, 6+ satellites, accuracy <= 10 m when known, and the ride stopped or under two minutes
old, the median of ten one-second estimates of `qnh = p / (1 - h / 44330) ^ (1 / 0.1903)` is
set on `NrfLink.qnh_pa` once per power-on; `baro_alt` is re-put and the ride's altitude
filter restarted so no ascent is counted; references outside 870-1085 hPa are refused; a
notice "Altitude calibrated" appears. Expected error +-5 m (surface model in towns and woods).

## Device cost

MicroPython unix port on the development machine: a tile decode (inflate + prediction) 0.55
ms, a cached lookup 6 µs; estimated on the ESP32-S3 (x30) 15-20 ms per decode and 0.2 ms per
lookup. A 96 km import samples 4,800 points and decodes 14 tiles at 3" (48 at 1").

## Not done

- The liability sentence of the Copernicus licence in the pack host's notice ("Source and
  licence").
- A job that fetches, builds and uploads the packs unattended ([packs.md](packs.md) is the
  runbook, done by hand for the first set). An elevation pack cut to the country's outline:
  the pack covers its whole box (South Africa's is 130 MB, about half of it other countries).
- The short DEM notice shows in a route's menu when its elevation came from the DEM; it
  should also go to Menu > About next to the OSM one (request to the UI owner).
- Contour lines on the map (gap analysis L7) from the same data.
- Device timings (estimates above).
