# SPDX-License-Identifier: GPL-3.0-or-later
"""Destinations, re-routing and turn guidance (app.nav.guide; docs/design/
routing.md, "Navigation"; decisions 261230-114000-117, 261230-134000-128).

    g = Guide(nav)                    # made by route.nav.Nav
    g.goto(lat_e7, lon_e7, name, go=False, source="phone") -> state
    g.go() / g.cancel() / g.stop()
    g.back_to_start()
    g.kept                            # the destination kept over a restart (an offer)
    g.resume() / g.forget()           # the rider's yes / no to it
    g.tick()                          # once a second, after Nav.tick()
    g.state                           # "idle" "waiting" "searching" "preview"
                                      # "following" "crow" "failed"
    g.status()                        # dict for the link's nav.status
    g.recent                          # [{"lat", "lon", "name", "t"}], newest first
    g.listeners                       # f(event, guide): "state", "ready",
                                      # "failed", "updated", "arrived", "offer"
    g.log                             # None, or the navigation log (route.navlog):
                                      # log.note(what, arg, guide) from _note()

A request (a destination from the phone, a long tap on the map, a recent
place) is `pending`: waiting for a fix, searching, a plan ready to preview,
or failed. A plan is a found route (route.computed.ComputedRoute with its
summary) or a straight line. go() makes it the guidance: `guiding` is
"following" (the found route is the app's active route) or "crow" (a
straight line, bearing and distance). A new request does not stop the
guidance that runs; go() replaces it.

A destination that was being guided to when the device went off is `kept`
(decision 261230-161200-156): nothing is searched and no route is replaced
for it. The first tick emits "offer" (the UI asks "Continue to <name>?");
resume() finds the way again and follows it without a preview, forget()
drops it. It is also dropped when the rider asks for another destination or
loads a route.

Straight-line ("crow-flies") plans: the "Routing" switch is off, no routing
pack holds both ends, or the rider chose it after a failed search.
A search is refused while the Wi-Fi hotspot is on, while Menu > Maps is open
or its Wi-Fi is on (the installer's downloads need the same internal RAM and
may replace the routing pack; the installer does not open while searching()
is true), while a route import runs, or PSRAM is short.

Re-routing ("Re-routing" switch, on by default), once the route matcher has
been off the route for OFF_S seconds, OFF_M or more away and moving:
- a destination's route is recomputed from the fix to the destination;
- an imported route is re-joined: a detour to the cheapest point of the
  next 3 km of it (c706.routing.rejoin), drawn as a second line
  (app.detour); the route stays loaded and its matcher picks it up again.
After FAIL_MAX failed searches in a row: "Off route" and a straight line to
the destination (or to where the route was left), and another try once the
rider is RETRY_M further.

An off-route episode lasts from leaving the route until the rider is on a
route again (the route, the new one, or the way back). Within one the rider
is told each thing once ("Off route", then "Route updated" or "Way back
found", or "No way back found"), with its tone once. A new route that the
rider does not reach (off the roads of the pack: a park, a new road) is
replaced silently, with the gap between searches doubling from
REROUTE_GAP_S to REROUTE_GAP_MAX_S; a rider who has moved RETRY_M since the
last search gets the next one after REROUTE_GAP_S (review finding nav-1,
decision 261230-161700-157).

Searches run off the UI task: in a thread on the device (main._in_thread),
inline elsewhere. The search's 1.5 MiB block exists only while one runs.
One search at a time (_start): a new destination cancels the search that
runs, a re-route's included, and its own starts when that one's thread has
ended and given its block back (review finding nav-8); a re-route does not
start while a thread is still ending. A way back or a re-route that comes
back for a route that is no longer the active one is dropped (nav-12).

Telemetry channels put each tick: route_off (m off the route), route_next
(m to the next cue), route_turn (its text), dest_dist and dest_bearing (the
straight line to the destination, or to the end of an imported route),
route_left for straight-line guidance and detours, and route_eta (at this
ride's average moving speed, else the ride history's, else 20 km/h).

Runs on MicroPython 1.29 and CPython 3.11+.
"""

import json
import math

from c706 import compat
from c706.maps import proj

IDLE = "idle"
WAITING = "waiting"
SEARCHING = "searching"
PREVIEW = "preview"
FOLLOWING = "following"
CROW = "crow"
FAILED = "failed"

# re-routing (decision 261230-114000-117)
OFF_S = 8                 # off the route this long before a re-route
OFF_M = 40.0              # ... and this far from it (or twice the GNSS accuracy)
OFF_SPEED = 2.0           # m/s: not at a cafe stop
REROUTE_GAP_S = 20        # between two re-routes
REROUTE_GAP_MAX_S = 320   # ... doubling up to this while the new route is not reached
FAIL_MAX = 3              # failed searches in a row before the straight line
RETRY_M = 300.0           # ... and how much further before another try; also how far
                          # the rider moves before a new route is searched without the
                          # longer gap
ARRIVE_M = 30.0
ARRIVE_SPEED = 1.4        # m/s (5 km/h)
ARRIVE_S = 5
ETA_MIN_SPEED = 1.5       # m/s average moving speed trusted for an arrival time (as Nav)
RECENT_MAX = 10
NAME_MAX = 48             # characters of a destination's name that are kept
NAME_BYTES = 80           # ... and bytes of UTF-8: nav.status, a nav.recent row and the
                          # nav event with the name fit the link's smallest frame (160)
MEM_SPARE = 1024 * 1024   # PSRAM that must stay free beside the search block
READY_MS = 20000          # the "Route ready" banner while riding
FILE = "nav.json"

# search failures -> (title, text) for the screen, and the link's err text
ERRORS = {
    "too_long": ("Route too long", "The C706 cannot work out a route this long."),
    "no_route": ("No way found", "No way there on roads and paths open to bicycles."),
    "no_road": ("No road near that point", "Nothing to ride on within 750 m."),
    # each end has roads in a routing pack, no pack has both (decision 261230-230000-190)
    "two_packs": ("Ends in different packs", "A route cannot run from one routing pack "
                  "into another."),
    "hotspot": ("Wi-Fi hotspot is on", "Turn the hotspot off to find a route."),
    "wifi": ("Wi-Fi is on", "Leave Menu > Maps to find a route."),
    "memory": ("Not enough memory", "Not enough free memory to find a route."),
    "busy": ("Route import running", "Try again when the import has finished."),
    "data": ("Routing data error", "The routing pack could not be read."),
}
LINK_ERR = {"too_long": "too long", "no_route": "no way", "no_road": "no road",
            "hotspot": "hotspot", "memory": "memory", "data": "data", "busy": "busy",
            "wifi": "wifi", "two_packs": "no road"}
