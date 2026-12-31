# Text in a fixed width steps down a size before it is shortened

- Status: accepted
- Decided by: agent (UI session, owner request)
- Date: 2026-12-28

## Context

Sensor names, menu labels, titles and notifications were cut with an ellipsis as soon as they
did not fit in the role's one font (goldens `sensors_list`, `sensors_detail_power`,
`menu_profile`). The owner's rule: wherever the UI shows a string in a fixed width, first step
the font down through the smaller sizes, down to a floor that is still readable in that
context, and only then shorten with an ellipsis. The font set had only 14, 18 and 24 px regular
and 18, 28 and 38 px bold, so a 28 px bold title had no bold size between 28 and 18.

## Decision

- One helper: `c706.ui.text.fit_text(ladder, text, max_w) -> (font, shown, width)` and, on the
  app's `Fonts`, `fit(role, text, max_w)` and `fit_wrap(role, text, max_w, lines)`. Each role
  has a ladder of the same weight, largest first (`text.FIT`): title / body_bold 28b, 24b, 21b,
  18b; body 24, 21, 18; small 18, 16; cap / bar 18b, 16b; big 38b, 32b, 28b, 24b.
- Floors: 16 px for text read while riding (field captions, banners, bar labels, second lines
  of menu rows), 18 px for menu rows and titles. The 14 px font is never used for fitted text
  (it stays for the map attribution).
- Six fonts are added to the frozen set (ui16, ui16b, ui21, ui21b, ui24b, ui32b; 143 812 bytes
  of font data, under 1 % of ota_0). Existing fonts regenerate byte-identical.
- Results are cached per role, width and text (nested dicts, no tuple keys), so a cached call
  allocates nothing on MicroPython; the cache is cleared when it holds 160 entries.
- Menu rows: the value gets what the label leaves (at least half the row), then the label fits
  the rest. A menu title is centred when it fits between margins as wide as the back arrow's,
  otherwise left-aligned after the arrow.
- Field values (digits) already step down the digit ladder and are never shortened; text
  values in a field now step down the text fonts (not below 18 px) before an ellipsis.

## Consequences

- Goldens `menu_profile`, `sensors_list`, `sensors_list_night` and `sensors_detail_power`
  changed (full labels at a smaller size instead of an ellipsis). New goldens
  `textfit_*` show long sensor names with one size (before) and fitted (after).
- Mixed sizes in one list are accepted as the price of showing whole names.
