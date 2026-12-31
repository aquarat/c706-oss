# Performance and robustness under load: review of fbe2950

Reviewer: review-perf (agent), 2026-12-28. Read-only review of the committed tree. Nothing here
has run on a C706; device numbers are estimates and are marked as such.

## Summary

- Data pages are fine: about 45-50 ms for a full page, 15-20 ms per poll frame (S3 estimates). The
  Python side is larger than the C side: about 19 ms against 8-12 ms on a full page.
- The map page never uses the canvas reuse (`MapView(packs)`, no margin), so every update, about
  1/s while riding, is a full raster: about 90 ms in a town, 250 ms in a city (estimate).
- Cold tiles are read inside the frame, with random seeks, on VfsFat without fast seek (c606-oss:
  2.4 s per 9-tile view on such a path).
- After a crash or power cut, boot repairs the FIT in pure Python before the first screen: 1.38 s
  for 10 h measured on the unix port, about 80 s of black screen on the S3 (estimate).
- No task supervision: one exception stops keys and ANT+, or resets the unit into that repair.
- One core, GIL held through long C calls; NimBLE's IRQ waits on it. Core 0 is idle.
- Long rides: track arrays grow by realloc (504 KB per 10 h); GC timing is not controlled.

## Method and measurements

- `tools/test.sh`: 627 passed (CPython), 95 passed (MicroPython gate), in 31 s.
- `tools/gfx_bench.py` on the same host as the docs (Apple M1 class, aarch64): fill 6.2 us,
  blend_rect 27.2 us, polyline 200 pts w1 46.9 us, w4 75.5 us, fill_poly 23.7 us, graph columns
  15.0 us. All match the gfx.md table.
- Python cost was measured under `build/mpunix/micropython`, from `.mpy` files compiled with the
  pinned mpy-cross. Scripts are in the session scratchpad (`review-perf/*.py`); they are not part of
  the repo.
- **Device factor for Python: about 60x the unix port (range 40-80x, estimate).** It comes from
  `asyncio.sleep(0)` round trips: 1.88 us here, against 0.118 ms measured on an S3 at 240 MHz with
  MicroPython 1.26 on the rowing computer (D51 in the author's unpublished notes on that project).
  An empty `for` loop takes 13.7 ns per iteration here, so about 0.8 us on the S3 by the same
  factor. C on the S3 uses the docs' factors (about 55x host time, or 9 ns per callgrind
  instruction). Fills and blits use 40-80 MB/s for PSRAM. A flush costs 0.1 us per pixel
  (20 MHz WR clock, 2 bytes per pixel) plus about 1.5 ms of window overhead per full screen.

### Frame time per page type (S3 estimates from unix-port measurements)

| frame | Python, unix port (measured) | Python, S3 (est., x60) | C drawing, S3 (est.) | flush | total, S3 (est.) |
|---|---|---|---|---|---|
| data page, 6 fields, full / page switch | 0.31 ms | 19 ms | 8-12 ms | 17 ms | 45-50 ms |
| data page poll frame (values changed, 4 Hz) | 0.20 ms max, 0.02 ms median | up to 12 ms | 2-4 ms | 1-3 ms | 15-20 ms |
| frame between polls (10 Hz) | 4 us | 0.25 ms | - | - | < 1 ms |
| graph page (2 graphs of 300 s), full | 0.23 ms | 14 ms | about 10 ms | 17 ms | about 40 ms |
| map redraw, Oakham z15 heading-up, warm cache | 0.06 ms Python, 1.34 ms with C | 4 ms | 70-75 ms | 12 ms (map area) | about 90 ms |
| map redraw, Bristol z15 heading-up with buildings | - | 4 ms | about 230 ms (maps.md) | 12 ms | about 250 ms |
| map, cold tiles | + file reads | | | | + 0.1-2.5 s (H2) |
| first menu open (imports the settings modules) | 3.1 ms | about 0.1-0.2 s | small | 17 ms | 0.1-0.2 s |
| menu open again / menu step | 0.2 ms / 0.02-0.22 ms | 12 ms / 1-13 ms | small | rows / 17 ms | 15-35 ms |
| `ride.tick()` with recorder (1 Hz) | 0.20-0.37 ms | 12-22 ms | - | - | - |
| GNSS, one second of NMEA (1138 B, 17 sentences) | 0.35 ms | about 21 ms | - | - | 2 % CPU |
| nRF framing + CRC, 24 ANT+ pages/s | 0.07 ms | about 4 ms | - | - | - |
| FIT record write | 27 us | about 1.6 ms | - | - | - |
| `gc.collect()`, app loaded, 1.5 MB live in a 4 MB heap | 1.7 ms | 50-150 ms (estimate; see M1) | | | |