# why a plan is a straight line
CROW_WHY = {"off": "Routing is off", "no_pack": "No routing data here",
            "two_packs": "Ends in different packs", "chosen": "Straight line"}


def dist_text(m, imperial=False):
    """'150 m', '1.2 km' for banners; imperial: '500 ft', '0.8 mi'."""
    if imperial:
        mi = m / 1609.344
        if mi < 0.2:
            return "%d ft" % (int(m * 3.28084 / 50.0 + 0.5) * 50)
        return "%.1f mi" % mi
    if m < 1000:
        return "%d m" % (int(m / 10.0 + 0.5) * 10)
    return "%.1f km" % (m / 1000.0)


def clip_name(name):
    """A destination's name as it is kept: NAME_MAX characters and NAME_BYTES
    bytes of UTF-8 at most (independent review 261230, finding nav-7: 48
    characters of three bytes each made nav.status and nav.recent answer
    "too big" at the smallest frame)."""
    return compat.clip_text(str(name or ""), NAME_MAX, NAME_BYTES)


def _time(t):
    """A recent place's time as kept: a whole number of seconds, 0 for
    anything else (a damaged nav.json; finding nav-11)."""
    if isinstance(t, bool) or not isinstance(t, (int, float)):
        return 0
    if not t >= 0 or t > 0xFFFFFFFF:
        return 0
    return int(t)


class Dest:
    def __init__(self, lat, lon, name=""):
        self.lat = lat
        self.lon = lon
        self.name = name

    def as_dict(self):
        return {"lat": self.lat, "lon": self.lon, "name": self.name}


class Plan:
    """What go() starts: a found route, or a straight line (route None)."""

    def __init__(self, dest, route=None, why=None, dist_m=0.0):
        self.dest = dest
        self.route = route          # route.computed.ComputedRoute or None
        self.why = why              # a key of CROW_WHY for a straight line
        self.dist_m = dist_m        # the route's length, or the straight line's
        self.summary = route.summary if route is not None else None

    @property
    def crow(self):
        return self.route is None


class Job:
    """One search, in the thread and back."""

    def __init__(self, kind, dest, start, prefs, packs, go=False):
        self.kind = kind            # "dest", "reroute", "rejoin"
        self.dest = dest
        self.start = start          # (lat_e7, lon_e7)
        self.prefs = prefs
        if isinstance(packs, str):
            packs = [packs]
        self.packs = packs          # paths of the routing packs to try, in order
        self.pack = packs[0] if packs else None   # ... and the one searched (last)
        self.go = go
        self.cancelled = False
        self.progress = 0
        self.err = None
        self.result = None
        self.stats = None
        self.route = None           # reroute, rejoin: the active route it was started for
        self.line = None            # rejoin: the route's Line
        self.along = 0.0
        self.name = dest.name if dest is not None else ""
        self.size = "all"
        self.speed_kmh = 20.0
        self.ms = 0


