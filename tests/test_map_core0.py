# SPDX-License-Identifier: GPL-3.0-or-later
"""The map canvas drawn on the core-0 raster worker (decision 261230-003452-106).

The host c7map runs posted jobs at once (c7map.ASYNC 0), so these tests use
FakeWorker: a c7map whose post() only records the job and whose busy() stays
true for a few polls before the job is drawn, as the device's worker would
finish it later. It also checks the rules the worker relies on: no post while
a job runs, no Pack.fetch (which may overwrite the payloads a job reads)
while a job runs, nothing drawn into the job's canvas by Python meanwhile.
"""

import os
import shutil
from array import array

import pytest

import test_ui_helpers as H
from c706 import config
from c706 import input as I

PACK = os.path.join(H.HERE, "data", "maps", "oakham.c7m")
OAKHAM = (52.660, -0.735)
pytestmark = [
    pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built"),
    pytest.mark.skipif(not os.path.exists(PACK), reason="tests/data/maps/oakham.c7m missing"),
]


class FakeWorker:
    """c7map with an asynchronous worker that finishes after `polls` busy()."""

    ASYNC = 1

    def __init__(self, polls=3):
        import c7map
        self.real = c7map
        self.polls = polls
        self.left = 0
        self.job = None
        self.done = None
        self.cancelled = False
        self.posts = 0
        self.cancels = 0
        self.max_tiles = 0
        self.fail = ()            # post numbers (1-based) the worker gets wrong: -2, not drawn
        self.results = []
        self.valid = None         # set of the pack's payloads: each posted one must be one

    def __getattr__(self, name):
        return getattr(self.real, name)

    def post(self, surf, tiles, org, st, sc, c, s, fill=-1):
        if self.left > 0:
            raise OSError(16, "c7map: busy")
        assert len(tiles) <= self.real.MAXTILES
        if self.valid is not None:
            for t in tiles:
                assert t is None or bytes(t) in self.valid, "a posted payload is not a tile"
        cs = surf._cs
        self.job = (surf, list(tiles), array("i", org[:2 * len(tiles)]), bytes(st), sc, c, s,
                    fill, (cs.cx0, cs.cy0, cs.cx1, cs.cy1), bytes(surf.buffer()))
        self.left = self.polls
        self.cancelled = False
        self.done = None
        self.posts += 1
        self.max_tiles = max(self.max_tiles, len(tiles))

    def _finish(self):
        surf, tiles, org, st, sc, c, s, fill, clip, before = self.job
        self.job = None
        # Python must not have drawn into the job's surface meanwhile
        assert bytes(surf.buffer()) == before, "the job's canvas changed under the worker"
        if self.cancelled:
            self.done = -3
            return
        if self.posts in self.fail:
            self.done = -2
            return
        if self.valid is not None:
            for t in tiles:
                assert t is None or bytes(t) in self.valid, "a payload changed under the worker"
        cs = surf._cs
        keep = (cs.cx0, cs.cy0, cs.cx1, cs.cy1)
        cs.cx0, cs.cy0, cs.cx1, cs.cy1 = clip
        if fill >= 0:
            surf.fill_rect(clip[0], clip[1], clip[2] - clip[0], clip[3] - clip[1], fill)
        self.done = self.real.render_tiles(surf, tiles, org, st, sc, c, s)
        cs.cx0, cs.cy0, cs.cx1, cs.cy1 = keep

    def busy(self):
        if self.left > 0:
            self.left -= 1
            if self.left == 0:
                self._finish()
        return self.left > 0

    def result(self):
        if self.left > 0 or self.done is None:
            return None
        rc = self.done
        self.done = None
        self.results.append(rc)
        return rc

    def cancel(self):
        if self.left > 0:
            self.cancelled = True
            self.cancels += 1

    def wait(self, timeout_ms=-1):
        while self.left > 0:
            self.busy()
        return True

    def job_info(self):
        return (self.done or 0, 0, 0, 0, 0, -1)


def _packs(worker=None, cache_bytes=512 * 1024):
    from c706.maps.pack import Pack
    p = Pack(PACK, cache_bytes=cache_bytes)
    if worker is not None:
        orig = p.fetch

        def fetch(*a):
            assert worker.left == 0, "Pack.fetch while the worker reads payloads"
            return orig(*a)
        p.fetch = fetch
    return [p]


