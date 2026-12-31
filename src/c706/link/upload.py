# SPDX-License-Identifier: GPL-3.0-or-later
"""Route uploads over the link: route.put, the client's bulk chunks,
route.commit (docs/design/link-protocol.md, 3.9 and 7.1).

    up = Upload(root, xfer, name, size, sha_hex, fmt, win)   # resumes a kept part
    r = up.take(seq, flags, payload)   # None, "ack" or an abort reason
    path = await up.commit(sleep)      # size and SHA-256 checked -> the file
    up.close()                         # keeps what arrived, for a resume

The bytes go to <root>/c706/routes/.upload/<sha256 16 hex>-<size>.part
through one BLOCK-sized write buffer; at most one partial upload is kept.
Also the route list rows and the route id check of the route ops.
"""

import hashlib

from c706 import compat
from c706.link import frames as F
from c706.link.store import BLOCK, LinkError

MAX_SIZE = 16 * 1024 * 1024
UPLOAD_DIR = "c706/routes/.upload"
SPARE = 1024 * 1024        # free storage needed beside the file (the .c7r, the index)
NAME_MAX = 64              # route.put name
ROW_NAME = 32              # route.list row name
JOB_TEXT = 32              # route.job name and err are cut to fit a 160-byte frame
ENOSPC = 28


def upload_dir(root):
    return compat.join(root, UPLOAD_DIR)


def part_path(root, sha_hex, size):
    return compat.join(upload_dir(root), "%s-%d.part" % (sha_hex[:16], size))


def kept(root, sha_hex, size):
    """Bytes already on the device for this file (0 when none)."""
    n = compat.file_size(part_path(root, sha_hex, size)) or 0
    return n if n <= size else 0


def valid_route_id(rid):
    """^[a-z0-9][a-z0-9-]{0,39}$"""
    if not isinstance(rid, str) or not 1 <= len(rid) <= 40:
        return False
    for i in range(len(rid)):
        c = rid[i]
        if ("a" <= c <= "z") or ("0" <= c <= "9") or (c == "-" and i > 0):
            continue
        return False
    return True


def route_row(e, active):
    nm = str(e.get("name") or e["id"])
    if len(nm) > ROW_NAME:
        nm = nm[:ROW_NAME]
    asc = None
    if e.get("elevation", "none") != "none":
        asc = int(e.get("ascent") or 0)
    return {"id": e["id"], "name": nm, "dist": int(e.get("distance") or 0), "asc": asc,
            "climbs": int(e.get("climbs") or 0), "active": e["id"] == active}


def hexdigest(b):
    return "".join("%02x" % x for x in b)


def _err(e):
    a = getattr(e, "args", None)
    return "no space" if a and a[0] == ENOSPC else "io"


class Upload:
    def __init__(self, root, xfer, name, size, sha_hex, fmt, win):
        self.xfer = xfer
        self.name = name
        self.size = size
        self.sha = sha_hex
        self.fmt = fmt
        self.win = win
        self.path = part_path(root, sha_hex, size)
        d = upload_dir(root)
        compat.makedirs(d)
        for n in compat.listdir(d):           # at most one partial upload
            p = compat.join(d, n)
            if p != self.path:
                compat.remove(p)
        have = compat.file_size(self.path) or 0
        if have > size:
            compat.remove(self.path)
            have = 0
        self.pos = have            # bytes in the file
        self.seq = 0               # next chunk expected
        self.since_ack = 0
        self.stopped = False
        self.complete = have == size
        self.buf = None
        self.mv = None
        self.blen = 0
        self.f = None
        if not self.complete:
            self.buf = bytearray(BLOCK)
            self.mv = memoryview(self.buf)
            self.f = open(self.path, "ab")

    def offset(self):
        return self.pos

    def last_seq(self):
        return (self.seq - 1) & 0xFFFF

    def _flush(self):
        """Write the buffer. -> None, or an abort reason."""
        if not self.blen:
            return None
        try:
            n = self.f.write(self.mv[:self.blen])
            if n is not None and n != self.blen:
                raise OSError(ENOSPC)
        except OSError as e:
            self.blen = 0
            return _err(e)
        self.pos += self.blen
        self.blen = 0
        return None

    def _stop(self, reason):
        if not self.stopped:
            self.stopped = True
            if reason == "gap" or reason == "size":
                self._flush()           # what came in order is good
            self._close_file()
        return reason

    def _close_file(self):
        f = self.f
        self.f = None
        self.buf = None
        self.mv = None
        if f is not None:
            try:
                f.close()
            except OSError:
                pass

    def take(self, seq, flags, payload):
        """One chunk of this upload. -> None, "ack" (send a device ack for
        last_seq()) or an abort reason (send an ABORT chunk)."""
        if self.stopped or self.complete:
            return None
        if seq != self.seq:
            return self._stop("gap")
        n = len(payload)
        if self.pos + self.blen + n > self.size:
            return self._stop("size")
        k = 0
        while k < n:
            m = n - k
            if m > BLOCK - self.blen:
                m = BLOCK - self.blen
            self.mv[self.blen:self.blen + m] = payload[k:k + m]
            self.blen += m
            k += m
            if self.blen == BLOCK:
                r = self._flush()
                if r is not None:
                    return self._stop(r)
        self.seq = (self.seq + 1) & 0xFFFF
        self.since_ack += 1
        if flags & F.F_LAST:
            r = self._flush()
            if r is not None:
                return self._stop(r)
            if self.pos != self.size:
                return self._stop("size")
            self.complete = True
            self._close_file()
            self.since_ack = 0
            return "ack"
        if self.since_ack >= (self.win >> 1 or 1):
            self.since_ack = 0
            return "ack"
        return None

    async def commit(self, sleep):
        """Check size and SHA-256. -> the file's path. LinkError "incomplete"
        (kept for a resume) or "hash mismatch" (deleted)."""
        if not self.stopped:
            r = self._flush()
            self._close_file()
            if r is not None:
                raise LinkError(r)
        if self.pos != self.size:
            self._close_file()
            raise LinkError("incomplete")
        h = hashlib.sha256()
        buf = bytearray(BLOCK)
        mv = memoryview(buf)
        f = open(self.path, "rb")
        try:
            while True:
                n = f.readinto(buf)
                if not n:
                    break
                h.update(mv[:n])
                await sleep(0)
        finally:
            f.close()
        if hexdigest(h.digest()) != self.sha:
            compat.remove(self.path)
            raise LinkError("hash mismatch")
        return self.path

    def close(self):
        """The session ends or the upload is replaced: keep what arrived."""
        if self.f is not None and not self.stopped:
            self._flush()
        self._close_file()
