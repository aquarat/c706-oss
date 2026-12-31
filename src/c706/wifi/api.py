# SPDX-License-Identifier: GPL-3.0-or-later
"""The hotspot web app's HTTP routes (docs/design/wifi-admin.md, "API").

Everything under /api/ except /api/session needs the session token, in the
X-C706-Token header (or ?t= for links the browser downloads), and a Host
header naming the C706 (net.ip; also "localhost" in the simulator), which
shuts out other origins and DNS rebinding (decision 261229-083224-47).

  GET    /                      the web app (gzip, c706.wifi.page)
  GET    /api/session           {"token", "ssid", "fw", "max_mb"}
  GET    /api/info              device, storage, packs and their data notices
                                (map_data, dem_data, postcode_data), EPO, logs, hotspot
  GET    /api/routes            routes, the import in progress, queued, failed
  PUT    /api/routes?name=F     the raw file as the body (GPX or FIT): stored
                                through c706.route.upload, then converted in
                                the one import queue (app.nav.start_import_file)
  DELETE /api/routes/<id>
  POST   /api/routes/<id>/load  navigate this route;  POST /api/routes/unload
  GET    /api/rides             the link protocol's ride rows (c706.link.store)
                                with each ride's summary figures and the totals
                                (c706.record.history); `bad`: the unreadable
                                parts the repair kept [{name, size}]
  GET    /api/rides/<id>.fit    the FIT file (attachment)
  DELETE /api/rides/<id>[?force=1]   409 "not synced" without force for a
                                ride no phone or tool has acknowledged
  GET    /api/rides/<name>.fit.bad   an unreadable part (attachment)
  DELETE /api/rides/<name>.fit.bad   delete it
  GET    /api/logs/crash.txt    the crash and fault log (link protocol logs.get)
  GET    /api/logs/power.csv    the power log
  GET    /api/logs/events.log   the event log (and events.1.log, the one before)
  GET    /api/logs/sensors.slg  the sensor debug log (and sensors.1.slg .. sensors.3.slg)
  GET    /api/pois              the rider's POIs (c706.maps.userpois document)
  PUT    /api/pois              replace them: a version-1 JSON document, at most
                                64 KB; answers {"count"} after validation
  POST   /api/stop              stop the hotspot

Connectivity probes (any Host, no token): /hotspot-detect.html and
*/success.html get Apple's "Success" page, /generate_204 a 204,
/connecttest.txt and /ncsi.txt Microsoft's texts (decision 261229-083223-47).
"""

import json

from c706 import compat
from c706.wifi.http import BLOCK, HttpError

SUCCESS = b"<HTML><HEAD><TITLE>Success</TITLE></HEAD><BODY>Success</BODY></HTML>"
FIT_TYPE = "application/vnd.ant.fit"
SUMMARY_WAIT_MS = 5000      # a ride list waits this long for missing summaries
SUMMARY_KEYS = ("moving", "timer", "ascent", "speed_avg", "power_avg", "np", "hr_avg", "kcal",
                "laps", "route", "partial", "gaps")
POIS_MAX_BYTES = 65536     # PUT /api/pois body


def _host_ok(req, net):
    h = req.headers.get("host")
    if not h:
        return False
    if h.startswith("["):
        return False
    k = h.find(":")
    if k >= 0:
        h = h[:k]
    h = h.lower()
    if h == net.ip or (net.ip == "127.0.0.1" and h == "localhost"):
        return True
    return getattr(net, "any_host", False)     # the simulator on 0.0.0.0 only


def _bool(v):
    return v in ("1", "true", "yes")


