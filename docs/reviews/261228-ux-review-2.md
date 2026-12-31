# UX review, round 2: the rider's experience as it stands (2026-12-28)

Reviewer: review-ux (agent), read-only. Working tree on commit 88374bb plus the uncommitted
stock-nRF changes (`input.py`, `devices/nrf.py`, `power.py`, `statusbar.py` and others).

Scope: the five keys with the stock N74 1.156 timings, the page carousel and the new climb
page, menus, alerts / banners / popups, touch lock, readability, first boot, rider-visible
errors, the start / pause / save / discard flow and wording.

Method: read `src/c706/app.py`, `input.py`, `power.py`, `main.py`, `ui/`, `phone/menu.py`, the
design docs and decisions; looked at the goldens in `tests/golden/ui` and `tests/golden/route`;
ran 24 scenarios against the real `App` on the test HAL with key events timed as the companion
spec gives them (first hold at 1250 ms, repeats every 250 ms, release). The scripts are in the
reviewer's scratch directory, not in the repo. Garmin and Karoo behaviour not found in
`docs/research/` is from memory and marked so. `tests/test_ui_input.py`, `test_ui_ux.py`,
`test_ride_pause_warning.py` and `test_climb_scale.py` pass (61 tests). Crash-log code was not
reviewed (in progress elsewhere).

"Verified (run)" means I reproduced it in the app; "verified (code)" means read only; "needs
hardware" means the code is as described but the effect depends on the unit.

## Summary

| Severity | Count | IDs |
|---|---|---|
| Blocker for the first hardware trial | 0 | |
| High | 1 | U1 |
| Medium | 7 | U2 to U8 |
| Low | 10 | U9 to U18 |

- Nothing in the UI blocks the first trial. The key model handles the stock timings: a press
  of 1.19 to 1.26 s becomes a click, a double click becomes two clicks, and no screen needs a
  double click.
- The one finding that will cost ride data on a normal first ride is U1: pressing C while the
  ride is auto-paused resumes it.
- The other medium findings are states where the device goes quiet when it should speak: End
  ride left open, a start without a fix, touch live while moving and not recording, the B+C
  chord, and faults at start-up or on a settings write.

## Findings

### High

**U1. C pressed during an auto-pause resumes the ride instead of pausing it.**
Verified (run). `src/c706/telemetry/ride.py:309-315` (`toggle()` calls `resume()` for every state
other than stopped and running), although `pause()` at `ride.py:299-301` already handles "a
manual pause during an auto-pause stays paused". `ui/pages/base.py:76-77` sends the C click to
`toggle()`. Auto-pause is on by default (`telemetry/profile.py:55`).

On the bike: the rider stops at a cafe, the pill shows "AUTO". They press C to pause before
walking in, as on a Garmin or a Karoo (from memory: there the press stops the timer). The
banner says "Resumed" (green), three seconds later
"Auto pause". The ride is still only auto-paused, so pushing the bike at 2.9 km/h resumes it
(run: state `running`) and the walk is recorded. Pressing C twice, or once more after
"Resumed", gives a different result depending on the three-second window. No reminder covers
this, because the paused reminder is for manual pauses only.

Fix: in `toggle()`, treat `AUTOPAUSED` as running: `pause()` (which makes it a manual pause and
should emit "pause" so the banner says "Paused"). Resume stays on the next C click. Add a test
next to `tests/test_ride_pause_auto.py`.

### Medium

**U2. The End ride popup pauses the ride, never times out, and silences the paused reminder.**
Verified (run). `app.py:569-575` pauses a running ride before opening `EndRide`;
`ui/popups.py:220-222` gives it no timeout; `ui/alerts.py:219-222` skips the "Ride paused"
reminder while any popup is open. Run: C hold, then 120 s at 30 km/h: the popup is still open,
the state is `paused`, no banner was raised.

On the bike: a 1.25 s press of C (a gloved pause press held too long, or a hand resting on the
unit over rough ground) opens the popup. If the rider does not look down, the rest of the ride
is not recorded, and the one alert built for that case is switched off.

