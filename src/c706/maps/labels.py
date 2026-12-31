# SPDX-License-Identifier: GPL-3.0-or-later
"""Map labels: the separate label pass of MapView (docs/design/map-labels.md).

Packs built with labels end every tile payload with a label group (kind 2,
class 255) of anchors the builder chose: place names, road names and refs,
rivers and lakes, peaks and the cycling POIs (cafes, pubs, toilets, drinking
water, bike shops). The tile renderer never reaches that group; this pass
reads it with c7map.labels (C: anchors transformed and culled to the view,
records into one preallocated array) right after each batch of tiles is
drawn, places labels with screen-space collision and draws them into the
same tile canvas. So canvas reuse, drag pan frames and the radar bar's
uncover carry the labels at no cost, and the route and track, drawn over
the canvas on every frame, stay on top (owner, decision 261229-172445-71).

Placement (decision 261229-172445-72):
- candidates are ranked by (tier of the label class, placed last time
  first, the builder's priority, key); the tier puts route waypoints first,
  then towns, the cycling essentials (water, toilets, bike shops), villages,
  peaks and major roads, cafes and pubs, other roads and water, suburbs;
- a label must lie wholly inside the view, clear of the map's buttons, the
  position arrow, the route line, and every label already placed; road
  labels sit on their road, or just above / below / beside it when the
  route covers it;
- one label per key and one per text (a long road, a road number or a river
  is named once per view, even when several chains or tiles carry the same
  name or ref under different keys; decision 261229-175517-95);
- POI symbols from the pack (cafes, pubs, toilets, water, bike shops, repair
  stands): at most POI_PER_KIND of one kind and at most half the cap in all
  (4 of 8, 2 of 4; owner, decision 261229-180439-96), so streets stay
  visible in town centres; route waypoints and the rider's own POIs are not
  limited by this;
- at most `cap` labels (8, or 4 with "Fewer"): the first `cap` that fit,
  never more. Placed keys are tried first next time, so a label stays while
  it fits and the set does not change as the map moves a few pixels.

Text is upright (also heading-up): a halo twin of the font in the map
background colour, then the text. POIs are a white symbol (icons font) on
a coloured disc, with the name beside it where there is room.

Runs on MicroPython 1.29 and CPython 3.11+.
"""

from array import array

from c706.maps import style

MAX_CAND = 256            # label records per render (c7map.LREC ints each)
LREC = 9
NO_VALUE = -2147483648
CELL = 8                  # route mask cell, px
ROUTE_PAD = 3             # px kept clear around the route line (plus its width)
PAD = 3                   # px between labels
DISC_R = 10               # POI symbol disc radius
CAP_ALL = 8               # owner: at most 8 labels on a map page
CAP_FEW = 4
POI_PER_KIND = 2          # symbols of one kind per view (a town centre's six
                          # toilets would fill the cap and hide every street)
# pack POI symbols per view: at most cap // SYMBOL_SHARE (owner: "Cap them at
# 4", of 8; decision 261229-180439-96)
SYMBOL_SHARE = 2

# label settings of a map page ("labels" key) -> cap
CAPS = {"on": CAP_ALL, "few": CAP_FEW, "off": 0}

# layouts
L_TEXT = 0        # text centred on the anchor (places, water, roads)
L_ROAD = 1        # text on the road, else just beside it
L_REF = 2         # text on a plate (road refs)
L_POI = 3         # symbol disc on the anchor, name to the right / left
L_PEAK = 4        # triangle on the anchor, name and height to the right
L_MARK = 5        # name beside a route waypoint marker (drawn as an overlay)

# class name -> (tier, font, halo font, colour key, layout, icon name)
CLASS_STYLE = {
    "place_city": (1, "ui18b", "ui18bh", "label_place", L_TEXT, None),
    "place_town": (1, "ui18b", "ui18bh", "label_place", L_TEXT, None),
    "poi_water": (2, "ui14", "ui14h", "poi_water", L_POI, "water"),
    "poi_toilets": (2, "ui14", "ui14h", "poi_toilets", L_POI, "toilets"),
    "poi_bike_shop": (2, "ui14", "ui14h", "poi_bike", L_POI, "bike"),
    "poi_bike_repair": (2, "ui14", "ui14h", "poi_bike", L_POI, "repair"),
    "place_village": (3, "ui16b", "ui16bh", "label_place", L_TEXT, None),
    "peak": (3, "ui14", "ui14h", "label_peak", L_PEAK, "peak"),
    "road_major": (3, "ui14", "ui14h", "label_road", L_ROAD, None),
    "road_ref": (3, "ui14", None, "label_ref", L_REF, None),
    "poi_cafe": (4, "ui14", "ui14h", "poi_food", L_POI, "cafe"),
    "poi_pub": (4, "ui14", "ui14h", "poi_food", L_POI, "pub"),
    "road_minor": (5, "ui14", "ui14h", "label_road", L_ROAD, None),
    "water_line": (5, "ui14", "ui14h", "label_water", L_ROAD, None),
    "water_area": (5, "ui14", "ui14h", "label_water", L_TEXT, None),
    "place_suburb": (6, "ui14", "ui14h", "label_minor", L_TEXT, None),
    "place_hamlet": (6, "ui14", "ui14h", "label_minor", L_TEXT, None),
}
MARK_STYLE = (0, "ui14", "ui14h", "label_mark", L_MARK, None)
_USER_STYLES = {}


