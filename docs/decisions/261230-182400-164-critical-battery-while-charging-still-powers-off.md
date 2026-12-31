# At or below 5 % the unit powers off even while charging

- Status: accepted
- Decided by: owner
- Date: 2026-12-30

## Context

Decision 261230-135200-144 (charging while riding stays possible) listed, as kept and
reported to the owner: the critical-battery shutdown (decision 261228-212656-42) saves the
ride and powers off when the gauge is at or below 5 % (or 3,100 mV) for 30 s, unless a supply
is confirmed with a voltage that is not falling. A power bank or a plain charger is confirmed
only by a rising voltage (8 mV, about 40 s at the rate the nRF's filter allows) or by
4,250 mV, so one plugged in at 5 % or below can come too late: the unit powers off 31 s into
a ride although it is charging. The independent review of 2026-12-30 reproduced it as
finding sens-7 and asked the owner whether it is wanted (its question 2).

## Decision

Owner: "If it's below 5% and charging it should turn off because the charger might not be
fast enough to charge the device."

- **The behaviour is wanted and stays.** No code change.
- **sens-7 is closed by this decision**, not by a fix. It is not a defect: nobody should
  make the shutdown wait for a charger at or below 5 %.

## Why

A charger that delivers less than the unit draws does not stop the battery from running
out; powering off with the ride saved while there is still charge to do it is the safe
outcome. The unit can be switched on again once it has charged.

## Consequences

- Decision 261230-135200-144 stands as written; its "Kept as they are" item on the critical
  shutdown is now an owner decision. Decision 261228-212656-42 is unchanged.
- docs/design/power.md ("Charger start") and docs/reviews/261230-fable-review.md (sens-7,
  question 2) say so.
- A rider who plugs a power bank in at 5 % or below loses the unit for the time it takes to
  charge above the threshold; the ride up to that point is saved and can be merged with the
  ride that follows (261230-135000-142).
