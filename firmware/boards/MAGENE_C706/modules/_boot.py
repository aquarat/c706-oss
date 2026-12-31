# SPDX-License-Identifier: GPL-3.0-or-later
# Frozen _boot.py for the Magene C706; replaces ports/esp32/modules/_boot.py.
#
# The vendor partition table has no "vfs" partition, so there is no filesystem
# in flash and nothing is mounted at "/". The app mounts the eMMC itself
# (c706.hal.device). All Python code is frozen into the image; main.py (also
# frozen) starts the app through c706_boot.
import gc

gc.collect()
