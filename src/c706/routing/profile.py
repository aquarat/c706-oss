# SPDX-License-Identifier: GPL-3.0-or-later
"""The rider's road preferences as a cost table for the search
(docs/design/routing.md, "Cost model").

Six preferences, each None / Less / More: four road types (bigger roads,
small roads, paths and tow paths, cycle lanes) and two surfaces (gravel,
off-road), and one switch, "Allow steps and ferries" (prefs["steps"], off by
default): flights of steps (the bicycle is carried) and ferries are in the
pack, cost nothing less than F_STEPS / F_FERRY times their length when
allowed and are never used (factor 0) when not.
table(prefs) turns them into the 4096 factors c7route indexes with the low
12 bits of an edge's attr word (64 = the edge costs its length). A way
belongs to one road type and one surface; the stricter of the two settings
decides. None is a strong avoid, not a ban: such a way costs AVOID times its
length, so it is used only when the way round is that much longer, and the
route's summary says how much of it was used (avoided()).

"Probably unpaved" (decision 261230-230000-188): in a pack built with
fmt.FLAG_SURF_GUESS a residential, unclassified or tertiary road with no
surface tag, where most tagged roads of its kind around it are unpaved,
carries fmt.A_SURF_GUESS. The gravel setting gives it a soft cost (F_GUESS),
never None's strong avoid: it may well be paved. table(prefs, guess=True)
for such packs; in other packs the bit means nothing on a road.

Runs on MicroPython 1.29 and CPython 3.11+.
"""

from array import array

from c706.routing import fmt as F

NONE = 0
LESS = 1
MORE = 2
LEVEL_NAMES = ("None", "Less", "More")

# preference keys, in menu order, with the rider-facing names
PREFS = ("big", "small", "paths", "cycle", "gravel", "offroad")
PREF_NAMES = {"big": "Bigger roads", "small": "Small roads", "paths": "Paths and tow paths",
              "cycle": "Cycle lanes", "gravel": "Gravel", "offroad": "Off-road"}
# what the summary calls a stretch of each ("uses 300 m of ...")
PREF_NOUNS = {"big": "bigger roads", "small": "small roads", "paths": "paths and tow paths",
              "cycle": "cycle lanes", "gravel": "gravel", "offroad": "off-road"}
# what falls under each preference: lines shown under its None / Less / More
PREF_HELP = {"big": ("Fast or multi-lane A and B roads",),
             "small": ("Other roads and streets",),
             "paths": ("Canal tow paths, park paths,", "tracks and bridleways"),
             "cycle": ("Cycleways, and lanes on roads",),
             "gravel": ("Unpaved but firm",),
             "offroad": ("Unpaved, soft or rough",)}
STEPS = "steps"                # the switch's key in a preference dict
STEPS_NAME = "Allow steps and ferries"

# the owner's defaults (2026-12-30): ordinary roads and cycle lanes, bigger
# roads and tow paths only where they help, nothing unpaved
DEFAULT = {"big": LESS, "small": MORE, "paths": LESS, "cycle": MORE, "gravel": NONE,
           "offroad": NONE, "steps": 0}

ONE = 64                       # table unit
AVOID = 16.0                   # None: this many times the length
# factor per level (None is AVOID)
F_BIG = (AVOID, 4.0, 1.0)      # fast or multi-lane (traffic 3)
F_MAIN = (AVOID, 1.4, 1.0)     # A and B roads that are neither (traffic 2)
F_SMALL = (AVOID, 1.6, 1.0)
F_PATHS = (AVOID, 1.6, 1.0)
F_CYCLE = (AVOID, 1.5, 1.0)
F_GRAVEL = (AVOID, 1.8, 1.15)
F_OFFROAD = (AVOID, 2.5, 1.4)
F_GUESS = (2.5, 1.3, 1.0)      # probably unpaved, by the gravel setting
F_ROUGH = 1.3                  # setts and cobbles, whatever the settings
F_PUSH = 5.0                   # walking with the bicycle
F_STEPS = 20.0                 # carrying it up or down steps (when allowed)
F_FERRY = 10.0                 # a ferry crossing (when allowed): the wait and the fare
# small roads that are not through roads
F_RESIDENTIAL = 1.08
F_LIVING = 1.15
F_SERVICE = 1.25
F_PEDESTRIAN = 1.5
# how far cycle infrastructure on a road moves its factor towards the cycle
# lane factor: 0 none, shared or bus lane, painted lane, separated track
INFRA_PULL = (0.0, 0.25, 0.5, 0.85)
ROUTE_KEEP = 0.75              # a signed cycle route keeps this much of a penalty

