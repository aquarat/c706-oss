# Key map and touch gestures

- Status: accepted
- Decided by: agent (UI/app build session)
- Date: 2026-12-27

## Context

The C706 has five keys (A..E) with vendor roles for A, C, D and E; key B is the
vendor's bell/intercom and free for us. The UI also needs a way into the menus,
map zoom, and a backlight control, and everything must work with gloves (keys)
and with touch.

## Decision

On ride pages: A click lap, A hold power-off popup (A again confirms, any other key
or 8 s cancels); B click opens the page menu (page-specific items first, then
settings), B hold switches the backlight off and on; C click start / pause /
resume, C hold end ride (Save / Discard / Resume); D next page, E previous page.

In menus: A back, B close all menus, C select, D next item, E previous item
(wrapping); holding D or E moves two items per repeat without wrapping. In the
number editor E increases and D decreases, hold for big steps. A hold opens the
power-off popup from anywhere.

Map zoom: + / - buttons on the map, or "Zoom mode" in the map's page menu, where
D zooms in and E out until A, B, C or 8 s without zooming.

Touch: swipe left / right = next / previous page, swipe down = page menu, long
press on a field = edit that field, tap on buttons and menu rows, swipe right or
the title-bar arrow = back in menus.

## Why

Keeps the vendor roles riders already know, gives B one discoverable meaning
(menu) and puts the rarely needed backlight toggle on its hold. Zoom on D / E in a
temporary mode avoids taking page keys away from the map page.

## Consequences

The full map is in docs/design/ui.md ("Key map"); c706.input documents the event
model. A key-only zoom needs two presses to enter (B, C).
