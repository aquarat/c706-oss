# SPDX-License-Identifier: GPL-3.0-or-later
"""The self-test steps. Each is `async def step(ctx, r)`: it fills r.data,
records hardware facts with r.fact(key, value) and sets r's status. Steps
never raise on a missing part; they report it. Facts feed the summary
against docs/hardware/c706.md (tools/bringup_summary.py).
"""

import asyncio
import math

from c706 import compat
from c706.compat import ticks_diff
from c706.diag.core import ANT_PROFILES, FAIL, KEY_NAMES, SKIP, UNCONFIRMED, WARN

MB = 1024 * 1024


def _ticks(ctx):
    from c706.diag.core import hal_ticks
    return hal_ticks(ctx.hal)


def _device():
    import sys
    return sys.platform == "esp32"


def _answer(r, a, fact, what):
    """Map a prompt answer onto the step's status and a fact."""
    if a == "yes":
        r.fact(fact, True)
        return True
    if a == "no":
        r.fact(fact, False)
        r.set(FAIL, what + ": owner answered no")
        return False
    r.set(UNCONFIRMED, what + ": " + ("not asked" if a == "not_asked" else "no answer"))
    return None


# ---- system --------------------------------------------------------------------------


async def system(ctx, r):
    import sys
    from c706 import VERSION
    from c706.diag import crashlog
    d = r.data
    d["c706"] = VERSION
    impl = sys.implementation
    d["implementation"] = "%s %s" % (impl.name, ".".join([str(x) for x in impl.version[:3]]))
    r.fact("fw_version", VERSION)
    r.fact("python", d["implementation"])
    try:
        import os
        u = os.uname()
        d["machine"] = u.machine
        d["release"] = u.release
        d["version"] = u.version
        r.fact("uname_machine", u.machine)
    except AttributeError:
        d["machine"] = sys.platform
    cause, raw = crashlog.reset_cause()
    d["reset_cause"] = cause
    d["reset_raw"] = raw
    r.fact("reset_cause", cause)
    import gc
    gc.collect()
    try:
        gfree = gc.mem_free()
        galloc = gc.mem_alloc()
        d["gc_heap"] = gfree + galloc
        d["gc_free"] = gfree
    except AttributeError:
        d["gc_heap"] = None
    if not _device():
        r.note("host run: no flash, PSRAM or partitions to measure")
        r.fact("host", True)
        return
    import machine
    d["cpu_hz"] = machine.freq()
    r.fact("cpu_hz", d["cpu_hz"])
    try:
        import esp
        d["flash_size"] = esp.flash_size()
        r.fact("flash_size", d["flash_size"])
    except (ImportError, AttributeError):
        r.set(WARN, "flash size unknown")
    psram = d["gc_heap"] if d["gc_heap"] and d["gc_heap"] > MB else 0
    try:
        import esp32
        regions = esp32.idf_heap_info(esp32.HEAP_DATA)
        d["idf_heaps"] = [list(x) for x in regions]
        for x in regions:
            if x[0] > 300 * 1024:
                psram += x[0]
        try:
            d["mcu_temp_c"] = esp32.mcu_temperature()
        except AttributeError:
            pass
        run = esp32.Partition(esp32.Partition.RUNNING).info()
        d["running"] = [run[4], run[2], run[3]]
        parts = []
        for t in (esp32.Partition.TYPE_APP, esp32.Partition.TYPE_DATA):
            for p in esp32.Partition.find(t):
                i = p.info()
                parts.append([i[4], i[0], i[1], i[2], i[3]])
        d["partitions"] = parts
        r.fact("partitions", parts)
        r.fact("running_partition", run[4])
        # flash read speed: 256 KB from the running app partition
        p = esp32.Partition(esp32.Partition.RUNNING)
        buf = bytearray(4096)
        t0 = compat.ticks_ms()
        for b in range(64):
            p.readblocks(b, buf)
        el = max(1, ticks_diff(compat.ticks_ms(), t0))
        d["flash_read_kBps"] = 256 * 1000 // el
        r.fact("flash_read_kBps", d["flash_read_kBps"])
    except (ImportError, AttributeError, OSError) as e:
        r.set(WARN, "esp32 module: %r" % (e,))
    d["psram_est"] = psram
    r.fact("psram_bytes_est", psram)
    if psram < 6 * MB:
        r.set(WARN, "PSRAM looks smaller than 8 MB (%d bytes seen)" % psram)
    # PSRAM speed: copy within a 256 KB bytearray (GC heap, in PSRAM)
    try:
        b = bytearray(256 * 1024)
        mv = memoryview(b)
        t0 = compat.ticks_ms()
        for _ in range(8):
            mv[0:128 * 1024] = mv[128 * 1024:]
        el = max(1, ticks_diff(compat.ticks_ms(), t0))
        d["psram_copy_kBps"] = 1024 * 1000 // el
        r.fact("psram_copy_kBps", d["psram_copy_kBps"])
        del b, mv
    except MemoryError:
        r.set(WARN, "no 256 KB block for the PSRAM speed test")
    s = getattr(getattr(ctx.hal, "display", None), "surface", None)
    if s is not None:
        t0 = compat.ticks_ms()
        for i in range(10):
            s.fill(i)
        d["surface_fill_ms"] = ticks_diff(compat.ticks_ms(), t0) / 10.0


# ---- storage --------------------------------------------------------------------------


