# SPDX-License-Identifier: GPL-3.0-or-later
"""Ride types: what kind of ride a FIT file says it is, and how one is chosen
without asking the rider (docs/design/ebike.md, decisions 261230-182000-160
and 261230-182100-161).

A ride type is a key, a label and the FIT `sport` / `sub_sport` pair written
to the sport, lap and session messages. The numbers are those of the FIT
profile (checked against fitdecode 0.11.0's profile, exported from FIT SDK
21.171: sport 2 cycling; sub_sport 7 road, 46 gravel_cycling, 8 mountain,
28 e_bike_fitness, 47 e_bike_mountain, 6 indoor_cycling):

    road     Road              cycling / road
    gravel   Gravel            cycling / gravel_cycling
    mtb      Mountain bike     cycling / mountain
    ebike    E-bike            cycling / e_bike_fitness
    emtb     E-mountain bike   cycling / e_bike_mountain
    indoor   Indoor            cycling / indoor_cycling

A file written before ride types (cycling / generic) has no type: key None,
shown as "Not set".

Selector decides the type of the ride that is on:

  - at the start it is the rider profile's default (`ride_type`, Menu >
    Ride > Default ride type);
  - a paired sensor that carries a ride type (an e-bike's ANT+ LEV sensor
    always does; any bike-mounted sensor can be given one in its sensor
    menu) sets the ride's type once it has been *present*: see tick();
  - what a sensor set stays for the ride, whatever the sensor does after;
  - the rider's own choice during the ride (Menu > Ride > This ride) wins
    over both and is not changed by a sensor after that.

Nothing here asks a question, and nothing runs before the ride has started.
"""

from c706.compat import const

SPORT_CYCLING = const(2)
SUB_GENERIC = const(0)

# key, label, FIT sport, FIT sub_sport
TYPES = (
    ("road", "Road", 2, 7),
    ("gravel", "Gravel", 2, 46),
    ("mtb", "Mountain bike", 2, 8),
    ("ebike", "E-bike", 2, 28),
    ("emtb", "E-mountain bike", 2, 47),
    ("indoor", "Indoor", 2, 6),
)
KEYS = tuple(t[0] for t in TYPES)
DEFAULT = "road"
EBIKE = ("ebike", "emtb")
NOT_SET = "Not set"

SRC_DEFAULT = "default"
SRC_SENSOR = "sensor"
SRC_RIDER = "rider"

PRESENT_S = const(30)       # ride seconds a sensor must show its bike moving
HEARD_S = const(30)         # ... or be heard, with the ride GONE_M from where it first was
GONE_M = 300.0
M_PER_DEG = 111195.0


def valid(key):
    return key in KEYS


def index(key):
    """1..len(TYPES) for a key, 0 for none (the history record's 4 bits)."""
    for i in range(len(TYPES)):
        if TYPES[i][0] == key:
            return i + 1
    return 0


def by_index(i):
    return TYPES[i - 1][0] if 1 <= i <= len(TYPES) else None


def label(key):
    for t in TYPES:
        if t[0] == key:
            return t[1]
    return NOT_SET


_SHORT = {"mtb": "MTB", "emtb": "E-MTB"}


def short(key):
    """A label for a narrow place (a list row): "MTB", "E-MTB", else the
    label; "" for none."""
    if key not in KEYS:
        return ""
    return _SHORT.get(key) or label(key)


def fit(key):
    """(sport, sub_sport) of a key; cycling / generic for none."""
    for t in TYPES:
        if t[0] == key:
            return t[2], t[3]
    return SPORT_CYCLING, SUB_GENERIC


def from_fit(sport, sub_sport):
    """The key a file's sport / sub_sport stand for, or None. Sport 21
    (e_biking, written by some devices for e-bike rides) reads as an e-bike
    type: e_bike_mountain or mountain under it as E-mountain bike."""
    if sport == 21:
        return "emtb" if sub_sport in (47, 8) else "ebike"
    if sport != SPORT_CYCLING or sub_sport is None:
        return None
    for t in TYPES:
        if t[3] == sub_sport:
            return t[0]
    return None


