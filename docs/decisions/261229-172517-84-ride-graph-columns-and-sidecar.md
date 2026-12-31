# Ride graphs: one pass over the records into screen columns, cached in a sidecar per ride

- Status: accepted
- Decided by: agent (ride graphs session)
- Date: 2026-12-29

## Context

The owner asked for basic graphs of heart rate, power, elevation, temperature and speed on a
past ride's summary, as separate rows opening one graph each "to improve processing time". A
7-hour ride has about 25 000 records (one per running second, about 105 KB of FIT per hour);
the device is roughly 30-80x slower than the MicroPython unix port on the development host.

## Decision

- **One pass** (`c706.record.series.Build`): the FIT file is read 2 KB per step through
  `fit.scan` in a new raw mode (the callback gets the message bytes and its field list; the
  six record fields used are unpacked with `struct` from a per-definition plan, no dict per
  record). Every channel is averaged into `W` = 268 columns (the plot's width) twice, by ride
  time and by distance, with its minimum, mean and maximum over all records, plus the other
  axis per column (distance on the time axis, time on the distance axis) for the reading line.
  After the scan, one step per channel turns the sums into columns. A column between two with
  data that has none takes the one before (rides shorter than W seconds).
- **x is ride time by default**: the recorder writes one record per running second, so record
  i is at ride time i, the columns are exact, pauses and stops take no width, and every ride
  has a time axis (an indoor ride without speed has no distance). Distance is one key (C) away,
  computed in the same pass, for the elevation profile and climbs.
- **Cache:** the columns of a ride go to `c706/rides/graphs/<id>.c7g` (atomic write, 6.5 KB),
  valid while the FIT file keeps its size and W is the same. Deleting a ride removes it; the
  start-up history pass removes sidecars of rides deleted over USB. They are not in
  `history.bin`: 6.5 KB per ride would make the catalog's records 60 times larger.
- **When:** while a ride's summary is shown its columns are worked out 10 ms per frame (most
  rides are ready before a graph row is opened); the graph screen works 25 ms per frame at the
  touch poll rate and shows "Reading the ride" with a progress bar until they are ready. One
  ride's columns are kept in RAM (`series.GRAPHS`, about 6 KB).

## Why

Measured on the MicroPython unix port (2026-12-29, `tools/ride_graphs_bench.py`, synthetic
7-hour ride, 714 KB): 365 steps, 124 ms in all, a median step of 0.3 ms and the slowest 1.9 ms
(a collection); the build holds 26 KB of heap; the sidecar writes in 0.8 ms and reads in
0.15 ms. On the device that is an estimated 4-10 s of work once per ride, 10-25 ms a step,
and a few milliseconds every later time. Reading every record on each opening would cost the
4-10 s every time.

## Consequences

- Column values are means: a 7-hour ride puts 94 s in a column, so short peaks (sprints) are
  flattened in the plot; the maximum in the stats row is the true one.
- Temperature is recorded in whole degrees (FIT record field 13, from the barometer chip's
  temperature, `F1 03`), so its graph is a staircase.
- Not done: cadence and other channels, laps marked on the plot, zoom.
