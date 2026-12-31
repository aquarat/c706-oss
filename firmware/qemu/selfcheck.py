# SPDX-License-Identifier: GPL-3.0-or-later
"""Self-check of the C706 image, run in QEMU over the raw REPL by tools/qemu.py.

The whole file is sent to the REPL once (it defines functions only); the
driver then calls one check at a time. Each check prints one line
"C706CHECK <json>" with at least {"name", "ok"}. draw_scene() is also run on
the host (CPython, sim/hostmods) so the two pictures can be compared.

Runs on MicroPython 1.29 (device) and CPython 3.11+ (host: draw_scene,
digest only).
"""

import gc
import json
import time


def _ms():
    try:
        return time.ticks_ms()
    except AttributeError:
        return int(time.time() * 1000)


def _dt(t0):
    try:
        return time.ticks_diff(time.ticks_ms(), t0)
    except AttributeError:
        return _ms() - t0


def emit(name, ok, **kw):
    kw["name"] = name
    kw["ok"] = bool(ok)
    print("C706CHECK " + json.dumps(kw))


def digest(buf):
    import hashlib
    h = hashlib.sha256(buf).digest()
    return "".join("%02x" % b for b in h)


def row_digests(buf, stride):
    """First 4 bytes (hex) of the sha256 of each pixel row, to locate differences."""
    import hashlib
    mv = memoryview(buf)
    out = []
    for i in range(0, len(mv), stride):
        h = hashlib.sha256(mv[i:i + stride]).digest()
        out.append("%02x%02x%02x%02x" % (h[0], h[1], h[2], h[3]))
    return out