async def storage(ctx, r):
    import os
    hal = ctx.hal
    d = r.data
    root = getattr(hal, "storage_root", None)
    d["root"] = root
    d["sd_freq"] = getattr(hal, "sd_freq", None)
    r.fact("emmc_mounted", root is not None)
    if root is None:
        errs = getattr(hal, "errors", {})
        r.set(FAIL, "eMMC not mounted %s" % (errs.get("storage", ""),))
        return
    f = d["sd_freq"]
    if f and f > 0:
        r.fact("emmc_freq_mhz", f // 1000000)
    try:
        st = os.statvfs(root)
        bs = st[1] or st[0]
        d["total"] = st[2] * bs
        d["free"] = st[3] * bs
        r.fact("emmc_total_bytes", d["total"])
        r.fact("emmc_free_bytes", d["free"])
    except (OSError, AttributeError) as e:
        r.set(WARN, "statvfs: %r" % (e,))
    top = compat.listdir(root)
    d["top"] = top[:40]
    vendor = [n for n in ("FITS", "MAP", "CONFIG", "LOG") if n in top]
    d["vendor_dirs"] = vendor
    r.fact("vendor_tree", vendor)
    mb = int(ctx.opt("emmc_test_mb", 8 if _device() else 1))
    if mb <= 0:
        r.note("speed test off")
        return
    d_dir = compat.join(root, "c706/diag")
    compat.makedirs(d_dir)
    path = compat.join(d_dir, "speed.bin")
    chunk = bytearray(32 * 1024)
    for i in range(0, len(chunk), 256):
        chunk[i] = i >> 8 & 0xFF
    n = mb * 32
    try:
        t0 = compat.ticks_ms()
        fh = open(path, "wb")
        try:
            for i in range(n):
                chunk[0] = i & 0xFF
                chunk[1] = i >> 8 & 0xFF
                fh.write(chunk)
                if i % 32 == 31:
                    await asyncio.sleep(0)
            compat.fsync(fh)
        finally:
            fh.close()
        el = max(1, ticks_diff(compat.ticks_ms(), t0))
        d["write_kBps"] = mb * 1024 * 1000 // el
        buf = bytearray(32 * 1024)
        bad = 0
        t0 = compat.ticks_ms()
        fh = open(path, "rb")
        try:
            for i in range(n):
                k = fh.readinto(buf)
                if k != len(buf) or buf[0] != i & 0xFF or buf[1] != i >> 8 & 0xFF:
                    bad += 1
                if i % 32 == 31:
                    await asyncio.sleep(0)
        finally:
            fh.close()
        el = max(1, ticks_diff(compat.ticks_ms(), t0))
        d["read_kBps"] = mb * 1024 * 1000 // el
        d["verify_errors"] = bad
        # 50 random 8 KB reads (deterministic offsets)
        small = bytearray(8192)
        x = 12345
        worst = 0
        total = 0
        fh = open(path, "rb")
        try:
            for _ in range(50):
                x = (x * 1103515245 + 12345) & 0x7FFFFFFF
                off = (x % (n * 32 * 1024 - 8192)) & ~511
                t1 = compat.ticks_ms()
                fh.seek(off)
                fh.readinto(small)
                e1 = ticks_diff(compat.ticks_ms(), t1)
                total += e1
                if e1 > worst:
                    worst = e1
        finally:
            fh.close()
        d["rand8k_avg_ms"] = total / 50.0
        d["rand8k_max_ms"] = worst
        r.fact("emmc_write_kBps", d["write_kBps"])
        r.fact("emmc_read_kBps", d["read_kBps"])
        r.fact("emmc_rand8k_ms", d["rand8k_avg_ms"])
        if bad:
            r.set(FAIL, "%d of %d chunks read back wrong" % (bad, n))
    except OSError as e:
        r.set(FAIL, "speed test: %r" % (e,))
    finally:
        compat.remove(path)


# ---- nRF ------------------------------------------------------------------------------


async def nrf(ctx, r):
    rig = ctx.rig
    d = r.data
    link = rig.link if rig is not None else None
    if link is None:
        r.set(FAIL, "no nRF link (%s)" % (rig.errors.get("nrf") if rig else "no rig"))
        return
    if not link.alive:
        await link.wait_alive(int(ctx.opt("nrf_wait_ms", 3000)))
    d["alive"] = link.alive
    r.fact("nrf_alive", link.alive)
    if not link.alive:
        p = link.parser
        d["rx_bytes"] = rig.nrf_tap.rx_bytes
        d["bad_crc"] = p.bad_crc
        d["dropped"] = p.dropped
        r.set(FAIL, "the nRF did not answer the power-on command (%d bytes received)"
              % rig.nrf_tap.rx_bytes)
        return
    d["alive_after_ms"] = ticks_diff(link.alive_ms, rig.t0)
    # identity: the nRF sends it with every power-on exchange. No second request:
    # a repeated power-on (type 1 or 2) repeats the exchange and closes every
    # ANT channel and BLE link on stock N74 (companion spec section 5)
    obs = int(ctx.opt("nrf_observe_s", 4))
    t_obs = rig.ticks()
    await asyncio.sleep(obs)
    ident = getattr(link, "identity", None)
    if ident:
        fw = ident.get("version")
        d["fw"] = fw
        d["identity"] = dict(ident)
        r.fact("nrf_fw", fw)
        r.fact("nrf_identity", dict(ident))
    elif link.fw is not None:
        fw = "%d.%d.%d" % link.fw
        d["fw"] = fw
        r.fact("nrf_fw", fw)
    else:
        r.set(WARN, "no identity frame")
    d["phase"] = getattr(link, "phase", None)
    d["reason"] = link.reason
    r.fact("nrf_power_on_reason", link.reason)
    p = link.parser
    d["frames"] = p.frames
    d["bad_crc"] = p.bad_crc
    d["dropped_bytes"] = p.dropped
    d["tx_frames"] = link.tx_frames
    d["rx_bytes"] = rig.nrf_tap.rx_bytes
    d["kinds"] = dict(rig.frames)
    r.fact("nrf_frames", p.frames)
    r.fact("nrf_bad_crc", p.bad_crc)
    if p.frames and p.bad_crc * 100 > p.frames:
        r.set(WARN, "%d CRC errors in %d frames" % (p.bad_crc, p.frames))
    d["battery_mv"] = link.battery_mv
    d["battery_pct"] = link.battery_pct
    r.fact("battery_mv", link.battery_mv)
    r.fact("battery_pct", link.battery_pct)
    per = rig.period_ms("t4 c00 52")
    d["battery_period_ms"] = per
    r.fact("battery_period_ms", per)
    if link.battery_mv is None:
        r.set(WARN, "no battery frames")
    elif not 3000 <= link.battery_mv <= 4500:
        r.set(WARN, "battery %d mV is implausible" % link.battery_mv)
    # RTC: read; compare with the host's time when the host tool passed it
    d["rtc_utc"] = link.rtc_utc
    d["rtc_period_ms"] = rig.period_ms("t4 c00 53")
    r.fact("rtc_utc", link.rtc_utc)
    host = ctx.opt("host_utc")
    if host is not None and link.rtc_utc is not None:
        # host_utc was taken when the run started
        el = ticks_diff(rig.ticks(), ctx.report["_t0"]) // 1000
        off = link.rtc_utc - (int(host) + el)
        d["rtc_offset_s"] = off
        r.fact("rtc_offset_s", off)
        if off > 120 or off < -120:
            r.note("RTC is %d s off the host clock" % off)
    if link.rtc_utc is None:
        r.set(WARN, "no valid RTC frame (never set, or before 2020)")
    d["rtc_write"] = "not tested: no RTC write command is known"
    # status byte and the sensor stream
    d["status_f0"] = link.status_f0          # raw; meaning: companion spec §6 (charging step)
    r.fact("status_f0", link.status_f0)
    f0_ms = getattr(link, "status_f0_ms", None)
    d["status_f0_age_ms"] = ticks_diff(rig.ticks(), f0_ms) if f0_ms is not None else None
    n_acc = 0
    e = rig.frame_ms.get("t4 c10 F1.01")
    if e is not None:
        n_acc = e[2]
    el_s = max(1, ticks_diff(rig.ticks(), t_obs)) / 1000.0
    d["sensor_stream"] = link.sensor_stream
    r.fact("sensor_stream", link.sensor_stream)
    if link.sensor_stream:
        per = rig.period_ms("t4 c10 F1.01")
        d["sensor_period_ms"] = per
        r.fact("sensor_stream_hz", (1000.0 / per) if per else None)
        a = link.accel
        g = math.sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2])
        d["accel_g"] = [a[0], a[1], a[2]]
        d["accel_norm_g"] = g
        r.fact("accel_norm_g", g)
        d["gyro_dps"] = list(link.gyro)
        d["temp_c"] = link.temp_c
        d["pressure_pa"] = link.pressure_pa
        r.fact("baro_temp_c", link.temp_c)
        r.fact("pressure_pa", link.pressure_pa)
        if not 0.8 <= g <= 1.25:
            r.note("accelerometer reads %.2f g at rest: the C706 scale differs from the C606's 8 g" % g)
    else:
        r.set(WARN, "no IMU/baro stream: it starts only after the power key was held at power-on")
    d["accel_frames_per_s"] = n_acc / el_s
    d["unknown_frames"] = link.unknown


