# UI and app

The application layer: pages of data fields, the map, music and GNSS pages, menus and
settings on the device, popups, the status bar, and the `App` object that wires
telemetry, ride, recorder, input and drawing together.

Code: `src/c706/app.py`, `main.py`, `input.py`, `config.py`, `phone/media.py`,
`ui/`. Tests: `tests/test_ui_*.py`. Screenshots: `tests/golden/ui/` (they are the
golden images of the tests, so they always show what the code draws).

| | | | |
|---|---|---|---|
| ![](../../tests/golden/ui/day_page1_power_hr.png) | ![](../../tests/golden/ui/night_page1_power_hr.png) | ![](../../tests/golden/ui/day_page5_graphs.png) | ![](../../tests/golden/ui/day_page2_eight.png) |
| page 1: power graph, HR zone colour | night theme | three large graphed fields | eight fields |
| ![](../../tests/golden/ui/day_page6_altitude.png) | ![](../../tests/golden/ui/map_oakham_day_heading.png) | ![](../../tests/golden/ui/map_oakham_night_north.png) | ![](../../tests/golden/ui/big_two_fields.png) |
| altitude page | map page, heading-up (test pack) | map page, night, north-up | two fields: 160 px digits |
| ![](../../tests/golden/ui/big_one_field_zone.png) | ![](../../tests/golden/ui/day_page3_map.png) | ![](../../tests/golden/ui/music_playing.png) | ![](../../tests/golden/ui/ride_summary.png) |
| one field, zone colour, 200 px | map page without packs | music page | ride summary |
| ![](../../tests/golden/ui/menu_main.png) | ![](../../tests/golden/ui/menu_page1.png) | ![](../../tests/golden/ui/menu_layout.png) | ![](../../tests/golden/ui/menu_number_ftp.png) |
| page menu | page editor | layout picker | number editor |
| ![](../../tests/golden/ui/popup_power_off.png) | ![](../../tests/golden/ui/popup_end_ride.png) | ![](../../tests/golden/ui/banner_lap.png) | ![](../../tests/golden/ui/banner_notification.png) |
| power-off popup | end ride | lap banner | notification banner |
| ![](../../tests/golden/ui/rides_list.png) | ![](../../tests/golden/ui/rides_detail.png) | ![](../../tests/golden/ui/rides_detail_end.png) | ![](../../tests/golden/ui/rides_totals.png) |
| Menu > Rides | a ride's summary | its end: file, sync, delete | totals |
| ![](../../tests/golden/ui/rides_detail_merge.png) | ![](../../tests/golden/ui/rides_merge_confirm.png) | ![](../../tests/golden/ui/rides_merge_progress.png) | ![](../../tests/golden/ui/rides_list_unreadable.png) |
| a ride next to another: merge | the confirmation | merging | unreadable parts in the list |
| ![](../../tests/golden/ui/graph_hr_day.png) | ![](../../tests/golden/ui/graph_power_night.png) | ![](../../tests/golden/ui/graph_elevation_distance.png) | ![](../../tests/golden/ui/graph_hr_reading.png) |
| heart rate graph | power graph, night | elevation by distance | reading line |

Layouts: `layout_1.png`, `layout_2.png`, `layout_3t.png`, `layout_4.png`,
`layout_7.png`, `layout_10.png`; other screens: `menu_pages.png`,
`menu_field.png`, `menu_categories.png`, `menu_profile.png`,
`menu_choice_theme.png`, `screen_status.png`, `music_no_phone.png`,
`day_page1_before_start.png`, `night_page3_map.png`, `night_page5_graphs.png`,
`day_page4_climb.png` and `night_page4_climb.png` (the climb page without a route),
`rides_list_night.png`, `rides_list_reading.png`, `rides_delete_confirm.png`,
`rides_detail_graphs.png`, `graph_<hr|power|elevation|temperature|speed>_<day|night>.png`,
`graph_progress.png`, `graph_not_recorded.png`; strips: `status_battery.png` (the status
bar's battery states), `page_hint.png` (the page position after a page change); the
keyboard (`keyboard_*.png`, "Text entry" below) and the map installer (`maps_*.png`,
`wifi_networks.png`, [map-install.md](map-install.md)).

## Screen layout

320x480 portrait. A 32 px status bar on top; the content area below it is
448 px. Layouts (`ui/layouts.py`) are rows of one or two cells sharing the height
equally, with 1 px dividers: `1`, `2`, `3`, `3t`, `4`, `5`, `6`, `7`, `8`, `10`
(names as in architecture.md). Map pages put 0..4 fields in a strip under the
map (96 px for 1..3 fields, 2 x 80 px for 4).

With the HR and / or power bar on (below), their strips are reserved at the top
and bottom and pages get the height in between (`App.content_rect(cfg)`); every
page type lays itself out in that rectangle.

Status bar (`ui/statusbar.py`): on the left the clock and the ride state (red dot
recording; red ring struck through when the ride runs but nothing is written;
amber "PAUSED" / "AUTO" pill; grey ring before the start). On the right, from the
edge: the battery, the GNSS pin (green with a hole with a fix, plain grey
searching), the phone rune when a phone is connected, a padlock while touch is
locked (pages only), the sensor icons. It redraws only when one of those changes
(the clock once a minute). The page position is not in the bar: it shows under
it for 2 s after a page change ("Page hint" below, decision
261230-131900-139).

Icons (decision 261230-131900-141): every icon is drawn in a box of 16 x 16 px
(`draw.ICON`), vertically centred, in slots 20 px apart (`statusbar.PITCH`), so
they are the same height and evenly spaced. The pin, the rune, the heart, the
bolt and the padlock are exactly 16 px high (11 to 15 px wide, centred in the
box); the round ones (crank, cog, the ride-state ring and dot) are 15 px across.
What an icon's colour and shape mean is unchanged.

Battery (decision 261230-131900-140; setting `battery_show`, Display > Battery;
golden `status_battery.png`, below):

- `percent` (default): the number ("87%") and after it a small upright battery
  mark, 8 x 14 px. The mark is a label that says what the number is; it never
  shows a level.
- `icon`: the battery gauge alone (26 x 13 px, filled to the level), no number.
- Charging (`charging` channel true, from `c706.power`): a bolt before the
  number, or before the gauge.
- Low, at 15 % or less (`draw.BATT_LOW`, the gauge's rule as before): the number
  and the mark, or the gauge's fill, in the palette's `bad` colour.
- No reading yet: "--" and the mark in grey, or the empty gauge.

![](../../tests/golden/ui/status_battery.png)

The bar ten times, top to bottom. Percentage: 87 % riding; 100 % charging
before the start; 12 %; 12 % charging; no reading; night, 64 %. Icon: 87 %;
100 % charging; 12 %; no reading.

Sensor icons (decision 261228-011038-19; golden `status_sensors.png`): with
paired sensors, one icon per paired kind from `app.sensors.summary()`, right to
left power (bolt), heart rate (heart), e-bike (a wheel with a bolt in it, 15 px
across in the 16 px box, `draw.ebike`; goldens `status_ebike.png`,
`status_ebike_low.png`; [ebike.md](ebike.md)), speed / cadence (crank), shifting (cog):
coloured while connected, grey while searching or connecting, grey with a red
stroke when lost, a red bar underneath when a connected sensor of that kind has
a low battery (<= 20 % or reported low / critical; for the e-bike: the bike's
own battery). Icons that do not fit
between the ride state and the other icons are left out (shifting first, then
the crank, `statusbar.ORDER`; this
takes the PAUSED pill, the struck ring, a phone, the padlock and a charging
100 % together). The list is read once a second and kept as one int, so frames
between polls still allocate nothing.
Without paired sensors the heart and bolt show while `hr` / `power` have data.

![](../../tests/golden/ui/status_sensors.png)

## HR and power bars (`ui/bars.py`)

Decision 261228-100839-20, after a Karoo add-on the owner uses. Off by default
(existing layouts unchanged); on in the simulator (board defaults, below).

| | | | |
|---|---|---|---|
| ![](../../tests/golden/ui/bars_day_page1.png) | ![](../../tests/golden/ui/bars_night_page1.png) | ![](../../tests/golden/ui/bars_map_day.png) | ![](../../tests/golden/ui/bars_missing_sensors.png) |
| both bars, day | night | map page | sensors missing |
| ![](../../tests/golden/ui/bars_hr_only.png) | ![](../../tests/golden/ui/bars_power_only_medium.png) | ![](../../tests/golden/ui/bars_full_scale.png) | ![](../../tests/golden/ui/bars_music.png) |
| HR only | power only, medium, instant | past the scale: label before the end | music page |

- Each bar is a line across the screen (4 px thin, 8 px medium) over a grey track
  (theme divider colour), filled as far as the value is within its scale, in the
  zone colour of the value (the field zone palette, `theme.zone_line`).
- HR strip directly under the status bar; the power line is centred 24 px (5 %
  of 480) above the bottom edge and its strip reaches the edge. A strip is the
  line or the label's digit height plus 6 px: 19 px with labels (both bars leave
  396 px of content), 10 / 14 px without.
- Label: the integer value in the bar font (ui18b), 4 px after the end of the
  fill, or 4 px before it when it would pass the right edge, clamped to the
  screen (`bars.label_x`); drawn on a background box so it reads over the track.
- Missing or stale data (`tel.get` None, or the power source None): empty track,
  label "--" in the faint colour.
- Scales: HR `rest_max` = resting .. max HR (default) or `zones` = zone 1 floor ..
  max HR; power 0 .. `power_bar_max` % of FTP (default 150). Zone and FTP changes
  rescale at once (`App.restyle`).
- Power smoothing: `power_bar_avg` `0s` / `3s` (default) / `10s` reads the
  `power` / `power_3s` / `power_10s` source.
- Shown on data, map and music pages, not on menus or other full screens. A page
  with `"bars": false` in pages.json shows neither and gets the full content
  height (page menu: "Bars on this page", offered while a bar is on).
- Updating: read on the app's poll frames (4 Hz); a strip is redrawn and flushed
  only when its fill length, zone or label changed (`Bar.poll`), never the rest
  of the screen. Frames between polls do not touch the bars. A closed banner
  (which covers the HR strip) redraws the strips.

Settings menu: Display > HR and power bars (Heart rate bar, Heart rate scale,
Power bar, Power bar end, Power smoothing, Value labels, Thickness). Changing one
saves settings.json, reconfigures the strips and rebuilds the page screens.

## Radar bar (`ui/radar.py`)

Decision 261229-070000-46. Approaching vehicles from an ANT+ rear radar on a
20 px strip along the right (default) or left edge, over the page's content
rectangle (between the HR and power bars when they are on), shown only while
the radar reports vehicles. On by default (`radar_bar`), side `radar_side`;
Display > Radar ("Radar bar", "Bar side").

| | | | |
|---|---|---|---|
| ![](../../tests/golden/ui/radar_right_two_day.png) | ![](../../tests/golden/ui/radar_left_two_day.png) | ![](../../tests/golden/ui/radar_right_two_night.png) | ![](../../tests/golden/ui/radar_contrast_bars_day.png) |
| fast at 40 m, approaching at 100 m | left side | night | high contrast, with both bars |
| ![](../../tests/golden/ui/radar_map_approaching_day.png) | ![](../../tests/golden/ui/radar_clear_day.png) | ![](../../tests/golden/ui/radar_off_day.png) | |
| map page, one approaching | clear (2.5 s after the last one) | setting off | |

- Markers by range: top = 150 m or more, bottom = at the rider (a triangle in
  the text colour). Approaching: 14 x 12 px in the palette's `warn` (amber);
  fast: 14 x 18 px in `bad` (red) with an up chevron; both outlined in the text
  colour. The strip is tinted with the highest threat's colour blended towards
  the background by the theme's `graph_tint`, with a 2 px line of the full
  colour along its inner edge. Clear: `ok` (green; blue in the red-green
  palette), rider only.
- States on the poll frames (4 Hz): hidden (off, no radar, or data stale: the
  radar channels time out after 3 s), threat, clear for 2.5 s after the last
  vehicle (a new one returns to threat at once; a lost radar hides at once, no
  green).
- Sound hook: `App.sound("radar")` when the number of vehicles goes up
  (`"radar_fast"` when the highest threat is a fast vehicle, also when a vehicle
  already shown turns fast), `"radar_clear"` when clear starts; vehicle tones
  and clear tones each at most once every 2 s. A fast tone that falls inside
  that gap is owed and sounds when the gap ends, if a fast vehicle is still
  behind: one fast tone per fast threat (external review 261230 finding 05d).
- Redraws: only the strip is redrawn and flushed (20 x 448 px) when its
  picture changes (state, threat, a marker moving a range step); when the page
  draws under it, the strip is drawn again clipped to those dirty rectangles,
  with no extra flush; when it hides or moves, `page.uncover()` redraws only
  what was under it (data pages: the cells it touched; map pages: those cells
  and the map, from the tile canvas, at its pan offset; music page: its content).
  While the map is dragged, every pan frame blits over the map rectangle and the
  strip is drawn again on top; a strip hiding mid-drag is covered by a pan
  frame in the same frame. Never a full-screen redraw; frames between polls
  allocate nothing.
- Not over menus, editors or the ride summary; banners and popups draw over it.
- Unverified: the radar byte layout (no real radar decoded yet), legibility on
  the panel in sunlight, the sounds (no audio).

## Page hint (`ui/pagehint.py`)

Decision 261230-131900-139. The page dots left the status bar; the page position
shows for 2 s after every page change instead, in a small box centred under the
status bar.

![](../../tests/golden/ui/page_hint.png)

Top to bottom, each 250 ms after a page change: page 2 by day; the map page at
night; with the HR bar on; page 9 of 9.

- What: one dot per page 9 px apart, the current page's larger (r 4, the bar's
  text colour; the others r 2, grey), as they were in the bar; "9/9" with more
  than seven pages. The box is 24 px high, 10 px wider than the dots on each
  side (74 px for six pages), in the status bar's colours with the popups' edge
  colour as a 1 px outline (visible at night), its corners cut in steps.
