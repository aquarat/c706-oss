# The simulator uses the same C drawing core, built for the host

- Status: accepted
- Decided by: agent (architecture), refining the owner's choice in 261227-224543-03
- Date: 2026-12-27

## Context

261227-224543-03 chose our own C draw module and said the simulator would use a pure-Python
twin of it. Keeping two implementations pixel-identical (anti-aliased lines, glyph blending,
polygon fill, map tiles) is a lot of work, and a pure-Python renderer would be slow on desktop.

## Decision

The drawing, font and map-tile code is written as a portable C99 core with no MicroPython or
ESP-IDF dependencies (`firmware/cmodules/c706gfx/core/`). It is compiled twice:

- into the MicroPython firmware, wrapped by a thin binding (`mod_gfx.c`);
- for the host as `libc706gfx.so`, wrapped by a small ctypes module (`sim/hostmods/gfx.py`)
  that exposes the same Python API (`docs/design/architecture.md`, "Native module gfx").

The owner's choice (own C module, no LVGL) stands; only the simulator side changes: no pure-Python
twin. This also replaces the line in 261227-224543-01 that every C module has a Python reference
implementation: every C module instead has a host build with the same Python API.

## Why

Identical pixels by construction, one implementation to maintain, a fast simulator, and the C
core gets unit-tested on the host (including under sanitizers) before it ever runs on the device.

## Consequences

The simulator and tests need a C compiler (gcc in the CI image; locally, `tools/hostlib.sh`
builds it in the same container used for firmware builds when no compiler is installed).