class Api:
    def __init__(self, hotspot):
        self.hs = hotspot
        self.app = hotspot.app

    # ---- dispatch ------------------------------------------------------------

    async def handle(self, req, resp):
        hs = self.hs
        p = req.path
        m = req.method
        if m == "GET" and await self._probe(p, resp):
            return              # the phone's own checks are not use: no touch()
        # hs.touch() restarts the idle stop: only for a request the hotspot
        # serves, after the Host and token checks (finding 31a)
        if not _host_ok(req, hs.net):
            raise HttpError(403, "wrong host")
        if p == "/" or p == "/index.html":
            if m != "GET":
                raise HttpError(405, "GET only")
            hs.touch()
            return await self._page(resp)
        if not p.startswith("/api/"):
            raise HttpError(404, "not found")
        if p == "/api/session":
            hs.touch()
            return await resp.json({"token": hs.token, "ssid": hs.ssid,
                                    "fw": _version(), "max_mb": _max_mb()})
        tok = req.headers.get("x-c706-token") or req.query.get("t")
        if tok != hs.token:
            raise HttpError(403, "session")
        hs.touch()
        parts = p[5:].split("/")
        what = parts[0]
        if what == "info" and m == "GET":
            return await resp.json(self.info())
        if what == "routes":
            return await self._routes(req, resp, parts[1:])
        if what == "rides":
            return await self._rides(req, resp, parts[1:])
        if what == "logs" and m == "GET" and len(parts) == 2:
            return await self._logs(resp, parts[1])
        if what == "pois":
            return await self._pois(req, resp)
        if what == "stop" and m == "POST":
            # scheduled before the reply (stop_soon waits 500 ms for it to go out): after the
            # reply, the next tick could run first (seen as a flaky CI test, 2026-12-29)
            hs.stop_soon("Stopped from the phone")
            await resp.json({"ok": True})
            return
        raise HttpError(404, "not found")

    async def _probe(self, p, resp):
        if p.endswith("hotspot-detect.html") or p.endswith("/success.html"):
            await resp.send(200, SUCCESS, "text/html")
            return True
        if p == "/generate_204" or p == "/gen_204":
            await resp.send(204, b"", None)
            return True
        if p == "/connecttest.txt":
            await resp.send(200, "Microsoft Connect Test")
            return True
        if p == "/ncsi.txt":
            await resp.send(200, "Microsoft NCSI")
            return True
        return False

    async def _page(self, resp):
        from c706.wifi import page
        await resp.send(200, page.HTML_GZ, "text/html; charset=utf-8",
                        {"Content-Encoding": "gzip", "X-Content-Type-Options": "nosniff",
                         "Referrer-Policy": "no-referrer"})

    # ---- info ----------------------------------------------------------------

    def info(self):
        app = self.app
        hs = self.hs
        dev = self._device()
        root = app.root
        out = {"fw": _version(), "board": getattr(app.hal, "board", "?"),
               "dev": dev.dev_id if dev is not None else None,
               "bat": dev.battery() if dev is not None else None,
               "free_kb": dev.free_kb() if dev is not None else None,
               "rec": app.ride.state, "time": _utc(app), "storage": root is not None,
               "maps": [], "dem": [], "epo": self._epo(),
               "hotspot": {"ssid": hs.ssid, "clients": hs.clients,
                           "idle_left_s": hs.idle_left_s()}}
        if root is not None:
            d = compat.join(root, "c706/maps")
            for n in compat.listdir(d):
                kind = "maps" if n.endswith(".c7m") else "dem" if n.endswith(".c7d") else None
                if kind is not None:
                    sz = compat.file_size(compat.join(d, n)) or 0
                    out[kind].append({"name": n[:-4], "kb": sz // 1024})
        out["map_data"] = _map_notices(root, out["maps"])
        if out["dem"]:
            from c706.dem.fmt import ATTRIBUTION
            out["dem_data"] = ATTRIBUTION
        pc = _postcode_notices(root)
        if pc:
            out["postcode_data"] = pc
        try:
            from c706.diag import crashlog
            cl = crashlog.get()
            if cl is not None:
                sm = cl.summary()
                out["log"] = {"records": sm.get("records"), "boots": sm.get("boots"),
                              "cause": sm.get("cause"), "store": sm.get("store")}
        except (ImportError, OSError, AttributeError):
            pass
        if root is not None:
            out["power_log"] = compat.file_size(compat.join(root, _power_log())) or 0
            out["events_log"] = _events_sizes(root)
            out["sensor_log"] = _sensor_sizes(root)
        return out

    def _epo(self):
        app = self.app
        g = getattr(app, "gnss", None)
        root = app.root
        e = {"file": False, "kb": None, "state": None, "expires": None}
        try:
            from c706.devices import gnss_aid
            p = gnss_aid.epo_path(root)
        except ImportError:
            p = None
        if p is not None:
            sz = compat.file_size(p)
            e["file"] = sz is not None
            e["kb"] = None if sz is None else sz // 1024
        if g is not None:
            e["state"] = getattr(g, "epo_state", None)
            ex = getattr(g, "epo_expires", 0)
            e["expires"] = ex or None
        return e

    def _device(self):
        try:
            from c706.link.device import engine_for
            return engine_for(self.app).device
        except (ImportError, OSError, ValueError):
            return None

    # ---- routes --------------------------------------------------------------

    async def _routes(self, req, resp, rest):
        app = self.app
        nav = getattr(app, "nav", None)
        if nav is None or app.root is None:
            raise HttpError(409, "No storage: routes need the eMMC")
        m = req.method
        if not rest or rest == [""]:
            if m == "GET":
                return await resp.json(self.routes())
            if m == "PUT" or m == "POST":
                return await self._upload(req, resp, nav)
            raise HttpError(405, "GET or PUT")
        if rest == ["unload"] and m == "POST":
            nav.unload()
            return await resp.json({"ok": True})
        rid = rest[0]
        if len(rest) == 1 and m == "DELETE":
            if not nav.delete(rid):
                raise HttpError(404, "Route not found")
            self.hs.note("Route deleted")
            return await resp.json({"ok": True})
        if len(rest) == 2 and rest[1] == "load" and m == "POST":
            if not nav.load(rid):
                raise HttpError(409, nav.error or "Route not found")
            self.hs.note("Route loaded")
            return await resp.json({"ok": True})
        raise HttpError(404, "not found")

    def routes(self):
        nav = self.app.nav
        act = nav.active.id if nav.active is not None else None
        rows = []
        for e in nav.routes():
            rows.append({"id": e["id"], "name": e.get("name", e["id"]),
                         "distance": e.get("distance"), "ascent": e.get("ascent"),
                         "climbs": e.get("climbs"), "elevation": e.get("elevation"),
                         "src": e.get("src"), "created": e.get("created"),
                         "active": e["id"] == act})
        imp = nav.importing
        failed = []
        for n in nav.failed:
            failed.append({"name": n, "error": nav.failed[n]})
        return {"routes": rows, "importing": None if imp is None else
                {"name": imp[0], "pct": int(imp[1] * 100)},
                "queued": list(nav.queued), "failed": failed,
                "units": getattr(self.app.profile, "units", "metric")}

    async def _upload(self, req, resp, nav):
        from c706.route import upload
        if "content-length" not in req.headers:
            raise HttpError(411, "Content-Length needed")
        hs = self.hs
        try:
            up = upload.begin(self.app.root, req.query.get("name"), req.length,
                              self.app.free_bytes())
        except upload.UploadError as e:
            code = {"type": 415, "size": 413, "space": 507}.get(e.args[1], 400)
            raise HttpError(code, e.args[0])
        except OSError as e:
            raise HttpError(500, "Storage error: %s" % (e,))
        # this request's own record: another transfer may take the one slot
        # the screen shows and clear it when it ends (finding 31b)
        tr = hs.transfer = ["up", up.name, 0, req.length]
        try:
            while req.remaining:
                b = await req.read(BLOCK)
                up.write(b)
                tr[2] = up.done
                hs.touch()
            name = up.commit()
        except upload.UploadError as e:
            up.abort()
            raise HttpError(400, e.args[0])
        except BaseException:
            up.abort()
            raise
        finally:
            if hs.transfer is tr:
                hs.transfer = None
        nav.start_import_file(up.path, name)     # the one import queue (routes.md)
        hs.note("Received %s" % name)
        await resp.json({"name": name, "import": True}, 201)

    # ---- user POIs (decision 261229-172445-73) ----------------------------------

    async def _pois(self, req, resp):
        from c706.maps import userpois
        app = self.app
        if app.root is None:
            raise HttpError(409, "No storage")
        if req.method == "GET":
            return await resp.json({"version": userpois.VERSION,
                                    "pois": userpois.load(app.root)})
        if req.method != "PUT":
            raise HttpError(405, "GET or PUT")
        if "content-length" not in req.headers:
            raise HttpError(411, "Content-Length needed")
        if req.length > POIS_MAX_BYTES:
            raise HttpError(413, "POI list too large")
        body = b""
        while req.remaining:
            body += await req.read(BLOCK)
        try:
            pois = userpois.validate(json.loads(body))
        except ValueError as e:
            raise HttpError(400, "POI list: %s" % (e,))
        try:
            userpois.save(app.root, pois)
        except OSError as e:
            raise HttpError(500, "Storage error: %s" % (e,))
        app.load_user_pois()
        self.hs.note("POIs updated")
        await resp.json({"count": len(pois)})

    # ---- rides ---------------------------------------------------------------

    def _engine(self):
        from c706.link.device import engine_for
        return engine_for(self.app)

    async def _rides(self, req, resp, rest):
        from c706.link.store import LinkError
        if self.app.root is None:
            raise HttpError(409, "No storage")
        eng = self._engine()
        try:
            st = eng.store()
            if not rest or rest == [""]:
                if req.method != "GET":
                    raise HttpError(405, "GET only")
                rows, _n = st.rows(0, False, None)
                tot = await self._summaries(rows)
                return await resp.json({"rides": rows, "rec": self.app.ride.state,
                                        "totals": tot, "bad": self._bad(),
                                        "units": getattr(self.app.profile, "units", "metric")})
            if len(rest) != 1:
                raise HttpError(404, "not found")
            name = rest[0]
            if name.endswith(".fit.bad"):
                return await self._bad_file(req, resp, name)
            if req.method == "GET" and name.endswith(".fit"):
                rid = name[:-4]
                size = st.check(rid)
                hs = self.hs
                tr = hs.transfer = ["down", rid + ".fit", 0, size]

                def prog(done, total):
                    tr[2] = done
                    hs.touch()
                try:
                    await resp.file(st.path(rid), FIT_TYPE, rid + ".fit", size, prog)
                finally:
                    if hs.transfer is tr:
                        hs.transfer = None
                hs.note("Sent %s.fit" % rid)
                return
            if req.method == "DELETE":
                rid = name
                st.check(rid)
                force = _bool(req.query.get("force", ""))
                if not force and not st.synced(rid):
                    raise HttpError(409, "not synced")
                await eng.abort_ride(rid, b"deleted")
                await st.delete(rid, None, True)
                self.hs.note("Ride deleted")
                return await resp.json({"ok": True})
        except LinkError as e:
            err = e.args[0]
            raise HttpError({"not found": 404, "bad request": 400, "recording": 409}.get(err, 500),
                            err)
        raise HttpError(404, "not found")

    def _bad(self):
        """[{name, size}] of the unreadable parts (<name>.fit.bad)."""
        from c706.record import history
        try:
            return [{"name": n, "size": sz} for n, sz in history.bad_files(self.app.root)]
        except OSError:
            return []

    async def _bad_file(self, req, resp, name):
        """Download or delete an unreadable part: only a name the folder
        lists (no path in it)."""
        from c706.record import history
        size = None
        for row in self._bad():
            if row["name"] == name:
                size = row["size"]
        if size is None:
            raise HttpError(404, "not found")
        if req.method == "GET":
            path = compat.join(compat.join(self.app.root, history.RIDES_DIR), name)
            await resp.file(path, "application/octet-stream", name, size, None)
            self.hs.note("Sent %s" % name)
            return
        if req.method == "DELETE":
            if not history.remove_bad(self.app.root, name):
                raise HttpError(500, "io")
            h = getattr(self.app, "history", None)
            if h is not None:
                h.bad = history.bad_files(self.app.root)
                h.version += 1
            self.hs.note("File deleted")
            return await resp.json({"ok": True})
        raise HttpError(405, "GET or DELETE")

    async def _summaries(self, rows):
        """Adds each ride's summary figures (c706.record.history) to its row
        and returns the totals; rides still without a summary are worked out
        first, for up to SUMMARY_WAIT_MS, yielding between steps."""
        import asyncio
        app = self.app
        h = getattr(app, "history", None)
        if h is None:
            return None
        h.hold()
        try:
            t0 = compat.ticks_ms()
            while h.pending() and compat.ticks_diff(compat.ticks_ms(), t0) < SUMMARY_WAIT_MS:
                h.step(30)
                self.hs.touch()
                await asyncio.sleep(0)
            for r in rows:
                sm = h.find(r["id"])
                if sm is not None:
                    for k in SUMMARY_KEYS:
                        r[k] = sm.get(k)
            out = []
            for key, n, dist, mov, asc in h.totals(_utc(app), getattr(app.profile, "tz_min", 0)):
                out.append({"key": key, "rides": n, "dist": dist, "moving": mov, "ascent": asc})
            return out
        finally:
            h.unhold()

    # ---- logs ----------------------------------------------------------------

    async def _logs(self, resp, name):
        app = self.app
        dev = self._device()
        tag = (dev.dev_id if dev is not None else "c706") or "c706"
        if name == "crash.txt":
            data = dev.log_bytes() if dev is not None else b""
            return await resp.send(200, data, "text/plain; charset=utf-8",
                                   {"Content-Disposition":
                                    'attachment; filename="c706-log-%s.txt"' % tag})
        if name == "power.csv":
            if app.root is None:
                raise HttpError(404, "No power log")
            p = compat.join(app.root, _power_log())
            if compat.file_size(p) is None:
                raise HttpError(404, "No power log")
            return await resp.file(p, "text/csv", "c706-power-%s.csv" % tag)
        if name in ("events.log", "events.1.log"):
            from c706.diag import evlog
            p = evlog.path_of(app.root, name)
            ev = evlog.get()
            if ev is not None and name == "events.log":
                ev.flush()            # what is buffered goes in first
            if p is None or compat.file_size(p) is None:
                raise HttpError(404, "No event log")
            if ev is not None:
                ev.hold()             # no rotation while the file is read
            try:
                return await resp.file(p, "text/plain; charset=utf-8",
                                       "c706-%s-%s" % (tag, name))
            finally:
                if ev is not None:
                    ev.release()
        if name.startswith("sensors") and name.endswith(".slg"):
            from c706.diag import sensorlog
            p = sensorlog.path_of(app.root, name)
            sl = sensorlog.get()
            if sl is not None and name == sensorlog.NAMES[0]:
                sl.flush()            # what is buffered goes in first
            if p is None or compat.file_size(p) is None:
                raise HttpError(404, "No sensor log")
            if sl is not None:
                sl.hold()             # no rotation while the file is read
            try:
                return await resp.file(p, "application/octet-stream",
                                       "c706-%s-%s" % (tag, name))
            finally:
                if sl is not None:
                    sl.release()
        raise HttpError(404, "not found")


def _version():
    from c706 import VERSION
    return VERSION


def _map_notices(root, maps):
    """[{"text", "licence", "url"}]: the map data notice of the installed
    packs (their metadata, c706.maps.catalog.notices), the OpenStreetMap one
    when there are none or a pack cannot be read. Adds each readable pack's
    region name to its row of `maps` as "title"."""
    metas = []
    if root is not None and maps:
        try:
            from c706.maps.pack import read_meta
        except ImportError:
            read_meta = None
        for m in maps:
            if read_meta is None:
                break
            try:
                meta = read_meta(compat.join(root, "c706/maps/" + m["name"] + ".c7m"))[1]
                metas.append(meta)
                t = meta.get("name")
                if isinstance(t, str) and t and t != m["name"]:
                    m["title"] = t          # the region's name, e.g. "United Kingdom"
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                pass
    from c706.maps.catalog import notices
    out = []
    for n in notices(metas):
        out.append({"text": n[0], "licence": n[1], "url": n[2]})
    return out


def _postcode_notices(root):
    """[{"text", "licence", "url"}]: the acknowledgements of the installed
    postcode files (c706.places.postcodes), one row per line; [] without one."""
    out = []
    try:
        from c706.places import postcodes as PC
        for lines, lic, url in PC.notices(root):
            for i in range(len(lines)):
                last = i == len(lines) - 1
                out.append({"text": lines[i],
                            "licence": PC.LICENCE_NAMES.get(lic, lic) if last else "",
                            "url": url if last else ""})
    except (ImportError, OSError):
        pass
    return out


def _max_mb():
    from c706.route.upload import MAX_BYTES
    return MAX_BYTES // 1048576


def _power_log():
    try:
        from c706.power import LOG_FILE
        return LOG_FILE
    except ImportError:
        return "c706/logs/power.csv"


def _events_sizes(root):
    """[current, previous] event log sizes in bytes (0: none)."""
    try:
        from c706.diag import evlog
    except ImportError:
        return [0, 0]
    return [compat.file_size(evlog.path_of(root, "events.log")) or 0,
            compat.file_size(evlog.path_of(root, "events.1.log")) or 0]


def _sensor_sizes(root):
    """Bytes of sensors.slg, sensors.1.slg .. (0: none)."""
    try:
        from c706.diag import sensorlog
    except ImportError:
        return []
    return sensorlog.sizes(root)


def _utc(app):
    try:
        u = app.clock.utc()
    except AttributeError:
        return None
    return None if u is None else int(u)
