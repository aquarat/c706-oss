# SPDX-License-Identifier: GPL-3.0-or-later
"""Power cuts inside a rename and inside compat.atomic_write, on the
firmware's own FatFs (the MicroPython unix port over a RAM disk that keeps a
copy of the medium after every block write). fable review 261230: ride-1
(the remainder: every user of atomic_write) and the unconfirmed suspicion
that a cut inside f_rename leaves two names on one cluster chain.

The suspicion is confirmed here: when the old and the new directory entry
lie in different sectors, the rename is two block writes, and between them
both names exist on the same clusters. Removing one frees the clusters
under the other. compat.unshare() and recorder.unshare() (run first at
start) separate such names; the tests cut the recovery itself at every block
write as well."""

import os
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
MPY = os.environ.get("C706_MPUNIX", os.path.join(ROOT, "build", "mpunix", "micropython"))

COMMON = r'''
import sys, os
sys.path.insert(0, sys.argv[1])
SEC = 512


class Ram:
    def __init__(self, n=None, data=None):
        self.data = data if data is not None else bytearray(n * SEC)
        self.snaps = None
    def readblocks(self, n, buf, off=0):
        buf[:] = memoryview(self.data)[n * SEC + off:n * SEC + off + len(buf)]
    def writeblocks(self, n, buf, off=0):
        self.data[n * SEC + off:n * SEC + off + len(buf)] = buf
        if self.snaps is not None:
            self.snaps.append(bytes(self.data))
    def ioctl(self, op, arg):
        if op == 4:
            return len(self.data) // SEC
        if op == 5:
            return SEC
        return 0


_n = [0]


def mounted(image):
    """A copy of the medium as it was, mounted: (block device, mount point)."""
    _n[0] += 1
    bd = Ram(data=bytearray(image))
    mnt = "/m%d" % _n[0]
    os.mount(os.VfsFat(bd), mnt)
    return bd, mnt


def junk(mnt, name="junk.bin", n=40000):
    """The next file that is written: it takes the first free clusters."""
    with open(mnt + "/" + name, "wb") as f:
        f.write(bytes([0xEE]) * n)
'''

