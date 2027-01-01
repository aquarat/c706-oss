# Constellations from the settings, read back from the receiver

- Status: accepted (default set superseded by 261231-155600-200)
- Decided by: agent (gnss-page session, owner's request)
- Date: 2026-12-31

## Context

The owner asked whether the rider could switch constellations off and on. The Airoha
`$PAIR066` / `$PAIR067` commands set and query the search mode (Quectel LC29H Series GNSS
Protocol Specification V1.3, 2.4.15-2.4.16; LC26G & LC76G & LC86G GNSS Protocol Specification
V1.4, 2.4.16-2.4.17): six fields, GPS, GLONASS, Galileo, BeiDou, QZSS and a reserved 0. The
documents list different allowed sets per module and band mode, so the C706's own receiver
was asked.

## What the C706's receiver does (verified on hardware 2026-12-31)

Clean REPL, desk by a window, `$PAIR021` reports `AG3335M_V3.1.3.AG3335_20241105`,
`$PAIR105` dual band on, `$PAIR081` navigation mode 0, `$PAIR411` SBAS on.

- Default `1,1,1,1,1,0`. Of the 16 sets with GPS it accepted: all; all without QZSS; GPS +
  Galileo + BeiDou; GPS + Galileo; GPS + BeiDou; each of the last three with QZSS. It refused
  (result 4) GPS alone, GPS + QZSS and every set with GLONASS but without both Galileo and
  BeiDou. Without GPS it accepted BeiDou and BeiDou + QZSS and refused Galileo + BeiDou and
  GLONASS + Galileo + BeiDou + QZSS. A non-zero reserved field gets 4.
- An accepted set is acked `$PAIR001,066,1` then `,0`; the receiver restarts (it prints
  `$PAIR021` again), keeps the output rates, and has its fix back within 7 to 8 s. The next
  GSV lists only the systems searched (GPS + BeiDou: GP and GB groups only).
- The set survives `$PAIR650` parking and the nRF wake; the nRF hard reset brings back the
  default (and GST off).

## Decision

- Settings `gnss_glonass`, `gnss_galileo`, `gnss_beidou`, `gnss_qzss` (all on, the receiver's
  default); GPS is always on. Menu > GNSS (and "GNSS settings" in the GNSS page's menu) has a
  switch for each and a row saying what the receiver did.
- `Gnss.request_systems(mask)`; `run()` queries `$PAIR067` and sends `$PAIR066` only when
  the receiver reports another set (no restart at a boot where nothing changed), then queries
  again after 4 s. States: ok, refused (with the result code), no answer (three rounds),
  mismatch, unchecked. Applied at boot, on every change, after `wake()` (one query) and after
  `hard_reset()`. Nothing is saved with `$PAIR513`: the app sets it at every boot.
- The menu keeps to the sets the receiver takes (`gnss.SEARCH_SETS`): GLONASS on turns
  Galileo and BeiDou on, Galileo or BeiDou off turns GLONASS off, and the last of Galileo and
  BeiDou cannot be switched off (greyed). A hand-edited settings file is sent as it is and
  shown as refused when it is.
- The emulator (`sim/gnss_emu.py`) answers as the receiver did.

## Why

Reading first avoids a receiver restart at every boot. Coupling the switches avoids offering
sets the receiver refuses, without a list of combinations the rider has to read. No NVM
save keeps the receiver's flash out of it and leaves the vendor firmware with defaults after
a hard reset.

## Consequences

- Fewer systems save little: Quectel gives 36 mA for all systems against 30 mA for GPS +
  GLONASS on the LC76G(AB) (LC76G Series GNSS Specification V1.1), and the fix gets fewer
  satellites. The menu says so in one line.
- Untested: the receiver's power draw per set on the C706, and the BeiDou-only sets (not
  offered: GPS stays on).
