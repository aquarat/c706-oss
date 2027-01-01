# SPDX-License-Identifier: GPL-3.0-or-later
"""Page screens: data, map, music, GNSS (configured in pages.json), plus the
ride summary and status screens shown from the menu."""


def build(app, cfg, index):
    """Screen for one validated page config."""
    t = cfg.get("type")
    if t == "map":
        from c706.ui.pages.map import MapPage
        return MapPage(app, cfg, index)
    if t == "music":
        from c706.ui.pages.music import MusicPage
        return MusicPage(app, cfg, index)
    if t == "gnss":
        from c706.ui.pages.gnss import GnssPage
        return GnssPage(app, cfg, index)
    from c706.ui.pages.data import DataPage
    return DataPage(app, cfg, index)
