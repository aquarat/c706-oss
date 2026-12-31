# Power source model: raw F0, USB host, charge indication and confirmed supply kept apart; low-voltage shutdown independent of them

- Status: accepted (threshold values superseded by 261228-181031-08)
- Decided by: agent (C706 companion-spec power fix)
- Date: 2026-12-28

Supersedes the "External power" bullet of
[261228-105530-27](261228-105530-27-power-off-sequence-and-auto-off.md) (the rest of that record
stands).

## Context

`PowerPolicy.external_power()` returned True for a positive `hal.usb_host()` or any non-zero nRF
F0 byte, and that suppressed the critical-battery shutdown, the "Battery low" banners and the idle
power-off, and set the power log's `ext` column. The companion specification (§6, offline
analysis of N74 1.156 and N73 1.967, 2026-12-28; unverified on this unit) found that the stock ESP
reads raw F0 0 as "Chargeing" (charging or full) and any other value as "No Charge", that raw 1 also
occurs while plugged in, and that the nRF sends F0 only on charge-state events, the power-on
exchange and control 08. So on battery raw 1 could stop the critical shutdown.

## Decision

- Four separate observations in `c706.power.PowerPolicy`:
  - `f0()`: raw byte, age from `NrfLink.status_f0_ms`, fresh = has a receive time and the link is
    up (`alive`, phase not "unknown"/"loader") and has sent a frame within 15 s
    (`battery_ms`/`status_f0_ms`). No age limit while the link keeps reporting, because stock
    sends F0 only on events. Without `status_f0_ms` F0 is never fresh.
  - `usb_host()`: `hal.usb_host()` (True/False/None).
  - `charge_state()`: "charging" (fresh raw 0, charging or full), "no_charge" (fresh non-zero),
    "unknown".
  - `supply()`: confirmed supply, "usb" (USB host present) or "charger" (fresh raw 0 and a fresh
    voltage rising by at least 15 mV over 2 min, or at or above 4100 mV and not falling);
    otherwise None = not confirmed, which is not the same as "on battery".
- Low-voltage protection does not depend on F0 or the USB host: a low run starts at the first
  report at or below 3400 mV (or, with no plausible voltage, gauge at or below 5 %); a report at
  or above 3500 mV (8 %) ends it; reports in between neither count nor end it. It completes after
  30 s with at least 10 distinct low reports, three in four of its reports low, and the newest
  report low and fresh. Missing or stale telemetry pauses the run. Then the ride is saved and the
  unit powers off as before. Only a confirmed supply with a fresh voltage above 3300 mV and a
  known, not falling trend defers it; a falling voltage or anything at or below 3300 mV still
  shuts down.
- Idle power-off is held only by a confirmed supply. "Battery low" banners are quiet only while a
  supply is confirmed (stock is quiet on raw 0 alone; a stale 0 must not hide a warning here).
- The policy produces telemetry channel `charging` (True only for fresh raw 0, as the stock icon);
  the status bar draws its icon only for True.
- Power log: `ext` = confirmed supply; new columns `f0_age_s,usb,charge,supply,mv_trend,low`.
  `tools/power_summary.py` leaves out samples with `ext=1`, `usb=1` or `charge=charging`, and
  marks logs without the new columns as written under the old rule.

## Why

A wrong "external power" belief is the failure that can run the cell flat during a ride without
saving it; a wrong "on battery" belief only powers the unit off early, which is recoverable and
saves the ride. So every input that cannot prove a supply defaults to "not confirmed", and the
voltage itself has the last word.

## Consequences

- With a charger connected and the voltage below 3400 mV for 30 s, the unit still powers off
  unless the voltage is shown to rise; the first 30 s of history after boot have no trend, so a
  supply cannot defer then.
- An idle unit on a charger that holds the voltage steady below 4100 mV (raw 0, no USB host) is
  not confirmed and auto powers off.
- Every threshold (3400/3500/3300 mV, 5/8 %, 4100 mV, 15 mV per 2 min) is an assumption until the
  pack and the charger are measured on this unit (bring-up.md, power capture).
