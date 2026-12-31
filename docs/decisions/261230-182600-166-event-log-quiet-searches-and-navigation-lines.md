# Event log: a search that keeps failing is one line an hour, and navigation writes its state changes

- Status: accepted
- Decided by: owner's coordinator session (the two requests, from the event log of the owner's test ride); agent (e-bike and ride types session, with a sub-agent for the navigation lines) for the rules
- Date: 2026-12-30

## Context

The event log of the owner's test ride (decision 261229-150311-60):

- With no sensors nearby, each of five ANT+ channels wrote "ant: open <kind> <number>" and
  "ant: <kind> channel ended (status 4), opening again in 60 s" every cycle: 6,948 lines in
  a few hours, which pushed the ride's own lines towards the log's rotation. The log's
  repeat rule (three lines of a shape per minute) does not catch a line a minute. The
  phone's "connected" lines repeat in the same way.
- The ride had a destination, guidance and several re-routes; the log showed only "ride:
  started" and "ride: ended".

## Decision

**Lines that repeat while nothing changes** (`c706.logfold.Fold`):

- The first line and every change of state are logged; repeats are counted, and one line
  per hour says how many were left out ("[59 more like this in the last 60 min]").
- **ANT+ channels:** a state change is an open after pairing or after the nRF closed its
  channels, connected, lost, closed, forgotten. A search that ends without the sensor logs
  its first end, then one line an hour; the reopen after each end is not logged. Heard
  again: "connected (after N searches that ended without it)".
- **The phone link:** "connected", "disconnected" and the advertising lines pass four times
  an hour per kind; the kind includes bonded, encrypted and the reason for the end, so a
  link that differs is logged. Refusals, pairing, recoveries and errors are never folded.

**Navigation** (`c706.route.navlog`, attached by `main` when the event log is open):

- One "nav: ..." line per state change, at the level of the ride's lines: a destination by
  its source (long tap, phone, recent places, back to start, a kept destination continued),
  a kept destination offered or dropped, waiting for a fix, a search started and finished
  (duration in ms, nodes settled, kilobytes of the search block used, the route's length in
  whole km) or failed or refused with its reason, a preview ready, Go, Cancel (by the rider
  or the phone), an off-route episode's start and end, each re-route (duration, outcome,
  the back-off), arrival.
- **No position and no place name**: fixed words, counters, the failure titles the rider
  sees, and a length in whole kilometres.
- **Bounded:** 200 lines since the start or the last ride start, whichever is later; then
  one line says no more are logged until the next ride starts, and that start says how many
  were left out. A found re-route is one line; each event has its own wording, so the log's
  shape rule folds only an event that itself repeats.
- The navigation core calls the log through one hook (`Guide._note`) and its listener list,
  both wrapped: a log that raises leaves guidance working.
- **The `nav.*` link behaviour is unchanged** (replies, events, timing).

Also, with the ride types: "ride: started (type road)" and "ride: type emtb, set by a paired
ANT+ sensor (device type 20)" / "... set by the rider". A sensor is named by its radio and
ANT+ device type, never by its device number or address.

## Why

- The log is for finding what happened on a ride: lines that say "still nothing" every
  minute bury it and, at 512 KB per file, can rotate it away.
- Folding at the source keeps the meaning (which sensor, how often) that a rule on text
  shapes cannot know, and leaves every other line of the log alone.
- Positions and destinations are personal data; the log is downloaded and passed on.

## Consequences

- Five absent ANT+ sensors cost about ten lines an hour instead of about six hundred.
- A phone that reconnects every few minutes shows up to four connects an hour and a count.
- Not logged: the end of an imported route (it comes from the route manager, not the
  navigation core); who pressed Go is inferred from whether a preview was offered.
- Tested: `tests/test_logfold.py`, `tests/test_navlog.py`, `tests/mpy/test_nav_flow.py`.
  Untested on the C706.
