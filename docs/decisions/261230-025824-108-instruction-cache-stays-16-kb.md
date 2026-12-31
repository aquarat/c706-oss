# The instruction cache stays at 16 KB

- Status: accepted
- Decided by: agent (SoC build-option trial session; the owner approved the trial)
- Date: 2026-12-30

## Context

Review 261229-soc-usage-review S4 (also the battery review's L6 and the performance review's
M5): the ESP32-S3's instruction cache is 16 KB with 32-byte lines
(`CONFIG_ESP32S3_INSTRUCTION_CACHE_16KB`). A 32 KB cache takes the 16 KB of SRAM0 next to it,
so the IRAM code moves into D/IRAM: `esp_idf_size` gives static D/IRAM 173,823 B before and
190,206 B after (+16,383 B), and the internal heap is that much smaller. The owner approved
the trial.

Measured on the C706 (verified on hardware 2026-12-30), firmware 168a50a (the baseline) and
the same tree with only the cache setting changed. The tools and the "heavy state" (both map
packs open, the map page at London z15, a 168 km route loaded, a ride recording) are described
in the review's "Trials of S2 and S4" table, which also has the S2 and S2 + S4 columns. Medians
of 3 or 4 runs:

| | 16 KB (now) | 32 KB |
|---|---|---|
| `tools/dfs_check.py bench`, map raster on core 1 (`map_core0_bench.py`, REPL) | unchanged | unchanged (within 1 %) |
| raster worker while core 1 runs Python (`map_core0_bench.py` core0 case), Trafalgar / Brighton / Edinburgh / Las Palmas | 405 / 332 / 315 / 373 ms | 381 / 312 / 296 / 350 ms |
| in the app: map job, warm (London z15 / Brighton z14 / Edinburgh z15 / Las Palmas z15) | 350 / 265 / 240 / 253 ms | 258 / 187 / 185 / 188 ms |
| in the app: map job, cold (London) | 424 ms | 286 ms |
| app start to first full frame | 1430 ms | 1333 ms |
| page switch, first frame (data page, riding) | 88 ms | 85 ms |
| internal RAM free, first page after start | 89.1 KB | 72.7 KB |
| internal RAM free, heavy state (lowest during the run) | 66.2 KB (63.9) | 49.8 KB (47.5) |
| heavy state, then the Wi-Fi hotspot on: internal free / largest block | 27.2 / 21.5 KB | 10.8 / 5.4 KB |
| a 16 KB `_thread` started with the hotspot on | started | `OSError: can't create thread` |

The cores share the instruction cache. In the REPL benches one core runs one hot loop that
fits in 16 KB, so the size makes no difference. In the app core 0 rasterises while core 1
runs the VM, the UART parsers and BLE, all from flash, and with 16 KB they evict each other.

## Decision

Not adopted. `sdkconfig.board` keeps the IDF default, a 16 KB instruction cache with 32-byte
lines.

## Why

- The gain is real: map jobs 25-30 % shorter in the running app, start-up about 100 ms
  shorter, page-switch frames a few percent shorter.
- The 16 KB comes out of internal RAM, the scarcest memory here. After the map has been used,
  starting the hotspot leaves 10.8 KB free with a 5.4 KB largest block. That is below the crash
  log's 16 KB low-memory line (diag.md). A route sent over the hotspot is converted on a 16 KB
  `_thread` (`c706.main._in_thread`), whose FreeRTOS stack comes from internal RAM, and that
  thread could not be created. With the 16 KB cache the same sequence leaves 27.2 KB (21.5 KB
  largest block) and the thread starts.

## Consequences

- Map renders, start-up and page switches keep today's times (maps.md, "Core-0 raster
  worker").
- Worth trying again once 16 KB or more of internal RAM is freed elsewhere. Both options are
  untested:
  - Python threads with their stacks in PSRAM (`CONFIG_SPIRAM_ALLOW_STACK_EXTERNAL_MEMORY` is
    on; MicroPython's `mp_thread_create_ex` would need a patch, e.g. with
    `xTaskCreatePinnedToCoreWithCaps`).
  - A 32 KB data cache instead of 64 KB, which frees 32 KB. It needs its own trial: the flush
    and the raster write PSRAM through it.
- `tools/app_state_bench.py` (with `tools/repl_run.py --rtc-boot` and `HOTSPOT = True`)
  repeats every measurement above in one run.
