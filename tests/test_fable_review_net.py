# SPDX-License-Identifier: GPL-3.0-or-later
"""Fable review 261230, track `net` (the map installer and what faces the
network): regression tests for confirmed defects. Each states the wanted
behaviour and fails today, so it is marked xfail(strict=True) (convention of
decision 118); remove the marker with the fix."""

import asyncio
import json
import os
import re
import subprocess

import pytest

import install_helpers as IH
from c706.maps import catalog, install
from netfault import FaultServer

ROOT = IH.ROOT
SRC = os.path.join(ROOT, "src")
MPY = os.environ.get("C706_MPUNIX", os.path.join(ROOT, "build", "mpunix", "micropython"))


# ---- net-1: a power loss during a download, on the device's file system (FAT) ------------

FAT_SCRIPT = r'''
import sys, os
sys.path.insert(0, sys.argv[1])
from c706.maps import catalog
SEC = 512


class Ram:
    def __init__(self, n=None, data=None):
        self.data = data if data is not None else bytearray(n * SEC)
    def readblocks(self, n, buf, off=0):
        buf[:] = memoryview(self.data)[n * SEC + off:n * SEC + off + len(buf)]
    def writeblocks(self, n, buf, off=0):
        self.data[n * SEC + off:n * SEC + off + len(buf)] = buf
    def ioctl(self, op, arg):
        if op == 4:
            return len(self.data) // SEC
        if op == 5:
            return SEC
        return 0


def free(path):
    st = os.statvfs(path)
    return st[0] * st[3]


class R:
    id = "gb"
    url = "https://maps.example/gb.c7m"
    version = "1"
    size = 12 * 1024 * 1024
    sha256 = "0" * 64
    def filename(self):
        return "gb.c7m"


bd = Ram(40000)                         # 20 MB of FAT, the firmware's own FatFs
os.VfsFat.mkfs(bd)
os.mount(os.VfsFat(bd), "/sd")
os.mkdir("/sd/c706")
os.mkdir("/sd/c706/maps")
before = free("/sd")
dl = catalog.RegionDownload(R(), "/sd/c706/maps")
dl.begin(200, {})
chunk = bytes(8192)
for i in range(1024):                   # 8 MB received, the transfer still running
    dl.write(chunk)
# the power goes: the medium as it is now, nothing closed
os.mount(os.VfsFat(Ram(data=bytearray(bd.data))), "/after")
size = 0
for e in os.ilistdir("/after/c706/maps"):
    if e[0] == "gb.c7m.part":
        size = e[3]
dl2 = catalog.RegionDownload(R(), "/after/c706/maps")
print("RESULT %d %d %d %d" % (dl.got, size, dl2.offset(), before - free("/after") - size))
'''


# fable review 261230 net-1, fixed: the partial file was never synced while a transfer ran;
# a power loss left it empty on FAT and its clusters lost (more in tests/test_install_fat.py)
def test_power_loss_on_fat_keeps_the_partial_file_and_loses_no_space(tmp_path):
    """Decision 136: a power loss keeps the partial file. On FAT the file's
    size reaches the medium only when the file is synced, and the installer
    never syncs while a transfer runs: after a power loss the partial file is
    empty and every cluster it had is allocated to nothing."""
    if not os.path.exists(MPY):
        pytest.skip("no MicroPython unix port (tools/mpunix.sh)")
    script = os.path.join(str(tmp_path), "fat.py")
    with open(script, "w") as f:
        f.write(FAT_SCRIPT)
    r = subprocess.run([MPY, "-X", "heapsize=96m", script, SRC], capture_output=True,
                       text=True, timeout=120)
    line = [ln for ln in r.stdout.splitlines() if ln.startswith("RESULT ")]
    assert line, r.stdout + r.stderr
    got, on_disk, resume_at, lost = [int(x) for x in line[0].split()[1:]]
    assert got == 8 * 1024 * 1024
    slack = 4 * 1024 * 1024             # what may be in flight between two syncs
    assert on_disk >= got - slack, "partial file after the power loss: %d bytes" % on_disk
    assert resume_at >= got - slack
    assert lost <= slack, "%d bytes of the volume belong to no file" % lost


# ---- net-2: packs over HTTPS only -------------------------------------------------------------


