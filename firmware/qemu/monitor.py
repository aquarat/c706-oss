# SPDX-License-Identifier: GPL-3.0-or-later
"""Send commands to a QEMU human monitor on a unix socket and print the replies.

    python3 monitor.py SOCKET "info registers" "xp /8xb 0x500007f8" ...

Used inside the build container by firmware/qemu/run.sh (--probe-after) to
look at a guest whose console cannot be seen (the real MAGENE_C706 image logs
to USB-Serial-JTAG, which QEMU only stubs).
"""

import socket
import sys
import time

PROMPT = b"(qemu) "


def _read_prompt(s, timeout=5.0):
    buf = b""
    end = time.time() + timeout
    while not buf.endswith(PROMPT) and time.time() < end:
        try:
            d = s.recv(65536)
        except socket.timeout:
            continue
        if not d:
            break
        buf += d
    return buf


def main(argv):
    if len(argv) < 3:
        print("usage: monitor.py SOCKET CMD...")
        return 2
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(0.5)
    s.connect(argv[1])
    _read_prompt(s)
    for cmd in argv[2:]:
        s.sendall(cmd.encode() + b"\n")
        out = _read_prompt(s)
        text = out.decode("utf-8", "replace").replace("\r", "")
        # the monitor echoes the command with cursor escapes; drop that line
        lines = [ln for ln in text.split("\n") if "\x1b" not in ln and ln != "(qemu) "]
        print("== " + cmd)
        print("\n".join(lines).rstrip())
    s.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
