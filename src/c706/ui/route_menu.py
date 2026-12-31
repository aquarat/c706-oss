# SPDX-License-Identifier: GPL-3.0-or-later
"""Routes menu (Menu > Routes): import copied files, upload from the phone
over the Wi-Fi hotspot (c706.wifi.screen), pick, load and unload a route,
its climb list, delete, and the climb settings.

GPX and FIT files copied over USB into c706/routes on the eMMC show up as
"Import N new files"; the import runs in the background (app.nav) and the
row shows its progress. Docs: docs/design/routes.md.
"""

from c706.ui.menu import ACTION, CHOICE, INFO, SUB, TOGGLE, Item, ListMenu
from c706.ui.route_view import alt_text, dist_text

REFRESH_MS = 500


def _imp(app):
    return getattr(app.profile, "units", "metric") == "imperial"


class RoutesMenu(ListMenu):
    """ListMenu that rebuilds itself while an import runs."""

    def __init__(self, app, title, items):
        ListMenu.__init__(self, app, title, items)
        self._t = 0
        self._busy = None

    def tick(self, now):
        nav = getattr(self.app, "nav", None)
        busy = nav.importing if nav is not None else None
        if busy is None and self._busy is None:
            return
        from c706 import compat
        if compat.ticks_diff(now, self._t) >= REFRESH_MS or (busy is None) != (self._busy is None):
            self._t = now
            self._busy = busy
            self.refresh()


def routes_menu(app):
    nav = getattr(app, "nav", None)

    def items():
        out = []
        if nav is None or app.root is None:
            out.append(Item("No storage: routes need the eMMC", INFO))
            return out
        busy = nav.importing
        if busy is not None:
            out.append(Item("Importing %s" % busy[0], INFO,
                            value=lambda b=busy: "%d %%" % int(b[1] * 100)))
        else:
            n = len(nav.pending())
            if n:
                out.append(Item("Import %d new file%s" % (n, "" if n == 1 else "s"), ACTION,
                                action=lambda a: nav.start_import()))
        ar = nav.active
        if ar is not None:
            out.append(Item("Climbs on this route", SUB, action=lambda a: climb_list(a, ar),
                            value=lambda: "%d" % len(ar.climbs)))
            out.append(Item("Unload route", ACTION, action=lambda a: _unload(a)))
        if getattr(getattr(app, "hal", None), "net", None) is not None:
            out.append(Item("Upload from phone (Wi-Fi)", SUB, action=_wifi))
        lst = nav.routes()
        if not lst:
            out.append(Item("No routes", INFO))
            out.append(Item("Copy GPX or FIT files to c706/routes", INFO))
        for e in lst:
            on = ar is not None and ar.id == e["id"]
            out.append(Item(e.get("name", e["id"]), SUB,
                            action=(lambda a, rid=e["id"]: route_menu(a, rid)),
                            value=(lambda e=e, on=on: "On" if on else dist_text(
                                e.get("distance"), _imp(app)))))
        s = app.settings
        out.append(Item("Climbs shown", CHOICE, get=lambda: s.get("climb_size"),
                        put=lambda v: _size(app, v),
                        options=[("all", "All"), ("medium", "Medium and large"),
                                 ("large", "Large only")]))
        out.append(Item("Switch to climb page", TOGGLE, get=lambda: s.get("climb_auto"),
                        put=lambda v: app.set_setting("climb_auto", bool(v))))
        if nav.error:
            out.append(Item(nav.error, INFO))
        return out

    return RoutesMenu(app, "Routes", items)


def _wifi(app):
    from c706.wifi.screen import open_hotspot
    return open_hotspot(app)


def _size(app, v):
    app.set_setting("climb_size", v)
    nav = getattr(app, "nav", None)
    if nav is not None:
        nav.size_changed()


def _unload(app):
    app.nav.unload()
    t = app.top()
    if t is not None and hasattr(t, "refresh"):
        t.refresh()


def route_menu(app, rid):
    nav = app.nav

    def items():
        from c706.route import store
        e = store.entry(store.load_index(app.root), rid)
        if e is None:
            return [Item("Route not found", INFO)]
        imp = _imp(app)
        ar = nav.active
        on = ar is not None and ar.id == rid
        out = []
        if on:
            out.append(Item("Unload route", ACTION, action=lambda a: _back(a, nav.unload)))
        else:
            out.append(Item("Load route", ACTION, action=lambda a: _load(a, rid)))
        out.append(Item("Distance", INFO, value=lambda: dist_text(e.get("distance"), imp)))
        el = e.get("elevation", "none")
        out.append(Item("Ascent", INFO, value=lambda: alt_text(e.get("ascent"), imp, False)
                        if el != "none" else "no elevation"))
        out.append(Item("Climbs", INFO, value=lambda: "%d" % (e.get("climbs") or 0)))
        out.append(Item("Elevation from", INFO, value=lambda: {
            "source": "the file", "dem": "elevation data", "none": "none"}.get(el, el)))
        if el == "dem":
            # the DEM licence's notice wherever its data is shown
            from c706.dem.fmt import ATTRIBUTION_SHORT
            out.append(Item(ATTRIBUTION_SHORT, INFO))
        if on:
            out.append(Item("Climb list", SUB, action=lambda a: climb_list(a, nav.active)))
        out.append(Item("Delete route", SUB, action=lambda a: delete_menu(a, rid, e)))
        return out

    return ListMenu(app, "Route", items)


def _load(app, rid):
    ok = app.nav.load(rid)
    if not ok:
        app.notify("Route not loaded", app.nav.error or "")
    app.pop()


def _back(app, f):
    f()
    app.pop()


def delete_menu(app, rid, e):
    def go(a):
        a.nav.delete(rid)
        a.pop(2)
    return ListMenu(app, "Delete %s?" % e.get("name", rid),
                    [Item("Delete", ACTION, action=go), Item("Cancel", ACTION,
                                                         action=lambda a: a.pop())])


def climb_rows(app, ar):
    """[(label, value)] for the climb list: number, length, gain, grade;
    where it starts and its category."""
    imp = _imp(app)
    rows = []
    if ar is None:
        return [("No route loaded", "")]
    if not ar.climbs:
        return [("No climbs on this route", "")]
    from c706.route.c7r import CAT_NAMES
    for i in range(len(ar.climbs)):
        c = ar.climbs[i]
        cat = CAT_NAMES[c.cat] if 0 <= c.cat < len(CAT_NAMES) else ""
        rows.append(("%d  at %s%s" % (i + 1, dist_text(c.start, imp), ("  " + cat) if cat else ""),
                     "%s %s %.1f%%" % (dist_text(c.length, imp), alt_text(c.gain, imp), c.grade)))
    return rows


def climb_list(app, ar):
    from c706.ui.pages.status import InfoList
    return InfoList(app, "Climbs", lambda: climb_rows(app, ar))
