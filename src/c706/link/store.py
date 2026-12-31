# SPDX-License-Identifier: GPL-3.0-or-later
"""Finished rides as the link protocol sees them (docs/design/link-protocol.md, 3.5).

A ride is <root>/c706/rides/<id>.fit (written by c706.record.recorder). An id
with a <id>.fit.part beside it is still open (recording, or waiting for the
start-up repair) and every op on it answers "recording".

The index <root>/c706/rides/index.json keeps, per ride, the synced flag and a
cache of what is slow to work out (size, start, elapsed time, distance from
the FIT session message, the file's CRC-32):

  {"v": 1, "rides": {"<id>": {"size": n, "start": s|null, "dur": s|null,
                              "dist": m|null, "crc": c|null, "synced": bool,
                              "gaps": true, "parts": ["<id>", ...],
                              "type": "<key>", "edited": true}}}

"gaps" is there only for a file that holds less than its ride recorded (its
save note, c706.record.fit.save_note); list rows then carry `gaps: true`.
"parts" is there only for a ride merged from others on the device
(c706.record.merge): the ids it replaced, which are no longer listed.
"type" is the ride type key the file's session says (c706.telemetry.ridetype;
absent for cycling / generic). "edited" is there only for a ride whose type
was changed on the device after a client acknowledged it: its list row then
carries `changed: true` until an acknowledgement with the CRC-32 of the file
as it now is (c706.record.retype, decision 261230-182200-162).

It is rewritten atomically (temp file + rename) when something changed. A
missing or unreadable index is rebuilt from the files; the synced flags are
then lost and every ride reads as unsynced (a client fetches it again and
dedups by id). Entries whose file has gone are dropped. A cached entry whose
size no longer matches the file is worked out again.
"""

import json

from c706 import compat
from c706.record import fit

RIDES_DIR = "c706/rides"
INDEX = "index.json"
FIT = ".fit"
PART = ".fit.part"
TAIL = 2048
BLOCK = 4096
FIT_EPOCH = 631065600
COUNTS_MAX_MS = 600000      # the kept ride counts are read from the folder again after this
PARTS_MAX = 32              # ids a merged ride's `parts` names at most


class LinkError(Exception):
    """An error answered to the client: args[0] is the protocol's err text
    (MicroPython exception instances take no extra attributes)."""


def valid_id(rid):
    """^[0-9]{8}-[0-9]{6}(-[0-9]{1,3})?$ without the re module."""
    if not isinstance(rid, str):
        return False
    n = len(rid)
    if n != 15 and not (17 <= n <= 19):
        return False
    for i in range(n):
        c = rid[i]
        if i == 8 or i == 15:
            if c != "-":
                return False
        elif not ("0" <= c <= "9"):
            return False
    return True


def crc32(data, crc=0):
    import binascii
    return binascii.crc32(data, crc) & 0xFFFFFFFF


def fit_summary(path, size=None):
    """(start UTC s, elapsed s, distance m, gaps) from the session message
    near the end of a FIT file of ours; Nones when it cannot be found. gaps
    is True when the file says it holds less than its ride (fit.save_note).
    Reads only the last TAIL bytes."""
    return fit_facts(path, size)[:4]


def fit_facts(path, size=None):
    """fit_summary() and, fifth, the ride type key of the session's sport
    and sub_sport (None for cycling / generic or without a session)."""
    if size is None:
        size = compat.file_size(path)
    if not size:
        return None, None, None, False, None
    n = TAIL if size > TAIL else size
    f = open(path, "rb")
    try:
        f.seek(size - n)
        tail = f.read(n)
    finally:
        f.close()
    v = fit.find_message(tail, 18)          # session
    if v is None:
        return None, None, None, False, None
    st = v.get(2)
    el = v.get(7)
    di = v.get(9)
    from c706.telemetry import ridetype
    return (st + FIT_EPOCH if st else None,
            (el + 500) // 1000 if el is not None else None,
            (di + 50) // 100 if di is not None else None,
            fit.save_note(tail) is not None,
            ridetype.from_fit(v.get(5), v.get(6)))


