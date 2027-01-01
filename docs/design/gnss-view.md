# GNSS diagnostic view

A data field that shows what the receiver sees: a sky plot of the satellites, their
signal strength (C/N0) per band, and the fix quality. It is one field source (`gnss_sky`)
that adapts to the size of its cell, so it is most useful on pages with few fields.
Decision record: [261228-101705-21](../decisions/261228-101705-21-gnss-sky-table-and-diagnostic-field.md).
The GNSS page (a whole page built on this view), GST and the constellation switches are in
[gnss-page.md](gnss-page.md).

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
- GST is off by default in the receiver. `$PAIR062,8,1` turns it on (verified on hardware
  2026-12-31); the app sends it after the baud lock (`Gnss.gst_on`, decision
  261231-142900-196, [gnss-page.md](gnss-page.md)).

**Seen on the C706** (verified on hardware 2026-12-30, gnss-stall session: 10 s of raw UART
at 115200 from the REPL, on a desk by a window with a 3D fix, after the app had set GSV every 5
fixes): per second `GNRMC`, `GNGGA`, `GNGLL`, `GNVTG`, `GNZDA`, four `GNGSA` (one per system)
and two `GARLM`; GSV groups from GP (signal ids 1 and 8: L1 C/A and L5), GL (1), GA (7 and 1:
E1 and E5a) and GB (1 and 4), 17 sentences per GSV epoch. No GST until it is asked for (now
done at boot, so `gnss_acc` is GST's; before, HDOP x UERE). The receiver's firmware reports
itself as `AG3335M_V3.1.3.AG3335_20241105` (`$PAIR021`, verified on hardware 2026-12-31).
With every GSV at 1 Hz the app read 1.6 KB/s and 28 sentences/s; with GSV every 5 fixes
0.8 KB/s and 14 sentences/s. Since the trim (decision 261231-155600-198): RMC, GGA, one GSA
per system searched, GST, and GSV only while something shows it: 0.37 KB/s and 6 sentences/s
with nothing on screen (below, "Seen on the C706 (trim and check)").

## GSV rate (decisions 261230-110 and 261231-198)

GSV is most of the receiver's bytes and of the parser's work, but only the sky views use its
satellites and only three things show the in-view count: the sky view (`gnss_sky` field), the
GNSS page and the "IN VIEW" field (`sats_view`). `Gnss.gsv_rate_wanted()`:

| on screen | rate | how the driver knows |
|---|---|---|
| a sky view (field or GNSS page) | every fix (`$PAIR062,3,1`) | `GnssView.poll()` calls `Gnss.want_sky(now)` |
| the IN VIEW field | every 5th fix (`$PAIR062,3,5`) | its source calls `Gnss.want_view()` (`sources.ON_READ["sats_view"]`, set by `c706.main`) |
| neither | off (`$PAIR062,3,0`, `gsv_idle = 0`) | no call for `SKY_HOLD_MS` (3 s) |

`gsv_idle = None` (the default outside the app) keeps the old rule: every 5th fix with no sky
view. When GSV goes off, `sats_view` is cleared (the channel empty, `sats_view = 0`): no count
rather than an old one; the IN VIEW field shows "--" until the next GSV. Three sends without
an ack, or a refusal, and it stops until the wanted rate changes; `wake()`, `hard_reset()` and
every output-check correction send it again. `gsv_slow = 0` leaves the receiver alone.

With `sky_on_demand` (set by `c706.main`), GSV fills the sky table only while a view wants it:
otherwise only the in-view count is read, and the table keeps what GSA lists as used. When a
view appears the next GSV epoch fills it (43 satellites, 24 tracked within a second on the C706,
all systems on).

## Output trim (decision 261231-198)

With `Gnss.trim` (set by `c706.main`) `run()` turns GLL, VTG and ZDA off (`$PAIR062,1,0`,
`5,0`, `6,0`; `trim_rates`, `trimmed()`): nothing reads GLL or ZDA, and VTG only stood in for
a missing RMC. GARLM (the Galileo SAR return link message, one a second) cannot be turned off:
the receiver answers `$PAIR063` for types 0-10 and none of them is RLM (11 and up: result 4).
What stays: RMC, GGA, four GSA, GST, GARLM, and GSV as above.

The self-test rig (`c706.diag.core`) sets `output_defaults`: `$PAIR062,-1,0` once, the
receiver's own defaults (GSV every fix, GLL, VTG, ZDA on, GST off), because the receiver keeps
the app's rates across an ESP reset and the self-test's census should see every sentence.

## Output check (decision 261231-199)

`Gnss.guard` (on) compares what arrives with what the receiver acknowledged, outside a 3 s
grace after any command:

| evidence | when |
|---|---|
| GLL, VTG or ZDA | while acknowledged off |
| GSV too often | any GSV at rate 0; gaps under `rate - 1` epochs at rate 5, twice in a row |
| GSV too rare | gaps over `2 x rate` at rate 1 or 2, twice in a row; none for `3 x rate + 2` epochs |
| GST missing | more than 5 epochs with a fix and no GST while acknowledged on |
| a constellation that is off | a GSV talker or a GSA PRN of a system not in the set read back "ok" |
| restart line | `$PAIR021` (the receiver prints it as it starts), not within 10 s of a restart we caused |

`guard_step()` (from `run()`, once a second) then forgets every rate and re-checks the set
(`$PAIR067`; `$PAIR066` only if it differs), so the trim, GSV and GST go out again; one event
log line per correction: `gnss: receiver output differs (restart banner, GLL, VTG, ZDA on):
configuration sent again (1 in the last hour)`. Between corrections it waits 0, 10, 30, 60,
120, 300 s (by how many there were in the last hour); after 6 in an hour it stops until an
hour after the first and logs that once. Evidence that arrives while it waits is kept.
`corrections`, `guard_capped` and `guard_last` count and say what it did.

### Seen on the C706 (trim and check)

Verified on hardware (2026-12-31), the owner's C706 on a desk by a window with a 3D fix,
firmware of commit febde2b, with `tools/gnss_trim_check.py` (the app started from a clean
REPL; `MODE = 'compare'` for the first table).

Raw UART in a clean REPL first: every `$PAIR062` above was acknowledged (`$PAIR001,062,0`),
read back by `$PAIR063`, and the sentence was gone within a second; `$PAIR062,-1,0` brought
back every default rate. `$PAIR063` answers types 0 to 10 (7, 9 and 10 off by default) and
refuses 11 and up (result 4). GARLM came once a second there
(`$GARLM,<beacon id>,<time>,F,<code>`) and in none of the app's censuses later that day; why it
comes and goes is not known.

What the app reads from the receiver, 10 s each (bytes and sentences per second, the
parser's share of a core from `Gnss.busy_us`):

| output | systems | bytes/s | sentences/s | parser |
|---|---|---|---|---|
| before this change: GLL, VTG, ZDA on, GSV every 5th, GST | all five | 704 | 12.7 | 3.1 % |
| trimmed, GSV off (nothing on screen) | all five | 414 | 7.0 | 2.5 % |
| trimmed, GSV off (nothing on screen) | GPS + Galileo + BeiDou (default) | 367-371 | 5.7-5.9 | 2.0-2.4 % |
| trimmed, IN VIEW field on screen (GSV every 5th) | default | 536 | 8.1 | 2.6 % |
| trimmed, sky view on screen (GSV every fix) | default | 1131-1180 | 18.1-18.8 | 6.1-6.4 % |
| trimmed, sky view on screen | all five | 1217 | 20.8 | 7.0 % |

The GSV rate followed the screen each time (0, 5, 1, 0 again). With the sky view: every
system 37 in view, 19 tracked, 16 used, HDOP 0.71, GST 12.9 m; GPS + Galileo + BeiDou 36 in
view, 18 tracked, 16 used, HDOP 0.72, 13.4 m (indoors, GLONASS added one satellite in view).

The output check, the receiver changed behind the driver's back (one correction each, one
log line each, the census afterwards the trimmed one again at 364-370 bytes/s):

| change | corrected after | reasons in the log line |
|---|---|---|
| `$PAIR062,1,1` (GLL on) | 1.4 s | GLL on |
| `$PAIR062,3,1` (GSV every fix) | 2.0 s (the second correction: 10 s wait already over) | GSV too often |
| the nRF hard reset (`E2 02 07 .. 02`) without telling the driver | 15.1 s (third in the hour: waited for 30 s after the second) | GLL, VTG, ZDA on, restart banner, GSV too often, a constellation that is off |
| `$PAIR066,1,1,1,1,1,0` (every system; the receiver restarts) | 40.3 s (fourth: waited for 60 s after the third) | restart banner |

After the hard reset and the `$PAIR066` the set was sent again and read back
(`gnss: systems GPS+Galileo+BeiDou: ok`) 4.7 s after the correction. The hard reset prints
`$PAIR021`. The cap (6 in an hour) was not reached on the unit; it is covered by
`tests/test_gnss_trim.py`.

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
`gst=True`; `$PAIR062,8,n`, `$PAIR063`, `$PAIR066` (the sets the C706's receiver accepts,
others refused with result 4) and `$PAIR067` are honoured ([gnss-page.md](gnss-page.md)). `status()` has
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

- Only a first census of the real receiver exists (above, with a fix; GST and the
  constellation sets in [gnss-page.md](gnss-page.md)): what it prints with nothing in view
  and the number of satellites it lists without a fix are still assumptions.
- The UERE of 3 m for HDOP-based accuracy is not calibrated.
- `gnss_acc` as a plain field shows whole metres (the distance quantity's `m` format).
- L2 / E5b / B2I / B3 / E6 signals are dropped; SBAS / DGPS corrections are only shown as the
  fix type.
- No recording of the sky in FIT (a developer field would be possible).
