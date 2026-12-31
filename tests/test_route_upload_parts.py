# SPDX-License-Identifier: GPL-3.0-or-later
"""Hotspot route uploads: each has a partial file of its own (external review
261230 finding 31c), the finished file is handed to the import queue, which
moves it into place at its turn, and partial files left by an earlier start
are removed."""

import os

import test_route_helpers as H

from c706.route import store, upload


def _gpx(name, km, lon):
    pts = H.walk([(0 if lon > 0 else 90, km * 1000)], spacing=10.0)
    return H.gpx_text(pts, eles=[100.0] * len(pts), name=name).encode()


def test_two_uploads_of_one_name_keep_their_own_bytes(tmp_path):
    root = str(tmp_path)
    a = _gpx("North", 2, 1)
    b = _gpx("South", 3, -1)
    ua = upload.begin(root, "same.gpx", len(a), free=10 ** 9)
    ua.write(a[:len(a) // 2])
    ub = upload.begin(root, "same.gpx", len(b), free=10 ** 9)
    assert ua.part != ub.part
    ub.write(b[:len(b) // 2])
    ua.write(a[len(a) // 2:])
    assert ua.commit() == "same.gpx"
    ub.write(b[len(b) // 2:])
    assert ub.commit() == "same.gpx"
    assert open(ua.path, "rb").read() == a and open(ub.path, "rb").read() == b
    # the import queue takes them in order; the later one replaces the route
    ok, rid = store.import_file(root, ua.path, "same.gpx")
    assert ok
    ok, rid2 = store.import_file(root, ub.path, "same.gpx")
    assert ok and rid2 == rid
    e = store.entry(store.load_index(root), rid)
    assert e["name"] == "South"
    d = store.routes_dir(root)
    assert sorted(os.listdir(d)) == sorted(["index.json", "same.gpx", rid + ".c7r"])


def test_abort_removes_only_its_own_partial_file(tmp_path):
    root = str(tmp_path)
    a = _gpx("North", 2, 1)
    ua = upload.begin(root, "same.gpx", len(a), free=10 ** 9)
    ub = upload.begin(root, "same.gpx", len(a), free=10 ** 9)
    ua.write(a[:100])
    ub.write(a[:100])
    ua.abort()
    assert not os.path.exists(ua.part) and os.path.exists(ub.part)
    ub.write(a[100:])
    ub.commit()
    assert open(ub.path, "rb").read() == a


def test_partial_files_of_an_earlier_start_are_removed(tmp_path):
    root = str(tmp_path)
    d = store.routes_dir(root)
    os.makedirs(d)
    for f in ("stale.gpx.part", "stale.gpx.987654.part", "other.gpx.3.part"):
        open(os.path.join(d, f), "wb").write(b"<gpx")
    up = upload.begin(root, "stale.gpx", 10, free=10 ** 9)
    left = sorted(os.listdir(d))
    assert left == sorted(["other.gpx.3.part", os.path.basename(up.part)])
    up.abort()
