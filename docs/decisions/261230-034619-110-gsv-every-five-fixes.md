# GSV every 5 fixes, every fix while a sky view is shown

- Status: accepted (GSV rate while no sky view shows superseded by 261231-155600-198)
- Decided by: agent (gnss-stall session, from performance review L2 and efficiency review E10)
- Date: 2026-12-30

## Context

Performance review L2 reported the GNSS parser taking 7.8 s of the first 16 s after start.
Measured in a normal boot with the new run-time counters (`C706:PERF`, decision
261230-034619-111), that was not the app: with every GSV the parser takes 6.2 % of a core
(1.6 KB/s, 28 sentences/s, the longest read 8-46 ms) and the asyncio loop is 5 ms late at the
median. The 6.2 % is still three times the review's 2 % estimate. GSV is about 64 % of the
bytes and most of the parse work, and only the sky view (`GnssView`) uses its satellites;
`sats_view` needs only the in-view count. On the C706 the parse costs 36-38 us per byte, the
same for a fix and a no-fix GSV flood; a C tokeniser would save at most the byte scan (about
a third: 12.7 us per byte interpreted, 5.9 with `@micropython.native`, measured in the REPL),
the rest is per-field Python.

## Decision

- `Gnss.run()` sends `$PAIR062,3,5` after the baud lock, and `$PAIR062,3,1` while a sky view
  is on screen (`GnssView.poll()` calls `Gnss.want_sky()`; back to 5 when no view has polled
  for 3 s). Three sends without an ack or one refusal and it stops until the wanted rate
  changes; `wake()` and `hard_reset()` send it again. The self-test rig asks for every fix.
- With `Gnss.sky_on_demand` (set by `c706.main`) GSV fills the sky table only while a view
  wants it; otherwise only the in-view count is read.
- GSA (four sentences a second, the fix dimension and DOPs) stays at every fix. No C tokeniser
  and no `@micropython.native` for now.

## Why

Measured in a normal boot on the C706 (verified on hardware 2026-12-30, desk by a window,
3D fix): the receiver acknowledged `$PAIR062,3,5` and `$PAIR062,3,1` and switched within a
second; NMEA 1.6 to 0.8 KB/s, 28 to 14 sentences/s, the parser 6.2 % to 2.5 % of a core, the
longest read 11 to 8 ms at the median (46 to 33 ms worst over 2.5 minutes). The sky view still
gets every fix. It needs no C code, and a receiver that ignores the command only loses the
saving.

## Consequences

- The sky table holds only the used satellites (from GSA) while no sky view is on screen, and
  fills at the first GSV epoch after one appears (43 satellites, 24 tracked, within a second).
- The receiver keeps the GSV rate across an ESP reset (seen in the REPL afterwards); a
  firmware that expects every GSV and does not set the rate itself sees one in five until the
  receiver is restarted or told otherwise.
- The loop's lateness was not the parser's: it did not change (5 ms median, 9-10 ms p90).
