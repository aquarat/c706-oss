# UX review: usability on the bike (2026-12-28, commit fbe2950)

Reviewer: review-ux (agent). Scope: readability at every field count, colours and themes,
hierarchy, layouts and the page editor, keys and AXS buttons, touch, menus, ride
start / pause / lap / save, alerts, sensor pairing, first run, the map page, error and empty
states, consistency, and what a rider coming from a Karoo would miss. I read every golden in
`tests/golden/ui` and `tests/golden/maps` and walked the flows headless in the simulator
(start, pause, lap, A hold, C hold, menu, power-meter drop, GNSS loss, a 77-minute ride).
Measurements come from the committed fonts, layouts and palettes (scripts in the reviewer's
scratch directory). Text fitting, the HR/power bars, `gnss.py` and replay were being
changed while I worked, so I did not review them.

Physical sizes assume a 3.5" panel (about 165 ppi, so 1 px is about 0.154 mm). That size is
**an estimate**: it is not in docs/hardware.

## Summary

- A failed recording (full eMMC, write error) is silent, and the summary still says "Ride saved".
- Ride state is a 12 px icon: no feedback on start, pause or resume, no "moving, not recording" warning.
- The default page's timer drops to 24 px digits (about 3.7 mm) after an hour; power and distance are always a size smaller.
- With 0.5 s holds, two quick presses of C end the ride, and two of A power off mid-ride.
- Digit size is width-bound: layouts 4, 6, 8 and 10 all draw 53 px digits; one-field speed is 88 px.
- No alerts for a lost sensor, lost GNSS, low battery or storage errors; no sound; icons are tiny.
- Touch stays live while riding with no lock: rain could open the field editor or the menu.
- Day map in sun: roads at 1.3 to 1.9:1 contrast, a blue arrow on a blue track, 44 px zoom buttons.
- The zone palette fails its colour-blind claim (deuteranopia: Z2 and Z7 ΔE 6, Z4 and Z5 ΔE 16).
- Sound base: vendor key roles, a key path for everything, 56 px menu rows, Save as default, Discard asked twice.

## Findings

### High

**H1. A failed recording is silent and the summary says "Ride saved".**
`src/c706/record/recorder.py:427-438` (on `OSError`: `self.error = e`, the writer is
aborted, "keep riding without a file"), `src/c706/app.py:155-165` (`_make_recorder` returns
None on `OSError`/`TypeError`, so nothing is recorded for the whole session),
`app.py:366-382` (`finish_ride` pushes "Ride saved" without checking `recorder.error`,
`recorder.last_path` or whether a recorder exists).
- **Why it matters:** on a full or failing eMMC, a missing storage root, or a write error
  mid-ride, the rider rides for hours and then sees "Ride saved". On this hardware the
  eMMC and FAT are still unverified, so this is a likely first-ride failure.
