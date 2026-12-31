# QR codes from a small Python encoder; the web page frozen as gzip bytes

- Status: accepted
- Decided by: agent (Wi-Fi admin session)
- Date: 2026-12-29

## Context

The hotspot screen shows a "join this Wi-Fi" QR code (`WIFI:T:WPA;S:...;P:...;;`, which the
iPhone Camera understands) and one for the address. The repository had no QR encoder. The
web app is one HTML file; the firmware has no filesystem in flash and freezes only `.py`
files.

## Decision

- `src/c706/ui/qr.py`: byte mode, versions 1-10, levels L/M/Q/H, mask chosen by the standard
  penalty rules; about 350 lines of plain Python that run on MicroPython and CPython. Codes
  are encoded once per hotspot session, never per frame, and drawn as runs of `fill_rect`.
  Tested module for module against Nayuki's qrcodegen for fixed masks
  (`tests/fixtures/qr/reference.json`); the rendered goldens decode with OpenCV.
- The page lives in `assets/www/index.html`; `tools/mkpage.py` writes
  `src/c706/wifi/page.py` with the gzip-compressed bytes as a literal (15 KB -> 5.8 KB), served
  as is with `Content-Encoding: gzip`. A test fails when the two differ.

## Why

- A C encoder would be faster but needs the C build for both targets; encoding a version-3
  code takes milliseconds of Python once per session.
- Frozen bytes stay in flash (no RAM copy) and need no file on the eMMC that could go missing
  or stale; gzip saves flash and air time and every browser accepts it.

## Consequences

- Editing the page means running `tools/mkpage.py` (the test says so).
- Data over version 10 (213 bytes at M) raises `QRError`; the hotspot's strings are under 50.
