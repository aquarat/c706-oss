# GNSS page and constellations

A page that shows the receiver's state at a glance, and the switches for the constellations it
searches. Decision records: [261231-142900-195](../decisions/261231-142900-195-a-gnss-page-type.md)
(the page), [261231-142900-196](../decisions/261231-142900-196-gst-every-fix.md) (GST),
[261231-142900-197](../decisions/261231-142900-197-constellations-from-the-settings.md)
(constellations), [261231-155600-200](../decisions/261231-155600-200-gps-galileo-beidou-by-default.md)
(the default set). It builds on the sky table, the quality values and the `gnss_sky` field of
[gnss-view.md](gnss-view.md); the output trim and the output check are there too.

Code: `src/c706/ui/pages/gnss.py` (the page), `src/c706/ui/gnss_menu.py` (Menu > GNSS),
`src/c706/devices/gnss.py` (GST, `$PAIR066` / `$PAIR067`, fix time), `src/c706/ui/palette.py`
(`SYSTEMS`), `sim/gnss_emu.py`. Tests: `tests/test_gnss_page.py`, `tests/test_gnss_systems.py`,
`tests/test_gnss_mpy.py`, `tests/test_ui_palette.py`. Goldens: `tests/golden/gnss/page_*.png`
(the content area) and `tests/golden/ui/gnss_page_*.png` (the whole screen on the app).

| | | | |
|---|---|---|---|
| ![](../../tests/golden/ui/gnss_page_day.png) | ![](../../tests/golden/ui/gnss_page_night.png) | ![](../../tests/golden/gnss/page_poor_day.png) | ![](../../tests/golden/gnss/page_nofix_night.png) |
| open sky, L1 + L5, GST ellipse | night | urban canyon, single band | searching, night |
| ![](../../tests/golden/gnss/page_hdop_heading_imperial_day.png) | ![](../../tests/golden/gnss/page_glonass_off_day.png) | ![](../../tests/golden/gnss/page_good_day_contrast.png) | ![](../../tests/golden/gnss/page_good_night_redgreen.png) |
| no GST: HDOP estimate, heading up, feet | GLONASS switched off | high contrast | red-green palette, night |

## The page (`{"type": "gnss"}`)

Added in Pages > Add page > "GNSS page"; not among the default pages. The same drawing is
also in Menu > GNSS > Satellites, under a title bar, for riders without the page
([270101-105700-202](../decisions/270101-105700-202-satellites-from-the-gnss-menu.md)). pages.json keeps
`"orient": "heading"` (absent: north up) and `"bars": false`; the page menu has "GNSS
settings" (Menu > GNSS), "Edit this page" (with "Sky plot" North up / Heading up) and the
bars item. Keys and swipes as on every page; taps do nothing.

From the top of the content area (320 x 448, less with the HR / power bars):

- **Header** (54 px), four columns, caption over value (`cap` over `body_bold`, both fitted):
  FIX (No fix, 2D, 3D, DGPS, RTK float, RTK, DR, "No data" after 5 s without a sentence;
  red, amber, green as the field), USED/VIEW (used in the fix / in view), FIX FOR m:ss (the
  current fix), FIX LOST m:ss (since the last fix) or SEARCH m:ss (no fix since the
  acquisition started), TTFF ("23 s", "--" before the first fix).
- **Sky plot** (left, about 200 px across): horizon ring, rings at 30 and 60 degrees, N E S W
  on the horizon, north up or heading up (5-degree steps, as the field). One mark per
  satellite with a known position, shape and colour by constellation (GPS circle, GLONASS
  square, Galileo diamond, BeiDou triangle, QZSS inverted triangle, NavIC hexagon, SBAS small
  square), filled when used in the fix, outlined when not, dimmed when listed without a
  signal; its number beside it. A key ("used", "not used") in the lower left corner.
- **Accuracy** (right column): a north-up box with the horizontal error drawn to scale around
  the centre dot: the GST error ellipse (semi-major and semi-minor axes, orientation; 1 sigma)
  while the receiver sends GST, else a circle of HDOP x 3 m. The scale ring's radius is the
  smallest of 1, 2, 5, 10 ... 5000 m (5 ... 20000 ft) that holds the error with a tenth to
  spare, labelled in the corner. Under it the radius ("±1.1 m", ft for imperial profiles),
  its source in two small lines ("receiver (GST)" / "1 sigma", or "estimate" / "HDOP x 3 m"),
  then HDOP, PDOP and VDOP ("--" without a fix). On shorter pages (the HR and power bars
  on) the C/N0 charts give way first (down to 70 px), then the box (94 to 64 px), so the
  three DOP lines stay.
