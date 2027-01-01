# SPDX-License-Identifier: GPL-3.0-or-later
"""GNSS page: the receiver's state on a whole page (pages.json {"type":
"gnss"}, optional "orient": "heading"; decision 261231-195,
docs/design/gnss-page.md).

  header      FIX (No fix / 2D / 3D / DGPS ...), USED / IN VIEW, FIX FOR (or
              FIX LOST, SEARCHING) as m:ss, TTFF
  sky plot    rings at 0, 30, 60 degrees elevation, N E S W on the horizon,
              north up or heading up; one mark per satellite with a known
              position: shape and colour by constellation (GPS circle,
              GLONASS square, Galileo diamond, BeiDou triangle, QZSS inverted
              triangle, NavIC hexagon, SBAS small square), filled = used in
              the fix, outline = not used; its number beside it
  accuracy    the horizontal error drawn to scale in a north-up box: the GST
              1-sigma error ellipse while the receiver sends GST, else a circle
              of HDOP x UERE (an estimate, labelled as one); the radius in m
              (ft for imperial profiles), the scale ring, then HDOP, PDOP, VDOP
  systems     per constellation the receiver searches: mark, name, used /
              in view; "off" for one switched off (Menu > GNSS)
  C/N0        one column per satellite in chart order (GPS, Galileo, BeiDou,
              GLONASS, QZSS, NavIC, SBAS), L1 in the upper chart and L5 in the
              lower one when the receiver reports L5; grid at 20, 30, 40 dB-Hz;
              constellation colour, pale when not used in the fix

SatellitesScreen shows the same drawing from Menu > GNSS > Satellites, under
a title bar, for riders without a GNSS page (decision 270101-105700-202).

The view (GnssPageView) reuses the field's poll rules (c706.ui.gnss_view):
nothing is allocated between changes; a table change redraws at most every
MIN_REDRAW_MS; a new second of the fix time redraws only the header.
"""

from array import array

from c706 import input as I
from c706.compat import ticks_diff
from c706.devices import gnss as G
from c706.ui import gnss_view as V
from c706.ui import layouts
from c706.ui import theme as T
from c706.ui.pages.base import Page, bars_item
from c706.ui.screen import Screen

PAD = 6
HDR_H = 54
SYS_H = 40
COL_W = (76, 94, 86, 52)       # header columns (px; the last takes the rest)
BOX = 94                       # accuracy column width and largest box (px)
BOX_MIN = 64
PLOT_MAX = 226
PLOT_NEED = BOX_MIN + 150      # the accuracy column with its three DOP lines
BARS_MIN = 70                  # the C/N0 charts and their letters
# radius of the scale ring, m: the smallest that holds the error
SPANS = (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000)
SPANS_FT = (5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000)
ELL_N = 24                     # points of the error ellipse
# systems row order, as the bar chart
ROW_SYS = (G.SYS_GPS, G.SYS_GALILEO, G.SYS_BEIDOU, G.SYS_GLONASS, G.SYS_QZSS, G.SYS_NAVIC)
_NAMES = ("", "GPS", "GLONASS", "Galileo", "BeiDou", "QZSS", "NavIC", "SBAS")
_ABBR = ("", "GPS", "GLO", "GAL", "BDS", "QZS", "IRN", "SBS")
FT = 3.28084

_ell = array("h", [0] * (2 * ELL_N))


