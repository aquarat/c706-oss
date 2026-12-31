#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""First-power-on toolkit for the Magene C706 (docs/hardware/bring-up.md).

  tools/bringup.py backup   -p PORT            full 32 MB flash read twice, verified,
                                               split into the vendor partitions
  tools/bringup.py verify-backup [DIR]
  tools/bringup.py flash    -p PORT [--image IMG]   refuses without a verified backup
  tools/bringup.py restore  -p PORT [--full | --everything] [--from DIR]
  tools/bringup.py selftest -p PORT [--no-ask] [--steps a,b] [--sim]
  tools/bringup.py capture  -p PORT KIND [--seconds N] [--types 34,11] [--targets NAME,..] [--sim]
  tools/bringup.py pull     -p PORT [--out DIR] [--delete]
  tools/bringup.py summary  REPORT.json
  tools/bringup.py decode-nrf CAPTURE.txt
  tools/bringup.py crashlog (-p PORT | FILE | --flash -p PORT)
  tools/bringup.py firstday -p PORT            backup, flash, self-test, pull, summary

Files off the device go through the MicroPython raw REPL on the
USB-Serial-JTAG port (no USB mass storage in this firmware). Backups go to
backups/ (gitignored); pulled files to backups/bringup-out/<stamp>/ (see
docs/hardware/bring-up.md). --fake-flash FILE runs the flash commands against
a file standing in for the flash (tests, rehearsal).
"""

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
SRC = os.path.join(ROOT, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

import flash  # noqa: E402
import bringup_summary  # noqa: E402

BACKUP_ROOT = os.path.join(ROOT, "backups")
OUT_ROOT = os.path.join(ROOT, "backups", "bringup-out")
FLASH_SIZE = 0x2000000
REMOTE_ROOT = "/sd"
REMOTE_DIRS = ("c706/diag", "c706/logs")
MARK_REPORT = "C706DIAG-REPORT "


class BringupError(Exception):
    pass


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(1 << 20)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


# ---- backup ---------------------------------------------------------------------------


def _tool(a, echo):
    return flash.make_tool(a, echo)


def take_backup(tool, root=BACKUP_ROOT, size=FLASH_SIZE, reads=2, echo=print, stamp=None):
    """Read the whole flash `reads` times (a third time if two disagree), keep
    one copy, split it into the partitions, write manifest.json. Returns the
    backup directory. Raises when no two reads agree."""
    stamp = stamp or time.strftime("vendor-%Y%m%d-%H%M%S")
    d = os.path.join(root, stamp)
    os.makedirs(d, exist_ok=True)
    paths = []
    shas = []
    for i in range(reads):
        p = os.path.join(d, "read-%d.bin" % (i + 1))
        echo("reading the whole flash (%d MB), pass %d of %d" % (size >> 20, i + 1, reads))
        tool.read(0, size, p)
        if os.path.getsize(p) != size:
            raise BringupError("read %d returned %d bytes, expected %d" % (i + 1, os.path.getsize(p), size))
        paths.append(p)
        shas.append(sha256_file(p))
    agree = None
    for i in range(len(shas)):
        for j in range(i + 1, len(shas)):
            if shas[i] == shas[j]:
                agree = i
    if agree is None:
        p = os.path.join(d, "read-%d.bin" % (len(paths) + 1))
        echo("the reads differ; reading a third time")
        tool.read(0, size, p)
        paths.append(p)
        shas.append(sha256_file(p))
        for i in range(len(shas) - 1):
            if shas[i] == shas[-1]:
                agree = i
    if agree is None:
        raise BringupError("no two flash reads agree (%s); the files are kept in %s for inspection"
                           % (", ".join(s[:12] for s in shas), d))
    full = os.path.join(d, "full.bin")
    os.replace(paths[agree], full)
    for i, p in enumerate(paths):
        if i != agree and os.path.exists(p):
            os.remove(p)
    with open(full, "rb") as f:
        data = f.read()
    base, ents = flash.parse_parttable(data[:0x10000])
    if base is None:
        raise BringupError("no partition table in the backup's first 64 KB")
    man = {"kind": "c706-vendor-backup", "stamp": stamp, "flash_size": size,
           "reads": shas, "sha256": sha256(data), "table_base": base, "regions": {}}

    def region(name, off, n):
        fn = "%s.bin" % name
        chunk = data[off:off + n]
        with open(os.path.join(d, fn), "wb") as f:
            f.write(chunk)
        man["regions"][name] = {"file": fn, "offset": off, "size": n, "sha256": sha256(chunk)}

    region("bootloader", 0, base)
    region("partition-table", base, 0xC00)
    for name, e in ents.items():
        if e["off"] + e["size"] > size:
            raise BringupError("partition %s ends beyond the flash" % name)
        region(name, e["off"], e["size"])
        man["regions"][name]["type"] = e["type"]
        man["regions"][name]["subtype"] = e["sub"]
    od = flash.otadata_part(ents)
    if od:
        sel = flash.otadata_selected(data[od["off"]:od["off"] + od["size"]], flash.ota_app_count(ents))
        man["otadata_selected"] = "ota_%d" % sel if sel is not None else None
    apps = {}
    for name, e in ents.items():
        if e["type"] == 0:
            try:
                info = flash.image_info(data[e["off"]:e["off"] + 4096])
                apps[name] = dict((k, info.get(k)) for k in ("app_version", "project_name", "idf_ver",
                                                             "chip_id", "flash_size"))
            except flash.FlashError as ex:
                apps[name] = {"error": str(ex)}
    man["apps"] = apps
    man["verified"] = True
    with open(os.path.join(d, "manifest.json"), "w") as f:
        json.dump(man, f, indent=2, sort_keys=True)
        f.write("\n")
    echo("backup verified: %s (sha256 %s, otadata selects %s)" % (
        d, man["sha256"][:16], man.get("otadata_selected") or "nothing (ota_0)"))
    for name, info in apps.items():
        echo("  %s: %s" % (name, info))
    return d


def verify_backup(d):
    """[] when the backup in d is complete and every file matches the manifest."""
    problems = []
    mp = os.path.join(d, "manifest.json")
    if not os.path.exists(mp):
        return ["no manifest.json in %s" % d]
    with open(mp) as f:
        man = json.load(f)
    full = os.path.join(d, "full.bin")
    if not os.path.exists(full):
        problems.append("full.bin missing")
    elif os.path.getsize(full) != man["flash_size"] or sha256_file(full) != man["sha256"]:
        problems.append("full.bin does not match the manifest")
    if len(man.get("reads") or []) < 2 or man["reads"].count(man["sha256"]) < 2:
        problems.append("fewer than two flash reads agreed")
    for name, r in man.get("regions", {}).items():
        p = os.path.join(d, r["file"])
        if not os.path.exists(p) or sha256_file(p) != r["sha256"]:
            problems.append("%s does not match the manifest" % r["file"])
    for need in ("ota_0", "otadata", "bootloader", "partition-table"):
        if need not in man.get("regions", {}):
            problems.append("no %s in the backup" % need)
    return problems


def find_backup(root=BACKUP_ROOT):
    """Newest backup directory that verifies, or None."""
    if not os.path.isdir(root):
        return None
    for name in sorted(os.listdir(root), reverse=True):
        d = os.path.join(root, name)
        if name.startswith("vendor-") and os.path.isdir(d) and not verify_backup(d):
            return d
    return None


def _manifest(d):
    with open(os.path.join(d, "manifest.json")) as f:
        return json.load(f)


def check_same_device(tool, d, echo=print):
    """The device's bootloader + partition table must equal the backup's."""
    man = _manifest(d)
    n = man["table_base"] + 0xC00
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "head.bin")
        tool.read(0, n, p)
        with open(p, "rb") as f:
            head = f.read()
    with open(os.path.join(d, "full.bin"), "rb") as f:
        want = f.read(n)
    if head != want:
        raise BringupError("the device's bootloader / partition table differ from backup %s" % d)
    echo("device matches backup %s (bootloader and partition table)" % os.path.basename(d))


def flash_args(a):
    out = []
    if a.fake_flash:
        out += ["--fake-flash", a.fake_flash]
    else:
        out += ["-p", a.port]
    if a.esptool:
        out += ["--esptool", a.esptool]
    if a.no_stub:
        out += ["--no-stub"]
    return out


def cmd_backup(a, echo=print):
    tool = _tool(a, echo)
    take_backup(tool, a.backup_root, a.flash_size, echo=echo)
    return 0


def cmd_verify(a, echo=print):
    d = a.dir or find_backup(a.backup_root)
    if d is None:
        echo("no verified backup under %s" % a.backup_root)
        return 1
    problems = verify_backup(d)
    for p in problems:
        echo("ERROR: " + p)
    echo("%s: %s" % (d, "verified" if not problems else "NOT usable"))
    return 1 if problems else 0


def cmd_flash(a, echo=print):
    d = a.backup or find_backup(a.backup_root)
    if d is None:
        raise BringupError("no verified vendor backup under %s: run `tools/bringup.py backup` first; "
                           "nothing was written" % a.backup_root)
    problems = verify_backup(d)
    if problems:
        raise BringupError("backup %s does not verify (%s); nothing was written" % (d, "; ".join(problems)))
    tool = _tool(a, echo)
    if not a.other_device:
        check_same_device(tool, d, echo)
    args = ["flash"] + flash_args(a) + ["--image", a.image, "--backup-dir", os.path.join(d, "flashpy")]
    if a.dry_run:
        args.append("--dry-run")
    rc = flash.main(args, echo)
    if rc != 0:
        raise BringupError("tools/flash.py flash failed (%d)" % rc)
    return 0


RESTORE_SETS = {
    # our image went into the slot the vendor does not run from (decision
    # 261228-181031-05): the vendor's otadata alone makes the stock bootloader
    # boot the untouched vendor slot again (8 KB; review first-flash-review-2 F1)
    "otadata": ("otadata",),
    "ota": ("ota_0", "otadata"),
    "full": ("ota_0", "ota_1", "otadata", "nvs", "phy_init", "coredump"),
}


def cmd_restore(a, echo=print):
    d = a.backup or find_backup(a.backup_root)
    if d is None:
        raise BringupError("no verified vendor backup under %s" % a.backup_root)
    problems = verify_backup(d)
    if problems:
        raise BringupError("backup %s does not verify: %s" % (d, "; ".join(problems)))
    man = _manifest(d)
    tool = _tool(a, echo)
    if a.everything:
        if not a.yes_everything:
            raise BringupError("--everything rewrites the bootloader and partition table too; "
                               "add --yes-everything to confirm")
        plan = [("full", 0, os.path.join(d, "full.bin"))]
    else:
        check_same_device(tool, d, echo)
        names = RESTORE_SETS["full" if a.full else ("otadata" if a.otadata_only else "ota")]
        plan = []
        for n in names:
            r = man["regions"].get(n)
            if r is not None:
                plan.append((n, r["offset"], os.path.join(d, r["file"])))
    echo("restoring %s from %s (vendor otadata selected %s)" % (
        ", ".join(p[0] for p in plan), d, man.get("otadata_selected") or "nothing (ota_0)"))
    if a.dry_run:
        return 0
    for name, off, path in plan:
        tool.write(off, path)
    if a.verify:
        with tempfile.TemporaryDirectory() as td:
            for name, off, path in plan:
                p = os.path.join(td, name + ".bin")
                tool.read(off, os.path.getsize(path), p)
                if sha256_file(p) != sha256_file(path):
                    raise BringupError("read-back of %s differs from the backup" % name)
                echo("verified %s" % name)
    tool.reset()
    echo("done: vendor firmware restored, device reset")
    return 0


# ---- device session -------------------------------------------------------------------


def open_repl(a, echo=print, fresh=True):
    import bringup_repl as R
    t = getattr(a, "transport", None) or R.Serial(a.port)
    r = R.RawRepl(t, echo)
    r.enter()
    if getattr(r, "in_window", False):
        # stopped in c706_boot's start window: the app never ran this boot, so
        # no reboot is needed. Rebooting would not work where opening the port
        # resets the ESP (macOS, 2026-12-28): the one-shot REPL request is used
        # by the reset and the reopen starts the app again.
        fresh = False
    if fresh and not getattr(a, "transport", None):
        echo("rebooting into the REPL (app not started)")
        t.write(b"import c706_boot, machine\nc706_boot.request_repl()\nmachine.reset()\n\x04")
        time.sleep(0.5)
        t.close()
        end = time.time() + 20
        while time.time() < end:
            time.sleep(1.0)
            try:
                t = R.Serial(a.port)
                break
            except OSError:
                continue
        else:
            raise BringupError("the port did not come back after the reset")
        time.sleep(1.5)
        r = R.RawRepl(t, echo)
        r.enter()
    return r


class _Answers:
    """Forwards y / n lines typed on the host's terminal to the device."""

    def __init__(self, repl):
        import queue
        import threading
        self.q = queue.Queue()
        self.repl = repl
        if sys.stdin is not None and sys.stdin.isatty():
            th = threading.Thread(target=self._read, daemon=True)
            th.start()

    def _read(self):
        for line in sys.stdin:
            s = line.strip()[:1]
            if s:
                self.q.put(s)

    def poll(self):
        while not self.q.empty():
            self.repl.send(self.q.get().encode())


