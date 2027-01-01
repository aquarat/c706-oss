# SPDX-License-Identifier: GPL-3.0-or-later
"""The GNSS page, GST and the constellation switches in the real app on the
C706 (docs/design/gnss-page.md, "Seen on the C706").

    python tools/repl_run.py /dev/cu.usbmodem1101 tools/gnss_app_check.py --idle 120 \\
        [--prefix "MODE = 'restore'; ORIG = 62"]

Starts the app as c706_boot does (c706.main.device_main), from a fresh boot,
with a driver task that waits for the receiver and then reports what the
driver did at boot (systems state and set, GST), one "R {json}" line each:

  boot     systems_state, the set read back, GST rate and result, the accuracy
           source and the GST ellipse once there is a fix
  switch   (MODE "set", the default) the settings without GLONASS
           (App.set_gnss_systems, as Menu > GNSS does): state, set, the GSV
           talkers of the next 6 s; then the nRF hard reset (the receiver back
           to its default): set again, read back
  page     the GNSS page pushed as a screen: draw time and heap per full draw
           and per header draw; SHOTS = True prints it and Menu > GNSS as
           "SHOT tag w h" plus base64 RGB565 "B ..." lines
  leave    MODE "set": the receiver is told to search every system behind the
           driver's back ($PAIR066,1,1,1,1,1,0), so the next boot finds a set
           that differs from the settings and must send it again (see the
           console log: "gnss: systems GPS+Galileo+BeiDou+QZSS: ok")
           MODE "restore": the settings set back to ORIG (the mask printed by
           the first run) and read back

Then "DONE"; tools/repl_run.py resets the device. MODE "set" changes
settings.json (gnss_glonass false) until MODE "restore" runs.
"""

import gc
import json
import time

try:
    MODE  # noqa: F821 - set by the runner
except NameError:
    MODE = "set"
try:
    ORIG  # noqa: F821
except NameError:
    ORIG = None
try:
    SHOTS  # noqa: F821
except NameError:
    SHOTS = False

TALKERS = {}


def _out(d):
    print("R " + json.dumps(d))


def _shot(app, tag):
    if not SHOTS:
        return
    import binascii
    sf = app.hal.display.surface
    b = sf.buffer()
    print("SHOT %s %d %d" % (tag, sf.width, sf.height))
    i = 0
    while i < len(b):
        print("B " + binascii.b2a_base64(b[i:i + 3000]).decode().strip())
        i += 3000
    print("SHOTEND")


def _count_feed(g):
    orig = g.feed

    def feed(data):
        k = data.find(b"GSV,")
        while k >= 2:
            t = bytes(data[k - 2:k]).decode()
            TALKERS[t] = TALKERS.get(t, 0) + 1
            k = data.find(b"GSV,", k + 4)
        return orig(data)
    g.feed = feed


async def _until(f, ms):
    import asyncio
    t0 = time.ticks_ms()
    while not f():
        if time.ticks_diff(time.ticks_ms(), t0) > ms:
            return None
        await asyncio.sleep_ms(200)
    return time.ticks_diff(time.ticks_ms(), t0)


def _state(g):
    from c706.devices import gnss as G
    return {"state": g.systems_state, "result": g.systems_result,
            "set": G.systems_text(g.systems, "+"), "want": G.systems_text(g.systems_want, "+"),
            "restarts": g.systems_restarts}


async def _talkers(g, s):
    import asyncio
    TALKERS.clear()
    for _ in range(s):
        g.want_sky()
        await asyncio.sleep_ms(1000)
    return dict(TALKERS)


