# SPDX-License-Identifier: GPL-3.0-or-later
"""Device drivers shared by the C706 and the simulator.

Everything here talks to byte streams and I2C objects handed in by the HAL,
so the same code runs on the device, in the simulator (which emulates the nRF
and the GNSS at the byte level) and in tests.

- nrf        frame helpers (crc16_xmodem, build_frame, FrameParser) and the
             NrfLink task: handshake, keys, battery, RTC, sensor stream,
             panel / GPS power, the ANT start-up hold-off
- ant        ANT+ channel management, scanning and pairing, sensors.json
- ant_profiles  ANT+ page decoders (HR, power, speed/cadence, shifting, Di2,
             radar, common pages)
- gnss       NMEA parser and the GNSS task (baud probing, $PAIR commands,
             time and EPO assistance)
- gnss_aid   PAIR590 / PAIR471 frame builders, EPO archive selection
- timeutil   civil date <-> Unix seconds without the time module
- touch_axs  AXS15231 touch controller over machine.I2C

See docs/design/devices.md for what each one does and how far it is verified.
"""
