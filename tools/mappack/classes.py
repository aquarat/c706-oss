# SPDX-License-Identifier: GPL-3.0-or-later
"""Style classification for the region pack builder.

CLASSES is the draw order: class id = index, lowest drawn first. Each class
names the stored zoom levels it appears in. The device styles a class by its
name (src/c706/maps/style.py), so names are the contract, not the ids.

Tag matching: `match` is a list of (key, values) alternatives; values is a
set of tag values or None for "any value except no". A class matches when
any alternative matches and no `exclude` (key, values) pair does. For lines
the first matching class in LINE_PRIORITY wins (a footway tagged
bicycle=designated becomes a cycleway before it becomes a path).
"""

AREA = 1
LINE = 0

# Stored zoom levels. zmin..zmax is the display zoom range a level serves;
# tol = Douglas-Peucker tolerance in tile units (4096 per tile, so 16 units =
# 1 px at the level's own zoom); min_area in px^2 at the level's own zoom;
# min_len in px.
LEVELS = [
    {"zoom": 8, "zmin": 0, "zmax": 10, "tol": 3.0, "min_area": 12.0, "min_len": 1.0},
    {"zoom": 11, "zmin": 11, "zmax": 12, "tol": 5.0, "min_area": 6.0, "min_len": 1.0},
    {"zoom": 13, "zmin": 13, "zmax": 14, "tol": 5.0, "min_area": 4.0, "min_len": 0.5},
    {"zoom": 15, "zmin": 15, "zmax": 18, "tol": 3.0, "min_area": 2.0, "min_len": 0.25},
]

ALL = (8, 11, 13, 15)
MID = (11, 13, 15)
HIGH = (13, 15)
TOP = (15,)

_YES = None   # any value except "no"

CLASSES = [
    # areas, lowest first
    {"name": "land_residential", "kind": AREA, "levels": MID,
     "match": [("landuse", {"residential"})]},
    {"name": "land_industrial", "kind": AREA, "levels": MID,
     "match": [("landuse", {"industrial", "commercial", "retail", "railway", "garages"})]},
    {"name": "land_farm", "kind": AREA, "levels": HIGH, "optional": True,
     "match": [("landuse", {"farmland", "farmyard", "orchard", "vineyard", "plant_nursery"})]},
    {"name": "green", "kind": AREA, "levels": MID,
     "match": [("leisure", {"park", "garden", "playground", "pitch", "golf_course", "common",
                            "recreation_ground"}),
               ("landuse", {"grass", "meadow", "village_green", "cemetery", "allotments",
                            "recreation_ground"}),
               ("natural", {"grassland", "heath", "scrub", "wetland"}),
               ("amenity", {"grave_yard"})]},
    {"name": "wood", "kind": AREA, "levels": ALL,
     "match": [("natural", {"wood"}), ("landuse", {"forest"})]},
    {"name": "water", "kind": AREA, "levels": ALL,
     "match": [("natural", {"water", "bay"}), ("waterway", {"riverbank", "dock"}),
               ("landuse", {"reservoir", "basin"})]},
    {"name": "building", "kind": AREA, "levels": TOP, "optional": True,
     "match": [("building", _YES)]},
    # lines
    {"name": "coastline", "kind": LINE, "levels": ALL,
     "match": [("natural", {"coastline"})]},
    {"name": "stream", "kind": LINE, "levels": HIGH,
     "match": [("waterway", {"stream", "drain", "ditch"})]},
    {"name": "river", "kind": LINE, "levels": ALL,
     "match": [("waterway", {"river", "canal"})]},
    {"name": "track", "kind": LINE, "levels": HIGH,
     "match": [("highway", {"track"})]},
    {"name": "path", "kind": LINE, "levels": HIGH,
     "match": [("highway", {"path", "footway", "bridleway", "steps"})]},
    {"name": "railway", "kind": LINE, "levels": ALL,
     "match": [("railway", {"rail", "light_rail", "narrow_gauge", "tram", "subway",
                            "monorail", "funicular"})]},
    {"name": "cycleway", "kind": LINE, "levels": MID,
     "match": [("highway", {"cycleway"})]},
    # service .. motorway form one casing run on the device: keep them adjacent
    {"name": "service", "kind": LINE, "levels": TOP,
     "match": [("highway", {"service"})]},
    {"name": "minor", "kind": LINE, "levels": MID,
     "match": [("highway", {"residential", "unclassified", "living_street", "road",
                            "pedestrian"})]},
    {"name": "tertiary", "kind": LINE, "levels": MID,
     "match": [("highway", {"tertiary", "tertiary_link"})]},
    {"name": "secondary", "kind": LINE, "levels": MID,
     "match": [("highway", {"secondary", "secondary_link"})]},
    {"name": "primary", "kind": LINE, "levels": ALL,
     "match": [("highway", {"primary", "primary_link"})]},
    {"name": "trunk", "kind": LINE, "levels": ALL,
     "match": [("highway", {"trunk", "trunk_link"})]},
    {"name": "motorway", "kind": LINE, "levels": ALL,
     "match": [("highway", {"motorway", "motorway_link"})]},
]

