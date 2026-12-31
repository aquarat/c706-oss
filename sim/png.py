# SPDX-License-Identifier: GPL-3.0-or-later
"""RGB565 (little-endian) framebuffer -> PNG, standard library only."""

import array
import struct
import zlib

_LUT = None


def _lut():
    global _LUT
    if _LUT is None:
        t = []
        for p in range(65536):
            r = (p >> 11) & 0x1F
            g = (p >> 5) & 0x3F
            b = p & 0x1F
            t.append(bytes(((r << 3) | (r >> 2), (g << 2) | (g >> 4), (b << 3) | (b >> 2))))
        _LUT = t
    return _LUT


def rgb565_to_rgb888(buf, w, h, scale=1.0):
    """Rows of RGB888 bytes; scale < 1 dims (backlight)."""
    px = array.array("H")
    px.frombytes(bytes(buf[:w * h * 2]))
    if px.itemsize != 2:
        raise RuntimeError("unexpected array item size")
    import sys
    if sys.byteorder != "little":
        px.byteswap()
    lut = _lut()
    data = b"".join([lut[p] for p in px])
    if scale < 0.999:
        k = max(0.0, scale)
        tbl = bytes(int(i * k) for i in range(256))
        data = data.translate(tbl)
    return data


def encode(buf, w, h, scale=1.0):
    rgb = rgb565_to_rgb888(buf, w, h, scale)
    stride = w * 3
    raw = bytearray()
    for y in range(h):
        raw.append(0)
        raw += rgb[y * stride:(y + 1) * stride]

    def chunk(tag, body):
        c = struct.pack(">I", len(body)) + tag + body
        return c + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw), 6))
            + chunk(b"IEND", b""))


def save(path, buf, w, h, scale=1.0):
    with open(path, "wb") as f:
        f.write(encode(buf, w, h, scale))