class Guide:
    def __init__(self, nav):
        self.nav = nav
        self.app = nav.app
        self.root = nav.root
        self.pending = None           # WAITING, SEARCHING, PREVIEW, FAILED or None
        self.guiding = None           # FOLLOWING, CROW or None
        self.req = None               # the Dest of the pending request
        self.req_go = False
        self.plan = None
        self.err = None               # key of ERRORS / LINK_ERR of a failed request
        self.dest = None              # the Dest being guided to
        self.detour = None            # ComputedRoute back onto an imported route
        self.job = None               # the search wanted: running, or waiting to start
        self._thread = None           # the job whose search started and has not come back
        self._queued = None           # a job waiting for _thread to end
        self.recent = []
        self.start = None             # (lat, lon) for "Back to start"
        self.listeners = []
        self.listener_error = None
        self.log = None               # route.navlog.NavLog: "nav: ..." in the event log
        self.arrived_name = None      # the name of the last destination reached
        self.source = None            # who asked: "phone", "map", "recent", "start",
                                      # "postcode", "restart" (the kept one, resumed)
        self.kept = None              # the Dest guided to when the device went off
        self._kept_told = False       # "offer" emitted for it
        self.searches = 0             # searches started (tests, the bench)
        self.last_ms = None           # how long the last search took
        self.last_stats = None
        self._pos = None
        self._crow_path = None
        self._cue_i = 0
        self._cue_said = (-1, 0)
        # an off-route episode: from leaving the route until on a route again
        self._off_t = None            # ticks when the matcher went off the route
        self._off_told = False        # "Off route" given in this episode
        self._upd_told = False        # "Route updated" / "Way back found" given in it
        self._gave_told = False       # "No way back found" given in it
        self._off_shown = False       # the banner under the "off_route" key says off route
        self._tries = 0               # routes found in it that the rider has not reached
        self._try_at = None           # (lat, lon) where the last of those searches started
        self._last_reroute = None
        self._fails = 0
        self._fail_at = None          # position of the last failed search
        self._arrive_t = None
        self._speed = None            # km/h for estimates, from the ride history
        self._ride_st = None          # the ride's state at the last tick
        self._fix_t = None            # when the fix last fed to a detour's matcher was put
        self._load()

    # ------------------------------------------------------------ state

    @property
    def state(self):
        if self.pending is not None:
            return self.pending
        if self.guiding is not None:
            return self.guiding
        return IDLE

    def _emit(self, ev):
        for f in list(self.listeners):
            try:
                f(ev, self)
            except Exception as e:      # noqa: BLE001 - a listener must not stop guidance
                self.listener_error = repr(e)

    def _note(self, what, a=None):
        """Tell the navigation log (route.navlog), when there is one, what
        no event says: "dest" (the source), "search" and "done" (the job),
        "cancel" and "stop" (by whom), "off" (the kind of search), "episode"
        (True: on a route again) and "nofind"."""
        lg = self.log
        if lg is not None:
            try:
                lg.note(what, a, self)
            except Exception as e:      # noqa: BLE001 - a log line must not stop guidance
                self.listener_error = repr(e)

    def _setting(self, key, default):
        s = getattr(self.app, "settings", None)
        if s is None:
            return default
        try:
            v = s.get(key)
        except KeyError:
            return default
        return default if v is None else v

    def prefs(self):
        """The rider's road preferences from the settings (routing.profile)."""
        return {"big": self._setting("nav_big", 1), "small": self._setting("nav_small", 2),
                "paths": self._setting("nav_paths", 1), "cycle": self._setting("nav_cycle", 2),
                "gravel": self._setting("nav_gravel", 0),
                "offroad": self._setting("nav_offroad", 0),
                "steps": 1 if self._setting("nav_steps", False) else 0}

    def _imperial(self):
        return getattr(getattr(self.app, "profile", None), "units", "metric") == "imperial"

    def _dist(self, m):
        """A distance for a banner, in the rider's units (review finding
        nav-6: the banners were metric for everyone)."""
        return dist_text(m, self._imperial())

    def speed_kmh(self):
        """The speed estimates use: the ride history's average, else 20 km/h
        (owner, 2026-12-30)."""
        from c706.routing import profile
        avg = None
        h = getattr(self.app, "history", None)
        if h is not None:
            try:
                t = h.totals(None)
                for row in t:
                    if row[0] == "all" and row[3] > 600 and row[2] > 1000:
                        avg = row[2] / row[3]
            except (OSError, ValueError, AttributeError, TypeError):
                avg = None
        return profile.speed_kmh(avg)

    # ------------------------------------------------------------ storage

    def _path(self):
        if self.root is None:
            return None
        from c706.route import store
        return compat.join(store.routes_dir(self.root), FILE)

    def _load(self):
        p = self._path()
        if p is None:
            return
        try:
            f = open(p)
            try:
                d = json.loads(f.read())
            finally:
                f.close()
        except (OSError, ValueError):
            return
        if not isinstance(d, dict):
            return
        rec = d.get("recent")
        if isinstance(rec, list):
            for e in rec[:RECENT_MAX]:
                if _place_ok(e):
                    self.recent.append({"lat": e["lat"], "lon": e["lon"],
                                        "name": clip_name(e.get("name")),
                                        "t": _time(e.get("t"))})
        st = d.get("start")
        if isinstance(st, list) and len(st) == 2 and _coords_ok(st[0], st[1]):
            self.start = (st[0], st[1])
        dst = d.get("dest")
        if _place_ok(dst):
            # guidance was running when the device went off: offered to the
            # rider, never started by itself (decision 261230-161200-156)
            self.kept = Dest(dst["lat"], dst["lon"], clip_name(dst.get("name")))

    def _save(self):
        p = self._path()
        if p is None:
            return
        d = {"recent": self.recent}
        if self.dest is not None and self.guiding is not None:
            d["dest"] = self.dest.as_dict()
        elif self.kept is not None:
            d["dest"] = self.kept.as_dict()      # still an offer
        elif self.pending is not None and self.source == "restart" and self.req is not None:
            d["dest"] = self.req.as_dict()       # resumed, not followed yet
        if self.start is not None:
            d["start"] = [self.start[0], self.start[1]]
        try:
            from c706 import config
            from c706.route import store
            compat.makedirs(store.routes_dir(self.root))
            config.atomic_write(p, json.dumps(d))
        except (OSError, ImportError, AttributeError):
            pass

    def _remember(self, dest):
        """Put dest at the head of the recent destinations."""
        if dest.name == "Start":
            return
        out = [{"lat": dest.lat, "lon": dest.lon, "name": dest.name, "t": self._utc() or 0}]
        for e in self.recent:
            if abs(e["lat"] - dest.lat) < 2000 and abs(e["lon"] - dest.lon) < 3000:
                continue                 # the same place (about 200 m)
            out.append(e)
        self.recent = out[:RECENT_MAX]

    def _utc(self):
        c = getattr(self.app, "clock", None)
        try:
            u = c.utc() if c is not None else None
        except (AttributeError, TypeError):
            u = None
        return None if u is None else int(u)

    # ------------------------------------------------------------ requests

    def goto(self, lat, lon, name="", go=False, source="phone"):
        """A destination in 1e-7 degrees. -> the state. ValueError for
        coordinates that are not on the Earth."""
        if not _coords_ok(lat, lon):
            raise ValueError("bad coordinates")
        self._drop_request()
        if self.kept is not None:
            # another destination is asked for: the kept one is not offered again
            self.kept = None
            if source != "restart":
                self._save()
        name = clip_name(name) or "Map point"
        self.req = Dest(int(lat), int(lon), name)
        self.req_go = bool(go)
        self.source = source
        self._note("dest", source)
        la, lo = self._fix()
        if la is None:
            self.pending = WAITING
            self._emit("state")
        else:
            self._begin(la, lo)
        return self.state

    def back_to_start(self):
        """Route to where the ride started (or where the first guidance
        began). False when no such place is known."""
        if self.start is None:
            return False
        self.goto(self.start[0], self.start[1], "Start", source="start")
        return True

    def resume(self):
        """The rider's yes to the kept destination: the way is found again
        (from the first fix) and followed without a preview. False when no
        destination is kept."""
        d = self.kept
        if d is None:
            return False
        self.goto(d.lat, d.lon, d.name, True, "restart")
        return True

    def forget(self):
        """The rider's no to the kept destination. True when one was kept."""
        if self.kept is None:
            return False
        self.kept = None
        self._save()
        self._emit("state")
        return True

    def straight(self):
        """The rider's choice after a failed search: a straight-line plan
        for the same destination."""
        if self.req is None:
            return False
        la, lo = self._fix()
        if la is None:
            return False
        self.err = None
        self._plan_crow(la, lo, "chosen")
        return True

    def _fix(self):
        la, lo = self.nav._position()
        if la is None:
            return None, None
        self._pos = (la, lo)
        return la, lo

    def _new_fix(self):
        """True when the position was put since this was last asked (as
        Nav._new_fix: a store without put times always says yes)."""
        tel = self.app.tel
        f = getattr(tel, "age_ms", None)
        age = f("lat") if f is not None else None
        if age is None:
            return True
        t = compat.ticks_add(tel.clock.ticks_ms(), -age)
        if t == self._fix_t:
            return False
        self._fix_t = t
        return True

    def position(self):
        """(lat_e7, lon_e7) of the rider: the fix, else the last one known,
        else None."""
        la, lo = self._fix()
        if la is not None:
            return la, lo
        return self._pos

    def _drop_request(self):
        j = self.job
        if j is not None and j.kind == "dest":
            self._cancel_job()
        self.pending = None
        self.plan = None
        self.err = None
        self.req = None

    def _begin(self, la, lo):
        """Start working on self.req from the fix (la, lo)."""
        req = self.req
        if not self._setting("nav_routing", True):
            self._plan_crow(la, lo, "off")
            return
        pack = self._packs(((la, lo), (req.lat, req.lon)))
        if not pack:
            two = self._packs(((la, lo),)) and self._packs(((req.lat, req.lon),))
            self._plan_crow(la, lo, "two_packs" if two else "no_pack")
            return
        # (free memory is looked at when the search starts: a search that is
        # being cancelled for this one still holds its block)
        why = self._refused(self._thread is None)
        if why is not None:
            self._fail(why)
            return
        job = Job("dest", req, (la, lo), self.prefs(), pack, self.req_go)
        self.pending = SEARCHING
        self._emit("state")
        self._start(job)

    def _packs(self, points):
        """The routing packs that hold every point, smallest first ([]: none)."""
        try:
            from c706.routing import pack as RP
            return RP.packs_for(self.root, points)
        except (ImportError, OSError):
            return []

    def _refused(self, mem=True):
        """Why a search may not start now: 'hotspot', 'wifi', 'busy', 'memory'
        (not looked at with mem=False), or None."""
        app = self.app
        hs = getattr(app, "hotspot", None)
        if hs is not None and getattr(hs, "state", "off") != "off":
            return "hotspot"
        # Menu > Maps: the Wi-Fi station is on, or the map installer's session
        # is open or a download of it runs (maps.install.Installer.active()).
        # The driver and TLS take the internal RAM a search thread's stack
        # comes from, as the hotspot does, and the installer replaces pack
        # files a search would be reading (independent review 261230, an
        # unconfirmed suspicion: confirmed). The installer in turn does not
        # open, and deletes no pack, while searching() is true.
        st = getattr(app, "station", None)
        ins = getattr(app, "map_install", None)
        if (st is not None and getattr(st, "state", "off") != "off") or \
                (ins is not None and ins.active()):
            return "wifi"
        if self.nav.busy():
            return "busy"                # a route import converts: one heavy job at a time
        if not mem:
            return None
        try:
            import c7rt
            h = c7rt.heap()
        except (ImportError, AttributeError):
            h = None
        if h is not None:
            from c706.routing import router
            if h[2] < router.MEM_BYTES + MEM_SPARE or h[3] < router.MEM_BYTES + 16384:
                return "memory"
        return None

    def _plan_crow(self, la, lo, why):
        req = self.req
        d, _b = line_to(la, lo, req.lat, req.lon)
        self.plan = Plan(req, None, why, d)
        self.pending = PREVIEW
        self._ready()

    def _fail(self, err):
        self.err = err
        self.pending = FAILED
        self.plan = None
        self._emit("failed")

    def _ready(self):
        """A plan is there: start it at once when the sender asked for that
        and the rider is neither riding nor in a menu, else tell the UI."""
        app = self.app
        ride = getattr(app, "ride", None)
        idle = (ride is None or getattr(ride, "state", "stopped") == "stopped") and \
            not getattr(app, "stack", None) and getattr(app, "popup", None) is None
        if self.req_go and (idle or self.source == "restart"):
            self.go()
            return
        self._emit("ready")

    # ------------------------------------------------------------ the search

    def _mod(self):
        import c7route
        return c7route

    def _threaded(self):
        return getattr(getattr(self.app, "hal", None), "board", None) == "c706"

    def searching(self):
        """True while a search is wanted or the thread of one has not come
        back: a cancelled search reads its routing pack and holds its block
        until its next slice. The map installer does not open, and no pack is
        deleted, meanwhile (maps.install.searching)."""
        return self.job is not None or self._thread is not None

    def _cancel_job(self):
        """Stop the search that is wanted. Its thread, when it runs, ends at
        its next slice and comes back through _done()."""
        j = self.job
        if j is None:
            return
        j.cancelled = True
        self.job = None
        if self._queued is j:
            self._queued = None

    def _start(self, job):
        """Make `job` the one search. A search that runs is cancelled, and
        `job` starts when its thread has ended (_done): two searches would
        hold two 1.5 MiB blocks, and the worker takes one at a time."""
        self._cancel_job()
        self.job = job
        if self._thread is not None:
            self._queued = job
            return
        self._thread = job
        self._spawn(job)

    def _spawn(self, job):
        self.job = job
        self.searches += 1
        job.size = self.nav.climb_size()
        job.speed_kmh = self.speed_kmh()
        job.t0 = self.app.clock.ticks_ms()
        self._note("search", job)
        if self._threaded():
            import asyncio
            asyncio.create_task(self._run(job))
            return
        # no thread: the search runs here (simulator, tests, the unix port)
        self._search(job)
        self._done(job)

    async def _run(self, job):
        from c706.main import _in_thread
        try:
            await _in_thread(self._search, job)
        except Exception as e:           # noqa: BLE001 - a search must not kill the task
            job.err = "data"
            job.detail = repr(e)
        self._done(job)

    def _search(self, job):
        """The search itself (in the thread). Leaves job.result or job.err."""
        from c706.routing.router import RouteError
        try:
            # the smallest pack first; one whose rectangle holds the ends but
            # has no road at one of them (or no way between them) gives way
            # to the next (review finding nav-9)
            packs = job.packs
            n = len(packs)
            ends = set()                 # which end had no road, per pack that failed so
            for i in range(n):
                job.pack = packs[i]
                try:
                    self._search_pack(job, packs[i])
                    return
                except RouteError as e:
                    if e.reason == "no_road":
                        ends.add(e.detail)
                    if i + 1 >= n or e.reason not in ("no_road", "no_route"):
                        # one pack has roads at the start, another at the end
                        if e.reason == "no_road" and "start" in ends and "end" in ends:
                            raise RouteError("two_packs")
                        raise
        except RouteError as e:
            job.err = e.reason
        except MemoryError:
            job.err = "memory"
        except (OSError, ValueError) as e:
            job.err = "data"
            job.detail = repr(e)

    def _search_pack(self, job, path):
        """One search in one pack. Leaves job.result or raises (RouteError,
        MemoryError, OSError, ValueError); the search's memory and the pack
        are given back either way."""
        from c706.routing import cues as CU
        from c706.routing import pack as RP
        from c706.routing import rejoin
        from c706.routing import summary as SM
        from c706.routing import router as RT
        from c706.routing.router import Router, RouteError
        from c706.route.computed import ComputedRoute
        pk = None
        r = None
        try:
            pk = RP.NetPack(path)
            r = Router(pk, self._mod(), RT.MEM_BYTES, prefs=job.prefs)
            src = r.start(*proj.world(job.start[0], job.start[1]))
            if src is None:
                # "start": this pack has a road at the end only, "both": at neither
                end = job.kind != "rejoin" and \
                    r.snap(*proj.world(job.dest.lat, job.dest.lon)) is not None
                raise RouteError("no_road", "start" if end else "both")
            ds = None
            if job.kind == "rejoin":
                targets, aim, ds = rejoin.targets(r, job.line, job.along)
                if not targets:
                    raise RouteError("no_road")
                r.epsilons = rejoin.EPSILONS
            else:
                # the nearest way, and the nearest ridable one when that is
                # walked or avoided (decision 261230-230000-189)
                targets = r.dest_targets(*proj.world(job.dest.lat, job.dest.lon))
                if not targets:
                    raise RouteError("no_road", "end")
                aim = None
            for _ in r.find(src, targets, aim, False):
                job.progress = r.progress
                if job.cancelled:
                    raise RouteError("cancelled")
            route = r.result
            job.stats = route.stats
            summ = None
            if job.kind != "rejoin":
                summ = SM.summarise(route, r.prefs, job.speed_kmh)
            cr = ComputedRoute(route, job.name, job.size,
                               "detour" if job.kind == "rejoin" else "dest",
                               CU.make(route), summ)
            if ds is not None:
                cr.join_d = ds[route.join]
                # a way back ends where it meets the route, not at a destination
                if cr.cues and cr.cues[-1].kind == CU.ARRIVE:
                    cr.cues[-1].kind = CU.REJOIN
            job.result = cr
        finally:
            if r is not None:
                r.close()
            if pk is not None:
                pk.close()

    def _done(self, job):
        """Back on the UI task with the search's result."""
        job.ms = compat.ticks_diff(self.app.clock.ticks_ms(), job.t0)
        self._note("done", job)
        if self._thread is job:
            self._thread = None
        nxt = self._queued
        if nxt is not None and self._thread is None:
            # the search that waited for this one's thread and memory
            self._queued = None
            if self.job is nxt and not nxt.cancelled:
                why = self._refused()
                if why is None:
                    self._thread = nxt
                    self._spawn(nxt)
                else:
                    self.job = None
                    if nxt.kind == "dest":
                        self._fail(why)
        if self.job is not job or job.cancelled:
            return                       # replaced or cancelled meanwhile
        self.job = None
        self.last_ms = job.ms
        self.last_stats = job.stats
        if job.kind == "dest":
            if job.err is not None:
                self._fail(job.err)
                return
            cr = job.result
            self.plan = Plan(job.dest, cr, None, cr.total)
            self.pending = PREVIEW
            self._ready()
        elif job.kind == "reroute":
            self._rerouted(job)
        else:
            self._rejoined(job)

    # ------------------------------------------------------------ go / stop

    def go(self):
        """Start guidance along the plan. True when started."""
        plan = self.plan
        if plan is None:
            return False
        self.plan = None
        self.pending = None
        self.req = None
        self.kept = None
        self._clear_guidance()
        la, lo = self._fix()
        if self.start is None and la is not None:
            self.start = (la, lo)
        self._speed = None
        if plan.crow:
            self.nav.clear_route()           # a destination replaces a loaded route
            self.guiding = CROW
            self.dest = plan.dest
            self._crow_line(la, lo)
        else:
            self.nav.set_computed(plan.route)
            self.guiding = FOLLOWING
            self.dest = plan.dest
        self._remember(plan.dest)
        self._save()
        self._emit("state")
        return True

    def cancel(self, by="rider"):
        """Stop a search, drop a plan or a failure; with none of those, end
        the guidance; with no guidance either, forget a destination kept
        over a restart. True when there was something to cancel. by: who
        asked ("rider", "phone"), for the navigation log only."""
        self._note("cancel", by)
        if self.pending is not None:
            self._drop_request()
            self._save()                # a destination kept for a restart is forgotten too
            self._emit("state")
            return True
        if self.guiding is not None:
            return self.stop(by)
        return self.forget()

    def stop(self, by="rider"):
        """End guidance to a destination (an imported route is unloaded by
        the routes menu, not here). by: as cancel()."""
        if self.guiding is None:
            return False
        self._note("stop", by)
        self._clear_guidance()
        self._save()
        self._emit("state")
        return True

    def _clear_guidance(self):
        if self.guiding == FOLLOWING:
            self.nav.clear_route()
        self.guiding = None
        self.dest = None
        self._set_detour(None)
        self._crow_path = None
        self._cue_i = 0
        self._cue_said = (-1, 0)
        self._episode_reset()
        self._arrive_t = None
        j = self.job
        if j is not None and j.kind != "dest":
            self._cancel_job()

    def _set_detour(self, cr):
        self.detour = cr
        try:
            self.app.detour = cr.path if cr is not None else None
        except AttributeError:
            pass
        self.nav._map_changed()
        self._cue_i = 0
        self._cue_said = (-1, 0)

    def route_changed(self, loaded=False):
        """The rider loaded (loaded=True) or unloaded an imported route
        (Nav.load / unload): guidance to a destination ends, and a detour and
        the state of the last off-route episode belonged to the old route. A
        loaded route is the rider's choice of what to follow: a destination
        kept over a restart is not offered beside it, and one that was
        resumed and is still being worked on is dropped (finding nav-3)."""
        changed = False
        if loaded:
            if self.pending is not None and self.source == "restart":
                self._drop_request()
                changed = True
            if self.kept is not None:
                self.kept = None
                changed = True
        if self.guiding is not None:
            self.guiding = None
            self.dest = None
            changed = True
        if changed:
            self._save()
            self._emit("state")
        if self.detour is not None:
            self.detour = None
        self._crow_path = None
        try:
            self.app.detour = None
        except AttributeError:
            pass
        self._cue_i = 0
        self._cue_said = (-1, 0)
        self._episode_reset()
        j = self.job
        if j is not None and j.kind != "dest":
            self._cancel_job()          # a way back for the route that was replaced

    def _episode_reset(self, on=False):
        """No off-route episode: nothing told, nothing tried. on: the rider
        is on a route again (else the guidance or the route ended)."""
        self._note("episode", on)
        self._off_t = None
        self._off_told = False
        self._upd_told = False
        self._gave_told = False
        self._off_shown = False
        self._tries = 0
        self._try_at = None
        self._fails = 0
        self._fail_at = None

    # ------------------------------------------------------------ status

    def status(self):
        """The link's nav.status result."""
        st = self.state
        d = {"nav": st}
        dest = self.req if self.pending is not None else self.dest
        if dest is not None and dest.name:
            d["name"] = dest.name
        if st == SEARCHING and self.job is not None:
            p = self.job.progress
            d["pct"] = 0 if p < 0 else (100 if p > 100 else int(p))
        elif st == PREVIEW and self.plan is not None:
            d["dist"] = int(self.plan.dist_m)
            if self.plan.crow:
                d["line"] = True
        elif st == FOLLOWING or st == CROW:
            left = self.app.tel.get("route_left")
            if left is not None:
                d["left"] = int(left)
        elif st == FAILED:
            d["err"] = LINK_ERR.get(self.err, "failed")
        return d

    # ------------------------------------------------------------ tick

    def tick(self):
        app = self.app
        tel = app.tel
        la, lo = self._fix()
        now = app.clock.ticks_ms()
        ride = getattr(app, "ride", None)
        rst = getattr(ride, "state", "stopped") if ride is not None else "stopped"
        if rst != self._ride_st:
            if self._ride_st == "stopped" and rst != "stopped":
                self.start = None           # a new ride: its own start
            self._ride_st = rst
        if la is not None:
            self._pos = (la, lo)
            if self.start is None and rst != "stopped":
                self.start = (la, lo)       # where the ride started
                self._save()
        if self.kept is not None and not self._kept_told:
            self._kept_told = True
            if self.pending is None and self.guiding is None:
                self._emit("offer")         # the UI asks; nothing starts by itself
        if self.pending == WAITING and la is not None:
            self._begin(la, lo)
        ar = self.nav.active
        if self.guiding == CROW:
            self._tick_crow(la, lo, now)
        elif ar is not None and getattr(ar, "computed", False):
            if self.guiding == FOLLOWING:
                self._tick_follow(ar, la, lo, now)
        elif ar is not None:
            self._tick_imported(ar, la, lo, now)
        self._eta(tel)

    def _eta(self, tel):
        """The arrival time for whatever is left (a route, a way back plus
        the route, a straight line): at this ride's average moving speed once
        there is one (as Nav does on an imported route), else at the ride
        history's average, else at 20 km/h."""
        left = tel.get("route_left")
        if left is None:
            return
        now = tel.utc() if hasattr(tel, "utc") else None
        if now is None:
            return
        ride = getattr(self.app, "ride", None)
        v = ride.get("speed_avg_moving") if ride is not None else None
        if v is None or v < ETA_MIN_SPEED:
            if self._speed is None:
                self._speed = self.speed_kmh()
            v = self._speed / 3.6
        tel.put("route_eta", int(now) + int(left / v))   # int + int: a float32 cannot hold UTC

    def _dest_fields(self, la, lo, dla, dlo):
        if la is None:
            return None
        d, b = line_to(la, lo, dla, dlo)
        tel = self.app.tel
        tel.put("dest_dist", d)
        tel.put("dest_bearing", b)
        return d

    def _moving(self):
        """Speed in m/s when the rider moves and the ride is not paused."""
        app = self.app
        ride = getattr(app, "ride", None)
        st = getattr(ride, "state", "stopped") if ride is not None else "stopped"
        if st in ("paused", "autopaused"):
            return None
        v = app.tel.get("speed")
        if v is None or v < OFF_SPEED:
            return None
        return v

    # -- straight line

    def _crow_line(self, la, lo):
        if la is None or self.dest is None:
            return
        try:
            from c706.maps.overlay import Path
        except ImportError:
            return
        p = self._crow_path
        if p is None:
            p = self._crow_path = Path()
        p.clear()
        p.append(la, lo)
        p.append(self.dest.lat, self.dest.lon)
        try:
            self.app.detour = p
        except AttributeError:
            pass

    def _tick_crow(self, la, lo, now):
        if la is None or self.dest is None:
            return
        tel = self.app.tel
        d = self._dest_fields(la, lo, self.dest.lat, self.dest.lon)
        tel.put("route_left", d)
        self._crow_line(la, lo)
        self.nav._map_changed()
        self._arrival(d, now)

    def _arrival(self, d, now):
        """Within ARRIVE_M of the destination and slow for ARRIVE_S."""
        v = self.app.tel.get("speed")
        if d is not None and d <= ARRIVE_M and (v is None or v < ARRIVE_SPEED):
            if self._arrive_t is None:
                self._arrive_t = now
            elif compat.ticks_diff(now, self._arrive_t) >= ARRIVE_S * 1000:
                self._arrive()
        else:
            self._arrive_t = None

    def _arrive(self):
        name = self.dest.name if self.dest is not None else ""
        self.arrived_name = name
        alert = getattr(self.app, "alert", None)
        if alert is not None:
            alert("nav_arrived", "Arrived", name, kind="ok", sound="nav_arrive")
        self._clear_guidance()
        self._save()
        self._emit("arrived")
        self._emit("state")

    # -- a found route

    def _tick_follow(self, ar, la, lo, now):
        tel = self.app.tel
        m = ar.matcher
        d = None
        if self.dest is not None:
            d = self._dest_fields(la, lo, self.dest.lat, self.dest.lon)
        if la is None:
            return
        if m.state == "on":
            self._on_route()
            tel.put("route_off", m.off_m if m.off_m is not None else 0.0)
            self._cues(ar, m.along)
            if m.left() <= ARRIVE_M:
                self._arrive()
                return
            self._arrive_t = None
        else:
            # off the route, or never on it (a route found again that starts
            # on the nearest road, out of the matcher's reach)
            off = m.off_m if m.state == "off" else m.off_distance(la, lo)
            tel.put("route_off", off if off is not None else 1000.0)
            if m.along is None:
                # not on the route yet (it starts on the nearest road, which
                # can be out of the matcher's reach): all of it is still to go
                tel.put("route_left", ar.total + (off if off is not None else 0.0))
            self._arrival(d, now)
            if self.guiding != FOLLOWING:
                return
            if self._fails >= FAIL_MAX:
                # the straight line to the destination until a search works
                tel.put("route_left", d)
                self._crow_line(la, lo)
                self.nav._map_changed()
            self._off_route("reroute", ar, la, lo, now, off)

    def _on_route(self):
        """The rider is on a route (again): the off-route episode ends."""
        if self._off_t is not None or self._fails or self._tries or self._off_told:
            # an "Off route" banner is out of date; "Route updated" and "Way
            # back found" (the same key) stay their few seconds
            clear = self._off_shown
            self._episode_reset(True)
            if self.guiding == FOLLOWING and self._crow_path is not None:
                self._crow_path = None
                try:
                    self.app.detour = None
                except AttributeError:
                    pass
                self.nav._map_changed()
            ca = getattr(self.app, "clear_alert", None)
            if clear and ca is not None:
                ca("off_route")

    def _reroute_gap(self, la, lo):
        """Seconds between the last search and the next. REROUTE_GAP_S; while
        routes found in this episode are not reached it doubles with each
        (20, 40, 80 ... REROUTE_GAP_MAX_S), unless the rider has moved RETRY_M
        from where the last one was searched: from there another road may be
        the nearest."""
        n = self._tries
        if n < 2:
            return REROUTE_GAP_S
        at = self._try_at
        if at is not None and line_to(la, lo, at[0], at[1])[0] >= RETRY_M:
            return REROUTE_GAP_S
        gap = REROUTE_GAP_S
        while n > 1 and gap < REROUTE_GAP_MAX_S:
            gap *= 2
            n -= 1
        return gap

    def _off_route(self, kind, ar, la, lo, now, off_m=None):
        """The matcher is off the route (off_m metres from it, None: more
        than 1 km): tell the rider once per episode, and start a re-route
        when its conditions hold."""
        m = ar.matcher
        if self._off_t is None:
            self._off_t = now
            return
        if compat.ticks_diff(now, self._off_t) < OFF_S * 1000:
            return
        acc = self.app.tel.get("gnss_acc")
        lim = OFF_M
        if acc is not None and acc * 2.0 > lim:
            lim = acc * 2.0
        if off_m is not None and off_m < lim:
            return
        if self._moving() is None:
            return
        reroute = self._setting("nav_reroute", True)
        if not self._off_told:
            self._off_told = True
            self._off_shown = True
            self._note("off", kind)
            # a way back is promised only when one can be searched for here
            # (review finding nav-5: without a routing pack nothing runs)
            can = reroute and self._can_search(self._search_points(kind, la, lo))
            alert = getattr(self.app, "alert", None)
            if alert is not None:
                if off_m is not None:
                    far = self._dist(off_m)
                else:
                    far = "more than 0.6 mi" if self._imperial() else "more than 1 km"
                alert("off_route", "Off route", "Finding a way back" if can else far,
                      kind="alert", sound="nav_off")
            if reroute and not can:
                # the straight line at once, without the words of a failed
                # search; another look once the rider is RETRY_M further
                self._fails = FAIL_MAX - 1
                self._gave_told = True
                self._search_failed(la, lo, now, ar)
                return
        if not reroute or self.job is not None or self._thread is not None:
            return                      # one search at a time; a cancelled one is still ending
        if self._last_reroute is not None and \
                compat.ticks_diff(now, self._last_reroute) < self._reroute_gap(la, lo) * 1000:
            return
        if self._fails >= FAIL_MAX:
            if self._fail_at is not None:
                d, _b = line_to(la, lo, self._fail_at[0], self._fail_at[1])
                if d < RETRY_M:
                    return
            self._fails = FAIL_MAX - 1          # one more try
        pack = None
        if self._setting("nav_routing", True):
            pack = self._packs(self._search_points(kind, la, lo))
        if not pack or self._refused() is not None:
            self._search_failed(la, lo, now, ar)
            return
        self._last_reroute = now
        if kind == "reroute":
            job = Job("reroute", self.dest, (la, lo), self.prefs(), pack)
        else:
            job = Job("rejoin", None, (la, lo), self.prefs(), pack)
            job.line = _line_of(ar)
            job.along = m.along if m.along is not None else 0.0
            job.name = ar.name
        job.route = ar
        self._start(job)

    def _search_points(self, kind, la, lo):
        """The places a pack has to hold for a search from (la, lo): the
        rider and the destination for a re-route, the rider for a way back
        (its targets are points of the route near by)."""
        d = self.dest
        if kind == "reroute" and d is not None:
            return ((la, lo), (d.lat, d.lon))
        return ((la, lo),)

    def _can_search(self, points):
        """True when a search between `points` could start now: routing is
        on, a routing pack holds them and nothing refuses a search."""
        return bool(self._setting("nav_routing", True)) and \
            bool(self._packs(points)) and self._refused() is None

    def _search_failed(self, la, lo, now, ar=None):
        self._fails += 1
        self._last_reroute = now
        self._fail_at = (la, lo)
        if self._fails == FAIL_MAX:
            alert = getattr(self.app, "alert", None)
            if alert is not None and not self._gave_told:
                # once per episode: the try made every RETRY_M does not say it again
                self._gave_told = True
                self._off_shown = True
                alert("off_route", "Off route", "No way back found: straight line",
                      kind="alert", sound="nav_off")
            if ar is not None and not getattr(ar, "computed", False):
                self._line_to_route(ar, la, lo)
        self._note("nofind")

    def _rerouted(self, job):
        now = self.app.clock.ticks_ms()
        la, lo = self._pos if self._pos is not None else job.start
        if self.guiding != FOLLOWING or self.nav.active is not job.route:
            return                      # for a route that is not followed any more
        if job.err is not None:
            self._search_failed(la, lo, now)
            return
        cr = job.result
        self._fails = 0
        self._fail_at = None
        # the episode goes on until the rider is on the new route (_on_route):
        # until then nothing is said twice and the next search waits longer
        self._tries += 1
        self._try_at = job.start
        self._cue_i = 0
        self._cue_said = (-1, 0)
        self._crow_path = None
        try:
            self.app.detour = None
        except AttributeError:
            pass
        self.nav.set_computed(cr)
        alert = getattr(self.app, "alert", None)
        if alert is not None and not self._upd_told:
            self._upd_told = True
            self._off_shown = False
            alert("off_route", "Route updated", "%s to go" % self._dist(cr.total), kind="ok",
                  sound="nav_ready")
        self._emit("updated")

    # -- an imported route

    def _tick_imported(self, ar, la, lo, now):
        tel = self.app.tel
        m = ar.matcher
        end = _end_of(ar)
        if end is not None and la is not None:
            self._dest_fields(la, lo, end[0], end[1])
        if la is None:
            return
        det = self.detour
        if m.state == "on":
            if det is not None:
                self._set_detour(None)          # back on the route
            self._on_route()
            if self._crow_path is not None:
                self._crow_path = None
                try:
                    self.app.detour = None
                except AttributeError:
                    pass
                self.nav._map_changed()
            tel.put("route_off", m.off_m if m.off_m is not None else 0.0)
            return
        if m.state != "off":
            return
        tel.put("route_off", m.off_m if m.off_m is not None else 1000.0)
        if det is not None:
            dm = det.matcher
            if self._new_fix():
                # a fix feeds the detour's matcher once, as the route's
                # (decision 261230-115800-123)
                dm.update(la, lo, tel.get("heading"), tel.get("speed"), tel.get("gnss_acc"))
            if dm.state == "on":
                self._on_route()                # on the way back: the episode is over
                left = dm.left() + (ar.total - det.join_d)
                tel.put("route_left", left)
                self._cues(det, dm.along)
                return
            if dm.state == "none" and dm.off_distance(la, lo) is not None and \
                    dm.off_distance(la, lo) < OFF_M:
                return                          # at the detour's start, not matched yet
        self._off_route("rejoin", ar, la, lo, now, m.off_m)

    def _rejoined(self, job):
        now = self.app.clock.ticks_ms()
        la, lo = self._pos if self._pos is not None else job.start
        ar = self.nav.active
        if ar is None or getattr(ar, "computed", False) or ar is not job.route:
            return                      # the rider has another route by now (nav-12)
        if job.err is not None:
            self._search_failed(la, lo, now, ar)
            return
        cr = job.result
        self._fails = 0
        self._fail_at = None
        self._tries += 1                        # as _rerouted
        self._try_at = job.start
        self._crow_path = None
        self._set_detour(cr)
        alert = getattr(self.app, "alert", None)
        if alert is not None and not self._upd_told:
            self._upd_told = True
            self._off_shown = False
            alert("off_route", "Way back found", "%s to the route" % self._dist(cr.total),
                  kind="ok", sound="nav_ready")
        self._emit("updated")

    def _line_to_route(self, ar, la, lo):
        """A straight line from the rider to where the route was left."""
        try:
            from c706.maps.overlay import Path
        except ImportError:
            return
        ln = _line_of(ar)
        m = ar.matcher
        x, y = ln.point_at(m.along if m.along is not None else 0.0)
        p = Path()
        p.append(la, lo)
        p.append_world(x, y)
        self._crow_path = p
        try:
            self.app.detour = p
        except AttributeError:
            pass
        self.nav._map_changed()

    # -- cues

    def _cues(self, route, along):
        """The next cue of `route` (a ComputedRoute) at `along` metres: its
        distance and text into the telemetry, and its banner and tone when
        it comes close."""
        cs = route.cues
        n = len(cs)
        i = self._cue_i
        while i < n and cs[i].d < along - 8.0:
            i += 1
        self._cue_i = i
        if i >= n:
            return
        c = cs[i]
        from c706.routing import cues as CU
        if c.kind == CU.DEPART:
            if i + 1 >= n:
                return
            c = cs[i + 1]
            i += 1
        tel = self.app.tel
        dist = c.d - along
        if dist < 0.0:
            dist = 0.0
        tel.put("route_next", dist)
        tel.put("route_turn", c.text(True))
        if c.kind == CU.ARRIVE or c.kind == CU.REJOIN:
            return
        v = tel.get("speed") or 0.0
        early = v * 15.0
        early = 100.0 if early < 100.0 else (300.0 if early > 300.0 else early)
        near = v * 4.0
        near = 20.0 if near < 20.0 else (50.0 if near > 50.0 else near)
        said = self._cue_said
        stage = said[1] if said[0] == i else 0
        alert = getattr(self.app, "alert", None)
        if alert is None:
            return
        if dist <= near and stage < 2:
            self._cue_said = (i, 2)
            alert("turn", c.text(), c.name, kind="note", sound=_tone(c.kind))
        elif dist <= early and stage < 1:
            self._cue_said = (i, 1)
            # "Left in 150 m"; two turns told together: "Left in 150 m, then right"
            t = "%s in %s" % (CU.text(c.kind, c.exit), self._dist(dist))
            if c.then:
                t2 = CU.text(c.then, c.then_exit)
                t = "%s, then %s" % (t, t2[0].lower() + t2[1:])
            alert("turn", t, c.name, kind="note", sound=_tone(c.kind))


