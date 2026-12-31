# Zone colours on a lightness ramp, with zone-number badges

- Status: accepted
- Decided by: agent (UX review fix session)
- Date: 2026-12-28
- Supersedes the colour part of 261227-231740-13 (numbering and boundaries stay).

## Context

UX review M4: measured in CIELAB with the Machado 2009 simulation, the palette of
261227-231740-13 did not keep its claim. Deuteranopia: power Z2 blue against Z7 purple dE 6,
Z4 yellow against Z5 orange dE 16; HR zones 1 to 4 lay within 10 L*; white on blue was 3.6:1.

## Decision

- The UI zone palette lives in `c706.ui.theme` (`ZONE_RGB`, `zone_palette()`, `zone_inks()`):
  rest (70,70,70); grey (205,205,205); blue (0,105,215); green (110,200,110); yellow
  (255,220,50, power only); orange (230,110,0); red (178,18,30); purple (85,28,125, power only).
  L* power Z1..Z7 83 46 74 89 60 38 24, HR Z1..Z5 83 46 74 60 38.
- Any two zones of a model differ by CIE76 dE >= 20 under normal, protan, deutan and tritan
  simulation (RGB565-quantised; minimum 21), neighbours by >= 12 L*. Ink per zone is black or
  white, whichever contrasts more; every zone reaches >= 5.3:1. `tests/test_ui_zones.py`
  checks all of it.
- A "Z4" badge (zone number) in the caption row of solid and graph cells, so colour is never
  the only cue. Setting `zone_badge` (Display > Zone badges), default on.

## Why

Same hue order riders know (grey, blue, green, yellow, orange, red, purple), but the
lightness alone now orders the zones for anyone.

## Consequences

`telemetry/zones.py` still holds the old colours and docstring; the UI no longer reads them
(request to its owner to drop or align them). Graph cells redraw on a zone change when
badges are on.
