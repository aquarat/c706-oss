# SPDX-License-Identifier: GPL-3.0-or-later
"""Tile payload encoding and decoding (format in docs/design/maps.md).

payload := u8 version | varint ngroups | group*
group   := u8 class | u8 kind | varint nfeat | varint nbytes | feature*
line    := varint npts | point*
area    := varint nrings | (varint npts | point*)*
point   := zigzag varint dx | zigzag varint dy   (cursor runs across a group)
labels  := kind 2 at class 255, last (tools/mappack/labels.py)
"""

KIND_LINE = 0
KIND_AREA = 1
KIND_POINT = 2
PAYLOAD_VERSION = 1


def zigzag(v):
    return v << 1 if v >= 0 else ((-v) << 1) - 1


def unzigzag(u):
    return (u >> 1) ^ -(u & 1)


def put_varint(out, v):
    if v < 0:
        raise ValueError("negative varint")
    while v >= 0x80:
        out.append((v & 0x7F) | 0x80)
        v >>= 7
    out.append(v)


def get_varint(buf, pos):
    v = 0
    shift = 0
    while True:
        if pos >= len(buf):
            raise ValueError("truncated varint")
        b = buf[pos]
        pos += 1
        v |= (b & 0x7F) << shift
        if not b & 0x80:
            return v, pos
        shift += 7
        if shift > 35:
            raise ValueError("varint too long")


def encode_group(cls, kind, features):
    """features: lines = list of point lists; areas = list of ring lists."""
    body = bytearray()
    cx = cy = 0
    n = 0
    for f in features:
        if kind == KIND_LINE:
            rings = [f]
            if len(f) < 2:
                continue
        else:
            rings = [r for r in f if len(r) >= 3]
            if not rings:
                continue
            put_varint(body, len(rings))
        for r in rings:
            put_varint(body, len(r))
            for x, y in r:
                put_varint(body, zigzag(x - cx))
                put_varint(body, zigzag(y - cy))
                cx = x
                cy = y
        n += 1
    if n == 0:
        return b""
    out = bytearray([cls, kind])
    put_varint(out, n)
    put_varint(out, len(body))
    return bytes(out + body)


def encode_tile(groups):
    """groups: list of (cls, kind, features), any order; empty groups are dropped.
    A KIND_POINT group's features are its encoded bytes (labels.encode_group)."""
    enc = []
    for cls, kind, feats in sorted(groups, key=lambda g: g[0]):
        g = feats if kind == KIND_POINT else encode_group(cls, kind, feats)
        if g:
            enc.append(g)
    if not enc:
        return b""
    out = bytearray([PAYLOAD_VERSION])
    put_varint(out, len(enc))
    for g in enc:
        out += g
    return bytes(out)


def decode_tile(buf):
    """-> list of (cls, kind, features) with absolute tile coordinates."""
    if not buf:
        return []
    if buf[0] != PAYLOAD_VERSION:
        raise ValueError("payload version %d" % buf[0])
    ng, pos = get_varint(buf, 1)
    groups = []
    for _ in range(ng):
        cls = buf[pos]
        kind = buf[pos + 1]
        nf, pos = get_varint(buf, pos + 2)
        nb, pos = get_varint(buf, pos)
        end = pos + nb
        feats = []
        if kind in (KIND_LINE, KIND_AREA):
            cx = cy = 0
            for _ in range(nf):
                if kind == KIND_AREA:
                    nr, pos = get_varint(buf, pos)
                else:
                    nr = 1
                rings = []
                for _ in range(nr):
                    npt, pos = get_varint(buf, pos)
                    ring = []
                    for _ in range(npt):
                        dx, pos = get_varint(buf, pos)
                        dy, pos = get_varint(buf, pos)
                        cx += unzigzag(dx)
                        cy += unzigzag(dy)
                        ring.append((cx, cy))
                    rings.append(ring)
                feats.append(rings[0] if kind == KIND_LINE else rings)
            if pos != end:
                raise ValueError("group length mismatch")
        elif kind == KIND_POINT:
            import labels
            feats = labels.decode_group(buf[pos:end], nf)
        pos = end
        groups.append((cls, kind, feats))
    if pos != len(buf):
        raise ValueError("trailing bytes in payload")
    return groups
