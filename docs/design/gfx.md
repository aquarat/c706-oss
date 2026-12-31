# gfx: drawing core, MicroPython binding, host twin and fonts

The `gfx` module draws everything on the C706's 320x480 RGB565 screen: fills, anti-aliased
lines and polylines, polygons, circles, text from pre-rendered fonts and zone-coloured graphs.
The contract is in `architecture.md` ("Native module gfx", "Font file .c7f", "Glue between
native modules") and `firmware/cmodules/c706gfx/core/c7gfx.h`. Decisions:
`261227-232737-11-gfx-integer-rendering-and-psram-surfaces.md` and
`261227-232726-11-noto-sans-bitmap-fonts.md`.

## Files

| Path | What |
|---|---|
| `firmware/cmodules/c706gfx/core/c7gfx.h` | public C API (contract + additions at the end) |
| `core/c7gfx_int.h` | internal helpers: RGB565 blend, span fill, integer sqrt, clip helpers |
| `core/c7gfx.c` | surfaces, clip, fill, blend, rect, blit, pixels, AA circles/rings/rounded rects |
| `core/c7draw.c` | Wu lines, capsule lines and polylines, even-odd polygon fill |
| `core/c7text.c` | `.c7f` parsing, UTF-8, 4-bit glyph blending |
| `core/c7graph.c` | zone-coloured history graph |
| `mod_gfx.c`, `mod_gfx.h` | MicroPython binding; `c7_gfx_get_surface()` / `c7_gfx_get_font()` for other bindings |
| `sim/hostmods/_c7lib.py`, `gfx.py` | ctypes loader and the host twin of the module |
| `tools/fontbuild.py` | TTF/OTF to `.c7f` and frozen font modules |
| `assets/fonts/noto-sans/`, `assets/fonts/adwaita-sans/` | source fonts and their OFL licences |
| `src/c706/fonts/` | generated font modules and `get(name)` |
| `tools/gfx_bench.py` | host benchmark |
| `tests/test_gfx_*.py`, `tests/golden/gfx/` | tests and golden images |

## Conventions

- Pixels are RGB565 in native little-endian `uint16`, row-major, stride = width.
- Integer coordinates are **pixel centres**: `line(0, 0, 9, 0)` lights pixels 0..9 fully;
  a polygon `(2,3) (12,3) (12,13) (2,13)` fills pixels x 2..11, y 3..12.
- Sub-pixel geometry inside the core (and in the `_fx` C functions) is Q8 (1/256 px).
  Distances and per-pixel accumulators are Q16. Coverage is 0..255; blending uses a 5-bit
  weight, exact per channel (`bg + floor((fg - bg) * a / 32)`), with green handled in the same
  32-bit word (`0x07E0F81F` spread).
- **No floating point anywhere** in the core, so host and device produce identical pixels; the
  golden images and the MicroPython parity test depend on this.
- No allocation in the core. Polylines use about 2.5 KB of stack (a 512-byte coverage row, 32
  cached segments of 56 bytes), polygons about 1.1 KB (a 16-row bit set).
- Right shifts of negative numbers are assumed arithmetic (GCC on both targets); left shifts of
  possibly negative values are written as multiplications (C99 UB otherwise; UBSan checks it).
- Every primitive honours the clip rectangle (`set_clip`/`clear_clip`, clamped to the surface).
  Coordinates from Python are clamped to ±2^20 by both bindings.

## Primitives

- **Fills** (`fill`, `fill_rect`, `hline`, `rect`): 32-bit stores, 4x unrolled, after aligning
  to 4 bytes; full-width rectangles are one contiguous span. `vline` writes with the stride.
- **`blend_rect`**: one multiply per pixel (`b*(32-a) + f*a`, precomputed `f*a`); on the S3 this
  compiles to a 12-instruction zero-overhead loop.
- **`line(width=1)`**: Wu's algorithm in Q16, end points exact; the major axis is pre-clipped
  (also to where the minor coordinate is within one pixel of the clip), so far-away end points
  cost nothing. Horizontal and vertical lines are exact fills.
- **`line(width>1)` and every `polyline`**: distance-based capsules (round caps). For each pixel
  centre the distance to the segment gives coverage `clamp(w/2 + 0.5 - d)`. A polyline is the
  **union** of its capsules: coverage is max-accumulated per row and blended once, so joins
  are round with no double-blended seams, and self-overlaps blend once. Width 1 polylines use
  the same path (tent profile, like Wu). Cost control (decision
  `261227-235515-11-faster-map-rasteriser.md`):
  - Rows are processed in 16-row bands with up to 32 cached segments (clipped to the visible
    area plus a margin first; segments inside it are accepted without dividing). Segments
    still reaching into the next band carry over with their set-up; only segments starting in
    a band are set up. A band with more than 32 is streamed row by row.
  - Each cached segment keeps its along/across coordinates (Q16) at the band's first row and
    the chunk's first column; a row's start values come from 32-bit multiplies, and along a
    row they are incremented. Rows outside a segment's reach are skipped before the call.
  - In the caps, fully covered pixels skip the square root; the anti-aliased rim takes its
    distance from a 257-entry table of `sqrt(d^2 / r^2)` with linear interpolation (well under
    1/256 px; the exact integer root below a ratio of 1/64). The start cap of a segment that
    continues the polyline is skipped: it is the same disc as the previous segment's end cap.
  - The touched columns of a row are kept as up to 8 spans; the flush blends only those.
- **Hairlines** (C only, `c7_hairline_fx`, used by c7map for lines up to 1.25 px): Wu at
  sub-pixel positions with one 32-bit division per segment. Along each segment's major axis it
  covers the pixels whose centres lie in `[start, end)` (the last segment also its end), so a
  straight run draws every column once; segments are clipped to the clip grown by 2 px.
- **`fill_poly`**: even-odd, sampled at pixel centres. Rows are handled in 16-row bands with one
  bit set per row (512 columns per chunk): every edge crossing the band is set up once (exact x
  at its first row in the band, 32-bit division when it fits, then a Q16 slope per row) and
  toggles its rows; the bit sets are then scanned with count-trailing-zeros. XOR toggles do not
  depend on order, so there is no crossing limit, no sort and no edge cache. Edges are not
  anti-aliased.
- **`circle`, `ring`, `fill_round_rect`, `round_rect`** (shared "round shape" rasteriser):
  per row, four integer square roots find the empty, partial and full column ranges; only
  the rim pixels compute a distance. Outlines are the difference of two discs, so a 1 px
  outline lies just inside the filled disc's edge. Round rectangles put the disc centres on a
  core rectangle; outlines thicker than the radius get square inner corners.
- **`blit`**: per-row `memmove`, clipped on both sides; overlapping self-blits work in either
  direction. A negative `sx` / `sy` moves the destination instead, so a source window that
  hangs over the source's edge copies only the part that exists. Drag scrolling and map panning
  (decision 261228-235951-45) are built on this: menu rows from an off-screen row ring, the map
  from a snapshot at the drag offset; no new primitive was needed.
- **`graph`**: one sample per column, newest at the right (`values[head]`), older to the left
  with ring wraparound (`head` is taken modulo the ring size). If the rectangle is wider than
  the ring, the left part stays empty. `-32768` leaves a column empty. Values are clamped to
  `[vmin, vmax]` (`vmax <= vmin` is treated as `vmin + 1`); zone indices above the palette
  use its last colour; `zones=None` means zone 0. Heights are Q8, so the top pixel of a column
  is blended by its fraction. Mode 1 draws each sample's step joined at half-way heights to its
  neighbours, 2 px thick, both ends anti-aliased vertically; steep steps are 1 px wide
  (column-wise drawing), a known look.
- **`text`**: UTF-8 (malformed bytes, overlong forms, surrogates and values beyond U+10FFFF
  become U+FFFD), glyph lookup by direct index for dense runs or binary search, missing glyphs
  drawn as the font's `?` (skipped if it has none). Glyph rows are blended two pixels per byte,
  with fast paths for empty (0x00) and solid (0xFF) bytes. Returns the full advance even when
  clipped.

## `.c7f` details beyond architecture.md

- Glyph placement: bitmap top-left = `(pen_x + xoff, y + ascent - yoff)`: `xoff` is the left
  bearing, `yoff` the height of the bitmap's top row above the baseline (FreeType
  `bitmap_left`/`bitmap_top`).
