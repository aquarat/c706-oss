# NMEA output trim: GLL, VTG, ZDA off; GSV off while nothing shows it

- Status: accepted
- Decided by: agent (gnss-trim session, owner's request)
- Date: 2026-12-31

## Context

The owner asked for the receiver's output to be trimmed to what is used. Per second the C706's
receiver (firmware AG3335M_V3.1.3) prints RMC, GGA, GLL, VTG, ZDA, four GSA, one GARLM, GST
(asked for, decision 261231-142900-196) and GSV every fifth fix (decision
261230-034619-110). Every byte is checked and split by the Python parser (36-38 us per byte
on the C706, decision 110).

What reads each sentence's data, from a search of `src/`, `tools/` and `sim/`:

- RMC: position, speed, course, UTC and the clock, validity: everything.
- GGA: quality, satellites used (`sats`: status page, barometer QNH check, the store), HDOP
  (status page, barometer), altitude.
- GSA: fix dimension, PDOP / VDOP (fields, GNSS page), used flags (sky table, used counts).
- GST: `gnss_acc` (barometer, off-route limit, navigation, GNSS page ellipse).
- GSV: the sky table (only while a sky view shows, `sky_on_demand`) and `sats_view`. `sats_view`
  is shown by the "IN VIEW" field (`telemetry/sources.py`), the sky view and the GNSS page,
  and read by the self-test (its own driver). Nothing records it.
- VTG: parsed only when no RMC came for 2 s; RMC comes every fix and carries the same speed
  and course. Nothing else.
- GLL, ZDA: not parsed anywhere. GARLM (Galileo SAR return link message): not parsed.

## Decision

- With `Gnss.trim` (set by `c706.main`) `run()` sends `$PAIR062,1,0`, `$PAIR062,5,0`,
  `$PAIR062,6,0` (GLL, VTG, ZDA off) after the baud lock, again after `wake()`,
  `hard_reset()` and every output-check correction (decision 261231-155600-199). Three sends
  without an ack, or a refusal, and that type is left alone.
- GSV: every fix while a sky view is on screen (`want_sky()`, as before); every fifth fix while
  the "IN VIEW" field is on screen (its source calls `Gnss.want_view()` through
  `sources.ON_READ`); off (`$PAIR062,3,0`, `gsv_idle = 0`) otherwise. The rate follows within
  `SKY_HOLD_MS` (3 s) of the last read. When GSV goes off `sats_view` is cleared (no count
  rather than an old one).
- GARLM stays: no `$PAIR062` type controls it (the receiver answers types 0-10, none of them is
  RLM; 11 and up get result 4) and the protocol specification lists no command for it.
- The self-test rig sets `output_defaults`: `$PAIR062,-1,0` once, the receiver's own default
  output (GSV every fix, GLL, VTG, ZDA on, GST off), because the receiver keeps the app's rates
  across an ESP reset. Its `gnss_types` census sees every sentence again.

## Why

Measured with a raw UART count in a clean REPL (verified on hardware 2026-12-31, desk by a
window, 3D fix): the app's previous output (GSV every fifth fix, GST on) 779 bytes/s; GLL, VTG
and ZDA off 661 bytes/s; GSV off as well 462 bytes/s; the receiver's defaults (after
`$PAIR062,-1,0`) 1490 bytes/s. Each `$PAIR062` was acknowledged (`$PAIR001,062,0`) and the
sentence disappeared within a second; `$PAIR063,<type>` read the new rate back. The trimmed
output is 41 % less than before and 69 % less than the receiver's default. Turning GSV off
rather than keeping every fifth fix costs nothing visible: no screen shows the count unless
one of the three views is up, and each of those turns GSV back on within a second.

Source for the type numbers and the rate range (0 off, 1-20): Quectel LC29H&LC79H Series GNSS
Protocol Specification V1.1 (2022-08-26), 2.3.13 and 2.3.14.

## Consequences

- `sats_view` is empty while no view shows it; a page that gains an "IN VIEW" field shows "--"
  until the next GSV (at most about 6 s).
- A firmware that expects GLL, VTG or ZDA (the vendor's, or an older build of this one) sees
  none until the receiver is restarted by the nRF hard reset or told `$PAIR062,-1,0`; this
  firmware's self-test does the latter.
- The saving in current is not measured (decision 261231-155600-200, "Power"); the parser time
  saved is about the bytes saved.
