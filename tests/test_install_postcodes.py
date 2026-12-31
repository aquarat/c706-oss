# SPDX-License-Identifier: GPL-3.0-or-later
"""The postcode file as an extra file of a catalogue entry
(docs/design/postcodes.md "Installing"; decision 261230-201000-171): the
catalogue's parser takes `<region id>.c7p` in c706/maps, the installer
fetches it with the entry, counts it in the entry's size and deletes it
with the pack; an entry that is already installed shows "Update" and
fetches only the new file; the lookup finds a file the installer has just
written, without a restart; a file copied over USB belongs to its pack; and
mkcatalog (scan with --extra .c7p, and `add` to a catalogue that exists)."""

import asyncio
import json
import os
import shutil

import pytest

import install_helpers as IH
import postcode_helpers as PH
from c706.maps import catalog, install
from c706.places import postcodes as P
from netfault import FaultServer

import mkcatalog  # noqa: E402  (tools/mappack, put on the path by install_helpers)

BASE = "https://maps.example/catalog.json"
OGL = "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/"
EXTRA = ".c7p=postcodes:c706/maps"


def with_postcodes(packs, srv, tmp_path, meta=None):
    """Add the made-up postcode file to the catalogue's gb entry, as
    mkcatalog does; -> its bytes."""
    path = os.path.join(str(tmp_path), "build", "gb.c7p")
    data = PH.write(path, meta=meta)
    e = [x for x in packs.entries if x["id"] == "gb"][0]
    x = mkcatalog.extra_entry("gb", e["version"], path, ".c7p", "postcodes", "c706/maps")
    e["files"] = [f for f in e.get("files", ()) if f["name"] != "gb.c7p"] + [x]
    srv.files["/" + x["url"]] = data
    packs.publish(srv)
    return data


@pytest.fixture
def env(tmp_path, monkeypatch):
    IH.fast(monkeypatch)
    packs = IH.Packs()
    srv = FaultServer().start()
    packs.publish(srv)
    ins = IH.make_installer(tmp_path, srv)
    yield ins, srv, packs, tmp_path
    srv.stop()


# ---- the catalogue ----------------------------------------------------------------------


def entry(files):
    return {"catalog": 1, "regions": [{
        "id": "gb", "name": "United Kingdom", "version": "2026-12-28", "format": 1,
        "bounds": [-8.7, 49.8, 1.8, 60.9], "size": 10, "sha256": "0" * 64,
        "url": "gb-2026-12-28.c7m", "files": files}]}


def pc(**kw):
    d = {"kind": "postcodes", "dir": "c706/maps", "name": "gb.c7p", "version": "2026-10-19",
         "size": 10652982, "sha256": "1" * 64, "url": "gb-2026-10-19.c7p"}
    d.update(kw)
    return d


def test_the_catalogue_takes_the_postcode_file():
    doc = entry([pc(attribution=PH.OS_LINES, licence="OGL-UK-3.0", licence_url=OGL)])
    cat = catalog.parse(json.dumps(doc), BASE, secure=True)
    f = cat.get("gb").files[0]
    assert (f.kind, f.dir, f.name, f.version, f.size) == (
        "postcodes", "c706/maps", "gb.c7p", "2026-10-19", 10652982)
    assert f.url == "https://maps.example/gb-2026-10-19.c7p"
    e = install.entries(cat)[0]
    assert [(x.kind, x.rel) for x in e.files] == [("map", "c706/maps/gb.c7m"),
                                                  ("postcodes", "c706/maps/gb.c7p")]
    assert e.size == 10 + 10652982
    # the name comes from the address when the entry gives none
    cat = catalog.parse(json.dumps(entry([pc(name=None)])), BASE)
    assert cat.get("gb").files[0].name == "gb.c7p"


@pytest.mark.parametrize("name", ["postcodes.c7p", "uk.c7p", "gb.c7p.tmp", "gb-2026.c7p",
                                  "installed.c7p", "../gb.c7p"])
def test_in_the_maps_folder_it_is_named_after_its_region(name):
    """Decision 261230-164500-153: an extra file in c706/maps is
    <region id>.<ext>, so a catalogue cannot write another pack's files."""
    cat = catalog.parse(json.dumps(entry([pc(name=name)])), BASE)
    assert cat.get("gb").files == []


