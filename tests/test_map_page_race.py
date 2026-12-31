# SPDX-License-Identifier: GPL-3.0-or-later
"""The map page with the core-0 raster worker under random interaction: once
the UI is idle, the panel shows the finished canvas for the current view.

The owner's report of 2026-12-30 (map page, east London, zoom 13, panning a
little while standing): some tiles stayed blank for a minute, until the
automatic re-centre redrew the map. The cause was Pack.fetch handing out
payloads that a later store of the same batch overwrote (Arena._refresh, see
tests/test_maps_io.py); these tests also cover the page's side: whatever the
order of drags, rests, flicks, page changes, zoom taps, re-centres, GNSS
updates and job completions, the screen ends on a whole map.

The worker is a fake (as in test_map_core0.py) whose jobs take a random
number of polls, whose cancelled jobs stop part way, and which checks that
every payload it is given is a tile of the pack. The panel is modelled from
the display's flushes only, so a region drawn but not flushed shows too.
"""

import os
import random
import shutil
from array import array

import pytest

import test_ui_helpers as H
from c706 import config

PACK = os.path.join(H.HERE, "data", "maps", "oakham.c7m")
OAKHAM = (52.660, -0.735)
pytestmark = [
    pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built"),
    pytest.mark.skipif(not os.path.exists(PACK), reason="tests/data/maps/oakham.c7m missing"),
]


class Worker:
    """c7map with a fake asynchronous worker (see the module doc)."""

    ASYNC = 1

    def __init__(self, rng, valid):
        import c7map
        self.real = c7map
        self.rng = rng
        self.valid = valid
        self.left = 0
        self.job = None
        self.done = None
        self.cancelled = False

    def __getattr__(self, name):
        return getattr(self.real, name)

    def post(self, surf, tiles, org, st, sc, c, s, fill=-1):
        assert self.left == 0, "post while a job runs"
        for t in tiles:
            assert t is None or bytes(t) in self.valid, "a posted payload is not a tile"
        cs = surf._cs
        self.job = (surf, list(tiles), array("i", org[:2 * len(tiles)]), bytes(st), sc, c, s,
                    fill, (cs.cx0, cs.cy0, cs.cx1, cs.cy1))
        self.left = self.rng.choice((1, 1, 2, 3, 5, 8, 20))
        self.cancelled = False
        self.done = None

    def _finish(self):
        surf, tiles, org, st, sc, c, s, fill, clip = self.job
        self.job = None
        for t in tiles:
            assert t is None or bytes(t) in self.valid, "a payload changed under the worker"
        cs = surf._cs
        keep = (cs.cx0, cs.cy0, cs.cx1, cs.cy1)
        cs.cx0, cs.cy0, cs.cx1, cs.cy1 = clip
        if fill >= 0:
            surf.fill_rect(clip[0], clip[1], clip[2] - clip[0], clip[3] - clip[1], fill)
        if self.cancelled:
            k = self.rng.randrange(len(tiles) + 1)       # stops part way
            if k:
                self.real.render_tiles(surf, tiles[:k], org, st, sc, c, s)
            self.done = -3
        else:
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
        return rc

    def cancel(self):
        if self.left > 0:
            self.cancelled = True

    def wait(self, timeout_ms=-1):
        while self.left > 0:
            self.busy()
        return True

    def job_info(self):
        return (self.done or 0, 0, 0, 0, 0, -1)


def _payloads():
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


VALID = None


def _crop(surf, x, y, w, h):
    b = bytes(surf.buffer())
    return [b[2 * (r * 320 + x):2 * (r * 320 + x + w)] for r in range(y, y + h)]