- **Header flag bit1 (extension):** `yoff` is an unsigned byte measured down from the top of the
  line (`top = y + yoff`). `fontbuild.py` sets it only when a glyph rises more than 127 px above
  the baseline (today: `num200`). Fonts without it are unchanged.
- `c7_font_parse` checks magic, flags (bit0 required, only bits 0..1 known), table length, code
  points strictly increasing, and every bitmap inside the data. Errors raise `ValueError` with
  the code: -1 short, -2 magic, -3 flags, -4 order, -5 range.

## Python API notes (both bindings)

As in architecture.md, plus:

- `gfx.NO_DATA` (-32768).
- `Surface.deinit()` frees the pixels at once (otherwise the finaliser does); later calls raise
  `ValueError`.
- `Surface.pixel(x, y)` returns a pixel (IndexError outside), `pixel(x, y, c)` sets one (clipped).
- `Surface.fill_round_rect(x, y, w, h, r, c)`, `round_rect(x, y, w, h, r, c, t=1)`,
  `ring(x, y, r, t, c)`.
- Keyword arguments work for `rect`, `line`, `polyline`, `circle` and `blit` (the ones with
  defaults); the other methods are positional only on the device, and the host twin marks them
  positional-only too so the simulator rejects the same calls.
- Coordinates must be ints (floats raise `TypeError`); colours are truncated to 16 bits;
  `alpha` and `width` are clamped to 0..255.
