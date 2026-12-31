# SPDX-License-Identifier: GPL-3.0-or-later
"""Map page: the map (c706.maps.view.MapView) with up to four fields below.

The ridden track is app.track (an overlay.Path the app appends to);
app.route is a Path too once routes land. The OpenStreetMap attribution
(ODbL) is not drawn on the map: it is a row of the page menu, in Menu >
About and on the web app's Device tab (decision 261229-150617-64).

North indicator (decision 261229-150617-65): a COMPASS_D px disc in the
map's bottom-right corner, clear of the radar strip on either side, with an
upright "N" and a red pointer from its rim towards north. It shows in both
orientations whenever map tiles are drawn: heading up the pointer turns with
the map (MapView.rot, the rotation of the last render, so the pointer always
matches the map drawn under it); north up it points straight up. It is
drawn with the zoom buttons, so it costs nothing beyond the map's own
redraw (the map turns again only when the heading moved 5 degrees) and pan
frames redraw it from cached points. A tap on it switches Heading up /
North up, with a short banner; the choice is saved to the page like the
page menu's "Map orientation".

The map is redrawn at most once a second, and only when the position moved
by a few pixels at the current zoom, the heading turned, the zoom changed or
the theme changed. Zoom: the + / - buttons on the map (touch), or "Zoom
mode" in the page menu (B), where D zooms in, E zooms out and A, B or C
leave (it also ends 8 s after the last zoom; a remote's page button leaves it
and changes the page). The buttons (60 px, 8 px apart) and a scale bar show
only over map tiles. Below 3 km/h the last heading is kept, so a heading-up
map does not spin at a standstill. The MapView keeps a tile canvas
CANVAS_MARGIN px larger than the view and reuses it while the view moves
less than that (performance review H3).

Back on the page (decision 261229-204911-100): the MapView, its canvas and
tile cache stay while other pages show, and the first render after enter()
shows the canvas at once: kept as it is for a turn of up to ROT_TOL degrees,
otherwise (moved beyond the margin, turned further, other labels) shifted for
the position with its own rotation (MapView.stale, self.stale); the page is
then `animating` and the next pass renders the current map, once no finger is
down. A stale map is not panned.

Panning (decision 261228-235951-45): dragging the map moves it with the
finger. During the drag a frame is a copy of a snapshot of the last render
(MapView.begin_pan / pan_frame) plus the buttons, scale and north indicator; the
map is rendered properly on release, or when the finger rests PAN_SETTLE_MS
with background showing. The pan is kept as an offset in map units (pan_x,
pan_y), so it survives zoom changes and works the same heading-up and
north-up. A quick flick (released within PAN_FLICK_MS) is still the page
swipe. While panned a re-centre button shows at the top left; the map
re-centres by itself RECENTRE_RIDE_MS after the last touch while a ride is
on (RECENTRE_IDLE_MS otherwise) and when the page is left. Panning, like the
zoom buttons, stays live under the touch lock with touch_ride "map".

Labels (decisions 261229-172445-71 and -72; docs/design/map-labels.md):
street, place, water and peak names and the cycling POIs from packs built
with labels, at most 8 per map ("labels": "few" on the page: 4, "off":
none; the page menu's "Map labels"), drawn into the MapView's tile canvas
under the route, clear of the buttons, the scale bar and the north
indicator (MapView.reserve). The loaded route's waypoints (app.route_marks)
are symbols over the route with their names as labels; the rider's own POIs
(app.user_pois, c706.maps.userpois) are labels with a symbol.
"""

import math
from array import array

from c706 import compat
from c706 import config
from c706 import input as I
from c706.ui import draw, layouts
from c706.ui.radar import W as RADAR_W
from c706.ui.pages.base import Page, bars_item
from c706.ui.pages.data import make_cell, uncover_cells, uniform_rows

MAP_MIN_MS = 1000
HEAD_ARROW_DEG = 20       # north-up: a turn of this much redraws for the position arrow
ZOOM_MODE_MS = 8000
BTN = 60               # zoom buttons (review M5: >= 60 px for gloves)
BTN_GAP = 8            # between the buttons' hit boxes
CANVAS_MARGIN = 48     # MapView reuses its tile canvas while the view moves less
                       # than this (performance review H3); 456 KB of PSRAM
