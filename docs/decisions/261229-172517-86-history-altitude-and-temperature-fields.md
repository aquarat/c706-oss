# History records carry maximum altitude and average / maximum temperature

- Status: accepted
- Decided by: agent (ride graphs session)
- Date: 2026-12-29

## Context

The graph rows of decision 261229-172517-85 appear only for channels a ride recorded. Heart
rate, power and speed show in the history record (decision 261229-165631-75); altitude and
temperature did not.

## Decision

The record's 4 spare bytes become maximum altitude (i16 m) and average and maximum temperature
(i8 degC), from the FIT session (fields 50, 57, 58), marked valid by a new flag bit
(`FLAG_EXT`). Records written before have the bit clear: their values read as unknown and both
graph rows are offered. The record size stays 104 bytes, so nothing is rewritten.

## Why

A record lookup decides the rows without opening the FIT file, and the old records stay valid.

## Consequences

Summaries gain `ext`, `alt_max`, `temp_avg`, `temp_max`.
