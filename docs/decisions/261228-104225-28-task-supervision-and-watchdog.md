# Supervised tasks, a progress-fed watchdog and a crash-loop power-off

- Status: accepted
- Decided by: agent (robustness fix round)
- Date: 2026-12-28

## Context

Review 261228-performance H4: no task caught exceptions, so one exception stopped keys and
ANT+ (nRF reader), position (GNSS) or reset the unit (UI task, through c706_boot), and the
reset then ran the slow FIT repair before the first screen (H1). QEMU (decision
261228-103521-23) showed a hang in C (the i80 driver's busy wait) leaves the unit stuck for
good: no watchdog watches anything. machine.WDT cannot be disarmed once armed, and c706_boot
falls back to the REPL after a crash loop, where a unit in a bag would drain its battery.

## Decision

- `c706.main.Supervisor` runs every long-running task (nrf reader, ant, gnss, sensors, ui,
  stats): an exception is printed and written to the crash log, then the task starts again
  after 0.1, 0.2, 0.5, 1, 2, then 5 s (reset after a minute without failure). MemoryError runs
  `gc.collect()` first. The UI task restarts with a full redraw; from its second failure in a
  row popups, banner and menus are closed, from the fourth the first page is shown. It never
  resets the unit.
- Device only: `c706_boot.arm_watchdog(30000)` once `hal.start()` returned; `main.Watchdog`
  feeds it every 2 s only when the UI produced a frame since the last check (or is in a
  supervised back-off). A blocked loop, a stuck C call or a UI task stuck in an await resets
  the unit; the crash log shows `task_watchdog` on the next boot.
- Whenever c706_boot returns to the REPL with the watchdog armed, a `machine.Timer(3)` feeds
  it every 5 s ("parked"): an idle or busy REPL session is not reset, a C hang still is.
- After a crash loop (MAX_FAILS starts without `mark_ok()`), the REPL powers the unit off
  through the nRF after 10 minutes (`LOOP_REPL_MIN`) unless a USB host is sending frames
  (`c706sys.usb_host()`); unplugging restarts the countdown; `c706_boot.stay()` cancels it;
  deep sleep if the nRF does not cut the power.
- `mark_ok()` needs a full render on a display that came up (`hal.display.ready`).
- A failed `hal.start()` is recorded and the display retried at 5, 20, 60, 300, 300 s; the nRF
  handshake backs off from 1 s to 30 s after ten unanswered tries.

## Why

Restarting a task keeps the ride recording and the other drivers alive, which a reset does
not, and costs nothing when nothing fails. Feeding on frames rather than on a timer makes the
watchdog see the failures a timer would hide. 30 s leaves room for the longest expected
blocking work (a city map redraw is about 0.3 s, a FIT repair now runs in a thread). Parking
by feeding is the only way to make machine.WDT harmless in the REPL.

## Consequences

- A UI that fails on every frame keeps restarting (5 s apart) without a reset; the rider sees
  a frozen or partial screen while the ride records. The crash log shows it.
- An LCD transfer timeout now marks the bus dead (`lcd.flush` raises from then on) instead of
  hanging later; the display stays dark until a reset. Open: whether to reset the unit then.
- The watchdog cannot be tested in QEMU (qemu.md); the timer and power-off are tested with
  stand-ins only.
- Open owner question: the 10-minute crash-loop REPL timeout and the power-off.