- **Fix:**
  - Check free space when a ride starts.
  - When `recorder is None or recorder.error`, show a persistent banner ("Not recording:
    storage error") and a red crossed-out record dot in the status bar.
  - Title the summary "Ride not saved" with the reason when `last_path` is None.
  - Retry opening the file at the next lap.
- Severity high, effort S.

Status (2026-12-28): fixed in `app.py` (`recording_ok`, `storage_problem`, `finish_ride`,
`free_bytes`), `ui/alerts.py`, `ui/statusbar.py`, `ui/pages/summary.py`, `config.py`: persistent
banner and struck-through record mark while nothing is written, "Ride not saved" with the
reason, free-space warning at start (< 16 MB), no-storage start. Not done: retrying the open at
the next lap (requested from the recorder's owner).

**H2. Whether the ride is recording is nearly invisible.**
`src/c706/ui/statusbar.py:200-205`: a 12 px red dot, 14 px amber bars, or "AUTO" in 18 px.
Before the start nothing is drawn. `pages/base.py:50-51` (C click toggles with no
feedback) and `app.py:351-352` give no banner for start, pause or resume. Seen in the
simulator (run 3):
- at 19.5 km/h before the start, the page looks the same as while recording;
- after a C click at 22 km/h, the only change is the tiny amber bars;
- auto-pause shows the 4-letter "AUTO" in the corner and nothing else.

**Why it matters:**
- In under a second, a rider cannot tell "recording" from "paused" or "not started".
- A manual pause does not resume by itself when the bike moves (`ride.toggle`), so a
  stray C press loses data until the rider notices.
- Garmin shows a "Timer stopped" toast and asks "Start ride?" when moving. The Karoo shows
  a paused overlay and a "start ride" reminder.

**Fix:**
- Show a banner for 2 s on start, pause and resume ("Ride started", "Paused", "Resumed").
- While paused or stopped, draw a coloured frame or band on ride pages, for example a
  6 px amber band under the status bar with "PAUSED" (or "AUTO PAUSE"), and grey "Not
  recording" before the start.
- When speed has been above 8 km/h for 20 s and the ride is stopped or manually paused,
  show a repeating banner: "Moving, not recording: press C". Add a beep once audio lands.

Severity high, effort S/M.

Status (2026-12-28): fixed in `app.py`, `ui/statusbar.py`, `ui/alerts.py`, `ui/screen.py`
(`Dirty.fill_within`): 2 s banners for start / pause / auto pause / resume, a 5 px amber frame
on ride pages and an amber "PAUSED" / "AUTO" pill while paused, a grey ring before the start,
"Moving, not recording" after 20 s above 8 km/h (setting `moving_prompt`), sound hook
`hal.beep`. A manual pause still does not resume by itself (owner question 5).

**H3. Fixed "widest text" templates cost a font size: the ride timer falls to 24 px after
an hour.**
`src/c706/ui/fieldcell.py:34-65` (`_WIDEST_Q`) and `draw()` at lines 253-258 (step-down).
Measured with the committed digit fonts in a half-width cell (vw 147 px):

| value | template | font | digit height |
|---|---|---|---|
| speed | "88.8" | num72 | 53 px (8.2 mm) |
| HR, cadence | "888" | num72 | 53 px |
| power | "8888" | num56 | 41 px |
| distance | "888.8" | num56 | 41 px |
| timer under 1 h | "88:88" | num56 | 41 px |
| timer over 1 h | "8:88:88" → step-down | **num34** | **24 px (3.7 mm)** |

"8:88:88" in num44 is 149 px wide, so it misses the cell by 2 px. Simulator run 2 at
1:16:53 on page 2 shows it: the TIME digits are less than half the height of their
neighbours.

**Why it matters:**
- Every ride over an hour turns TIME on default pages 1 and 2 into the smallest text on
  the screen.
- Power, the owner's primary metric, is always drawn smaller than speed (goldens
  `day_page1_power_hr`, `layout_10`).
- Neighbouring cells with different sizes break the "same row, same size" scan pattern
  riders learn on Garmin.

**Fix:**
- Choose templates for the common range and step down only when the actual text needs
  it, with hysteresis: power "888", distance "88.8".
- Show durations as "h:mm" after an hour (Garmin does: 1:16, with the seconds small or
  dropped), or give duration fields a "mm:ss under an hour, h:mm over" format.
- Add num64 and num84 sizes so a step down costs about 15 % instead of 25 to 40 %. The
  ladder jumps 72 → 56 → 44 → 34.
- Keep the size uniform per row: use the smallest font picked in that row.

Severity high, effort S.

Status (2026-12-28): fixed in `ui/fieldcell.py`, `ui/pages/data.py`, `ui/pages/map.py`,
`ui/text.py`, `tools/fontbuild.py`, `src/c706/fonts/` (decision 261228-110636-26): templates
"888" W and "88.8" km with 10 s hysteresis, h:mm with small seconds past an hour, condensed
digits in 12 sizes about 15 % apart, one size per row. Page 1 now: power / HR 76 px, speed /
distance 65 px, timer / cadence 48 px (timer 48 px past an hour too).

**H4. Two quick presses of C end the ride, and two of A power off.**
- `app.py:482-484`: A hold opens the power-off popup from any screen, also while
  recording.
- `popups.py:169-187`: a second A confirms.
- `pages/base.py:61-63` and `popups.py:197-245`: C hold opens End ride with "Save ride"
  preselected, and C selects it.
- The long-press threshold is the nRF's ~0.5 s (c606-oss-HARDWARE.md, key event values).

**Why it matters:** with gloves, or on a rough road, a press of lap or pause easily lasts
0.5 s. A rider who is not looking, and who thinks the press did not register, presses
again:
- the ride ends and the summary covers the screen, or
- the device turns off mid-ride; the ride is saved, but the sensors and GNSS have to
  reacquire and the activity is split.

The vendor firmware behaves the same, but that does not make it safe.

**Fix:**
- While a ride is running:
  - accept a confirming press only after the popup has been open for at least 1 s;
  - preselect "Resume" in End ride (Save is one D press away), or require C to be held
    for 1.5 s to save;
  - make power-off a 2 s hold, then C to confirm (A cancels).
- Keep today's behaviour when no ride is running.

Severity high, effort S.

Status (2026-12-28): fixed in `ui/popups.py` and `app.py` (decision 261228-110638-26): while a
ride is on, popups ignore confirming presses and taps for 1 s, End ride preselects Resume,
power-off needs A held about 2 s (A still confirms, after the 1 s arming). Unchanged with no
ride. Unverified on hardware (nRF hold timing).

### Medium

**M1. Width limits the digit size in every half-width cell; the field count barely changes
legibility.**
Measured value heights (digit height in px):

| layout | cell | speed | HR | power | distance |
|---|---|---|---|---|---|
| 1 | 320x448 | 88 of 414 available | 117 | 88 | 70 |
| 2, 3t top | 320x224 | 88 | 117 | 88 | 70 |
| 4 / 6 / 8 / 10 | 159x88..224 | 53 | 53 | 41 | 41 |
| map strip, 3 fields | 107x96 | 33 | 33 | 24 | 24 |

- In layout 4 a cell has 190 px of value height, and the digits use 53 px (28 %). Golden
  `layout_4` shows mostly white space.
- A one-field speed page (`layout_1`) draws 88 px digits in a 414 px box, because "88.8"
  in num160 is 321 px against 308 px available.
- The cause is Noto Sans Bold's wide digits (num72 "8" advance 41 px for 53 px digit
  height, ratio 0.77) and the coarse ladder.

