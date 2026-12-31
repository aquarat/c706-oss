#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Boot the C706 image in Espressif's QEMU and check it (docs/design/qemu.md).

    tools/qemu.py selftest [--no-sd] [--boot-seconds N] [--report FILE]
    tools/qemu.py boot     [--no-sd] [--seconds N]   (start-up only, no self-check)

selftest:
 1. Makes a FAT32 SD card image holding tests/data/maps/oakham.c7m and starts
    the MAGENE_C706_QEMU image (tools/qemu.sh build) in QEMU, in the build
    container, with its console (UART1) on this process's pipes.
 2. Watches the start-up for --boot-seconds: c706_boot's start window, the app,
    any traceback, panic or reset, until the app runs or the REPL appears.
 3. Interrupts the app (Ctrl-C) if it runs, enters the raw REPL, sends
    firmware/qemu/selfcheck.py and runs its checks: memory and PSRAM, import of
    every frozen c706 module, a gfx drawing in a PSRAM surface compared with
    the host library's drawing (sha256 of the pixels), SD card write/read, a
    settings save and load, c7map tiles from the pack on the card compared with
    the host's rendering, and a MapView render.
 4. Prints a PASS/FAIL summary and writes build/qemu/selftest/report.json.
Exit status 0 when every check passed.

Needs: build/qemu/qemu/flash-16mb.bin (tools/qemu.sh build), QEMU
(tools/qemu.sh fetch), podman or docker with the build image, and the host
C library (tools/hostlib.sh, run here if missing).
"""

import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
QEMU_DIR = os.path.join(ROOT, "firmware", "qemu")
BUILD = os.path.join(ROOT, "build", "qemu")
QEMU_BIN = os.environ.get("C706_QEMU") or os.path.join(
    BUILD, "tool", "qemu", "bin", "qemu-system-xtensa")
PACK = os.path.join(ROOT, "tests", "data", "maps", "oakham.c7m")
SD_ROOT = "/sd"
CARD_PACK = "c706/maps/oakham.c7m"
CARD_SETTINGS = "c706/config/settings.json"  # a long file name on the card
SEEDED_BACKLIGHT = 33
OAKHAM = (52.6705, -0.7270)
# the map view takes integer 1e-7 degrees: proj.world() is exact with ints on
# the device's 32-bit floats, so the device and the host pixels must match
OAKHAM_E7 = (526705000, -7270000)
MAP_ZOOM = 15
TILE_SCALE_Q16 = 4096
TILE_COS, TILE_SIN = 14189, 8192  # 30 degrees in Q14


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# frozen modules not imported by the check: main/_boot start things, and
# webrepl_setup asks questions on the console
SKIP_IMPORT = ("main", "_boot", "webrepl_setup")


def frozen_modules(build=None):
    """Module names frozen into the image, from the build's frozen_content.c;
    without a build, every module of src/c706 plus c706_boot."""
    path = os.path.join(build or os.path.join(BUILD, "qemu"), "frozen_content.c")
    try:
        with open(path, errors="replace") as f:
            src = f.read()
    except OSError:
        src = ""
    i = src.find("const char mp_frozen_names[]")
    if i >= 0:
        block = src[i:src.find("};", i)]
        names = []
        for p in re.findall(r'"([^"]+)\\0"', block):
            if not p.endswith(".py"):
                continue
            n = p[:-3].replace("/", ".")
            if n.endswith(".__init__"):
                n = n[:-9]
            if n not in SKIP_IMPORT:
                names.append(n)
        if names:
            return names
    names = ["c706_boot"]
    base = os.path.join(ROOT, "src")
    for d, dirs, files in os.walk(os.path.join(base, "c706")):
        dirs[:] = sorted(x for x in dirs if x != "__pycache__")
        for f in sorted(files):
            if not f.endswith(".py"):
                continue
            rel = os.path.relpath(os.path.join(d, f), base)[:-3].replace(os.sep, ".")
            if rel.endswith(".__init__"):
                rel = rel[:-9]
            names.append(rel)
    return names


# ---- host references -----------------------------------------------------------


def _host_path():
    for p in (os.path.join(ROOT, "src"), os.path.join(ROOT, "sim", "hostmods"), QEMU_DIR):
        if p not in sys.path:
            sys.path.insert(0, p)


def ensure_hostlib():
    lib = os.environ.get("C706_GFXLIB") or os.path.join(ROOT, "build", "host", "libc706gfx.so")
    # always rebuild (incremental): the image was built from the current C core
    subprocess.run([os.path.join(ROOT, "tools", "hostlib.sh")], check=True,
                   stdout=subprocess.DEVNULL)
    return lib


def host_gfx_reference():
    _host_path()
    import gfx
    import selfcheck
    from c706 import fonts
    s = selfcheck.draw_scene(gfx, fonts.get("ui18"), fonts.get("num34"))
    return hashlib.sha256(bytes(s.buffer())).hexdigest()


def host_map_reference():
    """Inputs for check_map_tiles (tile list, style, origins) and the host digest."""
    _host_path()
    from array import array

    import c7map
    import gfx
    from c706.maps import proj, style
    from c706.maps.pack import Pack
    pack = Pack(PACK)
    li = pack.level_for(MAP_ZOOM)
    lev = pack.levels[li]
    x, y = proj.world(OAKHAM[0], OAKHAM[1])
    sh = 29 - lev.zoom
    tx0, ty0 = x >> sh, y >> sh
    tiles = []
    payloads = []
    origins = []
    for j in range(2):
        for i in range(2):
            p = pack.tile(li, tx0 + i, ty0 + j)
            if p is None:
                continue
            tiles.append([tx0 + i, ty0 + j, hashlib.sha256(bytes(p)).hexdigest()])
            payloads.append(p)
            origins += [(i * 200 - 40) * 256, (j * 200 + 30) * 256]
    st = bytes(style.table(pack.classes, MAP_ZOOM, "day"))
    s = gfx.Surface(320, 480)
    s.fill(0)
    c7map.render_tiles(s, payloads, array("i", origins), st, TILE_SCALE_Q16, TILE_COS, TILE_SIN)
    sha = hashlib.sha256(bytes(s.buffer())).hexdigest()
    pack.close()
    return {"li": li, "tiles": tiles, "style_hex": st.hex(), "origins": origins,
            "sha": sha}


def host_view_reference():
    _host_path()
    import c7map
    import gfx
    from c706.maps.pack import Pack
    from c706.maps.view import MapView
    pack = Pack(PACK)
    s = gfx.Surface(320, 452)
    MapView([pack], gfx, c7map).render(s, 0, 0, 320, 452, OAKHAM_E7[0], OAKHAM_E7[1], MAP_ZOOM)
    pack.close()
    import selfcheck
    return {"sha": hashlib.sha256(bytes(s.buffer())).hexdigest(),
            "rows": selfcheck.row_digests(bytes(s.buffer()), 320 * 2)}


# ---- QEMU process and console --------------------------------------------------


class Console:
    """UART1 of the guest through the QEMU process's stdin/stdout."""

    def __init__(self, cmd, log_path):
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, bufsize=0)
        self.buf = bytearray()
        self.cv = threading.Condition()
        self.log = open(log_path, "wb")
        self.t = threading.Thread(target=self._reader, daemon=True)
        self.t.start()

    def _reader(self):
        while True:
            d = self.proc.stdout.read1(4096) if hasattr(self.proc.stdout, "read1") \
                else os.read(self.proc.stdout.fileno(), 4096)
            if not d:
                break
            self.log.write(d)
            self.log.flush()
            with self.cv:
                self.buf += d
                self.cv.notify_all()
        with self.cv:
            self.cv.notify_all()

    def alive(self):
        return self.proc.poll() is None

    def wait_for(self, pat, start=0, timeout=10.0):
        """Index just past pat (bytes or compiled regex) at or after start, or -1."""
        end = time.time() + timeout
        with self.cv:
            while True:
                if isinstance(pat, bytes):
                    i = self.buf.find(pat, start)
                    if i >= 0:
                        return i + len(pat)
                else:
                    m = pat.search(self.buf, start)
                    if m:
                        return m.end()
                left = end - time.time()
                if left <= 0 or (self.proc.poll() is not None and not self.t.is_alive()):
                    return -1
                self.cv.wait(min(left, 0.2))

    def mark(self):
        with self.cv:
            return len(self.buf)

    def write(self, data, chunk=256, pause=0.005):
        for i in range(0, len(data), chunk):
            self.proc.stdin.write(data[i:i + chunk])
            self.proc.stdin.flush()
            if pause:
                time.sleep(pause)

    def text(self, start=0, end=None):
        with self.cv:
            return bytes(self.buf[start:end]).decode("utf-8", "replace")

    def close(self):
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.log.close()


