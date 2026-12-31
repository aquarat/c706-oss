# Speed-limit defaults per country, and "big" measured against the country's town limit

- Status: accepted
- Decided by: owner ("generating the EU packs and south african pack fixes", 2026-12-30);
  agent (country packs session) for the rule and the table
- Date: 2026-12-30

## Context

The routing builder's traffic levels (decision 261230-114000-116, routing.md "Big roads by
speed limit and lanes") were drawn for the United Kingdom: a trunk or primary road at 40 mph
(60 km/h) and up is "big" (cost 4.0 on the default "Bigger roads: Less"). In South Africa
60 km/h is the general limit in towns, so 1,337 km of primary and 323 km of trunk road
tagged `maxspeed=60` were "big" while the same roads untagged were "main" (1.4)
([packs.md](../design/packs.md), "South Africa"). The builder knew only `GB:` and `ES:`
words for implicit limits (`maxspeed:type=ES:urban` ...). The EU countries were next.

## Decision

- **A table per country** (`tools/routepack/countries.py`): the limit in towns and outside
  them, and the other words the OpenStreetMap wiki lists (`trunk`, `motorway`,
  `living_street`, `zone30`, `bicycle_road` ...), for the United Kingdom, the 27 EU
  countries, South Africa, Lesotho and Eswatini; Belgium's three regions apart. Written
  from the OSM wiki ("Key:maxspeed", its implicit-values table; "Key:maxspeed:type";
  "Default speed limits") and, for the countries that table lacks (Croatia, Cyprus,
  Ireland, Latvia, Luxembourg, Malta, the Netherlands, Poland), from their road traffic
  acts; Lesotho's and Eswatini's are marked unverified. No code was copied.
- **Implicit limits are read where OSM gives the hint**: a word in `maxspeed`, else in
  `maxspeed:type`, `source:maxspeed`, `zone:maxspeed` or `zone:traffic` (`DE:urban`,
  `FR:rural`, `ZA:urban`, `DE:30`, `FR:zone30`). A road that says nothing keeps no limit:
  its class decides, as before (trunk "big", primary and secondary "main", tertiary
  "ordinary"). `GB:` words are only the ones the builder always knew.
- **The speed lines follow the pack's country** (`--country`, default the id's first
  part): big at 1.25 times the town limit (60 km/h in the United Kingdom, 62 where towns
  are at 50, 75 in South Africa), "slow" (an A or B road at it is ordinary) at 0.69 times,
  a tertiary road "main" at 0.825 times the rural limit, a residential street "ordinary" at
  the big line; all rounded down to whole km/h. Lanes still make a road big wherever it is
  (two each way, or three at any speed). Dual carriageways count through their lanes and
  the `nsl_dual` word, as before; a bare one-way trunk or primary road is not made big
  (town one-way systems are mapped the same way).
- **The United Kingdom does not change.** Its lines come out at the old constants (60, 33,
  80, 60 km/h). Proved three ways: a test runs every class, every speed value and word of
  the UK's data, lanes and directions through the old and the new rule (over 100,000
  cases, identical); the UK pack rebuilt with the new builder has the same km in every
  class and traffic level (routing.md, "Per-country defaults"); and the London trips of
  routing.md (13 trips, and 8 trips under 11 settings) give the same routes on the old code
  and pack, the new code with the published pack and the new code with the rebuilt pack.

## Why

- A rule measured against the country's own limits keeps the owner's choice for the United
  Kingdom ("Rural A roads stay big") and gives the same meaning elsewhere: a road at the
  rural limit is big, an urban main road at the town limit is main.
- Implicit limits only where tagged: in the United Kingdom an untagged primary road is
  "main"; giving untagged roads a rural default would have made every rural A road big,
  changing the accepted UK behaviour.

## Consequences

- South Africa: 708 km of primary and 193 km of trunk road go from big to main (most at
  60 km/h), 2,506 km of tertiary road at 80 km/h from main to ordinary. The three detours of
  packs.md (Cape Town to Muizenberg, Worcester to Robertson, Knysna to Plettenberg Bay) are
  not shortened: their main roads are dual carriageways with two lanes each way (big by
  their lanes), or rural roads at 100 km/h (big, as the United Kingdom's rural A roads), or
  "main" roads that the default's 1.4 still prices above a 30 % longer way on small roads.
  That is the owner's default profile, not the speed rule; "Bigger roads: More" is the
  setting for it there. Trip tables in routing.md.
- The Canary Islands pack follows Spain's lines (62 instead of 60 km/h) and is rebuilt.
- The pack metadata names its country (`"country"`); the builder's tool string is
  `c706-routepack 3`. The pack format is unchanged.
