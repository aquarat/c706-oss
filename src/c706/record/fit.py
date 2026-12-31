# SPDX-License-Identifier: GPL-3.0-or-later
"""Minimal Garmin FIT encoder and a scanner for repairing cut-off files.

Ported from c606-oss main/fit.c and fit.h (GPL-3.0-or-later, c606-oss
authors): protocol 2.0, little-endian, normal headers only (no compressed
timestamps, no developer fields), definitions written on first use of a
local message number and again when the number is rebound, nibble-table
CRC. Changes: the writer buffers in RAM and appends to the file on
flush(), so the file on the medium is always "header + whole messages" up
to the last flush; a message is packed whole before any byte of it is
buffered; scan() walks such a file to its last complete message; Salvage
reads a cut-off or damaged file in pieces and goes on past a damaged region
(the ride repair, record.recorder.recover()); Check / check() read a
finished file back, in steps or at once. The readers step over developer fields (the writer never
makes them; a file merged from parts may carry them, c706.record.merge).
"""

import struct

from c706 import compat
from c706.compat import const

HEADER_SIZE = const(14)
PROTOCOL_VER = const(0x20)      # 2.0
PROFILE_VER = const(2132)       # 21.32
EPOCH_UNIX = const(631065600)   # 1989-12-31T00:00:00Z

# base types
ENUM = const(0x00)
SINT8 = const(0x01)
UINT8 = const(0x02)
SINT16 = const(0x83)
UINT16 = const(0x84)
SINT32 = const(0x85)
UINT32 = const(0x86)
STRING = const(0x07)
UINT8Z = const(0x0A)
UINT16Z = const(0x8B)
UINT32Z = const(0x8C)

_BASE = {
    # type: (struct code, size, invalid)
    ENUM: ("B", 1, 0xFF),
    SINT8: ("b", 1, 0x7F),
    UINT8: ("B", 1, 0xFF),
    SINT16: ("h", 2, 0x7FFF),
    UINT16: ("H", 2, 0xFFFF),
    SINT32: ("i", 4, 0x7FFFFFFF),
    UINT32: ("I", 4, 0xFFFFFFFF),
    STRING: ("s", 1, 0),
    UINT8Z: ("B", 1, 0),
    UINT16Z: ("H", 2, 0),
    UINT32Z: ("I", 4, 0),
}

_CRC_TAB = (0x0000, 0xCC01, 0xD801, 0x1400, 0xF001, 0x3C00, 0x2800, 0xE401,
            0xA001, 0x6C00, 0x7800, 0xB401, 0x5000, 0x9C01, 0x8801, 0x4400)


try:
    from c7rt import crc16_fit as _crc_c      # C on the device (firmware/cmodules)
except ImportError:
    _crc_c = None


def crc16(crc, data, start=0, end=None):
    """FIT CRC-16 (reflected 0x8005, nibble table) of data[start:end]
    (c7rt.crc16_fit when the firmware has it, else Python)."""
    if end is None:
        end = len(data)
    if _crc_c is not None:
        if start == 0 and end == len(data):
            return _crc_c(crc, data)
        return _crc_c(crc, memoryview(data)[start:end])
    tab = _CRC_TAB
    for i in range(start, end):
        b = data[i]
        t = tab[crc & 0xF]
        crc = ((crc >> 4) & 0x0FFF) ^ t ^ tab[b & 0xF]
        t = tab[crc & 0xF]
        crc = ((crc >> 4) & 0x0FFF) ^ t ^ tab[(b >> 4) & 0xF]
    return crc


_ZEROS = bytes(256)


def crc_zeros(crc, n):
    """`crc` carried on over n zero bytes."""
    z = _ZEROS
    while n >= 256:
        crc = crc16(crc, z)
        n -= 256
    if n:
        crc = crc16(crc, z, 0, n)
    return crc


def header(data_size):
    h = bytearray(HEADER_SIZE)
    h[0] = HEADER_SIZE
    h[1] = PROTOCOL_VER
    struct.pack_into("<HI", h, 2, PROFILE_VER, data_size)
    h[8:12] = b".FIT"
    struct.pack_into("<H", h, 12, crc16(0, h, 0, 12))
    return h


def ts(unix_s):
    """FIT timestamp from UTC seconds since 1970."""
    return int(unix_s) - EPOCH_UNIX


# the largest semicircle value a field can hold: 2**31 - 1 is sint32's
# "invalid", and 180 degrees east is 2**31
SEMI_MAX = 2147483646


def semicircles(deg):
    """FIT semicircles (2**31 per 180 degrees) of a position in degrees,
    rounded to the nearest.

    The whole degrees are converted in integers and only the fraction as a
    float, so MicroPython's single-precision floats add no error of their
    own (the one product used to be rounded to 128 semicircles, 1.2 m, at a
    longitude beyond 90 degrees: fable review 261230 ride-5). What is left
    is the float's own step in degrees (0.4 m at 52 degrees, 1.7 m at 180):
    where the position is known in 1e-7 degrees use semicircles_e7()."""
    if deg is None:
        return None
    neg = deg < 0
    if neg:
        deg = -deg
    i = int(deg)
    q = (i << 31) // 180
    r = (i << 31) - q * 180
    v = q + int((deg - i) * 11930464.711111 + r / 180.0 + 0.5)
    if v > SEMI_MAX:
        v = SEMI_MAX
    return -v if neg else v