async def _driver(app):
    import asyncio
    from c706 import config
    from c706.devices import gnss as G
    g = app.gnss
    try:
        _count_feed(g)
        ms = await _until(lambda: g.systems_state not in (None, "pending"), 90000)
        await _until(lambda: g.gst_rate is not None or g.gst_result is not None, 10000)
        await _until(lambda: g.fix_type != G.FIX_NONE and g.gst_fresh(), 60000)
        d = _state(g)
        d.update({"case": "boot", "ms": ms, "mode": MODE,
                  "settings_mask": config.gnss_mask(app.settings.get),
                  "gst_rate": g.gst_rate, "gst_result": g.gst_result, "fix": g.fix_type,
                  "acc_method": g.acc_method, "acc_m": g.est_acc,
                  "gst": [g.gst_smaj, g.gst_smin, g.gst_orient, g.gst_lat, g.gst_lon],
                  "hdop": g.hdop, "ttff_s": g.ttff_s, "sats": g.sats_used(),
                  "view": g.sats_view})
        _out(d)
        if MODE == "set":
            want = (1 << G.SYS_GPS) | (1 << G.SYS_GALILEO) | (1 << G.SYS_BEIDOU) | \
                (1 << G.SYS_QZSS)
            app.set_gnss_systems(want)
            ms = await _until(lambda: g.systems_state != "pending", 40000)
            d = _state(g)
            d.update({"case": "switch", "ms": ms, "talkers": await _talkers(g, 6),
                      "settings_mask": config.gnss_mask(app.settings.get)})
            _out(d)
            g.hard_reset()
            ms = await _until(lambda: g.systems_state != "pending", 90000)
            d = _state(g)
            d.update({"case": "hard_reset", "ms": ms, "gst_rate": g.gst_rate,
                      "talkers": await _talkers(g, 6)})
            _out(d)
        # the page, pushed as a screen over the current page
        from c706.ui.pages.gnss import GnssPage
        await _until(lambda: g.fix_type != G.FIX_NONE, 60000)
        p = GnssPage(app, {"type": "gnss"}, len(app.pages))
        app.push(p)
        await asyncio.sleep_ms(2500)
        v = p.view
        surf = app.hal.display.surface
        full = []
        heap = []
        for _ in range(5):
            gc.collect()
            a0 = gc.mem_alloc()
            t = time.ticks_us()
            v.invalidate()
            v.poll()
            v.draw(surf)
            full.append(time.ticks_diff(time.ticks_us(), t))
            heap.append(gc.mem_alloc() - a0)
            await asyncio.sleep_ms(300)
        t = time.ticks_us()
        v.head_only = True
        v.draw(surf)
        head = time.ticks_diff(time.ticks_us(), t)
        p.full = True
        await asyncio.sleep_ms(1500)
        _shot(app, "gnss_page")
        _out({"case": "page", "draw_us": full, "draw_heap": heap, "head_us": head,
              "text": v.text, "acc": v.acc_texts(g), "head": v.head_texts(g)})
        app.pop()
        from c706.ui.gnss_menu import gnss_menu
        app.push(gnss_menu(app))
        await asyncio.sleep_ms(2000)
        _shot(app, "gnss_menu")
        app.pop()
        if MODE == "set":
            # behind the driver's back: the next boot finds another set
            r = await g.command("PAIR066,1,1,1,1,1,0")
            await asyncio.sleep_ms(4000)
            have = await g.query_systems()
            _out({"case": "leave", "settings_mask": config.gnss_mask(app.settings.get),
                  "result": r, "receiver": G.systems_text(have, "+"),
                  "driver_state": g.systems_state})
        else:
            orig = ORIG if ORIG is not None else G.SEARCH_ALL
            app.set_gnss_systems(orig)
            ms = await _until(lambda: g.systems_state != "pending", 40000)
            d = _state(g)
            d.update({"case": "restore", "ms": ms, "settings_mask": config.gnss_mask(app.settings.get),
                      "talkers": await _talkers(g, 6)})
            _out(d)
    except Exception as e:  # noqa: BLE001 - a check: say what broke
        import sys
        sys.print_exception(e)
        _out({"case": "error", "msg": repr(e)})
    print("DONE")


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


_patch()
import c706.main as _m  # noqa: E402
_m.device_main()
