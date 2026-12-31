# SPDX-License-Identifier: GPL-3.0-or-later
"""First-power-on self-test, capture modes and the crash log
(docs/design/diag.md, docs/hardware/bring-up.md).

On the C706, from the REPL:

    import c706.diag
    c706.diag.run()                      # all steps, asks on screen (A = yes, B = no)
    c706.diag.run(steps=("nrf", "gnss"))
    c706.diag.run(interactive=False)     # no questions; visual checks stay unconfirmed
    c706.diag.capture("nrf", 120)        # raw nRF traffic for 120 s
    c706.diag.capture("ant", 300, types=(34, 11))
    c706.diag.capture("ble", 30, targets=("AXS",))
    c706.diag.request()                  # self-test on the next boot (needs the
                                         # c706_boot hook), then reset

In the simulator or tests: `await c706.diag.selftest(hal, ...)` and
`await c706.diag.acapture(hal, kind, ...)` on a running loop.

Options of run() / selftest():
    steps / skip        step names (STEP_NAMES) to run / leave out
    interactive         ask the owner (default True)
    answers             {question key: "yes" | "no"} answers given in advance
    host_utc            the host's UTC at the start (RTC offset check)
    usb_host            a computer is attached over USB (charging step)
    charge_cycle        ask to plug and unplug the charger (no computer attached)
    gnss_first_s, gnss_fix_s, ant_scan_s, ant_open, ant_open_s, ble_scan_s,
    emmc_test_mb, touch_s, keys_s, timeouts {step: s}, retry_hung (run a step
    that hung last time anyway)
The report goes to <root>/c706/diag/selftest-<stamp>.json and
last-selftest.json, and is printed as one line after "C706DIAG-REPORT ".
"""

import json

from c706 import compat

STEP_NAMES = ("system", "storage", "nrf", "panel", "lcd", "backlight", "touch", "keys", "gnss",
              "ant", "ble", "audio", "charging", "crashlog")


def _print(msg):
    print(msg)


def _device_hal(log):
    from c706.diag import devhal
    return devhal.build(log=log)


async def selftest(hal=None, log=_print, **opts):
    import asyncio
    from c706.diag import core, steps
    from c706.compat import ticks_diff
    own_hal = hal is None
    if own_hal:
        hal = _device_hal(log)
    report = {"v": 1, "kind": "c706-selftest", "facts": {}, "steps": [],
              "_order": [s[0] for s in steps.STEPS], "_t0": core.hal_ticks(hal)}
    report["stamp"] = core.stamp(getattr(hal, "clock", None))
    report["board"] = getattr(hal, "board", None)
    from c706 import VERSION
    report["fw"] = VERSION
    report["opts"] = core._jsonable(dict([(k, v) for k, v in opts.items() if k != "answers"]))
    if getattr(hal, "errors", None):
        report["hal_errors"] = dict(hal.errors)
    host = opts.get("host_utc")
    if host is not None and getattr(hal, "clock", None) is not None:
        report["host_utc"] = int(host)
    prev = core.read_progress(hal)
    hung = None
    if prev is not None and not prev.get("done", True):
        hung = prev.get("step")
        report["hung_last_run"] = hung
        log("%s previous run stopped inside step %r" % (core.MARK_STEP, hung))
    rig = core.Rig(hal, log=None)
    rig.start()
    screen = core.Screen(hal)
    prompter = core.Prompter(rig, screen, interactive=opts.get("interactive", True),
                             answers=opts.get("answers"),
                             timeout_s=opts.get("ask_timeout_s", 25),
                             stdin=opts.get("stdin", getattr(hal, "board", "") == "c706"),
                             log=log)
    ctx = core.Context(hal, rig, screen, prompter, opts, log, report)
    want = opts.get("steps")
    skip = opts.get("skip") or ()
    timeouts = opts.get("timeouts") or {}
    results = []
    try:
        for name, fn, limit, owner in steps.STEPS:
            if want is not None and name not in want:
                continue
            if name in skip:
                continue
            if name == hung and not opts.get("retry_hung"):
                r = core.Result(name, report)
                r.status = core.SKIP
                r.note("hung in the previous run; run again with retry_hung=True")
                results.append(r)
                log("%s %s skip (hung last run)" % (core.MARK_STEP, name))
                continue
            r = await core.run_step(ctx, name, fn, timeouts.get(name, limit))
            results.append(r)
            report["steps"].append(r.to_json())
            await asyncio.sleep(0)
    finally:
        rig.stop()
        b = getattr(hal, "ble", None)
        if b is not None:
            try:
                b.stop()
                b.active(False)
            except (OSError, AttributeError):
                pass
    report["steps"] = [r.to_json() for r in results]
    report["asked"] = [[k, q, a] for k, q, a in prompter.asked]
    counts = {}
    for r in results:
        counts[r.status] = counts.get(r.status, 0) + 1
    report["counts"] = counts
    report["ms"] = ticks_diff(core.hal_ticks(hal), report["_t0"])
    del report["_order"]
    del report["_t0"]
    path = core.save_report(hal, report, log)
    report["path"] = path
    core.write_progress(hal, {"done": True, "report": path})
    _summary_screen(screen, results)
    log("%s %s" % (core.MARK_REPORT, json.dumps(report)))
    log("self-test: %s; report %s" % (", ".join(["%s %d" % (k, counts[k]) for k in sorted(counts)]),
                                      path or "not saved (no eMMC)"))
    return report


def _summary_screen(screen, results):
    if screen is None or not screen.ok:
        return
    try:
        cols = {"pass": 0x07E0, "warn": 0xFFE0, "skip": 0x8410, "unconfirmed": 0xFD20}
        s = screen.s
        s.fill(0x0000)
        f = screen.font("ui18")
        y = 8
        s.text(f, "Self-test", 8, y, 0xFFFF)
        y += f.height + 4
        for r in results:
            s.text(f, r.name, 8, y, 0xFFFF)
            s.text(f, r.status, 180, y, cols.get(r.status, 0xF800))
            y += f.height
        screen.flush()
    except Exception:
        pass


def run(hal=None, **opts):
    """Blocking self-test for the REPL / boot option; returns the report."""
    import asyncio
    return asyncio.run(selftest(hal, **opts))


async def acapture(hal, kind, seconds=60, cap=None, log=_print, **opts):
    from c706.diag import captures as C
    if hal is None:
        hal = _device_hal(log)
    return await C.acapture(hal, kind, seconds, cap, log, **opts)


def capture(kind, seconds=60, hal=None, cap=None, **opts):
    """Blocking capture for the REPL; see c706.diag.captures for the kinds."""
    import asyncio
    return asyncio.run(acapture(hal, kind, seconds, cap, **opts))


def request():
    """Run the self-test on the next boot (needs c706_boot.request_diag, see
    docs/design/diag.md "Hook points"), then reset. False without the hook."""
    try:
        import c706_boot
    except ImportError:
        return False
    fn = getattr(c706_boot, "request_diag", None)
    if fn is None:
        return False
    fn()
    import machine
    machine.reset()
    return True


def files(root="/sd"):
    """[(path, size)] of everything the self-test, captures and crash log wrote."""
    from c706.diag import core
    out = []
    for sub in (core.REPORT_DIR, core.CAP_DIR, "c706/logs"):
        d = compat.join(root, sub)
        for n in compat.listdir(d):
            p = compat.join(d, n)
            if compat.isdir(p):
                continue
            out.append((p, compat.file_size(p)))
    return out