def semicircles_e7(e7):
    """FIT semicircles of a position in 1e-7 degrees (an int), rounded to
    the nearest, in integers only: 2**31 / (180 * 1e7) is 2**22 / 3515625."""
    if e7 is None:
        return None
    neg = e7 < 0
    if neg:
        e7 = -e7
    v = ((e7 << 22) + 1757812) // 3515625
    if v > SEMI_MAX:
        v = SEMI_MAX
    return -v if neg else v


class Mesg:
    """A message type: global number and (field number, size, base type) list.

    A field whose size is a multiple of its base size is an array; pass a
    sequence for it. A STRING field takes str or bytes, zero padded.
    """

    def __init__(self, global_num, fields):
        self.global_num = global_num
        self.fields = fields
        fmt = "<"
        self._kinds = []     # per field: (count, invalid, is_string)
        size = 0
        for num, fsize, ftype in fields:
            code, bsize, inv = _BASE[ftype]
            if ftype == STRING:
                fmt += "%ds" % fsize
                self._kinds.append((0, inv, True))
            else:
                n = fsize // bsize
                fmt += ("%d%s" % (n, code)) if n > 1 else code
                self._kinds.append((n, inv, False))
            size += fsize
        self.fmt = fmt
        self.size = size
        d = bytearray(5 + 3 * len(fields))
        d[0] = 0          # reserved
        d[1] = 0          # little-endian
        struct.pack_into("<HB", d, 2, global_num, len(fields))
        i = 5
        for num, fsize, ftype in fields:
            d[i] = num
            d[i + 1] = fsize
            d[i + 2] = ftype
            i += 3
        self.definition = bytes(d)
        self._buf = bytearray(size)

    def index(self, num):
        for i in range(len(self.fields)):
            if self.fields[i][0] == num:
                return i
        return -1

    def pack(self, values):
        """bytes of a data message body; None values become the invalid value."""
        args = []
        k = self._kinds
        for i in range(len(k)):
            n, inv, is_str = k[i]
            v = values[i]
            if is_str:
                if v is None:
                    v = b""
                elif isinstance(v, str):
                    v = v.encode()
                args.append(v)
            elif n > 1:
                for j in range(n):
                    x = v[j] if v is not None and j < len(v) else None
                    args.append(inv if x is None else int(x))
            else:
                args.append(inv if v is None else int(v))
        struct.pack_into(self.fmt, self._buf, 0, *args)
        return self._buf


class Writer:
    """FIT file writer. Messages go to a RAM buffer; flush() appends them."""

    def __init__(self, path):
        self.path = path
        self.f = open(path, "wb")
        self.crc = 0
        self.data_size = 0
        self._local = [None] * 16
        self._buf = bytearray()
        try:
            self.f.write(header(0))
            self._size = HEADER_SIZE      # bytes on the medium after the last good write
            compat.fsync(self.f)
        except OSError:
            # a full volume opens the file and refuses the header: no handle
            # and no empty file is left behind (reliability review R8)
            f = self.f
            self.f = None
            try:
                f.close()
            except OSError:
                pass
            compat.remove(path)
            raise

    def write(self, local, mesg, values):
        """Add one message (with its definition when the local number is new
        or rebound). The body is packed before anything is added, and a
        failure while adding takes back what was added: a message is in the
        buffer whole or not at all, so an exception here (an allocation
        failure, a value of the wrong type) loses that one message and never
        shifts the rest of the file (reliability review R5, external review
        02a)."""
        if self.f is None:
            raise OSError("fit file closed")
        body = mesg.pack(values)
        buf = self._buf
        n = len(buf)
        new = self._local[local] is not mesg
        try:
            if new:
                buf.append(0x40 | local)
                buf.extend(mesg.definition)
            buf.append(local)
            buf.extend(body)
            crc = crc16(self.crc, buf, n)
        except Exception:
            buf[n:] = b""
            raise
        self.crc = crc
        self.data_size += len(buf) - n
        if new:
            self._local[local] = mesg

    def pending(self):
        return len(self._buf)

    def patch(self, off, old, new):
        """Change bytes of a message that was already added: `new` in the
        place of `old` (the same length) at file offset `off`, on the medium
        or still in the buffer, and the CRC with them.

        Used for the ride's type, which a sensor or the rider can set after
        the file's head was written (c706.record.recorder). The file is
        still open and unfinished, as when close() writes the header over
        its placeholder. The CRC needs no reading back: the FIT CRC starts
        at 0 and has no final XOR, so it is linear, and the CRC of the
        changed file is the old one XOR the CRC of the difference (zeros
        but for old XOR new). OSError passes through; the file position is
        then back at the end and the CRC is unchanged."""
        if self.f is None:
            raise OSError("fit file closed")
        n = len(new)
        end = off + n
        if len(old) != n or off < HEADER_SIZE or end > HEADER_SIZE + self.data_size:
            raise ValueError("fit patch range")
        if end <= self._size:
            try:
                self.f.seek(off)
                self.f.write(new)
            finally:
                self.f.seek(self._size)
        elif off >= self._size:
            i = off - self._size
            self._buf[i:i + n] = new
        else:
            raise ValueError("fit patch range")
        d = bytearray(n)
        for i in range(n):
            d[i] = old[i] ^ new[i]
        self.crc ^= crc_zeros(crc16(0, d), HEADER_SIZE + self.data_size - end)

    def flush(self, sync=True):
        """Append the buffered messages. On a write error (eMMC full, I/O
        error) the messages stay in the buffer for the next flush and the
        file position goes back to the end of the last good write, so a
        partial write is overwritten by the retry; the error is raised."""
        if self.f is None:
            return
        if self._buf:
            try:
                self.f.write(self._buf)
            except OSError:
                try:
                    self.f.seek(self._size)
                except (OSError, AttributeError, ValueError):
                    pass
                raise
            self._size += len(self._buf)
            self._buf = bytearray()
        if sync:
            compat.fsync(self.f)
        else:
            self.f.flush()

    def close(self):
        if self.f is None:
            return
        self.flush(False)
        self.f.write(struct.pack("<H", self.crc))
        self.f.seek(0)
        self.f.write(header(self.data_size))
        compat.fsync(self.f)
        self.f.close()
        self.f = None

    def abort(self):
        """Close without finishing (leaves a file recover() can repair)."""
        if self.f is not None:
            try:
                self.flush(True)
            finally:
                self.f.close()
                self.f = None