# ---- panel / LCD -----------------------------------------------------------------------


async def panel(ctx, r):
    hal = ctx.hal
    rig = ctx.rig
    d = r.data
    disp = getattr(hal, "display", None)
    if disp is None:
        r.set(FAIL, "no display object (%s)" % getattr(hal, "errors", {}).get("display", ""))
        return
    link = rig.link if rig is not None else None
    t0 = compat.ticks_ms()
    if link is not None and link.alive:
        await link.reset_panel()
        d["panel_reset"] = True
    else:
        d["panel_reset"] = False
        r.set(WARN, "no nRF: panel not reset (it may still work after power-on)")
    init = getattr(disp, "init", None)
    if init is not None and not getattr(disp, "ready", False):
        init()
    elif init is not None:
        d["lcd_already_ready"] = True
    d["init_ms"] = ticks_diff(compat.ticks_ms(), t0)
    r.fact("lcd_init_ms", d["init_ms"])
    touch = getattr(hal, "touch", None)
    tinit = getattr(touch, "init", None) if touch is not None else None
    if tinit is not None:
        try:
            ok = tinit(on_esd=None, log=ctx.log)
        except OSError as e:
            ok = False
            d["touch_error"] = repr(e)
        dev = getattr(touch, "dev", None)
        d["touch_present"] = bool(ok)
        d["touch_fw"] = getattr(dev, "fw", None)
        r.fact("touch_present", bool(ok))
        r.fact("touch_fw", d["touch_fw"])
    disp.backlight(int(ctx.opt("backlight", 716)))


