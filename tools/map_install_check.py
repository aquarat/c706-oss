# SPDX-License-Identifier: GPL-3.0-or-later
"""The map installer on the C706 without joining any network: its screens
drawn by the real app, station mode started and a scan made, and the RAM
that takes (docs/design/map-install.md "On the device").

    python tools/net_bench.py --prefix > /tmp/prefix.py          # optional: the TLS part
    python tools/repl_run.py /dev/cu.usbmodem1101 tools/map_install_check.py \\
        --idle 120 --prefix "$(cat /tmp/prefix.py)" | tee check.log
    python tools/map_install_check.py --shots check.log shots/   # on the host: PNG files

Starts the app as c706_boot does (c706.main.device_main) with a driver task
(as tools/app_state_bench.py) that:

- notes internal RAM and PSRAM (c7rt.heap()) at the first page and with the
  map page open at a fixed public position (the packs open);
- opens Menu > Maps, then "Install or update maps": the station interface
  starts (RAM before and after), no saved network is in range, the screen
  asks for one;
- opens the network list: the scan's time and how many networks it found
  (never their names: no screenshot of that list is taken);
- opens the keyboard, types on it with taps and with the hardware keys;
- shows the pack list, the confirm screen (the device's real storage
  figures) and the download screen over a made-up catalogue and job, with
  nothing downloaded or written;
- parses groups of the firmware's root store into a TLS context (the RAM
  one group takes: the device holds one at a time);
- with the prefix (a throw-away CA and server certificate), fetches MB
  megabytes over HTTPS (the map packs are closed since the pack list
  opened, as in a real session) from a server
  on the device's own loopback interface into a file while the app keeps
  drawing: RAM before, the lowest during, the speed, and the frames drawn
  meanwhile (the watchdog is fed by frames);
- closes the menus (station off, the packs open again), reads the RAM
  again, prints DONE; the runner resets the device.

One "R {json}" line per step; screenshots as "SHOT tag w h" plus base64 "B"
lines (RGB565), which the host mode writes as PNG files. Nothing is left on
the eMMC (the bench file is removed) and no network is joined or saved.
"""

import sys

if sys.implementation.name != "micropython":
    # ---- host: screenshots out of a log ---------------------------------------------
    import base64
    import os

    def _shots(log, out):
        from PIL import Image
        os.makedirs(out, exist_ok=True)
        tag = None
        buf = None
        n = 0
        with open(log, errors="replace") as f:
            for ln in f:
                ln = ln.strip()
                if ln.startswith("SHOT "):
                    p = ln.split()
                    tag, w, h = p[1], int(p[2]), int(p[3])
                    buf = bytearray()
                elif ln.startswith("B ") and buf is not None:
                    buf.extend(base64.b64decode(ln[2:]))
                elif ln == "SHOTEND" and buf is not None:
                    if len(buf) == w * h * 2:
                        Image.frombuffer("RGB", (w, h), bytes(buf), "raw", "BGR;16", 0, 1).save(
                            os.path.join(out, tag + ".png"))
                        n += 1
                    else:
                        print("%s: %d bytes, expected %d" % (tag, len(buf), w * h * 2))
                    buf = None
        print("%d screenshots in %s" % (n, out))

    if len(sys.argv) == 4 and sys.argv[1] == "--shots":
        _shots(sys.argv[2], sys.argv[3])
    else:
        print(__doc__)
    sys.exit(0)

# ---- device ----------------------------------------------------------------------------

import gc  # noqa: E402
import json  # noqa: E402
import time  # noqa: E402

try:
    TLS  # noqa: F821 - (ca der, server cert der, server key der) from net_bench.py --prefix
except NameError:
    TLS = None
try:
    NOW  # noqa: F821
except NameError:
    NOW = None
try:
    MB  # noqa: F821
except NameError:
    MB = 4

PATH = "/sd/c706/maps/_bench.tmp"
PORT = 8707
POS = (51.5080, -0.1281)            # Trafalgar Square, as the map benches use
S = {"run": True, "fails": 0, "errors": 0}

