# SPDX-License-Identifier: GPL-3.0-or-later
"""The link engine's view of the running firmware (c706.app.App).

    eng = engine_for(app, dev_key=False)

returns the app's one Engine (kept as app.link_engine), created on first use
with an AppDevice. The AppDevice listens to the ride: recording state
changes become `rec` events and a finished ride (after the recorder renamed
its file) a `ride_saved` event. Uploaded routes are converted by the route
manager (app.nav.start_import_file), off the UI task, like copied files.
Destinations (nav.goto ...) go to the navigation core (app.nav.guide,
c706.route.guide); its state changes become `nav` events and an arrival a
`nav_arrived` event.
"""

from c706 import VERSION

REC_EVENTS = ("start", "stop", "pause", "resume", "autopause", "autoresume")


def device_id(hal):
    """Stable id: the chip's unique id in hex on the device, else the board."""
    try:
        import machine
        return "".join("%02x" % b for b in machine.unique_id())[:16]
    except (ImportError, AttributeError):
        return getattr(hal, "board", "unknown")[:16]


class AppDevice:
    def __init__(self, app, board=None):
        self.app = app
        hal = app.hal
        self.board = board or getattr(hal, "board", "unknown")
        self.fw = VERSION
        self.dev_id = device_id(hal)
        self.root = app.root
        self.engine = None
        self._rec = None
        self._nav_sent = None

    def attach(self, engine):
        self.engine = engine
        ride = getattr(self.app, "ride", None)
        if ride is not None and hasattr(ride, "listeners"):
            ride.listeners.append(self._ride_event)
        self._rec = self.rec_state()
        g = self._guide()
        if g is not None:
            g.listeners.append(self._nav_event)

    def _ride_event(self, ev, ride):
        if ev not in REC_EVENTS or self.engine is None:
            return
        st = self.rec_state()
        if st != self._rec:
            self._rec = st
            self.engine.event({"evt": "rec", "rec": st})
        if ev == "stop":
            rec = getattr(self.app, "recorder", None)
            path = getattr(rec, "last_path", None) if rec is not None else None
            if path:
                self.engine.ride_saved(path)

    def battery(self):
        v = self.app.tel.get("battery")
        if v is None:
            return None
        v = int(v + 0.5)
        return 0 if v < 0 else 100 if v > 100 else v

    def free_kb(self):
        f = getattr(self.app, "free_bytes", None)
        try:
            b = f() if f is not None else None
        except OSError:
            b = None
        return None if b is None else int(b) // 1024

    def rec_state(self):
        st = getattr(self.app.ride, "state", "stopped")
        return st if st in ("stopped", "running", "paused", "autopaused") else "stopped"

    def utc(self):
        u = self.app.clock.utc()
        return None if u is None else int(u)

    def set_time(self, unix_s, tz_offset_s=None):
        clk = self.app.clock
        if hasattr(clk, "set_net"):
            clk.set_net(int(unix_s))
        if tz_offset_s is None:
            return
        p = getattr(self.app, "profile", None)
        if p is None:
            return
        tz_min = (tz_offset_s + 30) // 60 if tz_offset_s >= 0 else -((-tz_offset_s + 30) // 60)
        if getattr(p, "tz_min", None) != tz_min:
            p.tz_min = tz_min
            if self.root:
                try:
                    from c706.telemetry import profile as P
                    p.save(P.profile_path(self.root))
                except (OSError, ImportError, AttributeError):
                    pass

    def log_bytes(self):
        return log_bytes()

    def profile(self):
        """The profile.get result (link-protocol.md 3.11) of the rider's profile."""
        p = getattr(self.app, "profile", None)
        if p is None:
            from c706.link.store import LinkError
            raise LinkError("unknown op")
        return profile_info(p)

    # ---- routes (link route ops) --------------------------------------------

    def _nav(self):
        return getattr(self.app, "nav", None)

    def route_busy(self):
        nav = self._nav()
        return nav is not None and nav.busy()

    def route_job(self):
        nav = self._nav()
        return getattr(nav, "job", None) if nav is not None else None

    def route_import(self, path, name, job, fmt=None, sha256=None):
        nav = self._nav()
        if nav is None:
            return None
        return nav.start_import_file(path, name, job, fmt, sha256)

    def route_delete(self, rid):
        nav = self._nav()
        if nav is not None:
            return nav.delete(rid)
        from c706.route import store
        return store.delete(self.root, rid)


    # ---- destinations (link nav ops) -------------------------------------------

    def _guide(self):
        nav = self._nav()
        return getattr(nav, "guide", None) if nav is not None else None

    def _guide_or_fail(self):
        g = self._guide()
        if g is None:
            from c706.link.store import LinkError
            raise LinkError("unknown op")
        return g

    def nav_goto(self, lat, lon, name, go):
        g = self._guide_or_fail()
        nav = self._nav()
        if nav.busy():
            # a route import is converting: one heavy job at a time
            from c706.link.store import LinkError
            raise LinkError("busy")
        return g.goto(lat, lon, name, go, "phone")

    def nav_status(self):
        return self._guide_or_fail().status()

    def nav_cancel(self):
        self._guide_or_fail().cancel("phone")     # (who: for the event log's "nav:" line)

    def nav_recent(self):
        return self._guide_or_fail().recent

    def _nav_event(self, ev, g):
        if self.engine is None or ev == "offer":
            return                    # (an offer on the device is not a state of the link)
        if ev == "arrived":
            d = {"evt": "nav_arrived"}
            name = getattr(g, "arrived_name", None)
            if name:
                d["name"] = name
            self.engine.event(d)
            return
        st = g.status()
        d = {"evt": "nav", "state": st["nav"]}
        for k in ("name", "dist", "err", "line"):
            if k in st:
                d[k] = st[k]
        key = (d["state"], d.get("name"), d.get("dist"), d.get("err"))
        if key == self._nav_sent:
            return
        self._nav_sent = key
        self.engine.event(d)


