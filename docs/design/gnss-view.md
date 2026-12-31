# GNSS diagnostic view

A data field that shows what the receiver sees: a sky plot of the satellites, their
signal strength (C/N0) per band, and the fix quality. It is one field source (`gnss_sky`)
that adapts to the size of its cell, so it is most useful on pages with few fields.
Decision record: [261228-101705-21](../decisions/261228-101705-21-gnss-sky-table-and-diagnostic-field.md).

Code: `src/c706/devices/gnss.py` (sky table, quality values), `src/c706/ui/gnss_view.py`
(the field), `sim/gnss_emu.py` (emulated sky). Tests: `tests/test_gnss_*.py`. Goldens:
`tests/golden/gnss/` (cropped to the cell).

| | | | |
|---|---|---|---|
| ![](../../tests/golden/gnss/full_good_day.png) | ![](../../tests/golden/gnss/full_poor_night.png) | ![](../../tests/golden/gnss/full_nofix_day.png) | ![](../../tests/golden/gnss/full_good_day_heading_imperial.png) |
| full cell, open sky, L1 + L5 | urban canyon, single band, night | warm start, searching | heading up, imperial |
| ![](../../tests/golden/gnss/half_good_day.png) | ![](../../tests/golden/gnss/half_nofix_night.png) | ![](../../tests/golden/gnss/bars_poor_day.png) | ![](../../tests/golden/gnss/text_good_day.png) |
| half cell | half, searching, night | bars cell, urban | text cell |

## What the receiver reports (and what is assumed)

The C706 has an Airoha AG3352Q (docs/hardware/c706.md). Its family (AG3335 in Quectel's
LC29H) is sold as dual-band L1 + L5: GPS L1 C/A + L5, Galileo E1 + E5a, BeiDou B1 + B2a,
QZSS L1 + L5, GLONASS G1 only. The parser follows NMEA 4.11 and assumes what follows; the
first census of our unit is under "Seen on the C706" below.

- Talkers GP, GL, GA, GB (or BD), GQ (or QZ), GI and GN; GSA with the system id field
  (NMEA 4.10+), one per system, more than one when more than 12 are used.
- GSV per talker and signal, signal id as the last field (hex digit). Band columns: L1-class
  (GPS 1-3, GLONASS 1-2, Galileo 6-7, BeiDou 1-4, QZSS 1-4, NavIC 5, SBAS, and id 0 or none)
  and L5-class (GPS 7-8, Galileo 1, BeiDou 5, QZSS 7-8, NavIC 1 and 3). L2, E5b, B2I, B3 and
  E6 are not kept.
- Satellite numbers in NMEA 4.11 style (per system) and in the older extended ranges (SBAS
  33-64 or 120-158, GLONASS 65-96, QZSS 193-202, BeiDou 201-263 / 401-463, Galileo
  301-336), both normalised.
- GST may be off by default. `Gnss.set_nmea_rate(G.NMEA_GST, 1)` sends `$PAIR062,8,1`; the
  number 8 for GST is assumed from the Airoha PAIR numbering and is untested. Nothing sends
  it by default.

**Seen on the C706** (verified on hardware 2026-12-30, gnss-stall session: 10 s of raw UART
at 115200 from the REPL, on a desk by a window with a 3D fix, after the app had set GSV every 5
fixes): per second `GNRMC`, `GNGGA`, `GNGLL`, `GNVTG`, `GNZDA`, four `GNGSA` (one per system)
and two `GARLM`; GSV groups from GP (signal ids 1 and 8: L1 C/A and L5), GL (1), GA (7 and 1:
E1 and E5a) and GB (1 and 4), 17 sentences per GSV epoch. No GST (so `gnss_acc` uses HDOP x
UERE). With every GSV at 1 Hz the app read 1.6 KB/s and 28 sentences/s; with GSV every 5 fixes
0.8 KB/s and 14 sentences/s.

## GSV rate (decision 261230-110)

