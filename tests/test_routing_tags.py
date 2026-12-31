# SPDX-License-Identifier: GPL-3.0-or-later
"""OSM tag mapping of the routing pack builder (docs/design/routing.md,
"OSM tag mapping"): what is forbidden, the road classes, big roads by speed
limit and lanes, one-way rules for bicycles, surfaces and their defaults,
tow paths, barriers."""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools", "routepack"))
sys.path.insert(0, os.path.join(ROOT, "src"))

import tags as T  # noqa: E402
from c706.routing import fmt as F  # noqa: E402


def cls(t, **kw):
    w = T.classify(t, **kw)
    return None if w is None else w.attr & F.CLS_MASK


def traffic(t):
    return (T.classify(t).attr >> F.TRAFFIC_SHIFT) & 3


def surf(t):
    a = T.classify(t).attr
    return (a >> F.SURF_SHIFT) & 3, bool(a & T.ASSUMED)


def test_forbidden_ways_are_not_stored():
    for t in ({"highway": "motorway"}, {"highway": "motorway_link"},
              {"highway": "construction"}, {"highway": "proposed"},
              {"highway": "primary", "bicycle": "no"},
              {"highway": "trunk", "motorroad": "yes"},
              {"highway": "secondary", "bicycle": "use_sidepath"},
              {"highway": "residential", "access": "private"},
              {"highway": "service", "access": "no"},
              {"highway": "service", "area": "yes"},
              {"highway": "footway", "footway": "sidewalk"},
              {"highway": "path", "sac_scale": "mountain_hiking"},
              {"railway": "rail"}, {}):
        assert T.classify(t) is None, t


def test_steps_are_kept_as_carried_stretches():
    """Owner, 2026-12-30: steps are in the pack; the search uses them only
    when the rider allows it."""
    w = T.classify({"highway": "steps"})
    assert w.attr & F.CLS_MASK == F.CLS_STEPS and w.attr & F.A_FWD and w.attr & F.A_BACK
    # a one-way flight of steps is still walked both ways
    w = T.classify({"highway": "steps", "oneway": "yes"})
    assert w.attr & F.A_FWD and w.attr & F.A_BACK
    assert T.classify({"highway": "steps", "access": "private"}) is None
    assert T.classify({"highway": "steps", "bicycle": "no"}) is None
    assert T.classify({"highway": "steps", "foot": "no"}) is None
    assert T.classify({"highway": "steps"}, steps=False) is None


def test_ferries_that_take_bicycles():
    def ferry(t):
        t = dict(t)
        t["route"] = "ferry"
        w = T.classify_ferry(t)
        return None if w is None else w.attr & F.CLS_MASK

    # the Woolwich ferry's tags: vehicles and bicycles
    assert ferry({"bicycle": "yes", "foot": "yes", "motor_vehicle": "yes",
                  "name": "Woolwich Free Ferry"}) == F.CLS_FERRY
    assert ferry({"motor_vehicle": "yes"}) == F.CLS_FERRY          # a car ferry
    assert ferry({"bicycle": "dismount", "foot": "yes"}) == F.CLS_FERRY
    # a passenger boat that does not mention bicycles; one that refuses them
    assert ferry({"foot": "yes", "motor_vehicle": "no"}) is None
    assert ferry({"bicycle": "no", "motor_vehicle": "yes"}) is None
    assert ferry({"bicycle": "yes", "access": "private"}) is None
    assert T.classify_ferry({"highway": "residential"}) is None
    w = T.classify_ferry({"route": "ferry", "bicycle": "yes", "name": "Hampton Ferry"})
    assert w.name == "Hampton Ferry" and w.attr & F.A_FWD and w.attr & F.A_BACK
    # classify() itself never stores a ferry: it has no highway tag
    assert T.classify({"route": "ferry", "bicycle": "yes"}) is None


