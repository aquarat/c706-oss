# SPDX-License-Identifier: GPL-3.0-or-later
"""The map installer's download job (c706.maps.install) against a local
server with scripted faults: dropouts, truncated and stalled bodies, wrong
hashes, a server restart, 416 / 200 / 206 handling, a full disk, cancel at
every stage (with the files checked afterwards), "Later", power loss
(the objects abandoned, new ones resume), a Wi-Fi drop, a ride starting and
a low battery."""

import asyncio
import json
import os

import pytest

import install_helpers as IH
from c706 import compat
from c706.maps import catalog, install
from c706.wifi import client
from netfault import FaultServer

GB_FILES = ("c706/maps/gb.c7m", "c706/maps/gb.c7d", "c706/maps/gb.c7n")


@pytest.fixture
def env(tmp_path, monkeypatch):
    IH.fast(monkeypatch)
    packs = IH.Packs()
    srv = FaultServer().start()
    packs.publish(srv)
    ins = IH.make_installer(tmp_path, srv)
    yield ins, srv, packs
    srv.stop()


def check_gb(ins, packs):
    root = ins.root
    assert IH.read(root, GB_FILES[0]) == packs.data("gb", ".c7m")
    assert IH.read(root, GB_FILES[1]) == packs.data("gb", ".c7d")
    assert IH.read(root, GB_FILES[2]) == packs.data("gb", ".c7n")


def ranges(srv, path):
    return [r for p, r in srv.log if p == path]


# ---- the plain case ---------------------------------------------------------------------


def test_installs_every_file_of_an_entry(env):
    ins, srv, packs = env
    job = IH.run_job(ins, ["gb"])
    assert job.state == "done" and job.finished == ["gb"] and job.retries == 0
    check_gb(ins, packs)
    assert IH.leftovers(ins.root) == []
    assert not os.path.exists(os.path.join(ins.root, install.QUEUE))
    assert job.done_bytes() == job.total == 300000
    # recorded with path, size and hash; the entry reads as installed
    man = json.load(open(os.path.join(ins.root, install.MANIFEST)))
    rec = man["packs"]["gb"]
    assert rec["name"] == "United Kingdom" and rec["version"] == "2027-01-01"
    assert sorted(f["path"] for f in rec["files"]) == sorted(GB_FILES)
    assert [f["kind"] for f in rec["files"]] == ["map", "dem", "routing"]
    assert ins.entry("gb").state == "installed" and ins.entry("fr").state == "none"
    assert ins.selected == []
    # one request per file, no Range
    assert [r for _p, r in srv.log[1:]] == [None, None, None]


def test_batch_of_two_entries_in_order(env):
    ins, srv, packs = env
    job = IH.run_job(ins, ["za", "fr"])
    assert job.state == "done" and job.finished == ["za", "fr"]
    assert [p for p, _r in srv.log[1:]] == ["/za-2027-01-01.c7m", "/fr-2027-01-01.c7m",
                                             "/fr-2027-01-01.c7d"]
    assert IH.read(ins.root, "c706/maps/fr.c7d") == packs.data("fr", ".c7d")
    assert [it.state for it in job.items] == ["done", "done"]


# ---- dropouts and resume ------------------------------------------------------------------


def test_dropouts_resume_with_range(env):
    ins, srv, packs = env
    srv.faults += [{"path": "/gb-2027-01-01.c7m", "drop_after": 50000},
                   {"path": "/gb-2027-01-01.c7m", "drop_after": 30000},
                   {"path": "/gb-2027-01-01.c7m", "close": 1},
                   {"path": "/gb-2027-01-01.c7m", "drop_after": 1}]
    job = IH.run_job(ins, ["gb"])
    assert job.state == "done" and job.retries == 4
    check_gb(ins, packs)
    rs = ranges(srv, "/gb-2027-01-01.c7m")
    assert rs[0] is None and rs[1].startswith("bytes=") and rs[-1].startswith("bytes=")
    offs = [int(r[6:-1]) for r in rs[1:]]
    assert offs == sorted(offs) and offs[0] > 0 and offs[-1] < 200000
    # nothing was fetched twice (apart from what the kernel had in flight)
    assert srv.served < 300000 + 3 * 65536
    assert IH.leftovers(ins.root) == []


def test_truncated_body_without_length_resumes(env):
    ins, srv, packs = env
    srv.faults.append({"path": "/gb-2027-01-01.c7m", "no_length": 1, "drop_after": 70000})
    job = IH.run_job(ins, ["gb"])
    assert job.state == "done" and job.retries == 1
    check_gb(ins, packs)
    assert ranges(srv, "/gb-2027-01-01.c7m")[1] == "bytes=70000-"