# ---- the installer ----------------------------------------------------------------------


def test_installed_with_its_entry_counted_and_used_at_once(env):
    ins, srv, packs, tmp_path = env
    data = with_postcodes(packs, srv, tmp_path)
    assert not P.installed(ins.root)
    asyncio.run(ins.open())
    gb = ins.entry("gb")
    assert gb.size == 300000 + len(data) and gb.need == gb.size and len(gb.todo) == 4
    job = IH.run_job(ins, ["gb"], opened=True)
    assert job.state == "done" and ins.entry("gb").state == "installed"
    assert IH.read(ins.root, "c706/maps/gb.c7p") == data
    assert IH.leftovers(ins.root) == []
    rec = json.load(open(os.path.join(ins.root, install.MANIFEST)))["packs"]["gb"]
    assert [f["kind"] for f in rec["files"]] == ["map", "dem", "routing", "postcodes"]
    assert rec["files"][3] == {"kind": "postcodes", "path": "c706/maps/gb.c7p",
                               "size": len(data), "sha256": IH.sha(data),
                               "version": "2026-01-02"}
    # counted in the pack's size (Installed maps, Storage)
    assert ins.local.size("gb") == 300000 + len(data) == ins.local.total()
    # the lookup opens the file per question: found with no restart, nothing reloaded
    assert P.installed(ins.root)
    r, why = P.lookup(ins.root, "SW1A 1AA")
    assert why is None and (r.lat, r.lon) == (515014000, -1419000)
    # deleted with its pack, and gone for the lookup at once
    assert ins.remove("gb") == 300000 + len(data)
    assert not [k for k in IH.tree(ins.root) if "/gb." in k]
    assert not P.installed(ins.root) and P.lookup(ins.root, "SW1A 1AA")[1] == "nodata"


def test_an_installed_entry_fetches_only_the_new_file(env):
    """What a unit with the United Kingdom installed sees when the catalogue
    gains the postcode file: "Update", the size of that file, one request."""
    ins, srv, packs, tmp_path = env
    job = IH.run_job(ins, ["gb"])
    assert job.state == "done" and ins.entry("gb").state == "installed"
    before = dict((k, IH.read(ins.root, k)) for k in
                  ("c706/maps/gb.c7m", "c706/maps/gb.c7d", "c706/maps/gb.c7n"))
    ins.close()
    data = with_postcodes(packs, srv, tmp_path)
    asyncio.run(ins.open())
    gb = ins.entry("gb")
    assert gb.state == "update" and [f.kind for f in gb.todo] == ["postcodes"]
    assert gb.need == len(data) and gb.replaces == 0 and gb.have == 0
    # the other entries are as they were
    assert ins.entry("fr").state == "none" and ins.entry("za").state == "none"
    ins.toggle("gb")
    plan = ins.plan()
    assert plan.download == len(data) and plan.replaces == 0
    n = len(srv.log)
    job = IH.run_job(ins, ["gb"], opened=True)
    assert job.state == "done" and job.total == len(data)
    assert [p for p, _r in srv.log[n:]] == ["/gb-2026-01-02.c7p"]
    assert ins.entry("gb").state == "installed"
    for k in before:
        assert IH.read(ins.root, k) == before[k]
    assert P.lookup(ins.root, "M1 1AE")[0].name == "M1 1AE"


def test_the_list_row_of_an_installed_entry(env):
    """The pack list's second line for it: what there is to download."""
    from c706.maps.install import human
    ins, srv, packs, tmp_path = env
    IH.run_job(ins, ["gb"])
    ins.close()
    data = with_postcodes(packs, srv, tmp_path)
    asyncio.run(ins.open())
    gb = ins.entry("gb")
    assert gb.state == "update" and human(gb.need) == human(len(data))
    assert gb.need < 2000 and gb.size > 300000