def _bars(s):
    cols = (0xFFFF, 0xFFE0, 0x07FF, 0x07E0, 0xF81F, 0xF800, 0x001F, 0x0000)
    w = 40
    for i, c in enumerate(cols):
        s.fill_rect(i * w, 0, w, 480, c)


def _gradient(s):
    import gfx
    for x in range(320):
        v = x * 255 // 319
        s.fill_rect(x, 0, 1, 110, gfx.rgb(v, 0, 0))
        s.fill_rect(x, 110, 1, 110, gfx.rgb(0, v, 0))
        s.fill_rect(x, 220, 1, 110, gfx.rgb(0, 0, v))
        s.fill_rect(x, 330, 1, 110, gfx.rgb(v, v, v))


def _grid(s):
    s.fill(0x0000)
    for x in range(0, 320, 8):
        s.vline(x, 0, 480, 0x8410)
    for y in range(0, 480, 8):
        s.hline(0, y, 320, 0x8410)
    s.rect(0, 0, 320, 480, 0xF800, 1)


async def lcd(ctx, r):
    sc = ctx.screen
    d = r.data
    if sc is None or not sc.ok or not getattr(ctx.hal.display, "ready", True):
        r.set(FAIL, "no surface, gfx or fonts, or the panel is not ready")
        return
    s = sc.s
    s.fill(0xF800)
    d["flush_full_ms"] = sc.flush(0, 0, 320, 480)
    d["flush_40_ms"] = sc.flush(100, 100, 40, 40)
    r.fact("lcd_flush_full_ms", d["flush_full_ms"])
    # 1. colour bars
    _bars(s)
    sc.flush()
    a = await ctx.ask("lcd_colours", "Eight bars, left to right: white, yellow, cyan, green, "
                      "magenta, red, blue, black?", band_y=180)
    _answer(r, a, "lcd_colours_ok", "colour bars")
    # 2. gradients
    _gradient(s)
    sc.flush()
    a = await ctx.ask("lcd_gradient", "Four smooth ramps: red, green, blue, grey, dark on "
                      "the left?", band_y=440 - 80)
    _answer(r, a, "lcd_gradient_ok", "gradient")
    # 3. 1 px grid, flushed in odd strips (4 px window rounding)
    _grid(s)
    y = 0
    strips = 0
    while y < 480:
        h = 37 if y + 37 <= 480 else 480 - y
        sc.flush(0, y, 320, h)
        y += h
        strips += 1
    d["grid_strips"] = strips
    a = await ctx.ask("lcd_grid", "Even 8 px grid with a 1 px red frame on all four edges, "
                      "no gaps or steps?", band_y=200)
    _answer(r, a, "lcd_grid_ok", "grid")
    # 4. text at every font size, as many pages as needed
    from c706 import fonts
    names = list(fonts.NAMES)
    page = 0
    answers = []
    while names:
        page += 1
        s.fill(0x0000)
        y = 0
        while names:
            f = fonts.get(names[0])
            if y + f.height > 400 and y > 0:
                break
            nm = names.pop(0)
            sample = "12:34" if nm.startswith("num") else nm + " Ag fy"
            s.text(f, sample, 4, y, 0xFFFF)
            if nm.startswith("num"):
                small = fonts.get("ui14")
                s.text(small, nm, 316 - small.measure(nm), y, 0x07E0)
            y += f.height
        sc.flush()
        a = await ctx.ask("lcd_text_%d" % page, "Page %d: all text sharp and complete?" % page)
        answers.append(_answer(r, a, "lcd_text_ok_p%d" % page, "text page %d" % page))
    d["text_pages"] = page
    if False in answers:
        r.fact("lcd_text_ok", False)
    elif answers and None not in answers:
        r.fact("lcd_text_ok", True)
    else:
        r.fact("lcd_text_ok", None)


async def backlight(ctx, r):
    disp = getattr(ctx.hal, "display", None)
    sc = ctx.screen
    if disp is None:
        r.set(FAIL, "no display")
        return
    levels = (0, 100, 400, 716, 1023)
    r.data["levels"] = list(levels)
    for lv in levels:
        if sc is not None and sc.ok:
            sc.s.fill(0xFFFF)
            sc.text("backlight %d" % lv, 80, 220, 0x0000, "ui28b")
            sc.flush()
        disp.backlight(lv)
        await asyncio.sleep(1.2)
    disp.backlight(716)
    a = await ctx.ask("backlight", "Did the brightness step up five times, from dark to full, "
                      "without flicker?")
    _answer(r, a, "backlight_ok", "backlight")


# ---- touch ---------------------------------------------------------------------------


def i2c_scan():
    """Addresses on I2C0 (SDA 21, SCL 12), None off the device."""
    try:
        from machine import I2C, Pin
    except ImportError:
        return None
    from c706.hal import device
    i2c = I2C(device.I2C_ID, scl=Pin(device.I2C_SCL), sda=Pin(device.I2C_SDA), freq=device.I2C_HZ)
    return i2c.scan()


TARGETS = ((20, 20), (299, 20), (20, 459), (299, 459), (160, 240))


