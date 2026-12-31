# No margin to countries without a pack, and no search over two packs

- Status: accepted
- Decided by: owner (2026-12-31)
- Date: 2026-12-31

## Context

Decision 261230-230000-190 gave each routing pack the EU neighbours' roads within about
6-12 km of its border, and a trip whose ends are in different packs fails with "Ends in
different packs". Two gaps were left open: borders with countries that have no pack here
(Switzerland, Norway and others) have no margin, and the router never searches across two
packs.

## Decision

Both stay as they are. The owner: no margin to countries without a pack is "probably okay";
a search over two packs "is probably fine for now ... It would be a rare occurrence and in
these scenarios the route would generally be planned on another device first." A route
planned elsewhere is imported as a GPX or FIT route, which needs no routing pack.

## Why

A cross-border trip from the device itself is rare, and planning it on a phone or computer
covers it. Searching two packs would mean holding two packs' search state within the 1.5 MiB
cap (decision 261230-114000-115) for little use.
