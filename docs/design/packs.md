# Country packs: build, check, publish

What a rider installs from Menu > Maps is one **country entry**: the map pack (`.c7m`,
[maps.md](maps.md)), its elevation pack (`.c7d`, [dem.md](dem.md)), its routing pack
(`.c7n`, [routing.md](routing.md)) and, for the United Kingdom, the postcode file (`.c7p`,
[postcodes.md](postcodes.md)), listed in `catalog.json` on the project's pack host
(`https://c706-packs.aquarat.co.uk/`, [map-install.md](map-install.md)). This page is the
runbook for building, checking and publishing a country, the record of the first set, and
the plan for the EU countries. Decisions: 261230-133000-138 (packs about every six months),
261230-132700-135 (catalogue entries with several files), 261230-160500-147 (boxes, versions
and what the first set holds), 261230-160500-148 (the check before publishing),
261230-195500-170 and 261230-201000-171 (the postcode file: its licence, its place in the
catalogue), 261230-230000-187 to -191 (per-country speed rules, roads probably unpaved,
destinations, margins, packs opened lazily) and 261230-233000-192 (the second set: the EU,
South Africa with Lesotho and Eswatini, the Canary Islands again).

| piece | file |
|---|---|
| map pack in parts, one extract | `tools/mappack/regions.py`, `tools/mappack/build.py` |
| elevation tiles and pack | `tools/dem/fetch.py`, `tools/dem/build.py` |
| routing pack | `tools/routepack/build.py` |
| postcode file (United Kingdom) | `tools/postcodes/build.py` |
| the check before publishing | `tools/packs/check.py`, places and trips per country in `tools/packs/places/<id>.json` |
| catalogue and upload folder | `tools/mappack/mkcatalog.py scan`, `mkcatalog.py add` (one extra file into the catalogue on the host) |
| tests | `tests/test_packs_check.py`, `tests/test_install_catalog.py`, `tests/test_install_postcodes.py` |

## The first set (published 2026-12-30)

| id | name | group | version | map `.c7m` | elevation `.c7d` | routing `.c7n` | entry |
|---|---|---|---|---|---|---|---|
| `gb` | United Kingdom | United Kingdom and Ireland | 2026-12-28 | 672,674,819 | 27,446,483 | 418,750,312 | 1,118.9 MB |
| `es-canarias` | Canary Islands | Europe | 2026-12-28 | 16,324,954 | 996,162 | 13,241,468 | 30.6 MB |
| `za` | South Africa | Africa | 2026-12-29 | 190,037,078 | 129,834,972 | 210,809,576 | 530.7 MB |

1,680 MB in nine files. The version is the date of the OpenStreetMap snapshot (decision 138).

**Inputs.**

| | United Kingdom | Canary Islands | South Africa |
|---|---|---|---|
| Geofabrik extract | `europe/united-kingdom`, `united-kingdom-261228.osm.pbf` | `africa/canary-islands`, `canary-islands-261228.osm.pbf` | `africa/south-africa`, `south-africa-261229.osm.pbf` |
| size | 2,308,271,401 bytes | 61,366,718 | 426,705,229 |
| OSM data up to | 2026-12-28T21:21:02Z | 2026-12-28T21:21:02Z | 2026-12-29T21:22:51Z |
| box (min lon, min lat, max lon, max lat) | -8.7, 49.8, 1.8, 60.9 | -18.25, 27.55, -13.3, 29.5 | 16.3, -35.0, 33.0, -22.0 |
| zoom-8 parts | 135 | one extract | 143 |
| sea polygons | `water-polygons-split-4326` of 2026-12-29 (osmdata.openstreetmap.de) | the same | the same |
| elevation tiles | Copernicus GLO-90, 93 tiles | 12 tiles | 195 tiles (26 squares of the box are open sea and have none), 0.8 GB, fetched in 66 s |

**Build times and memory** (the development machine: aarch64, 20 cores, 62 GB; wall time;
"RAM" is the largest process):

| step | United Kingdom | Canary Islands | South Africa |
|---|---|---|---|
| part extracts (`osmium extract -s smart`, ten per run) | 5.4 min, 3.0 GB of parts (2026-12-29) | none | 2.1 min in 15 runs, 499 MB of parts; a run needs more than 12 GB ("Memory and disk") |
| map pack | 13.5 min with 6 jobs, 82 min of CPU, 5.2 GB for the largest part (2026-12-29) | 88 s, 1.5 GB | 2.8 min with 6 jobs, 17 min of CPU, 1.3 GB for the largest part |
| elevation pack | 55 s, 0.11 GB | 6 s, 0.08 GB | 3.7 min, 0.25 GB |
| routing pack with elevation, one process | **10.0 min** (read 5.1, graph and elevation 2.6, write 2.2), **4.9 GB** | 17 s, 0.35 GB | **4.8 min** (read 1.7, graph and elevation 1.8, write 1.3), **3.4 GB** |
| routing pack, what it holds | 8,381,450 nodes, 9,570,449 edges, 830,037 tiles | 210,410 / 260,458 / 16,109 | 3,122,005 / 4,113,172 / 466,572 |

- The United Kingdom and Canary Islands map and elevation packs are the files built on
  2026-12-29 (decision 261229-181500-98). They were checked against the builders as merged
  on 2026-12-30 before being published: the Canary Islands map pack and both elevation packs
  rebuilt to the same bytes (same `--built`), and three parts of the United Kingdom rebuilt
  with the current builder gave 21,267 tiles identical to the pack's. The style change of
  decision 261230-090000-113 (lower density at zoom 13 and below) needs no rebuild: it hides
  classes in the style table, the packs are unchanged.