async def touch(ctx, r):
    hal = ctx.hal
    d = r.data
    sc = ctx.screen
    t = getattr(hal, "touch", None)
    try:
        found = i2c_scan()
    except OSError as e:
        found = None
        d["i2c_error"] = repr(e)
    if found is not None:
        d["i2c"] = ["0x%02X" % a for a in found]
        r.fact("i2c0_devices", d["i2c"])
        if 0x3B not in found:
            r.set(FAIL, "no device at 0x3B on I2C0")
    if t is None:
        r.set(FAIL, "no touch object")
        return
    dev = getattr(t, "dev", None)
    if getattr(t, "init", None) is not None and dev is None:
        try:
            t.init(on_esd=None, log=ctx.log)
        except OSError as e:
            d["init_error"] = repr(e)
        dev = getattr(t, "dev", None)
        if dev is None:
            r.set(FAIL, "touch controller did not initialise")
            return
    kinds = {"idle": 0, "point": 0, "lift": 0, "bad": 0, "none": 0}
    raw = []
    sums = {"sum": 0, "sum+2": 0, "other": 0}
    points = []
    hit = [False] * len(TARGETS)
    interactive = ctx.prompter.interactive or "touch" in ctx.prompter.answers
    if sc is not None and sc.ok:
        sc.s.fill(0x0000)
        sc.lines(["Touch each circle." if interactive else "Touch test (no owner)"], 200)
        for (x, y) in TARGETS:
            sc.s.circle(x, y, 16, 0xFFE0, False)
        sc.flush()
    limit_ms = int(ctx.opt("touch_s", 30 if interactive else 2)) * 1000
    t0 = _ticks(ctx)
    from c706.devices import touch_axs as TA
    while ticks_diff(_ticks(ctx), t0) < limit_ms and not all(hit):
        pt = None
        if dev is not None:
            res = dev.poll()
            if res is None:
                kinds["none"] += 1
            else:
                rec = bytes(dev._rec)
                k = res[0]
                if k == TA.R_IDLE:
                    kinds["idle"] += 1
                elif k == TA.R_POINT:
                    kinds["point"] += 1
                    pt = (res[1], res[2])
                elif k == TA.R_LIFT:
                    kinds["lift"] += 1
                else:
                    kinds["bad"] += 1
                if k != TA.R_IDLE:
                    s = sum(rec[:14]) & 0xFF
                    if s == rec[14]:
                        sums["sum"] += 1
                    elif (s + 2) & 0xFF == rec[14]:
                        sums["sum+2"] += 1
                    else:
                        sums["other"] += 1
                    if len(raw) < 24:
                        raw.append(rec)
        else:
            pt = t.read()
            kinds["point" if pt else "none"] += 1
        if pt is not None:
            if len(points) < 200:
                points.append(pt)
            for i, (x, y) in enumerate(TARGETS):
                if not hit[i] and abs(pt[0] - x) <= 30 and abs(pt[1] - y) <= 30:
                    hit[i] = True
                    if sc is not None and sc.ok:
                        sc.s.circle(x, y, 16, 0x07E0, True)
                        sc.flush(x - 20, y - 20, 40, 40)
            if sc is not None and sc.ok:
                sc.s.fill_rect(pt[0] - 1, pt[1] - 1, 3, 3, 0xFFFF)
                sc.flush(pt[0] - 2, pt[1] - 2, 5, 5)
        await asyncio.sleep(0.033)
    d["kinds"] = kinds
    d["checksum"] = sums
    d["raw"] = raw
    d["targets_hit"] = hit
    d["points"] = points[:40]
    if dev is not None:
        d["fw"] = dev.fw
        d["bad_polls"] = dev.bad
        d["esd_events"] = dev.esd_events
    r.fact("touch_checksum_counts", sums)
    if points:
        xs = [p[0] for p in points]
        ys = [p[1] for p in points]
        d["range"] = [min(xs), min(ys), max(xs), max(ys)]
        r.fact("touch_range", d["range"])
    if all(hit):
        r.fact("touch_ok", True)
    elif interactive:
        r.set(FAIL if any(hit) or points else UNCONFIRMED,
              "%d of %d targets touched" % (len([h for h in hit if h]), len(hit)))
        r.fact("touch_ok", False if points else None)
    else:
        r.set(UNCONFIRMED, "needs the owner to touch the screen")


# ---- keys ----------------------------------------------------------------------------


