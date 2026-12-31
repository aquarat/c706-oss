# SPDX-License-Identifier: GPL-3.0-or-later
"""Changing the type of a finished ride (c706.record.retype, decision
261230-182200-162): the rewritten file, the journaled swap under a power cut
at every step, the history and the link's index, what a phone is told, and
the type of a merged ride."""

import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pytest  # noqa: E402

fitdecode = pytest.importorskip("fitdecode")

import test_ride_merge as M  # noqa: E402  (sets the paths; synthetic rides and the cut helpers)
from test_ride_merge import Cut, T0, _cut_after, _start, names, path, whole  # noqa: E402
from test_record_fit import decode  # noqa: E402

from c706 import compat  # noqa: E402
from c706.link import cbor  # noqa: E402
from c706.link import frames as F  # noqa: E402
from c706.link import store as link_store  # noqa: E402
from c706.record import fit, history, merge, recorder, retype  # noqa: E402

N = 300                     # seconds (records) of the test ride


def ride(tmp_path, seconds=N, lap_at=100):
    root = str(tmp_path)
    rid = whole(root, T0, seconds, lap_at=lap_at)
    return root, rid


def types_in(p):
    m = decode(p)
    return ([x["sub_sport"] for x in m["sport"]], [x["sub_sport"] for x in m["lap"]],
            [x["sub_sport"] for x in m["session"]])


def assert_type(root, rid, sub, records=N):
    """The ride is one whole file of that type and nothing else is left."""
    assert [n for n in names(root) if ".fit" in n] == [rid + ".fit"]
    assert retype.JOURNAL not in names(root) and retype.JOURNAL + ".tmp" not in names(root)
    assert fit.check(path(root, rid)) == (records, 1)
    s, laps, sess = types_in(path(root, rid))
    assert s == [sub] and set(laps) == {sub} and sess == [sub]


# ---- the rewritten file ---------------------------------------------------------------------

def test_the_copy_differs_only_in_the_type_and_the_crc(tmp_path):
    root, rid = ride(tmp_path)
    before = open(path(root, rid), "rb").read()
    m0 = decode(path(root, rid))
    assert types_in(path(root, rid)) == (["road"], ["road", "road"], ["road"])
    job = retype.Job(root, rid, "emtb")
    steps = 0
    while job.step():
        steps += 1
        assert 0.0 <= job.progress() <= 1.0
    assert job.state == retype.DONE and job.error is None and steps >= 4
    assert job.records == N and job.changed == 4             # sport, two laps, session
    after = open(path(root, rid), "rb").read()
    assert len(after) == len(before)
    diff = [i for i in range(len(before)) if before[i] != after[i]]
    # 1 sub_sport byte in each of four messages, the sport message's name, the CRC
    assert 4 <= len(diff) <= 4 + 16 + 2
    assert_type(root, rid, "e_bike_mountain")
    m1 = decode(path(root, rid))                              # fitdecode checks the CRC
    assert m1["sport"][0]["name"] == "E-mountain bike" and m1["sport"][0]["sport"] == "cycling"
    assert m1["record"] == m0["record"] and m1["event"] == m0["event"]
    for k in ("total_distance", "total_timer_time", "start_time", "avg_power", "num_laps"):
        assert m1["session"][0][k] == m0["session"][0][k], k
    assert m1["activity"] == m0["activity"] and m1["file_id"] == m0["file_id"]


@pytest.mark.parametrize("key,sub", [("road", "road"), ("gravel", "gravel_cycling"),
                                     ("mtb", "mountain"), ("ebike", "e_bike_fitness"),
                                     ("indoor", "indoor_cycling")])
def test_every_type_and_back(tmp_path, key, sub):
    root, rid = ride(tmp_path)
    if key != "road":
        assert retype.Job(root, rid, key).run()
        assert_type(root, rid, sub)
    assert retype.Job(root, rid, "emtb").run()
    assert retype.Job(root, rid, "road").run()
    assert_type(root, rid, "road")


