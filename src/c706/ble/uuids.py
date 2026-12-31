# SPDX-License-Identifier: GPL-3.0-or-later
"""UUIDs as plain values, the same on the device and in the simulator.

Canonical form used everywhere in c706.ble:
  - 16- and 32-bit UUIDs (and 128-bit UUIDs on the Bluetooth base) are ints,
    e.g. 0x180D;
  - other 128-bit UUIDs are lowercase strings
    "6e400001-b5a3-f393-e0a9-e50e24dcca9e".

`canon(u)` turns anything (int, str, bytes in air order = little-endian, or a
`bluetooth.UUID`, whose bytes() is little-endian) into that form, so two
UUIDs compare with ==.
"""

from c706.compat import const

# Services
GAP = const(0x1800)
GATT = const(0x1801)
DEVICE_INFO = const(0x180A)
HEART_RATE = const(0x180D)
BATTERY = const(0x180F)
CSC = const(0x1816)
CYCLING_POWER = const(0x1818)

# Characteristics
DEVICE_NAME = const(0x2A00)
APPEARANCE = const(0x2A01)
BATTERY_LEVEL = const(0x2A19)
SYSTEM_ID = const(0x2A23)
MODEL_NUMBER = const(0x2A24)
SERIAL_NUMBER = const(0x2A25)
FIRMWARE_REV = const(0x2A26)
HARDWARE_REV = const(0x2A27)
SOFTWARE_REV = const(0x2A28)
MANUFACTURER_NAME = const(0x2A29)
HR_MEASUREMENT = const(0x2A37)
BODY_SENSOR_LOCATION = const(0x2A38)
HR_CONTROL_POINT = const(0x2A39)
CSC_MEASUREMENT = const(0x2A5B)
CSC_FEATURE = const(0x2A5C)
SENSOR_LOCATION = const(0x2A5D)
SC_CONTROL_POINT = const(0x2A55)
CP_MEASUREMENT = const(0x2A63)
CP_VECTOR = const(0x2A64)
CP_FEATURE = const(0x2A65)
CP_CONTROL_POINT = const(0x2A66)

# Descriptors
CCCD = const(0x2902)

_BASE_TAIL = "-0000-1000-8000-00805f9b34fb"
_HEX = "0123456789abcdef"


def _hex(b):
    out = []
    for x in b:
        out.append(_HEX[x >> 4])
        out.append(_HEX[x & 15])
    return "".join(out)


def from_le(b):
    """UUID bytes in air order (little-endian, 2, 4 or 16 bytes) -> canonical."""
    n = len(b)
    if n == 2:
        return b[0] | (b[1] << 8)
    if n == 4:
        return b[0] | (b[1] << 8) | (b[2] << 16) | (b[3] << 24)
    if n != 16:
        raise ValueError("bad UUID length")
    be = bytes(b[15 - i] for i in range(16))
    s = _hex(be)
    s = s[0:8] + "-" + s[8:12] + "-" + s[12:16] + "-" + s[16:20] + "-" + s[20:32]
    if s.endswith(_BASE_TAIL):
        return int(s[0:8], 16)
    return s


def canon(u):
    """Any UUID form -> canonical (int or lowercase 128-bit string)."""
    if isinstance(u, int):
        return u
    if isinstance(u, str):
        s = u.lower()
        if len(s) <= 8 and "-" not in s:
            return int(s, 16)
        if len(s) == 36 and s.endswith(_BASE_TAIL):
            return int(s[0:8], 16)
        return s
    if isinstance(u, (bytes, bytearray, memoryview)):
        return from_le(bytes(u))
    # bluetooth.UUID (device) or the simulator's UUID: bytes() is little-endian
    return from_le(bytes(u))


def to_le(u):
    """Canonical UUID -> little-endian bytes (2 bytes for 16-bit, else 16)."""
    u = canon(u)
    if isinstance(u, int):
        if u <= 0xFFFF:
            return bytes((u & 0xFF, u >> 8))
        s = "%08x" % u + _BASE_TAIL
    else:
        s = u
    h = s.replace("-", "")
    be = bytes(int(h[i:i + 2], 16) for i in range(0, 32, 2))
    return bytes(be[15 - i] for i in range(16))


def text(u):
    """Short text for logs and the UI: '180d' or the full 128-bit string."""
    u = canon(u)
    if isinstance(u, int):
        return "%04x" % u
    return u