def test_stalled_connection_times_out_and_resumes(env, monkeypatch):
    ins, srv, packs = env
    monkeypatch.setattr(install, "STALL_MS", 300)
    srv.faults.append({"path": "/gb-2027-01-01.c7m", "stall_after": 40000})
    seen = []
    job = IH.run_job(ins, ["gb"], lambda j: seen.append(j.note))
    assert job.state == "done" and job.retries == 1
    assert "The map server stopped answering" in seen
    check_gb(ins, packs)


def test_server_restart_mid_download(env):
    ins, srv, packs = env
    srv.faults.append({"path": "/gb-2027-01-01.c7m", "slow": 0.01})
    state = {}

    def during(job):
        if "down" not in state and job.done_bytes() > 40000:
            state["down"] = True
            srv.restart(down_s=0.15)        # refused connections while it is down
    job = IH.run_job(ins, ["gb"], during)
    assert job.state == "done" and job.retries >= 1 and state.get("down")
    check_gb(ins, packs)
    assert IH.leftovers(ins.root) == []


def test_wifi_drop_reconnects_and_resumes(env):
    ins, srv, packs = env
    net = ins.app.hal.net
    srv.faults.append({"path": "/gb-2027-01-01.c7m", "drop_after": 60000})
    state = {}

    def during(job):
        if "drop" not in state and job.phase == "retry":
            state["drop"] = True
            net.sta_drop()
    job = IH.run_job(ins, ["gb"], during)
    assert job.state == "done" and state.get("drop")
    assert net.joins == [IH.WIFI, IH.WIFI]          # joined again by itself
    check_gb(ins, packs)


def test_gives_up_after_max_fails_and_keeps_the_part(env, monkeypatch):
    ins, srv, packs = env
    monkeypatch.setattr(install, "MAX_FAILS", 3)
    srv.faults.append({"path": "/gb-2027-01-01.c7m", "drop_after": 50000})
    for _ in range(3):
        srv.faults.append({"path": "/gb-2027-01-01.c7m", "status": 503})
    job = IH.run_job(ins, ["gb"])
    assert job.state == "stopped" and job.reason == "No connection: HTTP 503"
    assert IH.tree(ins.root)["c706/maps/gb.c7m.part"] == 50000
    assert ins.queued() == ["gb"] and ins.entry("gb").state == "partial"
    assert ins.entry("gb").have == 50000 and ins.entry("gb").need == 250000
    # "Try again": a new job takes it from there
    job2 = IH.run_job(ins, ["gb"], opened=True)
    assert job2.state == "done"
    assert ranges(srv, "/gb-2027-01-01.c7m")[-1] == "bytes=50000-"
    check_gb(ins, packs)


# ---- 200 / 206 / 416 and other statuses -----------------------------------------------------


def test_server_that_ignores_range_restarts_the_file(env):
    ins, srv, packs = env
    srv.faults += [{"path": "/gb-2027-01-01.c7m", "drop_after": 50000},
                   {"path": "/gb-2027-01-01.c7m", "ignore_range": 1}]
    job = IH.run_job(ins, ["gb"])
    assert job.state == "done"
    check_gb(ins, packs)
    assert job.done_bytes() == job.total


def test_206_at_the_wrong_offset_starts_again(env):
    ins, srv, packs = env
    srv.faults += [{"path": "/gb-2027-01-01.c7m", "drop_after": 50000},
                   {"path": "/gb-2027-01-01.c7m", "wrong_range": 1}]
    job = IH.run_job(ins, ["gb"])
    assert job.state == "done"
    assert ranges(srv, "/gb-2027-01-01.c7m") == [None, "bytes=50000-", None]
    check_gb(ins, packs)


def test_416_for_a_partial_file_starts_again(env):
    ins, srv, packs = env
    # a partial file left by an earlier catalogue's larger file of the same name
    d = os.path.join(ins.root, "c706/maps")
    os.makedirs(d)
    e = packs.entries[0]
    with open(os.path.join(d, "gb.c7m.part"), "wb") as f:
        f.write(b"x" * 150000)
    compat.atomic_write(os.path.join(d, "gb.c7m.state"), json.dumps(
        {"id": "gb", "url": srv.url("/" + e["url"]), "sha256": e["sha256"], "size": e["size"],
         "version": e["version"], "verified": False}))
    srv.faults.append({"path": "/gb-2027-01-01.c7m", "status": 416})
    job = IH.run_job(ins, ["gb"])
    assert job.state == "done"
    assert ranges(srv, "/gb-2027-01-01.c7m") == ["bytes=150000-", None]
    check_gb(ins, packs)


