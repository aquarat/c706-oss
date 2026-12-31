# SPDX-License-Identifier: GPL-3.0-or-later
"""The app's route manager (app.nav): the loaded route, progress, climbs,
the live climb without a route, DEM elevation and the barometer calibration.

    nav = Nav(app)            # app.nav; loads the route marked active in index.json
    nav.load(id) / nav.unload()
    nav.tick()                # once a second (the "nav" task, c706.main)
    await nav.run()           # that task
    nav.start_import(names)   # convert copied GPX / FIT files (USB) in the background
    nav.start_import_file(path, name)   # a file from outside (Wi-Fi or link
                              # upload), converted the same way -> its job
    nav.busy()                # a conversion runs or waits
    nav.importing             # (name, progress 0..1) of the running conversion
    nav.queued, nav.failed    # waiting names; {name: error} of the last failures
    nav.job                   # store.ImportJob of the latest conversion started

Imports (decision 261229-092757-59): every route file, copied over USB,
uploaded over the Wi-Fi hotspot or sent over the device link, goes through
one queue here and is converted one at a time, off the UI task. When the
queue runs dry the rider is told once: "Route loaded" with the name (and the
"Navigate now" offer when stopped with nothing open) for one new route,
"Routes loaded" with the count for several; "Route not imported" for each
file that fails.

Telemetry channels put on each tick with a new fix while a route is loaded
and matched: route_left (m to the end), route_asc_left (m of ascent to the
end), route_along (m done along the route), route_eta (UTC s, from the
moving average speed), climb_left / climb_asc_left (to the top of the
current climb). A tick without a position, or with the fix of the tick
before, feeds nothing: the matcher is not updated, arrival is not judged
and the channels go stale 10 s after the last fix (external review 261230
findings 07b and 07c, decision 261230-115800-123). No turn cues and no off-course alerts (decision
261228-130352-29, owner): leaving the route only freezes the progress.

Sounds (c706.sound, decision 261229-084205-54): "climb" when a climb of the
route starts, "summit" at its top (not when the rider leaves the route on
it), "nav_arrive" with an "End of route" banner once per loaded route when a
ride is on and less than ARRIVE_M is left after at least ARRIVE_ALONG_M done.

app.route is the loaded route's overlay.Path (the map page draws it under
the ridden track, above the roads); app.route_marks its waypoints
(c706.maps.marks.Marks, from the .c7r WPTS section) or None, drawn as
symbols over the route with their names as map labels.

Destinations and re-routing (docs/design/routing.md): nav.guide
(c706.route.guide.Guide) is ticked after tick() by run(). A route found on
the device becomes the active route with set_computed() (a
route.computed.ComputedRoute, kept in memory only); clear_route() drops
whatever is active. Loading or unloading an imported route tells the guide
(guide.route_changed()). A found route's arrival is the guide's ("Arrived"),
so "End of route" is not given for it.
"""

from array import array

from c706 import compat
from c706.route import c7r, climbs as CL, profile as PR, store
from c706.route.live import LiveClimb
from c706.route.matcher import Matcher

TICK_MS = 1000
ETA_MIN_SPEED = 1.5        # m/s average moving speed for an arrival time
ARRIVE_M = 40              # left to the end of the route: arrived
ARRIVE_ALONG_M = 500       # ... after at least this much of it
NAV_OFFER_MS = 20000       # the "Navigate now" offer closes by itself


