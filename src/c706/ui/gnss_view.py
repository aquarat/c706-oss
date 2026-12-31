# SPDX-License-Identifier: GPL-3.0-or-later
"""GNSS diagnostic field: sky plot, C/N0 bars and fix quality.

A large data field (source id SOURCE_ID) that draws the receiver's satellite
table (c706.devices.gnss.Sky, read from app.gnss) and adapts to its cell:

  mode   min cell (w x h)  contents
  full   280 x 340         two header lines, sky plot with PRN labels, legend,
                           bar chart with L1 / L5 side by side
  half   280 x 180         one header line, small sky plot, stats column,
                           bar chart
  bars   150 x 100         one header line, bar chart (one bar per satellite,
                           the stronger band, when L1 / L5 pairs do not fit)
  text    90 x 40          fix type and satellites, accuracy / DOP, TTFF lines

mode_for(w, h) gives the mode for a cell (None below the text minimum), so the
page editor can offer the field only where it fits. On the 320 x 448 content
area: layout 1 -> full; 2 and the wide cell of 3t -> half; 3, 4, 5, 6, 7, 8
and the narrow cells of 3t -> bars; 10 and the map strip -> text.

Sky plot: north up (field option "orient": "north", the default) or heading
up ("orient": "heading", from the `heading` channel; north up while there is
none). Rings at 0, 30 and 60 degrees elevation. One mark per satellite with
a known position: GPS circle, GLONASS square, Galileo diamond, BeiDou
triangle, QZSS inverted triangle, NavIC hexagon, SBAS small square; filled
when used in the fix, outlined when not, colour by the best C/N0.

C/N0 colours (dB-Hz): < 20 bad, 20-29 warn, 30-39 fair, >= 40 good; theme
day / night palettes. Bars of satellites not used in the fix are drawn in the
pale version of their colour. Bars are grouped by constellation (GPS,
Galileo, BeiDou, GLONASS, QZSS, NavIC, SBAS) with the constellation letter
underneath (G E C R J I S).

Header: fix type (No fix, 2D, 3D, DGPS, RTK, DR), satellites used / in view,
HDOP, PDOP, estimated accuracy (GST or HDOP x UERE, see c706.devices.gnss),
TTFF, or the acquisition time while searching. Header and stats strings go
through app.fonts.fit (docs/design/ui.md "Text that fits"): they keep their
size while they fit and step down (then shorten) when a label is longer.

Redraw: poll() compares a few ints (table version, fix type, heading step,
searching second, stale state) and allocates nothing when nothing changed.
Table-only changes redraw at most every MIN_REDRAW_MS. The header strings are
built once per redraw. Satellite marks use preallocated polygon arrays.
"""

from array import array
import math

from c706.compat import ticks_diff
from c706.devices import gnss as G
from c706.ui import theme as T
from c706.ui.text import ellipsize

SOURCE_ID = "gnss_sky"
MIN_SIZE = {"full": (280, 340), "half": (280, 180), "bars": (150, 100), "text": (90, 40)}
MODES = ("full", "half", "bars", "text")
STALE_MS = 5000
MIN_REDRAW_MS = 900
PAD = 6
SNR_FULL = 55                   # dB-Hz at the top of the bar area

# constellation order of the bar chart: GPS, Galileo, BeiDou, GLONASS, QZSS, NavIC, SBAS
_RANK = bytes((9, 0, 3, 1, 2, 4, 5, 6))
_SHORT = ("", "GPS", "GLO", "GAL", "BDS", "QZS", "IRN", "SBS")

# sin(deg) * 1024 for 0..359
_SIN = array("h", [int(round(math.sin(math.radians(d)) * 1024)) for d in range(360)])


def _sin(d):
    return _SIN[d % 360]


def _cos(d):
    return _SIN[(d + 90) % 360]


def mode_for(w, h):
    """Drawing mode for a cell of w x h pixels, or None when it is too small."""
    for m in MODES:
        mw, mh = MIN_SIZE[m]
        if w >= mw and h >= mh:
            return m
    return None


def fits(w, h):
    return mode_for(w, h) is not None


# ---- palettes ------------------------------------------------------------------