def test_ways_to_a_ferry_are_walked():
    """A footway or pier that says nothing about bicycles is not stored
    (owner: plain footways stay out), except where it touches a ferry."""
    assert T.classify({"highway": "footway"}) is None
    assert T.classify_connector({"highway": "footway"}).attr & F.CLS_MASK == F.CLS_PUSH
    assert T.classify_connector({"man_made": "pier"}).attr & F.CLS_MASK == F.CLS_PUSH
    assert T.classify_connector({"highway": "footway", "access": "customers"}) is not None
    assert T.classify_connector({"highway": "footway", "bicycle": "no"}) is None
    assert T.classify_connector({"highway": "footway", "access": "private"}) is None
    assert T.classify_connector({"man_made": "pier", "area": "yes"}) is None
    assert T.classify_connector({"highway": "residential"}) is None
    # indoor ways stay out unless they say what a bicycle does there (the
    # shafts of the Greenwich foot tunnel)
    assert T.classify({"highway": "footway", "indoor": "yes"}) is None
    assert T.classify({"highway": "footway", "indoor": "yes", "bicycle": "yes"}) is not None
    assert cls({"highway": "footway", "indoor": "yes", "bicycle": "dismount"}) == F.CLS_PUSH
    # a pedestrian square: its outline is walked, so ways ending on it join
    assert cls({"highway": "pedestrian", "area": "yes"}) == F.CLS_PUSH
    assert cls({"highway": "pedestrian", "area": "yes", "bicycle": "yes"}) == F.CLS_PEDESTRIAN
    # a crossing or pavement that says the bicycle is walked there is kept
    assert cls({"highway": "footway", "footway": "crossing", "bicycle": "dismount"}) == F.CLS_PUSH
    assert T.classify({"highway": "footway", "footway": "crossing"}) is None
    # the cycle ramp onto the Woolwich ferry: foot=no, bicycle=dismount
    assert cls({"highway": "cycleway", "bicycle": "dismount", "foot": "no"}) == F.CLS_PUSH


def test_access_overrides():
    assert cls({"highway": "residential", "access": "private", "bicycle": "yes"}) == \
        F.CLS_RESIDENTIAL
    assert cls({"highway": "service", "access": "no", "bicycle": "permissive"}) == F.CLS_SERVICE
    assert cls({"highway": "residential", "motor_vehicle": "no"}) == F.CLS_RESIDENTIAL
    assert cls({"highway": "residential", "access": "destination"}) == F.CLS_RESIDENTIAL
    # closed to vehicles, open on foot: walked
    assert cls({"highway": "residential", "vehicle": "no"}) == F.CLS_PUSH
    assert cls({"highway": "unclassified", "bicycle": "dismount"}) == F.CLS_PUSH


def test_road_classes_and_links():
    want = {"trunk": F.CLS_TRUNK, "trunk_link": F.CLS_TRUNK, "primary": F.CLS_PRIMARY,
            "primary_link": F.CLS_PRIMARY, "secondary": F.CLS_SECONDARY,
            "tertiary": F.CLS_TERTIARY, "unclassified": F.CLS_UNCLASSIFIED,
            "road": F.CLS_UNCLASSIFIED, "residential": F.CLS_RESIDENTIAL,
            "living_street": F.CLS_LIVING, "service": F.CLS_SERVICE, "track": F.CLS_TRACK,
            "cycleway": F.CLS_CYCLEWAY, "bridleway": F.CLS_BRIDLEWAY}
    for hw, c in want.items():
        assert cls({"highway": hw}) == c, hw


def test_paths_and_footways_need_a_cycling_tag():
    # nothing said about bicycles: left out by default, walked with WALK_ALL
    for hw in ("footway", "path"):
        assert cls({"highway": hw}) is None
        assert cls({"highway": hw}, walk_ways=T.WALK_ALL) == F.CLS_PUSH
        assert cls({"highway": hw, "bicycle": "yes"}) == F.CLS_PATH
        assert cls({"highway": hw, "bicycle": "permissive"}) == F.CLS_PATH
        assert cls({"highway": hw, "bicycle": "designated"}) == F.CLS_CYCLEWAY
        assert cls({"highway": hw, "bicycle": "dismount"}) == F.CLS_PUSH
        assert cls({"highway": hw, "bicycle": "dismount"}, walk_ways=T.WALK_NONE) is None
    assert cls({"highway": "pedestrian"}) == F.CLS_PUSH
    assert cls({"highway": "pedestrian", "bicycle": "yes"}) == F.CLS_PEDESTRIAN
    assert cls({"highway": "footway", "access": "private"}, walk_ways=T.WALK_ALL) is None


def test_uk_rights_of_way():
    # cycling is legal on bridleways and byways whatever the highway type
    assert cls({"highway": "footway", "designation": "public_bridleway"}) == F.CLS_PATH
    assert cls({"highway": "track", "designation": "restricted_byway",
                "access": "private"}) == F.CLS_TRACK
    assert cls({"highway": "path", "designation": "public_footpath"}) is None
    assert cls({"highway": "bridleway"}) == F.CLS_BRIDLEWAY
    assert cls({"highway": "bridleway", "bicycle": "no"}) is None


