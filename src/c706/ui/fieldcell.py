# SPDX-License-Identifier: GPL-3.0-or-later
"""One data field on screen: caption, unit, value, and its style.

Layout of a cell (all styles):

    +------------------------------+
    | CAPTION                 unit |   caption row (cap font, muted)
    |                              |
    |            1234              |   value: the largest digit font whose
    |                              |   widest expected text fits the cell
    +------------------------------+

Units sit in the caption row so the value can use the full width of the
cell. Styles:
  plain  background colour of the theme
  graph  zone-coloured history (GraphBuf) behind the value: pale fill in the
         zone colours plus a line in the full colours
  solid  the background is the current zone colour, text in black or white
         whichever reads better on it

poll() decides whether the cell must be redrawn: only when the displayed
text, the unit, the zone or a graph column changed. Nothing is allocated
when nothing changed apart from what the source's read() returns.
"""

from c706 import compat
from c706.telemetry import units as U
from c706.telemetry import zones
from c706.ui.graphbuf import GraphBuf
from c706.ui.text import fit_text, has_letters

PAD = 6
WIDE_HOLD_MS = 10000     # a stepped-down font is kept this long after the text last needed it
ZONE_LABELS = ("Z0", "Z1", "Z2", "Z3", "Z4", "Z5", "Z6", "Z7", "Z8", "Z9")

# Expected text per (quantity, unit) for the common range of the value; the
# font is chosen so this fits, and a longer text (1000 W, 100 km) steps down a
# size while it lasts (with WIDE_HOLD_MS of hysteresis). Fallback per quantity.
_WIDEST = {
    ("speed", "min/km"): "88:88",
    ("speed", "min/mi"): "88:88",
    ("distance", "m"): "88888",
    ("power", "W/kg"): "8.8",
    ("power", "%FTP"): "888",
    ("power", "zone"): "8",
    ("hr", "zone"): "8.8",
    ("duration", "mm:ss"): "88:88",
    ("gears", "teeth"): "88/88",
    ("heading", "deg"): "888",
}
_WIDEST_Q = {
    "speed": "88.8",
    "distance": "88.8",       # 100 km and more steps down
    "altitude": "8888",
    "power": "888",           # 1000 W and more steps down
    "hr": "888",
    "cadence": "888",
    "temperature": "-88",
    "energy": "8888",
    "grade": "-88",
    "percent": "888",
    "count": "888",
    "duration": "88:88",      # after an hour: h:mm with small seconds (draw)
    "clock": "88:88",
    "gears": "88-88",
    "ratio": "8.88",
    "balance": "88/88",
    "heading": "NW",
    "vspeed": "8888",
}


def template(t):
    """t with every digit replaced by 8 (the widest digit)."""
    out = ""
    for ch in t:
        out += "8" if "0" <= ch <= "9" else ch
    return out


def widest(quantity, unit):
    t = _WIDEST.get((quantity, unit))
    if t is None:
        t = _WIDEST_Q.get(quantity, "8888")
    return t


