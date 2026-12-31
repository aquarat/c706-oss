# SPDX-License-Identifier: GPL-3.0-or-later
"""Installing, updating and removing packs on the device: the catalogue's
entries against what is on the eMMC, the storage sums, and the download job
(docs/design/map-install.md; decisions 261230-132700-135, 261230-132800-136).

No drawing here; the screens are c706.ui.map_install. Networking goes
through c706.wifi.client and c706.wifi.station.

An entry is one catalogue region with all its files: the map pack
(c706/maps/<id>.c7m), its elevation pack (<id>.c7d) and any extra files the
catalogue lists with a target folder. They are installed and removed
together. What the installer put on the device is recorded in
c706/maps/installed.json (path, size and SHA-256 per file), so an entry
shows as installed, as having an update, or as partly downloaded; packs
copied over USB are found by their file and compared by version.

    ins = installer(app)                 # app.map_install
    why = ins.refusal()                  # (title, text) when installing cannot start
    await ins.open()                     # packs closed; join Wi-Fi (saved networks), catalogue
    ins.state                            "idle" | "wifi" | "need_wifi" | "catalog" | "ready" | "error"
    ins.entries                          [Entry] in display order, .state per entry
    ins.toggle(id); plan = ins.plan()    # Plan: files, download bytes, storage after
    job = ins.start(plan)                # the download job, as a task
    job.cancel()                         # partial files deleted (the owner's rule)
    job.later()                          # stop, keep the partial files
    ins.close()                          # Wi-Fi off, the packs opened again

Download job: files one after another, each through
maps.catalog.RegionDownload (Range resume, size and SHA-256 checked, swapped
in when complete). A dropout is retried with back-off (1 s to 30 s) and
resumes; after MAX_FAILS attempts in a row without a byte the job stops and
keeps the partial file. The batch is kept in c706/maps/queue.json until it
ends, so a restart of the device can resume it.
"""

import json

from c706 import compat
from c706.maps import catalog

MAPS_DIR = "c706/maps"
MANIFEST = MAPS_DIR + "/installed.json"
QUEUE = MAPS_DIR + "/queue.json"

# The catalogue's address: the setting "map_catalog_url", else this (the
# project's R2 bucket). HTTPS only (the owner's rule, decision
# 261230-164500-153): the catalogue, every file it names, its "base" and
# every redirect must be https://, or nothing is requested. The switch for a
# plain local server is hal.net.plain_http, which the device's HAL does not
# have (the simulator's and the tests' can set it).
CATALOG_HOST = "c706-packs.aquarat.co.uk"
CATALOG_URL = "https://" + CATALOG_HOST + "/catalog.json"
CATALOG_MAX = 512 * 1024

RESERVE = 32 * 1024 * 1024      # left free for rides and logs
STALL_MS = 20000                # no byte for this long ends an attempt
CATALOG_STALL_MS = 15000
BACKOFF_S = (1, 2, 4, 8, 15, 30)
MAX_FAILS = 8                   # attempts in a row without a byte
BUF = 8192
BATTERY_START = 20              # percent: below it a charger is asked for
BATTERY_STOP = 10               # a running download stops below it
SPEED_WINDOW_S = 8
DIM_AFTER_S = 30                # the screen dims this long after the last input
# The flow record (docs/design/map-install.md, "Speed on a real network"): the
# transfer loop is sampled every FLOW_MS and summed up in the event log, a
# pair of lines per FLOW_LOG_S for the first FLOW_FAST_S of a job and one per
# FLOW_SLOW_S after that, FLOW_LINES at most per job.
SECTOR = 512                    # the eMMC's; file writes are whole sectors (Job._flush)
FLOW_MS = 5000
FLOW_LOG_S = 60
FLOW_FAST_S = 600
FLOW_SLOW_S = 600
FLOW_LINES = 400
FLOW_SMALL = 1500               # reads up to this size: one small TLS record
FLOW_MEDIUM = 4500
# A clock before this is not a time: 2026-12-01, before this code existed.
# A GNSS module without a fix can report its cold-start date (the clock
# passes it on as "gnss_nofix"), an RTC that lost its supply an old one; the
# certificate's dates would be checked against it and fail.
CLOCK_FLOOR = 1796083200

_ENOSPC = 28


def catalog_url(app):
    try:
        u = app.settings.get("map_catalog_url")
    except (KeyError, AttributeError):
        u = ""
    return u if isinstance(u, str) and u else CATALOG_URL