def _views(polls=3):
    import gfx
    from c706.maps.view import MapView
    fw = FakeWorker(polls)
    a = MapView(_packs(fw), c7map_mod=fw, canvas_margin=48)
    s = MapView(_packs(), canvas_margin=48)
    assert a.async_raster and not s.async_raster
    return a, s, fw, gfx.Surface(320, 351), gfx.Surface(320, 351)


def _north(lat, metres):
    return lat + metres / 111320.0


def _finish(mv, n=50):
    for _ in range(n):
        if mv.poll():
            return True
    return False


ROUTE = [(OAKHAM[0] + t * 0.00005, OAKHAM[1] + t * 0.00003 + 0.0004) for t in range(0, 400, 10)]


def test_worker_canvas_equals_the_synchronous_one():
    a, s, fw, sa, ss = _views()
    kw = dict(heading=30.0, labels=8, route=ROUTE)
    a.render(sa, 0, 0, 320, 351, OAKHAM[0], OAKHAM[1], 15, **kw)
    assert a.pending and a.stale
    assert _finish(a)
    a.render(sa, 0, 0, 320, 351, OAKHAM[0], OAKHAM[1], 15, **kw)
    assert not a.pending and not a.stale and a.reused
    s.render(ss, 0, 0, 320, 351, OAKHAM[0], OAKHAM[1], 15, **kw)
    assert bytes(sa.buffer()) == bytes(ss.buffer())
    assert a.labels_placed == s.labels_placed > 0
    assert a.tiles_drawn == s.tiles_drawn and a.features == s.features
    assert fw.posts >= 1


def test_first_render_shows_background_and_overlays_until_done():
    from c706.maps import style
    a, s, fw, sa, ss = _views()
    a.render(sa, 0, 0, 320, 351, OAKHAM[0], OAKHAM[1], 15, heading=None)
    assert a.pending and a.stale and a.tiles_drawn == 0
    bg = style.colour("day", "background")
    assert sa.pixel(5, 5) == bg
    assert a.arrow_xy == (160, 176)          # the arrow is drawn meanwhile
    assert not a.begin_pan()                 # nothing to pan yet


def test_previous_canvas_shown_while_the_new_one_is_drawn():
    a, s, fw, sa, ss = _views()
    a.render(sa, 0, 0, 320, 351, OAKHAM[0], OAKHAM[1], 15, heading=30.0)
    _finish(a)
    a.render(sa, 0, 0, 320, 351, OAKHAM[0], OAKHAM[1], 15, heading=30.0)
    shown = bytes(sa.buffer())
    lat1 = _north(OAKHAM[0], 300)            # beyond the margin
    a.render(sa, 0, 0, 320, 351, lat1, OAKHAM[1], 15, heading=80.0)
    assert a.pending and a.stale and a.rot == 30   # the old canvas, its own rotation
    # it is the old canvas moved (not a half-drawn one); the synchronous
    # view's stale frame is the same picture
    s.render(ss, 0, 0, 320, 351, OAKHAM[0], OAKHAM[1], 15, heading=30.0)
    s.render(ss, 0, 0, 320, 351, lat1, OAKHAM[1], 15, heading=80.0, stale_ok=True)
    assert s.stale and bytes(sa.buffer()) == bytes(ss.buffer())
    assert bytes(sa.buffer()) != shown
    assert _finish(a)
    a.render(sa, 0, 0, 320, 351, lat1, OAKHAM[1], 15, heading=80.0)
    s.render(ss, 0, 0, 320, 351, lat1, OAKHAM[1], 15, heading=80.0)
    assert not a.stale and a.rot == 81 and bytes(sa.buffer()) == bytes(ss.buffer())


def test_other_zoom_shows_the_old_zoom_until_drawn():
    a, s, fw, sa, ss = _views()
    a.render(sa, 0, 0, 320, 351, OAKHAM[0], OAKHAM[1], 15, heading=None)
    _finish(a)
    a.render(sa, 0, 0, 320, 351, OAKHAM[0], OAKHAM[1], 15, heading=None)
    z15 = bytes(sa.buffer())
    a.render(sa, 0, 0, 320, 351, OAKHAM[0], OAKHAM[1], 14, heading=None)
    assert a.pending and a.stale and bytes(sa.buffer()) == z15
    assert a._last[8] == 15                  # the geometry of what is shown
    assert _finish(a)
    a.render(sa, 0, 0, 320, 351, OAKHAM[0], OAKHAM[1], 14, heading=None)
    s.render(ss, 0, 0, 320, 351, OAKHAM[0], OAKHAM[1], 14, heading=None)
    assert bytes(sa.buffer()) == bytes(ss.buffer())