def test_complete_partial_file_needs_no_request(env):
    ins, srv, packs = env
    # power went after the last byte, before the swap
    d = os.path.join(ins.root, "c706/maps")
    os.makedirs(d)
    e = packs.entries[2]            # za: one file
    with open(os.path.join(d, "za.c7m.part"), "wb") as f:
        f.write(packs.data("za", ".c7m"))
    compat.atomic_write(os.path.join(d, "za.c7m.state"), json.dumps(
        {"id": "za", "url": srv.url("/" + e["url"]), "sha256": e["sha256"], "size": e["size"],
         "version": e["version"], "verified": False}))
    job = IH.run_job(ins, ["za"])
    assert job.state == "done" and ranges(srv, "/za-2027-01-01.c7m") == []
    assert IH.read(ins.root, "c706/maps/za.c7m") == packs.data("za", ".c7m")


def test_missing_file_stops_the_batch_plainly(env):
    ins, srv, packs = env
    del srv.files["/gb-2027-01-01.c7d"]
    job = IH.run_job(ins, ["gb", "za"])
    assert job.state == "stopped"
    assert job.reason == "gb.c7d is not on the server (HTTP 404)"
    # the map came down and stays; the entry is not complete
    assert IH.read(ins.root, GB_FILES[0]) == packs.data("gb", ".c7m")
    assert ins.entry("gb").state == "update" and ins.entry("za").state == "none"


def test_resume_is_conditional_on_the_etag(env):
    """If-Range: a file replaced on the server starts again from its first
    byte instead of being spliced onto the old part."""
    ins, srv, packs = env
    path = "/za-2027-01-01.c7m"
    srv.faults += [{"path": path, "drop_after": 20000}]
    job = IH.run_job(ins, ["za"])
    assert job.state == "done"
    reqs = [h for p, h in srv.requests if p == path]
    assert "if-range" not in reqs[0] and reqs[1]["range"] == "bytes=20000-"
    assert reqs[1]["if-range"] == srv.etag(path)
    # the ETag survives a restart of the device in the state file
    ins.remove("za")
    srv.faults += [{"path": path, "slow": 0.02}]

    def during(job):
        if job.done_bytes() > 16000:
            job.later()
    job = IH.run_job(ins, ["za"], during, opened=True)
    assert job.state == "stopped"
    st = json.load(open(os.path.join(ins.root, "c706/maps/za.c7m.state")))
    assert st["etag"] == srv.etag(path)
    part = IH.tree(ins.root)["c706/maps/za.c7m.part"]
    # the pack is replaced on the server under the same name (it should not
    # be, but the edge can also serve a stale copy): another ETag
    old = srv.files[path]
    srv.files[path] = bytes(b ^ 0xFF for b in old)
    ins2 = IH.make_installer(os.path.dirname(ins.root), srv)
    job = IH.run_job(ins2, ["za"])
    reqs = [h for p, h in srv.requests if p == path]
    assert reqs[-2]["range"] == "bytes=%d-" % part and reqs[-2]["if-range"] != srv.etag(path)
    # the server sent the whole new file (200); it is not the catalogue's, and
    # nothing spliced from two versions was installed
    assert job.state == "stopped"
    assert job.reason == "The file on the server does not match the map list"
    assert "c706/maps/za.c7m" not in IH.tree(ins2.root)
    srv.files[path] = old
    job = IH.run_job(ins2, ["za"], opened=True)
    assert job.state == "done" and IH.read(ins2.root, "c706/maps/za.c7m") == old


@pytest.mark.parametrize("fault", [
    {"status": 403, "headers": {"cf-mitigated": "challenge"}},
    {"status": 503, "headers": {"cf-mitigated": "challenge"}},
    {"status": 403},
    {"html": 1},
])
def test_a_challenge_or_error_page_is_refused_not_retried_or_stored(env, fault):
    ins, srv, packs = env
    f = dict(fault)
    f["path"] = "/za-2027-01-01.c7m"
    srv.faults.append(f)
    job = IH.run_job(ins, ["za"])
    assert job.state == "stopped" and job.reason == "The map server refused the request"
    assert job.retries == 0 and len(ranges(srv, "/za-2027-01-01.c7m")) == 1
    files = IH.tree(ins.root)
    assert "c706/maps/za.c7m" not in files and "c706/maps/za.c7m.part" not in files
    assert srv.served == len(srv.files["/catalog.json"])        # no error page was read


def test_plain_503_is_retried(env):
    ins, srv, packs = env
    srv.faults += [{"path": "/za-2027-01-01.c7m", "status": 503},
                   {"path": "/za-2027-01-01.c7m", "status": 500}]
    job = IH.run_job(ins, ["za"])
    assert job.state == "done" and job.retries == 2


def test_size_that_differs_from_the_catalogue(env):
    ins, srv, packs = env
    srv.faults.append({"path": "/za-2027-01-01.c7m", "length": 12345})
    job = IH.run_job(ins, ["za"])
    assert job.state == "stopped" and job.reason == "The map list is out of date: get it again"
    assert IH.leftovers(ins.root) == ["c706/maps/za.c7m.state"] or IH.leftovers(ins.root) == []