class _Pal:
    def __init__(self, th):
        bad = th.bad
        warn = th.warn
        fair = th.fair                   # per colour-vision palette (c706.ui.palette)
        good = th.ok
        self.snr = array("H", [th.faint, bad, warn, fair, good])
        self.pale = array("H", [T.blend(c, th.bg, 0.6) for c in self.snr])
        self.grid = T.blend(th.faint, th.bg, 0.45)
        self.ring = th.faint
        self.label = th.muted


_PALS = {}


def palette(th):
    p = _PALS.get(th.name)
    if p is None or p.bg != th.bg or p.th is not th:
        p = _Pal(th)
        p.bg = th.bg
        p.th = th                        # a palette change brings a new Theme
        _PALS[th.name] = p
    return p


def snr_level(snr):
    """0 none, 1 < 20, 2 20-29, 3 30-39, 4 >= 40 dB-Hz."""
    if not snr:
        return 0
    if snr < 20:
        return 1
    if snr < 30:
        return 2
    if snr < 40:
        return 3
    return 4


def fix_colour(th, code, stale):
    if stale or code == G.FIX_NONE:
        return th.bad
    if code == G.FIX_2D or code == G.FIX_DR:
        return th.warn
    return th.ok


# ---- marks ---------------------------------------------------------------------

_tri = array("h", [0] * 6)
_quad = array("h", [0] * 8)
_hexa = array("h", [0] * 12)


