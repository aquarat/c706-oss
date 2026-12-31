# Remote buttons act through the key input path; default mapping pages

- Status: accepted (menu part superseded by 261228-110638-26-riding-safety-touch-lock-and-presses.md)
- Decided by: agent (SRAM AXS / Quarq implementation session)
- Date: 2026-12-28

## Context

Remote buttons (AXS function sets now; other remotes later) must trigger app actions, and the
owner's current use is changing pages.

## Decision

- Producers queue `(EV_REMOTE, button id, press)` in the app's input queue; the UI task maps it
  through `<root>/c706/config/controls.json` to an action (c706.controls).
- Actions that have a key equivalent are fed back as that key event (next page = D click,
  previous page = E click, lap / back = A click, start-pause / select = C click, page menu = B
  click), so a remote button does exactly what the key does on the current screen, including
  menus, popups and map zoom mode. Other actions (page N, zoom, backlight, music, dismiss)
  call the app directly.
- Defaults: Function 1 single = previous page, Function 2 single = next page, double press of
  either = page 1; any other button: single = next page, double = previous page; long presses
  do nothing until assigned.
- A "learn" screen receives events instead of the actions, to identify buttons and assign them.

## Consequences

- A remote "next page" pressed inside a menu moves the selection, like key D. Users who want a
  page change from anywhere can map "Page N".
- Unassigned buttons still page forward, so the first ride works before any setup.
