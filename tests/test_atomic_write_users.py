# SPDX-License-Identifier: GPL-3.0-or-later
"""compat.atomic_write on the device's FAT is not one step (fable review
261230 ride-1): MicroPython's FAT VFS replaces a file by unlink, then
rename. The ride index got a fallback in the review; these tests cut every
user of atomic_write at every step of a write and start again: the user
reads the state before the write or the state after it, never its defaults.

The file system here is CPython's with FAT's behaviour laid over it: a
rename onto a name is two steps, and data that was not synced is not there
after a cut. tests/test_fat_rename.py runs the same on the firmware's FatFs
at the block level."""

import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import sim  # noqa: E402

sim.setup_paths()

from c706 import compat, config  # noqa: E402


class PowerCut(BaseException):
    """The supply went: nothing after this runs."""


class Fat:
    """FAT's steps under compat's file calls; a PowerCut at step `cut`."""

    def __init__(self, monkeypatch, cut=None):
        self.n = 0
        self.cut = cut
        self.unsynced = {}            # path -> file size at its last sync
        self._rename = os.rename
        self._remove = os.remove
        monkeypatch.setattr(os, "rename", self.rename)
        monkeypatch.setattr(os, "remove", self.remove)
        monkeypatch.setattr(compat, "open", self.open, raising=False)
        monkeypatch.setattr(compat, "fsync", self.fsync)

    def step(self):
        self.n += 1
        if self.cut is not None and self.n >= self.cut:
            # what was written and not synced is not on the medium
            for p, size in self.unsynced.items():
                if os.path.exists(p):
                    with open(p, "r+b") as f:
                        f.truncate(size)
            raise PowerCut()

    def rename(self, src, dst):
        if os.path.exists(dst):
            # extmod/vfs_fat.c fat_vfs_rename: unlink, then rename
            self._remove(dst)
            self.step()
        self._rename(src, dst)
        self.step()

    def remove(self, path):
        self._remove(path)
        self.step()

    def open(self, path, mode="r", *a, **kw):
        f = open(path, mode, *a, **kw)
        if "w" not in mode:
            return f
        outer = self
        outer.unsynced[path] = 0
        outer.step()                  # the empty file is in the directory

        class F:
            def write(self, b):
                r = f.write(b)
                f.flush()
                outer.step()
                return r

            def close(self):
                f.close()

            def __getattr__(self, k):
                return getattr(f, k)

        return F()

    def fsync(self, f):
        f.flush()
        self.unsynced.pop(f.name, None)
        self.step()


# ---- the users: save state k through their own API, read it back after a restart -----------

def _settings_save(root, k):
    s = config.Settings.load(root)
    s.set("theme", ("day", "night", "day")[k])
    s.set("sound_volume", ("quiet", "low", "high")[k])
    s.save()


def _settings_load(root):
    s = config.Settings.load(root)
    return (s.get("theme"), s.get("sound_volume"))


def _settings_want(k):
    return (("day", "night", "day")[k], ("quiet", "low", "high")[k])


def _pages_save(root, k):
    doc = config.load_pages(None)           # the defaults: more than three pages
    assert len(doc["pages"]) >= 3
    doc["pages"] = doc["pages"][:1 + k]
    config.save_pages(root, doc)


def _pages_load(root):
    return len(config.load_pages(root)["pages"])


def _profile_path(root):
    return os.path.join(root, "c706", "config", "profile.json")


def _profile_save(root, k):
    from c706.telemetry.profile import Profile
    p = Profile.load(_profile_path(root))
    p.ftp = 210 + 10 * k
    p.save(_profile_path(root))


def _profile_load(root):
    from c706.telemetry.profile import Profile
    return Profile.load(_profile_path(root)).ftp


def _sensors_save(root, k):
    from c706.sensors import store
    assert store.save(root, True, [{"type": 11, "num": 1000 + j, "trans": 5}
                                   for j in range(k + 1)])


def _sensors_load(root):
    from c706.sensors import store
    return len(store.load(root)[1])


def _keys_save(root, k):
    from c706.link.auth import KeyStore
    ks = KeyStore(root)
    while len(ks._load()) < k + 1:
        ks.mint("phone %d" % len(ks._load()), 1)


def _keys_load(root):
    from c706.link.auth import KeyStore
    return len(KeyStore(root)._load())


def _bonds_save(root, k):
    from c706.ble.bonds import FileKV
    FileKV(os.path.join(root, "flash", "bonds.json")).write(json.dumps({"state": k}))


def _bonds_load(root):
    from c706.ble.bonds import FileKV
    t = FileKV(os.path.join(root, "flash", "bonds.json")).read()
    return json.loads(t)["state"] if t else None


def _routes_save(root, k):
    from c706.route import store
    idx = store.load_index(root)
    idx["routes"] = [{"id": "route-%d" % j, "file": "r%d.c7r" % j} for j in range(3)]
    idx["active"] = "route-%d" % k
    store.save_index(root, idx)