def test_big_roads_by_speed_and_lanes():
    # tagged: the speed limit and the lanes decide
    assert traffic({"highway": "primary", "maxspeed": "20 mph"}) == 1
    assert traffic({"highway": "primary", "maxspeed": "30 mph"}) == 2
    assert traffic({"highway": "primary", "maxspeed": "40 mph"}) == 3
    assert traffic({"highway": "secondary", "maxspeed": "50 mph"}) == 2     # a country B road
    assert traffic({"highway": "secondary", "maxspeed": "50 mph", "lanes": "4"}) == 3
    assert traffic({"highway": "primary", "maxspeed:type": "GB:nsl_single"}) == 3
    assert traffic({"highway": "primary", "maxspeed": "30 mph", "lanes": "4"}) == 3
    assert traffic({"highway": "primary", "maxspeed": "30 mph", "lanes": "2",
                    "oneway": "yes"}) == 3
    assert traffic({"highway": "primary", "maxspeed": "20 mph", "lanes": "4"}) == 2
    assert traffic({"highway": "primary", "maxspeed": "20 mph", "lanes": "6"}) == 3
    assert traffic({"highway": "trunk", "maxspeed": "20 mph"}) == 1
    assert traffic({"highway": "trunk", "maxspeed": "30 mph"}) == 2
    # untagged: the class
    assert traffic({"highway": "trunk"}) == 3
    assert traffic({"highway": "primary"}) == 2
    assert traffic({"highway": "secondary"}) == 2
    assert traffic({"highway": "tertiary"}) == 1
    assert traffic({"highway": "tertiary", "maxspeed": "60 mph"}) == 2
    assert traffic({"highway": "unclassified", "maxspeed": "60 mph"}) == 1   # country lane
    assert traffic({"highway": "residential"}) == 0
    assert T.classify({"highway": "primary", "maxspeed": "40 mph"}).traffic_tagged
    assert not T.classify({"highway": "primary"}).traffic_tagged


def test_speed_limits_uk_and_spain():
    assert round(T.speed_kmh({"maxspeed": "30 mph"})) == 48
    assert T.speed_kmh({"maxspeed": "50"}) == 50          # km/h (Canary Islands)
    assert T.speed_kmh({"maxspeed:type": "GB:nsl_single"}) == 97
    assert T.speed_kmh({"maxspeed:type": "GB:nsl_dual"}) == 113
    assert T.speed_kmh({"source:maxspeed": "ES:urban"}) == 50
    assert T.speed_kmh({"maxspeed": "signals"}) is None
    assert T.speed_kmh({}) is None
    assert traffic({"highway": "primary", "maxspeed": "90"}) == 3
    assert traffic({"highway": "primary", "maxspeed": "30"}) == 1


def test_oneway_and_contraflow():
    def dirs(t):
        a = T.classify(t).attr
        return bool(a & F.A_FWD), bool(a & F.A_BACK)

    assert dirs({"highway": "residential"}) == (True, True)
    assert dirs({"highway": "residential", "oneway": "yes"}) == (True, False)
    assert dirs({"highway": "residential", "oneway": "-1"}) == (False, True)
    assert dirs({"highway": "residential", "oneway": "yes",
                 "oneway:bicycle": "no"}) == (True, True)
    assert dirs({"highway": "residential", "oneway": "yes",
                 "cycleway": "opposite_lane"}) == (True, True)
    assert dirs({"highway": "residential", "oneway": "yes",
                 "cycleway:right": "opposite_track"}) == (True, True)
    assert dirs({"highway": "primary", "junction": "roundabout"}) == (True, False)
    assert dirs({"highway": "cycleway", "oneway": "yes"}) == (True, False)
    # walked: either way
    assert dirs({"highway": "pedestrian", "oneway": "yes"}) == (True, True)
    assert T.classify({"highway": "primary", "junction": "roundabout"}).attr & F.A_ROUNDABOUT


def test_cycle_infrastructure_on_roads():
    def infra(t):
        return (T.classify(t).attr >> F.INFRA_SHIFT) & 3

    assert infra({"highway": "primary"}) == 0
    assert infra({"highway": "primary", "cycleway": "lane"}) == 2
    assert infra({"highway": "primary", "cycleway:left": "track"}) == 3
    assert infra({"highway": "primary", "cycleway:both": "share_busway"}) == 1
    assert infra({"highway": "primary", "cycleway": "separate"}) == 0
    assert infra({"highway": "primary", "cycleway": "no"}) == 0


