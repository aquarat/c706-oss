# SPDX-License-Identifier: GPL-3.0-or-later
"""Navigation state changes in the event log (docs/design/diag.md, "Event
log"; docs/design/routing.md, "Navigation"): one "nav: ..." line for a
destination set, a search, a preview, Go, Cancel, an off-route episode, a
re-route, an arrival and every failure with its reason.

    navlog.attach(app) -> NavLog or None    # once, from main.main (after the event log opened)
    log.note(what, arg, guide)              # the guide's hook (Guide._note)
    log.event(ev, guide)                    # a listener of the guide
    log.ride(ev, ride)                      # a listener of the ride: a ride start resets the cap

What it hears: the guide's own events ("state", "ready", "failed",
"updated", "arrived", "offer") and its hook, Guide._note(), called where no
event tells enough: "dest" (goto: the source), "search" and "done" (a search
started / came back), "cancel" and "stop" (by whom), "off" and "episode" (an
off-route episode begins / ends) and "nofind" (a re-route that failed or
could not be searched). Both are wrapped by the guide: nothing here can
raise into it.

The lines (digits differ only; every event has its own wording, so the
event log's repeat rule, 3 lines of a shape per 60 s, folds only an event
that repeats):

    nav: destination set by a long tap on the map
    nav: destination set by the phone                 (", to follow at once" with go)
    nav: destination set from the recent places
    nav: destination set to the start
    nav: destination set
    nav: kept destination offered / continued / dropped / dropped by the phone
    nav: waiting for a position fix
    nav: search started
    nav: search finished in 4412 ms, 18234 settled, 612 KB, 13 km
    nav: search failed in 812 ms: No way found
    nav: search cancelled after 300 ms
    nav: search refused: Wi-Fi hotspot is on
    nav: preview ready: route, 13 km
    nav: preview ready: straight line, 4 km (no routing data here)
    nav: go from the preview, following the route     (or ", straight line")
    nav: go without a preview, following the route    (or ", straight line")
    nav: cancelled by the rider (searching)           (or "by the phone"; waiting,
                                                       searching, preview, failed)
    nav: request dropped, a route was loaded
    nav: guidance stopped by the rider                (or "by the phone")
    nav: guidance ended, a route was loaded or unloaded
    nav: arrived
    nav: off the route to the destination             (", re-routing is off")
    nav: off the imported route
    nav: re-route 2 found in 3100 ms, 9012 settled, 420 KB, 11 km, next not before 40 s
    nav: way back 1 found in 310 ms, 800 settled, 90 KB, 1 km, next not before 20 s
    nav: re-route not found in 900 ms: No way found, 2 in a row
    nav: way back not found in 200 ms: No road near that point, 1 in a row
    nav: re-route search cancelled after 300 ms       (or "way back search")
    nav: re-route result not used, the route changed  (or "way back result")
    nav: no search for a way back: Wi-Fi hotspot is on
    nav: no way back found, straight line shown
    nav: back on a route after 95 s
    nav: off-route episode over after 95 s, the guidance or the route ended
    nav: 200 lines logged, no more until the next ride starts
    nav: 37 lines were not logged

No position, no distance to a place other than a route's length in whole
kilometres, and no name of a place is written: a line is built from fixed
words, counters and the reason texts of c706.route.guide (ERRORS).

"KB" is what the search filled of its block, from the router's counters
(labels 16 bytes, heap entries 8, the tile cache's peak, 22 per tile, 1 KB
of context: routing.md, "Memory model").

The cap: CAP lines since the start, or since the last ride started. The
line after the last says that no more are logged; the number left out is
written when the next ride starts, which also starts the count again.

Cost: nothing runs here between events (the ride's listener compares one
string a second); a line is formatted only when its event happens.

Runs on MicroPython 1.29 and CPython 3.11+.
"""

from c706 import compat
from c706.diag import evlog
from c706.route import guide as G

CAP = 200                 # lines since the start or the last ride start

SOURCES = {
    "map": "nav: destination set by a long tap on the map",
    "phone": "nav: destination set by the phone",
    "postcode": "nav: destination set by a postcode",
    "recent": "nav: destination set from the recent places",
    "start": "nav: destination set to the start",
    "restart": "nav: kept destination continued",
}
# why a plan is a straight line, or why nothing was searched (keys of guide.CROW_WHY)
WHY = {"off": "routing is off", "no_pack": "no routing data here",
       "chosen": "chosen after a failed search"}
SEARCH = {"dest": "search", "reroute": "re-route", "rejoin": "way back"}


