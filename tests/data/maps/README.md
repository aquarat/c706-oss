# Map test data

| file | what | how it was made |
|---|---|---|
| `tiny.osm` | hand-made OSM XML (a road, a cycleway, a lake, a wood with a clearing; made-up names, a village, a peak, a cafe, drinking water and toilets for the labels) | by hand |
| `tiny.c7m` | builder conformance vector: the exact bytes `tools/mappack/build.py` writes for `tiny.osm` | see below |
| `oakham.c7m`, `oakham.json` | 152 KB region pack of Oakham, Rutland, with labels, and its catalogue entry | see below |
| `brighton.c7m`, `brighton.json` | 130 KB region pack of Brighton seafront with labels and sea areas (decision 261229-181500-97): the coast, the pier and 5 km of sea, where most zoom-15 tiles are left out under all-sea parents | see below |

`oakham.c7m` is derived from OpenStreetMap data: © OpenStreetMap contributors, available under
the Open Database Licence (ODbL 1.0, https://www.openstreetmap.org/copyright). Source: the
Geofabrik extract `europe/united-kingdom/england/rutland-latest.osm.pbf` of 2026-12-26.
`brighton.c7m` likewise (ODbL 1.0, © OpenStreetMap contributors), from the Geofabrik England
extract of 2026-12-27 (cut to `-0.20,50.70,-0.08,50.87` with `osmium extract -s smart`) and the
sea polygons `water-polygons-split-4326` of 2026-12-27 from https://osmdata.openstreetmap.de/
(also OpenStreetMap data, ODbL).

Regenerate (from the repository root; `oakham.c7m` needs the Rutland extract downloaded first):

```
cd tests/data/maps
../../../.venv/bin/python ../../../tools/mappack/build.py tiny.osm -o tiny.c7m \
    --id tiny --name Tiny --version 2026-12-27 --built 1798416000
../../../.venv/bin/python ../../../tools/mappack/build.py rutland-latest.osm.pbf -o oakham.c7m \
    --id test-oakham --name "Oakham (test)" --version 2026-12-27 \
    --bbox=-0.76,52.645,-0.68,52.69 --built 1798416000 --entry oakham.json --url oakham.c7m
../../../.venv/bin/python ../../../tools/mappack/build.py brighton.osm.pbf -o brighton.c7m \
    --id test-brighton --name "Brighton (test)" --version 2026-12-27 \
    --bbox=-0.150,50.76,-0.125,50.826 --built 1798416000 \
    --sea water-polygons-split-4326/water_polygons.shp --entry brighton.json --url brighton.c7m
```

After regenerating `oakham.c7m`, regenerate the golden images too
(`.venv/bin/python tests/test_maps_render.py --update`, and the map pages' UI goldens with
`C706_UPDATE_GOLDEN=1`) and look at them. Labels are on by default (`--no-labels` leaves them
out); the label-free goldens must not change when only labels change.
