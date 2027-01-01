# SPDX-License-Identifier: GPL-3.0-or-later
"""Page editor: add, remove and reorder pages, choose layouts, and set each
field's source, unit, style and graph window.

Edits change app.pages_doc in place and call app.pages_changed(), which
validates, saves pages.json atomically and rebuilds the page screens.
"""

from c706 import config
from c706.ui import draw, gnss_view, layouts
from c706.ui.menu import ACTION, CHOICE, INFO, SUB, Item, ListMenu
from c706.ui.popups import Confirm

STYLE_LABELS = {"plain": "Plain", "graph": "Graph", "solid": "Zone colour"}
WINDOW_LABELS = ((30, "30 s"), (60, "1 min"), (120, "2 min"), (300, "5 min"), (600, "10 min"))
TYPE_LABELS = {"data": "Data", "map": "Map", "music": "Music", "gnss": "GNSS"}


def _thumb(rows):
    def f(surf, x, y, w, h, fg, bg):
        draw.layout_thumb(surf, rows, x, y, w, h, fg, bg)
    return f


def page_desc(p):
    t = p.get("type")
    if t == "data":
        n = layouts.count(p.get("layout", "6"))
        return "%d field%s" % (n, "" if n == 1 else "s")
    if t == "map":
        n = len(p.get("fields", []))
        return "Map, %d field%s" % (n, "" if n == 1 else "s") if n else "Map"
    return TYPE_LABELS.get(t, t)


def field_desc(app, f):
    src = app.sources.get(f.get("src")) if hasattr(app.sources, "get") else None
    label = src.label if src is not None else str(f.get("src"))
    return label


def field_value(app, f):
    st = f.get("style", "plain")
    if st == "graph":
        return "Graph %s" % _window_label(f.get("window", config.WINDOW_DEFAULT))
    if st == "solid":
        return "Zone colour"
    u = f.get("unit")
    return u if u else ""


def _cell_size(app, i, j):
    """(w, h) of field j of page i as the page lays it out now."""
    p = app.pages_doc["pages"][i]
    cr = getattr(app, "content_rect", None)
    y, h = cr(p) if cr is not None else (layouts.CONTENT_Y, layouts.CONTENT_H)
    if p.get("type") == "map":
        rects = layouts.map_cells(len(p.get("fields", [])), y, h)
    else:
        rects = layouts.cells(p.get("layout", "6"), y=y, h=h)
    r = rects[j] if j < len(rects) else (0, 0, 0, 0)
    return r[2], r[3]


def _window_label(w):
    for v, t in WINDOW_LABELS:
        if v == w:
            return t
    return "%d s" % w


def pages_menu(app):
    doc = app.pages_doc

    def items():
        out = []
        pages = doc["pages"]
        for i in range(len(pages)):
            p = pages[i]
            thumb = None
            if p.get("type") == "data":
                thumb = _thumb(layouts.LAYOUTS.get(p.get("layout", "6"), (2, 2, 2)))
            out.append(Item("Page %d" % (i + 1), SUB, action=(lambda a, k=i: page_menu(a, k)),
                            value=(lambda q=p: page_desc(q)), thumb=thumb))
        if len(pages) < config.MAX_PAGES:
            out.append(Item("Add page", SUB, action=add_page_menu))
        return out

    return ListMenu(app, "Pages", items)


def add_page_menu(app):
    def add(kind):
        def f(a):
            pages = a.pages_doc["pages"]
            pages.append(config.new_page(kind))
            a.pages_changed()
            a.pop()
            a.push(page_menu(a, len(pages) - 1))
        return f

    return ListMenu(app, "Add page", [
        Item("Data page", ACTION, action=add("data")),
        Item("Map page", ACTION, action=add("map")),
        Item("Music page", ACTION, action=add("music")),
        Item("GNSS page", ACTION, action=add("gnss")),
    ])


