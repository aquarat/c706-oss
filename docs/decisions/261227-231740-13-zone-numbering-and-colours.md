# Zone numbering, boundaries and colours

- Status: accepted (colours superseded by 261228-110637-26-zone-colours-on-a-lightness-ramp.md)
- Decided by: agent (telemetry builder session)
- Date: 2026-12-27

## Context

The profile stores zone boundaries as "upper bounds as fractions" (architecture.md), the graph
and the solid field style need a zone index per sample, and the colours must be readable on the
320x480 panel for riders with red/green colour vision deficiency.

## Decision

- HR: zones 0..5. `hr_zones` holds five fractions of the reference (max HR, or LTHR when
  `hr_zone_mode` is `lthr`); value `i` is the upper bound of zone `i`, zone 5 is open. Defaults
  Garmin %max 0.50/0.60/0.70/0.80/0.90 and c606-oss %LTHR 0.68/0.85/0.90/0.95/1.00.
- Power: zones 0..7. Zone 0 is exactly 0 W (coasting); `power_zones` holds six fractions of FTP,
  the upper bounds of zones 1..6, zone 7 is open. Defaults Coggan 0.55/0.75/0.90/1.05/1.20/1.50.
- Colours (RGB565, index = zone): dark grey 0; HR grey, blue, green, orange, red; power grey,
  blue, green, yellow, orange, red, purple. `zones.ink(kind)` gives black or white text per
  colour for the solid style.

## Why

Garmin and TrainingPeaks riders know this order. Neighbouring zones differ in lightness as well
as hue, and blue/yellow/purple anchor the ends, so a deuteranope or protanope can still tell
easy from hard; red never sits next to green without a lightness step. A separate coasting zone
keeps freewheeling out of Z1 in graphs and time-in-zone.

## Consequences

Time in power zone 1 excludes coasting (Garmin includes 0 W in Z1); the FIT
`time_in_power_zone` array has 8 entries with index 0 = coasting.