# ---- scanning (repair) ------------------------------------------------------

def _unpack_fields(defn, data, pos):
    """dict field num -> value (None for invalid) of one data message."""
    out = {}
    for num, size, btype, arch in defn:
        code, bsize, inv = _BASE.get(btype & 0x9F, ("B", 1, 0xFF))
        if btype == STRING or size != bsize:
            out[num] = None
            pos += size
            continue
        fmt = (">" if arch else "<") + code
        v = struct.unpack_from(fmt, data, pos)[0]
        out[num] = None if v == inv else v
        pos += size
    return out


def find_message(b, global_num):
    """Fields {num: value} of the last message `global_num` in `b`, a tail of
    one of our FIT files (little-endian, no developer fields), or None.

    Our writer puts a message's definition right before its first data
    message when the local number is rebound, which is how the session (18)
    and activity (34) messages at the end of a ride are written: the
    definition header (0x4L, 0, 0, global number) is searched from the end
    and the data message after it must carry the same local number and fit
    in `b`. Arrays and strings read as None."""
    pat = bytes((0, 0, global_num & 0xFF, global_num >> 8))
    end = len(b)
    while True:
        i = b.rfind(pat, 0, end)
        if i < 1:
            return None
        p = i - 1
        if b[p] & 0xF0 == 0x40:
            r = _message_at(b, p)
            if r is not None:
                return r
        end = i + len(pat) - 1


# A file that holds less than its ride says so itself: one message with a
# manufacturer-specific number (FIT keeps 0xFF00..0xFFFE for those; readers
# skip what they do not know) before the session message, written only then
# (c706.record.recorder, decision 261230-121500-120). Fields: 253 timestamp,
# 0 records in the file, 1 seconds the ride recorded, 2 failed writes,
# 3 SAVE_MAGIC.
MESG_SAVE_NOTE = const(0xFF06)
SAVE_MAGIC = const(0xC706F170)


def save_note(tail):
    """(records in the file, seconds recorded) from the save note in `tail`
    (the last bytes of a FIT file of ours), or None: the file holds its
    whole ride, or says nothing about it."""
    f = find_message(tail, MESG_SAVE_NOTE)
    if f is None or f.get(3) != SAVE_MAGIC:
        return None
    n = f.get(0)
    t = f.get(1)
    if n is None or t is None:
        return None
    return n, t


def _message_at(b, p):
    local = b[p] & 0x0F
    if p + 6 > len(b):
        return None
    nf = b[p + 5]
    q = p + 6
    if q + 3 * nf + 1 > len(b):
        return None
    fields = []
    for k in range(nf):
        fields.append((b[q], b[q + 1], b[q + 2], 0))
        q += 3
    size = 0
    for f in fields:
        size += f[1]
    if b[q] != local or q + 1 + size > len(b):
        return None
    return _unpack_fields(fields, b, q + 1)


def mesg_def(mesg):
    """scan() definition entry of one of our Mesg types (for `defs`)."""
    fields = [(num, size, btype, 0) for num, size, btype in mesg.fields]
    return (mesg.global_num, fields, mesg.size)