def page_menu(app, i):
    doc = app.pages_doc

    def items():
        pages = doc["pages"]
        if i >= len(pages):
            return [Item("Page removed", INFO)]
        p = pages[i]
        t = p.get("type")
        out = []
        if t == "data":
            lay = p.get("layout", "6")
            out.append(Item("Layout", SUB, action=lambda a: layout_menu(a, i),
                            value=lambda: layouts.LABELS.get(lay, lay),
                            thumb=_thumb(layouts.LAYOUTS.get(lay, (2, 2, 2)))))
        if t == "map":
            out.append(Item("Fields under the map", CHOICE,
                            get=lambda: len(p.get("fields", [])),
                            put=lambda v: _set_map_fields(app, i, v),
                            options=[(0, "None"), (1, "1"), (2, "2"), (3, "3"), (4, "4")]))
            out.append(Item("Orientation", CHOICE, get=lambda: p.get("orient", "heading"),
                            put=lambda v: _set_key(app, i, "orient", v),
                            options=[("heading", "Heading up"), ("north", "North up")]))
            out.append(Item("Labels", CHOICE, get=lambda: p.get("labels", "on"),
                            put=lambda v: _set_labels(app, i, v), options=LABEL_OPTIONS))
        if t == "gnss":
            out.append(Item("Sky plot", CHOICE, get=lambda: p.get("orient", "north"),
                            put=lambda v: _set_gnss_orient(app, i, v),
                            options=[("north", "North up"), ("heading", "Heading up")]))
        fields = p.get("fields", [])
        for j in range(len(fields)):
            out.append(Item("%d  %s" % (j + 1, field_desc(app, fields[j])), SUB,
                            action=(lambda a, k=j: field_menu(a, i, k)),
                            value=(lambda f=fields[j]: field_value(app, f))))
        n = len(pages)
        out.append(Item("Move earlier", ACTION, action=lambda a: _move(a, i, -1), enabled=i > 0))
        out.append(Item("Move later", ACTION, action=lambda a: _move(a, i, 1), enabled=i < n - 1))
        out.append(Item("Remove page", ACTION, action=lambda a: _remove(a, i), enabled=n > 1))
        return out

    m = ListMenu(app, "Page %d" % (i + 1), items)
    return m


def _set_key(app, i, key, v):
    app.pages_doc["pages"][i][key] = v
    app.pages_changed()


# map labels (decision 261229-172445-72); "on" is stored as no key
LABEL_OPTIONS = [("on", "On"), ("few", "Fewer"), ("off", "Off")]


def _set_labels(app, i, v):
    p = app.pages_doc["pages"][i]
    if v == "on":
        p.pop("labels", None)
    else:
        p["labels"] = v
    app.pages_changed()


def _set_gnss_orient(app, i, v):
    """GNSS page sky plot: "heading" is stored, north up is no key."""
    p = app.pages_doc["pages"][i]
    if v == "heading":
        p["orient"] = "heading"
    else:
        p.pop("orient", None)
    app.pages_changed()


def _set_map_fields(app, i, n):
    p = app.pages_doc["pages"][i]
    fields = p.get("fields", [])
    used = [f["src"] for f in fields]
    while len(fields) < n:
        sid = "speed"
        for cand in config.FILLERS:
            if cand not in used and cand in app.sources:
                sid = cand
                break
        fields.append({"src": sid})
        used.append(sid)
    p["fields"] = fields[:n]
    app.pages_changed()


def _move(app, i, d):
    pages = app.pages_doc["pages"]
    j = i + d
    if j < 0 or j >= len(pages):
        return
    pages[i], pages[j] = pages[j], pages[i]
    app.pages_changed()
    app.pop()
    app.push(page_menu(app, j))


def _remove(app, i):
    def ok(a):
        pages = a.pages_doc["pages"]
        if len(pages) > 1 and i < len(pages):
            pages.pop(i)
            a.pages_changed()
        a.pop()
    app.popup_open(Confirm(app, "Remove page %d?" % (i + 1), "Its fields are removed with it.",
                           "Remove", ok, danger=True))


