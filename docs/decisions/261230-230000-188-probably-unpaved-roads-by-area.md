# Roads with no surface tag: "probably unpaved" by what is tagged around them, a soft cost

- Status: accepted
- Decided by: owner (the request; "gravel and off-road None by default", "None is a strong
  avoid with fallback, reported in the preview", tracks and bridleways without a surface tag
  stay off-road); agent (country packs session) for the method and the numbers
- Date: 2026-12-30

## Context

The builder assumes a road with no `surface` tag is paved. In the United Kingdom 1 % of the
tagged residential roads are unpaved; in South Africa 69 % (unclassified 86 %, tertiary 77
%), and 188,000 km of residential and unclassified road there have no tag: a road bike could
be sent down a dirt street with nothing said.

## Decision

- **A prior per area, from the tagged roads.** For each residential, unclassified and
  tertiary road without a surface tag the builder looks at the tagged roads of the same
  class around its first point: the zoom-11 cell (about 20 km) when that holds 20 km of
  them, else the zoom-8 cell (about 150 km), else the whole pack. When more than half of
  that tagged length is unpaved, the road is marked **probably unpaved**.
- **Stored without a format change.** Attr bit 10 is the tow path on path classes; on road
  classes (0-7) it was never set (the builder now ignores `towpath=yes` on roads) and is
  now `A_SURF_GUESS`, meaningful only in a pack whose header has the new flag
  `FLAG_SURF_GUESS` (2). Older packs (the published United Kingdom pack) have no flag and
  their bit 10 on roads means nothing, so they route as before.
- **A soft cost under the gravel setting**: 2.5 times the length on None, 1.3 on Less, none
  on More (tagged gravel stays 16 / 1.8 / 1.15). The road stays "paved" in the surface
  shares; the preview adds "1.7 km may be unpaved" when the route uses such roads with
  gravel on None.
- Tracks and bridleways without a surface tag stay off-road (owner); paths gravel.

## Why

- Tagging is not random: mappers tag a dirt road more often than a tarred one, so the
  tagged share overstates the untagged roads' share. The area cells keep the guess where
  the tags say it: around Cape Town, Johannesburg, Pretoria and Durban no untagged
  residential road is marked; in Soweto 78 km of 1,447; the marks fall in villages and
  townships whose tagged streets are dirt.
- A strong avoid on a guess would push routes off roads that may well be paved; 2.5 is a
  detour price, not a ban.

## Consequences

- South Africa: 120,797 km of residential, 31,918 km of unclassified and 347 km of tertiary
  road marked (153,000 of the 189,000 km without a tag). The United Kingdom: 141 km of
  unclassified road (Highland estate roads) would be marked at its next rebuild; the
  published pack is not rebuilt and has no flag.
- On the South Africa trips of routing.md the default notes "1.7 km may be unpaved"
  (Knysna to Plettenberg Bay) and "3.4 km may be unpaved" (Stellenbosch to Franschhoek).
