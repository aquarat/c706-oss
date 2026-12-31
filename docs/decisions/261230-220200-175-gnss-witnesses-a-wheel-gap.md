# GNSS is the witness for a wheel-sensor gap when it followed the wheel before it

- Status: accepted
- Decided by: agent (xfail clean-up session; the owner approved fixing the leftover review
  findings and may overrule this)
- Date: 2026-12-30

## Context

Independent review 261230, sens-8, confirmed and left for a decision. Decision
261230-121200-124 keeps the revolution baseline across a silence of up to 64 s, so the
count of a dropout gives its distance. A sensor that restarts inside such a silence (a
battery reseated) with its count near the wrap is read as a count that survived: the ANT+
decoder takes any step under 1,000 revolutions, so up to 2.1 km for an ANT+ speed sensor
(16-bit count; about 1.5 % of restarts in a 4 to 64 s silence) and up to 537 m for a
wheel-torque power meter (8-bit count, every such restart). The test: a speed sensor at
65,236 when the bike stops, silent 40 s, restarted from 0, added 631 m at a standstill
with a fix. Nothing in the sensor's data tells the two apart. GNSS can, but on a trainer by
a window the fix never moves while a healthy sensor's dropouts must keep their distance.

## Decision

- **GNSS is a witness for a wheel gap** when (a) before the gap its speed followed the
  wheel: in a moving second, GNSS speed × time is at least half of the wheel's distance;
  `Ride._witness` adds 1 for such a second (at most 10) and takes 2 for a moving second
  without a fix, without a GNSS speed or with less; a witness needs at least 5; and (b) it
  kept its fix through the whole gap.
- With a witness, **a returning count above twice what GNSS saw of the gap plus 20 m is
  refused** (`ride.wheel_refused` counts it) and the gap's distance is the GNSS distance,
  as decision 124 already does for a count below half of it. What GNSS saw is the larger
  of its position steps (the existing gap distance) and its speed × time.
- Without a witness the count stands, with decision 124's bounds (64 s, 40 m/s).

## Why

- Agreement before the gap is the state the review asked for: it separates a bike ridden
  outdoors (GNSS sees what the wheel sees) from a trainer, rollers or a bike carried
  indoors (the wheel turns and GNSS does not), without knowing which.
- GNSS speed, not only position steps, judges the agreement: Doppler speed is good at
  riding speeds, has no 2 km/h floor and is 0 on a trainer, where positions wander.
- "Twice plus 20 m" leaves a healthy dropout alone: a surviving count is close to what GNSS
  saw (wheel-size errors are a few percent, GNSS distance a few more under trees); a
  restarted count near the wrap is far above it, and at a standstill GNSS saw nothing.
- The witness fades quickly (2 per disagreeing second), so moving the bike onto a trainer
  ends it within a few seconds; it builds slowly (1 a second), so a short agreement by
  chance does not make one.

## Consequences

- A restart near the wrap inside a gap is caught outdoors with a fix, at a standstill or
  while riding: the gap gets the GNSS distance instead of up to 2.1 km.
- Not caught: a restart in a gap without a fix (a tunnel), on a trainer, or one that adds
  less than twice GNSS's distance plus 20 m (a restart within a few revolutions of the
  wrap, or a short count over a long ride gap); decision 124's 40 m/s bound remains.
- A real count far above GNSS with a witness (a wheel size set to twice the real one, a
  GNSS that lost the bike's movement but not its fix) gives the GNSS distance for that gap.
- Tests: `tests/test_ride_wheel_restart.py` and sens-8's test in
  `tests/test_fable_review_sens.py`. Untested on the C706 and with a real restarting sensor.