def _out_dir(a):
    d = os.path.join(a.out or OUT_ROOT, time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(d, exist_ok=True)
    return d


def run_selftest_on_device(r, opts, echo=print, poll=None):
    """Run c706.diag.run(**opts) in the raw REPL; returns the report (dict)."""
    code = "import c706.diag\nc706.diag.run(**%r)\n" % (opts,)
    report = [None]

    def line(ln):
        if ln.startswith(MARK_REPORT):
            report[0] = json.loads(ln[len(MARK_REPORT):])
        else:
            echo(ln)

    out, err = r.exec_stream(code, line, idle_timeout=400, poll=poll)
    if err.strip():
        echo(err.strip())
    if report[0] is None:
        raise BringupError("the self-test printed no report (see the output above)")
    return report[0]


def pull(r, out_dir, root=REMOTE_ROOT, delete=False, echo=print):
    got = []
    for sub in REMOTE_DIRS:
        for path, size in r.listdir(root.rstrip("/") + "/" + sub):
            rel = path[len(root.rstrip("/")) + 1:]
            local = os.path.join(out_dir, rel)
            echo("pull %s (%d bytes)" % (path, size))
            r.get(path, local)
            got.append(local)
            if delete and "/cap/" in path:
                r.remove(path)
    return got


def cmd_selftest(a, echo=print):
    opts = {"interactive": not a.no_ask}
    if a.steps:
        opts["steps"] = tuple(a.steps.split(","))
    if a.skip:
        opts["skip"] = tuple(a.skip.split(","))
    if a.gnss_fix_s is not None:
        opts["gnss_fix_s"] = a.gnss_fix_s
    if a.retry_hung:
        opts["retry_hung"] = True
    out_dir = _out_dir(a)
    if a.sim:
        import bringup_sim
        rep = bringup_sim.run(os.path.join(out_dir, "simwork"), "selftest", echo=echo, **opts)
    else:
        opts["host_utc"] = int(time.time())
        opts["usb_host"] = True
        r = open_repl(a, echo, fresh=not a.no_reboot)
        ans = _Answers(r)
        echo("self-test running; answer questions with keys A (yes) / B (no) on the device, "
             "or type y / n and Enter here")
        rep = run_selftest_on_device(r, opts, echo, ans.poll)
        pull(r, out_dir, a.remote_root, echo=echo)
        r.exit()
    path = os.path.join(out_dir, "report.json")
    with open(path, "w") as f:
        json.dump(rep, f, indent=2, sort_keys=True)
    echo("")
    echo(bringup_summary.format_summary(rep))
    echo("")
    echo("report: %s" % path)
    return 0


def cmd_capture(a, echo=print):
    opts = {}
    if a.types:
        opts["types"] = tuple(int(x) for x in a.types.split(","))
    if a.targets:
        opts["targets"] = tuple(a.targets.split(","))
    if a.cap:
        opts["cap"] = a.cap
    out_dir = _out_dir(a)
    if a.sim:
        import bringup_sim
        res = bringup_sim.run(os.path.join(out_dir, "simwork"), a.kind, a.seconds, echo=echo,
                              sim_kw={"quarq": True}, **opts)
        echo(json.dumps(res))
        if res.get("path"):
            shutil.copy(res["path"], out_dir)
        return 0
    r = open_repl(a, echo, fresh=not a.no_reboot)
    code = "import c706.diag\nc706.diag.capture(%r, %d, **%r)\n" % (a.kind, a.seconds, opts)
    r.exec_stream(code, echo, idle_timeout=a.seconds + 120)
    pull(r, out_dir, a.remote_root, echo=echo)
    r.exit()
    echo("files in %s" % out_dir)
    return 0


def cmd_pull(a, echo=print):
    out_dir = _out_dir(a)
    r = open_repl(a, echo, fresh=False)
    pull(r, out_dir, a.remote_root, delete=a.delete, echo=echo)
    r.exit()
    echo("files in %s" % out_dir)
    return 0


def cmd_summary(a, echo=print):
    with open(a.report) as f:
        rep = json.load(f)
    if a.json:
        echo(json.dumps(bringup_summary.summarize(rep), indent=2))
    else:
        echo(bringup_summary.format_summary(rep))
    return 0


# ---- decoders --------------------------------------------------------------------------


def _frame_name(dir_, type_, cmd, p):
    sub = p[0] if p else None
    if cmd == 0x00 and sub == 0x52:
        return "battery %d mV %d %%" % (p[4] | p[5] << 8, p[6]) if len(p) >= 7 else "battery"
    if cmd == 0x00 and sub == 0x53:
        return "RTC"
    if cmd == 0x10 and sub == 0x49:
        return "key %s evt %d" % ("ABCDE"[p[1]] if p[1] < 5 else p[1], p[6]) if len(p) >= 7 else "key"
    if cmd == 0x10 and sub == 0xE2:
        return "control E2 %02X %02X val %d" % (p[1], p[2], p[5]) if len(p) >= 6 else "control"
    if cmd == 0x10 and sub == 0xE1:
        return "ANT scan %d s" % (p[3] | p[4] << 8) if len(p) >= 5 else "ANT scan"
    if cmd == 0x10 and sub == 0xF0:
        return "status F0 %02X" % p[2] if len(p) >= 3 else "status F0"
    if cmd == 0x10 and sub == 0xF1:
        return "sensor %02X" % p[1] if len(p) >= 2 else "sensor"
    if cmd == 0x10 and sub == 0xF3:
        return "ANT scan result"
    if cmd == 0x01 and sub == 0x17:
        return "ANT channel type %d status %d" % (p[1], p[5]) if len(p) >= 6 else "ANT channel"
    if cmd == 0x01 and sub == 0x01:
        return "nRF version %d.%d.%d" % (p[7], p[8], p[9]) if len(p) >= 10 else "version"
    if cmd == 0x01 and sub == 0x24:
        return "slave-mode query"
    if cmd not in (0, 1, 0x10):
        return "ANT page type %d page %02X" % (cmd, sub if sub is not None else 0)
    return ""


def decode_nrf_text(text):
    """Frames from an nRF capture: [{ms, dir, type, cmd, payload (hex), name}]."""
    from c706.devices.nrf import FrameParser
    parsers = {"<": FrameParser(), ">": FrameParser()}
    out = []
    for ln in text.splitlines():
        if ln.startswith("#") or ln.startswith("C706DIAG-CAP"):
            if ln.startswith("C706DIAG-CAP nrf "):
                ln = ln[len("C706DIAG-CAP nrf "):]
            else:
                continue
        parts = ln.split(" ", 2)
        if len(parts) < 3 or parts[1] not in parsers:
            continue
        try:
            ms = int(parts[0])
            data = bytes.fromhex(parts[2])
        except ValueError:
            continue
        for dir_, type_, cmd, p in parsers[parts[1]].feed(data):
            out.append({"ms": ms, "dir": parts[1], "type": type_, "cmd": cmd,
                        "payload": " ".join("%02X" % b for b in p),
                        "name": _frame_name(parts[1], type_, cmd, p)})
    return out


def cmd_decode_nrf(a, echo=print):
    with open(a.file) as f:
        frames = decode_nrf_text(f.read())
    for fr in frames:
        echo("%8d %s t%d c%02X %-40s %s" % (fr["ms"], fr["dir"], fr["type"], fr["cmd"],
                                           fr["payload"], fr["name"]))
    echo("%d frames" % len(frames))
    return 0


def decode_crashlog(data, kind="file"):
    """Records of a crash ring (file from the eMMC, or the 64 KB coredump partition)."""
    from c706.diag import crashlog as CL

    class _Mem:
        def __init__(self, b):
            self.b = bytearray(b)

        def ioctl(self, cmd, arg):
            return len(self.b) // CL.PART_BLOCK

        def readblocks(self, n, buf):
            buf[:] = self.b[n * CL.PART_BLOCK:n * CL.PART_BLOCK + len(buf)]

    if kind == "flash":
        store = CL.PartStore(_Mem(data))
    else:
        with tempfile.NamedTemporaryFile(delete=False) as f:
            f.write(data)
            tmp = f.name
        try:
            store = CL.FileStore(tmp)
            log = CL.CrashLog(store)
            return log.summary(), log.records()
        finally:
            os.remove(tmp)
    log = CL.CrashLog(store)
    return log.summary(), log.records()


def cmd_crashlog(a, echo=print):
    if a.file:
        with open(a.file, "rb") as f:
            data = f.read()
        kind = "flash" if len(data) == 0x10000 else "file"
    elif a.flash:
        tool = _tool(a, echo)
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "coredump.bin")
            tool.read(0x10000, 0x10000, p)
            with open(p, "rb") as f:
                data = f.read()
        kind = "flash"
    else:
        r = open_repl(a, echo, fresh=False)
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "crash.ring")
            r.get(a.remote_root.rstrip("/") + "/c706/logs/crash.ring", p)
            with open(p, "rb") as f:
                data = f.read()
        r.exit()
        kind = "file"
    summary, recs = decode_crashlog(data, kind)
    echo(json.dumps(summary, indent=2))
    elves = {}
    for rec in recs:
        echo("#%s boot %s +%s ms %s: %s" % (rec.get("seq"), rec.get("boot"), rec.get("up_ms"),
                                            rec.get("kind"), rec.get("msg")))
        if rec.get("tb"):
            echo("    " + rec["tb"].replace("\n", "\n    "))
        if rec.get("kind") == "panic" and isinstance(rec.get("data"), dict):
            for line in panic_lines(rec["data"], getattr(a, "elf", None), elves):
                echo("    " + line)
        elif rec.get("data"):
            echo("    data: %s" % json.dumps(rec["data"]))
    return 0