# fable review 261230 net-2, fixed: a pack was fetched over plain HTTP when the catalogue named
# an http:// address or the server redirected to one
@pytest.mark.parametrize("how", ["absolute-url", "base", "redirect"])
def test_packs_of_an_https_catalogue_are_never_fetched_over_plain_http(tmp_path, monkeypatch, how):
    """Owner rule: map and route packs are fetched over HTTPS only."""
    import ssl
    import test_wifi_client as T
    IH.fast(monkeypatch)
    ca, _der, cert, key = T.make_tls(tmp_path)
    packs = IH.Packs()
    with FaultServer(tls=(cert, key)) as srv, FaultServer() as plain:
        packs.publish(srv)
        plain.files.update(packs.files)
        cat = packs.catalog()
        if how == "absolute-url":
            for r in cat["regions"]:
                if r["id"] == "za":
                    r["url"] = plain.url("/" + r["url"])
        elif how == "base":
            cat["base"] = plain.url("/")
        else:
            srv.faults.append({"path": "/za-2027-01-01.c7m",
                               "redirect": plain.url("/za-2027-01-01.c7m")})
        srv.files["/catalog.json"] = json.dumps(cat).encode()
        ins = IH.make_installer(tmp_path, srv)
        ins.tls = ssl.create_default_context(cafile=ca)

        async def body():
            if not await ins.open():
                return None             # a catalogue refused for its plain addresses is fine
            if not ins.toggle("za"):
                return None
            return await IH.wait_job(ins.start(ins.plan()))
        job = asyncio.run(body())
        assert plain.log == [], "requests over plain HTTP: %r" % (plain.log,)
        # and the rider is told why, in plain words, without a retry
        if how == "redirect":
            assert job.state == "stopped" and job.retries == 0
            assert job.reason == "The map server redirected to an address that is not HTTPS"
            assert "c706/maps/za.c7m" not in IH.tree(ins.root)
        else:
            assert job is None
            assert (ins.state, ins.error) == (
                "error", "The map list names an address that is not HTTPS")


# ---- net-3: the folders a catalogue may not write to, on a case-insensitive volume ------------


# fable review 261230 net-3, fixed: safe_dir() compared names exactly; FAT ignores case and
# trailing dots, so c706/CONFIG is c706/config
@pytest.mark.parametrize("d", ["c706/CONFIG", "c706/Config/x", "c706/config.", "c706/Rides",
                               "c706/rides.", "c706/LOGS", "c706/Routes", "c706/DIAG"])
def test_safe_dir_refuses_the_firmware_folders_in_any_spelling_fat_accepts(d):
    assert catalog.safe_dir("c706/maps")
    assert not catalog.safe_dir("c706/config")
    assert not catalog.safe_dir(d)


# ---- net-4: Cancel while the last attempt is failing ------------------------------------------


# fable review 261230 net-4, fixed: Cancel pressed while the attempt that ended the batch was
# failing kept the partial files
def test_cancel_during_the_attempt_that_gives_up_still_deletes_the_partial_files(tmp_path,
                                                                                 monkeypatch):
    """Owner rule: Cancel deletes the partial downloads. The job looks at the
    cancel flag only between attempts; when the attempt in progress is the
    one that gives up ("No connection"), the batch ends as "stopped" and the
    partial file stays."""
    IH.fast(monkeypatch)
    monkeypatch.setattr(install, "BACKOFF_S", (0.3, 0.3))
    monkeypatch.setattr(install, "MAX_FAILS", 1)
    packs = IH.Packs()
    with FaultServer() as srv:
        packs.publish(srv)
        ins = IH.make_installer(tmp_path, srv)
        srv.faults.append({"path": "/gb-2027-01-01.c7m", "drop_after": 50000})
        state = {}
        real = ins.wifi_ok

        async def wifi_ok():
            if "down" not in state:
                return await real()
            state["asked"] = True       # the access point is gone: the join takes a while
            await asyncio.sleep(0.3)
            return False
        ins.wifi_ok = wifi_ok

        def during(job):
            if job.phase == "retry":
                state["down"] = True
            if "asked" in state and "cancelled" not in state:
                state["cancelled"] = True
                job.cancel()
        job = IH.run_job(ins, ["gb"], during)
        assert state.get("cancelled"), "the cancel was never sent"
        assert job.state == "cancelled", (job.state, job.reason)
        assert IH.leftovers(ins.root) == []


