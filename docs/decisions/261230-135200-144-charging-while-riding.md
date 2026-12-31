# Charging while riding stays possible: no charge mode

- Status: accepted (the critical-battery shutdown listed under "Kept as they are" is confirmed by the owner: 261230-182400-164-critical-battery-while-charging-still-powers-off.md)
- Decided by: owner
- Date: 2026-12-30

## Context

External review 30a: after a start caused by plugging in a charger (nRF power-on reason 4,
state 3) the stock nRF is expected to cut the supply the moment the cable is pulled. The
design in power.md ("Charger start") answered with a *charge mode*: a charge screen on reason
4, no sensors, no recorder and no ride until the rider holds A. It was designed and not built,
waiting for the bench and for the owner's choice whether riding on a power bank is allowed.

## Decision

Owner: "There's a scenario where a cyclist doing a long ride might want to charge the device
while cycling."

- A ride is never refused, stopped or discouraged because the unit was started by a charger,
  is on a charger or power bank, or has a cable plugged in.
- **The charge mode is not built.** Items 2 to 4 of the design (charge screen, no ride in
  state 3, leaving it with a hold of A) are withdrawn.
- **Kept:** `App.charge_started()` and the ride file synced every 2 s instead of 10 while the
  unit runs from a charger start (`recorder.CHARGE_SYNC_S`), so a pulled cable costs at most
  2 s of the ride; the start-up repair finishes the file, and the rider can merge it with the
  ride that follows (261230-135000-142).

## Why

A power bank on a long ride is a normal way to use the unit. A cut supply is then a risk to
limit (little lost, the rest recovered and mergeable), not a reason to forbid the ride.

## Consequences

- Checked in the code (2026-12-30): nothing refuses or pauses a ride for a charger or a cable.
  The idle power-off never runs while a ride is on (running, paused or auto-paused), and a
  confirmed supply only holds it back; backlight and sounds do not depend on the supply
  (only the low-battery banner and its cue are silenced while one is confirmed); sensors,
  GNSS, ANT+, the recorder and auto-pause have no such condition; the eMMC is unmounted only
  at power-off (there is no USB mass storage).
- Kept as they are, and reported to the owner because they touch this case:
  - The critical-battery shutdown (decision 261228-212656-42) saves the ride and powers off
    when the gauge is at or below 5 % (or 3,100 mV) for 30 s, unless a supply is confirmed
    with a voltage that is not falling. A power bank is confirmed only by a rising voltage
    (8 mV, which the nRF's filter needs about 40 s for) or by 4,250 mV; a bank plugged in at
    5 % or below may therefore come too late.
  - Ctrl-C from a computer on the USB console still stops the app for the REPL during a ride
    (the `C706:REPL` and `C706:DIAG` commands and the menu entries refuse while a ride is on).
  - What the nRF does in state 3 on this unit (GNSS rail, sensors, a hold of A that resets
    the panel under the running app) is still unverified: the bench steps in power.md stay,
    now to learn what a ride started that way lacks, not to gate it.