def test_new_postcode_data_replaces_the_file(env):
    ins, srv, packs, tmp_path = env
    with_postcodes(packs, srv, tmp_path)
    IH.run_job(ins, ["gb"])
    ins.close()
    old = os.path.getsize(os.path.join(ins.root, "c706/maps/gb.c7p"))
    rows = PH.ROWS + [("YO1 7HH", 53.9623, -1.0819, False)]
    path = os.path.join(str(tmp_path), "build", "gb.c7p")
    data = PH.write(path, rows, {"version": "2026-04-20"})
    e = [x for x in packs.entries if x["id"] == "gb"][0]
    x = mkcatalog.extra_entry("gb", e["version"], path, ".c7p", "postcodes", "c706/maps")
    assert x["url"] == "gb-2026-04-20.c7p"                 # its own version in the name
    e["files"] = [f for f in e["files"] if f["name"] != "gb.c7p"] + [x]
    srv.files["/" + x["url"]] = data
    packs.publish(srv)
    asyncio.run(ins.open())
    gb = ins.entry("gb")
    assert gb.state == "update" and [f.kind for f in gb.todo] == ["postcodes"]
    assert gb.need == len(data) and gb.replaces == old
    IH.run_job(ins, ["gb"], opened=True)
    assert P.lookup(ins.root, "YO1 7HH")[0].lat == 539623000
    assert P.read_meta(os.path.join(ins.root, "c706/maps/gb.c7p"))[1]["version"] == "2026-04-20"


def test_a_postcode_file_copied_over_usb_belongs_to_its_pack(env):
    ins, srv, packs, tmp_path = env
    data = with_postcodes(packs, srv, tmp_path)
    d = os.path.join(ins.root, "c706/maps")
    os.makedirs(d)
    shutil.copy(os.path.join(str(tmp_path), "build", "gb.c7p"), os.path.join(d, "gb.c7p"))
    asyncio.run(ins.open())
    p = ins.local.packs["gb"]
    assert [(f["kind"], f["version"], f["sha256"]) for f in p["files"]] == [
        ("postcodes", "2026-01-02", None)]
    assert ins.local.size("gb") == len(data)
    # the same size and version as the catalogue's: not fetched again
    gb = ins.entry("gb")
    assert [f.kind for f in gb.todo] == ["map", "dem", "routing"] and gb.need == 300000
    job = IH.run_job(ins, ["gb"], opened=True)
    assert job.state == "done" and "/gb-2026-01-02.c7p" not in [p for p, _r in srv.log]
    assert ins.entry("gb").state == "installed"
    assert ins.remove("gb") == 300000 + len(data)
    assert not os.path.exists(os.path.join(d, "gb.c7p"))


def test_a_cancelled_download_removes_its_part(env):
    ins, srv, packs, tmp_path = env
    IH.run_job(ins, ["gb"])
    ins.close()
    with_postcodes(packs, srv, tmp_path)
    with open(os.path.join(ins.root, "c706/maps/gb.c7p.part"), "wb") as f:
        f.write(b"x" * 100)
    asyncio.run(ins.open())                 # no state beside it: cannot be resumed, swept
    assert "c706/maps/gb.c7p.part" not in IH.tree(ins.root)
    assert ins.entry("gb").state == "update"


# ---- mkcatalog --------------------------------------------------------------------------


def make_packs(tmp_path):
    d = os.path.join(str(tmp_path), "packs")
    os.makedirs(d)
    shutil.copy(os.path.join(IH.ROOT, "tests/data/maps/oakham.c7m"),
                os.path.join(d, "test-oakham.c7m"))
    PH.write(os.path.join(d, "test-oakham.c7p"),
             meta={"id": "test-oakham", "attribution": PH.OS_LINES})
    return d


def test_mkcatalog_scan_with_a_postcode_file(tmp_path):
    d = make_packs(tmp_path)
    up = os.path.join(str(tmp_path), "upload")
    assert mkcatalog.main(["scan", d, "--out", up, "--extra", EXTRA,
                           "--generated", "2027-01-01T03:00:00Z"]) == 0
    doc = json.load(open(os.path.join(up, "catalog.json")))
    oak = doc["regions"][0]
    src = os.path.join(d, "test-oakham.c7p")
    # its own version (not the map's 2026-12-27), and the file's notices
    assert oak["files"] == [{
        "kind": "postcodes", "dir": "c706/maps", "name": "test-oakham.c7p",
        "version": "2026-01-02", "size": os.path.getsize(src),
        "sha256": mkcatalog.sha256_file(src), "url": "test-oakham-2026-01-02.c7p",
        "attribution": PH.OS_LINES, "licence": "OGL-UK-3.0",
        "licence_url": OGL}]
    assert sorted(os.listdir(up)) == ["catalog.json", "test-oakham-2026-01-02.c7p",
                                      "test-oakham-2026-12-27.c7m"]
    cat = catalog.parse(open(os.path.join(up, "catalog.json")).read(), BASE)
    assert [f.name for f in cat.get("test-oakham").files] == ["test-oakham.c7p"]


