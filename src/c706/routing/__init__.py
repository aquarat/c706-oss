# SPDX-License-Identifier: GPL-3.0-or-later
"""On-device routing: routes to a destination and back onto a route, from
routing packs (.c7n) on the eMMC.

Modules (docs/design/routing.md):
  fmt       the .c7n format: header, tile payloads, the edge attr word
  pack      pack reader (directory, one read per tile)
  profile   the rider's six preferences as the search's cost table
  router    snapping, the search loop over the native c7route core, geometry
  summary   what the preview shows: length, time, road types, climb, notes

Runs on MicroPython 1.29 and CPython 3.11+. The native module is passed in
(c7route on the device, sim/hostmods/c7route.py on the host), so importing
this package needs neither.
"""