def reason(key):
    """The words for a failure: the screen's title (guide.ERRORS), the
    straight line's reason, else the key itself (a word of the code)."""
    e = G.ERRORS.get(key)
    if e is not None:
        return e[0]
    w = WHY.get(key)
    if w is not None:
        return w
    return str(key)


def used_kb(st):
    """KB of its block a search with these counters filled; None when the
    counters are not there."""
    try:
        return (st["labelled"] * 16 + st["heap_peak"] * 8 + st["cache_peak"] +
                st["tiles_seen"] * 22 + 1024) // 1024
    except (KeyError, TypeError, IndexError):
        return None


def _km(m):
    return int(m / 1000.0 + 0.5)


def _numbers(st, total_m):
    """', 18234 settled, 612 KB, 13 km' for a found route (what is known of it)."""
    s = ""
    if st is not None:
        try:
            s = ", %d settled" % st["settled"]
        except (KeyError, TypeError, IndexError):
            s = ""
        kb = used_kb(st)
        if kb is not None:
            s = "%s, %d KB" % (s, kb)
    if total_m is not None:
        s = "%s, %d km" % (s, _km(total_m))
    return s


class NavLog:
    def __init__(self, guide, sink=None):
        self.g = guide
        self.sink = sink              # f(line); None: the event log, when one is open
        self.n = 0                    # lines since the start or the last ride start
        self.total = 0                # lines written since the start
        self.skipped = 0              # lines left out since the cap was reached
        self.capped = False           # the line about the cap is written
        self._asked = guide.pending is not None   # a destination was set: not followed
                                      # or dropped yet
        self._previewed = False       # ... and its plan was offered for a preview
        self._quiet = False           # ... and its failure was written with its search
        self._pending = guide.pending
        self._guiding = guide.guiding
        self._kept = guide.kept is not None
        self._off = False             # an off-route line was written for the episode
        self._off_ms = 0
        self._ran = False             # the last failed re-route was written with its search
        self._why = None              # the reason of the last "no search" line of the episode
        self._gave = False            # "straight line shown" written in the episode

    # ---- writing -------------------------------------------------------------

    def _out(self, msg):
        s = self.sink
        if s is not None:
            s(msg)
        elif evlog.get() is not None:
            evlog.log(msg)

    def line(self, msg):
        """One line, within the cap. True when it was written."""
        if self.n >= CAP:
            if not self.capped:
                self.capped = True
                self._out("nav: %d lines logged, no more until the next ride starts" % CAP)
            self.skipped += 1
            return False
        self.n += 1
        self.total += 1
        self._out(msg)
        return True

    def reset(self):
        """A ride started: the count starts again."""
        n = self.skipped
        self.n = 0
        self.skipped = 0
        self.capped = False
        if n:
            self.line("nav: %d lines were not logged" % n)

    def summary(self):
        return {"lines": self.total, "since_reset": self.n, "skipped": self.skipped}

    # ---- the ride ------------------------------------------------------------

    def ride(self, ev, ride):
        if ev == "start":
            try:
                self.reset()
            except Exception:      # noqa: BLE001 - a log line must not stop the ride
                pass

    # ---- the guide's hook (Guide._note) --------------------------------------

    def note(self, what, a, g):
        if what == "done":
            self._done(a, g)
        elif what == "search":
            if a.kind == "dest":
                self.line("nav: search started")
        elif what == "dest":
            self._asked = True
            self._previewed = False
            self._quiet = False
            self._kept = False        # (goto dropped a kept destination)
            w = SOURCES.get(a) or "nav: destination set"
            if a == "phone" and g.req_go:
                w = w + ", to follow at once"
            self.line(w)
        elif what == "cancel":
            who = "phone" if a == "phone" else "rider"
            if g.pending is not None:
                self._asked = False
                self.line("nav: cancelled by the %s (%s)" % (who, g.pending))
            elif g.guiding is None and g.kept is not None:
                self._kept = False
                self.line("nav: kept destination dropped by the %s" % who)
        elif what == "stop":
            self._guiding = None
            self.line("nav: guidance stopped by the %s" % ("phone" if a == "phone" else "rider"))
        elif what == "off":
            self._off = True
            self._off_ms = g.app.clock.ticks_ms()
            self._why = None
            self._gave = False
            self._ran = False
            w = "nav: off the route to the destination" if a == "reroute" \
                else "nav: off the imported route"
            if not g._setting("nav_reroute", True):
                w = w + ", re-routing is off"
            self.line(w)
        elif what == "episode":
            if self._off:
                self._off = False
                self._why = None
                self._gave = False
                self._ran = False
                s = compat.ticks_diff(g.app.clock.ticks_ms(), self._off_ms) // 1000
                if a:
                    self.line("nav: back on a route after %d s" % s)
                else:
                    self.line("nav: off-route episode over after %d s, "
                              "the guidance or the route ended" % s)
        elif what == "nofind":
            self._nofind(g)

    def _done(self, job, g):
        """A search came back (before the guide uses its result)."""
        name = SEARCH.get(job.kind, "search")
        if job.cancelled:
            self.line("nav: %s cancelled after %d ms" % (
                name if job.kind == "dest" else name + " search", job.ms))
            return
        if job.kind == "dest":
            if job.err is None:
                r = job.result
                self.line("nav: search finished in %d ms%s" % (
                    job.ms, _numbers(job.stats, r.total if r is not None else None)))
            else:
                self._quiet = True     # the "failed" event that follows adds nothing
                self.line("nav: search failed in %d ms: %s" % (job.ms, reason(job.err)))
            return
        if g.nav.active is not job.route:
            self.line("nav: %s result not used, the route changed" % name)
            return
        if job.err is not None:
            self._ran = True           # the "nofind" note that follows adds nothing
            self.line("nav: %s not found in %d ms: %s, %d in a row" % (
                name, job.ms, reason(job.err), g._fails + 1))
        # a found one is written at the "updated" event, with the next gap

    def _nofind(self, g):
        """A re-route failed (after the guide counted it)."""
        if self._ran:
            self._ran = False
        else:
            # nothing was searched: once per reason and episode
            if not g._setting("nav_routing", True):
                why = "off"
            else:
                why = g._refused() or "no_pack"
            if why != self._why:
                self._why = why
                self.line("nav: no search for a way back: %s" % reason(why))
        if g._fails >= G.FAIL_MAX and not self._gave:
            self._gave = True
            self.line("nav: no way back found, straight line shown")

    # ---- the guide's events --------------------------------------------------

    def event(self, ev, g):
        if ev == "state":
            self._state(g)
        elif ev == "ready":
            self._previewed = True
            p = g.plan
            if p is None:
                return
            if p.crow:
                self.line("nav: preview ready: straight line, %d km (%s)" % (
                    _km(p.dist_m), reason(p.why)))
            else:
                self.line("nav: preview ready: route, %d km" % _km(p.dist_m))
        elif ev == "failed":
            if self._quiet:
                self._quiet = False
            else:
                self.line("nav: search refused: %s" % reason(g.err))
        elif ev == "updated":
            self._updated(g)
        elif ev == "arrived":
            self._guiding = None
            self.line("nav: arrived")
        elif ev == "offer":
            self._kept = True
            self.line("nav: kept destination offered")

    def _state(self, g):
        p = g.pending
        gd = g.guiding
        if p == G.WAITING and self._pending != G.WAITING:
            self.line("nav: waiting for a position fix")
        if self._asked and p is None:
            self._asked = False
            if gd is not None:
                self._guiding = gd
                self.line("nav: go %s, %s" % (
                    "from the preview" if self._previewed else "without a preview",
                    "straight line" if gd == G.CROW else "following the route"))
            else:
                self.line("nav: request dropped, a route was loaded")
        if self._guiding is not None and gd is None:
            self.line("nav: guidance ended, a route was loaded or unloaded")
        if self._kept and g.kept is None:
            self._kept = False
            self.line("nav: kept destination dropped")
        self._pending = p
        self._guiding = gd

    def _updated(self, g):
        """A re-route or a way back was found and is on the map."""
        ar = g.nav.active
        back = ar is not None and not getattr(ar, "computed", False)
        cr = g.detour if back else ar
        at = g._try_at
        gap = g._reroute_gap(at[0], at[1]) if at is not None else G.REROUTE_GAP_S
        self.line("nav: %s %d found in %d ms%s, next not before %d s" % (
            "way back" if back else "re-route", g._tries, g.last_ms or 0,
            _numbers(g.last_stats, cr.total if cr is not None else None), gap))


def attach(app, sink=None):
    """Log the navigation core of `app` (once; None when there is none)."""
    nav = getattr(app, "nav", None)
    g = getattr(nav, "guide", None) if nav is not None else None
    if g is None:
        return None
    lg = getattr(g, "log", None)
    if isinstance(lg, NavLog):
        return lg
    lg = NavLog(g, sink)
    g.log = lg
    g.listeners.append(lg.event)
    ride = getattr(app, "ride", None)
    if ride is not None and hasattr(ride, "listeners"):
        ride.listeners.append(lg.ride)
    return lg
