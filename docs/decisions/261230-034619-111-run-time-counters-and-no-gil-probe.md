# The running app is measured with its own counters; benches run no sleeping Python thread

- Status: accepted
- Decided by: agent (gnss-stall session)
- Date: 2026-12-30

## Context

The core-0 map worker session measured, with `tools/map_core0_app_bench.py`, the GNSS parser
taking 7.8 s of the first 16 s after start (up to 0.72 s for one 256-byte read) and the asyncio
loop late by 0.5-0.9 s at the median (performance review L2, maps.md "Core-0 raster
worker"). That bench starts the app from the REPL, wraps every task and the parsers, and runs
a Python thread that sleeps 10 ms at a time to measure GIL latency.

Measured on the C706 (verified on hardware 2026-12-30, firmware e384b45, REPL start, map
page, pieces switched on one at a time; `c706.diag.perf` counters):

| | parser, % of a core | longest read | loop late, median | loop late, max |
|---|---|---|---|---|
| normal boot (no REPL, no bench) | 6.2 | 8-46 ms | 5 ms | 25-62 ms |
| REPL start, nothing added | 6.0 | 8-16 ms | 4-5 ms | 31-57 ms |
| + the task and parser wrappers | 7.9 | 39 ms | 8 ms | 82 ms |
| + the position-put wrapper only | 5.7-6.8 | 8-44 ms | 4-5 ms | 34-46 ms |
| + the 10 ms GIL probe thread only | 77-81 | 660-780 ms | 430-630 ms | 700-1420 ms |

In the REPL with no app, the same NMEA took 10.3 ms per 256 bytes alone, 588 ms (worst
1.03 s) with a thread looping on `time.sleep_ms(10)`, 12.7 ms with `sleep_ms(25)`, 9.6 ms with
`sleep_ms(100)` and 14.7 ms with a CPU-bound thread. The cause is in the port:
`mp_hal_delay_ms` ends every sleep with `mp_hal_delay_us`, a busy wait of up to one FreeRTOS
tick (10 ms with `CONFIG_FREERTOS_HZ=100`) that holds the GIL. A thread sleeping 10 ms at a
time therefore holds the GIL almost all the time.

## Decision

- The app keeps run-time counters (`c706.diag.perf`): the GNSS and nRF readers' parse time
  always (two `ticks_us()` per read and per NMEA line), a 10 ms asyncio lateness probe only
  after a host has asked. `C706:PERF` on the USB console prints them; `tools/perf_watch.py`
  resets the unit, lets it boot as on a ride and collects them. This is how the running app
  is measured.
- `tools/map_core0_app_bench.py` starts its GIL probe thread only with `BENCH_GIL_PROBE = True`.
  Numbers taken with it on are not the app's; the in-app numbers of 2026-12-30 in maps.md and
  performance review H5 / L2 were.
- App code does not call `time.sleep_ms()` / `compat.sleep_ms()` in a loop on a Python
  thread; a worker thread waits on something that releases the GIL, or returns to asyncio.

## Consequences

- There was no GNSS stall in a normal boot; decision 261230-034619-110 still halves the
  parser's share.
- A CPU-bound Python thread (ride repair at start-up, route loading) still costs the asyncio
  loop about 40 % while it runs (14.7 against 10.3 ms above); not changed here.
- Raising `CONFIG_FREERTOS_HZ` would shorten the busy wait but changes every tick-based
  timeout in the IDF and the nRF and BLE timing; not tried.