SIGNAL_DM = 300                # cost of traffic signals, as dm of riding
BARRIER_DM = 200               # a gate or cycle barrier
CLIMB_DM = 0                   # per metre climbed (0: the search ignores hills)

ROAD_CLASSES = (F.CLS_TRUNK, F.CLS_PRIMARY, F.CLS_SECONDARY, F.CLS_TERTIARY,
                F.CLS_UNCLASSIFIED, F.CLS_RESIDENTIAL, F.CLS_LIVING, F.CLS_SERVICE,
                F.CLS_PEDESTRIAN)
PATH_CLASSES = (F.CLS_TRACK, F.CLS_PATH, F.CLS_BRIDLEWAY)


def group(attr):
    """The road-type preference an edge falls under: one of 'big', 'small',
    'paths', 'cycle', or 'push' (walked, carried or a ferry; no preference
    applies)."""
    cls = attr & F.CLS_MASK
    if cls >= F.CLS_PUSH:
        return "push"
    if cls in PATH_CLASSES:
        return "paths"
    if cls == F.CLS_CYCLEWAY:
        return "paths" if attr & F.A_TOWPATH else "cycle"
    if cls == F.CLS_PEDESTRIAN and attr & F.A_TOWPATH:
        return "paths"
    return "big" if ((attr >> F.TRAFFIC_SHIFT) & 3) >= 2 else "small"


def surface_pref(attr):
    """'gravel', 'offroad' or None (paved)."""
    s = (attr >> F.SURF_SHIFT) & 3
    if s == F.SURF_GRAVEL:
        return "gravel"
    if s == F.SURF_OFFROAD:
        return "offroad"
    return None


def kind(attr):
    """The name a summary files an edge under: 'bigger roads', 'small
    roads', 'cycle lanes', 'tow paths', 'paths', 'on foot', 'ferry'."""
    g = group(attr)
    if g == "push":
        return "ferry" if (attr & F.CLS_MASK) == F.CLS_FERRY else "on foot"
    if g == "paths":
        return "tow paths" if attr & F.A_TOWPATH else "paths"
    if g == "cycle":
        return "cycle lanes"
    if ((attr >> F.INFRA_SHIFT) & 3) >= 2:
        return "cycle lanes"
    return "bigger roads" if g == "big" else "small roads"


def guessed(attr, guess=True):
    """True for a road marked probably unpaved (in a pack whose flags say
    the bit means that: guess)."""
    return guess and (attr & F.CLS_MASK) <= F.CLS_SERVICE and bool(attr & F.A_SURF_GUESS) and \
        ((attr >> F.SURF_SHIFT) & 3) == F.SURF_PAVED


def factor(attr, prefs, guess=False):
    """Cost per length of an edge under prefs (a float, 1.0 or more; 0.0:
    never used, steps and ferries while the rider has not allowed them).
    guess: the pack marks roads probably unpaved (fmt.FLAG_SURF_GUESS)."""
    cls = attr & F.CLS_MASK
    g = group(attr)
    if g == "push":
        if cls == F.CLS_PUSH:
            return F_PUSH
        if not prefs.get("steps"):
            return 0.0
        return F_STEPS if cls == F.CLS_STEPS else F_FERRY
    cyc = F_CYCLE[prefs["cycle"]]
    if g == "big":
        t = (attr >> F.TRAFFIC_SHIFT) & 3
        f = (F_BIG if t == 3 else F_MAIN)[prefs["big"]]
    elif g == "small":
        f = F_SMALL[prefs["small"]]
        if f < AVOID:
            if cls == F.CLS_SERVICE:
                f *= F_SERVICE
            elif cls == F.CLS_LIVING:
                f *= F_LIVING
            elif cls == F.CLS_PEDESTRIAN:
                f *= F_PEDESTRIAN
            elif cls == F.CLS_RESIDENTIAL:
                f *= F_RESIDENTIAL
    elif g == "cycle":
        f = cyc
    else:
        f = F_PATHS[prefs["paths"]]
    if g == "big" or g == "small":
        pull = INFRA_PULL[(attr >> F.INFRA_SHIFT) & 3]
        if pull and cyc < f:
            f = f + (cyc - f) * pull
    sp = surface_pref(attr)
    if sp is not None:
        fs = (F_GRAVEL if sp == "gravel" else F_OFFROAD)[prefs[sp]]
        if fs > f:
            f = fs
    elif guess and guessed(attr):
        fs = F_GUESS[prefs["gravel"]]
        if fs > f:
            f = fs
    if f < AVOID:
        if attr & F.A_CYCLE_ROUTE and f > 1.0:
            f = 1.0 + (f - 1.0) * ROUTE_KEEP
        if ((attr >> F.SURF_SHIFT) & 3) == F.SURF_ROUGH:
            f *= F_ROUGH
    if f < 1.0:
        f = 1.0
    return f