HEADING_MIN_MS = 0.8333   # below 3 km/h the last heading is kept (review L6)
SCALE_MAX_PX = 96
PAN_FLICK_MS = 200     # a stroke released this soon after touch-down is a page swipe
PAN_SETTLE_MS = 250    # finger resting this long with background showing: render there
RECENTRE_RIDE_MS = 20000   # back to the position this long after the last pan, riding
RECENTRE_IDLE_MS = 60000   # ... with no ride running
SCALE_M = (10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000, 50000)
SCALE_FT = (50, 100, 200, 500, 1000, 2000)
SCALE_MI = (0.5, 1, 2, 5, 10, 20, 50)
COMPASS_D = 40         # north indicator disc (decision 261229-150617-65)
COMPASS_HIT = 60       # its tap box, centred on the disc and kept inside the map
COMPASS_TIP = 27       # pointer tip, px from the disc centre (7 px beyond the rim)
COMPASS_BASE = 12      # pointer base, px from the centre (clear of the "N")
COMPASS_HW = 6         # half the pointer's base width
ROT_TOL = 5            # on return, the canvas's rotation is kept within this many
                       # degrees (the page redraws for 5 degrees of heading anyway)


MAPS_DIR = "c706/maps"       # <storage_root>/c706/maps/<id>.c7m (docs/design/maps.md)


def open_packs(root):
    """Region packs (*.c7m) in <root>/c706/maps, opened; [] when none."""
    try:
        from c706.maps.pack import Pack
    except ImportError:
        return []
    d = compat.join(root, MAPS_DIR)
    out = []
    for name in compat.listdir(d):
        if not name.endswith(".c7m"):
            continue
        try:
            out.append(Pack(compat.join(d, name), lazy=True))
        except (OSError, ValueError, MemoryError):
            # a pack that does not fit (its arena and directories) is left
            # out; the ones already open stay (finding 27a)
            pass
    return out


def release_packs(app):
    """Close the open packs and stop the raster worker: their files are about
    to be replaced or removed (the map installer, c706.maps.install). The map
    pages show "No map data" until reload_packs()."""
    v = getattr(app, "map_view", None)
    if v is not None:
        v.close()
        v.set_packs(())
    for p in getattr(app, "map_packs", None) or ():
        try:
            p.close()
        except OSError:
            pass
    app.map_packs = []
    for pg in getattr(app, "pages", None) or ():
        if getattr(pg, "kind", None) == "map":
            pg.view = None
            pg._view_tried = True
            pg._map_dirty = True


def reload_packs(app):
    """Open the packs in c706/maps again and hand them to the map view, so
    the map shows new, updated and removed packs without a restart. True when
    every pack file opened; False when one did not (out of memory, a damaged
    file): a restart then loads what can be loaded."""
    for p in getattr(app, "map_packs", None) or ():
        try:
            p.close()
        except OSError:
            pass
    packs = []
    ok = True
    if app.root is not None:
        try:
            from c706.maps.pack import Pack
        except ImportError:
            Pack = None
        d = compat.join(app.root, MAPS_DIR)
        for name in compat.listdir(d):
            if not name.endswith(".c7m"):
                continue
            try:
                packs.append(Pack(compat.join(d, name), lazy=True))
            except (OSError, ValueError, MemoryError, TypeError):
                ok = False
    app.map_packs = packs
    v = getattr(app, "map_view", None)
    if v is not None:
        if packs:
            v.set_packs(packs)
        else:
            v.close()
            app.map_view = None
    for pg in getattr(app, "pages", None) or ():
        if getattr(pg, "kind", None) == "map":
            pg.view = None
            pg._view_tried = False
            pg._map_dirty = True
    return ok


