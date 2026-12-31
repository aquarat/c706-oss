# SPDX-License-Identifier: GPL-3.0-or-later
"""The catalogue's multi-file entries, what the device makes of them and the
host tool that writes it: parsing (files, groups, base; bad entries left
out; target folders checked), entries against what is on the device
(installed, update, partial, packs copied over USB), updates that fetch only
what changed, removal, RegionDownload's stepped re-hash and discard, and
tools/mappack/mkcatalog.py scan over real packs."""

import asyncio
import hashlib
import json
import os
import shutil

import pytest

import install_helpers as IH
import mkcatalog
from c706 import compat
from c706.maps import catalog, install
from netfault import FaultServer

BASE = "https://maps.example/c706/catalog.json"


def entry(rid="gb", **kw):
    e = {"id": rid, "name": rid.upper(), "version": "2027-01-01", "format": 1,
         "bounds": [-1, 50, 1, 52], "size": 1000, "sha256": "a" * 64,
         "url": "%s-2027-01-01.c7m" % rid}
    e.update(kw)
    return e


def xfile(**kw):
    f = {"kind": "routing", "dir": "c706/maps", "name": "gb.c7n", "size": 500,
         "sha256": "c" * 64, "url": "gb-2027-01-01.c7n"}
    f.update(kw)
    return f


def parse(entries, **top):
    d = mkcatalog.make(entries, "2027-01-01T00:00:00Z")
    d.update(top)
    return catalog.parse(json.dumps(d), BASE)


# ---- parsing --------------------------------------------------------------------------------


def test_extra_files_groups_and_base():
    c = parse([entry(group="Europe", files=[xfile(), xfile(kind="poi", dir="c706/poi/eu",
                                                       name=None, url="x/gb-pois.bin?v=2",
                                                       version="2027-02-01", format=3)]),
               entry("za")], groups=["Africa", "Europe", 7])
    r = c.get("gb")
    assert r.group == "Europe" and c.get("za").group is None
    assert c.groups == ["Africa", "Europe"]
    f, g = r.files
    assert (f.kind, f.dir, f.name, f.size, f.version, f.format) == (
        "routing", "c706/maps", "gb.c7n", 500, "2027-01-01", None)
    assert f.url == "https://maps.example/c706/gb-2027-01-01.c7n" and f.filename() == "gb.c7n"
    assert f.id == "gb"
    # name defaults to <id> + the URL's extension; version and format are the file's own
    assert (g.kind, g.dir, g.name, g.version, g.format) == ("poi", "c706/poi/eu", "gb.bin",
                                                            "2027-02-01", 3)
    assert g.url == "https://maps.example/c706/x/gb-pois.bin?v=2"
    # "base": the files live elsewhere (also over plain HTTP, checked by their hashes)
    c = parse([entry(files=[xfile()], dem={"format": 1, "version": "v", "size": 1,
                                           "sha256": "b" * 64, "url": "gb.c7d"})],
              base="http://packs.example/2027-01/")
    r = c.get("gb")
    assert r.url == "http://packs.example/2027-01/gb-2027-01-01.c7m"
    assert r.dem.url == "http://packs.example/2027-01/gb.c7d"
    assert r.files[0].url == "http://packs.example/2027-01/gb-2027-01-01.c7n"
    c = parse([entry()], base="packs/")             # relative to the catalogue
    assert c.get("gb").url == "https://maps.example/c706/packs/gb-2027-01-01.c7m"
    c = parse([entry(url="https://other.example/gb.c7m")], base="http://packs.example/")
    assert c.get("gb").url == "https://other.example/gb.c7m"       # absolute wins


def test_a_format_1_catalogue_parses_as_before():
    with open(os.path.join(IH.ROOT, "tests/data/maps/oakham.json")) as f:
        e = json.load(f)
    c = parse([e])
    r = c.regions[0]
    assert r.files == [] and r.group is None and r.dem is None and c.groups == []


@pytest.mark.parametrize("bad", [
    {"dir": "/sd/c706/routing"}, {"dir": "c706"}, {"dir": "routing"}, {"dir": "c706/../etc"},
    {"dir": "c706/config"}, {"dir": "c706/rides"}, {"dir": "c706/logs"}, {"dir": "c706/routes"},
    {"dir": "c706/a/b/c/d"}, {"dir": "c706/rou ting"}, {"dir": "c706\\routing"},
    {"dir": "c706/.hidden"}, {"dir": 5},
    {"name": "../gb.c7n"}, {"name": "a/b.c7n"}, {"name": ""}, {"name": ".profile"},
    {"name": "gb.c7n.part"}, {"name": "gb.state"}, {"name": "x.tmp"},
    {"kind": ""}, {"kind": "map"}, {"kind": "dem"}, {"kind": "a b"},
    {"sha256": "abc"}, {"size": "big"}, {"size": -1}, {"url": None},
])
def test_bad_extra_file_is_left_out_and_the_region_stays(bad):
    f = xfile()
    f.update(bad)
    c = parse([entry(files=[f, xfile(dir="c706/extra", name="ok.c7n")])])
    r = c.get("gb")
    assert [x.name for x in r.files] == ["ok.c7n"]
    for drop in ("dir", "kind", "size", "sha256", "url"):
        f = xfile()
        del f[drop]
        assert parse([entry(files=[f])]).get("gb").files == []
    assert parse([entry(files="x")]).get("gb").files == []
    assert parse([entry(files=[5, None])]).get("gb").files == []


def test_safe_dir():
    for ok in ("c706/maps", "c706/routing", "c706/routing/v1", "c706/poi_2/eu-west"):
        assert catalog.safe_dir(ok), ok
    for bad in ("c706", "c706/", "c706//x", "maps", "c706/config", "c706/config/x", None):
        assert not catalog.safe_dir(bad), bad