GSV is about 64 % of the receiver's bytes (1.6 against 0.8 KB/s at rates 1 and 5, measured)
and most of the parser's work, but only the sky view uses its satellites. `Gnss.run()` sends `$PAIR062,3,5` (GSV every 5 fixes) after the baud
lock, and `$PAIR062,3,1` while a sky view is on screen: `GnssView.poll()` calls
`Gnss.want_sky(now)`, and the rate goes back to 5 once no view has polled for `SKY_HOLD_MS`
(3 s). The receiver acknowledged both (`$PAIR001,062,0`) and switched within a second
(verified on hardware 2026-12-30). Three sends without an ack, or a refusal, and it stops until
the wanted rate changes; `wake()` and `hard_reset()` send it again. `gsv_slow = 0` leaves the
receiver alone; the self-test rig sets 1 (every fix), so captures see the full output after an
app session.

With `sky_on_demand` (set by `c706.main`), GSV fills the sky table only while a view wants it:
otherwise only the in-view count is read (`sats_view` stays current), and the table keeps what
GSA lists as used. When a view appears the next GSV epoch fills it (43 satellites, 24 tracked
within a second on the C706).

## Sky table (`c706.devices.gnss.Sky`, `gnss.sky`)

64 slots in preallocated arrays; nothing is allocated per sentence apart from the numbers the
driver already parsed. Per slot `i` (in use when `sys[i] != 0`):

| array | meaning |
|---|---|
| `sys[i]` | system: `SYS_GPS` 1, `SYS_GLONASS` 2, `SYS_GALILEO` 3, `SYS_BEIDOU` 4, `SYS_QZSS` 5, `SYS_NAVIC` 6, `SYS_SBAS` 7 |
| `prn[i]` | number within the system (SBAS: its PRN 120-158) |
| `el[i]`, `az[i]` | degrees; `NO_EL` (255) / `NO_AZ` (0xFFFF) when unknown (cold start) |
| `snr[2i]`, `snr[2i+1]` | C/N0 in dB-Hz on L1 / L5, 0 = not tracked |
| `bands[i]` | bit b: listed on band b in the current cycle |
| `used[i]` | 1 when the last GSA lists it |
| `seen[i]` | GSV cycle (mod 256) when last listed |

Counters: `n`, `cycle`, `version` (changes whenever the table does; a view redraws when it
differs), `multiband` (an L5-class signal was seen), `overflow`, `bad`. Helpers:
`find(sys, prn)`, `best_snr(i)`, `count_used()`, `count_tracked()`, `snapshot()` (a sorted
list of dicts; allocates, for tests, logs and the simulator).

Ageing: an RMC or GGA with a new time starts an epoch. The table starts a new cycle at the
first epoch after any GSV (so GSV at a lower rate than the fix does not empty it), when a GSV
group's message 1 repeats within a cycle and no RMC / GGA time was ever seen (GSV-only
output; with times a repeat is a duplicated sentence and is ignored), or every epoch after 10
epochs without GSV. At a new cycle a satellite not listed during the previous one is removed, and a
band not listed loses its C/N0. A satellite listed only by GSA (used) stays as long as GSA
lists it. Used flags are cleared per system at that system's first GSA of the epoch; a GSA
with fix type 1 clears all. The fix type follows the GGA quality only while a GGA is recent
(2.5 s): after a void RMC with no GGA since, it is "No fix" and the accuracy estimate is
cleared (external review 261230 finding 22b).

## Quality values (`gnss.*`, telemetry channels)

| attribute | channel | meaning |
|---|---|---|
| `fix_type` | `fix_type` | `FIX_NONE` 0, `FIX_2D` 2, `FIX_3D` 3, `FIX_DGPS` 4 (GGA quality 2 with 3D), `FIX_RTK_FLOAT` 5, `FIX_RTK` 6, `FIX_DR` 7 (quality 6); `fix_label(code)` gives "No fix", "2D", "3D", "DGPS", "RTK float", "RTK", "DR" |
| `sats_used()` | `sats` (GGA) | GSA used flags, else GGA's count |
| `sats_view` | `sats_view` | per talker the largest GSV in-view count over its signals, summed (L1 and L5 lists are not added) |
| `hdop`, `pdop`, `vdop` | `hdop`, `pdop`, `vdop` | GGA HDOP, GSA PDOP / VDOP (`gsa_hdop` too) |
| `est_acc`, `acc_method` | `gnss_acc` (m) | `"GST"`: sqrt(lat_err^2 + lon_err^2), GST's 1-sigma horizontal error (about 63 % of fixes inside), used while a GST is under 3 s old; `"HDOP"`: HDOP x `UERE_M` (3.0 m, an assumed user range error); None without a fix |
| `ttff_s` | `ttff` (s) | from the first sentence after power-up, or `wake()` without a fix, `hard_reset()`, a PAIR004-007 restart, to the first fix; kept until the next restart |
| `acq_s()` | | seconds since the acquisition started (shown while searching) |
| `gst_lat`, `gst_lon`, `gst_alt` | | the last GST errors, m |
| `snapshot()` | | all of the above plus the table, as plain values (allocates) |

