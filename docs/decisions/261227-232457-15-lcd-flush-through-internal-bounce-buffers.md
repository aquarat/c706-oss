# LCD flush copies through two internal DMA bounce buffers, one 4-px-aligned window per band

- Status: accepted
- Decided by: agent (device-drivers session)
- Date: 2026-12-27

## Context

The 320 x 480 RGB565 surface (300 KB) lives in PSRAM. `lcd.flush(surface, x, y, w, h)`
must push a rectangle to the AXS15231 panel over the 8-bit i80 bus, with every CASET/RASET
window on 4-pixel boundaries (the vendor driver warns otherwise; c606-oss rounds every
area). The ESP32-S3's GDMA can read PSRAM, but a dirty rectangle narrower than the screen
is not contiguous (stride 640 bytes), the data cache must be written back before each
transfer, and PSRAM DMA wants cache-line-aligned start and length, which arbitrary rows do
not have. c606-oss (LVGL) used two 30 KB internal DMA buffers and one window per band; that
is proven on a C706.

## Decision

`mod_lcd.c` copies the rectangle in bands of whole rows (a multiple of 4 rows; 24 rows at
full width = 15,360 bytes) into one of two internal-RAM DMA bounce buffers and sends each
band as its own CASET / RASET / RAMWR window. While band n is on the bus, the CPU copies
band n+1 into the other buffer; esp_lcd's `tx_param` (the next band's CASET) waits for the
transfers in flight, so a buffer is never overwritten while the DMA reads it. The flush
blocks until the last band's `on_color_trans_done` and returns the time taken in ms.
`max_transfer_bytes` = one bounce buffer; `swap_color_bytes` does the byte order.

## Why

- Works for any rectangle with no alignment or cache handling to get wrong; it is the
  scheme c606-oss runs on the same panel.
- The copy costs little next to the bus: 15 KB from PSRAM takes a fraction of the 0.77 ms
  the bus needs to send it at 20 MHz (one byte per WR clock), and it overlaps the DMA.
- 30 KB of internal RAM in total, half of c606-oss's, leaving room for Wi-Fi, BLE and TLS.

## Consequences

- Computed bus limit for a full frame: 307,200 bytes at 20 MHz = 15.4 ms plus 20 windows'
  command overhead; measure `lcd.flush(s, 0, 0, 320, 480)` on the device (bring-up list).
- If profiling shows the copy matters, the alternative is DMA straight from PSRAM for
  full-width bands (contiguous, start aligned when the band starts on a cache-line
  multiple), keeping the bounce path for narrow rectangles.
- The CASET/RASET per band means the panel never needs RAMWRC (0x3C), which the AXS15231
  may or may not implement.
