# SPDX-License-Identifier: GPL-3.0-or-later
"""A map download on the device's file system when the power goes (fable
review 261230 net-1; docs/design/map-install.md "Power loss"; decision
261230-164500-153).

The firmware's own FatFs (the MicroPython unix port's oofatfs, the same
source and configuration as the ESP32 build) over a RAM block device that
logs every sector write. tests/fat_power_cut.py downloads through
maps.catalog.RegionDownload, then mounts the medium as it was after chosen
sector writes and judges it from the raw FAT, not from what FatFs reports.
"""

import os
import subprocess

import pytest

import install_helpers as IH
from c706.maps import catalog

ROOT = IH.ROOT
SRC = os.path.join(ROOT, "src")
MPY = os.environ.get("C706_MPUNIX", os.path.join(ROOT, "build", "mpunix", "micropython"))
SCRIPT = os.path.join(IH.HERE, "fat_power_cut.py")

needs_mpy = pytest.mark.skipif(not os.path.exists(MPY),
                               reason="no MicroPython unix port (tools/mpunix.sh)")


_RUNS = {}


def run(kind, *more):
    """The script's output for one volume type, run once per session."""
    key = (kind,) + more
    if key not in _RUNS:
        _RUNS[key] = _run(kind, *more)
    return _RUNS[key]