async def keys(ctx, r):
    rig = ctx.rig
    sc = ctx.screen
    d = r.data
    if rig is None or rig.link is None or not rig.link.alive:
        r.set(FAIL, "no nRF link: keys come from the nRF")
        return
    interactive = ctx.prompter.interactive
    t_from = rig.ticks()
    clicked = [False] * 5
    long_evts = []
    released = [False] * 5

    def draw():
        if sc is None or not sc.ok:
            return
        sc.s.fill(0x0000)
        sc.lines(["Click each key once,", "then hold one for 2 s."], 40)
        for i in range(5):
            c = 0x07E0 if clicked[i] else 0x4208
            sc.s.fill_rect(20 + i * 58, 200, 50, 50, c)
            sc.text(KEY_NAMES[i], 37 + i * 58, 212, 0xFFFF, "ui24b")
        sc.text("hold: %s" % ("seen" if any(released) else "-"), 20, 280, 0xFFFF)
        sc.flush()

    draw()
    if interactive:
        ctx.log("C706DIAG-ASK keys: click keys A..E once each, then hold any key for 2 s")
    limit_ms = int(ctx.opt("keys_s", 40 if interactive else 3)) * 1000
    t0 = rig.ticks()
    seen = 0
    while ticks_diff(rig.ticks(), t0) < limit_ms:
        evs = [e for e in rig.keys if ticks_diff(e[0], t_from) >= 0]
        if len(evs) != seen:
            new = evs[seen:]
            seen = len(evs)
            for t, idx, evt in new:
                if idx > 4:
                    continue
                if evt == 1:
                    clicked[idx] = True
                elif evt == 4:
                    long_evts.append((t, idx))
                elif evt == 5:
                    released[idx] = True
            draw()
        if all(clicked) and any(released):
            break
        await asyncio.sleep(0.05)
    events = [[ticks_diff(t, t_from), idx, evt] for t, idx, evt in rig.keys
              if ticks_diff(t, t_from) >= 0]
    d["events"] = events[:80]
    d["clicked"] = [KEY_NAMES[i] for i in range(5) if clicked[i]]
    r.fact("keys_clicked", d["clicked"])
    reps = []
    for i in range(1, len(long_evts)):
        if long_evts[i][1] == long_evts[i - 1][1]:
            reps.append(ticks_diff(long_evts[i][0], long_evts[i - 1][0]))
    if reps:
        d["repeat_ms"] = sum(reps) // len(reps)
        r.fact("key_repeat_ms", d["repeat_ms"])
    d["long_release_seen"] = any(released)
    if all(clicked) and any(released):
        r.fact("keys_ok", True)
        return
    if not events:
        r.set(UNCONFIRMED if not interactive else FAIL, "no key events")
        return
    n = len([c for c in clicked if c])
    r.set(WARN if n >= 3 else FAIL, "%d of 5 keys clicked; hold %s" %
          (n, "seen" if any(released) else "not seen"))


# ---- GNSS ----------------------------------------------------------------------------


async def gnss(ctx, r):
    rig = ctx.rig
    d = r.data
    g = rig.gnss if rig is not None else None
    if g is None:
        r.set(FAIL, "no GNSS UART (%s)" % (rig.errors.get("gnss") if rig else "no rig"))
        return
    first_s = int(ctx.opt("gnss_first_s", 90))
    fix_s = int(ctx.opt("gnss_fix_s", 120))
    while g.baud is None and rig.since() < first_s * 1000:
        await asyncio.sleep(0.25)
    d["baud"] = g.baud
    d["probe_order"] = list(g.bauds)
    st = rig.nmea
    d["first_nmea_ms"] = ticks_diff(st.first_ms, rig.t0) if st.first_ms is not None else None
    r.fact("gnss_baud", g.baud)
    r.fact("gnss_first_nmea_ms", d["first_nmea_ms"])
    if g.baud is None:
        d["rx_bytes"] = rig.gnss_tap.rx_bytes
        d["binary_bytes"] = st.binary
        r.set(FAIL, "no valid NMEA within %d s (%d bytes received)" % (first_s, rig.gnss_tap.rx_bytes))
        return
    while fix_s > 0 and g.fix < 2 and rig.since() < fix_s * 1000:
        await asyncio.sleep(0.5)
    d["types"] = dict(st.types)
    d["samples"] = [s for _, s in st.samples]
    d["sentences"] = g.sentences
    d["bad_checksum"] = g.bad_checksum
    r.fact("gnss_types", sorted(st.types.keys()))
    d["fix"] = g.fix
    d["sats"] = g.sats
    d["sats_view"] = g.sats_view
    d["hdop"] = g.hdop
    d["utc"] = g.utc_s
    r.fact("gnss_sats_view", g.sats_view)
    if g.fix >= 2:
        d["fix_ms"] = getattr(rig, "fix_ms", None) or rig.since()
        r.fact("gnss_fix_ms", d["fix_ms"])
        r.fact("gnss_sats", g.sats)
        r.fact("gnss_hdop", g.hdop)
        if g.lat is not None:
            # rounded to about 1 km: reports get shared
            d["lat"] = round(g.lat, 2)
            d["lon"] = round(g.lon, 2)
    else:
        r.fact("gnss_fix_ms", None)
        r.set(WARN, "NMEA at %d baud but no fix within %d s (indoors?)" % (g.baud, fix_s)
              if fix_s > 0 else "fix wait off")


# ---- ANT+ ----------------------------------------------------------------------------


