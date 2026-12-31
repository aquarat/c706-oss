# SPDX-License-Identifier: GPL-3.0-or-later
"""Airoha AG3352 assistance frames: PAIR590 (reference UTC), PAIR471 (host EPO)
and the selection of a valid GPS EPO set from the vendor's A-GNSS archive.

Ported from c606-oss main/gps_aid_protocol.c and main/epo.c
(GPL-3.0-or-later, c606-oss authors), modified for the C706 MicroPython
firmware. Formats: c606-oss docs/AGNSS.md; Quectel LC26G/LC76G/LC86G AGNSS
Application Note v1.1 (same AG3352 platform).

Archive (167,912 bytes observed): byte 0 = 6 members, six entries of a
28-byte NUL-terminated name + u32 size from byte 1, version 1 at 216, magic
0xAA555AA5 at 220, data from 224: EPO_BDS_3.DAT, then EPO_GPS_3_1..5.DAT,
each GPS file 12 sets of 32 x 72-byte records. Record: bytes 0..2 hours since
the GPS epoch, byte 3 satellite 1..32, last u32 = XOR of the 17 before it.
A set is valid for 6 h from its start; never use one within 2 min of expiry.

The vendor firmware also uploads binary 0x4B0/0x4B1/0x4B2 packets; their
layout is not documented anywhere we have, so only the NMEA-style PAIR471
path (verified by c606-oss on a C606) is implemented.
"""

from c706.devices import timeutil

RECORD = 72
GPS_RECORDS = 32
SET_SIZE = RECORD * GPS_RECORDS
GPS_EPOCH = 315964800          # 1980-01-06 00:00:00 UTC
MIN_UTC = 1704067200           # 2024-01-01: anything earlier is not a synced clock
MAGIC = 0xAA555AA5


def _le32(b, i):
    return b[i] | (b[i + 1] << 8) | (b[i + 2] << 16) | (b[i + 3] << 24)


def nmea_checksum(body):
    """XOR of the bytes between '$' and '*' (body given without them)."""
    x = 0
    for c in body:
        x ^= c
    return x


def pair_frame(body):
    """bytes body (without '$') -> b'$<body>*CS\\r\\n'."""
    if isinstance(body, str):
        body = body.encode()
    return b"$" + body + ("*%02X\r\n" % nmea_checksum(body)).encode()


def time_frame(utc):
    """PAIR590 reference UTC frame, or None for times before 1980."""
    if utc is None or utc < 315532800:
        return None
    y, mo, d, h, mi, s = timeutil.civil_from_unix(utc)
    return pair_frame("PAIR590,%d,%d,%d,%d,%d,%d" % (y, mo, d, h, mi, s))


def record_valid(rec):
    if rec is None or len(rec) < RECORD or rec[3] < 1 or rec[3] > 32:
        return False
    x = 0
    for i in range(17):
        x ^= _le32(rec, i * 4)
    return x == _le32(rec, 68)


def record_frame(rec):
    """PAIR471 host EPO frame for one 72-byte GPS record (words in hex), or None."""
    if not record_valid(rec):
        return None
    parts = ["PAIR471,0,%X" % rec[3]]
    for w in range(18):
        parts.append("%X" % _le32(rec, w * 4))
    return pair_frame(",".join(parts))


def _name(entry):
    end = -1
    for i in range(28):
        if entry[i] == 0:
            end = i
            break
    if end < 0:
        return None
    try:
        return bytes(entry[:end]).decode()
    except UnicodeError:
        return None


def epo_path(root):
    """<root>/c706/gnss/epo.bin: the vendor archive the GNSS task loads at start
    (copied there over USB or by a download), or None without storage."""
    if not root:
        return None
    return root.rstrip("/") + "/c706/gnss/epo.bin"


def select_gps(archive, utc):
    """(status, set, expires): status 1 = set found, 0 = none valid now, -1 = malformed."""
    out = []
    for _ in select_gps_steps(archive, utc, out):
        pass
    return out[0]


def select_gps_steps(archive, utc, out):
    """select_gps as a generator: yields after each 6-hour GPS set it checks
    (60 in the vendor archive) so an asyncio task can let others run between
    them; appends (status, set, expires) to out when done."""
    size = len(archive) if archive is not None else 0
    if size < 224 or archive[0] != 6 or _le32(archive, 216) != 1 or _le32(archive, 220) != MAGIC:
        out.append((-1, None, 0))
        return
    archive = memoryview(archive)
    offset = 224
    sel = None
    sel_start = 0
    sel_end = 0
    seen = 0
    bad = (-1, None, 0)
    for f in range(6):
        e = 1 + f * 32
        name = _name(archive[e:e + 28])
        if name is None:
            out.append(bad)
            return
        length = _le32(archive, e + 28)
        if not length or length > size - offset:
            out.append(bad)
            return
        if f == 0:
            if name != "EPO_BDS_3.DAT":
                out.append(bad)
                return
        else:
            if name != "EPO_GPS_3_%d.DAT" % f or length != 12 * SET_SIZE:
                out.append(bad)
                return
            for s in range(0, length, SET_SIZE):
                base = offset + s
                hour = _le32(archive, base) & 0xFFFFFF
                sats = 0
                for sv in range(32):
                    r = base + sv * RECORD
                    rec = archive[r:r + RECORD]
                    if not record_valid(rec) or (_le32(rec, 0) & 0xFFFFFF) != hour:
                        out.append(bad)
                        return
                    bit = 1 << (rec[3] - 1)
                    if sats & bit:
                        out.append(bad)
                        return
                    sats |= bit
                start = GPS_EPOCH + hour * 3600
                end = start + 6 * 3600
                if start <= utc and utc + 120 < end and (sel is None or start > sel_start):
                    sel = base
                    sel_start = start
                    sel_end = end
                yield
            seen += 1
        offset += length
    if offset != size or seen != 5:
        out.append(bad)
    elif sel is None:
        out.append((0, None, 0))
    else:
        out.append((1, bytes(archive[sel:sel + SET_SIZE]), sel_end))