def _run(kind, *more):
    r = subprocess.run([MPY, "-X", "heapsize=600m", SCRIPT, SRC, kind] + list(more),
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
    out = {}
    for ln in r.stdout.splitlines():
        w = ln.split()
        if not w:
            continue
        key = w[0]
        if key in ("RESUME", "CANCEL"):
            key += " " + w[1]
            w = w[1:]
        vals = {}
        for i in range(1, len(w) - 1, 2):
            vals[w[i]] = int(w[i + 1]) if w[i + 1].lstrip("-").isdigit() else w[i + 1]
        out[key] = vals
    return out


@needs_mpy
@pytest.mark.parametrize("kind", ["fat16", "fat32"])
def test_a_power_cut_at_any_stage_keeps_the_partial_file_and_its_space(kind):
    """The power goes after any sector write of a running download: the
    partial file is there with the size of its last sync, a new session
    resumes at exactly that size, at most SYNC_BYTES of the download is
    fetched again, and no space is lost beyond the first chunk's clusters in
    the windows FAT leaves: the first sync writes the FAT before the
    directory entry, and where the chain crosses FAT sectors the new cluster
    is marked before it is linked (4 of 10,423 cuts in a full enumeration
    on FAT32; docs/design/map-install.md "Power loss")."""
    o = run(kind)
    cluster = o["VOLUME"]["cluster"]
    t = o["TRANSFER"]
    assert t["received"] > 6 * 1024 * 1024
    assert t["syncs"] == 1 + (t["received"] - 8192) // catalog.SYNC_BYTES
    c = o["CUTS"]
    assert c["n"] >= 90
    # the script asserts for every cut: the size is one a sync wrote, and a
    # new RegionDownload resumes at the file's size
    assert c["worst_behind"] <= catalog.SYNC_BYTES + 8192
    first_chunk = -(-8192 // cluster) * cluster
    assert c["worst_lost"] <= first_chunk, "bytes of the volume that belong to no file"
    assert 1 <= c["with_lost"] <= c["n"] // 10, "a few cuts may lose a cluster, not most"
    # the cut at the end of the log, nothing closed (the review's measurement)
    e = o["END"]
    assert e["part"] == e["resume"] and t["received"] - e["part"] <= catalog.SYNC_BYTES
    assert e["lost"] == 0
    # FAT32 keeps a free count (FSInfo) that FatFs trusts: after a cut it can
    # say up to one sync interval more than the FAT has; never more
    limit = catalog.SYNC_BYTES + cluster if kind == "fat32" else 0
    assert c["worst_drift"] <= limit and abs(e["drift"]) <= limit
    assert o["DRIFT"]["after_resume"] <= limit


@needs_mpy
@pytest.mark.parametrize("kind", ["fat16", "fat32"])
def test_after_a_power_cut_a_resume_or_a_cancel_gives_every_cluster_back(kind):
    """The file's cluster chain can be longer than its size after a cut (the
    FAT sectors written since the last sync). The resumed download writes
    into those clusters, the finished pack holds exactly its own, and
    deleting it (or cancelling the partial download instead) leaves the
    volume as it was before the download: nothing belongs to no file."""
    o = run(kind)
    for stage in ("first-sync", "middle", "end"):
        r = o["RESUME " + stage]
        assert r["extra_while_installed"] == 0, stage
        assert r["left_after_delete"] == 0, stage
        assert o["CANCEL " + stage]["left"] == 0, stage


@needs_mpy
@pytest.mark.parametrize("kind", ["fat16", "fat32"])
def test_switching_off_closes_the_partial_file_with_everything_received(kind):
    """App.power_off() -> Job.stop_now() -> RegionDownload.abort(): synced
    and closed before the unmount, so the file has every byte received."""
    p = run(kind)["POWEROFF"]
    assert p["part"] == p["resume"] == p["received"]
    assert p["abort_writes"] <= 4           # the sync: a handful of sectors


@needs_mpy
@pytest.mark.parametrize("kind", ["fat16", "fat32"])
def test_without_the_syncs_a_power_cut_empties_the_file_and_loses_its_clusters(kind):
    """The defect, kept as a measurement: the same download never synced
    (as it was) leaves a 0-byte file and its clusters allocated to nothing."""
    o = run(kind, "nosync")
    e = o["END"]
    assert e["part"] == 0 and e["resume"] == 0
    assert e["lost"] >= o["TRANSFER"]["received"]
    assert o["CUTS"]["with_lost"] >= o["CUTS"]["n"] - 2


@needs_mpy
@pytest.mark.parametrize("kind", ["fat16", "fat32"])
def test_a_power_cut_inside_the_swap_never_leaves_a_pack_on_freed_clusters(kind):
    """The review's suspicion about f_rename, in the installer: FatFs writes
    the new directory entry, then removes the old one. With the two in
    different sectors of the folder, a cut between the writes leaves
    gb.c7m and gb.c7m.part on one chain of clusters. The old recovery renamed
    the part onto the file, which frees the chain under it: the pack read
    well until the next file written took its clusters. Cut after every
    sector write of finish(), in folders filled to ten levels, then a ride
    written: every installed pack still has its hash and the ride its bytes."""
    o = run(kind, "swap")["SWAP"]
    assert o["cuts"] > 100
    assert o["twins"] >= 1, "no cut left two names: the case was not exercised"
    assert o["bad"] == 0
    assert o["installed"] > o["cuts"] // 3
    # the defect, as a measurement: recovered as before, the twins end in a damaged pack
    old = run(kind, "swap", "oldswap")["SWAP"]
    assert old["twins"] == o["twins"] and old["bad"] == old["twins"]


# ---- the same rules above the file system (CPython) ---------------------------------------------


def test_finish_swap_removes_both_names_of_one_file_and_swaps_two_files(tmp_path):
    """What Python can see of two names on one chain is two files of one
    size with the same bytes. Neither can be kept (removing one frees the
    other's clusters): both go and the file is fetched again. A new version
    beside an old one of the same size is swapped in as ever."""
    data = IH.blob(40000)
    final = os.path.join(str(tmp_path), "gb.c7m")
    part, state = final + ".part", final + ".state"
    for p in (final, part):
        with open(p, "wb") as f:
            f.write(data)
    with open(state, "w") as f:
        f.write('{"verified": true}')
    assert catalog.recover(str(tmp_path)) == []
    assert os.listdir(str(tmp_path)) == []
    # the same size, other bytes: an update whose swap had not begun
    with open(final, "wb") as f:
        f.write(data)
    with open(part, "wb") as f:
        f.write(IH.blob(40000, 2))
    with open(state, "w") as f:
        f.write('{"verified": true}')
    assert catalog.recover(str(tmp_path)) == ["gb"]
    assert os.listdir(str(tmp_path)) == ["gb.c7m"]
    with open(final, "rb") as f:
        assert f.read() == IH.blob(40000, 2)
    # a new RegionDownload that meets a verified part does the same, never removing it alone
    with open(part, "wb") as f:
        f.write(IH.blob(40000, 2))
    with open(state, "w") as f:
        f.write('{"verified": true}')
    dl = catalog.RegionDownload(_R(IH.blob(40000, 2)), str(tmp_path))
    assert dl.offset() == 0 and not os.path.exists(final) and not os.path.exists(part)


def test_deleting_partial_downloads_finishes_a_verified_swap_first(tmp_path):
    """Menu > Maps > Partial downloads lists every .part: one that is
    verified and waiting for its swap is put in place, not deleted (after a
    cut inside the rename, deleting it alone would free the pack's clusters)."""
    from c706.maps import install
    app = IH.StubApp(tmp_path)
    ins = install.Installer(app)
    d = os.path.join(app.root, "c706", "maps")
    os.makedirs(d)
    with open(os.path.join(d, "za.c7m.part"), "wb") as f:
        f.write(IH.blob(5000))
    with open(os.path.join(d, "za.c7m.state"), "w") as f:
        f.write('{"verified": true}')
    with open(os.path.join(d, "gb.c7m.part"), "wb") as f:
        f.write(IH.blob(700))
    assert ins.remove_partials() == 700
    assert sorted(os.listdir(d)) == ["za.c7m"]


class _R:
    id = "gb"
    url = "https://maps.example/gb.c7m"
    version = "1"

    def __init__(self, data):
        self.size = len(data)
        self.sha256 = IH.sha(data)

    def filename(self):
        return "gb.c7m"


def test_first_chunk_is_synced_then_every_sync_bytes(tmp_path, monkeypatch):
    monkeypatch.setattr(catalog, "SYNC_BYTES", 10000)
    data = IH.blob(50000)
    dl = catalog.RegionDownload(_R(data), str(tmp_path))
    dl.begin(200, {})
    dl.write(data[:100])
    assert dl.syncs == 1 and os.path.getsize(dl.part) == 100     # the first chunk, at once
    dl.write(data[100:9000])
    assert dl.syncs == 1
    dl.write(data[9000:12000])
    assert dl.syncs == 2 and os.path.getsize(dl.part) == 12000
    dl.write(data[12000:])
    assert dl.syncs == 3
    assert dl.finish() == dl.final
    # a resumed file is synced on the same schedule, counted from the resume
    dl = catalog.RegionDownload(_R(data + b"x"), str(tmp_path))
    with open(dl.part, "wb") as f:
        f.write(data[:20000])
    r = _R(data)
    dl = catalog.RegionDownload(r, str(tmp_path))
    with open(dl.part, "wb") as f:
        f.write(data[:20000])
    dl = catalog.RegionDownload(r, str(tmp_path))
    assert dl.offset() == 20000
    dl.begin(206, {"Content-Range": "bytes 20000-49999/50000"})
    dl.write(data[20000:25000])
    assert dl.syncs == 0
    dl.write(data[25000:31000])
    assert dl.syncs == 1


def test_resume_starts_at_what_the_file_holds_not_at_what_was_counted(tmp_path):
    """abort() reads the size back: when the medium has less than this
    object wrote (a sync that failed, a short write), the next request asks
    from the file's real end and the part is hashed again."""
    data = IH.blob(60000)
    r = _R(data)
    dl = catalog.RegionDownload(r, str(tmp_path))
    dl.begin(200, {})
    dl.write(data[:40000])
    f = dl.f

    class Short:
        """The file object, with a medium that kept only 25000 bytes."""
        def flush(self):
            raise OSError(5)

        def fileno(self):
            raise OSError(5)

        def close(self):
            f.close()
            with open(dl.part, "r+b") as g:
                g.truncate(25000)
    dl.f = Short()
    dl.abort()
    assert dl.offset() == 25000
    assert dl.request_headers()["Range"] == "bytes=25000-"
    assert dl.rehash_pending() == 25000
    buf = bytearray(8192)
    while dl.rehash_pending():
        dl.rehash_step(buf)
    dl.begin(206, {"Content-Range": "bytes 25000-59999/60000"})
    dl.write(data[25000:])
    assert dl.finish() == dl.final
    with open(dl.final, "rb") as g:
        assert g.read() == data


def test_a_sync_that_fails_ends_the_attempt_and_keeps_what_is_on_the_medium(tmp_path, monkeypatch):
    monkeypatch.setattr(catalog, "SYNC_BYTES", 10000)
    data = IH.blob(30000)
    dl = catalog.RegionDownload(_R(data), str(tmp_path))
    dl.begin(200, {})
    dl.write(data[:5000])
    real = dl.f

    class Full:
        def write(self, b):
            return real.write(b)

        def flush(self):
            real.flush()
            raise OSError(28)

        def close(self):
            real.close()
    dl.f = Full()
    with pytest.raises(OSError):
        dl.write(data[5000:16000])
    assert dl.f is None and dl.offset() == 16000 and dl.rehash_pending() == 16000
