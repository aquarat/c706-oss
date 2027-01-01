# SPDX-License-Identifier: GPL-3.0-or-later
"""The NMEA output trim and the receiver output check in the real app on the
C706 (decisions 261231-198 to -200, docs/design/gnss-view.md "Seen on the
C706").

    python tools/repl_run.py /dev/cu.usbmodem1101 tools/gnss_trim_check.py --idle 150 \
        [--prefix "MODE = 'compare'"]

Starts the app as c706_boot does (c706.main.device_main) and runs a driver
task next to it that prints one "R {json}" line per step:

  boot      settings (mask, migrated), systems state and set, trim, GSV and
            GST rates once the driver has configured the receiver
  census    for each GSV mode (nothing shown: off; the IN VIEW count: every
            5th; a sky view: every fix) 10 s of what the receiver sent:
            sentences per type, bytes and sentences per second, the parser's
            share of a core
  behind    the receiver changed behind the driver's back, one case each,
            and how long the output check took to put it right (the
            corrections counter, the log line, the census after):
              gll      $PAIR062,1,1 (GLL on)
              gsv      $PAIR062,3,1 (GSV every fix)
              reset    the nRF hard reset sent without telling the driver
                       (the receiver back to its defaults, every system)
              systems  $PAIR066,1,1,1,1,1,0 (every system; the receiver
                       restarts)

MODE "compare" (instead of the census and behind steps) measures, with the
output check off, 10 s of each of: the output before the trim (every system,
GLL, VTG, ZDA on, GSV every 5th fix), every system trimmed, the settings' set
trimmed, and the sky view (GSV every fix) with every system and with the
settings' set (satellites in view and tracked); then it puts the driver back
as it was. The settings file is not touched.

Then "DONE"; tools/repl_run.py resets the device.
"""

import gc
import json
import time

try:
    MODE  # noqa: F821 - set by the runner
except NameError:
    MODE = "check"

LOGS = []
COUNT = {}
BYTES = [0]


def _out(d):
    print("R " + json.dumps(d))


def _tap(g):
    orig = g.feed

    def feed(data):
        BYTES[0] += len(data)
        k = data.find(b"$")
        while k >= 0 and k + 6 <= len(data):
            t = bytes(data[k + 1:k + 6]).decode()
            if t[2:] == "GSV":
                t = t[:2] + "GSV"
            COUNT[t] = COUNT.get(t, 0) + 1
            k = data.find(b"$", k + 1)
        return orig(data)
    g.feed = feed
    olog = g.log

    def log(msg):
        LOGS.append((time.ticks_ms(), msg))
        if olog is not None:
            olog(msg)
    g.log = log


async def _census(g, s, poke=None):
    import asyncio
    if poke is not None:
        poke()
    await asyncio.sleep_ms(4000)              # the new rate takes
    COUNT.clear()
    BYTES[0] = 0
    b0 = g.busy_us
    t0 = time.ticks_ms()
    for _ in range(s):
        if poke is not None:
            poke()
        await asyncio.sleep_ms(1000)
    ms = time.ticks_diff(time.ticks_ms(), t0)
    n = sum(COUNT.values())
    return {"types": dict(sorted(COUNT.items())), "bytes_s": round(BYTES[0] * 1000 / ms),
            "sent_s": round(n * 1000 / ms, 1),
            "parser_pct": round((g.busy_us - b0) / (ms * 10), 2), "gsv_rate": g.gsv_rate}


async def _until(f, ms):
    import asyncio
    t0 = time.ticks_ms()
    while not f():
        if time.ticks_diff(time.ticks_ms(), t0) > ms:
            return None
        await asyncio.sleep_ms(200)
    return time.ticks_diff(time.ticks_ms(), t0)


def _settled(g):
    return (g.systems_state == "ok" and g.trimmed() and g.gsv_rate == g.gsv_rate_wanted()
            and g.gst_rate == 1)


async def _behind(g, case, send):
    import asyncio
    from c706.devices import gnss as G
    n0 = g.corrections
    l0 = len(LOGS)
    t0 = time.ticks_ms()
    send()
    ms = await _until(lambda: g.corrections > n0, 90000)
    settle = await _until(lambda: _settled(g), 60000)
    await asyncio.sleep_ms(2000)
    after = await _census(g, 6)
    _out({"case": "behind", "what": case, "corrected_ms": ms, "settled_ms": settle,
          "corrections": g.corrections - n0, "reason": g.guard_last,
          "log": [m for _, m in LOGS[l0:]], "systems": G.systems_text(g.systems, "+"),
          "after": after, "total_ms": time.ticks_diff(time.ticks_ms(), t0)})


