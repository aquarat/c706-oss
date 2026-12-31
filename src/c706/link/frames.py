# SPDX-License-Identifier: GPL-3.0-or-later
"""Constants and frame layouts of the link protocol (docs/design/link-protocol.md).

Bulk chunk:  seq:u16 LE | flags:u8 | xfer:u8 | payload
TCP record:  chan:u8 | len:u16 LE | frame[len]
"""

import struct

PROTO = 0

SERVICE_UUID = "c7060001-f053-481f-9931-6e4d3f33ea11"
CTRL_UUID = "c7060002-f053-481f-9931-6e4d3f33ea11"
BULK_UUID = "c7060003-f053-481f-9931-6e4d3f33ea11"
STATUS_UUID = "c7060004-f053-481f-9931-6e4d3f33ea11"

TCP_PORT = 7060

CH_CTRL = 1
CH_BULK = 2
CH_STATUS = 3

CHUNK_HDR = 4
F_LAST = 0x01
F_ABORT = 0x02

MIN_FRAME = 160          # smallest frame the protocol works with
BLE_MAX_FRAME = 512      # ATT attribute value limit
TCP_MAX_FRAME = 4096
WIN_BLE = 16
WIN_TCP = 64
WIN_UP_BLE = 32          # route.put: chunks the client may send ahead of a device ack
WIN_UP_TCP = 64
CREDIT_WAIT_MS = 3000
TCP_IDLE_S = 300


def chunk(seq, flags, xfer, payload=b""):
    """One bulk chunk as bytes."""
    return struct.pack("<HBB", seq & 0xFFFF, flags, xfer) + bytes(payload)


def chunk_into(buf, seq, flags, xfer):
    """Write a chunk header into buf[0:4] (payload already at buf[4:])."""
    struct.pack_into("<HBB", buf, 0, seq & 0xFFFF, flags, xfer)


def parse_chunk(frame):
    """-> (seq, flags, xfer, payload memoryview); ValueError if short."""
    if len(frame) < CHUNK_HDR:
        raise ValueError("chunk too short")
    seq, flags, xfer = struct.unpack_from("<HBB", frame, 0)
    return seq, flags, xfer, memoryview(frame)[CHUNK_HDR:]


def record(chan, frame):
    """One TCP record as bytes."""
    n = len(frame)
    if n < 1 or n > 0xFFFF:
        raise ValueError("bad frame length")
    return struct.pack("<BH", chan, n) + bytes(frame)


class RecordParser:
    """Incremental TCP record parser: feed(bytes) -> [(chan, frame bytes)].
    Raises ValueError on a bad length or channel (the caller closes)."""

    def __init__(self, max_len=TCP_MAX_FRAME, chans=(CH_CTRL, CH_BULK, CH_STATUS)):
        self.buf = bytearray()
        self.max_len = max_len
        self.chans = chans

    def feed(self, data):
        self.buf.extend(data)
        out = []
        b = self.buf
        p = 0
        while len(b) - p >= 3:
            chan, n = struct.unpack_from("<BH", b, p)
            if chan not in self.chans or n < 1 or n > self.max_len:
                raise ValueError("bad record")
            if len(b) - p - 3 < n:
                break
            out.append((chan, bytes(b[p + 3:p + 3 + n])))
            p += 3 + n
        if p:
            self.buf = b[p:]
        return out