Fix: while the popup is open and the speed is above the reminder's 6 km/h for 10 s without
input, choose Resume (close the popup, resume, show "Resumed"). At least stop suppressing the
reminder for `EndRide`.

**U3. A ride started without a GNSS fix gets no notice, and the "lost" text is wrong without a
speed sensor.**
Verified (run). `ui/alerts.py:250-271`: the GNSS alert only counts after a fix has been seen in
this ride. Run: C with no fix and no speed sensor, 40 s: the only banner is "Ride started";
speed shows grey "--", distance stays 0.00, and the cue is a small grey pin in the status bar.
`alerts.py:268`: "Distance from the speed sensor only" is shown even when no speed sensor is
paired.

On the bike: the first rides will start cold (A-GNSS is planned, the first NMEA can take a
minute, `docs/hardware/c706.md` row GNSS). The rider presses C at the door and rides off; the
first minutes have no distance or track. Auto-pause and the "moving, not started" reminder also
need a speed, so both are silent until the fix.

Fix: when a ride starts without a fix, show a warn banner "No GNSS fix yet" with "No distance
or track until it has one" (or "Distance from the speed sensor" when one is connected), and an
ok banner "GNSS fix" when it arrives. Choose the second line of "GNSS signal lost" the same way.

Status (2026-12-30, external review fixes): the second line of "GNSS signal lost" is chosen by
whether a wheel sensor gives a value (finding 22e). No notice for a ride started without a
fix yet: open.

**U4. The touch lock depends on recording, not on moving.**
Verified (run). `app.py:859-867`: `touch_locked()` is false unless the ride state is `running`.
`ui/pages/base.py:100-112` asks "Edit this field?" only while a ride is on, and
`app.py:813-820` closes menus only while a ride is on. Run: ride not started, 30 km/h, a
0.8 s contact on a field opens "Field 1" at once, and it is still open 120 s later with the
"Moving, ride not started" banner under it.

On the bike: riding to the start, riding home after saving, or riding on with the ride paused,
rain or a sleeve gets the full touch UI: page swipes, the menu on a swipe down, the field
editor without a confirmation and without a timeout.

Fix: lock on speed above 3 km/h whatever the ride state (keep "running" out of the test), and
apply the long-press confirmation and the menu timeout whenever the bike is moving.

Status (2026-12-30, external review fixes): partly fixed in `app.py` `touch_locked()`: with
`touch_ride` "off" the lock holds for the whole ride (finding 23d), and a missing speed
reading keeps the lock as it was (23e). The lock before the start, after the save and with
"map" while paused is as described above: open.

**U5. Holding B and C together is the stock nRF's reset chord; the app reacts to both holds
and then loses its keys without saying so.**
Verified (code) for the app side; needs hardware for the chord. Companion spec §5 (lines
1256-1259): B and C both in hold for about 2.93 s puts the nRF in state 2, "UART stops", and a
later long A resets it. `ui/pages/base.py:83-89`: the B hold turns the backlight off and the C
hold opens End ride, which pauses the ride. Nothing in `app.py` or `ui/` reports a silent key
link (the only use of link silence is `power.py:89`, for the charge state).

On the bike: about 4.2 to 4.4 s of B+C (a grip on the unit when taking it off the mount; 4.4 s
is the figure in `docs/design/devices.md:398`) gives a dark
backlight, a paused ride under an End ride popup, and keys that no longer answer. Touch still
works, which the rider has no reason to guess.

Also `docs/hardware/bring-up.md:87, 124, 152` tell the owner to "hold all keys" to reset a hung
unit, while `docs/hardware/c706.md` row "nRF link, N74" and `docs/design/sim.md:201-203` say
all five keys do nothing on N74 1.156 and the chord is B+C, then a long A.

Fix: when B and C both report a hold, do not toggle the backlight or open End ride; flush the
ride file and show "Restart: keep holding B and C, then hold A". When no nRF frame has arrived
for a few seconds, show a persistent banner "Keys not responding" (touch still works). Correct
bring-up.md once the chord is timed on the unit.