class ActiveRoute:
    """A loaded route: matcher, map path, profile, climbs."""

    def __init__(self, rid, rd, size="all"):
        self.id = rid
        self.meta = rd.meta
        self.name = str(rd.meta.get("name") or rid)
        self.n = rd.n
        self.total = rd.distance_m()
        self.matcher = Matcher(rd.lat, rd.lon, rd.dist)
        self.path = None
        try:
            from c706.maps.overlay import Path
            p = Path()
            for i in range(rd.n):
                p.append(rd.lat[i], rd.lon[i])
            self.path = p
        except ImportError:
            pass
        self.marks = None
        if rd.wpts:
            try:
                from c706.maps.marks import Marks
                m = Marks()
                for w in rd.wpts:
                    m.add(w[0], w[1], w[3], w[4])
                self.marks = m
            except ImportError:
                pass
        self.profile = None
        if rd.has_elevation():
            d = array("f", bytearray(4 * rd.n))
            e = array("f", bytearray(4 * rd.n))
            for i in range(rd.n):
                d[i] = rd.dist[i] / 10.0
                v = rd.ele[i]
                e[i] = -100000.0 if v == c7r.ELE_NONE else c7r.ele_dec(v)
            step = PR.step_for(self.total)
            arr = PR.resample(d, e, self.total, step, -100000.0)
            if arr is not None:
                self.profile = PR.Profile(arr, step, self.total)
        self.all_climbs = []
        for c in rd.climbs:
            a = rd.dist[c[0]] / 10.0
            b = rd.dist[c[1]] / 10.0
            self.all_climbs.append(CL.Climb(a, b, c[2] / 10.0, c[3] / 10.0, c[4] / 10.0, c[5]))
        self.set_size(size)

    def set_size(self, size):
        self.climbs = CL.filter_size(self.all_climbs, size)
        self.tracker = CL.Tracker(self.climbs, self.profile) if self.profile is not None else None

    @property
    def along(self):
        return self.matcher.along

    @property
    def state(self):
        return self.matcher.state

    def asc_left(self):
        a = self.matcher.along
        if a is None or self.profile is None:
            return None
        v = self.profile.ascent_total() - self.profile.up_at(a)
        return v if v > 0.0 else 0.0


