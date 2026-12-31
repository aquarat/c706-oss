# Native crashes: a panic record in RTC memory, written to the crash ring at the next boot

- Status: accepted
- Decided by: agent (crash-log session)
- Date: 2026-12-28

## Context

The crash ring (261228-100016-24-crash-log-ring.md) recorded a panic only as `reset: panic`
on the next boot: no exception cause, PC, backtrace or task. The IDF prints all of that to
the USB console, which nobody reads on a ride.

Prior art: the rowing computer (rowing-computer, firmware tree before d2a3dc6e) never captured
native crashes. Its D140 added `rcsys.reset_reason()` (raw `esp_reset_reason()`; copied here as
`c706sys.reset_reason()`) and a checksummed breadcrumb in `machine.RTC().memory()` rewritten
every 3 s. It rejected a core dump because its table had no `coredump` partition, and it named
"wrap the panic handler, save EXCCAUSE and PC into RTC_NOINIT" as the next step. That step was
never built. Its crash log also showed two lessons: log the traceback of every task death
(D076: one read of the log found a device-only bug), and thin repeated messages (identical
CLOCK-DISCIPLINED lines filled its Android twin's 2026-11 log). The ring here already
rate-limits.

Options:

1. **IDF core dump to the vendor's 64 KB `coredump` partition, ELF format.**
   `esp_core_dump_get_summary()` exists only in `core_dump_elf.c`: the binary format has no
   summary. An ELF dump holds a TCB and the used stack of every task: `mp_task` alone may use
   most of its 16 KB stack, plus NimBLE, the controller, IPC, timer, idle and any `_thread`
   tasks. That probably fits in 64 KB, but not with DRAM capture. It is not verified for this
   image. Costs: an erase and write of up to 64 KB from the panic handler, while a battery
   brown-out may be the cause; the core dump component in the image; and the partition can no
   longer be the crash ring's fallback, so the fallback would need a new home.
2. **A compact record in RTC slow memory**, captured by a panic hook. Nothing is written to
   flash at panic time. It survives panic, watchdog and software resets, but not power loss.

## Decision

Option 2, as the rowing computer planned.

- **Capture:** `firmware/cmodules/c706sys/mod_c706sys.c`, a 312-byte `RTC_NOINIT_ATTR` record
  with magic, version and CRC-32. MicroPython already wraps `esp_panic_handler`, and a symbol
  can be wrapped once, so the hooks are `-Wl,--wrap` of:
  - `panicHandler` and `xt_unhandled_exception`, the IDF's panic entry points. These run in
    IRAM and may run before the cache is re-enabled. They take only the exception frame
    registers: PC, EXCCAUSE, EXCVADDR, SP, core, and whether the cause is a PANIC_RSN_
    pseudo-cause or an abort. Only the first core to enter is recorded; for an interrupt
    watchdog, that is the offending core.
  - `esp_panic_handler_feed_wdts`, the first call in MicroPython's wrapper, made after the
    IDF re-enabled the cache. It adds up to 32 backtrace PCs (the same walk the console
    prints), the task names on both cores, the abort / assert / stack-overflow text,
    esp_timer uptime and the first 8 bytes of the ELF SHA-256.
- **Readout:** `crashlog.boot()` (called from `c706.main.device_main` after the eMMC mount)
  reads `c706sys.crash_read()`. It writes one `panic` record in place of the `reset` record,
  then calls `c706sys.crash_clear()`. On the RAM store it does not clear: the record waits
  for a boot that has storage. The record holds the reset cause, the parsed fields, the
  crashed boot's number, the previous heartbeat, and the running firmware's id (`app`,
  `mpy`, `elf`), with `elf_match`.
- **Crash loop:** when `c706_boot` gives up on the app (MAX_FAILS) or powers off from the
  crash-loop REPL, `crashlog.note_fallback()` writes a note. It goes to the open log, or else
  to the coredump-partition ring, and a waiting panic record goes with it. The eMMC is not
  mounted there, because the crash may be in that driver. The next boot on the eMMC imports
  coredump-ring records it has not seen (`[flash]` prefix, at most 8).
- **The `coredump` partition stays the crash ring's fallback.** No IDF core dump is configured
  (`CONFIG_ESP_COREDUMP_ENABLE_TO_NONE`), so nothing else writes it.
- **Test hook:** `c706sys.crash_test(kind, 0xC706)` crashes on purpose from the REPL. Kinds:
  abort, assert, load, store, divzero, intwdt, stack. The firmware never calls it.

## Why

What failed on the rowing computer was unattributable resets, not a missing full memory image.
PC, cause, backtrace, task and abort text decode with addr2line against the ELF named by its
SHA. The record costs no flash wear and no time in the panic handler. Stage 1 also works when
the cache is off. It keeps the coredump partition free as the no-card fallback.

## Consequences

- A crash during a power loss, and any crash followed by power loss before the next start
  (a crash-loop power-off is handled above), leaves only what the ring's heartbeat had.
- Only the faulting task's stack is walked. Other tasks' stacks and the heap are not captured.
  A task-watchdog record names the task that was running, not necessarily the one that
  starved.
- The new `RTC_NOINIT` variable moves MicroPython's `RTC().memory()` (c706_boot's state) to
  another address. The first boot after flashing this image starts with a fresh boot count
  and flags.
- If panics turn out to need more than this, enable an ELF core dump in a new record. The crash
  ring's flash fallback would then have to move.
