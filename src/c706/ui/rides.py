# SPDX-License-Identifier: GPL-3.0-or-later
"""Menu > Rides: the ride history (decision 261229-165631-76).

    rides_menu(app)     Totals (this week as its second line), then every
                        finished ride, newest first: date, the e-bike mark
                        for an e-bike ride, distance; moving time, ascent,
                        average power (or heart rate), a check mark when a
                        phone or tool has it, the start time
    detail              the ride's summary (ui/pages/summary.py), with
                        "Ride type" under the heading (a choice list; the
                        FIT file is rewritten with the new type by
                        c706.record.retype, in steps while the screen
                        shows the progress), "Merge with previous ride" /
                        "Merge with next ride" for a ride next to it in time
                        (ui/ride_merge.py) and "Delete ride" (confirmed; the
                        text says when the ride is not synced yet)
    unreadable parts    a row above the rides when the repair kept ride
                        files it could not read (<name>.fit.bad): date,
                        size, delete (ui/ride_merge.py)
    totals              this week (from Monday), month, year and all rides:
                        rides, distance, moving time, ascent

The rows come from c706.record.history (one record per ride, unpacked only
for rows that are drawn). While rides are still without a summary (saved by
an older firmware, repaired at start-up) the list works them out a few at a
time between frames and shows how many are left. Keys and touch as in every
list menu.
"""

from c706 import compat
from c706.ui import draw
from c706.ui.layouts import SCREEN_W
from c706.telemetry import ridetype
from c706.ui.menu import CHOICE, INFO, ROW_H, SUB, Item, ListMenu
from c706.ui.pages import summary as S

STEP_MS = 15              # summary work per UI frame while the list is open
TYPE_STEP_MS = 25         # work on a ride type change per UI frame
PREFETCH_MS = 10          # graph columns worked out per frame while a ride's summary shows
REFRESH_MS = 500          # the list is rebuilt at most this often while that runs


def ride_store(app):
    """The link's ride store (index.json: synced flags), the engine's own
    when there is one so both see the same index."""
    eng = getattr(app, "link_engine", None)
    if eng is not None:
        try:
            return eng.store()
        except Exception:       # noqa: BLE001 - LinkError without storage
            return None
    if app.root is None:
        return None
    from c706.link.store import RideStore
    return RideStore(app.root)


def _synced_ids(app):
    st = ride_store(app)
    if st is None:
        return set()
    try:
        return st.synced_ids()
    except (OSError, ValueError, AttributeError):
        return set()


def _now(app):
    try:
        return app.clock.utc()
    except AttributeError:
        return None


def _figure(app, s):
    """Second line of a ride row: moving time, ascent, avg power or HR."""
    parts = []
    t, _ = S.fmt(app, "duration", s.get("moving"))
    parts.append(t)
    t, u = S.fmt(app, "altitude", s.get("ascent"))
    parts.append("%s %s" % (t, u))
    if s.get("power_avg") is not None:
        t, u = S.fmt(app, "power", s["power_avg"])
        parts.append("%s %s" % (t, u))
    elif s.get("hr_avg") is not None:
        t, u = S.fmt(app, "hr", s["hr_avg"])
        parts.append("%s %s" % (t, u))
    return "  ".join(parts)        # narrower than " \u00b7 ": the line is full


class _Rows:
    """The list's items without an object per ride: the fixed rows first,
    then ride k (newest first) made when it is asked for."""

    def __init__(self, menu, fixed, n):
        self.menu = menu
        self.fixed = fixed
        self.n = n
        self._cache = {}

    def __len__(self):
        return len(self.fixed) + self.n

    def __getitem__(self, i):
        nf = len(self.fixed)
        if i < 0:
            i += len(self)
        if i < nf:
            return self.fixed[i]
        if not (0 <= i < nf + self.n):
            raise IndexError(i)
        it = self._cache.get(i)
        if it is None:
            if len(self._cache) > 24:
                self._cache = {}
            it = self.menu.ride_item(i - nf)
            self._cache[i] = it
        return it


