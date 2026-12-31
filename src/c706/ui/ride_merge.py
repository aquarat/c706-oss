# SPDX-License-Identifier: GPL-3.0-or-later
"""Menu > Rides: merging rides that are parts of one outing, and the
unreadable parts the repair kept (decision 261230-135000-142;
docs/design/ui.md "Ride history").

    offers(app, s, older, newer)   for a ride's detail: "Merge with previous
                                   ride" / "Merge with next ride" when the
                                   ride next to it ended (or began) within
                                   merge.OFFER_GAP_S of it and the two do
                                   not overlap, and a line saying so when
                                   the files themselves show they are one
                                   ride (a file opened again mid-ride)
    MergeScreen(app, ids)          the confirmation: every part's start and
                                   recorded time and the gaps between them,
                                   then Merge / Cancel; while the merge runs
                                   (c706.record.merge, STEP_MS of work per
                                   frame) a progress bar; then "Rides
                                   merged" with the new file's name, or why
                                   it failed and that the rides are unchanged
    prompt(app, ids, title, text)  a popup that opens the confirmation
    after_ride(app, rid)           the prompt when the ride that just ended
                                   follows one the start-up repair recovered
    after_repair(app, paths)       the prompt when a recovered ride and the
                                   ride after it are two files of one ride
    BadList                        "Unreadable parts": the <name>.fit.bad
                                   files, with date, size and a delete

More than two parts are merged by repeating: the merged ride offers the next
one. Keys and touch as in every list menu.
"""

from c706 import compat
from c706.record import history
from c706.record import merge as M
from c706.ui.layouts import SCREEN_W
from c706.ui.menu import ACTION, INFO, ROW_H, Item
from c706.ui.pages import summary as S

STEP_MS = 25              # merge work per frame while its screen shows,
STEPS_MAX = 8             # and at most this many steps (a clock that stands still in a frame)
FAR_S = 3600              # a gap longer than this is pointed out