CATALOG = {
    "catalog": 1, "generated": "2027-01-01T03:00:00Z",
    "groups": ["United Kingdom and Ireland", "Europe", "Africa"],
    "regions": [
        {"id": "gb", "name": "United Kingdom", "group": "United Kingdom and Ireland",
         "version": "2027-01-01", "format": 1, "bounds": [-8.7, 49.8, 1.8, 60.9],
         "size": 672674792, "sha256": "a" * 64, "url": "gb-2027-01-01.c7m",
         "dem": {"format": 1, "version": "2027-01-01", "size": 28311552, "sha256": "b" * 64,
                 "url": "gb-2027-01-01.c7d"},
         "files": [{"kind": "routing", "dir": "c706/maps", "name": "gb.c7n",
                    "size": 100663296, "sha256": "c" * 64, "url": "gb-2027-01-01.c7n"}]},
        {"id": "fr", "name": "France", "group": "Europe", "version": "2027-01-01", "format": 1,
         "bounds": [-5.2, 41.3, 9.6, 51.1], "size": 1551892480, "sha256": "d" * 64,
         "url": "fr-2027-01-01.c7m"},
        {"id": "nl", "name": "Netherlands", "group": "Europe", "version": "2027-01-01",
         "format": 1, "bounds": [3.3, 50.7, 7.2, 53.6], "size": 222298112, "sha256": "e" * 64,
         "url": "nl-2027-01-01.c7m"},
        {"id": "za", "name": "South Africa", "group": "Africa", "version": "2027-01-01",
         "format": 1, "bounds": [16.4, -34.9, 32.9, -22.1], "size": 421527552,
         "sha256": "f" * 64, "url": "za-2027-01-01.c7m"},
    ],
}


def R(step, **kw):
    kw["step"] = step
    print("R " + json.dumps(kw))


def heap():
    try:
        import c7rt
        return list(c7rt.heap())
    except (ImportError, AttributeError):
        return None


def shot(app, tag):
    import binascii
    surf = app.hal.display.surface
    b = surf.buffer()
    print("SHOT %s %d %d" % (tag, surf.width, surf.height))
    n = len(b)
    i = 0
    while i < n:
        print("B " + binascii.b2a_base64(b[i:i + 3000]).decode().strip())
        i += 3000
    print("SHOTEND")


async def settle(ms=600):
    import asyncio
    await asyncio.sleep_ms(ms)


async def step(name, coro):
    """Run one step; a failure is printed and counted, the rest goes on."""
    try:
        await coro
    except Exception as e:      # noqa: BLE001 - a check
        S["errors"] += 1
        R("error", where=name, msg=repr(e))
        sys.print_exception(e)


def _patch():
    import c706.app as A
    orig_ui = A.App.ui_task

    async def ui_task(self):
        if not getattr(self, "_check", False):
            self._check = True
            import asyncio
            asyncio.create_task(_driver(self))
        await orig_ui(self)
    A.App.ui_task = ui_task
    import c706.main as M
    orig_log = M._log

    def log(msg):
        if "failed" in msg or "Traceback" in msg:
            S["fails"] += 1
        orig_log(msg)
    M._log = log


def _hold_gnss(app):
    g = getattr(app, "gnss", None)
    if g is not None and hasattr(g, "_put"):
        orig = g._put

        def put(k, v):
            if k in ("lat", "lon", "heading", "gnss_speed", "speed"):
                return
            orig(k, v)
        g._put = put
    app.position_e7 = lambda: (int(POS[0] * 1e7), int(POS[1] * 1e7))
    app.tel.put("lat", POS[0])
    app.tel.put("lon", POS[1])
    app.tel.put("heading", 30.0)


async def _menus(app):
    from c706 import input as I
    from c706.maps import catalog, install
    from c706.ui import map_install as M
    app.open_menu()
    m = app.top()
    labels = [it.label for it in m.items]
    m.sel = labels.index("Maps")
    app.handle((I.EV_KEY, I.KEY_C, I.CLICK))
    await settle()
    maps = app.top()
    R("maps_menu", title=maps.title, rows=[[it.label, it.value_text()] for it in maps.items
                                           if it.label != "Wi-Fi networks"])
    shot(app, "maps_menu")
    ins = install.installer(app)
    before = heap()
    t0 = time.ticks_ms()
    M.open_install(app)
    cat = app.top()
    R("install_opened", screen=type(cat).__name__, refusal=ins.refusal())
    while ins.state in ("idle", "wifi") and time.ticks_diff(time.ticks_ms(), t0) < 15000:
        await settle(100)
    await settle()
    st = ins.station
    R("station_on", ms=time.ticks_diff(time.ticks_ms(), t0), state=ins.state, error=ins.error,
      heap_before=before, heap=heap(), station_heap=st.heap, saved=len(st.saved.nets),
      rows=[it.label for it in cat.items])
    shot(app, "install_need_wifi")
    return ins, cat


async def _scan(app, ins, cat):
    """The network list: how many, never which."""
    cat._networks(app)
    nets = app.top()
    t0 = time.ticks_ms()
    await settle(200)
    while nets.searching and time.ticks_diff(time.ticks_ms(), t0) < 15000:
        await settle(100)
    await settle()
    found = ins.station.found
    kinds = {}
    for r in found:
        kinds[r[2]] = kinds.get(r[2], 0) + 1
    R("scan", ms=time.ticks_diff(time.ticks_ms(), t0), networks=len(found), kinds=kinds,
      strongest_dbm=found[0][1] if found else None, rows=len(nets.items), heap=heap(),
      state=ins.station.state)
    app.pop()                           # no screenshot: it would show the names
    await settle(300)


