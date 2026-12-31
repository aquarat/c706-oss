#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Push files onto the C706's eMMC over USB (raw REPL on USB-Serial-JTAG).

    python3 tools/c706push.py --serial /dev/cu.usbmodem1101 \\
        LOCAL:/sd/c706/maps/gb-london.c7m [LOCAL:REMOTE ...] [--dry-run] [--no-reset]
    python3 tools/c706push.py --repl-cmd "build/mpunix/micropython" --root /tmp/sd LOCAL:/tmp/sd/x

The C706 firmware has no USB disk mode, so files go through the MicroPython
raw REPL, as tools/bringup_repl.py reads them. Needs Python 3 and pyserial
(or termios); imports tools/bringup_repl.py from its own folder.

- The port is opened once: opening it resets the ESP32-S3 (macOS, measured
  2026-12-28), and RawRepl.enter() catches c706_boot's 1 s window with
  Ctrl-C so the app does not start. The eMMC is then mounted with
  c706.hal.device.mount_storage() when <root> is not there yet.
- Each file is written to REMOTE.part, renamed to REMOTE only after the
  SHA-256 the device computes over the whole file matches the local one.
- Resumable: an existing REMOTE.part whose leading whole chunks hash (on the
  device) to the same SHA-256 as the local file's is continued from there;
  a REMOTE that already matches is skipped. The device flushes the file
  every 1 MB, so after a reset or a pulled cable FAT keeps at most that much
  less than was acknowledged.
- Modes: "bin" (default) runs a small receiver on the device that reads
  raw bytes from stdin with Ctrl-C disabled (micropython.kbd_intr(-1)) in
  chunks of --chunk bytes, each with a CRC-32 the device checks and
  acknowledges before the next is sent. The USB-Serial-JTAG driver only
  drains its FIFO while the stdin ring has room, so the host is held back
  instead of bytes being dropped (ports/esp32/usb_serial_jtag.c). "b64" sends
  each chunk as base64 inside a raw-REPL command (slower; no stdin use).
- At the end: the eMMC is unmounted and machine.reset() returns the device to
  the app (--no-reset leaves it in the REPL).