## The field (`c706.ui.gnss_view`)

`GnssView(app, fcfg, rect)` has the FieldCell interface (`setup()`, `invalidate()`,
`poll()`, `draw(surf)`, `x y w h dirty`). It reads `app.gnss` (None: "No GNSS"), `app.theme`,
`app.fonts`, `app.clock`, `app.tel` (heading) and `app.profile.units`.

| mode | min cell | contents | cells on the 320 x 448 content area |
|---|---|---|---|
| full | 280 x 340 | header (fix type, used / in view, accuracy; HDOP, PDOP, TTFF), sky plot with satellite numbers, legend, bars with L1 / L5 side by side | layout 1 |
| half | 280 x 180 | header line, small sky plot, PDOP, VDOP, TTFF, accuracy method, legend, bars | layout 2, the wide cell of 3t |
| bars | 150 x 100 | header line, bars (one per satellite, the stronger band) | layouts 3 to 8, the narrow cells of 3t |
| text | 90 x 40 | "3D 34/37", "±1.1 m HDOP 0.5", "TTFF 23 s" (lines as height allows) | layout 10, map strips |

`mode_for(w, h)` returns the mode or None (`fits(w, h)`), for the page editor.

- Sky plot: horizon ring and rings at 30 and 60 degrees, N / E / S / W on the horizon,
  north up or heading up (field option `"orient": "heading"`; north up while `heading` has no
  value; redraw every 5 degrees of turn). Marks: GPS circle, GLONASS square, Galileo diamond,
  BeiDou triangle, QZSS inverted triangle, NavIC hexagon, SBAS small square; filled = used in
  the fix, outline = not used; colour by the best C/N0. Satellites without a known position
  are left out of the plot (they still have bars).
- Bars: grouped GPS, Galileo, BeiDou, GLONASS, QZSS, NavIC, SBAS with the letter under each
  group (G E C R J I S); 0..55 dB-Hz with grid lines at 20, 30, 40; a 2 px stub for a listed
  satellite without signal; used = full colour, not used = pale.
- C/N0 colours: below 20 theme `bad`, 20-29 `warn`, 30-39 a yellow-green, 40 and above
  `ok`; day and night versions from the theme.
- Fix colour: no fix red, 2D / DR amber, 3D and better green. Accuracy in m, or ft for
  imperial profiles.
- Stale: no sentence for 5 s shows "No data" with the last table in grey.
- Text: the header, stats and text-mode strings go through `app.fonts.fit` (ui.md "Text that
  fits"): they keep the sizes above while they fit; a longer label ("RTK float", "±404 ft")
  steps the line down its role's ladder (body_bold, cap, small, or the text mode's font),
  then HDOP (half) or the accuracy (bars) or the satellite count (text) is left out. The text
  mode's second and third lines are ui14 in today's text cells (its own font choice, below
  the 16 px floor of ui.md); they stay ui14 and shorten with an ellipsis. Small graphic
  labels (satellite numbers, legend, axis, constellation letters) stay ui14 and are not
  fitted. Decision 261228-103440-25.
- Redraw: `poll()` compares ints only (table version, fix type, heading step, searching
  second, stale flag): 0 bytes of MicroPython heap over 50 unchanged polls. A table change
  redraws at most every 900 ms. A redraw builds the header strings (about 0.7-0.8 KB of heap
  per draw on MicroPython); the satellite number labels are built once.

## Wiring