class RideStore:
    def __init__(self, root):
        if not root:
            raise LinkError("no storage")
        self.root = root
        self.dir = compat.join(root, RIDES_DIR)
        self.index_path = compat.join(self.dir, INDEX)
        self._idx = None
        self._dirty = False
        self._counts = None       # (rides, unsynced) kept between status refreshes
        self._counts_ms = 0

    # ---- index --------------------------------------------------------------

    def _index(self):
        if self._idx is None:
            idx = {}
            # FAT replaces a file by unlink, then rename: a power cut between the two
            # leaves only the complete new index as index.json.tmp
            text = compat.read_text(self.index_path) or compat.read_text(self.index_path + ".tmp")
            if text:
                try:
                    doc = json.loads(text)
                    r = doc.get("rides")
                    if isinstance(r, dict):
                        idx = r
                except (ValueError, AttributeError):
                    idx = {}
            self._idx = idx
        return self._idx

    def _save(self):
        compat.makedirs(self.dir)
        compat.atomic_write(self.index_path, json.dumps({"v": 1, "rides": self._idx}))

    def reload(self):
        self._idx = None
        self._counts = None

    def changed(self):
        """The rides on storage changed behind this object (a ride was
        finished, repaired or removed): counts() reads the folder again."""
        self._counts = None

    # ---- files --------------------------------------------------------------

    def path(self, rid):
        return compat.join(self.dir, rid + FIT)

    def _names(self):
        return compat.listdir(self.dir)

    def ids(self):
        """Finished ride ids, oldest first (ids sort by start time)."""
        names = self._names()
        have = set(names)
        out = []
        for n in names:
            if n.endswith(FIT):
                rid = n[:-len(FIT)]
                if valid_id(rid) and (rid + PART) not in have:
                    out.append(rid)
        out.sort()          # by id: "x-1.fit" sorts before "x.fit" as a file name
        return out

    def check(self, rid):
        """Raise LinkError unless `rid` names a finished ride; -> its size."""
        if not valid_id(rid):
            raise LinkError("bad request")
        if compat.exists(compat.join(self.dir, rid + PART)):
            raise LinkError("recording")
        size = compat.file_size(self.path(rid))
        if size is None:
            raise LinkError("not found")
        return size

    def entry(self, rid, size=None):
        """Index entry of a finished ride, its cache filled; saves nothing."""
        if size is None:
            size = compat.file_size(self.path(rid))
        idx = self._index()
        e = idx.get(rid)
        if not isinstance(e, dict):
            e = {"synced": False}
            idx[rid] = e
            self._dirty = True
        if e.get("size") != size:
            try:
                st, du, di, gaps, kind = fit_facts(self.path(rid), size)
            except OSError:
                st = du = di = kind = None
                gaps = False
            if kind:
                e["type"] = kind
            else:
                e.pop("type", None)
            e["size"] = size
            e["start"] = st
            e["dur"] = du
            e["dist"] = di
            e["crc"] = None
            if gaps:
                e["gaps"] = True
            else:
                e.pop("gaps", None)
            self._dirty = True
        return e

    def rows(self, offset=0, unsynced=False, fits=None):
        """List rows from index `offset` (of the possibly filtered list).
        fits(rows) -> bool decides how many go in one page (at least one).
        -> (rows, next offset or None)."""
        self._dirty = False
        ids = self.ids()
        have = set(ids)
        idx = self._index()
        for rid in list(idx.keys()):
            if rid not in have:
                del idx[rid]
                self._dirty = True
        sel = []
        for rid in ids:
            if unsynced:
                e = idx.get(rid)
                if isinstance(e, dict) and e.get("synced"):
                    continue
            sel.append(rid)
        out = []
        i = offset
        while i < len(sel):
            rid = sel[i]
            e = self.entry(rid)
            row = {"id": rid, "start": e.get("start"), "dur": e.get("dur"), "dist": e.get("dist"),
                   "size": e["size"], "synced": bool(e.get("synced"))}
            if e.get("gaps"):
                row["gaps"] = True       # the file holds less than the ride recorded
            if e.get("parts"):
                row["parts"] = e["parts"]    # a merged ride: the ids it replaced
            if e.get("type"):
                row["type"] = e["type"]      # the ride type the file says
            if e.get("edited"):
                row["changed"] = True        # changed on the device since it was acknowledged
            out.append(row)
            if fits is not None and len(out) > 1 and not fits(out):
                out.pop()
                break
            i += 1
        if self._dirty:
            self._try_save()
        return out, (i if i < len(sel) else None)

    def _try_save(self):
        try:
            self._save()
        except OSError:
            pass

    def counts(self):
        """(finished rides, unsynced rides) from the files and the index.
        The link status asks every 30 s, phone or not, so the answer is kept
        until something changes it (reload, changed, ack, remove) and for at
        most COUNTS_MAX_MS: listing and sorting the folder each time grows
        with the number of rides (external review 28b)."""
        now = compat.ticks_ms()
        c = self._counts
        if c is not None and 0 <= compat.ticks_diff(now, self._counts_ms) < COUNTS_MAX_MS:
            return c
        ids = self.ids()
        idx = self._index()
        n = 0
        for rid in ids:
            e = idx.get(rid)
            if not (isinstance(e, dict) and e.get("synced")):
                n += 1
        self._counts = (len(ids), n)
        self._counts_ms = now
        return self._counts

    async def crc(self, rid, size=None, sleep=None):
        """CRC-32 of the whole file (cached in the index). A file whose CRC
        is not cached is read in BLOCK-sized pieces with a yield between
        them (`sleep`, default asyncio.sleep), so the other tasks run during
        the read (external review 28c)."""
        if size is None:
            size = self.check(rid)
        if sleep is None:
            import asyncio
            sleep = asyncio.sleep
        self._dirty = False
        e = self.entry(rid, size)
        c = e.get("crc")
        if c is None:
            c = await file_crc(self.path(rid), sleep)
            e["crc"] = c
            self._dirty = True
        if self._dirty:
            self._try_save()
        return c

    async def _verify(self, rid, crc, size):
        if crc is None:
            return
        c = await self.crc(rid, size)
        if c != crc:
            raise LinkError("crc mismatch")

    async def ack(self, rid, crc=None):
        size = self.check(rid)
        await self._verify(rid, crc, size)
        self._dirty = False
        e = self.entry(rid, size)
        if not e.get("synced"):
            e["synced"] = True
            self._dirty = True
            self._counts = None
        if crc is not None and e.get("edited"):
            # the client holds the file as it is now (its CRC-32 matched)
            del e["edited"]
            self._dirty = True
        if self._dirty:
            self._save()

    async def delete(self, rid, crc=None, force=False):
        size = self.check(rid)
        await self._verify(rid, crc, size)
        e = self._index().get(rid)
        if not force and not (isinstance(e, dict) and e.get("synced")):
            raise LinkError("not synced")
        self.remove(rid)

    def remove(self, rid):
        """Delete a finished ride's file and its index entry now (no synced
        check: the caller asked the rider). LinkError as check(), or "io"."""
        self.check(rid)
        if not compat.remove(self.path(rid)):
            raise LinkError("io")
        self._counts = None
        self._index().pop(rid, None)
        self._try_save()
        try:
            from c706.record import history
            history.forget(self.root, rid)
        except (ImportError, OSError):
            pass
        try:
            from c706.record import series
            series.drop(self.root, rid)
            g = series.GRAPHS
            if g.key is not None and g.key[1] == rid:
                g.cancel()
        except (ImportError, OSError):
            pass

    def merged(self, rid, parts):
        """Ride `rid` took the place of rides `parts` (c706.record.merge):
        their entries go, and the new one, unsynced, names them (`parts` in
        its list row), so a client that holds those ids can replace them. A
        part that was itself merged from others hands those ids on, so the
        row names every ride the merged one stands for (at most PARTS_MAX).
        Called again for the same merge (its bookkeeping repeated after a
        power cut) it changes nothing: the synced flag is kept."""
        idx = self._index()
        ids = []
        for p in parts:
            e = idx.get(p)
            if isinstance(e, dict) and isinstance(e.get("parts"), list):
                for q in e["parts"]:
                    if q not in ids:
                        ids.append(q)
            if p not in ids:
                ids.append(p)
        old = idx.get(rid)
        if isinstance(old, dict) and isinstance(old.get("parts"), list):
            done = True
            for p in parts:
                done = done and p in old["parts"]
            if done:
                return
        for p in parts:
            idx.pop(p, None)
        e = self.entry(rid)
        e["synced"] = False
        e["parts"] = ids[-PARTS_MAX:]
        self._counts = None
        self._try_save()

    def retyped(self, rid, key):
        """Ride `rid`'s file was rewritten with ride type `key`
        (c706.record.retype): the same size, other bytes. The cached CRC-32
        goes, the entry says the type, and a ride a client had acknowledged
        is marked `edited` (its row: `changed: true`) until the client
        acknowledges the file as it now is. The synced flag stays: a client
        that knows nothing of `changed` is not asked to fetch a ride it
        believes it has. Called again for the same change it changes
        nothing more."""
        size = compat.file_size(self.path(rid))
        if size is None:
            return
        e = self.entry(rid, size)
        e["crc"] = None
        if key:
            e["type"] = key
        else:
            e.pop("type", None)
        if e.get("synced"):
            e["edited"] = True
        self._try_save()

    def known_ids(self):
        """Every id the index knows: the rides it lists and the ids merged
        rides replaced (a new merged ride takes none of them)."""
        out = set()
        idx = self._index()
        for rid in idx:
            out.add(rid)
            e = idx[rid]
            if isinstance(e, dict) and isinstance(e.get("parts"), list):
                for q in e["parts"]:
                    out.add(q)
        return out

    def synced_ids(self):
        """Ids a phone or tool has acknowledged (from the index)."""
        out = set()
        idx = self._index()
        for rid in idx:
            e = idx[rid]
            if isinstance(e, dict) and e.get("synced"):
                out.add(rid)
        return out

    def synced(self, rid):
        e = self._index().get(rid)
        return bool(isinstance(e, dict) and e.get("synced"))


async def file_crc(path, sleep=None):
    """CRC-32 of a file read in BLOCK-sized pieces, yielding between them."""
    buf = bytearray(BLOCK)
    mv = memoryview(buf)
    c = 0
    f = open(path, "rb")
    try:
        while True:
            n = f.readinto(buf)
            if not n:
                break
            c = crc32(mv[:n], c)
            if sleep is not None:
                await sleep(0)
    finally:
        f.close()
    return c