- **Constellations** row: per system the receiver searches or lists (GPS, Galileo, BeiDou,
  GLONASS, QZSS, NavIC; at least the first four): its mark, its name (GLO, GAL, BDS, QZS when
  the full names do not fit) and used / in view, or "off" in grey for one switched off.
- **C/N0**: one column per satellite in chart order (GPS, Galileo, BeiDou, GLONASS, QZSS,
  NavIC, SBAS, by number), grouped with the letter under each group (G E C R J I S); L1 in
  the upper chart and L5 in the lower one once the receiver has reported an L5 signal (one
  chart labelled dB-Hz otherwise); 0-55 dB-Hz with grid lines at 20, 30, 40 (20 and 40
  labelled); constellation colour, pale when not used; a 2 px stub for no signal on that band.

Colours: `palette.SYSTEMS[palette][theme]`, index SYS_* (`Theme.system_colours()`): GPS blue,
GLONASS orange, Galileo teal, BeiDou black by day and white at night, QZSS magenta / pink,
NavIC brown / lavender, SBAS grey; a high-contrast set; the colour-vision palettes use the
standard set. GPS, GLONASS, Galileo and BeiDou are at least 15 dE00 apart under normal, protan,
deutan and tritan simulation and every colour is at least 3:1 on the background
(`tests/test_ui_palette.py`). The shapes and letters carry the system too.

Redraw (`GnssPageView`, a `GnssView` with its own `setup()` and `draw()`): `poll()` compares
the field's ints plus the whole second of the fix time; a new second redraws only the header
(`head_only`), a table change the page at most every 900 ms; unchanged polls allocate nothing.
Measured on the MicroPython unix port (`tests/test_gnss_mpy.py`): 0 B over 50 unchanged
polls, 3.3 KB per full draw, 0.7 KB per header draw (the field: 0.8 KB). The pale and dim
colours are made once per theme; the ellipse is 24 points in a preallocated array, computed
in integers. The page keeps GSV at every fix while it shows (`want_sky()`, decision
261230-034619-110). The radar strip or a banner going away redraws the page.

## GST (decision 261231-196)

`Gnss.gst_on` (set by `c706.main`): `run()` sends `$PAIR062,8,1` after the baud lock, again
after `wake()` and `hard_reset()`; three sends without an ack, or a refusal, and it stops
(`gst_rate`, `gst_result`). The driver keeps `gst_lat`, `gst_lon`, `gst_alt`, `gst_smaj`,
`gst_smin`, `gst_orient`; `est_acc` is sqrt(lat_err^2 + lon_err^2) while a GST is under 3 s
old ("GST"), else HDOP x 3 m ("HDOP").

Verified on hardware (2026-12-31): acknowledged, `$PAIR063,8` read 0 before and 1 after, and
`$GNGST` came every second, e.g. `$GNGST,140711.000,5.5,17.0,12.5,161.9,16.6,13.0,23.4` on a
desk by a window (17 m by 12.5 m, 1 sigma, against HDOP 1.0 x 3 m = 3 m). After a receiver
restart (`$PAIR066`) it reported 1001 m for a second, then shrank as the fix came back. The
nRF hard reset turns it off again.

## Constellations (decision 261231-197)

### What the receiver takes

The Airoha `$PAIR` set (Quectel LC29H Series GNSS Protocol Specification V1.3, 2.4.13-2.4.16,
2.4.44; LC26G & LC76G & LC86G GNSS Protocol Specification V1.4, 2.4.14-2.4.17, 2.4.49):

| command | meaning |
|---|---|
| `$PAIR066,<GPS>,<GLONASS>,<Galileo>,<BeiDou>,<QZSS>,<reserved 0>` | search these systems (0 / 1 each); `$PAIR001,066,<r>` |
| `$PAIR067` | query: `$PAIR001,067,0`, then `$PAIR067,<GPS>,<GLONASS>,<Galileo>,<BeiDou>,<QZSS>,0` (QZSS may be any non-zero value when on) |
| `$PAIR062,<type>,<n>` / `$PAIR063,<type>` | sentence `type` every `n` fixes (0 GGA, 1 GLL, 2 GSA, 3 GSV, 4 RMC, 5 VTG, 6 ZDA, 7 GRS, 8 GST) / its query |
| `$PAIR513` | save the settings from the backup RAM to flash (not used) |
| `$PAIR001,<cmd>,<r>` | 0 accepted, 1 working on it, 2 failed, 3 not supported, 4 parameter error, 5 busy |