def test_entries_order_by_group_then_name():
    c = parse([entry("za", name="South Africa", group="Africa"),
               entry("fr", name="France", group="Europe"),
               entry("be", name="Belgium", group="Europe"),
               entry("xx", name="Atlantis"),
               entry("nz", name="New Zealand", group="Oceania"),
               entry("as", name="Samoa", group="Asia and Pacific"),
               entry("gb", name="United Kingdom", group="United Kingdom and Ireland")],
              groups=["United Kingdom and Ireland", "Europe"])
    es = install.entries(c)
    assert [e.id for e in es] == ["gb", "be", "fr", "za", "as", "nz", "xx"]
    e = es[0]
    assert [f.kind for f in e.files] == ["map"] and e.files[0].rel == "c706/maps/gb.c7m"
    assert e.size == 1000


# ---- entries against the device -----------------------------------------------------------------


@pytest.fixture
def env(tmp_path, monkeypatch):
    IH.fast(monkeypatch)
    packs = IH.Packs()
    srv = FaultServer().start()
    packs.publish(srv)
    ins = IH.make_installer(tmp_path, srv)
    yield ins, srv, packs
    srv.stop()


def test_states_none_installed_update(env):
    ins, srv, packs = env
    asyncio.run(ins.open())
    gb = ins.entry("gb")
    assert (gb.state, gb.need, gb.have, gb.replaces, len(gb.todo)) == ("none", 300000, 0, 0, 3)
    job = IH.run_job(ins, ["gb"], opened=True)
    assert job.state == "done"
    gb = ins.entry("gb")
    assert (gb.state, gb.need, gb.todo) == ("installed", 0, [])
    assert not ins.toggle("gb")                         # nothing to fetch: cannot be chosen
    assert ins.local.size("gb") == 300000 and ins.local.total() == 300000

    # a new catalogue: the map and the routing file changed, the DEM did not
    dem = [e for e in packs.entries if e["id"] == "gb"][0]["dem"]
    new = packs.add("gb", "United Kingdom", "United Kingdom and Ireland", (210000, 40000, 60000),
                    7, routing=True, version="2027-07-01")
    new["dem"] = dem
    packs.publish(srv)
    ins.close()
    asyncio.run(ins.open())
    gb = ins.entry("gb")
    assert gb.state == "update" and gb.version == "2027-07-01"
    assert [f.kind for f in gb.todo] == ["map", "routing"]
    assert gb.need == 270000 and gb.replaces == 260000
    plan_free = 10 ** 9
    ins.toggle("gb")
    p = install.Plan([gb], 8 * 10 ** 9, plan_free)
    assert p.download == 270000 and p.adds == 10000 and p.free_after == plan_free - 10000
    n = len(srv.log)
    job = IH.run_job(ins, ["gb"], opened=True)
    assert job.state == "done"
    assert [pth for pth, _r in srv.log[n:]] == ["/gb-2027-07-01.c7m", "/gb-2027-07-01.c7n"]
    assert IH.read(ins.root, "c706/maps/gb.c7m") == packs.data("gb-2027-07", ".c7m") \
        or IH.read(ins.root, "c706/maps/gb.c7m") == srv.files["/gb-2027-07-01.c7m"]
    assert IH.read(ins.root, "c706/maps/gb.c7n") == srv.files["/gb-2027-07-01.c7n"]
    assert IH.read(ins.root, "c706/maps/gb.c7d") == srv.files["/gb-2027-01-01.c7d"]
    assert ins.entry("gb").state == "installed" and ins.local.packs["gb"]["version"] == "2027-07-01"
    assert IH.leftovers(ins.root) == []


def test_an_extra_file_added_to_the_catalogue_makes_an_update(env):
    ins, srv, packs = env
    job = IH.run_job(ins, ["fr"])
    assert job.state == "done" and ins.entry("fr").state == "installed"
    e = [x for x in packs.entries if x["id"] == "fr"][0]
    r = IH.blob(30000, 9)
    e["files"] = [{"kind": "routing", "dir": "c706/maps", "name": "fr.c7n",
                   "size": len(r), "sha256": IH.sha(r), "url": "fr-2027-01-01.c7n"}]
    srv.files["/fr-2027-01-01.c7n"] = r
    packs.publish(srv)
    ins.close()
    asyncio.run(ins.open())
    fr = ins.entry("fr")
    assert fr.state == "update" and [f.kind for f in fr.todo] == ["routing"] and fr.need == 30000
    assert fr.replaces == 0


def test_pack_copied_over_usb_is_known_by_its_version(env):
    ins, srv, packs = env
    # the same pack as the catalogue's, copied by hand: no record, compared by version
    import mkcatalog as MK
    src = os.path.join(IH.ROOT, "tests/data/maps/oakham.c7m")
    d = os.path.join(ins.root, "c706/maps")
    os.makedirs(d)
    shutil.copy(src, os.path.join(d, "test-oakham.c7m"))
    size = os.path.getsize(src)
    e = {"id": "test-oakham", "name": "Oakham (test)", "version": "2026-12-27", "format": 1,
         "bounds": [-0.76, 52.645, -0.68, 52.69], "size": size, "sha256": MK.sha256_file(src),
         "url": "test-oakham-2026-12-27.c7m"}
    packs.entries.append(e)
    packs.publish(srv)
    asyncio.run(ins.open())
    assert ins.entry("test-oakham").state == "installed"
    assert ins.local.packs["test-oakham"]["name"] == "Oakham (test)"
    assert ins.local.packs["test-oakham"]["files"][0]["sha256"] is None
    # another version in the catalogue: an update
    e["version"] = "2027-06-01"
    packs.publish(srv)
    ins.close()
    asyncio.run(ins.open())
    oak = ins.entry("test-oakham")
    assert oak.state == "update" and oak.replaces == size