- Where: centred, 6 px below the top of the page's content
  (`App.content_rect`): under the status bar, or under the HR bar's strip when
  that is on. It is clear of the pause frame, the radar strip (either side) and
  the map's buttons.
- When: `App.set_page()` with a new index, whatever asked for it (D / E, a
  swipe, a remote button, the climb page appearing). Each further change shows
  the new position and starts the 2 s again. Not at start-up, not when the
  pages are rebuilt, not with one page.
- It takes no input: keys and touches go to the page.
- Menus: not shown over a menu or another full screen; opening one ends it,
  and it does not come back when the menu closes. A remote's page key out of a
  menu closes the menu and shows it.
- Banners and popups: one that lies over the box's place wins. The box is not
  drawn while it is there, and shows for what is left of its 2 s if that one
  closes first. A banner at the bottom of the page (the usual place on pages
  with power or heart rate on top) does not affect it.
- Panning the map ends it at once, so pan frames never draw it.
- Redraws: a page change redraws the whole screen anyway; the box adds its own
  drawing (four or eight rectangles and the dots) and no flush. While it shows
  and the page draws under it (a cell changes, the map is drawn again), the box
  is drawn again in that frame with no rectangle of its own; it is opaque and
  has no anti-aliased edge, so drawing it twice never changes a pixel. When the
  time is over, `page.uncover()` redraws what lay under it, as for the radar
  bar: on a data page the cells it touched (the top row, flushed as one
  rectangle), on a map page those and the map from the tile canvas, on the
  music page its content. Never a full-screen redraw. The time is checked on
  poll frames, so the box goes 2.0 to 2.25 s after the change and frames
  between polls allocate nothing.
- Cost (`tools/drag_bench.py`, MicroPython unix port, 2026-12-30, median of
  `App.frame()`): a page change between two data pages 257 us without the box
  and 270 us with it, 153 600 px flushed either way; the frame it goes on 126 us
  against 58 us for a poll frame of the same pages, 41 781 px flushed (the top
  row) against 341; map pan frames after a page change 155 us, as without it.
  By the factors in "Drag scrolling" below that is under 1 ms more on a page
  change and about 2 to 4 ms plus a 4 ms flush once, 2 s later. Not measured on
  a C706.

## Text that fits (`ui/text.py`)

Decision 261228-100825-20. Every string shown in a fixed width goes through
`app.fonts.fit(role, text, max_w) -> (font, shown, width)` (or
`fit_wrap(role, text, max_w, lines) -> (font, lines)`): the largest font of the
role's ladder that shows all of the text, else the ladder's last font (the
legibility floor) with an ellipsis.

| role | ladder (px, b = bold) | used for |
|---|---|---|
| title | 28b 24b 21b 18b | menu and popup titles, summary values |
| body | 24 21 18 | menu row labels, status labels, map messages, artist |
| body_bold | 28b 24b 21b 18b | status values, notification title, "No phone connected" |
| small | 18 16 | menu values, second lines, popup and banner text, album |
| cap / bar | 18b 16b | field captions, status section headings, summary labels |
| big | 38b 32b 28b 24b | lap banner, navigation messages, GNSS field header |
| song | 38b 32b 28b 24b 21b | music title (wrapped, up to four lines) |

Floors: 16 px for what is read while riding, 18 px for menu rows and titles;
ui14 is not used for fitted text. Field digits keep their own ladder
(num200 .. num34, never shortened); text values in a field step down the text
fonts to 18 px before an ellipsis.

Results are cached per role, width and text in nested dicts (no tuple keys), so
a repeated call returns the same tuple and allocates nothing; the cache empties
itself at 160 entries. Field captions are fitted when the cell draws, which is
only on change. Menu rows give the value what the label leaves (at least half the
row); a long menu title is left-aligned after the back arrow instead of centred.

| | | | |
|---|---|---|---|
| ![](../../tests/golden/ui/textfit_sensors_before.png) | ![](../../tests/golden/ui/textfit_sensors_after.png) | ![](../../tests/golden/ui/textfit_detail_after.png) | ![](../../tests/golden/ui/textfit_captions.png) |
| one size per role (before) | fitted | long title, name value | captions beside units |

## Field cells (`ui/fieldcell.py`, `ui/graphbuf.py`)

Caption (source `short`, fitted beside the unit) left and unit right in an 18 px bold caption row; the
value centred in the rest of the cell in the largest digit font whose expected
text for the quantity and unit fits. Digit fonts are Noto Sans ExtraCondensed
Bold (decision 261228-110636-26), 12 sizes about 15 % apart: num200, 160, 138,
120, 104, 90, 78, 66, 56, 48, 40, 34 (digit heights 146, 116, 101, 87, 76, 65,
57, 48, 41, 36, 28, 24 px). Expected texts cover the common range: `888` for
watts, `88.8` for speed and distance, `88:88` for durations, `888` for heart rate
and cadence. Then:

- one size per row: the digit cells of a row use the smallest font any of them
  picked (`pages.data.uniform_rows`, data and map pages);
- a longer text (1000 W, 100 km) steps down to the size that fits it and keeps
  that size for 10 s after it last needed it (`WIDE_HOLD_MS`), so values around
  a boundary do not flicker;
- a duration past an hour shows `h:mm:ss` when it fits, else `h:mm` in the
  cell's size with the seconds in a digit font at most half as tall, else `h:mm`
  alone.

Default page 1 (layout 6) draws power and HR at num104 (76 px digits; before:
41 and 53 px), speed and distance at num90 (65 px; 53 and 41), timer and
cadence at num66 (48 px; the timer was 41 px and 24 px past an hour, now 48 px
with small seconds). A full-width cell draws "888" in num200 and speed in
num160. Digit
fonts hold digits and `:.-+%/` only, so texts with letters (compass heading,
music) use the text fonts. Stale or missing values show `--` in grey.

Zone badge (setting `zone_badge`, on by default): solid and graph cells show the
zone number ("Z4") in the caption row, an ink-coloured box on solid cells and a
zone-coloured box on graph cells, so the zone never depends on colour alone.

Styles (`pages.json` field `style`):

- `plain`: theme background.
- `graph` (sources with a history channel): the 1 Hz History of the channel is
  resampled into a ring of one column per pixel of cell width for the field's
  window (30..600 s): each sample adds `width` to an accumulator, a column is
  pushed every `window`; columns are means of their samples, zone = zone of the
  mean. Drawn as a pale fill (zone colours blended towards the background) and a
  2 px line in the full zone colours. Speed, cadence and altitude use one colour.
  The vertical range grows at once when a value would clip and shrinks by 1/8 of
  the gap per column, with floors: power 0..FTP, heart rate half of max HR..85 %
  of max HR, speed 0..30 km/h, cadence 0..100 rpm, altitude a span of 30 m.
