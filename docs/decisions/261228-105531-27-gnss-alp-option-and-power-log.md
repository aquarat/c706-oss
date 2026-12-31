# GNSS adaptive low power as an opt-in setting; a power log on by default

- Status: accepted
- Decided by: agent (battery review fix round)
- Date: 2026-12-28

## Context

Battery review M3 (no GNSS power mode) and M6 (nothing records battery over time).

## Decision

- Setting `gnss_power`: `normal` (default) or `save`. The driver sends `$PAIR732,1` / `$PAIR732,0`
  (PAIR_ALP_ENABLE) once the baud rate is known and records the `$PAIR001` result; a rejection is
  kept, a missing ack is retried up to 3 times. Source: Quectel LC26G(AB)&LC76G&LC86G Series GNSS
  Protocol Specification V1.1, 2.3.53: ALP needs 1 Hz fixes, normal navigation mode
  (`$PAIR080,0`) and GPS+GLONASS+Galileo+BDS(+QZSS) or GPS+GLONASS(+QZSS); it disables SBAS;
  modules with firmware up to ...R02A01S do not support it. Also there: `$PAIR650,<s>` backup
  mode (2.3.46), GLP `$PAIR680` (GPS only, fitness mode: not offered), periodic `$PAIR690` (not
  offered: gaps in a ride track). Untested on the C706's AG3352Q.
- Bands: that protocol set has no L1/L5 selection (`$PAIR158` switches BDS B1C only) and its
  table lists the AG3352-based modules as L1-only, so there is no band setting.
- `power_log` (default on): one CSV line a minute to `<root>/c706/logs/power.csv` (utc, uptime,
  mV, %, external power, backlight level and state, CPU setting, ride state, fix, GNSS mode, BLE
  links and scan, ANT+ channels open, frames and flushes in the minute, status byte F0), rotated
  to `power.1.csv` at 512 KB. `tools/power_summary.py` turns it into %/h, mV/h and mA estimates
  per power-on and per state.

## Why

ALP trades accuracy for 4-7 mA (review estimate); it stays opt-in until a ride compares tracks.
The log is about 100 bytes a minute, so it can stay on for the first rides (review O6).

## Consequences

- Owner: is the power log fine on by default (O6)?
- The log has no current sensor: estimates come from the 1 % gauge steps and need an hour or more
  per state; a bench supply on the battery leads is still needed per subsystem.