def test_record_is_dropped_when_a_file_was_removed_by_hand(env):
    ins, srv, packs = env
    IH.run_job(ins, ["gb", "za"])
    os.remove(os.path.join(ins.root, "c706/maps/gb.c7n"))
    os.remove(os.path.join(ins.root, "c706/maps/za.c7m"))
    ins.refresh()
    gb = ins.entry("gb")
    assert gb.state == "update" and [f.kind for f in gb.todo] == ["routing"]
    assert ins.entry("za").state == "none" and "za" not in ins.local.packs
    # a file changed behind the record's back no longer counts as checked
    with open(os.path.join(ins.root, "c706/maps/gb.c7d"), "ab") as f:
        f.write(b"x")
    ins.refresh()
    assert [f.kind for f in ins.entry("gb").todo] == ["dem", "routing"]


def test_remove_deletes_every_file_of_a_pack(env):
    ins, srv, packs = env
    IH.run_job(ins, ["gb", "za"])
    with open(os.path.join(ins.root, "c706/maps/gb.c7n.part"), "wb") as f:
        f.write(b"x" * 10)
    assert ins.remove("gb") == 300000
    files = IH.tree(ins.root)
    assert not [k for k in files if "/gb." in k]
    assert "c706/maps/za.c7m" in files and ins.entry("gb").state == "none"
    assert ins.local.packs.keys() == {"za"}
    assert ins.remove("nothing") == 0


def test_manifest_paths_outside_the_allowed_folders_are_ignored(env):
    ins, srv, packs = env
    os.makedirs(os.path.join(ins.root, "c706/maps"))
    os.makedirs(os.path.join(ins.root, "c706/config"))
    victim = os.path.join(ins.root, "c706/config/settings.json")
    with open(victim, "w") as f:
        f.write("{}")
    compat.atomic_write(os.path.join(ins.root, install.MANIFEST), json.dumps({
        "version": 1, "packs": {"evil": {"name": "Evil", "version": "1", "files": [
            {"kind": "x", "path": "c706/config/settings.json", "size": 2},
            {"kind": "x", "path": "../outside", "size": 2}, {"kind": "x", "path": 5}]}}}))
    ins.local.load()
    assert ins.local.packs == {}
    ins.remove("evil")
    assert os.path.exists(victim)


