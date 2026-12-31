# SPDX-License-Identifier: GPL-3.0-or-later
# Frozen main.py for the Magene C706: MicroPython runs it after _boot.py on
# every hard and soft reset (not after a soft reset from the raw REPL).
# All start-up policy lives in c706_boot.
import c706_boot

c706_boot.start()