async def ant(ctx, r):
    rig = ctx.rig
    d = r.data
    m = rig.ant if rig is not None else None
    if m is None or rig.link is None or not rig.link.alive:
        r.set(FAIL, "no nRF link or ANT manager")
        return
    while not m.ready():
        await asyncio.sleep(0.1)
    d["ready_at_ms"] = rig.since()
    secs = int(ctx.opt("ant_scan_s", 20))
    m.scan(secs)
    t0 = rig.ticks()
    # the nRF scans at least 5 s and stops about 1 s after (companion spec section 8);
    # the ANT manager's own deadline is 2 s later still
    while not m.scan_done and ticks_diff(rig.ticks(), t0) < (max(secs, 5) + 5) * 1000:
        await asyncio.sleep(0.2)
    d["scan_ended"] = m.scan_done
    if not m.scan_done:
        m.stop_scan()
        r.set(WARN, "no scan-end marker from the nRF")
    found = {}
    for res in m.scan_results:
        found.setdefault(str(res.dev_type), []).append([res.num, res.trans, res.rssi])
    d["found"] = found
    prof = {}
    for t, label in ANT_PROFILES:
        prof[label] = len(found.get(str(t), []))
    d["by_profile"] = prof
    r.fact("ant_scan_ok", m.scan_done)
    r.fact("ant_found", prof)
    if not m.scan_results:
        r.set(WARN, "no ANT+ sensors found (wake a sensor: spin a crank, wear the strap)")
        return
    if not ctx.opt("ant_open", True):
        return
    # open up to three of the strongest, one per type, count pages, then close
    chosen = []
    for res in m.scan_results:
        if res.dev_type not in [c.dev_type for c in chosen] and len(chosen) < 3:
            chosen.append(res)
    for res in chosen:
        m.pair(res.dev_type, res.num, res.trans)
    await asyncio.sleep(int(ctx.opt("ant_open_s", 10)))
    pages = {}
    for res in chosen:
        s = m.find(res.dev_type)
        if s is None:
            continue
        dec = s.decoder
        pages[str(res.dev_type)] = {"num": res.num, "state": s.state, "pages": s.pages,
                                    "manufacturer": getattr(dec, "manufacturer", None),
                                    "batt_v": getattr(dec, "batt_v", None)}
        m.forget(res.dev_type)
    await asyncio.sleep(1)
    d["opened"] = pages
    r.fact("ant_pages", dict([(k, v["pages"]) for k, v in pages.items()]))
    if not any(v["pages"] for v in pages.values()):
        r.set(WARN, "channels opened but no data pages arrived")


# ---- BLE -----------------------------------------------------------------------------


async def ble(ctx, r):
    b = getattr(ctx.hal, "ble", None)
    d = r.data
    if b is None:
        r.set(FAIL, "no hal.ble (%s)" % getattr(ctx.hal, "errors", {}).get("ble", "no bluetooth module"))
        return
    from c706.ble import adv as A
    from c706.ble import uuids
    secs = float(ctx.opt("ble_scan_s", 8))
    seen = {}

    def cb(a):
        seen[a.key] = a

    b.scan_start("diag", cb, active=True, fast=True)
    await asyncio.sleep(secs)
    b.scan_stop("diag")
    out = []
    for a in b.adverts.values():
        out.append({"addr": A.addr_str(a.addr), "name": a.name, "rssi": a.rssi,
                    "services": [uuids.text(u) for u in (a.services or [])],
                    "mfr": [c for c, _ in (a.manufacturer or [])],
                    "connectable": a.connectable})
    out.sort(key=lambda x: -(x["rssi"] or -999))
    d["devices"] = out[:30]
    d["count"] = len(out)
    d["dropped_events"] = b.dropped
    r.fact("ble_devices", len(out))
    r.fact("ble_ok", True)
    if not out:
        r.set(WARN, "BLE scan saw nothing in %d s" % secs)


# ---- audio ---------------------------------------------------------------------------


async def audio(ctx, r):
    d = r.data
    try:
        found = i2c_scan()
    except OSError as e:
        found = None
        d["i2c_error"] = repr(e)
    if found is None:
        r.set(SKIP, "no I2C here (host run)")
        return
    d["es8311_on_i2c0"] = 0x18 in found
    r.fact("es8311_on_i2c0", 0x18 in found)
    if 0x18 in found:
        try:
            from machine import I2C, Pin
            from c706.hal import device
            i2c = I2C(device.I2C_ID, scl=Pin(device.I2C_SCL), sda=Pin(device.I2C_SDA),
                      freq=device.I2C_HZ)
            ida = i2c.readfrom_mem(0x18, 0xFD, 1)[0]
            idb = i2c.readfrom_mem(0x18, 0xFE, 1)[0]
            d["chip_id"] = "%02X %02X" % (ida, idb)
            r.fact("es8311_id", d["chip_id"])
        except OSError as e:
            d["id_error"] = repr(e)
    await audio_tone(r, d)


TONE_DB = -30          # quiet: the speaker path is unverified (docs/research/c706-audio.md)


async def audio_tone(r, d, cfg=None, i2c=None):
    """Play the "test" cue (1 kHz, 300 ms) at TONE_DB through hal.audio's
    driver when the board has a speaker configuration (c706.hal.device.AUDIO)."""
    try:
        from c706.hal import device
    except ImportError:
        r.set(SKIP, "no device HAL here")
        return
    if cfg is None:
        cfg = device.AUDIO
    if cfg is None:
        r.set(SKIP, "tone not played: no speaker configuration (device.AUDIO)")
        return
    if d.get("chip_id") != "83 11":
        r.set(WARN, "tone not played: no ES8311 answered on I2C0")
        return
    if i2c is None:
        from machine import I2C, Pin
        i2c = I2C(device.I2C_ID, scl=Pin(device.I2C_SCL), sda=Pin(device.I2C_SDA),
                  freq=device.I2C_HZ)
    from c706.sound import synth
    a = device.Audio(i2c, cfg)
    a.volume(TONE_DB)
    d["tone"] = {"pins": cfg, "db": TONE_DB, "rate": a.rate}
    if not a.open():
        r.set(FAIL, "tone not played: I2S or codec set-up failed")
        return
    try:
        pcm = synth.render("test", a.rate)
        done = await a.play(memoryview(pcm), "test", lambda: False)
        await asyncio.sleep((a.tail_ms + 50) / 1000)       # the DMA tail
    finally:
        a.close()
    r.fact("audio_tone", bool(done))
    r.note("a 1 kHz tone for 0.3 s at %d dB: listen for it (pins from vendor firmware "
           "analysis, unverified)" % TONE_DB)
    if not done:
        r.set(FAIL, "tone cut short")


