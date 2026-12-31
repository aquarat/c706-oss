# SPDX-License-Identifier: GPL-3.0-or-later
"""Routes: import, the .c7r file, progress along a route, climbs.

Modules (docs/design/routes.md):
  geo       integer 1e-7 degree coordinates, local metric projection
  c7r       the .c7r route file (companion-app.md section 5.1): read, write
  gpx       streaming GPX reader (trkpt / rtept)
  fitcourse FIT course / activity reader (record messages)
  profile   elevation profile: resample, smoothing for road grades, ascent
  climbs    climb detection on a profile, categories, climb tracker
  convert   GPX / FIT -> .c7r (on the device and in tools/route.py)
  store     the routes folder: index.json, import, add a finished .c7r
  matcher   progress along a route (grid index, monotone window, rejoin)
  live      the current climb without a route (baro altitude and distance)
  nav       the app's route manager: active route, 1 Hz tick, channels

Runs on MicroPython 1.29 and CPython 3.11+.
"""