def test_a_file_from_before_ride_types_gets_one(tmp_path):
    root = str(tmp_path)
    d = M.rides_dir(root)
    os.makedirs(d)
    p = os.path.join(d, "20261230-100000.fit")
    w = fit.Writer(p)
    recorder.write_header_messages(w, T0, None)               # cycling / generic, "Ride"
    a = M.ride.Acc()
    a.reset(T0)
    for i in range(50):
        w.write(recorder.L_RECORD, recorder.RECORD, (fit.ts(T0 + i),) + (None,) * 11)
    a.trigger = "session_end"
    w.write(recorder.L_LAP, recorder.LAP, recorder.lap_values(a, T0 + 50))
    recorder.write_end_messages(w, a, T0 + 50, 1, None)
    w.close()
    assert retype.file_key(p) is None
    assert retype.Job(root, "20261230-100000", "gravel").run()
    assert_type(root, "20261230-100000", "gravel_cycling", 50)
    assert retype.file_key(p) == "gravel"


def test_refused_before_anything_is_written(tmp_path, monkeypatch):
    root, rid = ride(tmp_path)

    def refused(*a):
        with pytest.raises(retype.RetypeError) as e:
            retype.Job(*a)
        assert [n for n in names(root) if n.endswith(".new")] == []
        return e.value.args[0]

    assert refused(None, rid, "emtb") == "No storage"
    assert refused(root, rid, "unicycle") == "Not a ride type"
    assert refused(root, "../x", "emtb") == "Not a ride type"
    assert refused(root, "20200101-000000", "emtb") == "The ride file is not there"
    open(path(root, rid) + ".part", "wb").close()
    assert refused(root, rid, "emtb") == "The ride is still being written"
    os.remove(path(root, rid) + ".part")
    compat.atomic_write(os.path.join(M.rides_dir(root), merge.JOURNAL), "{}")
    assert refused(root, rid, "emtb") == "Another ride change is not finished"
    os.remove(os.path.join(M.rides_dir(root), merge.JOURNAL))
    monkeypatch.setattr(merge, "free_bytes", lambda r: 1000)
    assert refused(root, rid, "emtb") == "Not enough free storage"


