# SPDX-License-Identifier: GPL-3.0-or-later
"""Serial port and MicroPython raw REPL for tools/bringup.py.

The C706 has no USB mass storage in this firmware (MICROPY_HW_ENABLE_USBDEV
is 0 and TinyUSB MSC is not built), so files come off the device through the
REPL on the USB-Serial-JTAG port, as mpremote does: raw REPL (Ctrl-A), the
code, Ctrl-D, then "OK", stdout, 0x04, stderr, 0x04, ">". Files are read in
768-byte pieces printed as base64 and checked against a SHA-256 the device
computes.

Serial: pyserial when installed (esptool brings it), otherwise termios on
Linux / macOS. DTR and RTS are left low at open so the USB-Serial-JTAG reset
logic does not reset the chip.
"""

import base64
import hashlib
import json
import os
import time


class ReplError(Exception):
    pass


class Serial:
    """Minimal byte transport: read(n, timeout) -> bytes, write(b), close()."""

    def __init__(self, port, baud=115200):
        self.port = port
        self._s = None
        self._fd = None
        try:
            import serial
            s = serial.Serial()
            s.port = port
            s.baudrate = baud
            s.timeout = 0
            s.dtr = False
            s.rts = False
            s.open()
            self._s = s
        except ImportError:
            self._open_termios(port, baud)

    def _open_termios(self, port, baud):
        import termios
        import tty
        fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        tty.setraw(fd)
        attrs = termios.tcgetattr(fd)
        speed = getattr(termios, "B%d" % baud)
        attrs[4] = speed
        attrs[5] = speed
        attrs[2] &= ~termios.HUPCL
        termios.tcsetattr(fd, termios.TCSANOW, attrs)
        self._fd = fd

    def read(self, n=4096, timeout=0.05):
        end = time.time() + timeout
        while True:
            if self._s is not None:
                d = self._s.read(n)
            else:
                try:
                    d = os.read(self._fd, n)
                except BlockingIOError:
                    d = b""
            if d or time.time() >= end:
                return d
            time.sleep(0.005)

    def write(self, b):
        if self._s is not None:
            self._s.write(b)
            self._s.flush()
            return
        view = memoryview(b)
        while view:
            try:
                k = os.write(self._fd, view)
            except BlockingIOError:
                time.sleep(0.002)
                continue
            view = view[k:]

    def close(self):
        if self._s is not None:
            self._s.close()
        if self._fd is not None:
            os.close(self._fd)