def avoided(attr, prefs, guess=False):
    """The preferences set to None that this edge goes against: a tuple of
    keys from PREFS, empty for most edges; with guess (the pack's flag) a
    road probably unpaved while gravel is on None adds GUESS."""
    g = group(attr)
    out = ()
    if g != "push" and prefs[g] == NONE:
        # cycle infrastructure on a road lifts a None on the road type
        if not ((g == "big" or g == "small") and prefs["cycle"] != NONE and
                ((attr >> F.INFRA_SHIFT) & 3)):
            out = (g,)
    sp = surface_pref(attr)
    if sp is not None and g != "push" and prefs[sp] == NONE:
        out = out + (sp,)
    elif guess and prefs["gravel"] == NONE and guessed(attr):
        out = out + (GUESS,)
    return out


GUESS = "guess"                # avoided()'s key for a road probably unpaved


_table = [None, None]              # the last table made and its settings


def table(prefs=None, guess=False, keep=True):
    """array('H') of 4096 factors (64 = 1.0) for c7route.Router.set_costs.
    The last table is kept: making one takes 0.4 s on the device (verified
    on hardware 2026-12-30) and every search of a ride uses the same one.
    The caller must not write to it. guess: for a pack with
    fmt.FLAG_SURF_GUESS. keep=False: a table for one search that is not
    kept (the kept one stays)."""
    prefs = DEFAULT if prefs is None else check(prefs)
    guess = bool(guess)
    key = tuple(prefs[k] for k in PREFS) + (prefs["steps"], guess)
    if _table[0] == key:
        return _table[1]
    out = array("H", bytearray(2 * 4096))
    for i in range(4096):
        v = int(factor(i, prefs, guess) * ONE + 0.5)
        out[i] = v if v < 65535 else 65535
    if keep:
        _table[0] = key
        _table[1] = out
    return out


def check(prefs):
    """A full preference dict from a partial or stored one (bad values fall
    back to the default)."""
    out = {}
    for k in PREFS:
        v = prefs.get(k) if prefs else None
        out[k] = v if v in (NONE, LESS, MORE) else DEFAULT[k]
    out["steps"] = 1 if prefs and prefs.get("steps") else 0
    return out


# --- riding time ---------------------------------------------------------------
# Owner, 2026-12-30: the estimated time is the distance at the rider's
# average speed from the ride history, or at SPEED_KMH without one. Walked
# stretches, steps and ferries do not depend on the rider.

SPEED_KMH = 20.0               # without a ride history
SPEED_MIN_KMH = 8.0            # a history average outside these is not believed
SPEED_MAX_KMH = 45.0
WALK_KMH = 4.4                 # on foot and on steps
FERRY_KMH = 5.0                # a crossing with its wait


def speed_kmh(avg_ms):
    """The speed the estimate uses, from the ride history's average moving
    speed in m/s (None: no history)."""
    if avg_ms is None:
        return SPEED_KMH
    v = avg_ms * 3.6
    if v < SPEED_MIN_KMH or v > SPEED_MAX_KMH:
        return SPEED_KMH
    return v


def seconds(attr, length_m, kmh=SPEED_KMH):
    """Estimated time of an edge: ridden at kmh, walked or by ferry at their
    own speed."""
    k = kind(attr)
    if k == "on foot":
        v = WALK_KMH
    elif k == "ferry":
        v = FERRY_KMH
    else:
        v = kmh
    return length_m * 3.6 / v