def human(n):
    """Bytes for people: "152 KB", "16.3 MB", "673 MB", "1.2 GB"."""
    if n is None:
        return "?"
    if n < 0:
        return "-" + human(-n)
    if n < 1000 * 1024:
        return "%d KB" % ((n + 512) // 1024)
    mb = n / 1048576
    if mb < 99.95:
        return "%.1f MB" % mb
    if mb < 999.5:
        return "%d MB" % int(mb + 0.5)
    return "%.1f GB" % (mb / 1024)


def duration(s):
    """A time left for people: "40 s", "5 min", "1 h 20 min"."""
    s = int(s)
    if s < 60:
        return "%d s" % s
    m = (s + 30) // 60
    if m < 60:
        return "%d min" % m
    return "%d h %02d min" % (m // 60, m % 60)


def storage(root):
    """(total bytes, free bytes) of the volume, (None, None) when unknown."""
    if root is None:
        return None, None
    try:
        import os
        st = os.statvfs(root)
    except (AttributeError, OSError, ImportError):
        return None, None
    bs = st[1] or st[0]
    return st[2] * bs, st[4] * bs


# ---- catalogue entries and files -----------------------------------------------------


class FileRef:
    """One file of an entry: where it comes from and where it goes."""

    def __init__(self, kind, rel_dir, src):
        self.kind = kind
        self.dir = rel_dir          # relative to the storage root
        self.src = src              # Region, DemEntry or ExtraFile (what RegionDownload takes)
        self.name = src.filename()
        self.rel = rel_dir + "/" + self.name
        self.size = src.size
        self.sha256 = src.sha256
        self.version = src.version
        self.url = src.url


class Entry:
    def __init__(self, region):
        self.region = region
        self.id = region.id
        self.name = region.name
        self.group = region.group
        self.version = region.version
        self.files = [FileRef("map", MAPS_DIR, region)]
        if region.dem is not None:
            self.files.append(FileRef("dem", MAPS_DIR, region.dem))
        for x in region.files:
            self.files.append(FileRef(x.kind, x.dir, x))
        self.size = 0
        for f in self.files:
            self.size += f.size
        self.state = "none"         # none | installed | update | partial
        self.todo = []              # files to fetch
        self.need = 0               # bytes still to download
        self.have = 0               # bytes already in partial files
        self.replaces = 0           # bytes of installed files the download replaces


def entries(cat):
    """The catalogue's entries in display order: by group (the catalogue's
    "groups" order, then other groups by name, entries without one last),
    then by name."""
    order = {}
    for i in range(len(cat.groups)):
        order[cat.groups[i]] = i
    out = [Entry(r) for r in cat.regions]

    def key(e):
        g = e.group
        if g is None:
            return (2, 0, "", e.name.lower())
        if g in order:
            return (0, order[g], "", e.name.lower())
        return (1, 0, g.lower(), e.name.lower())
    out.sort(key=key)
    return out


# ---- what is on the device -----------------------------------------------------------


def _read_json(path):
    try:
        d = json.loads(compat.read_text(path) or "null")
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


class Local:
    """The packs on the device: the installer's records (installed.json)
    checked against the files, plus packs in c706/maps it has no record of."""

    def __init__(self, root):
        self.root = root
        self.packs = {}             # id -> {"name", "version", "files": [file record]}
        self.load()

    def _abs(self, rel):
        return compat.join(self.root, rel)

    def load(self):
        self.packs = {}
        if self.root is None:
            return
        d = _read_json(self._abs(MANIFEST)) or {}
        packs = d.get("packs")
        seen = {}
        if isinstance(packs, dict):
            for pid in packs:
                p = packs[pid]
                if not isinstance(p, dict) or not isinstance(p.get("files"), list):
                    continue
                files = []
                for f in p["files"]:
                    if not isinstance(f, dict):
                        continue
                    rel = f.get("path")
                    if not isinstance(rel, str) or "/" not in rel or \
                            not catalog.safe_dir(rel[:rel.rfind("/")]):
                        continue
                    size = compat.file_size(self._abs(rel))
                    if size is None:
                        continue            # removed behind our back
                    files.append({"kind": str(f.get("kind", "")), "path": rel, "size": size,
                                  "sha256": f.get("sha256") if f.get("size") == size else None,
                                  "version": str(f.get("version", ""))})
                    seen[rel] = True
                if files:
                    self.packs[pid] = {"name": str(p.get("name", pid)),
                                       "version": str(p.get("version", "")), "files": files}
        # packs copied to the device by other means: the map, its elevation
        # pack, its routing pack (c706.routing.pack reads this folder) and
        # its postcode file (c706.places.postcodes)
        d = self._abs(MAPS_DIR)
        for name, size in compat.listdir_sizes(d):
            kind = _KINDS.get(name[-4:])
            rel = MAPS_DIR + "/" + name
            if kind is None or rel in seen:
                continue
            pid = name[:-4]
            title, version = _pack_meta(compat.join(d, name), kind)
            p = self.packs.get(pid)
            if p is None:
                p = {"name": title or pid, "version": version if kind == "map" else "",
                     "files": []}
                self.packs[pid] = p
            elif kind == "map":
                p["name"] = title or p["name"]
                p["version"] = version
            p["files"].append({"kind": kind, "path": rel, "size": size, "sha256": None,
                               "version": version})

    def save(self):
        if self.root is None:
            return
        compat.makedirs(self._abs(MAPS_DIR))
        compat.atomic_write(self._abs(MANIFEST),
                            json.dumps({"version": 1, "packs": self.packs}))

    def file(self, rel):
        for pid in self.packs:
            for f in self.packs[pid]["files"]:
                if f["path"] == rel:
                    return f
        return None

    def current(self, ref):
        """True when the installed file is the one the catalogue lists."""
        f = self.file(ref.rel)
        if f is None or f["size"] != ref.size:
            return False
        if f["sha256"]:
            return f["sha256"] == ref.sha256
        return f["version"] == ref.version

    def record(self, entry, ref):
        """A file of entry was installed."""
        p = self.packs.get(entry.id)
        if p is None:
            p = {"name": entry.name, "version": "", "files": []}
            self.packs[entry.id] = p
        p["name"] = entry.name
        p["files"] = [f for f in p["files"] if f["path"] != ref.rel]
        p["files"].append({"kind": ref.kind, "path": ref.rel, "size": ref.size,
                           "sha256": ref.sha256, "version": ref.version})
        if ref.kind == "map":
            p["version"] = ref.version
        self.save()

    def size(self, pid):
        n = 0
        p = self.packs.get(pid)
        if p is not None:
            for f in p["files"]:
                n += f["size"]
        return n

    def total(self):
        n = 0
        for pid in self.packs:
            n += self.size(pid)
        return n

    def partial(self, ref):
        """Bytes of ref already in its partial file."""
        n = compat.file_size(self._abs(ref.rel) + ".part")
        if n is None or n > ref.size:
            return 0
        return n

    def partial_files(self):
        """[(path, size)] of every partial download in the known folders."""
        out = []
        for d in self._dirs():
            for name, size in compat.listdir_sizes(self._abs(d)):
                if name.endswith(".part"):
                    out.append((d + "/" + name, size))
        return out

    def _dirs(self):
        dirs = [MAPS_DIR]
        for pid in self.packs:
            for f in self.packs[pid]["files"]:
                d = f["path"][:f["path"].rfind("/")]
                if d not in dirs:
                    dirs.append(d)
        q = _read_json(self._abs(QUEUE)) or {}
        for d in q.get("dirs") or ():
            if isinstance(d, str) and catalog.safe_dir(d) and d not in dirs:
                dirs.append(d)
        return dirs

    def sweep(self, entries):
        """Delete the partial downloads that can never be resumed: a `.part`
        whose `.state` is missing or unreadable, or names a file (SHA-256 and
        size) the catalogue no longer lists at that path. RegionDownload
        would delete it the next time that pack is chosen; until then it held
        its space (up to the size of a pack). Returns [(path, size)]."""
        want = {}
        for e in entries:
            for f in e.files:
                want[f.rel] = f
        gone = []
        for rel, size in self.partial_files():
            path = self._abs(rel)
            final = path[:-len(".part")]
            st = _read_json(final + ".state")
            f = want.get(rel[:-len(".part")])
            if st is not None and f is not None and st.get("sha256") == f.sha256 \
                    and st.get("size") == f.size:
                continue
            if st is not None and st.get("verified"):
                continue                # a finished file waiting for its swap (recover())
            if compat.remove(path):
                gone.append((rel, size))
                _log("maps: removed a partial download that cannot be resumed: %s (%s)"
                     % (rel, human(size)))
            catalog._drop_state(final + ".state")
        return gone

    def remove_partials(self):
        """Delete every partial download and its state; returns the bytes freed."""
        # a verified part waiting for its swap is finished first: after a cut
        # inside FAT's rename it shares its clusters with the installed file
        # and must not be removed alone (catalog.finish_swap)
        self.recover()
        n = 0
        for rel, size in self.partial_files():
            path = self._abs(rel)
            if compat.remove(path):
                n += size
            catalog._drop_state(path[:-len(".part")] + ".state")
        compat.remove(self._abs(QUEUE))
        return n

    def remove(self, pid):
        """Delete an installed pack: every file of it, and its record.
        Returns the bytes freed. Close open packs first (release_packs)."""
        p = self.packs.get(pid)
        if p is None:
            return 0
        n = 0
        for f in p["files"]:
            path = self._abs(f["path"])
            if compat.remove(path):
                n += f["size"]
            compat.remove(path + ".part")
            catalog._drop_state(path + ".state")
        del self.packs[pid]
        self.save()
        return n

    def recover(self):
        """Finish swaps a power loss interrupted (catalog.recover) in every
        known folder."""
        for d in self._dirs():
            try:
                catalog.recover(self._abs(d), any_file=True)
            except OSError:
                pass


_KINDS = {".c7m": "map", ".c7d": "dem", ".c7n": "routing", ".c7p": "postcodes"}


def _pack_meta(path, kind):
    """(name, version) from a pack's own metadata; ("", "") when unreadable."""
    try:
        if kind == "map":
            from c706.maps.pack import read_meta
            meta = read_meta(path)[1]
        elif kind == "routing":
            from c706.routing.pack import read_meta
            meta = read_meta(path)[1]
        elif kind == "postcodes":
            from c706.places.postcodes import read_meta
            meta = read_meta(path)[1]
        else:
            from c706.dem.pack import DemPack
            p = DemPack(path, 1)
            meta = p.meta
            p.close()
    except (OSError, ValueError, ImportError, MemoryError):
        return "", ""
    if not isinstance(meta, dict):
        return "", ""
    return str(meta.get("name", "")), str(meta.get("version", ""))


def assess(entry, local):
    """Set entry.state, .todo, .need, .have and .replaces from what is on
    the device."""
    todo = []
    need = 0
    have = 0
    repl = 0
    for f in entry.files:
        if local.current(f):
            continue
        todo.append(f)
        part = local.partial(f)
        have += part
        need += f.size - part
        old = local.file(f.rel)
        if old is not None:
            repl += old["size"]
    entry.todo = todo
    entry.need = need
    entry.have = have
    entry.replaces = repl
    if not todo:
        entry.state = "installed"
    elif local.file(entry.files[0].rel) is not None:
        entry.state = "update"
    elif have > 0:
        entry.state = "partial"
    else:
        entry.state = "none"
    return entry.state


class Plan:
    """What a selection downloads and what it does to the storage."""

    def __init__(self, selected, total, free, reserve=RESERVE):
        self.entries = [e for e in selected if e.todo]
        self.download = 0           # bytes to fetch
        self.replaces = 0           # bytes freed as files are swapped in
        for e in self.entries:
            self.download += e.need
            self.replaces += e.replaces
        self.total = total
        self.free = free
        self.reserve = reserve
        self.adds = self.download - self.replaces
        if self.adds < 0:
            self.adds = 0
        self.used = None if total is None or free is None else total - free
        self.free_after = None if free is None else free - self.download + self.replaces

    def fits(self):
        """Room for every file beside the ones it replaces (those go only when
        the new one is complete), with the reserve left free."""
        return self.free is None or self.free - self.download >= self.reserve

    def short_by(self):
        if self.fits():
            return 0
        return self.download + self.reserve - self.free


# ---- the download job ------------------------------------------------------------------


class _Cancelled(Exception):
    pass


class _Halt(Exception):
    """Stop the batch and keep the partial files; args[0] is the reason."""


class Flow:
    """What the transfer loop did: bytes and reads, the sizes of the reads,
    where the time went (waiting for the socket, inside the socket's read,
    writing, hashing, syncing), the signal. Counted per read at the cost of
    a few additions; sample() closes a FLOW_MS sample and summary() gives
    the two event log lines of the period since the last one."""

    def __init__(self, now):
        self.io = [0, 0, 0]         # c706.wifi.client: wait us, socket us, incomplete reads
        self.st = [0, 0, 0]         # catalog.RegionDownload: write us, hash us, sync us
        self.t0 = now               # the period the next summary covers began
        self.t5 = now               # the sample in progress began
        self.b5 = 0
        self.bytes = 0
        self.reads = 0
        self.small = 0
        self.medium = 0
        self.gap = 0                # the longest wait for one read, us
        self.rates = []             # KB/s of the period's samples (the first twelve)
        self.samples = 0
        self.lo = 0
        self.hi = 0
        self.rssi = None
        self.channel = None
        self.ram = None             # lowest internal RAM free seen in the period, bytes
        self.lines = 0
        self.t_job = now

    def read(self, n, us):
        self.reads += 1
        self.b5 += n
        if n <= FLOW_SMALL:
            self.small += 1
        elif n <= FLOW_MEDIUM:
            self.medium += 1
        if us > self.gap:
            self.gap = us

    def due(self, now):
        return compat.ticks_diff(now, self.t5) >= FLOW_MS

    def sample(self, now, rssi=None, channel=None, ram=None):
        """Close the sample; True when a summary is due."""
        dt = compat.ticks_diff(now, self.t5)
        if dt <= 0:
            return False
        kbs = self.b5 * 1000 // dt // 1024
        self.bytes += self.b5
        self.b5 = 0
        self.t5 = now
        if self.samples == 0 or kbs < self.lo:
            self.lo = kbs
        if self.samples == 0 or kbs > self.hi:
            self.hi = kbs
        self.samples += 1
        if len(self.rates) < 12:
            self.rates.append(kbs)
        if rssi is not None:
            self.rssi = rssi
            self.channel = channel
        if ram is not None and (self.ram is None or ram < self.ram):
            self.ram = ram
        age = compat.ticks_diff(now, self.t_job) // 1000
        every = FLOW_LOG_S if age <= FLOW_FAST_S else FLOW_SLOW_S
        return compat.ticks_diff(now, self.t0) >= every * 1000

    def summary(self, now, why=None):
        """The period's two lines (None when nothing was sampled), and a
        fresh period."""
        dt = compat.ticks_diff(now, self.t0)
        if self.b5:
            if compat.ticks_diff(now, self.t5) <= 0:
                self.t5 = compat.ticks_add(now, -1)
            self.sample(now)
        if self.samples == 0 or (self.reads == 0 and dt < FLOW_MS):
            # nothing was read, or the transfer ended right after a summary
            self.t0 = now
            self.rates = []
            self.samples = 0
            self.ram = None
            return None
        if dt <= 0:
            dt = 1
        if self.samples <= 12:
            per = " ".join([str(k) for k in self.rates])
        else:
            per = "%d samples, %d to %d" % (self.samples, self.lo, self.hi)
        a = "maps: flow %d.%d s: %d KB, %d KB/s (per %d s: %s)" % (
            dt // 1000, dt % 1000 // 100, self.bytes // 1024, self.bytes * 1000 // dt // 1024,
            FLOW_MS // 1000, per)
        if self.rssi is not None:
            a += ", signal %d dBm" % self.rssi
            if self.channel is not None:
                a += " channel %d" % self.channel
        if self.ram is not None:
            a += ", RAM %d KB" % (self.ram // 1024)
        if why:
            a += "; " + why
        io = self.io
        st = self.st
        used = (io[0] + io[1] + st[0] + st[1] + st[2]) // 1000
        b = ("maps: flow reads %d (%d to %d bytes, %d to %d, %d larger), %d incomplete, longest "
             "wait %d ms; ms: wait %d socket %d write %d hash %d sync %d other %d" % (
                 self.reads, self.small, FLOW_SMALL, self.medium, FLOW_MEDIUM,
                 self.reads - self.small - self.medium, io[2], self.gap // 1000,
                 io[0] // 1000, io[1] // 1000, st[0] // 1000, st[1] // 1000, st[2] // 1000,
                 dt - used if dt > used else 0))
        io[0] = io[1] = io[2] = 0
        st[0] = st[1] = st[2] = 0
        self.t0 = now
        self.bytes = 0
        self.reads = 0
        self.small = 0
        self.medium = 0
        self.gap = 0
        self.rates = []
        self.samples = 0
        self.ram = None
        return (a, b)


class JobItem:
    def __init__(self, entry):
        self.entry = entry
        self.files = list(entry.todo)
        self.size = 0
        for f in self.files:
            self.size += f.size
        self.base = 0               # bytes of its files already complete
        self.done = entry.have      # bytes complete or in partial files
        self.state = "wait"         # wait | active | done


class Job:
    def __init__(self, ins, plan):
        self.ins = ins
        self.app = ins.app
        self.root = ins.root
        self.local = ins.local
        self.items = [JobItem(e) for e in plan.entries]
        self.total = 0
        for it in self.items:
            self.total += it.size
        self.state = "running"      # running | done | stopped | cancelled
        self.reason = None          # why it stopped
        self.phase = "start"        # checking | connecting | downloading | verifying | retry
        self.note = None            # the last error, while retrying
        self.retry_in = 0
        self.current = None         # the JobItem in progress
        self.speed = 0              # bytes per second over the last seconds
        self.net_bytes = 0          # received in this job
        self.finished = []          # ids of entries completed
        self.retries = 0
        self.rehashed = 0           # bytes of partial files hashed again before a resume
        self.version = 0            # bumps when something a screen shows changed
        self._cancel = False
        self._later = None
        self._dl = None
        self._buf = None
        self._mv = None
        self._prog = None
        self._samples = []
        self._t_sample = compat.ticks_ms()
        self.t_start = self._t_sample
        self._fill = 0              # bytes in the buffer not yet written to the file
        self.flow = Flow(self._t_sample)
        self.signal = None          # (dBm, channel) at the last flow sample, for the screen

    # ---- what the screens read ---------------------------------------------------

    def done_bytes(self):
        n = 0
        for it in self.items:
            n += it.done
        return n

    def eta_s(self):
        """Seconds left at the current speed, None when unknown."""
        if self.speed <= 0:
            return None
        return (self.total - self.done_bytes()) // self.speed

    # ---- control -------------------------------------------------------------------

    def cancel(self):
        """End the batch; partial files are deleted, finished packs stay."""
        self._cancel = True

    def later(self, reason="Stopped"):
        """End the batch and keep the partial files for a resume."""
        if self._later is None:
            self._later = reason

    def stop_now(self, reason="Switched off"):
        """From App.power_off(), outside the loop: the partial file is synced
        and closed at once (the storage is unmounted next) and kept for a
        resume. The task ends at its next step, if it gets one."""
        if self.state != "running":
            return
        self.later(reason)
        try:
            self._flush(self._dl)       # what the buffer still holds
        except (OSError, catalog.DownloadError):
            pass
        self._abort_dl()

    def _stop_now(self):
        return self._cancel or self._later is not None

    def _check(self):
        if self._cancel:
            raise _Cancelled()
        if self._later is not None:
            raise _Halt(self._later)
        now = compat.ticks_ms()
        if compat.ticks_diff(now, self._t_sample) >= 1000:
            self._sample(now)

    def _sample(self, now):
        """Once a second: the speed, the ride, the battery, the power policy."""
        self._t_sample = now
        s = self._samples
        s.append((now, self.net_bytes))
        while len(s) > SPEED_WINDOW_S + 1:
            s.pop(0)
        dt = compat.ticks_diff(now, s[0][0])
        self.speed = (self.net_bytes - s[0][1]) * 1000 // dt if dt >= 1000 else 0
        self.version += 1
        app = self.app
        if app.ride.state != "stopped":
            self.later("A ride started")
        low = battery_low(app, BATTERY_STOP)
        if low is not None:
            self.later("Battery at %d %%: connect a charger" % low)
        p = getattr(app, "power", None)
        if p is not None and hasattr(p, "keep_awake"):
            p.keep_awake()              # no auto power-off during a download

    def tick(self, now=None):
        """From the download screen, every frame: the once-a-second sample
        also while no byte arrives."""
        if now is None:
            now = compat.ticks_ms()
        if self.state == "running":
            if compat.ticks_diff(now, self._t_sample) >= 1000:
                self._sample(now)
            if self.phase == "downloading" and self.flow.due(now):
                self._flow_sample(now)      # also while nothing arrives: a 0 KB/s sample

    def _count(self, n):
        self.net_bytes += n
        now = compat.ticks_ms()
        if compat.ticks_diff(now, self._t_sample) >= 1000:
            self._sample(now)
        if self.flow.due(now):
            self._flow_sample(now)

    # ---- the flow record -----------------------------------------------------------

    def _read_signal(self):
        """(dBm, channel) of the joined access point into self.signal."""
        rssi = None
        ch = None
        st = self.ins.station
        if st is not None:
            try:
                rssi = st.rssi()
                ch = st.channel()
            except (OSError, AttributeError, ValueError, TypeError):
                pass
        sig = (rssi, ch) if rssi is not None else None
        if sig != self.signal:
            self.signal = sig
            self.version += 1
        return sig

    def _flow_sample(self, now):
        sig = self._read_signal()
        if self.flow.sample(now, sig[0] if sig else None, sig[1] if sig else None, _ram()):
            self._flow_log(now)

    def _flow_log(self, now, why=None):
        fl = self.flow
        if fl.b5:
            # the sample in progress closes with the period: with the signal
            sig = self._read_signal()
            if compat.ticks_diff(now, fl.t5) <= 0:
                fl.t5 = compat.ticks_add(now, -1)
            fl.sample(now, sig[0] if sig else None, sig[1] if sig else None, _ram())
        lines = fl.summary(now, why)
        if lines is None or fl.lines >= FLOW_LINES:
            return
        fl.lines += 2
        _log(lines[0])
        _log(lines[1])

    def _flush(self, dl, last=True):
        """The buffer's bytes go to the partial file, in whole sectors from
        the start of the buffer onto a sector boundary of the file: the eMMC
        driver writes those straight from the buffer (5.6 MB/s), and copies
        anything else sector by sector (0.64 MB/s when the address is odd,
        2.2 MB/s otherwise; docs/design/map-install.md "Speed on a real
        network"). A file that ends inside a sector (a resume) is brought to
        the boundary first. last: also the bytes after the last whole
        sector; otherwise they stay at the start of the buffer. False when
        nothing was written."""
        n = self._fill
        mv = self._mv
        if not n:
            return False
        if dl is None or dl.f is None or mv is None:
            self._fill = 0
            return False
        self._fill = 0                  # whatever a failed write leaves is counted from the file
        off = dl.got % SECTOR
        if off:
            head = SECTOR - off
            if head >= n:
                if not last:
                    self._fill = n      # not a sector's worth yet
                    return False
                dl.write(mv[:n])
                return True
            dl.write(mv[:head])
            rest = bytes(mv[head:n])    # once per attempt: the rest moves to the buffer's start
            n -= head
            mv[:n] = rest
        whole = n if last else n - n % SECTOR
        if whole:
            dl.write(mv[:whole])
        if whole < n:
            rest = bytes(mv[whole:n])   # under a sector
            n -= whole
            mv[:n] = rest
            self._fill = n
        return True

    # ---- the batch -----------------------------------------------------------------

    async def run(self):
        ins = self.ins
        buf = _buffer(BUF)
        self._buf = buf
        self._mv = memoryview(buf)
        from c706.wifi.client import Progress
        self._prog = Progress()
        self._save_queue()
        try:
            for it in self.items:
                self.current = it
                it.state = "active"
                self.version += 1
                for f in it.files:
                    await self._file(it, f)
                    self.local.record(it.entry, f)
                    it.base += f.size
                    it.done = it.base
                it.state = "done"
                self.finished.append(it.entry.id)
                self._save_queue()
            self.current = None
            self.state = "done"
            compat.remove(compat.join(self.root, QUEUE))
        except _Cancelled:
            self._drop_partials()
            self.state = "cancelled"
        except _Halt as e:
            self._ended(e.args[0])
        except Exception as e:      # noqa: BLE001 - the batch must end in a known state
            self._ended("Download stopped: %s" % (type(e).__name__,))
            _log_exc("maps: download job", e)
        finally:
            if self.state == "running":         # the task itself was cancelled
                self._ended("Stopped")
            self._mv = None
            self._buf = None
            if hasattr(buf, "deinit"):
                buf.deinit()                # 8 KB of internal RAM back at once
            self.speed = 0
            self.version += 1
            ins.job_ended(self)

    def _ended(self, reason):
        """The batch ends without finishing. Cancel pressed while the attempt
        that ended it was still failing is a cancel all the same: the partial
        files go (the owner's rule); otherwise they stay for a resume."""
        if self._cancel:
            self._drop_partials()
            self.state = "cancelled"
            return
        self._abort_dl()
        self.reason = reason
        self.state = "stopped"

    def _save_queue(self):
        ids = [it.entry.id for it in self.items if it.state != "done"]
        dirs = []
        for it in self.items:
            for f in it.files:
                if f.dir not in dirs:
                    dirs.append(f.dir)
        try:
            compat.makedirs(compat.join(self.root, MAPS_DIR))
            compat.atomic_write(compat.join(self.root, QUEUE),
                                json.dumps({"version": 1, "ids": ids, "dirs": dirs}))
        except OSError:
            pass

    def _abort_dl(self):
        dl = self._dl
        self._dl = None
        if dl is not None:
            try:
                dl.abort()
            except OSError:
                pass

    def _drop_partials(self):
        """The owner's cancel rule: the partial files of the batch go."""
        dl = self._dl
        self._dl = None
        if dl is not None:
            dl.discard()
        for it in self.items:
            if it.state == "done":
                continue
            for f in it.files:
                path = compat.join(self.root, f.rel)
                compat.remove(path + ".part")
                catalog._drop_state(path + ".state")
        compat.remove(compat.join(self.root, QUEUE))

    async def _file(self, it, f):
        import asyncio
        from c706.wifi import client
        d = compat.join(self.root, f.dir)
        try:
            dl = catalog.RegionDownload(f.src, d)
        except OSError as e:
            raise _Halt(_storage_text(e))
        self._dl = dl
        fails = 0
        bad = 0
        while True:
            self._check()
            it.done = it.base + dl.offset()
            err = None
            before = self.net_bytes
            try:
                if dl.rehash_pending():
                    # the part from an earlier session: hashed once, in steps
                    self.phase = "checking"
                    self.version += 1
                    while dl.rehash_pending():
                        left = dl.rehash_pending()
                        try:
                            self.rehashed += left - dl.rehash_step(self._buf)
                        except OSError as e:
                            raise _Halt(_storage_text(e))
                        await asyncio.sleep(0)
                        self._check()
                    it.done = it.base + dl.offset()
                if dl.offset() == f.size and f.size > 0:
                    try:
                        dl.begin(416)           # complete: only the swap was missing
                    except OSError as e:
                        raise _Halt(_storage_text(e))
                else:
                    self.phase = "connecting"
                    self.version += 1
                    if not await self.ins.wifi_ok():
                        raise client.HttpError(self.ins.wifi_error() or "No Wi-Fi", "wifi")
                    await client.supervised(self._transfer(dl, f, it), self._prog,
                                            STALL_MS, self._stop_now)
                self.phase = "verifying"
                self.version += 1
                try:
                    dl.finish(before_swap=self.ins.before_swap)
                except OSError as e:
                    raise _Halt(_storage_text(e))
                self._dl = None
                self.note = None
                return
            except client.Stopped:
                self._check()                   # raises the cancel or the halt
                err = "Stopped"
            except _Halt:
                raise
            except catalog.DownloadError as e:
                # a size or checksum that does not match: the partial file is
                # gone or useless; once more from the start, then give up
                bad += 1
                dl.discard()
                self._dl = dl
                if bad >= 2:
                    raise _Halt("The file on the server does not match the map list")
                err = str(e)
            except client.HttpError as e:
                if e.kind == "insecure":
                    # packs come over HTTPS only: not retried, nothing was asked
                    # of the plain address
                    raise _Halt(REDIRECT_NOT_HTTPS if "redirect" in e.text else LIST_NOT_HTTPS)
                err = _net_text(e)
            except OSError as e:
                err = "Network error"
                _log("maps: download: %r" % (e,))
            try:
                dl.abort()
            except OSError:
                pass
            # back-off; attempts that brought bytes do not count against the limit
            fails = 0 if self.net_bytes > before else fails + 1
            if fails >= MAX_FAILS:
                raise _Halt("No connection: " + err)
            self.retries += 1
            self.note = err
            self.phase = "retry"
            wait_ms = BACKOFF_S[fails if fails < len(BACKOFF_S) else len(BACKOFF_S) - 1] * 1000
            t0 = compat.ticks_ms()
            while True:
                left = wait_ms - compat.ticks_diff(compat.ticks_ms(), t0)
                if left <= 0:
                    break
                r = (left + 999) // 1000
                if r != self.retry_in:
                    self.retry_in = r
                    self.version += 1
                await asyncio.sleep(0.1 if left > 100 else left / 1000)
                self._check()
            self.retry_in = 0

    async def _transfer(self, dl, f, it):
        from c706.wifi import client
        resp = await client.get(f.url, dl.request_headers(), tls=self.ins.tls, prog=self._prog,
                                secure_only=not self.ins.plain_http)
        try:
            if self._dl is not dl:
                raise _Halt(self._later or "Stopped")       # stopped while connecting (power-off)
            st = resp.status
            if refused(st, resp.headers):
                raise _Halt(REFUSED)        # the body (an HTML page) is never read
            if st == 200:
                if resp.length is not None and resp.length != f.size:
                    raise _Halt("The map list is out of date: get it again")
            elif st == 206:
                cr = resp.headers.get("content-range", "")
                try:
                    total = int(cr[cr.rfind("/") + 1:])
                except ValueError:
                    total = f.size          # "bytes a-b/*"
                if total != f.size:
                    raise _Halt("The map list is out of date: get it again")
            elif st == 416:
                # the server has less than our partial file: not the same file
                raise catalog.DownloadError("partial file does not match the server's")
            elif st in (401, 404, 410):
                raise _Halt("%s is not on the server (HTTP %d)" % (f.name, st))
            else:
                raise client.HttpError("HTTP %d" % st, "status")
            try:
                dl.begin(st, resp.headers)
            except OSError as e:
                raise _Halt(_storage_text(e))
            self.phase = "downloading"
            self.version += 1
            it.done = it.base + dl.offset()
            mv = self._mv
            size = len(mv)
            fl = self.flow
            resp.timing = fl.io
            dl.timing = fl.st
            us = compat.ticks_us
            diff = compat.ticks_diff
            self._fill = 0
            fl.t0 = fl.t5 = compat.ticks_ms()   # the period starts with the body
            fl.b5 = 0
            self._read_signal()
            # Reads fill the buffer and a full buffer is one write. A read
            # brings what the socket has, up to the room in the buffer: on
            # MicroPython usually all of it, on CPython one TLS record (the
            # host's are 1.4 KB and 4.2 KB at the start of a connection and
            # 16 KB later). The file is written in whole sectors, except at
            # the end.
            while True:
                fill = self._fill
                t0 = us()
                n = await resp.readinto(mv[fill:] if fill else mv)
                if self._dl is not dl:
                    # stopped from outside the loop (power-off): the file is closed
                    raise _Halt(self._later or "Stopped")
                if n:
                    fl.read(n, diff(us(), t0))
                    fill += n
                    self._fill = fill
                if fill >= size or (n == 0 and fill):
                    try:
                        self._flush(dl, n == 0)
                    except OSError as e:
                        raise _Halt(_storage_text(e))
                if n == 0:
                    break
                self._prog.note(n)
                it.done = it.base + dl.got + self._fill
                self._count(n)
            if dl.got != f.size:
                raise client.HttpError("the file ended early", "closed")
        finally:
            resp.close()
            if self._fill:
                # the attempt ended with bytes in the buffer (a dropout, a
                # stall, a stop): they belong in the file
                try:
                    self._flush(dl if self._dl is dl else None)
                except (OSError, catalog.DownloadError):
                    pass
                self._fill = 0
            if self.phase == "downloading":
                self._flow_log(compat.ticks_ms())


def _ram():
    """Internal RAM free, bytes; None where the port does not say."""
    try:
        import c7rt
        return c7rt.heap()[0]
    except (ImportError, AttributeError, TypeError, IndexError):
        return None


def _buffer(n):
    """The transfer buffer: internal DMA-capable RAM on the device (the eMMC
    driver writes whole sectors straight from it; from a PSRAM buffer it
    copies sector by sector), a bytearray elsewhere."""
    from c706.maps.arena import buffer
    b = buffer(n, dma=True)
    return b if b is not None else bytearray(n)


def _storage_text(e):
    if e.args and e.args[0] == _ENOSPC:
        return "Storage full"
    return "Storage error (%s)" % (e.args[0] if e.args else "?",)


REFUSED = "The map server refused the request"
NOT_HTTPS = "The map list's address is not HTTPS"
LIST_NOT_HTTPS = "The map list names an address that is not HTTPS"
REDIRECT_NOT_HTTPS = "The map server redirected to an address that is not HTTPS"


def refused(status, headers):
    """True for an answer that is the host's bot protection or an error
    page, not the file: a challenge (the cf-mitigated header), 403, or HTML
    where a file was asked for. It is not retried and never stored."""
    if headers.get("cf-mitigated"):
        return True
    if status == 403:
        return True
    if status in (200, 206) and headers.get("content-type", "").lower().startswith("text/html"):
        return True
    return False


def _bust(url, n):
    """url with a query that no cache has seen (the edge may hold an old
    catalog.json)."""
    return url + ("&" if "?" in url else "?") + "t=%d" % n


_NET_TEXT = {
    "dns": "The map server was not found",
    "connect": "The map server could not be reached",
    "tls": "The map server's certificate was not accepted",
    "timeout": "The map server stopped answering",
    "closed": "The connection dropped",
    "redirect": "The map server sent a bad redirect",
    "insecure": REDIRECT_NOT_HTTPS,
}


def _net_text(e):
    t = _NET_TEXT.get(e.kind)
    if t is not None:
        return t
    return e.text


def battery_low(app, limit):
    """The battery percentage when it is below limit with no supply
    confirmed, else None."""
    pct = app.tel.get("battery")
    if pct is None or pct >= limit:
        return None
    p = getattr(app, "power", None)
    try:
        if p is not None and p.supply() is not None:
            return None
    except Exception:       # noqa: BLE001 - the supply check must not stop a download
        pass
    return int(pct)


def searching(app):
    """True while a route search runs (it reads a routing pack in its own
    thread: the pack must not be replaced or deleted under it). A search
    that was cancelled counts until its thread has come back
    (route.guide.Guide.searching)."""
    g = getattr(getattr(app, "nav", None), "guide", None)
    return g is not None and g.searching()


# ---- the session ---------------------------------------------------------------------


def installer(app):
    ins = getattr(app, "map_install", None)
    if ins is None:
        ins = Installer(app)
        app.map_install = ins
    return ins


class Installer:
    def __init__(self, app):
        self.app = app
        self.root = app.root
        self.station = None
        net = getattr(app.hal, "net", None)
        if net is not None and hasattr(net, "sta_start"):
            from c706.wifi.station import station
            self.station = station(app)
        self.tls = None             # an ssl context for tests; None: client.tls_context()
        # plain HTTP for the catalogue and its files: never on the device
        # (its HAL has no such attribute); a local server in the simulator
        self.plain_http = bool(getattr(net, "plain_http", False))
        self.state = "idle"
        self.error = None
        self.catalog = None
        self.entries = []
        self.selected = []          # entry ids, in the order chosen
        self.local = Local(self.root)
        self.job = None
        self.last_job = None
        self.reload_failed = False  # new packs could not be opened: restart needed
        self.version = 0            # bumps on every change a screen shows
        self._task = None
        self._job_task = None
        self._gen = 0
        self._released = False
        self._session = False       # between open() and close(): the packs stay closed
        self._clock_set = False

    # ---- rules ---------------------------------------------------------------------

    def refusal(self):
        """(title, text) when maps cannot be installed now, else None."""
        app = self.app
        if self.root is None:
            return ("No storage", "Maps need the device's storage")
        if self.station is None:
            return ("Wi-Fi not available", "This device has no Wi-Fi")
        if app.ride.state != "stopped":
            return ("End the ride first", "Maps are installed while no ride is recording")
        hs = getattr(app, "hotspot", None)
        if hs is not None and hs.state in ("starting", "on"):
            return ("Stop the Wi-Fi hotspot first", "The hotspot and map downloads share the radio")
        nav = getattr(app, "nav", None)
        if nav is not None and nav.busy():
            return ("A route is being imported", "Try again when it is done")
        if searching(app):
            return ("A route is being found", "Try again when it is done")
        return None

    def active(self):
        """True while the installer has the radio or may change pack files:
        between open() and close(), and while a download job runs. The route
        search does not start then (route.guide, Guide._refused: "Wi-Fi is
        on", the link's err `wifi`)."""
        return self._session or self.job is not None

    def battery_refusal(self):
        low = battery_low(self.app, BATTERY_START)
        if low is None:
            return None
        return ("Connect a charger", "Battery at %d %%: a download needs a charger below %d %%"
                % (low, BATTERY_START))

    # ---- Wi-Fi and the catalogue -----------------------------------------------------

    def _set(self, state, error=None):
        self.state = state
        self.error = error
        self.version += 1

    def _spawn(self, coro):
        import asyncio
        self._gen += 1
        t = self._task
        if t is not None:
            try:
                t.cancel()          # one at a time: a new request replaces the last
            except (RuntimeError, AttributeError):
                pass
        try:
            self._task = asyncio.create_task(coro)
        except RuntimeError:
            coro.close()            # no running loop (tests drive the coroutines)
            self._task = None
        return self._task

    def open_task(self):
        return self._spawn(self.open())

    def join_task(self, ssid, password):
        return self._spawn(self.join(ssid, password))

    async def open(self):
        """Join a saved network in range and get the catalogue. Ends in
        "ready", "need_wifi" (the rider picks a network) or "error"."""
        gen = self._gen
        # the map's packs are closed for the whole session: their staging
        # buffers are 16 KB of the internal RAM that Wi-Fi and TLS need, and
        # their files may be replaced
        self._session = True
        self.release_packs()
        self.local.recover()
        st = self.station
        self._set("wifi")
        ok = await st.auto_connect()
        if gen != self._gen:
            return False
        if not ok:
            if st.state == "failed":
                self._set("need_wifi", st.error)
            else:
                self._set("need_wifi")
            return False
        return await self.load_catalog()

    async def join(self, ssid, password):
        gen = self._gen
        self._set("wifi")
        ok = await self.station.connect(ssid, password)
        if gen != self._gen:
            return False
        if not ok:
            self._set("need_wifi", self.station.error)
            return False
        return await self.load_catalog()

    async def wifi_ok(self):
        """Joined, or joined again after a drop (the download job asks before
        every attempt)."""
        st = self.station
        if st is None:
            return True
        if st.check():
            return True
        ssid = st.ssid
        if ssid is None:
            names = st.saved.names()
            if not names:
                return False
            ssid = names[0]
        return await st.connect(ssid, None, save=False)

    def wifi_error(self):
        st = self.station
        return st.error if st is not None else None

    def _trust_load(self):
        """Start the certificate check with the group of roots that fitted
        last time (kept with the saved networks)."""
        st = self.station
        if st is None or self.tls is not None:
            return
        from c706.wifi import client
        client.set_trust_group(st.saved.root)

    def _trust_save(self):
        st = self.station
        if st is None or self.tls is not None:
            return
        from c706.wifi import client
        g = client.trust_group()
        if g != st.saved.root:
            st.saved.root = g
            st.saved.save()

    def _sync_clock(self, utc=None):
        """mbedtls checks certificate dates against the system clock, which
        nothing else sets: give it the device's time."""
        net = getattr(self.app.hal, "net", None)
        f = getattr(net, "set_clock", None)
        if f is None:
            return
        if utc is None:
            try:
                utc = self.app.clock.utc()
            except AttributeError:
                utc = None
        if utc and utc >= CLOCK_FLOOR:
            f(utc)
            self._clock_set = True

    async def _net_time(self, url):
        """The one plain-HTTP request the installer makes: the Date header of
        the catalogue host's answer to "GET /", when the device has no time
        at all and the certificate's dates cannot be checked without one. The
        date goes to the TLS stack's clock and nowhere else: the answer is
        not authenticated, so its status, its other headers, its Location and
        its body are not used, no redirect is followed, and the device's own
        clock is not set from it (that comes from the catalogue's HTTPS
        answer, load_catalog())."""
        from c706.wifi import client
        scheme, host, port, _path = client.split_url(url)
        # the plain-HTTP port of an HTTPS address is 80 (the real host answers
        # there with a redirect, which carries the date too)
        plain = "http://" + host + ("/" if scheme == "https" or port == 80 else ":%d/" % port)
        prog = client.Progress()
        try:
            resp = await client.supervised(client.request(plain, None, None, prog),
                                           prog, CATALOG_STALL_MS)
        except (client.HttpError, OSError):
            return False
        resp.close()
        t = client.parse_http_date(resp.headers.get("date", ""))
        if t is None:
            return False
        self._sync_clock(t)
        return True

    async def load_catalog(self):
        from c706.wifi import client
        gen = self._gen
        self._set("catalog")
        url = catalog_url(self.app)
        secure = not self.plain_http
        if secure and not catalog.is_https(url):
            self._set("error", NOT_HTTPS)       # nothing is requested
            return False
        self._sync_clock()
        tried_time = self._clock_set
        self._trust_load()
        # the edge may hold an old catalog.json: ask past its cache
        try:
            n = self.app.clock.utc() or compat.ticks_ms()
        except AttributeError:
            n = compat.ticks_ms()
        fetch = _bust(url, n)
        while True:
            prog = client.Progress()
            try:
                status, hdrs, body = await client.supervised(
                    client.get_bytes(fetch, CATALOG_MAX, self.tls, prog, secure_only=secure,
                                     headers={"Cache-Control": "no-cache"}),
                    prog, CATALOG_STALL_MS)
            except client.HttpError as e:
                if gen != self._gen:
                    return False
                if e.kind == "tls" and not tried_time:
                    tried_time = True       # no clock yet: the certificate's dates fail
                    if await self._net_time(url):
                        continue
                _log("maps: catalogue: %s (%s)" % (e.text, e.kind))
                self._set("error", _net_text(e))
                return False
            except OSError as e:
                if gen != self._gen:
                    return False
                _log("maps: catalogue: %r" % (e,))
                self._set("error", "The map list could not be fetched")
                return False
            break
        if gen != self._gen:
            return False
        self._trust_save()
        if refused(status, hdrs):
            self._set("error", REFUSED)
            return False
        if status != 200:
            self._set("error", "The map list is not available (HTTP %d)" % status)
            return False
        try:
            cat = catalog.parse(body, base_url=url, secure=secure)
        except catalog.InsecureCatalog:
            self._set("error", LIST_NOT_HTTPS)
            return False
        except Exception as e:      # noqa: BLE001 - whatever a catalogue holds, the screen gets an answer
            _log("maps: catalogue: %r" % (e,))
            self._set("error", "The map list could not be read")
            return False
        body = None
        if secure:
            self._clock_from(hdrs)
        self.catalog = cat
        self.entries = entries(cat)
        if self.job is None:
            self.local.sweep(self.entries)
        self.refresh()
        self._set("ready")
        return True

    def _clock_from(self, hdrs):
        """A device with no time at all takes the Date of the catalogue's
        HTTPS answer (an authenticated server) as its clock's network time."""
        clk = self.app.clock
        try:
            t = clk.utc()
            if t and t >= CLOCK_FLOOR:
                return
        except AttributeError:
            return
        from c706.wifi import client
        t = client.parse_http_date(hdrs.get("date", ""))
        if t is not None and hasattr(clk, "set_net"):
            clk.set_net(t)

    # ---- selection -----------------------------------------------------------------

    def refresh(self):
        """Entry states from what is on the device now."""
        self.local.load()
        ids = []
        for e in self.entries:
            assess(e, self.local)
            if e.id in self.selected and e.todo:
                ids.append(e.id)
        self.selected = ids
        self.version += 1

    def entry(self, eid):
        for e in self.entries:
            if e.id == eid:
                return e
        return None

    def toggle(self, eid):
        e = self.entry(eid)
        if e is None or not e.todo:
            return False
        if eid in self.selected:
            self.selected.remove(eid)
        else:
            self.selected.append(eid)
        self.version += 1
        return True

    def queued(self):
        """Entry ids of a batch that did not finish (a restart, "Later")."""
        q = _read_json(compat.join(self.root, QUEUE)) if self.root is not None else None
        ids = q.get("ids") if q else None
        if not isinstance(ids, list):
            return []
        return [i for i in ids if isinstance(i, str)]

    def select_queued(self):
        """Select what the unfinished batch still needs; the count."""
        self.selected = []
        for i in self.queued():
            e = self.entry(i)
            if e is not None and e.todo:
                self.selected.append(i)
        self.version += 1
        return len(self.selected)

    def plan(self):
        total, free = storage(self.root)
        sel = []
        for i in self.selected:
            e = self.entry(i)
            if e is not None:
                sel.append(e)
        return Plan(sel, total, free)

    # ---- the job ---------------------------------------------------------------------

    def start(self, plan):
        """Start downloading plan as a task; returns the Job."""
        import asyncio
        self.release_packs()
        job = Job(self, plan)
        self.job = job
        self.last_job = job
        self.version += 1
        p = getattr(self.app, "power", None)
        if p is not None and hasattr(p, "dim_hold"):
            p.dim_hold = DIM_AFTER_S
        coro = job.run()
        try:
            self._job_task = asyncio.create_task(coro)
        except RuntimeError:
            coro.close()                # no running loop (tests await job.run() themselves)
            self._job_task = None
        return job

    def job_ended(self, job):
        if self.job is job:
            self.job = None
        self._job_task = None
        p = getattr(self.app, "power", None)
        if p is not None and hasattr(p, "dim_hold"):
            p.dim_hold = None
            if hasattr(p, "wake"):
                p.wake("download")
        if not self._session:
            self.restore_packs()        # the list was left while the job ended
        if job.state != "stopped":
            self.selected = []          # a stopped batch stays chosen for "Try again"
        self.refresh()

    def before_swap(self, rid, final):
        self.release_packs()

    def release_packs(self):
        """Close the open map and elevation packs: their files are about to
        be replaced or removed (FAT has no open-file protection)."""
        if self._released:
            return
        self._released = True
        try:
            from c706.ui.pages.map import release_packs
            release_packs(self.app)
        except ImportError:
            pass
        nav = getattr(self.app, "nav", None)
        if nav is not None and hasattr(nav, "dem_changed"):
            nav.dem_changed()

    def restore_packs(self):
        """Open the packs again so the map shows the new ones without a
        restart (when the session ends). reload_failed is set when that did
        not work."""
        if not self._released:
            return
        self._released = False
        nav = getattr(self.app, "nav", None)
        if nav is not None and hasattr(nav, "dem_changed"):
            nav.dem_changed()
        try:
            from c706.ui.pages.map import reload_packs
            self.reload_failed = not reload_packs(self.app)
        except ImportError:
            pass
        except Exception as e:      # noqa: BLE001 - a restart loads them
            self.reload_failed = True
            _log_exc("maps: reload", e)

    def remove(self, pid):
        """Delete an installed pack and reopen the rest. Bytes freed."""
        self.release_packs()
        try:
            n = self.local.remove(pid)
        finally:
            self.restore_packs()
        self.refresh()
        return n

    def remove_partials(self):
        n = self.local.remove_partials()
        self.refresh()
        return n

    def power_off(self):
        """The unit is switching off: a running download's partial file is
        synced and closed before the storage is unmounted (App.power_off())."""
        if self.job is not None:
            self.job.stop_now()

    def close(self):
        """Leave the installer: tasks ended, Wi-Fi off. A running job stops
        and keeps its partial files."""
        self._gen += 1
        t = self._task
        self._task = None
        if t is not None:
            try:
                t.cancel()
            except (RuntimeError, AttributeError):
                pass
        self._session = False
        if self.job is not None:
            self.job.later("Closed")    # job_ended() opens the packs again
        if self.station is not None:
            self.station.stop()
        try:
            from c706.wifi import client
            client.drop_tls()
        except ImportError:
            pass
        self.catalog = None
        self.entries = []
        self.selected = []
        if self.job is None:
            self.restore_packs()
        self._set("idle")


def _log(msg):
    print(msg)
    try:
        from c706.diag import evlog
        evlog.log(msg)
    except ImportError:
        pass


def _log_exc(what, e):
    _log("%s: %r" % (what, e))
    try:
        from c706.diag import crashlog
        crashlog.record("exception", what, tb=crashlog.format_exc(e))
    except Exception:       # noqa: BLE001
        pass
