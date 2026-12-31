# SPDX-License-Identifier: GPL-3.0-or-later
"""Fold log lines that repeat for as long as nothing changes.

A radio that searches for a sensor which is not there, or a phone that comes
and goes, writes the same line every minute for hours; on the owner's unit
five ANT+ channels without their sensors wrote 6,948 such lines in a few
hours and pushed the ride's own lines towards the log's rotation (decision
261230-182600-166). The event log's own repeat rule (c706.diag.evlog) only
catches lines that come faster than three a minute.

    fold = Fold(log, ticks)            log(text), ticks() -> ms
    fold.line(key, text)               the first `free` lines of a key are
                                       logged; after that one line per
                                       `every_ms`, which says how many were
                                       left out since the last one
    fold.reset(key)                    the state behind `key` changed: its
                                       next line is logged at once

Keys are whatever tells one repeating situation from another (a sensor, a
kind of line); a line that reports a change of state is logged by its
caller directly and resets the keys it ends.
"""

from c706.compat import const, ticks_diff

HOUR_MS = const(3600000)


class Fold:
    def __init__(self, log, ticks, every_ms=HOUR_MS, free=1):
        self.log = log
        self.ticks = ticks
        self.every_ms = every_ms
        self.free = free
        self._k = {}              # key -> [lines logged in the window, left out, ticks of the window's start]
        self.folded = 0           # lines left out in all

    def line(self, key, text):
        """Log `text` or count it. -> True when it was logged."""
        now = self.ticks()
        e = self._k.get(key)
        if e is None:
            self._k[key] = [1, 0, now]
            self.log(text)
            return True
        age = ticks_diff(now, e[2])
        if age < self.every_ms:
            if e[0] < self.free:
                e[0] += 1
                self.log(text)
                return True
            e[1] += 1
            self.folded += 1
            return False
        n = e[1]
        e[0] = 1
        e[1] = 0
        e[2] = now
        if n:
            text = "%s [%d more like this in the last %d min]" % (text, n, age // 60000)
        self.log(text)
        return True

    def pending(self, key):
        """Lines of `key` left out since its last logged line."""
        e = self._k.get(key)
        return e[1] if e is not None else 0

    def reset(self, key):
        """The state behind `key` changed. -> lines left out since its last line."""
        e = self._k.pop(key, None)
        return e[1] if e is not None else 0

    def reset_all(self):
        self._k = {}
