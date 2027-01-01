# A group line around the page's own items in Menu

- Status: accepted
- Decided by: agent (integration session, owner's request)
- Date: 2027-01-01

## Context

Menu (B on a ride page) lists Sounds, then the current page's own items (Edit this page, the
map's zoom and orientation, the music commands, GNSS settings, the bars switch), then the
general items (Pages, Routes, ... Power off). Every row had the same 1 px inset divider, so
nothing showed where the page's items end. The owner asked for a small separator there.

## Decision

- `menu.Item` takes `sep=True`: the list menu draws a 3 px line in the theme's muted colour
  across the whole row at its bottom, also under a selected row (where the usual divider is left
  out). It is drawn by `ListMenu._row_to` after the row, so every list menu and its subclasses
  can use it.
- Menu marks Sounds and the last of the page's items, so the page's items sit between two
  lines. A page with no items of its own gets no line.
- Rows keep their 56 px height: no separator row, so scrolling, the row ring, taps and key
  movement are unchanged.
- Menu > GNSS uses the same line under its new Satellites row
  ([270101-105700-202](270101-105700-202-satellites-from-the-gnss-menu.md)).

## Why

A line inside the row costs no height and no change to the list's scrolling and selection code;
a separate separator row would have taken 56 px of a 392 px list and needed to be skipped by the
keys and taps. Two lines rather than one because Sounds sits above the page's items (the quick
switch, decision 261229-084205-54), so a single line under them would leave Sounds looking like
one of them.

## Consequences

Golden `tests/golden/ui/menu_main.png` updated; tests in `tests/test_menu_groups.py`.
