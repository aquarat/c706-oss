# SPDX-License-Identifier: GPL-3.0-or-later
"""Portability layer between MicroPython 1.29 and CPython 3.11+.

- ticks_ms / ticks_diff / ticks_add / sleep_ms with MicroPython's wrap-around
  semantics (period 2**30 ms) on both.
- const and a `micropython` stand-in (const, native, viper, schedule, ...).
- SystemClock (ticks + UTC), ManualClock (tests, tapes), Monotonic (a
  non-wrapping millisecond counter built on ticks).
- File helpers: exists, isdir, makedirs, join, remove, rename, fsync,
  atomic_write, read_text, unshare.
"""

import os
import time

try:
    import micropython  # noqa: F401
    MICROPYTHON = True
except ImportError:
    MICROPYTHON = False

if MICROPYTHON:
    from micropython import const  # noqa: F811
else:
    def const(x):
        return x

    class _MicroPythonShim:
        """Stand-in for the `micropython` module on CPython."""

        @staticmethod
        def const(x):
            return x

        @staticmethod
        def native(f):
            return f

        @staticmethod
        def viper(f):
            return f

        @staticmethod
        def schedule(f, arg):
            f(arg)

        @staticmethod
        def alloc_emergency_exception_buf(n):
            pass

        @staticmethod
        def mem_info(*args):
            pass

        @staticmethod
        def opt_level(*args):
            return 0

    micropython = _MicroPythonShim()


if hasattr(time, "ticks_ms"):
    ticks_ms = time.ticks_ms
    ticks_diff = time.ticks_diff
    ticks_add = time.ticks_add
    sleep_ms = time.sleep_ms
    ticks_us = time.ticks_us        # same period as ticks_ms: ticks_diff applies
    # the port's period: 2**30 on the ESP32, 2**62 on the 64-bit unix port
    TICKS_MAX = time.ticks_add(0, -1)
    TICKS_PERIOD = TICKS_MAX + 1
    TICKS_HALF = TICKS_PERIOD // 2
