# The owner's answers to routing.md's ten open questions

- Status: accepted
- Decided by: owner
- Date: 2026-12-30

## Context

`docs/design/routing.md` ended with ten open questions. The owner answered all of them before
the device side was built. This record keeps the answers in one place; the design document
carries them where they apply.

## Decision

1. **Steps and ferries** are used only if the rider explicitly allows them: a switch "Allow
   steps and ferries", default off. The pack contains both; with the switch off the search
   must not use them, with it on they are used at a high cost; the preview says "Includes
   steps" or "Includes a ferry". Details: 261230-125500-125.
2. **The "Tow paths" slider** also covers park paths, tracks and bridleways. It is labelled
   "Paths and tow paths".
3. **Memory:** a 1.5 MiB search block with one retry (weight 1.5, then 2.5) before failing
   loudly with "Route too long" (Cancel, plus the crow-flies option). A route search is
   refused while the Wi-Fi hotspot is on, with a clear message.
4. **Plain footways stay out** unless tagged as allowed for bikes.
5. **Rural A roads stay "big".**
6. **Tracks and bridleways with no surface tag count as off-road.**
7. **A destination or new route arriving while riding** shows a banner first; tapping it
   opens the preview.
8. **Re-joining an imported route** aims for the next 3 km (plus 200 m back) and never skips
   further ahead by itself.
9. **Estimated time** uses the ride-history average speed, or 20 km/h when there is no
   history. The computer must have navigation telemetry fields (distance remaining and the
   like) for imported routes, computed routes and crow-flies destinations alike.
10. **Packs:** the United Kingdom, the EU countries (the Canaries included) and South Africa.
    The builder must work per country; the packs themselves are a later task.

Earlier answers that stand (261230-114000-116, -117): six preferences None / Less / More with
the defaults bigger roads Less, small roads More, cycle lanes More, paths and tow paths Less,
gravel None, off-road None; None is a strong avoid with a reported fallback; motorways and
no-cycling ways always forbidden; big roads by speed limit and lanes; the stricter of road
type and surface wins; two switches, Routing and Re-routing, both on; no pack means
crow-flies; destinations recompute, imported routes re-join; the preview's contents; recent
destinations, back to start, map long tap; turn cues and off-course alerts come with this
work (261228-134256-32).

## Consequences

- Estimated time: the prototype's per-road-type speeds and its climb allowance are replaced
  by the one average (`c706.routing.profile.speed_kmh`), walking and ferries apart.
- Size estimates for the packs of answer 10 are in routing.md, "Packs for the device".