class FieldCell:
    def __init__(self, app, fcfg, rect, caption=True):
        self.app = app
        self.x, self.y, self.w, self.h = rect
        sid = fcfg.get("src")
        self.sid = sid
        src = None
        try:
            src = app.sources[sid]
        except (KeyError, TypeError):
            src = None
        self.src = src
        self.unit = fcfg.get("unit")
        style = fcfg.get("style", "plain")
        if src is None:
            style = "plain"
        elif style == "graph" and not src.history:
            style = "plain"
        elif style == "solid" and not src.zone:
            style = "plain"
        self.style = style
        self.window = fcfg.get("window", 120)
        self.show_caption = caption
        self.quantity = src.quantity if src is not None else "text"
        self.zone_kind = src.zone if src is not None else None
        self.graph = None
        self._v = self   # sentinel: never equal to a value
        self._has_v = False
        self.text = "--"
        self.suffix = ""
        self.zone = -1
        self.dirty = True
        self._wide = None        # stepped-down font while the text is longer than expected
        self._wide_ms = 0
        self.setup()

    # ------------------------------------------------------------ geometry

    def setup(self):
        """(Re)compute fonts and positions; called on creation and theme/unit change."""
        app = self.app
        f = app.fonts
        self.cap_font = f.cap
        self.caption = self.src.short if self.src is not None else str(self.sid)
        cap_h = f.cap.height + 5 if self.show_caption else 2
        if self.h < 70:
            cap_h = f.cap.height + 2 if self.show_caption else 0
        self.cap_h = cap_h
        self.vx = self.x + PAD
        self.vw = self.w - 2 * PAD
        self.vy = self.y + cap_h
        self.vh = self.h - cap_h - 3
        unit = self.unit
        src = self.src
        if src is not None and (unit is None or unit not in src.units):
            unit = src.default_unit(app.profile)
        elif unit is None:
            unit = U.default_unit(self.quantity, app.profile)
        self.eff_unit = unit
        self.suffix = U.suffix(unit)
        self.sample = None
        if self.quantity == "text":
            self.font = self.pick("Abcdefgh", True)
            # text values step down the text fonts (not below the small font)
            # before they are shortened
            lad = []
            for fnt in f.words:
                if fnt.height <= self.font.height and (fnt.height >= f.small.height or not lad):
                    lad.append(fnt)
            self.text_ladder = lad
            self.text_font = self.font
        else:
            sample = widest(self.quantity, unit)
            self.font = self.pick(sample, has_letters(sample))
            self.sample = sample
        self.base_font = self.font
        self._wide = None
        self._set_secs_font()
        self.badge = bool(app.settings.get("zone_badge")) if hasattr(app, "settings") else False
        self.graph = None
        if self.style == "graph":
            hist = app.tel.history(self.src.history)
            if hist is not None:
                self.graph = GraphBuf(self.w, self.window, hist, self.src.history,
                                      self.src.zone, app.profile)
            else:
                self.style = "plain"
        self.invalidate()

    def pick(self, sample, words=False, below=None):
        """Largest font where `sample` fits the value box (`words`: text fonts;
        `below`: only fonts no taller than this one)."""
        fonts = self.app.fonts
        ladder = fonts.words if words else fonts.digits
        for fnt in ladder:
            if below is not None and fnt.height > below.height:
                continue
            top, bot = fonts.ink_box(fnt)
            if bot - top <= self.vh and fnt.measure(sample) <= self.vw:
                return fnt
        return ladder[-1]

    def digit_font(self):
        """The digit font of the value (None for text values): the page makes
        the cells of a row use the same size (limit())."""
        if self.sample is None or not self.app.fonts.is_digits(self.font):
            return None
        return self.font

    def limit(self, font):
        """Use no font taller than `font` (one value size per row)."""
        if self.sample is None or font is None or self.font.height <= font.height or \
                not self.app.fonts.is_digits(self.font):
            return
        self.font = self.pick(self.sample, has_letters(self.sample), font)
        self._wide = None
        self._set_secs_font()
        self.invalidate()

    def _set_secs_font(self):
        """Small digit font for the seconds of "h:mm ss" (at most half the
        value's digit height), or None when none is that small."""
        self.secs_font = None
        if self.quantity != "duration":
            return
        fonts = self.app.fonts
        top, bot = fonts.ink_box(self.font)
        lim = (bot - top) // 2
        for fnt in fonts.digits:
            if fonts.is_digits(fnt) and fnt.ascent <= lim:
                self.secs_font = fnt
                return

    def invalidate(self):
        self.dirty = True
        self._v = self
        self._has_v = False
        self.zone = -1

    # ------------------------------------------------------------ update

    def poll(self):
        """Read the source; True when the cell needs drawing."""
        app = self.app
        changed = self.dirty
        src = self.src
        v = None
        if src is not None:
            try:
                v = src.read(app.tel, app.ride)
            except (TypeError, ValueError, ZeroDivisionError, AttributeError):
                v = None
        if not self._has_v or (v is not self._v and v != self._v):
            self._v = v
            self._has_v = True
            if self.quantity == "text":
                if v is None:
                    t = "--"
                    self.text_font = self.font
                else:
                    self.text_font, t, _ = fit_text(self.text_ladder, str(v), self.vw)
                suf = ""
            else:
                t, suf = U.format(self.quantity, v, self.eff_unit, app.profile)
            if t != self.text or suf != self.suffix:
                self.text = t
                self.suffix = suf
                changed = True
            if self.zone_kind is not None and self.style != "plain":
                z = zones.zone_of(self.zone_kind, v, app.profile)
                if z is None:
                    z = -1
                if z != self.zone:
                    self.zone = z
                    if self.style == "solid" or self.badge:
                        changed = True
        if self.graph is not None and self.graph.sync():
            changed = True
        return changed

    # ------------------------------------------------------------ drawing

    def draw(self, surf):
        app = self.app
        th = app.theme
        x = self.x
        y = self.y
        w = self.w
        h = self.h
        bg = th.bg
        fg = th.fg
        cap_c = th.muted
        if self.style == "solid" and self.zone >= 0:
            pal = th.zone_line(self.zone_kind)
            z = self.zone if self.zone < len(pal) else len(pal) - 1
            bg = pal[z]
            fg = th.zone_ink(self.zone_kind)[z]
            cap_c = fg
        surf.fill_rect(x, y, w, h, bg)
        g = self.graph
        if g is not None:
            gy = y + self.cap_h
            gh = h - self.cap_h
            if gh > 4:
                kind = self.zone_kind
                surf.graph(x, gy, w, gh, g.values, g.zones, th.zone_fill(kind),
                           g.head, g.vmin, g.vmax, 0)
                surf.graph(x, gy, w, gh, g.values, g.zones, th.zone_line(kind),
                           g.head, g.vmin, g.vmax, 1)
        if self.show_caption:
            cf = self.cap_font
            cy = y + 3
            sw = 0
            if self.suffix:
                sw = cf.measure(self.suffix)
                surf.text(cf, self.suffix, x + w - PAD - sw, cy, cap_c)
                sw += 8
            if self.badge and self.style != "plain" and 0 < self.zone < len(ZONE_LABELS):
                sw += self._draw_badge(surf, cf, x + w - PAD - sw, cy, bg, fg)
            # caption in what the unit leaves: a size smaller before an
            # ellipsis (fonts.fit is cached, so redraws allocate nothing)
            ff, cap, _ = app.fonts.fit("cap", self.caption, w - 2 * PAD - sw)
            surf.text(ff, cap, x + PAD, cy + cf.ascent - ff.ascent, cap_c)
        c = fg
        if self._v is None:
            c = th.faint if self.style != "solid" or self.zone < 0 else fg
        self.draw_value(surf, c)
        self.dirty = False

    def _draw_badge(self, surf, cf, right, cy, bg, fg):
        """Zone number badge ("Z4") ending at `right` in the caption row, so the
        zone never depends on colour alone. Returns the width it took."""
        th = self.app.theme
        z = self.zone
        lab = ZONE_LABELS[z]
        lw = cf.measure(lab)
        bw = lw + 8
        bx = right - bw
        if self.style == "solid":
            box = fg                 # ink-coloured box, zone-coloured text
            ink = bg
        else:
            pal = th.zone_line(self.zone_kind)
            box = pal[z if z < len(pal) else len(pal) - 1]
            ink = th.zone_ink(self.zone_kind)[z if z < len(pal) else len(pal) - 1]
        surf.fill_rect(bx, cy + 1, bw, cf.height - 5, box)
        surf.text(cf, lab, bx + 4, cy - 1, ink)
        return bw + 6

    def draw_value(self, surf, c):
        """The value, centred in the value box. A text longer than the
        expected one steps down a size (kept for WIDE_HOLD_MS after it last
        needed it, so a value around 1000 W does not flicker between sizes);
        a duration past an hour shows h:mm with small seconds when h:mm:ss
        does not fit, or h:mm alone when the seconds would be too small."""
        app = self.app
        fonts = app.fonts
        t = self.text
        x = self.x
        w = self.w
        font = self.text_font if self.quantity == "text" else self.font
        if fonts.is_digits(font) and has_letters(t):
            font = self.pick(t, True)
        tw = font.measure(t)
        if tw > self.vw and self.quantity == "duration" and len(t) >= 7 and t[-3] == ":":
            if self._draw_hm(surf, t, font, c):
                return
        if tw > self.vw:
            # longer than the expected text (1000 W, 100 km): step down to the
            # font that fits this length with all digits 8
            font = self.pick(template(t), not fonts.is_digits(font), font)
            tw = font.measure(t)
            if fonts.is_digits(font) and font is not self.font:
                self._wide = font
                self._wide_ms = app.clock.ticks_ms()
        elif self._wide is not None and font is self.font:
            if compat.ticks_diff(app.clock.ticks_ms(), self._wide_ms) < WIDE_HOLD_MS:
                font = self._wide
                tw = font.measure(t)
            else:
                self._wide = None
        top, bot = fonts.ink_box(font)
        ty = self.vy + (self.vh - (bot - top)) // 2 - top
        surf.text(font, t, x + (w - tw) // 2, ty, c)

    def _draw_hm(self, surf, t, font, c):
        """Draw "h:mm" in `font` (or a smaller size) and the seconds in the
        small seconds font, baseline-aligned; False when nothing fits."""
        fonts = self.app.fonts
        hm = t[:-3]
        ss = t[-2:]
        sf = self.secs_font
        ladder = fonts.digits
        start = False
        for fnt in ladder:
            if fnt is font:
                start = True
            if not start or not fonts.is_digits(fnt):
                continue
            hw = fnt.measure(hm)
            sw = sf.measure(ss) + 4 if sf is not None and sf.ascent * 2 <= fnt.ascent else 0
            if hw + sw > self.vw:
                continue
            top, bot = fonts.ink_box(fnt)
            ty = self.vy + (self.vh - (bot - top)) // 2 - top
            x0 = self.x + (self.w - hw - sw) // 2
            surf.text(fnt, hm, x0, ty, c)
            if sw:
                surf.text(sf, ss, x0 + hw + 4, ty + fnt.ascent - sf.ascent, c)
            return True
        return False
