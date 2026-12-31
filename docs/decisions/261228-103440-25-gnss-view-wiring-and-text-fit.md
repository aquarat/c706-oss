# GNSS diagnostic field: wiring, no default page, and how its text fits

- Status: accepted
- Decided by: agent (UI wiring session, coordinator brief)
- Date: 2026-12-28

## Context

The GNSS diagnostic field (`c706.ui.gnss_view`, decision 261228-101705-21) was finished but
not reachable: no field source, pages built only `FieldCell`s, the config dropped its
`orient` option and the page editor did not know it. Its header strings used fixed fonts,
while decision 261228-100825-20 asks every fixed-width string to go through
`app.fonts.fit`. The brief allowed a GNSS page in the default pages only if no existing
golden changed.

## Decision

- Seven sources in the Sensors category after `sats`: `gnss_sky`, `sats_view`, `fix_type`,
  `hdop`, `pdop`, `gnss_acc` (distance, m only), `ttff` (duration). `gnss_sky` reads as the
  fix label, so anything that formats it as a plain value still shows something sensible.
- `ui/pages/data.py` `make_cell()` picks `GnssView` for `gnss_sky`, importing the module on
  first use (no RAM cost for pages without it); the map strip uses the same function.
- `orient` is kept only on `gnss_sky` fields; North up is the default and removes the key.
- The page editor hides `gnss_sky` where `gnss_view.fits(w, h)` is false, measured with the
  page's real content rectangle (the HR / power bars shrink it).
- No default GNSS page: an extra default page changes the page-list golden and the five-page
  default that tests and the simulator rely on. Goldens of a 1-field and a 2-field page
  (`gnss_one_field`, `gnss_two_fields`, `gnss_two_fields_night`) show it instead.
- Text: header, stats and text-mode lines go through `app.fonts.fit` on the role of the font
  they already use, so every existing golden stays pixel-identical; only a longer label steps
  down. When even the floor is too wide the least important item is left out (HDOP in half
  cells, the accuracy in bars cells, the satellite count in text cells). Exceptions
  to decision 20, kept so the existing goldens do not change: the text mode's own font
  choice (decision 21) pairs ui24 with ui14 second and third lines in the 159-px cells of
  layout 10 and the map strip (ui14 for both in the 105-107 px cells of three-across
  layouts); those ui14 lines stay ui14 and shorten with an ellipsis instead of using the
  16 px floor. The sky plot's small graphic labels (satellite numbers, legend, axis,
  constellation letters) stay ui14 unfitted; they are labels on a chart, not text lines.
  Moving the text mode to the 16 px floor is open (it changes the `text_*` goldens and, in
  79 px map-strip cells, leaves room for one line instead of two).
- Simulator: "clear" is the user-facing name of `GnssEmu.set_condition("open")`.

## Consequences

- The store's `CHANNELS` table is unchanged; the new channels use its 5 s default timeout.
- A user has to add the field from the page editor; nothing on a fresh device shows it.