Allocation per ride second (gc disabled, unix port): `ride.tick` with the recorder 3.9 KB, frames
1.7-3.1 KB on data pages and 11.6 KB on the map page, and GNSS parsing 6 KB. With BLE and ANT+
decoding (not measured) that is roughly 15-25 KB/s. Fonts are frozen `bytes` in flash and stay out
of this.

### How the docs' estimates were derived (checked)

- gfx.md: host time x about 55 for compute-bound work, cross-checked against Xtensa instruction
  counts of the hot loops. PSRAM bandwidth for fills and blits.
- maps.md: callgrind instructions x 9 ns.
- The two agree. Oakham z15: 1.34 ms host x 55 = 74 ms, against 71 ms from 7.9 M instructions.
- Neither includes: the Python side of a frame (larger than the C side on data pages); the LCD
  flush; tile I/O (only noted in passing); or fetching code, fonts and frozen bytecode from DIO
  flash through a 16 KB instruction cache (M5).
- gfx.md's "full data page in about 8-12 ms on the S3" counts the C part only.

## Findings (by severity)

### H1. FIT repair runs in pure Python before the first screen. High, effort M

`src/c706/main.py:90-95,115` calls `recover_rides()` before any task or display exists.
`record/recorder.py:658-693` and `fit.py:239-300,56-67` then work through the file:

- read the whole `.part` into RAM, and copy the body once more (`recorder.py:705`), so twice the
  file size;
- build a dict for every message (`fit.py:223-236`);
- rerun the accumulators in floats;
- recompute the CRC one byte at a time in Python (0.14 us per byte here).

Measured on the unix port: a 10-hour ride gives a 1.04 MB `.part`, and `repair()` takes 1.38 s.
That is about 80 s on the S3 (estimate), plus about 1 s to read 1 MB through VfsFat into PSRAM.

Why it matters: after a crash or power cut late in a long ride, the unit shows a black screen for
over a minute. A rider will take it for dead and power-cycle it. Combined with H4, any exception in
the UI leads straight to this.

Fix:
- Bring the UI up first. Run recovery as a background task that yields every 4 KB.
- Make repair O(tail): at every `Writer.flush` (every 10 s), write a small checkpoint sidecar with
  the byte offset, the running CRC and the `Acc` state. Repair then truncates to the checkpoint,
  scans at most 10 s of records and writes lap, session and activity from the saved state.
- Move `crc16` to C (see L3).

