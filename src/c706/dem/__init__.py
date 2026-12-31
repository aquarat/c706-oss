# SPDX-License-Identifier: GPL-3.0-or-later
"""Elevation (DEM) packs: one .c7d file per map region, next to its .c7m.

  fmt      the .c7d format: header, cell table, tile table (docs/design/dem.md)
  pack     DemPack (one file), DemSet (all packs in a folder): elevation(lat, lon)
           with bilinear interpolation and a small tile cache
  catalog  the "dem" object of a map catalogue region (download with
           maps.catalog.RegionDownload)
  baro     barometric altitude calibration at the ride start

Elevation data: Copernicus DEM GLO-30 / GLO-90 (attribution in
fmt.ATTRIBUTION; the pack's metadata carries its own).
"""

DEM_DIR = "c706/maps"     # <root>/c706/maps/<id>.c7d, beside the map packs


def dem_dir(root):
    from c706 import compat
    return compat.join(root, DEM_DIR)


def open_dir(root, cache_tiles=8):
    """DemSet over every .c7d in <root>/c706/maps (empty when none or no root)."""
    from c706.dem.pack import DemSet
    if root is None:
        return DemSet([])
    return DemSet.open_dir(dem_dir(root), cache_tiles)
