# SPDX-License-Identifier: GPL-3.0-or-later
"""Navigation screens (docs/design/routing.md, "UI"): the route preview with
Go / Cancel, the banner that offers it while riding, Menu > Navigation (the
two switches, the six road preferences, "Allow steps and ferries", recent
destinations, back to start, stop navigation) and the map's "Route here".

    attach(app)                     # once, from App: listens to app.nav.guide
    PreviewScreen(app)              # the pending request: searching, the plan, a failure
    navigation_menu(app)            # Menu > Navigation
    route_here(app, lat_e7, lon_e7) # the map's long tap

The preview shows what c706.route.guide has pending. A destination the
rider asked for on the device (map, recent place, back to start) opens it at
once; one from the phone opens it at once only when the ride is stopped and
no menu is open, and otherwise shows a banner first, which a tap opens
(owner, 2026-12-30). Keys on the preview: C Go (or "Straight line" after a
failed search), A or B Cancel.

A destination kept over a restart is asked about ("Continue navigation?" /
"To <name>", KeptOffer: C Continue, A No), at once when stopped with nothing
open, else by a banner ("Continue to <name>?") whose tap opens the question;
unanswered it stays under Menu > Navigation (decision 261230-161200-156).
"""

import math

from c706 import compat
from c706 import input as I
from c706.maps import proj
from c706.ui import draw
from c706.ui.layouts import CONTENT_H, CONTENT_Y, SCREEN_H, SCREEN_W
from c706.ui.menu import ACTION, CHOICE, INFO, SUB, TITLE_H, TOGGLE, ChoiceMenu, Item, ListMenu
from c706.ui.menu import draw_title
from c706.ui.popups import Banner, Confirm
from c706.ui.screen import Screen

READY_MS = 20000          # the "Route ready" banner
OFFER_MS = 20000          # "Continue to <name>?" closes by itself, unanswered
POLL_MS = 250             # the searching screen's progress
MAP_Y = CONTENT_Y + TITLE_H + 46
MAP_H = 166
PROFILE_H = 48
BTN_H = 52
LEVELS = [(0, "None"), (1, "Less"), (2, "More")]


def _guide(app):
    nav = getattr(app, "nav", None)
    return getattr(nav, "guide", None) if nav is not None else None


def _imperial(app):
    return getattr(getattr(app, "profile", None), "units", "metric") == "imperial"