**U6. Faults at start-up and failed settings writes are logged, never shown.**
Verified (code and run). `main.py:232` (`app.phone_error`), `main.py:498` (`app.start_error`),
`main.py:501` and `hal/device.py:265-270` (nRF silent at start) and the supervisor's restart
counts (`main.py:82-83`) are written and never read by any screen: `ui/pages/status.py:132-179`
has no row for them. Menu > Phone shows "Phone link not available" with no reason
(`phone/menu.py:29`). `app.py:263-266, 515-519, 543-546` swallow `OSError` from the pages,
settings and profile writes. Run: with `settings.save` raising EIO, changing the theme shows
no banner.

On the bike: the trial is where these happen. A rider with a silent nRF has dead keys and no
battery reading on a normal-looking page. A rider whose page or profile edit did not reach the
eMMC finds it gone after the next start.

Fix: a "Faults" section at the top of Status (shown only when not empty): "Key controller: no
reply", "Phone services: not started", "Display: started on retry n", "UI restarted n times",
and a storage row with free space. An alert "Settings not saved" with "Storage error" when one
of the three writes fails.

**U7. Zooming the map with keys takes a menu visit and a timed mode, while the climb page
uses a D / E hold.**
Verified (code). `ui/pages/map.py:389-402` handles keys only in zoom mode; zoom mode is entered
from the page menu (`map.py:424-439`) and ends after 8 s. `ui/pages/data.py:83-104` gives D / E
holds to the chart scale on the climb page. On the map page D / E holds do nothing
(`pages/base.py:83-90`).

On the bike: with gloves or a locked screen the path is B, C, then D or E within 8 s, and A, B
or C to leave, and in that mode C does not pause and A does not lap. One page further on, the
same intent is a hold.

Fix: D hold zooms in and E hold zooms out on the map page, with the climb page's repeat rule.
Keep "Zoom mode" for the remote buttons.

**U8. The first boot opens a setup list that the bring-up notes do not mention, and it is
offered once only, used or not.**
Verified (run). `app.py:144-151`: on board `c706` the first start pushes "Set up" and saves
`setup_done` before the rider has done anything. Run: the list is still open after 2 minutes;
nothing closes it but A, B, "Done" or a swipe.

On the bike: the owner's first sight of the firmware is a menu, not a data page, and it comes
at bring-up step 3, before the self-test has checked the keys and touch (step 4). If either is
wrong on the unit, the list cannot be left, and `docs/hardware/bring-up.md` does not say it
will be there. A power cut during setup means it is
never offered again. The list has no line on the keys, no weight, sex or birth year (calories,
`ui/setup.py:49-64`), and its "Time zone from GNSS" gives whole hours without DST
(`setup.py:17-25`); the companion app's `time.set` will cover the zone later
(`link/device.py:89-91`).

Fix: save `setup_done` on "Done" or after the first value is changed; replace the first row
with "D / E move, C select, A back"; add weight and birth year; say in bring-up.md step 3 that
"Set up" opens and A leaves it.

Status (2026-12-30, external review fixes): `setup_done` is saved when the list is left, so
set-up cut short is offered again (finding 24a). The key line, weight and birth year, and the
bring-up note: open.

### Low

**U9. The auto power-off popup's red button reads "C Power off", and C keeps the unit on.**
Verified (run). `power.py:651-666`: `Confirm`'s default `ok_key="C"` labels the button, and
`event()` cancels on any key. Fix: `ok_key=""`, button text "Power off now" (touch only), and
"A Keep on" becomes "Any key: keep on".

**U10. Power-off while riding needs a 2.75 s hold with nothing on screen until then; the
documents say 2 s.**
Verified (run). `app.py:44-45` adds 1500 ms to the first hold event, and its comment still
assumes 0.5 s. Run: popup at 2750 ms while riding, 1250 ms otherwise. `docs/design/ui.md:284,
598` say "about 2 s". Fix: `POWER_HOLD_MS = 750`, and a one-line banner "Keep holding A to
power off" from the first hold event; update ui.md.

**U11. After a lost release frame, the next hold of that key starts as a repeat.**
Verified (run). `input.py:72-87` keeps `_long[idx]` until a click or release; `devices/nrf.py:
784-790` clears the link's own copy on an nRF restart but not this one. Run: the next C hold
does not open End ride (the rider must click C once first), and the next A hold while riding
opens the power-off popup at 1.25 s instead of 2.75 s. Fix: in `Keys.feed`, treat a raw 4 that
comes more than 600 ms after the previous one as a new hold; reset `App._a_hold_ms` the same way.

