# SoC feature use and CPU frequency scaling: review of `integration` at efa2459

Reviewer: review-soc (agent), 2026-12-29. Read-only review, plus one new measurement tool
(`tools/dfs_check.py`, with tests). Nothing here has run on a C706. Each device time or current
below is marked as an estimate, a datasheet figure or a source reading.

## Status (2026-12-30)

- **S1 was tried on the C706 and rejected; the pixel clock stays 20 MHz** (verified on hardware
  2026-12-30, owner watching). A trial build (branch `screen-clock`, `lcd.set_pclk` before
  `lcd.init()`, one fresh boot per clock; not merged) asked for 26.7, 32, 40 and 53.3 MHz.
  From PLL_F160M the driver gave about 40 MHz for the first three and about 80 MHz for the last
  (full-screen flush 16.85 ms at 20 MHz, 9.17 ms at the "26.7 / 32 / 40" settings, 5.44 ms at
  "53.3"). None of them displayed correctly: every other line shifted sideways, doubled text,
  wrong colours in the bars and ramps. A true 24-30 MHz (a 240 MHz source) was not tried: it
  would save at most 3-4 ms a full frame with little margin to the clock that fails.
  Rebuilding the panel IO at run time (`esp_lcd_panel_io_del` + a new IO) left the panel
  showing nothing new, so a clock can only be set before `lcd.init()`.
- **S2 and S4 were tried on the C706. Neither was adopted:** decisions 261230-025824-108 (the
  instruction cache stays 16 KB) and 261230-025824-109 (code stays in flash). Measurements
  below. `sdkconfig.board` is unchanged.
- **Measurement plan step 1 was run** (`tools/dfs_check.py bench`, verified on hardware
  2026-12-30). 240/80 is within 0.3 % of 240/240 on the Python loop, the loop after a sleep,
  fill, blend, blit and polyline. The 80/80 loop is 3.01 × slower, so the setting takes
  effect. The exception is `lcd.flush`, 9 % slower at 240/80: 16.7 → 18.3 ms for a full
  screen, 1.12 → 1.22 ms for a cell. Most likely the CPU idles between bands and drops to
  80 MHz, and the band copy that follows starts at the lower clock (not checked). That costs under 2 ms a frame. It is not a
  reason to drop scaling, but it is above the plan's ±5 %.
- S1, S3, S5 and steps 2-5 of the plan are still open.

### Trials of S2 and S4

On the owner's C706 (verified on hardware 2026-12-30): firmware 168a50a (baseline, image
SHA-256 fb545326…08bf) and three builds of the same tree that differ only in
`sdkconfig.board`. Bench conditions: the owner's desk, the phone bonded and reconnecting every
few seconds, the ANT+ sensors absent, GNSS indoors. Medians of 3 or 4 runs (the dfs and raster
benches once each: they repeat inside).

- **App benches:** `tools/app_state_bench.py` through `tools/repl_run.py --rtc-boot`. It
  starts the app from a fresh boot and swipes through every page.
- **"Heavy state":** both map packs open (`gb`, `es-canarias`), the map page at London z15,
  a 168 km route of 4227 points loaded, and a ride recording.
- **RAM:** from `c7rt.heap()`. PSRAM free is what the IDF allocator still has. The GC heap
  totals come from `micropython.mem_info()`.