def time_text(seconds):
    """'23 min', '1 h 12 min'."""
    m = int(seconds / 60.0 + 0.5)
    if m < 60:
        return "%d min" % m
    return "%d h %02d min" % (m // 60, m % 60)


def shares_text(summary, n=3):
    """The largest road-type shares of a route summary: 'small roads 60 %  ...'."""
    out = []
    for k in summary.kinds:
        p = summary.share(k)
        if p >= 0.5:
            out.append((p, k))
    out.sort(reverse=True)
    return ["%s %d %%" % (k, int(p + 0.5)) for p, k in out[:n]]


def _idle(app):
    """Stopped, on a page, nothing over it: a screen may open by itself."""
    ride = getattr(app, "ride", None)
    return (ride is None or getattr(ride, "state", "stopped") == "stopped") and \
        not app.stack and app.popup is None


# ---------------------------------------------------------------- banner

class NavBanner(Banner):
    """A banner whose tap runs `action` (also under the touch lock)."""

    def __init__(self, app, title, text, action, kind="note", timeout_ms=READY_MS):
        Banner.__init__(self, app, title, text, timeout_ms=timeout_ms, kind=kind, key="nav_ready")
        self.action = action

    def event(self, ev):
        if ev[0] == I.EV_TAP and self.y <= ev[2] < self.y + self.h:
            self.close()
            self.action(self.app)
            return True
        return False


def open_preview(app):
    """Show the pending request (once: an open preview stays)."""
    for s in app.stack:
        if isinstance(s, PreviewScreen):
            return
    app.push(PreviewScreen(app))


class KeptOffer(Confirm):
    """ "Continue navigation?" / "To <name>" for the destination kept over a
    restart: C finds the way again and follows it, A forgets the destination.
    Closed by its timeout it is no answer: the offer stays under Menu >
    Navigation."""

    def __init__(self, app, timeout_ms=0):
        g = _guide(app)
        name = g.kept.name if g is not None and g.kept is not None else ""
        # the name in the text: two lines there, one cut line in the title
        Confirm.__init__(self, app, "Continue navigation?", "To %s" % name,
                         "Continue", _resume, cancel_label="No", timeout_ms=timeout_ms,
                         on_cancel=_forget)

    def on_timeout(self):
        pass


def _answered(app):
    t = app.top()
    f = getattr(t, "refresh", None)
    if f is not None:
        f()                        # Menu > Navigation loses its "Continue to" row


def _resume(app):
    g = _guide(app)
    if g is not None and g.resume():
        _answered(app)
        if g.pending is not None:
            open_preview(app)      # "Waiting for GPS" / "Finding route"; closed at Go


def _forget(app):
    g = _guide(app)
    if g is not None and g.forget():
        _answered(app)


def offer_kept(app, timeout_ms=0):
    """Ask about the kept destination (the banner's tap, the menu's row)."""
    g = _guide(app)
    if g is None or g.kept is None:
        return None
    app.popup_open(KeptOffer(app, timeout_ms))
    return None


def _on_guide(app, ev, g):
    if ev == "offer":
        if g.kept is None:
            return
        if _idle(app):
            offer_kept(app, OFFER_MS)
        else:
            app.sound("nav_ready")
            app.show_banner(NavBanner(app, "Continue to %s?" % g.kept.name, "Tap to answer",
                                      offer_kept, "note", OFFER_MS))
        return
    top = app.top()
    if isinstance(top, PreviewScreen):
        if ev == "state" and g.pending is None:
            # the request is gone (Go, Cancel, the phone's nav.cancel): so is
            # its screen. Closed here, between frames, not from its tick().
            app.pop()
            return
        top.invalidate()
        return
    if ev == "state":
        if g.pending in ("searching", "waiting") and g.source == "phone" and _idle(app):
            open_preview(app)
        return
    if ev == "ready" or ev == "failed":
        if _idle(app) or _asking[0]:
            # (asked for on this device a moment ago: its preview opens over
            # the menu, so no banner offers it as well)
            open_preview(app)
            return
        name = g.req.name if g.req is not None else ""
        if ev == "ready":
            crow = g.plan is not None and g.plan.crow
            title = "Straight line ready" if crow else "Route ready"
            sound = "nav_ready"
        else:
            from c706.route import guide as G
            title = G.ERRORS.get(g.err, ("Route not found", ""))[0]
            sound = None
        if sound is not None:
            app.sound(sound)
        app.show_banner(NavBanner(app, title, "%s: tap to view" % name if name else "Tap to view",
                                  open_preview, "note" if ev == "ready" else "alert"))


def attach(app):
    """Listen to the navigation core. Safe to call when there is none."""
    g = _guide(app)
    if g is None:
        return False
    g.listeners.append(lambda ev, gd: _on_guide(app, ev, gd))
    return True


# ---------------------------------------------------------------- preview

class PreviewScreen(Screen):
    title = "Route"

    def __init__(self, app):
        Screen.__init__(self, app)
        self.g = _guide(app)
        self._seen = None          # (state, plan, err, pct) drawn
        self._t = 0
        self._mv = None
        self._map_wait = False     # the map's canvas is being drawn on the worker

    def on_close(self):
        mv = self._mv
        self._mv = None
        if mv is not None:
            try:
                mv.release()       # the worker's job and the canvases
            except (OSError, AttributeError):
                pass

    # -- what there is to show

    def _what(self):
        g = self.g
        p = g.job.progress if g.job is not None else 0
        return (g.pending, g.plan, g.err, int(p) // 5)

    def tick(self, now):
        # (a request that ends elsewhere, by the phone's nav.cancel or "send
        # and go", closes this screen from the guide's listener: _on_guide)
        mv = self._mv
        if self._map_wait and mv is not None:
            # the map is drawn on the core-0 worker: show it when it is there
            try:
                if mv.poll() or not mv.pending:
                    self._map_wait = False
                    self.animating = False
                    self.full = True
            except (OSError, ValueError, AttributeError, MemoryError):
                self._map_wait = False
                self.animating = False
        if compat.ticks_diff(now, self._t) >= POLL_MS:
            self._t = now
            if self._what() != self._seen:
                self.full = True

    # -- drawing

    def btn_rects(self):
        bw = (SCREEN_W - 36) // 2
        by = SCREEN_H - BTN_H - 8
        return (12, by, bw, BTN_H), (24 + bw, by, bw, BTN_H)

    def render(self, surf, dirty):
        if not self.full:
            return
        self.full = False
        app = self.app
        th = app.theme
        g = self.g
        self._seen = self._what()
        surf.fill_rect(0, CONTENT_Y, SCREEN_W, CONTENT_H, th.bg)
        dirty.add(0, CONTENT_Y, SCREEN_W, CONTENT_H)
        dest = g.req
        draw_title(app, surf, dest.name if dest is not None else "Route", back=False)
        st = g.pending
        if st == "preview" and g.plan is not None:
            if g.plan.crow:
                self._draw_line_plan(surf, g.plan)
            else:
                self._draw_plan(surf, g.plan)
            self._buttons(surf, "A Cancel", "C Go")
        elif st == "failed":
            self._draw_failed(surf)
            self._buttons(surf, "A Cancel", "C Straight line" if self._can_straight() else None)
        else:
            self._draw_searching(surf, st)
            self._buttons(surf, "A Cancel", None)

    def _buttons(self, surf, left, right):
        th = self.app.theme
        f = self.app.fonts
        c, o = self.btn_rects()
        if right is None:
            c = (12, c[1], SCREEN_W - 24, c[3])
        bf, t, _ = f.fit("body", left, c[2] - 12)
        draw.button(surf, bf, t, c[0], c[1], c[2], c[3], th.button_bg, th.fg)
        if right is not None:
            bf, t, _ = f.fit("body", right, o[2] - 12)
            draw.button(surf, bf, t, o[0], o[1], o[2], o[3], th.accent, th.accent_fg)

    def _centre(self, surf, role, text, y, colour, wrap=1):
        f = self.app.fonts
        if wrap > 1:
            sf, lines = f.fit_wrap(role, text, SCREEN_W - 32, wrap)
        else:
            sf, t, _ = f.fit(role, text, SCREEN_W - 24)
            lines = (t,)
        for ln in lines:
            surf.text(sf, ln, (SCREEN_W - sf.measure(ln)) // 2, y, colour)
            y += sf.height + 4
        return y

    def _figures(self, surf, parts):
        """The row under the title: values spread over the width."""
        th = self.app.theme
        f = self.app.fonts
        y = CONTENT_Y + TITLE_H + 5
        n = len(parts)
        w = SCREEN_W // n
        for i in range(n):
            tf, t, tw = f.fit("body_bold", parts[i], w - 8)
            surf.text(tf, t, i * w + (w - tw) // 2, y + f.body_bold.ascent - tf.ascent, th.fg)

    def _draw_plan(self, surf, plan):
        app = self.app
        th = app.theme
        f = app.fonts
        from c706.ui import route_view as RV
        imp = _imperial(app)
        s = plan.summary
        cr = plan.route
        parts = [RV.dist_text(plan.dist_m, imp), time_text(s.seconds)]
        if s.ascent_m is not None:
            parts.append(RV.alt_text(s.ascent_m, imp))
        self._figures(surf, parts)
        self._map(surf, cr.line.pts, cr.path)
        y = MAP_Y + MAP_H + 4
        if cr.profile is not None:
            RV.draw_profile(surf, RV.palette(th), cr.profile, 0.0, cr.total, 8, y,
                            SCREEN_W - 16, PROFILE_H, cr.climbs)
        else:
            sf, t, tw = f.fit("small", "No elevation data", SCREEN_W - 24)
            surf.text(sf, t, (SCREEN_W - tw) // 2, y + (PROFILE_H - sf.height) // 2, th.muted)
        y += PROFILE_H + 6
        notes = s.notes()
        sh = shares_text(s)
        # the two largest shares on one line; the third below when no note needs the room
        y = self._centre(surf, "small", ", ".join(sh[:2]), y, th.fg)
        if notes:
            self._centre(surf, "small", "; ".join(notes), y, th.muted, 2)
        elif len(sh) > 2:
            self._centre(surf, "small", sh[2], y, th.fg)

    def _draw_line_plan(self, surf, plan):
        app = self.app
        th = app.theme
        from c706.route import guide as G
        from c706.ui import route_view as RV
        self._figures(surf, [RV.dist_text(plan.dist_m, _imperial(app)), "Straight line"])
        g = self.g
        pos = g.position()
        pts = None
        path = None
        if pos is not None:
            try:
                from c706.maps.overlay import Path
                path = Path()
                path.append(pos[0], pos[1])
                path.append(plan.dest.lat, plan.dest.lon)
                pts = path.pts
            except ImportError:
                path = None
        if path is not None:
            self._map(surf, pts, None, path)
        y = MAP_Y + MAP_H + 12
        y = self._centre(surf, "body", G.CROW_WHY.get(plan.why, "Straight line"), y, th.fg)
        self._centre(surf, "small", "Distance and direction only, no turns.", y + 4, th.muted, 2)

    def _draw_searching(self, surf, st):
        app = self.app
        th = app.theme
        g = self.g
        y = CONTENT_Y + TITLE_H + 70
        if st == "waiting":
            y = self._centre(surf, "big", "Waiting for GPS", y, th.fg)
            self._centre(surf, "small", "The search starts with the first position.", y + 8,
                         th.muted, 2)
            return
        y = self._centre(surf, "big", "Finding route", y, th.fg)
        pct = g.job.progress if g.job is not None else 0
        pct = 0 if pct < 0 else (100 if pct > 100 else pct)
        bx = 40
        bw = SCREEN_W - 80
        surf.fill_rect(bx, y + 16, bw, 8, th.button_bg)
        surf.fill_rect(bx, y + 16, bw * int(pct) // 100, 8, th.accent)
        dest = g.req
        pos = g.position()
        if dest is not None and pos is not None:
            from c706.route import guide as G
            from c706.ui import route_view as RV
            d, _b = G.line_to(pos[0], pos[1], dest.lat, dest.lon)
            self._centre(surf, "small", "%s in a straight line" % RV.dist_text(d, _imperial(app)),
                         y + 40, th.muted)

    def _can_straight(self):
        return self.g.req is not None and self.g.position() is not None

    def _draw_failed(self, surf):
        app = self.app
        th = app.theme
        g = self.g
        from c706.route import guide as G
        title, text = G.ERRORS.get(g.err, ("Route not found", ""))
        y = CONTENT_Y + TITLE_H + 36
        y = self._centre(surf, "big", title, y, th.fg)
        y = self._centre(surf, "body", text, y + 8, th.fg, 3)
        if g.err in ("too_long", "no_route") and not g.prefs().get("steps"):
            y = self._centre(surf, "small",
                             "Steps and ferries are not allowed (Menu > Navigation).", y + 8,
                             th.muted, 2)
        if self._can_straight():
            self._centre(surf, "small", "Straight line: distance and direction only.", y + 8,
                         th.muted, 2)

    def _map(self, surf, pts, route, extra=None):
        """The map fitted to the points (world x, y values), north up, with
        the route (or the hollow line `extra`) and its two ends."""
        app = self.app
        th = app.theme
        x, y, w, h = 0, MAP_Y, SCREEN_W, MAP_H
        n = len(pts) // 2
        x0 = x1 = pts[0]
        y0 = y1 = pts[1]
        step = 1 if n < 400 else n // 200
        i = 0
        while i < n:
            px = pts[2 * i]
            py = pts[2 * i + 1]
            if px < x0:
                x0 = px
            if px > x1:
                x1 = px
            if py < y0:
                y0 = py
            if py > y1:
                y1 = py
            i += step
        px = pts[2 * n - 2]
        py = pts[2 * n - 1]
        x0 = min(x0, px)
        x1 = max(x1, px)
        y0 = min(y0, py)
        y1 = max(y1, py)
        bw = max(x1 - x0, 2000)
        bh = max(y1 - y0, 2000)
        k = min((w - 40) / bw, (h - 40) / bh)
        zoom = math.log(k) / math.log(2.0) + proj.ZW
        zoom = int(zoom * 4.0) / 4.0
        if zoom > 17.0:
            zoom = 17.0
        elif zoom < 6.0:
            zoom = 6.0
        cx = (x0 + x1) // 2
        cy = (y0 + y1) // 2
        from c706.routing.line import lat_e7, lon_e7
        drawn = False
        mv = self._view()
        if mv is not None:
            try:
                mv.extra = extra
                mv.render(surf, x, y, w, h, lat_e7(cy), lon_e7(cx), zoom, heading=None,
                          route=route, theme=th.name, heading_up=False, labels=0)
                drawn = True
                if mv.pending:
                    # shown without its tiles for now; tick() draws it again
                    self._map_wait = True
                    self.animating = True
            except (OSError, ValueError, TypeError, AttributeError, MemoryError):
                drawn = False
        k = proj.scale(zoom)
        if not drawn:
            # no map data: the line alone on the map's background colour
            surf.fill_rect(x, y, w, h, th.map_bg)
            surf.set_clip(x, y, w, h)
            lx = ly = None
            i = 0
            while i < n:
                sx = int(x + w * 0.5 + (pts[2 * i] - cx) * k)
                sy = int(y + h * 0.5 + (pts[2 * i + 1] - cy) * k)
                if lx is not None:
                    surf.line(lx, ly, sx, sy, th.accent, 3)
                lx = sx
                ly = sy
                i += step
            sx = int(x + w * 0.5 + (px - cx) * k)
            sy = int(y + h * 0.5 + (py - cy) * k)
            if lx is not None:
                surf.line(lx, ly, sx, sy, th.accent, 3)
            surf.clear_clip()
        # the start (a ring) and the destination (a filled dot)
        surf.set_clip(x, y, w, h)
        sx = int(x + w * 0.5 + (pts[0] - cx) * k)
        sy = int(y + h * 0.5 + (pts[1] - cy) * k)
        surf.circle(sx, sy, 7, th.bg, True)
        surf.circle(sx, sy, 5, th.ok, True)
        ex = int(x + w * 0.5 + (px - cx) * k)
        ey = int(y + h * 0.5 + (py - cy) * k)
        surf.circle(ex, ey, 8, th.bg, True)
        surf.circle(ex, ey, 6, th.bad, True)
        surf.clear_clip()
        surf.hline(x, y - 1, w, th.divider)
        surf.hline(x, y + h, w, th.divider)

    def _view(self):
        """A MapView of its own over the app's open map packs; None without
        packs. With a canvas, so that on the device the tiles are drawn by
        the core-0 worker and the UI task does not wait for them (0.4 s for
        a route across London, measured)."""
        if self._mv is not None:
            return self._mv
        app = self.app
        try:
            from c706.maps.view import MapView
            from c706.ui.pages.map import open_packs
        except ImportError:
            return None
        packs = getattr(app, "map_packs", None)
        if packs is None and app.root is not None:
            packs = open_packs(app.root)
            app.map_packs = packs
        if not packs:
            return None
        try:
            mv = MapView(packs, canvas_margin=2)
        except (ImportError, OSError, ValueError, MemoryError):
            return None
        mv.show_position = False
        self._mv = mv
        return mv

    # -- input

    def _go(self):
        app = self.app
        g = self.g
        if g.pending == "preview" and g.plan is not None:
            g.go()                 # (the guide's listener closes this screen)
            app.close_menus()
            # the map page shows the route
            for i in range(len(app.pages)):
                if getattr(app.pages[i], "kind", None) == "map":
                    app.set_page(i)
                    break
        elif g.pending == "failed" and self._can_straight():
            g.straight()
            self.full = True

    def _cancel(self):
        g = self.g
        if g.pending is not None:
            g.cancel()
        if self.app.top() is self:
            self.app.pop()

    def event(self, ev):
        t = ev[0]
        if t == I.EV_KEY:
            if ev[2] == I.CLICK:
                if ev[1] == I.KEY_C:
                    self._go()
                elif ev[1] == I.KEY_A or ev[1] == I.KEY_B:
                    self._cancel()
            return True
        if t == I.EV_TAP:
            c, o = self.btn_rects()
            x = ev[1]
            y = ev[2]
            if c[1] <= y < c[1] + c[3]:
                if x < o[0] - 6 and not (self.g.pending == "preview" or
                                         (self.g.pending == "failed" and self._can_straight())):
                    self._cancel()            # one wide Cancel button
                elif c[0] <= x < c[0] + c[2]:
                    self._cancel()
                elif o[0] <= x < o[0] + o[2]:
                    if self.g.pending == "preview" or self.g.pending == "failed":
                        self._go()
                    else:
                        self._cancel()
            return True
        return True


# ---------------------------------------------------------------- menu

class PrefChoice(ChoiceMenu):
    """None / Less / More for one road preference, with what falls under it."""

    def __init__(self, app, item, help_lines):
        ChoiceMenu.__init__(self, app, item)
        self._nopt = len(item.options)
        items = list(self._items_src)
        for ln in help_lines:
            items.append(Item(ln, INFO))
        self._items_src = items

    def draw_row(self, surf, i, y):
        if i < self._nopt:
            ChoiceMenu.draw_row(self, surf, i, y)
        else:
            ListMenu.draw_row(self, surf, i, y)

    def activate(self, i):
        if i < self._nopt:
            ChoiceMenu.activate(self, i)


class _PrefItem(Item):
    def __init__(self, app, key):
        from c706.routing import profile as PF
        s = app.settings
        self.help = PF.PREF_HELP[key]
        Item.__init__(self, PF.PREF_NAMES[key], SUB,
                      action=lambda a: PrefChoice(a, self._choice, self.help),
                      value=lambda: LEVELS[s.get("nav_" + key)][1])
        self._choice = Item(PF.PREF_NAMES[key], CHOICE, get=lambda: s.get("nav_" + key),
                            put=lambda v: app.set_setting("nav_" + key, v), options=LEVELS)


_asking = [False]       # a destination is being asked for on the device (goto)


def goto(app, lat, lon, name, source):
    """A destination asked for on the device (a recent one, a map point, a
    postcode): its preview opens at once, over the menu it was chosen in.
    A plan that is there at once (a straight line, a search that runs
    inline) is shown by that preview, not offered by a banner too: the
    banner would lie over the preview, and over the next screen's keys."""
    g = _guide(app)
    if g is None:
        return None
    _asking[0] = True
    try:
        g.goto(lat, lon, name, False, source)
    finally:
        _asking[0] = False
    open_preview(app)
    return None


def _back(app):
    g = _guide(app)
    if g is not None and g.start is not None:
        goto(app, g.start[0], g.start[1], "Start", "start")
    return None


def _postcodes(app):
    """True when a postcode file is installed (c706.places.postcodes)."""
    try:
        from c706.places import postcodes as PC
        return PC.installed(app.root)
    except ImportError:
        return False


def _postcode_entry(app):
    from c706.ui.postcode_ui import PostcodeEntry
    return PostcodeEntry(app)


def recent_menu(app):
    g = _guide(app)

    def items():
        from c706.route import guide as G
        from c706.ui import route_view as RV
        out = []
        pos = g.position()
        for e in g.recent:
            val = None
            if pos is not None:
                d, _b = G.line_to(pos[0], pos[1], e["lat"], e["lon"])
                val = (lambda d=d: RV.dist_text(d, _imperial(app)))
            out.append(Item(e["name"] or "Map point", ACTION, value=val,
                            action=(lambda a, e=e: goto(a, e["lat"], e["lon"], e["name"],
                                                        "recent"))))
        if not out:
            out.append(Item("No recent destinations", INFO))
        return out

    return ListMenu(app, "Recent destinations", items)


def _reset(app):
    from c706 import config
    for k in config.NAV_KEYS:
        if k.startswith("nav_") and k not in ("nav_routing", "nav_reroute"):
            app.set_setting(k, config.SETTINGS_DEFAULTS[k])
    app.notify("Road preferences reset", "")


def _packs_rows(app):
    out = []
    try:
        from c706.routing import pack as RP
        for path, _h in RP.list_packs(app.root):
            try:
                _hd, meta = RP.read_meta(path)
                size = compat.file_size(path) or 0
                out.append(Item("%s  %.0f MB" % (meta.get("name") or meta.get("id") or "?",
                                                 size / 1e6), INFO))
            except (OSError, ValueError):
                pass
    except ImportError:
        pass
    if not out:
        out.append(Item("No routing data: straight lines only", INFO))
    else:
        out.append(Item("\u00a9 OpenStreetMap contributors", INFO))
    return out


def navigation_menu(app):
    g = _guide(app)

    def items():
        s = app.settings
        out = []
        if g is None:
            return [Item("Navigation is not available", INFO)]
        from c706.routing import profile as PF
        from c706.ui import route_view as RV
        if g.kept is not None and g.pending is None and g.guiding is None:
            out.append(Item("Continue to %s" % g.kept.name, ACTION, action=offer_kept))
        if g.pending is not None:
            name = g.req.name if g.req is not None else ""
            label = {"preview": "Route ready", "searching": "Finding route",
                     "waiting": "Waiting for GPS", "failed": "Route not found"}[g.pending]
            out.append(Item(label, SUB, action=lambda a: PreviewScreen(a), value=lambda: name))
        if g.guiding is not None:
            left = app.tel.get("route_left")
            out.append(Item("To %s" % g.dest.name, INFO,
                            value=(lambda: RV.dist_text(left, _imperial(app)))
                            if left is not None else None))
            out.append(Item("Stop navigation", ACTION, action=lambda a: g.stop()))
        out.append(Item("Recent destinations", SUB, action=recent_menu,
                        value=lambda: "%d" % len(g.recent)))
        if _postcodes(app):
            out.append(Item("Postcode", SUB, action=_postcode_entry))
        out.append(Item("Back to start", ACTION, enabled=g.start is not None, action=_back))
        out.append(Item("Routing", TOGGLE, get=lambda: s.get("nav_routing"),
                        put=lambda v: app.set_setting("nav_routing", bool(v))))
        out.append(Item("Re-routing", TOGGLE, get=lambda: s.get("nav_reroute"),
                        put=lambda v: app.set_setting("nav_reroute", bool(v))))
        for k in PF.PREFS:
            out.append(_PrefItem(app, k))
        out.append(Item(PF.STEPS_NAME, TOGGLE, get=lambda: s.get("nav_steps"),
                        put=lambda v: app.set_setting("nav_steps", bool(v))))
        out.append(Item("Reset road preferences", ACTION, action=_reset))
        out.extend(_packs_rows(app))
        return out

    return ListMenu(app, "Navigation", items)


# ---------------------------------------------------------------- map

def route_here(app, lat, lon):
    """The map's long tap: ask, then route to the point."""
    app.popup_open(Confirm(app, "Route here?", "Find a route to this point on the map.",
                           "Route here",
                           lambda a: goto(a, lat, lon, "Map point", "map")))
    return True