def container_cmd(args):
    """Command line running firmware/qemu/run.sh ARGS in the build container."""
    run = [os.path.join(QEMU_DIR, "run.sh")] + args
    if os.environ.get("IDF_PATH"):
        return run
    engine = os.environ.get("C706_ENGINE", "podman")
    if shutil.which(engine) is None:
        raise SystemExit("qemu.py: %s not found" % engine)
    with open(os.path.join(ROOT, "firmware", "Dockerfile"), "rb") as f:
        tag = hashlib.sha256(f.read()).hexdigest()[:12]
    image = "localhost/c706-build:" + tag
    user = ["--userns=keep-id"] if engine == "podman" else ["--user", "%d:%d" % (os.getuid(), os.getgid())]
    return ([engine, "run", "--rm", "-i"] + user +
            ["-e", "HOME=/tmp", "-v", "%s:%s:z" % (ROOT, ROOT), "-w", ROOT,
             "--entrypoint", "/bin/bash", image, "-c",
             'source "${IDF_PATH:-/opt/esp/idf}/export.sh" >/dev/null 2>&1; exec "$@"',
             "bash"] + run)


def start_qemu(out, sd, seconds):
    b = os.path.join(BUILD, "qemu")
    img = os.path.join(b, "flash-16mb.bin")
    if not os.path.exists(img):
        raise SystemExit("qemu.py: no %s (run tools/qemu.sh build)" % img)
    if not os.path.exists(QEMU_BIN):
        raise SystemExit("qemu.py: no QEMU at %s (run tools/qemu.sh fetch)" % QEMU_BIN)
    args = ["--qemu", QEMU_BIN, "--image", img, "--elf", os.path.join(b, "micropython.elf"),
            "--out", out, "--console", "stdio", "--seconds", str(seconds)]
    if sd:
        args += ["--sd", sd]
    return Console(container_cmd(args), os.path.join(out, "console.log"))


