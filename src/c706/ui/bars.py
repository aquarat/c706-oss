# SPDX-License-Identifier: GPL-3.0-or-later
"""Heart-rate and power bars: thin zone-coloured progress lines on the ride pages.

    +--------------------------------+
    | 10:00  ●  • ● •        ♥ 87% ▭ |   status bar (32 px)
    | ━━━━━━━━━━━━━━━━━ 142          |   HR bar strip, right under the status bar
    |                                |
    |        page content            |   laid out in the height that is left
    |                                |
    | ━━━━━━━━━━━━━━ 236             |   power bar, its line 5 % of the screen
    |                                |   height (24 px) above the bottom edge
    +--------------------------------+

Modelled on a Karoo add-on (decision 20). Each bar is a line across the
screen: a grey track, and over it a fill as long as the value is within its
scale, in the zone colour of the value (the field zone palette). The value
sits as a small label just after the end of the fill, or just before it when
it would leave the screen. A missing or stale value leaves the track empty and
the label "--".

Settings (settings.json, config.SETTINGS_DEFAULTS): hr_bar, power_bar (both
off by default, on in the simulator), hr_bar_scale (rest_max: resting .. max
HR; zones: zone 1 floor .. max HR), power_bar_max (end of the power bar in %
of FTP, default 150), power_bar_avg (0s, 3s, 10s), bar_labels, bar_size (thin
4 px, medium 8 px). A page with "bars": false in pages.json shows neither.

The strips are reserved: App.content_rect() gives the pages the height between
them, so a bar never covers a field. Bars are read on the app's poll frames
(4 Hz) and a strip is redrawn, and flushed, only when its fill length, zone or
label changed. Between polls nothing is read or allocated.
"""

from c706.telemetry import zones
from c706.ui.layouts import SCREEN_H, SCREEN_W, STATUS_H

MARGIN = 4                        # track inset from the screen edges
THICK = {"thin": 4, "medium": 8}
PAD = 3                           # strip space above and below line / label
POWER_CY = SCREEN_H - SCREEN_H * 5 // 100    # centre line of the power bar (456)
POWER_SRC = {"0s": "power", "3s": "power_3s", "10s": "power_10s"}
LABEL_GAP = 4


class Bar:
    def __init__(self, app, kind):
        self.app = app
        self.kind = kind          # "hr" | "power"
        self.on = False
        self.y = 0
        self.h = 0
        self.cy = 0
        self.thick = 4
        self.labels = True
        self.lo = 0
        self.hi = 1
        self.src = None
        self.track_w = SCREEN_W - 2 * MARGIN
        self.val = -1             # drawn value, -1 = none
        self.fill = 0             # drawn fill length (px)
        self.zone = -1
        self.label = "--"
        self.full = True

    # ------------------------------------------------------------ setup

    def rescale(self):
        """Scale of the bar from the settings and the rider profile."""
        app = self.app
        pr = app.profile
        s = app.settings
        if self.kind == "hr":
            hi = int(pr.max_hr)
            lo = int(pr.resting_hr)
            if s.get("hr_bar_scale") == "zones":
                b = zones.bounds_abs("hr", pr)
                if b:
                    lo = int(b[0] + 0.5)
        else:
            lo = 0
            hi = int(pr.ftp) * s.get("power_bar_max") // 100
            self.src = None
            try:
                self.src = app.sources[POWER_SRC.get(s.get("power_bar_avg"), "power_3s")]
            except (KeyError, TypeError):
                self.src = None
        if hi <= lo:
            hi = lo + 1
        self.lo = lo
        self.hi = hi
        self.invalidate()

    def invalidate(self):
        self.full = True
        self.val = -2

    # ------------------------------------------------------------ update

    def read(self):
        """Current value as an int, -1 when missing or stale."""
        app = self.app
        if self.kind == "hr":
            v = app.tel.get("hr")
        else:
            src = self.src
            if src is None:
                return -1
            try:
                v = src.read(app.tel, app.ride)
            except (TypeError, ValueError, ZeroDivisionError, AttributeError):
                v = None
        if v is None or v < 0:
            return -1
        return int(v + 0.5)

    def poll(self):
        """Read the value; True when the strip must be redrawn."""
        v = self.read()
        if v == self.val and not self.full:
            return False
        changed = self.full
        self.val = v
        if v < 0:
            fill = 0
            z = -1
        else:
            n = v - self.lo
            if n < 0:
                n = 0
            fill = n * self.track_w // (self.hi - self.lo)
            if fill > self.track_w:
                fill = self.track_w
            z = zones.zone_of(self.kind, v, self.app.profile)
            if z is None:
                z = -1
        if fill != self.fill or z != self.zone:
            changed = True
        self.fill = fill
        self.zone = z
        if self.labels:
            t = "--" if v < 0 else "%d" % v
            if t != self.label:
                self.label = t
                changed = True
        return changed

    # ------------------------------------------------------------ drawing

    def draw(self, surf):
        app = self.app
        th = app.theme
        surf.fill_rect(0, self.y, SCREEN_W, self.h, th.bg)
        t = self.thick
        ty = self.cy - t // 2
        x0 = MARGIN
        surf.fill_rect(x0, ty, self.track_w, t, th.divider)
        end = x0
        if self.val >= 0 and self.fill > 0 and self.zone >= 0:
            pal = th.zone_line(self.kind)
            z = self.zone if self.zone < len(pal) else len(pal) - 1
            surf.fill_rect(x0, ty, self.fill, t, pal[z])
            end = x0 + self.fill
        if self.labels:
            fonts = app.fonts
            font = fonts.bar
            lab = self.label
            lw = font.measure(lab)
            top, bot = fonts.ink_box(font)
            ly = self.cy - (top + bot) // 2
            lx = label_x(end, lw)
            surf.fill_rect(lx - 2, self.y, lw + 4, self.h, th.bg)
            surf.text(font, lab, lx, ly, th.fg if self.val >= 0 else th.faint)
        self.full = False