def test_a_new_view_cancels_the_job_and_wins():
    a, s, fw, sa, ss = _views(polls=4)
    a.render(sa, 0, 0, 320, 351, OAKHAM[0], OAKHAM[1], 15, heading=30.0)
    _finish(a)
    a.render(sa, 0, 0, 320, 351, _north(OAKHAM[0], 300), OAKHAM[1], 15, heading=80.0)
    assert a.pending and fw.left > 0
    a.poll()
    # the view moves on before the job is done: far, another rotation
    lat2 = _north(OAKHAM[0], 900)
    a.render(sa, 0, 0, 320, 351, lat2, OAKHAM[1], 15, heading=200.0)
    assert fw.cancels == 1 and a.pending
    assert _finish(a)
    a.render(sa, 0, 0, 320, 351, lat2, OAKHAM[1], 15, heading=200.0)
    s.render(ss, 0, 0, 320, 351, lat2, OAKHAM[1], 15, heading=200.0)
    assert not a.stale and bytes(sa.buffer()) == bytes(ss.buffer())


def test_small_moves_keep_the_job_running():
    a, s, fw, sa, ss = _views(polls=6)
    a.render(sa, 0, 0, 320, 351, OAKHAM[0], OAKHAM[1], 15, heading=None)
    posts = fw.posts
    for i in range(1, 4):                    # a few metres each: inside its margin
        a.render(sa, 0, 0, 320, 351, _north(OAKHAM[0], 5 * i), OAKHAM[1], 15, heading=None)
        assert a.pending
    assert fw.cancels == 0 and fw.posts == posts
    assert _finish(a)
    a.render(sa, 0, 0, 320, 351, _north(OAKHAM[0], 15), OAKHAM[1], 15, heading=None)
    assert a.reused and not a.stale


def test_invalidate_and_close_stop_the_job():
    a, s, fw, sa, ss = _views(polls=5)
    a.render(sa, 0, 0, 320, 351, OAKHAM[0], OAKHAM[1], 15, heading=None)
    assert fw.left > 0
    a.invalidate()
    assert fw.cancels == 1 and not a.pending and a._job is None
    a.render(sa, 0, 0, 320, 351, OAKHAM[0], OAKHAM[1], 15, heading=None)
    assert a.pending
    a.close()
    assert fw.left == 0 and a._job is None and not a._drain


def test_pan_from_a_stale_frame_is_coherent():
    """A pan may start on the previous canvas while the worker draws: the
    snapshot is what was shown, even when the job finishes meanwhile."""
    a, s, fw, sa, ss = _views()
    a.render(sa, 0, 0, 320, 351, OAKHAM[0], OAKHAM[1], 15, heading=30.0)
    _finish(a)
    a.render(sa, 0, 0, 320, 351, _north(OAKHAM[0], 300), OAKHAM[1], 15, heading=80.0)
    assert a.stale and a.pending
    before = bytes(sa.buffer())
    assert _finish(a)                       # the new canvas replaces the old one
    assert a.begin_pan()
    sa.fill(0)
    a.pan_frame(sa, 0, 0)
    assert bytes(sa.buffer()) == before


def test_batches_never_exceed_maxtiles_and_fetch_waits(monkeypatch):
    """A big view (heading up, z17) needs more than one batch: each is posted
    only after the previous one is collected (FakeWorker and the wrapped
    Pack.fetch assert it)."""
    a, s, fw, sa, ss = _views(polls=2)
    import gfx
    big = gfx.Surface(320, 452)
    a.render(big, 0, 0, 320, 452, OAKHAM[0], OAKHAM[1], 17, heading=45.0, labels=8)
    assert _finish(a, 200)
    assert fw.max_tiles <= 32


def _payloads():
    """Every tile payload of the test pack (bytes)."""
    from c706.maps.pack import Pack
    p = Pack(PACK)
    out = set()
    for li, lev in enumerate(p.levels):
        for y in range(lev.y0, lev.y1 + 1):
            for x in range(lev.x0, lev.x1 + 1):
                t = p.tile(li, x, y)
                if t is not None:
                    out.add(bytes(t))
    p.close()
    return out


