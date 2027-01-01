# The GNSS page's drawing from Menu > GNSS > Satellites

- Status: accepted
- Decided by: agent (integration session, owner's request)
- Date: 2027-01-01

## Context

The GNSS page (decision 261231-142900-195) is a page type the rider adds in Pages; it is not a
default page. The owner asked for it to be reachable from the GNSS menu as well, so the
satellites can be checked without adding a page.

## Decision

- Menu > GNSS has "Satellites" as its first row (with the group line under it, decision
  270101-105700-201). It opens `pages.gnss.SatellitesScreen`: the page's own drawing
  (`GnssPageView`) under a title bar "Satellites" with the back arrow, 320 x 398 px (the
  content area less the 50 px title), the same layout the page uses with the HR and power bars
  on.
- The sky plot's orientation is that of the first GNSS page in pages.json, north up without
  one. The screen has no settings of its own.
- A, swipe right or the back arrow return to the GNSS menu; B closes the menus; other keys and
  taps do nothing. During a ride the menu timeout closes it like any menu.
- While it shows, the receiver sends GSV every fix: the view's poll calls `want_sky` as on the
  page (decision 261231-155600-198).

## Why

A screen that reuses the page's view costs one small class and keeps one drawing to maintain;
the page's geometry already handles the shorter height. Keeping the menu timeout matches every
other screen reached from Menu; a rider who wants it on a ride adds the page.

## Consequences

Goldens `tests/golden/ui/gnss_satellites_day.png` and `gnss_satellites_night.png`; tests in
`tests/test_gnss_page.py`; the GNSS menu test counts the new row.
