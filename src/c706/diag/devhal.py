# SPDX-License-Identifier: GPL-3.0-or-later
"""A C706 HAL for the self-test, built part by part.

c706.hal.device.DeviceHAL builds everything in its constructor; one failing
part (a PSRAM surface, the eMMC) would stop the whole self-test, and a second
DeviceHAL in the same boot fails to mount the already mounted eMMC. This
builder uses the same pieces (c706.hal.device's UartStream, Display, Touch,
mount_storage, make_ble) one at a time, records what failed in .errors, and
reuses /sd when it is already mounted. Device only.
"""

from c706 import compat
from c706.hal import base


class DiagHAL(base.HAL):
    board = "c706"

    def __init__(self, log=None, aux_high=True):
        base.HAL.__init__(self)
        from c706.hal import device
        self.log = log
        self.errors = {}
        self.sd_freq = 0
        self.mounted_by_us = False
        self.clock = base.UtcClock()
        if aux_high:
            self._try("aux_pins", device.aux_pins_high)
        self.nrf_uart = self._try("nrf_uart", device.UartStream, device.NRF_UART, device.NRF_TX,
                                  device.NRF_RX, device.NRF_BAUD, 1024, 1024)
        self.gnss_uart = self._try("gnss_uart", device.UartStream, device.GNSS_UART, device.GNSS_TX,
                                   device.GNSS_RX, device.GNSS_BAUD, 4096, 1024)
        self.display = self._try("display", device.Display)
        self.touch = self._try("touch", device.Touch)
        if compat.isdir(device.SD_MOUNT + "/") or _listable(device.SD_MOUNT):
            self.storage_root = device.SD_MOUNT
            self.sd_freq = -1          # mounted before the self-test started
        else:
            r = self._try("storage", device.mount_storage, log)
            if r is not None:
                self.storage_root, self.sd_freq = r
                self.mounted_by_us = self.storage_root is not None
        self.ble = self._try("ble", device.make_ble, self.storage_root, log)

    def _try(self, name, fn, *args):
        try:
            return fn(*args)
        except Exception as e:      # record the part and go on with the rest
            self.errors[name] = repr(e)
            if self.log is not None:
                self.log("diag hal: %s failed: %r" % (name, e))
            return None

    def reset(self):
        import machine
        self.power_off_ready()
        machine.reset()

    def power_off_ready(self):
        import os
        try:
            os.sync()
        except (AttributeError, OSError):
            pass


def _listable(path):
    try:
        import os
        os.listdir(path)
        return True
    except OSError:
        return False


def build(log=None):
    return DiagHAL(log=log)