def test_random_pans_with_a_small_cache_post_only_whole_tiles():
    """Pans, turns and zooms over a tile cache that wraps every few batches
    (as a city view does in the device's 512 KB): every payload posted to
    the worker is a tile of the pack while the worker reads it, no batch
    fails, and each finished canvas has the synchronous render's tiles.
    Before the fix of Arena._refresh, Pack.fetch handed out payloads that
    its own later stores overwrote, and whole tiles were missing
    (2026-12-30)."""
    import random
    import gfx
    from c706.maps import style
    from c706.maps.view import MapView
    fw = FakeWorker(2)
    fw.valid = _payloads()
    a = MapView(_packs(fw, 20 * 1024), c7map_mod=fw, canvas_margin=48)
    s = MapView(_packs(), canvas_margin=48, async_raster=False)
    sa = gfx.Surface(320, 351)
    bg = style.colour("day", "background")
    rec = {}
    orig = a._job_end

    def job_end(j):
        rec["geo"] = j.geo
        return orig(j)
    a._job_end = job_end
    rnd = random.Random(7)
    lat, lon = OAKHAM
    zoom = 15
    head = 30.0
    for rnd_i in range(25):
        for _ in range(rnd.randrange(2, 8)):
            lat = OAKHAM[0] + rnd.uniform(-0.01, 0.01)
            lon = OAKHAM[1] + rnd.uniform(-0.015, 0.015)
            if rnd.random() < 0.2:
                zoom = rnd.choice((13, 14, 15, 16))
            if rnd.random() < 0.3:
                head = rnd.choice((0.0, 30.0, 120.0, 273.0))
            fw.polls = rnd.choice((1, 2, 5))
            a.render(sa, 0, 0, 320, 351, lat, lon, zoom, heading=head)
            for _ in range(rnd.randrange(0, 12)):
                a.poll()
        for _ in range(2000):
            if not a.pending:
                break
            a.poll()
        assert not a.pending
        a.render(sa, 0, 0, 320, 351, lat, lon, zoom, heading=head)
        assert a.reused and not a.pending
        g = rec["geo"]
        want = gfx.Surface(g[0], g[1])
        want.fill(bg)
        s._tiles_and_labels(want, 0, 0, g[0], g[1], g[2], g[3], g[4], g[5], g[6], g[7], g[8],
                            g[9], g[10], None, g[11], g[12])
        assert a.tiles_drawn == s.tiles_drawn and a.features == s.features, rnd_i
    assert a.raster_errors == 0
    assert all(r >= 0 or r == -3 for r in fw.results)


def test_a_failed_batch_redraws_the_canvas_once():
    """A batch result < 0 that cancel() did not ask for (malformed payload,
    worker stopped by a release) does not leave a hole: the canvas is drawn
    again with the tile cache emptied."""
    a, s, fw, sa, ss = _views()
    fw.fail = (1,)
    dropped = []
    for p in a.packs:
        orig = p.drop_cache
        p.drop_cache = lambda o=orig: (dropped.append(1), o())
    a.render(sa, 0, 0, 320, 351, OAKHAM[0], OAKHAM[1], 15, heading=30.0)
    assert _finish(a, 200)
    assert a.raster_errors == 1 and dropped
    a.render(sa, 0, 0, 320, 351, OAKHAM[0], OAKHAM[1], 15, heading=30.0)
    s.render(ss, 0, 0, 320, 351, OAKHAM[0], OAKHAM[1], 15, heading=30.0)
    assert a.reused and bytes(sa.buffer()) == bytes(ss.buffer())


def test_a_batch_that_keeps_failing_is_redrawn_only_once():
    a, s, fw, sa, ss = _views()
    fw.fail = range(1, 1000)
    a.render(sa, 0, 0, 320, 351, OAKHAM[0], OAKHAM[1], 15, heading=None)
    assert _finish(a, 400)                   # ends: the second attempt is kept
    n = fw.posts
    assert a.raster_errors == n and n >= 2
    a.render(sa, 0, 0, 320, 351, OAKHAM[0], OAKHAM[1], 15, heading=None)
    assert a.reused and not a.pending and fw.posts == n