def test_surfaces_and_defaults():
    P, R, G, O = F.SURF_PAVED, F.SURF_ROUGH, F.SURF_GRAVEL, F.SURF_OFFROAD
    assert surf({"highway": "residential", "surface": "asphalt"}) == (P, False)
    assert surf({"highway": "residential", "surface": "sett"}) == (R, False)
    assert surf({"highway": "cycleway", "surface": "compacted"}) == (G, False)
    assert surf({"highway": "cycleway", "surface": "fine_gravel"}) == (G, False)
    assert surf({"highway": "track", "surface": "gravel"}) == (G, False)
    assert surf({"highway": "track", "surface": "dirt"}) == (O, False)
    assert surf({"highway": "bridleway", "surface": "grass"}) == (O, False)
    assert surf({"highway": "track", "tracktype": "grade1"}) == (G, False)
    assert surf({"highway": "track", "tracktype": "grade2"}) == (G, False)
    assert surf({"highway": "track", "tracktype": "grade3"}) == (O, False)
    assert surf({"highway": "track", "tracktype": "grade5"}) == (O, False)
    assert surf({"highway": "path", "bicycle": "yes", "mtb:scale": "2"}) == (O, False)
    assert surf({"highway": "cycleway", "surface": "asphalt",
                 "smoothness": "very_bad"}) == (R, False)
    assert surf({"highway": "track", "surface": "gravel", "smoothness": "horrible"}) == (O, False)
    # no tag: roads and cycleways paved, tracks and bridleways off-road, paths gravel
    assert surf({"highway": "residential"}) == (P, True)
    assert surf({"highway": "primary"}) == (P, True)
    assert surf({"highway": "cycleway"}) == (P, True)
    assert surf({"highway": "track"}) == (O, True)
    assert surf({"highway": "bridleway"}) == (O, True)
    assert surf({"highway": "path", "bicycle": "yes"}) == (G, True)
    assert surf({"highway": "footway", "bicycle": "designated"}) == (P, True)
    # a value the table does not know is treated as untagged
    assert surf({"highway": "residential", "surface": "pink"}) == (P, True)


def test_tow_paths_cycle_routes_and_names():
    a = T.classify({"highway": "cycleway", "towpath": "yes"}).attr
    assert a & F.A_TOWPATH
    assert T.towpath_by_name({"name": "Regent's Canal Towpath"})
    assert T.towpath_by_name({"name": "Grand Union Canal Walk"})
    assert not T.towpath_by_name({"name": "Canal Street"})
    assert T.classify({"highway": "residential"}, cycle_route=True).attr & F.A_CYCLE_ROUTE
    assert T.classify({"highway": "residential", "lcn": "yes"}).attr & F.A_CYCLE_ROUTE
    assert not T.classify({"highway": "residential"}).attr & F.A_CYCLE_ROUTE
    assert T.classify({"highway": "residential", "name": "Mare Street"}).name == "Mare St"
    assert T.classify({"highway": "primary", "ref": "A10;A503"}).name == "A10"
    assert T.classify({"highway": "primary", "name": "High Road", "ref": "A10"}).name == \
        "High Rd"
    long = T.classify({"highway": "residential", "name": "\u00e9" * 60}).name
    assert len(long.encode("utf-8")) <= T.MAX_NAME and long == "\u00e9" * 20


def test_node_flags():
    assert T.node_flags({"highway": "traffic_signals"}) == T.NODE_SIGNAL
    assert T.node_flags({"highway": "crossing", "crossing": "traffic_signals"}) == T.NODE_SIGNAL
    assert T.node_flags({"barrier": "bollard"}) == 0
    assert T.node_flags({"barrier": "gate"}) == T.NODE_SLOW
    assert T.node_flags({"barrier": "cycle_barrier"}) == T.NODE_SLOW
    assert T.node_flags({"barrier": "stile"}) == T.NODE_BLOCK
    assert T.node_flags({"barrier": "kissing_gate"}) == T.NODE_BLOCK
    assert T.node_flags({"barrier": "kissing_gate", "bicycle": "yes"}) == 0
    assert T.node_flags({"barrier": "gate", "access": "private"}) == T.NODE_BLOCK
    assert T.node_flags({"barrier": "gate", "access": "private", "foot": "yes"}) == T.NODE_SLOW
    assert T.node_flags({"barrier": "gate", "bicycle": "yes"}) == T.NODE_SLOW
    assert T.node_flags({"highway": "crossing"}) == 0