def scan(data, on_message=None, defs=None, raw=False):
    """Walk the messages of a FIT file held in `data` (bytes).

    Calls on_message(global_num, fields_dict) for each complete data message
    and returns the offset just past the last complete message. Stops at the
    first truncated or malformed message (a power cut mid-write).

    With `defs` (local number -> mesg_def(), the definitions in force), `data`
    is a tail of a file without a header (repair from a checkpoint).

    raw=True calls on_message(global_num, data, offset of the message body,
    field list) instead, without unpacking: for readers that decode a few
    fields of many records (c706.record.series). The field list object stays
    the same while its definition is in force, so it can key a cache.
    """
    if defs is not None:
        hsize = 0
        end = len(data)
    else:
        if len(data) < HEADER_SIZE or data[8:12] != b".FIT":
            return 0
        hsize = data[0]
        end = len(data)
        declared = struct.unpack_from("<I", data, 4)[0]
        if declared and hsize + declared + 2 <= end:
            end = hsize + declared
        defs = {}
    pos = hsize
    good = pos
    while pos < end:
        h = data[pos]
        if h & 0x80:
            break        # compressed timestamp header: never written by us
        local = h & 0x0F
        if h & 0x40:
            if pos + 6 > end:
                break
            arch = data[pos + 2]
            gnum = struct.unpack_from(">H" if arch else "<H", data, pos + 3)[0]
            nf = data[pos + 5]
            p = pos + 6
            if p + 3 * nf > end:
                break
            fields = []
            for i in range(nf):
                fields.append((data[p], data[p + 1], data[p + 2], arch))
                p += 3
            if h & 0x20:
                if p + 1 > end:
                    break
                nd = data[p]
                p += 1 + 3 * nd
                if p > end:
                    break
                devsize = 0
                for i in range(nd):
                    devsize += data[p - 3 * nd + 3 * i + 1]
            else:
                devsize = 0
            defs[local] = (gnum, fields, sum(f[1] for f in fields) + devsize)
            pos = p
            good = pos
        else:
            d = defs.get(local)
            if d is None:
                break
            gnum, fields, size = d
            if pos + 1 + size > end:
                break
            if on_message is not None:
                if raw:
                    on_message(gnum, data, pos + 1, fields)
                else:
                    on_message(gnum, _unpack_fields(fields, data, pos + 1))
            pos += 1 + size
            good = pos
    return good


# ---- salvage (repair of a cut-off or damaged file) ---------------------------------

SALVAGE_CHAIN = const(4)        # messages in a row that must agree before a resync is taken
SALVAGE_BACK_S = const(60)      # a timestamp may be this much before the one before it
SALVAGE_AHEAD_S = const(604800) # ... and this much after it (7 days)
SALVAGE_TS_MIN = const(315532800)   # 2000-01-01 minus a day, as a FIT timestamp
_S_BAD = const(0)
_S_CUT = const(1)