# ---- panic records (decision 261228-213515-44) -----------------------------------------

ADDR2LINE = "xtensa-esp32s3-elf-addr2line"


def elf_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def find_elf(prefix, given=None, cache=None):
    """(path, matches) of the ELF for a panic record whose ELF SHA-256 starts
    with prefix: `given`, else the build's or the release artifact's."""
    cache = {} if cache is None else cache
    cands = [given] if given else [
        os.path.join(ROOT, "build", "firmware", "micropython.elf"),
        os.path.join(ROOT, "firmware", "out", "c706-micropython.elf")]
    first = None
    for p in cands:
        if not p or not os.path.exists(p):
            continue
        if p not in cache:
            cache[p] = elf_sha256(p)
        if first is None:
            first = p
        if prefix and cache[p].startswith(prefix):
            return p, True
    return first, False if first else None


def panic_lines(d, elf=None, cache=None):
    """Human lines for a panic record's data, ending with the addr2line command."""
    out = ["reason %s (exccause %s%s), pc %s, excvaddr %s, core %s, task %s, other core %s"
           % (d.get("reason"), d.get("exccause"), ", pseudo" if d.get("pseudo") else "",
              d.get("pc"), d.get("excvaddr"), d.get("core"), d.get("task"), d.get("other_task"))]
    if d.get("details"):
        out.append("details: %s" % d["details"])
    out.append("reset cause %s, uptime %s ms, crashed boot %s, panics since read %s"
               % (d.get("cause"), d.get("up_ms"), d.get("crashed_boot"), d.get("count")))
    bt = d.get("bt") or []
    tail = " (corrupted)" if d.get("bt_corrupt") else " (continues)" if d.get("bt_more") else ""
    out.append("backtrace: %s%s" % (" ".join(bt), tail))
    last = d.get("last")
    if last:
        out.append("last heartbeat: %s" % json.dumps(last))
    prefix = d.get("elf")
    path, match = find_elf(prefix, elf, cache)
    out.append("firmware ELF SHA-256 %s... (running image at read-out: %s)"
               % (prefix, (d.get("fw") or {}).get("elf")))
    if path is None:
        out.append("no ELF here: build the image of that SHA (tools/build.sh) to decode")
        return out
    if not match:
        out.append("WARNING: %s does not match that SHA; the lines below may be wrong" % path)
    if not bt:
        return out
    cmd = [ADDR2LINE, "-pfiaC", "-e", path] + bt
    out.append("decode: " + " ".join(cmd))
    exe = shutil.which(ADDR2LINE)
    if exe is None:
        out.append("(addr2line is in the build container: tools/build.sh --shell)")
        return out
    import subprocess
    r = subprocess.run(cmd, capture_output=True, text=True)
    for ln in r.stdout.splitlines():
        out.append("  " + ln)
    return out


