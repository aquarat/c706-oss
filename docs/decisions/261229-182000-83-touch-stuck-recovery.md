# Touch: "nothing new" is not a fault; a stuck controller gets the vendor's panel reset

- Status: accepted
- Decided by: agent (integration session), after the owner found touch dead on 2026-12-29
- Date: 2026-12-29

## Context

After the integration build was flashed, the owner reported touch did not work. The console
showed `touch: 57 bad polls` exactly every 2.2 s, i.e. the AXS15231 never answered 0x05 (record
pending). After a normal restart touch worked, and the same line still appeared, irregularly,
every 2 to 4 s. Measured on the owner's C706 (2026-12-29): an idle controller answers 0x00 on
most polls and 0x05 for an idle record 5 to 8 times per 5 s; the speaker codec at 0x18 on the
same bus (chip id 83 11, read on hardware) does not disturb it. The driver counted 0x00 as a
failed poll, so at the UI's 33 ms poll (faster since decision 261228-235951-45) a quiet stretch
of about 2 s looked like an ESD event, and nothing acted on real ones (`on_esd=None`).

## Decision

- A poll fails only on a bus error or a status other than 0x00 / 0x05; more than 56 failures in
  a row stay an ESD event, as in c606-oss.
- No 0x05 for `STUCK_MS` (10 s, against ~0.65 s idle gaps, seen up to ~2 s) is a stuck event.
- Both set `hal.touch.fault`; `c706.main.touch_recover_task` then does what the vendor does
  after an ESD event: panel and touch reset through the nRF (E2 02 09, 150 ms), `lcd.init()`,
  touch init, full redraw. At most one reset per 60 s and five per boot; after that faults are
  only logged.

## Why

A dead touch screen until the next restart is worse than a blank frame of a few hundred ms.
Time, not poll count, is what the controller's idle cadence defines, so the check no longer
depends on the poll rate. The rate limit keeps a controller that is truly gone from blanking the
panel every few seconds.

## Consequences

The "bad polls" console line now means real errors. A stuck controller is in the console, the
event log and the crash log (`touch controller reset N`). Untested on hardware: whether the reset
brings a stuck controller back (the vendor relies on it).