def mark(surf, sys, x, y, r, c, filled):
    """Constellation mark of radius r centred on x, y."""
    t = 2 if r >= 4 else 1
    if sys == G.SYS_GLONASS or sys == G.SYS_SBAS:
        if sys == G.SYS_SBAS:
            r = r * 3 // 4
        if filled:
            surf.fill_rect(x - r, y - r, 2 * r + 1, 2 * r + 1, c)
        else:
            surf.rect(x - r, y - r, 2 * r + 1, 2 * r + 1, c, t)
        return
    if sys == G.SYS_GALILEO:
        q = r + 1
        _quad[0] = x
        _quad[1] = y - q
        _quad[2] = x + q
        _quad[3] = y
        _quad[4] = x
        _quad[5] = y + q
        _quad[6] = x - q
        _quad[7] = y
        poly = _quad
    elif sys == G.SYS_BEIDOU or sys == G.SYS_QZSS:
        q = r + 1
        s = -1 if sys == G.SYS_BEIDOU else 1
        _tri[0] = x
        _tri[1] = y + s * q
        _tri[2] = x + q
        _tri[3] = y - s * (q * 3 // 4)
        _tri[4] = x - q
        _tri[5] = y - s * (q * 3 // 4)
        poly = _tri
    elif sys == G.SYS_NAVIC:
        h = r * 7 // 8
        q = r // 2
        _hexa[0] = x - q
        _hexa[1] = y - h
        _hexa[2] = x + q
        _hexa[3] = y - h
        _hexa[4] = x + r
        _hexa[5] = y
        _hexa[6] = x + q
        _hexa[7] = y + h
        _hexa[8] = x - q
        _hexa[9] = y + h
        _hexa[10] = x - r
        _hexa[11] = y
        poly = _hexa
    else:
        if filled:
            surf.circle(x, y, r, c, True)
        elif t > 1:
            surf.ring(x, y, r, t, c)
        else:
            surf.circle(x, y, r, c, False)
        return
    if filled:
        surf.fill_poly(poly, c)
    else:
        surf.polyline(poly, c, t, True)


# ---- the field -----------------------------------------------------------------

class GnssView:
    """A page cell with the FieldCell interface: setup(), invalidate(),
    poll() -> bool, draw(surf); x, y, w, h, dirty."""

    def __init__(self, app, fcfg, rect):
        self.app = app
        self.x, self.y, self.w, self.h = rect
        self.sid = fcfg.get("src", SOURCE_ID)
        self.src = None
        self.style = "plain"
        self.graph = None
        self.heading_up = fcfg.get("orient") == "heading"
        self.mode = mode_for(self.w, self.h) or "text"
        self._order = bytearray(G.MAX_SV)
        self._n = 0
        self._labels = None
        self.dirty = True
        self.text = ""
        self.setup()

    # ------------------------------------------------------------ geometry

    def setup(self):
        app = self.app
        f = app.fonts
        self.f_big = f.body_bold
        self.f_cap = f.cap
        self.f_small = f.small
        self.f_tiny = f.words[-1]
        x, y, w, h = self.x, self.y, self.w, self.h
        m = self.mode
        self.plot = None            # (cx, cy, R)
        self.bars = None            # (x, y, w, h)
        self.stats = None           # (x, y)
        cap_h = self.f_cap.ascent + 4
        tiny_h = self.f_tiny.ascent + 3
        if m == "full":
            hdr = self.f_big.ascent + self.f_small.ascent + 14
            legend = tiny_h + 2
            bar_h = max(70, (h - hdr) * 26 // 100)
            plot_h = h - hdr - legend - bar_h - tiny_h - 10
            r = (min(w - 2 * PAD - 28, plot_h) - self.f_cap.ascent - 2) // 2
            self.hdr_h = hdr
            self.plot = (x + w // 2, y + hdr + 2 + plot_h // 2, r)
            self.legend_y = y + hdr + plot_h + 6
            self.bars = (x + PAD + 18, y + h - bar_h - tiny_h - 2, w - 2 * PAD - 18, bar_h)
        elif m == "half":
            hdr = cap_h + 4
            bar_h = max(36, (h - hdr) * 30 // 100)
            plot_h = h - hdr - bar_h - tiny_h - 8
            lab = self.f_tiny.ascent
            r = (plot_h - lab - 2) // 2
            self.hdr_h = hdr
            self.plot = (x + PAD + lab // 2 + r + 2, y + hdr + 2 + plot_h // 2, r)
            self.stats = (x + PAD + lab + 2 * r + 14, y + hdr + 2)
            self.bars = (x + PAD + 18, y + h - bar_h - tiny_h - 2, w - 2 * PAD - 18, bar_h)
        elif m == "bars":
            hdr = cap_h + 4
            letters = tiny_h if h - hdr >= 90 else 0
            self.hdr_h = hdr
            self.letters = letters
            self.bars = (x + PAD, y + hdr + 2, w - 2 * PAD, h - hdr - letters - 6)
        else:
            self.hdr_h = 0
            self._text_fonts()
        self.invalidate()

    def _text_fonts(self):
        f = self.app.fonts
        avail_w = self.w - 2 * PAD
        sample = "No fix 88/88"
        best = None
        for big, small in ((f.big, f.small), (f.body_bold, f.small), (f.body, f.words[-1]),
                           (f.cap, f.words[-1]), (f.words[-1], f.words[-1])):
            if big.measure(sample) > avail_w:
                continue
            p_big = big.ascent + big.descent // 2
            p_small = small.ascent + small.descent // 2 + 2
            n = (self.h - 6 - p_big) // p_small
            if n < 0:
                continue
            best = (big, small, min(2, n))
            if n >= 1:
                break
        if best is None:
            best = (f.words[-1], f.words[-1], 0)
        self.t_big, self.t_small, self.t_lines = best

    def invalidate(self):
        self.dirty = True
        self._ver = -1
        self._fix = -1
        self._hq = -1
        self._acq = -1
        self._stale = -1
        self._drawn_ms = None

    # ------------------------------------------------------------ update

    def _gnss(self):
        return getattr(self.app, "gnss", None)

    def poll(self):
        """True when the cell needs drawing (allocates nothing otherwise)."""
        g = self._gnss()
        changed = self.dirty
        now = self.app.clock.ticks_ms()
        if g is None:
            if self._stale != 2:
                self._stale = 2
                changed = True
            return changed
        g.want_sky(now)             # GSV every fix while the sky is on screen
        stale = 1 if g.last_rx_ms is None or ticks_diff(now, g.last_rx_ms) > STALE_MS else 0
        if stale != self._stale:
            self._stale = stale
            changed = True
        if g.fix_type != self._fix:
            self._fix = g.fix_type
            changed = True
        if self.heading_up and self.plot is not None:
            hd = self.app.tel.get("heading")
            hq = -2 if hd is None else int(hd) // 5
            if hq != self._hq:
                self._hq = hq
                changed = True
        if g.ttff_s is None and not stale:
            a = g.acq_s(now)
            a = -1 if a is None else int(a)
            if a != self._acq:
                self._acq = a
                changed = True
        if g.sky.version != self._ver:
            if changed or self._drawn_ms is None or ticks_diff(now, self._drawn_ms) >= MIN_REDRAW_MS:
                changed = True
        if changed:
            self._ver = g.sky.version
            self._drawn_ms = now
        return changed

    # ------------------------------------------------------------ texts

    def _texts(self, g):
        """(fix label, sats, hdop, pdop, accuracy, ttff) strings for the header."""
        if g is None:
            return ("No GNSS", "", "", "", "", "")
        if self._stale == 1:
            fix = "No data"
        else:
            fix = G.fix_label(g.fix_type)
        used = g.sats_used()
        view = g.sats_view or g.sky.n
        sats = "%d/%d" % (used, view)
        hdop = "HDOP --" if g.hdop is None or g.fix_type == G.FIX_NONE else "HDOP %.1f" % g.hdop
        pdop = "PDOP --" if g.pdop is None or g.fix_type == G.FIX_NONE else "PDOP %.1f" % g.pdop
        acc = g.est_acc
        if acc is None or g.fix_type == G.FIX_NONE:
            acc_t = "\u00b1-- m"
        else:
            imperial = getattr(self.app.profile, "units", "metric") == "imperial"
            if imperial:
                acc *= 3.28084
            u = "ft" if imperial else "m"
            acc_t = ("\u00b1%.1f %s" % (acc, u)) if acc < 9.95 else ("\u00b1%d %s" % (int(acc + 0.5), u))
        if g.ttff_s is not None:
            t = int(g.ttff_s + 0.5)
            ttff = "TTFF %d s" % t if t < 100 else "TTFF %d:%02d" % (t // 60, t % 60)
        elif self._stale == 1:
            ttff = ""
        else:
            a = g.acq_s()
            a = 0 if a is None else int(a)
            ttff = "Searching %d:%02d" % (a // 60, a % 60)
        return (fix, sats, hdop, pdop, acc_t, ttff)

    # ------------------------------------------------------------ drawing

    def draw(self, surf):
        app = self.app
        th = app.theme
        pal = palette(th)
        g = self._gnss()
        x, y, w, h = self.x, self.y, self.w, self.h
        surf.set_clip(x, y, w, h)
        surf.fill_rect(x, y, w, h, th.bg)
        tx = self._texts(g)
        self.text = tx[0]
        stale = g is None or self._stale == 1
        self._ink = th.faint if stale else th.fg
        fcol = fix_colour(th, -1 if g is None else g.fix_type, stale)
        if self.mode == "text":
            self._draw_text(surf, th, tx, fcol)
        else:
            self._draw_header(surf, th, tx, fcol, g)
            if g is not None:
                self._sort(g.sky)
                if self.plot is not None:
                    self._draw_plot(surf, th, pal, g.sky, stale)
                if self.mode == "full":
                    self._draw_legend(surf, th, pal, g.sky)
                if self.stats is not None:
                    self._draw_stats(surf, th, tx, g)
                self._draw_bars(surf, th, pal, g.sky, stale)
        surf.clear_clip()
        self.dirty = False

    def _draw_header(self, surf, th, tx, fcol, g):
        x = self.x + PAD
        y = self.y + 3
        right = self.x + self.w - PAD
        fonts = self.app.fonts
        avail = right - x
        if self.mode == "full":
            fb = self.f_big
            # fix, satellites and accuracy on one line with 14 px gaps: the
            # largest body_bold size that holds all three (ui.md "Text that fits")
            if fb.measure(tx[0]) + fb.measure(tx[1]) + fb.measure(tx[4]) + 28 > avail:
                fb = fonts.fit("body_bold", tx[0] + tx[1] + tx[4], avail - 28)[0]
            yb = y + self.f_big.ascent - fb.ascent
            adv = surf.text(fb, tx[0], x, yb, fcol)
            surf.text(fb, tx[1], x + adv + 14, yb, self._ink)
            aw = fb.measure(tx[4])
            surf.text(fb, tx[4], right - aw, yb, self._ink)
            y2 = y + self.f_big.ascent + 8
            line = tx[2] + "   " + tx[3] + "   " + tx[5]
            fs, line, _ = fonts.fit("small", line, avail)
            surf.text(fs, line, x, y2 + self.f_small.ascent - fs.ascent, th.muted)
            return
        fc = self.f_cap
        half = self.mode == "half"
        # fix and satellites (and HDOP in half cells) from the left, accuracy
        # right-aligned; 10 px gaps. Step the caption size down to keep them
        # apart; in half cells HDOP goes first, in bars cells the accuracy.
        show_hdop = half
        need = fc.measure(tx[0]) + fc.measure(tx[1]) + 10
        if half:
            need += fc.measure(tx[2]) + fc.measure(tx[4]) + 20
        if need > avail:
            if half:
                fc = fonts.fit("cap", tx[0] + tx[1] + tx[2] + tx[4], avail - 30)[0]
                if fc.measure(tx[0] + tx[1] + tx[2] + tx[4]) + 30 > avail:
                    show_hdop = False
            else:
                fc = fonts.fit("cap", tx[0] + tx[1], avail - 10)[0]
        yc = y + self.f_cap.ascent - fc.ascent
        adv = surf.text(fc, tx[0], x, yc, fcol)
        xx = x + adv + 10
        xx += surf.text(fc, tx[1], xx, yc, self._ink) + 10
        if show_hdop:
            xx += surf.text(fc, tx[2], xx, yc, self._ink) + 10
        aw = fc.measure(tx[4])
        if xx + aw <= right:
            surf.text(fc, tx[4], right - aw, yc, self._ink)

    def _draw_text(self, surf, th, tx, fcol):
        big = self.t_big
        small = self.t_small
        x = self.x + PAD
        p_big = big.ascent + big.descent // 2
        p_small = small.ascent + small.descent // 2 + 2
        total = p_big + self.t_lines * p_small
        y = self.y + (self.h - total) // 2
        avail = self.w - 2 * PAD
        fonts = self.app.fonts
        fb = big
        sp = big.measure(" ")
        if big.measure(tx[0]) + sp + big.measure(tx[1]) > avail:
            # a longer label than the sample ("RTK float", "No GNSS"): step
            # down the ladder that starts with this font
            for role in ("big", "body_bold", "body", "cap"):
                if fonts.ladders[role][0] is big:
                    fb = fonts.fit(role, tx[0] + " " + tx[1], avail)[0]
                    sp = fb.measure(" ")
                    break
        label = tx[0]
        sats = fb.measure(label) + sp + fb.measure(tx[1]) <= avail
        if not sats and fb.measure(label) > avail:
            label = ellipsize(fb, label, avail)
        yb = y + big.ascent - fb.ascent
        adv = surf.text(fb, label, x, yb, fcol)
        if sats:
            surf.text(fb, tx[1], x + adv + sp, yb, self._ink)
        y += p_big
        if self.t_lines >= 1:
            self._fit_line(surf, small, tx[4] + "  " + tx[2], x, y, avail, self._ink)
            y += p_small
        if self.t_lines >= 2 and tx[5]:
            self._fit_line(surf, small, tx[5], x, y, avail, th.muted)

    def _fit_line(self, surf, font, s, x, y, avail, c):
        """One line in `font` (or a smaller size of the small role) within avail px."""
        fonts = self.app.fonts
        if font is fonts.small:
            f, s, _ = fonts.fit("small", s, avail)
        else:
            # cells too small for the 16 px floor keep their own font, shortened
            f = font
            if f.measure(s) > avail:
                s = ellipsize(f, s, avail)
        surf.text(f, s, x, y + font.ascent - f.ascent, c)

    def _draw_stats(self, surf, th, tx, g):
        x, y = self.stats
        fs = self.f_small
        pitch = fs.ascent + 6
        avail = self.x + self.w - PAD - x
        self._fit_line(surf, fs, tx[3], x, y, avail, self._ink)
        y += pitch
        vd = "VDOP --" if g.vdop is None or g.fix_type == G.FIX_NONE else "VDOP %.1f" % g.vdop
        self._fit_line(surf, fs, vd, x, y, avail, self._ink)
        y += pitch
        if tx[5]:
            self._fit_line(surf, fs, tx[5], x, y, avail, self._ink)
            y += pitch
        meth = g.acc_method
        if meth is not None and g.fix_type != G.FIX_NONE:
            surf.text(self.f_tiny, "accuracy from " + meth, x, y, th.muted)
            y += self.f_tiny.ascent + 6
        self._legend_rows(surf, th, g.sky, x, y, self.x + self.w - PAD,
                          self.bars[1] - self.f_tiny.ascent - 4)

    def _legend_rows(self, surf, th, sky, x0, y, right, bottom):
        ft = self.f_tiny
        x = x0
        present = 0
        for i in range(G.MAX_SV):
            if sky.sys[i]:
                present |= 1 << sky.sys[i]
        r = 4
        for s in (1, 3, 4, 2, 5, 6, 7):
            if not present & (1 << s):
                continue
            wd = 2 * r + 4 + ft.measure(_SHORT[s]) + 8
            if x + wd > right:
                x = x0
                y += ft.ascent + 6
            if y + ft.ascent > bottom:
                return
            mark(surf, s, x + r, y + ft.ascent // 2 + 1, r, th.muted, True)
            surf.text(ft, _SHORT[s], x + 2 * r + 4, y, th.muted)
            x += wd

    def _draw_legend(self, surf, th, pal, sky):
        right = self.x + self.w - PAD
        if sky.multiband:
            ft = self.f_tiny
            lab = "bars L1 | L5"
            lw = ft.measure(lab)
            surf.text(ft, lab, right - lw, self.legend_y, th.muted)
            right -= lw + 8
        self._legend_rows(surf, th, sky, self.x + PAD + 18, self.legend_y, right,
                          self.legend_y + self.f_tiny.ascent + 2)

    # ------------------------------------------------------------ sky plot

    def _draw_plot(self, surf, th, pal, sky, stale):
        cx, cy, R = self.plot
        rot = 0
        if self.heading_up:
            hd = self.app.tel.get("heading")
            if hd is not None:
                rot = int(hd) % 360
        surf.circle(cx, cy, R * 2 // 3, pal.grid, False)
        surf.circle(cx, cy, R // 3, pal.grid, False)
        for d in (0, 90):
            a = d - rot
            dx = R * _sin(a) >> 10
            dy = R * _cos(a) >> 10
            surf.line(cx - dx, cy + dy, cx + dx, cy - dy, pal.grid, 1)
        surf.ring(cx, cy, R, 2, pal.ring)
        fc = self.f_cap if R >= 90 else self.f_tiny
        ri = R                      # labels sit on the horizon ring
        for k in range(4):
            a = k * 90 - rot
            lab = "NESW"[k]
            lw = fc.measure(lab)
            px = cx + (ri * _sin(a) >> 10) - lw // 2
            py = cy - (ri * _cos(a) >> 10) - fc.ascent // 2 - 1
            surf.fill_rect(px - 2, py + 1, lw + 4, fc.ascent + 1, th.bg)
            surf.text(fc, lab, px, py, th.fg if k == 0 else th.muted)
        rr = 6 if R >= 90 else 4
        labels = self.mode == "full"
        if labels and self._labels is None:
            self._labels = [str(i) for i in range(200)]
        ft = self.f_tiny
        for pass_used in (0, 1):
            for j in range(self._n):
                i = self._order[j]
                el = sky.el[i]
                az = sky.az[i]
                if el == G.NO_EL or az == G.NO_AZ:
                    continue
                used = sky.used[i] and not stale
                if (1 if used else 0) != pass_used:
                    continue
                r = R * (90 - el) // 90
                a = az - rot
                px = cx + (r * _sin(a) >> 10)
                py = cy - (r * _cos(a) >> 10)
                lvl = 0 if stale else snr_level(sky.best_snr(i))
                c = pal.snr[lvl]
                mark(surf, sky.sys[i], px, py, rr, c, used)
                if labels:
                    p = sky.prn[i]
                    if p < 200:
                        surf.text(ft, self._labels[p], px + rr + 2, py - ft.ascent // 2 - 1, pal.label)

    # ------------------------------------------------------------ bars

    def _sort(self, sky):
        """Slots in chart order into self._order (insertion sort, no allocation)."""
        n = 0
        order = self._order
        for i in range(G.MAX_SV):
            s = sky.sys[i]
            if not s:
                continue
            k = _RANK[s] * 256 + sky.prn[i]
            j = n
            while j > 0:
                o = order[j - 1]
                if _RANK[sky.sys[o]] * 256 + sky.prn[o] <= k:
                    break
                order[j] = o
                j -= 1
            order[j] = i
            n += 1
        self._n = n

    def _draw_bars(self, surf, th, pal, sky, stale):
        bx, by, bw, bh = self.bars
        base = by + bh
        n = self._n
        ft = self.f_tiny
        axis = self.mode != "bars"
        # grid at 20, 30, 40 dB-Hz
        for db in (20, 30, 40):
            gy = base - db * bh // SNR_FULL
            surf.hline(bx, gy, bw, pal.grid)
            if axis and db != 30:
                lab = "20" if db == 20 else "40"
                surf.text(ft, lab, bx - ft.measure(lab) - 3, gy - ft.ascent // 2 - 1, pal.label)
        surf.hline(bx, base, bw, pal.ring)
        if n == 0:
            msg = "No satellites"
            mw = ft.measure(msg)
            surf.text(ft, msg, bx + (bw - mw) // 2, by + bh // 2 - ft.ascent // 2, th.muted)
            return
        groups = 0
        last = -1
        for j in range(n):
            s = sky.sys[self._order[j]]
            if s != last:
                groups += 1
                last = s
        gap = 6 if bw >= 250 else 3
        avail = bw - gap * (groups - 1)
        slot = avail // n
        if slot > 22:
            slot = 22
        if slot < 2:
            slot = 2
            n = max(1, (avail // 2))
            if n > self._n:
                n = self._n
        pair = sky.multiband and slot >= 5
        if pair:
            sub = (slot - 1) // 2
        width = slot * n + gap * (groups - 1)
        x = bx + (bw - width) // 2
        last = -1
        gx0 = x
        letters = self.mode != "bars" or self.letters
        ly = base + 2
        for j in range(n):
            i = self._order[j]
            s = sky.sys[i]
            if s != last:
                if last >= 0:
                    if letters:
                        self._group_letter(surf, ft, last, gx0, x, ly, pal.label)
                    x += gap
                gx0 = x
                last = s
            used = sky.used[i] and not stale
            if pair:
                self._bar(surf, pal, x, base, sub, bh, sky.snr[2 * i], used, stale)
                self._bar(surf, pal, x + sub, base, sub, bh, sky.snr[2 * i + 1], used, stale)
            else:
                self._bar(surf, pal, x, base, slot - 1 if slot > 2 else slot, bh,
                          sky.best_snr(i), used, stale)
            x += slot
        if letters and last >= 0:
            self._group_letter(surf, ft, last, gx0, x, ly, pal.label)

    def _bar(self, surf, pal, x, base, w, bh, snr, used, stale):
        if w < 1:
            w = 1
        if not snr:
            surf.fill_rect(x, base - 2, w, 2, pal.grid)
            return
        v = snr if snr < SNR_FULL else SNR_FULL
        hh = v * bh // SNR_FULL
        if hh < 2:
            hh = 2
        lvl = 0 if stale else snr_level(snr)
        c = pal.snr[lvl] if used else pal.pale[lvl]
        surf.fill_rect(x, base - hh, w, hh, c)

    def _group_letter(self, surf, ft, s, x0, x1, y, c):
        lab = G.SYS_LETTERS[s]
        lw = ft.measure(lab)
        if x1 - x0 >= lw:
            surf.text(ft, lab, x0 + (x1 - x0 - lw) // 2, y, c)