RIDE_SCRIPT = COMMON + r'''
from c706 import compat
from c706 import main as M
from c706.compat import ManualClock
from c706.record import fit, recorder
from c706.telemetry.profile import Profile
from c706.telemetry.ride import Ride
from c706.telemetry.store import Telemetry

fill = int(sys.argv[2])
fix = sys.argv[3] == "fix"
T0 = 1798632000
bd = Ram(2048)                      # 1 MB of FAT
os.VfsFat.mkfs(bd)
os.mount(os.VfsFat(bd), "/sd")
os.mkdir("/sd/c706")
os.mkdir("/sd/c706/rides")
for i in range(fill):               # other rides: the folder's entries span sectors
    with open("/sd/c706/rides/2026010%d-080000.fit" % i, "wb") as f:
        f.write(bytes(100))
clock = ManualClock(utc=T0, ticks=1000)
tel = Telemetry(clock)
ride = Ride(tel, Profile({"tz_min": 0}))
rec = recorder.Recorder(tel, ride, "/sd")
ride.start()
for t in range(300):
    tel.put("power", 180 + (t % 40))
    tel.put("speed", 8.0)
    clock.advance(1000)
    ride.tick()
real = compat.rename


def rename(a, b):
    if a.endswith(".fit.part") and b.endswith(".fit"):
        bd.snaps = []               # the rename that gives the ride its name at Save
        try:
            return real(a, b)
        finally:
            globals()["snaps"] = bd.snaps
            bd.snaps = None
    return real(a, b)


compat.rename = rename
ride.stop()
compat.rename = real
assert rec.result.state == recorder.SAVE_COMPLETE
name = rec.last_path.rsplit("/", 1)[-1]
want = open(rec.last_path, "rb").read()


def start(mnt):
    """What the firmware does with the rides folder at start."""
    if fix:
        M.sweep_rides(mnt)
    else:
        # as before the fix: no separation of the names
        from c706.record import merge
        merge.recover(mnt)
        recorder.sweep(mnt)
    recorder.recover(mnt)


def verdict(mnt):
    d = mnt + "/c706/rides"
    names = sorted(n for n in os.listdir(d) if n.startswith(name[:15]))
    junk(mnt)
    try:
        got = open(d + "/" + name, "rb").read()
    except OSError:
        return "gone %s" % names
    if got != want:
        return "changed (%d junk bytes) %s" % (sum(1 for x in got if x == 0xEE), names)
    if names != [name]:
        return "extra %s" % names
    try:
        if fit.check(d + "/" + name) != (300, 1):
            return "check"
    except ValueError as e:
        return "check %s" % e
    return "ok"


two = 0
bad = []
inner = 0
k = 0
for s in snaps:
    k += 1
    b, mnt = mounted(s)
    names = [n for n in os.listdir(mnt + "/c706/rides") if n.startswith(name[:15])]
    both = name in names and (name + ".part") in names
    if both:
        two += 1
    b.snaps = []
    start(mnt)
    steps = b.snaps
    b.snaps = None
    v = verdict(mnt)
    if v != "ok":
        bad.append("cut %d of the rename: %s" % (k, v))
    os.umount(mnt)
    if both and fix:
        # the same start, cut after each of its own block writes
        j = 0
        for s2 in steps:
            j += 1
            inner += 1
            b2, m2 = mounted(s2)
            start(m2)
            v = verdict(m2)
            if v != "ok":
                bad.append("cut %d of the rename, cut %d of the start after it: %s" % (k, j, v))
            os.umount(m2)
print("RESULT writes=%d two_names=%d inner=%d bad=%d" % (len(snaps), two, inner, len(bad)))
for line in bad[:8]:
    print("BAD " + line)
'''

MERGE_SCRIPT = COMMON + r'''
from c706 import compat
from c706 import main as M
from c706.compat import ManualClock
from c706.record import fit, merge, recorder
from c706.telemetry.profile import Profile
from c706.telemetry.ride import Ride
from c706.telemetry.store import Telemetry

fill = int(sys.argv[2])
fix = sys.argv[3] == "fix"
T0 = 1798632000
bd = Ram(2048)
os.VfsFat.mkfs(bd)
os.mount(os.VfsFat(bd), "/sd")
os.mkdir("/sd/c706")
os.mkdir("/sd/c706/rides")
for i in range(fill):
    with open("/sd/c706/rides/2026010%d-080000.fit" % i, "wb") as f:
        f.write(bytes(100))


def one(t0):
    clock = ManualClock(utc=t0, ticks=1000)
    tel = Telemetry(clock)
    ride = Ride(tel, Profile({"tz_min": 0}))
    rec = recorder.Recorder(tel, ride, "/sd")
    ride.start()
    for t in range(120):
        tel.put("power", 180 + (t % 40))
        tel.put("speed", 8.0)
        clock.advance(1000)
        ride.tick()
    ride.stop()
    return rec.last_path.rsplit("/", 1)[-1][:-4]


ids = [one(T0), one(T0 + 400)]
real = compat.rename


def rename(a, b):
    if a.endswith(".fit.mrg"):
        bd.snaps = []               # the rename that gives the merged ride its name
        try:
            return real(a, b)
        finally:
            globals()["snaps"] = bd.snaps
            bd.snaps = None
    return real(a, b)


compat.rename = rename
m = merge.Merge("/sd", ids)
rid = m.run()
compat.rename = real
assert rid is not None, m.error
name = rid + ".fit"
want = open("/sd/c706/rides/" + name, "rb").read()


def start(mnt):
    if fix:
        M.sweep_rides(mnt)
    else:
        merge.recover(mnt)
        recorder.sweep(mnt)
    recorder.recover(mnt)


def verdict(mnt):
    d = mnt + "/c706/rides"
    names = sorted(n for n in os.listdir(d) if n.startswith("20261230"))
    junk(mnt)
    try:
        got = open(d + "/" + name, "rb").read()
    except OSError:
        return "gone %s" % names
    if got != want:
        return "changed (%d junk bytes) %s" % (sum(1 for x in got if x == 0xEE), names)
    if names != [name]:
        return "extra %s" % names
    try:
        if fit.check(d + "/" + name) != (240, 1):
            return "check"
    except ValueError as e:
        return "check %s" % e
    return "ok"


two = 0
bad = []
inner = 0
k = 0
for s in snaps:
    k += 1
    b, mnt = mounted(s)
    names = os.listdir(mnt + "/c706/rides")
    both = name in names and (name + ".mrg") in names
    if both:
        two += 1
    b.snaps = []
    start(mnt)
    steps = b.snaps
    b.snaps = None
    v = verdict(mnt)
    if v != "ok":
        bad.append("cut %d of the rename: %s" % (k, v))
    os.umount(mnt)
    if both and fix:
        j = 0
        for s2 in steps:
            j += 1
            inner += 1
            b2, m2 = mounted(s2)
            start(m2)
            v = verdict(m2)
            if v != "ok":
                bad.append("cut %d of the rename, cut %d of the start after it: %s" % (k, j, v))
            os.umount(m2)
print("RESULT writes=%d two_names=%d inner=%d bad=%d" % (len(snaps), two, inner, len(bad)))
for line in bad[:8]:
    print("BAD " + line)
'''

