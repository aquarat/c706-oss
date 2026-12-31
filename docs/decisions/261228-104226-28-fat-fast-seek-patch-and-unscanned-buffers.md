# FAT fast seek by patching MicroPython's FatFs; tile cache outside the GC heap

- Status: accepted (refines option 2 of 261227-232436-15)
- Decided by: agent (robustness fix round)
- Date: 2026-12-28

## Context

Review H2 and M1: map tiles were read in row order on VfsFat without fast seek (each backward
seek walks the cluster chain from the start of the file; c606-oss measured 2.4 s for a 9-tile
view against 80 ms with fast seek), into GC-heap buffers that the SD driver bounces sector by
sector, and the 512 KB tile cache sat in the scanned GC heap. Decision 261227-232436-15 named
option 2: mount the eMMC through the IDF (`esp_vfs_fat_sdmmc_mount`,
`CONFIG_FATFS_USE_FASTSEEK`) instead of MicroPython's VFS.

## Decision

- Not option 2 as written: MicroPython's `open()` only reaches its own VFS, so an IDF mount
  would need a POSIX VFS layer for every file the app opens, and the IDF FatFs and
  MicroPython's FatFs on the same card at once would corrupt it.
- Instead `firmware/patches/0002-oofatfs-fastseek-readonly.patch`: `FF_USE_FASTSEEK 1` in
  MicroPython's oofatfs and a cluster link map (CLMT) for every file opened read-only (16
  entries in the file object, a heap table up to 4096 entries for a fragmented file, normal
  seeks beyond). Writes are unchanged. `machine.SDCard` + `VfsFat` stays the only path.
- Tile reads in file order (Morton order across batches, ascending offset within one),
  directories in RAM up to 1 MB per pack, payloads read through an 8 KB internal DMA staging
  buffer on the device.
- New C module `c7rt` (in c706gfx, also in the unix port): `Buffer(n, kind)` (memory from
  `heap_caps_malloc` outside the GC heap: PSRAM, or internal DMA RAM), `heap()`, and the two
  CRC-16s in C (`crc16_xmodem`, `crc16_fit`) for the nRF link and the FIT repair. The tile cache
  is an `Arena` ring over one such buffer.

## Why

The patch gives the same seek behaviour as the IDF option with one mount and no new file
layer. Unscanned memory takes the largest long-lived buffers out of every collection and out
of heap fragmentation. A ring cache needs no per-tile allocation at all.

## Consequences

- One more MicroPython patch to carry across version bumps (small, in extmod and the FatFs
  config). The unix port's VfsFat gets it too; `tests/test_robust_mpy.py` checks it on a RAM
  disk (200 block reads for 100 random seeks against 425 without).
- Opening a large pack walks its FAT chain once (CREATE_LINKMAP): about 600 FAT sector reads
  for 300 MB in 4 KB clusters, untested on the eMMC.
- Payload views from the cache are valid only until the next `Pack.fetch()`; a batch can be
  shorter than 32 tiles when the cache is small.
- `c7rt.Buffer` memory is freed by `deinit()` or the finaliser; a view used after `deinit()`
  reads freed memory (only Pack and Arena hold them).
