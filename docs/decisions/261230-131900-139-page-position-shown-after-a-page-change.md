# Page position: out of the status bar, shown for 2 s after a page change

- Status: accepted
- Decided by: owner (the request); agent (status-bar session) for the details
- Date: 2026-12-30

## Context

The status bar carried the clock, the ride state, the page dots, up to four sensor icons, a
padlock, the phone, the GNSS pin, the battery percentage and the battery icon. The owner found
it crowded and asked: "Let's remove the carousel page indicator and instead show it temporarily
on page change centered, below the status bar (in something like a small modal). So when the
user changes pages, it pops up to show the same indicator and then disappears after 2 seconds
if no other page changes are made."

## Decision

- **The dots leave the status bar.** The bar no longer knows the page.
- **Page hint** (`c706.ui.pagehint.PageHint`, `app.page_hint`): the same indicator (one dot per
  page 9 px apart, the current one r 4 in the bar's text colour, the others r 2 grey; "9/12"
  with more than seven pages) in a box 24 px high and 10 px wider than the dots on each side,
  in the status bar's colours, with a 1 px outline in the popups' edge colour (black by day,
  so invisible; light grey at night, where the box is nearly the page's black).
- **Where:** centred, 6 px below the top of the page's content rectangle
  (`App.content_rect`): under the status bar, or under the HR bar's strip when that is on. The
  6 px keep it clear of the 5 px pause frame; it never reaches the radar strip or the map's
  buttons.
- **When:** `App.set_page()` with a new index, so every page change shows it: keys, swipes,
  remote buttons, the climb page switching by itself. A further change shows the new position
  and starts the 2 s again. Not at start-up, not when pages are rebuilt, not with one page.
- **2 s, checked on poll frames:** it goes 2.0 to 2.25 s after the change. The cells under it
  are read on poll frames anyway, so frames between polls still allocate nothing.
- **No input:** it is not a screen; keys and touches go to the page.
- **Menus:** not over a menu or another full screen. Opening one ends it and it does not come
  back when the menu closes.
- **A banner or a popup over its place wins.** The box is not drawn while one lies over it,
  and shows for what is left of its 2 s if that one closes first. Banners go to the top of the
  page only on pages whose power and heart-rate fields are lower down (`App.banner_y`); a
  bottom banner does not affect the box.
- **Panning the map ends it** (any drag the page takes), so pan frames never draw it.
- **Corners cut in steps, no anti-aliasing** (`draw.cut_rect`). When the page draws under the
  box, the box is drawn again whole in that frame and adds no dirty rectangle. That is only
  right if drawing it twice changes nothing: an anti-aliased rim blended twice gets darker
  wherever a merged dirty rectangle covers pixels the page did not repaint.
- **Giving the pixels back:** `Page.uncover()`, as for the radar bar: the cells it touched, on
  a map page those and the map from the tile canvas. No full redraw.
- **Tests:** `test_ui_helpers.settle()` ends the hint before its frames, so goldens and redraw
  counts taken after a test's `set_page()` show the page at rest; `settle(app, hint=True)`
  keeps it.

## Why

- The owner's wording fixes the content (the same indicator), the place (centred, below the
  bar), the time (2 s) and the restart.
- Under the HR strip rather than over it: the bars keep their own redraw path and the strip
  stays readable.
- The banner wins because a banner says something happened (lap, alert, notification) and is
  larger; the page position is a courtesy. Moving the box under a top banner would put it over
  live fields.
- No save-under buffer for the pixels: the page under the box changes while it shows, and
  dirty rectangles are not exact enough to keep a copy right. `uncover` is the path the radar
  bar already proved on every page type.
- Ending it on a pan keeps drag frames exactly as they were (`tools/drag_bench.py`:
  `map_pan_after_change`).

## Consequences

- Cost on the MicroPython unix port (2026-12-30): a page change 270 us against 257 us, no
  extra flush; the frame the box goes on 126 us against 58 us for a plain poll frame and one
  flush of the top row (41 781 px against 341). Estimated under 1 ms and 2 to 4 ms plus a 4 ms
  flush on the S3; not measured on a C706.
- On a map page the box going costs one map draw from the tile canvas.
- For 2 s the box covers the middle of the top row's captions and units.
- An overlay added later at the top of the page that is not `app.banner` or `app.popup` must
  be added to `PageHint.blocked()`.
- 126 goldens changed in the status bar rows only (with decisions 261230-131900-140 and -141);
  new golden strip `page_hint.png`.
- Record 261228-011038-19 bounded the sensor icons by the page dots; they are now bounded by
  the ride state.
- Not seen on a C706: size and legibility of the dots at a glance are unverified.