- **Node elevations in cell order** (2026-12-30). The routing builder asked the elevation
  pack for each node in graph order, which jumps about the country, so nearly every lookup
  decoded a DEM tile: the United Kingdom took 26.1 min (19.0 of them in the graph and
  elevation step), South Africa 7.3. `add_elevation` now walks the nodes in rows of
  DEM-tile-sized cells. Same bytes (the Canary Islands and South Africa packs rebuilt
  identical; the United Kingdom's differs only in its build time), 10.0 and 4.8 min.
- **`--parts` does not save memory.** The United Kingdom's routing pack read from the map
  pack's 135 part extracts took 10.6 min and 4.7 GB against 10.0 min and 4.9 GB from the one
  extract: what fills the memory is the graph, not the extract's node locations. The two
  packs are not the same either: the `--parts` one has 651 more nodes and four ferry ways
  fewer (222 against 226). `--parts` keeps a way whole where `--bbox` cuts it at the box
  (ferry lines run past it), and takes a way only from the part that holds its first node.
  The published packs are built from the one extract with `--bbox`.
- Routing packs are larger than routing.md's first estimate where roads, not buildings, fill
  the extract: South Africa's is 0.49 of its extract (the estimate was 75 MB from the United
  Kingdom's 0.18), and its build needs 8 GB of RAM per GB of extract against 2.1 for the
  United Kingdom.

## The second set (built 2026-12-30 and 2026-12-31; on the host since 2026-12-31)

Decision 261230-233000-192. The 27 EU countries, South Africa again (with Lesotho and
Eswatini, version 2026-12-30) and the Canary Islands again (version 2026-12-29, the cost
model changed for them); the United Kingdom's entry is kept as it was, postcode file
included. EU extracts of 2026-12-29 (`<country>-261229.osm.pbf`, 25.0 GB, every `.md5`
checked), the boxes of the plan below (Spain's from 35.25 N, for Melilla), the sea polygons
of 2026-12-29, Copernicus GLO-90 tiles in one shared folder. Times are wall-clock on the
development machine, with other agents' tests running beside; "GB" is the largest process
(`/usr/bin/time`); routing packs with the EU neighbours' margins.

| id | country | extract MB | map MB | elevation MB | routing MB | entry MB | part extracts: min (runs) | map: min (jobs, GB) | elevation min | routing: min (GB) | check |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `mt` | Malta | 9 | 1.8 | 0.0 | 2.3 | 4.1 | 0.0 min (1) | 0.2 (6, 0.2) | 0.0 | 0.1 (0.1) | passed, 3/3 trips |
| `lu` | Luxembourg | 48 | 18.4 | 0.9 | 12.2 | 31.5 | 0.0 min (1) | 0.9 (6, 0.9) | 0.0 | 0.2 (0.3) | passed, 3/3 trips |
| `cy` | Cyprus | 38 | 15.1 | 1.1 | 16.6 | 32.8 | 0.1 min (1) | 0.9 (6, 1.0) | 0.1 | 0.3 (0.4) | passed, 3/3 trips |
| `ee` | Estonia | 126 | 62.1 | 6.1 | 30.3 | 98.5 | 0.3 min (3) | 1.2 (6, 1.0) | 0.2 | 0.6 (0.5) | passed, 3/3 trips |
| `lv` | Latvia | 142 | 73.3 | 10.4 | 41.1 | 124.8 | 0.4 min (4) | 1.1 (6, 1.2) | 0.2 | 0.8 (0.6) | passed, 3/3 trips |
| `bg` | Bulgaria | 181 | 108.4 | 18.5 | 71.7 | 198.6 | 0.3 min (3) | 1.7 (6, 1.7) | 0.4 | 1.4 (1.0) | passed, 3/3 trips |
| `hr` | Croatia | 203 | 101.8 | 22.7 | 61.0 | 185.5 | 0.3 min (3) | 2.0 (6, 1.8) | 0.5 | 1.5 (1.4) | passed, 3/3 trips |
| `lt` | Lithuania | 225 | 110.5 | 10.0 | 53.4 | 173.9 | 0.5 min (3) | 1.6 (6, 1.5) | 0.2 | 1.1 (0.7) | passed, 3/3 trips |
| `si` | Slovenia | 316 | 144.3 | 6.5 | 55.1 | 205.9 | 0.1 min (1) | 3.9 (6, 4.5) | 0.1 | 1.3 (1.1) | passed, 3/3 trips |
| `hu` | Hungary | 334 | 107.0 | 16.7 | 98.7 | 222.5 | 0.8 min (3) | 2.4 (6, 1.6) | 0.4 | 2.1 (1.3) | passed, 3/3 trips |
| `ro` | Romania | 337 | 178.4 | 40.1 | 117.6 | 336.1 | 1.9 min (20, 1 killed) | 2.2 (6, 1.0) | 0.9 | 2.6 (1.9) | passed, 3/3 trips |
| `gr` | Greece | 344 | 151.6 | 41.1 | 163.3 | 356.0 | 0.7 min (7) | 2.9 (6, 1.5) | 1.0 | 3.5 (2.2) | passed, 3/3 trips |
| `sk` | Slovakia | 351 | 112.4 | 12.1 | 82.9 | 207.3 | 0.7 min (2) | 2.1 (6, 2.0) | 0.2 | 2.0 (1.2) | passed, 4/4 trips |
| `ie` | Ireland | 422 | 135.2 | 7.3 | 102.8 | 245.3 | 0.8 min (11, 2 killed) | 2.7 (6, 1.5) | 0.2 | 2.1 (1.3) | passed, 4/4 trips |
| `pt` | Portugal | 432 | 159.3 | 16.0 | 150.5 | 325.8 | 0.8 min (7, 1 killed) | 3.4 (6, 3.5) | 0.3 | 3.1 (2.0) | passed, 4/4 trips |
| `dk` | Denmark | 500 | 116.2 | 8.3 | 98.8 | 223.3 | 1.3 min (12, 1 killed) | 2.3 (6, 1.5) | 0.3 | 2.0 (1.2) | passed, 3/3 trips |
| `be` | Belgium | 703 | 150.4 | 6.0 | 99.2 | 255.7 | 0.7 min (5, 1 killed) | 5.2 (6, 3.5) | 0.1 | 2.7 (2.2) | passed, 3/3 trips |
| `fi` | Finland | 782 | 567.1 | 51.5 | 217.5 | 836.1 | 3.5 min (18) | 7.6 (6, 1.8) | 1.2 | 4.5 (2.3) | passed, 3/3 trips |
| `at` | Austria | 819 | 290.5 | 26.0 | 197.4 | 513.9 | 1.6 min (12, 1 killed) | 4.0 (6, 3.5) | 0.4 | 4.9 (2.6) | passed, 3/3 trips |
| `cz` | Czech Republic | 958 | 258.8 | 17.0 | 152.7 | 428.6 | 1.3 min (3) | - (6, -) | 0.3 | 3.7 (2.2) | passed, 3/3 trips |
| `se` | Sweden | 1125 | 1043.2 | 69.2 | 230.7 | 1343.1 | 8.4 min (81) | 12.3 (6, 3.1) | 1.7 | 5.1 (4.1) | passed, 3/3 trips |
| `nl` | Netherlands | 1419 | 267.6 | 4.4 | 121.5 | 393.4 | 1.4 min (6) | 12.5 (4, 7.9) | 0.1 | 3.8 (4.2) | passed, 4/4 trips |
| `es` | Spain | 1517 | 575.5 | 84.3 | 514.3 | 1174.0 | 4.6 min (33) | 8.4 (6, 3.8) | 1.8 | 12.0 (7.0) | passed, 4/4 trips |
| `pl` | Poland | 2136 | 672.2 | 40.1 | 400.0 | 1112.3 | 4.0 min (19) | 15.9 (4, 3.3) | 0.8 | 9.2 (4.7) | passed, 4/4 trips |
| `it` | Italy | 2267 | 683.8 | 75.0 | 508.0 | 1266.8 | 8.0 min (44) | 11.2 (6, 4.0) | 1.9 | 11.8 (8.2) | passed, 4/4 trips |
| `de` | Germany | 4913 | 1209.8 | 54.7 | 940.1 | 2204.6 | 14.3 min (24) | 30.1 (4, 4.6) | 1.1 | 22.4 (9.4) | passed, 5/5 trips |
| `fr` | France | 5144 | 1214.9 | 109.0 | 928.6 | 2252.5 | 16.1 min (41) | 32.5 (4, 4.0) | 2.2 | 21.4 (10.3) | passed, 4/4 trips |
| `za` | South Africa, Lesotho, Eswatini (2026-12-30) | 588 (merged) | 233.7 | 129.8 (kept, 2026-12-29) | 227.6 | 591.1 | 3.3 min (48) | 3.7 (6, 1.3) | - | 5.2 (3.3) | passed, 24/24 trips |
| `es-canarias` | Canary Islands (2026-12-29) | 61 | 16.3 | 1.0 (kept, 2026-12-28) | 13.2 | 30.6 | none | 1.9 (1, 1.5) | - | 0.3 (0.4) | passed, 8/8 trips, the ferry with the switch on |
| | **27 EU countries** | | 8530 | 755 | 5468 | **14753** | | | | | |

MB are 10^6 bytes. "killed" counts the runs of ten that were killed before the runs of three
(their minutes are in the column). The Czech Republic's map build ran in a queue that was
stopped and finished on its own, so its time was not recorded. Together with the United
Kingdom's unchanged entry (1,129.5 MB) the catalogue names 30 entries, 91 files and 16.5 GB;
85 files (15.2 GB) are new on the host, the two kept elevation packs are already there.

**On the host since 2026-12-31.** The catalogue was made with `mkcatalog.py scan ...
--keep live.json --keep-id gb` over an upload folder of hard links. Uploaded 2026-12-31 in
one job: each of the 85 new files put through the S3 API and read back with its SHA-256,
nothing deleted, `catalog.json` last (the uploaded bytes). Verified from the public address
the same day: the catalogue parses with `secure=True` (30 entries, groups United Kingdom and
Ireland, Europe, Africa), all 91 files it names answer HEAD with their catalogue size, and a Range of the largest (`fr-2026-12-29.c7m`, 1.21 GB) gives 206 and
the right bytes; 16.5 GB in the catalogue. The four replaced objects `za-2026-12-29.c7m`,
`za-2026-12-29.c7n`, `es-canarias-2026-12-28.c7m` and `es-canarias-2026-12-28.c7n` (about
0.35 GB) are still on the host until the owner says to remove them, one at a time.

**Checks** (`tools/packs/check.py`, decision 148; places files `tools/packs/places/<id>.json`:
the capital and a second city, three or four public landmarks each): every country passed:
the three readers open the files, 400 tiles a level and the views at zoom 11, 13 and 15
render, every place has a height, and every trip is found in 1.5 MiB with a climb figure.
The cross-border trips of the places files are found inside one pack through its margin:
Kehl to Strasbourg Cathedral (Germany, 5.8 km), Strasbourg Cathedral to Kehl (France),
Esch-sur-Alzette to Audun-le-Tiche (Luxembourg into France, 4.2 km), Bratislava to Kittsee
(Slovakia into Austria, 7.7 km), Maseru to Ladybrand (Lesotho into South Africa, 19.6 km,
the merged extract). Two failed on the first run and were fixed in the code, not in the
places files: Lisbon's Praça do Comércio sits on a pedestrian square whose outline no
stored way joins to the streets (decision 261230-233000-193), and South Africa's Rhodes
Memorial (decision 261230-230000-189).

**What went wrong on the way.** Runs of ten part extracts were killed at the 26 GB cap
(exit 137 within seconds, no message) for Romania, Portugal, Denmark, Belgium, Austria and
Ireland; runs of three passed (`regions.py` `BATCH` is 3 now). Germany's margin cut with
eight outputs was killed at 20 GB; four runs of two passed in 25 s each. One routing
queue was stopped and restarted when the margins were found incomplete (Luxembourg was
rebuilt with Germany's margin).

**Map packs are larger than the plan's estimate**: 0.29 of the extract was the United
Kingdom's ratio; Sweden's map pack is 0.93 of its extract (1.04 GB: forests and lakes at
every level over 450,000 km²), Finland's 0.73, the Baltic and Balkan countries about 0.5;
Germany's, France's and the Netherlands', whose extracts are mostly buildings, 0.19-0.25.
Routing packs are 0.09 (the Netherlands) to 0.47 (Greece) of the extract.

**PSRAM each map pack holds once a view meets it** (`Pack(lazy=True).ensure()`; the 512 KB
tile cache, the whole directories of the lower levels up to 1 MB, the 96 KB directory-block
cache when a level is read in blocks): Malta 0.51 MB, the Canary Islands 0.62, Hungary 0.71,
Sweden 0.71, Italy 1.02, Germany 1.12, the United Kingdom 1.12, France 1.28, South Africa
1.38. With about 3.4 MB free while riding, two packs at once fit with room, three of the
small ones; with lazy opening (decision 261230-230000-191) the number installed does not
matter.

**Surface guess and margins** (decisions 188, 190), km of road marked probably unpaved:
Sweden 56,088 (mostly unclassified: its gravel roads), Spain 12,287, Poland 13,409, Italy
7,568, Germany 60, the Netherlands none. Ways taken from the neighbours' margins: Germany
757,723 (from nine neighbours), the Netherlands 249,101, Poland 217,109, Italy 206,478, Spain
177,601, Sweden 85,764.

## The postcode file (published 2026-12-30)

`gb-2026-10-19.c7p`, 10,652,982 bytes, SHA-256 `246199f0…d0f368`: 1,748,497 postcodes of
Great Britain from OS Code-Point Open release 2026-11 (its copyright date, 2026-10-19, is
the version), built in 23 s by `tools/postcodes/build.py` ([postcodes.md](postcodes.md)).
It is an extra file of the `gb` entry (`kind` `postcodes`, to `c706/maps/gb.c7p`), which is
now four files and 1,129,524,596 bytes.

- **The catalogue** was made from the one on the host with `mkcatalog.py add` (the 1.68 GB
  of packs were no longer on the development machine): `generated`
  2026-12-30T20:31:23Z, 4,434 bytes. Compared with the catalogue of 16:00:16Z, the three
  entries are identical but for the one file object added to `gb`: the nine pack files keep
  their names, sizes and hashes.
- **One upload job**: the postcode file, read back through the S3 API with
  the right SHA-256 before anything else went up; then `LICENCE.txt` with the postcode
  section added ("Data licences"); `catalog.json` last. Thirteen objects in the bucket.
- **Checked from the public address**, without credentials: `catalog.json?t=<time>` and
  `LICENCE.txt` are the bytes uploaded (`application/json`, `text/plain; charset=utf-8`);
  `c706.maps.catalog.parse(..., secure=True)` gives three entries, `gb` with four files;
  the postcode file downloads whole with the catalogue's size and SHA-256
  (`application/octet-stream`, `cf-cache-status: DYNAMIC`), a `Range` request gives 206 and
  the right bytes; a `HEAD` of each of the ten files gives the catalogue's size.
- **What a unit with the United Kingdom installed gets**, tried with the device's
  installer on the development machine against the host (`c706.maps.install`,
  `c706.wifi.station` over a stand-in `hal.net`, `c706.wifi.client`; CPython, and the
  MicroPython unix port with its mbedtls and the firmware's root store), on a storage
  folder holding the three United Kingdom files as the installer records them (sparse
  files of the catalogue's sizes, `installed.json` with its hashes):

  | | CPython | MicroPython unix port |
  |---|---|---|
  | the `gb` entry in the list | "Update", "10.2 MB to download" | the same |
  | files to fetch | the postcode file only: 10,652,982 bytes, nothing replaced | the same |
  | the other entries | as before (not installed, 30.6 and 530.7 MB) | the same |
  | the job | done, no retry; the entry "installed" | the same |
  | the installed `gb.c7p` | the catalogue's SHA-256 | the same |
  | after it, with no restart | `postcodes.installed()` true; "sw1a 1aa" gives SW1A 1AA at 51.50101, -0.14159; "BT1 1AA" gives "Northern Ireland postcodes are not included" | the same |

  Not tried on a C706: the unit was in use for another measurement.

## Runbook: one country

Run from the repository root. `W` is a scratch folder outside the repository (packs and
extracts are never committed); the Python tools use `.venv` (pyosmium, Pillow), `osmium` is
osmium-tool in a container (any image with the distribution's `osmium-tool` package;
1.19 here), C code is built in the pinned container (`tools/build.sh`).

**1. Fetch.** The country's extract from Geofabrik (`https://download.geofabrik.de/`, the
dated file, with its `.md5`), once per set the sea polygons
(`https://osmdata.openstreetmap.de/download/water-polygons-split-4326.zip`), and the
elevation tiles:

```
curl -LO https://download.geofabrik.de/africa/south-africa/south-africa-261229.osm.pbf
.venv/bin/python tools/dem/fetch.py --bbox=16.3,-35.0,33.0,-22.0 -o $W/dem90 --product 90
```

Choose the box: the country's land with a margin, on whole tenths of a degree. The map pack,
the elevation pack and the routing pack all take the same box (decision 147). Islands far
away are left out (South Africa's Prince Edward Islands) or get an entry of their own (the
Canary Islands).

**2. Map pack.** A small extract (the Canary Islands: 61 MB, 1.5 GB of RAM) in one go:

```
.venv/bin/python tools/mappack/build.py $W/canary-islands-261228.osm.pbf -o $W/out/es-canarias.c7m \
    --id es-canarias --name "Canary Islands" --version 2026-12-28 \
    --bbox=-18.25,27.55,-13.3,29.5 --sea $W/water-polygons-split-4326/water_polygons.shp
```

A country in parts ([maps.md](maps.md), "Country packs"):

```
.venv/bin/python tools/mappack/regions.py plan --bbox=16.3,-35.0,33.0,-22.0 --dir $W/za \
    --pbf $W/south-africa-261229.osm.pbf           # plan.json, extracts-00..14.json
for c in $W/za/extracts-??.json; do                # one run per config
    podman run --rm --userns=keep-id --memory 26g -v $W:$W:z osmium \
        osmium extract -c $c -s smart --overwrite $W/south-africa-261229.osm.pbf
done
.venv/bin/python tools/mappack/regions.py build --dir $W/za -o $W/out/za.c7m --id za \
    --name "South Africa" --sea $W/water-polygons-split-4326/water_polygons.shp \
    --jobs 6 --version 2026-12-29
```

**3. Elevation pack**, the same box and version:

```
.venv/bin/python tools/dem/build.py $W/dem90 -o $W/out/za.c7d --id za --name "South Africa" \
    --bbox=16.3,-35.0,33.0,-22.0 --res 3 --version 2026-12-29
```

**4. Routing pack**, from the whole extract, with the elevation pack and the box:

```
.venv/bin/python tools/routepack/build.py $W/south-africa-261229.osm.pbf -o $W/out/za.c7n \
    --id za --name "South Africa" --dem $W/out/za.c7d --bbox=16.3,-35.0,33.0,-22.0 \
    --version 2026-12-29 --stats $W/out/za.route-stats.json
```

`--stats` writes the km of way by class, traffic level and surface, tagged or assumed: read
it for a country the tag tables were not written for ("South Africa" below).

**4b. Margins** (decision 261230-230000-190). Once per set, with every country's extract at
hand and Geofabrik's boundary polygons (`https://download.geofabrik.de/europe/<name>.poly`):

```
.venv/bin/python tools/routepack/margin.py plan $W/margin-countries.json --out $W/margin
for n in $W/margin/margin-??.json; do                # one neighbour at a time, alone
    podman run --rm --userns=keep-id --memory 24g -v $W:$W:z osmium \
        osmium extract -c $n -s complete_ways --overwrite $W/<neighbour>-261229.osm.pbf
done
```

and the routing pack of step 4 gets `--margin $W/margin/<id>-from-<n>.osm.pbf` for each
neighbour. Germany's config has eight outputs: at 20 GB osmium was killed (exit 137); it
went in four runs of two. One osmium run at a time.

**Part extracts in runs of three.** `regions.py plan` writes configs of ten parts. On
2026-12-30 runs of ten were killed at the 26 GB cap (exit 137 within 6-21 s, no message)
for Romania, Portugal, Denmark, Belgium and Austria, whatever ran beside them; in runs of
three they passed. `regions.py plan` now writes configs of three (`BATCH`); run each with
the same command.

**4c. A country with neighbours inside its box and no entry of their own** (South Africa
with Lesotho and Eswatini): merge the extracts first and build everything from the merge:

```
podman run ... osmium merge --overwrite -o $W/za-ls-sz-261230.osm.pbf \
    south-africa-261230.osm.pbf lesotho-261230.osm.pbf swaziland-261230.osm.pbf
```

**5. Check** (decision 148). A places file per country names public landmarks, the views
to draw and the trips to find:

```
.venv/bin/python tools/packs/check.py $W/out za --places tools/packs/places/za.json \
    --png $W/shots --json $W/out/za.check.json
```

It opens the three files with the device's readers, draws about 400 tiles per level and the
views (zoom 11, 13, 15, with labels) with the host build of the C renderer, reads an
elevation at every place, and searches the trips with the host build of the search in the
device's 1.5 MiB, taking the destination as the device does (`Router.dest_targets`: the
nearest ridable way when the nearest is walked and cannot be reached). It fails on: a file
the reader refuses, an id that is not the file name, a routing pack whose version differs
from the map pack's (an elevation pack kept from the entry's previous build may carry an
older one: its data is not OSM's, and keeping it saves the rider the download), a rejected tile, a view with no map, a place
without a height, a routing pack without node elevations, a trip not found, a route found
with the default settings that uses steps or a ferry, a route without a climb figure. The
`switch` trips are searched twice, with "Allow steps and ferries" off and on, and the second
must use what the file says (a ferry, steps). Look at the pictures. Nothing is published
while it fails.

**5b. Postcode file** (the United Kingdom only; [postcodes.md](postcodes.md)). Not tied to
the maps' version: build it when Code-Point Open has a new release (February, May, August,
November), or with the country.

```
.venv/bin/python tools/postcodes/build.py --work $W/codepoint -o $W/out/gb.c7p
```

It downloads the archive from the OS Downloads API (no account), takes the acknowledgement
lines from the archive's own licence file, writes the table and reads it back; 23 s. It
stops if the licence file has changed: read the terms again before publishing
(decision 261230-195500-170). When the year in the lines has changed, the host's
`LICENCE.txt` gets the new lines in the same upload.

**6. Catalogue.** All countries' files in one folder as `<id>.c7m`, `<id>.c7d`, `<id>.c7n`
(and `gb.c7p`):

```
.venv/bin/python tools/mappack/mkcatalog.py scan $W/out --out $W/upload \
    --groups $W/groups.json --extra .c7n=routing:c706/maps \
    --extra .c7p=postcodes:c706/maps --link
```

When some entries are not rebuilt and their files are not at hand (the United Kingdom's,
whose postcode file has a version of its own), keep their entries from the catalogue on the
host exactly as they are:

```
.venv/bin/python tools/mappack/mkcatalog.py scan $W/out --out $W/upload \
    --groups $W/groups.json --extra .c7n=routing:c706/maps --link \
    --keep $W/live.json --keep-id gb
```

When only one extra file is new and the other packs are not at hand (a new postcode file
between two map builds), add it to the catalogue that is on the host; every other entry,
name and hash stays as it is, so no installed pack is fetched again:

```
curl -s "https://c706-packs.aquarat.co.uk/catalog.json?t=$(date +%s)" -o $W/live.json
.venv/bin/python tools/mappack/mkcatalog.py add $W/live.json $W/out/gb.c7p \
    --extra .c7p=postcodes:c706/maps --out $W/upload
```

`groups.json` is `{"groups": ["United Kingdom and Ireland", "Europe", "Africa"], "regions":
{"gb": "United Kingdom and Ireland", "es-canarias": "Europe", "za": "Africa"}}`. Routing
packs are installed beside the map packs (`c706/maps/<id>.c7n`), hence the folder in
`--extra`; the postcode file likewise, under its own version (`gb-2026-10-19.c7p`: the
date of its data, not of the maps). `upload/` gets `catalog.json` and every file as
`<id>-<version><ext>`. The
catalogue names **every** country of the bucket, so the folder holds the packs of the
countries that were not rebuilt too (the same bytes give the same names: nothing is uploaded
twice). A rebuilt file needs a new version.

**7. Upload**: every pack file first, `catalog.json` last (a device that reads the new
catalogue must find its files). The owner's upload tool and its credentials are not in the
repository; any S3 client with write access to the bucket does it (`Content-Type:
application/octet-stream` for packs, `application/json` for the catalogue). The first set's
seven new files (1.58 GB) took 43 s from the development machine (37 MB/s), one
file after the other.

**8. Verify from the public address**, with no credentials:

```
B=https://c706-packs.aquarat.co.uk
curl -s "$B/catalog.json?t=$(date +%s)" -o live.json && cmp live.json $W/upload/catalog.json
# every file the catalogue names: size and SHA-256 of the download
# Range on the largest: curl -r 0-1048575, and an open-ended resume (-C -)
curl -sI $B/gb-2026-12-28.c7m | grep -i -E 'content-length|etag|cf-cache-status'
```

and with the device's own client and installer on the host (CPython, and the MicroPython
unix port with its mbedtls and the firmware's root store): list the catalogue, install the
smallest entry into a temporary folder with the transfer killed mid-way and resumed, compare
the installed files with the catalogue's hashes. Results of the first set:
[map-install.md](map-install.md), "The first packs on the host".

**9. Old objects.** A file a new catalogue no longer names is removed only after the new
catalogue is live, one object at a time. A catalogue fetched earlier may still be in use on
a device for the length of a download; versioned names keep such a download consistent.

### Memory and disk

| job | RAM | note |
|---|---|---|
| `osmium extract -s smart`, ten extracts | more than 12 GB for South Africa (killed at a 12 GB cap; all 15 runs passed under 26 GB); not measured for the United Kingdom's runs of ten (all 135 at once were killed at 30 GB) | one run at a time; osmium's id sets grow with how far the node ids of the parts are spread, not with the extract's size |
| map pack, per job | about 25 bytes per byte of the part's extract: 5.2 GB for central London (313 MB), 1.3 GB for South Africa's largest part (55 MB) | the largest parts are built first, so the first minutes hold `--jobs` of them at once |
| elevation pack | 0.1 to 0.25 GB | pure Python, one process |
| routing pack | 2.1 GB per GB of extract (United Kingdom) to 8 GB per GB (South Africa: an extract that is mostly roads) | one process; `--parts` saves 4 % |

Disk for the first set: 2.8 GB of extracts, 3.5 GB of part extracts, 1.0 GB of elevation
tiles, 2.1 GB of sea polygons, 1.7 GB of packs.

## Data licences

Every third-party data set the hosted files carry, for the open-source release. The code
that builds and reads them is this repository's (GPL-3.0-or-later); none of the data is in
the repository, the builders download it.

| data | in which files | source | licence | notice, word for word |
|---|---|---|---|---|
| OpenStreetMap | map packs `.c7m`, routing packs `.c7n` | Geofabrik's country extracts (`download.geofabrik.de`), fetched 2026-12-29 and 2026-12-30 | Open Database License 1.0: the packs are derived databases, offered under the ODbL; the builders are in this repository | "© OpenStreetMap contributors", `https://www.openstreetmap.org/copyright` |
| OpenStreetMap coastline (sea areas) | map packs | water polygons of `osmdata.openstreetmap.de`, 2026-12-29 | ODbL 1.0 | the same |
| Copernicus DEM GLO-90 | elevation packs `.c7d`; the node elevations in the routing packs | the public bucket `copernicus-dem-90m` (no account), fetched 2026-12-29 and 2026-12-30 | Copernicus DEM licence ([dem.md](dem.md), "Source and licence") | "produced using Copernicus WorldDEM-90 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved", and "The organisations in charge of the Copernicus programme by law or by delegation do not incur any liability for any use of the Copernicus WorldDEM-90" |
| OS Code-Point Open, release 2026-11 | the postcode file `gb.c7p` | the OS Downloads API (no account), fetched 2026-12-30 | Open Government Licence v3.0 ([postcodes.md](postcodes.md), "Licence"; decision 261230-195500-170) | "Contains Ordnance Survey data © Crown copyright and database right 2026." "Contains Royal Mail data © Royal Mail copyright and database right 2026." "Contains National Statistics data © Crown copyright and database right 2026." |

Where each notice is:

| | OpenStreetMap | Copernicus | Code-Point Open |
|---|---|---|---|
| the file's own metadata | `attribution`, `licence`, `licence_url` | elevation packs: `attribution`, `licence`; routing packs built from 2026-12-30 on: `elevation_attribution` (the United Kingdom's, built before, not yet) | `attribution` (the three lines), `licence` `OGL-UK-3.0`, `licence_url` |
| `catalog.json` | the catalogue's own fields | per entry, in `dem` | per entry, in the file's object |
| the host's `LICENCE.txt` | yes, with the ODbL's address | yes, with the liability sentence | yes, with the OGL's address (added 2026-12-30) |
| the device | the map page's menu, the pack list, Menu > About | the route menu, Menu > About (short form) | Menu > About, "Postcode data" |
| the web app's Device tab | "Map data" | "Elevation data" (the full statement) | "Postcode data" |

Not on the host and not redistributed: the OSTN15 grid (OS, BSD licence) was used once to
measure the builder's conversion ([postcodes.md](postcodes.md), "Positions"); ten of its
test points are in `tests/test_postcodes.py` with their acknowledgement.

The host's `LICENCE.txt` as read from the public address on 2026-12-30 already named
OpenStreetMap with the ODbL and Copernicus with its liability sentence, for the elevation
packs and for the heights in the routing packs, and `README.txt` named the catalogue: the
three points this page listed for the owner on the first upload had been dealt with. The
postcode section was added below them, the earlier text unchanged. `README.txt` still says
"Map, routing and elevation packs" and does not name the postcode file.

## South Africa: what its OpenStreetMap data looks like

The tag tables of the routing builder were written for the United Kingdom and Spain
([routing.md](routing.md), "OSM tag mapping"). South Africa's extract of 2026-12-29, as the
builder read it (`--stats`; km of way kept in the pack) and as tagged (a survey of the
extract's `highway` ways):

| preference group | km | share | United Kingdom, for comparison |
|---|---|---|---|
| bigger roads: big (traffic level 3) | 22,525 | 2.6 % | 46,935 km, 5.7 % |
| bigger roads: main (level 2) | 50,614 | 5.8 % | 63,330 km, 7.7 % |
| small roads | 579,575 | 66.3 % | 502,651 km, 61.4 % |
| cycle lanes (cycleways) | 1,563 | 0.2 % | 25,301 km, 3.1 % |
| paths and tow paths (tracks, paths, bridleways) | 219,277 | 25.1 % | 175,623 km, 21.4 % |
| on foot / steps / ferries | 187 / 16 / 0.2 | | 4,818 / 479 / 6,913 |
| all | 873,757 | | 819,136 |

| surface | km | share | United Kingdom |
|---|---|---|---|
| gravel, tagged | 356,740 | 40.8 % | 4.8 % |
| paved, **assumed** (a road with no `surface`) | 220,539 | 25.2 % | 49.9 % |
| paved, tagged | 152,549 | 17.5 % | 27.7 % |
| off-road, **assumed** (a track with no `surface` or `tracktype`) | 105,963 | 12.1 % | 12.5 % |
| off-road, tagged | 37,208 | 4.3 % | 4.4 % |

So 37.4 % of the network's length has no surface tag (63.0 % in the United Kingdom), but
what is tagged is mostly unpaved:

| class | km | paved tagged | paved assumed | gravel | off-road | no surface tag |
|---|---|---|---|---|---|---|
| trunk | 11,692 | 11,686 | 6 | 0 | 0 | 0 % |
| primary | 20,737 | 19,966 | 25 | 449 | 158 | 0 % |
| secondary | 36,931 | 26,270 | 39 | 10,233 | 262 | 0 % |
| tertiary | 127,077 | 29,028 | 533 | 93,044 | 4,298 | 0 % |
| unclassified | 85,295 | 7,005 | 34,310 | 37,544 | 6,406 | 40 % |
| residential | 319,052 | 51,176 | 153,913 | 107,784 | 6,116 | 48 % |
| service | 51,700 | 6,866 | 30,587 | 12,594 | 1,635 | 59 % |
| cycleway | 1,569 | 196 | 885 | 117 | 369 | 56 % |
| track | 218,489 | 136 | 0 | 94,790 | 123,558 (105,901 assumed) | 48 % |

| class | big | main | ordinary | set by a speed or lane tag |
|---|---|---|---|---|
| trunk | 11,799 | 6 | 1 | 50 % |
| primary | 7,954 | 12,802 | 4 | 38 % |
| secondary | 2,911 | 34,027 | 5 | 26 % |
| tertiary | 0 | 3,790 | 123,303 | 6 % |

Tags on the extract's ways: `maxspeed` on 49 % of trunk km, 33 % of primary, 23 % of
secondary, 6 % of tertiary, 3 % of residential; `lanes` on 48 / 32 / 27 / 8 %; a shoulder
tag on 5 % of motorway and trunk km; `bicycle=no` on 41 km of trunk. 5,952 km are
`highway=motorway` (1,153 km of the N1, 767 of the N2, 745 of the N3, 524 of the N4, the
urban freeways) and are not in the pack; the rest of the national roads is `trunk` (N2
2,071 km, N1 1,501 km ...) and all "big". 938 km of cycleways in the whole country.

**What the default settings do there** (trips searched on the published pack, 1.5 MiB;
"More" is bigger roads set to More):

| trip | default | bigger roads More |
|---|---|---|
| Cape Town station to Muizenberg (21 km as the crow flies) | 32.9 km, 3 % bigger roads | 25.1 km, 84 % (Main Road, M4) |
| Worcester to Robertson (44 km) | 68.8 km, climb 460 m, 24 % | 47.6 km, climb 218 m, 90 % (R60) |
| Knysna to Plettenberg Bay (31 km) | 43.0 km, climb 605 m, 54 % (28 % on the N2) | 33.6 km, climb 385 m, 90 % (N2) |
| Midrand to Centurion (17 km) | 26.1 km, 23 % | 19.6 km, 76 % |
| Stellenbosch to Franschhoek (25 km) | 35.0 km, 53 % | 32.3 km, 81 % |
| Prince Albert to Oudtshoorn (44 km, over the Swartberg Pass) | 70.8 km, "Uses 24.8 km of gravel" | the same road |

1. **The big-road rule costs more distance than in London.** Between towns the main road is
   often the only direct paved road, so "Bigger roads: Less" buys a way round that is 30 to
   45 % longer with twice the climb (Worcester to Robertson), where London's was 13 %
   (routing.md, Elephant and Castle to New Cross Gate). The rule does what the owner chose
   (rural A roads stay "big"); a rider there will want Bigger roads on More, which is one
   setting. Not changed.
2. **60 km/h is the town limit there, and the rule's line.** "40 mph (60 km/h) and up on a
   trunk or primary road is big" was drawn between the United Kingdom's 30 and 40 mph. South
   Africa's general limit in towns is 60 km/h, so a primary road through a town with
   `maxspeed=60` is "big" (cost 4.0) and the same road without the tag is "main" (1.4):
   1,337 km of primary and 323 km of trunk carry exactly 60. In the part around Cape Town
   101 km of primary road are big for that tag alone (one lane each way or no lane tag): Old
   Faure Road (M49, 10 km), Baden Powell Drive (R310, 7 km), stretches of Main Road (M4 and
   R44, 5 km each) and of Voortrekker Road. The line would sit better above 60 for
   countries whose town limit is 60; that is a cost-model change and was not made.
3. **"No surface tag means paved" is a weaker guess there.** Of the residential roads that
   do carry a surface, 69 % of the length is unpaved (United Kingdom: 1 %), of the
   unclassified roads 86 % (3 %). The 188,000 km of residential and unclassified roads without a
   tag are assumed paved; in the suburbs of Cape Town and Johannesburg that is right (the
   trips of the places file stay on paved streets), in townships and villages a share of
   them will be dirt. No example was verified on the ground, so this is a risk, not a
   finding: the default may send a road bike down an untagged dirt street and say nothing.
4. **Gravel on None works as designed.** 77 % of the tertiary roads are tagged unpaved, so
   in the countryside the default keeps to the tarred main roads and says so when it cannot
   ("Uses 24.8 km of gravel" over the Swartberg Pass, where the tarred way round is far
   longer).
5. **A place reached only from a freeway is "Route too long".** Rhodes Memorial (4.6 km
   from Cape Town station) is not found in 1.5 MiB: its road leaves Rhodes Drive (M3), there
   `highway=motorway` and so not in the pack, and the only other ways in are compacted
   tracks on the mountain, which the default avoids until it has searched the whole city.
   With 64 MiB the same search finds 17.3 km with 3.6 km of gravel; with Gravel on Less the
   1.5 MiB search finds 18.0 km. This is routing.md's "what fails is not length but
   obstacles" with a freeway for a river.
6. **Lesotho and Eswatini are blank.** Geofabrik's South Africa extract ends at the border,
   so both countries inside the box have no map and no roads (their elevation is in the
   elevation pack, which covers the box). Their extracts (`africa/lesotho`,
   `africa/swaziland`) could be merged in at the next build.
7. The elevation pack is 130 MB, more than the Canary Islands' whole entry: the box is
   2.3 million km², about half of it other countries and none of it left out. Cutting the
   elevation to the country's outline would roughly halve it.

Steps and ferries: 16 km of steps and one ferry of 160 m in the pack; with the switch off
no trip used either. Motorways: none in the pack, in any country.

## Plan for the EU countries (built: "The second set" above)

The plan as it was written before the build; the measured figures are in "The second set".
The pack format did not change (decisions 187 to 191 fit in format version 2: a header
flag and an attr bit that older packs never set). One entry per country, the id its ISO code, group "Europe" (Ireland:
"United Kingdom and Ireland"), all from Geofabrik's country extracts.

Estimates from the measurements above. Extract sizes are Geofabrik's list of 2026-12-30.
Map pack 0.29 of the extract (United Kingdom; the Canary Islands 0.27, South Africa 0.45);
routing pack 0.18 (United Kingdom; Canary Islands 0.22, London 0.14, South Africa 0.49);
elevation 0.46 bytes per sample over the land of the box (South Africa's). A country whose
extract is mostly buildings (France, the Netherlands) will come out lower, one that is
mostly roads and tracks higher: take each figure as within a third. Times: extracts 5 s
plus 9 s per GB for each run of ten parts, the map pack 37 CPU-minutes per GB of extract on
6 jobs, the routing pack 4.4 min and 2.2 GB of RAM per GB.

| id | country | Geofabrik extract | extract | parts | map | elevation | routing | all | extracts min | map build min (6 jobs) | routing min | routing RAM GB |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `at` | Austria | `europe/austria` | 819 MB | 28 | 239 MB | 14 MB | 147 MB | 400 MB | 0.6 | 5.6 | 3.9 | 1.8 |
| `be` | Belgium | `europe/belgium` | 703 MB | 12 | 205 MB | 4 MB | 126 MB | 335 MB | 0.4 | 4.8 | 3.4 | 1.5 |
| `bg` | Bulgaria | `europe/bulgaria` | 181 MB | 24 | 53 MB | 12 MB | 33 MB | 98 MB | 0.3 | 1.6 | 1.1 | 0.4 |
| `hr` | Croatia | `europe/croatia` | 203 MB | 25 | 59 MB | 12 MB | 37 MB | 108 MB | 0.3 | 1.8 | 1.2 | 0.4 |
| `cy` | Cyprus | `europe/cyprus` | 38 MB | 6 | 11 MB | 1 MB | 7 MB | 19 MB | 0.1 | 0.7 | 0.5 | 0.4 |
| `cz` | Czech Republic | `europe/czech-republic` | 957 MB | 24 | 279 MB | 10 MB | 172 MB | 461 MB | 0.7 | 6.4 | 4.5 | 2.1 |
| `dk` | Denmark | `europe/denmark` | 500 MB | 30 | 146 MB | 4 MB | 90 MB | 240 MB | 0.5 | 3.6 | 2.5 | 1.1 |
| `ee` | Estonia | `europe/estonia` | 126 MB | 24 | 37 MB | 4 MB | 23 MB | 63 MB | 0.3 | 1.3 | 0.9 | 0.4 |
| `fi` | Finland | `europe/finland` | 782 MB | 180 | 228 MB | 31 MB | 141 MB | 399 MB | 3.5 | 5.3 | 3.7 | 1.7 |
| `fr` | France | `europe/france` | 5.2 GB | 121 | 1.5 GB | 65 MB | 928 MB | 2.5 GB | 10.8 | 32.3 | 23.0 | 11.3 |
| `de` | Germany | `europe/germany` | 4.9 GB | 70 | 1.4 GB | 34 MB | 889 MB | 2.4 GB | 5.6 | 31.0 | 22.0 | 10.9 |
| `gr` | Greece | `europe/greece` | 344 MB | 63 | 100 MB | 20 MB | 62 MB | 182 MB | 0.9 | 2.6 | 1.8 | 0.8 |
| `hu` | Hungary | `europe/hungary` | 334 MB | 24 | 97 MB | 13 MB | 60 MB | 171 MB | 0.4 | 2.6 | 1.8 | 0.7 |
| `ie` | Ireland | `europe/ireland-and-northern-ireland` | 422 MB | 30 | 123 MB | 5 MB | 76 MB | 204 MB | 0.4 | 3.1 | 2.2 | 0.9 |
| `it` | Italy | `europe/italy` | 2.3 GB | 130 | 657 MB | 46 MB | 406 MB | 1.1 GB | 5.3 | 14.4 | 10.2 | 5.0 |
| `lv` | Latvia | `europe/latvia` | 143 MB | 35 | 42 MB | 7 MB | 26 MB | 74 MB | 0.4 | 1.4 | 0.9 | 0.4 |
| `lt` | Lithuania | `europe/lithuania` | 225 MB | 24 | 66 MB | 7 MB | 41 MB | 113 MB | 0.3 | 1.9 | 1.3 | 0.5 |
| `lu` | Luxembourg | `europe/luxembourg` | 48 MB | 2 | 14 MB | 0 MB | 9 MB | 23 MB | 0.1 | 0.8 | 0.5 | 0.4 |
| `mt` | Malta | `europe/malta` | 9 MB | 1 | 3 MB | 0 MB | 2 MB | 4 MB | 0.1 | 0.6 | 0.3 | 0.4 |
| `nl` | Netherlands | `europe/netherlands` | 1.4 GB | 16 | 407 MB | 3 MB | 251 MB | 662 MB | 0.6 | 9.1 | 6.4 | 3.1 |
| `pl` | Poland | `europe/poland` | 2.1 GB | 56 | 626 MB | 27 MB | 387 MB | 1.0 GB | 2.4 | 13.7 | 9.7 | 4.7 |
| `pt` | Portugal | `europe/portugal` | 432 MB | 18 | 126 MB | 9 MB | 78 MB | 213 MB | 0.3 | 3.2 | 2.2 | 1.0 |
| `ro` | Romania | `europe/romania` | 337 MB | 48 | 98 MB | 28 MB | 61 MB | 187 MB | 0.7 | 2.6 | 1.8 | 0.7 |
| `sk` | Slovakia | `europe/slovakia` | 351 MB | 18 | 102 MB | 8 MB | 63 MB | 173 MB | 0.3 | 2.7 | 1.8 | 0.8 |
| `si` | Slovenia | `europe/slovenia` | 316 MB | 6 | 92 MB | 3 MB | 57 MB | 152 MB | 0.1 | 2.4 | 1.7 | 0.7 |
| `es` | Spain | `europe/spain` | 1.5 GB | 88 | 438 MB | 51 MB | 271 MB | 760 MB | 2.7 | 9.8 | 6.9 | 3.3 |
| `se` | Sweden | `europe/sweden` | 1.1 GB | 242 | 313 MB | 41 MB | 193 MB | 547 MB | 6.0 | 7.1 | 5.0 | 2.4 |
| | **27 countries** | | 25.7 GB | | 7.5 GB | 0.5 GB | 4.6 GB | **12.6 GB** | 44 | 172 | 121 | |

With the first set (1.7 GB) the bucket would hold about **14 GB** (10 to 17).

- **Spain** is the mainland, the Balearics, Ceuta and Melilla; the Canary Islands stay the
  entry they are. **France** is metropolitan France with Corsica; the overseas departments
  are other extracts and are not in this plan. **Portugal**: check whether the extract
  holds Madeira and the Azores (Geofabrik lists the Azores as an extract of their own,
  17 MB); if so they get entries of their own like the Canaries, or the box grows by 20
  degrees of sea.
- **Ireland** comes from `ireland-and-northern-ireland` (the island), so Northern Ireland
  is in `gb` and in `ie`.
- **Finland and Sweden** have 180 and 242 parts because their boxes are tall and half sea
  or the neighbour; most parts are empty and cost seconds.

**Can this machine do it?** Yes, one country at a time, in about 7 hours of machine time:

| | figure |
|---|---|
| downloads | 25.7 GB from Geofabrik (South Africa's 427 MB came in 30 s), about 2.5 GB of elevation tiles |
| extracts, map packs, routing packs, elevation | about 0.7 + 2.9 + 2.0 + 0.4 hours |
| RAM | osmium extract: allow 26 GB, one run at a time. Map pack: 6 jobs of up to 5 GB (central London); for France, Germany, the Netherlands and Poland start with `--jobs 4` until the largest part's size is known (25 bytes per byte of part). Routing: 11 GB each for France and Germany, one at a time. Never the extract run and a build together |
| disk | 147 GB free. Per country at most its extract, 1.3 times that in parts, and its packs: 14 GB for France. Deleting a country's extract and parts once its packs are checked keeps the whole run under 30 GB; keeping everything needs about 75 GB |
| upload | 12.6 GB: the first set's 1.58 GB went up in 43 s, so about 6 minutes |

Before building (each settled, 2026-12-30):

1. The routing review's verdict on the pack format: no format change was needed.
2. **Tag defaults per country** (speed limits done, decision 187; access rules not). The builder's tables know `GB:` and `ES:` speed types.
   Each country needs its `maxspeed:type` values (`DE:urban`, `FR:rural` ...), its default
   limits, and its access rules (cycling on footways and tracks, `bicycle=use_sidepath` in
   Germany and the Netherlands, `motorroad`) checked the way South Africa was above: build
   with `--stats`, read the table, try the capital's landmarks.
3. **Neighbours overlap.** Every pack is a rectangle, and neighbouring countries' boxes
   overlap widely (Germany's holds half of the Netherlands). The map draws every pack whose
   box meets the view; outside its own country a pack stores no land tiles, but it does
   store the sea, so along a shared coast the pack drawn second paints its sea over the
   first one's coast features. `gb` and `es-canarias` never met. Try `ie` with `gb` first.
   The routing pack for a trip is the smallest whose box holds both ends: a trip in Belgium
   may pick the Netherlands' pack if both are installed and its box is smaller. Both want a
   rule ("the pack that has data here") before two neighbours are published. Done: every
   pack's areas before any pack's lines (decision 191); margins of the neighbours' roads in
   each routing pack, the next pack when one has no road at an end (nav-9), and "Ends in
   different packs" (decision 190).
4. **PSRAM per installed pack.** Every map pack is opened at start with a 512 KB cache and
   up to 1 MB of directories (maps.md, "Not done": lazy opening). Two packs leave 3.4 MB;
   five countries will not fit. Done: packs open lazily (decision 191).
5. A places file per country (`tools/packs/places/<id>.json`): three or four landmarks in
   the capital and one other city, a ferry or steps trip where there is one. Done (no
   ferry or steps trips in the EU files).

## Not done

- A job that does the whole runbook unattended every six months.
- An elevation pack cut to the country (South Africa's is the box, half of it neighbours).
- Per-country access rules; margins on the borders with countries that have no extract
  here; Madeira and the Azores (outside Portugal's box), the French overseas departments.
- The postcode file named in the bucket's `README.txt`. (The routing packs built from
  2026-12-30 on carry the Copernicus notice in their metadata, `elevation_attribution`.)
- A signature on the catalogue (map-install.md, "Transport": whoever controls the host
  controls the catalogue).