- `solid` (sources with a zone model): the cell takes the current zone colour,
  text in `theme.zone_inks` (black or white per zone).

Zone colours (`ui/palette.py`, decision 261228-110637-26): grey, blue, green,
(yellow), orange, red, (purple) on a lightness ramp, L* power Z1..Z7 83 46 74 89
60 38 24, HR Z1..Z5 83 46 74 60 38. Any two zones differ by CIE76 dE >= 21 under
normal, protan, deutan and tritan vision (Machado 2009 simulation, RGB565),
ink contrast >= 5.3:1 on every zone (`tests/test_ui_zones.py`).

### Colour palettes (`ui/palette.py`, decision 261228-130854-30)

Every colour that carries meaning comes from `c706.ui.palette`: the zone colours
(HR, power, one "plain" colour for speed / cadence / altitude graphs), per theme
`ok` (GNSS fix, toggles on, start / resume banners), `warn` (PAUSED pill and frame,
lap banners, power icon), `bad` (lost-sensor stroke, low battery, alerts, danger
buttons), `rec` (recording dot, heart icon), `fair` (GNSS signal 30-39 dB-Hz),
`accent` (selection, buttons), `plain_graph`, the high-contrast chrome overrides,
and the map overlays (route, ridden track, position arrow; `maps/style.colour()`
asks the palette first). `ui/theme.py` holds only the neutral chrome and builds one
`Theme` per (day / night, palette), cached; `theme.get(name)` uses the selected
palette. `tests/test_ui_palette.py` fails on any `rgb(...)` or 16-bit colour literal
in drawing code outside `ui/palette.py`, `ui/theme.py`, `maps/style.py` (base map),
`diag/` (test patterns) and two scratch surfaces.

Setting `palette`, Display > Colour vision, applies at once (`App.set_setting` ->
`palette.select()`, a new theme, `restyle()`, a full redraw):

| palette | for | zones (Z1..Z7) | ok / warn / bad | route / track (night) |
|---|---|---|---|---|
| `standard` | everyone (default) | grey, blue, green, yellow, orange, red, purple | green / amber / red | magenta / light blue |
| `redgreen` | deuteranopia, protanopia | grey, blue, sky, yellow, orange, rust, aubergine (HR: grey, blue, sky, yellow, rust) | blue / amber / vermilion | amber / grey (day: cyan / blue-grey) |
| `blueyellow` | tritanopia | grey, teal, light teal, pale pink, pink, red, maroon (HR: grey, teal, light teal, red, maroon) | teal / pink / red | pink / light grey |
| `contrast` | sunlight, low vision | standard zones | deeper green / amber / red | dark pink / near-black (night: amber / white) |

The high-contrast palette makes captions and dividers black (day) or white
(night), stale values darker, status-bar grey brighter and graph fills stronger.

Checks (`tests/test_ui_palette.py`): each palette in the vision it is built for,
simulated with Machado, Oliveira and Fernandes 2009 (severity 1) in linear RGB on
the RGB565-quantised colours, distances in CIEDE2000 (dE00; 2.3 is a
just-noticeable difference side by side). Neighbouring zones >= 15 and any two
zones >= 15 (standard and high contrast: neighbours >= 11), neighbours >= 12 L*,
ink >= 4.5:1; ok / warn / bad >= 15 apart; black on warn >= 4.5:1; status icons on
the bar >= 3:1; white on accent >= 4.5:1; route against track >= 20 and both >= 8
from every base map colour. Measured minima, neighbours / any two zones:

| palette | normal | protan | deutan | tritan |
|---|---|---|---|---|
| standard HR | 27 / 26 | 19 / 19 | 12 / 12 | 19 / 19 |
| standard power | 27 / 26 | 12 / 12 | 17 / 12 | 19 / 18 |
| redgreen HR | 32 / 23 | 27 / 21 | 29 / 24 | - |
| redgreen power | 30 / 23 | 25 / 21 | 18 / 18 | - |
| blueyellow HR | 23 / 23 | - | - | 22 / 22 |
| blueyellow power | 22 / 19 | - | - | 22 / 19 |

Semantic colours, closest of ok / warn / bad (day, night): standard protan 8, 7 and
deutan 9, 8; redgreen protan 30, 36, deutan 21, 24; blueyellow tritan 25, 21. Route
against track at night for deutans: standard 6, redgreen 30. The standard HR Z3 /
Z4 come within 9 L* for deutans (Machado), which the red-green palette avoids with
a yellow Z4.

Colour is never the only cue: zones step in lightness and carry the "Z4" badge; the
status bar uses shapes (dot, ring, struck ring, PAUSED pill, stroke over a lost
sensor, bar under a low one, a hole in the GNSS pin with a fix); banners say what
happened in words; the GNSS signal is also bar height; the route is wider (4 px)
than the track (3 px).

| | | | |
|---|---|---|---|
| ![](../../tests/golden/ui/palette_standard_day.png) | ![](../../tests/golden/ui/palette_redgreen_day.png) | ![](../../tests/golden/ui/palette_blueyellow_day.png) | ![](../../tests/golden/ui/palette_contrast_day.png) |
| standard | red-green | blue-yellow | high contrast |
| ![](../../tests/golden/ui/palette_standard_map_night.png) | ![](../../tests/golden/ui/palette_redgreen_map_night.png) | ![](../../tests/golden/ui/palette_blueyellow_map_night.png) | ![](../../tests/golden/ui/palette_contrast_map_night.png) |

Units: a field without `unit` uses the source's default for the profile
(`Source.default_unit`, metric or imperial).

## Rendering and timing (`app.py`, `ui/screen.py`)

`App.frame()` runs at up to 10 Hz (and at once after input): it handles queued
input, timeouts of popups and banners, then renders. Field values are read
every 250 ms (`POLL_MS`), the rate the sensors deliver at; frames in between
only handle input and animations. The current screen draws only what changed
and adds dirty rectangles; overlapping rectangles merge, touching ones do not;
the pause frame, the radar bar, the page hint, the status bar, then any banner
or popup are drawn over it when something under them changed; then every dirty rectangle
goes to `hal.display.flush()`.

