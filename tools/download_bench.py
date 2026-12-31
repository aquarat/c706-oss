# SPDX-License-Identifier: GPL-3.0-or-later
"""Download speed on the C706 over the joined Wi-Fi network, one variable at
a time (docs/design/map-install.md, "Speed on a real network"; decisions
261230-204700-167 to 261230-204900-169).

    P="NOW=$(date +%s); SECS=20; CASES=['min','min_file_al']"
    python tools/repl_run.py /dev/cu.usbmodem1101 tools/download_bench.py --idle 60 --prefix "$P"
    P="NOW=$(date +%s); MODE='app'; CASES=['job','asis_al','noadv_al']"
    python tools/repl_run.py /dev/cu.usbmodem1101 tools/download_bench.py --idle 90 --prefix "$P"

It joins the network saved on the device (c706.wifi.station, the NVS blob)
and fetches the first bytes of a pack from the firmware's catalogue host
with the firmware's own client, for SECS seconds per case. Network names,
passwords and addresses are never printed: a scan is reported as signal and
channel only. Nothing stays on the eMMC: the bench file
c706/maps/_bench.tmp is removed after each case, and the real job
(case "job") is cancelled, which deletes its partial file; "parts" in the
output lists what is left (it must be empty).

Prefix variables:

    NOW     UTC seconds for the TLS clock (a clean REPL has none)
    MODE    "repl" (default: no app, Bluetooth off until a case starts it),
            "app" (the real app with a driver task, Bluetooth as the app has it),
            "emmc" (no network: writes at aligned and unaligned file offsets)
    SECS    seconds per case (default 25)
    CASES   list of case names (below)
    JOIN    "first": forget the scan's strongest access point, so the driver
            joins the first one it hears (the firmware before decision 167)

Cases in the REPL: min, none, max (the station's power save; "none" only
with Bluetooth off: the IDF aborts otherwise), min_file_al / none_file
(write to the eMMC and hash, in whole buffers / as the reads come),
none_file_agg32 and none_agg32 (a 32 KB buffer), ble_idle, ble_adv,
ble_scan10, ble_scan50, ble_scan100, ble_off.

Cases in the app: job (the installer's own job on a pack that is not
installed, started through the confirm screen and cancelled after SECS + 10
s, with the time inside App.frame() and App.poll_touch()), resume ("Finish
later" after 15 s, "Resume download", then cancel), asis /
asis_nosink / asis_al (the bench loop with Bluetooth as it is), scan10,
scan100 (a passive scan beside it), noscan (the central's scan paused),
noadv / noadv_al (advertising stopped), bleoff / bleoff_al (the controller
off), bleoff_none, wait60.

Output: "R {json}" lines. step "iv" is one 5 s interval: kbs, reads, none
(reads that found a TLS record incomplete), sz (reads by size, upper edges
SIZES), gap (time between reads, upper edges GAPS in ms), maxgap, and the
milliseconds spent waiting for the socket (wait_ms), in its read (sock_ms),
in the file write (wr_ms) and the hash (hash_ms), frames drawn, rssi. step
"case" sums a case up; "head" has the signal, channel and Bluetooth state
when it began. The runner resets the device at the end.
"""

import sys

if sys.implementation.name != "micropython":
    print(__doc__)
    sys.exit(0)

import gc  # noqa: E402
import json  # noqa: E402
import time  # noqa: E402
import asyncio  # noqa: E402
from asyncio import core  # noqa: E402

try:
    NOW  # noqa: F821
except NameError:
    NOW = None
try:
    SECS  # noqa: F821
except NameError:
    SECS = 25
try:
    CASES  # noqa: F821
except NameError:
    CASES = None
try:
    FIRST = JOIN == "first"     # noqa: F821
except NameError:
    FIRST = False
try:
    MODE  # noqa: F821
except NameError:
    MODE = "repl"

URL = "https://c706-packs.aquarat.co.uk/za-2026-12-29.c7m"
LIMIT = 96 << 20
PATH = "/sd/c706/maps/_bench.tmp"
GAPS = (2, 5, 12, 25, 50, 110, 250, 600, 1500)          # ms, upper edges
SIZES = (256, 1024, 1500, 3000, 4500, 8192, 16384)      # bytes, upper edges


