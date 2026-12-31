# SPDX-License-Identifier: GPL-3.0-or-later
"""Map catalogue: parse, choose regions, verify files, and the download
state machine the network layer drives (no networking here).

Catalogue (JSON, format in docs/design/maps.md):

    {"catalog": 1, "generated": "2026-12-27T00:00:00Z",
     "attribution": "\u00a9 OpenStreetMap contributors", "licence": "ODbL-1.0",
     "regions": [{"id": "gb-rutland", "name": "Rutland", "version": "2026-12-27",
                  "format": 1, "bounds": [-0.82, 52.52, -0.43, 52.76],
                  "size": 630420, "sha256": "...", "url": "gb-rutland-2026-12-27.c7m"}]}

`url` may be relative to the catalogue's own URL, or to the catalogue's
optional "base". A region may also carry "group" (the heading it is listed
under; the catalogue's "groups" gives their order), "dem" (c706.dem.catalog)
and "files": extra files installed and removed with it, opaque here
(routing data ...), each {"kind", "dir" (under c706/), "name", "size",
"sha256", "url", optional "version", "format"} (Region.files, ExtraFile).

Download protocol (RegionDownload), per attempt:

    dl = RegionDownload(region, maps_dir)
    headers = dl.request_headers()       # adds Range: bytes=N- when resuming
    ... HTTP GET region.url with headers ...
    dl.begin(status, response_headers)   # 200 = from the start, 206 = resume
    for chunk in body: dl.write(chunk)
    path = dl.finish()                   # size + sha256 checked, swapped in
    (on a network error: dl.abort(); a later attempt resumes)

A partial file is hashed again once before it is resumed. The installer
(c706.maps.install) does that in steps before the request, so the loop keeps
running: while dl.rehash_pending(): dl.rehash_step(buf). dl.discard() removes
the partial file and its state (a cancelled download). The ETag a 200 answer
carried is kept in the state file and sent as If-Range with the next Range,
so a file replaced on the server starts again instead of being spliced.

Files in maps_dir: <id>.c7m (installed), <id>.c7m.part (partial download),
<id>.c7m.state (JSON: url, sha256, size, version, verified).
Runs on MicroPython 1.29 and CPython 3.11+.
"""

import json
import os

from c706 import compat

CATALOG_FORMAT = 1
PACK_FORMAT = 1
EXT = ".c7m"
_CHUNK = 4096
# A partial file is synced after its first chunk and then every SYNC_BYTES:
# FAT writes a file's size and first cluster to its directory entry only on a
# sync or a close, so without it a power loss leaves an empty file and its
# clusters allocated to nothing (docs/design/map-install.md, "Power loss").
# 1 MB: a sync is three single-sector writes and one read on FAT32; the eMMC
# takes 1 MB in about 170 ms at its best (5.8 MB/s) and the network delivers
# it in 2.5 to 4.5 s, so the syncs cost a download next to nothing, and a
# power loss costs at most this much of it.
SYNC_BYTES = 1024 * 1024

# The map data notice (ODbL 1.0, section 4.3). Not drawn on the map: shown in
# the map page's menu, Menu > About and the web app's Device tab (decision
# 261229-150617-64). Packs and catalogues carry their own "attribution",
# "licence" and "licence_url"; these are the values of every pack built so far.
OSM_ATTRIBUTION = "\u00a9 OpenStreetMap contributors"
OSM_LICENCE = "ODbL-1.0"
OSM_LICENCE_URL = "https://www.openstreetmap.org/copyright"
_LICENCE_NAMES = {"ODbL-1.0": "ODbL 1.0"}


def licence_name(spdx):
    """A licence identifier as shown to people ("ODbL-1.0" -> "ODbL 1.0")."""
    return _LICENCE_NAMES.get(spdx, spdx)


