# SPDX-License-Identifier: GPL-3.0-or-later
"""The routes folder: <root>/c706/routes.

Files: route sources copied over USB (*.gpx, *.fit; kept), converted routes
<id>.c7r, and index.json (written atomically):

    {"version": 1, "active": "<id>" | null,
     "routes": [{"id", "name", "distance" (m), "ascent" (m), "created",
                 "sha256", "file", "src", "src_size", "src_mtime" (s, when
                 readable), "elevation", "climbs"}]}

API (also for the device link protocol, route.put: docs/design/routes.md):
    pending(root)                     source files not imported yet
    import_steps(root, name, dem, holder)  generator (progress 0..1); holder[0] = id
    import_source(root, name, dem)    the same at once -> id
    import_file(root, path, name, dem=None) -> (True, id) or (False, error text)
        a route file that arrived from outside (link upload, Wi-Fi upload):
        GPX / FIT moved into the folder as source `name` and converted (an
        earlier source of that name waits as `<name>.keep` and is put back
        when the new file does not convert), or a .c7r indexed; import_file_steps(...) is the same as a generator
        (progress 0..1) for callers that yield; ImportJob is its state for
        progress reports (link route.job)
    add_c7r(root, path, name=None, replace=None) -> id
        a finished .c7r (e.g. received over the link) is checked (header,
        sections, CRC), moved into the folder and indexed
    delete(root, id), entry(index, id), load_index(root), save_index(root, idx)
"""

import json

from c706 import compat
from c706.route import c7r

ROUTES_DIR = "c706/routes"
INDEX = "index.json"
SOURCE_EXT = (".gpx", ".fit")
VERSION = 1


def routes_dir(root):
    return compat.join(root, ROUTES_DIR)


def _index_path(root):
    return compat.join(routes_dir(root), INDEX)


def load_index(root):
    empty = {"version": VERSION, "active": None, "routes": []}
    if root is None:
        return empty
    t = compat.read_text(_index_path(root))
    if not t:
        return empty
    try:
        d = json.loads(t)
    except ValueError:
        return empty
    if not isinstance(d, dict) or not isinstance(d.get("routes"), list):
        return empty
    out = []
    for e in d["routes"]:
        if isinstance(e, dict) and isinstance(e.get("id"), str) and isinstance(e.get("file"), str):
            out.append(e)
    act = d.get("active")
    if not any(e["id"] == act for e in out):
        act = None
    return {"version": VERSION, "active": act, "routes": out}


def save_index(root, idx):
    compat.makedirs(routes_dir(root))
    compat.atomic_write(_index_path(root), c7r.dumps(idx))


def entry(idx, rid):
    for e in idx["routes"]:
        if e["id"] == rid:
            return e
    return None


def make_id(name, idx):
    s = []
    for ch in name.lower():
        if ("a" <= ch <= "z") or ("0" <= ch <= "9"):
            s.append(ch)
        elif s and s[-1] != "-":
            s.append("-")
    base = "".join(s).strip("-")[:32] or "route"
    rid = base
    k = 2
    while entry(idx, rid) is not None:
        rid = "%s-%d" % (base, k)
        k += 1
    return rid


def pending(root, idx=None):
    """Source files (names) in the routes folder that are not in the index,
    or whose size or modification time changed since they were imported
    (review finding 16g). A time that cannot be read now or was not kept at
    import leaves the size alone to decide."""
    if root is None:
        return []
    if idx is None:
        idx = load_index(root)
    d = routes_dir(root)
    out = []
    for name in compat.listdir(d):
        low = name.lower()
        if not low.endswith(SOURCE_EXT):
            continue
        p = compat.join(d, name)
        size = compat.file_size(p)
        mtime = None
        done = False
        for e in idx["routes"]:
            if e.get("src") == name and e.get("src_size") == size:
                was = e.get("src_mtime")
                if was is not None and mtime is None:
                    mtime = compat.file_mtime(p)
                done = was is None or mtime is None or was == mtime
                break
        if not done:
            out.append(name)
    return out


def _sha256(path):
    try:
        from c706.maps.catalog import file_sha256
        return file_sha256(path)
    except (ImportError, OSError):
        return None


