# Frozen app with a frozen main.py; ways back to the REPL

- Status: accepted
- Decided by: agent (build/CI)
- Date: 2026-12-27

## Context

The vendor partition table has no `vfs` partition and we do not change it, so there is no
filesystem in flash: no `main.py` to edit or delete, and the whole `src/c706` package is
frozen. A frozen app that fails at import time must not boot-loop (rowing computer: a
CPython-only syntax boot-looped a sealed unit, and its radio could not help).

## Decision

- Frozen `_boot.py` (replaces the port's): no flash mount; the app mounts the eMMC itself.
- Frozen `main.py` calls `c706_boot.start()` (board module, `firmware/boards/MAGENE_C706/modules/`),
  which imports `c706.main` and calls `c706.main.device_main()`.
- Ways back to the REPL:
  1. Ctrl-C during a 1 s window after reset (announced on USB-Serial-JTAG).
  2. `c706_boot.request_repl()` + reset: one-shot REPL boot, for the app's menus or a key
     held at power-on (only the app sees keys, through the nRF).
  3. A start-failure count in RTC memory, raised before the app is imported and cleared by
     `c706_boot.mark_ok()`. After 3 starts without `mark_ok()` (exceptions, panics, watchdog
     resets) the next boot stays in the REPL and clears the count. A Python exception in the
     app prints the traceback and resets (until the count is reached); a crash after 60 s of
     running counts as the first failure.
  4. Soft reset from the raw REPL (mpremote) never runs `main.py`.

## Why

A boot that cannot reach a REPL needs a reflash with esptool, which works on the C706
(USB-Serial-JTAG reset) but loses the eMMC-side context. RTC memory survives software,
panic and watchdog resets and clears at power-on, so a power cycle always retries the app.

## Consequences

- The app must call `c706_boot.mark_ok()` once it is running (requested from the app/device
  owners), and must not use `machine.RTC().memory()` itself.
- Every boot waits 1 s before the app starts.
- Not verified on hardware.
