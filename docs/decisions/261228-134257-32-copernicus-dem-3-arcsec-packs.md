# Elevation from Copernicus DEM, in 3 arc-second .c7d packs per map region

- Status: accepted (resolution: 3" accepted by the owner, 261228-181031-03)
- Decided by: agent (routes and climbs builder)
- Date: 2026-12-28

## Context

Routes from Google Maps carry no elevation; climbs need it. Barometric calibration at the ride
start can use it too. The data must be free to redistribute in derived form, global, and small
enough to download with the map packs over Wi-Fi.

## Options

| source | resolution | licence | notes |
|---|---|---|---|
| Copernicus DEM GLO-30 / GLO-90 | 1" / 3" | free, worldwide, attribution notice ("produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved") | TanDEM-X 2011-2015, few voids, public AWS buckets, a surface model (buildings, trees) |
| SRTM v3 (NASA) | 1" | public domain | 2000 data, 60N-56S only (nothing above 60N: Shetland, northern Scandinavia), voids filled from other sources, Earthdata login |
| Mapzen / AWS Terrain Tiles | mixed | per-source attributions (SRTM, ETOPO1, national LiDAR ...) | uneven quality between sources |
| FABDEM (Copernicus with buildings and forest removed) | 1" | CC BY-NC-SA 4.0 | best for roads, but non-commercial: unclear for a GPL project's public downloads |
| ASTER GDEM v3 | 1" | free with attribution | noisier than Copernicus |
| ALOS AW3D30 | 1" | free with attribution (JAXA) | comparable to Copernicus, older |

## Decision

- Source: **Copernicus DEM** (GLO-90 tiles for 3" packs, GLO-30 for 1"), attribution in the pack
  metadata and on the screens that show DEM-derived data.
- Format: `.c7d` (docs/design/dem.md): 1 x 1 degree cells on the Copernicus grid (pixel is
  point, longitude spacing by latitude band), 64 x 64 tiles of int16 metres, planar prediction
  and raw deflate per tile, constant tiles stored in the tile table, a 64-byte header with CRC.
  Bilinear lookups, an 8-tile LRU cache (64 KB).
- Default resolution **3"** (90 m): on test rides (DEM profile against the
  recorded barometric one) the 200 m grade error is 1.6 % at 3" against 1.2 % at 1", ascent
  within 1-5 % at both, the same climbs found; the pack is 5-6 times smaller (a mountainous island 0.42 MB
  against 2.5 MB; Bristol 43 KB against 194 KB; estimated GB 40-50 MB against 150 MB).
  `tools/dem/build.py --res 1` builds 1" packs for regions where size does not matter.
- Catalogue: an optional `"dem"` object per region entry, downloaded by the same resumable,
  hash-checked `RegionDownload` into `c706/maps/<id>.c7d`.

## Consequences

- The R2 job (not built) runs `tools/dem/fetch.py --product 90` and `tools/dem/build.py` per
  region and uploads the `.c7d` next to the `.c7m`.
- The owner may prefer 1" (open question in the report); the device reads both.
- Copernicus is a surface model: on bridges, in cuttings, under trees and in towns the terrain
  height is not the road's. Profiles from it are smoothed for road grades (median, tunnel and
  viaduct bridging, mean; route.profile).