def mmss(s):
    """m:ss below an hour, h:mm after; '--' for None."""
    if s is None:
        return "--"
    s = int(s)
    if s < 3600:
        return "%d:%02d" % (s // 60, s % 60)
    return "%dh%02d" % (s // 3600, (s // 60) % 60)


def span_for(r, spans):
    """Scale ring radius for an error of r (same unit as spans)."""
    for v in spans:
        if r <= v * 0.9:
            return v
    return spans[-1]


class GnssPageView(V.GnssView):
    """The page's drawing; the field's poll() and header texts."""

    def __init__(self, app, cfg, y0, h):
        self._sec = -1
        self._shade_th = None
        self._pale = self._dim = None
        self._fills = {}
        self.head_only = False
        V.GnssView.__init__(self, app, cfg, (0, y0, layouts.SCREEN_W, h))
        self.mode = "page"

    def setup(self):
        f = self.app.fonts
        self.f_val = f.body_bold
        self.f_cap = f.cap
        self.f_small = f.small
        self.f_tiny = f.words[-1]
        x, y, w, h = self.x, self.y, self.w, self.h
        self.hdr = (x, y, w, HDR_H)
        top = y + HDR_H + 2
        bottom = y + h
        # the rest is shared by the plot (with the accuracy column), the
        # systems row and the C/N0 charts
        rest = bottom - top
        bars_h = max(BARS_MIN, rest * 32 // 100)
        plot_h = rest - SYS_H - bars_h - 4
        if plot_h < PLOT_NEED:
            # shorter pages (the HR / power bars on): the charts give way first,
            # so the accuracy column keeps its three DOP lines
            plot_h = min(PLOT_NEED, rest - SYS_H - BARS_MIN - 4)
            bars_h = rest - SYS_H - plot_h - 4
        if plot_h > PLOT_MAX:
            bars_h += plot_h - PLOT_MAX
            plot_h = PLOT_MAX
        # the accuracy box gives way to the lines under it on shorter pages
        bs = plot_h - (PLOT_NEED - BOX_MIN)
        self.bs = BOX if bs > BOX else (BOX_MIN if bs < BOX_MIN else bs)
        r = (min(plot_h, w - BOX - 3 * PAD) - 8) // 2
        self.plot = (x + PAD + r + 4, top + plot_h // 2, r)
        self.plot_rect = (x, top, w - BOX - 2 * PAD, plot_h)
        self.box = (x + w - BOX - PAD + (BOX - self.bs) // 2, top + 2)
        self.right = (x + w - BOX - PAD, top, BOX, plot_h)
        self.sys_y = top + plot_h + 2
        self.bars = (x + PAD + 20, self.sys_y + SYS_H + 4, w - 2 * PAD - 20 - 18,
                     bottom - (self.sys_y + SYS_H + 4) - self.f_tiny.ascent - 4)
        self.stats = None
        self.invalidate()

    def invalidate(self):
        V.GnssView.invalidate(self)
        self._sec = -1
        self.head_only = False

    # ------------------------------------------------------------ update

    def poll(self):
        """True when something needs drawing; .head_only when only the
        header's time moved on."""
        changed = V.GnssView.poll(self)
        g = self._gnss()
        sec = -1
        if g is not None and self._stale == 0:
            # whole seconds of fix_age_s() without its float and tuple (no
            # heap use per poll on MicroPython)
            now = g.ticks()
            if g.fix_type != G.FIX_NONE and g.fix_start_ms is not None:
                sec = ticks_diff(now, g.fix_start_ms) // 1000 * 2 + 1
            elif g.fix_last_ms is not None:
                sec = ticks_diff(now, g.fix_last_ms) // 1000 * 2
        tick = sec != self._sec
        self._sec = sec
        self.head_only = tick and not changed
        return changed or tick

    # ------------------------------------------------------------ texts

    def head_texts(self, g):
        """((caption, value) x 4) of the header."""
        if g is None:
            return (("FIX", "No GNSS"), ("USED/VIEW", "--"), ("FIX FOR", "--"), ("TTFF", "--"))
        stale = self._stale == 1
        fix = "No data" if stale else G.fix_label(g.fix_type)
        sats = "%d/%d" % (g.sats_used(), g.sats_view or g.sky.n)
        held, s = g.fix_age_s()
        if stale:
            age = ("FIX FOR", "--")
        elif held:
            age = ("FIX FOR", mmss(s))
        elif s is not None:
            age = ("FIX LOST", mmss(s))
        else:
            a = g.acq_s()
            age = ("SEARCH", mmss(a if a is not None else 0))
        if g.ttff_s is not None:
            t = int(g.ttff_s + 0.5)
            ttff = "%d s" % t if t < 100 else mmss(t)
        else:
            ttff = "--"
        return (("FIX", fix), ("USED/VIEW", sats), age, ("TTFF", ttff))

    def acc_texts(self, g):
        """(radius text, source line 1, line 2) for the accuracy box: the
        receiver's GST error (1 sigma), or the HDOP x UERE estimate."""
        imperial = getattr(self.app.profile, "units", "metric") == "imperial"
        u = "ft" if imperial else "m"
        acc = g.est_acc if g is not None and g.fix_type != G.FIX_NONE and self._stale != 1 else None
        if acc is None:
            return "\u00b1-- " + u, "no fix", ""
        if imperial:
            acc *= FT
        t = ("\u00b1%.1f %s" % (acc, u)) if acc < 9.95 else ("\u00b1%d %s" % (int(acc + 0.5), u))
        if g.acc_method == "GST":
            return t, "receiver (GST)", "1 sigma"
        return t, "estimate", "HDOP x %d m" % int(G.UERE_M)

    # ------------------------------------------------------------ drawing

    def draw(self, surf):
        app = self.app
        th = app.theme
        g = self._gnss()
        x, y, w, h = self.x, self.y, self.w, self.h
        stale = g is None or self._stale == 1
        self._ink = th.faint if stale else th.fg
        if self.head_only:
            surf.set_clip(x, y, w, HDR_H)
            self._draw_head(surf, th, g, stale)
            surf.clear_clip()
            self.head_only = False
            self.dirty = False
            return
        surf.set_clip(x, y, w, h)
        surf.fill_rect(x, y, w, h, th.bg)
        self._draw_head(surf, th, g, stale)
        surf.hline(x + PAD, y + HDR_H, w - 2 * PAD, th.divider)
        if g is None:
            ft = self.f_small
            msg = "No GNSS receiver"
            surf.text(ft, msg, x + (w - ft.measure(msg)) // 2, y + h // 2, th.muted)
        else:
            pal = V.palette(th)
            cols = th.system_colours()
            self._shades(th, cols)
            self._sort(g.sky)
            self._draw_sky(surf, th, pal, cols, g.sky, stale)
            self._draw_acc(surf, th, pal, g, stale)
            self._draw_systems(surf, th, cols, g, stale)
            self._draw_cn0(surf, th, pal, cols, g.sky, stale)
        surf.clear_clip()
        self.text = self.head_texts(g)[0][1]
        self.dirty = False

    def _draw_head(self, surf, th, g, stale):
        x, y, w, _h = self.hdr
        surf.fill_rect(x, y, w, HDR_H - 1, th.bg)
        tx = self.head_texts(g)
        fonts = self.app.fonts
        fcol = V.fix_colour(th, -1 if g is None else g.fix_type, stale)
        cx = x + PAD
        for k in range(len(COL_W)):
            cap, val = tx[k]
            cw = COL_W[k] if k < len(COL_W) - 1 else x + w - PAD - cx
            avail = cw - 4
            fc, cap, _ = fonts.fit("cap", cap, avail)
            surf.text(fc, cap, cx, y + 3, th.muted)
            fv, val, _ = fonts.fit("body_bold", val, avail)
            yv = y + 20 + self.f_val.ascent - fv.ascent
            surf.text(fv, val, cx, yv, fcol if k == 0 else self._ink)
            cx += cw
        self.text = tx[0][1]

    # sky plot ------------------------------------------------------

    def _draw_sky(self, surf, th, pal, cols, sky, stale):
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
            dx = R * V._sin(a) >> 10
            dy = R * V._cos(a) >> 10
            surf.line(cx - dx, cy + dy, cx + dx, cy - dy, pal.grid, 1)
        surf.ring(cx, cy, R, 2, pal.ring)
        fc = self.f_cap
        for k in range(4):
            a = k * 90 - rot
            lab = "NESW"[k]
            lw = fc.measure(lab)
            px = cx + (R * V._sin(a) >> 10) - lw // 2
            py = cy - (R * V._cos(a) >> 10) - fc.ascent // 2 - 1
            surf.fill_rect(px - 2, py + 1, lw + 4, fc.ascent + 1, th.bg)
            surf.text(fc, lab, px, py, th.fg if k == 0 else th.muted)
        if self._labels is None:
            self._labels = [str(i) for i in range(200)]
        ft = self.f_tiny
        # key in the lower left corner of the plot square, under the marks
        lx = self.plot_rect[0] + PAD
        ly = self.plot_rect[1] + self.plot_rect[3] - 2 * ft.ascent - 8
        V.mark(surf, G.SYS_GPS, lx + 4, ly + ft.ascent // 2 + 1, 4, th.muted, True)
        surf.text(ft, "used", lx + 11, ly, th.muted)
        ly += ft.ascent + 5
        V.mark(surf, G.SYS_GPS, lx + 4, ly + ft.ascent // 2 + 1, 4, th.muted, False)
        surf.text(ft, "not used", lx + 11, ly, th.muted)
        rr = 6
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
                px = cx + (r * V._sin(a) >> 10)
                py = cy - (r * V._cos(a) >> 10)
                s = sky.sys[i]
                c = th.faint if stale else cols[s]
                if not used and not stale and not sky.snr[2 * i] and not sky.snr[2 * i + 1]:
                    c = self._dim[s]                # listed, not tracked
                V.mark(surf, s, px, py, rr, c, used)
                p = sky.prn[i]
                if p < 200:
                    surf.text(ft, self._labels[p], px + rr + 2, py - ft.ascent // 2 - 1, pal.label)

    # accuracy ------------------------------------------------------

    def _draw_acc(self, surf, th, pal, g, stale):
        bx, by = self.box
        B = self.bs
        half = B // 2
        cx = bx + half
        cy = by + half
        ft = self.f_tiny
        surf.rect(bx, by, B, B, pal.grid, 1)
        surf.hline(bx + 1, cy, B - 2, pal.grid)
        surf.line(cx, by + 1, cx, by + B - 2, pal.grid, 1)
        surf.text(ft, "N", cx + 3, by + 2, th.muted)
        imperial = getattr(self.app.profile, "units", "metric") == "imperial"
        k = FT if imperial else 1.0
        acc = g.est_acc if g.fix_type != G.FIX_NONE and not stale else None
        rpx = half - 4                      # the scale ring
        gst = acc is not None and g.acc_method == "GST" and g.gst_smaj is not None \
            and g.gst_smin is not None and g.gst_orient is not None
        big = acc
        if gst:
            big = max(g.gst_smaj, g.gst_smin, acc)
        if acc is not None:
            span = span_for(big * k, SPANS_FT if imperial else SPANS)
            scale = rpx / (span / k)        # px per m
            col = V.fix_colour(th, g.fix_type, False)
            fill = self._fill_for(th, col)
            if gst:
                self._ellipse(cx, cy, g.gst_smaj * scale, g.gst_smin * scale, g.gst_orient)
                surf.fill_poly(_ell, fill)
                surf.polyline(_ell, col, 2, True)
            else:
                r = int(acc * scale + 0.5)
                if r < 2:
                    r = 2
                surf.circle(cx, cy, r, fill, True)
                surf.ring(cx, cy, r, 2, col)
            surf.circle(cx, cy, rpx, th.muted, False)
            lab = "%d %s" % (span, "ft" if imperial else "m")
            surf.text(ft, lab, bx + B - 3 - ft.measure(lab), by + B - ft.ascent - 3, th.muted)
        surf.fill_rect(cx - 1, cy - 1, 3, 3, th.fg)
        bx = self.right[0]
        t, src1, src2 = self.acc_texts(g)
        fonts = self.app.fonts
        y = by + B + 3
        fv, t, tw = fonts.fit("body_bold", t, BOX + PAD)
        surf.text(fv, t, bx + (BOX - tw) // 2, y + self.f_val.ascent - fv.ascent, self._ink)
        y += self.f_val.ascent + 7
        for src in (src1, src2):
            if src:
                if ft.measure(src) > BOX + PAD:
                    from c706.ui.text import ellipsize
                    src = ellipsize(ft, src, BOX + PAD)
                surf.text(ft, src, bx + (BOX - ft.measure(src)) // 2, y, th.muted)
            y += ft.ascent + 4
        y += 3
        fs = self.f_small
        bottom = self.right[1] + self.right[3]
        for name, v in (("HDOP", g.hdop), ("PDOP", g.pdop), ("VDOP", g.vdop)):
            if y + fs.ascent > bottom:
                break
            s = "%s %s" % (name, "--" if v is None or g.fix_type == G.FIX_NONE or stale
                           else "%.1f" % v)
            self._fit_line(surf, fs, s, bx, y, BOX + PAD, self._ink)
            y += fs.ascent + 2

    def _shades(self, th, cols):
        """Pale (not used) and dim (listed, not tracked) versions of the
        constellation colours, made once per theme (no heap use per draw)."""
        if self._shade_th is th:
            return
        self._shade_th = th
        self._pale = array("H", [T.blend(c, th.bg, 0.6) for c in cols])
        self._dim = array("H", [T.blend(c, th.bg, 0.55) for c in cols])
        self._fills = {}

    def _fill_for(self, th, col):
        f = self._fills.get(col)
        if f is None:
            f = T.blend(col, th.bg, 0.72)
            self._fills[col] = f
        return f

    def _ellipse(self, cx, cy, a, b, orient):
        """Error ellipse into _ell: semi-major a px along `orient` degrees
        clockwise from north, semi-minor b px. Integer arithmetic on the sine
        table after the first step (no float per point)."""
        o = int(orient + 0.5)
        so = V._sin(o)
        co = V._cos(o)
        ai = int(a * 16 + 0.5)              # 1/16 px
        bi = int(b * 16 + 0.5)
        for k in range(ELL_N):
            t = k * 360 // ELL_N
            u = ai * V._cos(t)              # along the major axis, 1/16 px << 10
            v = bi * V._sin(t)
            # major axis direction (east = sin, north = cos); screen y down
            ex = (u * so + v * co) >> 18    # (1/16 px) << 20 -> px << 6
            ny = (u * co - v * so) >> 18
            _ell[2 * k] = cx + ((ex + 32) >> 6)
            _ell[2 * k + 1] = cy - ((ny + 32) >> 6)

    # systems row ---------------------------------------------------

    def _draw_systems(self, surf, th, cols, g, stale):
        sky = g.sky
        present = 0
        for i in range(G.MAX_SV):
            if sky.sys[i]:
                present |= 1 << sky.sys[i]
        want = g.systems if g.systems is not None else g.systems_want
        n = 0
        for s in ROW_SYS:
            if self._row_shows(s, present, want):
                n += 1
        if n == 0:
            return
        x0 = self.x + PAD
        cw = (self.w - 2 * PAD) // n
        y = self.sys_y
        ft = self.f_tiny
        fonts = self.app.fonts
        names = _NAMES
        for s in ROW_SYS:
            if self._row_shows(s, present, want) and ft.measure(_NAMES[s]) > cw - 16:
                names = _ABBR
                break
        k = 0
        for s in ROW_SYS:
            if not self._row_shows(s, present, want):
                continue
            x = x0 + k * cw
            k += 1
            on = want is None or want & (1 << s) or present & (1 << s)
            c = cols[s] if on and not stale else th.faint
            V.mark(surf, s, x + 5, y + ft.ascent // 2 + 2, 5, c, True)
            surf.text(ft, names[s], x + 14, y + 1, th.muted)
            if on:
                used = 0
                seen = 0
                for i in range(G.MAX_SV):
                    if sky.sys[i] == s:
                        seen += 1
                        if sky.used[i]:
                            used += 1
                val = "%d/%d" % (0 if stale else used, seen)
            else:
                val = "off"
            fv, val, _ = fonts.fit("cap", val, cw - 4)
            surf.text(fv, val, x, y + ft.ascent + 6, self._ink if on else th.faint)

    def _row_shows(self, s, present, want):
        if present & (1 << s):
            return True
        if want is None:
            return s in (G.SYS_GPS, G.SYS_GLONASS, G.SYS_GALILEO, G.SYS_BEIDOU)
        # switched off: shown as off (the four main systems), or searched
        if s in (G.SYS_GPS, G.SYS_GLONASS, G.SYS_GALILEO, G.SYS_BEIDOU):
            return True
        return bool(want & (1 << s)) and s != G.SYS_QZSS

    # C/N0 charts ---------------------------------------------------

    def _draw_cn0(self, surf, th, pal, cols, sky, stale):
        bx, by, bw, bh = self.bars
        ft = self.f_tiny
        two = sky.multiband
        gap = 6
        ch = (bh - gap) // 2 if two else bh
        n = self._n
        rows = ((0, by, "L1"), (1, by + ch + gap, "L5")) if two else ((0, by, "C/N0"),)
        for band, top, lab in rows:
            base = top + ch
            for db in (20, 30, 40):
                gy = base - db * ch // V.SNR_FULL
                surf.hline(bx, gy, bw, pal.grid)
                if db != 30:
                    surf.text(ft, "%d" % db, bx + bw + 3, gy - ft.ascent // 2 - 1, pal.label)
            surf.hline(bx, base, bw, pal.ring)
            lw = ft.measure(lab)
            if two:
                surf.text(ft, lab, bx - lw - 4, top + (ch - ft.ascent) // 2, th.muted)
            else:
                surf.text(ft, "dB", bx - ft.measure("dB") - 4, top + ch // 2 - ft.ascent, th.muted)
                surf.text(ft, "Hz", bx - ft.measure("Hz") - 4, top + ch // 2 + 1, th.muted)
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
        gg = 5
        slot = (bw - gg * (groups - 1)) // n
        if slot > 16:
            slot = 16
        if slot < 2:
            slot = 2
        width = slot * n + gg * (groups - 1)
        x = bx + (bw - width) // 2
        if x < bx:
            x = bx
        bar = slot - 1 if slot > 2 else slot
        last = -1
        gx0 = x
        ly = by + bh + 2
        for j in range(n):
            i = self._order[j]
            s = sky.sys[i]
            if s != last:
                if last >= 0:
                    self._group_letter(surf, ft, last, gx0, x, ly, pal.label)
                    x += gg
                gx0 = x
                last = s
            if x + bar > bx + bw:
                break
            used = sky.used[i] and not stale
            c = th.faint if stale else cols[s]
            if not used and not stale:
                c = self._pale[s]
            for band, top, _lab in rows:
                self._col(surf, pal, x, top + ch, bar, ch, sky.snr[2 * i + band], c)
            x += slot
        if last >= 0:
            self._group_letter(surf, ft, last, gx0, x, ly, pal.label)

    def _col(self, surf, pal, x, base, w, ch, snr, c):
        if not snr:
            surf.fill_rect(x, base - 2, w, 2, pal.grid)
            return
        v = snr if snr < V.SNR_FULL else V.SNR_FULL
        hh = v * ch // V.SNR_FULL
        if hh < 2:
            hh = 2
        surf.fill_rect(x, base - hh, w, hh, c)


class GnssPage(Page):
    kind = "gnss"

    def __init__(self, app, cfg, index):
        Page.__init__(self, app, cfg, index)
        self.cy, self.ch = app.content_rect(cfg)
        self.view = GnssPageView(app, cfg, self.cy, self.ch)
        self.cells = ()
        self.full = True

    def restyle(self):
        self.view.setup()
        self.full = True

    def invalidate(self):
        self.full = True

    def enter(self):
        self.full = True

    def uncover(self, surf, dirty, x, y, w, h):
        # the page is one drawing: draw it again (the radar strip or a banner left)
        self.full = True

    def render(self, surf, dirty):
        v = self.view
        if self.full:
            v.invalidate()
            self.full = False
        if self.app.poll_now or v.dirty:
            if v.poll():
                head = v.head_only
                v.draw(surf)
                if head:
                    dirty.add(v.x, v.y, v.w, HDR_H)
                else:
                    dirty.add(v.x, v.y, v.w, v.h)

    def page_event(self, ev):
        return ev[0] == I.EV_TAP          # taps do nothing here (no buttons)

    def menu_items(self):
        from c706.ui import menu
        idx = self.index
        out = [menu.Item("GNSS settings", menu.SUB, action=_gnss_menu),
               menu.Item("Edit this page", menu.SUB, action=lambda app: app.page_editor(idx))]
        bars_item(self, out)
        return out


class SatellitesScreen(Screen):
    """Menu > GNSS > Satellites: the page's drawing under a title bar with
    the back arrow, 320 x (content height - TITLE_H). A / swipe right / the
    arrow go back, B closes the menus; the menu timeout closes it during a
    ride like any menu. While it shows, the receiver sends GSV every fix
    (GnssView.poll -> want_sky, decision 261231-198)."""

    title = "Satellites"

    def __init__(self, app, cfg=None):
        Screen.__init__(self, app)
        from c706.ui.menu import TITLE_H
        self.title_h = TITLE_H
        y = layouts.CONTENT_Y + TITLE_H
        # the first GNSS page's sky orientation, north up without one
        if cfg is None:
            cfg = {}
            for p in getattr(app, "pages_doc", {}).get("pages", ()):
                if p.get("type") == "gnss":
                    cfg = p
                    break
        self.view = GnssPageView(app, cfg, y, layouts.SCREEN_H - y)

    def enter(self):
        self.view.setup()           # theme or units may have changed meanwhile
        self.full = True

    def render(self, surf, dirty):
        from c706.ui.menu import draw_title
        app = self.app
        v = self.view
        if self.full:
            draw_title(app, surf, self.title)
            dirty.add(0, layouts.CONTENT_Y, layouts.SCREEN_W, self.title_h)
            v.invalidate()
            self.full = False
        if app.poll_now or v.dirty:
            if v.poll():
                head = v.head_only
                v.draw(surf)
                dirty.add(v.x, v.y, v.w, HDR_H if head else v.h)

    def event(self, ev):
        app = self.app
        t = ev[0]
        if t == I.EV_KEY:
            if ev[2] == I.CLICK:
                if ev[1] == I.KEY_A:
                    app.pop()
                elif ev[1] == I.KEY_B:
                    app.close_menus()
            return True
        if t == I.EV_TAP:
            if ev[2] < layouts.CONTENT_Y + self.title_h and ev[1] < 70:
                app.pop()
            return True
        if t == I.EV_SWIPE:
            if ev[1] == I.SWIPE_RIGHT:
                app.pop()
            return True
        return False


def _gnss_menu(app):
    from c706.ui import gnss_menu
    return gnss_menu.gnss_menu(app)