# ---- wrong content ----------------------------------------------------------------------------


def test_wrong_hash_once_is_fetched_again(env):
    ins, srv, packs = env
    srv.faults.append({"path": "/gb-2027-01-01.c7m", "corrupt": 1})
    job = IH.run_job(ins, ["gb"])
    assert job.state == "done" and job.retries == 1
    assert ranges(srv, "/gb-2027-01-01.c7m") == [None, None]
    check_gb(ins, packs)


def test_wrong_hash_twice_stops_and_installs_nothing(env):
    ins, srv, packs = env
    srv.faults += [{"path": "/za-2027-01-01.c7m", "corrupt": 1},
                   {"path": "/za-2027-01-01.c7m", "corrupt": 1}]
    job = IH.run_job(ins, ["za"])
    assert job.state == "stopped"
    assert job.reason == "The file on the server does not match the map list"
    assert "c706/maps/za.c7m" not in IH.tree(ins.root)
    assert not [k for k in IH.tree(ins.root) if k.endswith(".part")]


# ---- storage ----------------------------------------------------------------------------------


def test_full_disk_stops_and_resumes_when_there_is_room(env, monkeypatch):
    ins, srv, packs = env
    real = catalog.RegionDownload.write
    state = {"left": 90000}

    def write(self, chunk):
        if state["left"] is not None:
            if state["left"] < len(chunk):
                # FAT writes what fits, then reports the disk full
                self.f.write(bytes(chunk[:state["left"]]))
                self.f.flush()
                real_f = self.f

                class Full:
                    def write(self_, b):
                        raise OSError(28)

                    def close(self_):
                        real_f.close()
                self.f = Full()
                state["left"] = None
            else:
                state["left"] -= len(chunk)
        return real(self, chunk)
    monkeypatch.setattr(catalog.RegionDownload, "write", write)
    job = IH.run_job(ins, ["gb"])
    assert job.state == "stopped" and job.reason == "Storage full"
    part = IH.tree(ins.root)["c706/maps/gb.c7m.part"]
    assert part == 90000
    assert "c706/maps/gb.c7m" not in IH.tree(ins.root)
    # room again: the next job hashes what is there and carries on
    job2 = IH.run_job(ins, ["gb"], opened=True)
    assert job2.state == "done"
    assert ranges(srv, "/gb-2027-01-01.c7m")[-1] == "bytes=90000-"
    check_gb(ins, packs)


def test_storage_error_on_open(env, monkeypatch):
    ins, srv, packs = env

    def begin(self, status, headers=None):
        raise OSError(5)
    monkeypatch.setattr(catalog.RegionDownload, "begin", begin)
    job = IH.run_job(ins, ["za"])
    assert job.state == "stopped" and job.reason == "Storage error (5)"


# ---- cancel (the owner's rule) and "Later" ------------------------------------------------------


@pytest.mark.parametrize("stage", ["connecting", "downloading", "retry", "second-file",
                                   "checking", "second-entry"])