CLASS_ID = dict((c["name"], i) for i, c in enumerate(CLASSES))

# Sea areas (sea.py, decision 261229-181500-97): not an OSM tag class. With
# --sea the builder puts them first (class id 0, drawn under everything) and
# shifts the ids above by one; the pack metadata names the class "water", so
# firmware that predates sea areas styles it like inland water. SEA_ID is the
# builder's internal id (sorts before every other class).
SEA_ID = -1
SEA = {"name": "sea", "meta_name": "water", "kind": AREA, "levels": ALL}

# Line classes checked in this order (the first match wins).
LINE_PRIORITY = ["motorway", "trunk", "primary", "secondary", "tertiary", "minor",
                 "cycleway", "service", "track", "path", "railway", "river", "stream",
                 "coastline"]
AREA_PRIORITY = ["water", "wood", "green", "land_farm", "land_industrial",
                 "land_residential", "building"]

# Extra rules applied to every way before matching.
EXCLUDE_ALWAYS = [("area", {"yes"}), ("highway", {"proposed", "construction", "abandoned",
                                                  "platform", "raceway"})]

# Per-level filters: (class name, zoom) -> predicate on tags. Features of the
# class at that zoom are kept only when it returns True.
def _main_rail(tags):
    return tags.get("railway") == "rail" and "service" not in tags


def _not_link(tags):
    return not tags.get("highway", "").endswith("_link")


def _river_only(tags):
    return tags.get("waterway") == "river"


LEVEL_FILTERS = {
    ("railway", 8): _main_rail,
    ("railway", 11): lambda t: "service" not in t,
    ("primary", 8): _not_link,
    ("trunk", 8): _not_link,
    ("river", 8): _river_only,
}

# Per-level multipliers of the minimum area (big features only at low zooms).
AREA_SCALE = {("wood", 8): 8.0, ("water", 8): 2.0}


def _matches(tags, rules):
    for key, values in rules:
        v = tags.get(key)
        if v is None:
            continue
        if values is None:
            if v != "no":
                return True
        elif v in values:
            return True
    return False


def classify(tags, kind, enabled):
    """tags: dict; kind LINE or AREA; enabled: set of class names. -> class id or None."""
    if kind == LINE:
        if tags.get("area") == "yes":
            return None
        if _matches(tags, EXCLUDE_ALWAYS[1:]):
            return None
        order = LINE_PRIORITY
        hw = tags.get("highway")
        if hw in ("path", "footway", "bridleway") and tags.get("bicycle") == "designated":
            if "cycleway" in enabled:
                return CLASS_ID["cycleway"]
    else:
        order = AREA_PRIORITY
    for name in order:
        if name not in enabled:
            continue
        c = CLASSES[CLASS_ID[name]]
        if c["kind"] != kind:
            continue
        if _matches(tags, c["match"]) and not _matches(tags, c.get("exclude", [])):
            return CLASS_ID[name]
    return None


def default_enabled(extra=()):
    s = set(c["name"] for c in CLASSES if not c.get("optional"))
    for e in extra:
        s.add(e)
    return s