async def _keyboard(app):
    from c706 import input as I
    from c706.ui import keyboard as K
    got = []
    kb = K.TextEntry(app, "Password", lambda a, t: got.append(t), masked=True, min_len=8,
                     max_len=63, hint="8 to 63 characters")
    app.push(kb)
    await settle()

    def tap(kind, ch=None):
        for k in kb.keys:
            if k.kind == kind and (ch is None or k.ch == ch):
                app.handle((I.EV_TAP, k.x + k.w // 2, k.y + k.h // 2))
                return
        raise ValueError("no key %r" % (ch,))
    for ch in "ride":
        tap(K.K_CHAR, ch)
    tap(K.K_SHIFT)
    tap(K.K_CHAR, "C")
    tap(K.K_CHAR, "7")
    tap(K.K_PAGE)
    tap(K.K_CHAR, "#")
    await settle()
    shot(app, "keyboard_symbols")
    tap(K.K_PAGE)
    tap(K.K_SHOW)
    # the hardware keys: D shows the highlight, then moves; C types
    app.handle((I.EV_KEY, I.KEY_D, I.CLICK))
    app.handle((I.EV_KEY, I.KEY_D, I.CLICK))
    app.handle((I.EV_KEY, I.KEY_C, I.CLICK))
    await settle()
    text = kb.text
    shot(app, "keyboard_keys")
    tap(K.K_DONE)
    await settle(300)
    R("keyboard", typed=text, done=got, closed=app.top() is not kb)


async def _screens(app, ins, cat):
    """List, confirm and download screens over a made-up catalogue and job."""
    from c706 import input as I
    from c706.maps import catalog, install
    from c706.ui import map_install as M
    c = catalog.parse(json.dumps(CATALOG), "https://maps.example/catalog.json")
    ins.catalog = c
    ins.entries = install.entries(c)
    ins.refresh()
    ins._set("ready")
    await settle()
    R("list", rows=[it.label for it in cat.items], button=cat._button())
    shot(app, "list")
    ins.toggle("gb")
    ins.toggle("za")
    await settle()
    shot(app, "list_selected")
    total, free = install.storage(app.root)
    plan = ins.plan()
    R("plan", total_mb=total >> 20 if total else None, free_mb=free >> 20 if free else None,
      download_mb=plan.download >> 20, fits=plan.fits(),
      free_after_mb=plan.free_after >> 20 if plan.free_after is not None else None)
    cat._continue()
    await settle()
    conf = app.top()
    R("confirm", screen=type(conf).__name__, refusal=conf.refusal,
      battery=app.tel.get("battery"))
    shot(app, "confirm")
    app.pop()
    job = install.Job(ins, plan)
    job.tick = lambda now=None: None
    job.items[0].state = "active"
    job.items[0].done = 310 << 20
    job.current = job.items[0]
    job.phase = "downloading"
    job.speed = 540 * 1024
    scr = M.DownloadScreen(app, ins, job)
    app.push(scr)
    await settle()
    shot(app, "download")
    app.handle((I.EV_KEY, I.KEY_A, I.CLICK))
    await settle()
    R("stop_popup", popup=type(app.popup).__name__ if app.popup is not None else None)
    shot(app, "download_stop")
    app.handle((I.EV_KEY, I.KEY_A, I.CLICK))        # keep downloading
    job.state = "stopped"
    job.reason = "No connection: The map server could not be reached"
    job.version += 1
    await settle(900)
    shot(app, "download_stopped")
    scr._leaving = True
    scr._handled = True
    app.pop()
    ins.selected = []
    ins.catalog = None
    ins.entries = []
    ins._set("need_wifi")
    await settle(300)


async def _tls(app, ins):
    import asyncio
    import hashlib
    import os
    from c706.maps import install
    from c706.wifi import client
    from c706.wifi import certs
    # the root store is held one small group at a time: what a group costs
    for g in (0, 1, 3):
        client.drop_tls()
        client.set_trust_group(g)
        gc.collect()
        before = heap()
        t0 = time.ticks_ms()
        ctx = client.tls_context()
        first, count = certs.GROUPS[g]
        R("root_group", group=g, roots=count,
          der_bytes=sum(len(certs.ROOTS[i]) for i in range(first, first + count)),
          ms=time.ticks_diff(time.ticks_ms(), t0), heap_before=before, heap=heap())
        ctx = None
    client.set_trust_group(0)
    client.drop_tls()
    R("root_store", roots=len(certs.ROOTS), groups=len(certs.GROUPS), heap=heap())
    if TLS is None:
        return
    import ssl
    if NOW is not None:
        app.hal.net.set_clock(NOW)
    # the map's packs are closed since the pack list opened (the session)
    R("session", packs_open=len(app.map_packs or ()), heap=heap())
    sctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    sctx.load_cert_chain(TLS[1], TLS[2])
    cctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    cctx.verify_mode = ssl.CERT_REQUIRED
    cctx.load_verify_locations(cadata=TLS[0])
    total = MB << 20
    piece = bytes(range(256)) * 16

    async def serve(reader, writer):
        try:
            while True:
                ln = await reader.readline()
                if not ln or ln == b"\r\n":
                    break
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\nConnection: close\r\n\r\n"
                         % total)
            await writer.drain()
            left = total
            while left > 0:
                writer.write(piece if left >= 4096 else piece[:left])
                await writer.drain()
                left -= 4096
        except OSError as e:
            print("server:", e)
        writer.close()
        await writer.wait_closed()
    srv = await asyncio.start_server(serve, "127.0.0.1", PORT, ssl=sctx)
    buf = install._buffer(install.BUF)
    mv = memoryview(buf)
    low = [heap()]

    def note():
        h = heap()
        for i in range(4):
            if h[i] < low[0][i]:
                low[0][i] = h[i]
    prog = client.Progress()
    hs = hashlib.sha256()
    before = heap()
    frames = app.frames
    f = open(PATH, "wb")
    t0 = time.ticks_ms()

    async def body():
        resp = await client.get("https://127.0.0.1:%d/x" % PORT, None, tls=cctx, prog=prog)
        got = 0
        k = 0
        try:
            while True:
                n = await resp.readinto(mv)
                if n == 0:
                    break
                f.write(mv[:n])
                hs.update(mv[:n])
                got += n
                prog.note(n)
                k += 1
                if k & 15 == 0:
                    note()
        finally:
            resp.close()
        return got
    try:
        got = await client.supervised(body(), prog, 20000)
    finally:
        f.close()
        srv.close()
        await srv.wait_closed()
    ms = time.ticks_diff(time.ticks_ms(), t0)
    note()
    R("https_in_app", bytes=got, ms=ms, kb_s=got * 1000 // ms // 1024, heap_before=before,
      heap_low=low[0], heap_after=heap(), frames=app.frames - frames,
      frames_per_s=(app.frames - frames) * 1000 // ms)
    try:
        os.remove(PATH)
    except OSError:
        pass
    mv = None
    buf = None
    sctx = None
    cctx = None
    gc.collect()


async def _driver(app):
    import asyncio
    try:
        t0 = time.ticks_ms()
        while app.full_renders < 1 and time.ticks_diff(time.ticks_ms(), t0) < 20000:
            await asyncio.sleep_ms(20)
        await asyncio.sleep_ms(6000)            # BLE, sensors, history settle
        gc.collect()
        R("idle_first_page", heap=heap(), frames=app.frames, root=app.root is not None,
          wifi=getattr(app.hal, "net", None) is not None)
        _hold_gnss(app)
        for i in range(len(app.pages)):
            if app.pages[i].kind == "map":
                app.set_page(i)
                break
        await asyncio.sleep_ms(4000)
        gc.collect()
        R("map_open", heap=heap(), packs=len(app.map_packs or ()))
        box = {}

        async def menus():
            box["ins"], box["cat"] = await _menus(app)
        await step("menus", menus())
        ins = box.get("ins")
        cat = box.get("cat")
        if ins is not None:
            await step("scan", _scan(app, ins, cat))
            await step("keyboard", _keyboard(app))
            await step("screens", _screens(app, ins, cat))
            await step("tls", _tls(app, ins))
        app.close_menus()
        await asyncio.sleep_ms(1500)
        gc.collect()
        net = app.hal.net
        R("closed", heap=heap(), station_active=getattr(net, "sta_active", None),
          installer=ins.state if ins is not None else None, stack=len(app.stack),
          packs=len(app.map_packs or ()),
          reload_failed=ins.reload_failed if ins is not None else None)
        try:
            import bluetooth
            ble = bluetooth.BLE().active()
        except Exception as e:      # noqa: BLE001
            ble = repr(e)
        R("stability", frames=app.frames, logged_failures=S["fails"], errors=S["errors"],
          ble_active=ble, start_error=getattr(app, "start_error", None))
    except Exception as e:          # noqa: BLE001 - a check
        S["errors"] += 1
        sys.print_exception(e)
    finally:
        S["run"] = False
        print("CHECK", "ok" if S["errors"] == 0 and S["fails"] == 0 else "failed")
        print("DONE")
        await asyncio.sleep_ms(500)
        import machine
        machine.reset()


_patch()
import c706.main as _m  # noqa: E402
_m.device_main()