**Why it matters:** choosing 4 fields instead of 8 is how a rider asks for bigger numbers.
Today it gives them nothing.

**Fix (M/L):**
- Build the num fonts from a condensed face, for example Noto Sans Condensed or Display
  SemiCondensed Bold (OFL, so it can be built with `tools/fontbuild.py`). Garmin and the
  Karoo both use narrow numerals. At a width/height ratio of about 0.55, "888" in a 147 px
  cell could be about 85 px tall (estimate).
- Add the intermediate sizes (H3).
- In full-width cells, reduce `PAD` or allow 2 px of overhang for num160 speed.
- Show the field count's effect in the layout picker.

Severity medium, effort M.

Status (2026-12-28): fixed in `tools/fontbuild.py`, `src/c706/fonts/`, `ui/text.py`
(decision 261228-110636-26): Noto Sans ExtraCondensed Bold digits (ratio 0.63), ladder
200/160/138/120/104/90/78/66/56/48/40/34. Layout 4 cells now draw "888" at 87 px digits
(num120), a full-width cell "888" at 146 px; flash +30 951 bytes. Not done: PAD / overhang
for one-field speed (num160, 116 px) and showing the effect in the layout picker.

**M2. No alerts for lost sensors, lost GNSS, low battery or storage; status icons are too
small to notice.**
- The only producers of banners are AXS low battery (`controls.py:404-405`) and "Sensor
  paired". `sensors/manager.py:797-806` only logs "lost".
