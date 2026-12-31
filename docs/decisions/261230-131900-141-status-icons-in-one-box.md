# Status-bar icons share one 16 px box and an even pitch

- Status: accepted
- Decided by: owner (the request); agent (status-bar session) for the details
- Date: 2026-12-30

## Context

The owner: "make sure the connectivity icons are all the same size (bluetooth, lightning bolt,
heart, position)." Measured on the old bar (ink, anti-aliased fringes left out): bolt 10 x 15
on rows 8 to 22, heart 15 x 14 on rows 9 to 22, rune 11 x 19 on rows 7 to 25, pin 13 x 17 on
rows 5 to 21 (3 px higher than the rest). Their slots were 18 or 20 px wide. The icons are
drawn by `c706.ui.draw` with gfx primitives; the icon font (`fonts/icons.py`) holds only map
symbols, so nothing is rebuilt with `tools/fontbuild.py`.

## Decision

- **One box:** `draw.ICON` = 16. Every status icon is drawn from the top-left corner of a
  16 x 16 px box, vertically centred in the 32 px bar (rows 8 to 23).
- **The four named, and the padlock, are exactly 16 px high** and centred in the box: bolt
  12 wide (wider and with a blunt tip, so its last row has ink), heart 15, rune 11, pin 13,
  padlock 13 (`draw.padlock`, was 15 high and drawn in the status bar).
- **Round marks are 15 px across:** crank and cog as before; the ride-state ring and the
  recording dot grow from 13 to 15 px, the size the struck ring already had.
- **Even pitch:** `statusbar.PITCH` = 20 px per slot (the box and 4 px), for every icon, from
  the battery leftwards: pin, phone, padlock, then the sensor icons.
- **Meanings unchanged:** colours and states of record 261228-011038-19 (connected, searching,
  lost stroke, low bar), the pin green with a hole on a fix and plain grey searching, the
  padlock while touch is locked. The pin's hole is now the bar's background colour (it was
  black, which showed on the night bar).
- **Left out when they do not fit:** as before, the leftmost sensor kinds first; the bound is
  now the ride state plus 8 px (the page dots are gone, decision 261230-131900-139).
- **Layout:** clock at 8 px, 10 px, the ride state; from the right: 8 px margin, the battery
  (decision 261230-131900-140), 4 px, the slots.

## Why

- Equal height is what reads as "the same size" in a row; the test measures it.
- The heart is 15 px wide, not 16: at the full width it was the heaviest shape in the row.
  The bolt and the rune are narrow by nature; making them wider distorts them.
- Equal pitch, not equal gaps between inks: slots that do not depend on the shapes keep the
  row steady when an icon comes or goes.
- 20 px: with the dots gone, a riding bar with the padlock, the phone and all four sensor
  kinds has about 60 px to spare. The worst case (PAUSED, the struck ring, the padlock, the
  phone, a charging 100 %) still shows three of the four sensor kinds.

## Consequences

- Every golden with a status bar changed, in rows 0 to 31 only.
- `draw.heart`, `draw.gnss` and `draw.ble` take the box's corner instead of a centre and a
  size; the status bar was their only caller.
- Not seen on a C706.