def draw_scene(gfx, font, big):
    """A fixed drawing over most of the gfx API (integers only: the result
    must be the same bytes on the device and on the host)."""
    from array import array
    s = gfx.Surface(320, 480)
    s.fill(gfx.rgb(10, 20, 30))
    s.fill_rect(10, 10, 300, 60, gfx.rgb(200, 40, 40))
    s.blend_rect(40, 30, 200, 80, gfx.rgb(255, 255, 0), 96)
    s.rect(5, 5, 310, 470, gfx.rgb(255, 255, 255), 2)
    s.hline(0, 100, 320, 0xFFFF)
    s.vline(160, 0, 480, 0x07E0)
    s.line(0, 120, 319, 200, 0xF800)
    s.line(20, 200, 300, 140, 0x001F, 5)
    s.polyline(array("h", [10, 250, 80, 210, 150, 260, 220, 215, 300, 255]), 0xFFE0, 3)
    s.fill_poly(array("h", [40, 300, 140, 290, 120, 380, 60, 360]), gfx.rgb(0, 160, 255))
    s.circle(240, 330, 50, gfx.rgb(0, 255, 128), True)
    s.circle(240, 330, 60, 0xFFFF)
    s.set_clip(20, 390, 200, 60)
    s.fill_rect(0, 380, 320, 100, gfx.rgb(60, 60, 60))
    s.text(font, "C706 qemu 12:34", 24, 395, 0xFFFF)
    s.clear_clip()
    s.text(big, "42.5", 200, 400, gfx.rgb(255, 200, 0))
    vals = array("h", [(i * 37) % 120 - 10 for i in range(100)])
    vals[17] = -32768
    zones = bytearray([(i // 20) % 5 for i in range(100)])
    pal = array("H", [0x8410, 0x001F, 0x07E0, 0xFFE0, 0xF800])
    s.graph(210, 20, 100, 60, vals, zones, pal, 63, -10, 110, 0)
    s.graph(210, 20, 100, 60, vals, zones, pal, 63, -10, 110, 1)
    sub = gfx.Surface(40, 30)
    sub.fill(gfx.rgb(255, 0, 255))
    sub.line(0, 0, 39, 29, 0)
    s.blit(sub, 270, 430)
    s.blit(sub, 0, 440, 10, 5, 20, 20)
    return s


def check_gfx():
    import gfx
    from c706 import fonts
    t0 = _ms()
    s = draw_scene(gfx, fonts.get("ui18"), fonts.get("num34"))
    ms = _dt(t0)
    buf = s.buffer()
    addr = None
    psram = None
    try:
        import uctypes
        addr = uctypes.addressof(buf)
        psram = 0x3C000000 <= addr < 0x3E000000
    except (ImportError, TypeError, AttributeError):
        pass
    emit("gfx", psram is not False, sha256=digest(buf), ms=ms, addr=addr, psram=psram)


def check_info():
    import os
    import sys
    gc.collect()
    free = gc.mem_free()
    alloc = gc.mem_alloc()
    regions = []
    flash = None
    try:
        import esp32
        for r in esp32.idf_heap_info(esp32.HEAP_DATA):
            regions.append(list(r))
    except (ImportError, AttributeError):
        pass
    try:
        import esp
        flash = esp.flash_size()
    except (ImportError, AttributeError):
        pass
    # internal RAM regions are all below 512 KB; the PSRAM is one IDF heap
    # region of its own (8 MB on the C706). MicroPython 1.29 grows its GC heap
    # from the IDF heap on demand, and gc.mem_free() counts what it could still
    # take from there, so the GC numbers alone do not show the PSRAM.
    psram = max([r[0] for r in regions] + [0])
    if psram < 1024 * 1024:
        psram = 0
    u = os.uname()
    emit("memory", psram >= 7 * 1024 * 1024, psram_bytes=psram, gc_free=free,
         gc_total=free + alloc, idf_regions=regions, flash_size=flash,
         machine=u.machine, release=u.release, version=sys.version)


def check_imports(names):
    gc.collect()
    before = gc.mem_free()
    failed = []
    t0 = _ms()
    for n in names:
        try:
            __import__(n)
        except Exception as e:  # noqa: BLE001 - report every kind of failure
            failed.append([n, "%s: %s" % (type(e).__name__, e)])
    ms = _dt(t0)
    gc.collect()
    emit("imports", not failed, count=len(names), failed=failed, ms=ms,
         heap_used=before - gc.mem_free())


def check_boot_state():
    import c706_boot
    emit("boot_state", True, failures=c706_boot.failures())


def check_mount():
    """Mount the card the way the app does (c706.hal.device.mount_storage);
    the soft reset before the checks unmounted it."""
    from c706.hal import device
    msgs = []
    path, freq = device.mount_storage(log=msgs.append)
    emit("mount", path is not None, path=path, freq=freq, log=msgs)


def check_storage(root):
    import os
    try:
        st = os.statvfs(root)
        names = os.listdir(root)
    except OSError as e:
        emit("storage", False, error=repr(e))
        return
    path = root + "/qemu-selfcheck.bin"
    data = bytes(range(256)) * 256
    t0 = _ms()
    with open(path, "wb") as f:
        for _ in range(16):
            f.write(data)
    wms = _dt(t0)
    t0 = _ms()
    n = 0
    ok = True
    with open(path, "rb") as f:
        while True:
            b = f.read(len(data))
            if not b:
                break
            ok = ok and b == data
            n += len(b)
    rms = _dt(t0)
    os.remove(path)
    emit("storage", ok and n == 16 * len(data), listing=names, bytes=n,
         write_ms=wms, read_ms=rms, block=st[0], blocks=st[2], free=st[3])


def check_settings(root, seeded=None):
    """seeded: the backlight value in the settings.json put on the card by the
    host (a long file name), which the first load must see."""
    from c706 import config
    s = config.Settings.load(root, "c706")
    first = s.get("backlight")
    s.set("theme", "night")
    s.set("backlight", 42)
    s.save()
    t = config.Settings.load(root, "c706")
    got = [t.get("theme"), t.get("backlight")]
    with open(config.settings_path(root)) as f:
        text = f.read()
    s.set("theme", config.SETTINGS_DEFAULTS["theme"])
    s.set("backlight", config.SETTINGS_DEFAULTS["backlight"])
    s.save()
    emit("settings", got == ["night", 42] and (seeded is None or first == seeded),
         seeded=seeded, first=first, got=got, file=text)


def check_map_tiles(path, li, tiles, style_hex, origins, scale_q16, c14, s14, sha):
    """tiles: [(tx, ty, payload sha256)] from the host; render them with the
    host's style bytes and origins and digest the surface."""
    import c7map
    import gfx
    from array import array
    from c706.maps.pack import Pack
    t0 = _ms()
    pack = Pack(path)
    payloads = []
    bad = []
    for tx, ty, psha in tiles:
        p = pack.tile(li, tx, ty)
        payloads.append(p)
        if p is None or digest(p) != psha:
            bad.append([tx, ty])
    load_ms = _dt(t0)
    s = gfx.Surface(320, 480)
    s.fill(0)
    st = bytes(int(style_hex[i:i + 2], 16) for i in range(0, len(style_hex), 2))
    t0 = _ms()
    n = c7map.render_tiles(s, payloads, array("i", origins), st, scale_q16, c14, s14)
    rms = _dt(t0)
    got = digest(s.buffer())
    pack.close()
    emit("map_tiles", not bad and got == sha, features=n, payload_mismatch=bad,
         sha256=got, expected=sha, load_ms=load_ms, render_ms=rms)


def check_runtime(root=None):
    """c706sys and c7rt answer; the crash log the app opened during the boot
    window (on the card, else the coredump partition) has its boot and the
    app's records; with a card, the app's event log starts with its start line."""
    out = {}
    ok = True
    try:
        import c706sys
        r = c706sys.reset_reason()
        out["reset_reason"] = r
        out["reset_name"] = c706sys.RESET_NAMES[r] if 0 <= r < len(c706sys.RESET_NAMES) else None
        out["pm"] = list(c706sys.pm_get())
        out["usb_host"] = c706sys.usb_host()
    except Exception as e:  # noqa: BLE001 - report every kind of failure
        ok = False
        out["c706sys_error"] = "%s: %s" % (type(e).__name__, e)
    try:
        import c7rt
        from c706.record import fit
        b = c7rt.Buffer(64 * 1024)
        mv = memoryview(b)
        mv[0:4] = b"C7RT"
        data = bytes(range(200))
        out["c7rt_buffer"] = bytes(mv[0:4]) == b"C7RT" and len(b) == 64 * 1024
        b.deinit()
        out["c7rt_crc"] = c7rt.crc16_fit(0, data) == fit.crc16(0, data)
        h = c7rt.heap()
        out["c7rt_heap"] = list(h) if h is not None else None
        # heap() is None only in the host variant of mod_c7rt.c (ESP_PLATFORM
        # missing from the linked copy, firmware/cmodules/c706gfx/micropython.cmake)
        ok = ok and out["c7rt_buffer"] and out["c7rt_crc"] and h is not None
    except Exception as e:  # noqa: BLE001
        ok = False
        out["c7rt_error"] = "%s: %s" % (type(e).__name__, e)
    try:
        from c706.diag import crashlog
        cl = crashlog.open_log(root, None, None, flash=root is None)
        s = cl.summary()
        out["crashlog"] = {"store": s["store"], "boot": s["boot"], "cause": s["cause"],
                           "records": s["records"],
                           "recent": [r["kind"] + ": " + str(r["msg"]) for r in s["recent"]]}
        ok = ok and s["boot"] >= 1
        crashlog.close()
    except Exception as e:  # noqa: BLE001
        ok = False
        out["crashlog_error"] = "%s: %s" % (type(e).__name__, e)
    if root is not None:
        # the event log the app wrote during the boot window (its first
        # urgent line, or 30 s after its first line, is written at once)
        try:
            n = 0
            first = None
            with open(root + "/c706/logs/events.log") as f:
                for ln in f:
                    if first is None:
                        first = ln.rstrip()
                    n += 1
            out["evlog"] = {"lines": n, "first": first}
            ok = ok and first is not None and "evlog: start" in first
        except Exception as e:  # noqa: BLE001
            ok = False
            out["evlog_error"] = "%s: %s" % (type(e).__name__, e)
    emit("runtime", ok, **out)


def check_map_view(root, lat_e7, lon_e7, zoom):
    """lat_e7, lon_e7: integer 1e-7 degrees, the exact path of proj.world()
    (docs/design/maps.md), so the pixels match the host's."""
    import c7map
    import gfx
    from c706.maps import maps_dir, open_dir
    from c706.maps.view import MapView
    packs = open_dir(maps_dir(root))
    s = gfx.Surface(320, 452)
    mv = MapView(packs, gfx, c7map)
    t0 = _ms()
    mv.render(s, 0, 0, 320, 452, int(lat_e7), int(lon_e7), zoom)
    ms = _dt(t0)
    emit("map_view", mv.tiles_drawn > 0, packs=len(packs), tiles=mv.tiles_drawn,
         features=mv.features, ms=ms, sha256=digest(s.buffer()),
         rows=row_digests(s.buffer(), 320 * 2))
    for p in packs:
        p.close()


def check_wifi():
    """The hotspot's modules import and its access point object builds
    without touching the radio (docs/design/wifi-admin.md). Nothing starts:
    QEMU has no Wi-Fi model, and WlanAp.ap_start() (network.WLAN, active) never
    returns there (tried 2026-12-29: the check timed out)."""
    out = {}
    try:
        from c706.hal.net import WlanAp
        from c706.wifi import hotspot, screen  # noqa: F401
        ap = WlanAp()
        out["radio_untouched"] = ap._ap is None and not ap.active
        ok = out["radio_untouched"]
    except Exception as e:  # noqa: BLE001
        ok = False
        out["error"] = "%s: %s" % (type(e).__name__, e)
    emit("wifi", ok, **out)