def notices(metas):
    """[(attribution, licence name, licence url)] from pack or catalogue
    metadata dicts, without repeats, in order; the OpenStreetMap notice when
    none names an attribution."""
    out = []
    for m in metas:
        a = m.get("attribution")
        if not isinstance(a, str) or not a:
            continue
        lic = m.get("licence")
        url = m.get("licence_url")
        n = (a, licence_name(lic) if isinstance(lic, str) and lic else "",
             url if isinstance(url, str) else "")
        if n not in out:
            out.append(n)
    if not out:
        out.append((OSM_ATTRIBUTION, licence_name(OSM_LICENCE), OSM_LICENCE_URL))
    return out


class CatalogError(ValueError):
    pass


class InsecureCatalog(CatalogError):
    """The catalogue names a file that would not be fetched over HTTPS."""


MAX_REGIONS = 512               # more is refused: every entry costs about 2 KB of heap


class DownloadError(Exception):
    pass


def _join_url(base, url):
    if not base or "://" in url:
        return url
    if url.startswith("/"):
        i = base.find("://")
        j = base.find("/", i + 3) if i >= 0 else -1
        return (base[:j] if j >= 0 else base) + url
    return base[:base.rfind("/") + 1] + url


class Region:
    def __init__(self, d, base_url=None):
        try:
            self.id = str(d["id"])
            self.name = str(d.get("name", self.id))
            self.version = str(d["version"])
            self.format = int(d.get("format", 1))
            b = d["bounds"]
            self.bounds = (float(b[0]), float(b[1]), float(b[2]), float(b[3]))
            self.size = _size(d["size"])
            self.sha256 = str(d["sha256"]).lower()
            self.url = _join_url(base_url, str(d["url"]))
        except (KeyError, IndexError, TypeError, ValueError, ArithmeticError):
            raise CatalogError("bad region entry")
        if not _plain_name(self.id):    # letters, digits, "-_.": it becomes a file name
            raise CatalogError("bad region id")
        if len(self.sha256) != 64:
            raise CatalogError("bad sha256 for " + self.id)
        self.built = d.get("built")
        g = d.get("group")
        self.group = g if isinstance(g, str) and g else None
        # extra files (routing data ...): a bad entry is left out, the region stays
        self.files = []
        fl = d.get("files")
        if isinstance(fl, list):
            for e in fl:
                try:
                    self.files.append(ExtraFile(e, self, base_url))
                except CatalogError:
                    pass
        # optional elevation pack (c706.dem.catalog, docs/design/dem.md); a bad
        # or unknown-format "dem" object leaves the map region usable
        self.dem = None
        if isinstance(d.get("dem"), dict):
            try:
                from c706.dem.catalog import DEM_FORMAT, DemEntry
                e = DemEntry(d["dem"], self, base_url)
                if e.format == DEM_FORMAT:
                    self.dem = e
            except (ImportError, ValueError, ArithmeticError):
                self.dem = None

    def covers(self, lat, lon):
        b = self.bounds
        return b[0] <= lon <= b[2] and b[1] <= lat <= b[3]

    def intersects(self, bounds):
        b = self.bounds
        return not (bounds[2] < b[0] or bounds[0] > b[2] or bounds[3] < b[1] or bounds[1] > b[3])

    def area(self):
        b = self.bounds
        return (b[2] - b[0]) * (b[3] - b[1])

    def filename(self):
        return self.id + EXT


def _size(v):
    """A file size from a catalogue: a whole number of bytes, not negative
    (a negative one would be taken off the storage sum; 1e999 is infinity)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError("size")
    n = int(v)                      # OverflowError for infinity, ValueError for NaN
    if n < 0 or n != v:
        raise ValueError("size")
    return n


_NAME_CHARS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_."
# folders under c706/ a catalogue may not write to
_DIR_DENY = ("config", "rides", "logs", "diag", "routes")


def _plain_name(s):
    if not s or s.startswith(".") or ".." in s:
        return False
    for ch in s:
        if ch not in _NAME_CHARS:
            return False
    return True


def _fold(path):
    """A path as FAT compares it: lower case, no trailing dots."""
    return "/".join([p.lower().rstrip(".") for p in path.split("/")])


def safe_dir(d):
    """True for a target folder a catalogue may name: relative, under c706/,
    plain names, not one of the firmware's own data folders."""
    if not isinstance(d, str):
        return False
    parts = d.split("/")
    # FAT ignores case and a trailing dot: "c706/Rides" and "c706/rides." are c706/rides
    if len(parts) < 2 or len(parts) > 4 or parts[0] != "c706" or \
            parts[1].lower().rstrip(".") in _DIR_DENY:
        return False
    for p in parts:
        if not _plain_name(p):
            return False
    return True


