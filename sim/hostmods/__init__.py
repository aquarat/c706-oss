# SPDX-License-Identifier: GPL-3.0-or-later
"""Host twins of the firmware's native modules (gfx, c7map), backed by the
C core built as a shared library (see _c7lib.py).

Put this directory itself on sys.path and import the modules by their device
names (`import gfx`), so app code under src/c706/ runs unchanged. All modules
share the one top-level `_c7lib` (and so the same ctypes struct classes).
"""
