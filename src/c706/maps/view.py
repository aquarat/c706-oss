# SPDX-License-Identifier: GPL-3.0-or-later
"""MapView: draws region-pack tiles, a route, the ridden track and the own
position arrow into a rectangle of a gfx.Surface.

    mv = MapView([pack])
    mv.render(surface, 0, 28, 320, 452, lat, lon, 16, heading=None,
              track=track_path, route=route_path, theme='day')

zoom may be fractional (8..18). heading (degrees clockwise from north)
turns the map heading-up with the position lower in the view; None is
north-up. track / route are overlay.Path objects (or sequences of (lat, lon),
wrapped and cached by identity). After a render, .rot is the map's rotation
in degrees (the heading rounded to heading_step; 0 north up), for a north
indicator drawn over the map.

With canvas_margin > 0 the tiles are drawn into an off-screen canvas that
is larger than the view by that many pixels on every side; while the view
moves less than the margin (same zoom, heading step and theme) a frame is a
blit plus the overlays, without decoding any tile.

Panning (decision 261228-235951-45): render(..., pan_x, pan_y) centres the
view pan_x / pan_y Z21 units away from the position (the arrow moves off
centre with it). For a drag, begin_pan() composes the last render's canvas
and overlays into a second off-screen surface once; pan_frame() then copies
it at the drag offset (integer arithmetic only, no allocation, exposed edges
in the background colour), and screen_to_world() turns the drag into a pan
offset for the render that follows the release.

Labels (docs/design/map-labels.md): render(..., labels=cap) with cap > 0
places at most cap labels from the packs' label groups (c706.maps.labels)
and draws them into the tile canvas after the tiles, under the route and
track; marks (c706.maps.marks.Marks, the route's waypoints) are symbol discs
over the route with their names in the label pass. `reserve` (screen
rectangles) keeps labels clear of the page's buttons; `imperial` gives peak
heights in feet. Packs without label groups draw as before.
"""

import math
from array import array

from c706.maps import fmt, proj, style
from c706.maps.labels import DISC_R, ROUTE_PAD
from c706.maps.overlay import Path

MIN_ZOOM = 6
MAX_ZOOM = 18


def _morton_key(c):
    return fmt.morton(c[0], c[1])


try:
    from time import ticks_us as _ticks_us, ticks_diff as _ticks_diff_us
except ImportError:
    import time as _time

    def _ticks_us():
        return int(_time.perf_counter() * 1000000)

    def _ticks_diff_us(a, b):
        return a - b


# The raster worker and the packs' tile cache are shared by every MapView of
# the same packs (the map page's and the route preview's): the worker draws
# one batch at a time and reads its payloads from the cache. _owner says
# whose batch the worker last took, by worker module: {id(c7map): view id}.
# A view fetches tiles only while the worker is idle, collects and cancels
# only its own batch, and starts its canvas again when another view has used
# the worker since its last batch (independent review 261230, finding c-2).
_owner = {}
_view_ids = [0]
# Packs open lazily (decision 261230-230000-191): a pack's tile cache and
# directories are made when a view meets its box, and given back when no view
# has met it for RELEASE_RENDERS renders (counted over every view) and the
# view that last used the worker has nothing on it.
_renders = [0]
RELEASE_RENDERS = 12


class _Job:
    """A canvas render on the raster worker (MapView.poll drives it)."""

    def __init__(self, ckey, geo, bg, lab):
        self.ckey = ckey          # what MapView._ckey becomes when it is done
        self.geo = geo            # _batches arguments (canvas coordinates)
        self.bg = bg
        self.lab = lab
        self.gen = None           # the batch generator, made when the worker is free
        self.first = True         # the next post fills the canvas first
        self.posted = False       # a batch is on the worker
        self.lrect = None
        self.lcollect = None      # (pack index, pack, payloads, origins, scale) to read labels from
        self.ntiles = 0
        self.nfeat = 0
        self.errs = 0             # batches the worker did not draw whole (result < 0)
        self.redone = False       # the canvas was started again after such a batch
        self.t0 = _ticks_us()


