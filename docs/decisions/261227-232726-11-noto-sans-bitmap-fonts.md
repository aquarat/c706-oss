# Bitmap fonts from Noto Sans, frozen as bytes

- Status: accepted (digit font set superseded by 261228-110636-26-condensed-digits-and-field-sizing.md)
- Decided by: agent (graphics builder session)
- Date: 2026-12-27

## Context

The data pages need big, changing numbers that must not jiggle as digits change, plus UI text
with Latin-1, arrows and a few symbols. Fonts are pre-rendered into `.c7f` files
(architecture.md, "Font file .c7f") and must stay out of the GC heap (the rowing computer kept
748 KB of fonts on its heap, scanned by every collection).

## Decision

- Source font: **Noto Sans** (variable, weights 400..700; SIL OFL 1.1), copied with its licence
  to `assets/fonts/noto-sans/`. Its digits are tabular in every weight. Glyphs it lacks (arrows,
  triangles, the check mark, the clockwise arrow) come from **Adwaita Sans** (OFL 1.1,
  `assets/fonts/adwaita-sans/`) at the same size and weight.
- Set (`tools/fontbuild.py all`): digit fonts `num200 num160 num120 num96 num72 num56 num44
  num34` (bold, only `0-9 : . - + % /` and space, **tight metrics**: ascent/descent are the ink
  extents of that set, so a value can be centred in its cell by its visible height); UI fonts
  `ui14 ui18 ui24` (regular) and `ui18b ui28b ui38b` (bold) with ASCII, Latin-1 and symbols,
  using the font's own ascender/descender. 418 KB in total (num200 and num160, for one- and
  two-field pages, and ui38b, for the music title and lap banner, were asked for by the UI).
- Each font is a generated module `src/c706/fonts/<name>.py` holding `DATA = (b'...')`. Frozen,
  the bytes stay in flash; `gfx.Font` keeps a reference and never copies `bytes`.
- Glyph placement in `.c7f`: `xoff` is the left bearing, `yoff` the distance from the baseline up
  to the bitmap's top row (bitmap top = `y + ascent - yoff`). Glyphs rising more than 127 px
  above the baseline (the 200 px digits) do not fit the i8, so header flag bit1 (an extension,
  requested for architecture.md) makes `yoff` an unsigned byte from the line top instead
  (bitmap top = `y + yoff`); fontbuild sets it only when needed.
- Coverage is quantised linearly to 4 bits (no gamma).

## Why

Tabular digits are the property that matters most for a bike computer's numbers; Noto Sans has
them by default, covers Latin-1, is open-licensed and was already on the build host. Inter-based
Adwaita Sans has the symbols but proportional default digits. Bold digits read better outdoors.
Frozen bytes keep about 200 KB of constant data off the heap.

## Consequences

- Changing sizes or characters is an edit of `FONT_SET`/`CHARSETS` in `tools/fontbuild.py` and a
  rerun; the golden images (`tests/golden/gfx/`) change with it.
- The digit fonts have no `?`, so other characters measure 0 and draw nothing in them.
- Cyrillic, Greek and CJK are not included; Noto Sans covers Cyrillic and Greek if wanted later.