The documents differ by module: the LC76G list has single-band sets such as GPS alone and GPS
+ GLONASS, the LC29H list in dual-band mode has BeiDou alone, GPS + Galileo + BeiDou and the
four-system sets (with QZSS or not); both say the setting holds while the backup RAM does.
What the C706's receiver did (verified on hardware 2026-12-31, clean REPL, `$PAIR021`
`AG3335M_V3.1.3.AG3335_20241105`, `$PAIR105` dual band 1, `$PAIR081` mode 0, `$PAIR411` SBAS 1):

| set (GPS, GLONASS, Galileo, BeiDou, QZSS) | result |
|---|---|
| 1,1,1,1,1 (the default) and 1,1,1,1,0 | accepted |
| 1,0,1,1,x · 1,0,1,0,x · 1,0,0,1,x (x = 0 or 1) | accepted; GSV then lists only those systems (e.g. GP and GB groups for GPS + BeiDou) |
| 0,0,0,1,0 and 0,0,0,1,1 | accepted (BeiDou only: `$GBGGA`, `$GBRMC` talkers) |
| 1,0,0,0,x · 1,1,0,0,x · 1,1,0,1,x · 1,1,1,0,x | refused, result 4 |
| 0,0,1,1,0 · 0,1,1,1,1 · a reserved field of 1 | refused, result 4 |

An accepted set is acked `$PAIR001,066,1` then `,0` (0.4 s later); the receiver restarts
(`$PAIR011`, `$PAIR010` and `$PAIR021` lines), keeps its output rates (GSV, GST), and its fix
is back within 7 to 8 s. The set survived `$PAIR650` parking and the nRF wake; after the nRF
hard reset (`E2 02 07 .. 02`) `$PAIR067` read the default again and GST was off. NavIC has no
field; L1 / L5 is `$PAIR104` (not used). `gnss.SEARCH_SETS` lists the accepted sets.

Not measurable on the C706: the receiver's current per set (no current sensing; Quectel's
figures under "Which systems"). Untested: time to first fix per set.

### Driver (`Gnss`)

- `request_systems(mask)` (bits `1 << SYS_*`, GPS always added) sets `systems_want` and
  `systems_state = "pending"`. `run()` calls `apply_systems()` about once a second after the
  baud lock: `$PAIR067` (`query_systems()`, the reply parsed into `systems`); equal to the
  wish: "ok", nothing sent; else `$PAIR066`: a refusal is "refused" (`systems_result` holds
  the code, not sent again until the wish changes); accepted: `restart_ttff()`, wait
  `sys_settle_ms` (4 s) and query again: "ok", "mismatch" or "unchecked" (no reply). Three
  rounds without an answer: "no answer". `wake()` queries again, `hard_reset()` sets again.
  Nothing is saved with `$PAIR513`: the app sets it at every boot.
- `search_body(mask)`, `systems_text(mask)`, `SEARCH_ORDER`, `SEARCH_ALL`, `SEARCH_SETS`.
- `fix_start_ms`, `fix_last_ms`, `fix_age_s()` (held, seconds) for the page's header.

### Settings and Menu > GNSS