# ---- charging ------------------------------------------------------------------------


async def charging(ctx, r):
    rig = ctx.rig
    d = r.data
    link = rig.link if rig is not None else None
    if link is None or not link.alive:
        r.set(FAIL, "no nRF link")
        return
    vals = []

    def age(t):
        return None if t is None else ticks_diff(rig.ticks(), t)

    def host():
        f = getattr(ctx.hal, "usb_host", None)
        if f is None:
            return None
        try:
            return bool(f())
        except OSError:
            return None

    def snap(label):
        # raw F0 and its age, the USB host and the battery report, each recorded on its own:
        # none of them alone says whether a cable is in (companion spec §6)
        e = {"when": label, "f0": link.status_f0,
             "f0_age_ms": age(getattr(link, "status_f0_ms", None)),
             "usb_host": host(), "mv": link.battery_mv, "pct": link.battery_pct,
             "battery_age_ms": age(getattr(link, "battery_ms", None)), "reason": link.reason}
        vals.append(e)
        return e

    e0 = snap("start")
    r.fact("charging_f0", e0["f0"])
    r.fact("charging_f0_age_ms", e0["f0_age_ms"])
    r.fact("charging_usb_host", e0["usb_host"])
    r.fact("charging_battery_mv", e0["mv"])
    r.fact("charging_battery_pct", e0["pct"])
    usb = ctx.opt("usb_host", False)
    if usb:
        d["usb_host"] = True
        r.fact("status_f0_usb", link.status_f0)
    if ctx.opt("charge_cycle", False) and ctx.prompter.interactive:
        f_before = link.status_f0
        ok = await ctx.prompter.tell("charge_in", "Plug the charger in now.")
        if ok:
            await asyncio.sleep(5)
            e = snap("charger in")
            r.fact("status_f0_charging", e["f0"])
        ok = await ctx.prompter.tell("charge_out", "Unplug the charger now.")
        if ok:
            await asyncio.sleep(5)
            e = snap("charger out")
            r.fact("status_f0_battery", e["f0"])
        d["f0_changed"] = len(set([v["f0"] for v in vals])) > 1 or f_before != link.status_f0
    elif not usb:
        a = await ctx.ask("charging_usb", "Is a USB cable (charger or computer) connected now?")
        snap("asked: usb %s" % a)
        if a == "yes":
            r.fact("status_f0_usb", link.status_f0)
        elif a == "no":
            r.fact("status_f0_battery", link.status_f0)
    d["samples"] = vals
    r.note("F0: the stock ESP shows 'Chargeing' (charging or full) for raw 0 and 'No Charge' "
           "for other values; raw 1 also occurs while plugged in (companion spec §6, offline "
           "analysis of N74 1.156, 2026-12-28; unverified on this unit)")


async def crash(ctx, r):
    """The crash ring (eMMC), the coredump partition ring, and a panic record
    still waiting in RTC memory (decision 261228-213515-44)."""
    from c706.diag import crashlog
    pending = crashlog.read_panic()
    fw = crashlog.firmware_id()
    capture = _has_panic_capture()
    flash = None
    part = crashlog.find_partition()
    if part is not None:
        try:
            fl = crashlog.CrashLog(crashlog.PartStore(part))
            flash = {"records": len(fl.records()), "boot": fl.state.get("boot", 0)}
        except OSError:
            flash = None
    cl = crashlog.get()
    if cl is None:
        root = getattr(ctx.hal, "storage_root", None)
        if root is not None and compat.exists(compat.join(root, crashlog.FILE)):
            cl = crashlog.CrashLog(crashlog.FileStore(compat.join(root, crashlog.FILE)))
    if cl is None and pending is None and not (flash and flash["records"]):
        r.data = {"panic_capture": capture, "fw": fw}
        r.set(SKIP, "no crash log yet")
        return
    r.data = cl.summary() if cl is not None else {"records": 0}
    r.data["fw"] = fw
    r.data["panic_capture"] = capture
    r.data["pending_panic"] = pending
    r.data["flash_ring"] = flash
    r.fact("crashlog_records", r.data["records"])
    r.fact("crashlog_panics", r.data.get("panics", 0))
    r.fact("panic_capture", capture)
    if pending is not None:
        r.note("a panic record is waiting in RTC memory (the app writes it at its next start): "
               + crashlog.panic_message(pending))
    lp = r.data.get("last_panic")
    if lp:
        r.note("last panic: %s; backtrace %s" % (lp.get("msg"), " ".join(lp.get("bt") or [])))


def _has_panic_capture():
    try:
        import c706sys
    except ImportError:
        return False
    return hasattr(c706sys, "crash_read")


# name, function, time limit (s), needs the owner
STEPS = (
    ("system", system, 30, False),
    ("storage", storage, 120, False),
    ("nrf", nrf, 20, False),
    ("panel", panel, 10, False),
    ("lcd", lcd, 240, True),
    ("backlight", backlight, 60, True),
    ("touch", touch, 60, True),
    ("keys", keys, 60, True),
    ("gnss", gnss, 300, False),
    ("ant", ant, 90, False),
    ("ble", ble, 30, False),
    ("audio", audio, 10, False),
    ("charging", charging, 90, True),
    ("crashlog", crash, 10, False),
)

STEP_NAMES = tuple(s[0] for s in STEPS)