- In the status bar a lost sensor is a 16 px icon with a red stroke
  (`statusbar.py:182-185`), and low battery is a 13x3 px bar.
- With five pages (the default), the speed/cadence icon is dropped: in `statusbar.py:225-233`
  the dots end at x 175 and the icon would start at 171.
- In simulator run 3, a power-meter drop shows only a grey "--" over the graph and the
  struck-out bolt.
- Device battery at 10 %: nothing. No sound (audio pins unknown).

**Why it matters:** a rider doing intervals on power notices a dead power meter only when
looking for the number. The Karoo and Garmin both show a banner and beep on "sensor lost",
"GPS lost" and "battery low".

**Fix:**
- Show a 3 s banner on connected, lost and reconnected for paired sensors, rate-limited
  per sensor; on GNSS lost and regained while recording; at device battery 20 / 10 / 5 %;
  and on storage errors (H1).
- Reuse `app.notify` with a compact banner (M9).
- Make the dots 9 px apart so the icons fit.

Severity medium, effort M.

Status (2026-12-28): fixed in `ui/alerts.py`, `app.py` (`alert`, banner queue, `sound`),
`ui/statusbar.py`: sensor lost / back (rate-limited per sensor), GNSS lost (10 s) / back while
riding, storage; settings `alert_sensors`, `alert_gnss`; battery 20 / 10 / 5 % banners come
from `c706.power` under `alert_battery`. Dots 9 px apart. No sound (audio pins unknown; hook
`hal.beep(kind)`). Sensor names in the banners need `id` / `name` in
`SensorManager.summary()` (requested); until then the kind is named ("Heart rate sensor").

**M3. Touch stays live during a ride with no lock; rain and water films can open editors.**
- `input.py:100-137`: any contact becomes a tap, a long tap at 650 ms, or a swipe.
- `pages/base.py:65-75`: swipe down opens the menu.
- `pages/data.py:64-69` and `pages/map.py:305-311`: a long press opens the field editor.
- `popups.py:156-165, 247-251`: a tap picks popup buttons or rows directly.

**Why it matters:**
- Capacitive panels report phantom touches and long presses under water films. Whether
  the AXS15231 filters these is **unknown**, so my confidence is medium.
- A full-screen field editor mid-ride hides all data, and further phantom taps can change
  a field's source.
- With full-finger gloves touch will not work at all, so keys remain the main path. That
  part is fine.

**Fix:**
- Add a setting, Touch: "On" / "Off while recording" / "Off".
- Add a quick toggle (B hold could cycle backlight and touch lock, or use a menu item).
- Ignore long press on fields while recording unless enabled.
- Require a key or two taps for End-ride rows.
- Show a small lock glyph in the status bar.

Severity medium, effort S/M.

Status (2026-12-28): fixed in `app.py` (`touch_locked`, `handle`), `ui/pages/base.py`,
`ui/pages/map.py`, `ui/statusbar.py`, `ui/settings.py` (decision 261228-110638-26): setting
"Touch while riding" (`map` default: touch off on ride pages and popups while riding above
3 km/h, map zoom buttons live; `off`; `on`), padlock in the status bar, long press on a field
during a ride asks "Edit this field?" (C), End ride taps wait 1 s. No quick-toggle key.

