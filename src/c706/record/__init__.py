# SPDX-License-Identifier: GPL-3.0-or-later
"""Ride recording.

  fit       FIT encoder (Writer, Mesg, crc16) and scan() for repairs
  recorder  Recorder (listens to telemetry.ride.Ride), recover() at boot,
            files under <root>/c706/rides/
See docs/design/telemetry.md.
"""