def label_x(end, lw):
    """x of a label lw px wide for a fill ending at x = end: just after the
    end, or just before it when it would leave the screen (never off it)."""
    lx = end + LABEL_GAP
    if lx + lw > SCREEN_W - 2:
        lx = end - LABEL_GAP - lw
    if lx < 2:
        lx = 2
    return lx


class Bars:
    """The two bars, their strips and the content rectangle they leave."""

    def __init__(self, app):
        self.app = app
        self.hr = Bar(app, "hr")
        self.power = Bar(app, "power")
        self.configure()

    def configure(self):
        """Settings changed: geometry, scale, label and size."""
        app = self.app
        s = app.settings
        thick = THICK.get(s.get("bar_size"), 4)
        labels = bool(s.get("bar_labels"))
        core = thick
        if labels:
            top, bot = app.fonts.ink_box(app.fonts.bar)
            if bot - top > core:
                core = bot - top
        core += 2 * PAD
        for b in (self.hr, self.power):
            b.thick = thick
            b.labels = labels
            b.label = "--"
        hr = self.hr
        hr.on = bool(s.get("hr_bar"))
        hr.y = STATUS_H
        hr.h = core
        hr.cy = STATUS_H + core // 2
        pw = self.power
        pw.on = bool(s.get("power_bar"))
        top = POWER_CY - core // 2
        pw.y = top
        pw.h = SCREEN_H - top
        pw.cy = POWER_CY
        self.rescale()

    def rescale(self):
        """Profile changed (zones, FTP): new scales, redraw."""
        self.hr.rescale()
        self.power.rescale()

    def shown(self, cfg):
        """True when a page with this config shows any bar."""
        if cfg is not None and cfg.get("bars") is False:
            return False
        return self.hr.on or self.power.on

    def rect(self, cfg):
        """(y, h) of the content area of a page with this config."""
        y = STATUS_H
        h = SCREEN_H - STATUS_H
        if cfg is not None and cfg.get("bars") is False:
            return y, h
        if self.hr.on:
            y += self.hr.h
            h -= self.hr.h
        if self.power.on:
            h -= self.power.h
        return y, h

    def invalidate(self):
        self.hr.invalidate()
        self.power.invalidate()

    def render(self, surf, dirty, poll):
        """Redraw the strips of the bars that changed (poll: read the values)."""
        b = self.hr
        if b.on and (poll or b.full) and b.poll():
            b.draw(surf)
            dirty.add(0, b.y, SCREEN_W, b.h)
        b = self.power
        if b.on and (poll or b.full) and b.poll():
            b.draw(surf)
            dirty.add(0, b.y, SCREEN_W, b.h)