"""

import argparse
import binascii
import hashlib
import os
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from bringup_repl import RawRepl, ReplError, Serial  # noqa: E402

CHUNK = 16384           # bin mode: bytes per acknowledged chunk
B64_CHUNK = 3072        # b64 mode: bytes per raw-REPL command
ACK_TIMEOUT = 20.0      # s to wait for a chunk acknowledgement
RETRIES = 3

# Device-side helpers, defined once in the raw REPL's globals. Runs on
# MicroPython (device and unix port) and CPython.
SETUP = r'''
import os, sys, binascii, hashlib
def _st(p):
    try:
        return os.stat(p)[6]
    except OSError:
        return -1
def _mk(d):
    q = ''
    for part in d.split('/'):
        if not part:
            continue
        q += '/' + part
        try:
            os.mkdir(q)
        except OSError:
            pass
def _sha(p, n):
    h = hashlib.sha256()
    b = bytearray(32768)
    mv = memoryview(b)
    f = open(p, 'rb')
    left = n
    while left > 0:
        k = f.readinto(mv[:left if left < 32768 else 32768])
        if not k:
            break
        h.update(mv[:k])
        left -= k
    f.close()
    return binascii.hexlify(h.digest()).decode(), n - left
def _get(inp, po, mv, n):
    got = 0
    while got < n:
        if not po.poll(5000):
            raise OSError('stdin timeout')
        k = inp.readinto(mv[got:n])
        if not k:
            raise OSError('stdin closed')
        got += k
def _rx(p, off, ch):
    import select, micropython
    inp = sys.stdin.buffer
    po = select.poll()
    po.register(sys.stdin, select.POLLIN)
    mv = memoryview(bytearray(ch + 8))
    f = open(p, 'r+b' if off else 'wb')
    f.seek(off)
    micropython.kbd_intr(-1)
    try:
        print('READY')
        while True:
            _get(inp, po, mv, 9)
            n = int(bytes(mv[1:9]), 16)
            if mv[0] == 0x45:
                break
            if mv[0] != 0x44 or n > ch:
                raise ValueError('bad header')
            _get(inp, po, mv, n + 8)
            if binascii.crc32(mv[:n]) & 0xffffffff != int(bytes(mv[n:n + 8]), 16):
                raise ValueError('crc at %d' % off)
            f.write(mv[:n])
            off += n
            if off & 0xfffff < n:
                f.flush()
            print('K%x' % off)
    finally:
        micropython.kbd_intr(3)
        f.close()
    print('DONE %d' % off)
_F = None
def _wopen(p, off):
    global _F
    _F = open(p, 'r+b' if off else 'wb')
    _F.seek(off)
def _w(s, crc):
    b = binascii.a2b_base64(s)
    if binascii.crc32(b) & 0xffffffff != crc:
        raise ValueError('crc')
    _F.write(b)
    o = _F.tell()
    if o & 0xfffff < len(b):
        _F.flush()
    print('K%x' % o)
def _wclose():
    global _F
    _F.close()
    _F = None
def _fin(part, dst):
    try:
        os.remove(dst)
    except OSError:
        pass
    os.rename(part, dst)
'''

MOUNT = r'''
if _st(%(root)r) < 0 and %(root)r == '/sd':
    try:
        from c706.hal.device import mount_storage
        print('MOUNT', mount_storage())
    except ImportError as e:
        print('MOUNT none', e)
print('ROOT', _st(%(root)r))
'''

END = r'''
try:
    import vfs
    vfs.umount(%(root)r)
    print('UMOUNT ok')
except Exception as e:
    print('UMOUNT', e)
'''


class PushError(Exception):
    pass


def sha256_prefix(path, n):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        left = n
        while left > 0:
            b = f.read(min(1 << 20, left))
            if not b:
                break
            h.update(b)
            left -= len(b)
    return h.hexdigest()


def fmt_rate(n, dt):
    return "%.1f KB/s" % (n / 1024.0 / dt) if dt > 0 else "-"


class Pusher:
    def __init__(self, repl, mode="bin", chunk=CHUNK, log=print, quiet=False):
        self.r = repl
        self.mode = mode
        self.chunk = chunk if mode == "bin" else min(chunk, B64_CHUNK)
        self.log = log
        self.quiet = quiet

    def ex(self, code, timeout=60):
        return self.r.exec(code, timeout)

    def value(self, code, prefix, timeout=60):
        out = self.ex(code, timeout)
        for ln in out.splitlines()[::-1]:
            if ln.startswith(prefix):
                return ln[len(prefix):].strip()
        raise PushError("no %r in %r" % (prefix, out[-200:]))

    def setup(self, root):
        self.ex(SETUP)
        out = self.ex(MOUNT % {"root": root})
        for ln in out.splitlines():
            if ln.startswith("MOUNT"):
                self.log("device: " + ln.strip())
        if int(self.value("print('ROOT', _st(%r))" % root, "ROOT")) < 0:
            raise PushError("%s is not available on the device" % root)

    def remote_size(self, path):
        return int(self.value("print('SZ', _st(%r))" % path, "SZ"))

    def remote_sha(self, path, n):
        t0 = time.time()
        v = self.value("print('SHA', *_sha(%r, %d))" % (path, n), "SHA", timeout=600)
        digest, got = v.split()
        if not self.quiet:
            self.log("  device SHA-256 of %d bytes: %.1f s" % (n, time.time() - t0))
        return digest if int(got) == n else None

    def plan(self, local, remote):
        """(action, offset): 'skip' (already there), 'resume' or 'new'."""
        size = os.path.getsize(local)
        rs = self.remote_size(remote)
        if rs == size and self.remote_sha(remote, size) == sha256_prefix(local, size):
            return "skip", size
        ps = self.remote_size(remote + ".part")
        if 0 < ps <= size:
            off = (ps // self.chunk) * self.chunk
            if off and self.remote_sha(remote + ".part", off) == sha256_prefix(local, off):
                return "resume", off
        return "new", 0

    def push(self, local, remote, dry_run=False):
        size = os.path.getsize(local)
        action, off = self.plan(local, remote)
        self.log("%s -> %s: %d bytes, %s%s" % (
            local, remote, size, action, (" from %d" % off) if action == "resume" else ""))
        if action == "skip" or dry_run:
            return action, 0, 0.0
        self.ex("_mk(%r)" % remote.rsplit("/", 1)[0])
        part = remote + ".part"
        t0 = time.time()
        sent = self._send_bin(local, part, off, size) if self.mode == "bin" else \
            self._send_b64(local, part, off, size)
        dt = time.time() - t0
        digest = self.remote_sha(part, size)
        want = sha256_prefix(local, size)
        if digest != want:
            raise PushError("%s: SHA-256 on the device %s != %s" % (remote, digest, want))
        self.ex("_fin(%r, %r)" % (part, remote))
        self.log("  done: %d bytes in %.1f s (%s), SHA-256 %s verified on the device" % (
            sent, dt, fmt_rate(sent, dt), want))
        return action, sent, dt

    def _progress(self, done, size, start_off, t0):
        if self.quiet:
            return
        dt = time.time() - t0
        rate = (done - start_off) / dt if dt > 0 else 0
        eta = (size - done) / rate if rate > 0 else 0
        sys.stdout.write("\r  %5.1f %%  %d / %d  %s  eta %d s   " % (
            100.0 * done / size if size else 100, done, size, fmt_rate(done - start_off, dt), eta))
        sys.stdout.flush()
        if done >= size:
            sys.stdout.write("\n")

    # ---- bin: receiver on the device reading stdin -------------------------------

    def _send_bin(self, local, part, off, size):
        t = self.r.t
        code = ("_rx(%r, %d, %d)\n" % (part, off, self.chunk)).encode()
        t.write(code)
        t.write(b"\x04")
        buf = self._wait(b"READY", 10)
        _, _, buf = buf.partition(b"READY")
        t0 = time.time()
        start = off
        with open(local, "rb") as f:
            f.seek(off)
            while off < size:
                data = f.read(self.chunk)
                crc = binascii.crc32(data) & 0xFFFFFFFF
                t.write(b"D%08x" % len(data) + data + b"%08x" % crc)
                off += len(data)
                buf = self._wait(b"K%x" % off, ACK_TIMEOUT, buf)
                self._progress(off, size, start, t0)
        t.write(b"E00000000")
        buf = self._wait(b"DONE %d" % off, ACK_TIMEOUT, buf)
        self._wait(b"\x04\x04>", 10, buf)    # empty stderr, back at the raw prompt
        return off - start

    def _wait(self, marker, timeout, buf=b""):
        """Read until marker (then return what follows it); a Python error on the
        device (its traceback after the first 0x04) raises."""
        end = time.time() + timeout
        while True:
            i = buf.find(marker)
            if i >= 0:
                return buf[i + len(marker):]
            j = buf.find(b"\x04")
            if j >= 0 and not marker.startswith(b"\x04"):
                rest = buf[j + 1:]
                k = rest.find(b"\x04")
                if k >= 0:
                    raise PushError("device: %s" % rest[:k].decode(errors="replace").strip())
            if time.time() > end:
                raise PushError("timeout waiting for %r (got %r)" % (marker, buf[-200:]))
            d = self.r.t.read(4096, 0.05)
            if d:
                buf += d

    # ---- b64: one raw-REPL command per chunk ---------------------------------------

    def _send_b64(self, local, part, off, size):
        self.ex("_wopen(%r, %d)" % (part, off))
        t0 = time.time()
        start = off
        try:
            with open(local, "rb") as f:
                f.seek(off)
                while off < size:
                    data = f.read(self.chunk)
                    crc = binascii.crc32(data) & 0xFFFFFFFF
                    s = binascii.b2a_base64(data).strip().decode()
                    out = self.ex("_w(%r, %d)" % (s, crc), 30)
                    off += len(data)
                    if ("K%x" % off) not in out:
                        raise PushError("no acknowledgement at %d: %r" % (off, out[-100:]))
                    self._progress(off, size, start, t0)
        finally:
            self.ex("_wclose()")
        return off - start

    def recover(self):
        """After a failed chunk: unblock a receiver waiting for bytes, then get the
        raw REPL prompt back."""
        self.r.t.write(b"\x00" * (self.chunk + 17))
        time.sleep(0.5)
        self.r.t.read(65536, 0.5)
        self.r.t.write(b"\r\x03\x03")
        time.sleep(0.3)
        self.r.t.read(65536, 0.3)
        self.r.t.write(b"\x01")
        self.r._read_until(b"raw REPL; CTRL-B to exit\r\n>", 5)


def parse_pairs(items):
    out = []
    for it in items:
        if ":" not in it:
            raise SystemExit("expected LOCAL:REMOTE, got %r" % it)
        local, remote = it.rsplit(":", 1)
        if not os.path.isfile(local):
            raise SystemExit("no such file: %s" % local)
        if not remote.startswith("/"):
            raise SystemExit("remote path must be absolute: %s" % remote)
        out.append((local, remote))
    return out


def open_transport(a):
    if a.serial:
        return Serial(a.serial)
    from c706sync import PtyProcess
    env = dict(os.environ)
    if a.repl_path:
        env["MICROPYPATH"] = a.repl_path + ":.frozen"
    return PtyProcess(a.repl_cmd, env)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("files", nargs="+", metavar="LOCAL:REMOTE")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--serial", metavar="PORT", help="USB serial port (/dev/cu.usbmodem1101)")
    g.add_argument("--repl-cmd", metavar="CMD", help="raw REPL of a program (unix port tests)")
    ap.add_argument("--repl-path", help="MICROPYPATH for --repl-cmd")
    ap.add_argument("--root", default="/sd", help="storage root to mount and check (/sd)")
    ap.add_argument("--mode", choices=("bin", "b64"), default="bin")
    ap.add_argument("--chunk", type=int, default=CHUNK)
    ap.add_argument("--dry-run", action="store_true", help="plan only: what would be sent")
    ap.add_argument("--no-reset", action="store_true", help="stay in the REPL afterwards")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args(argv)
    pairs = parse_pairs(a.files)
    total = sum(os.path.getsize(p[0]) for p in pairs)
    print("%d file(s), %d bytes; mode %s, chunk %d" % (len(pairs), total, a.mode, a.chunk))
    t = open_transport(a)
    repl = RawRepl(t, echo=lambda *x: None)
    ok = True
    try:
        repl.enter()
        p = Pusher(repl, a.mode, a.chunk, quiet=a.quiet)
        p.setup(a.root)
        for local, remote in pairs:
            for attempt in range(RETRIES):
                try:
                    p.push(local, remote, a.dry_run)
                    break
                except (PushError, ReplError) as e:
                    print("\n  attempt %d failed: %s" % (attempt + 1, e))
                    if attempt == RETRIES - 1:
                        ok = False
                        break
                    p.recover()
                    p.setup(a.root)
        try:
            out = repl.exec(END % {"root": a.root}, 30)
            print("device: " + out.strip())
        except ReplError as e:
            print("unmount: %s" % e)
        if not a.no_reset:
            print("machine.reset(): back to the app")
            t.write(b"import machine\r\nmachine.reset()\r\n\x04")
            time.sleep(0.5)
    finally:
        t.close()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