# ---- net-5: values of a catalogue that reach file names and sums ------------------------------


def _doc(**kw):
    r = {"id": "gb", "name": "UK", "version": "1", "format": 1, "bounds": [0, 0, 1, 1],
         "size": 1000, "sha256": "a" * 64, "url": "gb.c7m"}
    r.update(kw)
    return json.dumps({"catalog": 1, "regions": [r]})


# fable review 261230 net-5, fixed: a region id could hold a NUL, a backslash or control
# characters; with a NUL FatFs cuts the name there
@pytest.mark.parametrize("rid", ["installed.json\x00", "gb.c7m\x00", "sub\\x", "a\nb"])
def test_region_id_is_a_plain_name(rid):
    with pytest.raises(catalog.CatalogError):
        catalog.parse(_doc(id=rid), "https://maps.example/catalog.json")


# fable review 261230 net-6, fixed: a negative size passed and was subtracted from the storage
# sum; 1e999 ended the catalogue task
@pytest.mark.parametrize("text", [
    _doc(size=-700000000),
    _doc(dem={"format": 1, "version": "1", "size": -5, "sha256": "b" * 64, "url": "gb.c7d"}),
    _doc().replace('"size": 1000', '"size": 1e999'),
])
def test_sizes_are_checked(text):
    try:
        cat = catalog.parse(text, "https://maps.example/catalog.json")
    except catalog.CatalogError:
        return
    except ArithmeticError as e:        # not one of the errors load_catalog() reports
        pytest.fail("parse() raised %s" % type(e).__name__)
    for e in install.entries(cat):
        for f in e.files:
            assert f.size >= 0, (f.rel, f.size)


# ---- net-7: where the catalogue's documented example puts routing packs -----------------------


# fable review 261230 net-7, fixed: map-install.md told the upload job to install .c7n files
# into c706/routing; the router reads c706/maps
def test_documented_folder_for_routing_packs_is_the_one_the_router_reads():
    from c706.routing import pack as rpack
    with open(os.path.join(ROOT, "docs", "design", "map-install.md")) as f:
        m = re.search(r"--extra \.c7n=routing:(\S+)", f.read())
    assert m, "the upload command is no longer in map-install.md"
    assert rpack.packs_dir("").strip("/") == m.group(1).strip("/")


# ---- unconfirmed in the review, confirmed by reading: a route search and the installer ------------


def test_a_route_search_and_the_map_installer_exclude_each_other(tmp_path):
    """The review's suspicion: neither Guide._refused() nor
    Installer.refusal() looked at the other, so a search could read a .c7n
    the installer was replacing, and its thread's stack could be asked for
    while Wi-Fi and TLS held the internal RAM. A destination from the phone
    can arrive at any time, also while the pack list is open."""
    import test_nav_guide as NG
    from c706.route import guide as G
    app, nav, g, _ev = NG.make(tmp_path / "nav")
    NG.fix(app, *NG.HOME)

    class Ins:
        on = True

        def active(self):
            return self.on
    app.map_install = Ins()
    assert g.goto(NG.PARK[0], NG.PARK[1], "Park") == "failed"
    # one reason for the station, a download and the open list (the nav track's "wifi";
    # this track's "Maps are being installed" with the link's "busy" was dropped in the merge)
    assert g.err == "wifi" and g.searches == 0
    assert G.ERRORS["wifi"] == ("Wi-Fi is on", "Leave Menu > Maps to find a route.")
    assert g.status()["err"] == "wifi"
    assert "maps" not in G.ERRORS and "maps" not in G.LINK_ERR
    app.map_install.on = False
    assert g.goto(NG.PARK[0], NG.PARK[1], "Park") == "preview"

    # the other way round: the installer does not open while a search runs
    stub = IH.StubApp(tmp_path)

    class Guide:
        job = object()

        def searching(self):
            return self.job is not None

    class Nav:
        guide = Guide()

        def busy(self):
            return False
    stub.nav = Nav()
    ins = install.Installer(stub)
    assert ins.refusal() == ("A route is being found", "Try again when it is done")
    assert not ins.active()
    Guide.job = None
    assert ins.refusal() is None
    ins._session = True
    assert ins.active()
    ins._session = False
    ins.job = object()
    assert ins.active()