async def _set(g, mask):
    g.request_systems(mask)
    await _until(lambda: g.systems_state not in ("pending",), 40000)
    await _until(lambda: g.fix_type != 0, 30000)


async def _compare(app, g):
    import asyncio
    from c706 import config
    from c706.devices import gnss as G
    own = config.gnss_mask(app.settings.get)
    g.guard = False
    try:
        cases = (("before trim, every system", G.SEARCH_ALL, False, None),
                 ("trimmed, every system", G.SEARCH_ALL, True, 0),
                 ("trimmed, settings' set", own, True, 0))
        for name, mask, trim, idle in cases:
            await _set(g, mask)
            g.trim = trim
            g.gsv_idle = idle
            g._forget_output()
            if not trim:
                for t in G.TRIM_TYPES:
                    await g.set_nmea_rate(t, 1)
            await asyncio.sleep_ms(3000)
            d = await _census(g, 10)
            d.update({"case": "compare", "what": name, "systems": G.systems_text(g.systems, "+"),
                      "fix": g.fix_type})
            _out(d)
        for name, mask in (("sky view, every system", G.SEARCH_ALL), ("sky view, settings' set", own)):
            await _set(g, mask)
            d = await _census(g, 10, g.want_sky)
            d.update({"case": "compare", "what": name, "systems": G.systems_text(g.systems, "+"),
                      "view": g.sats_view, "tracked": g.sky.count_tracked(),
                      "used": g.sats_used(), "hdop": g.hdop, "acc": g.est_acc})
            _out(d)
    finally:
        g.trim = True
        g.gsv_idle = 0
        g.guard = True
        g._forget_output()
        g.request_systems(own)
    await _until(lambda: _settled(g), 60000)
    _out({"case": "restored", "systems": G.systems_text(g.systems, "+"), "trim": dict(g.trim_rates),
          "gsv": g.gsv_rate, "gst": g.gst_rate, "corrections": g.corrections})


async def _driver(app):
    import asyncio
    from c706 import config
    from c706.devices import gnss as G
    from c706.devices import gnss_aid
    g = app.gnss
    try:
        _tap(g)
        ms = await _until(lambda: _settled(g), 120000)
        _out({"case": "boot", "ms": ms, "settings_mask": config.gnss_mask(app.settings.get),
              "settings": G.systems_text(config.gnss_mask(app.settings.get), "+"),
              "migrated": app.settings.migrated, "chosen": app.settings.get("gnss_chosen"),
              "state": g.systems_state, "systems": G.systems_text(g.systems, "+"),
              "trim": dict(g.trim_rates), "gsv": g.gsv_rate, "gst": g.gst_rate,
              "corrections": g.corrections, "log": [m for _, m in LOGS]})
        await _until(lambda: g.fix_type != G.FIX_NONE, 60000)
        if MODE == "compare":
            await _compare(app, g)
            print("DONE")
            return
        for mode, poke in (("nothing shown", None), ("in-view count", g.want_view),
                           ("sky view", g.want_sky), ("nothing shown again", None)):
            d = await _census(g, 10, poke)
            d.update({"case": "census", "mode": mode, "fix": g.fix_type})
            _out(d)
        w = g.uart.write
        await _behind(g, "gll", lambda: w(gnss_aid.pair_frame("PAIR062,1,1")))
        await asyncio.sleep_ms(3000)
        await _behind(g, "gsv", lambda: w(gnss_aid.pair_frame("PAIR062,3,1")))
        await asyncio.sleep_ms(3000)
        await _behind(g, "reset", lambda: g.power(2))
        await asyncio.sleep_ms(3000)
        await _behind(g, "systems", lambda: w(gnss_aid.pair_frame("PAIR066,1,1,1,1,1,0")))
        gc.collect()
        _out({"case": "end", "corrections": g.corrections, "capped": g.guard_capped,
              "systems": G.systems_text(g.systems, "+"), "trim": dict(g.trim_rates),
              "gsv": g.gsv_rate, "gst": g.gst_rate})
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