def _app(tmp_path, rng, cache_bytes):
    global VALID
    from c706.maps.pack import Pack
    from c706.maps.view import MapView
    from c706.ui.pages import map as M
    if VALID is None:
        VALID = _payloads()
    d = tmp_path / "c706" / "maps"
    d.mkdir(parents=True)
    shutil.copy(PACK, str(d / "test-oakham.c7m"))
    app = H.make_app(tmp_path, pages=config.default_pages())
    app._test_origin = OAKHAM
    app.settings.set("touch_ride", "on")
    fw = Worker(rng, VALID)
    app.map_packs = [Pack(str(d / "test-oakham.c7m"), cache_bytes=cache_bytes)]
    for p in app.map_packs:
        orig = p.fetch

        def fetch(*a, _o=orig):
            assert fw.left == 0, "Pack.fetch while the worker reads payloads"
            return _o(*a)
        p.fetch = fetch
    app.map_view = MapView(app.map_packs, c7map_mod=fw, canvas_margin=M.CANVAS_MARGIN)
    # the panel: what the display's flushes copied
    import gfx
    panel = gfx.Surface(320, 480)
    disp = app.hal.display
    flush = disp.flush

    def flushed(x=0, y=0, w=320, h=480):
        panel.blit(disp.surface, x, y, x, y, w, h)
        return flush(x, y, w, h)
    disp.flush = flushed
    H.ride(app, 5)
    app.set_page(2)
    for _ in range(10):
        app.clock.advance(33)
        app.frame()
    return app, fw, panel