def _tone(kind):
    from c706.routing import cues as CU
    if kind in (CU.LEFT, CU.SLIGHT_LEFT, CU.SHARP_LEFT, CU.KEEP_LEFT):
        return "nav_left"
    if kind in (CU.RIGHT, CU.SLIGHT_RIGHT, CU.SHARP_RIGHT, CU.KEEP_RIGHT):
        return "nav_right"
    return "nav_cue"


def _coords_ok(lat, lon):
    return isinstance(lat, int) and isinstance(lon, int) and not isinstance(lat, bool) and \
        not isinstance(lon, bool) and -900000000 <= lat <= 900000000 and \
        -1800000000 <= lon <= 1800000000


def _place_ok(e):
    return isinstance(e, dict) and _coords_ok(e.get("lat"), e.get("lon"))


def line_to(la, lo, dla, dlo):
    """(metres, compass bearing in degrees) of the straight line between two
    positions in 1e-7 degrees."""
    from c706.route import geo
    c = math.cos((la + dla) * 0.5e-7 * math.pi / 180.0)
    dy = (dla - la) * geo.M_PER_E7
    dx = (dlo - lo) * geo.M_PER_E7 * c
    return math.sqrt(dx * dx + dy * dy), geo.bearing(dx, dy)


def _line_of(ar):
    """The Line of an active route (a found one carries it; an imported one
    has its map path's points and the matcher's distances)."""
    ln = getattr(ar, "line", None)
    if ln is None:
        from c706.routing.line import Line
        ln = Line(ar.path.pts, ar.matcher.d, ar.matcher.n)
        ar.line = ln
    return ln


def _end_of(ar):
    """(lat_e7, lon_e7) of the last point of an active route."""
    e = getattr(ar, "end_e7", None)
    if e is None:
        p = ar.path
        if p is None or not len(p):
            return None
        from c706.routing.line import lat_e7, lon_e7
        x, y = p.last_world()
        e = (lat_e7(y), lon_e7(x))
        ar.end_e7 = e
    return e