def _routes_load(root):
    from c706.route import store
    return store.load_index(root).get("active")


def _pois_save(root, k):
    from c706.maps import userpois
    userpois.save(root, [{"lat": 520000000 + j, "lon": -10000000, "name": "p%d" % j, "kind": 1}
                         for j in range(k + 1)])


def _pois_load(root):
    from c706.maps import userpois
    return len(userpois.load(root))


def _installed_save(root, k):
    # the map installer's record of what it installed
    from c706.maps import install
    loc = install.Local(root)
    os.makedirs(os.path.join(root, "c706", "maps"), exist_ok=True)
    loc.packs = {}
    for j in range(k + 1):
        name = "c706/maps/r%d.c7m" % j
        with open(os.path.join(root, name), "wb") as f:
            f.write(b"x" * 10)
        loc.packs["r%d" % j] = {"name": "R", "version": "1", "files": [
            {"kind": "map", "path": name, "size": 10, "sha256": "a" * 64, "version": "1"}]}
    loc.save()


def _installed_load(root):
    from c706.maps import install
    return len([p for p in install.Local(root).packs.values() if p["files"][0]["sha256"]])


USERS = {
    "pois.json": (_pois_save, _pois_load, lambda k: k + 1),
    "installed.json": (_installed_save, _installed_load, lambda k: k + 1),
    "settings.json": (_settings_save, _settings_load, _settings_want),
    "pages.json": (_pages_save, _pages_load, lambda k: 1 + k),
    "profile.json": (_profile_save, _profile_load, lambda k: 210 + 10 * k),
    "sensors.json": (_sensors_save, _sensors_load, lambda k: k + 1),
    "link keys": (_keys_save, _keys_load, lambda k: k + 1),
    "BLE bonds": (_bonds_save, _bonds_load, lambda k: k),
    "route index": (_routes_save, _routes_load, lambda k: "route-%d" % k),
}


def _steps(tmp_path, monkeypatch, save):
    """Steps one write of state 1 over state 0 takes."""
    root = str(tmp_path / "count")
    os.makedirs(root)
    save(root, 0)
    with monkeypatch.context() as m:
        fat = Fat(m)
        save(root, 1)
        return fat.n


@pytest.mark.parametrize("user", sorted(USERS))
def test_cut_at_every_step_of_a_write_leaves_the_old_state_or_the_new(tmp_path, monkeypatch,
                                                                    user):
    save, load, want = USERS[user]
    n = _steps(tmp_path, monkeypatch, save)
    assert n >= 5                       # open, write, sync, unlink, rename
    seen = set()
    for cut in range(1, n + 1):
        root = str(tmp_path / ("cut%d" % cut))
        os.makedirs(root)
        save(root, 0)
        assert load(root) == want(0)
        with monkeypatch.context() as m:
            Fat(m, cut)
            with pytest.raises(PowerCut):
                save(root, 1)
        # the next start
        got = load(root)
        assert got in (want(0), want(1)), "cut at step %d of %d: %r" % (cut, n, got)
        seen.add(got)
        # and the write after it goes through, whatever the cut left
        save(root, 2)
        assert load(root) == want(2), "after a cut at step %d" % cut
        d = [x for dp, _, fs in os.walk(root) for x in fs if x.endswith((".tmp", ".cp"))]
        assert d == [], (cut, d)
    assert seen == {want(0), want(1)}


def test_cut_between_unlink_and_rename_reads_the_temp_file(tmp_path, monkeypatch):
    """The step the review found: no file under the name, the new content
    whole as <name>.tmp."""
    root = str(tmp_path)
    _settings_save(root, 0)
    p = config.settings_path(root)
    real = os.rename

    def fat_rename(src, dst):
        if os.path.exists(dst):
            os.remove(dst)
            raise PowerCut()
        return real(src, dst)

    monkeypatch.setattr(os, "rename", fat_rename)
    with pytest.raises(PowerCut):
        _settings_save(root, 1)
    monkeypatch.setattr(os, "rename", real)
    assert not os.path.exists(p) and os.path.exists(p + ".tmp")
    assert _settings_load(root) == _settings_want(1)
    assert compat.read_text(p, False) is None           # the name alone gives nothing
    # the next write gives the temp file its name before it writes a new one
    with monkeypatch.context() as m:
        fat = Fat(m, 1)
        with pytest.raises(PowerCut):
            _settings_save(root, 2)                     # cut at once: only the heal ran
        assert fat.n == 1
    assert os.path.exists(p) and _settings_load(root) == _settings_want(1)