class ExtraFile:
    """An extra file of a region entry: installed into `dir` (under the
    storage root) as `name`, removed with the region. It has the members
    RegionDownload uses. The installer does not read it."""

    def __init__(self, d, region, base_url=None):
        try:
            self.kind = str(d["kind"])
            self.dir = str(d["dir"])
            self.size = _size(d["size"])
            self.sha256 = str(d["sha256"]).lower()
            url = d["url"]
            if not isinstance(url, str) or not url:
                raise ValueError("url")
            self.url = _join_url(base_url, url)
            self.version = str(d.get("version", region.version))
            self.format = d.get("format")
            name = d.get("name")
            if name is None:
                # <region id> plus the extension of the URL's file name
                tail = url[url.rfind("/") + 1:]
                q = tail.find("?")
                if q >= 0:
                    tail = tail[:q]
                dot = tail.rfind(".")
                name = region.id + (tail[dot:] if dot > 0 else "")
            self.name = str(name)
        except (KeyError, TypeError, ValueError, AttributeError, ArithmeticError):
            raise CatalogError("bad file entry for " + region.id)
        if not _plain_name(self.kind) or self.kind in ("map", "dem"):
            raise CatalogError("bad file kind for " + region.id)
        if not safe_dir(self.dir):
            raise CatalogError("bad file folder for " + region.id)
        if not _plain_name(self.name) or self.name.endswith((".part", ".state", ".tmp")):
            raise CatalogError("bad file name for " + region.id)
        if _fold(self.dir) == "c706/maps":
            # the installer's own folder: only "<region id>.<ext>", and not
            # the map, the elevation pack or a record (installed.json,
            # queue.json, another region's pack); FAT ignores case
            n = _fold(self.name)
            rid = region.id.lower()
            ext = n[len(rid):]
            if not n.startswith(rid) or len(ext) < 2 or ext[0] != "." or "." in ext[1:] \
                    or ext in (".c7m", ".c7d", ".json"):
                raise CatalogError("bad file name for " + region.id)
        if len(self.sha256) != 64:
            raise CatalogError("bad file entry for " + region.id)
        self.id = region.id

    def filename(self):
        return self.name


class Catalog:
    def __init__(self, regions, generated=None, attribution=None, licence=None,
                 licence_url=None, groups=None):
        self.regions = regions
        self.generated = generated
        self.attribution = attribution
        self.licence = licence
        self.licence_url = licence_url
        self.groups = groups or []      # group names in display order

    def notices(self):
        """The catalogue's map data notice, as notices() gives it."""
        return notices([{"attribution": self.attribution, "licence": self.licence,
                         "licence_url": self.licence_url}])

    def get(self, region_id):
        for r in self.regions:
            if r.id == region_id:
                return r
        return None


