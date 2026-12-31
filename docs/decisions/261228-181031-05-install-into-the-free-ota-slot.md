# Install into the OTA slot the vendor firmware does not run from

- Status: accepted
- Decided by: agent (main session), following the owner's brief docs/research/c706-esp32-brief.md
  ("Factory N73 1.967 occupies OTA0. Prepare for the unused OTA1 slot.")
- Date: 2026-12-28

## Context

`tools/flash.py flash` wrote our image over `ota_0` and erased `otadata`, as c606-oss does.
On the owner's C706 the vendor ESP application N73 1.967 runs from `ota_0` and `ota_1` is
erased (companion spec §1, verified on hardware 2026-12-28 from a full flash read). Both slots
are `0xEA6000` bytes and an ESP-IDF application runs from either slot.

## Decision

- `flash` installs into the slot `otadata` does not select (`--slot other`, the default; `ota_1`
  on this unit). It keeps the sector holding the current `otadata` entry and writes the other
  sector with the next sequence number that selects the new slot, state "undefined" (no
  dependence on the vendor bootloader's rollback support, which is unknown). It reads `otadata`
  back and does not reset if the selection is wrong. Writing the running slot needs
  `--overwrite-running`. The erase-`otadata` path is gone.
- `restore` writes back every region in the backup record (the slot written, `otadata`).
- `check` reports against `ota_1` by default (same size as `ota_0`).

## Why

- The vendor application stays intact on the device, so going back needs one 8 KB write and no
  copy of the 11 MB vendor image, and works even if a backup copy were lost.
- Keeping the vendor's `otadata` entry in place means a restore of the backed-up `otadata` is
  exact.

## Consequences

- The app's runtime does not depend on its slot (checked: only the diagnostics read the running
  partition).
- Our firmware still uses the vendor's `nvs` partition for BLE bonds (its own namespace). The
  vendor's NVS data is in the verified backup.
- An automatic return to the vendor slot after repeated failed starts (no computer needed) is not
  implemented; the boot policy stops in the REPL after three failed starts. A proposal for later.
