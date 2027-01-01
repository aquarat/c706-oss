# GPS + Galileo + BeiDou by default; GLONASS and QZSS off

- Status: accepted
- Decided by: agent (gnss-trim session, owner's request)
- Date: 2026-12-31

## Context

The owner rides in the UK, the EU and the Canary Islands and asked which constellations are
useful there, expecting QZSS not to be, and whether some could be off by default. The
constellation switches (decision 261231-142900-197) defaulted to every system, the receiver's
own default. On the C706's receiver (AG3335M_V3.1.3, dual band on) GPS, Galileo, BeiDou and
QZSS are tracked on L1 and L5-class signals and GLONASS on L1 only (G1 FDMA; LC29H Series
Hardware Design V1.3, Table 3; the GL GSV groups carry signal id 1 only, verified on hardware
2026-12-30).

## What each system gives there (sources in docs/design/gnss-page.md, "Which systems")

- GPS: global; 32 satellites, 20 of them with L5, which is still flagged unhealthy and
  "pre-operational" (USSF, CGSIC update, April 2026).
- Galileo: global Open Service on E1 and E5a (Galileo OS SDD issue 1.3, 2023); 27 usable
  satellites (GSC constellation information, 31 Dec 2026).
- BeiDou: BDS-3 global service since 2020, B1C and B2a from its 24 MEO (and 3 IGSO)
  satellites (BDS OS Performance Standard 3.0, 2021).
- GLONASS: 24 satellites in operation (IAC, 31 Dec 2026); single-band on this receiver.
- QZSS: a regional system for Asia-Oceania (Cabinet Office, PS-QZSS-004, 2024): GEO satellites
  at 90.5 and 127 degrees east and quasi-zenith orbits centred near 135-140 degrees east. A
  two-body calculation from its nominal orbits (ours, not from a source) puts every QZS
  satellite below the horizon from the Canaries and Madrid at all times and at most 1-2 degrees
  up from London; it reaches 7 degrees from Berlin and 17 from Helsinki.

GPS + Galileo + BeiDou gives about 85 satellites worldwide (32 + 27 + 27 BDS-3 MEO and IGSO),
all three dual-band. A multi-GNSS single-point positioning study with European
stations (Birinci & Saka, J. Navigation 76(1), 2023, Table 2) found 1.07 m 3D RMS for
GPS + Galileo + BDS-3 and 1.02 m with GLONASS added, "no significant difference" (open sky,
precise products). No source found tests the same in streets.

## Decision

- Defaults `gnss_glonass` false, `gnss_galileo` true, `gnss_beidou` true, `gnss_qzss` false:
  GPS + Galileo + BeiDou, a set the C706's receiver accepts (decision 197).
- Migration: settings.json stores only values that differ from the defaults. A file without
  any of the four switches had the old default and moves to the new one. A file that stores
  some of them, and has no `gnss_chosen`, was written before this change by a rider who changed
  a switch: the switches it leaves out keep the old default (on), `gnss_chosen` is set and the
  app writes the file at once. `Settings.set()` of a switch sets `gnss_chosen` too, so a choice
  made from now on is never migrated again.
- Menu > GNSS shows "Default / GPS, Galileo, BeiDou"; the switches stay as they were.

## Why

QZSS adds nothing in the Canaries and Iberia and at most a satellite on the horizon in the UK
and northern Europe; searching for it costs acquisition work for nothing. GLONASS is the one
single-band system here, its satellites add the least to a fix that already has three
dual-band constellations, and the receiver accepts GLONASS only with Galileo and BeiDou anyway.
Three systems keep a fix in a street or under trees without GLONASS; a rider who wants it
switches it on.

## Power

The C706 cannot measure its own current: the nRF reports battery voltage and a percentage in
1 % steps, and no current (docs/design/power.md). The difference between system sets was not
measured. Published figures: Quectel's LC29H Series Hardware Design V1.3 (2024-07-30), 1.5,
says a subset of constellations lowers the consumption but gives no figure per set; its
Table 12 gives 24-32 mA tracking for the AG3335-based variants with every system. The only
per-set figures found are for the L1-only LC76G (LC76G Series GNSS Specification V1.1): 36 mA
with every system against 30 mA for GPS + GLONASS (AB variant), 15 against 14.5 mA (PB),
10 against 9 mA (PA). No saving is claimed.

## Consequences

- The default sends one `$PAIR066` at boot on a receiver that is at its own default (after the
  nRF hard reset or a cold power-up): one restart, fix back within about 7 s.
- The GNSS page shows GLONASS and QZSS as "off" by default.
- A rider in East Asia or Australia should switch QZSS on.