def test_first_write_cut_part_way_reads_as_nothing(tmp_path, monkeypatch):
    """No file yet and a temp file that was never synced: nothing to read,
    and no torn content is taken for the file."""
    root = str(tmp_path)
    n = _steps(tmp_path, monkeypatch, _settings_save)
    for cut in range(1, n):
        r = os.path.join(root, "c%d" % cut)
        os.makedirs(r)
        with monkeypatch.context() as m:
            Fat(m, cut)
            try:
                _settings_save(r, 1)
            except PowerCut:
                pass
        defaults = (config.SETTINGS_DEFAULTS["theme"], config.SETTINGS_DEFAULTS["sound_volume"])
        assert _settings_load(r) in (defaults, _settings_want(1))
        t = compat.read_text(config.settings_path(r))
        assert t is None or json.loads(t) is not None


# ---- unshare ---------------------------------------------------------------------------------

def _w(path, data):
    with open(path, "wb") as f:
        f.write(data)


def _r(path):
    with open(path, "rb") as f:
        return f.read()


def test_unshare_leaves_two_files_of_different_sizes_alone(tmp_path):
    a = str(tmp_path / "x.fit")
    b = a + ".part"
    _w(a, b"A" * 100)
    _w(b, b"B" * 90)
    assert compat.unshare(a, [b]) is False
    assert _r(a) == b"A" * 100 and _r(b) == b"B" * 90
    assert compat.unshare(a, []) is False and compat.unshare(str(tmp_path / "none"), [b]) is False


def test_unshare_makes_one_file_of_a_pair_of_one_size(tmp_path):
    a = str(tmp_path / "x.fit")
    b = a + ".part"
    _w(a, b"A" * 5000)
    os.link(a, b)                       # two names, one file: what a cut rename leaves
    assert compat.unshare(a, [b, a + ".tmp"]) is True
    assert sorted(os.listdir(str(tmp_path))) == ["x.fit"] and _r(a) == b"A" * 5000


def test_unshare_cut_at_every_step_ends_with_the_content_under_the_name(tmp_path, monkeypatch):
    def setup(d):
        os.makedirs(d)
        a = os.path.join(d, "x.fit")
        _w(a, b"A" * 5000)
        os.link(a, a + ".part")
        return a

    a = setup(str(tmp_path / "count"))
    with monkeypatch.context() as m:
        fat = Fat(m)
        compat.unshare(a, [a + ".part"])
        n = fat.n
    assert n >= 6                       # copy, sync, two removals, copy, sync, removal
    for cut in range(1, n + 1):
        d = str(tmp_path / ("c%d" % cut))
        a = setup(d)
        with monkeypatch.context() as m:
            Fat(m, cut)
            with pytest.raises(PowerCut):
                compat.unshare(a, [a + ".part"])
        # a reader finds the content at every point (the name, or the copy)
        t = compat.read_text(a)
        assert t == "A" * 5000, "cut at step %d of %d" % (cut, n)
        compat.unshare(a, [a + ".part"])                # the next start goes on
        assert os.listdir(d) == ["x.fit"] and _r(a) == b"A" * 5000, cut


def test_recorder_unshare_pairs_the_names_of_the_ride_folder(tmp_path):
    from c706.record import recorder
    d = tmp_path / recorder.RIDES_DIR
    d.mkdir(parents=True)

    def pair(dst, src, n):
        _w(str(d / dst), bytes([n]) * (1000 + n))
        os.link(str(d / dst), str(d / src))

    pair("20260101-080000.fit", "20260101-080000.fit.part", 1)      # Save, the repair
    pair("20260102-080000.fit", "20260102-080000.fit.tmp", 2)       # the repair's copy
    pair("20260103-080000.fit", "20260103-080000.fit.new", 3)       # the clock correction
    pair("20260104-080000-1.fit", "20260104-080000-1.fit.mrg", 4)   # a merge
    pair("20260105-080000.fit.bad", "20260105-080000.fit.part", 5)  # a damaged original
    pair("index.json", "index.json.tmp", 6)                         # atomic_write
    # not pairs: a ride being repaired, a stale copy of another size, a lone ride
    _w(str(d / "20260106-080000.fit.part"), b"p" * 700)
    _w(str(d / "20260107-080000.fit"), b"f" * 800)
    _w(str(d / "20260107-080000.fit.tmp"), b"t" * 300)
    _w(str(d / "20260108-080000.fit"), b"z" * 50)
    assert recorder.unshare(str(tmp_path)) == 6
    assert sorted(os.listdir(str(d))) == [
        "20260101-080000.fit", "20260102-080000.fit", "20260103-080000.fit",
        "20260104-080000-1.fit", "20260105-080000.fit.bad", "20260106-080000.fit.part",
        "20260107-080000.fit", "20260107-080000.fit.tmp", "20260108-080000.fit", "index.json"]
    assert _r(str(d / "20260104-080000-1.fit")) == bytes([4]) * 1004
    assert recorder.unshare(str(tmp_path)) == 0