# ---- start-up --------------------------------------------------------------------

PROMPT = b"\n>>> "
RE_FAIL = re.compile(rb"c706: app failed \((\d) of (\d)\)")


def watch_boot(con, seconds):
    """Watch the console until the REPL prompt or `seconds` pass. Returns a dict."""
    t0 = time.time()
    at = con.wait_for(PROMPT, 0, seconds)
    text = con.text()
    ev = {
        "seconds": round(time.time() - t0, 1),
        "repl": at >= 0,
        "starts": text.count("c706: starting app"),
        "panics": text.count("Guru Meditation"),
        "tracebacks": text.count("Traceback (most recent call last)"),
        "resets": text.count("c706: app failed (") + text.count("Rebooting..."),
        "policy_repl": ("app did not start" in text) or ("app failed 3 times" in text),
        "storage": [ln for ln in text.splitlines() if ln.startswith("storage:")],
        "hal": [ln for ln in text.splitlines() if ln.startswith("hal start:")],
        "errors": [ln for ln in text.splitlines()
                   if re.match(r"^[A-Za-z]*Error|^E \(\d+\)", ln)],
    }
    return ev


def boot_verdict(ev, sd):
    """With a card the app should come up and keep running; without one it may
    also fail, but then must end in the REPL through c706_boot's policy. A
    panic fails either way."""
    if ev["panics"]:
        return False, "panic"
    running = ev["starts"] == 1 and not ev["tracebacks"] and not ev["repl"]
    if running:
        return True, "app running after %.0f s" % ev["seconds"]
    if sd:
        return False, "app did not keep running (%d starts, %d tracebacks)" % (
            ev["starts"], ev["tracebacks"])
    if ev["repl"] and ev["policy_repl"] and ev["starts"] <= 3:
        why = "REPL after %d failed starts" % ev["starts"]
        if ev["errors"]:
            why += " (%s)" % ev["errors"][-1]
        return True, why
    return False, "no REPL through the start-up policy"