class MapView:
    def __init__(self, packs, gfx_mod=None, c7map_mod=None, canvas_margin=0,
                 heading_anchor=0.65, heading_step=3, async_raster=None):
        if gfx_mod is None:
            import gfx as gfx_mod
        if c7map_mod is None:
            import c7map as c7map_mod
        self.gfx = gfx_mod
        self.c7 = c7map_mod
        _view_ids[0] += 1
        self._wid = _view_ids[0]  # this view in _owner
        self.packs_left_out = 0   # renders a pack was left out of (no memory for it)
        self.packs = list(packs)
        self.margin = canvas_margin
        if async_raster is None:
            async_raster = bool(getattr(c7map_mod, "ASYNC", 0))
        # the canvas is drawn on the core-0 raster worker (decision
        # 261230-003452-106): needs a canvas and c7map.post
        self.async_raster = bool(async_raster and canvas_margin > 0 and
                                 hasattr(c7map_mod, "post"))
        self._back = None         # the canvas the worker draws the next one into
        self._shown = (None, None)   # (canvas, its _ckey) the last render showed
        self._job = None          # the _Job in progress
        self._drain = False       # a cancelled batch is still on the worker
        self.pending = False      # the last render started or waits for a job
        self.job_ms = 0           # wall time of the last finished job
        self.raster_errors = 0    # worker batches not drawn whole (result < 0), counted
        self.heading_anchor = heading_anchor
        self.heading_step = heading_step
        self.route_width = 4.0
        self.track_width = 3.0
        # a second line over the route, drawn hollow (the route's colour with
        # the map's background inside): the way back onto a route, or the
        # straight line to a destination (c706.route.guide sets app.detour)
        self.extra = None
        self.show_position = True  # False: no position marker (a route preview)
        self._canvas = None
        self._ckey = None
        self._snap = None         # canvas + overlays, for pan frames
        self._last = None         # the last render's geometry (for panning)
        self.rot = 0              # the last render's map rotation, degrees (0 north up)
        self._pbx = 0             # view origin inside the snapshot
        self._pby = 0
        self._pbg = 0
        self.arrow_xy = None      # where the last render put the position (px)
        self._apos = (0, 0)
        self._styles = {}
        self._wrapped = {}
        self._origins = array("i", [0] * 64)
        # labels
        self.reserve = ()         # screen rectangles (x, y, w, h) labels keep clear of
        self.imperial = False     # peak heights in feet
        self._lab = None          # c706.maps.labels.Labeller, made on first use
        self._lrect = None        # label collection rectangle during _draw_tiles
        self.labels_placed = 0
        self.label_us = 0         # time of the last label pass (place + draw), us
        # stats of the last render
        self.tiles_drawn = 0
        self.features = 0
        self.reused = False
        self.stale = False        # the last render showed a canvas that no longer covers

    def set_packs(self, packs):
        self.cancel()
        self.packs = list(packs)
        self._ckey = None
        self._styles = {}

    def invalidate(self):
        """Force the next render to redraw the tiles (e.g. after a pack swap)."""
        self.cancel()
        self._ckey = None

    def cancel(self):
        """Drop the canvas job in progress (the worker stops at its next
        feature; poll() collects it). The shown canvas stays."""
        j = self._job
        self._job = None
        self.pending = False
        if j is not None and j.posted and self._mine():
            # (a batch another view posted since is not this view's to stop)
            self.c7.cancel()
            self._drain = True

    def _mine(self):
        """True when the worker's last batch is this view's."""
        return _owner.get(id(self.c7)) == self._wid

    def close(self):
        """Stop the worker job and wait for it (before packs are closed or
        the canvases freed)."""
        self.cancel()
        if self._drain:
            if self._mine():
                self.c7.wait(1000)
                self.c7.result()
            self._drain = False

    def release(self):
        """close(), then free the canvases: for a view that is not used again
        (the route preview's)."""
        self.close()
        for nm in ("_canvas", "_back", "_snap"):
            s = getattr(self, nm)
            setattr(self, nm, None)
            if s is not None and hasattr(s, "deinit"):
                s.deinit()
        self._ckey = None
        self._shown = (None, None)

    # -- helpers -----------------------------------------------------------

    def _style(self, pack, zoom, theme, layer=None):
        key = (id(pack), int(zoom * 4), theme, layer)
        st = self._styles.get(key)
        if st is None:
            if len(self._styles) > 24:
                self._styles = {}
            st = style.table(pack.classes, zoom, theme, layer)
            self._styles[key] = st
        return st

    def release_idle(self):
        """Give back the cache and directories of packs no view has met for
        RELEASE_RENDERS renders. Only between jobs, with the worker idle and
        last used by this view (or not at all): another view's canvas job,
        if any, starts again before it uses a payload (poll()). -> how many
        were released."""
        if self._job is not None or self._drain:
            return 0
        c7 = self.c7
        if c7 is not None and hasattr(c7, "busy"):
            if c7.busy():
                return 0
            o = _owner.get(id(c7))
            if o is not None and o != self._wid:
                return 0
        n = 0
        now = _renders[0]
        for p in self.packs:
            if getattr(p, "loaded", False) and now - getattr(p, "used", now) > RELEASE_RENDERS:
                p.release()
                n += 1
        if n:
            import gc
            gc.collect()           # the PSRAM buffers go with their objects
        return n

    def _ensure(self, pack):
        """Make a lazily opened pack's cache and directories; on
        MemoryError give back those of the packs this render has not met and
        try once more. -> False when it still does not fit (the pack is
        left out of this render)."""
        if getattr(pack, "loaded", True):
            return True
        try:
            pack.ensure()
            return True
        except MemoryError:
            pass
        for p in self.packs:
            if p is not pack and getattr(p, "loaded", False) and \
                    getattr(p, "used", 0) < _renders[0]:
                p.release()
        import gc
        gc.collect()
        try:
            pack.ensure()
            return True
        except MemoryError:
            self.packs_left_out += 1
            return False

    def _path(self, p):
        if p is None or isinstance(p, Path):
            return p
        k = id(p)
        e = self._wrapped.get(k)
        if e is None or e[0] is not p or e[1] != len(p):
            if len(self._wrapped) > 4:
                self._wrapped = {}
            e = (p, len(p), Path(p))
            self._wrapped[k] = e
        return e[2]

    # -- render ------------------------------------------------------------

    def render(self, surface, x, y, w, h, lat, lon, zoom, heading=None, track=None,
               route=None, theme="day", heading_up=True, pan_x=0, pan_y=0, labels=0,
               marks=None, pois=None, rot_tol=0, stale_ok=False):
        """rot_tol: keep the canvas's rotation when it is within this many
        degrees of the heading's (no tile decoded for a small turn).
        stale_ok: when the canvas no longer covers the view (moved beyond the
        margin, turned more than rot_tol, other labels) but has the same zoom,
        theme and size, show it anyway, shifted for the position and drawn
        with its own rotation, background where it has no pixels; .stale is
        then True and the caller renders again soon (decision
        261229-204911-100)."""
        self.stale = False
        forced = False            # the canvas's rotation is shown though it is off by more
        if zoom < MIN_ZOOM:
            zoom = MIN_ZOOM
        elif zoom > MAX_ZOOM:
            zoom = MAX_ZOOM
        rx, ry = proj.world(lat, lon)
        cx = rx + pan_x           # the view centre (at the anchor)
        cy = ry + pan_y
        k = proj.scale(zoom)
        if heading is None or not heading_up:
            hq = None
            c14 = 16384
            s14 = 0
            ax = x + w * 0.5
            ay = y + h * 0.5
        else:
            step = self.heading_step
            hq = int(math.floor(heading / step + 0.5)) * step % 360
            c14, s14 = self._rot_q14(hq)
            chq = self._canvas_rot(zoom, theme, w, h)
            if chq is not None and chq != hq:
                d = abs(hq - chq) % 360
                if d > 180:
                    d = 360 - d
                if d <= rot_tol:
                    hq = chq
                    c14, s14 = self._rot_q14(hq)
                elif stale_ok and not self.async_raster:
                    # (with the worker the canvas job decides what is shown)
                    # only when the canvas will be shown (near enough):
                    # otherwise render at the true rotation
                    cc, cs = self._rot_q14(chq)
                    sx, sy = self._canvas_shift(cx, cy, k, cc, cs)
                    if -w < sx < w and -h < sy < h:
                        hq = chq
                        c14 = cc
                        s14 = cs
                        forced = True
            ax = x + w * 0.5
            ay = y + h * self.heading_anchor
        m = self.margin
        bg = style.colour(theme, "background")
        self._sx = self._sy = 0
        route = self._path(route)
        track = self._path(track)
        if marks is not None and not len(marks):
            marks = None
        px = ax
        py = ay
        if pan_x or pan_y:
            # the position, pan_x / pan_y away from the centre
            fx, fy = self._to_screen(-pan_x * k, -pan_y * k, c14, s14)
            px = ax + fx
            py = ay + fy
        if pois is not None and not len(pois):
            pois = None
        lab = (labels, route, marks, px - ax, py - ay, pois) if labels > 0 else None
        self.pending = False
        if m > 0 and self.async_raster:
            shown = self._render_async(surface, x, y, w, h, ax, ay, cx, cy, zoom, k, hq, c14,
                                       s14, theme, bg, lab)
            if shown is not None:
                # the previous canvas is shown while the worker draws the
                # current one: overlays follow its zoom and rotation
                zoom, k, hq, c14, s14 = shown
                px = ax
                py = ay
                if pan_x or pan_y:
                    fx, fy = self._to_screen(-pan_x * k, -pan_y * k, c14, s14)
                    px = ax + fx
                    py = ay + fy
        elif m > 0:
            self._render_canvas(surface, x, y, w, h, ax, ay, cx, cy, zoom, k, hq, c14, s14,
                                theme, bg, lab, stale_ok)
            if forced:
                self.stale = True
        else:
            self.reused = False
            surface.set_clip(x, y, w, h)
            surface.fill_rect(x, y, w, h, bg)
            self._tiles_and_labels(surface, x, y, w, h, ax, ay, cx, cy, zoom, k, c14, s14,
                                   theme, lab, x, y)
        surface.set_clip(x, y, w, h)
        box = self._world_box(x, y, w, h, ax, ay, cx, cy, k, c14, s14, 8)
        if route is not None and len(route) >= 2:
            self._draw_path(surface, route, zoom, k, box, ax, ay, cx, cy, c14, s14,
                            style.colour(theme, "route"), self.route_width)
        self._draw_extra(surface, zoom, k, box, ax, ay, cx, cy, c14, s14, theme, bg)
        if track is not None and len(track) >= 2:
            self._draw_path(surface, track, zoom, k, box, ax, ay, cx, cy, c14, s14,
                            style.colour(theme, "track_line"), self.track_width)
        if marks is not None:
            self._draw_marks(surface, marks, box, ax, ay, cx, cy, k, c14, s14, theme)
        if self.show_position:
            self._arrow(surface, px, py, heading, hq or 0, theme)
        self._apos = (px - x, py - y)     # the arrow as drawn, view coordinates
        self.rot = hq or 0
        self.arrow_xy = (int(math.floor(px + 0.5)), int(math.floor(py + 0.5)))
        surface.clear_clip()
        self._last = (x, y, w, h, ax, ay, rx, ry, zoom, k, c14, s14, heading, hq, theme,
                      track, route, bg, marks)
        return self.tiles_drawn

    @staticmethod
    def _to_screen(dx, dy, c14, s14):
        """A world offset already scaled to px, turned like the map."""
        return (c14 * dx - s14 * dy) / 16384.0, (s14 * dx + c14 * dy) / 16384.0

    # -- panning -------------------------------------------------------------

    def screen_to_world(self, ddx, ddy):
        """(pan_x, pan_y) change, in Z21 units, for content dragged ddx / ddy px
        on the screen at the last render's zoom and rotation (the view centre
        moves the other way)."""
        last = self._last
        if last is None:
            return 0, 0
        k = last[9]
        c = last[10] / 16384.0
        s = last[11] / 16384.0
        ux = -ddx
        uy = -ddy
        # inverse of the map rotation (R^T), then px -> Z21 units
        wx = (c * ux + s * uy) / k
        wy = (-s * ux + c * uy) / k
        return int(math.floor(wx + 0.5)), int(math.floor(wy + 0.5))

    def world_at(self, sx, sy, pan_x=0, pan_y=0):
        """World (x, y) under the screen point (sx, sy) of the last render
        (pan_x / pan_y as given to it), or None before the first one."""
        last = self._last
        if last is None:
            return None
        dx, dy = self.screen_to_world(sx - last[4], sy - last[5])
        return int(last[6] + pan_x - dx), int(last[7] + pan_y - dy)

    def begin_pan(self):
        """Compose the last render (tiles from the canvas, route, track, arrow)
        into the pan snapshot; True when pan frames can follow (a canvas is
        needed: canvas_margin > 0 and one render done)."""
        last = self._last
        # the canvas the last render showed (with the worker the shown one may
        # have been replaced since)
        cv, ck = self._shown
        if last is None or cv is None or ck is None:
            return False
        (x, y, w, h, ax, ay, rx, ry, zoom, k, c14, s14, heading, hq, theme, track, route, bg,
         marks) = last
        m = self.margin
        cw = cv.width
        ch = cv.height
        sn = self._snap
        if sn is None or sn.width != cw or sn.height != ch:
            self._snap = None
            if sn is not None and hasattr(sn, "deinit"):
                sn.deinit()          # free the old pixels before the new ones
            sn = self._snap = self.gfx.Surface(cw, ch)
        sn.clear_clip()
        sn.blit(cv, 0, 0)
        # the canvas was drawn with its own centre at the canvas anchor
        c0x = ck[1]
        c0y = ck[2]
        cax = ax - x + m
        cay = ay - y + m
        sn.set_clip(0, 0, cw, ch)
        box = self._world_box(0, 0, cw, ch, cax, cay, c0x, c0y, k, c14, s14, 8)
        route = self._path(route)
        track = self._path(track)
        if route is not None and len(route) >= 2:
            self._draw_path(sn, route, zoom, k, box, cax, cay, c0x, c0y, c14, s14,
                            style.colour(theme, "route"), self.route_width)
        self._draw_extra(sn, zoom, k, box, cax, cay, c0x, c0y, c14, s14, theme, bg)
        if track is not None and len(track) >= 2:
            self._draw_path(sn, track, zoom, k, box, cax, cay, c0x, c0y, c14, s14,
                            style.colour(theme, "track_line"), self.track_width)
        if marks is not None:
            self._draw_marks(sn, marks, box, cax, cay, c0x, c0y, k, c14, s14, theme)
        # the arrow where the last render drew it (the canvas was shown moved
        # by whole pixels, the arrow at its exact position)
        self._pbx = m + self._sx
        self._pby = m + self._sy
        ap = self._apos
        self._arrow(sn, ap[0] + self._pbx, ap[1] + self._pby, heading, hq or 0, theme)
        sn.clear_clip()
        self._pbg = bg
        return True

    def pan_frame(self, surface, ddx, ddy):
        """The view of the last render with its content moved ddx / ddy px,
        from the snapshot of begin_pan(); what the snapshot does not cover is
        background. Integers only (no allocation)."""
        last = self._last
        sn = self._snap
        x = last[0]
        y = last[1]
        w = last[2]
        h = last[3]
        surface.set_clip(x, y, w, h)
        self._blit_part(surface, sn, x, y, w, h, self._pbx - ddx, self._pby - ddy, self._pbg)
        surface.clear_clip()

    @staticmethod
    def _blit_part(surface, src, x, y, w, h, sx, sy, bg):
        """Copy src from (sx, sy) to the view (x, y, w, h); what src does not
        cover (sx, sy may lie outside it) is bg. Integers only."""
        cw = src.width
        ch = src.height
        if sx < 0:
            surface.fill_rect(x, y, -sx, h, bg)
        if sx + w > cw:
            surface.fill_rect(x + cw - sx, y, sx + w - cw, h, bg)
        if sy < 0:
            surface.fill_rect(x, y, w, -sy, bg)
        if sy + h > ch:
            surface.fill_rect(x, y + ch - sy, w, sy + h - ch, bg)
        surface.blit(src, x, y, sx, sy, w, h)

    def pan_exposed(self, ddx, ddy):
        """True when a pan frame at this offset shows background beyond the
        snapshot (a fresh render would show more map)."""
        sn = self._snap
        if sn is None or self._last is None:
            return False
        sx = self._pbx - ddx
        sy = self._pby - ddy
        return sx < 0 or sy < 0 or sx + self._last[2] > sn.width or \
            sy + self._last[3] > sn.height

    @staticmethod
    def _rot_q14(hq):
        """(cos, sin) in Q14 of the map rotation for heading hq (degrees)."""
        a = -hq * math.pi / 180.0
        return (int(math.floor(math.cos(a) * 16384 + 0.5)),
                int(math.floor(math.sin(a) * 16384 + 0.5)))

    def _canvas_shift(self, cx, cy, k, c14, s14):
        """Screen offset (px) of view centre (cx, cy) from the canvas's centre."""
        ck = self._ckey
        dx = (cx - ck[1]) * k
        dy = (cy - ck[2]) * k
        return (int(math.floor((c14 * dx - s14 * dy) / 16384.0 + 0.5)),
                int(math.floor((s14 * dx + c14 * dy) / 16384.0 + 0.5)))

    def _canvas_rot(self, zoom, theme, w, h):
        """Rotation of the retained canvas when it was drawn heading up for
        this zoom, theme and view size; else None."""
        ck = self._ckey
        if ck is None:
            return None
        key = ck[0]
        if key[0] != int(zoom * 64) or key[2] != theme or key[3] != w or key[4] != h or \
                key[7] != len(self.packs):
            return None
        return key[1]

    def _render_canvas(self, surface, x, y, w, h, ax, ay, cx, cy, zoom, k, hq, c14, s14,
                       theme, bg, lab=None, stale_ok=False):
        m = self.margin
        cw = w + 2 * m
        ch = h + 2 * m
        cv = self._canvas
        if cv is None or cv.width != cw or cv.height != ch:
            cv = self._canvas = self.gfx.Surface(cw, ch)
            self._ckey = None
        key = self._canvas_key(zoom, hq, theme, w, h, ax - x, ay - y, lab)
        ok = False
        stale = False
        sx = sy = 0
        ck = self._ckey
        if ck is not None and (ck[0] == key or (stale_ok and ck[0][:8] == key[:8])):
            sx, sy = self._canvas_shift(cx, cy, k, c14, s14)
            ok = ck[0] == key and -m < sx < m and -m < sy < m
            if not ok and stale_ok and -w < sx < w and -h < sy < h:
                # not covering, but near enough to show until the next render
                ok = stale = True
        if not ok:
            cv.clear_clip()
            cv.fill(bg)
            self._tiles_and_labels(cv, 0, 0, cw, ch, ax - x + m, ay - y + m, cx, cy, zoom, k,
                                   c14, s14, theme, lab, x - m, y - m)
            self._ckey = (key, cx, cy, zoom, hq)
            sx = sy = 0
        self.reused = ok
        self.stale = stale
        self._sx = sx
        self._sy = sy
        self._shown = (cv, self._ckey)
        surface.set_clip(x, y, w, h)
        if stale:
            self._blit_part(surface, cv, x, y, w, h, m + sx, m + sy, bg)
        else:
            surface.blit(cv, x, y, m + sx, m + sy, w, h)

    def _canvas_key(self, zoom, hq, theme, w, h, axo, ayo, lab):
        key = (int(zoom * 64), hq, theme, w, h, axo, ayo, len(self.packs))
        if lab is not None:
            # labels avoid the route and depend on the marks and units
            key = key + (lab[0], id(lab[1]), id(lab[2]), id(lab[5]), self.imperial,
                         self.reserve)
        return key

    # -- the canvas on the raster worker (decision 261230-003452-106) -------------

    def _render_async(self, surface, x, y, w, h, ax, ay, cx, cy, zoom, k, hq, c14, s14,
                      theme, bg, lab):
        """Show the canvas for this view, or start (keep) the worker job that
        draws it and show the previous canvas meanwhile. Returns None when the
        view's own geometry is shown, else (zoom, k, hq, c14, s14) of the
        previous canvas shown (moved for the position; background where it
        has no pixels)."""
        m = self.margin
        cw = w + 2 * m
        ch = h + 2 * m
        key = self._canvas_key(zoom, hq, theme, w, h, ax - x, ay - y, lab)
        surface.set_clip(x, y, w, h)
        self.reused = False
        self._shown = (None, None)
        if self._covers(self._ckey, key, cx, cy, k, c14, s14, m):
            self.cancel()
            self._show(surface, x, y, w, h, cx, cy, k, c14, s14, bg)
            self.reused = True
            return None
        j = self._job
        if j is None or not self._covers(j.ckey, key, cx, cy, k, c14, s14, m):
            self.cancel()
            geo = (cw, ch, ax - x + m, ay - y + m, cx, cy, zoom, k, c14, s14, theme, x - m,
                   y - m)
            self._job = _Job((key, cx, cy, zoom, hq), geo, bg, lab)
        if self.poll():
            # done at once (an idle worker and a cheap view)
            self._show(surface, x, y, w, h, cx, cy, k, c14, s14, bg)
            return None
        self.pending = True
        self.stale = True
        ck = self._ckey
        cv = self._canvas
        if ck is not None and cv is not None and cv.width == cw and cv.height == ch:
            fk = ck[0]
            # any zoom, rotation or theme: better than an empty map for the
            # few hundred ms until the job is done
            if fk[3] == w and fk[4] == h and fk[5] == ax - x and fk[6] == ay - y and \
                    fk[7] == len(self.packs):
                fz = ck[3]
                fhq = ck[4]
                if fhq is None:
                    fc = 16384
                    fs = 0
                else:
                    fc, fs = self._rot_q14(fhq)
                fkk = proj.scale(fz)
                sx, sy = self._canvas_shift(cx, cy, fkk, fc, fs)
                if -w < sx < w and -h < sy < h:
                    self._sx = sx
                    self._sy = sy
                    self._blit_part(surface, cv, x, y, w, h, m + sx, m + sy, bg)
                    self._shown = (cv, ck)
                    return (fz, fkk, fhq, fc, fs)
        surface.fill_rect(x, y, w, h, bg)
        return None

    def _covers(self, ck, key, cx, cy, k, c14, s14, m):
        """True when the canvas of ck (a _ckey) shows this view whole."""
        if ck is None or ck[0] != key:
            return False
        dx = (cx - ck[1]) * k
        dy = (cy - ck[2]) * k
        sx = int(math.floor((c14 * dx - s14 * dy) / 16384.0 + 0.5))
        sy = int(math.floor((s14 * dx + c14 * dy) / 16384.0 + 0.5))
        return -m < sx < m and -m < sy < m

    def _show(self, surface, x, y, w, h, cx, cy, k, c14, s14, bg):
        m = self.margin
        sx, sy = self._canvas_shift(cx, cy, k, c14, s14)
        self._sx = sx
        self._sy = sy
        self._shown = (self._canvas, self._ckey)
        surface.blit(self._canvas, x, y, m + sx, m + sy, w, h)

    def poll(self):
        """Advance the canvas job by one step: post the next batch to the
        worker; read the posted batch's labels (on this core, while the
        worker draws it); collect the worker's batch and fetch the next; or,
        all drawn, run the label pass and make the new canvas the shown one.
        Returns True when that happened (render again to show it). The steps
        that take time on this core (tile reads, label collection, the label
        pass) come in separate calls, so a UI pass runs between them. A batch
        the worker did not draw whole (a result below 0 that cancel() did not
        ask for) starts the canvas again, once (_job_redo). While another
        view's batch is on the worker nothing is fetched (the worker reads
        that batch's payloads from the tile cache both views share): the job
        waits. Call it every UI pass."""
        c7 = self.c7
        mine = self._mine()
        if self._drain:
            if mine:
                if c7.busy():
                    return False
                c7.result()
            self._drain = False
        j = self._job
        if j is None:
            return False
        if j.gen is not None and not mine:
            # another view has used the worker, and so the tile cache, since
            # this job's last batch: the payloads it still holds (the labels
            # to collect) may be overwritten. The canvas is started again.
            self._job_restart(j)
        try:
            while True:
                lc = j.lcollect
                if lc is not None:
                    # labels of the batch on the worker: their payloads stay
                    # valid until the next fetch, which waits for this
                    j.lcollect = None
                    g = j.geo
                    self._lab.collect(lc[0], lc[1], lc[2], lc[3], lc[4], g[8], g[9], g[6],
                                      j.lrect)
                    return False
                if j.posted:
                    if c7.busy():
                        return False
                    rc = c7.result()
                    j.posted = False
                    if rc is not None and rc > 0:
                        j.nfeat += rc
                    elif rc is not None and rc < 0:
                        # not asked for (cancel() drops the job): a malformed
                        # payload, or the worker stopped by a memory release
                        j.errs += 1
                        self.raster_errors += 1
                if c7.busy():
                    # another view's batch: wait for it before any tile is
                    # fetched (finding c-2: the fetch wrote into the cache the
                    # worker read from, and post() then answered EBUSY)
                    return False
                if j.gen is None:
                    self._job_begin(j)
                b = None
                try:
                    b = next(j.gen)
                except StopIteration:
                    pass
                if b is None:
                    if j.errs and not j.redone:
                        self._job_redo(j)
                        continue
                    break
                pi, pack, tiles, org, st, sc, lab = b
                g = j.geo
                c7.post(self._back, tiles, org, st, sc, g[8], g[9], j.bg if j.first else -1)
                _owner[id(c7)] = self._wid
                j.first = False
                j.posted = True
                j.ntiles += len(tiles)
                if lab and j.lrect is not None and getattr(pack, "flags_labels", False):
                    # next call: read the labels on this core while the worker
                    # draws the same tiles (origins copied: the array is reused)
                    j.lcollect = (pi, pack, tiles, org[:2 * len(tiles)], sc)
                return False
        except Exception:
            # the job is dropped like any other: a batch still on the worker
            # is cancelled and drained before the next render fetches tiles
            # (external review 261230 finding 12b)
            self.cancel()
            raise
        self._job_end(j)
        return True

    def _job_begin(self, j):
        g = j.geo
        cw = g[0]
        ch = g[1]
        bk = self._back
        if bk is None or bk.width != cw or bk.height != ch:
            self._back = None
            if bk is not None and hasattr(bk, "deinit"):
                bk.deinit()
            bk = self._back = self.gfx.Surface(cw, ch)
        bk.clear_clip()
        j.lrect = self._label_begin(j.lab, 0, 0, cw, ch)
        j.gen = self._batches(bk, 0, 0, cw, ch, g[2], g[3], g[4], g[5], g[6], g[7], g[8],
                              g[9], g[10])

    def _job_restart(self, j):
        """Draw the job's canvas from its first batch again."""
        j.errs = 0
        j.gen = None
        j.first = True
        j.posted = False
        j.ntiles = 0
        j.nfeat = 0
        j.lcollect = None

    def _job_redo(self, j):
        """A batch was not drawn whole: draw the canvas again, once, with the
        tile cache emptied (its payloads are read again); a second failure
        keeps what was drawn, as the synchronous path does."""
        self._job_restart(j)
        j.redone = True
        for p in self.packs:
            f = getattr(p, "drop_cache", None)
            if f is not None:
                f()

    def _job_end(self, j):
        g = j.geo
        bk = self._back
        if j.first:
            bk.clear_clip()
            bk.fill(j.bg)         # no tiles in the view
        self.tiles_drawn = j.ntiles
        self.features = j.nfeat
        self._lrect = None
        if j.lab is not None:
            self._label_end(bk, 0, 0, g[0], g[1], g[2], g[3], g[4], g[5], g[6], g[7], g[8],
                            g[9], g[10], j.lab, g[11], g[12])
        else:
            self.labels_placed = 0
        bk.clear_clip()
        self._back = self._canvas
        self._canvas = bk
        self._ckey = j.ckey
        self._job = None
        self.pending = False
        self.job_ms = _ticks_diff_us(_ticks_us(), j.t0) // 1000
        self.release_idle()

    def _world_box(self, x, y, w, h, ax, ay, cx, cy, k, c14, s14, pad):
        """World bounding box (Z21 units) of the view rectangle grown by pad px."""
        c = c14 / 16384.0
        s = s14 / 16384.0
        xs = []
        ys = []
        for px, py in ((x - pad, y - pad), (x + w + pad, y - pad), (x - pad, y + h + pad),
                       (x + w + pad, y + h + pad)):
            dx = px - ax
            dy = py - ay
            # inverse rotation R^T
            xs.append((c * dx + s * dy) / k)
            ys.append((-s * dx + c * dy) / k)
        return (cx + int(math.floor(min(xs))), cy + int(math.floor(min(ys))),
                cx + int(math.ceil(max(xs))), cy + int(math.ceil(max(ys))))

    def _tiles_and_labels(self, surf, x, y, w, h, ax, ay, cx, cy, zoom, k, c14, s14, theme,
                          lab, ox, oy):
        """Tiles, then (lab not None) the label pass into the same surface.
        (ox, oy): the screen position of the surface's (0, 0); the labels
        must lie in the view (the surface less the canvas margin)."""
        self._lrect = self._label_begin(lab, x, y, w, h)
        self._draw_tiles(surf, x, y, w, h, ax, ay, cx, cy, zoom, k, c14, s14, theme)
        self._lrect = None
        if lab is not None:
            self._label_end(surf, x, y, w, h, ax, ay, cx, cy, zoom, k, c14, s14, theme, lab, ox,
                            oy)

    def _label_begin(self, lab, x, y, w, h):
        """Start a label pass; the rectangle labels are collected in (None:
        no labels)."""
        self.labels_placed = 0
        if lab is None:
            return None
        m = self.margin
        lb = self._lab
        if lb is None:
            from c706.maps.labels import Labeller
            lb = self._lab = Labeller(self.c7)
        lb.imperial = self.imperial
        lb.begin()
        return (x + m, y + m, x + w - m, y + h - m)

    def _label_end(self, surf, x, y, w, h, ax, ay, cx, cy, zoom, k, c14, s14, theme, lab, ox,
                   oy):
        """Place the labels collected since _label_begin and draw them."""
        m = self.margin
        vx0 = x + m
        vy0 = y + m
        vx1 = x + w - m
        vy1 = y + h - m
        lb = self._lab
        t0 = _ticks_us()
        cap, route, marks, apx, apy, pois = lab
        reserved = []
        for r in self.reserve:
            reserved.append((r[0] - ox, r[1] - oy, r[0] - ox + r[2], r[1] - oy + r[3]))
        # the position arrow
        px = int(ax + apx)
        py = int(ay + apy)
        reserved.append((px - 16, py - 16, px + 17, py + 17))
        # the route line (labels stay clear of it, it is drawn over them)
        mask = lb.mask
        if route is not None and len(route) >= 2:
            if mask is None or mask.w != surf.width or mask.h != surf.height:
                from c706.maps.labels import RouteMask
                mask = lb.mask = RouteMask(surf.width, surf.height)
            mask.clear()
            self._mask_path(mask, route, zoom, k, x, y, w, h, ax, ay, cx, cy, c14, s14)
            lb.mask = mask
        elif mask is not None:
            mask.clear()
        if marks is not None:
            box = self._world_box(vx0, vy0, vx1 - vx0, vy1 - vy0, ax, ay, cx, cy, k, c14, s14,
                                  DISC_R)
            pts = []
            for i, sx, sy in self._mark_points(marks, box, ax, ay, cx, cy, k, c14, s14):
                reserved.append((sx - DISC_R - 1, sy - DISC_R - 1, sx + DISC_R + 2,
                                 sy + DISC_R + 2))
                pts.append((sx, sy, -1 - i, marks.names[i]))
            lb.add_marks(pts)
        if pois is not None:
            box = self._world_box(vx0, vy0, vx1 - vx0, vy1 - vy0, ax, ay, cx, cy, k, c14, s14,
                                  DISC_R)
            pts = []
            for i, sx, sy in self._mark_points(pois, box, ax, ay, cx, cy, k, c14, s14):
                pts.append((sx, sy, -1000 - i, pois.names[i], pois.kind[i]))
            lb.add_pois(pts)
        placed = lb.place((vx0, vy0, vx1, vy1), reserved, cap)
        surf.set_clip(vx0, vy0, vx1 - vx0, vy1 - vy0)
        lb.draw(surf, placed, theme)
        surf.clear_clip()
        self.labels_placed = len(placed)
        self.label_us = _ticks_diff_us(_ticks_us(), t0)

    def _mask_path(self, mask, path, zoom, k, x, y, w, h, ax, ay, cx, cy, c14, s14):
        box = self._world_box(x, y, w, h, ax, ay, cx, cy, k, c14, s14, 8)
        t, ranges = path.ranges(zoom, box[0], box[1], box[2], box[3])
        c = c14 / 16384.0 * k
        s = s14 / 16384.0 * k
        r = self.route_width * 0.5 + ROUTE_PAD
        for start, count in ranges:
            for arr, first, cnt in t.pts.pieces(start, count):
                j = 2 * first
                dx = arr[j] - cx
                dy = arr[j + 1] - cy
                lx = ax + c * dx - s * dy
                ly = ay + s * dx + c * dy
                for i in range(1, cnt):
                    j += 2
                    dx = arr[j] - cx
                    dy = arr[j + 1] - cy
                    nx = ax + c * dx - s * dy
                    ny = ay + s * dx + c * dy
                    mask.segment(lx, ly, nx, ny, r)
                    lx = nx
                    ly = ny

    def _mark_points(self, marks, box, ax, ay, cx, cy, k, c14, s14):
        """[(index, x, y)] of the marks inside the world box, in px."""
        out = []
        c = c14 / 16384.0 * k
        s = s14 / 16384.0 * k
        mx = marks.x
        my = marks.y
        for i in range(len(mx)):
            wx = mx[i]
            wy = my[i]
            if wx < box[0] or wx > box[2] or wy < box[1] or wy > box[3]:
                continue
            dx = wx - cx
            dy = wy - cy
            out.append((i, int(math.floor(ax + c * dx - s * dy + 0.5)),
                        int(math.floor(ay + s * dx + c * dy + 0.5))))
        return out

    def _draw_marks(self, surf, marks, box, ax, ay, cx, cy, k, c14, s14, theme):
        """Route waypoints: a disc in the route colour with a white edge and
        its symbol, over the route line."""
        from c706.maps.labels import _icons, mark_icon
        pts = self._mark_points(marks, box, ax, ay, cx, cy, k, c14, s14)
        if not pts:
            return
        lb = self._lab
        if lb is None:
            from c706.maps.labels import Labeller
            lb = self._lab = Labeller(self.c7)
        f, codes = _icons(lb._font)
        fill = style.colour(theme, "route")
        edge = style.colour(theme, "poi_symbol")
        for i, sx, sy in pts:
            surf.circle(sx, sy, DISC_R + 1, edge, True)
            surf.circle(sx, sy, DISC_R - 1, fill, True)
            surf.text(f, codes[mark_icon(marks.kind[i])], sx - 7, sy - 7, edge)

    def _draw_tiles(self, surf, x, y, w, h, ax, ay, cx, cy, zoom, k, c14, s14, theme):
        ntiles = 0
        nfeat = 0
        for b in self._batches(surf, x, y, w, h, ax, ay, cx, cy, zoom, k, c14, s14, theme):
            pi, pack, tiles, org, st, scale_q16, lab = b
            nfeat += self._flush(surf, tiles, org, st, scale_q16, c14, s14)
            ntiles += len(tiles)
            if lab and self._lrect is not None and getattr(pack, "flags_labels", False):
                self._lab.collect(pi, pack, tiles, org, scale_q16, c14, s14, zoom, self._lrect)
        self.tiles_drawn = ntiles
        self.features = nfeat
        if self._job is None:
            self.release_idle()

    def _batches(self, surf, x, y, w, h, ax, ay, cx, cy, zoom, k, c14, s14, theme):
        """Generator of the view's tile batches, fetched from the packs:
        (pack index, pack, payloads, origins, style, scale_q16, labels: the
        batch's labels are to be collected). The payloads stay valid until
        the next batch is asked for (Pack.fetch), and origins is reused: use
        both before that.

        Several packs in the view (neighbouring countries, decision
        261230-230000-191): the area classes of every pack first, in pack
        order, then every other class, so one pack's sea, water or wood
        never covers another's roads, piers or coast; labels come with the
        second pass. One pack: one pass, as before."""
        surf.set_clip(x, y, w, h)
        box = self._world_box(x, y, w, h, ax, ay, cx, cy, k, c14, s14, 2)
        c = c14 / 16384.0
        s = s14 / 16384.0
        _renders[0] += 1
        meet = []
        pi = -1
        for pack in self.packs:
            pi += 1
            b = pack.bounds
            # skip packs whose bounds miss the view entirely
            px0, py0 = proj.world(b[3], b[0])
            px1, py1 = proj.world(b[1], b[2])
            if px1 < box[0] or px0 > box[2] or py1 < box[1] or py0 > box[3]:
                continue
            li = pack.level_for(zoom)
            if li < 0:
                continue
            lev = pack.levels[li]
            sh = 29 - lev.zoom
            sea = getattr(pack, "sea", None)
            if sea is not None:
                lx0, ly0, lx1, ly1 = pack.tile_range(li)
            else:
                lx0, ly0, lx1, ly1 = lev.x0, lev.y0, lev.x1, lev.y1
            tx0 = max(box[0] >> sh, lx0)
            tx1 = min(box[2] >> sh, lx1)
            ty0 = max(box[1] >> sh, ly0)
            ty1 = min(box[3] >> sh, ly1)
            if tx1 < tx0 or ty1 < ty0:
                continue
            pack.used = _renders[0]
            meet.append((pi, pack, li, sh, sea, tx0, tx1, ty0, ty1))
        layers = ("areas", "lines") if len(meet) > 1 else (None,)
        for layer in layers:
            for m in meet:
                for bt in self._pack_batches(m, layer, box, ax, ay, cx, cy, zoom, k, c, s,
                                             theme):
                    yield bt

    def _pack_batches(self, m, layer, box, ax, ay, cx, cy, zoom, k, c, s, theme):
        """The batches of one pack for _batches (layer None, "areas" or "lines")."""
        pi, pack, li, sh, sea, tx0, tx1, ty0, ty1 = m
        if not self._ensure(pack):
            return
        if layer == "lines":
            sea = None             # all-sea tiles hold the sea only: the area pass drew them
        scale_q16 = int(math.floor(16.0 * (1 << sh) * k + 0.5))
        st = self._style(pack, zoom, theme, layer)
        lab = layer != "areas"
        org = self._origins
        coords = []
        for ty in range(ty0, ty1 + 1):
            for tx in range(tx0, tx1 + 1):
                coords.append((tx, ty))
        # Morton order = the pack's payload order, so successive batches
        # also read forward
        if len(coords) > 32:
            coords.sort(key=_morton_key)
        # batches of at most MAXTILES; Pack.fetch reads each batch's
        # misses in file order and may hand back fewer (cache budget)
        i = 0
        while i < len(coords):
            got = []
            n = pack.fetch(li, coords[i:i + 32], got)
            tiles = []
            j = 0
            while j < n:
                data = got[j]
                if data is None and sea is not None:
                    # sea areas: tiles left out under an all-sea parent
                    tx, ty = coords[i + j]
                    if pack.is_sea(li, tx, ty):
                        data = sea
                if data is not None:
                    tx, ty = coords[i + j]
                    dx = ((tx << sh) - cx) * k
                    dy = ((ty << sh) - cy) * k
                    o = 2 * len(tiles)
                    org[o] = int(math.floor((ax + c * dx - s * dy) * 256 + 0.5))
                    org[o + 1] = int(math.floor((ay + s * dx + c * dy) * 256 + 0.5))
                    tiles.append(data)
                j += 1
            if tiles:
                yield (pi, pack, tiles, org, st, scale_q16, lab)
            i += n

    def _flush(self, surf, tiles, org, st, scale_q16, c14, s14):
        rc = self.c7.render_tiles(surf, tiles, org, st, scale_q16, c14, s14)
        return rc if rc > 0 else 0

    def _draw_extra(self, surf, zoom, k, box, ax, ay, cx, cy, c14, s14, theme, bg):
        """self.extra as a hollow line: the route's colour, the background
        inside."""
        p = self.extra
        if p is None or len(p) < 2:
            return
        w = self.route_width + 2.0
        self._draw_path(surf, p, zoom, k, box, ax, ay, cx, cy, c14, s14,
                        style.colour(theme, "route"), w)
        self._draw_path(surf, p, zoom, k, box, ax, ay, cx, cy, c14, s14, bg, w - 3.5)

    def _draw_path(self, surf, path, zoom, k, box, ax, ay, cx, cy, c14, s14, col, width):
        pad = int(width / k) + 1
        t, ranges = path.ranges(zoom, box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad)
        if not ranges:
            return
        kq = int(math.floor(k * 16777216 + 0.5))
        ox8 = int(math.floor(ax * 256 + 0.5))
        oy8 = int(math.floor(ay * 256 + 0.5))
        w8 = int(width * 256)
        for start, count in ranges:
            for arr, first, cnt in t.pts.pieces(start, count):
                self.c7.polyline(surf, arr, first, cnt, cx, cy, ox8, oy8, kq, c14, s14,
                                 col, w8)

    def _arrow(self, surf, ax, ay, heading, map_rot, theme):
        fill = style.colour(theme, "arrow")
        edge = style.colour(theme, "arrow_edge")
        ix = int(math.floor(ax + 0.5))
        iy = int(math.floor(ay + 0.5))
        if heading is None:
            surf.circle(ix, iy, 8, edge, True)
            surf.circle(ix, iy, 6, fill, True)
            return
        # arrow along the heading, less what the map rotation already turned
        a = (heading - map_rot) * math.pi / 180.0
        c = math.cos(a)
        s = math.sin(a)
        pts = ((0, -13), (9, 10), (0, 5), (-9, 10))
        xy = array("h", [0] * 8)
        i = 0
        for px, py in pts:
            xy[2 * i] = int(math.floor(ax + c * px - s * py + 0.5))
            xy[2 * i + 1] = int(math.floor(ay + s * px + c * py + 0.5))
            i += 1
        surf.fill_poly(xy, fill)
        surf.polyline(xy, edge, 2, True)
