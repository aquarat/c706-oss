# Standalone self-test and captures, files off the device over the raw REPL

- Status: accepted
- Decided by: agent (bring-up toolkit session)
- Date: 2026-12-28

## Context

When the C706 arrives the owner should learn within minutes what works, without debugging on
the bike. The self-test has to exercise every peripheral the HAL uses even when some of them
are broken, ask the owner about things only eyes can judge, and get its results and raw
captures to the computer. The firmware has no USB mass storage (decision 261227-232029-10:
USB-Serial-JTAG console, `MICROPY_HW_ENABLE_USBDEV 0`).

## Decision

- `c706.diag` runs without the app, on its own drivers: NrfLink, Gnss and an AntManager with no
  storage root, over pass-through taps of the HAL streams. On the device it builds the HAL part
  by part (`DiagHAL`), so one failing part does not stop the rest.
- Each step runs under its own `asyncio.wait_for` limit. For a step blocked in C, a breadcrumb
  file before each step makes the next run skip the step that never finished.
- Visual checks are yes / no questions: key A / key B, or y / n typed on the computer.
- Results: a JSON report on the eMMC and printed on one marked line; a host-side summary maps
  the facts to the claims in docs/hardware/c706.md.
- Files leave the device through the MicroPython raw REPL on the USB-Serial-JTAG port (base64
  pieces with a SHA-256 check), as mpremote does. No USB mass storage.
- Everything also runs in the simulator against the emulators, with an emulated owner.

## Why

The app's own startup ties drivers to the UI and to the owner's sensor list; a standalone rig
can fail per part, never touches the owner's pairings, and is the same code in the simulator.
The raw REPL needs nothing new in the firmware build; MSC would need TinyUSB, the PHY mux
handling c606-oss describes and a build change.

## Consequences

- A clean REPL first: Ctrl-C, then `c706_boot.request_repl()` and a reset (the host tool does
  it).
- File transfer is slower than MSC (base64 at REPL speed); captures are capped at 1 to 4 MB.
- The boot option, a power-on key and a menu entry need hooks in files other owners hold
  (docs/design/diag.md, "Hook points").