def _play(app, rng, steps):
    """Random interaction on the map page; returns the actions."""
    tel = app.tel
    pg = app.pages[2]
    pos = [tel.get("lat"), tel.get("lon")]
    log = []

    def put():
        tel.put("lat", pos[0])
        tel.put("lon", pos[1])
        tel.put("speed", 0.1)                  # standing: the heading is kept
        tel.put("heading", 273.0)

    def frame(pt="keep", dt=33):
        if pt != "keep":
            app.hal.touch.pt = pt
        put()
        app.clock.advance(dt)
        app.poll_touch(app.clock.ticks_ms())
        app.frame()

    x, y, w, h = pg.map_rect
    for _ in range(steps):
        a = rng.choice(("drag", "drag", "drag", "settle", "flick", "idle", "gnss", "zoom",
                        "recentre", "page", "orient", "longidle"))
        if app.page is not pg and a != "idle":
            a = "page"
        log.append(a)
        if a in ("drag", "settle"):
            sx = rng.randrange(x + 20, x + w - 20)
            sy = rng.randrange(y + 70, y + h - 20)
            dx = rng.randrange(-200, 200)
            dy = rng.randrange(-200, 200)
            n = rng.randrange(2, 12)
            frame((sx, sy))
            for k in range(1, n + 1):
                frame((sx + dx * k // n, sy + dy * k // n))
                if rng.random() < 0.2:
                    for _ in range(rng.randrange(1, 15)):     # a rest: may settle
                        frame()
            if a == "settle":
                for _ in range(rng.randrange(8, 20)):
                    frame()
            frame(None)
        elif a == "flick":
            sx = rng.randrange(x + 100, x + w - 100)
            sy = rng.randrange(y + 70, y + h - 20)
            d = rng.choice((-1, 1)) * 45
            frame((sx, sy))
            frame((sx + d, sy))
            frame((sx + 2 * d, sy))
            frame(None)
        elif a == "idle":
            for _ in range(rng.randrange(1, 10)):
                frame(dt=rng.choice((33, 100, 500)))
        elif a == "longidle":
            frame(dt=rng.choice((20000, 61000)))
        elif a == "gnss":
            pos[0] += rng.uniform(-0.002, 0.002)
            pos[1] += rng.uniform(-0.002, 0.002)
            frame()
        elif a == "zoom" and pg.drawn:
            r = pg._plus if rng.random() < 0.5 else pg._minus
            frame((r[0] + 30, r[1] + 30))
            frame(None)
        elif a == "recentre" and pg.panned and pg.drawn:
            r = pg.centre_rect()
            frame((r[0] + 30, r[1] + 30))
            frame(None)
        elif a == "orient":
            pg.set_orient("north" if pg.orient == "heading" else "heading")
            frame()
        elif a == "page":
            app.set_page(3 if app.page is pg else 2)
            frame()
        for _ in range(rng.randrange(0, 4)):
            frame()
        if app.stack or app.popup is not None:
            # a resting finger on a field opened its editor: close it
            app.hal.touch.pt = None
            frame()
            app.close_menus()
            if app.popup is not None:
                app.close_popup(app.popup)
            frame()
    if app.page is not pg:
        app.set_page(2)
    app.hal.touch.pt = None
    for _ in range(80):
        frame(dt=50)
    for _ in range(3):
        frame(dt=1100)
    return log


def _expected(app, rec):
    """(canvas, screen) a synchronous MapView gives for the canvas the page
    shows: the last job's geometry, labels placed with the same history,
    shown for the last render's view."""
    import c7map
    import gfx
    from c706.maps.labels import Labeller
    from c706.maps.view import MapView
    v = app.pages[2].view
    geo, lab, bg, ckey, kept = rec["job"]
    sv = MapView(app.map_packs, canvas_margin=v.margin, async_raster=False)
    sv.reserve = v.reserve
    sv.imperial = v.imperial
    sv._lab = Labeller(c7map)
    sv._lab.kept = kept
    g = geo
    cv = gfx.Surface(g[0], g[1])
    cv.fill(bg)
    sv._tiles_and_labels(cv, 0, 0, g[0], g[1], g[2], g[3], g[4], g[5], g[6], g[7], g[8], g[9],
                         g[10], lab, g[11], g[12])
    cv.clear_clip()
    sv._canvas = cv
    sv._ckey = ckey
    scr = gfx.Surface(320, 480)
    scr.blit(app.hal.display.surface, 0, 0)
    a, kw = rec["args"]
    sv.render(scr, *a[1:], **kw)
    return cv, scr, sv.reused


@pytest.mark.parametrize("seed", range(12))
def test_idle_page_shows_the_whole_map_for_the_view(tmp_path, seed):
    rng = random.Random(seed)
    app, fw, panel = _app(tmp_path, rng, 512 * 1024)
    pg = app.pages[2]
    v = pg.view
    rec = {}
    render = v.render
    job_end = v._job_end

    def rendering(*a, **kw):
        rec["args"] = (a, dict(kw))
        return render(*a, **kw)

    def ending(j):
        rec["job"] = (j.geo, j.lab, j.bg, j.ckey,
                      dict(v._lab.kept) if v._lab is not None else {})
        return job_end(j)
    v.render = rendering
    v._job_end = ending
    pg.zoom = rng.choice((12, 13, 13, 14, 15))
    pg._map_dirty = True
    log = _play(app, rng, 60)
    assert not v.pending and not pg.animating and not pg._map_wait, log
    assert v.raster_errors == 0
    assert rec["job"][3] is v._ckey, log      # the shown canvas is the last job's
    v.close()
    cv, scr, covers = _expected(app, rec)
    assert covers, log                         # ... and it covers the view
    assert bytes(cv.buffer()) == bytes(v._canvas.buffer()), log
    x, y, w, h = pg.map_rect
    got = _crop(panel, x, y, w, h)
    want = _crop(scr, x, y, w, h)
    # the buttons, scale bar and north indicator are drawn over the map
    masks = list(pg._reserve) + [pg.centre_rect()]
    bad = 0
    for r in range(h):
        if got[r] == want[r]:
            continue
        for c in range(w):
            if got[r][2 * c:2 * c + 2] != want[r][2 * c:2 * c + 2]:
                X = x + c
                Y = y + r
                if not any(m[0] <= X < m[0] + m[2] and m[1] <= Y < m[1] + m[3] for m in masks):
                    bad += 1
    assert bad == 0, (bad, log)


@pytest.mark.parametrize("seed", range(8))
def test_small_cache_posts_only_whole_tiles(tmp_path, seed):
    """The same with a tile cache that wraps every few batches: every payload
    posted is a tile of the pack (the worker asserts it), no batch fails,
    and the page ends on a finished canvas that covers the view."""
    rng = random.Random(100 + seed)
    app, fw, panel = _app(tmp_path, rng, 20 * 1024)
    pg = app.pages[2]
    pg.zoom = rng.choice((13, 14, 15))
    pg._map_dirty = True
    log = _play(app, rng, 50)
    v = pg.view
    assert not v.pending and not pg.animating and v.raster_errors == 0, log
    assert v._ckey is not None and not v.stale
