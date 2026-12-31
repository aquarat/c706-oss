# Six route preferences (None / Less / More), cost tables at search time, None as a strong avoid

- Status: accepted ("Tow paths" is labelled "Paths and tow paths", the estimated time is the ride history's average: 261230-125600-127-owner-answers-to-the-routing-questions.md; steps: 261230-125500-125-steps-and-ferries-only-when-allowed.md)
- Decided by: owner (2026-12-30: the preferences, their defaults, None as an avoid, big roads by speed and lanes, gravel and off-road), agent (the factors, the tag mapping, how the two kinds combine)
- Date: 2026-12-30

## Context

The owner wants "a fusion of normal car-roads and bike lanes"; "big big roads with fast moving
cars are not suitable"; sliders for bigger roads, small roads, tow paths and cycle lanes; and,
because "gravel and off road routes are only viable for certain types of bicycle", two more
for gravel and off-road, None by default.

## Decision

- **Six preferences**, each None / Less / More: Bigger roads (default Less), Small roads
  (More), Tow paths (Less), Cycle lanes (More), Gravel (None), Off-road (None). Motorways and
  ways closed to cycling are not in the pack at all.
- **A "big" road is one by its speed limit and lanes** where tagged: two or more lanes each
  way above 20 mph, or 40 mph and up on a trunk or primary road; a 20 mph single-carriageway
  A road is an ordinary road. Untagged: trunk big, primary and secondary "main". In London
  93-98 % of trunk and primary km are decided by tags, and 473 of 1,408 km of primary are
  ordinary roads by this rule.
- **Costs are a table applied at search time** (4096 factors indexed by the edge's attribute
  bits), built from the settings; no pack rebuild.
- **A way has a road type and a surface; the stricter setting wins** (the larger factor): an
  unpaved tow path is avoided with gravel on None even when tow paths are on More.
- **None is a strong avoid, not a ban:** 16 times the length. The route uses such a way only
  when there is no other within that, and the preview says how much ("Uses 300 m of bigger
  roads", "Uses 400 m of gravel").
- **Surface without a tag:** roads and cycleways paved, tracks and bridleways off-road, paths
  gravel; a bit records the assumption. In London 4 % of cycleway km and 12 % of tow path km
  rest on it, 61 % of track km.
- **"Tow paths" covers** canal tow paths (tagged, named, or beside a canal) and the other
  traffic-free ways that are not cycleways: paths, tracks, bridleways (open question 2).
- Cycle infrastructure on a road pulls its factor towards the cycle-lane factor (track 85 %,
  lane 50 %, bus lane 25 %). Hills are not in the cost (the elevation data is too coarse at
  junction scale).

Factors and the full mapping: `docs/design/routing.md`, `src/c706/routing/profile.py`,
`tools/routepack/tags.py`.

## Measured

Elephant and Castle to New Cross Gate (the Old Kent Road is the straight line): default 5 %
bigger roads, More 51 %, None 3 % with "Uses 110 m of bigger roads". Hackney Wick to Tottenham
Hale (the Lee Navigation tow path is the straight line): default 0 % tow path; tow paths More
with gravel None 31 % (its paved stretches); with gravel More 49 % and 9 % gravel.

## Consequences

- In the countryside every A road at the national limit is "big" (open question 5).
- The factors are a first set; they are constants and can change without touching packs.