def to_repl(con, timeout=15.0):
    """Ctrl-C until the friendly REPL prompt appears."""
    end = time.time() + timeout
    while time.time() < end:
        m = con.mark()
        con.write(b"\x03")
        if con.wait_for(b">>> ", max(0, m - 8), 1.0) >= 0:
            return True
    return False


class RawRepl:
    def __init__(self, con):
        self.con = con

    def enter(self):
        m = self.con.mark()
        self.con.write(b"\r\x03\x03\x01")
        return self.con.wait_for(b"raw REPL; CTRL-B to exit\r\n>", m, 10) >= 0

    def soft_reset(self):
        m = self.con.mark()
        self.con.write(b"\x04")
        i = self.con.wait_for(b"soft reboot", m, 10)
        if i < 0:
            return False
        return self.con.wait_for(b"raw REPL; CTRL-B to exit\r\n>", i, 20) >= 0

    def exec(self, code, timeout=60.0):
        """Returns (stdout, stderr) text, or None on timeout."""
        m = self.con.mark()
        self.con.write(code.encode() + b"\x04")
        ok = self.con.wait_for(b"OK", m, 20)
        if ok < 0:
            return None
        e1 = self.con.wait_for(b"\x04", ok, timeout)
        if e1 < 0:
            return None
        e2 = self.con.wait_for(b"\x04", e1, 10)
        if e2 < 0:
            return None
        self.con.wait_for(b">", e2, 5)
        return self.con.text(ok, e1 - 1), self.con.text(e1, e2 - 1)


# run before the soft reset (which forgets c706_boot's state), so before
# selfcheck.py is sent: the app arms the task watchdog once hal.start() returned
WATCHDOG_CHECK = ("import c706_boot, json\n"
                  "a = c706_boot.watchdog_armed()\n"
                  "print('C706CHECK ' + json.dumps({'name': 'watchdog', 'ok': a, 'armed': a}))")


def run_check(raw, call, timeout=120.0):
    r = raw.exec(call, timeout)
    if r is None:
        return {"ok": False, "error": "timeout after %.0f s" % timeout}
    out, err = r
    res = None
    for ln in out.splitlines():
        if ln.startswith("C706CHECK "):
            res = json.loads(ln[10:])
    if res is None:
        res = {"ok": False, "error": (err.strip() or out.strip())[-800:]}
    elif err.strip():
        res["ok"] = False
        res["error"] = err.strip()[-800:]
    return res