def test_cancel_deletes_partial_files_and_keeps_finished_packs(env, stage, monkeypatch):
    ins, srv, packs = env
    ids = ["za", "gb"]                  # za completes first in every case
    if stage == "connecting":
        srv.faults.append({"path": "/gb-2027-01-01.c7m", "hang": 1})
    elif stage == "downloading":
        srv.faults.append({"path": "/gb-2027-01-01.c7m", "slow": 0.01})
    elif stage == "retry":
        monkeypatch.setattr(install, "BACKOFF_S", (5, 5))
        srv.faults.append({"path": "/gb-2027-01-01.c7m", "drop_after": 30000})
    elif stage == "second-file":
        srv.faults.append({"path": "/gb-2027-01-01.c7d", "slow": 0.02})
    elif stage == "checking":
        # a part from an earlier session, hashed again in small steps; each
        # step takes a millisecond, so the phase lasts long enough to be seen
        # whatever else the machine is doing (it was missed under load)
        monkeypatch.setattr(install, "BUF", 512)
        step = catalog.RegionDownload.rehash_step

        def slow_step(self, buf):
            import time
            time.sleep(0.001)
            return step(self, buf)
        monkeypatch.setattr(catalog.RegionDownload, "rehash_step", slow_step)
        d = os.path.join(ins.root, "c706/maps")
        os.makedirs(d)
        e = packs.entries[0]
        with open(os.path.join(d, "gb.c7m.part"), "wb") as f:
            f.write(packs.data("gb", ".c7m")[:150000])
        compat.atomic_write(os.path.join(d, "gb.c7m.state"), json.dumps(
            {"id": "gb", "url": srv.url("/" + e["url"]), "sha256": e["sha256"],
             "size": e["size"], "version": e["version"], "verified": False}))
    elif stage == "second-entry":
        ids = ["za", "fr", "gb"]
        srv.faults.append({"path": "/fr-2027-01-01.c7m", "slow": 0.01})
        # gb has a part from an earlier dropout: it goes too
        d = os.path.join(ins.root, "c706/maps")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "gb.c7n.part"), "wb") as f:
            f.write(packs.data("gb", ".c7n")[:1000])
    hit = {}

    def during(job):
        if hit:
            return
        cur = job.current.entry.id if job.current is not None else None
        ok = False
        if stage == "connecting":
            ok = cur == "gb" and job.phase == "connecting"
        elif stage == "downloading":
            ok = cur == "gb" and job.phase == "downloading" and job.done_bytes() > 80000
        elif stage == "retry":
            ok = job.phase == "retry"
        elif stage == "second-file":
            ok = cur == "gb" and job.current.base >= 200000 and job.current.done > 210000
        elif stage == "checking":
            ok = cur == "gb" and job.phase == "checking"
        elif stage == "second-entry":
            ok = cur == "fr" and job.phase == "downloading" and job.current.done > 20000
        if ok:
            hit["phase"] = job.phase
            job.cancel()
    job = IH.run_job(ins, ids, during)
    assert hit, "the stage was never reached"
    assert job.state == "cancelled"
    files = IH.tree(ins.root)
    # no partial file, state file or queue is left anywhere
    assert IH.leftovers(ins.root) == []
    assert "c706/maps/queue.json" not in files
    # the pack finished earlier in the batch stays installed and recorded
    assert IH.read(ins.root, "c706/maps/za.c7m") == packs.data("za", ".c7m")
    assert ins.entry("za").state == "installed"
    if stage == "second-file":
        # the entry's first file was complete: it stays, the entry wants the rest
        assert IH.read(ins.root, GB_FILES[0]) == packs.data("gb", ".c7m")
        assert ins.entry("gb").state == "update"
        assert [f.rel for f in ins.entry("gb").todo] == list(GB_FILES[1:])
    else:
        assert "c706/maps/gb.c7m" not in files
        assert ins.entry("gb").state == "none" and ins.entry("gb").have == 0
    if stage == "second-entry":
        assert ins.entry("fr").state == "none"
    assert job.finished == ["za"]
    # and the Wi-Fi connection is still there for another try
    assert ins.station.state == "connected"


def test_cancelled_download_can_be_started_again(env):
    ins, srv, packs = env
    srv.faults.append({"path": "/gb-2027-01-01.c7m", "slow": 0.01})

    def during(job):
        if job.done_bytes() > 60000:
            job.cancel()
    job = IH.run_job(ins, ["gb"], during)
    assert job.state == "cancelled" and IH.leftovers(ins.root) == []
    job2 = IH.run_job(ins, ["gb"], opened=True)
    assert job2.state == "done"
    assert ranges(srv, "/gb-2027-01-01.c7m") == [None, None]       # from the start
    check_gb(ins, packs)


def test_later_keeps_the_partial_file(env):
    ins, srv, packs = env
    srv.faults.append({"path": "/gb-2027-01-01.c7m", "slow": 0.01})

    def during(job):
        if job.done_bytes() > 60000:
            job.later()
    job = IH.run_job(ins, ["gb", "za"], during)
    assert job.state == "stopped" and job.reason == "Stopped"
    files = IH.tree(ins.root)
    assert 60000 < files["c706/maps/gb.c7m.part"] < 200000
    assert "c706/maps/gb.c7m.state" in files
    assert ins.queued() == ["gb", "za"]
    assert ins.select_queued() == 2 and ins.selected == ["gb", "za"]
    job2 = IH.run_job(ins, [], opened=True)
    assert job2.state == "done" and job2.finished == ["gb", "za"]
    assert ranges(srv, "/gb-2027-01-01.c7m")[1] == "bytes=%d-" % files["c706/maps/gb.c7m.part"]
    check_gb(ins, packs)
    assert ins.queued() == []


# ---- power loss ---------------------------------------------------------------------------------


CHILD = r"""
import asyncio, sys
sys.path.insert(0, sys.argv[1])
import install_helpers as IH
from c706.maps import catalog, install
from c706.wifi import station
station.POLL_MS = 5
# the installer's own syncs put the partial file on the medium (every 8 KB
# here, every SYNC_BYTES on the device); the test does not flush for it
catalog.SYNC_BYTES = 8192
ins = IH.make_installer(sys.argv[2], sys.argv[3])

async def main():
    assert await ins.open()
    ins.toggle("gb")
    ins.toggle("za")
    job = ins.start(ins.plan())
    while job.state == "running":
        await asyncio.sleep(0.01)
    print("ended", job.state, flush=True)
asyncio.run(main())
"""


