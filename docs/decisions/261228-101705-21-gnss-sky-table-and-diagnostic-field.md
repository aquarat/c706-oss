# GNSS sky table in the driver, diagnostic view as one adaptive field

- Status: accepted
- Decided by: agent (GNSS diagnostic view session)
- Date: 2026-12-28

## Context

The owner asked for a satellite / signal-to-noise / fix-quality view "as a larger telemetry
field, feasible on telemetry pages with a smaller number of telemetry fields". The GNSS driver
kept only scalar values (fix, sats, HDOP) and the sum of the GSV in-view counts, which double
counts a dual-band receiver's L1 and L5 lists. Nothing on our unit has shown what the
AG3352Q prints in GSV, whether it prints GST, or whether it lists satellites it cannot hear.

## Decision

- The driver (`c706.devices.gnss`) keeps a fixed-size table of 64 satellites in preallocated
  arrays (`Sky`): system, number, elevation, azimuth, C/N0 on two band columns (L1-class and
  L5-class, from NMEA 4.11 signal ids), used in fix (GSA), last GSV cycle. A direct index
  (system x 64 + number) finds a slot without searching. Other bands (L2, E5b, B2I, B3, E6)
  are not kept.
- Cycles: a new RMC / GGA time starts an epoch; the table starts a new cycle at the first epoch
  after any GSV, or when a GSV group's first message repeats and no RMC / GGA time was ever seen
  (GSV-only output), or after 10
  epochs without any GSV. A satellite not listed in the last cycle is removed; a band not
  listed loses its C/N0.
- `sats_view` = per talker the largest in-view count over its signal groups, summed.
- Estimated accuracy: GST's sqrt(lat_err^2 + lon_err^2) while a GST is under 3 s old, else
  HDOP x 3.0 m (assumed UERE). TTFF from the first sentence (or wake, hard reset, PAIR004-007)
  to the first fix.
- The view is one data-field source (`gnss_sky`) drawn by `c706.ui.gnss_view.GnssView`, which
  has the FieldCell interface and picks its mode from the cell size: full (sky plot, legend,
  L1/L5 bars, two header lines; >= 280 x 340), half (small sky plot, stats, bars;
  >= 280 x 180), bars (>= 150 x 100), text (>= 90 x 40). The page editor offers the field only
  where `mode_for(w, h)` is not None. No new C: everything uses existing gfx calls.
- The emulator models orbits (GPS, GLONASS, Galileo, BeiDou MEO/IGSO/GEO, QZSS), C/N0 from
  elevation, DOPs from the used satellites, and scripted urban canyon, tunnel and cold start;
  it prints an empty `$xxGSV,1,1,00,<sig>` for an enabled system with nothing in view, and GST
  every epoch (both assumptions about the real module).

## Why

- A table in the driver keeps the parsing allocation-free and gives other parts (status page,
  logs, a future FIT developer field) the same data; the view only reads it.
- One adaptive field fits the existing page model (layouts and pages.json unchanged) and matches
  the request: the larger the cell, the more it shows.

## Consequences

- To check on the C706 (bring-up): which signal ids the AG3352Q prints (assumed GPS 1/8,
  Galileo 7/1, BeiDou 1/5, QZSS 1/8, GLONASS 1), whether GST is on by default and whether
  `$PAIR062,8,1` turns it on (type 8 is assumed), and what it prints with nothing in view.
- The UERE of 3 m is a guess for HDOP-based accuracy; GST, when present, replaces it.
- The coordinator wires the source and the cell class into the field registry, DataPage,
  MapPage and the page editor (docs/design/gnss-view.md, "Wiring").