**U12. With six pages the status bar has no room: sensor icons disappear while paused.**
Verified (run, golden). `ui/statusbar.py:269-294` drops icons that do not fit after the page
dots. Run with power, HR, speed / cadence and shifting sensors paired, battery 87 %, six pages:
paused, no sensor icon is drawn; running with the padlock, shifting is dropped; with a phone
connected as well, only power and HR remain. `tests/golden/ui/popup_end_ride.png` shows the
paused case. The struck icon is the only lasting sign of a lost sensor after its 5 s banner. Fix: when the icons do not fit, show the page position as "1/6" (or hide the
dots), since the dots carry the least.

**U13. Small or faint text on what is read while riding.**
Verified (code, goldens).
- `ui/route_view.py:327, 530-538, 745-763` draw chart labels and climb numbers in ui14;
  `docs/design/ui.md:121` sets a 16 px floor for text read while riding.
- `route_view.py:748-763`: with the automatic scale the summit elevation is drawn at the
  chart's top right, where the profile is highest. In `tests/golden/route/climb_on_half_day.png`
  the profile line runs through "278"; in `climb_on_half_night.png` it is grey on yellow.
- `ui/theme.py:145`: day `faint` (150, 150, 150) on white is 2.96:1. It carries instructions,
  not only stale values: `ui/menu.py:417-419` ("E up  D down  C save  A cancel"),
  `route_view.py:480, 730` ("Menu > Routes", "A climb shows here when the road rises").
- The reminder's action line ("Press C to resume") is the 18 px regular font
  (`ui/popups.py:342-343`).

Fix: ui16 for chart labels; put the summit label left of the summit or above the chart; use
`muted` (72, 72, 72) for instructions; draw the reminder's second line in the 24 px body font.

**U14. Battery banners look like notifications and say "Ride saved" without checking.**
Verified (run, code). `power.py:502`: "Battery low" goes through `notify()`, so 20, 10 and 5 %
are the same blue-edged banner for 8 s with no sound hook. `power.py:508-517`: the critical
banner says "Ride saved. Powering off." whatever `finish_ride` found. Fix: `app.alert("battery",
...)` with kind "warn" at 20 and 10 %, "alert" at 5 %; take the critical text from
`recorder.last_path` as the summary does.
Status 2026-12-30: the critical text now comes from the recorder's save result
(`App.save_line`, decision 261230-121500-120; external review 04a). The banner kinds are open.

**U15. Discarding a ride ends without a word; deleting a route preselects "Delete".**
Verified (run, code). `app.py:591-595`: after "Discard" the page is back with a grey ring and no
banner. `ui/route_menu.py:147-153`: "Delete route" opens a list with "Delete" selected, so
C, C deletes, unlike every other destructive action (`Confirm`, danger button, armed). Fix: a
2 s "Ride discarded" banner; use `Confirm` for the route.

**U16. On-screen hints point to steps the rider cannot take yet.**
Verified (code). "Copy a region pack to c706/maps" (`ui/pages/map.py:228`), "Copy GPX or FIT
files to c706/routes" (`ui/route_menu.py:65`), "copy rides off the device" (`app.py:650-652`).
USB mass storage is planned (`docs/roadmap.md` M1); today the path is `tools/c706sync.py`.
Fix: name the tool ("with c706sync over USB") until mass storage or the app does it.

**U17. Climb page details.**
Verified (run, code).
- A D / E hold steps the climb chart and the route profile together (`ui/pages/data.py:
  100-103`), although their scales differ by a factor of ten and the menu sets them one by one.
- Without a route the default page 4 is two placeholders ("No climb", "No route"), and without
  a map pack page 3 is one too: two of the six default pages are empty on the first rides.
- Run: with no route, a D hold still shows "Scale 10.0 km" over an empty chart.

Fix: step only the upper chart on a hold (or the one with a route state); without a route let
the lower cell show the altitude graph of the ride so far; no scale hint without a chart.

