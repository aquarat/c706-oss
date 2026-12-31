# SPDX-License-Identifier: GPL-3.0-or-later
"""Quarq power meters over BLE: recognition and the zero offset, on top of the
BLE agent's Cycling Power client (c706.ble.cps, control point 0x0C).

Quarq meters (DZero, DFour, AXS spiders) speak ANT+ and BLE Cycling Power.
The C706 uses ANT+ for them by default (decision
261228-003834-18-quarq-over-ant-with-ble-zero-fallback): several receivers can
listen at once and page 0x01 carries the zero offset; BLE allows a single
connection, which the AXS app or a phone may hold. This module is the BLE
fallback. Whether a Quarq sets CPS feature bit 9 and answers "start offset
compensation" is UNKNOWN (no public capture); the CPS client asks and reports
"not supported" if it does not.

Imported by c706.sensors.manager (OPTIONAL_PROFILES); registers nothing:
Quarq advertises the standard Cycling Power service, which the generic
`power` profile already handles.

    is_quarq(name)                  True for "Quarq ..." / "QUARQ ..." advertising names
    ble_power_sensor(manager)       the connected BLE power meter (manager Sensor) or None
    await zero(manager)             -> (ok, offset or None, text), via manager.calibrate()
"""

QUARQ_PREFIXES = ("Quarq", "QUARQ", "DZERO", "DFOUR")
QUARQ_ANT_MANUFACTURER = 7
SRAM_ANT_MANUFACTURER = 268


def is_quarq(name):
    if not name:
        return False
    for p in QUARQ_PREFIXES:
        if name.startswith(p):
            return True
    return False


def ble_power_sensor(manager):
    """The BLE power meter to zero: the active power source when it is a BLE
    meter (SensorManager.power_source()), else the first connected one."""
    if manager is None or not hasattr(manager, "all"):
        return None
    src = getattr(manager, "power_source", None)
    if src is not None:
        s = src()
        if s is not None and getattr(s, "radio", None) == "ble":
            return s
    for s in manager.all():
        if getattr(s, "radio", None) == "ble" and s.kind == "power" and s.state == "connected":
            return s
    return None


async def zero(manager):
    s = ble_power_sensor(manager)
    if s is None:
        return False, None, "No Bluetooth power meter connected"
    return await manager.calibrate(s.id)