def test_partial_files_are_listed_and_removed(env):
    ins, srv, packs = env
    for rel, n in (("c706/maps/gb.c7m.part", 5000), ("c706/extra/gb.c7n.part", 300)):
        p = os.path.join(ins.root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(b"x" * n)
        compat.atomic_write(p[:-5] + ".state", "{}")
    compat.atomic_write(os.path.join(ins.root, install.QUEUE), json.dumps(
        {"version": 1, "ids": ["gb"], "dirs": ["c706/maps", "c706/extra", "c706/config"]}))
    assert sorted(ins.local.partial_files()) == [("c706/extra/gb.c7n.part", 300),
                                                ("c706/maps/gb.c7m.part", 5000)]
    assert ins.remove_partials() == 5300
    assert IH.leftovers(ins.root) == [] and ins.queued() == []


# ---- RegionDownload: stepped re-hash, discard -------------------------------------------------------


class R:
    def __init__(self, blob):
        self.id = "x"
        self.url = "u"
        self.size = len(blob)
        self.sha256 = hashlib.sha256(blob).hexdigest()
        self.version = "1"

    def filename(self):
        return "x.c7m"


def test_rehash_in_steps_then_resume(tmp_path):
    blob = IH.blob(50000)
    d = str(tmp_path)
    dl = catalog.RegionDownload(R(blob), d)
    dl.begin(200)
    dl.write(blob[:20000])
    assert dl.rehash_pending() == 0                 # mid-download: nothing to do
    dl.abort()
    assert dl.rehash_pending() == 0                 # this object hashed what it wrote
    dl.begin(206, {"Content-Range": "bytes 20000-49999/50000"})
    dl.write(blob[20000:30000])
    dl.abort()
    # a new object (after a restart) has to hash the file again
    dl2 = catalog.RegionDownload(R(blob), d)
    assert dl2.offset() == 30000 and dl2.rehash_pending() == 30000
    buf = bytearray(7000)
    left = []
    while dl2.rehash_pending():
        left.append(dl2.rehash_step(buf))
    assert left == [23000, 16000, 9000, 2000, 0]
    assert dl2.rehash_step(buf) == 0
    dl2.begin(206, {"Content-Range": "bytes 30000-49999/50000"})
    dl2.write(blob[30000:])
    assert open(dl2.finish(), "rb").read() == blob
    assert os.listdir(d) == ["x.c7m"]


def test_rehash_interrupted_and_legacy_begin(tmp_path):
    blob = IH.blob(50000)
    d = str(tmp_path)
    dl = catalog.RegionDownload(R(blob), d)
    dl.begin(200)
    dl.write(blob[:30000])
    dl.abort()
    dl2 = catalog.RegionDownload(R(blob), d)
    dl2.rehash_step(bytearray(4096))                # started, not finished
    dl2.begin(206, {"Content-Range": "bytes 30000-49999/50000"})    # hashes the rest itself
    dl2.write(blob[30000:])
    assert open(dl2.finish(), "rb").read() == blob


def test_rehash_of_a_file_shorter_than_it_was(tmp_path):
    blob = IH.blob(50000)
    d = str(tmp_path)
    dl = catalog.RegionDownload(R(blob), d)
    dl.begin(200)
    dl.write(blob[:30000])
    dl.abort()
    dl2 = catalog.RegionDownload(R(blob), d)
    with open(dl2.part, "wb") as f:                 # truncated behind its back
        f.write(blob[:10000])
    buf = bytearray(8192)
    while dl2.rehash_pending():
        dl2.rehash_step(buf)
    assert dl2.offset() == 0 and not os.path.exists(dl2.part)
    assert dl2.request_headers() == {}


def test_write_error_keeps_what_is_on_disk_for_the_hash(tmp_path):
    blob = IH.blob(50000)
    d = str(tmp_path)
    dl = catalog.RegionDownload(R(blob), d)
    dl.begin(200)
    dl.write(blob[:20000])
    real = dl.f

    class Full:
        def write(self, b):
            real.write(bytes(b[:1234]))             # a short write, then the error
            real.flush()
            raise OSError(28)

        def close(self):
            real.close()
    dl.f = Full()
    with pytest.raises(OSError):
        dl.write(blob[20000:24096])
    assert dl.f is None and dl.offset() == 21234 and dl.rehash_pending() == 21234
    assert dl.request_headers() == {"Range": "bytes=21234-"}
    dl.begin(206, {"Content-Range": "bytes 21234-49999/50000"})     # hashed here
    dl.write(blob[21234:])
    assert open(dl.finish(), "rb").read() == blob


def test_discard_removes_part_and_state(tmp_path):
    blob = IH.blob(50000)
    d = str(tmp_path)
    dl = catalog.RegionDownload(R(blob), d)
    dl.begin(200)
    dl.write(blob[:20000])
    dl.discard()
    assert os.listdir(d) == [] and dl.offset() == 0 and dl.request_headers() == {}
    dl.discard()                                    # twice is fine
    dl.begin(200)                                   # and it can start again
    dl.write(blob)
    assert open(dl.finish(), "rb").read() == blob


def test_recover_any_file(tmp_path):
    d = str(tmp_path)
    for name, verified in (("gb.c7n", True), ("fr.c7n", False), ("gb.c7m", True)):
        with open(os.path.join(d, name + ".part"), "wb") as f:
            f.write(b"data")
        compat.atomic_write(os.path.join(d, name + ".state"), json.dumps({"verified": verified}))
    assert catalog.recover(d) == ["gb"]             # as before: map and DEM packs only
    assert sorted(catalog.recover(d, any_file=True)) == ["gb.c7n"]
    assert sorted(os.listdir(d)) == ["fr.c7n.part", "fr.c7n.state", "gb.c7m", "gb.c7n"]


# ---- the host tool ----------------------------------------------------------------------------------


def make_packs(tmp_path):
    d = os.path.join(str(tmp_path), "packs")
    os.makedirs(d)
    shutil.copy(os.path.join(IH.ROOT, "tests/data/maps/oakham.c7m"),
                os.path.join(d, "test-oakham.c7m"))
    shutil.copy(os.path.join(IH.ROOT, "tests/data/route/tiny.c7d"),
                os.path.join(d, "test-oakham.c7d"))
    shutil.copy(os.path.join(IH.ROOT, "tests/data/maps/brighton.c7m"),
                os.path.join(d, "test-brighton.c7m"))
    with open(os.path.join(d, "test-oakham.c7n"), "wb") as f:
        f.write(IH.blob(12345, 3))
    with open(os.path.join(d, "notes.txt"), "w") as f:
        f.write("not a pack")
    return d


def test_mkcatalog_scan_writes_an_upload_folder(tmp_path, capsys):
    from c706.maps.pack import read_meta
    d = make_packs(tmp_path)
    bid = read_meta(os.path.join(d, "test-brighton.c7m"))[1]["id"]
    if bid != "test-brighton":
        os.rename(os.path.join(d, "test-brighton.c7m"), os.path.join(d, bid + ".c7m"))
    up = os.path.join(str(tmp_path), "upload")
    groups = os.path.join(str(tmp_path), "groups.json")
    with open(groups, "w") as f:
        json.dump({"groups": ["Tests"], "regions": {"test-oakham": "Tests"}}, f)
    assert mkcatalog.main(["scan", d, "--out", up, "--extra", ".c7n=routing:c706/maps",
                           "--groups", groups, "--generated", "2027-01-01T03:00:00Z"]) == 0
    doc = json.load(open(os.path.join(up, "catalog.json")))
    assert doc["catalog"] == 1 and doc["generated"] == "2027-01-01T03:00:00Z"
    assert doc["attribution"].endswith("OpenStreetMap contributors") and doc["licence"] == "ODbL-1.0"
    assert doc["licence_url"] == "https://www.openstreetmap.org/copyright"
    assert doc["groups"] == ["Tests"]
    oak = [e for e in doc["regions"] if e["id"] == "test-oakham"][0]
    src = os.path.join(d, "test-oakham.c7m")
    assert oak["name"] == "Oakham (test)" and oak["version"] == "2026-12-27" and oak["format"] == 1
    assert oak["size"] == os.path.getsize(src) and oak["sha256"] == mkcatalog.sha256_file(src)
    assert oak["bounds"] == [-0.76, 52.645, -0.68, 52.69] and oak["labels"] == 1
    assert oak["url"] == "test-oakham-2026-12-27.c7m" and oak["group"] == "Tests"
    assert oak["built"] == "2026-12-28T00:00:00Z"
    dem = oak["dem"]
    assert dem["format"] == 1 and dem["res_arcsec"] in (1, 3) and dem["size"] == os.path.getsize(
        os.path.join(d, "test-oakham.c7d"))
    assert dem["url"] == "test-oakham-%s.c7d" % dem["version"] and "attribution" in dem
    assert oak["files"] == [{"kind": "routing", "dir": "c706/maps", "name": "test-oakham.c7n",
                             "version": "2026-12-27", "size": 12345,
                             "sha256": IH.sha(IH.blob(12345, 3)),
                             "url": "test-oakham-2026-12-27.c7n"}]
    other = [e for e in doc["regions"] if e["id"] != "test-oakham"][0]
    assert "dem" not in other and "files" not in other and "group" not in other
    # the upload folder: the catalogue and every file under the name it gives
    names = sorted(os.listdir(up))
    assert names == sorted(["catalog.json", oak["url"], dem["url"], oak["files"][0]["url"],
                            other["url"]])
    assert mkcatalog.sha256_file(os.path.join(up, oak["url"])) == oak["sha256"]
    assert not os.path.samefile(os.path.join(up, oak["url"]), src)  # a copy of its own
    # the device parses it, files and all
    cat = catalog.parse(open(os.path.join(up, "catalog.json")).read(), BASE)
    r = cat.get("test-oakham")
    assert r.dem is not None and [f.name for f in r.files] == ["test-oakham.c7n"]
    assert [e.id for e in install.entries(cat)][0] == "test-oakham"
    # running it again changes nothing; a rebuilt pack under the same version is refused
    assert mkcatalog.main(["scan", d, "--out", up, "--extra", ".c7n=routing:c706/maps",
                           "--groups", groups, "--generated", "2027-01-01T03:00:00Z"]) == 0
    with open(os.path.join(d, "test-oakham.c7n"), "wb") as f:
        f.write(b"rebuilt")
    with pytest.raises(SystemExit):
        mkcatalog.main(["scan", d, "--out", up, "--extra", ".c7n=routing:c706/maps"])
    assert "new version" in capsys.readouterr().err
    # --link: hard links (no second copy of a 700 MB pack)
    up2 = os.path.join(str(tmp_path), "upload2")
    assert mkcatalog.main(["scan", d, "--out", up2, "--link"]) == 0
    assert os.path.samefile(os.path.join(up2, oak["url"]), src)


def test_mkcatalog_scan_keeps_entries_of_the_live_catalogue(tmp_path, capsys):
    """--keep / --keep-id: an entry whose files are not rebuilt (the United
    Kingdom's, with its postcode file) is copied from the host's catalogue
    exactly, beside the entries that were built."""
    d = make_packs(tmp_path)
    live = {"catalog": 1, "generated": "2026-12-30T20:31:23Z", "regions": [
        {"id": "gb", "name": "United Kingdom", "version": "2026-12-28", "format": 1,
         "size": 10, "sha256": "ab" * 32, "url": "gb-2026-12-28.c7m",
         "bounds": [-8.7, 49.8, 1.8, 60.9], "group": "United Kingdom and Ireland",
         "files": [{"kind": "postcodes", "dir": "c706/maps", "name": "gb.c7p",
                    "version": "2026-10-19", "size": 7, "sha256": "cd" * 32,
                    "url": "gb-2026-10-19.c7p"}]},
        {"id": "za", "name": "South Africa", "version": "2026-12-29", "format": 1, "size": 1,
         "sha256": "ef" * 32, "url": "za-2026-12-29.c7m", "bounds": [16.3, -35.0, 33.0, -22.0]}]}
    lp = os.path.join(str(tmp_path), "live.json")
    json.dump(live, open(lp, "w"))
    up = os.path.join(str(tmp_path), "upload")
    assert mkcatalog.main(["scan", d, "--out", up, "--extra", ".c7n=routing:c706/maps",
                           "--keep", lp, "--keep-id", "gb", "--no-files"]) == 0
    doc = json.load(open(os.path.join(up, "catalog.json")))
    ids = [e["id"] for e in doc["regions"]]
    assert "gb" in ids and "za" not in ids and "test-oakham" in ids
    assert [e for e in doc["regions"] if e["id"] == "gb"][0] == live["regions"][0]
    assert doc["groups"][0] == "United Kingdom and Ireland"
    with pytest.raises(SystemExit):
        mkcatalog.main(["scan", d, "--out", up, "--keep", lp, "--keep-id", "fr"])
    assert "no entry fr" in capsys.readouterr().err


def test_mkcatalog_scan_refusals(tmp_path, capsys):
    d = os.path.join(str(tmp_path), "packs")
    os.makedirs(d)
    up = os.path.join(str(tmp_path), "up")
    with pytest.raises(SystemExit):
        mkcatalog.main(["scan", d, "--out", up])            # no packs
    shutil.copy(os.path.join(IH.ROOT, "tests/data/maps/oakham.c7m"), os.path.join(d, "gb.c7m"))
    with pytest.raises(SystemExit):
        mkcatalog.main(["scan", d, "--out", up])            # the file is not named by its id
    assert "test-oakham.c7m" in capsys.readouterr().err
    os.rename(os.path.join(d, "gb.c7m"), os.path.join(d, "test-oakham.c7m"))
    with open(os.path.join(d, "test-oakham.c7n"), "wb") as f:
        f.write(b"x")
    for bad in (".c7n=routing:c706/config", ".c7n=routing:/sd/x", "c7n=routing:c706/r",
                ".c7m=map:c706/maps", ".c7n=routing"):
        with pytest.raises(SystemExit):
            mkcatalog.main(["scan", d, "--out", up, "--extra", bad])
    assert not os.path.exists(os.path.join(up, "catalog.json"))
    assert mkcatalog.main(["scan", d, "--out", up, "--no-files", "--base",
                           "http://packs.example/v1/"]) == 0
    assert os.listdir(up) == ["catalog.json"]
    doc = json.load(open(os.path.join(up, "catalog.json")))
    assert doc["base"] == "http://packs.example/v1/" and "groups" not in doc


def test_mkcatalog_groups_by_country_code():
    assert mkcatalog.group_of("gb") == "United Kingdom and Ireland"
    assert mkcatalog.group_of("ie") == "United Kingdom and Ireland"
    assert mkcatalog.group_of("es-canarias") == "Europe" and mkcatalog.group_of("fr") == "Europe"
    assert mkcatalog.group_of("za") == "Africa" and mkcatalog.group_of("test-oakham") is None
    assert mkcatalog.group_of("za", {"za": "Southern Africa"}) == "Southern Africa"
    es = [{"id": "a", "group": "Europe"}, {"id": "b", "group": "Africa"},
          {"id": "c", "group": "Zeta"}, {"id": "d", "group": "Alpha"}, {"id": "e"}]
    assert mkcatalog.group_list(es) == ["Europe", "Africa", "Alpha", "Zeta"]
    assert mkcatalog.group_list(es, ["Zeta"]) == ["Zeta", "Europe", "Africa", "Alpha"]


def test_mkcatalog_entries_mode_still_works(tmp_path):
    out = os.path.join(str(tmp_path), "catalog.json")
    assert mkcatalog.main(["-o", out, os.path.join(IH.ROOT, "tests/data/maps/oakham.json"),
                           os.path.join(IH.ROOT, "tests/data/maps/brighton.json")]) == 0
    doc = json.load(open(out))
    assert [e["id"] for e in doc["regions"]] == sorted(e["id"] for e in doc["regions"])
    assert len(catalog.parse(json.dumps(doc), BASE).regions) == 2


def test_pack_close_gives_its_staging_buffer_back_at_once():
    """8 KB of internal RAM per open pack on the device: freed by close(), not
    when the collector finds the object (measured on the C706: closing and
    reopening two packs left 12 KB free instead of 30 KB)."""
    from c706.maps.pack import Pack
    p = Pack(os.path.join(IH.ROOT, "tests/data/maps/oakham.c7m"))
    freed = []

    class Stage:
        def deinit(self):
            freed.append(1)
    p._stage = Stage()
    p.close()
    assert freed == [1] and p._stage is None
    p.close()                                       # twice is fine
    assert freed == [1]


# ---- routing packs live beside the map packs (fable review 261230 net-7) -------------------------


OAKHAM_MAP = os.path.join(IH.ROOT, "tests", "data", "maps", "oakham.c7m")
OAKHAM_NET = os.path.join(IH.ROOT, "tests", "data", "routing", "oakham.c7n")
OAKHAM = (526700000, -7300000)          # lat, lon in 1e-7 degrees, inside both packs


def oakham_server(srv):
    with open(OAKHAM_MAP, "rb") as f:
        m = f.read()
    with open(OAKHAM_NET, "rb") as f:
        n = f.read()
    e = {"id": "test-oakham", "name": "Oakham (test)", "version": "2026-12-27", "format": 1,
         "bounds": [-0.76, 52.645, -0.68, 52.69], "size": len(m), "sha256": IH.sha(m),
         "url": "test-oakham-2026-12-27.c7m",
         "files": [{"kind": "routing", "dir": "c706/maps", "name": "test-oakham.c7n",
                    "version": "2026-12-30", "size": len(n), "sha256": IH.sha(n),
                    "url": "test-oakham-2026-12-30.c7n"}]}
    srv.files["/" + e["url"]] = m
    srv.files["/" + e["files"][0]["url"]] = n
    srv.files["/catalog.json"] = json.dumps(mkcatalog.make([e], "2027-01-01T00:00:00Z")).encode()
    return e


def test_an_installed_routing_pack_is_found_by_the_router_without_a_restart(tmp_path, monkeypatch):
    """The catalogue's `dir` for routing packs is c706/maps, the folder
    c706.routing.pack reads. The router lists that folder at every search, so
    a pack the installer has just swapped in is used by the next one."""
    from c706.routing import pack as rpack
    IH.fast(monkeypatch)
    with FaultServer() as srv:
        e = oakham_server(srv)
        ins = IH.make_installer(tmp_path, srv)
        assert e["files"][0]["dir"] == rpack.MAPS_DIR == install.MAPS_DIR
        assert rpack.pack_for(ins.root, [OAKHAM]) is None
        job = IH.run_job(ins, ["test-oakham"])
        assert job.state == "done"
        path = rpack.pack_for(ins.root, [OAKHAM])
        assert path == rpack.packs_dir(ins.root) + "/test-oakham.c7n"
        p = rpack.NetPack(path)
        assert p.meta["id"] == "test-oakham"
        p.close()
        # deleted with its map pack, and gone for the router at once
        assert ins.remove("test-oakham") > 0
        assert rpack.list_packs(ins.root) == [] and IH.tree(ins.root).keys() == {
            "c706/maps/installed.json"}


def test_routing_pack_copied_over_usb_belongs_to_its_map_pack(tmp_path, monkeypatch):
    """A .c7n beside the map pack with no record (copied over USB): part of
    the same pack for the sums and for delete, and compared with the
    catalogue by size and the version in its own metadata."""
    IH.fast(monkeypatch)
    with FaultServer() as srv:
        oakham_server(srv)
        ins = IH.make_installer(tmp_path, srv)
        d = os.path.join(ins.root, "c706/maps")
        os.makedirs(d)
        shutil.copy(OAKHAM_MAP, os.path.join(d, "test-oakham.c7m"))
        shutil.copy(OAKHAM_NET, os.path.join(d, "test-oakham.c7n"))
        asyncio.run(ins.open())
        p = ins.local.packs["test-oakham"]
        assert sorted((f["kind"], f["version"]) for f in p["files"]) == [
            ("map", "2026-12-27"), ("routing", "2026-12-30")]
        assert ins.local.size("test-oakham") == sum(
            os.path.getsize(x) for x in (OAKHAM_MAP, OAKHAM_NET))
        assert ins.entry("test-oakham").state == "installed"
        assert srv.log == [("/catalog.json", None)]          # nothing to fetch
        ins.remove("test-oakham")
        assert [k for k in IH.tree(ins.root) if k.endswith((".c7m", ".c7n"))] == []


def test_a_routing_pack_whose_swap_the_power_interrupted_is_finished_at_open(tmp_path, monkeypatch):
    """recover() used to finish only map and elevation packs in c706/maps."""
    IH.fast(monkeypatch)
    with FaultServer() as srv:
        oakham_server(srv)
        ins = IH.make_installer(tmp_path, srv)
        d = os.path.join(ins.root, "c706/maps")
        os.makedirs(d)
        shutil.copy(OAKHAM_NET, os.path.join(d, "test-oakham.c7n.part"))
        compat.atomic_write(os.path.join(d, "test-oakham.c7n.state"),
                            json.dumps({"verified": True}))
        asyncio.run(ins.open())
        assert "c706/maps/test-oakham.c7n" in IH.tree(ins.root)
        assert IH.leftovers(ins.root) == []


# ---- partial downloads that can never be resumed are removed when the list opens -----------------


def _part(ins, rel, n, state):
    p = os.path.join(ins.root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p + ".part", "wb") as f:
        f.write(b"x" * n)
    if state is not None:
        compat.atomic_write(p + ".state", json.dumps(state))


def test_partial_files_that_cannot_be_resumed_are_removed_at_open(env):
    ins, srv, packs = env
    cat = packs.catalog()
    gb = [r for r in cat["regions"] if r["id"] == "gb"][0]
    good = {"sha256": gb["sha256"], "size": gb["size"], "verified": False}
    _part(ins, "c706/maps/gb.c7m", 5000, good)                       # resumable: kept
    _part(ins, "c706/maps/gb.c7d", 700, {"sha256": "0" * 64, "size": 9, "verified": False})
    _part(ins, "c706/maps/fr.c7m", 800, None)                        # no state
    _part(ins, "c706/maps/old-region.c7m", 900, dict(good))          # not in the catalogue
    compat.atomic_write(os.path.join(ins.root, install.QUEUE), json.dumps(
        {"version": 1, "ids": ["gb"], "dirs": ["c706/maps"]}))
    assert asyncio.run(ins.open())
    assert IH.leftovers(ins.root) == ["c706/maps/gb.c7m.part", "c706/maps/gb.c7m.state"]
    gb_e = ins.entry("gb")
    assert (gb_e.state, gb_e.have) == ("partial", 5000)
    assert ins.entry("fr").have == 0
    assert ins.queued() == ["gb"]                    # the batch can still be resumed


def test_sweep_leaves_a_running_job_alone(env):
    ins, srv, packs = env
    assert asyncio.run(ins.open())
    _part(ins, "c706/maps/fr.c7m", 800, None)
    ins.job = object()
    assert asyncio.run(ins.load_catalog())
    assert "c706/maps/fr.c7m.part" in IH.leftovers(ins.root)
    ins.job = None
    assert asyncio.run(ins.load_catalog())
    assert IH.leftovers(ins.root) == []


# ---- HTTPS only (fable review 261230 net-2) and sizes (net-6) -------------------------------------


def test_secure_parse_refuses_any_address_that_is_not_https():
    doc = mkcatalog.make([entry(files=[xfile()], dem={
        "format": 1, "version": "1", "size": 5, "sha256": "b" * 64, "url": "gb.c7d"})],
        "2027-01-01T00:00:00Z")
    assert len(catalog.parse(json.dumps(doc), BASE, secure=True).regions) == 1
    with pytest.raises(catalog.InsecureCatalog):
        catalog.parse(json.dumps(doc), "http://maps.example/catalog.json", secure=True)
    with pytest.raises(catalog.InsecureCatalog):
        catalog.parse(json.dumps(doc), None, secure=True)       # relative, nothing to resolve against
    for change in ({"base": "http://plain.example/"}, {"base": "ftp://x/"},
                   {"base": "HTTP://plain.example/x/"}):
        d = dict(doc)
        d.update(change)
        with pytest.raises(catalog.InsecureCatalog):
            catalog.parse(json.dumps(d), BASE, secure=True)
    # "//host/" is a path on the catalogue's own host here, not another host
    d = dict(doc)
    d["base"] = "//plain.example/"
    assert catalog.parse(json.dumps(d), BASE, secure=True).regions[0].url == \
        "https://maps.example//plain.example/gb-2027-01-01.c7m"
    for where in ("url", "dem", "files"):
        d = json.loads(json.dumps(doc))
        r = d["regions"][0]
        if where == "url":
            r["url"] = "http://plain.example/gb.c7m"
        elif where == "dem":
            r["dem"]["url"] = "http://plain.example/gb.c7d"
        else:
            r["files"][0]["url"] = "http://plain.example/gb.c7n"
        with pytest.raises(catalog.InsecureCatalog):
            catalog.parse(json.dumps(d), BASE, secure=True)
        assert len(catalog.parse(json.dumps(d), BASE).regions) == 1     # tools: not their rule
    # an absolute https address on another host is fine
    d = json.loads(json.dumps(doc))
    d["regions"][0]["url"] = "HTTPS://other.example/gb.c7m"
    assert catalog.parse(json.dumps(d), BASE, secure=True).regions[0].url.startswith("HTTPS://")


def test_plain_catalogue_address_is_refused_without_a_request(env):
    ins, srv, packs = env
    ins.plain_http = False              # as on the device
    assert not asyncio.run(ins.open())
    assert (ins.state, ins.error) == ("error", "The map list's address is not HTTPS")
    assert srv.log == []


@pytest.mark.parametrize("size", [-1, -700000000, 1.5, True, "12", None, [5], 1e999, float("nan")])
def test_bad_sizes_are_refused(size):
    def doc(**kw):
        return json.dumps(mkcatalog.make([entry(**kw)], "2027-01-01T00:00:00Z"))
    with pytest.raises(catalog.CatalogError):
        catalog.parse(doc(size=size), BASE)
    dem = {"format": 1, "version": "1", "size": size, "sha256": "b" * 64, "url": "gb.c7d"}
    assert catalog.parse(doc(dem=dem), BASE).get("gb").dem is None
    assert catalog.parse(doc(files=[xfile(size=size)]), BASE).get("gb").files == []


def test_whole_numbers_given_as_floats_are_sizes():
    d = mkcatalog.make([entry(size=1000.0)], "2027-01-01T00:00:00Z")
    assert catalog.parse(json.dumps(d), BASE).get("gb").size == 1000


def test_too_many_regions_and_odd_shapes_are_refused():
    many = [entry("r%d" % i) for i in range(catalog.MAX_REGIONS + 1)]
    with pytest.raises(catalog.CatalogError):
        catalog.parse(json.dumps(mkcatalog.make(many, "2027-01-01T00:00:00Z")), BASE)
    ok = catalog.parse(json.dumps(mkcatalog.make(many[:-1], "2027-01-01T00:00:00Z")), BASE)
    assert len(ok.regions) == catalog.MAX_REGIONS
    for text in ('{"catalog": 1, "regions": {"a": 1}}', '{"catalog": 1, "regions": 5}',
                 '{"catalog": 1e999, "regions": []}', '{"catalog": [1], "regions": []}',
                 '{"catalog": 1, "regions": [5]}', '{"catalog": 1, "regions": [null]}',
                 '{"catalog": 1, "regions": [{"id": "a", "version": "1", "format": 1e999,'
                 ' "bounds": [0, 0, 1, 1], "size": 5, "sha256": "%s", "url": "a.c7m"}]}'
                 % ("a" * 64)):
        with pytest.raises(catalog.CatalogError):
            catalog.parse(text, BASE)


@pytest.mark.parametrize("body", [
    b'{"catalog": 1, "regions": [{"id": "gb", "name": "UK", "version": "1", "format": 1,'
    b' "bounds": [0, 0, 1, 1], "size": 1e999, "sha256": "' + b"a" * 64 + b'", "url": "gb.c7m"}]}',
    b'{"catalog": 1, "regions": 7}', b'[1, 2]', b'\xff\xfe not text',
])
def test_a_catalogue_that_cannot_be_read_always_ends_in_an_answer(env, body):
    """net-6: "size": 1e999 ended the catalogue task with an OverflowError
    and the screen stayed at "Getting the map list"."""
    ins, srv, packs = env
    srv.files["/catalog.json"] = body
    assert not asyncio.run(ins.open())
    assert (ins.state, ins.error) == ("error", "The map list could not be read")


# ---- names in the installer's own folder (fable review 261230 net-3, the part left open) ---------


@pytest.mark.parametrize("name", ["installed.json", "queue.json", "INSTALLED.JSON", "fr.c7m",
                                  "gb.c7m", "GB.C7M", "gb.c7d", "gb.json", "gb", "gb.",
                                  "gbx.c7n", "gb.x.c7n", "other.c7n"])
def test_extra_file_in_the_maps_folder_is_named_after_its_region(name):
    """c706/maps holds the installer's records and every region's packs: an
    extra file there is "<region id>.<ext>" and nothing else."""
    for d in ("c706/maps", "c706/Maps", "c706/maps."):
        assert parse([entry(files=[xfile(dir=d, name=name)])]).get("gb").files == []
    assert [f.name for f in parse([entry(files=[xfile(name="gb.c7n"),
                                                  xfile(dir="c706/poi", name=name)
                                                  if name not in ("gb.",) else xfile(
                                                      dir="c706/poi", name="ok.bin")])
                                   ]).get("gb").files][0] == "gb.c7n"
    assert [f.name for f in parse([entry(files=[xfile(name=None)])]).get("gb").files] == ["gb.c7n"]
    assert [f.name for f in parse([entry(files=[xfile(name="GB.c7n")])]).get("gb").files] == [
        "GB.c7n"]


def test_two_files_for_one_place_refuse_the_catalogue():
    for es in ([entry("gb"), entry("gb")], [entry("gb"), entry("GB")],
               [entry("gb", files=[xfile(dir="c706/poi", name="x.bin")]),
                entry("fr", files=[xfile(dir="c706/POI", name="X.bin")])],
               [entry("gb", files=[xfile(), xfile()])]):
        with pytest.raises(catalog.CatalogError):
            parse(es)
    assert len(parse([entry("gb", files=[xfile()]),
                      entry("fr", files=[xfile(name="fr.c7n")])]).regions) == 2