def options():
    """[(key, label)] for a choice list."""
    return [(t[0], t[1]) for t in TYPES]


def ebike_for(default):
    """The e-bike type that goes with a default ride type: E-mountain bike
    for a rider whose default is Mountain bike or Gravel, else E-bike. The
    suggestion when an e-bike sensor is paired."""
    return "emtb" if default in ("mtb", "gravel", "emtb") else "ebike"


def merged(keys):
    """The type of a ride merged from parts with these types (None: no
    type), in the parts' order: the first e-bike type when a part has one
    (a sensor or the rider said so), else the first part's type that is
    set (decision 261230-182200-162)."""
    for k in keys:
        if k in EBIKE:
            return k
    for k in keys:
        if k is not None:
            return k
    return None


class Selector:
    """The type of the ride that is on, and who set it.

    start()            the ride starts: the profile's default
    tick(running, votes, lat, lon)
                       once per ride second; votes is [(sensor id, type key,
                       moving)] for every paired sensor with a ride type
                       that is connected and was heard in the last seconds
                       (SensorManager.ride_votes). -> True when the type
                       changed in this call.
    choose(key)        the rider picked a type for this ride. -> changed
    type, source       the key, and SRC_DEFAULT / SRC_SENSOR / SRC_RIDER
    by                 the id of the sensor that set it (SRC_SENSOR)

    Present (decision 161): the sensor is one the rider paired, and while
    the ride's timer runs either
      - its own data showed the bike moving (an e-bike reporting a speed, a
        power meter power or cadence, a wheel sensor revolutions) in
        PRESENT_S seconds, not necessarily in a row, or
      - it was heard in HEARD_S seconds and is still heard with the unit
        GONE_M or more, in a straight line, from where the unit was when the
        sensor was first heard in this ride.
    A bike that stands beside the rider's (the rider's other bike parked
    nearby, switched on or charging) reports no movement and is out of range
    long before 300 m, so it sets nothing; a sensor that is not paired is
    never asked. Counts start again with each ride.
    """

    def __init__(self, profile=None):
        self.profile = profile
        self.type = self._default()
        self.source = SRC_DEFAULT
        self.by = None
        self._seen = {}       # sensor id -> [moving s, heard s, lat0, lon0]

    def _default(self):
        k = getattr(self.profile, "ride_type", None)
        return k if k in KEYS else DEFAULT

    def start(self):
        self.type = self._default()
        self.source = SRC_DEFAULT
        self.by = None
        self._seen = {}

    def idle(self):
        """No ride is on: the type shown is the default."""
        if self.source != SRC_DEFAULT or self.type != self._default():
            self.start()

    def choose(self, key):
        if key not in KEYS:
            return False
        changed = key != self.type
        self.type = key
        self.source = SRC_RIDER
        self.by = None
        return changed

    def tick(self, running, votes, lat=None, lon=None):
        if self.source != SRC_DEFAULT or not running or not votes:
            return False
        seen = self._seen
        for sid, key, moving in votes:
            if key not in KEYS:
                continue
            e = seen.get(sid)
            if e is None:
                e = [0, 0, lat, lon]
                seen[sid] = e
            e[1] += 1
            if moving:
                e[0] += 1
            ok = e[0] >= PRESENT_S
            if not ok and e[1] >= HEARD_S and lat is not None and lon is not None:
                if e[2] is None:
                    e[2] = lat          # heard before the first fix: counted from here
                    e[3] = lon
                else:
                    dy = (lat - e[2]) * M_PER_DEG
                    dx = (lon - e[3]) * M_PER_DEG * _cos_deg(lat)
                    ok = dx * dx + dy * dy >= GONE_M * GONE_M
            if ok:
                changed = key != self.type
                self.type = key
                self.source = SRC_SENSOR
                self.by = sid
                self._seen = {}
                return changed
        return False


def _cos_deg(lat):
    from math import cos
    return cos(lat * 0.017453293)