Settings `gnss_glonass` (`false`), `gnss_galileo` (`true`), `gnss_beidou` (`true`),
`gnss_qzss` (`false`): GPS + Galileo + BeiDou by default (decision 261231-155600-200, "Which
systems" below; until then every system, the receiver's own default). `config.GNSS_SYS_KEYS`,
`config.gnss_mask(get)`. `c706.main` asks for them when it makes the driver;
`App.set_setting` (any of the four) and `App.set_gnss_systems` (all four, from the menu) call
`App.apply_gnss_systems()`.

Migration (`config._migrate_gnss`): settings.json keeps only values that differ from the
defaults. A file with none of the four switches had the old default and gets the new one. A
file that has some of them and no `gnss_chosen` was written before the change by a rider who
set a switch: the ones it leaves out keep the old default (on), `gnss_chosen` is set
(`Settings.migrated`) and `App` writes the file at once. `Settings.set()` of a switch sets
`gnss_chosen`, so a later choice is never migrated again.

Menu > GNSS (after Sensors; also "GNSS settings" in the GNSS page's menu), refreshed once a
second while the state changes:

- "Satellites" (with the group line under it): the page's drawing as a screen, 320 x 398 px
  under a title bar with the back arrow; the first GNSS page's sky orientation, north up
  without one; A, swipe right or the arrow go back; GSV every fix while it shows; the menu
  timeout closes it during a ride (decision 270101-105700-202).
- GPS "Always on"; switches GLONASS, Galileo, BeiDou, QZSS. A switch moves the settings to
  the nearest set the receiver takes (`gnss_menu.resolve()`): GLONASS on turns Galileo and
  BeiDou on, Galileo or BeiDou off turns GLONASS off, and the last of Galileo and BeiDou is
  greyed (GPS alone is refused).
- "Receiver: Set and read back" / "Setting" / "Refused this set (result 4)" / "No answer" /
  "Reports another set" / "Set, not read back" / "Not sent yet" / "No GNSS receiver", with
  "In use: GPS, Galileo, BeiDou" under it (what `$PAIR067` said).
- "GLONASS needs Galileo / and BeiDou; GPS needs one of them", "Default / GPS, Galileo,
  BeiDou" and "Fewer systems / Slower fix, little power saved".

### Emulator

`sim/gnss_emu.py` answers `$PAIR066` as the receiver did (`search_sets`, default
`SEARCH_SETS`: the accepted table above; others result 4; ack 1 then 0; the `$PAIR021` line, a
restart without output for a second, then a hot start), `$PAIR067`, `$PAIR062` (types -1 to
10, rates 0-20, others result 4) and `$PAIR063` (-1: every type); its sky lists only the
systems searched; it prints GLL, VTG, ZDA at their rates and a GARLM while Galileo is
searched; `power(2)` brings back the default set and rates; `reboot()` is a restart of the
receiver's own (defaults back, `$PAIR021`); `ignore_rates=True` acknowledges `$PAIR062` and
changes nothing.

## Which systems (decision 261231-155600-200)

The owner rides in the UK, the EU and the Canary Islands. On this receiver GPS, Galileo,
BeiDou and QZSS are tracked on L1 and L5-class signals and GLONASS on L1 only (Quectel LC29H
Series Hardware Design V1.3, 2024-07-30, Table 3; the GL GSV groups carry signal id 1 only on
the C706).

| system | there | source |
|---|---|---|
| GPS | global; 32 satellites, 20 with L5 (L5 still flagged unhealthy, "pre-operational, use at risk") | USSF Mission Delta 31, "CGSIC - GPS Operations / Modernization Update", 21 April 2026, slides 5-6 (gps.gov) |
| Galileo | global Open Service on E1, E5a, E5b; 27 usable satellites of 32 | EUSPA, Galileo OS Service Definition Document issue 1.3 (November 2023), 1.5 and 2; GSC "Constellation information" (gsc-europa.eu), read 2026-12-31 |
| BeiDou | BDS-3 global service, completed 2020; 24 MEO, 3 IGSO, 3 GEO; B1C and B2a from BDS-3 MEO and IGSO | CSNO, BDS Open Service Performance Standard version 3.0 (May 2021), 1, 4.1, 5.2, Table 5-1 (en.beidou.gov.cn) |
| GLONASS | global; 24 in operation (30 in the constellation); single-band (G1 FDMA) on this receiver | IAC, "GLONASS constellation status" (glonass-iac.ru), read 2026-12-31 |
| QZSS | regional, Asia-Oceania: GEO at 90.5 and 127 deg E, a quasi-GEO at 184.5 deg E, quasi-zenith orbits centred at 133-140 deg E | Cabinet Office, QZSS Performance Standard PS-QZSS-004 (11 October 2024), 3.2.1, Tables 3.2-2 to 3.2-4, 4.2; qzss.go.jp "Orbit" and "Seven-satellite constellation" pages |

QZSS from Europe (our own two-body calculation from the PS-QZSS-004 nominal orbits, not a
source's figure): every QZS satellite stays below the horizon from the Canaries (28 N, 15 W)
and Madrid; from London the quasi-zenith satellites reach 1-2 degrees, above the horizon 7-10 %
of the day; from Berlin about 7 degrees, from Helsinki about 17. So QZSS adds nothing where
the owner rides.

GLONASS: on top of GPS + Galileo + BDS-3, a multi-GNSS single-point positioning study with
European stations found 1.07 m 3D RMS without GLONASS and 1.02 m with it, "no significant
difference" (Birinci & Saka, Journal of Navigation 76(1), 2023, doi:10.1017/S0373463322000601,
Table 2 and 4.5; open sky, precise orbits and clocks). No study found compares the two in
streets. GPS + Galileo + BeiDou are three dual-band systems with about 85 satellites (32 + 27 + 27 BDS-3 MEO and IGSO); GLONASS is
the only single-band one here, and the receiver takes it only with Galileo and BeiDou.

Power: the C706 cannot measure its own current (the nRF reports battery voltage and a
percentage in 1 % steps; docs/design/power.md), so no figure per set was measured. Quectel's
LC29H Series Hardware Design V1.3 says (1.5) that a subset of constellations lowers the
consumption but gives no figure per set; its Table 12 gives 24 mA (AA), 32 mA (BA) and 24 mA
(BS) tracking with every system. The only per-set figures found are for the L1-only LC76G
(LC76G Series GNSS Specification V1.1): every system 36 mA against GPS + GLONASS 30 mA (AB),
15 against 14.5 mA (PB), 10 against 9 mA (PA). No saving is claimed for the new default.

## Seen on the C706

Verified on hardware (2026-12-31), the owner's C706 on a desk by a window, firmware of this
branch (commit 7d216b4), with `tools/gnss_app_check.py` (it starts the app from a clean REPL,
drives it and prints one result line per step; screenshots come out of its log with
`tools/map_install_check.py --shots LOG DIR`):

| | |
|---|---|
| ![](img/gnss-page-c706.png) | ![](img/gnss-menu-c706.png) |
| the page with the HR and power bars on, GLONASS switched off, 6 s after the receiver restarted (most satellites not yet used; an SBAS satellite, 121, as a small square) | Menu > GNSS on the same unit |

- At boot, settings and receiver both with every system: one `$PAIR067`, "ok" 0.2 to 0.6 s
  after the baud lock, no `$PAIR066`, no restart. `$PAIR062,8,1` acknowledged; the accuracy
  came from GST: 11 to 16 m (1 sigma), ellipses such as 13.9 m by 7.4 m at 167 degrees,
  where HDOP x 3 m would have said 2.5 to 3 m.
- Switching GLONASS off as Menu > GNSS does (`App.set_gnss_systems`): "ok" after 5.4 s with
  one receiver restart; the next 6 s of GSV came from GP, GA and GB only.
- The nRF hard reset (receiver back to its default): the set was sent again and read back in
  5.5 to 8.4 s, GSV again without GL, GST asked for again.
- A boot that finds another set (the receiver told to search everything behind the app's
  back, the settings without GLONASS): the console said `gnss: systems
  GPS+Galileo+BeiDou+QZSS: ok` 8.1 s after the reset. Switching GLONASS back on restored the
  GL groups.
- The page: a full draw 57 to 75 ms and 1.6 to 2.0 KB of heap, a header-only draw 3.8 to
  4.0 ms. With both bars on (as on this unit) all three DOP lines show.

With the default set (verified on hardware 2026-12-31, commit febde2b,
`tools/gnss_trim_check.py`): the unit's settings file stored no switches, so it took the new
default without a migration; `$PAIR067` read back GPS + Galileo + BeiDou 0.4 to 0.6 s after the
baud lock, three GSA a second (one per system) and no GL groups in GSV. After the nRF hard
reset behind the driver's back (receiver back to every system) the output check sent the set
again and read it back 4.7 s later. Indoors with the sky view: 36 in view and 16 used against
37 and 16 with every system.

Untested on the device: the page while riding, in sunlight and in the other palettes, touch
on the page and the menu (the switches were driven through the app, not by hand).

## Not done

- The receiver's current and TTFF per constellation set on the C706.
- L1-only mode (`$PAIR104,0`, needs the engine stopped and restarted) is not offered.
- SBAS on / off (`$PAIR410`) is not offered; it is on by default.