def layout_menu(app, i):
    p = app.pages_doc["pages"][i]
    cur = p.get("layout", "6")
    sel = 0
    items = []
    for k in range(len(layouts.ORDER)):
        name = layouts.ORDER[k]
        if name == cur:
            sel = k

        def choose(a, nm=name):
            q = a.pages_doc["pages"][i]
            q["layout"] = nm
            q["fields"] = config._fit_fields(q.get("fields", []), layouts.count(nm), a.sources)
            a.pages_changed()
            a.pop()

        items.append(Item(layouts.LABELS[name], ACTION, action=choose,
                          thumb=_thumb(layouts.LAYOUTS[name]),
                          value=(lambda on=(name == cur): "Current" if on else "")))
    return ListMenu(app, "Layout", items, sel)


def field_menu(app, i, j):
    def field():
        return app.pages_doc["pages"][i]["fields"][j]

    def src():
        return app.sources.get(field().get("src"))

    def put(key, v):
        f = field()
        if v is None:
            if key in f:
                del f[key]
        else:
            f[key] = v
        if key == "style" and v == "graph" and "window" not in f:
            f["window"] = config.WINDOW_DEFAULT
        app.pages_changed()

    def items():
        s = src()
        out = [Item("Data", SUB, action=lambda a: categories_menu(a, i, j),
                    value=lambda: s.label if s is not None else "?")]
        if s is not None:
            opts = [("", "Automatic")]
            if len(s.units) > 1:
                for u in s.units:
                    opts.append((u, u))
            out.append(Item("Unit", CHOICE, get=lambda: field().get("unit", ""),
                            put=lambda v: put("unit", v if v else None), options=opts,
                            enabled=len(s.units) > 1))
            styles = config.styles_for(s)
            out.append(Item("Style", CHOICE, get=lambda: field().get("style", "plain"),
                            put=lambda v: put("style", None if v == "plain" else v),
                            options=[(st, STYLE_LABELS[st]) for st in styles],
                            enabled=len(styles) > 1))
            if "graph" in styles:
                out.append(Item("Graph window", CHOICE,
                                get=lambda: field().get("window", config.WINDOW_DEFAULT),
                                put=lambda v: put("window", v), options=list(WINDOW_LABELS),
                                enabled=field().get("style") == "graph"))
            if s.id == gnss_view.SOURCE_ID:
                out.append(Item("Sky plot", CHOICE, get=lambda: field().get("orient", "north"),
                                put=lambda v: put("orient", None if v == "north" else v),
                                options=[("north", "North up"), ("heading", "Heading up")]))
        return out

    return ListMenu(app, "Field %d" % (j + 1), items)


def categories_menu(app, i, j):
    try:
        from c706.telemetry.sources import CATEGORIES
    except ImportError:
        CATEGORIES = ()
    items = []
    for c in CATEGORIES:
        lst = app.sources.category(c)
        if lst:
            items.append(Item(c, SUB, action=(lambda a, cat=c: sources_menu(a, i, j, cat)),
                              value=(lambda n=len(lst): "%d" % n)))
    return ListMenu(app, "Choose data", items)


def sources_menu(app, i, j, cat):
    cur = app.pages_doc["pages"][i]["fields"][j].get("src")
    lst = app.sources.category(cat)
    sel = 0
    items = []
    w, h = _cell_size(app, i, j)
    for k in range(len(lst)):
        s = lst[k]
        # the GNSS view only where its smallest mode fits the cell
        if s.id == gnss_view.SOURCE_ID and not gnss_view.fits(w, h):
            continue
        # route profile / climb views likewise (c706.ui.route_view)
        if s.id in ("route_profile", "climb"):
            from c706.ui import route_view
            if not route_view.fits(s.id, w, h):
                continue
        if s.id == cur:
            sel = len(items)

        def choose(a, sid=s.id):
            f = a.pages_doc["pages"][i]["fields"][j]
            f.clear()
            f["src"] = sid
            a.pages_changed()
            a.pop(2)

        items.append(Item(s.label, ACTION, action=choose,
                          value=(lambda on=(s.id == cur): "Current" if on else "")))
    return ListMenu(app, cat, items, sel)