ATOMIC_SCRIPT = COMMON + r'''
import json
from c706 import compat

fill = int(sys.argv[2])
bd = Ram(2048)
os.VfsFat.mkfs(bd)
os.mount(os.VfsFat(bd), "/sd")
os.mkdir("/sd/c706")
os.mkdir("/sd/c706/config")
for i in range(fill):
    with open("/sd/c706/config/other-file-%d.json" % i, "w") as f:
        f.write("{}")
P = "/c706/config/settings.json"
A = json.dumps({"state": "A", "pad": "a" * 2500})
B = json.dumps({"state": "B", "pad": "b" * 2500})
C = json.dumps({"state": "C", "pad": "c" * 2500})
compat.atomic_write("/sd" + P, A)
bd.snaps = []
compat.atomic_write("/sd" + P, B)
snaps = bd.snaps
bd.snaps = None
bad = []
seen = {}
inner = 0
missing = 0
k = 0
for s in snaps:
    k += 1
    b, mnt = mounted(s)
    names = os.listdir(mnt + "/c706/config")
    if "settings.json" not in names:
        missing += 1
    t = compat.read_text(mnt + P)
    if t != A and t != B:
        bad.append("cut %d: read %r" % (k, t if t is None else t[:20]))
        os.umount(mnt)
        continue
    seen[t[11]] = 1
    junk(mnt, "c706/config/junk1.bin", 3000)
    b.snaps = []
    compat.atomic_write(mnt + P, C)
    steps = b.snaps
    b.snaps = None
    junk(mnt, "c706/config/junk2.bin", 20000)
    if compat.read_text(mnt + P) != C:
        bad.append("cut %d: the next write is not what is read" % k)
    left = [n for n in os.listdir(mnt + "/c706/config") if n.startswith("settings.json.")]
    if left:
        bad.append("cut %d: left %s" % (k, left))
    os.umount(mnt)
    j = 0
    for s2 in steps:                # the next write, cut at each of its block writes
        j += 1
        inner += 1
        b2, m2 = mounted(s2)
        t2 = compat.read_text(m2 + P)
        if t2 != t and t2 != C:
            bad.append("cut %d then %d: read %r" % (k, j, t2 if t2 is None else t2[:20]))
        else:
            D = json.dumps({"state": "D", "pad": "d" * 2500})
            compat.atomic_write(m2 + P, D)
            junk(m2, "c706/config/junk3.bin", 20000)
            if compat.read_text(m2 + P) != D:
                bad.append("cut %d then %d: a later write is not what is read" % (k, j))
        os.umount(m2)
print("RESULT writes=%d states=%s missing=%d inner=%d bad=%d" % (
    len(snaps), "".join(sorted(seen)), missing, inner, len(bad)))
for line in bad[:8]:
    print("BAD " + line)
'''


