# The driver checks the receiver's output and sends its configuration again

- Status: accepted
- Decided by: agent (gnss-trim session, owner's request)
- Date: 2026-12-31

## Context

The owner asked that when the receiver sends data it was told not to (constellation data with
no sky view shown, for one) the device sends the command again. The receiver loses its
configuration when it restarts: the nRF hard reset brings back the default rates and
constellations (verified on hardware 2026-12-31, decision 261231-142900-197); a brown-out or a
firmware fault would do the same, and the driver cannot know the cause. Until now the driver
set the rates once (after the baud lock, `wake()` and `hard_reset()`) and never looked again.

## Decision

`Gnss` (with `guard`, on by default) notes evidence as sentences arrive, only for what the
receiver has acknowledged and not within `GUARD_GRACE_MS` (3 s) of any command:

- a trimmed sentence (GLL, VTG, ZDA) while it is acknowledged off;
- GSV out of step with the acknowledged rate, twice in a row: any GSV at rate 0; a gap under
  `rate - 1` epochs at rate 5; over `2 x rate` at rate 1 or 2; or none for `3 x rate + 2`
  epochs;
- GST missing for more than 5 epochs with a fix while it is acknowledged on;
- a satellite of a constellation that is off (a GSV talker, or a PRN used in GSA) once the set
  was read back "ok";
- a `$PAIR021` version line (the receiver prints it when it starts; we never ask for it),
  except within 10 s of a restart we caused (`$PAIR066`, `$PAIR004`-`007`, the hard reset).

`run()` calls `guard_step()` once a second. Any evidence forgets every output rate and
re-checks the constellations: the trim, GSV and GST commands go out again and `$PAIR067` is
read (a `$PAIR066`, which restarts the receiver, only when it reports another set). One event
log line per correction, e.g. `gnss: receiver output differs (restart banner, GLL, VTG, ZDA
on): configuration sent again (1 in the last hour)`.

Rate limit: corrections are counted over the last hour; the n-th one waits `GUARD_GAP_MS[n]`
after the one before (0, 10, 30, 60, 120, 300 s), and after `GUARD_CAP` (6) there are none
until an hour after the first, with one log line when the cap is reached. Evidence that comes
during a wait is kept and acted on when the wait ends. Each correction sends at most the five
rate commands and one query (three tries each without an ack), so a receiver that ignores
the commands costs at most about 6 x 18 commands an hour.

## Why

Watching the output catches every restart and every change made behind the driver's back
without knowing its cause, at the cost of a few comparisons per sentence (no allocation).
Re-sending all of the configuration, rather than the one item that was seen, puts a restart
right in one correction: GLL comes back within a second of a restart, a missing GST only after
five epochs. The grace keeps the last sentences of an old rate from counting as evidence. The
back-off and cap keep a receiver that acknowledges but ignores a command from causing a storm.

## Consequences

- A sky view shown while GSV is at 0 is not evidence: the acknowledged rate is the reference,
  and `apply_gsv_rate()` moves it to 1 within a second.
- After an own constellation change the `$PAIR021` line is not counted; if the receiver also
  lost its rates there, the census still finds it.
- Results on the C706 are in docs/design/gnss-view.md, "Seen on the C706 (trim and check)".