class RidesList(ListMenu):
    def __init__(self, app):
        ListMenu.__init__(self, app, "Rides", self._items)
        self.hist = getattr(app, "history", None)
        self._held = False
        self._ver = None
        self._t = 0
        self._synced = set()
        self._year = None
        self._pend = 0

    def enter(self):
        if self.hist is not None and not self._held:
            self.hist.hold()
            self._held = True
        first = not self.items
        keep = self._sel_id()
        ListMenu.enter(self)
        if keep is not None:
            self._select_id(keep)
        elif first and isinstance(self.items, _Rows) and self.items.n:
            self.sel = len(self.items.fixed)     # the newest ride: C opens it
            self._scroll_to_sel()

    def leave(self):
        if self._held and self not in self.app.stack:
            self._held = False
            self.hist.unhold()

    def _sel_id(self):
        if not self.items or not (0 <= self.sel < len(self.items)):
            return None
        return getattr(self.items[self.sel], "rid", None)

    def _select_id(self, rid):
        n = len(self.items)
        nf = len(self.items.fixed) if isinstance(self.items, _Rows) else n
        for i in range(nf, n):
            if self.items[i].rid == rid:
                if i != self.sel:
                    self.sel = i
                    if not (self._dragging or self.animating):
                        self._scroll_to_sel()
                return

    def _items(self):
        app = self.app
        h = self.hist
        fixed = []
        if h is None:
            fixed.append(Item("No storage: rides need the eMMC", INFO))
            return fixed
        self._ver = h.version
        self._synced = _synced_ids(app)
        now = _now(app)
        tz = getattr(app.profile, "tz_min", 0)
        self._year = None
        if now is not None and now > 946771200:
            from c706.record.recorder import civil
            self._year = civil(int(now) + tz * 60)[0]
        n = h.count()
        if n:
            wk = h.totals(now, tz)[0]
            if self._year is not None:
                t, u = S.fmt(app, "distance", wk[2])
                sub = "This week: %d ride%s%s%s %s" % (wk[1], "" if wk[1] == 1 else "s",
                                                       S.SEP, t, u)
            else:
                sub = "Time not set"
            it = Item("Totals", SUB, action=lambda a: totals_screen(a))
            it.sub = sub
            fixed.append(it)
        if h.bad:
            from c706.ui import ride_merge
            it = Item("Unreadable parts", SUB, action=lambda a: ride_merge.BadList(a))
            it.sub = ride_merge.bad_sub(h.bad)
            fixed.append(it)
        p = h.pending()
        self._pend = p
        if p:
            fixed.append(Item("Reading older rides", INFO, value=lambda p=p: "%d left" % p))
        elif h.errors:
            fixed.append(Item("Rides not read", INFO, value=lambda e=h.errors: "%d" % e))
        if not n and not p:
            fixed.append(Item("No rides yet", INFO))
            fixed.append(Item("Saved rides show here", INFO))
        return _Rows(self, fixed, n)

    def ride_item(self, k):
        s = self.hist.get(k)
        loc = S.local_of(s)
        if loc is None:
            label = s["id"]
        else:
            y = S.civil(loc)[0]
            label = S.date_text(loc, y != self._year) + " " + S.clock_text(self.app, loc)
        it = Item(label, SUB, action=lambda a, s=s: self.open_ride(s))
        it.ride = s
        it.rid = s["id"]
        it.synced = s["id"] in self._synced
        return it

    def open_ride(self, s):
        app = self.app
        rid = s["id"]
        synced = rid in self._synced
        from c706.ui import ride_merge
        from c706.ui.ride_graphs import graph_rows
        older, newer = self.hist.neighbours(rid)
        lines, merges = ride_merge.offers(app, s, older, newer)
        return RideDetail(app, s, synced,
                          tuple(merges) + (("Delete ride", lambda a: delete_prompt(a, rid, synced)),),
                          graph_rows(app, s), lines)

    def tick(self, now):
        h = self.hist
        if h is None or not h.loaded():
            return
        if h.pending():
            h.step(STEP_MS, self.app.clock)
        p = h.pending()
        if h.version == self._ver and p == self._pend:
            return
        if p and compat.ticks_diff(now, self._t) < REFRESH_MS:
            return
        self._t = now
        self.refresh()

    def draw_row(self, surf, i, y):
        it = self.items[i]
        s = getattr(it, "ride", None)
        sub = getattr(it, "sub", None)
        if s is None and sub is None:
            ListMenu.draw_row(self, surf, i, y)
            return
        app = self.app
        th = app.theme
        f = app.fonts
        selected = i == self.sel
        bg = th.accent if selected else th.bg
        fg = th.accent_fg if selected else th.fg
        mc = th.accent_fg if selected else th.muted
        surf.fill_rect(0, y, SCREEN_W - 5, ROW_H, bg)
        if not selected:
            surf.hline(14, y + ROW_H - 1, SCREEN_W - 28, th.divider)
        right = SCREEN_W - 16
        draw.chevron_right(surf, right - 8, y + ROW_H // 2, 14, mc, 2)
        right -= 22
        if s is None:
            lf, t, _ = f.fit("body", it.label, right - 16)
            surf.text(lf, t, 16, y - 1 + f.body.ascent - lf.ascent, fg)
            sf, t, _ = f.fit("small", sub, right - 16)
            surf.text(sf, t, 16, y + 29 + f.small.ascent - sf.ascent, mc)
            return
        # line 1: the date, the distance at the right (as large as fits)
        loc = S.local_of(s)
        if loc is None:
            day = s["id"]
            hm = ""
        else:
            day = S.date_text(loc, S.civil(loc)[0] != self._year)
            hm = S.clock_text(app, loc)
        avail = right - 16
        lf, day, lw = f.fit("body", day, avail * 2 // 3)
        base = y + 1 + f.body.ascent
        surf.text(lf, day, 16, base - lf.ascent, fg)
        dt, du = S.fmt(app, "distance", s.get("dist"))
        uw = f.small.measure(du) + 4
        vf, dt, vw = f.fit("body_bold", dt, right - 16 - lw - 10 - uw)
        surf.text(f.small, du, right - uw + 4, base - f.small.ascent, mc)
        surf.text(vf, dt, right - uw - vw, base - vf.ascent, fg)
        # an e-bike ride is marked after the date (the row has no room for
        # the type in words: that is the detail's heading)
        if s.get("type") in ridetype.EBIKE and 16 + lw + 8 + draw.ICON + 6 <= right - uw - vw:
            draw.ebike(surf, 16 + lw + 8, y + 9, mc, fg)
        # line 2: moving time, ascent, average power or heart rate; at the
        # right the start time, after a check mark when the ride is synced
        y2 = y + 29 + f.small.ascent
        x = right
        if hm:
            hw = f.small.measure(hm)
            x -= hw
            surf.text(f.small, hm, x, y2 - f.small.ascent, mc)
        if it.synced:
            cx = x - 12
            cy = y + 40
            c = th.accent_fg if selected else th.ok
            surf.line(cx - 6, cy, cx - 2, cy + 4, c, 2)
            surf.line(cx - 2, cy + 4, cx + 6, cy - 5, c, 2)
            x -= 19
        sf, t, _ = f.fit("small", _figure(app, s), x - 16 - 6)
        surf.text(sf, t, 16, y2 - sf.ascent, mc)


class RideDetail(S.TileList):
    """A ride's summary from the list; while it is shown the ride's graph
    columns are worked out (c706.record.series, PREFETCH_MS per frame) so a
    graph row opens at once."""

    def __init__(self, app, s, synced, actions, graphs, info=()):
        S.TileList.__init__(self, app, "Ride", self._rows)
        self.s = s
        self.synced = synced
        self.actions = actions
        self.graph_rows = graphs
        self.info = info
        self.graphs = bool(graphs)
        self.job = None           # a ride type change that is running (c706.record.retype)
        self.pct = 0

    @property
    def keep_open(self):
        """No menu timeout while the ride file is rewritten."""
        return self.job is not None

    def _rows(self):
        s = self.s
        busy = self.job is not None
        it = Item("Ride type", CHOICE, get=lambda: s.get("type"), put=self.set_type,
                  options=ridetype.options(), enabled=not busy and bool(s.get("id")),
                  value=self._type_text)
        # nothing else acts on the file while it is rewritten
        return S.summary_items(self.app, s, self.synced, () if busy else self.actions,
                               self.graph_rows, self.info, it)

    def _type_text(self):
        if self.job is not None:
            return "Changing %d %%" % self.pct
        return ridetype.label(self.s.get("type"))

    def set_type(self, key):
        """The rider picked a type: the ride's FIT file is rewritten with it
        (a second file and a journal, decision 261230-182200-162)."""
        app = self.app
        s = self.s
        if self.job is not None or key == s.get("type") or not s.get("id"):
            return
        if getattr(app, "merge_job", None) is not None:
            app.notify("Ride type not changed", "A merge is running", timeout_ms=4000)
            return
        from c706.record import retype
        try:
            self.job = retype.Job(app.root, s["id"], key, getattr(app, "history", None),
                                  ride_store(app))
        except retype.RetypeError as e:
            app.notify("Ride type not changed", str(e.args[0]), timeout_ms=4000)
            return
        self.pct = 0

    def _type_done(self):
        from c706.record import retype
        app = self.app
        j = self.job
        self.job = None
        self.animating = False
        if j.state == retype.DONE:
            self.s["type"] = j.key
            eng = getattr(app, "link_engine", None)
            if eng is not None:
                try:
                    eng.ride_changed(j.rid)      # a connected phone hears of it
                except Exception:       # noqa: BLE001 - its next ride.list shows it anyway
                    pass
            app.notify("Ride type changed", ridetype.label(j.key), timeout_ms=3000)
        elif j.error != "Cancelled":
            app.notify("Ride type not changed", j.error or "", timeout_ms=5000)
        if app.top() is self:
            self.refresh()

    def enter(self):
        S.TileList.enter(self)
        if self.graphs:
            from c706.record import series
            series.GRAPHS.want(self.app.root, self.s)

    def leave(self):
        j = self.job
        if j is not None and self not in self.app.stack:
            # closed while the copy was written: the ride stays as it was.
            # Past the journal the change is finished in one go (the swap
            # is a rename and two small writes)
            from c706.record import retype
            if j.state < retype.SWAP:
                j.cancel()
            else:
                j.run()
            self._type_done()

    def render(self, surf, dirty):
        if self.job is None:
            S.TileList.render(self, surf, dirty)
            return
        # frames at the touch rate while the file is rewritten (as the merge
        # screen does); to the list `animating` would mean a glide
        self.animating = False
        S.TileList.render(self, surf, dirty)
        self.animating = True

    def tick(self, now):
        j = self.job
        if j is not None:
            app = self.app
            if app.powered_off:
                j.cancel()
                self.job = None
                return
            clock = app.clock
            t0 = clock.ticks_ms()
            more = True
            while more:
                more = j.step()
                if compat.ticks_diff(clock.ticks_ms(), t0) >= TYPE_STEP_MS:
                    break
            if not more:
                self._type_done()
                return
            p = int(j.progress() * 100)
            if p != self.pct:
                self.pct = p
                self.full = True
            return
        if self.graphs:
            from c706.record import series
            g = series.GRAPHS
            if g.job is not None:
                g.step(PREFETCH_MS, self.app.clock)


def rides_menu(app):
    return RidesList(app)


class TotalsScreen(S.TileList):
    def __init__(self, app):
        S.TileList.__init__(self, app, "Totals", self._rows)
        self.hist = getattr(app, "history", None)
        self._held = False

    def _rows(self):
        app = self.app
        h = self.hist
        if h is None:
            return [Item("No storage", INFO)]
        now = _now(app)
        out = []
        if now is None or now <= 946771200:
            out.append(S.note_item("Time not set: only all rides count"))
        for it in S.totals_items(app, h.totals(now, getattr(app.profile, "tz_min", 0))):
            out.append(it)
        if h.pending():
            out.append(Item("Rides still being read", INFO, value=lambda p=h.pending(): "%d" % p))
        return out

    def enter(self):
        if self.hist is not None and not self._held:
            self.hist.hold()
            self._held = True
        S.TileList.enter(self)

    def leave(self):
        if self._held and self not in self.app.stack:
            self._held = False
            self.hist.unhold()


def totals_screen(app):
    return TotalsScreen(app)


def delete_prompt(app, rid, synced):
    from c706.ui.popups import Confirm
    text = "The FIT file is removed from the device." if synced else \
        "Not synced to a phone or computer yet. The FIT file is removed from the device."
    app.popup_open(Confirm(app, "Delete this ride?", text, "Delete",
                           lambda a: delete_ride(a, rid), danger=True))


def delete_ride(app, rid):
    """Delete ride `rid` now (the rider confirmed): its FIT file, its index
    entry and its summary; a transfer of it to the phone ends."""
    from c706.link.store import LinkError
    st = ride_store(app)
    try:
        if st is None:
            raise LinkError("no storage")
        st.remove(rid)
    except (LinkError, OSError) as e:
        app.notify("Ride not deleted", str(e.args[0]) if e.args else "")
        return False
    eng = getattr(app, "link_engine", None)
    if eng is not None and getattr(eng, "sessions", None):
        try:
            import asyncio
            asyncio.create_task(eng.abort_ride(rid, b"deleted"))
        except (RuntimeError, AttributeError):
            pass
    if isinstance(app.top(), S.TileList):
        app.pop()                 # the ride's detail
    app.notify("Ride deleted", rid + ".fit", timeout_ms=3000)
    return True