Measured (tests/test_ui_mpy.py, MicroPython unix port, 20-minute ride, page 1,
2026-12-28): frames between polls allocate 0 bytes on the MicroPython heap, with
and without the bars; poll frames allocate 1368 bytes on average, 1952 at most
without bars (the strings of changed values and the floats sources return; the
same numbers before and after the UX fixes, which poll alerts once a second),
and 1624 / 3200 with both bars on (measured again after the UX fixes,
2026-12-28). With the radar bar coming and going in the same ride (2026-12-29):
1592 / 2496 without bars, 1850 / 3584 with both; still 0 between polls. With the
status bar of decisions 261230-131900-139 to -141 and 30 s of page changes with
the page hint after that ride (2026-12-30): 1594 / 2496 and 1852 / 3616, and 0
between polls while the hint shows and when it goes. On CPython, 30 minutes of riding grows traced memory
by less than 16 KB (the recorder's buffers). A poll frame on page 1 flushes the
changed cells only (about 118 000 px when all six change). Frame times on the
device are not measured yet.

## Key map

Ride pages:

| key | click | hold |
|---|---|---|
| A | lap (while a ride is on) | power-off popup (about 2 s hold while a ride is on) |
| B | page menu (page items, then settings); closes a banner first | backlight off / on |
| C | start / pause / resume | end ride: Save / Discard / Resume |
| D | next page | on a page with a climb or route profile chart: scale in (shorter) |
| E | previous page | on a page with a climb or route profile chart: scale out (longer) |

Menus: A back, B close all menus, C select, D next item, E previous item
(wrapping); hold D / E to move two items per repeat. Number editor: E up, D down
(hold: big steps), C save, A cancel. Popups: power-off confirms with A, any other
key cancels, 8 s timeout; confirmations take C (yes) and A (no), with the key
letter on each button; End ride: Resume preselected, D / E move, C selects, A
resumes. While a ride is on, confirming presses and taps are ignored for a
popup's first second (`popups.ARM_MS`). Map "Zoom mode" (page menu, under Sounds: B, D, C): D zoom in,
E zoom out, A / B / C or 8 s leave. Chart scale (climb page): one step on the D / E
hold and one every 450 ms while held, "Scale 2 km" in the chart for 2 s; the page
menu has the same as "Climb scale" and "Profile scale". Any key wakes a dark backlight. A remote's
next / previous page (AXS, `c706.controls`) closes open menus and zoom mode and
changes the page (decision 261228-110638-26); "page N" did so already. While a
ride is on, menus close after `menu_timeout_s` (30 s) without input.

Touch (`c706.input.TouchTracker`, polled at ~30 Hz): tap (< 14 px movement),
long press (650 ms still), swipe (>= 45 px within 900 ms), drag (any stroke past
the 14 px slop, reported while it happens; below). Pages: swipe left /
right = next / previous page, swipe down = page menu, long press on a field =
edit that field (during a ride after confirming "Edit this field?" with C), long press
on the map = "Route here?" ([routing.md](routing.md), "UI"); map
+/- buttons, dragging the map pans it (a flick released within 200 ms is still
the page swipe), re-centre button; music control buttons. Menus: tap a row to
select it, title-bar arrow or swipe right = back, drag up / down = scroll (with
fling, at rest on a row). A stroke while the backlight is off only turns it on.
Decisions 261227-232629-14, 261228-235951-45.

Touch lock (`touch_ride`, Ride > Alerts and safety): with `map` (default) touch
on ride pages and popups is ignored while the ride runs and the speed is above
3 km/h, except the map's zoom and re-centre buttons and panning the map; `off`
locks those too; `on` never locks. Menus opened with a key keep touch. A padlock
shows in the status bar. With `off` the lock holds for the whole ride, not only
while it runs: the End ride popup pauses the ride, and a tap on "Save ride" while
moving must not end it (UX review 2 U4, external review 261230 finding 23d; with
`map` a paused ride still takes touch). Without a speed reading the lock stays as
it was at the last one, so losing the only speed source does not unlock touch
(finding 23e).

## Drag scrolling and map panning (decision 261228-235951-45)

**Events.** The app's `TouchTracker(drags=True)` turns a stroke past the slop into
`(EV_DRAG, DRAG_START / DRAG_MOVE / DRAG_END, drag)`; the `input.Drag` holds the
touch-down point (`x0, y0`), the point where the drag was recognised (`xs, ys`),
the latest point and `dx, dy` from `xs, ys`, a smoothed velocity `vx, vy` (px/s;
0 when the finger rested 100 ms before lifting), the duration `ms` and, at the
end, `swipe` (the SWIPE_* the stroke would have been, or 0). One `Drag` per stroke
owns its three event tuples and the queue keeps one pending DRAG_MOVE per stroke,
so samples allocate nothing. `App.handle` offers DRAG_START to the popup or the
top screen: a screen with `drag(ev)` that returns True gets the stroke's MOVE and
END; an END nobody claimed, or that the claimer returns False for, becomes the old
`(EV_SWIPE, dir, 0)`, so screens without `drag()` behave exactly as before. While
the top screen is `animating` the UI task renders at the poll rate; it polls touch
every 33 ms from the start of each pass (at least 8 ms of sleep), so a drag frame
of up to ~25 ms keeps 30 Hz.

**List menus** (`ui/menu.py`, every `ListMenu`). `scroll` is the content offset in
px (`top * 56` at rest, exactly the old positions, so menus are pixel-identical at
rest). A vertical drag on a list longer than the seven-row window follows the
finger, clamped to the list; on release the list glides on by velocity x 250 ms
(at most two screenfuls) and comes to rest on a row boundary (glide time constant
60 ms); if the selection left the window it moves to the nearest shown row, so
keys act on what is visible. Rows are rendered into a ring of 12 rows in one
off-screen surface shared by all list menus (`menu._RING`, 320 x 672, 430 KB of
PSRAM on first use; rows are drawn in place if it cannot be allocated), row i in
slot i % 12, and blitted at the offset; a row is rendered again only when its
selection state or the items change (`refresh()`, `full`) or it has left the ring.
A drag frame flushes only the rows window (320 x 398). Taps: the row under the
finger at the current offset; strokes past the slop never activate; a tap while
the list still glides more than 8 px only stops it. Sideways strokes stay swipes
(right = back). A key during a glide puts the list on the nearest row first.
A menu that rebuilds itself while being dragged keeps its offset.

**Map** (`ui/pages/map.py`, `maps/view.py`). A drag that starts on the map pans it
in screen space. `MapView.begin_pan()` composes the canvas of the last render with
the route, track and arrow into a second surface of the canvas size (456 KB for a
full-height map, kept); each drag frame is `pan_frame()` (a blit of that snapshot
at the drag offset, background where it has no pixels, integers only) plus the
buttons, scale and north indicator. The map is rendered properly on release, or when
the finger rests 250 ms while background shows (the drag continues from a fresh
snapshot). The pan is `pan_x, pan_y` in Z21 units (view centre minus position),
from `MapView.screen_to_world()` (inverse of the map rotation), passed as
`render(..., pan_x=, pan_y=)`: correct heading-up and north-up, kept across zoom
changes (zoom keeps the panned centre), the arrow drawn where the position is
(off-view is clipped). A stroke released within 200 ms of touch-down with swipe
travel is the page swipe (the pan is dropped), except under the touch lock, where
swipes stay locked and it pans. While panned, a re-centre button (target symbol,
top left, under the zoom-mode hint when that shows) puts the position back; the
map re-centres by itself 20 s after the last pan with a ride on (60 s otherwise)
and when the page is left.

**Measured** (`tools/drag_bench.py`, MicroPython unix port with the built-in gfx
and c7map, App with a fake display, median of App.frame(), 2026-12-29; the test pack
`oakham.c7m`; allocation is the most any frame between field polls allocated):

| frame | unix port | allocated | flushed px | S3 estimate |
|---|---|---|---|---|
| menu drag, rows in the ring | 26 us | 0 B | 127 360 | 20-25 ms |
| menu drag, one new row per frame | 48-51 us | 576 B | 127 360 | 22-28 ms |
| menu drag, nothing cached (every visible row drawn) | 151 us | 1 024 B | 127 360 | 28-36 ms |
| menu key D (two rows) | 66 us | 896 B | 102 192 | as before |
| menu full redraw | 149 us | 896 B | 143 360 | as before |
| map pan frame | 133 us | 0 B | 110 448 | 25-28 ms |
| map, canvas reused | 160 us | 7 392 B | 112 320 | 28-36 ms (gfx.md) |
| map raster (Oakham, small town) | 1 042 us | 17 440 B | 112 320 | 105-127 ms; Bristol 300-370 ms |
| begin_pan (once per drag) | 279-290 us | 0 B | 0 | 15-25 ms |

The S3 column follows gfx.md ("Frame time on the device"): the unix-port time x30-60
for the Python and C work, plus the PSRAM-bound blits (8-10 ms per 320x480 screen,
so about 7 ms for the rows window or the map) and the flush (0.1 us per pixel plus
about 1.5 ms per screen: 13-14 ms for the rows window, 11-12 ms for a 320x345 map).
The flush is the largest part, which is why only the rows window or the map rect
is flushed. Not measured on a C706.

## Pages

- Data page (`ui/pages/data.py`): a layout of field cells. `make_cell()` builds a
  `FieldCell`, or for the source `gnss_sky` the GNSS diagnostic view
  (`ui/gnss_view.py`, docs/design/gnss-view.md: sky plot, C/N0 bars and fix quality, sized
  to the cell; same cell interface). The map page's strip uses `make_cell()` too.
- Map page (`ui/pages/map.py`): `c706.maps.view.MapView` with the region packs in
  `<root>/c706/maps/*.c7m` (one view shared by all map pages), the ridden track
  (`app.track`, an `overlay.Path` with a point every 2 running seconds) and
  `app.route` (the loaded or found route's line) and `app.detour` (a second, hollow line:
  the way back onto an imported route, or the straight line to a destination;
  `MapView.extra`). Redrawn at most once a second and
  only when the position moved 3 px at the zoom, the heading turned 5 degrees
  (heading-up; 20 degrees north-up, where only the position arrow turns: external
  review 261230 finding 18c), the zoom or theme changed. Heading-up or north-up per page (`orient` ->
  `render(..., heading_up=)`; the heading always turns the arrow). No
  attribution on the map (decision 261229-150617-64): "© OpenStreetMap
  contributors" (ODbL) is an information row in the map page's menu, a "Map
  data" section of Menu > About and a row on the web app's Device tab, with the
  text from the packs' metadata (`maps.catalog.notices()`, the OSM notice as
  fallback); no boot or first-map notice.
  North indicator (decision 261229-150617-65): a 40 px disc with an upright "N"
  and a red pointer (palette `bad`, tip 27 px from the centre) towards north,
  in the map's bottom-right corner (centre 35 px above the map's bottom edge
  and 55 px from the screen's right edge: 8 px clear of a right-hand radar
  strip at any angle, clear of the scale bar, zoom and re-centre buttons and
  the arrow). Shown whenever tiles are drawn, in both orientations: heading up
  it follows `MapView.rot` (the rotation the map was drawn with, the heading
  rounded to 3 degrees), north up it points up. It is drawn with the zoom
  buttons after a map render and on pan frames, inside the map rectangle, so it
  redraws only when the map does (5 degrees of heading) and has no dirty
  rectangle of its own; its points are recomputed only when the rotation
  changed (pan frames allocate nothing). A tap in its 60 x 60 px box switches
  Heading up / North up with a 2 s banner and saves `orient` to the page like
  the menu item; live under the touch lock with `touch_ride` "map".
  Labels (decisions 261229-172445-71 / -72, [map-labels.md](map-labels.md)): street, place,
  water and peak names and the cycling POIs from packs built with labels, at most 8 per map
  (page key `labels`: absent = on, `"few"` 4, `"off"`; page menu "Map labels" and page editor
  "Labels": On / Fewer / Off), drawn into the tile canvas under the route, clear of the zoom
  and re-centre buttons, the north indicator and the scale bar (`MapView.reserve`), upright in
  both orientations; the loaded route's waypoints (`app.route_marks`) as discs over the route
  with their names, the rider's POIs (`app.user_pois`, `c706/pois.json`) as labels. Without packs or a fix it shows "No map data" (with "Copy a
  region pack to c706/maps") / "Waiting for GNSS". Zoom changes are saved to the
  page when leaving it. Golden images use the test pack
  `tests/data/maps/oakham.c7m` (day heading-up, night north-up).
  UX fixes (review M5, L5, L6; performance review H3): the + / - buttons are
  60 px with hit boxes 8 px apart and, like the scale bar (bottom left, the
  longest round distance up to 96 px: 10 m .. 50 km, or ft / mi in imperial;
  it replaces "Z15"), show only over map tiles; taps on them work only then.
  Below 3 km/h the last heading is kept, so a heading-up map does not spin at a
  standstill. Dragging pans the map (above, "Drag scrolling and map panning").
  `MapView(packs, canvas_margin=48)`: the tile canvas is reused
  while the view moves less than 48 px (456 KB of PSRAM, allocated on the first
  render). The page object, the MapView, its canvas and tile cache live while other pages
  show (nothing is dropped on `leave()`). Back on the page (decision 261229-204911-100) the first
  render shows the retained canvas at once: with a heading within 5 degrees of its rotation it is
  simply reused; when the rider moved beyond the margin, turned more, or the labels changed, it is
  shown shifted for the position with its own rotation (route, track, arrow and north indicator
  drawn for it, background at the edges), `MapPage.stale` is set and the page is `animating`, so
  the next pass (33 ms) renders the current map, once no finger is down; a stale map does not
  pan (a flick on it is the page swipe). Other zoom, theme or orientation renders at once as
  before. Measured (`tools/map_switch_bench.py`, unix port, London pack, Trafalgar Square z15,
  device factor x95 from the C706's 367 ms render there): page switch to first frame after riding
  400 m 6.04 ms -> 0.37 ms (about 0.59 s -> 50 ms with the flush), after a 3-degree wobble
  5.87 -> 0.36 ms (nothing follows), not moved 0.37 ms as before; the current map follows in
  5.9 ms (about 0.57 s); the first visit after boot (18 ms, about 1.7 s) is unchanged. Nothing
  renders ahead on other pages and no render starts at the swipe's DRAG_START: either would stop
  the touch polling and lose swipes (decision record).
  On the device the canvas is drawn on the core-0 raster worker (decision 261230-003452-106):
  a render request shows the previous canvas at once (moved for the position, its own zoom and
  rotation) and the page stays `animating`, polling `MapView.poll()` every pass; the current map
  follows when the worker is done (`MapPage._map_wait`). Touch, keys, swipes and the fields keep
  running meanwhile. A map shown while the worker draws may be panned, except the frame shown
  on return to the page; a worker error shows "Map not available" as a failed render did.
  Day style (`maps/style.py`): road casings #6E6A62 (4.5:1 on the
  background) 1 px a side from z14, minor roads 3 px at z15, paler residential
  fill, the ridden track dark blue-grey (#37474F) and the arrow black with a
  white edge; night arrow amber.
- Music page (`ui/pages/music.py`): title, artist, album, progress, previous /
  play-pause / next and volume buttons; page menu has the same commands. Talks
  only to `c706.phone.media` (below). The title wraps onto as many lines as fit
  (two of 38 px down to four of 21 px; the album line gives way first; decision
  270101-105700-203), golden `music_long_title.png`.
- GNSS page (`ui/pages/gnss.py`, decision 261231-142900-195, [gnss-page.md](gnss-page.md)):
  fix, used / in view, fix time and TTFF; a sky plot with the satellites in their
  constellation's shape and colour (filled when used); the horizontal error drawn to scale
  (the receiver's GST ellipse, or HDOP x 3 m labelled "estimate") with HDOP, PDOP, VDOP;
  used / in view per constellation; L1 and L5 C/N0 columns. Not a default page; page menu:
  GNSS settings, Edit this page (Sky plot North up / Heading up). Goldens
  `gnss_page_day.png`, `gnss_page_night.png`. The same drawing is in Menu > GNSS >
  Satellites under a title bar (decision 270101-105700-202, `gnss_satellites_day.png`).
- Ride summary (`ui/pages/summary.py`, decision 261229-165631-76): shown after
  saving. The summary is read back from the finished FIT file
  (`App.ride_summary`, the same as the ride history's record) and drawn as
  `TileList` rows: a heading (date; start and end time, route), figures two per
  row (distance, moving time, average speed, ascent, average and normalised
  power, average HR, calories, ride and elapsed time, maximum speed, descent,
  maximum power, work, TSS, IF, maximum HR, average cadence, laps; power, HR,
  cadence and calories only when the ride had them), then start (UTC), route,
  file and size. Five rows show above the Done button; D / E and a drag scroll
  the rest; A, B, C or Done close it. The title and the note in red above Done
  come from the recorder's save result (`App.save_texts`, decision
  261230-121500-120): "Ride saved" only when the finished file was read back
  whole and holds every recorded second; "Ride saved with gaps" with what was
  recorded ("0:00:40 of 0:01:40 recorded"); "Ride not finished" when the file
  stays a `.part` for the repair at the next start, with what is kept; "Ride not
  saved" with the reason (golden `summary_not_saved`). A summary of a ride with
  gaps has the row "Part of the ride is not in the file". Discard says nothing
  unless the file could not be removed (banner "Ride not removed").
- Rides (`ui/rides.py`, Menu > Rides; decisions 261229-165631-75 and -76): the
  ride history from `app.history` (`c706.record.history`, one 104-byte record per
  ride, held only while these screens are open). "Totals" first (second line:
  this week's rides and distance), then the rides newest first, two lines each:
  date (the year when not this year), the e-bike mark after it for an e-bike
  ride (the status bar's wheel with a bolt; the row has no room for the type in
  words) and distance as large as fits; moving
  time, ascent, average power (else HR), a green check when a phone or tool
  acknowledged the ride (`index.json`), the start time. Rows are made only when
  drawn (no object per ride); the newest ride is selected when the list opens.
  Rides without a summary (older firmware, repaired
  at start) are worked out 15 ms per frame while the list is open, under a
  "Reading older rides  N left" row. A ride opens its summary (title "Ride"):
  the rows above (the heading's second line names the ride's type after the
  times: "10:00 – 12:05 · E-MTB · Example loop"), plus "Phone sync", "Ride
  type" (a choice list of the six types, "Not set" for a ride from before ride
  types; choosing another rewrites the FIT file with it through
  `c706.record.retype`, 25 ms per frame, the row showing "Changing 60 %" and the
  merge and delete rows gone meanwhile; then "Ride type changed" or "Ride type
  not changed" with the reason; closing the screen before the swap cancels;
  [ebike.md](ebike.md), goldens `rides_detail_type.png`, `rides_type_choice.png`,
  `rides_detail_type_progress.png`, `rides_detail_type_changed.png`,
  `rides_list_types.png`), the merge rows (next item) and "Delete ride"
  (a Confirm popup, C Delete
  / A Cancel, saying when the ride is not synced yet; deletes the FIT file, its
  index entry and summary through the link's `RideStore.remove`, ends a phone
  transfer of it, returns to the list with "Ride deleted"). Totals: this week
  (from Monday), month, year, all rides: rides, distance, moving time, ascent.
  In the summaries D / E scroll a row at a time and select an action row when
  it is (or scrolls) into view; the lists drag like every menu.
- Merging rides (`ui/ride_merge.py`, decision 261230-135000-142; the file in
  telemetry.md "Merging rides"). A ride recorded into more than one file (a
  storage fault, a power cut and the repair) is merged into one FIT file when
  the rider asks:
  - A ride's detail has "Merge with previous ride" / "Merge with next ride"
    above "Delete ride" when the ride next to it in the history does not overlap
    it and lies at most 12 h away, and the line "Continues the previous ride" /
    "Continued in the next ride" when the files show they are one ride (the
    later file was opened again mid-ride; offered whatever the gap).
  - Either row opens "Merge rides" (`MergeScreen`): "2 rides become one", then
    each ride's start (date and time) with its recorded time, "Gap" between
    them, "More than an hour apart" in red when it is, Merge and Cancel. Rides
    that overlap show "These rides overlap in time" and only Close.
  - Merge runs `c706.record.merge` 25 ms (at most 8 steps) per frame at the
    touch rate: "Merging rides", a bar with "Copying the records" /
    "Checking the merged file" and the percentage, Cancel (back and Cancel stop
    it; the rides stay). Then "Rides merged" with the new file's name and Done
    (closing it also closes the detail of the ride that was merged), or "Not
    merged / The rides are unchanged" with the reason and Close, or "Merge not
    finished / It is finished at the next start" when the swap was begun and an
    error stopped it. One merge runs at a time ("Another merge is running"), and
    no prompt is shown while one does. Power-off stops a merge that has not
    begun its swap. The
    menu timeout of a ride does not close the screen while the merge runs
    (`keep_open`); a ride that is being recorded goes on beside it.
  - Prompts (a Confirm popup, A Later / C Merge, which opens the screen above):
    "This ride is in 2 parts" over the summary when the ride just saved follows,
    by at most 12 h, a ride the start-up repair recovered at this start (not in
    the critical-battery shutdown or at power-off); "A ride is in 2 parts" after
    the start-up repair when a recovered ride and the ride after it are two files
    of one ride.
  - More than two parts: merge two, then the merged ride with the next.
  - "Unreadable parts" is a row under Totals when the repair kept ride files it
    could not read, or could read only in part (`<name>.fit.bad`; the readable
    part is then a ride in the list): "N files · size". It lists them by the
    date and time in their name with their size; a row asks "Delete this file?"
    and deletes it. The Wi-Fi web app offers them for download.
- Ride graphs (`ui/ride_graphs.py`, decisions 261229-172517-84 and -85): a
  ride's summary has a "Graphs" section after its first figures with a row per
  recorded channel (Heart rate, Power, Elevation, Temperature, Speed). A graph
  screen: three figures (min / avg / max; power avg / NP / max; elevation min /
  max / ascent; speed avg / max / min), the plot (x 44..312, y 150..406) drawn
  with `Surface.graph` filled and outlined (heart rate and power in the zone
  colours of each column's mean), values at the top, middle and bottom, time or
  distance under it, a hint line. x is ride time; C switches to distance (kept
  for the next graph). D / E next / previous graph, hold D / E moves the
  reading line, A back, B closes the menus; a tap or a drag starting on the plot
  sets the reading line (time, value, distance there), a tap elsewhere clears it,
  a tap on the axis labels switches the axis, swipe right back, left next graph.
  The columns come from `c706.record.series` (sidecar per ride); until they are
  ready "Reading the ride" shows a progress bar while 25 ms of work runs per
  frame at the touch rate; the ride's summary has usually prepared them already
  (10 ms per frame while it shows).
- Status (`ui/pages/status.py`): GNSS, position, battery, temperature, sensors,
  phone; refreshed every second. About: firmware version, board, licence,
  memory, storage, pages; then "Map data" (the packs' attribution, licence and
  copyright page: "© OpenStreetMap contributors", ODbL 1.0,
  openstreetmap.org/copyright), "Elevation data" (Copernicus DEM © DLR, Airbus),
  with a postcode file installed "Postcode data" (the file's three
  acknowledgement lines, two lines to a row in the small font, "Licence OGL
  v3.0" and the licence's address; read once when the screen opens;
  `about_postcode_data.png`, decision 261230-195500-170)
  and "Software" (MicroPython MIT, ESP-IDF Apache-2.0, Noto Sans and Adwaita
  Sans fonts OFL 1.1); decision 261229-150617-64.

## Menus and settings (`ui/menu.py`, `ui/settings.py`, `ui/pageedit.py`)

List menus of items (submenu, action, toggle, choice, number, info) with a
choice list and a number editor. Tree: Sounds On / Off (the quick switch: closes
the menu and shows "Sounds off" / "Sounds on", decision 261229-084205-54); page items between
two group lines (a 3 px muted line under Sounds and under the last page item, `Item(sep=True)`,
decision 270101-105700-201; on a
map page: Zoom mode, Map orientation, Map labels, Edit this page, the bars item when set, and the map data
notice as an information row); Pages (page editor); Rider
profile (max / resting / threshold HR, HR zone basis, FTP, weight, sex, birth
year, First-run setup); Units (metric / imperial); Display (theme, backlight,
HR and power bars, Radar (bar on / off, side), Battery (Percentage / Icon in the
status bar), Zone badges, Colour vision); Sound settings
(Sounds, Volume, Radar when sounds off, one switch per category, Test sounds: Volume, Play
all and one row per cue with its name and when it plays, played past the settings, decision
261229-180354-92; [audio.md](audio.md)); Ride ("This ride": the type of the ride
that is on, shown only while one is, a choice that stays for that ride;
"Default ride type": Road, Gravel, Mountain bike, E-bike, E-mountain bike,
Indoor, what a ride is when no sensor and no rider says otherwise; neither is
ever asked at the start, [ebike.md](ebike.md); goldens `menu_ride_default_type.png`,
`menu_ride_this_ride.png`, `menu_ride_type_choice.png`; then auto pause, pause speed,
resume speed, auto lap, clock
format, time zone in 15-minute steps, Alerts and safety: touch while riding,
close menus after, moving while not started, moving while paused, sensor / GNSS /
battery alerts); Sensors; GNSS (constellation switches with GPS always on, and what the
receiver did: [gnss-page.md](gnss-page.md), decision 261231-142900-197);
Status; About; Self-test (restarts); Power off. "Navigation" comes after Routes
(`ui/nav_ui.py`: the pending route, Stop navigation, Recent destinations, Postcode (with a
postcode file installed: the keyboard, then the preview; [postcodes.md](postcodes.md)),
Back to start,
the switches Routing and Re-routing, the six road preferences None / Less / More, Allow
steps and ferries; [routing.md](routing.md), "UI", with the route preview screen, its
banner and the map's long tap "Route here?"), then "Maps" (the pack installer: install or
update over Wi-Fi, installed packs and delete, saved Wi-Fi networks, storage;
[map-install.md](map-install.md)) and "Rides" (the ride history, below); "Last ride" shows
only without storage (nothing is kept in Rides then).

### Text entry (`ui/keyboard.py`, decision 261230-132900-137)

`TextEntry(app, title, on_done, text="", masked=False, min_len=0, max_len=64, caps=False,
hint=None, validate=None, on_cancel=None)` is a screen for typing a short text: a Wi-Fi
password, and a postcode (`ui/postcode_ui.py`'s `PostcodeEntry`, a subclass whose Done looks
the text up and keeps the keyboard open on a refusal: [postcodes.md](postcodes.md)).
`on_done(app, text)` is called after the screen has closed. The validator is asked on every
frame, so it must not read files.

| | | | |
|---|---|---|---|
| ![](../../tests/golden/ui/keyboard_day.png) | ![](../../tests/golden/ui/keyboard_caps.png) | ![](../../tests/golden/ui/keyboard_symbols_keys.png) | ![](../../tests/golden/ui/keyboard_finger_down.png) |
| lower case | upper case (`caps=True`) | symbols; the hardware keys' highlight | a finger on "t" |

- Title bar (its arrow cancels), the text in a field with a caret, a hint line (the hint, or
  why Done was refused, and the character count), then five rows of keys from y = 162: ten
  keys across at 32 px pitch, 30 x 59 px each.
- Pages: lower case and upper case letters in the QWERTY arrangement, both with a row of
  digits above (a postcode or a typical password needs no page change), and symbols (all 32
  printable ASCII symbols). Shift switches the letter pages and stays; "#+=" / "abc" switches
  to the symbols and back; space, delete and Done are on every page.
- Touch: a key is typed when the finger lifts, on the key under it then. While the finger is
  down that key is highlighted and its character shows at the caret, so a finger that landed
  on a neighbour slides over first (the screen claims every stroke that starts below the
  title bar and reads the finger's position each frame; it runs frames at the touch poll rate
  through `animating`). A touch between keys goes to the nearest key of the row. Holding
  delete deletes on (every 110 ms); a long press on another key types it once.
- A swipe right cancels only while the text is empty; the title arrow and A always do.
- Hardware keys (touch locked, wet or failing): the first D / E / C press shows the
  highlight; D / E move it forward / back through the keys in reading order (Done is one E
  press from the first key), held they move a row down / up; C types; held C on delete
  deletes on; A cancels; B closes all menus.
- `masked`: dots, the last character typed for 1.5 s, and a Show / Hide key beside the field.
  `min_len` / `validate(text) -> None or message`: Done is grey until they pass, and pressing
  it shows the reason in the hint line. `max_len`: further keys show "At most N characters".
- Only what changed is redrawn: the field and hint for a character, two keys for a moving
  highlight, the key area for a page change.

First-run setup (`ui/setup.py`): on the first boot with storage
(`setup_done` false; the `sim` and `test` boards default it to true), a list
"Set up": units, time zone (by hand, or "Time zone from GNSS": whole hours from
the longitude), max and resting HR, FTP, sensors, Done. Every row is optional;
leaving keeps the defaults. `setup_done` is saved when the list is left (Done, A,
B or a swipe: `on_close`, called by `App.pop()` for a screen that is gone), so
set-up cut short by a reset or a power cut is offered again (UX review 2 U8,
external review 261230 finding 24a).

Self-test (restarts) (docs/design/diag.md hook 4): refused during a ride;
otherwise a confirmation, then settings are saved, `hal.power_off_ready()`
runs and `c706.diag.request()` resets into the self-test. Without the
`c706_boot.request_diag` hook: "Not available in this build".

Page editor: list of pages with layout thumbnails; per page: layout (picker with
thumbnails), map field count, orientation and labels, each field (data source by
category, unit, style, graph window; for `gnss_sky` "Sky plot" North up / Heading up, and
the source is offered only in cells where `gnss_view.fits(w, h)`), move earlier / later, remove (confirmed);
add a data, map, music or GNSS page (a GNSS page has "Sky plot" North up / Heading up).
Every change validates and saves pages.json and rebuilds the page screens.

Files (`config.py`): `<root>/c706/config/pages.json` (schema in architecture.md;
`validate()` repairs anything unknown: bad sources dropped, layouts padded with
filler fields, styles a source cannot show turned plain, window clamped, at most
12 pages, defaults when nothing usable remains; a page may carry `"bars":
false`, kept only when it is exactly false; a `gnss_sky` field keeps `"orient":
"north" | "heading"`) and `settings.json` (display
settings, only values that differ from the defaults; decision
261227-232631-14); a `gnss` page keeps `"orient": "heading"` (absent: north up). Profile
values go to the telemetry profile.json. All writes
are atomic (temp file + rename).

settings.json keys (`config.SETTINGS_DEFAULTS`; unknown keys and bad values are
dropped, choices checked, numbers clamped):

| key | default | values |
|---|---|---|
| `theme` | `"day"` | `day`, `night` |
| `palette` | `"standard"` | colour vision: `standard`, `redgreen`, `blueyellow`, `contrast` |
| `backlight` | `60` | 5..100 % (`config.BACKLIGHT_MIN`; the menu offers 10..100; a stored 0 loads as 5: a dark unit no key lights, finding 24d) |
| `hr_bar` | `false` | HR bar under the status bar |
| `power_bar` | `false` | power bar near the bottom edge |
| `hr_bar_scale` | `"rest_max"` | `rest_max` (resting .. max HR), `zones` (zone 1 floor .. max HR) |
| `power_bar_max` | `150` | end of the power bar, % FTP, 100..300 (menu: 100, 120, 150, 200, 250, 300) |
| `power_bar_avg` | `"3s"` | `0s` (instant), `3s`, `10s` |
| `bar_labels` | `true` | value label at the end of each bar |
| `bar_size` | `"thin"` | `thin` (4 px), `medium` (8 px) |
| `radar_bar` | `true` | radar bar while the radar reports vehicles |
| `radar_side` | `"right"` | `right`, `left` |
| `battery_show` | `"percent"` | status-bar battery: `percent` (the number and a small battery mark), `icon` (the gauge alone) |
| `zone_badge` | `true` | "Z4" badge in zone-coloured cells |
| `touch_ride` | `"map"` | touch while riding: `on`, `map` (zoom buttons only), `off` |
| `menu_timeout_s` | `30` | menus close while riding, 0 = never (menu: 15, 30, 60, never) |
| `moving_prompt` | `true` | "Moving, ride not started" banner |
| `pause_warning` | `true` | "Ride paused" banner while moving with the ride paused by hand |
| `alert_sensors` | `true` | sensor lost / back banners |
| `alert_gnss` | `true` | GNSS lost / back banners while riding |
| `alert_battery` | `true` | battery banners (raised by `c706.power`) |
| `setup_done` | `false` | first-run setup shown |
| `sounds` | `true` | master sound switch ([audio.md](audio.md)) |
| `sound_volume` | `"medium"` | `quiet`, `low`, `medium`, `high` |
| `sound_radar_keep` | `false` | radar vehicle cues even with `sounds` off |
| `sound_nav`, `sound_ride`, `sound_lap`, `sound_radar`, `sound_radar_clear`, `sound_reminder`, `sound_device` | `true` | sound categories (navigation, ride state, laps, radar vehicles, radar clear, reminders, battery / storage / GNSS) |
| `sound_climb`, `sound_sensor`, `sound_keys` | `false` | sound categories (climbs, sensors, key clicks) |
| `map_catalog_url` | `""` | address of the map catalogue; empty = the firmware's default, the project's R2 bucket ([map-install.md](map-install.md)). No menu |
| `nav_routing` | `true` | find routes on the device ([routing.md](routing.md)); off: straight-line guidance |
| `nav_reroute` | `true` | find a way back when off the route |
| `nav_big`, `nav_small`, `nav_paths`, `nav_cycle`, `nav_gravel`, `nav_offroad` | 1, 2, 1, 2, 0, 0 | road preferences: 0 None, 1 Less, 2 More |
| `nav_steps` | `false` | allow steps and ferries |
| `gnss_glonass`, `gnss_galileo`, `gnss_beidou`, `gnss_qzss` | `true` | constellations the receiver searches besides GPS (Menu > GNSS; the switches keep to the sets the receiver takes, [gnss-page.md](gnss-page.md)) |

Board defaults (`config.BOARD_DEFAULTS`, by `hal.board`) replace some defaults:
the simulator (`sim`) has `hr_bar` and `power_bar` on, and `sim` and `test`
have `setup_done` true. They count as defaults, so they are not written to
settings.json; the test HAL's board is `test`.

No storage (`hal.storage_root` None, e.g. QEMU without eMMC): settings, pages
and profile come from the defaults, saving does nothing, no recorder is made,
and a persistent banner says "No storage: rides are not recorded".

Default pages: (1) `6`: power 3 s graph 2 min, HR zone colour, speed, distance,
timer, cadence; (2) `8`: speed, average speed, distance, timer, average power,
NP, average HR, calories; (3) map, heading-up, zoom 15, speed and distance;
(4) `3`: power 10 s graph 5 min, HR graph 5 min, speed; (5) `5` climbing:
altitude graph 10 min, grade, ascent, descent, distance.

## Popups and banners (`ui/popups.py`)

Power-off confirm (8 s countdown bar), End ride (Save / Discard / Resume,
Resume preselected; Discard asks again), generic Confirm (key letters on the
buttons), and compact banners: one line (60 px: lap, ride state, a title alone)
or a title and one line (84 px). Popups take all input; banners take taps on
themselves and B (closes them). A banner that offers something (`ui/nav_ui.NavBanner`,
"Route ready": a tap opens the route preview) takes its tap also with the touch lock on
(decision 261230-135500-131).

Banners are placed by `App.banner_y(h)` at the top or the bottom of the page
content, whichever covers fewer live power / HR fields (weight 8) and then
fewer fields; menus get them at the bottom. One is shown, up to four wait
(`App._notes`); a persistent banner (storage) gives way to a new one and comes
back after it; lap and ride-state banners show at once (`show_banner`), an
alert they replace comes back after them. The coloured edge (5 px) faces the
page: amber for lap and pause, green for start / resume / back, red for
alerts, blue for notifications. Night banners are dark grey (no white flash).
A banner at the top of the page covers the page hint's place and wins over it
("Page hint" above).

| | | | |
|---|---|---|---|
| ![](../../tests/golden/ui/banner_lap.png) | ![](../../tests/golden/ui/ride_paused.png) | ![](../../tests/golden/ui/pause_warning.png) | ![](../../tests/golden/ui/summary_not_saved.png) |
| lap banner (bottom, over timer / cadence) | paused: frame, pill, banner | moving while paused | ride not saved |

- Ride state: `App._ride_event` queues start / pause / resume / autopause /
  autoresume with their time; the UI shows "Ride started", "Paused", "Auto
  pause", "Resumed" for 2 s (not when handled more than 2 s late, not under the
  End ride popup). While paused, a 5 px amber frame surrounds the ride page,
  drawn only inside rectangles flushed anyway (`Dirty.fill_within`); the page
  redraws once when the frame comes or goes. It is drawn last, over the radar
  strip, the page hint, banners and popups, so nothing on the content hides it
  (owner, 2026-12-31: a banner along the bottom used to cut it).
- Lap: "Lap 3  4:12  1.85 km" on one line, 3 s.
- Alerts (`ui/alerts.py`, polled once a second on poll frames): storage
  (`App.storage_problem()`: no storage, or `recording_ok()` false while a ride is
  on: persistent, again after 10 min while it lasts, closed when it ends);
  moving reminders (decision 261228-130853-30, `alerts.Reminder`): paused by hand
  and the fastest speed source (fused speed, speed sensor, GNSS) above 6 km/h for
  10 s: persistent "Ride paused" / "Press C to resume" (setting `pause_warning`);
  not started, above 8 km/h for 20 s: "Moving, ride not started" / "Press C to
  start" (`moving_prompt`). They close on resume / start / ride end, after 5 s at
  or below the speed, or by B / a tap; closed by the rider they come back after
  2 min (not started: 5 min) while still moving; not while a popup or a menu is
  open (over a menu C selects a row; the reminder comes once it is closed:
  external review 261230 finding 23a). The
  key letter is the `start_pause` key of `controls.KEY_ACTIONS`. A manual pause
  never resumes by itself; auto-pause resumes above 2.0 km/h (decision
  261228-130852-30); sensor lost / connected again
  (`app.status.summary`, the status bar's last `sensors.summary()`): a loss is
  announced only after it has lasted 10 s, at most once per sensor in 5 min, and
  "connected" follows only an announced loss, so a sensor that drops in and out
  stays quiet (owner's ride, 2026-12-29); a reconnect attempt (`connecting`)
  keeps the 10 s running, and each sensor has its own banner key, so two lost
  together are both announced (findings 22a); GNSS lost after 10 s without a fix
  during a ride, and back: "Distance from the speed sensor only" when a wheel
  sensor gives a value, else "No distance or track for now" (UX review 2 U3,
  finding 22e).
  A free-space check at ride start warns below 16 MB (`App.free_bytes`,
  `os.statvfs`). Battery banners come from `c706.power`.
- Sounds: `App.sound(cue)` asks `app.audio` (`c706.sound.Sound`) for a cue;
  ride events ask for "start", "pause", "resume", "autopause", "autoresume",
  the lap banner for "lap", a saved ride for "stop", alerts for "storage",
  "gnss_lost", "reminder", battery banners for "battery_low" /
  "battery_critical", the radar bar for "radar", "radar_fast", "radar_clear";
  a lost sensor sounds "sensor_lost" with its "lost" banner, from the same
  decision (10 s, once per sensor in 5 min; decision 261229-091551-58). The settings decide what sounds ([audio.md](audio.md)).

## Interfaces for other parts

- Layout and text for new pages and widgets: a page lays itself out in
  `app.content_rect(cfg) -> (y, h)` (never the CONTENT_Y / CONTENT_H constants,
  which ignore the bars); a widget drawn in a cell rectangle gets that rectangle.
  Strings in a fixed width go through `app.fonts.fit(role, text, max_w)` /
  `fit_wrap(...)` (section "Text that fits"), not `text.ellipsize`.

- Keys: the devices layer calls `app.on_key(idx, evt)` with the raw nRF events
  (`main.start_devices` registers it with `NrfLink.add_key_handler`).
- Power off: `app.power_off()` saves a running ride, saves settings, calls
  `hal.power_off_ready()` and then `app.devices.power_off()` (the NrfLink).
- Media (`c706/phone/media.py`): `app.media.state` (`connected`, `title`,
  `artist`, `album`, `playing`, `position_s`, `duration_s`, `volume`, `version`
  incremented on every change, `status`, `updated_utc`), `app.media.command(name)`
  for `play_pause`, `next`, `prev`, `vol_up`, `vol_down`, `app.media.position(utc)`.
  `NoMedia` (default) shows "No phone connected"; `FakeMedia` for tests and the
  simulator. The AMS backend subclasses `Media`.
- Sensors (for the pairing work): set `app.sensors` to an object with
  `paired() -> [{"id", "kind", "name", "state", "battery"}]`, `scan(on)`,
  `found() -> [{"id", "kind", "name"}]`, `pair(id)` and `forget(id)`. With it the
  Sensors menu lists paired sensors (select = forget, confirmed) and "Search for
  sensors" (scan list refreshed every second, select = pair). Without it the menu
  shows a placeholder.
  *Sensors (BLE agent, 2026-12-28):* `App.__init__` now sets `app.sensors` to
  `c706.sensors.manager.SensorManager` (ANT+ and BLE; `main.start_sensors()` runs
  its task). An object that also has `detail(id)` gets the screens of
  `c706.ui.sensors_menu` instead of the list above: two-line rows for paired sensors
  (name; kind, radio, state, battery), a search screen over both radios, and a
  detail screen (state, battery, signal, Zero offset, Wheel size, Name, Forget, then
  maker / model / profile values). Goldens `sensors_list`, `sensors_search`,
  `sensors_detail_power`, `sensors_list_night`; details in docs/design/ble.md. The
  main menu also has "AXS & power" (`c706.ui.remote_menu`) when that module exists.
- Boot (`main.py`): importing it starts nothing. `device_main()` builds
  `c706.hal.device`, starts the nRF / ANT / GNSS drivers, then
  `register_phone_services()` (the marked place for the phone's GATT services on
  `hal.ble`, before any central activity) and the sensor manager's task
  (`start_sensors()`), awaits `hal.start(link)`
  (panel up), runs the ui and stats (1 Hz `ride.tick()`) tasks under the
  Supervisor (architecture.md "Tasks") and calls `c706_boot.mark_ok()` (via
  `hal.device.mark_ok`) after the first full render on a display that came up.
  `main(hal, app=None, devices=True)` is the coroutine the simulator awaits;
  `run(hal)` wraps it in `asyncio.run`. Unfinished rides (`.fit.part`, listed
  at start) are repaired after the first full frame, one file per step of
  `recorder.repair_steps()` (in a thread on the device), then a "Ride recovered"
  banner, and "Ride not recovered / <name>: kept on the device" for a file the
  repair had to leave; `App` creates the `Recorder`.

## Testing

`.venv/bin/python -m pytest tests/test_ui_*.py -q` (about 31 s, most of them the
two MicroPython rides; 405 tests). Needs the host
gfx library (`tools/hostlib.sh`); `test_ui_mpy.py` also needs
`build/mpunix/micropython` with the gfx module (`tools/mpunix.sh`).

- `test_ui_golden.py`: pixel-exact goldens of every page type, layouts, menus,
  popups and banners after a deterministic synthetic ride. A missing golden is
  written; `C706_UPDATE_GOLDEN=1` rewrites them after an intended change (look at
  the PNG diffs before committing); a mismatch writes `build/ui-actual/<name>.actual.png`.
- `test_ui_app.py`: keys and touch end to end (pages, ride start / pause / lap /
  save / discard / resume, power off, backlight, menus, number editor, field and
  page editor persistence, map zoom mode and the MapView call contract, music
  commands, banners, partial flushes, `main.main` with power-off).
- `test_ui_cells.py`: graph resampling and range, change detection, font step,
  dirty rectangles, allocation between polls (tracemalloc) and memory growth.
- `test_ui_config.py`, `test_ui_input.py`: validation and files; key and gesture model.
- `test_ui_drag.py`: drag recognition (every swipe case ends with the same swipe
  as without drags, taps, long taps, velocity, coalesced moves), swipes and the
  dark-backlight stroke through the app, menus (following and clamping, rest on a
  row, fling, no activation by a drag, tap after a drag, tap during a glide,
  sideways = back, keys unchanged before and after a drag and during a glide, drag
  pixels identical to the rest render, ring rows rendered once, short menus not
  dragged), MapView pan frames against renders with the pan offset (north-up and
  two heading-up headings, arrow follows the finger), background beyond the
  snapshot, no raster during pan frames, the map page (blits while moving, one
  render on release, flick = page swipe, re-centre button and timeouts, pan kept
  across zoom in both orientations, render while the finger rests, the touch lock).
- `test_ui_drag_mpy.py`: `tools/drag_bench.py` under the MicroPython unix port: menu
  drag and map pan frames allocate nothing and cost a fraction of what they replace.
- `test_ui_map_north.py`: the north indicator's angle against a real MapView render
  (heading up and north up), its placement on every map layout with and without the
  bars (inside the map, clear of the radar strips, scale bar, zoom and re-centre
  buttons), the tap (orientation switched, banner, saved to pages.json, the menu item
  agrees), the touch lock, redraws only with the map (no render or recompute under
  5 degrees, flushes inside the map) and on pan frames from cached points; no
  attribution text on the map, the notice in the page menu and About (and from the
  packs' metadata), `maps.catalog.notices()`.
- `test_ui_map_return.py`: back on the map page (decision 261229-204911-100): a turn
  within 5 degrees keeps the canvas, a stale canvas is shown without decoding a tile and
  the current map follows in the next pass, equal to a fresh render with the route,
  track, labels, north indicator and radar strip (heading up and north up); the follow-up
  waits while a finger is down; far moves, other zooms and themes render at once;
  `tools/map_switch_bench.py` under the unix port.
- `test_ui_bars.py`: bar settings, board defaults, validation, reserved strips on
  every page type and size, per-page hiding, the settings menu, scales, missing
  and stale data, label placement at every fill length, strip-only flushes, no
  allocation between polls, goldens `bars_*`.
- `test_ui_radar.py`: radar settings, defaults and validation, the Display >
  Radar menu, visibility (fresh, stale, lost, the clear timeout, off), marker
  positions, the sound rate limit, strip-only flushes, the page restored under
  a hidden strip with no full redraw (data, map, climb, music pages; both
  sides), banners over it, menus without it, decoder pages to pixels, the strip
  over map pan frames and uncovered mid-drag and on a panned map, the re-centre
  button under it; goldens `radar_*`. `test_sim_e2e.py` shows it with the
  simulator's radar.
- `test_ui_pagehint.py`: the page hint: not at start-up, shown by every kind of
  page change, its place and dots, gone after 2 s on a poll frame with the
  pixels restored (data, map, music pages; day and night; with the bars, the
  radar strip and the pause frame), the restart on a further change, numbers
  beyond seven pages, menus, a banner or popup over its place, input passing
  through, the page updating under it with no extra flush, panning ending it;
  golden `page_hint`.
- `test_ui_statusbar.py`: the `battery_show` setting (default, validation,
  Display > Battery), the number with its mark and the gauge alone, each with
  low, charging and unknown levels, the icons' ink boxes (same height, one
  line, even slots), the ride-state marks, sensor icons left out when they do
  not fit, no page position in the bar; golden `status_battery`.
- `test_ui_rides.py`: goldens `rides_list` (with a synced ride and one from last
  year), `rides_list_night`, `rides_detail`, `rides_detail_end`, `rides_totals`,
  `rides_delete_confirm`, `rides_list_reading`; the end-of-ride summary has the
  detail's rows and scrolls with D, C closes it, Menu has "Rides" and no "Last
  ride"; delete (synced: plain text; not synced: the warning; cancel keeps the
  file; the file, index entry and summary go); the list drags and rests on a row;
  summaries worked out while the list is open and the records let go with it;
  no storage and no rides.
- `test_ui_ride_merge.py`: what the detail offers (the neighbour within 12 h,
  not yesterday's ride, not an overlapping one; the "Continues ..." lines for a
  file opened again mid-ride), the confirmation's rows and values, a gap of
  more than an hour, a merge from the detail frame by frame (the bar moves, the
  list, the history's week totals and the link's index afterwards), cancel and
  back, a damaged part ("Not merged"), overlap, power-off during a merge, both
  prompts (through `finish_ride` and `recover_task` too), the unreadable parts
  (list row, screen, delete, cancel). Goldens `rides_detail_merge`,
  `rides_merge_confirm`, `rides_merge_confirm_night`, `rides_merge_progress`,
  `rides_merge_done`, `rides_merge_failed`, `rides_merge_prompt`,
  `rides_list_unreadable`, `rides_unreadable_parts`.
- `test_ride_graphs.py` (screens): goldens of every graph in day and night,
  D / E through the graphs (wrapping), the progress state, the reading line by tap,
  drag and D hold, clearing it, the axis switch by C and by a tap (kept for the
  next graph), swipe back, the rows of a summary opening a prefetched graph at
  once, "Not recorded on this ride", an unreadable file.
- `test_ui_menus_merged.py`: the items the radar, sound and Wi-Fi work added,
  reached by dragging and a tap: "Sounds" first in the page menu and the list
  dragged to its last row, Display > Radar, Sound settings, Phone > Wi-Fi
  hotspot, Routes > Upload from phone, the map's Zoom mode after "Sounds".
- `test_ui_textfit.py`: ladders and floors, step-down before ellipsis, cache
  identity and zero allocation, cache bound, wrapping, captions beside units,
  goldens `textfit_*` (long sensor names with one size and fitted, a long
  notification).
- `test_ui_gnss.py`: goldens `gnss_one_field`, `gnss_two_fields`,
  `gnss_two_fields_night` (the GNSS view on app pages; its own tests and goldens are
  `tests/test_gnss_*.py`, `tests/golden/gnss/`).
- `test_ui_mpy.py`: imports and a 20-minute ride under MicroPython, without bars
  (board `test`) and with both bars (board `sim`), with the radar bar coming and
  going: zero heap allocation between
  polls, poll-frame allocation, page editor and ride end, and the same pixels as
  CPython for a menu screen, Menu > Rides with the saved ride, its summary and its
  heart-rate graph. The board `test` ride (14 s) runs only with
  `C706_UI_MPY_LONG=1` (set in CI), to keep the default local suite near 60 s. It runs
  with the 8 MB heap of the other MicroPython gates (`-X heapsize=8m`), because the
  modules it compiles from source after the ride are frozen in flash on the device
  (decision 261229-180354-92).
- `test_sound_test_menu.py`: Sound settings > Test sounds; goldens
  `menu_sound_test_day`, `menu_sound_test_day_playing`, `menu_sound_test_night`.
- `test_ui_ux.py` (UX review fixes): no storage, recorder failure banner and
  status mark, "Ride not saved", free-space warning, ride-state banners and the
  paused frame, the moving prompt (and its setting, walking pace, manual pause),
  one size per row, step-down hysteresis, h:mm with small seconds, zone badges,
  armed popups, sensor and GNSS alerts, the alert queue and sound hook, the
  touch lock and the map buttons under it, the long-press confirmation, the
  scale bar, the standstill heading, the map canvas margin, first-run setup,
  menu timeout, remote paging out of menus and zoom mode, banner placement, the
  self-test entry. Goldens `ride_paused`, `moving_not_started`, `zone_badges`,
  `summary_not_saved`.
- `test_ui_zones.py`: zone colours apart under simulated colour-vision
  deficiency, lightness steps, ink contrast.
- `test_ui_palette.py`: the colour-vision palettes (CIEDE2000 against Machado 2009
  simulations, contrast ratios, map overlays, CIEDE2000 reference pairs), no
  colour literal outside the palette, the setting applied live and kept across a
  reboot; goldens `palette_<name>_day`, `_night`, `_paused`, `_map_night`.
- `test_ride_pause_warning.py`: the moving reminders (thresholds, every speed
  source, short dips, closing on resume / stop / B and coming back, popups, both
  settings, sound hook, key label); golden `pause_warning`.
  `test_ride_pause_auto.py`: auto-pause defaults, pushing at 2.5 km/h resumes,
  no distance while auto-paused, profile version 2 migration, the "Resume above"
  item.
- `test_ui_ride_type.py`: nothing asked at the start (the first press of C starts the
  ride), Menu > Ride (the default, "This ride" while riding), the one banner when a
  sensor sets the type, the e-bike battery notice, the "Ride type" row of a ride's detail
  and the rewrite in frames (progress, cancel on leaving, a refused change, the link told),
  the sensor's "Ride type" row, the question when an e-bike is paired, "… replaces …", the
  e-bike status icon in its 16 px box, the E-bike fields. Goldens `menu_ride_default_type`,
  `menu_ride_this_ride`, `menu_ride_type_choice`, `ride_summary_type`, `rides_detail_type`,
  `rides_type_choice`, `rides_detail_type_progress`, `rides_detail_type_changed`,
  `rides_list_types`, `sensors_ride_type_choice`, `sensors_detail_ride_type`,
  `sensors_ebike_which`, `sensors_detail_ebike`, `status_ebike`, `status_ebike_low`,
  `page_ebike_fields`.

## Not done

- UX review items not done: M7 ("Continue last ride?" after a reboot mid-ride;
  `main.py` is not the UI's), L4 (visual page editor), map auto-zoom, DST toggle,
  auto day / night (L2; the power policy has a night backlight level), a larger
  position arrow (its shape is in `maps/view.py`, requested from its owner).
- Touch lock, the 2 s power-off hold and the popup arming are unverified on the
  device (touch filtering of the AXS15231 and the nRF hold timing are unknown).
- Drag scrolling and map panning are unverified on the device: frame times, the
  AXS15231's sample rate and jitter with a moving finger, the 14 px slop and the
  200 ms flick with gloves and in rain. The Status / About lists (`InfoList`) follow a
  drag a whole row at a time (they redraw per row), not pixel by pixel. No pinch zoom.

- `test_ui_nav.py`: the navigation screens ([routing.md](routing.md), "Tests"): the route
  preview and its failure and straight-line forms, the banner first while riding and its
  tap under the touch lock, Menu > Navigation, the map's long tap, the turn banner.
- Not run on a C706: frame and flush times, touch feel and the transflective
  look in sunlight are unverified.
- The AMS / ANCS backends
  and Wi-Fi screens are interfaces only. No zone-change banners, no automatic
  day / night switch.
- Long-press repeat in the number editor moves by `big_step` per repeat; no
  acceleration beyond that.
- Bars: no per-bar label or thickness setting, no bar for other channels
  (cadence, speed); label and line legibility in sunlight on the panel unverified.
  The pixels below the power line (about 14 px) stay empty, as in the add-on.
- Text fitting: the page editor's layout thumbnails and the EndRide buttons use
  fixed short strings and are not fitted; the map attribution stays at 14 px.