def _run(tmp_path, text, *args):
    if not os.path.exists(MPY):
        pytest.skip("no MicroPython unix port (tools/mpunix.sh)")
    script = os.path.join(str(tmp_path), "fat.py")
    with open(script, "w") as f:
        f.write(text)
    r = subprocess.run([MPY, "-X", "heapsize=200m", script, SRC] + [str(a) for a in args],
                       capture_output=True, text=True, timeout=300)
    line = [ln for ln in r.stdout.splitlines() if ln.startswith("RESULT ")]
    assert line, r.stdout + r.stderr
    out = {}
    for kv in line[0].split()[1:]:
        k, v = kv.split("=")
        out[k] = v
    out["lines"] = [ln for ln in r.stdout.splitlines() if ln.startswith("BAD ")]
    return out


FILLS = (0, 3, 6, 12)


def test_a_cut_inside_the_rename_at_save_leaves_two_names_on_one_chain(tmp_path):
    """The suspicion, confirmed: without the separation, the start after
    such a cut renames one name onto the other (FAT: unlink, then rename),
    the ride's clusters are freed under it and the next file takes them."""
    two = 0
    broken = 0
    for fill in FILLS:
        r = _run(tmp_path, RIDE_SCRIPT, fill, "nofix")
        two += int(r["two_names"])
        broken += int(r["bad"])
    assert two >= 1, "no folder layout put the two entries in different sectors"
    assert broken >= 1, "the ride survived without the fix: the test shows nothing"


@pytest.mark.parametrize("fill", FILLS)
def test_ride_survives_a_cut_at_every_block_write_of_the_rename_and_of_the_recovery(tmp_path,
                                                                                   fill):
    r = _run(tmp_path, RIDE_SCRIPT, fill, "fix")
    assert int(r["writes"]) >= 1
    assert r["lines"] == [] and r["bad"] == "0", r


def test_a_cut_inside_the_rename_of_a_merge_loses_the_merged_ride_without_the_fix(tmp_path):
    """The merged ride has its name and its .mrg name on one chain; the
    parts are removed (the journal says the merge is finished) and the
    sweep's removal of the .mrg frees the merged ride's clusters."""
    two = 0
    broken = 0
    for fill in FILLS:
        r = _run(tmp_path, MERGE_SCRIPT, fill, "nofix")
        two += int(r["two_names"])
        broken += int(r["bad"])
    assert two >= 1 and broken >= 1


@pytest.mark.parametrize("fill", FILLS)
def test_merged_ride_survives_a_cut_at_every_block_write_of_its_rename(tmp_path, fill):
    r = _run(tmp_path, MERGE_SCRIPT, fill, "fix")
    assert int(r["writes"]) >= 1
    assert r["lines"] == [] and r["bad"] == "0", r


@pytest.mark.parametrize("fill", (0, 2, 5, 9))
def test_atomic_write_cut_at_every_block_write_reads_the_old_or_the_new(tmp_path, fill):
    """compat.atomic_write on FAT: after a cut at any block write the file
    reads as the old content or the new (from <file>.tmp when the cut fell
    between the unlink and the rename), the next write goes through, and a
    cut inside that one behaves the same."""
    r = _run(tmp_path, ATOMIC_SCRIPT, fill)
    assert r["lines"] == [] and r["bad"] == "0", r
    assert r["states"] == "AB" and int(r["inner"]) > 0
    assert int(r["missing"]) >= 1, "no cut fell between the unlink and the rename"
