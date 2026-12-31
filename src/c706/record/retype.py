# SPDX-License-Identifier: GPL-3.0-or-later
"""Change the type of a finished ride (decision 261230-182200-162).

The type lives in the FIT file: the sport message, every lap and the session
(c706.telemetry.ridetype). Changing it rewrites the file, with the method the
clock correction and the merge use (decisions 261230-124500-121 and
261230-135100-143): a second file and a journal, never a write into the only
copy.

    job = Job(root, rid, key, hist, store)     plans; raises RetypeError
    while job.step(): ...                      a little work per call
    job.state == DONE / job.error              the outcome

Steps:
  1. COPY   <id>.fit is copied to <id>.fit.new with the new sport / sub_sport
            in every place (fit.Retype); the source's own CRC is checked on
            the way, so a damaged file is refused, not given a valid CRC.
  2. CHECK  the copy is read back from storage (fit.Check): whole, one
            session or more, as many records as were copied, and its
            session says the new type.
  3. SWAP   the journal `retype.json` ({"id", "type", "size", "records"}) is
            written atomically; then <id>.fit is removed and the copy takes
            its name; then the bookkeeping (settle) and the journal goes.
A failure or a power cut before the journal leaves the ride as it was; the
copy is removed here or by recorder.sweep at the next start. From the
journal on, recover(root) at the next start (after merge.recover, before
the sweep) finishes the change:
  - <id>.fit is there and says the new type: the swap was done (or cut
    inside its rename, which recorder.unshare has separated): bookkeeping.
  - <id>.fit is there and says the old type: the cut came before the swap.
    recorder.unshare may have taken the copy for a second name of the same
    file (it has the same size), so the copy is made again from the file.
  - only <id>.fit.new is there: the cut came between the removal and the
    rename. The copy was read back before the journal was written; it is
    checked again and given its name. A copy that no longer reads back is
    kept as <id>.fit.part for the ride repair.
At every instant one whole file of the ride is on storage under one of the
two names, and the journal says which change was meant.

Bookkeeping (settle; repeating it changes nothing): the history record's
type, and the link's index entry: its CRC-32 forgotten (the bytes changed,
the size did not), `type`, and `edited` when a phone had the ride, which
shows as `changed: true` in its ride.list row until the phone acknowledges
the file as it now is (docs/design/link-protocol.md 3.5).

The id, the size, the records and every figure of the ride stay as they
were: only the type bytes and the CRC differ.
"""

import json

from c706 import compat
from c706.record import fit
from c706.record.recorder import NEW, PART, RIDES_DIR
from c706.telemetry import ridetype

JOURNAL = "retype.json"
SPACE_MARGIN = 65536          # free bytes wanted beyond the file's size
CHECK_BLOCK = 4096

PLAN, COPY, CHECK, SWAP, DONE = range(5)


class RetypeError(Exception):
    """A change that cannot be made: args[0] is the text for the rider."""


def _join(root, name):
    return compat.join(compat.join(root, RIDES_DIR), name)


def fit_path(root, rid):
    return _join(root, rid + ".fit")


def file_key(path, size=None):
    """The ride type key a finished file's session says, or None."""
    try:
        sp, sub = fit.file_type(path, size)
    except OSError:
        return None
    return ridetype.from_fit(sp, sub)


def pending(root):
    """True while a change's journal is on storage."""
    return bool(root) and compat.exists(_join(root, JOURNAL))