def parse(data, base_url=None, secure=False):
    """Catalogue JSON (str or bytes) -> Catalog. Regions in a format this
    firmware cannot read are left out. secure: every file must have an
    https:// address once `base` and the catalogue's own address are applied,
    else InsecureCatalog (the device fetches packs over HTTPS only)."""
    try:
        d = json.loads(data)
    except ValueError:
        raise CatalogError("catalogue is not JSON")
    try:
        ok = isinstance(d, dict) and int(d.get("catalog", 0)) == CATALOG_FORMAT
    except (TypeError, ValueError, ArithmeticError):
        ok = False
    if not ok:
        raise CatalogError("unsupported catalogue format")
    # "base": where the files are, when not beside the catalogue (may itself
    # be relative to the catalogue's URL; a trailing slash makes it a folder)
    base = d.get("base")
    if isinstance(base, str) and base:
        base_url = _join_url(base_url, base)
    entries = d.get("regions", [])
    if not isinstance(entries, list):
        raise CatalogError("bad region list")
    if len(entries) > MAX_REGIONS:
        raise CatalogError("too many regions")
    regions = []
    paths = {}
    for e in entries:
        r = Region(e, base_url)
        if r.format == PACK_FORMAT:
            if secure:
                _https_only(r)
            # no two files of a catalogue go to one place on the device (two
            # entries with one id, or ids that differ only in case on FAT)
            names = ["c706/maps/" + r.filename()]
            if r.dem is not None:
                names.append("c706/maps/" + r.dem.filename())
            for x in r.files:
                names.append(x.dir + "/" + x.name)
            for n in names:
                n = _fold(n)
                if n in paths:
                    raise CatalogError("two files for " + n)
                paths[n] = True
            regions.append(r)
    groups = d.get("groups")
    if not isinstance(groups, list):
        groups = []
    return Catalog(regions, d.get("generated"), d.get("attribution"), d.get("licence"),
                   d.get("licence_url"), [g for g in groups if isinstance(g, str)])


def is_https(url):
    return isinstance(url, str) and url[:8].lower() == "https://"


def _https_only(region):
    urls = [region.url]
    if region.dem is not None:
        urls.append(region.dem.url)
    for x in region.files:
        urls.append(x.url)
    for u in urls:
        if not is_https(u):
            raise InsecureCatalog("an address that is not HTTPS for " + region.id)


def choose(catalog, lat=None, lon=None, bounds=None):
    """Regions covering a point or touching a bounds box, smallest area first."""
    out = []
    for r in catalog.regions:
        if lat is not None and lon is not None and r.covers(lat, lon):
            out.append(r)
        elif bounds is not None and r.intersects(bounds):
            out.append(r)
    out.sort(key=lambda r: r.area())
    return out


def installed(maps_dir):
    """{region id: (path, version)} of the packs in maps_dir."""
    from c706.maps.pack import read_meta
    res = {}
    for name in compat.listdir(maps_dir):
        if not name.endswith(EXT):
            continue
        path = compat.join(maps_dir, name)
        try:
            _h, meta = read_meta(path)
        except (OSError, ValueError):
            continue
        res[meta.get("id", name[:-len(EXT)])] = (path, meta.get("version", ""))
    return res


def updates(catalog, have):
    """Catalogue regions whose version differs from the installed one (have: from installed())."""
    out = []
    for rid in have:
        r = catalog.get(rid)
        if r is not None and r.version != have[rid][1]:
            out.append(r)
    return out


def _sha256():
    try:
        import hashlib
    except ImportError:
        import uhashlib as hashlib
    return hashlib.sha256()


def _hex(b):
    return "".join("%02x" % x for x in b)


def file_sha256(path, buf=None):
    h = _sha256()
    buf = buf or bytearray(_CHUNK)
    mv = memoryview(buf)
    f = open(path, "rb")
    try:
        while True:
            n = f.readinto(buf)
            if not n:
                break
            h.update(mv[:n])
    finally:
        f.close()
    return _hex(h.digest())


def verify_file(path, sha256, size=None):
    if size is not None and compat.file_size(path) != size:
        return False
    return file_sha256(path) == sha256.lower()


def free_bytes(path):
    try:
        st = os.statvfs(path)
        return st[0] * st[4]
    except (AttributeError, OSError):
        return None


def _drop_state(st_path):
    """Remove a state file, and what an interrupted write of it may have
    left (compat.read_text would read those in its place)."""
    compat.remove(st_path)
    compat.remove(st_path + ".tmp")
    compat.remove(st_path + ".cp")