def _entry_from(rd, rid, fname, path):
    m = rd.meta
    return {"id": rid, "name": str(m.get("name") or rid), "distance": int(m.get("distance_m") or
            rd.distance_m()), "ascent": int(m.get("ascent_m") or 0),
            "created": m.get("created"), "sha256": _sha256(path), "file": fname,
            "elevation": m.get("elevation", "none"), "climbs": len(rd.climbs)}


def import_steps(root, name, dem=None, holder=None, created=None, src_sha256=None):
    """Convert source file `name` (in the routes folder) to a .c7r and index
    it, replacing an earlier import of the same file. Yields progress.
    `src_sha256` (hex) is kept in the entry (uploads find a file sent twice)."""
    from c706.route.convert import Converter
    d = routes_dir(root)
    src = compat.join(d, name)
    idx = load_index(root)
    old = None
    for e in idx["routes"]:
        if e.get("src") == name:
            old = e
            break
    c = Converter(src, dem, None, created)
    for p in c.steps():
        yield p * 0.95
    rd = c.rd
    idx = load_index(root)          # re-read: it may have changed meanwhile
    if old is not None and entry(idx, old["id"]) is not None:
        rid = old["id"]
    else:
        base = name[:name.rfind(".")] if "." in name else name
        rid = make_id(base, idx)
    fname = rid + ".c7r"
    path = compat.join(d, fname)
    c7r.write(path + ".tmp", rd)
    compat.rename(path + ".tmp", path)
    e = _entry_from(rd, rid, fname, path)
    e["src"] = name
    e["src_size"] = compat.file_size(src)
    mt = compat.file_mtime(src)
    if mt is not None:
        e["src_mtime"] = mt
    if src_sha256:
        e["src_sha256"] = src_sha256
    _put(idx, e)
    save_index(root, idx)
    if holder is not None:
        holder.append(rid)
    yield 1.0


def import_source(root, name, dem=None, created=None):
    h = []
    for _p in import_steps(root, name, dem, h, created):
        pass
    return h[0] if h else None


def _put(idx, e):
    lst = idx["routes"]
    for i in range(len(lst)):
        if lst[i]["id"] == e["id"]:
            lst[i] = e
            return
    lst.append(e)


def add_c7r(root, path, name=None, replace=None):
    """Index a finished .c7r file (route.put over the device link). The file
    is checked (c7r.read with its CRC), moved into the routes folder and
    indexed; `name` overrides META's name in the index; `replace` reuses an
    existing id. Raises c7r.FormatError (ValueError) for a bad file."""
    rd = c7r.read(path, check=True, points=True)
    idx = load_index(root)
    nm = name or rd.meta.get("name") or "route"
    if replace is not None and entry(idx, replace) is not None:
        rid = replace
    else:
        rid = make_id(nm, idx)
    d = routes_dir(root)
    compat.makedirs(d)
    fname = rid + ".c7r"
    dst = compat.join(d, fname)
    if path != dst:
        compat.rename(path, dst)
    e = _entry_from(rd, rid, fname, dst)
    e["name"] = nm
    _put(idx, e)
    save_index(root, idx)
    return rid


def delete(root, rid):
    """Remove a route (its .c7r and its source file) from the folder and index."""
    idx = load_index(root)
    e = entry(idx, rid)
    if e is None:
        return False
    d = routes_dir(root)
    compat.remove(compat.join(d, e["file"]))
    if e.get("src"):
        compat.remove(compat.join(d, e["src"]))
    idx["routes"] = [x for x in idx["routes"] if x["id"] != rid]
    if idx.get("active") == rid:
        idx["active"] = None
    save_index(root, idx)
    return True


def set_active(root, rid):
    idx = load_index(root)
    idx["active"] = rid if rid is None or entry(idx, rid) is not None else None
    save_index(root, idx)
    return idx


# ---- files from outside (link upload, Wi-Fi upload) -------------------------------

FORMATS = ("gpx", "fit", "c7r")
KEEP = ".keep"            # <source>.keep: the earlier source while its replacement converts
NAME_MAX = 48             # source file name, without the extension