def test_a_damaged_file_is_not_given_a_valid_crc(tmp_path):
    root, rid = ride(tmp_path)
    p = path(root, rid)
    b = bytearray(open(p, "rb").read())
    b[len(b) // 2] ^= 0x10                                    # one bit inside a record
    open(p, "wb").write(b)
    job = retype.Job(root, rid, "emtb")
    assert not job.run()
    assert job.error.startswith("The ride file is damaged")
    assert open(p, "rb").read() == bytes(b)                   # as it was
    assert [n for n in names(root) if ".fit" in n] == [rid + ".fit"]


def test_cancel_before_the_swap_leaves_the_ride(tmp_path):
    root, rid = ride(tmp_path)
    before = open(path(root, rid), "rb").read()
    job = retype.Job(root, rid, "emtb")
    for _ in range(3):
        job.step()
    assert rid + ".fit.new" in names(root)
    job.cancel()
    assert job.error == "Cancelled" and not job.step()
    assert open(path(root, rid), "rb").read() == before
    assert_type(root, rid, "road")


def test_a_merged_file_with_other_layouts_is_walked(tmp_path):
    """A merged ride redefines local numbers; every lap and the one session
    get the type."""
    root = str(tmp_path)
    a = whole(root, T0, 200, lap_at=50)
    b = whole(root, T0 + 300, 200, lap_at=120, power=False)
    m = merge.Merge(root, [a, b])
    while m.step():
        pass
    assert m.state == "done"
    rid = m.id
    assert retype.Job(root, rid, "gravel").run()
    s, laps, sess = types_in(path(root, rid))
    assert s == ["gravel_cycling"] and set(laps) == {"gravel_cycling"} and len(laps) >= 4
    assert sess == ["gravel_cycling"] and fit.check(path(root, rid)) == (400, 1)


# ---- power cuts -----------------------------------------------------------------------------

def _state(root, rid):
    """The ride after the next start: its type. Whatever happened, it is one
    whole file and nothing is left beside it."""
    _start(root)
    assert [n for n in names(root) if ".fit" in n] == [rid + ".fit"], names(root)
    assert retype.JOURNAL not in names(root) and retype.JOURNAL + ".tmp" not in names(root)
    assert fit.check(path(root, rid)) == (N, 1)
    s, laps, sess = types_in(path(root, rid))
    assert len(set(s + laps + sess)) == 1                     # never a file of two types
    return sess[0]


def test_power_cut_at_every_step_of_the_copy_and_the_read_back(tmp_path):
    root, rid = ride(tmp_path)
    k = 0
    while True:
        job = retype.Job(root, rid, "emtb")
        n = 0
        while n < k and job.state < retype.SWAP and job.step():
            n += 1
        if job.state >= retype.SWAP:
            break
        if job._job is not None:
            job._job.close()                                  # the handles die with the supply
        assert _state(root, rid) == "road"
        k += 1
    assert k >= 5                                             # plan, copy pieces, read-back pieces
    job.cancel()


def _to_swap(root, rid, key="emtb"):
    job = retype.Job(root, rid, key)
    while job.state < retype.SWAP:
        assert job.step()
    return job


def test_power_cut_before_the_journal_is_in_place(tmp_path, monkeypatch):
    root, rid = ride(tmp_path)
    job = _to_swap(root, rid)
    real = _cut_after(monkeypatch, "rename", 1)               # the journal's own rename
    with pytest.raises(Cut):
        job.step()
    monkeypatch.setattr(compat, "rename", real)
    assert retype.JOURNAL + ".tmp" in names(root) and rid + ".fit.new" in names(root)
    assert _state(root, rid) == "road"


def test_power_cut_after_the_journal_before_the_swap(tmp_path, monkeypatch):
    """Both files are there, the same size: the start-up's unshare takes the
    copy for a second name of the file and removes it; the journal makes the
    change again from the file."""
    root, rid = ride(tmp_path)
    job = _to_swap(root, rid)
    real = _cut_after(monkeypatch, "rename", 2)               # the copy's rename
    with pytest.raises(Cut):
        job.step()
    monkeypatch.setattr(compat, "rename", real)
    assert {rid + ".fit", rid + ".fit.new", retype.JOURNAL} <= set(names(root))
    assert retype.file_key(path(root, rid)) == "road"
    assert _state(root, rid) == "e_bike_mountain"
    h = history.History(root)
    h.hold()
    h.catch_up(5000)
    assert h.find(rid)["type"] == "emtb"
    h.unhold()


def test_power_cut_between_the_removal_and_the_rename(tmp_path, monkeypatch):
    """The device's file system replaces in two steps (unlink, then rename):
    only the copy is on storage, under its temporary name."""
    root, rid = ride(tmp_path)
    job = _to_swap(root, rid)
    real_rename = os.rename
    real_remove = os.remove

    def fat_rename(src, dst):
        if os.path.exists(dst):
            raise OSError(17, "exists")                       # FatFs does not replace
        real_rename(src, dst)

    def remove_then_cut(p):
        real_remove(p)
        if p.endswith(rid + ".fit"):
            raise Cut()

    monkeypatch.setattr(os, "rename", fat_rename)
    monkeypatch.setattr(os, "remove", remove_then_cut)
    with pytest.raises(Cut):
        job.step()
    monkeypatch.setattr(os, "rename", real_rename)
    monkeypatch.setattr(os, "remove", real_remove)
    assert rid + ".fit" not in names(root) and rid + ".fit.new" in names(root)
    assert retype.JOURNAL in names(root)
    assert _state(root, rid) == "e_bike_mountain"


def test_power_cut_inside_the_rename_leaves_two_names_of_one_file(tmp_path, monkeypatch):
    """FAT writes the new name, then removes the old one: a cut between the
    two leaves both names on the copy's clusters. Here: two files with the
    new content, as the start-up sees them."""
    root, rid = ride(tmp_path)
    job = _to_swap(root, rid)
    real = _cut_after(monkeypatch, "rename", 2)
    with pytest.raises(Cut):
        job.step()
    monkeypatch.setattr(compat, "rename", real)
    new = open(path(root, rid) + ".new", "rb").read()
    open(path(root, rid), "wb").write(new)                    # both names: the new content
    assert _state(root, rid) == "e_bike_mountain"


def test_power_cut_at_every_write_after_the_swap(tmp_path, monkeypatch):
    """The copy has its name; the bookkeeping (history, index) and the
    journal's removal are cut one after the other."""
    for name, n in (("rename", 3), ("rename", 4), ("remove", 1), ("remove", 2), ("remove", 3)):
        root = str(tmp_path / ("%s%d" % (name, n)))
        os.makedirs(root)
        rid = whole(root, T0, N, lap_at=100)
        h = history.History(root)
        h.hold()
        h.catch_up(5000)
        h.unhold()
        st = link_store.RideStore(root)
        asyncio.run(st.ack(rid))
        job = retype.Job(root, rid, "emtb", None, st)
        while job.state < retype.SWAP:
            job.step()
        real = _cut_after(monkeypatch, name, n)
        try:
            job.step()
        except Cut:
            pass
        monkeypatch.setattr(compat, name, real)
        assert _state(root, rid) == "e_bike_mountain", (name, n)
        # the caches say it after the next start, or work it out from the file
        h = history.History(root)
        h.hold()
        h.catch_up(5000)
        assert h.find(rid)["type"] == "emtb", (name, n)
        h.unhold()
        rows = link_store.RideStore(root).rows()[0]
        assert rows[0]["type"] == "emtb" and rows[0]["synced"], (name, n)


def test_recovery_of_a_copy_that_no_longer_reads_back(tmp_path):
    """Storage damage on top of the power cut: the only file is the copy and
    it is not whole. It is handed to the ride repair, never dropped."""
    root, rid = ride(tmp_path)
    job = _to_swap(root, rid)
    job._job = None
    p = path(root, rid)
    compat.atomic_write(os.path.join(M.rides_dir(root), retype.JOURNAL),
                        '{"v": 1, "id": "%s", "type": "emtb", "size": %d, "records": %d}'
                        % (rid, os.path.getsize(p), N))
    os.remove(p)
    b = bytearray(open(p + ".new", "rb").read())
    b[-1] ^= 0xFF                                             # the CRC no longer fits
    open(p + ".new", "wb").write(b)
    assert retype.recover(root) is None
    assert rid + ".fit.part" in names(root) and retype.JOURNAL not in names(root)
    out = recorder.recover(root)                              # the ride repair keeps the ride
    assert out == [p] and fit.check(p) == (N, 1)


def test_recovery_drops_a_journal_that_names_nothing(tmp_path):
    root, rid = ride(tmp_path)
    jp = os.path.join(M.rides_dir(root), retype.JOURNAL)
    for text in ("not json", '{"id": "20200101-000000", "type": "emtb"}',
                 '{"id": "%s", "type": "unicycle"}' % rid, '{"id": "../x", "type": "road"}'):
        compat.atomic_write(jp, text)
        assert retype.recover(root) is None
        assert not os.path.exists(jp)
    assert_type(root, rid, "road")


def test_recovery_runs_at_start_before_the_sweep(tmp_path, monkeypatch):
    """main.sweep_rides: the copy a journal names must not be swept away."""
    root, rid = ride(tmp_path)
    job = _to_swap(root, rid)
    job._job = None
    p = path(root, rid)
    compat.atomic_write(os.path.join(M.rides_dir(root), retype.JOURNAL),
                        '{"v": 1, "id": "%s", "type": "gravel", "size": %d, "records": %d}'
                        % (rid, os.path.getsize(p), N))
    os.remove(p)
    # the copy says emtb, the journal gravel: not the journal's file
    assert retype.recover(root) is None and rid + ".fit.part" in names(root)
    # and with the right journal
    root2 = str(tmp_path / "b")
    os.makedirs(root2)
    rid2 = whole(root2, T0, N, lap_at=100)
    job = _to_swap(root2, rid2)
    job._job = None
    p2 = path(root2, rid2)
    compat.atomic_write(os.path.join(M.rides_dir(root2), retype.JOURNAL),
                        '{"v": 1, "id": "%s", "type": "emtb", "size": %d, "records": %d}'
                        % (rid2, os.path.getsize(p2), N))
    os.remove(p2)
    assert _state(root2, rid2) == "e_bike_mountain"


# ---- the history and the link ---------------------------------------------------------------------

def test_history_record_follows_loaded_or_not(tmp_path):
    root, rid = ride(tmp_path)
    h = history.get(root)
    h.hold()
    h.catch_up(5000)
    assert h.find(rid)["type"] == "road"
    v = h.version
    assert retype.Job(root, rid, "emtb", h).run()
    assert h.find(rid)["type"] == "emtb" and h.version > v
    h.unhold()
    assert retype.Job(root, rid, "indoor", h).run()           # not loaded: the file is changed
    h2 = history.History(root)
    h2.hold()
    assert h2.pending() == 0 and h2.find(rid)["type"] == "indoor"
    s = h2.find(rid)
    assert s["timer"] == N and s["dist"] > 0 and not s["partial"] and not s["gaps"]
    h2.unhold()
    # a record packed before ride types (no bits set) reads as no type
    s["type"] = None
    assert history.unpack(history.pack(s))["type"] is None
    for k in ("road", "gravel", "mtb", "ebike", "emtb", "indoor"):
        s["type"] = k
        s["partial"] = s["gaps"] = True
        u = history.unpack(history.pack(s))
        assert u["type"] == k and u["partial"] and u["gaps"] and u["ext"]


class Dev:
    """The engine's device, as tests/fixtures/link/make_vectors.py's."""

    def __init__(self, root):
        self.root = root

    def __getattr__(self, name):
        raise AttributeError(name)


def test_link_rows_type_changed_and_acknowledge(tmp_path):
    root, rid = ride(tmp_path)
    st = link_store.RideStore(root)
    row = st.rows()[0][0]
    assert row["type"] == "road" and "changed" not in row and not row["synced"]
    # not acknowledged yet: a change needs no flag, the phone has no copy
    assert retype.Job(root, rid, "gravel", None, st).run()
    row = st.rows()[0][0]
    assert row["type"] == "gravel" and "changed" not in row

    async def body():
        crc1 = await st.crc(rid)
        await st.ack(rid, crc1)
        assert st.rows()[0][0]["synced"]
        assert retype.Job(root, rid, "emtb", None, st).run()
        row = st.rows()[0][0]
        assert row == {"id": rid, "start": row["start"], "dur": row["dur"], "dist": row["dist"],
                       "size": row["size"], "synced": True, "type": "emtb", "changed": True}
        # a client that knows nothing of `changed` sees nothing new to fetch
        assert st.rows(0, True)[0] == [] and st.counts() == (1, 0)
        # the CRC is the new file's, not the cached one
        crc2 = await st.crc(rid)
        assert crc2 != crc1 and crc2 == link_store.crc32(open(path(root, rid), "rb").read())
        # an acknowledgement with the old file's CRC is refused and clears nothing
        with pytest.raises(link_store.LinkError):
            await st.ack(rid, crc1)
        assert st.rows()[0][0].get("changed")
        await st.ack(rid)                                    # without a CRC: proves nothing
        assert st.rows()[0][0].get("changed")
        await st.ack(rid, crc2)
        assert "changed" not in st.rows()[0][0]
        # the index keeps it over a reload
        assert retype.Job(root, rid, "road", None, st).run()
        st2 = link_store.RideStore(root)
        assert st2.rows()[0][0]["changed"] and st2.rows()[0][0]["type"] == "road"
    asyncio.run(body())


def test_rebuilt_index_reads_the_type_from_the_file(tmp_path):
    root, rid = ride(tmp_path)
    assert retype.Job(root, rid, "mtb").run()
    os.remove(os.path.join(M.rides_dir(root), "index.json"))
    row = link_store.RideStore(root).rows()[0][0]
    assert row["type"] == "mtb" and "changed" not in row


def test_ride_changed_event_and_running_transfer(tmp_path):
    import test_link_engine as LE
    root, rid = ride(tmp_path)

    async def body():
        r = LE.Rig(root)
        await r.login()
        rows = (await r.req(id=3, op="ride.list"))["rides"]
        assert rows[0]["type"] == "road"
        crc = (await r.fetch(id=4, op="ride.get", ride=rid))[0]["crc32"]
        assert (await r.req(id=5, op="ride.ack", ride=rid, crc32=crc))["ok"]
        assert retype.Job(root, rid, "emtb", None, r.eng.store()).run()
        r.eng.ride_changed(rid)
        await asyncio.sleep(0)
        out = [cbor.decode(d) for c, d in r.t.take() if c != F.CH_BULK]
        evt = [x for x in out if x.get("evt") == "ride_changed"]
        assert evt == [{"evt": "ride_changed", "ride": rid, "size": os.path.getsize(path(root, rid)),
                        "type": "emtb"}]
        rows = (await r.req(id=6, op="ride.list"))["rides"]
        assert rows[0]["type"] == "emtb" and rows[0]["changed"] is True and rows[0]["synced"]
        assert (await r.req(id=7, op="ride.list", unsynced=True))["rides"] == []
        resp, data, _ = await r.fetch(id=8, op="ride.get", ride=rid)
        assert resp["crc32"] != crc and link_store.crc32(data) == resp["crc32"]
        assert (await r.req(id=9, op="ride.ack", ride=rid, crc32=resp["crc32"]))["ok"]
        assert "changed" not in (await r.req(id=10, op="ride.list"))["rides"][0]
    asyncio.run(body())


def test_rows_of_rides_written_before_ride_types_are_unchanged(tmp_path):
    """The published link vectors' rides are cycling / generic, as files
    were before ride types: their rows carry no `type`, so the vectors (and
    the iOS build tested against them) are byte for byte what they were
    (tests/test_link_vectors.py regenerates and compares them)."""
    import test_link_engine as LE
    LE.add_ride(tmp_path)
    row = link_store.RideStore(str(tmp_path)).rows()[0][0]
    assert sorted(row) == ["dist", "dur", "id", "size", "start", "synced"]


# ---- merged rides -----------------------------------------------------------------------------------

def _typed(root, utc, seconds, key, lap_at=None):
    rid = whole(root, utc, seconds, lap_at=lap_at)
    if key != "road":
        assert retype.Job(root, rid, key).run()
    return rid


def test_a_merged_ride_takes_the_first_parts_type(tmp_path):
    root = str(tmp_path)
    a = _typed(root, T0, 200, "gravel", lap_at=80)
    b = _typed(root, T0 + 300, 200, "road")
    assert merge.part_info(root, a)["type"] == "gravel"
    m = merge.Merge(root, [a, b])
    while m.step():
        pass
    assert m.state == "done" and m.rtype == "gravel"
    s, laps, sess = types_in(path(root, m.id))
    assert s == ["gravel_cycling"] and set(laps) == {"gravel_cycling"} and sess == ["gravel_cycling"]
    assert decode(path(root, m.id))["sport"][0]["name"] == "Gravel"
    assert fit.check(path(root, m.id)) == (400, 1)


def test_a_merged_ride_is_an_e_bike_ride_when_a_part_is(tmp_path):
    """The first part was cut off before the sensor had set the type."""
    root = str(tmp_path)
    a = _typed(root, T0, 200, "road", lap_at=80)
    b = _typed(root, T0 + 300, 200, "emtb", lap_at=50)
    m = merge.Merge(root, [a, b])
    while m.step():
        pass
    assert m.state == "done" and m.rtype == "emtb"
    s, laps, sess = types_in(path(root, m.id))
    assert s == ["e_bike_mountain"] and set(laps) == {"e_bike_mountain"} and len(laps) >= 3
    assert sess == ["e_bike_mountain"]
    h = history.History(root)
    h.hold()
    h.catch_up(5000)
    assert h.find(m.id)["type"] == "emtb"
    h.unhold()
    assert link_store.RideStore(root).rows()[0][0]["type"] == "emtb"