- `xy`, `values` and `palette` accept `array('h')`/`array('H')` or an even-length bytes-like
  object (int16 little-endian); `zones` accepts bytes, bytearray or `array('B')` at least as
  long as `values`. On the device a buffer must be 2-byte aligned (`ValueError` otherwise).
- `Font(data)` keeps a reference to `bytes` (frozen bytes stay in flash); other buffers are
  copied once into a `bytes` on the device (the host always copies).
- `Surface.buffer()` is a `'B'` memoryview of `w*h*2` bytes. The Surface also has the buffer
  protocol. **On the device the view does not keep the Surface alive**: keep the Surface
  referenced while the view is in use.

## Memory on the device

Surfaces the app keeps (PSRAM): the 320x480 framebuffer (300 KB), the map tile canvas (456 KB at
margin 48), the map pan snapshot (same size, from the first pan) and the list-menu row ring
(320x672, 430 KB, from the first menu); see ui.md.

`Surface(w, h)` allocates its pixels with `heap_caps_aligned_alloc(64, w*h*2,
MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT)`, outside the GC heap (MicroPython's ESP32 port grows its
GC heap from the same IDF heap on demand, so allocate the framebuffer early). If PSRAM is
missing or full it falls back to `m_malloc` (GC heap). Other ports use `m_malloc`. The object
itself is a small GC object with a finaliser. Until the final pass of 2026-12-28 the firmware
actually linked the `m_malloc` variant (no `ESP_PLATFORM` in the copy that is linked,
[build.md](build.md)); surfaces were then in the GC heap, which on this port also lies in
PSRAM, so the QEMU address check could not tell. Fixed; QEMU's `c7rt.heap()` check now
tells the variants apart.

Other large long-lived buffers use `c7rt.Buffer(n, kind)` (`mod_c7rt.c`, 2026-12-28): bytes
from `heap_caps_malloc` (PSRAM, or internal DMA RAM with kind 1), outside the GC heap, so the
collector does not scan them. The map tile cache (512 KB), the pack directories and the SD
read staging buffer use it through `c706.maps.arena.buffer()`; elsewhere (CPython, a build
without c7rt) that is a `bytearray`. Measured under the unix port with 2.4 MB live in a 4 MB
heap: `gc.collect()` 1.20 ms, 1.23-1.27 ms with a 512 KB `bytearray`, 1.10-1.12 ms with a
512 KB `c7rt.Buffer` (best / mean of 5). The review measured 0.24 ms per scanned MB on this
host; at the x60 device factor the cache alone would add 7 ms to every collection.

