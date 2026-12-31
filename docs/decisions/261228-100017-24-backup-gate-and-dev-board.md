# Verified full-flash backup before the first write; dev board optional

- Status: proposed (dev-board part); accepted (backup gate)
- Decided by: agent (bring-up toolkit session)
- Date: 2026-12-28

## Context

`tools/flash.py` backs up `ota_0` and `otadata` before writing. The first contact with a new
unit should keep everything, including the bootloader, the other app slot, NVS and the
coredump partition, and be sure the copy is good before anything is written. The owner also
asked whether an ESP32-S3 dev board (N16R8) with a BLE heart-rate strap is worth testing on
before the C706 arrives.

## Decision

- `tools/bringup.py backup` reads the whole 32 MB twice, needs two identical SHA-256s (a third
  read when the first two differ), keeps one copy split into bootloader, partition table and
  every partition with a manifest. `flash` refuses unless such a backup verifies and the
  device's bootloader and partition table match it; `restore` writes `ota_0` + `otadata`,
  `--full` all data and app partitions, `--everything` (confirmed separately) the whole image.
- Dev board: recommended only if it can arrive several days before the C706, for the BLE
  central against a real strap, the boot / REPL path and the tooling. It needs its own board
  definition (16 MB QIO flash, own partition table and bootloader); proposed, open for the
  owner and the build owner.

## Why

Two agreeing reads rule out a marginal USB link silently corrupting the only vendor copy. The
dev board cannot exercise anything behind the nRF, the panel, the eMMC or the vendor
bootloader, so its value depends on the time it buys.

## Consequences

- The first backup costs two full reads (several minutes each, not measured).
- Backups and pulled files live under `backups/` (gitignored).
