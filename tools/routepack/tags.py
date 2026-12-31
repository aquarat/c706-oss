# SPDX-License-Identifier: GPL-3.0-or-later
"""OSM tags -> routing edge attributes (docs/design/routing.md, "OSM tag
mapping"). classify() returns None for a way a bicycle may not use at all
(not stored in the pack), else a Way with the attr word of c706.routing.fmt.
Flights of steps (the bicycle is carried) and ferries that take bicycles
(classify_ferry) are stored as classes of their own: the search uses them
only when the rider allows it (owner, 2026-12-30).

Access rules are written for the United Kingdom and Spain (the Canary
Islands): default access per highway type, UK rights of way (`designation`).
Speed limits are read per country: implicit limits (`DE:urban` ...) and the
lines where a road becomes "main" or "big" come from countries.py, for the
pack's country (decision 261230-230000-187).
"""

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_SRC = os.path.join(os.path.dirname(os.path.dirname(_HERE)), "src")
for _p in (_SRC, os.path.join(os.path.dirname(_HERE), "mappack")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from c706.routing import fmt as F  # noqa: E402

import countries as C  # noqa: E402

try:
    from labels import abbreviate  # noqa: E402  (tools/mappack: "Road" -> "Rd")
except ImportError:                 # pragma: no cover
    def abbreviate(name):
        return name

MAX_NAME = 40                 # bytes of UTF-8 kept per street name

ROADS = {"trunk": F.CLS_TRUNK, "primary": F.CLS_PRIMARY, "secondary": F.CLS_SECONDARY,
         "tertiary": F.CLS_TERTIARY, "unclassified": F.CLS_UNCLASSIFIED,
         "road": F.CLS_UNCLASSIFIED, "residential": F.CLS_RESIDENTIAL,
         "living_street": F.CLS_LIVING, "service": F.CLS_SERVICE}
PATHS = ("cycleway", "path", "footway", "bridleway", "pedestrian", "track")
# never stored: motorways and things that are not ways to travel on
FORBIDDEN_HW = {"motorway", "motorway_link", "proposed", "construction",
                "abandoned", "platform", "raceway", "bus_guideway", "busway", "corridor",
                "elevator", "escalator", "via_ferrata", "rest_area", "services",
                "razed", "disused", "no", "planned", "emergency_bay", "bus_stop"}

YES = {"yes", "designated", "permissive", "destination", "official", "public"}
NO = {"no", "private", "use_sidepath", "agricultural", "forestry", "delivery", "customers",
      "military", "discouraged", "permit", "residents", "emergency"}
# UK rights of way on which cycling is legal whatever the highway type
UK_RIDE = {"public_bridleway", "restricted_byway", "byway_open_to_all_traffic",
           "byway", "public_cycleway", "core_path"}

PAVED = {"paved", "asphalt", "concrete", "concrete:plates", "concrete:lanes",
         "paving_stones", "chipseal", "metal", "rubber", "tartan", "bricks", "brick",
         "acrylic", "tiles"}
ROUGH = {"sett", "cobblestone", "unhewn_cobblestone", "cobblestone:flattened", "wood",
         "metal_grid", "grass_paver", "stepping_stones"}
GRAVEL = {"unpaved", "compacted", "fine_gravel", "gravel", "pebblestone", "shells",
          "crushed_limestone", "grit", "hardcore", "aggregate", "limestone", "shale"}
OFFROAD = {"ground", "dirt", "earth", "grass", "mud", "sand", "woodchips", "rock",
           "rocks", "stone", "soil", "clay", "bare_rock", "scree", "snow", "ice", "salt",
           "bark", "turf", "sandy", "muddy", "stones"}
BAD_SMOOTH = {"bad", "very_bad"}
AWFUL_SMOOTH = {"horrible", "very_horrible", "impassable"}

# maxspeed:type / source:maxspeed / maxspeed values that are not numbers, km/h
# (countries.py: every country's urban / rural words and the old GB: and ES: ones)
SPEED_TYPES = C.SPEED_TYPES
# the tags that say which implicit limit applies, in the order they are read
SPEED_HINTS = ("maxspeed:type", "source:maxspeed", "zone:maxspeed", "zone:traffic")

BLOCKING_BARRIERS = {"stile", "kissing_gate", "turnstile", "full-height_turnstile",
                     "wall", "fence", "hedge", "block", "jersey_barrier", "debris",
                     "horse_stile", "ditch", "chain", "log", "rope", "sump_buster"}
SLOW_BARRIERS = {"gate", "lift_gate", "swing_gate", "cycle_barrier", "motorcycle_barrier",
                 "cattle_grid", "bump_gate", "hampshire_gate", "sliding_gate", "barrier",
                 "bar", "wicket_gate", "chicane"}

NODE_SIGNAL = 1
NODE_SLOW = 2
NODE_BLOCK = 4

# Builder only, never written: the way has no usable surface tag and the
# type's default was taken (the survey counts it). In the pack bit 15 is
# fmt.A_LIMITED, set by the builder from the network's shape.
ASSUMED = 0x8000


class Way:
    __slots__ = ("attr", "name", "traffic_tagged")

    def __init__(self, attr, name, traffic_tagged=False):
        self.attr = attr
        self.name = name
        self.traffic_tagged = traffic_tagged    # a speed or lane tag set the traffic level


def speed_kmh(tags):
    """The speed limit in km/h, or None when the tags give none: a number
    (km/h, or "30 mph"), a word ("DE:urban", "GB:nsl_single"), or no
    maxspeed and a word in one of SPEED_HINTS. A road that says nothing has
    no limit here: its class decides its traffic level."""
    v = tags.get("maxspeed")
    if v:
        v = v.strip()
        w = C.word_kmh(v)
        if w is not None:
            return w
        mph = v.endswith("mph")
        num = v[:-3].strip() if mph else v
        try:
            n = float(num)
        except ValueError:
            n = None
        if n is not None and n > 0:
            return n * 1.609344 if mph else n
    for k in SPEED_HINTS:
        w = C.word_kmh(tags.get(k))
        if w is not None:
            return w
    return None


def lanes_per_direction(tags, oneway):
    v = tags.get("lanes")
    if not v:
        return None
    try:
        n = int(float(v.split(";")[0]))
    except ValueError:
        return None
    if n <= 0:
        return None
    if oneway:
        return n
    for k in ("lanes:forward", "lanes:backward"):
        w = tags.get(k)
        if w:
            try:
                return max(1, int(w))
            except ValueError:
                pass
    return max(1, n // 2)


def traffic_level(cls, tags, oneway, rules=None):
    """0 quiet, 1 ordinary, 2 main, 3 big. "Big" comes from the speed limit
    and the lane count where they are tagged, the class where they are not:
    two or more lanes each way (three or more even when slow), or a trunk or
    primary road at a quarter above the country's town limit and faster
    (rules.big: 60 km/h, 40 mph, in the United Kingdom; 62 where towns are
    at 50; 75 in South Africa, whose towns are at 60). A B road (secondary)
    with one lane each way stays "main" whatever its limit: in the
    countryside that is the ordinary road. An A or B road at rules.slow or
    below (20 mph) with one lane each way is "ordinary". rules: a
    countries.Rules (default: the United Kingdom's). -> (level, True when a
    speed or lane tag decided it)."""
    r = rules if rules is not None else C.rules()
    sp = speed_kmh(tags)
    ln = lanes_per_direction(tags, oneway)
    if cls in (F.CLS_TRUNK, F.CLS_PRIMARY, F.CLS_SECONDARY):
        fast = sp is not None and sp >= r.big
        slow = sp is not None and sp <= r.slow
        wide = ln is not None and ln >= 2
        if (wide and not slow) or (ln is not None and ln >= 3):
            return 3, True
        if fast and cls != F.CLS_SECONDARY:
            return 3, True
        if slow:
            return (2 if wide else 1), True
        if cls == F.CLS_TRUNK and sp is None:
            return 3, False
        return 2, sp is not None
    if cls == F.CLS_TERTIARY:
        if sp is not None and sp >= r.tertiary_main:   # 50 mph and up in the UK
            return 2, True
        return 1, sp is not None
    if cls == F.CLS_UNCLASSIFIED:
        return 1, False
    if cls == F.CLS_RESIDENTIAL and sp is not None and sp >= r.residential:
        return 1, True
    return 0, False


def cycle_infra(tags):
    """0 none, 1 shared lane or bus lane, 2 painted lane, 3 separated track."""
    best = 0
    for k in ("cycleway", "cycleway:left", "cycleway:right", "cycleway:both"):
        v = tags.get(k)
        if not v:
            continue
        if v in ("track", "opposite_track"):
            best = max(best, 3)
        elif v in ("lane", "opposite_lane", "exclusive", "advisory"):
            best = max(best, 2)
        elif v in ("share_busway", "shared_lane", "opposite_share_busway", "shoulder"):
            best = max(best, 1)
    if tags.get("bicycle_road") == "yes" or tags.get("cyclestreet") == "yes":
        best = 3
    return best


def contraflow(tags):
    """A one-way street cyclists may ride against."""
    if tags.get("oneway:bicycle") == "no":
        return True
    for k in ("cycleway", "cycleway:left", "cycleway:right", "cycleway:both"):
        v = tags.get(k)
        if v and v.startswith("opposite"):
            return True
    for k in ("cycleway:left:oneway", "cycleway:right:oneway"):
        if tags.get(k) in ("-1", "no"):
            return True
    return False


def surface(tags, cls, hw):
    """-> (SURF_*, assumed). `assumed`: no usable tag, the type's default."""
    s = tags.get("surface")
    sm = tags.get("smoothness")
    out = None
    if s:
        s = s.split(";")[0].strip().lower()
        if s in PAVED:
            out = F.SURF_PAVED
        elif s in ROUGH:
            out = F.SURF_ROUGH
        elif s in GRAVEL:
            out = F.SURF_GRAVEL
        elif s in OFFROAD:
            out = F.SURF_OFFROAD
    if out is None:
        tt = tags.get("tracktype")
        if tt in ("grade1", "grade2"):
            out = F.SURF_GRAVEL
        elif tt in ("grade3", "grade4", "grade5"):
            out = F.SURF_OFFROAD
    if "mtb:scale" in tags and tags.get("mtb:scale") not in ("0", "0-"):
        out = F.SURF_OFFROAD
    assumed = out is None
    if assumed:
        if hw == "track" or cls == F.CLS_BRIDLEWAY:
            out = F.SURF_OFFROAD
        elif cls == F.CLS_PATH:
            out = F.SURF_GRAVEL
        else:
            out = F.SURF_PAVED
    if sm in AWFUL_SMOOTH:
        out = F.SURF_OFFROAD
    elif sm in BAD_SMOOTH:
        if out == F.SURF_PAVED:
            out = F.SURF_ROUGH
        elif out == F.SURF_GRAVEL:
            out = F.SURF_OFFROAD
    return out, assumed


def _ride_access(tags):
    """True / False from the access tags, None when they say nothing."""
    for k in ("bicycle", "vehicle", "access"):
        v = tags.get(k)
        if v is None:
            continue
        if v in YES:
            return True
        if v in NO or v == "dismount":
            return False
    return None


def clip_name(s):
    """At most MAX_NAME bytes of UTF-8, cut at a character boundary."""
    s = " ".join(s.split())
    return s.encode("utf-8")[:MAX_NAME].decode("utf-8", "ignore")


def way_name(tags):
    n = tags.get("name")
    if n:
        return clip_name(abbreviate(n))
    r = tags.get("ref")
    if r:
        return clip_name(r.split(";")[0])
    return ""


WALK_ALL = "all"          # every way open on foot is kept as a walked edge
WALK_TAGGED = "tagged"    # only ways that say a bicycle is walked there
WALK_NONE = "none"


def classify(tags, cycle_route=False, walk_ways=WALK_TAGGED, steps=True, rules=None):
    """-> Way or None. cycle_route: the way is a member of a cycle route
    relation. The tow path bit is set later by the builder (tags or the
    distance to a canal). walk_ways: which ways closed to cycling are kept
    as walked ("on foot") edges: WALK_TAGGED keeps bicycle=dismount ways,
    pedestrian streets and roads closed to vehicles but open on foot, and
    leaves out footways and paths that say nothing about bicycles. steps:
    keep flights of steps as carried edges (class steps; False leaves them
    out, for comparisons). rules: the country's speed lines
    (countries.rules(); default the United Kingdom's)."""
    hw = tags.get("highway")
    if not hw or hw in FORBIDDEN_HW:
        return None
    # areas are not ways, except a pedestrian square: its outline is kept, so
    # the ways that end on it stay joined (the Greenwich foot tunnel's north
    # entrance opens onto one)
    if tags.get("area") == "yes" and hw != "pedestrian":
        return None
    if hw == "steps":
        if not steps or tags.get("access") in NO or tags.get("foot") in NO or \
                tags.get("bicycle") == "no":
            return None
        return Way(F.CLS_STEPS | F.A_FWD | F.A_BACK | ASSUMED, way_name(tags))
    if tags.get("motorroad") == "yes":
        return None
    bic = tags.get("bicycle")
    # indoor ways (station concourses, shopping centres) stay out, unless
    # they say what a bicycle does there: the shafts of the Greenwich foot
    # tunnel are indoor=yes, bicycle=dismount
    if tags.get("indoor") == "yes" and bic not in YES and bic != "dismount":
        return None
    link = hw.endswith("_link")
    base = hw[:-5] if link else hw
    legal = tags.get("designation") in UK_RIDE
    ride = _ride_access(tags)
    foot = tags.get("foot")
    # bicycle=dismount says the bicycle is pushed there, whatever foot says
    # (the cycle ramps onto the Woolwich ferry are foot=no, bicycle=dismount)
    walk = foot in YES or (foot is None and tags.get("access") not in NO) or legal or \
        bic == "dismount"
    attr = 0
    push = False
    if base in ROADS:
        cls = ROADS[base]
        if ride is False and not legal:
            # a road closed to cycling: never pushed along (A40, tunnels);
            # a street closed to vehicles but open on foot is walked
            if bic in ("no", "use_sidepath") and cls <= F.CLS_TERTIARY:
                return None
            if tags.get("access") in NO and foot not in YES and bic != "dismount":
                return None
            if not walk:
                return None
            push = True
        if cls == F.CLS_SERVICE and tags.get("service") in ("drive-through", "car_wash"):
            return None
    elif base in PATHS:
        # pavements and crossings: only where they say what a bicycle does
        if tags.get("footway") in ("sidewalk", "crossing") and bic not in YES and \
                bic != "dismount" and not legal:
            return None
        sac = tags.get("sac_scale")
        if sac and sac not in ("hiking", "strolling"):
            return None
        if base == "cycleway":
            cls = F.CLS_CYCLEWAY
            default = True
        elif base == "track":
            cls = F.CLS_TRACK
            default = True
        elif base == "bridleway":
            cls = F.CLS_BRIDLEWAY
            default = True              # UK: cycling is legal on bridleways
        else:
            # footway, path, pedestrian: walking only unless tagged for cycling
            default = False
            if bic == "designated" or tags.get("designation") == "public_cycleway":
                cls = F.CLS_CYCLEWAY
            elif base == "pedestrian":
                cls = F.CLS_PEDESTRIAN
            else:
                cls = F.CLS_PATH
        if legal:
            ride = True
        if ride is None:
            ride = default
        if not ride:
            if not walk or bic == "private":
                return None
            if walk_ways == WALK_TAGGED and bic != "dismount" and base != "pedestrian":
                return None
            push = True
    else:
        return None
    if push:
        if walk_ways == WALK_NONE:
            return None
        cls = F.CLS_PUSH
    attr |= cls

    roundabout = tags.get("junction") in ("roundabout", "circular")
    ow = tags.get("oneway")
    fwd = back = True
    if ow in ("yes", "1", "true") or (ow is None and roundabout):
        back = False
    elif ow in ("-1", "reverse"):
        fwd = False
    if push or ((not fwd or not back) and contraflow(tags)):
        fwd = back = True
    oneway = not (fwd and back)
    if fwd:
        attr |= F.A_FWD
    if back:
        attr |= F.A_BACK
    if roundabout:
        attr |= F.A_ROUNDABOUT

    tagged = False
    if cls <= F.CLS_SERVICE:
        lvl, tagged = traffic_level(cls, tags, oneway, rules)
        infra = cycle_infra(tags)
        attr |= (lvl << F.TRAFFIC_SHIFT) | (infra << F.INFRA_SHIFT)
    surf, assumed = surface(tags, cls, base)
    attr |= surf << F.SURF_SHIFT
    if assumed:
        attr |= ASSUMED
    if cycle_route or tags.get("lcn") == "yes" or tags.get("rcn") == "yes" or \
            tags.get("ncn") == "yes":
        attr |= F.A_CYCLE_ROUTE
    # bit 10 is the tow path on paths; on roads (classes 0-7) it is the
    # builder's "probably unpaved" (fmt.A_SURF_GUESS), never a tag's
    if tags.get("towpath") == "yes" and cls > F.CLS_SERVICE:
        attr |= F.A_TOWPATH
    return Way(attr, way_name(tags), tagged)


FERRY_NO = {"no", "private", "military", "permit"}


def classify_ferry(tags):
    """A `route=ferry` way -> Way (class ferry, both directions) when it
    takes bicycles, else None. A ferry takes them when it says so
    (bicycle=yes / dismount ...), or says nothing about bicycles and carries
    vehicles; a passenger ferry that does not mention bicycles is left out."""
    if tags.get("route") != "ferry":
        return None
    if tags.get("access") in FERRY_NO:
        return None
    bic = tags.get("bicycle")
    if bic is not None:
        if bic not in YES and bic != "dismount":
            return None
    else:
        ok = False
        for k in ("motor_vehicle", "motorcar", "vehicle"):
            if tags.get(k) in YES:
                ok = True
        if not ok:
            return None
    return Way(F.CLS_FERRY | F.A_FWD | F.A_BACK | ASSUMED, way_name(tags))


CONNECTOR_NO = {"no", "private", "military"}


def classify_connector(tags):
    """A footway, path or pier that touches a stored ferry and that
    classify() left out (it says nothing about bicycles): kept as a walked
    way, so the ferry can be reached. -> Way or None."""
    hw = tags.get("highway")
    pier = tags.get("man_made") == "pier"
    if hw not in ("footway", "path", "pedestrian") and not (pier and hw is None):
        return None
    if tags.get("area") == "yes" or tags.get("indoor") == "yes":
        return None
    if tags.get("bicycle") in ("no", "private") or tags.get("foot") in CONNECTOR_NO or \
            tags.get("access") in CONNECTOR_NO:
        return None
    return Way(F.CLS_PUSH | F.A_FWD | F.A_BACK | ASSUMED, way_name(tags))


TOWPATH_CLASSES = (F.CLS_CYCLEWAY, F.CLS_PATH, F.CLS_BRIDLEWAY, F.CLS_TRACK, F.CLS_PUSH,
                   F.CLS_PEDESTRIAN)
TOWPATH_WORDS = ("towpath", "tow path", "towing path", "canal path", "canal walk")


def towpath_by_name(tags):
    n = tags.get("name", "").lower()
    if not n:
        return False
    for w in TOWPATH_WORDS:
        if w in n:
            return True
    return False


def node_flags(tags):
    """Flags of a tagged node on a way: signals, slowing or blocking barriers."""
    f = 0
    hw = tags.get("highway")
    if hw == "traffic_signals" or tags.get("crossing") == "traffic_signals":
        f |= NODE_SIGNAL
    b = tags.get("barrier")
    if b:
        ride = _ride_access(tags)
        if ride is False and tags.get("bicycle") != "dismount" and tags.get("foot") not in YES:
            f |= NODE_BLOCK
        elif b in BLOCKING_BARRIERS and ride is not True:
            f |= NODE_BLOCK
        elif b in SLOW_BARRIERS or ride is False:
            f |= NODE_SLOW
    return f