## Fonts

`tools/fontbuild.py all` regenerates `src/c706/fonts/*.py` and `build/fonts/*.c7f` from Noto Sans
(variable, weights 400..700), with Adwaita Sans filling in arrows, triangles, the check mark and
the clockwise arrow. The digit fonts come from Noto Sans with a width axis
(`assets/fonts/noto-sans-wdth/`) at width 62.5, ExtraCondensed (decision
261228-110636-26; `fontbuild.py one --width`). `c706.fonts.get(name)` returns a cached
`gfx.Font`; `fit_num(text, w, h)` returns the largest digit font that fits.

| name | px | weight | set | height / ascent | bytes |
|---|---|---|---|---|---|
| num200 | 200 | 700 | digits (condensed) | 148 / 146 | 81 184 |
| num160 | 160 | 700 | digits (condensed) | 118 / 116 | 52 041 |
| num138 | 138 | 700 | digits (condensed) | 103 / 101 | 38 927 |
| num120 | 120 | 700 | digits (condensed) | 88 / 87 | 29 408 |
| num104 | 104 | 700 | digits (condensed) | 77 / 76 | 22 264 |
| num90 | 90 | 700 | digits (condensed) | 66 / 65 | 16 680 |
| num78 | 78 | 700 | digits (condensed) | 58 / 57 | 12 879 |
| num66 | 66 | 700 | digits (condensed) | 49 / 48 | 9 441 |
| num56 | 56 | 700 | digits (condensed) | 42 / 41 | 6 890 |
| num48 | 48 | 700 | digits (condensed) | 36 / 36 | 5 146 |
| num40 | 40 | 700 | digits (condensed) | 28 / 28 | 3 489 |
| num34 | 34 | 700 | digits (condensed) | 24 / 24 | 2 627 |
| ui14 | 14 | 400 | ui | 20 / 15 | 12 693 |
| ui16 | 16 | 400 | ui | 23 / 18 | 14 970 |
| ui18 | 18 | 400 | ui | 26 / 20 | 16 320 |
| ui21 | 21 | 400 | ui | 30 / 23 | 20 697 |
| ui24 | 24 | 400 | ui | 34 / 26 | 25 044 |
| ui16b | 16 | 700 | ui | 23 / 18 | 14 681 |
| ui18b | 18 | 700 | ui | 26 / 20 | 17 325 |
| ui21b | 21 | 700 | ui | 30 / 23 | 22 497 |
| ui24b | 24 | 700 | ui | 34 / 26 | 26 214 |
| ui28b | 28 | 700 | ui | 39 / 30 | 36 583 |
| ui32b | 32 | 700 | ui | 45 / 35 | 44 753 |
| ui38b | 38 | 700 | ui | 53 / 41 | 60 552 |
| ui14h | 14 | 400 | ui, halo | 20 / 15 | 17 048 |
| ui16bh | 16 | 700 | ui, halo | 23 / 18 | 19 452 |
| ui18bh | 18 | 700 | ui, halo | 26 / 20 | 22 586 |
| icons | 14 | | 10 symbols | 14 / 12 | 1 156 |
| **total** | | | | | **653 547** |

ui16, ui16b, ui21, ui21b, ui24b and ui32b are the in-between sizes of the text-fit ladders
(`c706.ui.text.FIT`, docs/design/ui.md "Text that fits"); they add 143 812 bytes.

