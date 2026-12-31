# SPDX-License-Identifier: GPL-3.0-or-later
"""Desktop simulator for the C706 firmware (CPython only).

The app package (src/c706) runs unchanged against `sim.hal_sim.SimHal`. The
nRF coprocessor and the GNSS receiver are emulated at the byte level
(`sim.nrf_emu`, `sim.gnss_emu`), fed from a ride tape (`sim.tape`). Time runs
on a virtual clock (`sim.clock`) so rides can be replayed faster than real
time, or as fast as the CPU allows in headless mode.

Entry point: `python -m sim.run` (see docs/design/sim.md).
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
HOSTMODS = os.path.join(ROOT, "sim", "hostmods")
WORKDIR = os.path.join(ROOT, "sim", "workdir")


def setup_paths():
    """Put src/ and sim/hostmods/ on sys.path (idempotent)."""
    for p in (SRC, HOSTMODS):
        if p not in sys.path:
            sys.path.insert(0, p)
