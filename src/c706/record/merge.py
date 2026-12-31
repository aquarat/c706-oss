# SPDX-License-Identifier: GPL-3.0-or-later
"""Merge rides that are parts of one outing into one FIT activity file
(docs/design/telemetry.md "Merging rides", decisions 261230-135000-142,
261230-135100-143 and 261230-135300-145).

A ride whose file had to be opened again (a storage fault, a restart, a
power cut and the repair after it) is two or more finished .fit files. The
recorder keeps writing them that way; `Merge(root, ids)` makes one file of
them, when the rider asks for it:

- the records of all parts in time order, each part's own events and laps,
  the definitions as the parts wrote them (a local message number is
  defined again when the next part, or one of the messages added here,
  defines it differently; developer fields and their descriptions pass
  through);
- file_id, file_creator, device_info, zones_target and sport from the first
  part only;
- at every join a timer stop event (when the part did not end with one), a
  lap boundary (a lap message for records that had none) and a timer start
  before the next part's first record: the gap is standard FIT, and no
  private message is written (the parts' save notes, 0xFF06, are dropped);
- record distances made one rising count (a part that starts again from
  zero is added to what came before; one that carries on a ride's count
  keeps that ride's offset);
- a lap that began before its file did (the first lap of a file opened
  again mid-ride) is written again from that file's records, with the
  lap's ascent, descent, calories and zone times less those of the laps
  already written that are pieces of it;
- one session and one activity: totals worked out from the records
  (recorder._Rebuild), ascent, descent, calories and zone times summed from
  the laps (the records cannot give them), elapsed time from the first to
  the last timestamp.

`step()` does a small piece of work (BLOCK bytes of one part, or a block of
the read-back) and returns True while work is left, so a screen can run it
between frames and show `progress()`. RAM is bounded: one block, an output
buffer of at most OUT_FLUSH bytes and the totals; nothing grows with the
ride.

The merged file is written as <new id>.fit.mrg, read back (fit.Check: whole,
one session, the same number of records as were copied), and only then
swapped in: a journal (merge.json) is written, the file gets its name
(<first part's start>-N.fit, a new id), the parts are removed, the journal
is removed. A failure or a power cut before the journal leaves the parts as
they were (the .mrg is removed here or by recorder.sweep at the next start);
after it, `recover(root)` at the next start finishes the swap. `settle()`
brings the ride history, the graph sidecars and the link's index in step
before the journal goes. One merge at a time: a merge is not planned while
an earlier one's journal is there (it is finished first).
"""

import struct

from c706 import compat
from c706.record import fit
from c706.record import recorder as R
from c706.telemetry import ridetype

RIDES_DIR = R.RIDES_DIR
MRG = R.MRG                   # <new id>.fit.mrg: the merged file until it has been read back
JOURNAL = "merge.json"
BLOCK = 512                   # bytes of a part read per step (about 17 records)
OUT_FLUSH = 4096              # the output buffer is written at this size
HEAD = 512                    # part_info(): bytes read from the start of a file
TAIL = 4096                   # ... and from its end
OFFER_GAP_S = 12 * 3600       # rides further apart are not offered for a merge
MAX_PARTS = 16
SPACE_MARGIN = 65536          # free bytes wanted beyond the parts' sizes
FRESH_CM = 10000              # a part whose first record is past 100 m carries on a count
PIECES = 16                   # laps remembered for a lap that began in an earlier file
TORN = 4096                   # a cut-off part may end in this much that does not parse

# global message numbers
G_FILE_ID = 0
G_ZONES = 7
G_SPORT = 12
G_SESSION = 18
G_LAP = 19
G_RECORD = 20
G_EVENT = 21
G_DEVICE = 23
G_ACTIVITY = 34
G_CREATOR = 49
# written once, from the first part
_FIRST_ONLY = (G_FILE_ID, G_CREATOR, G_DEVICE, G_ZONES, G_SPORT)
# record fields the totals need (recorder._Rebuild._record)
_REC_FIELDS = (253, 0, 1, 2, 3, 4, 5, 6, 7, 13, 30)

PLAN, COPY, FINISH, CHECK, SWAP, DONE = range(6)


class MergeError(Exception):
    """A merge that cannot be made: args[0] is the text for the rider."""


def _join(root, name):
    return compat.join(compat.join(root, RIDES_DIR), name)


def fit_path(root, rid):
    return _join(root, rid + ".fit")


def _val(d, data, p, num):
    """Value of single-value field `num` of the message body at data[p:], or
    None (absent, invalid, an array or a string)."""
    a = d.at.get(num)
    if a is None:
        return None
    base = fit._BASE.get(a[2] & 0x9F)
    if base is None or base[1] != a[1] or base[0] == "s":
        return None
    v = struct.unpack_from("<" + base[0], data, p + a[0])[0]
    return None if v == base[2] else v