The map label fonts (`c706.fonts.MAP`, [map-labels.md](map-labels.md); 60 242 bytes): halo
twins of ui14, ui16b and ui18b (`fontbuild.py` grows every glyph's coverage by one pixel all
round, a 3 x 3 maximum: bitmap 2 px larger, `xoff - 1`, `yoff + 1`, same advance), drawn in the
map background colour under the text; and `icons`, ten 14 px symbols drawn in
`fontbuild.py` (`ICONS`: cafe, pub, water, toilets, bike, repair, flag, peak, danger, star) at
U+E000..U+E009 (`c706.fonts.icons.CODES`). `fonts.get()` serves them; they are not in
`fonts.NAMES` (the self-test's text pages).

"digits" = `0-9 : . - + % /` and space, tight metrics (ascent = ink top of the set, so the
digits fill `y .. y + ascent`); no `?`, so other characters measure 0. "ui" = ASCII, Latin-1,
`– — ‘ ’ “ ” • … ′ ″ € ™ −`, arrows `← ↑ → ↓ ↔ ↕ ↻`, `▲ ▶ ▼ ◀ ● ✓` (217 glyphs), font metrics.
Coverage is quantised linearly to 4 bits.

## Tests

```
.venv/bin/python -m pytest tests/test_gfx_*.py -q          # about 0.3 s
.venv/bin/python tests/test_gfx_golden.py --update         # after an intended rendering change
```

- `test_gfx_primitives.py`: fills and their clipping edges (including odd alignment and huge
  values), exact blending, rect, clip API, blit (clipping, sub-rectangles, overlapping
  self-blits), Wu end points and ink per column, far-away and thick lines, cap shape, polyline
  joins (a square with extra collinear points gives identical pixels), dense polylines
  (streaming path), surfaces wider than one chunk, polygon exactness, even-odd holes, a comb
  with 80 crossings per row, circles (symmetry, area), rings, round rects, argument errors,
  `deinit`.
- `test_gfx_text.py`: every parse error, UTF-8 decoding (2/3/4-byte, invalid, truncated,
  overlong, surrogates), missing glyphs, alpha and placement, the top-relative flag, clipping
  at odd columns, generated fonts (cache, tabular digits, coverage of symbols, big fonts' layout,
  `fit_num`).
- `test_gfx_graph.py`: ring order and wraparound, windows shorter and longer than the ring,
  gaps, clamping, palette clamp, fractional tops, line mode joins and gaps, clipping equals the
  unclipped image inside the clip, argument errors.
- `test_gfx_golden.py`: three 320x480 scenes (`page`: six-field data page with graphs, `map`:
  water/park polygons, roads 1..6 px with casings, a route, marker and labels, `big`: 200/160 px
  digits and the 38 px title font), compared pixel for pixel.
- `test_gfx_mpunix.py`: runs one script under the MicroPython unix port (which has `mod_gfx.c`
  compiled in, `tools/mpunix.sh`) and under CPython with the host twin; results, error types
  and a pixel hash must match. Skipped when `build/mpunix/micropython` is missing; rebuild it
  after core changes or it compares against old code.
- Sanitizers: `tools/hostlib.sh --san`, then run the tests with
  `C706_GFXLIB=build/host-san/libc706gfx.so LD_PRELOAD="$(gcc -print-file-name=libasan.so)
  $(gcc -print-file-name=libubsan.so)" ASAN_OPTIONS=detect_leaks=0` and `pytest -s` (pytest's
  capture hides the sanitizer report otherwise). Last run 2026-12-27 (gfx, maps render and UI
  golden tests): 84 passed, no reports.
- The polyline test against a float union-of-capsules reference allows one 5-bit blend step per
  pixel; the hairline test checks sub-pixel placement, collinear joins and clipping.

## Performance

`tools/gfx_bench.py` on the development host (Apple M1 Max, 3.0 GHz, gcc 16 -O2), net of the
Python/ctypes call overhead (about 1.2 us), 2026-12-27, after the rasteriser changes of
`261227-235515-11` (before them: line w3 7.2 us, w6 9.2 us, polyline w1 65 us, w4 144 us,
fill_poly 36 us). "px" is the number of pixels the operation changes. Map views are measured
separately in `docs/design/maps.md`, "Performance".

| operation | host us | px | host ns/px | S3 estimate |
|---|---|---|---|---|
| fill 320x480 | 6.0 | 153 600 | 0.04 | 4-5 ms (PSRAM write bound) |
| fill_rect 150x100 | 0.7 | 15 000 | 0.05 | 0.4-0.5 ms |
| blend_rect 320x480 | 26.6 | 153 600 | 0.17 | 10-14 ms |
| blit 320x480 | 8.2 | 153 600 | 0.05 | 8-10 ms (PSRAM to PSRAM) |
| text num120 "12:34" | 10.6 | 11 432 | 0.93 | 0.5-0.7 ms |
| text ui18, 30 chars | 2.6 | 1 428 | 1.8 | 0.15 ms |
| line w1 (Wu), 300x200 | 0.9 | 501 | 1.8 | 0.05 ms |
| line w3, 300x200 | 5.8 | 1 509 | 3.9 | 0.3 ms |
| line w6, 300x200 | 7.7 | 2 537 | 3.0 | 0.4 ms |
| polyline 200 points w1 | 46 | 3 028 | 15 | 2.5 ms |
| polyline 200 points w4 | 77 | 7 686 | 10 | 4 ms |
| fill_poly 400 points | 23 | 62 585 | 0.37 | 2-3 ms |
| circle r=100 filled | 19.6 | 31 733 | 0.62 | 1.5 ms |
| circle r=100 outline | 30.3 | 1 200 | 25 | 1.7 ms |
| fill_round_rect 300x100 | 4.3 | 29 800 | 0.14 | 1 ms |
| graph 300x150 columns | 15.2 | 21 592 | 0.70 | 1 ms |
| graph 300x150 line | 5.4 | 1 426 | 3.8 | 0.3 ms |

The S3 column is an **estimate, not measured**: compute-bound work scaled by about 55x (clock
12.5x, instructions per clock about 4-5x lower on the in-order LX7), cross-checked against the
Xtensa assembly of the hot loops (`xtensa-esp32s3-elf-gcc -O2`: blend 12 instructions per
pixel, capsule coverage about 30 per pixel plus about 15 for the row flush); fills, blends and
blits are bounded by octal PSRAM through the cache, assumed 40-80 MB/s. The host vectorises
some loops, so its blend and fill numbers understate the ratio. The C part of a full data page
(clear, six values, one graph, labels) is about 8-12 ms by this scaling; that is not the frame
time (below). The core's code size for the S3 is 15.5 KB (`-O2`).

### Frame time on the device (estimate, corrected 2026-12-28)

The table above is the C drawing only. A frame also has a Python part, the C part runs from
flash through a small instruction cache, and the LCD flush follows. Method, per component:

| component | method | factor |
|---|---|---|
| Python (page logic, formatting, dirty rectangles) | time under the MicroPython unix port from `.mpy` (`build/mpunix/micropython`) | x60 (40-80): `asyncio.sleep(0)` round trip 1.88 us here against 0.118 ms measured on an S3 at 240 MHz (rowing-computer D51) |
| C drawing | host time x55 (above), or callgrind instructions x9 ns (maps.md) | then x1.2-1.5 for XIP: code and frozen glyphs come from DIO 80 MHz flash through a 16 KB instruction / 64 KB data cache (a 32-byte line fill about 2 us); the hot loops fit the cache, the first pass over a glyph set or a map style does not. Measured 2026-12-30 (decisions 261230-025824-108, -109): single-core REPL benches run the same with a 32 KB cache or code in PSRAM, while in the app, with both cores busy, map jobs ran 25-30 % shorter and page-switch frames 3-17 % shorter; both kept as they are for their RAM cost |
| LCD flush | 20 MHz WR, 8-bit bus, 2 bytes per pixel | 0.1 us per pixel plus about 1.5 ms per full screen of window commands and band copies |
| tile I/O (map, cold tiles) | bytes / 4.5-6.9 MB/s (c606-oss, reads into internal DMA RAM; maps.md "Tile I/O") | plus about 1 ms per tile of command overhead |

| frame | Python | C (incl. XIP) | flush | total (estimate) |
|---|---|---|---|---|
| data page, full / page switch | 19 ms (12-25) | 10-18 ms | 17 ms | 45-60 ms |
| data page poll frame (4 Hz) | up to 12 ms | 2.5-6 ms | 1-3 ms | 15-21 ms |
| graph page, full | 14 ms | 12-15 ms | 17 ms | 43-46 ms |
| map, canvas reused (blit + overlays) | 4 ms | 8-16 ms | 16 ms | 28-36 ms |
| menu drag frame (rows from the ring, 320x392 blit, rows window flush) | under 2 ms | about 7 ms (PSRAM) | 13-14 ms | 20-25 ms |
| map pan frame (snapshot blit, buttons, scale) | | 7-10 ms | 11-12 ms | 25-28 ms |
| map redraw, Oakham z15 | 4 ms | 85-107 ms | 16 ms | 105-127 ms |
| map redraw, Bristol z15 with buildings | 4 ms | 277-347 ms | 16 ms | 300-370 ms |
| + cold tiles (Bristol z13, 145 KB) | | | | + 25-40 ms with fast seek and DMA staging (decision 261228-104226-28); seconds without (c606-oss 2.4 s per 9 tiles) |

None of this has been measured on a C706. The first device bench should put
`time.ticks_us()` around `App.frame()`, `MapView.render` and `lcd.flush` (which returns its own
time), with and without a warm cache.

## GIL

The esp32 port runs NimBLE's host task as a second MicroPython thread that takes the GIL to
deliver each BLE event, so a C call that holds the GIL delays BLE. Since 2026-12-28 (decision
261228-104227-28, `firmware/cmodules/c706gfx/c7gil.h`) these calls release it around their
pure-C part (arguments parsed and checked first, no Python object touched, errors raised only
after the GIL is back):

| call | released when |
|---|---|
| `c7map.render_tiles`, `c7map.render` | always (the map raster, up to about 300 ms) |
| `c7map.polyline` | 64 points or more |
| `lcd.flush` | always: band copies, window commands and the DMA waits (1-17 ms) |
| `Surface.fill` | surface of 16 K pixels or more |
| `Surface.fill_rect`, `blend_rect`, `blit`, `graph` | rectangle of 16 K pixels (`C7_GIL_MIN_PX`) or more |
| `Surface.polyline` | 64 points or more |
| `Surface.fill_poly` | 32 points or more |
| `c7route.Router.run` | always: the slice runs on the core-0 worker and the caller waits for it ([routing.md](routing.md)) |

Text, lines, circles and small rectangles keep it (the release costs a few microseconds and
possibly a task switch). `MICROPY_PY_THREAD_GIL` is 1 in the esp32 port's `mpconfigport.h`; the
unix port has no GIL and the macros compile to nothing.

Releasing the GIL lets BLE events through, but the UI task still waits for the call. The map
canvas is therefore drawn on a FreeRTOS task on core 0 (`c7map.post`, decision
261230-003452-106, [maps.md](maps.md) "Core-0 raster worker"), which touches no Python
object and never takes the GIL. `core/c7map.c` keeps its working state in a `c7map_ctx_t`:
`c7map.render_tiles`, `render` and `polyline` use one static context (UI task only), the
worker its own, so the route overlay can be drawn on core 1 while core 0 rasterises tiles.
The drawing core (`c7draw.c`, `c7gfx.c`) has no static state.

## Not done / open

- Nothing has run on the C706 yet; the S3 numbers above are estimates. Measure with a
  `time.ticks_us()` loop on the device once `lcd` works.
- Polygon edges are not anti-aliased.
- Polylines and polygons still scan all their points once per 16-row band (cheap tests; set-up
  happens once per segment for polylines, once per edge and band for polygons); very long
  routes should be pre-clipped or chunked (the map overlays are).
- Graph line mode draws steep steps 1 px wide.
- `Surface.buffer()` does not keep the Surface alive on the device.
- No gamma correction in glyph or line coverage.