class RawRepl:
    def __init__(self, transport, echo=print):
        self.t = transport
        self.echo = echo

    def _read_until(self, marker, timeout):
        buf = b""
        end = time.time() + timeout
        while time.time() < end:
            d = self.t.read(4096, 0.05)
            if d:
                buf += d
                if marker in buf:
                    return buf
        raise ReplError("timeout waiting for %r (got %r)" % (marker, buf[-200:]))

    def interrupt(self):
        """Ctrl-C twice: stops a running app (KeyboardInterrupt -> REPL)."""
        self.t.write(b"\r\x03\x03")
        time.sleep(0.2)
        self.t.read(65536, 0.3)

    def spam_interrupt(self, seconds=3.0):
        """Ctrl-C every 50 ms for `seconds`: opening the port can reset the
        ESP32-S3 (seen on macOS with USB Serial/JTAG, 2026-12-28), and the app
        only listens for Ctrl-C in c706_boot's 1 s window after the reset."""
        end = time.time() + seconds
        while time.time() < end:
            self.t.write(b"\x03")
            time.sleep(0.05)
            self.t.read(65536, 0.0)
        time.sleep(0.2)
        self.t.read(65536, 0.3)

    def enter(self, tries=3):
        """Raw REPL: Ctrl-C through the boot window first (opening the port
        may reset the device); then the app's USB maintenance command
        (C706:REPL, c706.main.usb_console_task), which restarts it into the
        REPL, again catching the boot window."""
        self.in_window = False
        for i in range(tries):
            if i == 0:
                self.spam_interrupt()
            elif i == 1:
                self.t.write(b"\r\nC706:REPL\r\n")
                time.sleep(0.3)
                self.spam_interrupt(4.0)
            else:
                self.interrupt()
            self.t.write(b"\r\x01")
            try:
                self._read_until(b"raw REPL; CTRL-B to exit\r\n>", 3)
                # caught in c706_boot's window: the app did not start this boot
                self.in_window = i < 2
                return True
            except ReplError:
                if i == tries - 1:
                    raise
        return False

    def exit(self):
        self.t.write(b"\x02")

    def send(self, data):
        """Bytes to the running program's stdin (answers while a step asks)."""
        self.t.write(data)

    def exec_stream(self, code, on_line=None, idle_timeout=60, poll=None):
        """Run code in the raw REPL; stdout lines go to on_line as they arrive.
        Returns (stdout, stderr). poll() runs between reads (input forwarding)."""
        if isinstance(code, str):
            code = code.encode()
        for i in range(0, len(code), 256):
            self.t.write(code[i:i + 256])
            time.sleep(0.01)
        self.t.write(b"\x04")
        head = self._read_until(b"OK", 5)
        rest = head[head.index(b"OK") + 2:]
        out = bytearray()
        err = bytearray()
        line = bytearray()
        stage = 0
        last = time.time()
        pending = rest
        while True:
            if not pending:
                if poll is not None:
                    poll()
                pending = self.t.read(4096, 0.1)
                if not pending:
                    if idle_timeout is not None and time.time() - last > idle_timeout:
                        raise ReplError("no output for %d s" % idle_timeout)
                    continue
            last = time.time()
            tail = b""
            for i, c in enumerate(pending):
                if c == 4:
                    stage += 1
                    if stage == 2:
                        tail = pending[i + 1:]
                        break
                    continue
                if stage == 0:
                    out.append(c)
                    if c == 10:
                        if on_line is not None:
                            on_line(bytes(line).decode(errors="replace").rstrip("\r"))
                        line = bytearray()
                    else:
                        line.append(c)
                else:
                    err.append(c)
            pending = b""
            if stage >= 2:
                break
        if b">" not in tail:
            self._read_until(b">", 2)
        return out.decode(errors="replace"), err.decode(errors="replace")

    def exec(self, code, timeout=30):
        out, err = self.exec_stream(code, idle_timeout=timeout)
        if err.strip():
            raise ReplError(err.strip())
        return out

    def eval_json(self, expr_code, timeout=30):
        out = self.exec(expr_code, timeout)
        for ln in out.splitlines()[::-1]:
            ln = ln.strip()
            if ln.startswith("{") or ln.startswith("["):
                return json.loads(ln)
        raise ReplError("no JSON in %r" % out[-200:])

    # ---- files -------------------------------------------------------------------

    def listdir(self, path):
        """[(path, size)] of files below path (recursive), [] when missing."""
        code = (
            "import os, json\n"
            "def _w(p, out):\n"
            "    try:\n"
            "        names = os.listdir(p)\n"
            "    except OSError:\n"
            "        return\n"
            "    for n in names:\n"
            "        q = p + '/' + n\n"
            "        st = os.stat(q)\n"
            "        if st[0] & 0x4000:\n"
            "            _w(q, out)\n"
            "        else:\n"
            "            out.append([q, st[6]])\n"
            "_o = []\n"
            "_w(%r, _o)\n"
            "print(json.dumps(_o))\n" % path)
        return [tuple(x) for x in self.eval_json(code)]

    def get(self, path, local, progress=None):
        code = (
            "import binascii, hashlib\n"
            "_h = hashlib.sha256()\n"
            "_f = open(%r, 'rb')\n"
            "while True:\n"
            "    _b = _f.read(768)\n"
            "    if not _b:\n"
            "        break\n"
            "    _h.update(_b)\n"
            "    print(binascii.b2a_base64(_b).decode().strip())\n"
            "_f.close()\n"
            "print('SHA256', binascii.hexlify(_h.digest()).decode())\n" % path)
        data = bytearray()
        digest = [None]

        def line(ln):
            if ln.startswith("SHA256 "):
                digest[0] = ln.split()[1]
            elif ln:
                data.extend(base64.b64decode(ln))
                if progress is not None:
                    progress(len(data))

        out, err = self.exec_stream(code, line, idle_timeout=30)
        if err.strip():
            raise ReplError(err.strip())
        if digest[0] != hashlib.sha256(bytes(data)).hexdigest():
            raise ReplError("%s: SHA-256 mismatch after transfer" % path)
        d = os.path.dirname(local)
        if d:
            os.makedirs(d, exist_ok=True)
        with open(local, "wb") as f:
            f.write(data)
        return len(data)

    def remove(self, path):
        self.exec("import os\nos.remove(%r)\n" % path)


class ExecDevice:
    """A stand-in device for tests: speaks the raw REPL protocol and runs the
    code with CPython's exec() in one persistent namespace."""

    def __init__(self, ns=None):
        self.ns = ns if ns is not None else {}
        self.rx = bytearray()
        self.out = bytearray()
        self.raw = False
        self.code = bytearray()
        self.stdin = bytearray()

    def write(self, b):
        for c in bytes(b):
            if not self.raw:
                if c == 1:
                    self.raw = True
                    self.code = bytearray()
                    self.out += b"raw REPL; CTRL-B to exit\r\n>"
                continue
            if c == 2:
                self.raw = False
            elif c == 3:
                self.code = bytearray()
            elif c == 1:
                self.code = bytearray()
                self.out += b"raw REPL; CTRL-B to exit\r\n>"
            elif c == 4:
                self._run(bytes(self.code))
                self.code = bytearray()
            else:
                self.code.append(c)

    def _run(self, code):
        import contextlib
        import io
        import traceback
        self.out += b"OK"
        so = io.StringIO()
        se = io.StringIO()
        with contextlib.redirect_stdout(so):
            try:
                exec(compile(code.decode(), "<raw>", "exec"), self.ns)
            except Exception:
                se.write(traceback.format_exc())
        self.out += so.getvalue().replace("\n", "\r\n").encode() + b"\x04"
        self.out += se.getvalue().encode() + b"\x04>"

    def read(self, n=4096, timeout=0.05):
        d = bytes(self.out[:n])
        del self.out[:n]
        return d

    def close(self):
        pass