# ---------------------------------------------------------------- the page

@pytest.fixture
def map_app(tmp_path):
    from c706.maps.view import MapView
    from c706.ui.pages import map as M
    d = tmp_path / "c706" / "maps"
    d.mkdir(parents=True)
    shutil.copy(PACK, str(d / "test-oakham.c7m"))
    app = H.make_app(tmp_path, pages=config.default_pages())
    app._test_origin = OAKHAM
    app.settings.set("touch_ride", "on")
    app.route = list(ROUTE)
    fw = FakeWorker(3)
    app.map_packs = M.open_packs(app.root)
    app.map_view = MapView(app.map_packs, c7map_mod=fw, canvas_margin=M.CANVAS_MARGIN)
    app._fw = fw
    H.ride(app, 20)
    app.set_page(2)
    for _ in range(10):
        app.clock.advance(33)
        app.frame()
    assert app.page.kind == "map" and app.page.drawn and not app.page.stale
    return app


def hold_position(app):
    tel = app.tel
    pos = [(k, tel.get(k)) for k in ("lat", "lon", "heading", "speed")]

    def put():
        for k, v in pos:
            tel.put(k, v)
    return put


def frames(app, put, n):
    for _ in range(n):
        put()
        app.clock.advance(33)
        app.frame()


def test_page_shows_the_map_when_the_worker_is_done(map_app):
    app = map_app
    pg = app.page
    pg.set_zoom(pg.zoom - 1)
    put = hold_position(app)
    frames(app, put, 1)
    assert pg.view.pending and pg._map_wait and pg.animating and pg.stale
    shown = bytes(app.hal.display.surface.buffer())
    frames(app, put, 1)                     # still drawing: nothing new shown
    assert bytes(app.hal.display.surface.buffer()) == shown
    frames(app, put, 4)
    assert not pg.view.pending and not pg._map_wait and not pg.stale and not pg.animating
    # the screen is what a synchronous full redraw gives
    buf = bytes(app.hal.display.surface.buffer())
    v = pg.view
    v.async_raster = False
    v.invalidate()
    app.invalidate_all()
    put()
    app.frame(app.clock.ticks_ms())
    assert buf == bytes(app.hal.display.surface.buffer())


def test_page_events_are_handled_while_the_worker_draws(map_app):
    app = map_app
    pg = app.page
    pg.set_zoom(pg.zoom - 1)
    put = hold_position(app)
    frames(app, put, 1)
    assert pg.view.pending
    z = pg.zoom
    # a zoom tap while the map is being drawn: taken at once
    bx, by, bw, bh = pg._plus
    app.handle((I.EV_TAP, bx + bw // 2, by + bh // 2))
    frames(app, put, 1)
    assert pg.zoom == z + 1
    frames(app, put, 8)
    assert not pg.view.pending and not pg.stale


def test_pan_allowed_on_a_pending_map_but_not_on_a_return_frame(map_app):
    app = map_app
    pg = app.page
    pg.set_zoom(pg.zoom - 1)
    put = hold_position(app)
    frames(app, put, 1)
    assert pg.stale and pg.view.pending
    assert pg.drag_ok(160, 200)              # a map redraw in progress: panning goes on
    frames(app, put, 8)
    app.handle((I.EV_SWIPE, I.SWIPE_LEFT, 0))
    frames(app, put, 1)
    H.ride(app, 60)
    put = hold_position(app)
    put()
    app.handle((I.EV_SWIPE, I.SWIPE_RIGHT, 0))
    frames(app, put, 1)
    assert app.page is pg and pg.stale
    assert not pg.drag_ok(160, 200)          # back on the page: a flick there is the swipe
    frames(app, put, 8)
    assert not pg.stale and pg.drag_ok(160, 200)


def test_worker_error_shows_the_message_and_retries(map_app):
    app = map_app
    pg = app.page
    v = pg.view
    orig = v._batches

    def broken(*a):
        raise OSError(5, "EIO")
        yield None
    v._batches = broken
    pg.set_zoom(pg.zoom - 1)
    put = hold_position(app)
    frames(app, put, 3)
    assert not pg.drawn and not v.pending and not pg._map_wait
    v._batches = orig
    pg._map_dirty = True
    frames(app, put, 8)
    assert pg.drawn and not pg.stale