def test_power_loss_resumes_with_new_objects(tmp_path, monkeypatch):
    """The power goes mid-download: the process is killed (nothing closed,
    nothing flushed in order), then a new one starts from the files."""
    import subprocess
    import sys
    import time
    IH.fast(monkeypatch)
    packs = IH.Packs()
    with FaultServer() as srv:
        packs.publish(srv)
        srv.faults.append({"path": "/gb-2027-01-01.c7d", "slow": 0.05})
        proc = subprocess.Popen([sys.executable, "-c", CHILD, IH.HERE, str(tmp_path),
                                 srv.url("/catalog.json")], stdout=subprocess.PIPE)
        root = os.path.join(str(tmp_path), "sd")
        part = os.path.join(root, "c706/maps/gb.c7d.part")
        t0 = time.time()
        try:
            while not (os.path.exists(part) and os.path.getsize(part) > 12000):
                assert proc.poll() is None, "the download ended before the cut"
                assert time.time() - t0 < 30
                time.sleep(0.005)
        finally:
            proc.kill()
        proc.wait()
        before = IH.tree(root)
        assert "c706/maps/gb.c7m" in before                 # the map was complete
        size = before["c706/maps/gb.c7d.part"]
        assert 0 < size < 40000 and "c706/maps/gb.c7d.state" in before
        assert "c706/maps/gb.c7n" not in before

        # the device starts again: new objects, nothing in memory
        ins2 = IH.make_installer(tmp_path, srv)
        assert ins2.queued() == ["gb", "za"]

        async def resume():
            assert await ins2.open()
            assert ins2.entry("gb").state == "update" and ins2.entry("gb").have == size
            assert ins2.select_queued() == 2
            job2 = ins2.start(ins2.plan())
            return await IH.wait_job(job2)
        job2 = asyncio.run(resume())
        assert job2.state == "done" and job2.finished == ["gb", "za"]
        check_gb(ins2, packs)
        # the map was not fetched again, the DEM from where it stopped
        assert ranges(srv, "/gb-2027-01-01.c7m") == [None]
        assert ranges(srv, "/gb-2027-01-01.c7d")[-1] == "bytes=%d-" % size
        assert IH.leftovers(ins2.root) == [] and ins2.queued() == []


def test_power_loss_with_a_torn_tail_is_caught_by_the_hash(tmp_path, monkeypatch):
    IH.fast(monkeypatch)
    packs = IH.Packs()
    with FaultServer() as srv:
        packs.publish(srv)
        ins = IH.make_installer(tmp_path, srv)
        d = os.path.join(ins.root, "c706/maps")
        os.makedirs(d)
        e = packs.entries[2]
        good = packs.data("za", ".c7m")
        with open(os.path.join(d, "za.c7m.part"), "wb") as f:
            f.write(good[:30000] + b"\0" * 4096)       # the last cluster never got its data
        compat.atomic_write(os.path.join(d, "za.c7m.state"), json.dumps(
            {"id": "za", "url": srv.url("/" + e["url"]), "sha256": e["sha256"],
             "size": e["size"], "version": e["version"], "verified": False}))
        job = IH.run_job(ins, ["za"])
        assert job.state == "done" and job.retries == 1     # resumed, failed the hash, again
        assert ranges(srv, "/za-2027-01-01.c7m") == ["bytes=34096-", None]
        assert IH.read(ins.root, "c706/maps/za.c7m") == good


def test_power_loss_between_verify_and_swap_is_finished_at_open(tmp_path, monkeypatch):
    IH.fast(monkeypatch)
    packs = IH.Packs()
    with FaultServer() as srv:
        packs.publish(srv)
        ins = IH.make_installer(tmp_path, srv)
        for rel, data in (("c706/maps/za.c7m", packs.data("za", ".c7m")),
                          ("c706/maps/gb.c7n", packs.data("gb", ".c7n"))):
            p = os.path.join(ins.root, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p + ".part", "wb") as f:
                f.write(data)
            compat.atomic_write(p + ".state", json.dumps({"verified": True}))
        compat.atomic_write(os.path.join(ins.root, install.QUEUE), json.dumps(
            {"version": 1, "ids": ["gb", "za"], "dirs": ["c706/maps"]}))
        asyncio.run(ins.open())
        files = IH.tree(ins.root)
        assert "c706/maps/za.c7m" in files and "c706/maps/gb.c7n" in files
        assert IH.leftovers(ins.root) == []


# ---- the ride and the battery -------------------------------------------------------------------


def test_a_ride_starting_stops_the_download(env, monkeypatch):
    ins, srv, packs = env
    srv.faults.append({"path": "/gb-2027-01-01.c7m", "slow": 0.03})

    def during(job):
        if job.done_bytes() > 30000:
            ins.app.ride.state = "running"
            job._t_sample = compat.ticks_add(compat.ticks_ms(), -2000)
    job = IH.run_job(ins, ["gb"], during)
    assert job.state == "stopped" and job.reason == "A ride started"
    assert "c706/maps/gb.c7m.part" in IH.tree(ins.root)
    assert ins.refusal() == ("End the ride first", "Maps are installed while no ride is recording")


