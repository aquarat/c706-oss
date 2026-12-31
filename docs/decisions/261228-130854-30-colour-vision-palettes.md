# Colour-vision palettes: standard, red-green, blue-yellow, high contrast

- Status: accepted
- Decided by: owner (asked for the setting and the palette list); agent build session (the
  colours, the checks)
- Date: 2026-12-28
- Extends 261228-110637-26 (zone colours on a lightness ramp, zone badges); supersedes
  nothing.

## Context

Decision 26 made one zone palette that stays apart under simulated colour-vision deficiency
(CIE76). Measured again with CIEDE2000, its weakest pairs are HR Z2 green / Z3 orange for
deutans (dE00 12.0) and power Z3 green / Z4 yellow for protans (12.4); Machado's deutan
simulation also brings HR Z3 / Z4 within 9 L*. The semantic colours (ok green, warn amber,
bad red) merge for protans and deutans (dE00 7-9), and at night the magenta route and the
light-blue ridden track merge for deutans (dE00 6). The owner asked for a palette setting.

## Decision

- One module, `c706.ui.palette`, holds every colour that carries meaning: zone colours (HR,
  power, the plain graph colour), ok / warn / bad / rec / fair (GNSS signal) / accent /
  plain graph per theme, the high-contrast chrome overrides, and the map overlays (route,
  ridden track, position arrow). `c706.ui.theme` keeps the neutral chrome and builds one
  Theme per (day/night, palette); `c706.maps.style.colour()` takes the overlays from the
  palette. A test fails on any `rgb(...)` or 16-bit colour literal in drawing code outside
  the allowed files.
- Setting `palette` (Display > Colour vision): `standard` (decision 26, unchanged pixels),
  `redgreen` (deutan / protan: zones grey, blue, sky, yellow, orange, rust, aubergine; HR Z4
  yellow; ok blue, warn amber, bad vermilion; route cyan by day, amber at night over a grey
  track), `blueyellow` (tritan: zones grey, teal, light teal, pale pink, pink, red, maroon; ok
  teal, warn pink, bad red; night route pink over a light-grey track), `contrast` (black
  captions and dividers by day, white at night, deeper semantic colours, stronger graph
  fills, standard zones). Applies at once (`App.set_setting` -> `palette.select`, new theme,
  restyle and a full redraw); no restart.
- Checks (`tests/test_ui_palette.py`): Machado 2009 (severity 1) in linear RGB on the
  RGB565-quantised colours, CIEDE2000. In the palette's target vision: neighbouring zones
  dE00 >= 15 and any two zones >= 15 (standard and contrast: neighbours >= 11, normal vision
  for the rest), neighbours >= 12 L*, ink >= 4.5:1; ok / warn / bad >= 15 apart; black on
  warn >= 4.5:1; status icons on the bar >= 3:1; route / track >= 20 apart and >= 8 from every
  base map colour. Measured minima (neighbours / any pair): red-green HR protan 27/21, deutan
  29/24, power protan 25/21, deutan 18/18; blue-yellow tritan HR 22/22, power 22/19.
- Meaning never on hue alone: zones step in lightness and carry the "Z4" badge; the status
  bar uses shapes (dot, ring, struck ring, PAUSED pill, stroke over a lost sensor, bar under
  a low one, hole in the GNSS pin); banners are words; GNSS signal is also bar height; the
  route is wider than the track.

## Why

A setting costs a few hundred bytes of tables and no frame time (the RGB565 arrays are built
once per palette). Each palette uses the colour axis its viewers keep (blue-orange for
red-green, red-teal for tritan) plus lightness. 15 dE00 is about six just-noticeable
differences: zone colours are recognised one at a time, at a glance, in changing light.

## Consequences

Goldens `palette_<name>_day|night|paused|map_night` (16). The standard palette keeps
decision 26's colours and every older golden. Not done: a check on the real panel in sun
(bring-up.md "Owner checks in person"); simulation is no substitute for a colour-blind
rider's opinion; the diagnostic self-test screens keep their fixed colours (they print the
result in words).
