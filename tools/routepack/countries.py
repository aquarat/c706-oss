# SPDX-License-Identifier: GPL-3.0-or-later
"""Speed-limit defaults per country for the routing builder
(docs/design/routing.md, "Per-country defaults"; decision
261230-230000-187).

Two uses:

- **Implicit limits.** A road whose `maxspeed` is not a number, or that has
  none, may still say what kind of limit applies: `maxspeed=DE:urban`,
  `maxspeed:type=FR:rural`, `source:maxspeed=ZA:urban`, `zone:maxspeed=DE:30`,
  `zone:traffic=DE:rural`. speed_types() turns those words into km/h. A road
  that says nothing keeps no speed: its class decides its traffic level, as
  before (a trunk road is "big", a primary or secondary road "main").
- **Where "big" begins.** rules(cc) gives the speed lines of traffic_level()
  (tags.py) for the pack's country, from the country's limit in towns
  (`urban`) and outside them (`rural`):

  | line | rule | United Kingdom (30 / 60 mph) | 50 / 90 km/h | South Africa (60 / 100) |
  |---|---|---|---|---|
  | big: a trunk or primary road at this or faster | 1.25 x urban | 60 | 62 | 75 |
  | slow: an A or B road at this or slower is "ordinary" | 0.69 x urban | 33 | 34 | 41 |
  | main: a tertiary road at this or faster | 0.825 x rural | 80 | 74 | 82 |
  | ordinary: a residential street at this or faster | 1.25 x urban | 60 | 62 | 75 |

  rounded down to whole km/h. The United Kingdom's lines are the constants
  the builder had before (60, 33, 80, 60 km/h), so its packs do not change.

The values are written here from these public sources (read 2026-12-30),
not copied from any program:

- OpenStreetMap wiki, "Key:maxspeed" (its table of implicit maxspeed values,
  edited 2026-12-28), "Key:maxspeed:type" (2026-11-07) and "Default speed
  limits": the `XX:urban` / `XX:rural` words and the limits of AT, BE (by
  region), BG, CZ, DK, EE, FI, FR, DE, GR, HU, IT, LT, PT, RO, SK, SI, ES,
  SE, GB and ZA.
- National road rules for the countries that wiki table does not list:
  Croatia, Zakon o sigurnosti prometa na cestama art. 53 (50 / 90, 110 on
  expressways, 130 on motorways); Cyprus, the Motor Vehicles and Road
  Traffic (speed limits) regulations (50 / 80, 100 on motorways); Ireland,
  Road Traffic Act 2004 part 4 as amended by the Road Traffic and Roads Act
  2023 (50 in built-up areas, 80 on regional roads, 100 on national roads,
  120 on motorways; 60 on local rural roads since 2025-02-07); Latvia,
  Ceļu satiksmes noteikumi (50 / 90; 80 on gravel); Luxembourg, Code de la
  route art. 139 (50 / 90, 130 on motorways); Malta, Traffic Regulation
  Ordinance (50 / 80); the Netherlands, RVV 1990 art. 20-22 (50 / 80, 100 on
  autowegen, 130 on motorways; walking pace in an erf is 15); Poland, Prawo
  o ruchu drogowym art. 20 (50 / 90, 100 / 120 on expressways, 140 on
  motorways, 20 in a strefa zamieszkania).
- Lesotho (50 / 80) and Eswatini (60 / 80): the Road Traffic Acts as
  summarised by their transport ministries; **not verified**. They are in
  the South Africa pack, whose lines are South Africa's.
"""

import math

