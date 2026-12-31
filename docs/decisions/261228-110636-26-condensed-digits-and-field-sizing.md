# Condensed digit fonts, a finer size ladder, one size per row

- Status: accepted
- Decided by: agent (UX review fix session)
- Date: 2026-12-28

## Context

UX review H3 and M1 (docs/reviews/261228-ux-review.md): with Noto Sans Bold digits (advance /
digit height 0.78) every half-width cell was width-bound, so layouts 4 to 10 all drew 53 px
digits; power and distance were a size smaller than their neighbours because their templates
("8888", "888.8") covered rare values; the ride timer fell to 24 px after an hour; the ladder
jumped 72 -> 56 -> 44 -> 34.

## Decision

- Digit fonts (`num*`) are built from Noto Sans with a width axis (`NotoSans[wdth,wght]`,
  OFL, `assets/fonts/noto-sans-wdth/`) at width 62.5 (ExtraCondensed), weight 700: advance /
  digit height 0.63. Text fonts stay Noto Sans normal width.
- Ladder of 12 sizes, about 15 % apart: num200 160 138 120 104 90 78 66 56 48 40 34 (digit
  heights 146 116 101 87 76 65 57 48 41 36 28 24 px). num200, num160, num120, num56 and num34
  keep their names.
- Templates cover the common range: power "888", distance "88.8". A longer text steps down
  only while it lasts, plus 10 s of hysteresis (`WIDE_HOLD_MS`), so 999/1000 W does not
  flicker.
- Durations past an hour: "h:mm:ss" in the cell's font when it fits, else "h:mm" in that font
  with the seconds in a digit font at most half as tall (baseline-aligned), else "h:mm" alone.
- One value size per row: the digit cells of a row use the smallest font any of them picked
  (`pages.data.uniform_rows`, data and map pages).

## Why

Riders pick fewer fields to get bigger numbers; with the condensed face the field count now
matters (layout 6 half cells: 53 -> about 87 px digits). Garmin and Karoo both use narrow
numerals. Keeping the shapes of Noto (same family as the text) keeps the look consistent.

## Consequences

Flash: the digit fonts grow from 250 025 to 280 976 bytes of .c7f data (+30 951 bytes, 12
fonts instead of 8). Every golden with digits changed. The obsolete num96, num72 and num44
modules were removed.
