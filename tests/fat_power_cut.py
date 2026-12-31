# SPDX-License-Identifier: GPL-3.0-or-later
"""Not a test module: a script for the MicroPython unix port, run by
tests/test_install_fat.py. A map download (maps.catalog.RegionDownload) onto
the firmware's own FatFs over a RAM block device that logs every sector
write, then the power cut at chosen writes: the medium as it was after
write k is mounted again and judged.

    micropython -X heapsize=600m fat_power_cut.py SRC fat16|fat32 [nosync]
    micropython -X heapsize=600m fat_power_cut.py SRC fat16|fat32 swap [oldswap]

fat16: 80 MB, 4 KB clusters, no partition table. fat32: 4.3 GB (sparse),
32 KB clusters, a partition table and an FSInfo sector, as a formatted eMMC
has. nosync: the download as it was before the fix (never synced). swap:
the cut inside the rename that installs a finished file (swap_cuts());
oldswap: recovered as before the fix.

Prints "KEY value ..." lines; the test reads them.
"""

import os
import sys

sys.path.insert(0, sys.argv[1])
from c706.maps import catalog  # noqa: E402

SEC = 512
KIND = sys.argv[2]
NOSYNC = "nosync" in sys.argv
ZERO = bytes(SEC)
TOTAL = 7 * 1024 * 1024 + 1234          # the file; the cut comes before its end
SENT = 6 * 1024 * 1024 + 300 * 1024     # received when the log ends