def test_low_battery_stops_the_download_and_asks_for_a_charger(env):
    ins, srv, packs = env
    ins.app.tel.v["battery"] = 15
    assert ins.battery_refusal()[0] == "Connect a charger"
    ins.app.tel.v["battery"] = 55
    assert ins.battery_refusal() is None
    srv.faults.append({"path": "/gb-2027-01-01.c7m", "slow": 0.03})

    def during(job):
        if job.done_bytes() > 30000:
            ins.app.tel.v["battery"] = 8
            job._t_sample = compat.ticks_add(compat.ticks_ms(), -2000)
    job = IH.run_job(ins, ["gb"], during)
    assert job.state == "stopped" and job.reason == "Battery at 8 %: connect a charger"

    class Power:
        def supply(self):
            return "usb"
    ins.app.power = Power()
    assert install.battery_low(ins.app, 20) is None         # on a charger: no limit


def test_job_reports_speed_and_time_left(env):
    ins, srv, packs = env
    srv.faults.append({"path": "/gb-2027-01-01.c7m", "slow": 0.05})
    seen = []

    def during(job):
        if job.speed and job.phase == "downloading":
            seen.append((job.speed, job.eta_s()))
            job.cancel()
    job = IH.run_job(ins, ["gb"], during, timeout=60)
    assert job.state == "cancelled" and seen
    speed, eta = seen[0]
    assert 20000 < speed < 400000 and eta is not None and 0 < eta < 60


# ---- the catalogue fetch ----------------------------------------------------------------------


def test_catalogue_errors_are_plain(env):
    ins, srv, packs = env

    def opened():
        ins.close()
        asyncio.run(ins.open())
        return ins.state, ins.error
    srv.faults.append({"path": "/catalog.json", "status": 404})
    assert opened() == ("error", "The map list is not available (HTTP 404)")
    srv.faults.append({"path": "/catalog.json", "status": 503,
                       "headers": {"cf-mitigated": "challenge"}})
    assert opened() == ("error", "The map server refused the request")
    srv.faults.append({"path": "/catalog.json", "html": 1})
    assert opened() == ("error", "The map server refused the request")
    srv.files["/catalog.json"] = b"<html>captive portal</html>"
    assert opened() == ("error", "The map list could not be read")
    srv.files["/catalog.json"] = json.dumps({"catalog": 9, "regions": []}).encode()
    assert opened() == ("error", "The map list could not be read")
    srv.files["/catalog.json"] = b"x" * (install.CATALOG_MAX + 1)
    assert opened()[0] == "error"
    packs.publish(srv)
    srv.faults.append({"path": "/catalog.json", "close": 1})
    st = opened()
    assert st[0] == "error" and st[1] in ("The connection dropped",
                                          "The map server could not be reached")
    srv.stop()
    assert opened() == ("error", "The map server could not be reached")
    srv.start()
    assert opened() == ("ready", None)
    assert [e.id for e in ins.entries] == ["gb", "fr", "za"]


def test_catalogue_and_packs_over_https(tmp_path, monkeypatch):
    import ssl
    import test_wifi_client as T
    IH.fast(monkeypatch)
    ca, _der, cert, key = T.make_tls(tmp_path)
    packs = IH.Packs()
    with FaultServer(tls=(cert, key)) as srv, FaultServer() as plain:
        packs.publish(srv)
        ins = IH.make_installer(tmp_path, srv)
        # the system's roots do not know the test CA
        asyncio.run(ins.open())
        assert (ins.state, ins.error) == ("error", "The map server's certificate was not accepted")
        ins.close()
        client.drop_tls()
        ins.tls = ssl.create_default_context(cafile=ca)
        srv.faults.append({"path": "/gb-2027-01-01.c7m", "drop_after": 70000})
        job = IH.run_job(ins, ["gb"])
        assert job.state == "done" and job.retries == 1
        check_gb(ins, packs)
        # a catalogue fetched over HTTPS is not followed to a plain address
        ins.close()
        srv.faults.append({"path": "/catalog.json", "redirect": plain.url("/catalog.json")})
        asyncio.run(ins.open())
        assert (ins.state, ins.error) == (
            "error", "The map server redirected to an address that is not HTTPS")
        assert plain.log == []


def test_clock_is_given_to_the_tls_stack(env):
    ins, srv, packs = env
    asyncio.run(ins.open())
    assert ins.app.hal.net.clock_set == ins.app.clock.utc()