def selftest(args):
    out = os.path.join(BUILD, "selftest" if args.sd else "selftest-nosd")
    os.makedirs(out, exist_ok=True)
    sd = None
    if args.sd:
        mkfat = _load("c706_mkfat", os.path.join(QEMU_DIR, "mkfat.py"))
        sd = os.path.join(out, "sd.img")
        with open(PACK, "rb") as f:
            img = mkfat.make(64, [(CARD_PACK, f.read()),
                                  (CARD_SETTINGS, b'{"backlight": %d}' % SEEDED_BACKLIGHT)])
        with open(sd, "wb") as f:
            f.write(img)

    report = {"checks": {}, "boot": None}
    ref = {}
    if not args.boot_only:
        ensure_hostlib()
        ref["gfx"] = host_gfx_reference()
        ref["map"] = host_map_reference()
        ref["map_view"] = host_view_reference()

    con = start_qemu(out, sd, args.seconds)
    try:
        ev = watch_boot(con, args.boot_seconds)
        ok, why = boot_verdict(ev, bool(sd))
        ev["ok"] = ok
        ev["verdict"] = why
        report["boot"] = ev
        if not args.boot_only:
            report["checks"] = run_checks(con, ref, bool(sd))
    finally:
        con.close()
    report["gdb"] = _lines(os.path.join(out, "gdb.log"), "qemu-gdb:")
    report["nrf_tx_bytes"] = _size(os.path.join(out, "uart2.log"))
    with open(args.report or os.path.join(out, "report.json"), "w") as f:
        json.dump(report, f, indent=1)
    return summary(report, out)


def run_checks(con, ref, sd):
    res = {}
    if not to_repl(con):
        res["repl"] = {"ok": False, "error": "no REPL after Ctrl-C"}
        return res
    raw = RawRepl(con)
    if not raw.enter():
        res["repl"] = {"ok": False, "error": "raw REPL not entered"}
        return res
    # before the soft reset, which forgets c706_boot's state: the app armed
    # the task watchdog (it never fires in QEMU, so only the arming is seen)
    res["watchdog"] = run_check(raw, WATCHDOG_CHECK)
    # soft reset: a fresh heap with nothing imported (main.py does not run
    # after a soft reset from the raw REPL, so the app stays stopped)
    if not raw.soft_reset():
        res["repl"] = {"ok": False, "error": "no raw REPL after the soft reset"}
        return res
    with open(os.path.join(QEMU_DIR, "selfcheck.py")) as f:
        src = f.read()
    r = raw.exec(src, 30)
    if r is None or r[1].strip():
        res["repl"] = {"ok": False, "error": "selfcheck.py: %r" % (r,)}
        return res
    res["imports"] = run_check(raw, "check_imports(%r)" % (frozen_modules(),), 300)
    res["memory"] = run_check(raw, "check_info()")
    res["boot_state"] = run_check(raw, "check_boot_state()")
    g = run_check(raw, "check_gfx()")
    if g.get("sha256") and g.get("sha256") != ref["gfx"]:
        g["ok"] = False
        g["error"] = "differs from the host library's drawing"
    g["host_sha256"] = ref["gfx"]
    res["gfx"] = g
    if sd:
        res["mount"] = run_check(raw, "check_mount()")
        res["storage"] = run_check(raw, "check_storage(%r)" % SD_ROOT)
        res["settings"] = run_check(raw, "check_settings(%r, %d)" % (SD_ROOT, SEEDED_BACKLIGHT))
        res["runtime"] = run_check(raw, "check_runtime(%r)" % SD_ROOT)
        m = ref["map"]
        res["map_tiles"] = run_check(raw, "check_map_tiles(%r, %d, %r, %r, %r, %d, %d, %d, %r)" % (
            SD_ROOT + "/" + CARD_PACK, m["li"], m["tiles"], m["style_hex"], m["origins"],
            TILE_SCALE_Q16, TILE_COS, TILE_SIN, m["sha"]), 180)
        v = run_check(raw, "check_map_view(%r, %r, %r, %d)" % (
            SD_ROOT, OAKHAM_E7[0], OAKHAM_E7[1], MAP_ZOOM), 180)
        # a failure when different: with integer 1e-7 degree coordinates the
        # projection is exact on the device's 32-bit floats as well
        hv = ref["map_view"]
        v["same_as_host"] = v.get("sha256") == hv["sha"]
        if not v["same_as_host"]:
            v["ok"] = False
        rows = v.pop("rows", None) or []
        v["rows_differing"] = sum(1 for a, b in zip(rows, hv["rows"]) if a != b)
        res["map_view"] = v
    else:
        res["runtime"] = run_check(raw, "check_runtime(None)")
    res["wifi"] = run_check(raw, "check_wifi()")
    # The watchdog check sees only that it is armed: machine.WDT (the IDF task
    # watchdog on timer group 0) never fires in this QEMU (a Python loop ran
    # 60 s past a 2 s timeout).
    con.write(b"\x02")
    return res


