# No deflate compression on the link in v0

- Status: accepted
- Decided by: agent (companion link builder session)
- Date: 2026-12-28

## Context

The rowing computer offers `codec: "deflate-raw"` for downloads (its D42, D78, D115). The
brief asked for it only if MicroPython's deflate module supports it cheaply.

## Decision

v0 sends ride and log bytes raw. `codec` is a reserved request field: a v0 device ignores it,
and a response without `codec` always means raw bytes, so a later device can add compression
without a protocol bump.

## Why

- The firmware has no compressor: the C706 build's `micropython.map` has `deflateio_read` but
  no `deflateio_write` (MicroPython enables `MICROPY_PY_DEFLATE_COMPRESS` only at the full
  feature level; the ESP32 port builds at extra features). The unix port has none either.
  Turning it on means a board configuration change and a rebuild, owned elsewhere.
- The gain on real rides is small. FIT files recorded by this firmware from replayed real rides
  (replay harness output, 2026-12-28) deflate 1.3x to 1.7x (zlib level 6; 1.25x to 1.56x with a
  512-byte window as a small device would use). A 5 h ride is about 520 KB (29 B/s), 13 to 26 s
  at the 20 to 40 kB/s planned for BLE; deflate would save 4 to 10 s of that.
- The rowing project's compressor ran one Python-level write per output byte and needed
  cooperative yields and a second design (streaming with a trailer) to stay clear of the
  watchdog (its D77, D78); FIT records are short binary messages that compress poorly anyway.

## Consequences

Transfers take somewhat longer over BLE. If measured BLE throughput on the C706 turns out much
lower than planned, revisit: enable the compressor in `mpconfigboard.h`, compress per chunk
batch, and announce `codec` in the response.