**M4. The zone palette fails its own colour-blind claim at key boundaries.**
`src/c706/telemetry/zones.py:42-60`, decision 261227-231740-13 ("Neighbouring zones also
differ in lightness"). Measured (CIELAB, Machado 2009 simulation, RGB565-quantised):
- **L\*** of grey / blue / green / orange / yellow / red / purple = 62 / 56 / 61 / 66 /
  83 / 49 / 49. HR zones 1 to 4 lie within 10 L\*, so the lightness claim does not hold.
  Red and purple are equal.
- **Deuteranopia:**
  - power Z2 blue against Z7 purple: ΔE 6 (indistinguishable);
  - Z4 yellow against Z5 orange: ΔE 16 (the threshold / VO2 boundary);
  - Z1 grey against Z3 green: ΔE 18.
- **Protanopia:** blue against purple ΔE 15.
- **Solid-cell ink:** white on HR Z2 blue is 3.6:1, on Z1 grey 3.0:1 with black. White on
  blue is the most common endurance zone and is weak in sun on a transflective panel.

**Fix:**
- Rebuild the palette on a lightness ramp, for example: Z1 light grey L\*80, Z2 blue 50,
  Z3 green 65, Z4 yellow 88, Z5 orange 60, Z6 red 45, Z7 dark purple 30. Check it with the
  same simulation.
- Use black ink on Z2 blue (5.8:1).
- Draw the zone number as a small "Z4" badge in the caption row of graph and solid cells,
  so colour is never the only cue.
- Optionally add a "colour-blind safe" palette setting.

Severity medium, effort S.

Status (2026-12-28): fixed in `ui/theme.py`, `ui/fieldcell.py`, `ui/settings.py`
(decision 261228-110637-26, superseding the colours of 261227-231740-13): lightness-ramp palette
(L* power 83 46 74 89 60 38 24), every pair dE >= 21 under protan / deutan / tritan simulation,
ink >= 5.3:1 on every zone (`tests/test_ui_zones.py`), "Z4" badge in solid and graph cells
(setting, on). No separate palette option: the default is the safe one.

**M5. The day map is hard to read in sun, and the map lacks pan, scale and a clear
position marker.**
`src/c706/maps/style.py:50-63` and `ui/pages/map.py:26, 190-224`, goldens
`map_oakham_day_heading`, `oakham_z15_day`.
- **Low road contrast:**
  - white minor roads against residential fill: 1.3:1;
  - minor-road casing against the background: 1.9:1;
  - pastel land fills compress further in reflective mode.
- **Marker blends into lines:** the position arrow (0x1060FF, about 22 px) sits on the
  ridden track (0x1E88E5, ΔE 46, the same hue) and cycleways are blue too (track against
  cycleway ΔE 40, deuteranopia 27). In the golden the arrow merges into the track line.
- **Small zoom buttons:** + and - are 44 px (about 6.8 mm, estimate) and stacked with no
  gap between their hit boxes (`btn_rects` with slop ±4: 8 px gap minus 8 px). That is
  small for gloves (≥ 60 px recommended).
- **Missing controls:**
  - no drag-pan: swipes change the page;
  - no auto-zoom;
  - "Z15" means nothing to riders, where a scale bar would;
  - the +/- buttons and "Z15" still show on "No map data".

**Fix:**
- Add a high-contrast day style: casings #6E6A62 at 1 px or more from z14, no or paler
  residential fill, minor roads 3 px at z15.
- Make the arrow 32 px, in a colour no line uses (for example black with a white edge, or
  orange-red), and the track a darker purple-grey or 50 % blended.
- Make the zoom buttons 60 px with an 8 px gap.
- Add a 100 m / 500 m scale bar in place of "Zn".
- Add a map pan mode, and auto-zoom by speed later.

Severity medium, effort M.

Status (2026-12-28): fixed in `maps/style.py` and `ui/pages/map.py`: casings #6E6A62 1 px a
side from z14, minor roads 3 px at z15, paler residential fill, track #37474F, arrow black with
a white edge (night amber), 60 px zoom buttons 8 px apart, a scale bar instead of "Zn", buttons
and scale hidden without tiles. Not done: a 32 px arrow (its shape is in `maps/view.py`,
requested), pan and auto-zoom.

**M6. No first-run setup; wrong defaults drive zones, calories, the clock and FIT times.**
`ui/settings.py:72-81, 140-142`: the defaults are FTP 200, max HR 185, male, 75 kg, UTC+0.
- Time zone is a number editor in 30-minute steps, so +05:45 cannot be reached and DST
  has to be changed by hand twice a year.
- Nothing prompts the rider on first boot.

**Why it matters:** the first ride's zone colours, kcal and the status-bar clock are wrong,
and the rider may not find out why. The Karoo takes this from the account during setup.

**Fix:**
- Add a skippable first-boot flow: units → time zone (or "from phone" once the companion
  exists) → max HR / LTHR → FTP → weight → "Search for sensors".
- Import whatever the vendor config holds (sensors are already imported).
- Use 15-minute time-zone steps and a DST toggle.

Severity medium, effort M.

Status (2026-12-28): fixed in `ui/setup.py`, `app.py` (`_first_run`), `ui/settings.py`: a
skippable "Set up" list on the first boot with storage (units, time zone by hand or from the
GNSS longitude, max / resting HR, FTP, sensors), also under Rider profile; time zone in
15-minute steps. Not done: DST toggle, weight / LTHR rows, vendor-config import of the profile.

**M7. A crash or reboot mid-ride ends the ride without a word.**
`main.py:90-95, 115`: `recover_rides` finalises the `.part` file at boot, and the pages then
show 0:00 with no message.
- **Why it matters:** a brown-out or watchdog reset splits the ride, and the rider may ride
  on without recording (H2).
- **Fix:** when a recovered ride ended less than about 2 h ago, show a popup "Continue
  last ride?" (C = continue, A = new). Continuing starts recording with the recovered
  totals, or at minimum a new file plus a banner "Previous ride recovered and saved".

Severity medium, effort M.

Status (2026-12-28): deferred by the UX fix session (`main.py` is not the UI's; it calls
`app.notify("Ride recovered", ...)`, which the compact banner shows). "Continue last ride?" is
not done.

**M8. Menus never time out, and while one is open the page keys and AXS buttons move the
selection instead.**
`ui/menu.py` (no timeout), decision 261228-003833-18 ("a remote 'next page' pressed inside a
menu moves the selection"), map zoom mode (`pages/map.py:282-293`: AXS "next page" → D →
zoom in).

**Why it matters:**
- A menu left open after a stop covers every field.
- The owner's main remote action, paging, then silently scrolls a list instead.

**Fix:**
- While recording, close menus after 30 s without input and return to the last page.
- Leave map zoom mode on any remote press (or map "next page" to a real page change
  there).
- Consider letting remote page actions close menus, as "page N" already does.

Severity medium, effort S.

Status (2026-12-28): fixed in `app.py` (`_menu_timeout`, `_remote_page`), `ui/settings.py`
(decision 261228-110638-26): menus close after 30 s without input while a ride is on (setting
15 s / 30 s / 1 min / never); a remote's next / previous page closes menus and zoom mode and
changes the page.

**M9. Banners cover the top row for 4 to 6 s, and a notification can only be closed by
touch.**
- `popups.py:255-299`: the lap banner is 112 px, notifications 128 px, at the top of the
  content area.
- `app.py:441-448`: the lap banner lasts 4 s. Notifications last 6 s and close only on a
  tap (`Banner.event`), so a gloved rider cannot dismiss one with a key.

**Why it matters:**
- On the default pages the top row is power and HR. The lap banner hides power for the
  first 4 s of every interval, which is exactly when the rider wants it.
- Goldens: `banner_lap`, `banner_notification`.

**Fix:**
- Make the lap banner 56 to 64 px (lap number, time and distance on one line), or put it
  at the bottom.
- Let a B click close a visible banner (consumed, so it does not open the menu).
- Shorten the lap banner to 3 s.

Severity medium, effort S.

Status (2026-12-28): fixed in `ui/popups.py` (`Banner`) and `app.py` (`banner_y`, queue): 60 px
one-line lap banner for 3 s, 84 px notifications, placed at the top or bottom of the content,
whichever covers fewer live power / HR fields; B closes a banner. Long notification text is cut
to one line.

### Low

**L1. Key semantics are inconsistent across screens.**
- In the number editor E increases (`menu.py` NumberEditor); in map zoom mode D zooms in
  (`pages/map.py:286-289`). The order of D and E on the device is itself a guess
  (sim.md).
- In Confirm C means yes (`popups.py:151`), but in PowerOff C means cancel (`:181-185`).
- The "Power off" menu item is reached with C, and then its popup asks for A.
- Confirm popups show no key hints on their buttons.
- **Fix:**
  - Once the physical layout is confirmed, make "up = more" everywhere (zoom in = the
    upper key).
  - Put key letters on popup buttons ("C Save", "A Cancel").
  - Let C confirm Power off when it was opened from the menu.

Severity low, effort S.

Status (2026-12-28): partly fixed in `ui/popups.py`: key letters on Confirm buttons ("A
Cancel", "C Discard", "A Power off"). D / E direction waits for owner question 2; C does not
confirm Power off.

**L2. Day/night is manual only; there is no backlight timeout; the night theme flashes
bright.**
`ui/theme.py:114-140`; ui.md "Not done". `telemetry/sun.py` already computes sunrise and
sunset.
- The night banner background is near-white (235): 128 px of white at night.
- Solid zone cells keep full saturation on black.
- Backlight can be set to 0 % (`settings.py:94-95`, `lo=0`), which leaves a dark screen
  that the B hold "turns on" to 0.
- **Fix:**
  - Add Theme: Auto (switch at sunset and sunrise from GNSS position and time), with a
    separate night backlight level.
  - Use a dark-grey night banner with an accent edge.
  - Dim solid cells by about 30 % at night.
  - Set the backlight minimum to 10 %.
  - Add a backlight timeout option for battery life when not recording.

Severity low, effort S/M.

Status (2026-12-28): night banner is dark grey (`ui/theme.py`). Backlight timeout and night
level are in `c706.power` (power fix session). Not done here: theme Auto, dimmed solid cells.

**L3. Status-bar layout collisions.**
- "AUTO" (the auto-pause label) runs into the first page dot (`statusbar.py:31, 205`:
  `PAGES_X` is fixed at 116; seen in run 1).
- The speed/cadence icon is dropped with 5 pages (M2).
- **Fix:** start the dots after the ride-state element, and narrow the dot pitch.

Severity low, effort S.

Status (2026-12-28): fixed in `ui/statusbar.py`: dots start after the ride state, 9 px pitch;
icons that do not fit are left out in both icon modes.

**L4. The page editor is list-only and loses fields on layout changes.**
- `pageedit.py:119-123` lists "1 Power 3s ... 6 Cadence" with no picture of where field 3
  sits.
- `config._fit_fields` (`config.py:189-191`) truncates fields when a smaller layout is
  chosen, with no confirmation; going back to 6 fields refills with fillers.
- The "Choose data" categories open at the top, not at the current field's category.
- There are no named pages, no enable/disable per page, and no ride profiles (Road /
  Gravel / Indoor page sets).
- **Fix:**
  - Draw the page layout with the selected field highlighted while moving through fields.
  - Keep truncated fields in a hidden list for that page until the next save of a larger
    layout.
  - Preselect the current category.
  - Treat profiles as a roadmap item.

Severity low, effort M.

Status (2026-12-28): deferred (effort M; not in this round).

**L5. Empty and error states lack a next step.**
- "No map data" does not say where packs go (`pages/map.py:171-172`). "Map not available"
  is vague.
- A failed pairing is silent (`sensors_menu.py:150-154`, only success shows a banner).
- "Searching..." gives no hint such as "Wake the sensor: spin the crank or wheel".
- **Fix:**
  - "No map data. Copy a region pack to c706/maps" (until Wi-Fi exists).
  - "Pairing failed" banner.
  - A one-line hint under "Searching...".

Status (2026-12-28): partly fixed in `ui/pages/map.py`: "No map data" adds "Copy a region pack
to c706/maps". Pairing-failed banner and the search hint are not done (sensor screens).

Severity low, effort S.

**L6. A heading-up map may spin at standstill (inferred).**
`pages/map.py:139-146` redraws on a heading change of 5° or more, and the committed
`gnss.py` publishes the RMC course at any speed.
- Whether the Airoha receiver freezes its course at low speed is **unknown**.
- `gnss.py` is being changed, so the fix belongs on the map side: hold the last heading
  below about 3 km/h.

Severity low, effort S.

Status (2026-12-28): fixed in `ui/pages/map.py`: below 3 km/h the last heading is kept.

### Coming from a Karoo: what the owner will miss (not counted above)

Most of these are already on the roadmap. Listed so they can be ordered by what the owner
will feel on the first rides:
- Turn-by-turn routes with an off-course alert and an elevation / climb profile.
- Audible beeps for lap, auto-pause, alerts and turns.
- Auto day/night and auto brightness.
- Map pan and pinch.
- Ride history on the device.
- Automatic upload.
- Smart alerts (HR or power ceiling, eat / drink reminders).
- Ride profiles per bike.
- A visual page editor, on the device or the companion.

The Karoo's "swipe down for quick controls" maps well to swipe-down → page menu here. Both
devices use physical buttons for start and lap, so the key-first design will feel normal.

## Good as is (keep)

- The key map keeps the vendor roles (A lap / power, C start / end, D / E pages) and gives
  B one meaning: menu, with hold for the backlight. Every touch function has a key path
  except closing a banner (M9).
- AXS buttons travel the same path as keys (`controls.py`). The Learn-a-button screen and
  the defaults (F1 previous, F2 next, double press = page 1) mean the first ride works
  without setup.
- End ride pauses the ride first, offers Save / Discard / Resume, maps A to Resume and
  asks again before Discard. Discard's "cancel" returns to the End ride list. Power off
  saves a running ride.
- Menus: 56 px rows (about 8.6 mm), at most four levels for any setting, back by A, swipe
  right or the title arrow. "Edit this page" comes first and is preselected. Choice lists
  show the current value. The number editor has 68 px ± targets, Cancel / Save buttons
  and a key hint.
- A long press on a field opens that field's editor, as on the Karoo.
- The day theme is black on white for the transflective panel, with a black status bar.
  Graph fills are blended so the digits stay readable (`night_page4_graphs` shows white
  digits over dark fills). Missing values show as grey "--" instead of stale numbers.
- Sensor screens: two-line rows (name; type · radio · state · battery), search results
  sorted by signal, preset names ("Gravel bike"), the vendor sensor list imported on first
  boot, and zero offset reachable from the power meter's detail screen.
- The map anchors the arrow low in heading-up mode. The night map's magenta route against
  the blue track is clear (`oakham_z13_heading_night`). The OSM attribution is always
  drawn.
- Partial redraws and flushing only changed cells (good for frame time and battery).

## Open questions for the owner

1. Do you, or anyone who will use this, have red/green colour-vision deficiency? This
   decides how far M4 should go (palette option or zone badges only).
2. On the real C706, which of D and E is physically higher? This fixes up/down and zoom
   direction (L1).
3. In rain, would you rather touch be off while recording (keys and AXS only), or a quick
   lock gesture (M3)?
4. What should AXS long presses do: lap, map zoom, page 1, backlight? And should remote
   page buttons change pages even when a menu is open (M8)?
5. Should a manual pause resume automatically when you start moving (Karoo-style), or
   only remind you (H2)?
6. Do you want ride profiles (Road / Gravel / Indoor page sets with their own sensors)
   soon, or is one set enough until the companion app lands?
7. Lap feedback: compact banner, bottom banner, or Garmin-style full-width (M9)?
8. Can someone confirm the panel diagonal? The physical sizes above assume 3.5".
