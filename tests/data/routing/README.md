# Routing test data

| file | what | how it was made |
|---|---|---|
| `oakham.c7n` | 84 KB routing pack (format version 2) of Oakham, Rutland (the area of `tests/data/maps/oakham.c7m`): 1,785 nodes, 2,028 edges, 119 zoom-16 tiles, node elevations | see below |

`oakham.c7n` is derived from OpenStreetMap data: © OpenStreetMap contributors, available under
the Open Database Licence (ODbL 1.0, https://www.openstreetmap.org/copyright). Source: the
Geofabrik extract `europe/united-kingdom/england/rutland-latest.osm.pbf` of 2026-12-29. Its
node elevations are produced using Copernicus WorldDEM-90 © DLR e.V. 2010-2014 and © Airbus
Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all
rights reserved (GLO-90 tile N52 W001; docs/design/dem.md).

Regenerate (from the repository root, with the Rutland extract and the GLO-90 tile downloaded):

```
.venv/bin/python tools/dem/fetch.py --bbox=-0.80,52.60,-0.60,52.72 -o tiles90 --product 90
.venv/bin/python tools/dem/build.py tiles90 -o oakham.c7d --id oakham --name Oakham \
    --bbox=-0.80,52.62,-0.64,52.71 --res 3
.venv/bin/python tools/routepack/build.py rutland-latest.osm.pbf \
    -o tests/data/routing/oakham.c7n --id test-oakham --name "Oakham (test)" \
    --version 2026-12-30 --built 1798588800 --bbox=-0.76,52.645,-0.68,52.69 --dem oakham.c7d
```

A new extract changes the pack, and with it the reference values in
`tests/mpy/test_routing_flow.py` (`COST`, `LENGTH_DM`, the names and counts) and a few
expectations in `tests/test_routing_build.py` (`test_oakham_fixture_is_well_formed`).