class Job:
    def __init__(self, root, rid, key, hist=None, store=None):
        from c706.link.store import valid_id
        from c706.record import merge
        if not root:
            raise RetypeError("No storage")
        if not valid_id(rid) or not ridetype.valid(key):
            raise RetypeError("Not a ride type")
        self.root = root
        self.rid = rid
        self.key = key
        self.hist = hist
        self.store = store
        self.path = fit_path(root, rid)
        self.tmp = self.path + NEW
        self.state = PLAN
        self.error = None
        self.records = 0
        self.changed = 0
        self._job = None
        if compat.exists(self.path + PART):
            raise RetypeError("The ride is still being written")
        self.size = compat.file_size(self.path)
        if not self.size:
            raise RetypeError("The ride file is not there")
        if pending(root) or compat.exists(merge._join(root, merge.JOURNAL)):
            raise RetypeError("Another ride change is not finished")
        free = merge.free_bytes(root)
        if free is not None and free < self.size + SPACE_MARGIN:
            raise RetypeError("Not enough free storage")

    def progress(self):
        """0..1 over the copy and the read-back."""
        j = self._job
        if self.state == COPY and j is not None:
            return 0.6 * j.progress()
        if self.state == CHECK and j is not None:
            return 0.6 + 0.4 * j.progress()
        return 1.0 if self.state >= SWAP else 0.0

    def step(self):
        """One piece of work. -> True while more is left."""
        if self.state == DONE or self.error is not None:
            return False
        try:
            if self.state == PLAN:
                compat.remove(self.tmp)
                sp, sub = ridetype.fit(self.key)
                self._job = fit.Retype(self.path, self.tmp, sp, sub, ridetype.label(self.key))
                self.state = COPY
            elif self.state == COPY:
                if not self._job.step():
                    self.records = self._job.records
                    self.changed = self._job.changed
                    self._job = fit.Check(self.tmp, CHECK_BLOCK)
                    self.state = CHECK
            elif self.state == CHECK:
                if not self._job.step():
                    c = self._job
                    self._job = None
                    if not c.sessions or c.records != self.records or \
                            compat.file_size(self.tmp) != self.size or \
                            file_key(self.tmp, self.size) != self.key:
                        raise ValueError("the copy is not the ride")
                    self.state = SWAP
            elif self.state == SWAP:
                self._swap()
                self.state = DONE
                return False
        except RetypeError as e:
            self._fail(e.args[0])
            return False
        except ValueError as e:
            self._fail("The ride file is damaged (%s)" % (e,))
            return False
        except (OSError, MemoryError) as e:
            self._fail("Storage error: %s" % (e,))
            return False
        return True

    def run(self):
        """All the steps at once (tools, tests, the recovery)."""
        while self.step():
            pass
        return self.state == DONE

    def cancel(self):
        """Stop before the swap; the ride stays as it was."""
        if self.state < SWAP and self.error is None:
            self._fail("Cancelled")

    def _fail(self, text):
        self.error = text
        j = self._job
        self._job = None
        if j is not None:
            j.close()
        if self.state < SWAP:
            compat.remove(self.tmp)

    def _swap(self):
        jp = _join(self.root, JOURNAL)
        compat.atomic_write(jp, json.dumps({"v": 1, "id": self.rid, "type": self.key,
                                            "size": self.size, "records": self.records}))
        # from here on recover() finishes the change
        compat.rename(self.tmp, self.path)
        try:
            settle(self.root, self.rid, self.key, self.hist, self.store)
        except Exception:       # noqa: BLE001 - the caches follow the files at their next load
            pass
        compat.remove(jp)


def settle(root, rid, key, hist=None, store=None):
    """Bookkeeping once ride `rid`'s file says type `key`: the history
    record and the link's index. Both are caches of the file."""
    from c706.record import history
    if hist is None:
        hist = history.get(root)
    try:
        hist.set_type(rid, key)
    except (OSError, ValueError):
        pass
    try:
        if store is None:
            from c706.link.store import RideStore
            store = RideStore(root)
        store.retyped(rid, key)
    except Exception:       # noqa: BLE001 - the index is rebuilt from the files
        pass


def recover(root, hist=None, store=None):
    """At start (after merge.recover, before recorder.sweep): finish a type
    change whose journal is on storage. -> (id, key) when the ride now has
    the type, else None."""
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
        key = doc["type"]
        ok = valid_id(rid) and ridetype.valid(key)
    except (ValueError, KeyError, TypeError):
        ok = False
    if not ok:
        compat.remove(jp)
        return None
    final = fit_path(root, rid)
    tmp = final + NEW
    if compat.exists(final):
        if file_key(final) != key:
            # cut before the swap: once more, from the file as it is
            compat.remove(tmp)
            compat.remove(jp)
            try:
                if not Job(root, rid, key, hist, store).run():
                    return None
            except RetypeError:
                return None
            return rid, key
        compat.remove(tmp)
    elif compat.exists(tmp):
        good = False
        if compat.file_size(tmp) == doc.get("size"):
            try:
                n, sessions = fit.check(tmp)
                good = sessions >= 1 and n == doc.get("records") and file_key(tmp) == key
            except (OSError, ValueError):
                good = False
        if not good:
            # the only copy does not read back: the ride repair takes what
            # is in it (it keeps a damaged file as <id>.fit.bad)
            compat.rename(tmp, final + PART)
            compat.remove(jp)
            return None
        compat.rename(tmp, final)
    else:
        compat.remove(jp)             # nothing the journal names is there
        return None
    try:
        settle(root, rid, key, hist, store)
    except Exception:       # noqa: BLE001
        pass
    compat.remove(jp)
    return rid, key