class Salvage:
    """Reads the messages of one of this firmware's ride files from the open
    file `f` (`size` bytes), in pieces of `block` bytes, and goes on past a
    damaged region where the messages can be found again (decision
    261230-164500-154). Used by the ride repair (c706.record.recorder).

    next() -> (local number, definition, buffer, offset of the body) for
    the next data message, or None at the end. The definition is (global
    number, body size, offset of the timestamp field or -1, definition
    bytes as in the file without their header byte, scan() field list); the
    body is buffer[offset:offset + size] and is valid until the next call.

    What counts as a message: a normal header (no compressed timestamp, no
    developer fields), a definition whose fields have known base types and
    whole sizes, a data message under a definition. A timestamp (field
    253) must be at most SALVAGE_BACK_S before and SALVAGE_AHEAD_S after the
    one before it, and after the file's head (the messages before the first
    event, record, lap or session) every data message must carry one: the
    recorder writes nothing else. Where that fails the reader searches
    forward, byte by byte, for SALVAGE_CHAIN such messages in a row (fewer
    when they end exactly at the end of the data) whose times continue from
    the last good message, with every record a later second than the record
    before, and goes on there. The message right before such a place is
    left out too: the damage may have begun inside it. `assume` (local number ->
    definition, see definition()) gives the layouts this firmware writes,
    for a local number whose definition was in the damaged region.

    After the end: `skipped` bytes passed over inside the file, `resyncs`
    times the search found the messages again, `tail` bytes at the end that
    no message was found in, `header_ok`. Damage inside a message body that
    leaves its neighbours readable cannot be seen (FIT has no check per
    message): such a message is returned as it is."""

    def __init__(self, f, size, assume=None, block=4096):
        self.f = f
        self.block = block
        self.assume = assume or {}
        self.defs = [None] * 16
        self.buf = bytearray(2 * block)
        self.n = 0                # bytes of buf in use
        self.pos = 0              # the next message starts at buf[pos]
        self.base = 0             # file offset of buf[0]
        self.skipped = 0
        self.resyncs = 0
        self.tail = 0
        self.last_ts = None
        self._head = True
        self._adv = 0             # bytes of the message the last next() returned
        self._nx = None           # the message after it, already read
        self.end = size
        self._off = 0             # file offset of the next byte to read
        self.header_ok = False
        if self._fill(HEADER_SIZE):
            b = self.buf
            if b[0] == HEADER_SIZE and b[8:12] == b".FIT":
                self.header_ok = True
                self.pos = HEADER_SIZE
                declared = struct.unpack_from("<I", b, 4)[0]
                if declared and HEADER_SIZE + declared + 2 <= size:
                    self.end = HEADER_SIZE + declared

    def _fill(self, need):
        """Make buf[pos:pos + need] available. False: the data ends first."""
        have = self.n - self.pos
        if have >= need:
            return True
        if self._off >= self.end:
            return False
        b = self.buf
        if self.pos:
            if have:
                b[0:have] = b[self.pos:self.n]
            self.base += self.pos
            self.pos = 0
            self.n = have
        if len(b) < need:
            b.extend(bytearray(need + self.block - len(b)))
        mv = memoryview(b)
        while self.n < need and self._off < self.end:
            want = len(b) - self.n
            left = self.end - self._off
            k = self.f.readinto(mv[self.n:self.n + (want if want < left else left)])
            if not k:
                self.end = self._off      # shorter than its size says
                break
            self.n += k
            self._off += k
        return self.n >= need

    def _msg(self, o, defs):
        """The message at buf[pos + o] under `defs`: (length, local number,
        definition, timestamp) for a data message, (length, local number,
        None, new definition) for a definition, _S_CUT when the data ends
        inside it, _S_BAD when it is not a message."""
        if not self._fill(o + 1):
            return _S_CUT
        b = self.buf
        h = b[self.pos + o]
        if h & 0xB0:
            return _S_BAD
        local = h & 0x0F
        if h & 0x40:
            if not self._fill(o + 6):
                return _S_CUT
            p = self.pos + o
            nf = b[p + 5]
            if b[p + 1] or b[p + 2] or not nf:
                return _S_BAD
            n = 6 + 3 * nf
            if not self._fill(o + n):
                return _S_CUT
            p = self.pos + o
            size = 0
            tsoff = -1
            fields = []
            q = p + 6
            for j in range(nf):
                fs = b[q + 1]
                bt = b[q + 2]
                base = _BASE.get(bt)
                if base is None or not fs or fs % base[1]:
                    return _S_BAD
                if b[q] == 253 and fs == 4 and tsoff < 0:
                    tsoff = size
                fields.append((b[q], fs, bt, 0))
                size += fs
                q += 3
            return (n, local, None, (b[p + 3] | (b[p + 4] << 8), size, tsoff,
                                     bytes(b[p + 1:p + n]), fields))
        d = defs[local]
        if d is None:
            return _S_BAD
        if not self._fill(o + 1 + d[1]):
            return _S_CUT
        t = None
        if d[2] >= 0:
            t = struct.unpack_from("<I", b, self.pos + o + 1 + d[2])[0]
        return (1 + d[1], local, d, t)

    def _try(self, base):
        """True when the messages from buf[pos] on, read under `base`, are
        a run that can be taken as the file going on."""
        defs = list(base)
        prev = self.last_ts
        first = None
        rec = None                # the time of the last record of the run
        o = 0
        n = 0
        while True:
            m = self._msg(o, defs)
            if m is _S_BAD:
                return False
            if m is _S_CUT:
                # the data ends: fewer messages will do when the last one
                # ends exactly there and the run continues the file's times
                if not n or self.last_ts is None or self.base + self.pos + o != self.end:
                    return False
                break
            d = m[2]
            if d is None:
                defs[m[1]] = m[3]
                o += m[0]
                continue
            t = m[3]
            if t is None or t < SALVAGE_TS_MIN or t == 0xFFFFFFFF:
                return False
            if prev is not None and not (-SALVAGE_BACK_S <= t - prev <= SALVAGE_AHEAD_S):
                return False
            if d[0] == 20:
                if rec is not None and t <= rec:
                    return False      # every record has a later second than the one before
                rec = t
            if first is None:
                first = t
            prev = t
            n += 1
            o += m[0]
            if n >= SALVAGE_CHAIN:
                if self.last_ts is None and t <= first:
                    return False      # no time to follow, and none passing in the run
                break
        self.defs = base
        self._head = False
        return True

    def _resync(self):
        """Search forward from buf[pos] for the next run of messages. False
        when there is none before the end."""
        start = self.base + self.pos
        assume = self.assume
        kn = self.defs            # with the firmware's own layouts where none is known
        for loc in assume:
            if kn[loc] is None:
                if kn is self.defs:
                    kn = list(kn)
                kn[loc] = assume[loc]
        while self._fill(2):
            h = self.buf[self.pos]
            if not h & 0xB0:
                if h & 0x40:
                    if self._try(kn):
                        break
                else:
                    d = kn[h]
                    if d is not None and d[2] >= 0:
                        if self._try(kn):
                            break
                        a = assume.get(h)
                        if a is not None and a[3] != d[3]:
                            # the definition itself may be what was damaged
                            base = list(kn)
                            base[h] = a
                            if self._try(base):
                                break
            self.pos += 1
        else:
            self.tail = self.end - start
            self.pos = self.n
            return False
        self.skipped += self.base + self.pos - start
        self.resyncs += 1
        return True

    def _data(self, o, last, head):
        """Step over the definitions at buf[pos + o] (they come into force)
        and read the data message after them. -> (its offset from pos, the
        message as _msg() gives it, or _S_BAD / _S_CUT). `last`: the
        timestamp before it; `head`: the file's head has not ended."""
        defs = self.defs
        while True:
            m = self._msg(o, defs)
            if m is _S_CUT or m is _S_BAD:
                return o, m
            d = m[2]
            if d is None:
                defs[m[1]] = m[3]
                o += m[0]
                continue
            if d[2] < 0:
                return o, (m if head else _S_BAD)
            t = m[3]
            if t < SALVAGE_TS_MIN or t == 0xFFFFFFFF or last is not None and \
                    not (-SALVAGE_BACK_S <= t - last <= SALVAGE_AHEAD_S):
                return o, _S_BAD
            return o, m

    def next(self):
        self.pos += self._adv
        self._adv = 0
        while self.pos < self.n or self._off < self.end:
            m = self._nx
            self._nx = None
            if m is None:
                o, m = self._data(0, self.last_ts, self._head)
                self.pos += o
            if m is _S_CUT:
                self.tail = self.end - (self.base + self.pos)
                self.pos = self.n
                return None
            if m is not _S_BAD:
                d = m[2]
                last = m[3] if d[2] >= 0 else self.last_ts
                head = self._head and not 18 <= d[0] <= 21
                o, nx = self._data(m[0], last, head)
                if nx is not _S_BAD:
                    # the message, and what follows it is one too (or the
                    # file ends here)
                    self.last_ts = last
                    self._head = head
                    self._adv = o
                    if nx is not _S_CUT:
                        self._nx = nx
                    return (m[1], d, self.buf, self.pos + 1)
                # what follows is not a message: the damage may have begun
                # inside this one (nothing in it says so), so it is left out,
                # unless nothing readable comes after it at all: then it is
                # the last message before a torn end, as a power cut leaves
                p = self.pos + 1
                keep = bytes(self.buf[p:p + d[1]])
                self.pos += o
                if self._resync():
                    self.skipped += m[0]
                    continue
                self._adv = 0
                self.last_ts = last
                return (m[1], d, keep, 0)
            if not self._resync():
                return None
        return None