def _same_bytes(a, b, size):
    """True when two files of `size` bytes hold the same bytes at their
    start, middle and end."""
    try:
        fa = open(a, "rb")
        try:
            fb = open(b, "rb")
            try:
                for off in (0, size // 2, size - _CHUNK):
                    if off < 0:
                        off = 0
                    fa.seek(off)
                    fb.seek(off)
                    if fa.read(_CHUNK) != fb.read(_CHUNK):
                        return False
            finally:
                fb.close()
        finally:
            fa.close()
    except OSError:
        return False
    return True


def finish_swap(part, final, st_path):
    """A verified partial file: put it in its place. -> True when the file
    is installed, False when it had to be removed.

    FatFs renames by writing the new directory entry and then removing the
    old one. When the two lie in different sectors of the folder, a power
    cut between the two writes leaves both names on the same clusters (ff.c
    f_rename; shown on the firmware's FatFs, tests/test_install_fat.py).
    Removing either name, or renaming one onto the other, frees the
    clusters under the name that stays: the pack would read well until the
    next file written took them. No call of FatFs removes one name of two,
    so both go, one right after the other (the first removal frees the
    clusters, the second finds them free), and the file is fetched again.
    The state is cleared first: a cut between the two removals then leaves
    a partial file that is only ever removed, never installed."""
    size = compat.file_size(part)
    if size is not None and compat.file_size(final) == size and _same_bytes(part, final, size):
        compat.atomic_write(st_path, "{}")
        compat.remove(final)
        compat.remove(part)
        _drop_state(st_path)
        return False
    compat.rename(part, final)
    _drop_state(st_path)
    return True


def recover(maps_dir, any_file=False):
    """After a power loss between verification and the end of the swap,
    finish the swap (finish_swap). Returns the region ids recovered (with
    any_file, for every kind of file: the file names)."""
    done = []
    for name in compat.listdir(maps_dir):
        if not name.endswith(".part"):
            continue
        base = name[:-len(".part")]
        # map packs, and DEM packs (.c7d) downloaded the same way
        ext = EXT if base.endswith(EXT) else (".c7d" if base.endswith(".c7d") else None)
        if ext is None:
            if not any_file:
                continue
            ext = ""
        final = compat.join(maps_dir, base)
        st_path = final + ".state"
        try:
            st = json.loads(compat.read_text(st_path) or "{}")
        except ValueError:
            continue
        if isinstance(st, dict) and st.get("verified"):
            if finish_swap(final + ".part", final, st_path):
                done.append(base[:-len(ext)] if ext else base)
    return done


class RegionDownload:
    """Resumable download of one region into maps_dir (see module docstring)."""

    def __init__(self, region, maps_dir):
        self.region = region
        self.dir = maps_dir
        compat.makedirs(maps_dir)
        self.final = compat.join(maps_dir, region.filename())
        self.part = self.final + ".part"
        self.state_path = self.final + ".state"
        self.f = None
        self.h = None
        self._hashed = -1         # bytes of the partial file self.h covers (-1: none)
        self._rf = None           # the partial file while it is hashed again in steps
        self.got = 0
        self._unsynced = -1       # bytes written since the last sync (-1: none written yet)
        self.syncs = 0            # syncs of the partial file (measurements)
        self.timing = None        # [write us, hash us, sync us] when the caller wants them
        self.etag = None          # the server's ETag of the file the part comes from
        st = self._load_state()
        if st.get("verified") and compat.exists(self.part):
            # a swap the power interrupted and recover() has not finished
            # (the installer runs it when it opens): never remove the part
            # alone, it may share its clusters with the installed file
            finish_swap(self.part, self.final, self.state_path)
            st = {}
        if (st.get("sha256") != region.sha256 or st.get("size") != region.size
                or st.get("verified")):
            compat.remove(self.part)
            self._save_state(False)
        else:
            e = st.get("etag")
            self.etag = e if isinstance(e, str) and e else None
        have = compat.file_size(self.part)
        self.got = have if have is not None and have <= region.size else 0
        if have is not None and have > region.size:
            compat.remove(self.part)

    def _load_state(self):
        try:
            st = json.loads(compat.read_text(self.state_path) or "{}")
        except ValueError:
            return {}
        return st if isinstance(st, dict) else {}

    def _save_state(self, verified):
        r = self.region
        d = {"id": r.id, "url": r.url, "sha256": r.sha256, "size": r.size,
             "version": r.version, "verified": verified}
        if self.etag:
            d["etag"] = self.etag
        compat.atomic_write(self.state_path, json.dumps(d))

    def offset(self):
        """Bytes already downloaded."""
        return self.got

    def needed(self):
        return self.region.size - self.got

    def space_ok(self, reserve=1 << 20):
        free = free_bytes(self.dir)
        return free is None or free >= self.needed() + reserve

    def request_headers(self):
        if self.got > 0:
            h = {"Range": "bytes=%d-" % self.got}
            if self.etag:
                # a file replaced on the server answers 200 from the start,
                # not 206 with the rest of another version
                h["If-Range"] = self.etag
            return h
        return {}

    def begin(self, status, headers=None):
        """Call with the HTTP status and response headers (lower-case keys or not)."""
        hdr = {}
        for k in (headers or {}):
            hdr[k.lower()] = headers[k]
        self._rehash_close()
        if status == 206 and self.got > 0:
            cr = hdr.get("content-range", "")
            # "bytes START-END/TOTAL"
            try:
                start = int(cr.split()[1].split("-")[0])
            except (IndexError, ValueError):
                raise DownloadError("bad Content-Range")
            if start != self.got:
                raise DownloadError("server resumed at the wrong offset")
            self._hash_ready()
            self.f = open(self.part, "ab")
            self._unsynced = 0
        elif status == 200:
            self.got = 0
            self._hashed = 0
            self.h = _sha256()
            self.f = open(self.part, "wb")
            self._unsynced = -1
            # a strong ETag makes the next resume conditional (If-Range)
            e = hdr.get("etag")
            e = e if isinstance(e, str) and e and not e.startswith("W/") else None
            if e != self.etag:
                self.etag = e
                self._save_state(False)
        elif status == 416 and self.got == self.region.size:
            self._hash_ready()
            self.f = open(self.part, "ab")
        else:
            raise DownloadError("HTTP status %d" % status)

    def _hash_ready(self):
        """self.h covering the partial file: kept from this object's own
        writes or from rehash_step(), else hashed now in one go."""
        if self.h is None or self._hashed != self.got:
            self.h = _sha256()
            self._hash_existing()
            self._hashed = self.got

    def rehash_pending(self):
        """Bytes of the partial file still to hash before it can be resumed
        (0: nothing; call rehash_step() until it is)."""
        if self.f is not None or self.got == 0:
            return 0
        if self.h is not None and self._hashed == self.got:
            return 0
        if self._rf is None:
            return self.got
        return self.got - self._hashed

    def rehash_step(self, buf):
        """Hash the next len(buf) bytes of the partial file; returns the bytes
        left. A file shorter than recorded starts the download again."""
        if self.rehash_pending() == 0:
            return 0
        if self._rf is None:
            self.h = _sha256()
            self._hashed = 0
            self._rf = open(self.part, "rb")
        left = self.got - self._hashed
        mv = memoryview(buf)
        n = self._rf.readinto(buf)
        if n and n > left:
            n = left
        if not n:
            # shorter than its size said (a damaged file): from the start
            self._rehash_close()
            self.h = None
            self._hashed = -1
            compat.remove(self.part)
            self.got = 0
            return 0
        self.h.update(mv[:n])
        self._hashed += n
        left -= n
        if left == 0:
            self._rehash_close()
        return left

    def _rehash_close(self):
        if self._rf is not None:
            self._rf.close()
            self._rf = None
            if self._hashed != self.got:
                self.h = None
                self._hashed = -1

    def _hash_existing(self):
        buf = bytearray(_CHUNK)
        mv = memoryview(buf)
        left = self.got
        f = open(self.part, "rb")
        try:
            while left > 0:
                n = f.readinto(buf)
                if not n:
                    break
                if n > left:
                    n = left
                self.h.update(mv[:n])
                left -= n
        finally:
            f.close()
        if left:
            raise DownloadError("partial file shorter than recorded")

    def write(self, chunk):
        if self.f is None:
            raise DownloadError("write before begin")
        if self.got + len(chunk) > self.region.size:
            raise DownloadError("more data than the catalogue size")
        tm = self.timing
        t0 = compat.ticks_us() if tm is not None else 0
        try:
            self.f.write(chunk)
        except OSError:
            # part of the chunk may be in the file: what is there is hashed
            # again before the next resume
            self._broken()
            raise
        if tm is None:
            self.h.update(chunk)
        else:
            t1 = compat.ticks_us()
            self.h.update(chunk)
            t2 = compat.ticks_us()
            tm[0] += compat.ticks_diff(t1, t0)
            tm[1] += compat.ticks_diff(t2, t1)
        self.got += len(chunk)
        self._hashed = self.got
        # the first chunk is synced at once (the directory entry then names
        # the file's first cluster, so every cluster it gets later hangs off
        # a file), after that every SYNC_BYTES
        if self._unsynced < 0:
            self._unsynced = SYNC_BYTES
        else:
            self._unsynced += len(chunk)
        if self._unsynced >= SYNC_BYTES:
            t0 = compat.ticks_us() if tm is not None else 0
            try:
                self.sync()
            except OSError:
                self._broken()
                raise
            if tm is not None:
                tm[2] += compat.ticks_diff(compat.ticks_us(), t0)

    def sync(self):
        """The partial file's data and size to the medium. On the device's
        FAT a flush is FatFs's f_sync: the cached sector, the directory entry
        (size, first cluster) and the volume's free count. After it a power
        loss keeps the file up to here."""
        if self.f is not None:
            self.f.flush()
            self._unsynced = 0
            self.syncs += 1

    def _broken(self):
        f = self.f
        self.f = None
        self.h = None
        self._hashed = -1
        try:
            f.close()
        except OSError:
            pass
        self._settle()

    def _settle(self):
        """got from the file itself: a resume starts at what is really on the
        medium, whatever this object counted."""
        have = compat.file_size(self.part)
        if have is not None and have > self.region.size:
            compat.remove(self.part)
            have = None
        have = have or 0
        if have != self.got:
            self.got = have
            self.h = None
            self._hashed = -1

    def abort(self):
        """Stop; the partial file stays for a resume. A later begin() on this
        object resumes without hashing the file again, when the file holds
        what this object wrote."""
        self._rehash_close()
        if self.f is not None:
            f = self.f
            self.f = None
            try:
                compat.fsync(f)
            except OSError:
                self.h = None
                self._hashed = -1
            finally:
                try:
                    f.close()
                except OSError:
                    self.h = None
                    self._hashed = -1
            self._settle()

    def discard(self):
        """Stop and remove the partial file and its state (a cancelled download)."""
        self._rehash_close()
        if self.f is not None:
            try:
                self.f.close()
            except OSError:
                pass
            self.f = None
        self.h = None
        self._hashed = -1
        self.got = 0
        self.etag = None
        compat.remove(self.part)
        _drop_state(self.state_path)

    def finish(self, before_swap=None):
        """Verify and install. before_swap: called just before the old pack is
        replaced (close any open Pack of this region there). Returns the path."""
        if self.f is None:
            raise DownloadError("finish before begin")
        compat.fsync(self.f)
        self.f.close()
        self.f = None
        if self.got != self.region.size:
            raise DownloadError("download incomplete")
        digest = _hex(self.h.digest())
        self.h = None
        self._hashed = -1
        if digest != self.region.sha256:
            compat.remove(self.part)
            self.got = 0
            self._save_state(False)
            raise DownloadError("checksum mismatch")
        self._save_state(True)
        if before_swap is not None:
            before_swap(self.region.id, self.final)
        compat.rename(self.part, self.final)
        _drop_state(self.state_path)
        return self.final