| | baseline | S4: 32 KB I-cache | S2: XIP from PSRAM | S4 + S2 |
|---|---|---|---|---|
| `dfs_check` 240/80: loop / fill / blend / blit / polyline (µs) | 49591 / 5904 / 10744 / 20178 / 14580 | 49589 / 5845 / 10756 / 20211 / 14546 | 49585 / 5822 / 10727 / 20185 / 14504 | 49588 / 5804 / 10723 / 20181 / 14423 |
| `dfs_check` full flush 240/240 / 240/80 (ms) | 16.70 / 18.31 | 16.70 / 18.32 | 16.70 / 18.33 | 16.69 / 18.32 |
| raster on core 1, REPL (`map_core0_bench`): Trafalgar / Brighton / Edinburgh / Las Palmas (ms) | 355 / 290 / 274 / 326 | 354 / 289 / 273 / 325 | 354 / 289 / 273 / 324 | 353 / 288 / 272 / 324 |
| raster worker, core 1 polling in Python (ms) | 405 / 332 / 315 / 373 | 381 / 312 / 296 / 350 | 410 / 340 / 318 / 378 | 379 / 310 / 294 / 348 |
| app: map job, warm: London z15 / Brighton z14 / Edinburgh z15 / Las Palmas z15 (ms) | 350 / 265 / 240 / 253 | 258 / 187 / 185 / 188 | 266 / 208 / 188 / 193 | 243 / 179 / 177 / 177 |
| app: map job, cold, London (ms) | 424 | 286 | 294 | 268 |
| app: London redrawn until shown (ms) | 425 | 326 | 380 | 354 |
| reset to the app's esp_timer start (ms) | 1235 | 1231 | 1397 | 1401 |
| app start to first full frame (ms) | 1430 | 1333 | 1177 | 1366 |
| page switch, first frame: data / music page, before the map (ms) | 49 / 41 | 46 / 37 | 41 / 35 | 40 / 34 |
| page switch, first frame, riding: data / map page (ms) | 88 / 72 | 85 / 66 | 78 / 59 | 77 / 59 |
| internal RAM free: first page / heavy state / lowest (KB) | 89.1 / 66.2 / 63.9 | 72.7 / 49.8 / 47.5 | 88.1 / 65.2 / 62.9 | 71.8 / 48.8 / 46.5 |
| heavy state + hotspot on: internal free / largest block (KB) | 27.2 / 21.5 | 10.8 / 5.4 | 26.2 / 20.5 | 9.8 / 5.1 |
| 16 KB `_thread` with the hotspot on (a route import's) | started | can't create thread | not tried | not tried |
| PSRAM free: first page / heavy state (MB) | 7.55 / 3.37 | 7.55 / 3.37 | 4.54 / 0.36 | 4.54 / 0.36 |
| GC heap in the heavy state: total / free inside (MB) | 2.05 / 1.49 | 2.05 / 1.49 | 2.05 / 1.49 | 2.05 / 1.49 |
| stability: touch, nRF link (no CRC errors), BLE, tracebacks | all good | all good | all good | all good |

Notes on the table:

- **The REPL benches do not move.** One core runs one hot loop, and it fits the 16 KB cache.
- **The app does.** Both cores run different code from flash (the raster on core 0; the VM,
  the parsers and BLE on core 1), and a bigger cache or faster misses shorten map jobs by
  25-30 %.
- **S2's copy** adds about 165 ms before the app starts. Its faster start-up more than makes
  that up.
- **The S2 bar** was at least 1 MB of PSRAM free in the heavy state. S2 left 0.36 MB.
- **S4 broke a real flow.** It left 10.8 KB of internal RAM once the hotspot was on, and the
  route-import thread could not start.
- **One-off:** in one of the S2 runs, the first entry to the map page took 2.95 s instead of
  1.0-1.1 s.

The owner asked two questions:

1. Does the firmware use the chip's features for its work: DMA, the S3's vector instructions,
   the coprocessor and the second core?
2. Is it worth scaling the CPU frequency dynamically?

## Verdict

**Question 1.** The firmware already uses the parts of the ESP32-S3 that matter for its work:

- GDMA feeds the LCD from internal bounce buffers, and the LCD_CAM hardware swaps the RGB565
  bytes.
- SDMMC and I2S use their own DMA.
- The build is -O2. The VM's hot functions are in IRAM, and all Python is frozen bytecode.
- TLS and Wi-Fi crypto use the hardware AES/SHA/MPI units.
- Hot buffers are in internal RAM.

No unused accelerator would change much:

- **PIE (SIMD):** fills, blits and blends write a framebuffer in PSRAM, so PSRAM bandwidth
  limits them, not the CPU.
- **ULP:** it has no job, because the nRF owns power, keys and the battery reading.

What is left is clocks, memory paths and the second core, in this order of expected
user-visible benefit:

1. **The LCD pixel clock (S1).** At 20 MHz the bus takes 11-17 ms of every interactive frame.
   26.7, 32 or 40 MHz is a one-constant bench trial.
2. **Execute code and read-only data from octal PSRAM instead of DIO flash (S2).** Cache misses
   get several times shorter, and flash writes stop freezing the caches. It costs about 2.8 MB
   of PSRAM.
3. **Move C work to core 0 beyond the map worker (S3):** the flush, and the UART framing.
4. **A 32 KB instruction cache (S4)** and C or `@micropython.native` for the byte-level parsers
   (S5).

DMA for the flush copy (L1), SIMD (L3), UART DMA (L5), 120 MHz PSRAM (L6) and the ULP (L7)
are not worth doing now.

**Question 2: yes, and it is already done.** Scaling from 240 MHz down to an 80 MHz idle
clock saves an estimated **8 mA (7-10)**. On the efficiency review's ride (77 mA) that is
**+11 % runtime (8-15 %)**, about 1.7 h on a 1500 mAh pack. With the unit standing idle and
dimmed it is +15-20 %. The cost is small:

- The CPU switches clock 500-1000 times a second, which costs about 0.1-0.3 mA.
- An interrupt waits a few µs longer.
- Busy work still runs at 240 MHz, so map rendering is unchanged.
- PSRAM speed does not depend on the CPU clock above 40 MHz.

What the next steps are worth:

- **Tickless idle and automatic light sleep:** nothing, while the stock nRF streams a frame
  every 13 ms.
- **Fewer wake-ups:** under 0.5 mA in all.
- **A 40 MHz floor:** nothing today, because the BLE controller holds the clock at 80 MHz. It
  could be worth 4-10 mA more once BLE modem sleep (efficiency review E4) is on and the
  backlight PWM runs from the crystal. That is a bench trial, not a change to make blind.

Measurement plan and tool: [below](#measurement-plan).

Findings: 0 blockers, 5 that are worth doing (S1-S5), 3 for battery (B1-B3), 11 low or not
worth it.

## Method

- **The code at efa2459:** `firmware/cmodules/c706gfx` (lcd, gfx core, c7map, c7rt),
  `firmware/cmodules/c706sys`, `src/c706` (HAL, devices, power, sound, maps I/O) and the board
  files.
- **Build configuration:** the generated `build/firmware/sdkconfig` of the last full build
  (main checkout, 2026-12-28 22:36), and `firmware/boards/MAGENE_C706/sdkconfig.board`. That
  build predates the Wi-Fi settings in the board file (for example
  `CONFIG_SPIRAM_TRY_ALLOCATE_WIFI_LWIP`, board line 95). The cache, PSRAM, flash, PM and
  FreeRTOS values cited here have not changed since.
- **Memory map:** `python -m esp_idf_size micropython.map` in the build image.
- **Sources:**
  - MicroPython 1.29 (`firmware/micropython`, main checkout).
  - ESP-IDF 5.4.2 in the pinned build image (`/opt/esp/idf`): esp_pm, esp_lcd, sdmmc,
    async_memcpy, clk_utils, bt and soc_caps.
- **Datasheet figures:**
  - ESP32-S3 Series Datasheet v2.2, §5.6.2, Tables 5-9 and 5-10:
    <https://documentation.espressif.com/esp32-s3_datasheet_en.pdf>
  - ESP32-S3 TRM v1.8: chapter 1 (PIE), chapter 2 (ULP), §3.4.9 (GDMA), §4.3.3 (caches).
  - ESP-IDF v5.4 docs under <https://docs.espressif.com/projects/esp-idf/en/v5.4/esp32s3/>:
    power_management, sleep_modes, async_memcpy, external-ram, flash_psram_config.
  - esp-dsp benchmarks and esp_lvgl_port's SIMD test README (esp-bsp).
- **Earlier reviews:** the battery, performance and efficiency-2 reviews of 2026-12-28. Their
  CPU budget is reused here: about 240 ms of one core per second (19-29 %), before the E3 fix
  (UART thresholds, now in `src/c706/hal/device.py:98-104`).
- **Bench code:** `tools/dfs_check.py`'s device code was run on CPython with the host gfx core
  and under the MicroPython unix port (`build/mpunix/micropython`). Both ran and produced the
  JSON report. Tests: `tests/test_dfs_check.py`, 5 passed.

## Question 1: findings, ranked by user-visible benefit against effort and risk

### Worth doing

**S1. The i80 pixel clock is 20 MHz: the LCD bus is the largest fixed cost of an interactive
frame. Benefit high (responsiveness), effort S, risk medium.**

- **Evidence:**
  - `firmware/cmodules/c706gfx/mod_lcd.c:69` sets `LCD_PCLK_HZ` to 20 MHz on an 8-bit bus
    (`:136`), clocked from `LCD_CLK_SRC_DEFAULT` = PLL_F160M (`:135`). 20 MHz is 160 / 8.
  - `docs/design/gfx.md:307-319` gives the frame times (estimates):
    - flush, full screen: 16-17 ms;
    - menu drag frame: 20-25 ms in all, 13-14 ms of it flush;
    - map pan frame: 25-28 ms, 11-12 ms of it flush;
    - data page, full: 45-60 ms, 17 ms of it flush.
  - `docs/hardware/c706.md:22` records 20 MHz as what c606-oss verified, not as the panel's
    limit.
- **Why it matters:** halving the bus time takes about 6 ms off every drag and pan frame
  (25-35 %) and 8 ms off every page switch. Nothing else on this list does as much for touch
  responsiveness.
- **Fix:** a bench trial at 160 / 6 = 26.7 MHz, 160 / 5 = 32 MHz and 160 / 4 = 40 MHz.
  `esp_lcd` divides PLL_F160M by whole numbers. Check each step with the self-test's colour
  bars, ramps and 1 px grid (`diag/steps.py` `lcd`) and a long scroll for artefacts.
  - The CPU copy into the bounce buffers must keep ahead of the bus, at 40 MB/s at 40 MHz. A
    CPU memcpy from PSRAM is 40-84 MB/s (performance review figure; one forum measurement of
    84 MB/s beyond the cache). So at 32-40 MHz the copy may become the limit, and L1 becomes
    useful.
  - If the panel tears or corrupts, step back. Nothing is damaged by trying.
- **Confidence:** high on the share of the frame. Unknown whether the AXS15231's i80 write
  cycle and the flex cable allow more than 20 MHz: no datasheet figure was found.

**S2. Code and read-only data run from DIO flash; octal PSRAM is up to 8 times faster. Benefit
medium-high (all CPU paths, and no stalls on flash writes), effort S, risk medium.**

- **Evidence:**
  - Flash is DIO 80 MHz, fixed by the vendor bootloader's header (`sdkconfig.board:14-19`).
    That is 2 bits × 80 MHz, 20 MB/s raw.
  - PSRAM is octal DDR at 80 MHz (`:27-28`), 160 MB/s raw.
  - The sdkconfig has `# CONFIG_SPIRAM_XIP_FROM_PSRAM`, `# CONFIG_SPIRAM_FETCH_INSTRUCTIONS`
    and `# CONFIG_SPIRAM_RODATA is not set` (lines 1388-1390).
  - The image puts 1.31 MB in flash `.text` and 1.41 MB in `.rodata` (esp_idf_size). The
    rodata includes the frozen bytecode and the fonts.
  - The performance review's M5 and gfx.md's ×1.2-1.5 "XIP" factor are this cost.
  - IDF Kconfig help (`esp_psram/esp32s3/Kconfig.spiram:57-80`):
    - with both options on, "code that requires execution during an MSPI1 Flash operation
      can forgo being placed in IRAM";
    - "PSRAM access speed is faster than Flash access".
- **Why it matters:**
  - A 32-byte cache-line fill takes about 2 µs from DIO flash (performance review M5); from
    octal PSRAM it should take a fraction of that.
  - Every first pass over a glyph set, a map style or a Python module pays that miss.
  - Flash writes no longer suspend the caches for code and rodata. Efficiency review E11
    measured NVS bond saves stopping the Python task for about 45 ms, and that freeze goes.
- **Cost:**
  - About 2.8 MB of the 8 MB PSRAM (64 KB MMU pages). QEMU showed 7.5 MB free at boot
    (`docs/design/qemu.md:191`), before the framebuffer (300 KB), the map canvas (456 KB), the
    tile caches and the per-pack directories (up to 1 MB each, `maps/pack.py:41`).
  - A copy at start-up of roughly 0.2-0.3 s (estimate, 2.8 MB over DIO).
  - The code fetches then share the PSRAM bus with the framebuffer. On the S3R8 they already
    share the MSPI controller with flash, so this is not new.
- **Fix:**
  1. A bench image with both options on.
  2. Check `c7rt.heap()` with the map open on a large pack.
  3. Time start-up, a page switch and a cold map view against the current image (the
     `tools/dfs_check.py bench` loop and gfx times also show the change).
  4. If it helps, record a decision.
- **Confidence:** high that it builds and runs (a standard IDF option). Medium on the size of
  the gain, which nobody has measured on this workload. Check the PSRAM headroom first.

**S3. Core 0 has only the BLE controller; more C work could move there besides the map
renderer. Benefit medium (frame overlap, less jitter), effort M, risk medium.**

- **Evidence:**
  - `mp_task` and every `_thread` are pinned to core 1:
    - `ports/esp32/mphalport.h:51-55` sets `MP_TASK_COREID` to 1;
    - `mpthreadport.c:157` creates every thread on that core.
  - The NimBLE host is on core 1 too (sdkconfig 645); only the controller is on core 0 (805).
  - Python cannot use core 0 in parallel: the GIL serialises it, and the route import and FIT
    repair threads (`src/c706/main.py:325-345`) run on the same core as the UI.
- **What could move (map rendering is out of scope; the map-core0 branch has it):**
  1. **`lcd.flush`:** the band copies and DMA waits block the Python thread for 1-17 ms per
     flush (`mod_lcd.c:244-271`), although the GIL is released. As a core-0 job it would
     overlap the next frame's Python work: drag and pan frames would go from about 25 ms
     towards 15 ms (estimate).
     - It needs a "surface busy" fence, or rows copied before the next draw touches them.
     - Reuse the map worker's queue and the one-in-flight rule.
  2. **UART framing in C:** a C task reads both UARTs and hands whole nRF frames and NMEA
     sentences to Python.
     - Efficiency review E2 ranks the nRF stream as the largest CPU load: about 80 ms a second
       (estimate, before its fixes).
     - NMEA adds about 21 ms a second.
     - It also cuts the Python wake-ups per byte burst.
  3. **Tile reads ahead of the view:** only if the map-core0 branch does not already do this.
- **Not useful:** pinning the NimBLE host to core 0. Its event handler takes the GIL anyway
  (performance review H5).
- **Confidence:** medium. The gains are estimates, and the fence and ownership design is the
  real work.

**S4. A 16 KB instruction cache. Benefit low-medium, effort S, cost 16 KB of internal RAM.**

- **Evidence:**
  - `CONFIG_ESP32S3_INSTRUCTION_CACHE_16KB=y` with 32-byte lines (sdkconfig 1432-1440).
  - The data cache is 64 KB with 64-byte lines (1443-1450, chosen for LCD DMA from PSRAM).
  - esp_idf_size: "Used static IRAM: 16383 bytes (1 remain)". The 16 KB of SRAM0 next to the
    cache is full. A 32 KB cache takes that 16 KB, and its IRAM code moves into the D/IRAM
    region, so internal heap drops by about 16 KB. 168 KB of D/IRAM is free statically.
- **Fix:** try it in the same bench session as S2. With S2 a miss costs less, so a bigger
  cache matters less. Pick one by measurement.
- This is the battery review's L6 and the performance review's M5, still open. It is listed
  here for completeness.

**S5. The byte-level parsers are plain bytecode; nothing uses `@micropython.native` or
viper. Benefit low-medium (CPU, jitter, a little battery), effort S, risk low.**

- **Evidence:**
  - `grep` finds no `micropython.native` or `micropython.viper` in `src/`.
  - The shims exist (`src/c706/compat.py:29-40`).
  - Frozen code is compiled with `-march=xtensawin` (`ports/esp32/esp32_common.cmake:252`), so
    native code can be frozen.
- **Hot loops:**
  - `Gnss.process` walks every NMEA byte (`src/c706/devices/gnss.py:520-545`; about 21 ms a
    second, estimate).
  - `FrameParser._scan`'s header checks (`devices/nrf.py:337-373`; the CRC is already in C).
  - `synth.steps` renders each PCM sample (`sound/synth.py:81-112`). Cues are cached, so this
    one is rare.
- **Fix:**
  - The cleanest is a C tokeniser in `c7rt` with the Python loop kept as the fallback, as
    `crc16_xmodem` already is. It would return the field offsets and checksum of one
    sentence.
  - `@micropython.native` on `process()` is a one-line interim. It is typically 1.5-2× faster
    for loops like this (estimate) and needs no CPython change.
  - Viper is faster still, but needs `ptr8` code that CPython cannot run, so it would mean a
    second implementation.
- **Confidence:** high on where the loops are. The speed-ups are estimates.
- **Status (2026-12-30, gnss-stall session):** measured on the C706 in the REPL (240 MHz,
  synthetic NMEA): the whole parse 36-38 us per byte; the byte scan alone 12.7 us per byte
  interpreted and 5.9 with `@micropython.native` (2.2x), so native would save about a fifth
  of the parse and a C tokeniser at most a third. Not done: GSV every 5 fixes took the parser from 6.2 % to
  2.5 % of a core in the running app instead (decision 261230-034619-110).

### Battery

**B1. CPU frequency scaling 80-240 MHz: in place, and worth it.** See Question 2.

**B2. A 40 MHz floor becomes possible only with BLE modem sleep; then it may be worth 4-10 mA.
Effort S-M, risk medium.**

- **Evidence:**
  - The BLE controller creates an `ESP_PM_APB_FREQ_MAX` lock (`bt/controller/esp32c3/bt.c:1712`,
    also used for the S3). It acquires the lock when it is enabled (`:1995`) and releases it
    only in the modem-sleep path (`:1130`) or on disable.
  - The sdkconfig has `# CONFIG_BT_CTRL_MODEM_SLEEP is not set` (863), and BLE starts at every
    boot (efficiency review E4).
  - The APB_MAX mode is 80 MHz on the S3, so the clock cannot go below 80 MHz today whatever
    the floor says.
- **Datasheet Table 5-9, WAITI (Typ1 / Typ2):** 22.0 / 36.1 mA at 80 MHz, 13.2 / 18.8 mA at
  40 MHz.
- **Costs at 40 MHz (source and docs):**
  - Flash and PSRAM drop to their 20 MHz low-speed mode. The S3 branch of
    `esp_hw_support/clk_utils.c:25,51` calls `mspi_timing_change_speed_mode_cache_safe()` on
    every switch to and from the crystal clock.
  - IDF documents up to 40 µs of extra interrupt latency for the 40 → 80 MHz switch on
    interrupt entry (power_management, "Dynamic Frequency Scaling").
  - LEDC on `LEDC_AUTO_CLK` (`mod_lcd.c:291`) runs from APB, so the backlight PWM would drop
    to 10 kHz whenever APB is 40 MHz. Use `LEDC_USE_XTAL_CLK`, which gives 10 bits at 20 kHz
    from 40 MHz (2000 counts).
  - Unaffected: UART (XTAL, `machine_uart.c`), I2C (`I2C_CLK_SRC_DEFAULT` = XTAL,
    `soc/esp32s3/include/soc/clk_tree_defs.h:319`), and LCD and SDMMC (PLL_F160M).
- **Estimate:** if 70-90 % of the idle time is free of APB locks (modem sleep between BLE
  events), the saving is 0.76 × 0.7-0.9 × (8.8 to 17.3) mA, minus about 1 mA for slower
  switches. That is 4-10 mA, unmeasured.
- **Fix, in order:**
  1. E4: the modem sleep trial (`BT_CTRL_MODEM_SLEEP`, LP clock main XTAL).
  2. Move the backlight to `LEDC_USE_XTAL_CLK`.
  3. Allow 40 in `c706sys.pm_configure` (`mod_c706sys.c:108-113`; a superseding decision for
     261228-105529-27).
  4. Measure with the plan below, and check that the bus stays clean during flushes.
- **Confidence:** medium on the mechanism (source reading). Low on the size.

**B3. Log the die temperature: the S3R8's in-package PSRAM is rated to 65 °C. Effort S.**

- The datasheet (Table 1-1) rates the ESP32-S3R8 for -40 to 65 °C, and 85 °C only with PSRAM
  ECC, which costs 1/16 of the PSRAM.
- A black unit on a stem in summer sun can approach that (estimate).
- `esp32.mcu_temperature()` exists (`ports/esp32/modesp32.c:237-246`). Only the self-test reads
  it (`src/c706/diag/steps.py:98`).
- **Fix:** add a `die_c` column to `power.csv` (`src/c706/power.py:108`) and to the crash-log
  heartbeat. That shows whether hot rides line up with resets.
- This is not a power saving, but 120 MHz PSRAM (L6) and any heat question depend on it.

### Low, or not worth it now

**L1. The flush copy into the bounce buffers is done by the CPU. Keep it; revisit only with
S1 at 32 MHz or more.**

- **Evidence:**
  - `mod_lcd.c:244-266` copies each band row by row with `memcpy` from the PSRAM surface into
    one of two 15 KB internal DMA buffers (`:125`), overlapping the DMA of the previous band.
  - `esp_lcd` can DMA straight from PSRAM. It checks `ext_mem_align` and writes the cache back
    itself (`esp_lcd/i80/esp_lcd_panel_io_i80.c:521-532`).
  - A full-width band is contiguous: the 640-byte rows are 10 × 64 B, and the surface is
    64-byte aligned (`mod_gfx.c:152`). Full-width flushes (page switches, map) could therefore
    skip the copy.
  - Partial rectangles (cells) are 8-byte aligned at best and still need it.
- **Why it is low:**
  - The bus is the limit at 20 MHz, so latency does not change.
  - The CPU time saved, an estimated 4-8 ms per full-screen flush (307 KB at 40-84 MB/s),
    happens at most once a second or so: about 0.1 mA.
  - At 32-40 MHz (S1) the copy may no longer keep up. Then direct DMA for full-width bands is
    the fix, and an S effort.
- `esp_async_memcpy` (GDMA mem-to-mem) is no better here:
  - it needs source, destination and length aligned to its burst size for PSRAM
    (`esp_hw_support/dma/async_memcpy_gdma.c:282-291`; 16 bytes by default);
  - it uses the same PSRAM bandwidth;
  - the CPU then waits for it anyway.

**L2. GDMA for blits and fills: no.**

- Surface blits are `memmove` row by row (`core/c7gfx.c:184-195`). Fills use unrolled 32-bit
  stores (`core/c7gfx_int.h:76-111`).
- Both write PSRAM through the 64 KB cache, and the writes dominate:
  - a full-screen fill is about 0.4 ms of CPU at 240 MHz (≈0.6 cycles a pixel);
  - but it is 4-8 ms of PSRAM write-back (estimate).
- GDMA would not raise the bandwidth. The draw that follows a blit depends on it, so little
  could overlap.

**L3. PIE (128-bit SIMD): not worth it now. Effort M-L.**

- **What it is:**
  - Eight 128-bit registers, 8/16/32-bit lanes, multiply-accumulate, and 128-bit loads and
    stores at one per cycle.
  - Arithmetic shifts are 32-bit only; there are no 8- or 16-bit lane shifts.
  - Addresses must be 16-byte aligned: the low bits are ignored, not trapped (TRM §1.5.3).
  - GCC does not auto-vectorise for it. esp-dsp and esp-dl use hand-written assembly.
- **Published gains:**
  - esp_lvgl_port's S3 assembly: RGB565 fill 0.196 against 1.146 cycles a pixel (5.8×), and
    image copy 0.352 against 3.437 (9.8×), when 16-byte aligned. Both were measured against a
    simpler C loop, and in internal RAM.
  - esp-dsp: 3-35× for DSP kernels.
- **Here:**
  - Our fill is already about 0.6 cycles a pixel, and fills and blits are PSRAM-bound (L2), so
    SIMD saves under 0.5 ms a frame.
  - Blends (`c7__span_blend`, about 10 cycles a pixel, `core/c7gfx_int.h:113-123`) could gain
    2-3× in the CPU. They are rare at full size and also PSRAM-bound.
  - The map raster's cost is geometry: capsule distances, scanline edges and per-pixel
    coverage. SIMD helps little there.
  - The RGB565 byte swap is already done by the LCD hardware (`mod_lcd.c:169-171`).
- **Cost:**
  - Assembly or intrinsics behind `#if` for the S3 only, with the C path kept for the host
    build and the unix port. The tests would never run the device path.
  - Whether Espressif's QEMU for the S3 runs PIE is unknown, so that path would be covered
    only on hardware.
- **Revisit** only if the device bench shows blends or glyph blits dominating a frame. Even
  then, moving a hot surface into internal RAM is the larger lever.
- **Datasheet note:** 128-bit work draws more current while it runs: 72.4 against 51.2 mA for
  one core at 240 MHz (Table 5-9).

**L4. File reads into PSRAM buffers take the IDF's one-sector-per-command path. Effort S;
benefit small.**

- **Evidence:**
  - `sdmmc/sdmmc_cmd.c:596-624`: when the destination is in PSRAM (and
    `SOC_SDMMC_PSRAM_DMA_CAPABLE` is not set on the S3), each 512-byte sector is a separate
    read into a temporary DMA buffer, followed by a `memcpy`. Writes do the same (`:456-490`).
  - The GC heap is mostly PSRAM: split heap, `malloc` above 8 KB goes to PSRAM
    (`SPIRAM_MALLOC_ALWAYSINTERNAL=8192`, sdkconfig 1402). So `bytearray` buffers are there.
  - Map payloads avoid this through the 8 KB internal staging buffer (`maps/pack.py:43,94-118`;
    c606-oss measured 4.5-6.9 MB/s that way).
  - Not staged:
    - route files (`route/c7r.py:293,343`);
    - DEM packs (`dem/pack.py:58-126`);
    - ride uploads (`link/upload.py:205`);
    - the GNSS EPO file (`devices/gnss.py:1234`).
- **Why it is low:** these files are small next to tiles, or limited by the radio. A route
  import or EPO load may take a few hundred ms longer than needed (estimate).
- **Fix:** move `maps.arena.buffer(dma=True)` plus the staged-read loop into one shared helper
  (for example `compat.read_staged(f, mv)`) and use it in those readers.

**L5. UART DMA (UHCI): not available, not needed.**

- IDF 5.4.2 has only `hal/uhci_types.h` and no UART-DMA driver.
- Since E3 (`timeout_char=2`, `src/c706/hal/device.py:98-104`), the RX FIFO interrupts about
  once per nRF frame and about ten times per NMEA burst, roughly 100 times a second.

**L6. PSRAM at 120 MHz: no.**

- **Experimental for octal:** IDF Kconfig (`esp_psram/esp32s3/Kconfig.spiram:89-102`) puts
  octal 120 MHz behind `IDF_EXPERIMENTAL_FEATURES`, with the warning that after "approximately
  20 Celsius degrees" of temperature change "the accesses to / from PSRAM will crash
  randomly".
- **The flash would have to change too:**
  - it would need 120 MHz as well (shared MSPI clock; flash_psram_config, group A);
  - ours is pinned at DIO 80 MHz by the vendor bootloader;
  - in-package flash at 120 MHz means asking Espressif (datasheet Table 1-1 note).
- **Temperature:** a bike computer sees more than 20 °C of change in one ride.

**L7. ULP-RISC-V or ULP-FSM: no realistic use.**

- **What it can reach:** RTC GPIO, RTC I2C (master only, SDA on GPIO1/3 and SCL on GPIO0/2),
  the ADC, touch and the temperature sensor. It has no UART receive (TRM chapter 2; IDF
  ulp-risc-v docs).
- **Why that does not help here:**
  - Our touch bus is on GPIO 12/21 (`docs/hardware/c706.md:24`), GPIO 0/1 are the GNSS UART,
    and the battery, keys and sensors come from the nRF.
  - "Off" means the nRF cuts the ESP's power (battery review, "Good as is"), so there is no
    ESP sleep state to watch over.
- It would matter only in a future design that keeps the ESP in deep sleep with a clock, and
  even then the nRF is the better place.

**L8. RMT and PCNT: nothing to drive.**

- There are no LED strips, IR or encoders on the ESP.
- The keys and sensors are on the nRF.
- The speaker uses I2S, which already has DMA (`AUDIO_IBUF` 2048 B, `hal/device.py:68`).

**L9. LEDC backlight: correct.**

- It runs 10 bits at 20 kHz from APB, which stays 80 MHz at every allowed CPU clock
  (`mod_lcd.c:285-305`; decision 261228-105529-27).
- An optional nicety: `ledc_set_fade_with_time()` would make dim and undim transitions smooth
  with no CPU work.

**L10. Hardware crypto, RNG and compiler options: already used.**

- **Crypto:** `MBEDTLS_HARDWARE_AES`, `_MPI` and `_SHA` are on (sdkconfig 2057-2065). The
  Wi-Fi WPA2 handshake, TLS and `hashlib` use them without any work on our side.
- **RNG:** `os.urandom` is the hardware RNG, which is random while a radio is on (BLE starts
  at boot). The web-admin token and the passkey use it (`link/auth.py:64-70`,
  `phone/link.py:528-531`).
- **Compiler:**
  - `CONFIG_COMPILER_OPTIMIZATION_PERF=y` (-O2, sdkconfig 570), with assertions off (574).
  - MicroPython puts `mp_execute_bytecode`, `mp_map_lookup`, `mp_load_global` and the binary
    op in IRAM (`ports/esp32/mpconfigport.h:372-384`).
- **Frozen code:** all of `src/c706` is frozen (`boards/MAGENE_C706/manifest.py`): no parsing
  at boot and no RAM for bytecode.

**L11. Hot buffers: placed well.**

- In internal RAM:
  - the LCD bounce buffers (`mod_lcd.c:125`, `MALLOC_CAP_DMA | MALLOC_CAP_INTERNAL`);
  - the c7map point buffer (static `.bss`, `core/c7map.c:15`);
  - the tile staging buffer (`mod_c7rt.c:48`);
  - the UART rings (`CONFIG_UART_ISR_IN_IRAM`, efficiency review "Good as is").
- In PSRAM, 64-byte aligned: the framebuffer and the map canvas (`mod_gfx.c:152`). There is
  no room for a 300 KB surface in internal RAM next to BLE and Wi-Fi.

## Question 2: is dynamic CPU frequency scaling worth it?

### What is in place

- `c706sys.pm_configure(240, 80)` is called from the power policy's first tick
  (`src/c706/power.py:290-296`). With the setting `cpu_power_save` off it is 240/240.
- **How the IDF does it (pm_impl.c in the build image):**
  - The idle task releases the core's `CPU_FREQ_MAX` lock and runs `waiti`
    (`esp_system/freertos_hooks.c:54-56`; `esp_pm/pm_impl.c:981-1003`).
  - The next interrupt takes the lock again in its entry hook (`:1005-1033`, `leave_idle`
    `:720-728`). The clock then goes back to 240 MHz before the handler runs.
  - A switch down also sends a cross-core interrupt, so the other core updates its tick
    compare value, and spins until it has (`on_freq_update`, `:571-610`; `do_switch`,
    `:619-685`).
  - The clock is shared by both cores. It falls to 80 MHz only when both cores are idle.
- **What keeps the clock at its floor:**
  - The BLE controller's APB lock (B2) holds 80 MHz.
  - PSRAM and flash keep full speed at 80, 160 and 240 MHz. `clk_utils.c` changes the MSPI
    speed only when the CPU moves to or from the crystal clock.

### The real saving

The current model is I = b × A240 + (1 − b) × W(floor), where b is the share of time with one
core busy. It uses datasheet v2.2 Table 5-9 (3.3 V, 25 °C; Typ1 = peripheral clocks off,
Typ2 = on).

| Clock | WAITI, both cores idle (mA) | One core busy, 32-bit work (mA) |
|---|---|---|
| 240 MHz | 32.9 / 47.6 | 51.2 / 65.9 |
| 160 MHz | 27.6 / 42.3 | 39.9 / 54.6 |
| 80 MHz | 22.0 / 36.1 | 28.4 / 42.6 |
| 40 MHz (XTAL) | 13.2 / 18.8 | 16.2 / 21.8 |

The datasheet says variants with in-package PSRAM (our S3R8) "might be higher". That adds to
both settings equally and does not change the difference.

**The busy share b.** The efficiency review puts it at about 0.24 (0.19-0.29): 240 ms a second
of one core, before the E3 fix and with the nRF CRC still in Python. Since then E3 and the C CRC
have taken a few percent off, so 0.15-0.30 covers it.

| | b = 0.24, Typ1 | b = 0.24, Typ2 |
|---|---|---|
| 240 MHz fixed | 37.3 mA | 52.0 mA |
| 240 / 80 MHz (current) | 29.0 mA | 43.3 mA |
| **Saving** | **8.3 mA** | **8.7 mA** |
| 160 / 80 MHz (same work, 1.5 × longer) | 28.4 mA | 42.8 mA |
| 240 / 40 MHz, no APB lock (theoretical, B2) | 22.3 mA | 30.1 mA |

- **Range:** (1 − b) × 10.9-11.5 mA gives **7.1-9.8 mA** for b = 0.15-0.35.
- **Switch overhead:**
  - Wake-up sources, per second (estimate): FreeRTOS ticks on both cores (200), touch I2C
    (5 transactions per poll at 25-30 Hz, about 250-300 interrupts), UART (about 100), BLE
    connection events (about 50-100), LCD done and timers (about 100). That is 500-1000
    switch pairs a second.
  - IDF documents no switch time, only "0.2 µs at best, up to 40 µs for 40 → 80 MHz" of extra
    interrupt latency. Assume 5-15 µs per pair at about +25 mA over idle.
  - That costs **0.1-0.3 mA**. The net saving is therefore about **8 mA (7-10)**.
- **Battery life:** the efficiency review's 5-hour ride (HR, Quarq and AXS, phone, GNSS normal,
  backlight dimmed most of the time) totals 77 mA (57-105) *with* scaling:

  | Ride total with scaling | Without scaling | Runtime gained |
  |---|---|---|
  | 77 mA | 85 mA | **+11 %** (1500 mAh × 0.9: 15.8 h → 17.5 h) |
  | 57 mA (low end) | 65 mA | +15 % |
  | 105 mA (high end) | 113 mA | +8 % |
  | Standing on, dimmed, not riding (b ≈ 0.1) | +10 mA on about 50-60 mA | +15-20 % |

- **Compared with the other loads** in that ride budget: the backlight dimmed is 12 mA
  (7-20), the GNSS 12 mA, BLE radio events 3 mA, the nRF 3 mA, the panel and touch 5 mA, and
  the eMMC and regulators 1.5 mA. DFS is the second-largest single saving the firmware
  controls, after the backlight policy. It is worth more than GNSS ALP mode (4-7 mA) or the
  BLE interval changes (3-5 mA).

### Costs and risks

- **Switch latency:**
  - An interrupt that arrives while the core is idle first raises the clock: an estimated few
    µs, including the cross-core compare update.
  - The UART FIFO has 8 bytes of headroom above its threshold, 0.7 ms at 115200 baud
    (efficiency review E3), so a few µs cannot lose bytes.
  - The BLE controller's timing runs in hardware and in its core-0 ISR. Espressif supports DFS
    with BLE; that is why the controller takes an APB lock.
  - Watch dropped frames and link drops anyway (plan step 5).
- **PSRAM bandwidth:**
  - MSPI timing is unchanged at 80/160/240 MHz (`clk_utils.c`).
  - The flush's DMA reads internal bounce buffers.
  - The band copy runs with the task busy, so at 240 MHz. Between bands the CPU idles and
    drops to 80, then the done interrupt raises it again: about 40 switches per full-screen
    flush. The flush stays bus-bound.
- **Map render times:** none expected. Rendering is busy CPU time, so it runs at 240 MHz.
  `tools/dfs_check.py bench` checks this with the polyline and gfx times.
- **A capped maximum of 160 MHz:** saves about 0.5 mA at most (table above), and every burst
  (map raster 100 → 150 ms) is 1.5 × longer. Not worth it.
- **`mp_hal_delay_us`:** busy-waits (`ports/esp32/mphalport.c:225-237`) and stays at 240 MHz.
  Its constants are "tested for a 240MHz clock", so short `sleep_us` calls stay accurate.

### Further steps

| Step | Worth it? | Why |
|---|---|---|
| `CONFIG_FREERTOS_USE_TICKLESS_IDLE` on its own | No | In the IDF, tickless idle is how automatic light sleep is entered (`esp_pm_configure` refuses light sleep without it). Without light sleep it saves nothing. MicroPython wakes every tick anyway: `MICROPY_EVENT_POLL_HOOK`'s `ulTaskNotifyTake(pdFALSE, 1)` (`ports/esp32/mpconfigport.h:350-357`) and `mp_hal_delay_ms` (`mphalport.c:197-218`). |
| Automatic light sleep with UART wake-up | No, with the stock nRF | The nRF sends a frame every 13 ms on average and cannot be told to stop (efficiency review). The S3's UART wake-up counts RX edges and loses the waking bytes (IDF sleep_modes). LCD, I2C and SDMMC transfers hold `NO_LIGHT_SLEEP`. LEDC on APB stops in light sleep. BLE would need modem sleep and a low-power clock (no 32 kHz crystal: `CONFIG_RTC_CLK_SRC_INT_RC`, sdkconfig 1277). The prize is large: light sleep is 0.24 mA, and the IDF's BLE example shows 17.9 → 3.3 mA. It needs an nRF that batches its stream and wakes the ESP by GPIO (`docs/research/nrf-own-firmware.md`). |
| 40 MHz floor | Not now; trial after E4 | B2. The BLE APB lock keeps 80 MHz while modem sleep is off. With modem sleep and LEDC on XTAL it may be worth 4-10 mA. |
| Fewer wake-ups (ticks, timers, polling tasks) | Not for power alone | 500-1000 wake-ups a second cost about 0.1-0.3 mA of switching plus 20-50 µs of VM time each for the 100 Hz `mp_task` wake (about 0.3 % of a core, under 0.1 mA). Touch polling (E8) is the largest source and worth doing for CPU time. The rest (E9) are tidy-ups. `CONFIG_FREERTOS_HZ` is already 100 (Espressif's low-power guide even suggests 1000); lowering it would coarsen `sleep_ms` and save almost nothing. |
| BLE modem sleep (E4) | Yes, bench trial | Lets the controller release its APB lock and PHY between events. That is a saving of its own (unknown, perhaps 2-10 mA) and the precondition for B2. |

## Measurement plan

Do not use the device until the agent that owns it now has finished. Every step below is for
the owner to run later.

The firmware has no current sensor:

- The nRF reports battery mV and percent once a second (`docs/hardware/c706.md:28`).
- `tools/power_summary.py` turns the power log's one line a minute into %/h, mV/h and mA at an
  assumed capacity.
- The `cpu` column records the setting ("240/80" or "240/240", `src/c706/power.py:589`).

So:

1. **Bench timings, USB attached, about 2 minutes.**
   - **Run:**

         tools/dfs_check.py bench -p PORT
         tools/dfs_check.py bench -p PORT --ble

   - The tool reboots into the REPL, so the app does not run, then times the same work at
     240/240, 240/80 and 80/80:
     - a Python loop, and the same loop right after a 30 ms sleep;
     - `time.sleep_ms(20)`;
     - full-screen fill, blend and blit;
     - a 200-point polyline of width 4;
     - full-screen and cell `lcd.flush`. The bus is timed even if the panel shows nothing,
       because it was not reset through the nRF.
   - **Expect:**
     - 240/80 within ±5 % of 240/240 on every row;
     - the loop after the sleep no more than a few µs slower, which shows the switch up is
       fast;
     - 80/80 about 3 × slower on the loop, which proves the setting takes effect.
   - **If 240/80 is clearly slower anywhere,** the clock is not rising for that work, and the
     decision's premise is wrong.
2. **Current A/B with a meter. This is the main measurement; 20 minutes.**
   - **(a) Without opening the unit:**
     - Use a USB-C inline power meter between the unit and a plain charger. A charger with no
       data lines keeps the USB-Serial-JTAG idle and `usb_host()` False.
     - The battery must be full: the Power menu reading at 4250 mV or more and not rising.
     - Power on unplugged, as in bring-up.md §3, so the nRF is in its full-run state. Then plug
       in.
     - Fixed conditions: a data page, backlight timeout 0 at a fixed level, ride stopped, the
       same sensors connected, GNSS normal.
     - Toggle Menu > Power > CPU power saving every 2 minutes, five times each way. Note the
       meter's average over the last 60 s of each 2 minutes.
     - **Expect** about 8 mA at the battery: roughly 5-7 mA at 5 V, depending on the charger
       path's efficiency.
     - Readings that step mid-interval mean the charger is topping up: discard them.
   - **(b) Better, if the unit is opened** (which also answers the capacity question, battery
     review O1): a bench supply at 3.8-3.9 V on the battery leads, with the same toggling.
3. **Gauge A/B on battery, no meter: one day.**
   - Power log on, conditions as in 2.
   - Alternate the setting every 2 h, for at least 10 h (on-off-on-off-on).
   - Pull `/sd/c706/logs/power.csv` (`tools/bringup.py pull`), then run:

         tools/dfs_check.py ab power.1.csv power.csv --capacity <mAh>

   - The tool compares each "off" block's %/h and mV/h (least squares) with its neighbouring
     "on" blocks. That cancels the slow change of the discharge curve. It prints the
     difference in mA, and warns when backlight, ride, fix or BLE links differed, or when a
     block is too short for the gauge's 1 % steps.
   - **Expect** about 0.5 %/h on a 1500 mAh pack. With 2 h blocks the per-block error is about
     ±0.5 %/h, so it needs two or more pairs. The mV/h difference is the steadier figure.
4. **Busy share and wake-up count. Needs a trial image; not built, and a proposal only.**
   - Build with `CONFIG_PM_PROFILING=y`, plus a three-line `c706sys.pm_dump()`:

         static mp_obj_t c706sys_pm_dump(void) {
             esp_pm_dump_locks(stdout);   // lock counts; time per mode with PM_PROFILING
             return mp_const_none;
         }

   - Call it after an hour on the bench and after a ride. It prints the share of time in
     `CPU_MAX` (= b) and the number of times the `rtos0` and `rtos1` locks were taken (=
     wake-ups).
   - **Check:** the saving in step 2 should match (1 − b) × 10.9-11.5 mA. If it falls well
     short, the in-package PSRAM or the regulator changes the picture. If b is above 0.35, the
     CPU work items (E2, E8, S5) are worth more than estimated.
5. **Ride check: one ride of an hour or more with each setting, with BLE sensors and the phone.**
   - Compare, from the event log and the self-test counters:
     - FrameParser `dropped` and `bad_crc`;
     - GNSS `bad_checksum`;
     - BLE disconnects;
     - frame times (`lcd.flush` returns its own time).
   - **Expect** no difference. Any increase with 240/80 is a reason to look at interrupt
     latency before keeping the default.

**Keep the default (on)** unless step 5 shows link or byte losses that come from scaling. A
measured saving under 3 mA would mean the busy share is much higher than estimated (step 4),
not that scaling should go.

## Good as is

- **CPU scaling:**
  - The 80 MHz floor and no light sleep are the right choices for this hardware and this nRF.
  - The decision's reasoning (APB constant, UART on XTAL, LCD on PLL_F160M) matches the IDF
    sources, and the S3's MSPI low-speed switch (below 80 MHz) is one more reason for 80.
- **The flush:**
  - Two internal bounce buffers.
  - The copy overlaps the DMA.
  - The GIL is released.
  - Bounded waits.
  - The byte swap is in hardware.
- **Caches and memory:**
  - The 64 KB data cache with 64-byte lines suits PSRAM DMA (`sdkconfig.board:40-46`).
  - -O2, the VM in IRAM, frozen bytecode.
- **Crypto and RNG:** the hardware units are used automatically.
- **No busy-polling loop:** the asyncio loop waits one tick at a time (battery review L1).

## Open questions for the owner

- **O1.** Is a bench session for S1 (pixel clock), S2 (XIP from PSRAM) and S4 (32 KB I-cache)
  fine once the device is free? Each is a build option or a constant, tested with the
  self-test pictures and `tools/dfs_check.py bench`.
- **O2.** Should the profiling image of plan step 4 be built? It is three lines of C and one
  sdkconfig line. It is the only way to see the busy share and wake-up count on the device.
- **O3.** Is opening the unit for a supply on the battery leads acceptable? It gives the
  cleanest current figures, and the capacity from the cell label.