# cc: (urban, rural, {other word: km/h}) -- km/h; the words are the part
# after "CC:" in maxspeed / maxspeed:type / source:maxspeed / zone:maxspeed
COUNTRIES = {
    "at": (50, 100, {"trunk": 100, "motorway": 130, "bicycle_road": 30, "living_street": 7}),
    "be": (50, 90, {"trunk": 120, "motorway": 120, "living_street": 20, "cyclestreet": 30,
                    "zone30": 30}),
    "bg": (50, 90, {"trunk": 120, "motorway": 140, "living_street": 20}),
    "hr": (50, 90, {"trunk": 110, "motorway": 130}),
    "cy": (50, 80, {"motorway": 100}),
    "cz": (50, 90, {"trunk": 110, "motorway": 130, "living_street": 20,
                    "pedestrian_zone": 20, "urban_motorway": 80, "urban_trunk": 80}),
    "dk": (50, 80, {"motorway": 130}),
    "ee": (50, 90, {}),
    "fi": (50, 80, {"living_street": 20}),
    "fr": (50, 80, {"motorway": 130, "zone30": 30}),
    "de": (50, 100, {"living_street": 7, "bicycle_road": 30, "zone30": 30}),
    "gr": (50, 90, {"trunk": 110, "motorway": 130, "living_street": 20}),
    "hu": (50, 90, {"trunk": 110, "motorway": 130, "living_street": 20}),
    "ie": (50, 80, {"national": 100, "motorway": 120, "local": 60}),
    "it": (50, 90, {"trunk": 110, "motorway": 130}),
    "lv": (50, 90, {}),
    "lt": (50, 90, {}),
    "lu": (50, 90, {"motorway": 130}),
    "mt": (50, 80, {}),
    "nl": (50, 80, {"trunk": 100, "motorway": 130, "living_street": 15}),
    "pl": (50, 90, {"trunk": 100, "motorway": 140, "living_street": 20}),
    "pt": (50, 90, {"trunk": 100, "motorway": 120}),
    "ro": (50, 90, {"trunk": 100, "motorway": 130}),
    "sk": (50, 90, {"trunk": 90, "motorway": 130, "living_street": 20, "motorway_urban": 90}),
    "si": (50, 90, {"trunk": 110, "motorway": 130}),
    "es": (50, 90, {"trunk": 100, "motorway": 120, "zone30": 30, "zone20": 20,
                    "living_street": 20}),
    "se": (50, 70, {}),
    "za": (60, 100, {"motorway": 120}),
    "ls": (50, 80, {}),
    "sz": (60, 80, {}),
    # the United Kingdom: mph limits; the words are the ones the builder
    # has always known (Key:maxspeed:type), no others are added
    "gb": (48, 97, {}),
}

# regional words (Belgium's regions set their own limits)
REGIONS = {"BE-VLG:urban": 50, "BE-VLG:rural": 70, "BE-WAL:urban": 50, "BE-WAL:rural": 90,
           "BE-BRU:urban": 30, "BE-BRU:rural": 70}

# the words the builder knew before this table (United Kingdom and Spain),
# kept exactly: the United Kingdom's packs must not change
LEGACY = {"GB:nsl_single": 97, "GB:nsl_dual": 113, "GB:nsl_restricted": 48,
          "GB:motorway": 113, "GB:zone20": 32, "GB:zone30": 48, "GB:20 mph": 32,
          "GB:30 mph": 48, "ES:urban": 50, "ES:rural": 90, "ES:trunk": 100,
          "ES:motorway": 120, "ES:zone30": 30, "ES:zone20": 20, "ES:living_street": 20,
          "national": 97, "walk": 8}

DEFAULT = "gb"            # a pack built without --country: the rules the builder had


def speed_types():
    """{word: km/h} for every known maxspeed word."""
    out = dict(LEGACY)
    for cc, (urban, rural, other) in COUNTRIES.items():
        if cc == "gb":
            continue
        p = cc.upper() + ":"
        out.setdefault(p + "urban", urban)
        out.setdefault(p + "rural", rural)
        for k, v in other.items():
            out.setdefault(p + k, v)
    for k, v in REGIONS.items():
        out.setdefault(k, v)
    return out


SPEED_TYPES = speed_types()
_GENERIC = set(cc.upper() for cc in COUNTRIES if cc != "gb")
_GENERIC.update(("BE-VLG", "BE-WAL", "BE-BRU"))


def word_kmh(v):
    """km/h of one maxspeed word, or None: a known word ("DE:urban"), or a
    country prefix with a number ("DE:30", "FR:zone30") for the countries of
    the table (not GB:, whose words are LEGACY's only)."""
    if not v:
        return None
    r = SPEED_TYPES.get(v)
    if r is not None:
        return r
    i = v.find(":")
    if i <= 0 or v[:i] not in _GENERIC:
        return None
    t = v[i + 1:]
    if t.startswith("zone"):
        t = t[4:]
    t = t.strip()
    if t.isdigit() and 0 < int(t) <= 150:
        return int(t)
    return None


class Rules:
    """The speed lines of traffic_level() for one country, in km/h."""
    __slots__ = ("cc", "urban", "rural", "big", "slow", "tertiary_main", "residential")

    def __init__(self, cc):
        if cc not in COUNTRIES:
            raise ValueError("no speed defaults for country %r" % cc)
        urban, rural, _ = COUNTRIES[cc]
        self.cc = cc
        self.urban = urban
        self.rural = rural
        self.big = math.floor(1.25 * urban + 1e-9)
        self.slow = math.floor(0.69 * urban + 1e-9)
        self.tertiary_main = math.floor(0.825 * rural + 1e-9)
        self.residential = self.big


_rules = {}


def rules(cc=None):
    cc = (cc or DEFAULT).lower()
    r = _rules.get(cc)
    if r is None:
        r = _rules[cc] = Rules(cc)
    return r


def country_of(pack_id):
    """The country code a pack id starts with ("es-canarias" -> "es")."""
    return pack_id.split("-")[0].lower()