def definition(mesg):
    """Salvage definition of one of our Mesg types (for `assume`)."""
    size = 0
    tsoff = -1
    fields = []
    for num, fsize, btype in mesg.fields:
        if num == 253 and fsize == 4 and tsoff < 0:
            tsoff = size
        fields.append((num, fsize, btype, 0))
        size += fsize
    return (mesg.global_num, size, tsoff, mesg.definition, fields)


class Check:
    """Reads a finished FIT file back from storage in steps and checks that
    it is whole: the header and its CRC, the declared size against the
    file's, every message from the first to the last byte of the data (each
    data message under a definition, the last one ending exactly at the end)
    and the file CRC. step() reads one `block` and returns True while work is
    left; then `records` and `sessions` are the numbers of record (20) and
    session (18) messages. step() raises ValueError (its text says what is
    wrong) for a file an independent reader would refuse; OSError passes
    through. The file is closed when the check ends either way.

    Data messages are stepped over by their size, so the cost is one pass
    and no large allocation. Definitions with developer fields are accepted
    (a merged file may carry them, c706.record.merge); compressed-timestamp
    headers and big-endian definitions are not: this firmware writes
    neither."""

    def __init__(self, path, block=4096):
        self.size = compat.file_size(path)
        self.block = block
        self.records = 0
        self.sessions = 0
        self.done = False
        self.f = open(path, "rb")
        try:
            h = self.f.read(HEADER_SIZE)
            if len(h) < HEADER_SIZE or h[0] != HEADER_SIZE or h[8:12] != b".FIT":
                raise ValueError("fit header")
            if struct.unpack_from("<H", h, 12)[0] != crc16(0, h, 0, 12):
                raise ValueError("fit header crc")
            self.left = struct.unpack_from("<I", h, 4)[0]
            if self.size is not None and self.size != HEADER_SIZE + self.left + 2:
                raise ValueError("fit size")
        except Exception:
            self.close()
            raise
        self.total = self.left
        self._sizes = [-1] * 16
        self._gnums = [0] * 16
        self._buf = bytearray(block)
        self._crc = 0
        self._skip = 0            # bytes of a data message that continue in the next piece
        self._carry = b""         # the start of a definition cut by the end of a piece

    def progress(self):
        """0..1: the part of the file that has been read."""
        if self.done or not self.total:
            return 1.0
        return (self.total - self.left) / self.total

    def close(self):
        f = self.f
        self.f = None
        if f is not None:
            try:
                f.close()
            except OSError:
                pass

    def step(self):
        if self.done:
            return False
        try:
            if self.left > 0:
                self._piece()
                return True
            if self._skip or self._carry:
                raise ValueError("fit message cut off")
            t = self.f.read(2)
            if len(t) < 2 or (t[0] | (t[1] << 8)) != self._crc:
                raise ValueError("fit crc")
        except Exception:
            self.done = True
            self.close()
            raise
        self.done = True
        self.close()
        return False

    def _piece(self):
        block = self.block
        left = self.left
        mv = memoryview(self._buf)
        k = self.f.readinto(mv[:block if left > block else left])
        if not k:
            raise ValueError("fit truncated")
        self._crc = crc16(self._crc, mv[:k])
        self.left = left - k
        skip = self._skip
        if skip >= k:
            self._skip = skip - k
            return
        if self._carry:
            d = self._carry + bytes(mv[:k])
            self._carry = b""
        else:
            d = mv[:k]
        sizes = self._sizes
        gnums = self._gnums
        m = len(d)
        i = skip
        self._skip = 0
        while i < m:
            hb = d[i]
            if hb & 0x40:
                if hb & 0x90:
                    raise ValueError("fit message header")
                if i + 6 > m:
                    self._carry = bytes(d[i:m])
                    return
                nf = d[i + 5]
                e = i + 6 + 3 * nf
                nd = 0
                if hb & 0x20:                    # developer fields: a count, then 3 bytes each
                    if e + 1 > m:
                        self._carry = bytes(d[i:m])
                        return
                    nd = d[e]
                    e += 1 + 3 * nd
                if e > m:
                    self._carry = bytes(d[i:m])
                    return
                if d[i + 2]:
                    raise ValueError("fit byte order")
                sz = 0
                for j in range(nf):
                    sz += d[i + 7 + 3 * j]
                for j in range(nd):
                    sz += d[e - 3 * nd + 3 * j + 1]
                sizes[hb & 0x0F] = sz
                gnums[hb & 0x0F] = d[i + 3] | (d[i + 4] << 8)
                i = e
            else:
                if hb & 0xB0:
                    raise ValueError("fit message header")
                sz = sizes[hb]
                if sz < 0:
                    raise ValueError("fit message without a definition")
                g = gnums[hb]
                if g == 20:
                    self.records += 1
                elif g == 18:
                    self.sessions += 1
                i += 1 + sz
        if i > m:
            self._skip = i - m