Status (2026-12-28, replay agent): checkpoint done (`record/recorder.py`, decision
261228-102549-22's follow-up in replay.md). After every sync (10 s and each event) the
recorder writes `<file>.fit.ckpt`: two alternating slots, each magic + length + JSON
(offset of the data on the medium, its CRC, defined local messages, first/last timestamp,
laps, the ride's total and lap accumulators) + CRC; about 760 bytes, 0.36 ms on the unix port.
`repair()` reads the newest valid slot, reads and scans only the bytes after the offset,
continues the CRC, seeds the totals from the ride's own accumulators and writes lap, session
and activity in place (truncating a torn tail where the port can, else copying). Measured on
the unix port, 10 h ride (1.05 MB .part): 1 ms with the checkpoint, 2.56 s without (and the
old path needs twice the file in RAM: MemoryError at the default 2 MB unix heap). No or bad
checkpoint: the old full scan. `recover(root, profile)` and `repair(part, final, profile)`
keep their signatures; `repair_steps(paths, profile)` yields (part, finished or None) per
file for a thread or task, `recover_async(root, profile)` yields before each file.
Differences from the robustness proposal: the tail after the checkpoint is scanned and its
complete messages kept (not truncated to the checkpoint), and the definitions in force are
stored as the defined local numbers (each local is always the same message type in our
files) rather than offsets. `fit.crc16` uses `c7rt.crc16_fit` when the firmware has it.
Tests: `tests/test_replay_fixes.py`.

Status (2026-12-28, robustness agent): partly fixed in `src/c706/main.py`: `.fit.part` files
are listed at start, then repaired after the first full frame in a background task (in a
`_thread` on the device, so the UI runs), with a "Ride recovered" note. O(tail) repair with a
checkpoint at each flush and `crc16` in C are for the recorder owner: `c7rt.crc16_fit(crc,
data)` exists now (`mod_c7rt.c`); the checkpoint format is proposed in the robustness report.

### H2. Map tiles: random seeks on VfsFat without fast seek, read inside the UI frame. High, effort S, then L

`maps/view.py:213-227` asks for tiles in row order, and `maps/pack.py:61-67,176-192` seeks and reads
each miss: a directory block (near the start of the file), then the payload (further on). Payloads
are stored in Morton order, so row order produces backward seeks.

In FatFs (`FF_USE_FASTSEEK 0`, `FF_FS_TINY 1`, decision 261227-232436-15), every backward seek walks
the cluster chain from the first cluster. For a 300 MB pack that is one FAT sector read per 128
clusters. Reads into GC-heap (PSRAM) buffers are also bounced one sector at a time (c606-oss:
1.2 MB/s). c606-oss measured 2.4 s for a 9-tile view without fast seek, and 80 ms with it.

All of this happens synchronously inside `App.frame()`: at the first map view, on every zoom change
(the whole view is cold) and at every tile-row crossing. The test pack is 142 KB, so the tests
cannot see the problem. The decision asked for forward, block-sized reads; `pack.py` does not do
that.

Why it matters: a stall of several seconds freezes keys and the screen, and can overrun the nRF
UART (M3), which carries the keys.

Fix:
- (S) In `_draw_tiles`, collect the visible keys, look up their offsets, sort by file offset and
  read in ascending order (forward seeks only). Look up directory blocks in ascending order too.
- (M) Prefetch the ring of tiles around the view from an idle task, one tile per loop turn, and
  draw from what is cached.
- (L) Treat decision 15's option 2 (IDF FATFS with fast seek, tile reads into internal DMA RAM in
  C) as required before maps ship. Add a bring-up check with a 300 MB pack.

Confidence: medium. It rests on c606-oss's numbers on IDF FATFS; oofatfs with `FF_FS_TINY` is
likely worse.

Status (2026-12-28, robustness agent): fixed (S) in `src/c706/maps/view.py` (tiles in
Morton order over 32, batches) and `src/c706/maps/pack.py` (`fetch()`: misses in ascending
offset, directories in RAM up to 1 MB, reads through an 8 KB internal DMA buffer); (L) done
differently: `firmware/patches/0002-oofatfs-fastseek-readonly.patch` turns on FatFs fast seek
for read-only files on the existing VfsFat path (an IDF mount would need a second FatFs on the
card; decision 261228-104226-28). Measured: 6 Oakham views 5 -> 0 backward seeks; 100 random
seeks on a FAT RAM disk 425 -> 200 block reads. (M) prefetch from an idle task: deferred. The
300 MB bring-up check needs a device.

### H3. The map page redraws everything every time. High, effort S (cadence), L (worker)

`ui/pages/map.py:67` builds `MapView(packs)` with `canvas_margin=0`, so the reuse path in
`maps/view.py:136-166` is never taken. `_need_map` (`map.py:125-147`) redraws at most once a
second, whenever the position moved 3 px or the heading turned 5°. At 25 km/h at z15 (2.9 m/px)
that is a redraw every 1-2 s. GNSS course noise at low speed causes heading redraws even when
standing still.

Each redraw costs about 90 ms in a town and about 250 ms in a city centre (table above), all in one
C call. That is 10-25 % of the CPU, and a 100-250 ms latency spike for any key pressed during it.
maps.md's "What keeps it usable: the canvas reuse" does not describe what the UI does.

Fix:
- North-up: `MapView(packs, canvas_margin=48)`. The canvas costs 456 KB of PSRAM; allocate it at
  boot (M7).
- Heading-up:
  - turn the map in 10-15° steps with hysteresis;
  - turn it only above walking speed, and use north-up below that;
  - leave the arrow to show the remainder (MapView already does this).
- Longer term: run `render_tiles` into the canvas on a core-0 worker (H5). Done on branch
  map-core0 (decision 261230-003452-106).

Status (2026-12-28, robustness agent): not handled here (the map page belongs to the UI
owner). `MapView` now accepts 1e-7 degree integers (exact on the device), and the raster
releases the GIL; the canvas margin and heading steps are the UI owner's.

### H4. No task supervision: one exception kills keys, GNSS or the whole app. High, effort S

None of these loops catches exceptions:
- `devices/nrf.py:417-421` (the reader, which runs every frame handler, including the ANT+
  decoders at `devices/ant.py:362-374`, the shift handler and the controls);
- the GNSS reader (`gnss.py:433` at fbe2950);
- `App.ui_task` (`app.py:593-602`).

What a single exception does:
- in the nRF reader: no keys and no ANT+ for the rest of the ride;
- in the GNSS reader: position and time stop;
- in the UI task: `main.py:143` returns, `c706_boot` resets the device, and the reset leads to H1.

Under load, the likely exceptions are:
- `MemoryError` from fragmentation (M2);
- `OSError("lcd: transfer timeout")` (`mod_lcd.c:226`);
- eMMC `OSError` while reading map packs.

Fix:
- Wrap each per-chunk `feed()` and each `frame()` in `try/except Exception`. Count and log
  (capped per tag), and continue.
- On `MemoryError`, run `gc.collect()` and drop the item.
- Supervise tasks with restart and backoff (the rowing computer's `_pump_guard`).
- Catch `OSError` from `lcd.flush` and retry the next frame.
- Make the BLE pump's guard (`central.py:767-770`) the pattern everywhere.

Status (2026-12-28, robustness agent): fixed in `src/c706/main.py` (`Supervisor`: every task
restarted with back-off, crash-log record, `gc.collect()` on MemoryError; the UI restarts
with a redraw, then with popups and menus closed; it never resets the unit), a progress-fed
task watchdog (`Watchdog`, `c706_boot.arm_watchdog`), and `mod_lcd.c` (bounded waits only; an
LCD_CAM that does not answer fails `lcd.init()` instead of hanging). Decision
261228-104225-28. Per-chunk `try` in the parsers: left to the drivers' owners (a restarted
reader keeps its parser state).

### H5. One task on one core, holding the GIL through long C calls. High, effort S (GIL), L (worker)

- `mp_task` runs on core 1. The NimBLE host task, the UART ISRs and the LCD ISR also run on core 1
  (build sdkconfig: `BT_NIMBLE_PINNED_TO_CORE_1`). Core 0 only runs the BT controller.
- `render_tiles` (up to about 250 ms), `lcd.flush` (17 ms, waiting on a semaphore), SD reads (up to
  seconds) and GC all hold the GIL.
- The esp32 port uses synchronous BLE events with interlock (`mpconfigport.h:101-102`), so the
  NimBLE host task takes the GIL before running `Central._irq` (`extmod/modbluetooth.c:1262-1289`).
  BLE event handling therefore stops for as long as any of those calls runs. Notifications queue up
  in the 24 ACL buffers and are delayed; GATT procedures stall.

Fix:
- (S) Put `MP_THREAD_GIL_EXIT()`/`MP_THREAD_GIL_ENTER()` around the pure-C parts of
  `mod_c7map.c` `render_tiles`/`polyline`, `mod_gfx` `polyline`/`fill_poly`/`graph`, and the wait
  in `lcd_flush`. These touch no Python objects, and the caller's frame keeps the buffers alive.
  `c7map`'s static `s_buf` is not reentrant, which is fine while only the UI task calls it.
- (L) Add a FreeRTOS worker pinned to core 0 at moderate priority for map raster and LCD transfers,
  with a non-blocking `post()`/`busy()` API, as recommended in the author's unpublished notes on that project.

Confidence: high on the GIL path (read in the 1.29 tree). Medium on how much BLE suffers.

Status (2026-12-28, robustness agent): (S) fixed: `c7gil.h`, GIL released in
`c7map.render_tiles` / `render` / `polyline`, `lcd.flush` (copies, commands and DMA waits) and
large gfx fills, blits, graphs, polylines and polygons (list in gfx.md "GIL"; decision
261228-104227-28). (L) the core-0 worker: deferred.

Status (2026-12-30, map core-0 worker session, branch map-core0): (L) built for the map
raster (decision 261230-003452-106): `c7map.post` renders the map canvas on a FreeRTOS task
pinned to core 0 (priority 5, below the BT controller and Wi-Fi) that touches no Python object;
`c7map`'s static state became a per-renderer context (the `s_buf` reentrancy); MapView shows
the previous canvas while the worker draws and the page polls it. Measured on the C706: the UI
loop's longest pass gap during a render 8-9 ms with warm tiles (before: the whole 270-380 ms
render); the raster 3 % slower on core 0, the new map 60-100 ms later on the screen. LCD
transfers stay on core 1 (`lcd.flush` already releases the GIL; 10-17 ms). Splitting one render
across both cores was measured and not taken (decision 261230-003452-107). In the running
app the longest frame during a render fell from 430-1010 ms to 250-450 ms (the label pass,
Python, is what is left), but the loop was late by 0.5-0.9 s at the median anyway: the GNSS
parser took 7.8 s of the first 16 s after start, also on a999bdf (L2; maps.md "Core-0 raster
worker").

Status (2026-12-30, gnss-stall session): the in-app numbers above were taken with the bench's
10 ms GIL probe thread, which held the GIL most of the time (L2 status; decision
261230-034619-111). Without it the longest frame during a warm render is 47-96 ms, the label
collection 5-30 ms and the label pass 8-50 ms, the new map on the screen after 350-490 ms, and
the loop 6-10 ms late at the median (maps.md "Core-0 raster worker", correction).

### M1. GC timing is not controlled; it can run inside the BLE IRQ. Medium, effort S-M

- Measured on the unix port: a collection takes 1.7 ms with the app loaded (1.5 MB live). Large
  buffers are scanned word by word, about 0.24 ms per MB here (a 1 MB `bytearray` added 236 us).
  The tile cache (`pack.py:45`, 512 KB per pack, in the GC heap) and the track (M2) therefore add to
  every pause.
- On the S3 this means an estimated 50-150 ms per collection. The rowing computer measured
  120-170 ms on an S3.
- In 1.29 the heap starts at 64 KB and doubles when an allocation fails (`py/gc.c:295-379`,
  `MICROPY_GC_SPLIT_HEAP_AUTO`). Collections therefore happen whenever the heap fills: about every
  1-2 minutes at 15-25 KB/s.
- The allocation that triggers a collection can come from `Central._irq` (`central.py:828`,
  `bytes(d)` plus a tuple per notification), so the pause then runs on the NimBLE task, or it can
  land in the middle of a map frame.
- The sweep stops at each area's last used block, so the pause depends on the live data and
  fragmentation more than on a nominal heap size.

Fix:
- Call `gc.collect()` from the UI task right after a flush when no input is pending, at most every
  N seconds, and set `gc.threshold()` so automatic collections are rare.
- Give BLE notifications a preallocated ring of `bytearray`s so the IRQ handler does not allocate.
- Move the tile cache into a C-owned PSRAM arena (`heap_caps`), outside the GC heap and not scanned.
- On the device, measure collection time against live size before tuning.

Status (2026-12-28, robustness agent): fixed in `src/c706/main.py` (`gc_task`: collect right
after a UI frame when no input waits, at most every 10 s; `gc.threshold(1 MB)` as a safety
net) and `src/c706/maps/arena.py` + `mod_c7rt.c` (the tile cache and directories in
`c7rt.Buffer` memory, not scanned). Unix port, 2.4 MB live in 4 MB: 1.20 ms per collection;
+0.03-0.07 ms with a 512 KB `bytearray`, none with the `c7rt.Buffer`. The BLE notification ring
of preallocated buffers is for the BLE owner.

### M2. The track overlay grows by realloc and fragments the heap. Medium, effort S-M

`maps/overlay.py:42-43,79-80` appends to `array('i')`. MicroPython grows arrays by 8 items per
realloc (`py/objarray.c:397-402`), so the 144 KB point array is reallocated every 4 points (8 s), as
are the three thinned copies.

Measured: 18 000 points (10 h at one point per 2 s) use 504 KB of heap. In a synthetic churn test
(small garbage at 20 KB/s, a 512 KB tile cache, the track), a fixed 3 MB heap at about 40 % use
failed to find 79 KB for a regrowth after 5.5 h (`MemoryError`). With 4 MB it survived, but a 1 MB
allocation then failed with 2.4 MB free. On the device the split heap would grow instead of failing,
doubling into free PSRAM.

Fix:
- Store the track as a list of fixed 1024-point `array('i')` chunks; per-chunk boxes already exist
  (`CHUNK=32`). Preallocate each thinned copy the same way.
- Set a planned ride length for budgeting (open question 5).

Status (2026-12-28, robustness agent): fixed in `src/c706/maps/overlay.py`: points in blocks
of 512 (4 KB each, allocated once, joined by a shared point), thinned copies too, and
decimation by 2 at 65,536 points (36 h at 2 s). A 24 h track appends in 545 ms on the unix
port with no allocation over 4 KB.

### M3. UART buffers are short next to the stalls above. Medium, effort S

`hal/device.py:222-223`:
- nRF RX 1 KB. At 384-512 B/s of ANT+ pages (6-8 sensors at 4 Hz), that holds about 2-2.7 s, and
  this link also carries the keys.
- GNSS RX 4 KB. At 1.1-2 KB/s of NMEA, that holds about 2-3.5 s.

A cold map view (H2), a GC during a city map redraw, or a burst of eMMC write latency can exceed
these. The IDF driver then drops bytes, and the parsers resync silently: keys and ANT+ pages are
lost.

Fix:
- Set the nRF `rxbuf=4096`. The ring is internal RAM, so this costs 3 KB more.
- Log `FrameParser.dropped`/`bad_crc` and GNSS `bad_checksum`/`sentences` once a minute.
- Cut the GNSS output (L2).

Confidence: high on the arithmetic; how often it happens depends on H2/H3.

Status (2026-12-28, robustness agent): fixed in `src/c706/hal/device.py`: nRF RX 6 KB (1 KB/s
worst x 4 s + 50 %), GNSS RX 12 KB (2 KB/s x 4 s + 50 %), 13 KB more internal RAM. Logging
`dropped` / `bad_crc` once a minute: for the drivers' owner.

### M4. Advert parsing runs inside the BLE IRQ, and the reconnect scan never stops. Medium, effort S

`central.py:829-831,943-954` build an `Advert` and parse its payload (`ble/adv.py:96-155`: a
generator, lists, UUID strings) inside `_irq`. That code runs on the NimBLE host task, under the
GIL, with a Python stack limit of 6144 - 1024 bytes (`MICROPY_PY_BLUETOOTH_SYNC_EVENT_STACK_SIZE`).

`sensors/manager.py:682-691` keeps a passive scan running at 10 % duty
(`central.py:112`) for the whole ride whenever any paired BLE sensor is absent, for example a strap
left at home. In a group ride that means tens of adverts per second, each one allocating, and
phones rotate their payloads.

Fix:
- In the IRQ, check the address against the set the scan owners want (or copy the raw bytes and
  queue them), and parse in the pump.
- After 5 minutes, duty-cycle the reconnect scan (for example 10 s per minute).
- Stop scanning once every sensor is connected (already done).

Status (2026-12-28, replay agent): done. `Central._irq` copies each scan result (address,
types, RSSI, up to 31 payload bytes) into a preallocated 32-slot ring (single producer /
single consumer indices; a waiting result of the same advertiser and type is overwritten;
`adv_dropped` counts overflow) and queues one constant marker; the pump parses the slots into
`Advert`s and calls the scan owners as before. Under the MicroPython unix port the IRQ path
runs with `micropython.heap_lock()` held (`tests/mpy/test_replay_advring.py`): no allocation.
The reconnect scan duty-cycles (battery review M1 status).

### M5. Device estimates leave out XIP from DIO flash and the 16 KB instruction cache. Medium, effort S to try

- The flash runs DIO 80 MHz (`sdkconfig.board:14-16`, fixed by the vendor bootloader), with
  `CONFIG_ESP32S3_INSTRUCTION_CACHE_16KB` (build sdkconfig).
- The VM, the gfx loops, NimBLE and the IDF all execute from flash. A 32-byte line fill over DIO
  takes about 2 us (estimate).
- Glyph bitmaps (frozen, about 7 KB per num200 digit) and frozen bytecode come through the 64 KB
  data cache from the same flash, competing with the PSRAM framebuffer.
- The 55x and 9 ns factors ignore all of this.

Fix:
- Try a 32 KB I-cache (costs 16 KB of SRAM).
- Mark the inner loops `IRAM_ATTR`: the capsule row kernel and flush, the blend span, the glyph
  blit and the polygon scan.
- Make "with and without" part of the first device bench, with `time.ticks_us()` around
  `frame()`, `render_tiles` and `lcd.flush`.

Confidence: low-medium; this is a modelling gap, not a measured loss.

Status (2026-12-28, robustness agent): estimates corrected in gfx.md ("Frame time on the
device", method per component, x1.2-1.5 for XIP) and maps.md. Trying a 32 KB I-cache and
`IRAM_ATTR` on the inner loops: deferred to the first device bench.

### M6. Startup and memory placement. Medium, effort S

- With the split heap, the GC heap takes from the largest free block of all default-capability
  memory. A `gfx.Surface` created later (the map canvas, on the first map view) can then fail in
  PSRAM and fall back to the GC heap (`mod_gfx.c:146-152`), where it is 300-450 KB of scanned,
  fragmenting data.
- `CONFIG_SPIRAM_TRY_ALLOCATE_WIFI_LWIP` is not set, so Wi-Fi and lwIP buffers will be in internal
  RAM when Wi-Fi lands. NimBLE is already internal (`BT_NIMBLE_MEM_ALLOC_MODE_INTERNAL`, 8 links,
  about 25 KB of pools), as are the 2 x 15 KB LCD bounce buffers, the 16 KB `c7map` `s_buf`, and
  5 KB of UART rings.

Fix:
- Create every Surface (framebuffer, map canvas) at boot, before `App()`.
- Log `heap_caps` free and largest block (internal and PSRAM) and `gc.mem_free()` at boot and once
  a minute.
- Set `SPIRAM_TRY_ALLOCATE_WIFI_LWIP=y` with the Wi-Fi work.

Status (2026-12-28, robustness agent): partly: `c7rt.heap()` returns internal / PSRAM free
and largest block for the boot and heartbeat logs. Creating every Surface at boot: deferred
(the map canvas belongs to the map page).

### L1. Key-to-screen latency. Low, effort S

`app.py:593-602` checks for events every 33 ms. `CONFIG_FREERTOS_HZ=100` (build sdkconfig) adds up
to 10 ms to each wait; c606-oss used 1000. Nothing wakes the UI when `on_key` queues an event.

Estimated: about 50-100 ms typical (reader wake-up of 10 ms or less, then up to 43 ms, then the
frame and flush). A key that arrives during a map redraw waits for it.

Fix: set an `asyncio.Event` in `on_key` and have the UI wait on it with a timeout. Consider
`FREERTOS_HZ=1000`.

BLE value to field: up to 250 ms (`POLL_MS`) plus a frame. GNSS fix to map: up to about 1.25 s
(poll interval, `MAP_MIN_MS`, 3 px threshold). Both are fine for a bike computer.

### L2. GNSS sentence set and byte-by-byte parsing. Low, effort S

`gnss.py:144-200` (fbe2950) walks every byte in Python. Measured cost is above: about 2 % CPU and
6 KB/s of garbage on the S3 (estimate). GSV is 10 of 17 sentences and about 60 % of the bytes, yet
it only feeds `sats_view`.

Fix: use `$PAIR062` to send GSV every 10 s (or never) and GSA every 5 s, which halves UART load,
CPU and garbage. A C tokenizer can come later if 5-10 Hz fixes are wanted.

Measured on the C706 (2026-12-30, map core-0 worker session, firmware a999bdf and branch
map-core0, app started from the REPL on a desk indoors, `tools/map_core0_app_bench.py` with
`BENCH_TASKS`; the bench drops the receiver's position puts through a small wrapper): `Gnss.feed` took 7.8 s of the first 16 s after start, 31 reads of up to 256
bytes, up to 0.72 s for one read; the asyncio loop was late by 0.5-0.9 s at the median with the
map idle. Much more than the 2 % estimated: this, not the map, set the UI's pace in that
setting. Not looked into further (why one read costs that much: the sentence mix indoors, the
EPO assist, or the telemetry puts); it deserves its own measurement on a ride.

Status (2026-12-30, gnss-stall session, branch gnss-stall): **no stall in a normal boot**; the
bench made it. The app now counts the readers' parse time and the loop's lateness itself
(`C706:PERF`, `tools/perf_watch.py`, diag.md "Run-time counters"). Measured on the C706
(verified on hardware 2026-12-30, desk by a window, 3D fix, paired ANT+ sensors absent):

- Normal boot, every GSV (firmware e384b45): 1.6 KB/s, 28 sentences/s; the parser 6.2 % of a
  core (5.6-7.1 % per 5 s window), the longest read 8-46 ms (median 11), the longest line 3-38
  ms; the loop (a 10 ms probe) 5 ms late at the median, 10 ms at p90, 25-62 ms at worst. The
  first window after start looked the same.
- Started from the REPL as the bench does, the bench's pieces one at a time: the task and
  parser wrappers and the position-put wrapper change little; the bench's Python thread that
  sleeps 10 ms at a time (its GIL probe) alone makes the parser 77-81 % of a core, 660-780 ms
  per read and the loop 430-630 ms late at the median. In the REPL without the app the same
  NMEA took 10.3 ms per 256 bytes alone and 588 ms with such a thread: `mp_hal_delay_ms` ends
  every sleep with a busy wait of up to one FreeRTOS tick (10 ms) that holds the GIL. The
  sentence mix, EPO (the file assist said "fix first"), the telemetry puts, GC (31-36 ms every
  10 s, `gc_task`), the sensor log (off) and nothing quadratic were it: the parse costs 36-38
  us per byte on the C706 with a fix and with a no-fix GSV flood alike.
- Still done (decision 261230-034619-110): GSV every 5 fixes, every fix while a sky view is
  on screen, its satellites parsed only then. Normal boot (firmware be205fa): 0.8 KB/s, 14
  sentences/s, the parser 2.5 % (2.4-3.2 %), the longest read 8 ms at the median (6-33 ms);
  the loop unchanged (5 ms median, 9 ms p90). The receiver acknowledged `$PAIR062,3,5` and
  `,1` and switched within a second.
- Not done: a C tokeniser or `@micropython.native` on `process()`. The byte scan is about a
  third of the parse (12.7 us per byte interpreted, 5.9 native, REPL); the rest is per-field
  Python. GSA stays at every fix. The bench's GIL probe is now off by default
  (`BENCH_GIL_PROBE`); entering the map page in the running app still shows one pass of about
  1 s (the first render after start; for the map owner).

### L3. CRC-16 computed byte by byte in Python. Low, effort S

`nrf.py:186-190` (about 4 ms/s on the S3, estimate) and `fit.py:56-67` (most of the H1 repair cost).

Fix: add a 30-line C helper (`crc16_xmodem`, `crc16_fit` over a buffer) to the c706gfx cmodule.
MicroPython's `binascii` only has `crc32`.

Status (2026-12-28, robustness agent): `c7rt.crc16_xmodem(data, crc=0)` and
`c7rt.crc16_fit(crc, data)` exist (`mod_c7rt.c`, checked against the Python versions under the
unix port); switching `nrf.py` and `fit.py` to them is for their owners.

### L4. Touch polling. Low, effort S

`devices/touch_axs.py:133-165` does five I2C transactions every 33 ms, about 1 ms per poll
(estimate), so 3 % CPU, even with the backlight off. `hal/device.py:144` sets
`timeout=100000` (100 ms per transaction), so a stuck bus would block for 100 ms on every poll.

Fix: poll at about 10 Hz idle, 30-50 Hz while touched and 2-5 Hz with the backlight off. Back off
after repeated failures. Use a 5-10 ms I2C timeout.

### L5. Time to first screen. Low, effort S

Estimated 3-4 s from power-on:
- `CONFIG_SPIRAM_MEMTEST=y` (several hundred ms for 8 MB, estimate);
- a 1 s Ctrl-C window (`c706_boot.py:35`);
- eMMC mount;
- `App()` (17.5 ms on the unix port from `.mpy`, about 0.5-1 s on the S3, estimate);
- the nRF handshake (bounded at 1.5 s), 150 ms panel reset and touch init (up to 3 x 100 ms
  retries);
- the first full frame.

The screen stays black throughout; there is no splash.

Fix: disable the memtest; overlap the Ctrl-C window with HAL bring-up (or shorten it); draw a
minimal splash right after `lcd.init()`.

Status (2026-12-28, robustness agent): partly: a splash ("Starting") is drawn and flushed
right after `lcd.init()` (`Display.splash`), the FIT repair no longer runs before the first
screen. The memtest and the Ctrl-C window are unchanged (owner question 4).

### L6. Graph auto-range and reset in Python. Low, effort S

`ui/graphbuf.py:122-132` scans every column for each column it pushes. `reset()` replays up to 600
History samples per graph cell on page entry: an estimated 10-20 ms per cell on the S3, so a 3-graph
page adds about 50 ms to the page switch.

Fix: keep a running min/max (recompute only when the evicted column held the extreme), and replay
from the cell's own ring.

### L7. FIT fsync and eMMC write latency are unmeasured. Low, effort S

`recorder.py:452-460` syncs every 10 s and at every event, from the stats task. eMMC write latency
can spike to tens or hundreds of ms (untested on this part), and VfsFat with `FF_FS_TINY` shares one
sector window between the FIT file and map reads.

Fix: measure the worst case on the device. Issue the sync right after a UI flush. Keep the 10 s
cadence.

## Good as is (keep)

- gfx core:
  - integer only, no allocation, everything honours the clip;
  - bench results match the docs;
  - the S3 estimates are derived carefully and cross-checked against Xtensa assembly.
- Fonts are frozen `bytes`: they live in flash, outside the GC heap. This was the rowing computer's
  biggest GC cost.
- LCD flush:
  - internal DMA bounce buffers with the copy overlapping the DMA;
  - 64-byte cache lines;
  - a bounded wait (200 ms) instead of a spin.
- Dirty-rectangle rendering; frames between polls allocate nothing, which `tests/test_ui_mpy.py`
  asserts on the real interpreter.
- Bounded buffers:
  - telemetry: preallocated rings (`History`, NP and grade rings in `array`);
  - BLE: queue of 64 that drops the oldest notifications; at most 48 adverts kept; callbacks run in
    the pump, which yields every 8 events;
  - controls and ANT+: bounded lists (`recent`, `scan_results`).
- The FIT writer buffers in RAM and appends whole messages with periodic fsync, so a cut-off file
  is always repairable. Only the repair's cost and timing need work (H1).
- Map overlays are thinned per zoom with 32-point chunk boxes, and the transform is in C.
- The GNSS and nRF parsers use preallocated line and frame buffers, bounded line length and no
  per-field allocation.
- Frozen image: 2.41 MB in a 15 MB `ota_0`; app bytecode about 300 KB and fonts 418 KB. Room to
  spare. The only waste is the unused frozen `aioble`, `webrepl`, `mip`, `requests` and `espnow`
  (about 30 KB).
- The MicroPython gate in `tools/test.sh`, with real-interpreter allocation checks.

## Open questions for the owner

1. Should the C FATFS mount with fast seek (decision 15, option 2) be done before maps ship, rather
   than after a device measurement? H2 suggests it is needed for country-sized packs.
2. Heading-up map: are 10-15° rotation steps, and north-up below walking speed, acceptable?
3. What is the longest ride to plan memory and recovery for (10 h, 24 h brevets)?
4. Keep the 1 s Ctrl-C window on every boot, or move REPL access to the key-B path only?
5. Will Wi-Fi ever run during a ride? That decides the internal-RAM budget (M6).
6. Is the eMMC's FAT cluster size known? Reading the boot sector on a unit gives the real cost of a
   seek without fast seek.