class Standalone:
    """A device without the app: just a storage root (MicroPython unix port,
    tools, tests). Recording state is always "stopped"; time.set is kept in
    .time_set."""

    def __init__(self, root, board="unix", dev_id=None, fw=VERSION):
        self.root = root
        self.board = board
        self.fw = fw
        self.dev_id = dev_id or board
        self.time_set = None
        self.bat = None
        self.rec = "stopped"
        self.logs = None

    def battery(self):
        return self.bat

    def free_kb(self):
        try:
            import os
            st = os.statvfs(self.root)
            return st[0] * st[4] // 1024
        except (OSError, AttributeError, ImportError, TypeError):
            return None

    def rec_state(self):
        return self.rec

    def utc(self):
        from c706 import compat
        return int(compat.utc_now())

    def set_time(self, unix_s, tz_offset_s=None):
        self.time_set = (unix_s, tz_offset_s)

    def log_bytes(self):
        return self.logs if self.logs is not None else log_bytes()


def _whole(v):
    """A non-negative number as the nearest int (0 for anything else)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not v > 0:
        return 0
    return int(v + 0.5)


def profile_info(p):
    """The rider's units and zones as the profile.get result: integers and
    texts only, so it encodes the same everywhere. A reference that is not
    set (0) leaves out its key and its zones.

    The zone bounds are zones.bounds_abs() rounded half up, worked out in
    integers from the fraction rounded to 1e-4 (0.7 x 185 = 129.5 -> 130):
    the device's single-precision floats and a phone's doubles give the
    same numbers."""
    from c706.telemetry import zones as Z
    d = {"units": "imperial" if getattr(p, "units", "metric") == "imperial" else "metric",
         "clock": "12h" if getattr(p, "clock", "24h") == "12h" else "24h",
         "hr_zone_mode": "lthr" if getattr(p, "hr_zone_mode", "max") == "lthr" else "max"}
    for k in ("max_hr", "lthr", "ftp"):
        v = _whole(getattr(p, k, 0))
        if v:
            d[k] = v
    for k, kind in (("hr_zones", "hr"), ("power_zones", "power")):
        if not Z.bounds_abs(kind, p):
            continue              # no reference: no zones
        ref = _whole(Z.hr_reference(p) if kind == "hr" else p.ftp)
        fr = p.hr_zones if kind == "hr" else p.power_zones
        d[k] = [(_whole(f * 10000) * ref + 5000) // 10000 for f in fr]
    return d


def log_bytes():
    """The crash log as JSON lines: summary first, then records oldest first."""
    import json
    try:
        from c706.diag import crashlog
        cl = crashlog.get()
    except ImportError:
        cl = None
    if cl is None:
        return (json.dumps({"store": None, "records": 0}) + "\n").encode()
    out = [json.dumps(cl.summary())]
    for r in cl.records():
        out.append(json.dumps(r))
    return ("\n".join(out) + "\n").encode()


def engine_for(app, dev_key=False, board=None):
    eng = getattr(app, "link_engine", None)
    if eng is None:
        from c706.link.engine import Engine
        dev = AppDevice(app, board)
        eng = Engine(dev, dev_key=dev_key)
        dev.attach(eng)
        try:
            app.link_engine = eng
        except AttributeError:
            pass
    elif dev_key and not eng.keys.dev_key:
        # the GATT service made the engine first (main.register_phone_services);
        # the simulator's TCP link then turns the development key on. Never the
        # other way: dev_key=False leaves an enabled key alone.
        eng.keys.dev_key = True
    return eng
