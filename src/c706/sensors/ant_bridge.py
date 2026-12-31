# SPDX-License-Identifier: GPL-3.0-or-later
"""The ANT+ side of the sensor manager, over c706.devices.ant.AntManager.

AntManager (devices layer) stays the owner of channels, pairing and
decoders. The sensor manager adds:

  hook(ant, put, save, wheel)  AntManager.set_publisher -> the cross-radio Arbiter
                         (so ANT+ and BLE values meet one priority rule; the
                         wheel size of the sensor that sends revolutions goes
                         to wheel(src, mm) first),
                         AntManager.set_saver -> the sensor manager's save
                         (sensors.json holds both radios; AntManager's own
                         save() would drop the BLE part).
  unhook(ant)            back to AntManager's own rule and file.
  calibrate(ant, t)      ANT+ bike power manual zero through the decoder's
                         own API (BikePower.zero_request(), AntManager.send_page(),
                         the decoder's cal_ok / cal_offset / cal_ms, written by
                         the AXS/Quarq agent); one request, waits for a fresh
                         answer through the same channel binding, never repeats.
  state(sensor)          AntManager state -> "connected" | "searching" | "lost" | "standby".
  kinds / labels         device type -> sensor kind.
"""

import asyncio

from c706 import compat
from c706.compat import ticks_diff

KINDS = {120: "hr", 11: "power", 121: "csc", 122: "cadence", 123: "speed",
         34: "shifting", 128: "di2", 40: "radar", 35: "light", 17: "trainer", 20: "ebike"}

POWER = 11


def kind(dev_type):
    return KINDS.get(dev_type, "ant%d" % dev_type)


def src(dev_type):
    return "ant:%d" % dev_type


def hook(ant, put, save, wheel=None):
    """Route the AntManager's telemetry and saves through the sensor manager.
    wheel(src, mm), when given, hears the wheel size of the sensor whose
    revolutions go out, before them: of two paired sensors of one type only
    the one that sends counts (external review 261230 finding 19c)."""
    wheel_of = getattr(ant, "wheel_of", None)

    def publish(sensor, ch, value, prio):
        s = src(sensor.dev_type)
        if ch == "wheel_revs_delta" and wheel is not None and wheel_of is not None:
            wheel(s, wheel_of(sensor))
        put(s, ch, value, prio)
    ant.set_publisher(publish)
    ant.set_saver(save)


def unhook(ant):
    ant.set_publisher(None)
    ant.set_saver(None)


def battery(sensor):
    """Battery of an ANT+ sensor: (percent or None, status text or None)."""
    d = sensor.decoder
    if d is None:
        return None, None
    pct = getattr(d, "batt_pct", None)
    text = None
    if getattr(d, "batt_status", None) is not None:
        text = d.batt_text()
    return pct, text


def state(sensor):
    """AntManager sensor state -> sensor manager state. "standby": paired, but
    another sensor of the same ANT+ type has the nRF's only channel for it."""
    st = sensor.state
    if st == "connected":
        return "connected"
    if st == "standby":
        return "standby"
    return "lost" if sensor.pages else "searching"


def can_calibrate(ant, dev_type):
    if dev_type != POWER or ant is None:
        return False
    s = ant.find(dev_type)
    return s is not None and hasattr(s.decoder, "zero_request") and hasattr(ant, "send_page")


def _ticks(ant):
    t = getattr(ant, "ticks", None)
    return t() if t is not None else compat.ticks_ms()


async def calibrate(ant, dev_type=POWER, timeout_ms=15000):
    """Manual zero offset of an ANT+ power meter -> (ok, offset or None, text).

    One request, never repeated by this function: after a timeout the rider
    starts again. Only a fresh answer counts: received after the request,
    through the same sensor and the same channel binding (a reopen, a
    teardown or another meter taking the channel makes it "No answer")."""
    s = ant.find(dev_type) if ant is not None else None
    if s is None or s.state != "connected" or s.decoder is None:
        return False, None, "Not connected"
    d = s.decoder
    if not hasattr(d, "zero_request") or not hasattr(ant, "send_page"):
        return False, None, "Not supported"
    before = getattr(s, "cal_answers", None)
    before_ms = d.cal_ms
    gen = getattr(s, "bind_gen", None)
    t0 = _ticks(ant)
    if not ant.send_page(dev_type, d.zero_request()):
        if getattr(s, "cal_ms", None) is not None:
            return False, None, "Zeroing already running"
        return False, None, "Not connected"

    def same_binding():
        return ant.find(dev_type) is s and getattr(s, "bind_gen", None) == gen and s.state == "connected"

    def answered():
        if before is not None:
            return s.cal_answers != before
        return d.cal_ms is not None and d.cal_ms != before_ms and ticks_diff(d.cal_ms, t0) >= 0

    while not answered() and same_binding() and ticks_diff(_ticks(ant), t0) < timeout_ms:
        await asyncio.sleep(0.1)
    if not answered() or not same_binding():
        return False, None, "No answer"
    if d.cal_ok:
        return True, d.cal_offset, "Offset %d" % d.cal_offset if d.cal_offset is not None else "Done"
    return False, d.cal_offset, "Failed"
