# Riding safety: touch lock, armed popups, 2 s power-off hold, menu timeout, remote paging

- Status: accepted
- Decided by: agent (UX review fix session)
- Date: 2026-12-28
- Supersedes the menu part of 261228-003833-18 (a remote "next page" inside a menu moved the
  selection).

## Context

UX review H4, M3, M8 and owner questions 3 and 4 (not answered yet). With ~0.5 s holds two
quick presses ended the ride or powered off; touch stayed live in rain; menus never closed
and remote paging scrolled them.

## Decision

- Touch lock (setting `touch_ride`, Ride > Alerts and safety): `map` (default) ignores touch on
  ride pages and popups while the ride runs and speed > 3 km/h, except the map's zoom
  buttons; `off` locks those too; `on` never locks. Menus opened with a key keep touch. A
  padlock shows in the status bar while locked. Chosen over a long-press unlock because a
  water film is what produces long presses.
- During a ride a long press on a field opens "Edit this field?" (C) instead of the editor.
- While a ride is on, popups ignore confirming presses and taps for their first 1 s
  (`popups.ARM_MS`); End ride preselects Resume (Save is one D press away); power-off needs A
  held about 2 s (first hold event + 1.5 s). With no ride, behaviour is unchanged.
- Menus close after `menu_timeout_s` (default 30 s; 15 s, 1 min, never) without input while a
  ride is on.
- A remote's next / previous page (D / E click fed back by `c706.controls`) closes open menus
  and the map's zoom mode and changes the page. Physical keys keep their menu meaning.

## Why

Defaults keep the rider's data visible and safe without the owner's answer; each behaviour
has a setting.

## Consequences

Touch lock and the power hold are untested on hardware (touch filtering of the AXS15231 and
the nRF hold timing are unknown).