def scale_bar(mpp, imperial=False, max_px=SCALE_MAX_PX):
    """(pixels, label) of the longest round distance that fits max_px at mpp
    metres per pixel; (0, "") when even the shortest does not."""
    best = 0
    label = ""
    if imperial:
        for ft in SCALE_FT:
            px = int(ft * 0.3048 / mpp + 0.5)
            if px <= max_px:
                best = px
                label = "%d ft" % ft
        for mi in SCALE_MI:
            px = int(mi * 1609.344 / mpp + 0.5)
            if px <= max_px and px > best:
                best = px
                label = ("%d mi" % mi) if mi >= 1 else "0.5 mi"
    else:
        for m in SCALE_M:
            px = int(m / mpp + 0.5)
            if px <= max_px:
                best = px
                label = ("%d km" % (m // 1000)) if m >= 1000 else ("%d m" % m)
    return best, label


def north_angle(rot):
    """Screen direction of north, degrees clockwise from up, on a map turned
    for heading rot (MapView.rot: 0 north up, 90 when riding east)."""
    return (360 - rot) % 360


def needle(rot, cx, cy, xy):
    """Fill xy (array("h", 6)) with the north pointer of an indicator centred
    on (cx, cy) on a map turned for heading rot: a triangle with its tip
    COMPASS_TIP px from the centre towards north."""
    a = -rot * math.pi / 180.0
    c = math.cos(a)
    s = math.sin(a)
    i = 0
    for px, py in ((0, -COMPASS_TIP), (COMPASS_HW, -COMPASS_BASE), (-COMPASS_HW, -COMPASS_BASE)):
        xy[i] = int(math.floor(cx + c * px - s * py + 0.5))
        xy[i + 1] = int(math.floor(cy + s * px + c * py + 0.5))
        i += 2
    return xy


def map_notices(app):
    """[(attribution, licence, licence url)] of the map data: from the open
    packs' metadata, else the OpenStreetMap notice (every pack is built from
    OpenStreetMap data; c706.maps.catalog)."""
    from c706.maps.catalog import notices
    metas = []
    for p in getattr(app, "map_packs", None) or ():
        m = getattr(p, "meta", None)
        if isinstance(m, dict):
            metas.append(m)
    return notices(metas)


def _make_view(app):
    """The app's shared MapView (one tile cache for every map page) or None."""
    v = getattr(app, "map_view", None)
    if v is not None:
        return v
    try:
        from c706.maps.view import MapView
    except ImportError:
        return None
    packs = getattr(app, "map_packs", None)
    if packs is None:
        packs = open_packs(app.root)
        app.map_packs = packs
    if not packs:
        return None
    try:
        v = MapView(packs, canvas_margin=CANVAS_MARGIN)
    except (ImportError, OSError, ValueError, MemoryError):
        return None
    app.map_view = v
    return v


class MapPage(Page):
    kind = "map"

    def __init__(self, app, cfg, index):
        Page.__init__(self, app, cfg, index)
        fields = cfg.get("fields", [])
        n = len(fields)
        # content between the status bar and the HR / power bar strips
        self.cy, self.ch = app.content_rect(cfg)
        self.map_rect, self.strip = layouts.map_split(n, self.cy, self.ch)
        rects = layouts.map_cells(n, self.cy, self.ch)
        self.cells = []
        for i in range(len(rects)):
            self.cells.append(make_cell(app, fields[i], rects[i]))
        uniform_rows(self.cells)
        self.divs = []
        if self.strip is not None:
            sx, sy, sw, sh = self.strip
            self.divs.append((0, sy - 1, layouts.SCREEN_W, 1))
            for d in layouts.grid_dividers(layouts.map_rows(n), sx, sy, sw, sh):
                self.divs.append(d)
        self.zoom = cfg.get("zoom", config.ZOOM_DEFAULT)
        self.orient = cfg.get("orient", "heading")
        self.labels = cfg.get("labels", "on")
        self.view = None
        self._view_tried = False
        self._map_dirty = True
        self._last_map_ms = None
        self._mlat = None
        self._mlon = None
        self._mhead = None
        self._mzoom = None
        self.zoom_mode = False
        self._zoom_t = 0
        self._drawn_zoom_mode = None
        self.drawn = False
        self._quick = False       # next map render may show the retained canvas
        self.stale = False        # the map shown is the retained canvas, not current
        self._map_wait = False    # the raster worker is drawing the map (MapView.poll)
        self._map_err = False     # a worker job failed: show the message, retry later
        self._pan_stale = False   # the stale map shown may be panned (not a return frame)
        x, y, w, h = self.map_rect
        bx = x + w - BTN - 8
        self._plus = (bx, y + 8, BTN, BTN)
        self._minus = (bx, y + 8 + BTN + BTN_GAP + 8, BTN, BTN)
        self._centre = (x + 8, y + 8, BTN, BTN)
        # north indicator: bottom right, clear of a radar strip on the right
        # (and of the scale bar, bottom left)
        self._ncx = x + w - RADAR_W - 8 - COMPASS_TIP
        self._ncy = y + h - 8 - COMPASS_TIP
        hx = self._ncx - COMPASS_HIT // 2
        hy = self._ncy - COMPASS_HIT // 2
        hh = COMPASS_HIT
        if hy + hh > y + h:
            hh = y + h - hy
        self._north = (hx, hy, COMPASS_HIT, hh)
        # what map labels keep clear of: zoom and re-centre buttons, the
        # north indicator, the scale bar (fixed, so panning does not move labels)
        self._reserve = (self._plus, self._minus, self._centre, self._north,
                         (x, y + h - 44, 120, 44))
        self._nxy = array("h", [0] * 6)   # pointer points, for rotation _nrot
        self._nrot = None
        self._nlab = None                 # (font, x, y) of the "N"
        self._centre_z = None     # below the zoom hint (needs the fonts: first use)
        self._scale = None        # (px, label, font, label width) of the last map
        # panning
        self.pan_x = 0            # view centre - position, Z21 units
        self.pan_y = 0
        self._pan_ms = 0          # last pan (for the automatic re-centre)
        self._drag = None         # the input.Drag panning the map
        self._bx = 0              # finger position the snapshot belongs to
        self._by = 0
        self._pdx = None          # offset of the last pan frame drawn
        self._pdy = None
        self._still_t = 0         # when the finger last moved the map
        self._settle = False
        self.pan_frames = 0       # pan frames drawn (tests, bench)

    def restyle(self):
        for c in self.cells:
            c.setup()
        uniform_rows(self.cells)
        self.full = True

    def uncover(self, surf, dirty, x, y, w, h):
        """The radar bar went away: the cells under it, and the map when it
        covered part of it (redrawn from the MapView's tile canvas while the
        view has not moved past its margin, so no tile is decoded). While
        the map is being dragged the map is not rendered: the next pan frame
        (this frame) covers the area instead."""
        if not uncover_cells(self, surf, dirty, x, y, w, h):
            return
        mx, my, mw, mh = self.map_rect
        if x < mx + mw and mx < x + w and y < my + mh and my < y + h:
            self._map_dirty = True
            self._pdx = None           # mid-drag: draw the pan frame again

    def enter(self):
        self.full = True
        # back on the page: the first frame shows the MapView's retained canvas
        # (moved for the position) at once, the up-to-date map follows
        # (decision 261229-204911-100)
        self._quick = True
        for c in self.cells:
            if c.graph is not None:
                c.graph.reset()

    def leave(self):
        self.zoom_mode = False
        self._drag = None
        self._quick = False
        self.stale = False
        self.animating = False
        self._map_wait = False    # a job in progress stays with the MapView
        self.pan_x = self.pan_y = 0
        # through pages_doc: pages_changed swaps in validated copies, so
        # self.cfg is an older dict after the first save
        lst = self.app.pages_doc["pages"]
        if self.index >= len(lst) or lst[self.index].get("type") != "map":
            return
        cfg = lst[self.index]
        if cfg.get("zoom") != self.zoom:
            cfg["zoom"] = self.zoom
            self.app.pages_changed(rebuild=False)
            self.cfg = lst[self.index]

    # ------------------------------------------------------------ map

    def _need_map(self, now, lat, lon, head):
        if self._map_dirty:
            return True
        if self._last_map_ms is not None and compat.ticks_diff(now, self._last_map_ms) < MAP_MIN_MS:
            return False
        if (lat is None) != (self._mlat is None):
            return True
        if lat is not None:
            # metres per pixel at this zoom (web mercator, 256 px tiles)
            mpp = 156543.0 * math.cos(lat * 0.0174533) / (1 << self.zoom)
            dy = (lat - self._mlat) * 111320.0
            dx = (lon - self._mlon) * 111320.0 * math.cos(lat * 0.0174533)
            if dx * dx + dy * dy >= (3 * mpp) * (3 * mpp):
                return True
        if head is not None:
            if self._mhead is None:
                return True
            d = abs(head - self._mhead) % 360
            if d > 180:
                d = 360 - d
            # heading-up turns the map; north-up only the position arrow, which
            # needs a coarser step (it used to wait for 3 px of travel, 56 m at
            # zoom 12: finding 18c)
            if d >= (5 if self.orient == "heading" else HEAD_ARROW_DEG):
                return True
        return False

    def draw_map(self, surf, lat, lon, head):
        app = self.app
        th = app.theme
        x, y, w, h = self.map_rect
        if not self._view_tried:
            self.view = _make_view(app)
            self._view_tried = True
        drawn = False
        quick = self._quick
        self._quick = False
        self.stale = False
        pending = False
        failed = self._map_err
        self._map_err = False
        if self.view is not None and lat is not None and not failed:
            rlat, rlon = app.position_e7() if hasattr(app, "position_e7") else (None, None)
            if rlat is None:
                rlat = lat
                rlon = lon
            try:
                # the heading always turns the arrow; heading_up turns the map;
                # integer 1e-7-degree coordinates project exactly (maps.proj)
                v = self.view
                v.reserve = self._reserve
                v.extra = getattr(app, "detour", None)   # the way back, or a straight line
                v.imperial = app.profile.units == "imperial"
                v.render(surf, x, y, w, h, rlat, rlon, self.zoom,
                         heading=head, track=app.track, route=app.route,
                         theme=th.name, heading_up=self.orient == "heading",
                         pan_x=self.pan_x, pan_y=self.pan_y,
                         labels=self.label_cap(),
                         marks=getattr(app, "route_marks", None),
                         pois=getattr(app, "user_pois", None),
                         rot_tol=ROT_TOL if quick else 0, stale_ok=quick)
                drawn = True
                self.stale = v.stale
                pending = getattr(v, "pending", False)
            except (OSError, ValueError, TypeError, AttributeError, MemoryError):
                drawn = False
        f = app.fonts
        if not drawn:
            surf.fill_rect(x, y, w, h, th.map_bg)
            hint = ""
            if lat is None:
                msg = "Waiting for GNSS"
            elif self.view is None:
                msg = "No map data"
                hint = "Menu > Maps installs maps"
            else:
                msg = "Map not available"
            mf, msg, mw = f.fit("body", msg, w - 24)
            my = y + h // 2 - mf.height // 2
            surf.text(mf, msg, x + (w - mw) // 2, my, th.muted)
            if hint:
                hf, hint, hw = f.fit("small", hint, w - 24)
                surf.text(hf, hint, x + (w - hw) // 2, my + mf.height + 2, th.muted)
            if lat is not None:
                # own position marker in the centre
                cx = x + w // 2
                cy = my + mf.height + 48
                surf.circle(cx, cy, 9, th.bg, True)
                surf.circle(cx, cy, 7, th.accent, True)
        self.drawn = drawn
        if drawn:
            # zoom buttons and the scale only over a map (review M5)
            self.draw_buttons(surf)
            self.draw_scale(surf, lat)
        elif self.zoom_mode:
            self.draw_zoom_hint(surf)
        self._mlat = lat
        self._mlon = lon
        self._mhead = head
        self._mzoom = self.zoom
        # a retained canvas shown: render the current map on the next pass
        # (at the touch rate, once no finger is down); with the raster worker
        # drawing it (decision 261230-003452-106), poll it every pass and render
        # once it is done
        self._map_wait = pending
        self._pan_stale = pending and not quick
        self._map_dirty = self.stale and not pending
        self.animating = self.stale or pending

    def _poll_map(self):
        """The worker's canvas job: True when it finished (render the map)."""
        v = self.view
        try:
            ready = v.poll()
        except (OSError, ValueError, TypeError, AttributeError, MemoryError):
            ready = True
            self._map_err = True
        if ready or not v.pending:
            self._map_wait = False
            self._map_dirty = True
            return True
        return False

    def btn_rects(self):
        """(plus, minus) button rectangles: BTN px, BTN_GAP + 8 px apart so
        their hit boxes (4 px slop) never overlap."""
        return self._plus, self._minus

    def centre_rect(self):
        """The re-centre button (top left; below the zoom hint in zoom mode)."""
        if not self.zoom_mode:
            return self._centre
        if self._centre_z is None:
            x, y, w, h = self.map_rect
            self._centre_z = (x + 8, y + 20 + self.app.fonts.small.height, BTN, BTN)
        return self._centre_z

    @property
    def panned(self):
        return self.pan_x != 0 or self.pan_y != 0

    @staticmethod
    def _hit(r, x, y):
        return r[0] - 6 <= x < r[0] + r[2] + 6 and r[1] - 4 <= y < r[1] + r[3] + 4

    def north_rect(self):
        """The north indicator's tap box (x, y, w, h)."""
        return self._north

    def hit_north(self, x, y):
        r = self._north
        return self.drawn and r[0] <= x < r[0] + r[2] and r[1] <= y < r[1] + r[3]

    def touch_button(self, x, y):
        """True when (x, y) hits a zoom button, the re-centre button or the
        north indicator (live under the touch lock)."""
        if not self.drawn:
            return False
        if self._hit(self._plus, x, y) or self._hit(self._minus, x, y):
            return True
        if self.hit_north(x, y):
            return True
        return self.panned and self._hit(self.centre_rect(), x, y)

    def _button(self, surf, r, th):
        draw.round_rect(surf, r[0], r[1], r[2], r[3], 10, th.popup_edge)
        draw.round_rect(surf, r[0] + 3, r[1] + 3, r[2] - 6, r[3] - 6, 8, th.popup_bg)

    def draw_buttons(self, surf):
        th = self.app.theme
        plus = self._plus
        minus = self._minus
        self._button(surf, plus, th)
        self._button(surf, minus, th)
        cx = plus[0] + BTN // 2
        cy = plus[1] + BTN // 2
        surf.fill_rect(cx - 13, cy - 3, 26, 6, th.fg)
        surf.fill_rect(cx - 3, cy - 13, 6, 26, th.fg)
        cy = minus[1] + BTN // 2
        surf.fill_rect(cx - 13, cy - 3, 26, 6, th.fg)
        if self.panned or self._drag is not None:
            self.draw_centre_button(surf)
        self.draw_north(surf)
        if self.zoom_mode:
            self.draw_zoom_hint(surf)

    def map_rot(self):
        """Rotation of the map last drawn (degrees; 0 when north up)."""
        if self.orient != "heading" or self.view is None:
            return 0
        return getattr(self.view, "rot", 0) or 0

    def draw_north(self, surf):
        """The north indicator. Its pointer points are worked out again only
        when the map's rotation changed, so pan frames allocate nothing."""
        th = self.app.theme
        cx = self._ncx
        cy = self._ncy
        rot = self.map_rot()
        if rot != self._nrot:
            needle(rot, cx, cy, self._nxy)
            self._nrot = rot
        r = COMPASS_D // 2
        surf.circle(cx, cy, r, th.popup_edge, True)
        surf.circle(cx, cy, r - 2, th.popup_bg, True)
        surf.fill_poly(self._nxy, th.bad)
        surf.polyline(self._nxy, th.popup_edge, 1, True)
        lab = self._nlab
        if lab is None:
            f = self.app.fonts
            nf = f.cap
            top, bot = f.ink_box(nf)
            lab = (nf, cx - nf.measure("N") // 2, cy - (top + bot) // 2)
            self._nlab = lab
        surf.text(lab[0], "N", lab[1], lab[2], th.fg)

    def set_orient(self, v, banner=False):
        """Heading up ("heading") or north up ("north"), saved to the page
        through pages_doc; banner: say so in a short banner."""
        self.orient = v
        self._map_dirty = True
        lst = self.app.pages_doc["pages"]
        if self.index < len(lst) and lst[self.index].get("type") == "map":
            lst[self.index]["orient"] = v
            self.app.pages_changed(rebuild=False)
            self.cfg = lst[self.index]
        if banner:
            from c706.ui.popups import Banner
            from c706.app import STATE_BANNER_MS
            self.app.show_banner(Banner(self.app, "Heading up" if v == "heading" else "North up",
                                        "", timeout_ms=STATE_BANNER_MS, kind="note"))

    def label_cap(self):
        """Most labels on this page's map (0: off)."""
        from c706.maps.labels import CAPS
        return CAPS.get(self.labels, CAPS["on"])

    def set_labels(self, v):
        """Map labels "on" / "few" / "off", saved to the page ("on" as no key)."""
        self.labels = v
        self._map_dirty = True
        lst = self.app.pages_doc["pages"]
        if self.index < len(lst) and lst[self.index].get("type") == "map":
            if v == "on":
                lst[self.index].pop("labels", None)
            else:
                lst[self.index]["labels"] = v
            self.app.pages_changed(rebuild=False)
            self.cfg = lst[self.index]

    def toggle_orient(self):
        self.set_orient("north" if self.orient == "heading" else "heading", banner=True)

    def draw_centre_button(self, surf):
        """Target symbol: tap to put the position back in the view."""
        th = self.app.theme
        r = self.centre_rect()
        self._button(surf, r, th)
        cx = r[0] + BTN // 2
        cy = r[1] + BTN // 2
        surf.ring(cx, cy, 13, 3, th.fg)
        surf.circle(cx, cy, 4, th.fg, True)
        surf.fill_rect(cx - 1, cy - 20, 3, 8, th.fg)
        surf.fill_rect(cx - 1, cy + 13, 3, 8, th.fg)
        surf.fill_rect(cx - 20, cy - 1, 8, 3, th.fg)
        surf.fill_rect(cx + 13, cy - 1, 8, 3, th.fg)

    def draw_zoom_hint(self, surf):
        th = self.app.theme
        f = self.app.fonts
        x, y, w, h = self.map_rect
        zf, t, tw = f.fit("small", "Zoom: D in, E out, C done", w - BTN - 24)
        surf.fill_rect(x, y, w - BTN - 16, f.small.height + 12, th.banner_bg)
        surf.text(zf, t, x + (w - BTN - 16 - tw) // 2, y + 6 + f.small.ascent - zf.ascent,
                  th.banner_fg)

    def draw_scale(self, surf, lat):
        """Scale bar in the bottom-left corner of the map (replaces "Z15")."""
        self._scale = None
        if lat is None:
            return
        app = self.app
        f = app.fonts
        mpp = 156543.03 * math.cos(lat * 0.0174533) / (1 << self.zoom)
        if mpp <= 0:
            return
        px, label = scale_bar(mpp, app.profile.units == "imperial")
        if px <= 0:
            return
        lf, label, lw = f.fit("cap", label, 120)
        self._scale = (px, label, lf, lw)
        self._paint_scale(surf)

    def _paint_scale(self, surf):
        sc = self._scale
        if sc is None:
            return
        th = self.app.theme
        px = sc[0]
        label = sc[1]
        lf = sc[2]
        lw = sc[3]
        x, y, w, h = self.map_rect
        bx = x + 10
        by = y + h - 12
        ly = by - 6 - lf.height
        surf.blend_rect(bx - 4, ly, max(lw, px) + 8, by + 8 - ly, th.bg, 170)
        surf.text(lf, label, bx, ly, th.fg)
        surf.fill_rect(bx, by, px, 4, th.fg)
        surf.fill_rect(bx, by - 6, 2, 10, th.fg)
        surf.fill_rect(bx + px - 2, by - 6, 2, 10, th.fg)

    def render(self, surf, dirty):
        app = self.app
        now = app.clock.ticks_ms()
        poll = app.poll_now
        th = app.theme
        if self.full:
            surf.fill_rect(0, self.cy, layouts.SCREEN_W, self.ch, th.bg)
            for d in self.divs:
                surf.fill_rect(d[0], d[1], d[2], d[3], th.divider)
            dirty.add(0, self.cy, layouts.SCREEN_W, self.ch)
            for c in self.cells:
                c.invalidate()
            self._map_dirty = True
            self._pdx = None             # mid-drag: draw the pan frame again
            poll = True
            self.full = False
        if self.zoom_mode and compat.ticks_diff(now, self._zoom_t) >= ZOOM_MODE_MS:
            self.zoom_mode = False
            self._map_dirty = True
        if self.zoom_mode != self._drawn_zoom_mode:
            self._drawn_zoom_mode = self.zoom_mode
            self._map_dirty = True
        dragging = self._drag is not None
        if dragging:
            self._pan_render(surf, dirty, now)
        elif self.panned and compat.ticks_diff(now, self._pan_ms) >= (
                RECENTRE_RIDE_MS if app.ride.state != "stopped" else RECENTRE_IDLE_MS):
            self.recentre()
        if self._map_wait and self.view is not None:
            self._poll_map()
        if (poll or self._map_dirty) and (not dragging or self._settle):
            tel = app.tel
            lat = tel.get("lat")
            lon = tel.get("lon") if lat is not None else None
            if lon is None:
                lat = None
            head = tel.get("heading")
            spd = tel.get("speed")
            if self._mhead is not None and spd is not None and spd < HEADING_MIN_MS:
                head = self._mhead       # GNSS course is noise at walking pace
            if self.stale and getattr(getattr(app, "touch", None), "down", False):
                pass                     # not under a finger: the swipe goes on
            elif self._need_map(now, lat, lon, head):
                self.draw_map(surf, lat, lon, head)
                self._last_map_ms = now
                x, y, w, h = self.map_rect
                dirty.add(x, y, w, h)
            if self._settle:
                # rendered where the finger rests: the drag goes on from here
                self._settle = False
                d = self._drag
                if self.drawn and self._begin_pan():
                    self._bx = d.x
                    self._by = d.y
                    self._pdx = self._pdy = 0
                else:
                    self._drag = None
        for c in self.cells:
            if poll or c.dirty:
                if c.poll():
                    c.draw(surf)
                    dirty.add(c.x, c.y, c.w, c.h)

    def _pan_render(self, surf, dirty, now):
        """A pan frame when the finger moved since the last one."""
        d = self._drag
        ddx = d.x - self._bx
        ddy = d.y - self._by
        if ddx != self._pdx or ddy != self._pdy:
            self.view.pan_frame(surf, ddx, ddy)
            self.draw_buttons(surf)
            self._paint_scale(surf)
            x, y, w, h = self.map_rect
            dirty.add(x, y, w, h)
            self._pdx = ddx
            self._pdy = ddy
            self._still_t = now
            self.pan_frames += 1
        elif compat.ticks_diff(now, self._still_t) >= PAN_SETTLE_MS and \
                self.view.pan_exposed(ddx, ddy):
            self._commit(ddx, ddy)
            self._settle = True

    def _begin_pan(self):
        """MapView.begin_pan(); False (no pan) when its snapshot surface
        cannot be allocated."""
        try:
            return self.view.begin_pan()
        except MemoryError:
            return False

    def _commit(self, ddx, ddy):
        """Add a drag of ddx / ddy px to the pan offset; the map renders again."""
        if ddx or ddy:
            wx, wy = self.view.screen_to_world(ddx, ddy)
            self.pan_x += wx
            self.pan_y += wy
        self._pan_ms = self.app.clock.ticks_ms()
        self._map_dirty = True

    def recentre(self):
        self.pan_x = self.pan_y = 0
        self._map_dirty = True

    # ------------------------------------------------------------ input

    def drag_ok(self, x, y):
        """Panning may start (live under the touch lock with touch_ride "map");
        not while the retained canvas is shown (a flick there is the page swipe)."""
        return self.drawn and (not self.stale or self._pan_stale) and \
            self.view is not None and hasattr(self.view, "begin_pan")

    def drag(self, ev):
        d = ev[2]
        ph = ev[1]
        if ph == I.DRAG_START:
            if not self.drag_ok(d.x0, d.y0):
                return False
            x, y, w, h = self.map_rect
            if not (x <= d.x0 < x + w and y <= d.y0 < y + h):
                return False          # started on the fields below: a swipe
            if not self._begin_pan():
                return False
            self._drag = d
            self._bx = d.xs
            self._by = d.ys
            self._pdx = self._pdy = None
            self._settle = False
            self._still_t = self.app.clock.ticks_ms()
            return True
        if d is not self._drag:
            return False
        if ph == I.DRAG_MOVE:
            return True
        self._drag = None
        self._settle = False
        if d.swipe and d.ms <= PAN_FLICK_MS and not self.app.touch_locked():
            # a quick flick is the page swipe, as on the other pages
            self._map_dirty = True
            return False
        self._commit(d.x - self._bx, d.y - self._by)
        return True

    def set_zoom(self, z):
        if z < config.ZOOM_MIN:
            z = config.ZOOM_MIN
        if z > config.ZOOM_MAX:
            z = config.ZOOM_MAX
        if z != self.zoom:
            self.zoom = z
            self._map_dirty = True
        self._zoom_t = self.app.clock.ticks_ms()

    def start_zoom_mode(self):
        self.zoom_mode = True
        self._zoom_t = self.app.clock.ticks_ms()

    def page_event(self, ev):
        t = ev[0]
        if t == I.EV_KEY and self.zoom_mode:
            k = ev[1]
            a = ev[2]
            if a in (I.CLICK, I.HOLD, I.REPEAT):
                if k == I.KEY_D:
                    self.set_zoom(self.zoom + 1)
                elif k == I.KEY_E:
                    self.set_zoom(self.zoom - 1)
                elif a == I.CLICK:
                    self.zoom_mode = False
                return True
            return True
        if t == I.EV_TAP:
            x = ev[1]
            y = ev[2]
            if self.touch_button(x, y):
                if self.panned and self._hit(self.centre_rect(), x, y):
                    self.recentre()
                elif self.hit_north(x, y):
                    self.toggle_orient()
                else:
                    self.set_zoom(self.zoom + (1 if y < self._minus[1] - 4 else -1))
            return True
        return False

    def long_tap(self, x, y):
        for i in range(len(self.cells)):
            c = self.cells[i]
            if c.x <= x < c.x + c.w and c.y <= y < c.y + c.h:
                self.app.open_field_editor(self.index, i)
                return True
        # on the map: "Route here" (docs/design/routing.md; not on a button)
        mx, my, mw, mh = self.map_rect
        if self.drawn and self.view is not None and mx <= x < mx + mw and \
                my <= y < my + mh and not self.touch_button(x, y):
            p = self.view.world_at(x, y, self.pan_x, self.pan_y)
            if p is not None and getattr(getattr(self.app, "nav", None), "guide", None) \
                    is not None:
                from c706.routing.line import lat_e7, lon_e7
                from c706.ui import nav_ui
                return nav_ui.route_here(self.app, lat_e7(p[1]), lon_e7(p[0]))
        return False

    def menu_items(self):
        from c706.ui import menu
        page = self

        def zoom_mode(app):
            app.close_menus()
            page.start_zoom_mode()

        idx = self.index
        out = [
            menu.Item("Zoom mode", menu.ACTION, action=zoom_mode),
            menu.Item("Map orientation", menu.CHOICE, get=lambda: page.orient, put=page.set_orient,
                      options=[("heading", "Heading up"), ("north", "North up")]),
            menu.Item("Map labels", menu.CHOICE, get=lambda: page.labels, put=page.set_labels,
                      options=[("on", "On"), ("few", "Fewer"), ("off", "Off")]),
            menu.Item("Edit this page", menu.SUB, action=lambda app: app.page_editor(idx)),
        ]
        bars_item(self, out)
        # the map data notice (ODbL 4.3), here instead of on the map
        for n in map_notices(self.app):
            out.append(menu.Item(n[0], menu.INFO))
        return out
