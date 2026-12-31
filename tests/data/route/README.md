# Route and DEM test fixtures

- `tiny.c7r`: a four-point route written by `src/c706/route/c7r.py` from the RouteData in
  `tests/test_route_c7r.py` (`tiny()`). It pins the `.c7r` bytes for other encoders (the
  phone app); `tests/mpy/test_route_flow.py` checks MicroPython writes the same bytes.
- `tiny.c7d`: a 0.05 x 0.05 degree DEM pack at 3" built by `tools/dem/build.py` from the
  synthetic terrain `test_route_helpers.terrain` (no real elevation data, no attribution
  needed). Rebuilt and compared by `tests/test_dem_pack.py::test_committed_fixture`.
- `upload.gpx`: a generated 4 km track ("Upload test loop", 267 points 15 m apart near the
  helpers' origin, one 7 % climb) written by `test_route_helpers.write_gpx`; the file the route
  upload tests push (`tests/test_sync_routes.py`, the iOS live simulator test). No owner data.

`C706_UPDATE_GOLDEN=1` rewrites both after an intended format change.
