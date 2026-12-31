# SPDX-License-Identifier: GPL-3.0-or-later
"""The CBOR subset of the link protocol (docs/design/link-protocol.md, section 9).

encode(value) -> bytes, decode(data) -> value. Runs on MicroPython 1.29 and
CPython. Modelled on the rowing computer's app/core/cbor.py (same owner).

Encodes: None, bool, int (heads up to 8 bytes), bytes / bytearray /
memoryview (major 2), str (major 3), list / tuple (major 4), dict with str
keys in insertion order (major 5), float as float64 (not used by v0).
Decodes the same plus float32 / float64. Rejects tags, indefinite lengths,
non-text or duplicate map keys, other simple values, truncated input,
trailing bytes and nesting deeper than MAX_DEPTH, always with ValueError.
"""

import struct

MAX_DEPTH = 8


def _head(out, major, n):
    mt = major << 5
    if n < 24:
        out.append(mt | n)
    elif n < 0x100:
        out.append(mt | 24)
        out.append(n)
    elif n < 0x10000:
        out.append(mt | 25)
        out.extend(struct.pack(">H", n))
    elif n < 0x100000000:
        out.append(mt | 26)
        out.extend(struct.pack(">I", n))
    elif n < 0x10000000000000000:
        out.append(mt | 27)
        out.extend(struct.pack(">I", n >> 32))
        out.extend(struct.pack(">I", n & 0xFFFFFFFF))
    else:
        raise ValueError("cbor: int too large")


def _enc(out, v, depth):
    if depth > MAX_DEPTH:
        raise ValueError("cbor: too deep")
    if v is None:
        out.append(0xF6)
    elif v is True:
        out.append(0xF5)
    elif v is False:
        out.append(0xF4)
    elif isinstance(v, int):
        if v >= 0:
            _head(out, 0, v)
        else:
            _head(out, 1, -1 - v)
    elif isinstance(v, str):
        b = v.encode("utf-8")
        _head(out, 3, len(b))
        out.extend(b)
    elif isinstance(v, (bytes, bytearray, memoryview)):
        _head(out, 2, len(v))
        out.extend(v)
    elif isinstance(v, (list, tuple)):
        _head(out, 4, len(v))
        for x in v:
            _enc(out, x, depth + 1)
    elif isinstance(v, dict):
        _head(out, 5, len(v))
        for k in v:
            if not isinstance(k, str):
                raise ValueError("cbor: non-text map key")
            _enc(out, k, depth + 1)
            _enc(out, v[k], depth + 1)
    elif isinstance(v, float):
        out.append(0xFB)
        out.extend(struct.pack(">d", v))
    else:
        raise ValueError("cbor: unsupported type")


def encode(value):
    out = bytearray()
    _enc(out, value, 0)
    return bytes(out)


def encoded_len(value):
    return len(encode(value))


class _Reader:
    def __init__(self, data):
        self.b = data
        self.p = 0
        self.n = len(data)

    def take(self, k):
        p = self.p
        if p + k > self.n:
            raise ValueError("cbor: truncated")
        self.p = p + k
        return self.b[p:p + k]

    def byte(self):
        p = self.p
        if p >= self.n:
            raise ValueError("cbor: truncated")
        self.p = p + 1
        return self.b[p]

    def arg(self, info):
        if info < 24:
            return info
        if info == 24:
            return self.byte()
        if info == 25:
            return struct.unpack(">H", self.take(2))[0]
        if info == 26:
            return struct.unpack(">I", self.take(4))[0]
        if info == 27:
            hi, lo = struct.unpack(">II", self.take(8))
            return (hi << 32) | lo
        raise ValueError("cbor: unsupported additional info")


def _dec(r, depth):
    if depth > MAX_DEPTH:
        raise ValueError("cbor: too deep")
    ib = r.byte()
    major = ib >> 5
    info = ib & 0x1F
    if major == 0:
        return r.arg(info)
    if major == 1:
        return -1 - r.arg(info)
    if major == 2:
        return bytes(r.take(r.arg(info)))
    if major == 3:
        try:
            return str(bytes(r.take(r.arg(info))), "utf-8")
        except UnicodeError:
            raise ValueError("cbor: bad utf-8")
    if major == 4:
        n = r.arg(info)
        if n > r.n - r.p:
            raise ValueError("cbor: truncated")
        return [_dec(r, depth + 1) for _ in range(n)]
    if major == 5:
        n = r.arg(info)
        if n > r.n - r.p:
            raise ValueError("cbor: truncated")
        d = {}
        for _ in range(n):
            k = _dec(r, depth + 1)
            if not isinstance(k, str):
                raise ValueError("cbor: non-text map key")
            if k in d:
                raise ValueError("cbor: duplicate key")
            d[k] = _dec(r, depth + 1)
        return d
    if major == 7:
        if info == 20:
            return False
        if info == 21:
            return True
        if info == 22:
            return None
        if info == 26:
            return struct.unpack(">f", r.take(4))[0]
        if info == 27:
            return struct.unpack(">d", r.take(8))[0]
        raise ValueError("cbor: unsupported simple value")
    raise ValueError("cbor: unsupported major type")


def decode(data):
    r = _Reader(data)
    v = _dec(r, 0)
    if r.p != r.n:
        raise ValueError("cbor: trailing bytes")
    return v