def R(step, **kw):
    kw["step"] = step
    print("R " + json.dumps(kw))


def heap():
    try:
        import c7rt
        return list(c7rt.heap())
    except (ImportError, AttributeError):
        return None


def _wait_rd(s):
    yield core._io_queue.queue_read(s)


def _bucket(edges, v):
    i = 0
    for e in edges:
        if v <= e:
            return i
        i += 1
    return i


class Ctx:
    sta = None
    frames = None       # callable -> frames drawn (the app)
    info = None         # callable -> dict of radio state


def wifi_info():
    sta = Ctx.sta
    d = {}
    try:
        d["rssi"] = sta.status("rssi")
    except Exception as e:      # noqa: BLE001
        d["rssi"] = repr(e)
    for k in ("channel", "pm", "protocol", "txpower"):
        try:
            d[k] = sta.config(k)
        except Exception as e:      # noqa: BLE001
            d[k] = repr(e)
    return d


async def fetch(label, secs=None, bufn=8192, sink=None, hashing=False, limit=LIMIT, agg=False,
                align=False):
    """One timed download. sink: None | "file". agg: fill the buffer before
    it is written (several reads per write)."""
    from c706.wifi import client
    from c706.maps import install
    import hashlib
    import os
    secs = secs or SECS
    gc.collect()
    buf = install._buffer(bufn)
    mv = memoryview(buf)
    prog = client.Progress()
    h0 = heap()
    t0 = time.ticks_ms()
    try:
        resp = await client.supervised(
            client.get(URL, {"Range": "bytes=0-%d" % (limit - 1)}, prog=prog, secure_only=True),
            prog, 20000)
    except Exception as e:      # noqa: BLE001
        R("fetch_failed", label=label, err=repr(e), ms=time.ticks_diff(time.ticks_ms(), t0))
        return None
    hd = resp.headers
    R("head", label=label, status=resp.status, ms=time.ticks_diff(time.ticks_ms(), t0),
      length=resp.length, colo=(hd.get("cf-ray", "")[-3:]), wifi=wifi_info(),
      radio=Ctx.info() if Ctx.info else None, heap_before=h0, heap=heap())
    if resp.status != 206:
        resp.close()
        return None
    c = resp._c
    s = c.r.s
    f = open(PATH, "wb") if sink == "file" else None
    hs = hashlib.sha256() if hashing else None
    us = time.ticks_us
    tdiff = time.ticks_diff
    total = 0
    t_start = us()
    t_iv = t_start
    t_last = t_start
    iv = None
    low = heap()
    fr0 = Ctx.frames() if Ctx.frames else 0
    fill = 0

    def new_iv():
        return {"b": 0, "n": 0, "none": 0, "sz": [0] * (len(SIZES) + 1),
                "gap": [0] * (len(GAPS) + 1), "maxgap": 0, "wait": 0, "sock": 0, "wr": 0,
                "hash": 0}
    iv = new_iv()
    rows = []
    try:
        while True:
            ta = us()
            if c.pre:
                n = await resp.readinto(mv[fill:])
                tb = tc = us()
            else:
                await _wait_rd(s)
                tb = us()
                n = s.readinto(mv[fill:])
                tc = us()
            iv["wait"] += tdiff(tb, ta)
            iv["sock"] += tdiff(tc, tb)
            if n is None:
                iv["none"] += 1
                continue
            if n == 0:
                break
            iv["n"] += 1
            iv["b"] += n
            total += n
            iv["sz"][_bucket(SIZES, n)] += 1
            g = tdiff(tc, t_last) // 1000
            t_last = tc
            iv["gap"][_bucket(GAPS, g)] += 1
            if g > iv["maxgap"]:
                iv["maxgap"] = g
            fill += n
            if align:
                if fill >= bufn:
                    if f is not None:
                        f.write(mv)
                    td = us()
                    iv["wr"] += tdiff(td, tc)
                    if hs is not None:
                        hs.update(mv)
                        iv["hash"] += tdiff(us(), td)
                    fill = 0
            elif not agg or fill >= bufn - 2048 or fill >= bufn:
                chunk = mv[:fill]
                if f is not None:
                    f.write(chunk)
                td = us()
                iv["wr"] += tdiff(td, tc)
                if hs is not None:
                    hs.update(chunk)
                    iv["hash"] += tdiff(us(), td)
                fill = 0
            prog.note(n)
            now = us()
            el = tdiff(now, t_iv)
            if el >= 5000000:
                hp = heap()
                if hp and low:
                    for i in range(len(hp)):
                        if hp[i] < low[i]:
                            low[i] = hp[i]
                fr = Ctx.frames() if Ctx.frames else 0
                row = {"ms": el // 1000, "kbs": iv["b"] * 1000 // (el // 1000) // 1024,
                       "reads": iv["n"], "none": iv["none"], "sz": iv["sz"], "gap": iv["gap"],
                       "maxgap": iv["maxgap"], "wait_ms": iv["wait"] // 1000,
                       "sock_ms": iv["sock"] // 1000, "wr_ms": iv["wr"] // 1000,
                       "hash_ms": iv["hash"] // 1000, "frames": fr - fr0}
                try:
                    row["rssi"] = Ctx.sta.status("rssi")
                except Exception:       # noqa: BLE001
                    pass
                fr0 = fr
                rows.append(row["kbs"])
                R("iv", label=label, **row)
                iv = new_iv()
                t_iv = now
            if tdiff(now, t_start) >= secs * 1000000 or total >= limit:
                break
    except Exception as e:      # noqa: BLE001
        R("fetch_error", label=label, err=repr(e))
        sys.print_exception(e)
    finally:
        resp.close()
        if f is not None:
            f.close()
            try:
                os.remove(PATH)
            except OSError:
                pass
        mv = None
        if hasattr(buf, "deinit"):
            buf.deinit()
    el = tdiff(us(), t_start) // 1000
    kbs = total * 1000 // el // 1024 if el else 0
    R("case", label=label, bytes=total, ms=el, kbs=kbs, per5s=rows, heap_low=low, heap_after=heap(),
      bufn=bufn, sink=sink, hashing=hashing, agg=agg)
    await asyncio.sleep_ms(500)
    return kbs


class _App:
    pass


async def join():
    """Join the saved network (names never printed)."""
    from c706.hal.net import WlanAp
    from c706.wifi.station import Station
    a = _App()
    a.hal = _App()
    a.hal.net = WlanAp()
    a.hotspot = None
    st = Station(a)
    t0 = time.ticks_ms()
    if FIRST:
        _join_first(a.hal.net)
    ok = await st.auto_connect()
    R("aps_of_saved_rssi_ch", aps=_saved_aps(a.hal.net, st))
    R("join", ok=ok, state=st.state, saved=len(st.saved.nets), in_range=len(st.found),
      ms=time.ticks_diff(time.ticks_ms(), t0), error=st.error, heap=heap())
    if NOW is not None:
        a.hal.net.set_clock(NOW)
    Ctx.sta = a.hal.net._sta
    from c706.wifi import client
    client.set_trust_group(st.saved.root)
    return ok, st


def set_pm(v):
    import network
    sta = Ctx.sta
    sta.config(pm={"none": network.WLAN.PM_NONE, "min": network.WLAN.PM_PERFORMANCE,
                   "max": network.WLAN.PM_POWERSAVE}[v])
    R("pm", want=v, now=sta.config("pm"))


BLE = [None]


def ble(on=True):
    import bluetooth
    b = BLE[0]
    if b is None:
        b = bluetooth.BLE()
        BLE[0] = b
    b.active(on)
    if on:
        b.irq(lambda ev, data: None)
    R("ble", active=b.active(), heap=heap())
    return b


async def repl_cases():
    cases = CASES or ["min", "none", "none_file", "ble_idle", "ble_adv", "ble_scan10",
                      "ble_scan50", "ble_scan100"]
    for cs in cases:
        if cs == "min":
            set_pm("min")
            await fetch("repl pm=min ble=off")
        elif cs == "none":
            set_pm("none")
            await fetch("repl pm=none ble=off")
        elif cs == "min_file_al":
            set_pm("min")
            await fetch("repl pm=min ble=off file+sha aligned", sink="file", hashing=True,
                        align=True)
        elif cs == "none_file":
            await fetch("repl pm=none ble=off file+sha", sink="file", hashing=True)
        elif cs == "none_file_agg32":
            await fetch("repl pm=none ble=off file+sha agg 32K", bufn=32768, sink="file",
                        hashing=True, agg=True)
        elif cs == "none_agg32":
            await fetch("repl pm=none ble=off agg 32K", bufn=32768, agg=True)
        elif cs == "max":
            set_pm("max")
            await fetch("repl pm=max ble=off")
        elif cs == "ble_idle":
            set_pm("min")           # required before Bluetooth starts
            ble(True)
            await asyncio.sleep_ms(500)
            await fetch("repl pm=min ble=on idle")
        elif cs == "ble_adv":
            b = ble(True)
            b.gap_advertise(100000, b"\x02\x01\x06\x05\x09C706")
            await fetch("repl pm=min ble=adv 100ms")
            b.gap_advertise(None)
        elif cs == "ble_scan10":
            b = ble(True)
            b.gap_scan(0, 300000, 30000, False)
            await fetch("repl pm=min ble=scan 10%")
            b.gap_scan(None)
        elif cs == "ble_scan50":
            b = ble(True)
            b.gap_scan(0, 100000, 50000, False)
            await fetch("repl pm=min ble=scan 50%")
            b.gap_scan(None)
        elif cs == "ble_scan100":
            b = ble(True)
            b.gap_scan(0, 100000, 100000, False)
            await fetch("repl pm=min ble=scan 100%")
            b.gap_scan(None)
        elif cs == "ble_off":
            ble(False)
            await asyncio.sleep_ms(500)
            await fetch("repl pm=min ble=off again")


async def repl_main():
    try:
        from c706.hal.device import mount_storage
        mount_storage()
    except Exception as e:      # noqa: BLE001
        print("mount", e)
    R("boot", heap=heap())
    ok, st = await join()
    if ok:
        R("wifi", **wifi_info())
        try:
            await repl_cases()
        except Exception as e:      # noqa: BLE001
            sys.print_exception(e)
    try:
        import os
        os.remove(PATH)
    except OSError:
        pass
    st.stop()
    print("DONE")


# ---- eMMC writes at aligned and unaligned file offsets -----------------------------------------


def emmc_main():
    import os
    from c706.hal.device import mount_storage
    from c706.maps import install
    mount_storage()

    def run(label, lead, n=256, size=8192, sync_every=0):
        buf = install._buffer(size)
        mv = memoryview(buf)
        for i in range(0, size, 256):
            mv[i] = i & 255
        f = open(PATH, "wb")
        if lead:
            f.write(b"x" * lead)
        t0 = time.ticks_us()
        mx = 0
        for i in range(n):
            t = time.ticks_us()
            f.write(mv)
            d = time.ticks_diff(time.ticks_us(), t)
            if d > mx:
                mx = d
            if sync_every and (i + 1) % sync_every == 0:
                f.flush()
        dt = time.ticks_diff(time.ticks_us(), t0)
        f.close()
        os.remove(PATH)
        if hasattr(buf, "deinit"):
            buf.deinit()
        R("emmc", label=label, lead=lead, kb_s=n * size * 1000 // (dt // 1000) // 1024,
          ms_per_write=dt // n / 1000, max_ms=mx / 1000)
    run("8 KB writes from offset 0", 0)
    run("file offset 1", 1)
    run("file offset 2", 2)
    run("file offset 4", 4)
    run("file offset 100", 100)
    run("file offset 512", 512)
    run("offset 0 again", 0)
    run("offset 0, a sync every 1 MB", 0, sync_every=128)
    run("32 KB writes from offset 0", 0, n=64, size=32768)
    print("DONE")


if MODE == "repl":
    asyncio.run(repl_main())
elif MODE == "emmc":
    emmc_main()


# ---- in the running app ---------------------------------------------------------------

S = {"fails": 0, "errors": 0}


def ble_state(app):
    d = {}
    try:
        c = app.hal.ble
        d["active"] = c.is_active
        d["scanning"] = c.scanning
        d["scan"] = c._scan_args
        d["owners"] = c.scan_owners()
        d["links"] = [x.role for x in c.conns.values()]
        from c706.ble import peripheral
        per = peripheral._inst
        d["adv_us"] = per.adv[0] if per is not None and per.adv else None
        ph = getattr(app, "phone", None)
        d["phone"] = ph.state() if ph is not None else None
    except Exception as e:      # noqa: BLE001
        d["err"] = repr(e)
    return d


def _join_first(net):
    """The join as it was before decision 167: the driver takes the first
    access point it hears with the name. The scan's strongest is forgotten
    after every scan."""
    orig = net.sta_scan

    def sta_scan():
        rows = orig()
        net._aps = {}
        return rows
    net.sta_scan = sta_scan


def _saved_aps(net, st):
    """[(rssi, channel)] of every access point in range that carries a saved
    network's name, strongest first; never a name or an address."""
    out = []
    try:
        names = st.saved.names()
        for r in net._sta.scan():
            try:
                nm = bytes(r[0]).decode()
            except (UnicodeError, ValueError):
                continue
            if nm in names:
                out.append((r[3], r[2]))
    except Exception as e:      # noqa: BLE001
        return repr(e)
    out.sort(key=lambda t: -t[0])
    return out


def _parts(root):
    import os
    out = []
    try:
        for n in os.listdir(root + "/c706/maps"):
            if n.endswith(".part") or n.endswith(".state") or n in ("queue.json", "_bench.tmp"):
                out.append(n)
    except OSError as e:
        out.append(repr(e))
    return out


async def _real_job(app, ins, cat, label, secs):
    """The installer's own job on a pack that is not installed, started the
    way the screens start it, cancelled after secs."""
    eid = None
    for e in ins.entries:
        if e.id == "za":
            eid = e.id
    if eid is None:
        R("job_skip", why="no za entry")
        return
    ins.selected = []
    ins.toggle(eid)
    cat._continue()
    await asyncio.sleep_ms(600)
    conf = app.top()
    R("confirm", label=label, screen=type(conf).__name__, refusal=getattr(conf, "refusal", None))
    conf.start()
    await asyncio.sleep_ms(300)
    scr = app.top()
    job = ins.job
    if job is None:
        R("job_none", screen=type(scr).__name__)
        return
    t0 = time.ticks_ms()
    last = 0
    fr = app.frames
    rows = []
    low = heap()
    prof = {"frame": 0, "touch": 0, "gc": 0}
    o_frame = app.frame
    o_touch = app.poll_touch

    def frame(now=None):
        t = time.ticks_us()
        o_frame(now)
        prof["frame"] += time.ticks_diff(time.ticks_us(), t)

    def poll_touch(now):
        t = time.ticks_us()
        o_touch(now)
        prof["touch"] += time.ticks_diff(time.ticks_us(), t)
    app.frame = frame
    app.poll_touch = poll_touch
    while time.ticks_diff(time.ticks_ms(), t0) < secs * 1000 and job.state == "running":
        await asyncio.sleep_ms(5000)
        R("prof", frame_ms=prof["frame"] // 1000, touch_ms=prof["touch"] // 1000,
          gc_free=gc.mem_free(), gc_alloc=gc.mem_alloc())
        prof["frame"] = 0
        prof["touch"] = 0
        hp = heap()
        for i in range(len(hp)):
            if hp[i] < low[i]:
                low[i] = hp[i]
        nb = job.net_bytes
        rows.append((nb - last) // 5 // 1024)
        R("job_iv", label=label, kbs=(nb - last) // 5 // 1024, shown_kbs=job.speed // 1024,
          phase=job.phase, frames=app.frames - fr, rssi=Ctx.sta.status("rssi"), heap=hp,
          ble=ble_state(app), note=job.note, retries=job.retries)
        last = nb
        fr = app.frames
    ms = time.ticks_diff(time.ticks_ms(), t0)
    nb = job.net_bytes
    R("job", label=label, bytes=nb, ms=ms, kbs=nb * 1000 // ms // 1024, per5s=rows, heap_low=low,
      state=job.state, reason=job.reason, parts_during=_parts(app.root))
    scr.cancel()
    t1 = time.ticks_ms()
    while job.state == "running" and time.ticks_diff(time.ticks_ms(), t1) < 15000:
        await asyncio.sleep_ms(100)
    await asyncio.sleep_ms(1500)
    R("job_cancelled", label=label, state=job.state, ms=time.ticks_diff(time.ticks_ms(), t1),
      parts_after=_parts(app.root), top=type(app.top()).__name__)
    ins.selected = []


async def _later_resume(app, ins, cat, secs):
    """"Finish later" during the job, then "Resume download": the partial
    file keeps every byte received, the resume starts there (the part is
    hashed again first), and a cancel at the end deletes it."""
    import os
    part = app.root + "/c706/maps/za.c7m.part"
    ins.selected = []
    ins.toggle("za")
    cat._continue()
    await asyncio.sleep_ms(600)
    app.top().start()
    await asyncio.sleep_ms(300)
    scr = app.top()
    job = ins.job
    if job is None:
        R("resume_skip", screen=type(scr).__name__)
        return
    t0 = time.ticks_ms()
    while time.ticks_diff(time.ticks_ms(), t0) < secs * 1000 and job.state == "running":
        await asyncio.sleep_ms(200)
    got = job.net_bytes
    scr.later()
    t1 = time.ticks_ms()
    while job.state == "running" and time.ticks_diff(time.ticks_ms(), t1) < 15000:
        await asyncio.sleep_ms(50)
    await asyncio.sleep_ms(1500)
    try:
        size = os.stat(part)[6]
    except OSError:
        size = None
    R("later", state=job.state, reason=job.reason, received=job.net_bytes, at_later=got,
      part_bytes=size, ms=time.ticks_diff(time.ticks_ms(), t1), parts=_parts(app.root),
      queued=ins.queued(), top=type(app.top()).__name__)
    # Menu > Maps > Resume download
    n = ins.select_queued()
    cat._continue()
    await asyncio.sleep_ms(600)
    app.top().start()
    await asyncio.sleep_ms(300)
    scr = app.top()
    job = ins.job
    if job is None:
        R("resume_none", selected=n, screen=type(scr).__name__)
        return
    t0 = time.ticks_ms()
    phases = []
    first = None
    while time.ticks_diff(time.ticks_ms(), t0) < (secs + 10) * 1000 and job.state == "running":
        if not phases or phases[-1] != job.phase:
            phases.append(job.phase)
        if first is None and job.phase == "downloading":
            first = (time.ticks_diff(time.ticks_ms(), t0), job.items[0].done - job.net_bytes)
        await asyncio.sleep_ms(100)
    ms = time.ticks_diff(time.ticks_ms(), t0)
    R("resume", selected=n, state=job.state, phases=phases, rehashed=job.rehashed,
      downloading_after_ms=first[0] if first else None, resumed_at=first[1] if first else None,
      received=job.net_bytes, ms=ms, retries=job.retries, note=job.note)
    scr.cancel()
    t1 = time.ticks_ms()
    while job.state == "running" and time.ticks_diff(time.ticks_ms(), t1) < 15000:
        await asyncio.sleep_ms(100)
    await asyncio.sleep_ms(1500)
    R("resume_cancelled", state=job.state, parts_after=_parts(app.root),
      top=type(app.top()).__name__)
    ins.selected = []


async def _app_cases(app):
    from c706.ui import map_install as M
    from c706.maps import install
    from c706 import input as I
    cases = CASES or ["job", "asis"]
    Ctx.frames = lambda: app.frames
    Ctx.info = lambda: ble_state(app)
    R("idle", heap=heap(), frames=app.frames, ble=ble_state(app), parts=_parts(app.root))
    if FIRST:
        _join_first(app.hal.net)
    app.open_menu()
    m = app.top()
    labels = [it.label for it in m.items]
    m.sel = labels.index("Maps")
    app.handle((I.EV_KEY, I.KEY_C, I.CLICK))
    await asyncio.sleep_ms(600)
    ins = install.installer(app)
    t0 = time.ticks_ms()
    M.open_install(app)
    cat = app.top()
    while ins.state in ("idle", "wifi", "catalog") and time.ticks_diff(time.ticks_ms(), t0) < 40000:
        await asyncio.sleep_ms(100)
    Ctx.sta = app.hal.net._sta
    R("ready", state=ins.state, error=ins.error, ms=time.ticks_diff(time.ticks_ms(), t0),
      entries=[(e.id, e.state) for e in ins.entries] if ins.entries else None,
      wifi=wifi_info() if ins.state == "ready" else None, heap=heap(), ble=ble_state(app),
      first=FIRST, aps=_saved_aps(app.hal.net, ins.station) if ins.state == "ready" else None)
    if ins.state != "ready":
        return
    c = app.hal.ble
    from c706.ble import peripheral
    per = peripheral._inst
    for cs in cases:
        if cs == "job":
            await _real_job(app, ins, cat, "app job" + (" first access point" if FIRST else ""),
                            SECS + 10)
        elif cs == "resume":
            await _later_resume(app, ins, cat, 15)
        elif cs == "asis":
            await fetch("app ble=as-is file+sha", sink="file", hashing=True)
        elif cs == "asis_nosink":
            await fetch("app ble=as-is")
        elif cs == "noscan":
            c._paused += 1
            c._apply_scan()
            await asyncio.sleep_ms(300)
            await fetch("app ble=scan paused file+sha", sink="file", hashing=True)
        elif cs == "noadv":
            if per is not None:
                per.stop_advertising()
                per.advertise = lambda *a: True
            await asyncio.sleep_ms(300)
            await fetch("app ble=scan paused, no advertising file+sha", sink="file", hashing=True)
        elif cs == "scan10":
            c.scan_start("bench", lambda a: None, active=False, fast=False)
            await asyncio.sleep_ms(300)
            await fetch("app ble=adv + scan 10% file+sha", sink="file", hashing=True, align=True)
            c.scan_stop("bench")
        elif cs == "scan100":
            c.scan_start("bench", lambda a: None, active=False, fast=(100000, 100000))
            await asyncio.sleep_ms(300)
            await fetch("app ble=adv + scan 100% file+sha", sink="file", hashing=True, align=True)
            c.scan_stop("bench")
        elif cs == "asis_al":
            await fetch("app ble=as-is file+sha aligned", sink="file", hashing=True, align=True)
        elif cs == "noadv_al":
            if per is not None:
                per.stop_advertising()
                per.advertise = lambda *a: True
            await asyncio.sleep_ms(300)
            await fetch("app ble=no advertising file+sha aligned", sink="file", hashing=True,
                        align=True)
        elif cs == "bleoff_al":
            try:
                c.active(False)
                c.active = lambda on=None: False
            except Exception as e:      # noqa: BLE001
                R("bleoff_err", e=repr(e))
            await asyncio.sleep_ms(500)
            await fetch("app ble=off file+sha aligned", sink="file", hashing=True, align=True)
        elif cs == "bleoff":
            try:
                c.active(False)
                c.active = lambda on=None: False
            except Exception as e:      # noqa: BLE001
                R("bleoff_err", e=repr(e))
            await asyncio.sleep_ms(500)
            await fetch("app ble=off file+sha", sink="file", hashing=True)
        elif cs == "bleoff_none":
            set_pm("none")
            await fetch("app ble=off pm=none file+sha", sink="file", hashing=True)
        elif cs == "wait60":
            await asyncio.sleep_ms(60000)
    R("after", heap=heap(), ble=ble_state(app), parts=_parts(app.root))


async def _driver(app):
    try:
        t0 = time.ticks_ms()
        while app.full_renders < 1 and time.ticks_diff(time.ticks_ms(), t0) < 20000:
            await asyncio.sleep_ms(20)
        try:
            settle = SETTLE     # noqa: F821
        except NameError:
            settle = 8000
        await asyncio.sleep_ms(settle)
        gc.collect()
        await _app_cases(app)
        app.close_menus()
        await asyncio.sleep_ms(1500)
        R("closed", heap=heap(), station=getattr(app.hal.net, "sta_active", None),
          parts=_parts(app.root), fails=S["fails"])
    except Exception as e:      # noqa: BLE001
        S["errors"] += 1
        sys.print_exception(e)
    finally:
        print("DONE")
        await asyncio.sleep_ms(500)
        import machine
        machine.reset()


def _patch():
    import c706.app as A
    orig_ui = A.App.ui_task

    async def ui_task(self):
        if not getattr(self, "_check", False):
            self._check = True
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


if MODE == "app":
    _patch()
    import c706.main as _m
    _m.device_main()
