# Code and read-only data stay in flash, not copied to PSRAM

- Status: accepted
- Decided by: agent (SoC build-option trial session; the owner approved the trial "so long as
  we have ample spare" PSRAM)
- Date: 2026-12-30

## Context

Review 261229-soc-usage-review S2: code and read-only data run from DIO 80 MHz flash through
the caches. IDF 5.4.2 can copy both into octal PSRAM at start-up and run them from there:
`CONFIG_SPIRAM_XIP_FROM_PSRAM`, which selects `CONFIG_SPIRAM_FETCH_INSTRUCTIONS` and
`CONFIG_SPIRAM_RODATA` (`esp_psram/esp32s3/Kconfig.spiram`). The owner's condition was ample
spare PSRAM. The bar set for the trial: at least 1 MB of PSRAM still free in the running app
with every map pack open, the map page on a dense city view (London z15), a route loaded and a
ride recording (the "heavy state").

Measured on the C706 (verified on hardware 2026-12-30), firmware 168a50a (the baseline) and
the same tree with only these options changed. Tools and method are in the review's "Trials of
S2 and S4" table, which also has the S4 and S2 + S4 columns. Medians of 3 or 4 runs:

| | from flash (now) | from PSRAM |
|---|---|---|
| image `.text` + `.rodata` (`esp_idf_size`) | 1,317,144 + 1,636,028 B | same, copied in 64 KB pages |
| PSRAM free, first page after start | 7.55 MB | 4.54 MB (-3.01 MB) |
| **PSRAM free, heavy state (`c7rt.heap()`)** | **3.37 MB** | **0.36 MB** |
| GC heap in the heavy state: total / free inside it | 2.05 / 1.49 MB | 2.05 / 1.49 MB |
| reset to the app's timer start (ROM, vendor bootloader, the copy) | 1235 ms | 1397 ms |
| app start to first full frame | 1430 ms | 1177 ms |
| in the app: map job, warm (London z15 / Brighton z14 / Edinburgh z15 / Las Palmas z15) | 350 / 265 / 240 / 253 ms | 266 / 208 / 188 / 193 ms |
| page switch, first frame (data page, riding) | 88 ms | 78 ms |
| `tools/dfs_check.py bench`, map raster on core 1 (REPL) | | unchanged (within 1 %) |
| internal RAM free, heavy state | 66.2 KB | 65.2 KB |

Stable in every run: touch found, nRF link up with no CRC errors, BLE active, no tracebacks.
In one of four runs the first map page entry (opening the packs) took 2.95 s instead of
1.0-1.1 s; not investigated.

## Decision

Not adopted. Code and read-only data keep running from flash. With S4 (decision
261230-025824-108) not adopted either, `sdkconfig.board` does not change.

## Why

- The heavy state leaves 0.36 MB of PSRAM to the allocator, against the 1 MB bar. Surfaces,
  `c7rt.Buffer` arenas, Wi-Fi and lwIP buffers and a third map pack's directory (up to 1 MB,
  `maps/pack.py`) are allocated there. The 1.49 MB free inside the GC heap is usable only by
  Python objects: the heap grows in doubling steps (`gc_try_add_heap`) and gives an area back
  only when nothing in it is left.
- The gain is similar to the 32 KB instruction cache's (map jobs about 25 % shorter in the
  app, start-up about 100 ms shorter in all, page-switch frames 11-17 % shorter), and S2 + S4
  together is little better than either alone (warm London job 243 ms).

## Consequences

- PSRAM free in the heavy state stays 3.37 MB.
- Flash writes (NVS bond saves, efficiency review E11) still stall the caches.
- Revisit if the PSRAM budget changes, e.g. a smaller GC heap growth step, or packs that
  need less directory memory. `tools/app_state_bench.py` repeats the measurement.
