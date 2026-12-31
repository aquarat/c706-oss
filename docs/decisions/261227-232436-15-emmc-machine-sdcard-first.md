# eMMC through machine.SDCard and VfsFat first, IDF FATFS mount in C if map reads are slow

- Status: accepted
- Decided by: agent (device-drivers session)
- Date: 2026-12-27

## Context

The C706's 8 GB eMMC sits on SDMMC slot 1, 4-bit (CLK 13, CMD 14, D0..D3 16, 17, 18, 15),
and takes 40 MHz (c606-oss, verified on a C706). Two ways to mount it from MicroPython:

1. MicroPython's `machine.SDCard(slot=1, width=4, ...)` plus `vfs.VfsFat` (its own copy of
   FatFS, `lib/oofatfs`).
2. ESP-IDF's `esp_vfs_fat_sdmmc_mount` from a C module, with the settings c606-oss uses
   (fast seek, LFN on the heap, 8 KB internal DMA read buffer), and Python file access
   through a VFS bridge.

What the MicroPython 1.29 tree in `firmware/micropython` shows (checked, not guessed):

- `lib/oofatfs/ffconf.h` hard-codes `FF_USE_FASTSEEK 0` and `FF_FS_TINY 1`. Without fast
  seek every backward seek in a large file walks the FAT chain (c606-oss: a 9-tile map view
  took 2.4 s without fast seek, 80 ms with it).
- `machine.SDCard.readblocks` passes the caller's buffer to `sdmmc_read_sectors`. Python
  buffers live in the GC heap, which is in PSRAM on this board, and the IDF SDMMC driver
  bounces non-DMA-capable buffers through an internal buffer one sector at a time
  (c606-oss measured 1.2 MB/s that way versus ~5 MB/s into internal DMA RAM).
- `machine_sdcard.c` has `SDMMC_SLOT_FLAG_INTERNAL_PULLUP` commented out; the vendor and
  c606-oss enable the internal pull-ups.

## Decision

Mount with option 1 now (`c706.hal.device.mount_storage`): 40 MHz, on failure deinit and
retry at 20 MHz, `vfs.mount(vfs.VfsFat(sd), "/sd")`, never format. The internal pull-ups are
switched on per pin with `Pin(n, pull=Pin.PULL_UP)` after the slot is set up and before the
card is first read (untested).

Keep option 2 as the plan for when map reads are measured to be too slow on the device:
a `mod_sdfat.c` that mounts the card with IDF FATFS (fast seek, `max_files` 8, 16 KB
allocation unit, LFN 255, no format on failure) and exposes it to Python through a small
VFS object, with map tile reads staying in C (the map module reads straight into internal
DMA RAM). Only one FAT driver may own the card at a time, so this replaces option 1
rather than running beside it.

## Why

- Option 1 needs no C and works with every Python file API on day one (config, FIT files,
  logs, sensors.json): all small or sequential files where neither problem matters.
- The problems are real only for large random-access reads, i.e. map packs. Their format
  is ours (decision 04), so the map reader can be written to read forward in large blocks,
  which reduces the cost of the missing fast seek; how much is left needs a measurement on
  the device.
- Option 2 is a few hundred lines of C plus a VFS bridge that must be kept in step with
  MicroPython's VFS internals; not worth it before a measurement says so.

## Consequences

- First thing to measure on the device (bring-up checklist in docs/design/devices.md):
  mount at 40 MHz (or the 20 MHz fallback), sequential read MB/s into a PSRAM buffer, and
  the time for 50 random 8 KB reads across a 200 MB file. If the random reads take more
  than ~2 ms each, implement option 2.
- If the mount fails at both speeds, check the pull-ups first (board patch to enable
  `SDMMC_SLOT_FLAG_INTERNAL_PULLUP` in `machine_sdcard.c`).
- `hal.storage_root` is None when the eMMC does not mount; the app must cope (no rides,
  default config).
- The maps agent should design pack reads as forward, block-sized reads.