def check(path, block=4096):
    """Read a finished FIT file of ours back from storage and check that it
    is whole (Check, all its steps at once). Returns (records, sessions).
    Raises ValueError for a file an independent reader would refuse; OSError
    passes through."""
    c = Check(path, block)
    while c.step():
        pass
    return c.records, c.sessions


# where a ride's type is written: (global message, sport field, sub_sport field)
_TYPE_FIELDS = ((12, 0, 1), (18, 5, 6), (19, 25, 39))
SPORT_NAME = 3                  # sport message: the name string


class Retype:
    """Writes a copy of the finished FIT file `src` to `dst` in which every
    place that says what kind of ride it is carries `sport` / `sub_sport`:
    the sport message (and its name, when `name` is given), every lap and
    the session. Everything else is copied byte for byte, and the file CRC
    is worked out again. In steps of one `block`: step() -> True while work
    is left. Then `records` and `changed` (messages changed) are known.

    `src` is only read. Its own CRC is checked on the way: a file that does
    not read back as it was written is not given a new, valid CRC over its
    damage; step() then raises ValueError, as it does for a file that
    cannot be walked. OSError passes through. Either way `dst` is
    incomplete and the caller removes it (close() only closes). Definitions
    with developer fields are stepped over (a merged file may carry them).
    Decision 261230-182200-162."""

    def __init__(self, src, dst, sport, sub_sport, name=None, block=4096):
        self.block = block
        self.vals = (sport & 0xFF, sub_sport & 0xFF)
        self.name = name.encode() if isinstance(name, str) else name
        self.records = 0
        self.changed = 0
        self.done = False
        self.fo = None
        self.fi = open(src, "rb")
        try:
            h = self.fi.read(HEADER_SIZE)
            if len(h) < HEADER_SIZE or h[0] != HEADER_SIZE or h[8:12] != b".FIT":
                raise ValueError("fit header")
            self.left = struct.unpack_from("<I", h, 4)[0]
            self.total = self.left
            self.fo = open(dst, "wb")
            self.fo.write(h)
        except Exception:
            self.close()
            raise
        self._defs = [None] * 16      # local -> (body size, is record, ((offset, bytes), ...))
        self._crc_in = 0
        self._crc_out = 0
        self._carry = b""

    def progress(self):
        if self.done or not self.total:
            return 1.0
        return (self.total - self.left) / self.total

    def close(self):
        for f in (self.fi, self.fo):
            if f is not None:
                try:
                    f.close()
                except OSError:
                    pass
        self.fi = None
        self.fo = None

    def step(self):
        if self.done:
            return False
        try:
            if self.left > 0:
                self._piece()
                return True
            if self._carry:
                raise ValueError("fit message cut off")
            t = self.fi.read(2)
            if len(t) < 2 or (t[0] | (t[1] << 8)) != self._crc_in:
                raise ValueError("fit crc")
            self.fo.write(struct.pack("<H", self._crc_out))
            compat.fsync(self.fo)
        except Exception:
            self.done = True
            self.close()
            raise
        self.done = True
        self.close()
        return False

    def _define(self, data, i, p, e):
        """The definition at data[i:e] (its fields end at p)."""
        gnum = data[i + 3] | (data[i + 4] << 8)
        want = None
        for t in _TYPE_FIELDS:
            if t[0] == gnum:
                want = t
        size = 0
        pat = []
        q = i + 6
        while q < p:
            num = data[q]
            fs = data[q + 1]
            if want is not None:
                if fs == 1 and (num == want[1] or num == want[2]):
                    pat.append((size, bytes((self.vals[0 if num == want[1] else 1],))))
                elif gnum == 12 and num == SPORT_NAME and self.name is not None and fs:
                    b = self.name[:fs - 1]
                    pat.append((size, b + bytes(fs - len(b))))
            size += fs
            q += 3
        if e > p:
            q = p + 1
            while q < e:
                size += data[q + 1]       # developer fields
                q += 3
        self._defs[data[i] & 0x0F] = (size, gnum == 20, tuple(pat))

    def _piece(self):
        block = self.block
        left = self.left
        b = self.fi.read(block if left > block else left)
        if not b:
            raise ValueError("fit truncated")
        self.left = left - len(b)
        self._crc_in = crc16(self._crc_in, b)
        data = bytearray(self._carry + b) if self._carry else bytearray(b)
        m = len(data)
        defs = self._defs
        i = 0
        while i < m:
            hb = data[i]
            if hb & 0x40:
                if hb & 0x90:
                    raise ValueError("fit message header")
                if i + 6 > m:
                    break
                if data[i + 2]:
                    raise ValueError("fit byte order")
                p = i + 6 + 3 * data[i + 5]
                e = p
                if hb & 0x20:
                    if p + 1 > m:
                        break
                    e = p + 1 + 3 * data[p]
                if e > m:
                    break
                self._define(data, i, p, e)
                i = e
            else:
                if hb & 0xB0:
                    raise ValueError("fit message header")
                d = defs[hb]
                if d is None:
                    raise ValueError("fit message without a definition")
                e = i + 1 + d[0]
                if e > m:
                    break
                if d[1]:
                    self.records += 1
                elif d[2]:
                    hit = False
                    for off, val in d[2]:
                        q = i + 1 + off
                        k = len(val)
                        if data[q:q + k] != val:
                            data[q:q + k] = val
                            hit = True
                    if hit:
                        self.changed += 1
                i = e
        self._crc_out = crc16(self._crc_out, data, 0, i)
        if i < m:
            self._carry = bytes(data[i:])
            self.fo.write(memoryview(data)[:i])
        else:
            self._carry = b""
            self.fo.write(data)