def _u32s(d, data, p, num):
    """A uint32 array field as a list (invalid entries 0), or None."""
    a = d.at.get(num)
    if a is None or a[1] < 4 or a[1] % 4:
        return None
    out = list(struct.unpack_from("<%dI" % (a[1] // 4), data, p + a[0]))
    for i in range(len(out)):
        if out[i] == 0xFFFFFFFF:
            out[i] = 0
    return out


class _Def:
    """A definition message of a part: its bytes as they stand in the file
    (header byte first), the global number, the body size (developer fields
    included) and where each field is."""

    def __init__(self, data, i, e, nf, dev):
        self.raw = bytes(data[i:e])
        self.gnum = data[i + 3] | (data[i + 4] << 8)
        at = {}
        off = 0
        p = i + 6
        for _ in range(nf):
            at[data[p]] = (off, data[p + 1], data[p + 2])
            off += data[p + 1]
            p += 3
        if dev:
            nd = data[p]
            p += 1
            for _ in range(nd):
                off += data[p + 1]
                p += 3
        self.at = at
        self.size = off
        self.plan = None          # records: see rec_plan()

    def rec_plan(self):
        """(struct format of the whole body, [(field, invalid)] in the order
        of the values it unpacks): the record fields the totals need, the
        rest stepped over as pad bytes, so a record costs one unpack."""
        order = sorted(self.at.items(), key=lambda kv: kv[1][0])
        fmt = "<"
        want = []
        end = 0
        for num, a in order:
            base = fit._BASE.get(a[2] & 0x9F)
            if num in _REC_FIELDS and base is not None and base[1] == a[1] and base[0] != "s":
                fmt += base[0]
                want.append((num, base[2]))
            elif a[1]:
                fmt += "%dx" % a[1]
            end = a[0] + a[1]
        if self.size > end:
            fmt += "%dx" % (self.size - end)     # developer fields
        self.plan = (fmt, want)
        return self.plan


class _Part:
    """One part, read BLOCK bytes at a time; its messages go to the job."""

    def __init__(self, path, rid):
        self.rid = rid
        size = compat.file_size(path)
        if not size:
            raise MergeError("%s.fit cannot be read" % rid)
        self.f = open(path, "rb")
        h = self.f.read(12)
        if len(h) < 12 or h[0] < 12 or h[8:12] != b".FIT":
            self.close()
            raise MergeError("%s.fit is not a FIT file" % rid)
        hs = h[0]
        declared = struct.unpack_from("<I", h, 4)[0]
        if declared and hs + declared + 2 > size:
            # a finished file that is shorter than its header says: its end
            # is gone (fable review 261230 ride-8: it used to merge as far
            # as it went, without a word)
            self.close()
            raise MergeError("%s.fit is damaged" % rid)
        if declared:
            self.end = hs + declared
            self.whole = hs == fit.HEADER_SIZE      # a finished file of ours: its CRC is checked
        else:
            self.end = size                         # cut off: every whole message counts
            self.whole = False
        self.f.seek(hs)
        self.start = self.pos = hs
        self.left = b""
        self.defs = [None] * 16
        self.crc = 0

    def close(self):
        f = self.f
        self.f = None
        if f is not None:
            try:
                f.close()
            except OSError:
                pass

    def step(self, job):
        """Read and hand on one block; False when the part is done."""
        n = self.end - self.pos
        if n > BLOCK:
            n = BLOCK
        b = self.f.read(n) if n > 0 else b""
        if b:
            self.pos += len(b)
            if self.whole:
                self.crc = fit.crc16(self.crc, b)
            data = self.left + b if self.left else b
            i = self._walk(job, memoryview(data))
            self.left = data[i:] if i < len(data) else b""
        if b and self.pos < self.end:
            return True
        if self.whole:
            t = self.f.read(2)
            if self.left or len(t) < 2 or (t[0] | (t[1] << 8)) != self.crc:
                raise MergeError("%s.fit is damaged" % self.rid)
        return False

    def _walk(self, job, data):
        m = len(data)
        i = 0
        defs = self.defs
        while i < m:
            hb = data[i]
            if hb & 0x80:
                raise MergeError("%s.fit was not written by this device" % self.rid)
            if hb & 0x40:
                if i + 6 > m:
                    break
                nf = data[i + 5]
                e = i + 6 + 3 * nf
                if hb & 0x20:
                    if e + 1 > m:
                        break
                    e += 1 + 3 * data[e]
                if e > m:
                    break
                if data[i + 2]:
                    raise MergeError("%s.fit was not written by this device" % self.rid)
                defs[hb & 0x0F] = _Def(data, i, e, nf, hb & 0x20)
                i = e
            else:
                d = defs[hb & 0x0F]
                if d is None or hb & 0x30:
                    # not a message. A cut-off file may end in a torn write;
                    # more than that after this point and the file is
                    # damaged in the middle: merging it would drop the rest
                    if self.whole or self.end - (self.pos - (m - i)) > TORN:
                        raise MergeError("%s.fit is damaged" % self.rid)
                    self.end = self.pos       # what was read counts
                    return m
                e = i + 1 + d.size
                if e > m:
                    break
                job._message(d, data, i, e)
                i = e
        return i


class _Out:
    """The merged file: messages buffered and appended, the CRC kept, a
    definition written whenever a local number's definition changes."""

    def __init__(self, path):
        self.path = path
        self.f = open(path, "wb")
        self.f.write(fit.header(0))
        self.crc = 0
        self.data_size = 0
        self.buf = bytearray()
        self.defs = [None] * 16     # bytes of the definition in force per local number
        self._own = {}              # (local, global) -> definition bytes of a Mesg of ours

    def _define(self, local, raw):
        if self.defs[local] is not raw:
            if self.defs[local] != raw:
                self.buf.extend(raw)
            self.defs[local] = raw

    def copy(self, d, data, i, e):
        """A data message of a part as it stands; -> offset of its body in
        the buffer (valid until the next flush(): for patching a field)."""
        self._define(data[i] & 0x0F, d.raw)
        buf = self.buf
        n = len(buf)
        buf.extend(data[i:e])
        return n + 1

    def mesg(self, local, mesg, values, force=False):
        """A message of ours. force=True writes its definition right before
        it (the tail readers find a session and an activity that way,
        fit.find_message)."""
        key = (local, mesg.global_num)
        raw = self._own.get(key)
        if raw is None:
            raw = bytes((0x40 | local,)) + mesg.definition
            self._own[key] = raw
        if force and self.defs[local] == raw:
            self.defs[local] = None
        self._define(local, raw)
        self.buf.append(local)
        self.buf.extend(mesg.pack(values))

    def flush(self, force=False):
        buf = self.buf
        if buf and (force or len(buf) >= OUT_FLUSH):
            self.f.write(buf)
            self.crc = fit.crc16(self.crc, buf)
            self.data_size += len(buf)
            self.buf = bytearray()

    def close(self):
        self.flush(True)
        f = self.f
        f.write(struct.pack("<H", self.crc))
        f.seek(0)
        f.write(fit.header(self.data_size))
        compat.fsync(f)
        f.close()
        self.f = None

    def abort(self):
        f = self.f
        self.f = None
        if f is not None:
            try:
                f.close()
            except OSError:
                pass


class _Ftp:
    """The profile stand-in recorder.session_values asks for its FTP."""

    def __init__(self, ftp):
        self.ftp = ftp or 0


# ---- what the confirmation and the offers need ---------------------------------------------

def part_info(root, rid):
    """Facts about finished ride `rid` from two small reads (the first HEAD
    and the last TAIL bytes of its file):

      id, size
      first    the file's first timestamp, UTC s (None: not found)
      last     the session's end, UTC s (None: the file has no session)
      start    the session's start_time, UTC s (None without a session)
      early    True when the session began before the file did: the file
               was opened again mid-ride and continues an earlier one
      short    True when the file is shorter than its header says (a
               finished file whose end is gone)
      type     the ride type key its session says (None: cycling / generic)
    Raises OSError for a file that cannot be read."""
    path = fit_path(root, rid)
    size = compat.file_size(path)
    if not size:
        raise OSError("no ride file")
    f = open(path, "rb")
    try:
        head = f.read(HEAD if size > HEAD else size)
        n = TAIL if size > TAIL else size
        f.seek(size - n)
        tail = f.read(n)
    finally:
        f.close()
    st = [None]

    def on(g, fields):
        if st[0] is None:
            t = fields.get(253)
            if t is None and g == G_FILE_ID:
                t = fields.get(4)
            if t:
                st[0] = t

    fit.scan(head, on)
    first = st[0] + fit.EPOCH_UNIX if st[0] else None
    short = False
    if len(head) >= 12 and head[8:12] == b".FIT":
        declared = struct.unpack_from("<I", head, 4)[0]
        short = bool(declared and head[0] + declared + 2 > size)
    sess = fit.find_message(tail, G_SESSION)
    last = start = kind = None
    if sess is not None:
        if sess.get(253):
            last = sess[253] + fit.EPOCH_UNIX
        if sess.get(2):
            start = sess[2] + fit.EPOCH_UNIX
        kind = ridetype.from_fit(sess.get(5), sess.get(6))
    return {"id": rid, "size": size, "first": first, "last": last, "start": start,
            "early": bool(first is not None and start is not None and start < first),
            "short": short, "type": kind}


def span(info, summary=None):
    """(first, last) UTC s of a part: from its file (part_info), the end
    from its history summary when the file has no session; Nones when
    unknown."""
    first = info.get("first")
    last = info.get("last")
    if summary is not None:
        st = summary.get("start")
        el = summary.get("elapsed")
        if first is None:
            first = st
        if last is None and st and el is not None:
            last = st + el
            if first is not None and last < first:
                last = None
    return first, last


def gap_s(a, b):
    """Seconds between the end of part a and the start of part b ((first,
    last) pairs of span()), or None when unknown; negative: they overlap."""
    if a[1] is None or b[0] is None:
        return None
    return b[0] - a[1]


def linked(a, b):
    """True when part_info b says its ride began before part a ended: b is
    a file opened again mid-ride and a is the ride's earlier file."""
    if not b.get("early") or a.get("first") is None:
        return False
    end = a.get("last")
    if end is None:
        end = b["first"]
    return a["first"] - 2 <= b["start"] <= end


def free_bytes(root):
    try:
        import os
        st = os.statvfs(root)
    except (AttributeError, OSError, ImportError):
        return None
    return st[4] * (st[1] or st[0])


def _suffix(rid):
    try:
        return int(rid[16:]) if len(rid) > 16 else 0
    except ValueError:
        return 0


def new_id(root, first, taken=(), parts=()):
    """Id of a merged ride whose first part is `first`: that part's start
    with a -N that is free, is not one of `taken` (the ids the link's index
    knows, replaced ones included) and is above the -N of every part with
    that start, so an id that a merge used is not used again by a later
    merge of its result."""
    base = first[:15]
    lo = 1
    for p in parts:
        if p[:15] == base and _suffix(p) >= lo:
            lo = _suffix(p) + 1
    for k in range(lo, 1000):
        rid = "%s-%d" % (base, k)
        p = fit_path(root, rid)
        if rid in taken or compat.exists(p) or compat.exists(p + R.PART) or \
                compat.exists(p + MRG):
            continue
        return rid
    raise MergeError("No free file name for the merged ride")


# ---- the job -----------------------------------------------------------------------------------

class Merge:
    """Merges finished rides `ids` (two or more, any order) of storage root
    `root`. step() -> True while work is left; then `state` is "done" (`id`
    is the merged ride), "failed" (`error` says why; the parts are as they
    were) or "pending" (the swap was begun and could not be completed: the
    next start completes it, `error` says what stopped it). hist / store:
    the app's History and the link's RideStore, kept in step when given."""

    def __init__(self, root, ids, hist=None, store=None):
        self.root = root
        self.ids = list(ids)
        self.hist = hist
        self.store = store
        self.phase = PLAN
        self.state = "working"
        self.error = None
        self.id = None            # the merged ride's id
        self.tmp = None
        self.out = None
        self.part = None
        self.chk = None
        self.k = 0                # index of the part being copied
        self.sizes = []
        self.total = 0            # bytes of all parts
        self.read = 0             # ... of the parts before the current one
        self.route = None
        self.rtype = None         # the merged ride's type key (None: the parts have none)
        self.sport = None         # its (sport, sub_sport), written to every place that says it
        self.committed = False    # the journal is written: the swap is finished whatever happens
        self.left_over = 0        # parts that could not be removed (tried again at the next start)
        # the stream
        self.rb = R._Rebuild()
        self.records = 0
        self.laps = 0
        self.first_ts = None      # FIT timestamps of the merged file
        self.last_ts = None
        self.part_first = None    # first timestamp of the current part
        self.prev_last = None     # last timestamp of the part before
        self.early = []           # per part: its ride's start (FIT s) when the ride began
                                  # before the file did, else None
        self.marks = []           # [part index, ride start, distance written up to then]
        self.running = False      # timer state by the events written so far
        self.offset = 0           # added to the current part's record distances (cm)
        self.out_dist = 0         # last distance written
        self.raw_dist = 0         # last distance read in the current part
        self.prev_raw = 0         # ... in the part before
        self.dist_seen = False
        self.pieces = []          # [end, extras] of the last laps written
        self.sums = [0, 0, 0]     # ascent m, descent m, kcal: summed from the laps
        self.seen = [False] * 3   # ... when a lap gave that figure
        self.hz = []
        self.pz = []
        self.ftp = None
        self.tz_s = None
        self._f = {}
        self._fplan = None

    # ---- driving ----

    def progress(self):
        if self.phase >= SWAP:
            return 1.0
        if self.phase == CHECK:
            c = self.chk
            return 0.8 + 0.2 * (c.progress() if c is not None else 0.0)
        if not self.total:
            return 0.0
        done = self.read
        p = self.part
        if p is not None:
            done += p.pos - p.start
        return 0.8 * done / self.total

    def step(self):
        if self.phase == DONE:
            return False
        try:
            ph = self.phase
            if ph == PLAN:
                self._plan()
            elif ph == COPY:
                self._copy()
            elif ph == FINISH:
                self._finish()
            elif ph == CHECK:
                self._check()
            else:
                self._swap()
        except MergeError as e:
            self._fail(e.args[0])
        except MemoryError:
            self._fail("Not enough memory")
        except OSError as e:
            self._fail("Storage error: %s" % (e,))
        except Exception as e:      # noqa: BLE001 - a file that cannot be merged must not stop the UI
            self._fail("A ride file could not be read (%r)" % (e,))
        return self.phase != DONE

    def run(self):
        """Blocking: every step (tools and tests). -> the merged id, or None."""
        while self.step():
            pass
        return self.id if self.state == "done" else None

    def cancel(self):
        """Stop before the swap; the parts stay as they are. False when the
        swap has begun (it is then finished)."""
        if self.phase == DONE or self.committed:
            return False
        self._fail("Cancelled")
        return True

    def _fail(self, text):
        if self.committed:
            # the merged file is in place or will be at the next start
            # (recover): this is not a failed merge, only an unfinished one
            self.state = "pending"
            self.error = text
            self.phase = DONE
            return
        self._close()
        if self.tmp is not None:
            compat.remove(self.tmp)
        self.state = "failed"
        self.error = text
        self.id = None
        self.phase = DONE

    def _close(self):
        if self.part is not None:
            self.part.close()
            self.part = None
        if self.out is not None:
            self.out.abort()
            self.out = None
        if self.chk is not None:
            self.chk.close()
            self.chk = None

    # ---- plan ----

    def _plan(self):
        from c706.link.store import valid_id
        if compat.exists(_join(self.root, JOURNAL)):
            # an earlier merge has not finished its swap (a part could not be
            # removed, or an error stopped it): that comes first, and its
            # journal is never written over
            recover(self.root, self.hist, self.store)
            if compat.exists(_join(self.root, JOURNAL)):
                raise MergeError("An earlier merge is not finished: restart the unit")
        ids = self.ids
        if len(ids) < 2:
            raise MergeError("Two rides are needed")
        if len(ids) > MAX_PARTS:
            raise MergeError("Too many rides for one merge")
        seen = set()
        infos = []
        total = 0
        for rid in ids:
            if not valid_id(rid) or rid in seen:
                raise MergeError("Not a ride: %s" % (rid,))
            seen.add(rid)
            p = fit_path(self.root, rid)
            if compat.exists(p + R.PART):
                raise MergeError("%s is still being recorded" % rid)
            try:
                info = part_info(self.root, rid)
            except OSError:
                raise MergeError("%s.fit cannot be read" % rid)
            if info["short"]:
                # before anything is written (decision 261230-135100-143: a
                # damaged part stops the merge)
                raise MergeError("%s.fit is damaged" % rid)
            if info["first"] is None:
                raise MergeError("%s.fit has no start time" % rid)
            infos.append(info)
            total += info["size"]
        infos.sort(key=lambda i: i["first"])
        for k in range(1, len(infos)):
            a = infos[k - 1]
            if a["last"] is not None and infos[k]["first"] < a["last"]:
                raise MergeError("These rides overlap in time")
        self.ids = [i["id"] for i in infos]
        self.sizes = [i["size"] for i in infos]
        self.total = total
        # one type for the merged ride: an e-bike type when a part has one,
        # else the first part's that is set (decision 261230-182200-162)
        self.rtype = ridetype.merged([i["type"] for i in infos])
        self.sport = ridetype.fit(self.rtype) if self.rtype is not None else None
        for k in range(len(infos)):
            i = infos[k]
            st = i["start"] - fit.EPOCH_UNIX if i["early"] else None
            self.early.append(st)
            if st is not None:
                self.marks.append([k, st, 0])
        free = free_bytes(self.root)
        if free is not None and free < total + SPACE_MARGIN:
            raise MergeError("Not enough free storage: %d MB needed" % ((total >> 20) + 1))
        taken = ()
        st = self.store
        if st is not None:
            try:
                taken = st.known_ids()
            except (OSError, ValueError, AttributeError):
                taken = ()
        self.id = new_id(self.root, self.ids[0], taken, self.ids)
        self.tmp = fit_path(self.root, self.id) + MRG
        h = self.hist
        if h is not None:
            # the route followed is not in a FIT file: the first part's that has one
            try:
                h.hold()
                for rid in self.ids:
                    s = h.find(rid)
                    if s is not None and s.get("route"):
                        self.route = s["route"]
                        break
            finally:
                h.unhold()
        self.out = _Out(self.tmp)
        self.phase = COPY

    # ---- copy ----

    def _copy(self):
        p = self.part
        if p is None:
            if self.k >= len(self.ids):
                self.phase = FINISH
                return
            rid = self.ids[self.k]
            self.part = _Part(fit_path(self.root, rid), rid)
            self.part_first = None
            self.dist_seen = False
            self.raw_dist = 0
            return
        more = p.step(self)
        self.out.flush()
        if not more:
            p.close()
            self.part = None
            self._close_part()
            self.read += self.sizes[self.k]
            self.k += 1

    def _stamp(self, ts):
        if self.part_first is None:
            self.part_first = ts
            if self.prev_last is not None and ts < self.prev_last:
                raise MergeError("These rides overlap in time")
            if self.first_ts is None:
                self.first_ts = ts
        if self.last_ts is None or ts > self.last_ts:
            self.last_ts = ts

    def _message(self, d, data, i, e):
        g = d.gnum
        if g == G_RECORD:
            self._record(d, data, i, e)
            return
        p = i + 1
        if g == G_SESSION:
            v = _val(d, data, p, 45)
            if v:
                self.ftp = v
            return
        if g == G_ACTIVITY:
            if self.tz_s is None:
                t = _val(d, data, p, 253)
                lt = _val(d, data, p, 5)
                if t and lt and lt != t:
                    self.tz_s = lt - t
            return
        if g == fit.MESG_SAVE_NOTE:
            return
        if g == G_ZONES and self.ftp is None:
            self.ftp = _val(d, data, p, 3)
        if self.k and g in _FIRST_ONLY:
            return
        ts = _val(d, data, p, 253)
        if ts is not None:
            self._stamp(ts)
        if g == G_LAP:
            self._lap(d, data, i, e, ts)
            return
        if g == G_EVENT and _val(d, data, p, 0) == R.EVENT_TIMER:
            et = _val(d, data, p, 1)
            if et == R.EVT_START:
                self.running = True
            elif et in (R.EVT_STOP, R.EVT_STOP_ALL, 8, 9):
                self.running = False
        body = self.out.copy(d, data, i, e)
        if g == G_SPORT and self.sport is not None:
            self._put_type(d, body, 0, 1)
            a = d.at.get(3)
            if a is not None and a[2] == fit.STRING and a[1]:
                b = ridetype.label(self.rtype).encode()[:a[1] - 1]
                self.out.buf[body + a[0]:body + a[0] + a[1]] = b + bytes(a[1] - len(b))

    def _put_type(self, d, body, f_sport, f_sub):
        """The merged ride's sport / sub_sport into a copied message."""
        buf = self.out.buf
        for num, v in ((f_sport, self.sport[0]), (f_sub, self.sport[1])):
            a = d.at.get(num)
            if a is not None and a[1] == 1:
                buf[body + a[0]] = v

    def _record(self, d, data, i, e):
        plan = d.plan
        if plan is None:
            plan = d.rec_plan()
        f = self._f
        if self._fplan is not plan:
            f.clear()
            self._fplan = plan
        vals = struct.unpack_from(plan[0], data, i + 1)
        k = 0
        for num, inv in plan[1]:
            v = vals[k]
            k += 1
            f[num] = None if v == inv else v
        ts = f.get(253)
        if ts is None:
            self.out.copy(d, data, i, e)
            return
        self._stamp(ts)
        if not self.running:
            self.out.mesg(R.L_EVENT, R.EVENT, (ts, R.EVENT_TIMER, R.EVT_START, 0, 0))
            self.running = True
        dist = f.get(5)
        body = self.out.copy(d, data, i, e)
        if dist is not None:
            if not self.dist_seen:
                self.dist_seen = True
                if self.early[self.k] is not None:
                    # the file carries on the count of a ride that began
                    # earlier: what was written before that ride began
                    self.offset = self._mark(self.k)
                elif self.k and dist < self.prev_raw and dist <= FRESH_CM:
                    # this part counts from zero again: it adds to what came before
                    self.offset = self.out_dist
                # else it carries on the part before it: the same offset
            self.raw_dist = dist
            dist += self.offset
            if dist < self.out_dist:
                self.offset += self.out_dist - dist
                dist = self.out_dist
            self.out_dist = dist
            if self.offset:
                f[5] = dist
                struct.pack_into("<I", self.out.buf, body + d.at[5][0], dist)
        if self.marks:
            for m in self.marks:
                if m[0] > self.k and ts <= m[1]:
                    m[2] = self.out_dist
        self.rb._record(ts, f)
        self.records += 1

    def _mark(self, k):
        """Distance written up to the start of the ride that part k carries on."""
        for m in self.marks:
            if m[0] == k:
                return m[2]
        return 0

    def _extras(self, d, data, p):
        """[ascent m, descent m, kcal, HR zone ms, power zone ms] of a lap."""
        return [_val(d, data, p, 21), _val(d, data, p, 22), _val(d, data, p, 11),
                _u32s(d, data, p, 57), _u32s(d, data, p, 60)]

    def _lap(self, d, data, i, e, ts):
        p = i + 1
        ex = self._extras(d, data, p)
        start = _val(d, data, p, 2)
        if ts is None:
            ts = self.last_ts
        if start is not None and self.part_first is not None and start < self.part_first:
            # the lap began before this file did (a file opened again
            # mid-ride): its figures are written again for the stretch that
            # is in the file. Its ascent, calories and zone times are the
            # whole lap's: the laps already written that ended after it
            # began are pieces of it, and theirs come off
            if self.rb.lap.timer_ms:
                for q in self.pieces:
                    if q[0] > start:
                        ex = _minus(ex, q[1])
                self._own_lap(ts, _val(d, data, p, 24), ex)
        else:
            body = self.out.copy(d, data, i, e)
            a = d.at.get(254)
            if a is not None and a[1] == 2:
                struct.pack_into("<H", self.out.buf, body + a[0], self.laps & 0xFFFF)
            if self.sport is not None:
                self._put_type(d, body, 25, 39)
            self._lap_done(ex, ts)

    def _own_lap(self, ts, trigger, ex):
        """A lap message from the records since the last lap boundary."""
        a = self.rb.lap
        a.index = self.laps
        if ex is None:
            ex = [int(a.ascent + 0.5), int(a.descent + 0.5), (a.mkcal + 500) // 1000, None, None]
        else:
            if ex[0] is not None:
                a.ascent = ex[0]
            if ex[1] is not None:
                a.descent = ex[1]
            if ex[2] is not None:
                a.mkcal = ex[2] * 1000
            _zones(a.hr_zone_s, ex[3])
            _zones(a.power_zone_s, ex[4])
        vals = list(R.lap_values(a, ts + fit.EPOCH_UNIX, None, self.sport))
        vals[R.LAP.index(24)] = 7 if trigger is None else trigger      # 7: session_end
        self.out.mesg(R.L_LAP, R.LAP, vals)
        self._lap_done(ex, ts)

    def _lap_done(self, ex, ts):
        rb = self.rb
        q = self.pieces
        q.append([ts, ex])
        if len(q) > PIECES:
            q.pop(0)
        self.laps += 1
        rb.laps = self.laps
        rb.lap.reset(None)
        rb.lap.index = self.laps
        rb.lap.dist0 = rb._last_dist
        for k in range(3):
            if ex[k] is not None:
                self.seen[k] = True
                self.sums[k] += ex[k]
        _add(self.hz, ex[3])
        _add(self.pz, ex[4])

    def _close_part(self):
        """The end of a part: the timer is stopped and the lap closed, so
        the join is a lap boundary with a timer stop before it."""
        ts = self.last_ts
        if ts is not None:
            if self.running:
                self.out.mesg(R.L_EVENT, R.EVENT, (ts, R.EVENT_TIMER, R.EVT_STOP_ALL, 0, 0))
                self.running = False
            if self.rb.lap.timer_ms:
                self._own_lap(ts, None, None)
        self.prev_raw = self.raw_dist
        self.prev_last = ts
        # an altitude step across the gap is not a climb that was recorded.
        # The 30 s power window goes on over it as it does over a pause, so
        # merging in one go and merging by repeating give the same figures
        self.rb._alt_ref = None
        self.out.flush()

    # ---- finish, check, swap ----

    def _finish(self):
        if not self.records or self.first_ts is None:
            raise MergeError("These rides hold no records")
        t = self.rb.total
        span_ms = (self.last_ts - self.first_ts) * 1000
        if span_ms > t.elapsed_ms:
            t.elapsed_ms = span_ms
        # what the records cannot give comes from the laps, when they have it
        if self.seen[0]:
            t.ascent = self.sums[0]
        if self.seen[1]:
            t.descent = self.sums[1]
        if self.seen[2]:
            t.mkcal = self.sums[2] * 1000
        _zones(t.hr_zone_s, self.hz)
        _zones(t.power_zone_s, self.pz)
        end = self.last_ts + fit.EPOCH_UNIX
        first = self.first_ts + fit.EPOCH_UNIX
        tz_s = self.tz_s
        if tz_s is None:
            from c706.record.history import tz_from_id
            tz_s = tz_from_id(self.ids[0], first) * 60
        out = self.out
        out.mesg(R.L_SESSION, R.SESSION,
                 R.session_values(t, end, self.laps, _Ftp(self.ftp), first, self.sport), True)
        out.mesg(R.L_ACTIVITY, R.ACTIVITY, (self.last_ts, t.timer_ms, 1, 0, R.EVENT_ACTIVITY,
                                           R.EVT_STOP, self.last_ts + tz_s), True)
        try:
            out.close()
        finally:
            self.out = None
            out.abort()               # a close() that failed part way: the handle goes
        self.chk = fit.Check(self.tmp)
        self.phase = CHECK

    def _check(self):
        c = self.chk
        try:
            more = c.step()
        except ValueError as e:
            raise MergeError("The merged file did not read back (%s)" % (e,))
        if more:
            return
        self.chk = None
        if c.records != self.records or c.sessions != 1:
            raise MergeError("The merged file did not read back (records)")
        self.phase = SWAP

    def _swap(self):
        import json
        final = fit_path(self.root, self.id)
        for k in range(len(self.ids)):
            # the parts are still what was copied (nothing else removed or
            # replaced one while this merge ran)
            if compat.file_size(fit_path(self.root, self.ids[k])) != self.sizes[k]:
                raise MergeError("A ride changed during the merge")
        if compat.exists(final) or compat.exists(_join(self.root, JOURNAL)):
            raise MergeError("Another merge was made meanwhile")
        compat.atomic_write(_join(self.root, JOURNAL), json.dumps({
            "v": 1, "id": self.id, "parts": self.ids, "records": self.records,
            "size": compat.file_size(self.tmp), "route": self.route}))
        # from here on the merge is finished whatever happens: now, or by
        # recover() at the next start
        self.committed = True
        compat.rename(self.tmp, final)
        self.left_over = _remove_parts(self.root, self.ids)
        self.state = "done"
        self.phase = DONE
        try:
            settle(self.root, self.id, self.ids, self.route, self.hist, self.store)
        except Exception:       # noqa: BLE001 - the rides are right on storage; the caches
            pass                # (history, index) follow the files at their next load
        if not self.left_over:
            # last: a power cut before this runs settle() again at the next start
            compat.remove(_join(self.root, JOURNAL))


def _minus(ex, prev):
    """Lap extras less those of an earlier lap that is a piece of it."""
    out = [None, None, None, ex[3], ex[4]]
    for k in range(3):
        v = ex[k]
        if v is not None:
            v -= prev[k] or 0
            out[k] = v if v > 0 else 0
    for k in (3, 4):
        a = ex[k]
        b = prev[k]
        if a is not None and b is not None:
            z = []
            for j in range(len(a)):
                v = a[j] - (b[j] if j < len(b) else 0)
                z.append(v if v > 0 else 0)
            out[k] = z
    return out


def _add(total, ms):
    if ms is None:
        return
    while len(total) < len(ms):
        total.append(0)
    for j in range(len(ms)):
        total[j] += ms[j]


def _zones(arr, ms):
    """Zone seconds of an Acc from a list of milliseconds."""
    if not ms:
        return
    for j in range(len(arr)):
        arr[j] = (ms[j] + 500) // 1000 if j < len(ms) else 0


def _remove_parts(root, ids):
    """Remove the parts' files; -> how many are still there."""
    left = 0
    for rid in ids:
        p = fit_path(root, rid)
        if not compat.remove(p) and compat.exists(p):
            left += 1
    return left


# ---- after the swap ----------------------------------------------------------------------------

def settle(root, rid, parts, route=None, hist=None, store=None):
    """Bookkeeping once merged ride `rid` has taken the place of `parts`:
    their graph sidecars and history records go, the merged ride gets its
    record (so the totals count the outing once), and the link's index
    holds one unsynced ride that names the ids it replaces. Nothing here is
    needed for the rides to be right on storage: the history and the index
    are caches that follow the files at their next load."""
    from c706.record import history, series
    if hist is None:
        hist = history.get(root)
    g = series.GRAPHS
    for p in parts:
        try:
            series.drop(root, p)
            if g.key is not None and g.key[1] == p:
                g.cancel()
        except OSError:
            pass
        try:
            hist.forget(p)
        except OSError:
            pass
    path = fit_path(root, rid)
    try:
        s = history.tail_summary(path, rid)
        if s is not None:
            s["route"] = route
            hist.add(s)
        else:
            hist.found(rid)
    except (OSError, ValueError, IndexError, KeyError):
        try:
            hist.found(rid)
        except OSError:
            pass
    try:
        if store is None:
            from c706.link.store import RideStore
            store = RideStore(root)
        store.merged(rid, parts)
    except Exception:       # noqa: BLE001 - the index is rebuilt from the files
        pass


def recover(root, hist=None, store=None):
    """At start, before the ride repair (and before another merge is
    planned): finish a merge that was interrupted after its journal was
    written, or drop a journal whose merged file is not there or is not the
    one it names. -> (merged id, parts) when a merge was finished here,
    else None."""
    import json
    from c706.link.store import valid_id
    if not root:
        return None
    jp = _join(root, JOURNAL)
    compat.remove(jp + ".tmp")
    text = compat.read_text(jp)
    if text is None:
        return None
    try:
        doc = json.loads(text)
        rid = doc["id"]
        parts = doc["parts"]
        ok = valid_id(rid) and isinstance(parts, list) and len(parts) >= 2
        for p in parts:
            ok = ok and valid_id(p) and p != rid
    except (ValueError, KeyError, TypeError):
        ok = False
    if not ok:
        compat.remove(jp)
        return None
    final = fit_path(root, rid)
    tmp = final + MRG
    named = compat.exists(final)
    path = final if named else tmp
    good = False
    if compat.exists(path) and compat.file_size(path) == doc.get("size"):
        try:
            n, sessions = fit.check(path)
            good = sessions == 1 and n == doc.get("records")
        except (OSError, ValueError):
            good = False
    if not good:
        # the merged file is not there, or what is there is not it. Nothing
        # is removed before the merged file has its name and nothing is
        # removed here: the parts stay
        if not named:
            compat.remove(tmp)
        compat.remove(jp)
        return None
    if not named:
        compat.rename(tmp, final)
    left = _remove_parts(root, parts)
    route = doc.get("route")
    try:
        settle(root, rid, parts, route if isinstance(route, str) else None, hist, store)
    except Exception:       # noqa: BLE001 - the caches follow the files at their next load
        pass
    if left:
        return None                   # tried again at the next start
    compat.remove(jp)
    return rid, parts