def _hms(s):
    s = int(s)
    return "%d:%02d:%02d" % (s // 3600, (s // 60) % 60, s % 60)


def _info(root, rid):
    try:
        return M.part_info(root, rid)
    except (OSError, ValueError, IndexError):
        return None


def _when(app, first, tz):
    """"Tue 29 Dec 07:15" of UTC seconds in the ride's own offset."""
    loc = first + (tz or 0) * 60
    return S.date_text(loc, False) + " " + S.clock_text(app, loc)


def _near(a, b):
    """False when the summaries of two rides (a the older) already show a
    gap too long for an offer: their files are then not read."""
    sa = a.get("start")
    sb = b.get("start")
    ea = a.get("elapsed")
    if not sa or not sb or ea is None:
        return True
    return sb - (sa + ea) <= M.OFFER_GAP_S


def offers(app, s, older=None, newer=None):
    """(lines, actions) for the detail of ride summary `s`: `older` and
    `newer` are the summaries of the rides next to it in the history. The
    files are read (the first and last bytes of each) only for a ride whose
    summary puts it within reach."""
    root = app.root
    if root is None or not s.get("id"):
        return (), ()
    if older is not None and not _near(older, s):
        older = None
    if newer is not None and not _near(s, newer):
        newer = None
    if older is None and newer is None:
        return (), ()
    me = _info(root, s["id"])
    if me is None:
        return (), ()
    mine = M.span(me, s)
    lines = []
    acts = []
    for other, before in ((older, True), (newer, False)):
        if other is None:
            continue
        oi = _info(root, other["id"])
        if oi is None:
            continue
        theirs = M.span(oi, other)
        gap = M.gap_s(theirs, mine) if before else M.gap_s(mine, theirs)
        one = M.linked(oi, me) if before else M.linked(me, oi)
        if gap is None or gap < 0 or (gap > M.OFFER_GAP_S and not one):
            continue
        if one:
            lines.append("Continues the previous ride" if before else "Continued in the next ride")
        ids = [other["id"], s["id"]] if before else [s["id"], other["id"]]
        acts.append(("Merge with previous ride" if before else "Merge with next ride",
                     lambda a, ids=ids: a.push(MergeScreen(a, ids))))
    return lines, acts


class MergeScreen(S.TileList):
    def __init__(self, app, ids):
        S.TileList.__init__(self, app, "Merge rides", self._rows)
        self.ids = list(ids)
        self.job = None
        self.state = "ask"        # ask / working / done / failed / pending
        self.merged = None        # (id, parts, files left for the next start) once done
        self.reason = None
        self.pct = 0
        self._facts = None

    @property
    def keep_open(self):
        """No menu timeout while the merge runs (App._menu_timeout closes
        menus during a ride, which would stop it)."""
        return self.state == "working"

    # ---- the parts ----

    def facts(self):
        """[(id, first, last, tz)] oldest first, and the text of what stops
        the merge (None: nothing does)."""
        if self._facts is not None:
            return self._facts
        app = self.app
        h = getattr(app, "history", None)
        out = []
        stop = None
        try:
            if h is not None:
                h.hold()
            for rid in self.ids:
                info = _info(app.root, rid)
                s = h.find(rid) if h is not None else None
                if info is None:
                    stop = "A ride file cannot be read"
                    continue
                first, last = M.span(info, s)
                if first is None:
                    stop = "A ride has no start time"
                    continue
                tz = s.get("tz") if s is not None else getattr(app.profile, "tz_min", 0)
                out.append((rid, first, last, tz))
        finally:
            if h is not None:
                h.unhold()
        out.sort(key=lambda p: p[1])
        for k in range(1, len(out)):
            end = out[k - 1][2]
            if end is not None and out[k][1] < end:
                stop = "These rides overlap in time"
        if len(out) < 2 and stop is None:
            stop = "Two rides are needed"
        self._facts = (out, stop)
        return self._facts

    def _rows(self):
        st = self.state
        if st == "working":
            bar = Item("Merging", INFO)
            bar.bar = True
            return [S.head_item("Merging rides", "The rides are kept until it is done"), bar,
                    Item("Cancel", ACTION, action=lambda a: self.cancel())]
        if st == "done":
            rid, parts, left = self.merged
            out = [S.head_item("Rides merged", rid + ".fit")]
            if left:
                out.append(Item("%d old file%s removed at the next start" % (
                    left, " is" if left == 1 else "s are"), INFO))
            out.append(Item("Done", ACTION, action=lambda a: a.pop()))
            return out
        if st == "failed":
            return [S.head_item("Not merged", "The rides are unchanged"),
                    S.note_item(self.reason or "The merge failed"),
                    Item("Close", ACTION, action=lambda a: a.pop())]
        if st == "pending":
            return [S.head_item("Merge not finished", "It is finished at the next start"),
                    S.note_item(self.reason or ""),
                    Item("Close", ACTION, action=lambda a: a.pop())]
        app = self.app
        parts, stop = self.facts()
        n = len(parts)
        out = [S.head_item("%d rides become one" % n if n > 1 else "Merge rides",
                           "One FIT file replaces them")]
        far = False
        for k in range(n):
            rid, first, last, tz = parts[k]
            if k:
                end = parts[k - 1][2]
                gap = None if end is None else first - end
                if gap is not None and gap > FAR_S:
                    far = True
                out.append(Item("Gap", INFO, value=lambda t=("--" if gap is None else _hms(gap)): t))
            dur = "--" if last is None else _hms(last - first)
            out.append(Item(_when(app, first, tz), INFO, value=lambda t=dur: t))
        if stop is not None:
            out.append(S.note_item(stop))
            out.append(Item("Close", ACTION, action=lambda a: a.pop()))
            return out
        if far:
            out.append(S.note_item("More than an hour apart"))
        out.append(Item("Merge", ACTION, action=lambda a: self.start()))
        out.append(Item("Cancel", ACTION, action=lambda a: a.pop()))
        return out

    # ---- the job ----

    def start(self):
        from c706.ui.rides import ride_store
        app = self.app
        parts, stop = self.facts()
        if stop is not None or self.job is not None:
            return
        if getattr(app, "merge_job", None) is not None:
            # one merge at a time (another screen's is still running)
            self.state = "failed"
            self.reason = "Another merge is running"
            return
        if self._dragging or self.animating:
            self._stop()
        self.job = M.Merge(app.root, [p[0] for p in parts], getattr(app, "history", None),
                           ride_store(app))
        app.merge_job = self.job
        self.state = "working"
        self.pct = 0
        self.sel = -1

    def cancel(self):
        """Stop the merge; the rides stay and the question shows again."""
        j = self.job
        if j is not None and self.state == "working":
            j.cancel()
            self._finished()

    def leave(self):
        j = self.job
        if j is not None and self.state == "working" and self not in self.app.stack:
            j.cancel()                # closed while it ran: the rides stay as they are
            self._clear()

    def _clear(self):
        app = self.app
        if getattr(app, "merge_job", None) is self.job:
            app.merge_job = None
        self.job = None

    def tick(self, now):
        j = self.job
        if j is None or self.state != "working":
            return
        app = self.app
        if app.powered_off:
            j.cancel()
            self._clear()
            return
        clock = app.clock
        t0 = clock.ticks_ms()
        n = 0
        while j.step():
            n += 1
            if n >= STEPS_MAX or compat.ticks_diff(clock.ticks_ms(), t0) >= STEP_MS:
                break
        if j.phase == M.DONE:
            self._finished()
            return
        p = int(j.progress() * 100)
        if p != self.pct:
            self.pct = p
            self.full = True

    def _finished(self):
        app = self.app
        j = self.job
        self._clear()
        self.animating = False
        if j.state == "done":
            _tell_link(app, j)
            self.state = "done"
            self.merged = (j.id, j.ids, j.left_over)
            self.sel = -1
        elif j.error == "Cancelled":
            self.state = "ask"
        else:
            self.state = "pending" if j.state == "pending" else "failed"
            self.reason = j.error
        if app.top() is self:
            self.refresh()

    def on_close(self):
        """Closed for good: after a merge the detail under this screen shows
        a ride that is now part of the merged one, so it goes too."""
        if self.state != "done":
            return
        app = self.app
        s = getattr(app.top(), "s", None)
        if isinstance(s, dict) and s.get("id") in self.merged[1]:
            app.pop()

    # ---- drawing ----

    def render(self, surf, dirty):
        if self.job is None or self.state != "working":
            S.TileList.render(self, surf, dirty)
            return
        # `animating` asks App.ui_task for frames at the touch rate while
        # the merge works. To the list it means a glide (which it would end
        # at once), so the list is drawn without it
        self.animating = False
        S.TileList.render(self, surf, dirty)
        self.animating = True

    def draw_row(self, surf, i, y):
        it = self.items[i]
        if not getattr(it, "bar", False):
            S.TileList.draw_row(self, surf, i, y)
            return
        app = self.app
        th = app.theme
        f = app.fonts
        surf.fill_rect(0, y, SCREEN_W - 5, ROW_H, th.bg)
        j = self.job
        label = "Checking the merged file" if j is not None and j.phase >= M.CHECK else \
            "Copying the records"
        pt = "%d %%" % self.pct
        pw = f.small.measure(pt)
        lf, t, _ = f.fit("small", label, SCREEN_W - 48 - pw)
        surf.text(lf, t, 16, y + 8, th.fg)
        surf.text(f.small, pt, SCREEN_W - 16 - pw, y + 8, th.muted)
        bw = SCREEN_W - 32
        surf.fill_rect(16, y + 36, bw, 8, th.button_bg)
        surf.fill_rect(16, y + 36, bw * self.pct // 100, 8, th.accent)


def _tell_link(app, job):
    """A phone that is connected hears of the merged ride as of a new one
    (`ride_saved`); a transfer of one of the parts ends."""
    eng = getattr(app, "link_engine", None)
    if eng is None:
        return
    try:
        if getattr(eng, "sessions", None):
            import asyncio
            for rid in job.ids:
                asyncio.create_task(eng.abort_ride(rid, b"deleted"))
        eng.ride_saved(M.fit_path(app.root, job.id))
    except Exception:       # noqa: BLE001 - the phone lists the rides again anyway
        pass


# ---- prompts ---------------------------------------------------------------------------------

def prompt(app, ids, title, text):
    """Ask once, over whatever is shown; "Merge" opens the confirmation with
    the details. Not while a merge is running. -> True when asked."""
    from c706.ui.popups import Confirm
    if getattr(app, "merge_job", None) is not None:
        return False
    app.popup_open(Confirm(app, title, text, "Merge", lambda a: a.push(MergeScreen(a, ids)),
                           cancel_label="Later"))
    return True


def _id_of(path):
    name = path.rsplit("/", 1)[-1]
    return name[:-4] if name.endswith(".fit") else name


def _neighbours(app, rid):
    """(older, newer) ids next to ride `rid` among the finished rides."""
    try:
        ids = sorted(history.finished(app.root).keys())
    except OSError:
        return None, None
    if rid not in ids:
        return None, None
    i = ids.index(rid)
    return (ids[i - 1] if i > 0 else None), (ids[i + 1] if i + 1 < len(ids) else None)


def after_ride(app, rid):
    """The ride that just ended (`rid`, finished) follows a ride that was cut
    off and recovered at this start: ask whether the two are one. -> True
    when asked."""
    recovered = getattr(app, "recovered", None)
    if not recovered or app.root is None or app.powered_off:
        return False
    older, _ = _neighbours(app, rid)
    if older is None or older not in [_id_of(p) for p in recovered]:
        return False
    a = _info(app.root, older)
    b = _info(app.root, rid)
    if a is None or b is None:
        return False
    gap = M.gap_s(M.span(a), M.span(b))
    if gap is None or gap < 0 or gap > M.OFFER_GAP_S:
        return False
    return prompt(app, [older, rid], "This ride is in 2 parts",
                  "The ride before it was cut off %s earlier. Merge them?" % _hms(gap))


def after_repair(app, paths):
    """The start-up repair finished `paths`: when one of them and the ride
    after it are two files of one ride (the later file was opened again
    mid-ride), ask whether to merge them. -> True when asked."""
    if app.root is None or app.powered_off or app.ride.state != "stopped":
        return False
    for p in paths:
        rid = _id_of(p)
        _, newer = _neighbours(app, rid)
        if newer is None:
            continue
        a = _info(app.root, rid)
        b = _info(app.root, newer)
        if a is not None and b is not None and M.linked(a, b):
            return prompt(app, [rid, newer], "A ride is in 2 parts",
                          "Storage failed during it. Merge the parts?")
    return False


# ---- unreadable parts ------------------------------------------------------------------------

def bad_sub(bad):
    n = len(bad)
    size = 0
    for _, sz in bad:
        size += sz or 0
    return "%d file%s%s%s" % (n, "" if n == 1 else "s", S.SEP, S.size_text(size))


def bad_label(app, name):
    """The start of an unreadable part from its name (the local start time)."""
    loc = history.id_local(name)
    if loc is None:
        return name
    return S.date_text(loc, True, False) + " " + S.clock_text(app, loc)


class BadList(S.TileList):
    """Rides > Unreadable parts: ride files the repair could not read, kept
    as <name>.fit.bad. A row deletes its file after a confirmation."""

    def __init__(self, app):
        S.TileList.__init__(self, app, "Unreadable parts", self._rows)

    def _rows(self):
        app = self.app
        try:
            bad = history.bad_files(app.root) if app.root is not None else []
        except OSError:
            bad = []
        h = getattr(app, "history", None)
        if h is not None:
            h.bad = bad
        out = [S.head_item("Ride files that could not be read",
                           "Select one to delete it")]
        for name, size in bad:
            out.append(Item(bad_label(app, name), ACTION,
                            action=lambda a, n=name: bad_prompt(a, n),
                            value=lambda t=S.size_text(size): t))
        if not bad:
            out.append(Item("None", INFO))
        return out


def bad_prompt(app, name):
    from c706.ui.popups import Confirm
    app.popup_open(Confirm(app, "Delete this file?", name, "Delete",
                           lambda a: bad_delete(a, name), danger=True))


def bad_delete(app, name):
    ok = app.root is not None and history.remove_bad(app.root, name)
    t = app.top()
    if isinstance(t, BadList):
        t.refresh()
    h = getattr(app, "history", None)
    if h is not None:
        h.version += 1            # an open Rides list drops its row when none is left
    if ok:
        app.notify("File deleted", name, timeout_ms=3000)
    else:
        app.notify("File not deleted", name)
    return ok