def test_mkcatalog_refuses_a_postcode_file_of_another_region(tmp_path, capsys):
    d = make_packs(tmp_path)
    PH.write(os.path.join(d, "test-oakham.c7p"))            # its metadata says "gb"
    with pytest.raises(SystemExit):
        mkcatalog.main(["scan", d, "--out", os.path.join(str(tmp_path), "up"), "--extra", EXTRA])
    assert "holds the postcodes of 'gb'" in capsys.readouterr().err
    with open(os.path.join(d, "test-oakham.c7p"), "ab") as f:
        f.write(b"x")
    with pytest.raises(SystemExit):
        mkcatalog.main(["scan", d, "--out", os.path.join(str(tmp_path), "up"), "--extra", EXTRA])


def test_mkcatalog_add_changes_nothing_else(tmp_path, capsys):
    """One file added to the catalogue as it is on the host: every other
    entry, name and hash stays, so no installed pack is fetched again."""
    packs = IH.Packs()
    old = packs.catalog()
    cur = os.path.join(str(tmp_path), "live.json")
    mkcatalog.write(old, cur)
    f = os.path.join(str(tmp_path), "out", "gb.c7p")
    data = PH.write(f, meta={"attribution": PH.OS_LINES})
    up = os.path.join(str(tmp_path), "upload")
    assert mkcatalog.main(["add", cur, f, "--extra", EXTRA, "--out", up,
                           "--generated", "2027-02-01T00:00:00Z"]) == 0
    assert "gb-2026-01-02.c7p added to gb" in capsys.readouterr().out
    new = json.load(open(os.path.join(up, "catalog.json")))
    assert sorted(os.listdir(up)) == ["catalog.json", "gb-2026-01-02.c7p"]
    assert open(os.path.join(up, "gb-2026-01-02.c7p"), "rb").read() == data
    assert new["generated"] == "2027-02-01T00:00:00Z"
    gb_old = [e for e in old["regions"] if e["id"] == "gb"][0]
    gb_new = [e for e in new["regions"] if e["id"] == "gb"][0]
    added = gb_new["files"][-1]
    assert added["name"] == "gb.c7p" and added["sha256"] == IH.sha(data)
    assert added["attribution"] == PH.OS_LINES and added["version"] == "2026-01-02"
    # without that file and the timestamp it is the catalogue it was
    gb_new["files"] = gb_new["files"][:-1]
    new["generated"] = old["generated"]
    assert new == old and gb_new == gb_old
    # adding it again (a new release of the data) replaces the one entry
    data2 = PH.write(f, PH.ROWS[:5], {"version": "2026-04-20"})
    assert mkcatalog.main(["add", os.path.join(up, "catalog.json"), f, "--extra", EXTRA,
                           "--out", up]) == 0
    again = json.load(open(os.path.join(up, "catalog.json")))
    files = [e for e in again["regions"] if e["id"] == "gb"][0]["files"]
    assert [x["url"] for x in files] == ["gb-2027-01-01.c7n", "gb-2026-04-20.c7p"]
    assert files[1]["size"] == len(data2)
    # an entry the catalogue does not have, and a file that is not a postcode file
    g = os.path.join(str(tmp_path), "out", "xx.c7p")
    PH.write(g, meta={"id": "xx"})
    with pytest.raises(SystemExit):
        mkcatalog.main(["add", cur, g, "--extra", EXTRA, "--out", up])
    assert "no entry 'xx'" in capsys.readouterr().err
    with open(f, "wb") as fh:
        fh.write(b"not a postcode file")
    with pytest.raises(SystemExit):
        mkcatalog.main(["add", cur, f, "--extra", EXTRA, "--out", up])
