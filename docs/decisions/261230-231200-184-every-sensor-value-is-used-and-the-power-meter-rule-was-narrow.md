# Every value a sensor sends is used; "don't change the way the power meter behaves" was about one thing

- Status: accepted
- Decided by: owner
- Date: 2026-12-30

## Context

Review finding 22d (`docs/reviews/261230-external-review-triage.md`): an ANT+ power meter that
sends only crank-torque pages (0x12) reported no cadence, though the page carries one. The
finding was left open as the owner's because of an earlier sentence of the owner's, "Don't
change the way the power meter behaves". Several agents since took that sentence as a freeze
on everything a power meter does: decision 261230-182300-163 ("stands for a single meter"),
the readiness review `docs/reviews/261230-fable-review.md` (the owner rules and open
question 1) and the triage (22d, 22d', the step 8 and the fix lists).

Asked today, the owner: "I don't remember that rule... If a sensor emits multiple values then
they should all be used where reasonable (reasonable here implies some order of precedence or
averaging when multiple sensors with the same data are present)."

## Decision

- **Scope of the earlier sentence.** "Don't change the way the power meter behaves" was said
  about one thing only: negative power shown on the power bar at the bottom of the screen,
  which the owner called "just a discussion point". It is not a rule about power meters in
  general, and nothing about decoding, cadence, priorities or a single meter's values follows
  from it.
- **The general rule.** Every value a sensor sends is used where that is reasonable: where the
  firmware has a channel for the quantity, the value is decoded and published. When several
  sensors give the same quantity, an order of precedence decides which is shown, or an
  average where that is clearly better.
- **The precedence** is decision 261230-182300-163's, kept: the kind of sensor ranks before the
  radio (a dedicated cadence or speed sensor beats a value a power meter or an e-bike derives),
  then ANT+ before BLE, then the source that has the channel keeps it. Where a new kind of
  source joins a channel, it gets a place in that order (decision 261230-231300-185 for an
  FE-C trainer).

## Why

The owner's words. A value the sensor sends and the firmware drops is a number the rider does
not see for no reason the rider chose; the precedence rule already settles which of two
sources is shown.

## Consequences

- Review finding 22d is fixed and the decoders were swept for other dropped values (decision
  261230-231300-185). Finding 22d' needs data, not a ruling (decision 261230-231400-186).
- The records and review rows that read the sentence broadly carry a note pointing here:
  decision 261230-182300-163 (its Status line), `docs/reviews/261230-fable-review.md` (the
  owner rules paragraph and open question 1) and `docs/reviews/261230-external-review-triage.md`
  (step 8, the fix lists, rows 22d and 22d', group 16). Their other content stands: 163's
  precedence and its proof that one meter of either radio reads the same through the arbiter.
- Negative power on the power bar stays as it is: the owner raised it as a discussion point,
  not as a change.
