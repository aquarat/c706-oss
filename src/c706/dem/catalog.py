# SPDX-License-Identifier: GPL-3.0-or-later
"""The DEM pack of a map catalogue region.

A region entry may carry a "dem" object (docs/design/maps.md "Catalogue",
docs/design/dem.md):

    {"id": "gb-rutland", ..., "dem": {"format": 1, "version": "2026-12-28",
     "res_arcsec": 3, "size": 43137, "sha256": "<64 hex>",
     "url": "gb-rutland-2026-12-28.c7d"}}

DemEntry has the members maps.catalog.RegionDownload uses (id, url, size,
sha256, version, filename()), so the same resumable, checked download puts
<id>.c7d next to <id>.c7m:

    region = cat.get("gb-rutland")
    if region.dem is not None:
        dl = catalog.RegionDownload(region.dem, maps_dir)   # same protocol
"""

from c706 import compat

DEM_FORMAT = 1
EXT = ".c7d"


class DemEntry:
    def __init__(self, d, region, base_url=None):
        from c706.maps.catalog import CatalogError, _join_url, _size
        try:
            self.format = int(d.get("format", DEM_FORMAT))
            self.version = str(d["version"])
            self.size = _size(d["size"])
            self.sha256 = str(d["sha256"]).lower()
            self.url = _join_url(base_url, str(d["url"]))
            self.res = int(d.get("res_arcsec", 3))
        except (KeyError, TypeError, ValueError, AttributeError, ArithmeticError):
            raise CatalogError("bad dem entry for " + region.id)
        if len(self.sha256) != 64:
            raise CatalogError("bad dem sha256 for " + region.id)
        self.id = region.id
        self.name = region.name
        self.bounds = region.bounds

    def filename(self):
        return self.id + EXT


def installed(maps_dir):
    """{region id: (path, version)} of the DEM packs in maps_dir."""
    from c706.dem.pack import DemPack
    res = {}
    for name in compat.listdir(maps_dir):
        if not name.endswith(EXT):
            continue
        path = compat.join(maps_dir, name)
        try:
            p = DemPack(path, 1)
        except (OSError, ValueError):
            continue
        res[p.meta.get("id", name[:-len(EXT)])] = (path, p.meta.get("version", ""))
        p.close()
    return res


def updates(cat, have, map_have=None):
    """DemEntries to download: missing or another version than installed
    (have: installed()); with map_have (maps.catalog.installed()) only for
    regions whose map pack is installed."""
    out = []
    for r in cat.regions:
        e = getattr(r, "dem", None)
        if e is None or (map_have is not None and r.id not in map_have):
            continue
        cur = have.get(r.id)
        if cur is None or cur[1] != e.version:
            out.append(e)
    return out