class Nav:
    def __init__(self, app):
        self.app = app
        self.root = app.root
        self.active = None
        self.error = None
        self.live = LiveClimb()
        self.dem = None
        self._dem_tried = False
        self.baro = None
        try:
            from c706.dem.baro import BaroCal
            self.baro = BaroCal()
        except ImportError:
            pass
        self.importing = None     # (file name, progress 0..1) during an import
        self.imported = []        # ids imported since the queue last ran dry
        self.failed = {}          # name -> error text, until imported again
        self.job = None           # store.ImportJob of the latest conversion started
        self._queue = []          # [job, path or None (in the folder), fmt, sha256] waiting
        self._running = False     # the import task runs
        self._climb = -1          # tracker.cur at the last tick
        self._arrived = False     # "End of route" given for the loaded route
        self._fix_t = None        # put time of the fix the matcher saw last
        self._auto_prev = None    # page to return to after an automatic switch
        self._auto_page = None
        self.ticks = 0
        self.guide = None         # destinations and re-routing (c706.route.guide)
        if self.root is not None:
            idx = store.load_index(self.root)
            if idx.get("active"):
                self.load(idx["active"], save=False)
        try:
            from c706.route.guide import Guide
            self.guide = Guide(self)
        except ImportError:
            pass

    # ------------------------------------------------------------ settings

    def _setting(self, key, default):
        s = getattr(self.app, "settings", None)
        if s is None:
            return default
        try:
            v = s.get(key)
        except KeyError:
            return default
        return default if v is None else v

    def climb_size(self):
        return self._setting("climb_size", "all")

    def size_changed(self):
        if self.active is not None:
            self.active.set_size(self.climb_size())

    # ------------------------------------------------------------ DEM

    def dem_set(self):
        """The DemSet over the region DEM packs (opened once), or None."""
        if not self._dem_tried:
            self._dem_tried = True
            try:
                from c706.dem import open_dir
                d = open_dir(self.root)
                self.dem = d if len(d) else None
            except (ImportError, OSError, ValueError):
                self.dem = None
        return self.dem

    def dem_changed(self):
        """A DEM pack was downloaded or removed: open them again."""
        if self.dem is not None:
            self.dem.close()
        self.dem = None
        self._dem_tried = False

    # ------------------------------------------------------------ routes

    def routes(self):
        return store.load_index(self.root)["routes"] if self.root is not None else []

    def load(self, rid, save=True):
        """Make route rid active. True when loaded."""
        idx = store.load_index(self.root)
        e = store.entry(idx, rid)
        if e is None:
            return False
        path = compat.join(store.routes_dir(self.root), e["file"])
        try:
            rd = c7r.read(path, check=True)
            ar = ActiveRoute(rid, rd, self.climb_size())
        except (OSError, ValueError, MemoryError) as ex:
            self.error = "Route %s: %s" % (e.get("name", rid), ex)
            return False
        rd = None
        self.active = ar
        self.error = None
        self._climb = -1
        self._arrived = False
        self.app.route = ar.path
        self.app.route_marks = ar.marks
        self._map_changed()
        if save:
            idx["active"] = rid
            try:
                store.save_index(self.root, idx)
            except OSError:
                pass
        if self.guide is not None:
            # save: the rider chose this route (not the start-up load, nor the
            # reload of a route whose file was replaced)
            self.guide.route_changed(save)
        return True

    def unload(self, save=True):
        self.active = None
        self._climb = -1
        self._arrived = False
        self.app.route = None
        self.app.route_marks = None
        self._map_changed()
        if save and self.root is not None:
            try:
                store.set_active(self.root, None)
            except OSError:
                pass
        if self.guide is not None:
            self.guide.route_changed()

    def set_computed(self, cr):
        """Make a route found on the device (route.computed.ComputedRoute)
        the active route. It is not saved: after a restart the guide finds
        the way to its destination again."""
        was = self.active
        self.active = cr
        self.error = None
        self._climb = -1
        self._arrived = True       # arrival is the guide's ("Arrived")
        self.app.route = cr.path
        self.app.route_marks = None
        self._map_changed()
        if was is not None and not getattr(was, "computed", False) and self.root is not None:
            try:
                store.set_active(self.root, None)   # a destination replaces a loaded route
            except OSError:
                pass

    def clear_route(self):
        """Drop the active route, found or imported."""
        ar = self.active
        if ar is None:
            return
        if getattr(ar, "computed", False):
            self.active = None
            self._climb = -1
            self._arrived = False
            self.app.route = None
            self.app.route_marks = None
            self._map_changed()
        else:
            self.unload()

    def delete(self, rid):
        if self.active is not None and self.active.id == rid:
            self.unload(save=False)
        return store.delete(self.root, rid)

    def _map_changed(self):
        for p in getattr(self.app, "pages", ()):
            if getattr(p, "kind", None) == "map":
                p._map_dirty = True

    def pending(self):
        """Source files in the routes folder not imported yet (and not
        already waiting in the import queue)."""
        if self.root is None:
            return []
        return [n for n in store.pending(self.root) if not self._has(n)]

    # ------------------------------------------------------------ imports

    def _waiting(self):
        """Queue entries not yet started (the first one is the running one)."""
        return self._queue[1:] if self.importing is not None else self._queue

    @property
    def queued(self):
        """Names waiting behind the running conversion."""
        return [q[0].name for q in self._waiting()]

    def busy(self):
        return self.importing is not None or bool(self._queue)

    def _has(self, name):
        if self.importing is not None and self.importing[0] == name:
            return True
        for q in self._queue:
            if q[0].name == name:
                return True
        return False

    def start_import(self, names=None):
        """Convert the given (default: all pending) source files of the
        routes folder, queued behind a running conversion. True when one or
        more were started or queued."""
        if self.root is None:
            return False
        names = self.pending() if names is None else list(names)
        added = False
        for n in names:
            if not self._has(n):
                self._enqueue([store.ImportJob(n), None, None, None])
                added = True
        return added

    def start_import_file(self, path, name, job=None, fmt=None, sha256=None):
        """Convert a route file that arrived from outside (Wi-Fi upload, link
        route.put): store.import_file_steps moves it into the routes folder
        under a safe name and converts it (or indexes a .c7r); a file that
        does not convert is removed. Queued behind a running conversion.
        -> the job (store.ImportJob), or None without storage."""
        if self.root is None:
            return None
        for q in self._waiting():
            if q[1] == path:
                return q[0]            # the same file again before it ran
        if job is None:
            job = store.ImportJob(name)
        self._enqueue([job, path, fmt, sha256])
        return job

    def _enqueue(self, q):
        self._queue.append(q)
        self.failed.pop(q[0].name, None)
        if self._running:
            return
        import asyncio
        self._running = True
        self.imported = []
        self._next_job()               # nav.job / importing at once (link route.job)
        asyncio.create_task(self._import_run())

    def _next_job(self):
        q = self._queue[0]
        self.job = q[0]
        self.importing = (q[0].name, 0.0)
        return q

    def _open_dem(self):
        """Its own DemSet for an import (own file handles and cache): the
        import thread must not share seeks with the 1 Hz tick's lookups."""
        try:
            from c706.dem import open_dir
            dem = open_dir(self.root)
            return dem if len(dem) else None
        except (ImportError, OSError, ValueError):
            return None

    async def _run_steps(self, gen, name, job):
        """Step an import generator to its end; on the device each step runs
        in a thread (main._in_thread: simplification and smoothing take
        seconds on the ESP32-S3) while the UI keeps running."""
        import asyncio
        hal = getattr(self.app, "hal", None)
        threaded = getattr(hal, "board", None) == "c706"
        if threaded:
            from c706.main import _busy_step, _in_thread
        while True:
            if threaded:
                # the step writes the route's files from its thread: the
                # unmount waits for it (hal.storage_idle), as for the ride
                # repair; the thread clears the flag itself
                hal.import_busy = True
                try:
                    p = await _in_thread(_busy_step, hal, gen, "import_busy")
                finally:
                    hal.import_busy = False
            else:
                p = _next(gen)
            if p is None:
                return
            self.importing = (name, p)
            job.progress = p
            await asyncio.sleep(0)

    def _notify(self, title, text):
        try:
            self.app.notify(title, text)
        except AttributeError:
            pass

    async def _import_run(self):
        """The import task: the queue, one file at a time, until it is empty."""
        dem = self._open_dem()
        try:
            while self._queue:
                job, path, fmt, sha = self._next_job()
                name = job.name
                h = []
                try:
                    if path is None:
                        gen = store.import_steps(self.root, name, dem, h, self._utc())
                    else:
                        gen = store.import_file_steps(self.root, path, name, dem, h,
                                                      self._utc(), fmt, sha)
                    await self._run_steps(gen, name, job)
                    if not h:
                        raise ValueError("not imported")
                except (OSError, ValueError, MemoryError) as e:
                    err = store.error_text(e)
                    self.error = "%s: %s" % (name, err)
                    self.failed[name] = err
                    job.fail(err)
                    self._notify("Route not imported", "%s: %s" % (name, err))
                    continue
                finally:
                    self._queue.pop(0)
                    self.importing = None
                self.failed.pop(name, None)
                self.imported.extend(h)
                job.finish(h[0])
                ar = self.active
                if ar is not None and ar.id in h and not getattr(ar, "computed", False):
                    # the loaded route's file was replaced under its id: load
                    # the new one (external review 261230, finding 16e)
                    if not self.load(ar.id, save=False):
                        self.unload()
        finally:
            self.importing = None
            self._running = False
            if dem is not None:
                dem.close()
        got = self.imported
        if len(got) == 1:
            self.announce(got[0])
        elif got:
            self._notify("Routes loaded", "%d new" % len(got))
        return got

    async def import_task(self, names):
        """Convert copied files now and wait for the queue to run dry (tools,
        tests). -> the ids imported."""
        import asyncio
        if not self.start_import(names):
            return []
        while self._running:
            await asyncio.sleep(0)
        return self.imported

    def announce(self, rid):
        """A route arrived: "Route loaded: <name>". When the rider is not
        riding and nothing else is open, offer to navigate it at once."""
        app = self.app
        e = store.entry(store.load_index(self.root), rid)
        name = e.get("name", rid) if e is not None else rid
        ride = getattr(app, "ride", None)
        idle = (ride is None or getattr(ride, "state", "stopped") == "stopped") and \
            not getattr(app, "stack", None) and getattr(app, "popup", None) is None
        if idle and hasattr(app, "popup_open"):
            try:
                from c706.ui.popups import Confirm
            except ImportError:
                Confirm = None
            if Confirm is not None:
                app.popup_open(Confirm(app, "Route loaded", name, "Navigate now",
                                       lambda a, r=rid: self.navigate(r),
                                       cancel_label="Later", timeout_ms=NAV_OFFER_MS))
                return
        self._notify("Route loaded", name)

    def navigate(self, rid):
        """Load route rid for navigation (the "Navigate now" button)."""
        if not self.load(rid):
            self._notify("Route not loaded", self.error or "")

    def _utc(self):
        c = getattr(self.app, "clock", None)
        try:
            return c.utc() if c is not None else None
        except (AttributeError, TypeError):
            return None

    # ------------------------------------------------------------ tick

    def _position(self):
        app = self.app
        la = lo = None
        f = getattr(app, "position_e7", None)
        if f is not None:
            la, lo = f()
        if la is None:
            lat = app.tel.get("lat")
            lon = app.tel.get("lon")
            if lat is None or lon is None:
                return None, None
            la = int(round(lat * 1e7))
            lo = int(round(lon * 1e7))
        return la, lo

    def _new_fix(self):
        """True when the position was put since the tick before: a fix feeds
        the matcher once, however long it stays fresh in the store."""
        f = getattr(self.app.tel, "age_ms", None)
        age = f("lat") if f is not None else None
        if age is None:
            return True                  # a store without put times
        t = compat.ticks_add(self.app.tel.clock.ticks_ms(), -age)
        if t == self._fix_t:
            return False
        self._fix_t = t
        return True

    def tick(self):
        app = self.app
        tel = app.tel
        self.ticks += 1
        la, lo = self._position()
        if self.baro is not None and la is not None:
            dem = self.dem_set() if self.root is not None else None
            try:
                done = self.baro.tick(app, dem, la, lo)
            except (OSError, ValueError, IndexError):
                # a damaged elevation pack must not stop route progress
                # (external review 261230, finding 17c): do without it
                done = False
                if self.dem is not None:
                    try:
                        self.dem.close()
                    except (OSError, ValueError):
                        pass
                self.dem = None
            if done:
                try:
                    app.notify("Altitude calibrated", "from the elevation data")
                except AttributeError:
                    pass
        ride = app.ride
        self.live.feed(ride.get("distance") if ride is not None else None, tel.get("alt"))
        ar = self.active
        if ar is None:
            return
        m = ar.matcher
        if la is None or not self._new_fix():
            # no position, or the fix of the tick before: nothing new is known,
            # so the matcher is not fed, arrival is not judged and the route
            # fields are not put again (they go stale 10 s after the last fix)
            return
        m.update(la, lo, tel.get("heading"), tel.get("speed"), tel.get("gnss_acc"))
        if m.state != "on" or m.along is None:
            self._climb_changed(-1, False)
            return
        left = m.left()
        if not self._arrived and left <= ARRIVE_M and m.along >= ARRIVE_ALONG_M and \
                ride is not None and ride.state != "stopped":
            self._arrived = True
            alert = getattr(app, "alert", None)
            if alert is not None:
                alert("route_end", "End of route", "", kind="ok", sound="nav_arrive")
        tel.put("route_left", left)
        tel.put("route_along", m.along)
        a = ar.asc_left()
        if a is not None:
            tel.put("route_asc_left", a)
        v = ride.get("speed_avg_moving") if ride is not None else None
        now = tel.utc() if hasattr(tel, "utc") else None
        if v is not None and v >= ETA_MIN_SPEED and now is not None:
            tel.put("route_eta", int(now) + int(left / v))    # int + int: now + a float is a float32
        tr = ar.tracker
        cur = -1
        if tr is not None:
            cur = tr.update(m.along)
            if cur >= 0 and self._arrived and tr.climbs[cur].end >= ar.total - ARRIVE_M:
                # the route ends on this climb and "End of route" was given:
                # that is its top (the position never passes the last point,
                # so the climb would stay on with 0 m to go; finding 18b)
                cur = -1
            t = tr.to_top() if cur >= 0 else None
            if t is not None:
                tel.put("climb_left", t[0])
                tel.put("climb_asc_left", t[1])
        self._climb_changed(cur)

    def _climb_changed(self, cur, on_route=True):
        prev = self._climb
        self._climb = cur
        if cur == prev:
            return
        app = self.app
        snd = getattr(app, "sound", None)
        if snd is not None:
            if prev >= 0 and on_route:
                snd("summit")
            if cur >= 0:
                snd("climb")
        if cur >= 0 and prev < 0:
            if not self._setting("climb_auto", False) or app.stack or app.popup is not None:
                return
            i = climb_page(app)
            if i is None or i == app.page_index:
                return
            self._auto_prev = app.page_index
            self._auto_page = i
            app.set_page(i)
        elif cur < 0 and self._auto_prev is not None:
            back = self._auto_prev
            pg = self._auto_page
            self._auto_prev = None
            self._auto_page = None
            if app.page_index == pg and not app.stack:
                app.set_page(back)

    async def run(self):
        import asyncio
        while not getattr(self.app, "powered_off", False):
            self.step()
            await asyncio.sleep(TICK_MS / 1000)

    def step(self):
        """One second: route progress, then destinations and re-routing."""
        self.tick()
        if self.guide is not None:
            self.guide.tick()


def _next(gen):
    """next(gen), or None once it is exhausted."""
    try:
        return next(gen)
    except StopIteration:
        return None


def climb_page(app):
    """Index of the first page with a climb field, or None."""
    lst = app.pages_doc["pages"] if getattr(app, "pages_doc", None) else []
    for i in range(len(lst)):
        for f in lst[i].get("fields", ()):
            if f.get("src") == "climb":
                return i
    return None
