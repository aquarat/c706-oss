# Steps and ferries are in the routing pack and used only when the rider allows them; format version 2

- Status: accepted
- Decided by: owner (2026-12-30: the switch, its default, the preview text), agent (routing build: the pack details)
- Date: 2026-12-30

## Context

routing.md's open question 1: without the steps into the Thames foot tunnels and without the
Woolwich ferry, 4 % of random 2-5 km trips in London failed at the memory cap. The owner's
answer: steps and ferries are used only if the rider explicitly allows them, with a switch
"Allow steps and ferries", off by default; the pack must contain them (the Woolwich ferry is
the test case); with the switch on they are used at a high cost; the preview says "Includes
steps" or "Includes a ferry".

## Decision

- **In the pack, always:** `highway=steps` as class 14 (the bicycle is carried) and
  `route=ferry` ways that take bicycles as class 15 (`bicycle=yes` / `dismount` ..., or no
  bicycle tag on a ferry that carries vehicles; a passenger boat that does not mention
  bicycles is left out). The builder's `--steps` trial flag is gone.
- **The switch is a cost-table matter:** off, both classes have factor 0 ("never used" in the
  search core); on, steps cost 20 times their length and a ferry 10 times. It is one more
  key, `steps`, of the preference dict.
- **Attr bit 15 is "limited"** (it was "surface assumed", a statistic nothing on the device
  used; the builder's `--stats` still has it): set on the edges of pieces that only steps or
  a ferry join to the rest and that would be dropped as unreachable without them (under 200
  nodes and 5 km). With the switch off, snapping passes those edges over, so a destination on
  a footbridge deck snaps to the nearest road and is routed to, as before steps were kept.
  An island beyond a ferry is a large piece and is not marked.
- **The ways to a ferry are walked:** a footway, path or pier that touches a stored ferry and
  that says nothing about bicycles is kept as a walked way. Plain footways elsewhere stay out
  (owner, question 4).
- **Three tag rules found by the test trips,** so tunnels and ferries are joined to the roads:
  `bicycle=dismount` makes a way walked whatever `foot` says (the Woolwich ferry's cycle
  ramps); an `indoor=yes` way, a crossing or a pavement is stored when it carries a bicycle
  tag (the Greenwich foot tunnel's lift halls); a pedestrian square is stored as its outline
  (that tunnel's north entrance).
- **Format version 2** in the header. Version 1 packs were never published and are refused.
- The routing pack lives beside the map pack, `<storage>/c706/maps/<id>.c7n`, as decided in
  261230-114000-114.

## Measured (host, 2026-12-30)

Greater London 17.90 MB (17.60 MB as version 1), 17 ferry ways (41 km), 24 km of steps, 289
limited edges; Canary Islands 13.24 MB. Woolwich Arsenal station to London City Airport:
switch off 15.2 km by the Greenwich foot tunnel (its lifts are nodes, no steps); on, 3.4 km
by the Woolwich foot tunnel ("580 m on foot; Includes steps"); with steps out and ferries
allowed, 3.4 km by the Woolwich ferry ("Includes a ferry"). Of 420 random trips, found in
1.5 MiB with the switch off / on: 2-5 km 98 / 100 %, 5-10 km 96 / 100 %, 10-15 km 96 / 100 %,
15-20 km 98 / 100 %, 20-30 km 98 / 98 %, 30-50 km 91 / 96 %.

## Consequences

- Trips that need a tunnel's stairs or a ferry fail with "Route too long" or go a long way
  round until the rider turns the switch on; the failure screen should say so (UI).
- Lifts as ways (`highway=elevator`) and opening hours are still not read.