- Field sources (`telemetry/sources.py`, Sensors category, after `sats`):

  | id | label | short | quantity | reads |
  |---|---|---|---|---|
  | `gnss_sky` | GNSS sky view | GNSS | text | the fix label (the page draws `GnssView` instead) |
  | `sats_view` | Satellites in view | IN VIEW | count | `sats_view` |
  | `fix_type` | GNSS fix | FIX | text | `fix_type` as "No fix", "2D", "3D", "DGPS", "RTK float", "RTK", "DR" |
  | `hdop` | HDOP | HDOP | ratio | `hdop` |
  | `pdop` | PDOP | PDOP | ratio | `pdop` |
  | `gnss_acc` | GNSS accuracy | GPS ACC | distance, m only | `gnss_acc` (whole metres in a field) |
  | `ttff` | Time to first fix | TTFF | duration | `ttff` |

- Pages: `ui/pages/data.py` `make_cell(app, f, rect)` returns a `GnssView` for `gnss_sky`
  (imported on first use) and a `FieldCell` otherwise; data pages and the map page's strip
  use it.
- `config.validate_field` keeps `"orient": "north" | "heading"` on `gnss_sky` fields and drops
  it elsewhere (architecture.md, page configuration).
- Page editor (`ui/pageedit.py`): `sources_menu` leaves `gnss_sky` out where
  `gnss_view.fits(w, h)` is false for that cell (`_cell_size`, with the page's content
  rectangle, so the HR / power bars count); today every layout cell and map strip cell fits
  the text mode, so it is always offered. The field menu of a `gnss_sky` field has "Sky plot":
  North up / Heading up (North up removes the key).
- The store's `CHANNELS` table is unchanged: the new channels get its 5 s default timeout,
  which suits them (they are put every epoch).

Goldens of the field on app pages: `tests/golden/ui/gnss_one_field.png` (layout 1, full
view), `gnss_two_fields.png` and `gnss_two_fields_night.png` (layout 2: half view heading up,
speed below). The simulator's default pages are unchanged (an extra default page would change
the page list goldens and the five-page default); add the field from the page editor.

| | | |
|---|---|---|
| ![](../../tests/golden/ui/gnss_one_field.png) | ![](../../tests/golden/ui/gnss_two_fields.png) | ![](../../tests/golden/ui/gnss_two_fields_night.png) |
| one field | two fields, heading up | night |

## Simulator

`sim/gnss_emu.py` computes the sky each epoch from circular orbits: GPS 32 satellites in 6
planes (55 deg, 26 560 km), GLONASS 24 in 3 planes (64.8 deg), Galileo 24 in 3 planes (56
deg), BeiDou 24 MEO + 3 IGSO + 4 GEO, QZSS 3 inclined geosynchronous + 1 GEO. Phases are
fixed at 2026-01-01, so pass times are not the real ones; counts, geometry and motion are.
Over Oakham it lists about 37 satellites above 5 deg (11 GPS, 9 GLONASS, 9 Galileo, 8
BeiDou), over Tokyo about 43 with QZSS. C/N0 = 27 + 21 sqrt(sin el) dB-Hz plus a
per-satellite bias of -2..+2 dB and AR(1) noise (sd 0.8 dB); L5 about 2 dB below L1, on GPS
IIF / III satellites, all Galileo, BeiDou-3 and QZSS. Used: elevation >= 10 deg and C/N0 >= 28.
PDOP / HDOP / VDOP from the used satellites (one clock); 3 used = 2D. Position noise
HDOP x 2.5 m (dual band; 4 m single band), GST from the same numbers.

Conditions, scripted by tape time (`conditions=[(start, duration, kind)]`) or live
(`set_condition`): `urban` (below 40 deg only satellites within 25 deg of the street axis =
the rider's heading are in line of sight; half of the others are not tracked, half come in
12 dB weaker by reflection and are not used; position noise x3), `tunnel` (no signal;
satellites listed without C/N0 for 10 s, then empty GSVs; hot start 1.5 s after), `cold` (a
cold start: almanac lost, so elevation and azimuth are empty until the fix after
`fix_delay_s`). Acquisition brings satellites in strongest first. Options `dual_band=True`,
`gst=True`; `$PAIR062,8,n` and `$PAIR066` (five systems) are honoured. `status()` has
`condition` and `sky` (fix, used, in view, DOPs).

