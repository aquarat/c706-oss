# SPDX-License-Identifier: GPL-3.0-or-later
"""Maps: region packs (docs/design/maps.md).

- fmt: pack format constants and header parsing
- pack: Pack reader with an LRU tile cache; read_meta()
- proj: Web Mercator in integer Z21 world units
- style: day/night style tables for the c7map renderer
- overlay: Path (route / ridden track) with per-zoom thinning
- view: MapView.render(surface, x, y, w, h, lat, lon, zoom, ...)
- catalog: catalogue parsing, region choice, resumable download state
- install: the installer (docs/design/map-install.md): entries against what
  is on the device, storage sums, the download job

Packs live in <storage_root>/c706/maps/<region id>.c7m.
"""


def maps_dir(storage_root):
    return storage_root.rstrip("/") + "/c706/maps"


def open_dir(path, cache_bytes=512 * 1024):
    """Open every readable pack in a directory (newest format errors skipped)."""
    from c706 import compat
    from c706.maps.pack import Pack
    packs = []
    for name in compat.listdir(path):
        if not name.endswith(".c7m"):
            continue
        try:
            packs.append(Pack(compat.join(path, name), cache_bytes))
        except (OSError, ValueError):
            pass
    return packs