def file_format(name, path=None):
    """"gpx", "fit" or "c7r" from the name's extension, else from the first
    bytes of the file at `path`; None when neither tells."""
    low = name.lower()
    for f in FORMATS:
        if low.endswith("." + f):
            return f
    if path is None:
        return None
    try:
        fh = open(path, "rb")
        try:
            head = fh.read(64)
        finally:
            fh.close()
    except OSError:
        return None
    if head[:4] == c7r.MAGIC:
        return "c7r"
    if len(head) >= 12 and head[8:12] == b".FIT":
        return "fit"
    if b"<gpx" in head or b"<?xml" in head:
        return "gpx"
    return None


def source_name(name, fmt):
    """A safe file name for the routes folder, for every upload path (Wi-Fi,
    link): no folders, ASCII letters, digits, space and -_.() kept (FAT and
    any computer reading the eMMC over USB take them), anything else "_", no
    leading dots, at most NAME_MAX characters before the extension `fmt`."""
    base = name.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    if "." in base and base[base.rfind(".") + 1:].lower() in FORMATS:
        base = base[:base.rfind(".")]
    out = []
    for ch in base:
        if ("a" <= ch <= "z") or ("A" <= ch <= "Z") or ("0" <= ch <= "9") or ch in " -_.()":
            out.append(ch)
        else:
            out.append("_")
    base = "".join(out).strip(" .")[:NAME_MAX].strip(" .") or "route"
    return base + "." + fmt


def find_sha(idx, sha_hex):
    """The id of a route made from (or being) a file with this SHA-256."""
    for e in idx["routes"]:
        if e.get("src_sha256") == sha_hex or e.get("sha256") == sha_hex:
            return e["id"]
    return None


def import_file_steps(root, path, name, dem=None, holder=None, created=None, fmt=None,
                      sha256=None):
    """Generator form of import_file: yields progress 0..1, appends the new
    id to `holder`; raises ValueError (bad file) or OSError (storage)."""
    fmt = fmt or file_format(name, path)
    if fmt not in FORMATS:
        raise ValueError("not a GPX, FIT or C7R file")
    d = routes_dir(root)
    compat.makedirs(d)
    if fmt == "c7r":
        rid = add_c7r(root, path)
        if holder is not None:
            holder.append(rid)
        yield 1.0
        return
    src = source_name(name, fmt)
    dst = compat.join(d, src)
    keep = dst + KEEP
    if compat.exists(keep) and not compat.exists(dst):
        compat.rename(keep, dst)        # a power cut while an earlier one was set aside
    kept = False
    if path != dst:
        if compat.exists(dst):
            # the earlier source of this name waits aside until the new file
            # has converted (external review 261230 finding 16f)
            compat.rename(dst, keep)
            kept = True
        compat.rename(path, dst)
    ok = False
    try:
        for p in import_steps(root, src, dem, holder, created, sha256):
            yield p
        ok = True
    finally:
        if not ok:
            # a file that does not convert is not left behind as "new", and
            # the route it was to replace keeps its source file
            compat.remove(dst)
            if kept:
                compat.rename(keep, dst)
        elif kept:
            compat.remove(keep)


def import_file(root, path, name, dem=None, created=None, fmt=None, sha256=None):
    """Import a route file that arrived from outside the routes folder.
    -> (True, route id) or (False, plain-text reason)."""
    h = []
    try:
        for _p in import_file_steps(root, path, name, dem, h, created, fmt, sha256):
            pass
    except (ValueError, OSError, MemoryError) as e:
        return False, error_text(e)
    return (True, h[0]) if h else (False, "not imported")


def error_text(e):
    t = str(e.args[0]) if getattr(e, "args", None) else ""
    if isinstance(e, MemoryError):
        return "not enough memory"
    if isinstance(e, OSError) and not t[:1].isalpha():
        return "storage full" if t == "28" else "storage error"
    return t or "not a route file"


class ImportJob:
    """State of one conversion, for progress reports (link route.job):
    state "converting" (progress 0..1), "done" (route) or "failed" (err).
    on_done(job) is called once when it ends."""

    def __init__(self, name, on_done=None):
        self.name = name
        self.state = "converting"
        self.progress = 0.0
        self.route = None
        self.err = None
        self.on_done = on_done

    def finish(self, rid):
        self.state = "done"
        self.progress = 1.0
        self.route = rid
        self._ended()

    def fail(self, err):
        self.state = "failed"
        self.err = err
        self._ended()

    def _ended(self):
        f = self.on_done
        self.on_done = None
        if f is not None:
            f(self)