def test_catalogue_is_fetched_past_the_cache(env):
    ins, srv, packs = env
    asyncio.run(ins.open())
    assert srv.queries == [("/catalog.json", "t=%d" % ins.app.clock.utc())]
    assert srv.requests[0][1]["cache-control"] == "no-cache"
    # a catalogue address with its own query keeps it
    ins.close()
    ins.app.settings.v["map_catalog_url"] = srv.url("/catalog.json?channel=test")
    ins.app.clock.advance(5000)
    asyncio.run(ins.open())
    assert ins.state == "ready"
    assert srv.queries[-1] == ("/catalog.json", "channel=test&t=%d" % ins.app.clock.utc())
    # pack files are fetched by their versioned names, without a query
    job = IH.run_job(ins, ["za"], opened=True)
    assert job.state == "done" and len(srv.queries) == 2


def test_default_catalogue_address():
    assert install.CATALOG_URL == "https://c706-packs.aquarat.co.uk/catalog.json"

    class A:
        class settings:
            @staticmethod
            def get(k):
                return ""
    assert install.catalog_url(A) == install.CATALOG_URL
    assert install._bust("https://h/c.json", 5) == "https://h/c.json?t=5"
    assert install._bust("https://h/c.json?a=1", 5) == "https://h/c.json?a=1&t=5"


def test_time_from_the_servers_date_header_when_the_device_has_none(tmp_path, monkeypatch):
    """No clock: certificate dates cannot be checked. The Date header of a
    plain request (the real host answers it with a redirect) sets it."""
    IH.fast(monkeypatch)
    packs = IH.Packs()
    with FaultServer() as srv:
        packs.publish(srv)
        ins = IH.make_installer(tmp_path, srv)
        ins.app.clock.set_utc(None)
        got = []
        ins.app.clock.set_net = got.append
        srv.faults.append({"path": "/", "redirect": "https://elsewhere.example/",
                           "date": "Wed, 30 Dec 2026 13:45:10 GMT"})
        assert asyncio.run(ins._net_time(srv.url("/catalog.json")))
        # the unauthenticated date goes to the TLS stack only, not to the device's clock
        assert got == [] and ins.app.hal.net.clock_set == 1798638310
        assert srv.log == [("/", None)]             # one plain request, not followed


def test_a_clock_that_cannot_be_right_counts_as_no_clock(tmp_path, monkeypatch):
    """The review's suspicion, confirmed by reading: GNSS time without a fix
    reaches the clock ("gnss_nofix"), and a module's cold-start date (2020,
    say) was given to the TLS stack as the time; the certificate then failed
    its dates and the Date fallback was not tried, because a clock had been
    set. A time before the firmware existed is now no time."""
    IH.fast(monkeypatch)
    with FaultServer() as srv:
        ins = IH.make_installer(tmp_path, srv)
        ins.app.clock.set_utc(1577836800 + 86400)       # 2020-01-02, a cold-start date
        ins._sync_clock()
        assert ins.app.hal.net.clock_set is None and not ins._clock_set
        ins.app.clock.set_utc(install.CLOCK_FLOOR)
        ins._sync_clock()
        assert ins.app.hal.net.clock_set == install.CLOCK_FLOOR and ins._clock_set


def test_plain_date_answer_gives_nothing_but_the_date(tmp_path, monkeypatch):
    """The one plain-HTTP request (no clock at all): whatever the answer is,
    only its Date header is used. An answer without one changes nothing."""
    IH.fast(monkeypatch)
    with FaultServer({"/": b"<html>not read</html>"}) as srv:
        ins = IH.make_installer(tmp_path, srv)
        ins.app.clock.set_utc(None)
        for fault in ({"path": "/", "status": 503}, {"path": "/", "html": 1},
                      {"path": "/", "garbage": 1}, {"path": "/", "close": 1}):
            fault["date"] = "not a date"
            srv.faults.append(fault)
            assert not asyncio.run(ins._net_time(srv.url("/catalog.json")))
        assert ins.app.hal.net.clock_set is None and ins.app.clock.utc() is None
        assert [p for p, _r in srv.log] == ["/"] * 4


def test_a_device_without_time_takes_the_date_of_the_https_catalogue(tmp_path, monkeypatch):
    import ssl
    import test_wifi_client as T
    IH.fast(monkeypatch)
    ca, _der, cert, key = T.make_tls(tmp_path)
    packs = IH.Packs()
    with FaultServer(tls=(cert, key)) as srv:
        packs.publish(srv)
        ins = IH.make_installer(tmp_path, srv)
        ins.tls = ssl.create_default_context(cafile=ca)
        ins.app.clock.set_utc(None)
        got = []
        ins.app.clock.set_net = got.append
        srv.faults.append({"path": "/catalog.json", "date": "Wed, 30 Dec 2026 13:45:10 GMT"})
        assert asyncio.run(ins.open())
        assert got == [1798638310]
        # a device that has a time keeps it
        ins.close()
        ins.app.clock.set_utc(1798632000)
        assert asyncio.run(ins.open())
        assert got == [1798638310]