In the simulator (`sim/run.py`, `sim/world.py`, `sim/server.py`, docs/design/sim.md):
`--gnss-condition START:DUR:urban|tunnel|cold` (repeatable) scripts conditions by tape time
(`Simulator(gnss_conditions=...)`); the browser page's "GNSS sky" choice (Clear sky, Urban
canyon, Tunnel) and "Cold start" button, the WebSocket message
`{"t":"gnss_condition","kind":"clear|urban|tunnel|cold"}` and the script action
`gnss:<kind>` call `Simulator.gnss_condition(kind)` -> `GnssEmu.set_condition` ("clear" =
`open`).

## Testing

`.venv/bin/python -m pytest tests/test_gnss_*.py -q` (48 tests, about 2.6 s):

- `test_gnss_parse.py`: multi-message GSV groups with L1 and L5, every talker and the legacy
  PRN ranges, malformed / truncated / padded / bad-checksum / split sentences, ageing per
  cycle and per band, lower GSV rates, GSV-only output, every sentence duplicated (the replay
  fault `nmeadup`), GSA used flags per system with
  continuation and legacy GN, GST then HDOP accuracy, fix types, TTFF and restarts, a full
  table, allocation, the snapshot.
- `test_gnss_sim.py`: emulator sentences and signal ids, slow motion (< 2 deg per minute),
  C/N0 against elevation, DOPs, urban canyon (fewer used, worse accuracy, used satellites low
  in the sky lie along the street), tunnel and hot start, scripted cold start (TTFF, unknown
  positions), acquisition order, live conditions and PAIR controls, wake to fix on virtual time.
- `test_gnss_view.py`: mode thresholds on every layout, 24 goldens (full / half / bars / text
  x good / poor / no fix x day / night) plus heading-up imperial and stale, header texts,
  redraw rules and no allocation between changes, heading-up redraw, the field as a cell of
  the app's DataPage, nothing drawn outside the cell, long header texts ("RTK float",
  "±404 ft") stepping down without overlapping in every mode.
- `test_gnss_wiring.py`: the seven sources and their values, `orient` validation, data and
  map pages building `GnssView` cells, the page editor's "Sky plot" choice and hiding
  `gnss_sky` where it does not fit, `--gnss-condition` parsing and the `gnss:` script item,
  the simulator's scripted and live conditions through the server message.
- `test_ui_gnss.py`: goldens of the field on app pages (above).
- `test_gnss_mpy.py`: the same NMEA under the MicroPython unix port and CPython gives the same
  table, header texts and pixels (8 renders); heap use measured.

Goldens are written when missing; `C706_UPDATE_GOLDEN=1` rewrites them; a mismatch writes
`build/gnss-actual/<name>.actual.png`.

## Measured (MicroPython unix port on the arm64 host; the ESP32-S3 is about 85x slower)

On the C706 (2026-12-30, REPL, 240 MHz, synthetic NMEA): 36-38 us per byte, 9-10 ms per
256-byte read, the same for a fix and for a no-fix GSV flood. In the running app (`C706:PERF`,
normal boot): 6.2 % of a core with every GSV, 2.5 % with GSV every 5 fixes.


- Parsing one epoch of 27 sentences (37 satellites, L1 + L5): 0.65 ms, 3.2 KB of heap (the
  floats of RMC / GGA / GSA / GST and one memoryview per `feed()` call; GSV adds nothing
  beyond that). Before this work the per-sentence slice copy alone was about 2 KB per epoch.
- Drawing: full 0.43 ms, half 0.27 ms, bars 0.08 ms, text 0.02 ms; 0.7-0.8 KB of heap per draw.
  Unchanged polls: 0 bytes.

## Not done

- Only a first census of the real AG3352Q exists (above, with a fix): what it prints with
  nothing in view, whether `$PAIR062,8,1` turns GST on and the number of satellites it lists
  without a fix are still assumptions.
- The UERE of 3 m for HDOP-based accuracy is not calibrated.
- `gnss_acc` as a plain field shows whole metres (the distance quantity's `m` format).
- L2 / E5b / B2I / B3 / E6 signals are dropped; SBAS / DGPS corrections are only shown as the
  fix type.
- No recording of the sky in FIT (a developer field would be possible).