else:
    TICKS_PERIOD = 1 << 30
    TICKS_MAX = (1 << 30) - 1
    TICKS_HALF = 1 << 29

    _mono_ns = time.monotonic_ns

    def ticks_ms():
        return (_mono_ns() // 1000000) & TICKS_MAX

    def ticks_us():
        return (_mono_ns() // 1000) & TICKS_MAX

    def ticks_diff(a, b):
        """a - b, for ticks values that may have wrapped."""
        return ((a - b + TICKS_HALF) & TICKS_MAX) - TICKS_HALF

    def ticks_add(t, delta):
        return (t + delta) & TICKS_MAX

    def sleep_ms(ms):
        time.sleep(ms / 1000.0)


def utc_now():
    """Seconds since 1970 from the system clock.

    An int on MicroPython: its floats are single precision on the ESP32 (and in
    our unix build), which would round today's date to 128 s steps.
    """
    if MICROPYTHON:
        if hasattr(time, "time_ns"):
            return time.time_ns() // 1000000000
        return int(time.time())
    return time.time()


class SystemClock:
    """Clock object for the telemetry store: ticks_ms() and utc()."""

    def ticks_ms(self):
        return ticks_ms()

    def utc(self):
        return utc_now()


class ManualClock:
    """A clock that only moves when told to (tests, ride tapes).

    ticks_ms() wraps like the real one so wrap-around handling gets tested.
    utc() returns whole seconds (int), None when set to None (no clock).
    """

    def __init__(self, utc=1767225600, ticks=0):
        self._ticks = ticks & TICKS_MAX
        self.set_utc(utc)

    def ticks_ms(self):
        return self._ticks

    def utc(self):
        return None if self._utc_ms is None else self._utc_ms // 1000

    def advance(self, ms):
        ms = int(ms)
        self._ticks = (self._ticks + ms) & TICKS_MAX
        if self._utc_ms is not None:
            self._utc_ms += ms

    def set_utc(self, utc):
        self._utc_ms = None if utc is None else int(utc) * 1000


class Monotonic:
    """Non-wrapping millisecond counter: call ms() at least every 6 days."""

    def __init__(self, clock=None):
        self._clock = clock
        self._last = self._ticks()
        self._total = 0

    def _ticks(self):
        if self._clock is not None:
            return self._clock.ticks_ms()
        return ticks_ms()

    def ms(self):
        t = self._ticks()
        self._total += ticks_diff(t, self._last)
        self._last = t
        return self._total


# ---- files ----------------------------------------------------------------

_S_IFDIR = const(0x4000)


def join(*parts):
    out = ""
    for p in parts:
        if not p:
            continue
        if out and not out.endswith("/"):
            out += "/"
        out += p
    return out


def _stat(path):
    try:
        return os.stat(path)
    except OSError:
        return None


def exists(path):
    return _stat(path) is not None


def isdir(path):
    st = _stat(path)
    return st is not None and (st[0] & 0xF000) == _S_IFDIR


def file_size(path):
    st = _stat(path)
    return None if st is None else st[6]


def file_mtime(path):
    """Modification time in whole seconds, or None when it cannot be read or
    is 0 or before (a clock that was never set; FAT keeps 2 s steps)."""
    st = _stat(path)
    if st is None or len(st) < 9:
        return None
    try:
        t = int(st[8])
    except (TypeError, ValueError, OverflowError):
        return None
    return t if t > 0 else None


def makedirs(path):
    """mkdir -p (path separators '/')."""
    if not path or isdir(path):
        return
    cur = "/" if path.startswith("/") else ""
    for part in path.split("/"):
        if not part:
            continue
        cur = cur + part if (cur == "" or cur.endswith("/")) else cur + "/" + part
        if not isdir(cur):
            try:
                os.mkdir(cur)
            except OSError:
                if not isdir(cur):
                    raise


def listdir(path):
    try:
        return sorted(os.listdir(path))
    except OSError:
        return []


def listdir_sizes(path):
    """[(name, size)] of the files in path, sorted by name; [] when it cannot
    be listed. One directory pass where the VFS gives sizes (MicroPython's
    FAT os.ilistdir 4-tuples): a stat per file costs another directory search
    on FAT. Elsewhere each file is stat'ed."""
    out = []
    il = getattr(os, "ilistdir", None)
    try:
        if il is not None:
            for e in il(path):
                if (e[1] & 0xF000) == _S_IFDIR:
                    continue
                if len(e) > 3 and e[3] is not None and e[3] >= 0:
                    out.append((e[0], e[3]))
                else:
                    sz = file_size(join(path, e[0]))
                    if sz is not None:
                        out.append((e[0], sz))
        else:
            for e in os.scandir(path):
                if e.is_file():
                    out.append((e.name, e.stat().st_size))
    except OSError:
        return []
    out.sort()
    return out


def remove(path):
    try:
        os.remove(path)
        return True
    except OSError:
        return False


def rename(src, dst):
    """Rename, replacing dst. MicroPython's FAT VFS replaces too, but not
    in one step: it unlinks dst and then renames, and the rename itself can
    be two directory writes (see atomic_write and unshare for what a power
    cut between them leaves)."""
    try:
        os.rename(src, dst)
    except OSError:
        if not exists(dst):
            raise
        os.remove(dst)
        os.rename(src, dst)


def fsync(f):
    """Push a file's data to the medium."""
    f.flush()
    if hasattr(os, "fsync") and hasattr(f, "fileno"):
        try:
            os.fsync(f.fileno())
            return
        except (OSError, AttributeError, ValueError):
            pass
    if hasattr(os, "sync"):
        try:
            os.sync()
        except OSError:
            pass


CP = ".cp"                  # <path>.cp: the copy unshare() works through


def _copy_file(src, dst):
    fi = open(src, "rb")
    try:
        fo = open(dst, "wb")
        try:
            while True:
                b = fi.read(4096)
                if not b:
                    break
                fo.write(b)
            fsync(fo)
        finally:
            fo.close()
    finally:
        fi.close()


def unshare(path, twins):
    """Make `path` a file of its own again after a rename that a power cut
    may have left half done.

    FatFs renames by writing the new directory entry and then removing the
    old one. When the two lie in different sectors of the directory, a cut
    between the two writes leaves both names, on the same clusters (ff.c
    f_rename: "an interruption can cause a cross-link"). Removing either
    name, renaming onto either or opening either for writing then frees the
    clusters under the other, and the next file written takes them (shown on
    the firmware's FatFs, tests/test_fat_rename.py). Python cannot see the
    clusters; what it can see is two names of one rename with the same
    size. Such a pair is taken for one file:

    1. the content is copied to <path>.cp, on clusters of its own, and synced
    2. the twins, then `path`, are removed, one right after the other (the
       first removal frees the clusters, the next ones find them free)
    3. <path>.cp is copied to `path` and synced, then removed. No rename is
       used: none can be cut in half again.

    A call that finds <path>.cp goes on where an earlier one was cut: the
    copy is whole once it has the size of the names it was made from, and
    always when no twin of that size is left. Two files that only happen to
    have one size come out the same way: `path` keeps its content, the twin
    goes. -> True when something was done. Raises OSError (the names are
    then as they were, or <path>.cp holds the content).

    `twins`: the other names `path` can have been renamed from."""
    cp = path + CP
    size = file_size(path)
    shared = []
    if size is not None:
        for t in twins:
            if file_size(t) == size:
                shared.append(t)
    if shared:
        if file_size(cp) != size:
            # no copy yet, or one that was cut while it was written (the
            # names are untouched until the copy is synced)
            _copy_file(path, cp)
        for t in shared:
            os.remove(t)
        os.remove(path)
    elif not exists(cp):
        return False
    else:
        # cut after the twins went: `path` is gone, or still lies on the
        # freed clusters, or is a copy that was not finished
        remove(path)
    _copy_file(cp, path)
    os.remove(cp)
    return True


def atomic_write(path, data):
    """Write bytes or str to path via a temp file (<path>.tmp) and rename.

    A crash leaves the old content or the new, never a mix. On a file system
    whose rename replaces in one step that is the file itself. MicroPython's
    FAT VFS replaces in two (extmod/vfs_fat.c: unlink the old file, then
    rename), so a power cut between them leaves no file under `path` and
    the complete new content as <path>.tmp: read_text() reads that, and the
    next atomic_write() gives it its name before the temp file is written
    again (fable review 261230 ride-1). The temp file is synced and closed
    before the old file is touched, so a temp file without its file is
    whole unless the file never existed. A cut inside the rename itself can
    leave both names on the same clusters: unshare() separates them before
    the temp file is opened again.
    """
    tmp = path + ".tmp"
    if exists(tmp) or exists(path + CP):
        if exists(path) or exists(path + CP):
            unshare(path, (tmp,))
        else:
            # a write that was cut inside the replace: the temp file is the file
            try:
                os.rename(tmp, path)
            except OSError:
                pass
    mode = "wb" if isinstance(data, (bytes, bytearray, memoryview)) else "w"
    f = open(tmp, mode)
    try:
        f.write(data)
        fsync(f)
    finally:
        f.close()
    rename(tmp, path)


def _read_text(path):
    try:
        f = open(path, "r")
    except OSError:
        return None
    try:
        return f.read()
    except (OSError, ValueError):      # UnicodeError is a ValueError on both
        return None
    finally:
        f.close()


def read_text(path, tmp=True):
    """The file's text, or None when it is missing or unreadable: a read error
    or bytes that are not UTF-8 (a damaged cluster after a forced reset) must
    not stop the app; callers fall back to defaults (review
    261228-reliability-review-2 R2).

    When `path` gives nothing (missing, unreadable or empty), what an
    interrupted replace left is read instead: <path>.cp (unshare() was cut
    after it removed the names: the copy is whole), then <path>.tmp
    (atomic_write() was cut between FAT's unlink and rename: the temp file
    is whole). A temp file left by a write that was cut earlier lies beside
    its intact file and is not read. tmp=False: only `path` (a file whose
    presence is itself the message)."""
    t = _read_text(path)
    if t or not tmp:
        return t
    c = _read_text(path + CP) or _read_text(path + ".tmp")
    return c if c else t


def clip_text(s, chars, nbytes):
    """s cut to at most `chars` characters and `nbytes` bytes of UTF-8, at a
    character boundary."""
    s = s[:chars]
    b = s.encode("utf-8")
    if len(b) <= nbytes:
        return s
    n = nbytes
    while n > 0 and (b[n] & 0xC0) == 0x80:
        n -= 1                      # not in the middle of a character
    return b[:n].decode("utf-8")


def cap(s):
    """s with its first character upper-case (MicroPython's str has no
    capitalize(); found on the device 2026-12-28: the sensor detail screen)."""
    return s[:1].upper() + s[1:] if s else s
