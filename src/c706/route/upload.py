# SPDX-License-Identifier: GPL-3.0-or-later
"""Receiving a route source file (GPX or FIT) over the Wi-Fi hotspot's web
app as a raw request body. The link protocol's route.put has its own
receiver (c706.link.upload: acks, resume by SHA-256); both hand the finished
file to the one import queue (docs/design/routes.md, "Import"; decision
261229-092757-59).

    up = upload.begin(root, name, size, free=None)   # UploadError if refused
    up.write(data)                    # the bytes in order (any piece size)
    name = up.commit()                # synced and closed; up.path is the finished file
    up.abort()                        # drop the partial file
    app.nav.start_import_file(up.path, name)   # the queue moves it to c706/routes/<name>
                                      # (replacing a file of that name) and converts it

The name is made safe by store.source_name, as for the link (no folders,
ASCII letters, digits, space and -_.() only) and must end in .gpx or .fit.
Each upload has a partial file of its own, c706/routes/<name>.<n>.part,
which the import ignores: two uploads of one name at once do not share it
(external review 261230 finding 31c). The finished file stays there until
the one import queue moves it into place at its turn, so it is never
renamed over a file that a conversion is reading. begin() removes partial
files of the name left by an earlier start (a power cut). Sizes above
MAX_BYTES, or that would leave less than SPARE_BYTES free, are refused
before anything is written.
"""

from c706 import compat
from c706.route import store

MAX_BYTES = 16 * 1024 * 1024
SPARE_BYTES = 1024 * 1024
NAME_MAX = store.NAME_MAX
PART = ".part"

_seq = [0]                # numbers the partial files of this start
_made = set()             # partial file names made since this start


class UploadError(ValueError):
    """args[0]: plain text for the user; args[1]: what was refused ("name",
    "type", "size", "space" or "storage")."""


def source_name(name):
    """A safe file name for the routes folder (store.source_name), or
    UploadError when it is not a GPX or FIT file."""
    if not isinstance(name, str):
        raise UploadError("No file name", "name")
    name = name.strip()
    low = name.lower()
    ext = None
    for e in store.SOURCE_EXT:
        if low.endswith(e):
            ext = e
    if ext is None:
        raise UploadError("Only GPX and FIT files can be routes", "type")
    return store.source_name(name, ext[1:])


def _free(root):
    try:
        import os
        st = os.statvfs(root)
        return st[4] * (st[1] or st[0])
    except (AttributeError, OSError, ImportError):
        return None


class Upload:
    def __init__(self, root, name, size):
        self.root = root
        self.name = name
        self.size = size
        self.dir = store.routes_dir(root)
        self.part = None
        self.path = None          # the finished file, after commit()
        self.done = 0
        self.f = None

    def _open(self):
        compat.makedirs(self.dir)
        head = self.name + "."
        for f in compat.listdir(self.dir):
            if f.startswith(head) and f.endswith(PART) and f not in _made:
                compat.remove(compat.join(self.dir, f))     # left by an earlier start
        while True:
            _seq[0] += 1
            fn = "%s.%d%s" % (self.name, _seq[0], PART)
            if not compat.exists(compat.join(self.dir, fn)):
                break
        _made.add(fn)
        self.part = compat.join(self.dir, fn)
        self.f = open(self.part, "wb")

    def write(self, data):
        if self.done + len(data) > self.size:
            raise UploadError("More data than announced", "size")
        self.f.write(data)
        self.done += len(data)

    def commit(self):
        if self.done != self.size:
            raise UploadError("File incomplete: %d of %d bytes" % (self.done, self.size), "size")
        f = self.f
        self.f = None
        try:
            compat.fsync(f)
        finally:
            f.close()
        self.path = self.part
        return self.name

    def abort(self):
        f = self.f
        self.f = None
        if f is not None:
            try:
                f.close()
            except OSError:
                pass
        if self.part is not None:
            compat.remove(self.part)


def begin(root, name, size, free=None):
    """Check the request and open the partial file."""
    if not root:
        raise UploadError("No storage", "storage")
    name = source_name(name)
    if not isinstance(size, int) or size <= 0:
        raise UploadError("Empty file", "size")
    if size > MAX_BYTES:
        raise UploadError("File too large (%d MB at most)" % (MAX_BYTES // 1048576), "size")
    if free is None:
        free = _free(root)
    if free is not None and size + SPARE_BYTES > free:
        raise UploadError("Not enough free storage", "space")
    up = Upload(root, name, size)
    up._open()
    return up