class Sparse:
    """A sparse RAM block device; with .log set, an undo record per sector written."""

    def __init__(self, nsec, blocks=None):
        self.n = nsec
        self.b = blocks if blocks is not None else {}
        self.log = None
        self.reads = 0
        self.writes = 0

    def readblocks(self, n, buf, off=0):
        mv = memoryview(buf)
        for i in range(len(buf) // SEC):
            mv[i * SEC:(i + 1) * SEC] = self.b.get(n + i, ZERO)
        self.reads += len(buf) // SEC

    def writeblocks(self, n, buf, off=0):
        mv = memoryview(buf)
        for i in range(len(buf) // SEC):
            if self.log is not None:
                self.log.append((n + i, self.b.get(n + i)))
            self.b[n + i] = bytes(mv[i * SEC:(i + 1) * SEC])
        self.writes += len(buf) // SEC

    def ioctl(self, op, arg):
        if op == 4:
            return self.n
        if op == 5:
            return SEC
        return 0


def u16(b, o):
    return b[o] | (b[o + 1] << 8)


def u32(b, o):
    return b[o] | (b[o + 1] << 8) | (b[o + 2] << 16) | (b[o + 3] << 24)


def fat_scan(bd):
    """(FAT type, cluster bytes, clusters allocated, clusters free, FSInfo
    free count or None) read from the raw volume, not through FatFs."""
    s0 = bd.b.get(0, ZERO)
    part = 0
    if s0[0] not in (0xEB, 0xE9):       # a partition table: the first partition
        part = u32(s0, 454)
        s0 = bd.b.get(part, ZERO)
    spc = s0[13]
    rsvd = u16(s0, 14)
    rootent = u16(s0, 17)
    tot = u16(s0, 19) or u32(s0, 32)
    fatsz = u16(s0, 22) or u32(s0, 36)
    first = rsvd + s0[16] * fatsz + (rootent * 32 + SEC - 1) // SEC
    ncl = (tot - first) // spc
    typ = 32 if ncl >= 65525 else 16
    w = 4 if typ == 32 else 2
    per = SEC // w
    used = 0
    for c in range(2, ncl + 2):
        sec = bd.b.get(part + rsvd + c // per)
        if sec is None:
            continue
        o = (c % per) * w
        if ((u32(sec, o) & 0x0FFFFFFF) if typ == 32 else u16(sec, o)):
            used += 1
    fsi = u32(bd.b.get(part + 1, ZERO), 488) if typ == 32 else None
    return typ, spc * SEC, used, ncl - used, fsi


def free(path):
    st = os.statvfs(path)
    return st[0] * st[3]


def wipe(path):
    for e in os.ilistdir(path):
        p = path + "/" + e[0]
        if e[1] & 0x4000:
            wipe(p)
            os.rmdir(p)
        else:
            os.remove(p)


# the file's content: position p holds PAT[p % len(PAT)]
PAT = bytes(((i * 7 + (i >> 8)) * 3 + 1) & 0xFF for i in range(65521))
PAT2 = PAT + PAT


def data(pos, n):
    o = pos % len(PAT)
    return memoryview(PAT2)[o:o + n]


def sha_of(total):
    import hashlib
    h = hashlib.sha256()
    p = 0
    while p < total:
        n = min(8192, total - p)
        h.update(data(p, n))
        p += n
    return "".join("%02x" % x for x in h.digest())


class R:
    id = "gb"
    url = "https://maps.example/gb.c7m"
    version = "1"
    size = TOTAL
    sha256 = sha_of(TOTAL)

    def filename(self):
        return "gb.c7m"


# chunk sizes as a TLS stream gives them: mostly not whole sectors
SIZES = (8192, 8192, 1369, 8192, 4096, 8192, 2731, 8192, 8192, 16)

NSEC = 160000 if KIND == "fat16" else 9000000


# ---- "swap": the power cut inside the rename that installs a finished file ----------------------

SWAP_SIZE = 300 * 1024 + 77


class RS:
    id = "gb"
    url = "https://maps.example/gb.c7m"
    version = "1"
    size = SWAP_SIZE
    sha256 = sha_of(SWAP_SIZE)

    def filename(self):
        return "gb.c7m"


def exists(path):
    try:
        os.stat(path)
        return True
    except OSError:
        return False


def swap_cuts(old):
    """Download a file to its end, log the sector writes of finish() (state
    marked verified, the rename, the state removed) and cut after each of
    them, in folders filled to several levels: FatFs's rename is two sector
    writes when the new directory entry and the old one lie in different
    sectors, and between them both names are on the same clusters. Each cut
    medium is recovered (old: as it was done before, a rename of the part
    onto the file), then the volume is written to, and every installed file
    is read back."""
    cuts = twins = bad = installed = 0
    for fill in (0, 5, 9, 11, 12, 13, 14, 15, 16, 22):
        b = Sparse(NSEC)
        os.VfsFat.mkfs(b)
        os.mount(os.VfsFat(b), "/sw")
        os.mkdir("/sw/c706")
        os.mkdir("/sw/c706/maps")
        for i in range(fill):
            with open("/sw/c706/maps/f%02d.bin" % i, "wb") as f:
                f.write(b"filler")
        d = catalog.RegionDownload(RS(), "/sw/c706/maps")
        d.begin(200, {})
        while d.got < SWAP_SIZE:
            d.write(data(d.got, min(8192, SWAP_SIZE - d.got)))
        b.log = []
        d.finish()
        lg = b.log
        b.log = None
        os.umount("/sw")
        for k in range(len(lg) + 1):
            blocks = dict(b.b)
            for j in range(len(lg) - 1, k - 1, -1):
                n, was = lg[j]
                if was is None:
                    blocks.pop(n, None)
                else:
                    blocks[n] = was
            img = Sparse(NSEC, blocks)
            os.mount(os.VfsFat(img), "/cut")
            final = "/cut/c706/maps/gb.c7m"
            part = final + ".part"
            cuts += 1
            if exists(part) and exists(final) and os.stat(part)[6] == os.stat(final)[6]:
                twins += 1
            if old:
                if exists(part) and exists(final + ".state"):
                    import json
                    with open(final + ".state") as f:
                        st = json.loads(f.read() or "{}")
                    if st.get("verified"):
                        try:
                            os.rename(part, final)
                        except OSError:
                            os.remove(final)
                            os.rename(part, final)
                        os.remove(final + ".state")
            else:
                catalog.recover("/cut/c706/maps", any_file=True)
            # the device goes on: a ride is written
            with open("/cut/c706/ride.fit", "wb") as f:
                for _ in range(2 * SWAP_SIZE // 4096):
                    f.write(b"\xaa" * 4096)
            ok = True
            if exists(final):
                installed += 1
                try:
                    ok = catalog.verify_file(final, RS.sha256, SWAP_SIZE)
                except OSError:
                    ok = False              # its chain runs into clusters that are not its own
            if exists(part) and exists(final):
                ok = False                  # two names left: one of them will be removed some day
            with open("/cut/c706/ride.fit", "rb") as f:
                while True:
                    blk = f.read(4096)
                    if not blk:
                        break
                    if blk != b"\xaa" * len(blk):
                        ok = False
                        break
            if not ok:
                bad += 1
            os.umount("/cut")
    print("SWAP cuts %d twins %d bad %d installed %d" % (cuts, twins, bad, installed))


if "swap" in sys.argv:
    swap_cuts("oldswap" in sys.argv)
    sys.exit(0)

bd = Sparse(NSEC)
os.VfsFat.mkfs(bd)
os.mount(os.VfsFat(bd), "/sd")
os.mkdir("/sd/c706")
os.mkdir("/sd/c706/maps")
with open("/sd/c706/maps/other.c7m", "wb") as f:      # a pack that is already there
    f.write(bytes(100000))
os.umount("/sd")
BASE = fat_scan(bd)
CLUSTER = BASE[1]
print("VOLUME fat %d cluster %d used %d" % (BASE[0], CLUSTER, BASE[2]))
assert BASE[0] == (16 if KIND == "fat16" else 32), BASE
os.mount(os.VfsFat(bd), "/sd")

dl = catalog.RegionDownload(R(), "/sd/c706/maps")
if NOSYNC:
    dl.sync = lambda: None
dl.begin(200, {"etag": '"v1"'})
bd.log = []
synced = [0]                # sizes the file had at a sync
sync_ops = [0, 0, 0]        # syncs, sector writes, sector reads
real_sync = dl.sync


def counted_sync():
    r, w = bd.reads, bd.writes
    real_sync()
    sync_ops[0] += 1
    sync_ops[1] += bd.writes - w
    sync_ops[2] += bd.reads - r
    synced.append(dl.got)


if not NOSYNC:
    dl.sync = counted_sync
progress = []               # (sector writes so far, bytes received)
i = 0
w0 = bd.writes
while dl.got < SENT:
    n = SIZES[i % len(SIZES)]
    i += 1
    dl.write(data(dl.got, n))
    progress.append((len(bd.log), dl.got))
GOT = dl.got
log = bd.log
bd.log = None
FULL = len(log)
print("TRANSFER received %d sector_writes %d syncs %d sync_writes %d sync_reads %d" % (
    GOT, bd.writes - w0, sync_ops[0], sync_ops[1], sync_ops[2]))


def at(k):
    """The medium after the first k sector writes of the transfer."""
    b = dict(bd.b)
    for j in range(FULL - 1, k - 1, -1):
        n, old = log[j]
        if old is None:
            b.pop(n, None)
        else:
            b[n] = old
    return Sparse(NSEC, b)


def received_at(k):
    g = 0
    for w, got in progress:
        if w > k:
            break
        g = got
    return g


def judge(k):
    """(size of the partial file, where a new object resumes, bytes of the
    volume that belong to no file, how much more free space FatFs reports
    than the FAT has)."""
    img = at(k)
    _t, cb, used, fr, _f = fat_scan(img)
    os.mount(os.VfsFat(img), "/after")
    size = 0
    for e in os.ilistdir("/after/c706/maps"):
        if e[0] == "gb.c7m.part":
            size = e[3]
    reported = free("/after")
    off = catalog.RegionDownload(R(), "/after/c706/maps").offset()
    wipe("/after")              # every file deleted: what stays allocated is lost
    os.umount("/after")
    lost = (fat_scan(img)[2] - (1 if BASE[0] == 32 else 0)) * cb
    return size, off, lost, reported - fr * cb


# cuts: spread over the transfer, and every sector write around the first
# two syncs and a later one (the directory entry, the FAT and the free count
# reach the medium one sector at a time there)
cuts = list(range(0, FULL + 1, max(1, FULL // 48)))
marks = [w for w, got in progress if got in synced[1:3] or got in synced[-1:]]
for m in marks:
    cuts.extend(range(max(0, m - 10), min(FULL, m + 6) + 1))
cuts = sorted(set(cuts))
worst = [0, 0, 0, 0]        # lost, drift, behind, cuts with a lost cluster
for k in cuts:
    size, off, lost, drift = judge(k)
    if not NOSYNC:
        assert size in synced, ("size is not one a sync wrote", k, size)
    assert off == size, ("resume is not at the file's size", k, off, size)
    worst[0] = max(worst[0], lost)
    worst[1] = max(worst[1], abs(drift))
    worst[2] = max(worst[2], received_at(k) - size)
    if lost:
        worst[3] += 1
print("CUTS n %d worst_lost %d worst_drift %d worst_behind %d with_lost %d" % (
    len(cuts), worst[0], worst[1], worst[2], worst[3]))

# the cut at the end of the log: nothing closed, as the review's test did
size, off, lost, drift = judge(FULL)
print("END part %d resume %d lost %d drift %d" % (size, off, lost, drift))


def finish_from(k, how):
    """After the cut at k: a new session resumes the file to its end
    ("resume"), or the partial is cancelled ("cancel"). Returns the clusters
    allocated beyond the volume's start, after the pack was deleted again
    (resume) or the partial discarded (cancel): 0 means nothing was lost."""
    img = at(k)
    os.mount(os.VfsFat(img), "/re")
    d = catalog.RegionDownload(R(), "/re/c706/maps")
    held = None
    if how == "cancel":
        d.discard()
    else:
        buf = bytearray(8192)
        while d.rehash_pending():
            d.rehash_step(buf)
        start = d.offset()
        if start:
            d.begin(206, {"Content-Range": "bytes %d-%d/%d" % (start, TOTAL - 1, TOTAL)})
        else:
            d.begin(200, {})
        j = 0
        while d.got < TOTAL:
            n = min(SIZES[j % len(SIZES)], TOTAL - d.got)
            j += 1
            d.write(data(d.got, n))
        path = d.finish()
        assert catalog.verify_file(path, R.sha256, TOTAL)
        reported = free("/re")
        os.umount("/re")
        t = fat_scan(img)
        DRIFT.append(reported - t[3] * t[1])
        # the finished pack holds exactly its own clusters
        held = fat_scan(img)[2] - BASE[2] - (TOTAL + CLUSTER - 1) // CLUSTER
        os.mount(os.VfsFat(img), "/re")
        os.remove(path)
    os.umount("/re")
    return held, fat_scan(img)[2] - BASE[2]


DRIFT = []                  # after each resume: free space FatFs reports beyond what the FAT has
if not NOSYNC:
    first = marks[0]
    for name, k in (("first-sync", first), ("middle", cuts[len(cuts) // 2]), ("end", FULL)):
        held, left = finish_from(k, "resume")
        print("RESUME %s extra_while_installed %d left_after_delete %d" % (name, held, left))
        _h, left = finish_from(k, "cancel")
        print("CANCEL %s left %d" % (name, left))
    print("DRIFT after_resume %d" % max(abs(x) for x in DRIFT))

# the unit is switched off: the job's abort() runs, then the unmount; cut right after
if not NOSYNC:
    bd.log = []
    dl.abort()
    k = len(bd.log)
    img = Sparse(NSEC, dict(bd.b))
    bd.log = None
    os.mount(os.VfsFat(img), "/off")
    size = os.stat("/off/c706/maps/gb.c7m.part")[6]
    off = catalog.RegionDownload(R(), "/off/c706/maps").offset()
    print("POWEROFF part %d resume %d received %d abort_writes %d" % (size, off, GOT, k))