def cmd_firstday(a, echo=print):
    def ask(q):
        if a.yes:
            return True
        return input(q + " [y/N] ").strip().lower().startswith("y")

    if find_backup(a.backup_root) is None:
        echo("step 1: full flash backup (two reads, about 5-10 minutes)")
        cmd_backup(a, echo)
    else:
        echo("step 1: verified backup exists: %s" % find_backup(a.backup_root))
    if not ask("step 2: write c706-micropython to ota_0?"):
        return 0
    cmd_flash(a, echo)
    echo("waiting for the device to boot")
    time.sleep(8)
    echo("step 3: self-test")
    cmd_selftest(a, echo)
    return 0


# ---- CLI ------------------------------------------------------------------------------


def build_parser():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    def dev(p):
        p.add_argument("-p", "--port", help="serial port (USB-Serial-JTAG), e.g. /dev/ttyACM0")
        p.add_argument("--esptool", help="esptool command (default: python -m esptool)")
        p.add_argument("--no-stub", action="store_true")
        p.add_argument("--fake-flash", metavar="FILE", help="a file standing in for the flash")
        p.add_argument("--backup-root", default=BACKUP_ROOT)
        p.add_argument("--flash-size", type=lambda s: int(s, 0), default=FLASH_SIZE)
        p.add_argument("--dry-run", action="store_true")

    def repl(p):
        p.add_argument("-p", "--port")
        p.add_argument("--out", help="where pulled files go (default backups/bringup-out/)")
        p.add_argument("--remote-root", default=REMOTE_ROOT)
        p.add_argument("--no-reboot", action="store_true",
                       help="do not reboot into a fresh REPL first")

    p = sub.add_parser("backup", help="read the whole flash twice, verify, split into partitions")
    dev(p)
    p = sub.add_parser("verify-backup", help="check a backup against its manifest")
    p.add_argument("dir", nargs="?")
    p.add_argument("--backup-root", default=BACKUP_ROOT)
    p = sub.add_parser("flash", help="write the firmware to ota_0 (needs a verified backup)")
    dev(p)
    p.add_argument("--image", default=flash.DEFAULT_IMAGE)
    p.add_argument("--backup", help="backup directory (default: newest verified)")
    p.add_argument("--other-device", action="store_true",
                   help="allow a device whose bootloader/table differ from the backup")
    p = sub.add_parser("restore", help="write the vendor firmware back")
    dev(p)
    p.add_argument("--backup", help="backup directory (default: newest verified)")
    p.add_argument("--otadata-only", action="store_true",
                   help="only otadata: boots the untouched vendor slot again (the usual way back)")
    p.add_argument("--full", action="store_true", help="ota_0, ota_1, otadata, nvs, phy_init, coredump")
    p.add_argument("--everything", action="store_true", help="the whole 32 MB image")
    p.add_argument("--yes-everything", action="store_true")
    p.add_argument("--no-verify", dest="verify", action="store_false")
    p = sub.add_parser("selftest", help="run the on-device self-test and summarise it")
    repl(p)
    p.add_argument("--no-ask", action="store_true", help="no questions (visual checks unconfirmed)")
    p.add_argument("--steps")
    p.add_argument("--skip")
    p.add_argument("--gnss-fix-s", type=int)
    p.add_argument("--retry-hung", action="store_true")
    p.add_argument("--sim", action="store_true", help="run in the simulator instead")
    p = sub.add_parser("capture", help="run a capture mode and pull the file")
    repl(p)
    p.add_argument("kind", choices=("nrf", "gnss", "ant", "ble"))
    p.add_argument("--seconds", type=int, default=120)
    p.add_argument("--types", help="ANT+ device types, e.g. 34,11")
    p.add_argument("--targets", help="BLE names or addresses for a GATT dump")
    p.add_argument("--cap", type=int, help="size cap in bytes")
    p.add_argument("--sim", action="store_true")
    p = sub.add_parser("pull", help="copy reports, captures and logs off the device")
    repl(p)
    p.add_argument("--delete", action="store_true", help="delete captures on the device after copying")
    p = sub.add_parser("summary", help="report against docs/hardware/c706.md")
    p.add_argument("report")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("decode-nrf", help="frames of an nRF capture")
    p.add_argument("file")
    p = sub.add_parser("crashlog", help="decode the crash log")
    dev(p)
    p.add_argument("file", nargs="?")
    p.add_argument("--flash", action="store_true", help="read the coredump partition with esptool")
    p.add_argument("--remote-root", default=REMOTE_ROOT)
    p.add_argument("--elf", default=None,
                   help="ELF to decode panic backtraces with (default: the build's, if its "
                        "SHA-256 matches the record)")
    p = sub.add_parser("firstday", help="backup, flash, self-test, summary")
    dev(p)
    p.add_argument("--image", default=flash.DEFAULT_IMAGE)
    p.add_argument("--backup", default=None)
    p.add_argument("--other-device", action="store_true")
    p.add_argument("--yes", action="store_true")
    p.add_argument("--out")
    p.add_argument("--remote-root", default=REMOTE_ROOT)
    p.add_argument("--no-reboot", action="store_true")
    p.add_argument("--no-ask", action="store_true")
    p.add_argument("--steps")
    p.add_argument("--skip")
    p.add_argument("--gnss-fix-s", type=int)
    p.add_argument("--retry-hung", action="store_true")
    p.add_argument("--sim", action="store_true")
    return ap


COMMANDS = {"backup": cmd_backup, "verify-backup": cmd_verify, "flash": cmd_flash,
            "restore": cmd_restore, "selftest": cmd_selftest, "capture": cmd_capture,
            "pull": cmd_pull, "summary": cmd_summary, "decode-nrf": cmd_decode_nrf,
            "crashlog": cmd_crashlog, "firstday": cmd_firstday}


def main(argv=None, echo=print, transport=None):
    a = build_parser().parse_args(argv)
    a.transport = transport
    if a.cmd in ("selftest", "capture", "pull") and not getattr(a, "sim", False) \
            and not a.port and transport is None:
        echo("ERROR: -p PORT is required")
        return 2
    try:
        return COMMANDS[a.cmd](a, echo)
    except (BringupError, flash.FlashError) as e:
        echo("ERROR: %s" % e)
        return 2


if __name__ == "__main__":
    sys.exit(main())
