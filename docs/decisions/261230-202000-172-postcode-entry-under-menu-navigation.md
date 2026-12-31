# Postcode entry: Menu > Navigation > Postcode, the keyboard, three messages

- Status: accepted
- Decided by: agent (postcodes session)
- Date: 2026-12-30

## Context

The keyboard screen (decision 261230-132900-137) was built with a postcode in mind: an
upper-case page with the digit row, a validator, a hint line. Destinations asked for on the
device (recent, the map's long tap, back to start) open the route preview at once
(decision 261230-135500-131). Screens and texts: docs/design/postcodes.md.

## Decision

- **A row "Postcode" in Menu > Navigation, after Recent destinations, only while a readable
  postcode file is in `c706/maps`.** Without the United Kingdom maps the row would be a
  dead end for most riders of other countries; with them it appears after the install
  without a restart.
- **`PostcodeEntry`, a `TextEntry`**: the upper-case page first, the hint "For example SW1A
  1AA, or SW1A", at most 10 characters. The Done key lights when the text has the shape of
  a postcode, an outward code, or an outward code with a sector digit. **No file is read
  while typing** (the keyboard asks its validator every frame): the lookup runs at Done.
- **Case and spaces do not matter; one space says where the outward code ends.** Without
  it, "M11" is the district M11 when the file has one and otherwise sector 1 of M1.
- **A destination's name is the postcode in its standard form** ("SW1A 1AA"), or "SW1A
  area" / "SW1A 1 area" for a part, or "<postcode> area" for one the source places at its
  sector's mean. It goes through `nav_ui.goto`, the way of every destination on the device,
  with the source "postcode": the preview with Go / Cancel, the straight line where there
  is no route, the recent list, the kept destination (decision 261230-161200-156) all
  follow. The event log says "nav: destination set by a postcode" and not the postcode
  (decision 261230-182600-166). `nav.*` is unchanged.
- **Messages:**
  - "Not a postcode" and "No such postcode": in the keyboard's hint line; the keyboard
    stays and the text can be corrected.
  - "Northern Ireland postcodes are not included" (also Guernsey, Jersey, Isle of Man): a
    question over the keyboard titled with the postcode, A Cancel / C Change.
  - "Install the United Kingdom maps to use postcodes" (no file at Done): a question titled
    "No postcode data", A Cancel / C Maps, which opens Menu > Maps.
  The last two are 340 and 383 px wide in the smallest font and the hint line holds about
  280: they would be cut. Typing cannot mend them either, so a question that offers the way
  out fits them.
- **The notice**: Menu > About gets "Postcode data" (the file's three lines wrapped two to a
  row in the small font, "Licence OGL v3.0", the licence's address) when a file is
  installed; the web app's Device tab the same as `postcode_data`. Nothing is shown on the
  keyboard or the preview (as decision 261229-150617-64 for the map notice).
- **A destination asked for on the device raises no "Route ready" banner beside its
  preview.** `guide.goto()` announces a plan that is there at once (a straight line; in
  tests, an inline search) while the menu is still the top screen, so the listener showed
  the banner and `goto` then opened the preview under it. The banner stayed 20 s, over the
  preview and then over the bottom row of the next keyboard, and a tap on it opened a
  preview with nothing in it. `nav_ui.goto` now marks the request as the device's own, and
  Back to start goes through `goto` too. Recent destinations had the same fault with
  routing off.

## Why not

- Looking the text up at every key to light Done only for postcodes that exist: five reads
  per frame of the keyboard.
- A banner (`App.notify`) for the refusals: over a menu it sits at the bottom, on the
  keyboard's Done and space keys, and holds one line of text.
- The row shown always, with the "Install" message for riders without the file: a row that
  can only refuse.

## Consequences

- `InfoList` rows can be a long notice (`status.SMALL`): one or two lines in the small font.
- Untested on the C706: the screens on the panel and the time from Done to the preview
  (an estimate of 30 to 60 ms for the lookup is in the design document).
