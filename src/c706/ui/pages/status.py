# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only list screens: Status (GNSS, battery, sensors, phone), About, and
the Sensors placeholder.

InfoList shows label / value rows without a selection; D / E (and swipes)
scroll, a vertical drag moves the rows with the finger a whole row at a time
(decision 261228-235951-45), A goes back. `rows` is a callable returning [(label, value)], called
again every second so live values update.
"""

from c706 import compat
from c706 import input as I
from c706.ui import layouts
from c706.ui.menu import ROW_H, ROWS_Y, VISIBLE, draw_title
from c706.ui.screen import Screen

REFRESH_MS = 1000
SMALL = "\x00small"         # as a row's value: the label is part of a long notice, one
                            # or two lines (broken at "\n") in the smallest font


class InfoList(Screen):
    def __init__(self, app, title, rows, actions=None):
        Screen.__init__(self, app)
        self.title = title
        self.rows_fn = rows
        self.rows = []
        self.top = 0
        self._t = None
        self.actions = actions   # optional [(label, f(app))] rows at the end
        self._held = False       # a vertical drag is scrolling the rows
        self._top0 = 0

    def enter(self):
        self.full = True
        self._t = None

    def render(self, surf, dirty):
        app = self.app
        now = app.clock.ticks_ms()
        if not self.full and self._t is not None and compat.ticks_diff(now, self._t) < REFRESH_MS:
            return
        self._t = now
        rows = self.rows_fn()
        if not self.full and rows == self.rows:
            return
        self.rows = rows
        th = app.theme
        f = app.fonts
        if self.full:
            draw_title(app, surf, self.title)
            dirty.add(0, layouts.CONTENT_Y, layouts.SCREEN_W, ROWS_Y - layouts.CONTENT_Y)
            self.full = False
        surf.fill_rect(0, ROWS_Y, layouts.SCREEN_W, layouts.SCREEN_H - ROWS_Y, th.bg)
        W = layouts.SCREEN_W
        for r in range(VISIBLE):
            i = self.top + r
            if i >= len(rows):
                break
            label, value = rows[i]
            y = ROWS_Y + r * ROW_H
            cy = y + ROW_H // 2
            if value is None:
                # section heading
                hf, h, _ = f.fit("cap", label.upper(), W - 32)
                surf.text(hf, h, 16, y + ROW_H - f.cap.height - 8 + f.cap.ascent - hf.ascent, th.muted)
                continue
            if value == SMALL:
                sf = f.ladders["small"][-1]
                lines = label.split("\n")
                # a single line is the end of the two above it: at the top
                ly = cy - sf.height if len(lines) > 1 else y + 5
                for ln in lines:
                    surf.text(sf, ln, 16, ly, th.fg)
                    ly += sf.height
                continue
            vw = 0
            if value:
                # the value gets what the label leaves, at least half the row
                maxv = W - 48 - f.body.measure(label)
                if maxv < W // 2:
                    maxv = W // 2
                vf, v, vw = f.fit("body_bold", value, maxv)
                surf.text(vf, v, W - 16 - vw, cy - vf.height // 2, th.fg)
            lf, lab, _ = f.fit("body", label, W - 48 - vw)
            surf.text(lf, lab, 16, cy - lf.height // 2, th.fg)
            surf.hline(14, y + ROW_H - 1, W - 28, th.divider)
        dirty.add(0, ROWS_Y, W, layouts.SCREEN_H - ROWS_Y)

    def scroll(self, d):
        top = self.top + d
        maxtop = len(self.rows) - VISIBLE
        if maxtop < 0:
            maxtop = 0
        if top > maxtop:
            top = maxtop
        if top < 0:
            top = 0
        if top != self.top:
            self.top = top
            self.full = True

    def drag(self, ev):
        """Rows follow a vertical drag in whole rows (the list is redrawn per
        row it moves; these lists are short and change every second)."""
        d = ev[2]
        if ev[1] == I.DRAG_START:
            if len(self.rows) <= VISIBLE or abs(d.ys - d.y0) <= abs(d.xs - d.x0):
                return False
            self._held = True
            self._top0 = self.top
            return True
        if not self._held:
            return False
        n = (abs(d.dy) + ROW_H // 2) // ROW_H
        want = self._top0 - n if d.dy > 0 else self._top0 + n
        self.scroll(want - self.top)
        if ev[1] == I.DRAG_END:
            self._held = False
        return True

    def event(self, ev):
        app = self.app
        t = ev[0]
        if t == I.EV_KEY:
            k = ev[1]
            a = ev[2]
            if a == I.CLICK:
                if k == I.KEY_A:
                    app.pop()
                elif k == I.KEY_B:
                    app.close_menus()
                elif k == I.KEY_D:
                    self.scroll(1)
                elif k == I.KEY_E:
                    self.scroll(-1)
                return True
            if a in (I.HOLD, I.REPEAT):
                if k == I.KEY_D:
                    self.scroll(2)
                elif k == I.KEY_E:
                    self.scroll(-2)
                return True
            return False
        if t == I.EV_TAP:
            if ev[2] < ROWS_Y and ev[1] < 70:
                app.pop()
            return True
        if t == I.EV_SWIPE:
            d = ev[1]
            if d == I.SWIPE_RIGHT:
                app.pop()
            elif d == I.SWIPE_UP:
                self.scroll(VISIBLE - 1)
            elif d == I.SWIPE_DOWN:
                self.scroll(-(VISIBLE - 1))
            return True
        return False


def _fmt(v, f, none="--"):
    return none if v is None else f % v


def status_rows(app):
    tel = app.tel
    rows = [("Position", None)]
    lat = tel.get("lat")
    sats = tel.get("sats")
    if lat is None:
        rows.append(("GNSS", "Searching" if sats is None else "Searching, %d sats" % sats))
    else:
        rows.append(("GNSS", "Fix, %s sats" % ("?" if sats is None else "%d" % sats)))
        rows.append(("Latitude", "%.5f" % lat))
        lon = tel.get("lon")
        rows.append(("Longitude", _fmt(lon, "%.5f")))
        hd = tel.get("hdop")
        if hd is not None:
            rows.append(("HDOP", "%.1f" % hd))
    alt = tel.get("alt")
    rows.append(("Altitude", _fmt(alt, "%.0f m")))
    rows.append(("Device", None))
    b = tel.get("battery")
    mv = tel.get("battery_mv")
    bt = _fmt(b, "%.0f %%")
    if mv is not None:
        bt += "  %.2f V" % (mv / 1000.0)
    rows.append(("Battery", bt + ("  charging or full" if tel.get("charging") else "")))
    rows.append(("Temperature", _fmt(tel.get("temp"), "%.1f \u00b0C")))
    rows.append(("Sensors", None))
    for ch, label, fmt, bat in (("hr", "Heart rate", "%.0f bpm", "bat_hr"),
                                ("power", "Power", "%.0f W", "bat_power"),
                                ("cadence", "Cadence", "%.0f rpm", "bat_cadence"),
                                ("wheel_speed", "Speed sensor", "%.1f km/h", "bat_speed")):
        v = tel.get(ch)
        if ch == "wheel_speed" and v is not None:
            v = v * 3.6
        t = "Not connected" if v is None else fmt % v
        bv = tel.get(bat)
        if v is not None and bv is not None:
            t += "  %d%%" % bv
        rows.append((label, t))
    g = tel.get("gears")
    if g is not None:
        rows.append(("Gears", "%d-%d" % (g[0], g[1])))
    rows.append(("Phone", None))
    m = app.media
    if m is not None and m.state.connected:
        rows.append(("Phone", "Connected"))
    else:
        rows.append(("Phone", "Not connected"))
    return rows


def postcode_rows(app):
    """The rows of About's "Postcode data" section: the acknowledgements the
    installed postcode files carry (c706.places.postcodes.notices), word for
    word, wrapped to the screen; [] when none is installed. It reads the
    files, so the About screen asks once, when it opens."""
    try:
        from c706.places import postcodes as PC
        notes = PC.notices(app.root)
    except (ImportError, OSError):
        return []
    if not notes:
        return []
    rows = [("Postcode data", None)]
    for lines, lic, url in notes:
        for ln in lines:
            _small_rows(app, rows, ln.split(" "), " ")
        if lic:
            rows.append(("Licence", PC.LICENCE_NAMES.get(lic, lic)))
        if url:
            # an address has no spaces: broken after a "/"
            _small_rows(app, rows, _short_url(url).replace("/", "/ ").split(), "")
    return rows


def _small_rows(app, rows, pieces, sep):
    """Add the pieces, joined by sep and wrapped to the screen in the
    smallest font, to rows: two lines to a row."""
    f = app.fonts.ladders["small"][-1]
    lines = []
    line = ""
    for piece in pieces:
        t = line + sep + piece if line else piece
        if line and f.measure(t) > layouts.SCREEN_W - 32:
            lines.append(line)
            t = piece
        line = t
    lines.append(line)
    for i in range(0, len(lines), 2):
        rows.append(("\n".join(lines[i:i + 2]), SMALL))


def _short_url(u):
    for p in ("https://", "http://"):
        if u.startswith(p):
            u = u[len(p):]
    if u.startswith("www."):
        u = u[4:]
    return u


def about_rows(app, postcode=None):
    from c706 import VERSION
    rows = [("Firmware", "c706-oss " + VERSION),
            ("Board", getattr(app.hal, "board", "?")),
            ("Licence", "GPL-3.0-or-later")]
    try:
        import gc
        if hasattr(gc, "mem_free"):
            rows.append(("Free memory", "%d kB" % (gc.mem_free() // 1024)))
    except ImportError:
        pass
    rows.append(("Storage", str(app.root)))
    rows.append(("Pages", "%d" % len(app.pages)))
    # data notices and licences (decision 261229-150617-64): the map data
    # notice lives here and in the map page's menu, not on the map
    from c706.ui.pages.map import map_notices
    rows.append(("Map data", None))
    for n in map_notices(app):
        rows.append((n[0], ""))
        if n[1]:
            rows.append(("Licence", n[1]))
        if n[2]:
            rows.append((_short_url(n[2]), ""))
    from c706.dem.fmt import ATTRIBUTION_SHORT
    rows.append(("Elevation data", None))
    rows.append((ATTRIBUTION_SHORT[len("Elevation: "):] if ATTRIBUTION_SHORT.startswith("Elevation: ")
                 else ATTRIBUTION_SHORT, ""))
    rows.extend(postcode_rows(app) if postcode is None else postcode)
    rows.append(("Software", None))
    rows.append(("MicroPython", "MIT"))
    rows.append(("ESP-IDF", "Apache-2.0"))
    rows.append(("Noto Sans font", "OFL 1.1"))
    rows.append(("Adwaita Sans font", "OFL 1.1"))
    return rows


def sensors_rows(app):
    s = app.sensors
    if s is None:
        return [("Paired sensors", None),
                ("No sensors paired", ""),
                ("Pairing", "Not available yet")]
    rows = [("Paired sensors", None)]
    try:
        lst = s.paired()
    except (OSError, AttributeError):
        lst = []
    if not lst:
        rows.append(("No sensors paired", ""))
    for d in lst:
        st = d.get("state", "")
        bat = d.get("battery")
        if bat is not None:
            st = (st + "  %d%%" % bat).strip()
        rows.append((d.get("name", d.get("kind", "?")), st))
    return rows
