# SPDX-License-Identifier: GPL-3.0-or-later
"""pages.json / settings.json handling and the layouts (c706.config, c706.ui.layouts)."""

import json
import os

import test_ui_helpers  # noqa: F401  (paths)
from c706 import config
from c706.telemetry.sources import SOURCES
from c706.telemetry.units import UNITS
from c706.ui import layouts


def test_defaults_valid_and_layout_sized():
    d = config.validate(config.default_pages(), SOURCES, UNITS)
    assert d["version"] == 1
    types = [p["type"] for p in d["pages"]]
    assert types == ["data", "data", "map", "data", "data", "data"]
    # the climb page after the map (decision 261228-181031-01)
    assert d["pages"][3] == {"type": "data", "layout": "2",
                             "fields": [{"src": "climb"}, {"src": "route_profile"}]}
    for p in d["pages"]:
        if p["type"] == "data":
            assert len(p["fields"]) == layouts.count(p["layout"])
            for f in p["fields"]:
                assert f["src"] in SOURCES
    p1 = d["pages"][0]["fields"]
    assert p1[0] == {"src": "power_3s", "style": "graph", "window": 120}
    assert p1[1] == {"src": "hr", "style": "solid"}


def test_validation_repairs_bad_input():
    doc = {"version": 1, "pages": [
        {"type": "data", "layout": "nope", "fields": [
            {"src": "speed", "unit": "furlongs"},
            {"src": "unknown_source"},
            {"src": "distance", "style": "graph"},          # no history channel
            {"src": "speed", "style": "solid"},             # no zone model
            {"src": "hr", "style": "graph", "window": 5},    # window clamped
            {"src": "power", "style": "graph", "window": "x"},
            "junk",
        ]},
        {"type": "teleport"},
        {"type": "map", "zoom": 99, "orient": "sideways", "fields": [{"src": "speed"}] * 6},
        {"type": "music", "extra": 1},
    ]}
    d = config.validate(doc, SOURCES, UNITS)
    data, mp, music = d["pages"]
    assert data["layout"] == "6"
    f = data["fields"]
    assert f[0] == {"src": "speed"}
    assert f[1] == {"src": "distance"}
    assert f[2] == {"src": "speed"}
    assert f[3] == {"src": "hr", "style": "graph", "window": 30}
    assert f[4] == {"src": "power", "style": "graph", "window": 120}
    assert len(f) == 6
    assert mp["zoom"] == config.ZOOM_MAX and mp["orient"] == "heading"
    assert len(mp["fields"]) == layouts.MAP_FIELDS_MAX
    assert music == {"type": "music"}


def test_unit_kept_when_allowed():
    doc = {"version": 1, "pages": [{"type": "data", "layout": "1",
                                    "fields": [{"src": "speed", "unit": "mph"}]}]}
    assert config.validate(doc, SOURCES, UNITS)["pages"][0]["fields"][0]["unit"] == "mph"


def test_garbage_gives_defaults(tmp_path):
    for doc in (None, [], {"version": 7}, {"version": 1, "pages": []},
                {"version": 1, "pages": [{"type": "x"}]}):
        d = config.validate(doc, SOURCES, UNITS)
        assert len(d["pages"]) == 6
    root = str(tmp_path)
    os.makedirs(config.config_dir(root))
    with open(config.pages_path(root), "w") as fh:
        fh.write("{not json")
    assert len(config.load_pages(root, SOURCES)["pages"]) == 6


def test_save_load_roundtrip_atomic(tmp_path):
    root = str(tmp_path)
    doc = config.validate(config.default_pages(), SOURCES, UNITS)
    doc["pages"].append({"type": "music"})
    config.save_pages(root, doc)
    assert not os.path.exists(config.pages_path(root) + ".tmp")
    again = config.load_pages(root, SOURCES)
    assert again == doc
    # saving over an existing file works too
    doc["pages"].pop()
    config.save_pages(root, doc)
    assert config.load_pages(root, SOURCES) == doc


def test_settings_store_only_changes(tmp_path):
    root = str(tmp_path)
    s = config.Settings.load(root)
    assert s.get("theme") == "day"
    s.set("theme", "night")
    s.set("backlight", 60)          # the default: not stored
    s.save()
    with open(config.settings_path(root)) as fh:
        assert json.load(fh) == {"theme": "night"}
    s2 = config.Settings.load(root)
    assert s2.get("theme") == "night"
    bad = config.Settings(root, {"theme": "purple", "backlight": 400, "x": 1, "backlight_x": 2})
    assert bad.get("theme") == "day"
    assert bad.get("backlight") == 100


def test_layout_cells_tile_the_screen():
    for name in layouts.ORDER:
        cells = layouts.cells(name)
        assert len(cells) == layouts.count(name)
        area = sum(c[2] * c[3] for c in cells)
        divs = layouts.dividers(name)
        area += sum(d[2] * d[3] for d in divs)
        # cells plus dividers cover the content area; divider crossings overlap
        assert area >= layouts.SCREEN_W * layouts.CONTENT_H
        for (x, y, w, h) in cells:
            assert x >= 0 and y >= layouts.CONTENT_Y
            assert x + w <= layouts.SCREEN_W and y + h <= layouts.SCREEN_H
            assert w > 100 and h > 80
        # no two cells overlap
        for i in range(len(cells)):
            for j in range(i + 1, len(cells)):
                a = cells[i]
                b = cells[j]
                assert a[0] + a[2] <= b[0] or b[0] + b[2] <= a[0] or \
                    a[1] + a[3] <= b[1] or b[1] + b[3] <= a[1]


def test_map_split():
    m, s = layouts.map_split(0)
    assert s is None and m[3] == layouts.CONTENT_H
    for n in (1, 2, 3, 4):
        m, s = layouts.map_split(n)
        assert m[1] + m[3] < s[1]
        assert s[1] + s[3] == layouts.SCREEN_H
        assert len(layouts.map_cells(n)) == n


def test_scale_kept_only_for_its_field():
    doc = {"version": 1, "pages": [{"type": "data", "layout": "4", "fields": [
        {"src": "climb", "scale": 2000},
        {"src": "route_profile", "scale": 20000},
        {"src": "climb", "scale": 20000},           # a profile scale on a climb
        {"src": "speed", "scale": 2000},            # no chart
    ]}]}
    f = config.validate(doc, SOURCES, UNITS)["pages"][0]["fields"]
    assert f[0] == {"src": "climb", "scale": 2000}
    assert f[1] == {"src": "route_profile", "scale": 20000}
    assert f[2] == {"src": "climb"}
    assert f[3] == {"src": "speed"}
    doc["pages"][0]["fields"][0]["scale"] = True     # a bool is not a scale
    assert config.validate(doc, SOURCES, UNITS)["pages"][0]["fields"][0] == {"src": "climb"}