def _lines(path, prefix):
    try:
        with open(path, errors="replace") as f:
            return [ln.strip() for ln in f if ln.startswith(prefix)]
    except OSError:
        return []


def _size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return None


def summary(report, out):
    rows = []
    b = report["boot"]
    if b is not None:
        rows.append(("boot", b["ok"], b["verdict"]))
    for name, r in report["checks"].items():
        detail = r.get("error") or ""
        if not detail:
            if name == "memory":
                detail = "PSRAM heap %d KB, gc free %d KB, %s" % (
                    r.get("psram_bytes", 0) // 1024, r["gc_free"] // 1024, r.get("machine"))
            elif name == "imports":
                detail = "%d modules, %d failed, %d ms" % (r["count"], len(r["failed"]), r["ms"])
            elif name == "gfx":
                detail = "sha %s.. psram=%s %d ms" % (r["sha256"][:12], r.get("psram"), r["ms"])
            elif name == "map_tiles":
                detail = "%s features, same pixels as the host" % r.get("features")
            elif name == "map_view":
                detail = "%s tiles, %s features, %s" % (
                    r.get("tiles"), r.get("features"),
                    "same pixels as the host" if r.get("same_as_host") else
                    "%s of 452 rows differ from the host" % r.get("rows_differing"))
            elif name == "storage":
                detail = "1 MB written and read back"
            elif name == "mount":
                detail = "%s at %s MHz" % (r.get("path"), (r.get("freq") or 0) // 1000000)
            elif name == "settings":
                detail = "saved and loaded %s" % (r.get("got"),)
            elif name == "boot_state":
                detail = "failures=%s" % r.get("failures")
            elif name == "watchdog":
                detail = "armed=%s (QEMU's WDT never fires)" % r.get("armed")
            elif name == "wifi":
                detail = "hotspot modules import, radio untouched (no Wi-Fi in QEMU)"
            elif name == "runtime":
                cl = r.get("crashlog") or {}
                detail = "reset %s, pm %s, usb_host %s, crash log %s: boot %s, %s records" % (
                    r.get("reset_name"), r.get("pm"), r.get("usb_host"), cl.get("store"),
                    cl.get("boot"), cl.get("records"))
                if r.get("evlog"):
                    detail += ", event log %s lines" % r["evlog"].get("lines")
        if name == "imports" and r.get("failed"):
            detail += " " + "; ".join("%s (%s)" % (n, e) for n, e in r["failed"][:5])
        rows.append((name, r.get("ok"), detail))
    print("QEMU self-check (%s)" % out)
    for name, ok, detail in rows:
        print("  %-11s %s  %s" % (name, "PASS" if ok else "FAIL", detail))
    for ln in report.get("gdb", []):
        print("  " + ln)
    allok = all(ok for _, ok, _ in rows) and bool(rows)
    print("RESULT: %s" % ("PASS" if allok else "FAIL"))
    return 0 if allok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("selftest", "boot"):
        p = sub.add_parser(name)
        p.add_argument("--no-sd", dest="sd", action="store_false",
                       help="no SD card (the eMMC is missing)")
        p.add_argument("--boot-seconds", type=float, default=30.0,
                       help="how long to watch the start-up")
        p.add_argument("--seconds", type=int, default=900,
                       help="QEMU is stopped after this long in any case")
        p.add_argument("--report", help="JSON report path")
    a = ap.parse_args(argv)
    a.boot_only = a.cmd == "boot"
    return selftest(a)


if __name__ == "__main__":
    sys.exit(main())