**U18. Menu details.**
Verified (run, code).
- "Self-test (restarts)" is a top-level item next to "Power off" (`ui/settings.py:51-52`);
  E from the top of the menu lands on "Power off". Move the self-test under About.
- Menus opened with a key take touch while moving (`app.py:799-803`; run: a tap at 30 km/h
  opened "Rider profile"), including popups over them. Lock touch there as well when
  `touch_ride` is not "on".
- B during the track-change popup closes the popup instead of opening the menu
  (`app.py:795-798`; run). Let B pass through a low-priority banner.
- B or E held in the first 3 s after start reboots into the REPL or the self-test with no
  message (`hal/device.py:61-63, 280-300`); the REPL boot is a dark screen. Draw one line on
  the splash before the reset.

## Needs hardware to confirm

1. First hold at about 1.25 s and repeats at 250 ms (spec §5). It sets: End ride and backlight
   at 1.25 s, power-off while riding at 2.75 s (U10), chart scale steps every 500 ms (the 450 ms
   gate passes every second repeat), number editor big steps at 4 per second.
2. A fast double press: two 1s, one 2, or a 1 followed by a 2. `devices/nrf.py:931-935` turns
   a 2 into two clicks; if the nRF sends 1 then 2, two presses become three clicks (C: start,
   pause, resume).
3. Clicks arrive on release. Whether a page change feels late with gloves is a judgement for
   the owner.
4. Which of D and E is the upper side key (first review, question 2): it decides "next", "zoom
   in" and "E up" in the number editor.
5. The B+C chord: time, what the ESP sees, whether power is cut (U5).
6. Touch under water and with gloves; whether the AXS15231 reports phantom long presses (U4).
7. Sunlight: the 5 px amber pause frame on white, `faint` grey, zone colours, the 15 %
   dimmed level after 15 s (bring-up.md "Owner checks in person" covers most of it).
8. No sound exists yet, so every alert above is visual only.

## Earlier findings still open (first UX review)

- M7: no "Continue last ride?" after a reset mid-ride; only the "Ride recovered" banner.
- L1: the power-off popup says "Press A again" when it was opened from the menu with C, and C
  does not confirm it.
- L2: no automatic day / night theme. `power.py:212-220` already knows night for the backlight
  level; at dusk the rider needs about ten presses to reach Display > Theme. Worth doing with
  the same `is_night()`.
- M3 remainder: no quick touch-lock toggle (the Karoo has Rain Lock); the setting is four
  levels deep.
- L5: a failed pairing is silent (`ui/sensors_menu.py:169-175`); "Searching..." has no hint.
- M6 remainder: no DST toggle (moot once the app sets the zone), no weight row in setup (U8).
- L4 (visual page editor), M5 remainder (pan, larger arrow): unchanged.

## Good as is

- The stock key timings are handled where they matter: a 5 without a 4 is a click, a double
  click is two clicks, no action needs a double click, and popups ignore the repeats and the
  release of the hold that opened them (run: A hold, C hold).
- The paused reminder ("Ride paused", "Press C to resume") is persistent, closes on resume and
  on B, and stays quiet at walking pace. With U1 fixed it covers the manual-pause case fully.
- End ride: Resume preselected, D to Save, E to Discard, Discard asked again, 1 s arming.
- The passkey screen: six digits about 65 px tall in two groups, one instruction, a countdown,
  A cancels, the backlight does not dim and auto power-off waits while it is open
  (`power.py:260, 538`).
- Storage problems are loud and persistent; "Ride not saved" gives the reason.
- Day pages: black condensed digits on white, 18 px bold captions at about 9:1, one size per row.
  Colour-vision palettes apply at once and never rely on colour alone.
- Menus: 56 px rows, at most four levels, wrap on clicks and no wrap on holds.

## Questions for the owner

1. U1: should C during an auto-pause make it a manual pause (my recommendation), or do
   nothing?
2. U2: is an automatic Resume after 10 s of riding with End ride open acceptable, or should it
   only warn?
3. U7: D / E hold for map zoom, as on the climb page?
4. Where are B and C on the case, and can one hand press both by accident (U5)?
