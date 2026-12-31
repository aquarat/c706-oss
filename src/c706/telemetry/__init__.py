# SPDX-License-Identifier: GPL-3.0-or-later
"""Telemetry: the value store, ride statistics, sources, units and zones.

  store    Telemetry (latest value + staleness per channel), History rings
  ride     Ride (timer, auto-pause, laps, accumulators), tick() at 1 Hz
  sources  SOURCES registry of data-field sources
  units    UNITS, format()
  zones    zone_of(), bounds (colours: c706.ui.theme)
  profile  Profile.load() / .save()
  sun      sunrise / sunset
See docs/design/telemetry.md.
"""
