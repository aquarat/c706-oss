# Status-bar battery: the percentage with a small mark, or the gauge, not both

- Status: accepted
- Decided by: owner (the request); agent (status-bar session) for the details
- Date: 2026-12-30

## Context

The bar showed the battery twice: "87%" and a 26 px gauge filled to the same level. The owner:
"the battery indicator should either be the battery percentage remaining (with a tiny vertical
battery icon next to it that acts as a visual aid as to what the number represents more than
an indicator) or the battery icon (the current battery icon, in this case it communicates the
state of the battery), not both (configurable in settings, default to battery percentage)."

## Decision

- **Setting `battery_show`** in settings.json: `percent` (default) or `icon`. Menu: Display >
  Battery ("Percentage" / "Icon"), after Radar. The bar reads the setting with its other state,
  so a change shows on the next poll frame. There is no web settings page to mirror it on.
- **`percent`:** the number, then the mark at the right margin. The mark (`draw.battery_mark`)
  is a solid upright battery 8 x 14 px. It never shows a level: at that size a level cannot be
  read, and the owner asked for a label.
- **`icon`:** the gauge as it was (26 x 13 px, fill by level), without the number.
- **Charging** (`charging` channel true, put by `c706.power` only for a fresh charging state):
  the existing bolt. In `percent` it stands before the number, 14 px high, in the text colour;
  in `icon` before the gauge as before, now 2 px clear of the body (it touched it).
- **Low:** at 15 % or less (`draw.BATT_LOW`, the gauge's existing rule) the number and the
  mark take the palette's `bad` colour; in `icon` the fill does, as before. The battery
  banners keep their own steps (20 / 10 / 5 %, `c706.power`).
- **No reading:** "--" and the mark in the bar's grey; in `icon` the empty outline as before.

## Why

- Number before mark, mark in the corner: the battery stays where it was in both modes, and
  it is the order phones use.
- The bolt before the number, not between the number and the mark: beside the mark the white
  bolt and the white block ran together at 1x. Before the number it reads "charging, 87 %".
- Colour for low rather than another symbol: the bar already uses `bad` for a low sensor
  battery and a lost sensor, and a third element was what the owner wanted removed.
- No fixed width for the number: the icons move by a digit's width when the level passes
  100, 10 or becomes known, as they did before.

## Consequences

- At 87 % the battery takes 48 px in `percent` and 26 px in `icon`; it took 68 px.
- Red digits on the black bar have less contrast than white ones (the palette's `bad` on
  `bar_bg`); legibility in sunlight is unverified on a C706.
- Golden strip `status_battery.png` (ten states); tests in `tests/test_ui_statusbar.py`.
