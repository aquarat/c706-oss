# Owner: 3 arc-second DEM packs by default

- Status: accepted
- Decided by: owner (2026-12-28: "coarser is fine, we can always revise it")
- Date: 2026-12-28

## Decision

The default stays 3" (about 90 m) Copernicus DEM packs, as proposed in 261228-134257-32:
packs 5-6 times smaller (GB about 30-45 MB) for a gradient error over 200 m of about 1.6 %
against 1.2 % at 1". The device reads both, so changing it later means only rebuilding the
packs.