def user_style(kind):
    """Label style of a user POI (c706.maps.userpois) of a waypoint kind:
    a symbol disc in the user colour, after the route's waypoints."""
    st = _USER_STYLES.get(kind)
    if st is None:
        st = (1, "ui14", "ui14h", "poi_user", L_POI, mark_icon(kind))
        _USER_STYLES[kind] = st
    return st

# waypoint type (FIT course_point values, as stored in .c7r WPTS) -> icon
MARK_ICONS = {1: "peak", 3: "water", 4: "cafe", 5: "danger", 9: "star"}


def mark_icon(t):
    return MARK_ICONS.get(t, "flag")


def _hit(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


class RouteMask:
    """Cells of CELL px the route line covers, over a canvas (bytearray,
    allocated once per canvas size)."""

    def __init__(self, w, h):
        self.cw = (w + CELL - 1) // CELL
        self.ch = (h + CELL - 1) // CELL
        self.w = w
        self.h = h
        self.bits = bytearray(self.cw * self.ch)
        self.any = False

    def clear(self):
        if self.any:
            b = self.bits
            for i in range(len(b)):
                b[i] = 0
        self.any = False

    def _mark(self, x, y, r):
        cw = self.cw
        ch = self.ch
        c0 = int(x - r) // CELL
        c1 = int(x + r) // CELL
        r0 = int(y - r) // CELL
        r1 = int(y + r) // CELL
        if c1 < 0 or r1 < 0 or c0 >= cw or r0 >= ch:
            return
        if c0 < 0:
            c0 = 0
        if r0 < 0:
            r0 = 0
        if c1 >= cw:
            c1 = cw - 1
        if r1 >= ch:
            r1 = ch - 1
        b = self.bits
        for rr in range(r0, r1 + 1):
            o = rr * cw
            for cc in range(c0, c1 + 1):
                b[o + cc] = 1
        self.any = True

    def segment(self, x0, y0, x1, y1, r):
        """Mark the cells within r px of the segment (sampled every CELL / 2)."""
        dx = x1 - x0
        dy = y1 - y0
        ax = dx if dx >= 0 else -dx
        ay = dy if dy >= 0 else -dy
        n = int((ax if ax > ay else ay) / (CELL // 2)) + 1
        if n > 400:
            n = 400
        for i in range(n + 1):
            t = i / n
            self._mark(x0 + dx * t, y0 + dy * t, r)

    def hits(self, box):
        if not self.any:
            return False
        cw = self.cw
        c0 = box[0] // CELL
        c1 = (box[2] - 1) // CELL
        r0 = box[1] // CELL
        r1 = (box[3] - 1) // CELL
        if c0 < 0:
            c0 = 0
        if r0 < 0:
            r0 = 0
        if c1 >= cw:
            c1 = cw - 1
        if r1 >= self.ch:
            r1 = self.ch - 1
        b = self.bits
        for rr in range(r0, r1 + 1):
            o = rr * cw
            for cc in range(c0, c1 + 1):
                if b[o + cc]:
                    return True
        return False


class Labeller:
    """Collects label candidates per tile batch and places and draws them
    once per canvas render. One per MapView."""

    def __init__(self, c7map_mod, fonts_get=None):
        self.c7 = c7map_mod
        if fonts_get is None:
            from c706.fonts import get as fonts_get
        self._font = fonts_get
        self.cand = array("i", bytearray(4 * LREC * MAX_CAND))
        self.items = []           # (tier, prio, key, x, y, style, value, text)
        self.kept = {}            # key -> order placed in by the last pass
        self.placed = []          # (box, key) of the last pass, for tests
        self.mask = None
        self.collected = 0
        self._styles = {}         # id(pack) -> [style or None per label class]
        self.imperial = False

    def _class_styles(self, pack):
        st = self._styles.get(id(pack))
        if st is None:
            lm = pack.meta.get("labels") if isinstance(pack.meta, dict) else None
            names = lm.get("classes") if isinstance(lm, dict) and lm.get("v") == 1 else None
            st = []
            for n in names or ():
                st.append(CLASS_STYLE.get(n))
            if len(self._styles) > 8:
                self._styles = {}
            self._styles[id(pack)] = st
        return st

    @staticmethod
    def has_labels(pack):
        lm = pack.meta.get("labels") if isinstance(pack.meta, dict) else None
        return isinstance(lm, dict) and lm.get("v") == 1

    def begin(self):
        self.items = []
        self.collected = 0

    def collect(self, pi, pack, tiles, org, scale_q16, c14, s14, zoom, rect):
        """Candidates of one batch (call right after its tiles are drawn:
        the payload views stay valid only until the next fetch)."""
        styles = self._class_styles(pack)
        if not styles:
            return 0
        cand = self.cand
        n = self.c7.labels(tiles, org, scale_q16, c14, s14, int(zoom), rect[0], rect[1],
                           rect[2], rect[3], cand, 0)
        items = self.items
        ns = len(styles)
        base = pi << 24
        for i in range(n):
            o = LREC * i
            c = cand[o + 2]
            st = styles[c] if c < ns else None
            if st is None:
                continue
            t = tiles[cand[o + 6]]
            off = cand[o + 7]
            try:
                text = str(bytes(t[off:off + cand[o + 8]]), "utf-8")
            except UnicodeError:
                continue
            v = cand[o + 5]
            items.append((st[0], cand[o + 3], base + cand[o + 4], cand[o], cand[o + 1], st,
                          None if v == NO_VALUE else v, text))
        self.collected += n
        return n

    def add_marks(self, pts):
        """Route waypoint names: pts [(x, y, key, text)] in surface px."""
        for x, y, key, text in pts:
            if text:
                self.items.append((0, 0, key, x, y, MARK_STYLE, None, text))

    def add_pois(self, pts):
        """User POIs: pts [(x, y, key, text, kind)] in surface px."""
        for x, y, key, text, kind in pts:
            self.items.append((1, 0, key, x, y, user_style(kind), None, text))

    # -- placement -----------------------------------------------------------

    def _boxes(self, it):
        """Candidate placements of an item: [(box, ops)], best first; ops
        are drawn by _draw (kind, x, y, data...)."""
        tier, prio, key, x, y, st, value, text = it
        font = self._font(st[1])
        lay = st[4]
        out = []
        if lay == L_POI or lay == L_MARK:
            r = DISC_R
            disc = (x - r, y - r, x + r + 1, y + r + 1)
            if not text:
                return [(disc, ((0, x, y, st),))] if lay == L_POI else []
            tw = font.measure(text)
            th = font.height
            ty = y - th // 2
            ops_r = ((1, x + r + 3, ty, text, st),)
            ops_l = ((1, x - r - 3 - tw, ty, text, st),)
            if lay == L_POI:
                out.append(((x - r, min(ty, y - r), x + r + 4 + tw, max(ty + th, y + r + 1)),
                            ((0, x, y, st),) + ops_r))
                out.append(((x - r - 4 - tw, min(ty, y - r), x + r + 1, max(ty + th, y + r + 1)),
                            ((0, x, y, st),) + ops_l))
                out.append((disc, ((0, x, y, st),)))
            else:
                # beside the marker (its disc is reserved), clear of the route
                g = r + 3 + PAD
                out.append(((x + g, ty, x + g + tw, ty + th), ((1, x + g, ty, text, st),)))
                out.append(((x - g - tw, ty, x - g, ty + th), ((1, x - g - tw, ty, text, st),)))
                yy = y - r - 2 - PAD - th
                out.append(((x - tw // 2, yy, x - tw // 2 + tw, yy + th),
                            ((1, x - tw // 2, yy, text, st),)))
                yy = y + r + 3 + PAD
                out.append(((x - tw // 2, yy, x - tw // 2 + tw, yy + th),
                            ((1, x - tw // 2, yy, text, st),)))
            return out
        if lay == L_PEAK:
            if value is not None:
                if self.imperial:
                    text = "%s %d ft" % (text, int(value * 3.2808 + 0.5))
                else:
                    text = "%s %d m" % (text, value)
            aw = font.measure("\u25b2")
            tw = font.measure(text)
            th = font.height
            ty = y - th // 2
            ax = x - aw // 2
            return [((ax, ty, ax + aw + 3 + tw, ty + th),
                     ((2, ax, ty, st), (1, ax + aw + 3, ty, text, st)))]
        tw = font.measure(text)
        th = font.height
        if lay == L_REF:
            w = tw + 8
            h = th
            bx = x - w // 2
            by = y - h // 2
            return [((bx, by, bx + w, by + h), ((3, bx, by, w, h, text, st),))]
        bx = x - tw // 2
        by = y - th // 2
        out.append(((bx, by, bx + tw, by + th), ((1, bx, by, text, st),)))
        if lay == L_ROAD or lay == L_TEXT:
            # roads: beside the road when the route runs along it; places
            # and lakes: just above or below their point
            d = th // 2 + CELL + 2
            alt = ((0, -d), (0, d), (tw // 2 + CELL + 2, 0), (-tw // 2 - CELL - 2, 0)) \
                if lay == L_ROAD else ((0, -d), (0, d))
            for ox, oy in alt:
                out.append(((bx + ox, by + oy, bx + ox + tw, by + oy + th),
                            ((1, bx + ox, by + oy, text, st),)))
        return out

    def place(self, view, reserved, cap):
        """Choose at most cap labels from the collected items. view: (x0, y0,
        x1, y1) every label must lie in; reserved: boxes to keep clear.
        Returns the placed [(box, key, ops)]."""
        items = self.items
        kept = self.kept
        order = []
        for i in range(len(items)):
            it = items[i]
            k = it[2]
            # kept labels first in their tier, in the order they were placed
            # last time, so the same view gives the same labels in the same
            # places; then the rest by priority
            kp = kept.get(k)
            order.append(((it[0] * 2 + (1 if kp is None else 0)) * 256 +
                          (it[1] if kp is None else kp), k, i))
        order.sort()
        placed = []
        boxes = list(reserved)
        done = {}
        texts = {}
        kinds = {}
        nsym = 0
        symcap = cap // SYMBOL_SHARE
        mask = self.mask
        for rank, k, i in order:
            if len(placed) >= cap:
                break
            if k in done:
                continue
            it = items[i]
            st = it[5]
            lay = st[4]
            # a POI symbol from the pack (the rider's own POIs share the layout
            # but are not limited: they are what the rider asked for)
            sym = lay == L_POI and st[3] != "poi_user"
            if sym and (nsym >= symcap or kinds.get(st[5], 0) >= POI_PER_KIND):
                continue
            if lay == L_POI or lay == L_MARK:
                tk = None
            else:
                # names and refs: once per view whatever their key
                tk = it[7]
                if tk in texts:
                    continue
            for box, ops in self._boxes(it):
                b = (box[0] - PAD, box[1] - PAD, box[2] + PAD, box[3] + PAD)
                if box[0] < view[0] or box[1] < view[1] or box[2] > view[2] or box[3] > view[3]:
                    continue
                ok = True
                for o in boxes:
                    if _hit(b, o):
                        ok = False
                        break
                if not ok:
                    continue
                if mask is not None and mask.hits(box):
                    continue
                boxes.append(b)
                placed.append((box, k, ops))
                done[k] = True
                if tk is not None:
                    texts[tk] = True
                if sym:
                    kinds[st[5]] = kinds.get(st[5], 0) + 1
                    nsym += 1
                break
        nk = {}
        for j in range(len(placed)):
            nk[placed[j][1]] = j
        self.kept = nk
        self.placed = placed
        return placed

    # -- drawing -------------------------------------------------------------

    def draw(self, surf, placed, theme):
        halo = style.colour(theme, "label_halo")
        white = style.colour(theme, "poi_symbol")
        edge = style.colour(theme, "poi_edge")
        icons = None
        for box, k, ops in placed:
            for op in ops:
                kind = op[0]
                if kind == 1:
                    st = op[4]
                    if st[2] is not None:
                        surf.text(self._font(st[2]), op[3], op[1], op[2], halo)
                    surf.text(self._font(st[1]), op[3], op[1], op[2], style.colour(theme, st[3]))
                elif kind == 0:
                    st = op[3]
                    x = op[1]
                    y = op[2]
                    surf.circle(x, y, DISC_R, edge, True)
                    surf.circle(x, y, DISC_R - 1, style.colour(theme, st[3]), True)
                    if icons is None:
                        icons = _icons(self._font)
                    surf.text(icons[0], icons[1][st[5]], x - 7, y - 7, white)
                elif kind == 2:
                    st = op[3]           # the peak's triangle, centred on the anchor
                    surf.text(self._font(st[2]), "\u25b2", op[1], op[2], halo)
                    surf.text(self._font(st[1]), "\u25b2", op[1], op[2],
                              style.colour(theme, st[3]))
                elif kind == 3:
                    st = op[6]
                    x, y, w, h = op[1], op[2], op[3], op[4]
                    surf.fill_round_rect(x, y, w, h, 4, style.colour(theme, "ref_edge"))
                    surf.fill_round_rect(x + 1, y + 1, w - 2, h - 2, 3,
                                         style.colour(theme, "ref_fill"))
                    surf.text(self._font(st[1]), op[5], x + 4, y, style.colour(theme, st[3]))


_ICONS = None


def _icons(get):
    """(icon font, {name: one-character string})"""
    global _ICONS
    if _ICONS is None:
        from c706.fonts import icons as m
        d = {}
        for name in m.CODES:
            d[name] = chr(m.CODES[name])
        _ICONS = (get("icons"), d)
    return _ICONS