def file_type(path, size=None, tail=2048):
    """(sport, sub_sport) of the session message near the end of a finished
    FIT file of ours, or (None, None)."""
    if size is None:
        size = compat.file_size(path)
    if not size:
        return None, None
    n = tail if size > tail else size
    f = open(path, "rb")
    try:
        f.seek(size - n)
        b = f.read(n)
    finally:
        f.close()
    v = find_message(b, 18)
    if v is None:
        return None, None
    return v.get(5), v.get(6)


# date_time fields shifted by retime(): (global message, field); field 253
# (timestamp) in every message
_TIME_FIELDS = ((0, 4), (18, 2), (19, 2), (34, 5))


def retime(src, dst, offset_s, block=4096):
    """Write a copy of the finished FIT file `src` (ours: little-endian, no
    developer fields) to `dst` with every date_time moved by offset_s
    seconds and the file CRC worked out again. Used when the clock stepped
    during a ride (RTC wrong until the GNSS time came): the records keep
    their spacing and get the right date.

    `src` is only read: the caller checks `dst` (check()) and then puts it
    in the place of `src`, so a failure or a power cut part way leaves the
    ride as it was (decision 261230-124500-121; the earlier retime rewrote
    the only copy in place). The file is copied in `block`-sized pieces, so
    no file-sized buffer is needed. Returns the number of values changed.
    Raises ValueError when `src` cannot be walked (`dst` is then incomplete
    and the caller removes it); OSError passes through."""
    off = int(offset_s)
    fi = open(src, "rb")
    try:
        h = fi.read(HEADER_SIZE)
        if len(h) < HEADER_SIZE or h[0] != HEADER_SIZE or h[8:12] != b".FIT":
            raise ValueError("fit header")
        left = struct.unpack_from("<I", h, 4)[0]
        fo = open(dst, "wb")
        try:
            fo.write(h)
            defs = {}             # local number -> (body size, offsets of its date_times)
            crc = 0
            n = 0
            carry = b""           # the start of a message cut by the end of a piece
            while left > 0:
                b = fi.read(block if left > block else left)
                if not b:
                    raise ValueError("fit truncated")
                left -= len(b)
                data = bytearray(carry + b) if carry else bytearray(b)
                m = len(data)
                i = 0
                while i < m:
                    hb = data[i]
                    if hb & 0xB0:
                        raise ValueError("fit message header")
                    if hb & 0x40:
                        if i + 6 > m or i + 6 + 3 * data[i + 5] > m:
                            break
                        gnum = data[i + 3] | (data[i + 4] << 8)
                        nf = data[i + 5]
                        p = i + 6
                        o = 0
                        offs = []
                        for j in range(nf):
                            size = data[p + 1]
                            if size == 4 and (data[p] == 253 or (gnum, data[p]) in _TIME_FIELDS):
                                offs.append(o)
                            o += size
                            p += 3
                        defs[hb & 0x0F] = (o, offs)
                        i = p
                    else:
                        d = defs.get(hb)
                        if d is None:
                            raise ValueError("fit message without a definition")
                        e = i + 1 + d[0]
                        if e > m:
                            break
                        for o in d[1]:
                            q = i + 1 + o
                            v = struct.unpack_from("<I", data, q)[0]
                            if v != 0xFFFFFFFF and v != 0:
                                struct.pack_into("<I", data, q, (v + off) & 0xFFFFFFFF)
                                n += 1
                        i = e
                crc = crc16(crc, data, 0, i)
                if i < m:
                    carry = bytes(data[i:])
                    fo.write(memoryview(data)[:i])
                else:
                    carry = b""
                    fo.write(data)
            if carry:
                raise ValueError("fit message cut off")
            fo.write(struct.pack("<H", crc))
            compat.fsync(fo)
        finally:
            fo.close()
    finally:
        fi.close()
    return n
