# SPDX-License-Identifier: GPL-3.0-or-later
"""A tiny DNS responder for the hotspot (docs/design/wifi-admin.md,
decision 261229-083223-47).

The access point's DHCP server names the C706 itself (192.168.4.1) as the
phone's DNS server. Only the connectivity-check host names of iOS, macOS and
Android get an answer, the C706's address; the web server then answers their
probe URLs as an open internet connection would. The phone therefore keeps
the network joined (it does not switch to a known network with internet,
and no captive-portal sheet opens). Every other name gets NXDOMAIN without
an SOA record, which resolvers do not cache, so apps fail at once instead of
waiting for timeouts.

    reply = answer(query, ip_bytes)     # bytes, or None for a packet to drop
    d = Responder(ip, port=53)          # await d.run() until d.stop()
"""

PROBE_HOSTS = (
    "captive.apple.com", "www.apple.com", "www.appleiphonecell.com", "www.itools.info",
    "www.ibook.info", "www.airport.us", "www.thinkdifferent.us",
    "connectivitycheck.gstatic.com", "clients3.google.com", "connectivitycheck.android.com",
    "www.msftconnecttest.com",
)
TTL_S = 60
POLL_MS = 50
MAX_PACKET = 512


def qname(pkt, off=12):
    """(lower-case name, offset after it) of an uncompressed question name,
    or (None, 0) for a malformed one."""
    parts = []
    n = len(pkt)
    while off < n:
        ln = pkt[off]
        off += 1
        if ln == 0:
            try:
                return ".".join(parts).lower(), off
            except UnicodeError:
                return None, 0
        if ln > 63 or off + ln > n:
            return None, 0
        try:
            parts.append(bytes(pkt[off:off + ln]).decode())
        except UnicodeError:
            return None, 0
        off += ln
    return None, 0


def answer(pkt, ip, hosts=PROBE_HOSTS):
    """The response to one query packet; `ip` is 4 bytes. None: drop it
    (a response, or too short to answer)."""
    if len(pkt) < 12 or pkt[2] & 0x80:
        return None
    opcode = (pkt[2] >> 3) & 0x0F
    qd = (pkt[4] << 8) | pkt[5]
    rd = pkt[2] & 0x01
    hdr = bytearray(12)
    hdr[0] = pkt[0]
    hdr[1] = pkt[1]
    hdr[2] = 0x84 | rd | (opcode << 3)         # response, authoritative
    if opcode != 0 or qd != 1:
        hdr[3] = 4                              # not implemented
        return bytes(hdr)
    name, end = qname(pkt)
    if name is None or end + 4 > len(pkt):
        hdr[3] = 1                              # format error
        return bytes(hdr)
    qtype = (pkt[end] << 8) | pkt[end + 1]
    qclass = (pkt[end + 2] << 8) | pkt[end + 3]
    question = bytes(pkt[12:end + 4])
    hdr[5] = 1                                  # one question echoed
    if name not in hosts:
        hdr[3] = 3                              # NXDOMAIN, no SOA: not cached
        return bytes(hdr) + question
    if qtype != 1 or qclass != 1:
        return bytes(hdr) + question            # the name exists, no record of this type
    hdr[7] = 1                                  # one answer
    rr = bytearray(b"\xc0\x0c\x00\x01\x00\x01\x00\x00\x00\x00\x00\x04")
    rr[9] = TTL_S
    return bytes(hdr) + question + bytes(rr) + bytes(ip)


def ip_bytes(ip):
    return bytes([int(p) for p in ip.split(".")])


class Responder:
    """Answers queries on UDP `port` until stop(). Polls a non-blocking
    socket every POLL_MS (MicroPython's asyncio has no datagram streams)."""

    def __init__(self, ip, port=53, host="0.0.0.0", hosts=PROBE_HOSTS):
        self.ip = ip_bytes(ip)
        self.port = port
        self.host = host
        self.hosts = hosts
        self.queries = 0
        self.answered = 0
        self._stop = False
        self.sock = None

    def open(self):
        import socket
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        except (OSError, AttributeError):
            pass
        s.bind(socket.getaddrinfo(self.host, self.port, 0, socket.SOCK_DGRAM)[0][-1])
        s.setblocking(False)
        self.sock = s
        if self.port == 0:
            try:
                self.port = s.getsockname()[1]
            except (OSError, AttributeError, IndexError, TypeError):
                pass
        return s

    def stop(self):
        self._stop = True

    async def run(self):
        import asyncio
        s = self.sock or self.open()
        try:
            while not self._stop:
                try:
                    pkt, addr = s.recvfrom(MAX_PACKET)
                except OSError:
                    await asyncio.sleep(POLL_MS / 1000)
                    continue
                self.queries += 1
                r = answer(pkt, self.ip, self.hosts)
                if r is not None:
                    try:
                        s.sendto(r, addr)
                        if r[7]:
                            self.answered += 1
                    except OSError:
                        pass
                await asyncio.sleep(0)
        finally:
            try:
                s.close()
            except OSError:
                pass
            self.sock = None
