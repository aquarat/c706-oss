# SPDX-License-Identifier: GPL-3.0-or-later
"""Byte-level emulation of the C706's Airoha AG3352Q GNSS receiver.

Output: NMEA 4.11 at the fix rate (default 1 Hz), aligned to UTC seconds:
$GNRMC, $GNGGA, one $GNGSA per constellation (system id field), $xxGSV per
talker and signal (GP, GL, GA, GB, GQ; signal ids GPS 1 L1 C/A + 8 L5Q,
GLONASS 1 G1, Galileo 7 E1 + 1 E5a, BeiDou 1 B1I + 5 B2a, QZSS 1 + 8) and
$GNGST. Positions, speed and course come from the ride tape plus noise
scaled by the geometry (HDOP).

Sky: circular orbits for GPS (32 satellites, 6 planes, 55 deg), GLONASS (24,
3 planes, 64.8 deg), Galileo (24, 3 planes, 56 deg), BeiDou (24 MEO, 3 IGSO,
4 GEO) and QZSS (3 inclined geosynchronous, 1 GEO). Pass times are not those
of the real constellations, but the geometry, the slow motion (a MEO
satellite moves about 0.5 deg a minute across the sky) and the visible counts
are realistic. C/N0 = 27 + 21 sqrt(sin(el)) dB-Hz plus a per-satellite bias
and an AR(1) noise; L5 on L5-capable satellites about 2 dB lower. Used in fix:
elevation >= 10 deg and C/N0 >= 28. DOPs come from the used satellites'
geometry (one receiver clock).

States: off -> (nRF `E2 02 07 .. 01`) -> acquiring -> fix. `parked=True` (the
default, as the vendor firmware leaves the module: `$PAIR650,0`) means no
output until the nRF wake command arrives. After waking, the first sentences
come after `wake_delay_s`, the first fix after `fix_delay_s` (the TTFF of a
cold start). While acquiring, satellites appear one by one (strong ones
first); after a cold start without almanac their elevation and azimuth are
empty until the fix. Dropouts (tape time windows) and the UI's "GNSS loss"
toggle remove all signals; the fix comes back after a hot-start delay.

Conditions (`conditions=[(tape_start_s, duration_s, kind)]`, or
`set_condition(kind)` live): "urban" (urban canyon: below 40 deg only
satellites along the street axis = the rider's heading are in line of sight;
the others are lost or come in 12 dB weaker by reflection, and the position
noise triples), "tunnel" (no signal at all; satellites stay listed without
C/N0 for 10 s, then disappear; hot start after), "cold" (a cold start at the
window's start: almanac and fix lost, TTFF = fix_delay_s).

Input: `$PAIRnnn,...*CS` commands get `$PAIR001,nnn,0*CS` acks (bad checksums
are ignored). Handled: 002/003 engine on/off, 004/005/006/007 hot/warm/cold/
full-cold restart, 021 version, 050 fix interval, 062 per-sentence output
rate (0 GGA, 1 GLL, 2 GSA, 3 GSV, 4 RMC, 5 VTG, 6 ZDA, 8 GST; types 7, 9
and 10 are kept but print nothing; -1 resets every type to its default;
another type or a rate over 20 gets result 4) and 063 its query (-1: every
type), 066 constellation
selection (GPS, GLONASS, Galileo, BeiDou, QZSS, reserved) and 067 its query,
650 low-power (parked) mode, 864 baud rate. Others are acked and logged
(EPO/AGNSS ones included; their binary payloads are skipped).

$PAIR066 as the C706's receiver answered it (verified on hardware 2026-12-31,
docs/design/gnss-page.md): six fields, a set in `search_sets` (default
SEARCH_SETS) is acked with result 1 then 0 and restarts the receiver (no fix
for `search_restart_s`, then a hot start); any other set, or a missing or
non-zero reserved field, gets result 4 and changes nothing. The emulated sky
then lists only the systems searched. `power(2)` (the nRF hard reset) brings
back the default set and output rates, as on the C706.

Also per epoch, as the C706's receiver prints them (verified on hardware
2026-12-31): $GNGLL, $GNVTG, $GNZDA at their rates and one $GARLM (Galileo
return link message; no $PAIR062 type turns it off) while Galileo is
searched. A restart prints the $PAIR021 version line (after $PAIR066, the
hard reset and `reboot()`). `reboot()` is a receiver restart of its own (a
brown-out, a firmware fault): output rates and constellations back to the
defaults, no output for `search_restart_s`. `ignore_rates=True` makes it
acknowledge $PAIR062 and change nothing (a receiver that ignores the
command).
"""

import asyncio
import math
import random
import time as _time

VERSION = "AG3352Q_V3.0.2.AG3352_20230717"
GEOID_SEP_M = 47.0
KNOTS = 1.943844

# NMEA type numbers of $PAIR062
NMEA_GGA = 0
NMEA_GLL = 1
NMEA_GSA = 2
NMEA_GSV = 3
NMEA_RMC = 4
NMEA_VTG = 5
NMEA_ZDA = 6
NMEA_GST = 8
NMEA_TYPES = 11       # 0..10 answer $PAIR063 on the C706's receiver

MU = 3.986004418e14
R_EARTH = 6371000.0
OMEGA_E = 7.2921151467e-5
T_EPOCH = 1767225600.0          # 2026-01-01: orbit phases are defined here
EL_MASK = 5.0
EL_USE = 10.0
CN0_USE = 28
TUNNEL_LIST_S = 10.0

# talker -> (system id, L1 signal id, L5 signal id or None, GSV PRN offset)
TALKERS = {
    "GP": (1, 1, 8, 0),
    "GL": (2, 1, None, 64),
    "GA": (3, 7, 1, 0),
    "GB": (4, 1, 5, 0),
    "GQ": (5, 1, 8, 0),
}
TALKER_ORDER = ("GP", "GL", "GA", "GB", "GQ")

# $PAIR066 sets the emulated receiver accepts (GPS, GLONASS, Galileo, BeiDou,
# QZSS as 0/1); see the module doc
SEARCH_SETS = ((1, 1, 1, 1, 1), (1, 1, 1, 1, 0), (1, 0, 1, 1, 1), (1, 0, 1, 1, 0),
               (1, 0, 1, 0, 1), (1, 0, 1, 0, 0), (1, 0, 0, 1, 1), (1, 0, 0, 1, 0),
               (0, 0, 0, 1, 1), (0, 0, 0, 1, 0))
SEARCH_DEFAULT = (1, 1, 1, 1, 1)
GPS_L5 = frozenset((1, 3, 4, 6, 8, 9, 10, 11, 14, 18, 23, 24, 25, 26, 27, 28, 30, 32))


class Sat:
    __slots__ = ("talker", "sysid", "prn", "a", "inc", "raan", "m0", "n", "l5", "bias")

    def __init__(self, talker, prn, a, inc_deg, raan_deg, m0_deg, l5, period_s=None):
        self.talker = talker
        self.sysid = TALKERS[talker][0]
        self.prn = prn
        self.a = a
        self.inc = math.radians(inc_deg)
        self.raan = math.radians(raan_deg)
        self.m0 = math.radians(m0_deg)
        self.n = 2 * math.pi / period_s if period_s else math.sqrt(MU / a ** 3)
        self.l5 = l5
        self.bias = ((prn * 37 + self.sysid * 11) % 9) * 0.5 - 2.0

    def ecef(self, t):
        u = self.m0 + self.n * (t - T_EPOCH)
        cu, su = math.cos(u), math.sin(u)
        co, so = math.cos(self.raan), math.sin(self.raan)
        ci, si = math.cos(self.inc), math.sin(self.inc)
        x = self.a * (co * cu - so * su * ci)
        y = self.a * (so * cu + co * su * ci)
        z = self.a * su * si
        th = OMEGA_E * (t - T_EPOCH)
        ct, st = math.cos(th), math.sin(th)
        return (x * ct + y * st, -x * st + y * ct, z)


def _constellations():
    sats = []
    sid = 86164.0905
    for prn in range(1, 33):                                       # GPS
        plane, slot = (prn - 1) % 6, (prn - 1) // 6
        sats.append(Sat("GP", prn, 26559700.0, 55.0, plane * 60.0, slot * 60.0 + plane * 17.0,
                        prn in GPS_L5))
    for k in range(24):                                            # GLONASS
        plane, slot = k // 8, k % 8
        sats.append(Sat("GL", k + 1, 25508000.0, 64.8, plane * 120.0 + 10.0,
                        slot * 45.0 + plane * 15.0, False))
    for k in range(24):                                            # Galileo
        plane, slot = k // 8, k % 8
        sats.append(Sat("GA", k + 1, 29600000.0, 56.0, plane * 120.0 + 40.0,
                        slot * 45.0 + plane * 15.0, True))
    meo = [p for p in range(19, 47) if p not in (31, 38, 39, 40)]
    for k, prn in enumerate(meo):                                  # BeiDou MEO
        plane, slot = k // 8, k % 8
        sats.append(Sat("GB", prn, 27906000.0, 55.0, plane * 120.0 + 70.0,
                        slot * 45.0 + plane * 15.0, True))
    for k, prn in enumerate((38, 39, 40)):                         # BeiDou IGSO, node 118E
        sats.append(Sat("GB", prn, 42164000.0, 55.0, 118.0 + k * 120.0, -k * 120.0, True, sid))
    for prn, lon in ((1, 140.0), (2, 80.0), (3, 110.5), (4, 160.0)):   # BeiDou GEO
        sats.append(Sat("GB", prn, 42164000.0, 0.0, lon, 0.0, False, sid))
    for k in range(3):                                             # QZSS QZO, node ~135E
        sats.append(Sat("GQ", k + 1, 42164000.0, 41.0, 135.0 + k * 120.0, -k * 120.0, True, sid))
    sats.append(Sat("GQ", 7, 42164000.0, 0.0, 127.0, 0.0, True, sid))
    return sats


SATS = _constellations()


def obs_frame(lat, lon, alt):
    la, lo = math.radians(lat), math.radians(lon)
    r = R_EARTH + (alt or 0.0)
    cla, sla, clo, slo = math.cos(la), math.sin(la), math.cos(lo), math.sin(lo)
    pos = (r * cla * clo, r * cla * slo, r * sla)
    e = (-slo, clo, 0.0)
    n = (-sla * clo, -sla * slo, cla)
    u = (cla * clo, cla * slo, sla)
    return pos, e, n, u


def look(sat_pos, frame):
    """(elevation, azimuth) in degrees of a satellite seen from `frame`."""
    pos, e, n, u = frame
    dx, dy, dz = sat_pos[0] - pos[0], sat_pos[1] - pos[1], sat_pos[2] - pos[2]
    d = math.sqrt(dx * dx + dy * dy + dz * dz)
    de = (dx * e[0] + dy * e[1] + dz * e[2]) / d
    dn = (dx * n[0] + dy * n[1] + dz * n[2]) / d
    du = (dx * u[0] + dy * u[1] + dz * u[2]) / d
    return math.degrees(math.asin(max(-1.0, min(1.0, du)))), math.degrees(math.atan2(de, dn)) % 360.0


def dops(used):
    """(pdop, hdop, vdop) of [(el, az) degrees]; 2D (no vertical) with three."""
    rows = []
    for el, az in used:
        ce, se = math.cos(math.radians(el)), math.sin(math.radians(el))
        sa, ca = math.sin(math.radians(az)), math.cos(math.radians(az))
        rows.append((-ce * sa, -ce * ca, -se, 1.0))
    dim = 4 if len(rows) >= 4 else 3
    if len(rows) < 3:
        return None
    cols = (0, 1, 2, 3) if dim == 4 else (0, 1, 3)
    m = [[sum(r[a] * r[b] for r in rows) for b in cols] for a in cols]
    inv = _inverse(m)
    if inv is None:
        return None
    h = math.sqrt(max(0.0, inv[0][0] + inv[1][1]))
    if dim == 4:
        v = math.sqrt(max(0.0, inv[2][2]))
        return math.sqrt(h * h + v * v), h, v
    return h, h, 99.0


def _inverse(m):
    n = len(m)
    a = [row[:] + [1.0 if i == j else 0.0 for j in range(n)] for i, row in enumerate(m)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(a[r][c]))
        if abs(a[p][c]) < 1e-9:
            return None
        a[c], a[p] = a[p], a[c]
        f = a[c][c]
        a[c] = [x / f for x in a[c]]
        for r in range(n):
            if r != c and a[r][c]:
                g = a[r][c]
                a[r] = [x - g * y for x, y in zip(a[r], a[c])]
    return [row[n:] for row in a]


def checksum(body):
    c = 0
    for ch in body.encode("ascii"):
        c ^= ch
    return "%02X" % c


def sentence(body):
    return "$%s*%s\r\n" % (body, checksum(body))


def parse_sentence(line):
    """'$BODY*CS' -> BODY, or None when malformed / bad checksum."""
    line = line.strip()
    if not line.startswith("$") or "*" not in line:
        return None
    body, cs = line[1:].rsplit("*", 1)
    if checksum(body) != cs.upper()[:2]:
        return None
    return body


def _lat(v):
    a = abs(v)
    d = int(a)
    m = (a - d) * 60.0
    return "%02d%09.6f" % (d, m), ("N" if v >= 0 else "S")


def _lon(v):
    a = abs(v)
    d = int(a)
    m = (a - d) * 60.0
    return "%03d%09.6f" % (d, m), ("E" if v >= 0 else "W")


def _frac(x):
    return x - math.floor(x)


class GnssEmu:
    def __init__(self, clock, player, to_esp, parked=True, wake_delay_s=1.0, fix_delay_s=8.0,
                 dropouts=(), seed=3, log=None, conditions=(), dual_band=True, gst=True,
                 search_sets=None, search_restart_s=1.0, ignore_rates=False):
        self.clock = clock
        self.player = player
        self.wire = to_esp
        self.wake_delay_s = wake_delay_s
        self.fix_delay_s = fix_delay_s
        self.dropouts = list(dropouts)      # [(tape_start_s, duration_s)]
        self.conditions = list(conditions)  # [(tape_start_s, duration_s, kind)]
        self.condition = None               # live override: None, "urban", "tunnel"
        self.dual_band = dual_band
        self.rnd = random.Random(seed)
        self.log = log or (lambda msg: None)
        self.baud = 115200
        self.state = "parked" if parked else "on"
        self.on_since = None if parked else clock.monotonic()
        self.fix_at = None if parked else clock.monotonic() + fix_delay_s
        self.acq_t0 = self.on_since
        self.almanac = True                 # elevation / azimuth known while acquiring
        self.loss = False                   # UI toggle
        self.interval_ms = 1000
        self.gst_default = 1 if gst else 0
        self.rates = {}
        self.systems = {}
        self.search_sets = tuple(tuple(x) for x in (search_sets or SEARCH_SETS))
        self.search_restart_s = search_restart_s
        self.ignore_rates = ignore_rates
        self.reboots = 0
        self._defaults()
        self.had_fix = False
        self._was_lost = False
        self._lost_since = None
        self._cold_done = set()
        self._line = bytearray()
        self._task = None
        self._epoch = 0
        self._noise = [0.0, 0.0, 0.0]      # north m, east m, up m (random walk)
        self._cn0 = {}                      # (talker, prn) -> AR(1) noise
        self._last_pos = (52.6675, -0.6966, 110.0)
        self.last = {}                      # summary of the last epoch (status, tests)
        self.counts = {"sentences": 0, "pair_rx": 0, "pair_bad": 0, "fixes": 0}
        self.pair_log = []                  # (cmd, args) received

    # ---- control ----------------------------------------------------------

    def _defaults(self):
        """Output rates and constellations as the receiver starts with them."""
        self.rates = {NMEA_GGA: 1, NMEA_GLL: 1, NMEA_GSA: 1, NMEA_GSV: 1, NMEA_RMC: 1,
                      NMEA_VTG: 1, NMEA_ZDA: 1, 7: 0, NMEA_GST: self.gst_default, 9: 0, 10: 0}
        self.systems = dict(zip(TALKER_ORDER, (v == 1 for v in SEARCH_DEFAULT)))

    def search_mask(self):
        """(GPS, GLONASS, Galileo, BeiDou, QZSS) searched now, as 0/1."""
        return tuple(1 if self.systems.get(t, True) else 0 for t in TALKER_ORDER)

    def now(self):
        return self.clock.monotonic()

    def power(self, val):
        """nRF GPS power control: 0 off, 1 on / wake, 2 hard reset."""
        if val == 0:
            self.state = "off"
            self.on_since = None
            self.fix_at = None
            self.log("gnss emu: power off")
        elif val == 1:
            if self.state != "on":
                self.log("gnss emu: wake")
                self._start(self.fix_delay_s if not self.had_fix else 2.0)
        elif val == 2:
            self.log("gnss emu: hard reset")
            self.baud = 115200
            self._defaults()
            self.had_fix = False
            self.almanac = False
            self._start(self.fix_delay_s)
            self._banner()

    def reboot(self):
        """A restart of the receiver's own (not asked for): rates and
        constellations back to the defaults, no output for search_restart_s,
        then a hot start; the $PAIR021 line comes first."""
        if self.state != "on":
            return
        self.reboots += 1
        self.log("gnss emu: restart to defaults")
        self._defaults()
        self.on_since = self.now()
        self.acq_t0 = self.on_since + self.search_restart_s
        self.fix_at = self.acq_t0 + 1.5
        self._banner()

    def _banner(self):
        self._send(sentence("PAIR021,%s,S,N,2b31f59,2307141645,1d1,0,,,d6e8cd6a,"
                            "2307141644,8e8e1d4,2307141645,," % VERSION))

    def _start(self, fix_delay):
        self.state = "on"
        self.on_since = self.now()
        self.acq_t0 = self.on_since + self.wake_delay_s
        self.fix_at = self.acq_t0 + fix_delay

    def restart(self, kind):
        delays = {"hot": 1.5, "warm": max(2.0, self.fix_delay_s * 0.5),
                  "cold": self.fix_delay_s, "full": self.fix_delay_s * 1.5}
        if self.state == "on":
            self.acq_t0 = self.now()
            self.fix_at = self.acq_t0 + delays[kind]
            if kind != "hot":
                self.had_fix = False
            if kind in ("cold", "full"):
                self.almanac = False

    def set_condition(self, kind):
        """Live condition: None / "open", "urban", "tunnel", or "cold" (a cold start now)."""
        if kind == "cold":
            self.restart("cold")
            return
        self.condition = None if kind in (None, "open") else kind

    def in_dropout(self, pos):
        for start, dur in self.dropouts:
            if start <= pos < start + dur:
                return True
        return False

    def condition_at(self, pos):
        if self.condition:
            return self.condition
        for start, dur, kind in self.conditions:
            if kind == "cold":
                if pos >= start and start not in self._cold_done:
                    self._cold_done.add(start)
                    self.log("gnss emu: scripted cold start")
                    self.restart("cold")
                continue
            if start <= pos < start + dur:
                return kind
        return None

    # ---- ESP -> GNSS ------------------------------------------------------

    def from_esp(self, data, baud=115200):
        if self.state != "on" or baud != self.baud:
            return
        for b in data:
            if b == 0x0A:
                line = self._line.decode("ascii", "replace")
                self._line = bytearray()
                self._command(line)
            elif b == 0x24:                 # '$' starts a new sentence
                self._line = bytearray(b"$")
            elif self._line and len(self._line) < 256:
                self._line.append(b)

    def _send(self, text):
        self.wire.put(text.encode("ascii"), self.baud)
        self.counts["sentences"] += 1

    def _ack(self, cmd, result=0):
        self._send(sentence("PAIR001,%03d,%d" % (cmd, result)))

    def _command(self, line):
        body = parse_sentence(line)
        if body is None:
            if line.strip():
                self.counts["pair_bad"] += 1
            return
        if not body.startswith("PAIR"):
            return
        parts = body.split(",")
        try:
            cmd = int(parts[0][4:])
        except ValueError:
            self.counts["pair_bad"] += 1
            return
        args = parts[1:]
        self.counts["pair_rx"] += 1
        self.pair_log.append((cmd, args))
        if len(self.pair_log) > 100:
            del self.pair_log[:50]
        new_baud = None
        if cmd == 2:
            self._start(2.0 if self.had_fix else self.fix_delay_s)
        elif cmd == 3:
            self.fix_at = None
        elif cmd in (4, 5, 6, 7):
            self.restart({4: "hot", 5: "warm", 6: "cold", 7: "full"}[cmd])
        elif cmd == 21:
            self._ack(cmd)
            self._banner()
            return
        elif cmd == 50 and args:
            ms = int(args[0])
            if 100 <= ms <= 10000:
                self.interval_ms = ms
        elif cmd == 62 and len(args) >= 2:
            k, n = int(args[0]), int(args[1])
            if not (-1 <= k < NMEA_TYPES) or not (0 <= n <= 20):
                self._ack(cmd, 4)
                return
            if not self.ignore_rates:
                if k == -1:
                    gst = self.gst_default
                    self.gst_default = 0            # the receiver's own default: GST off
                    sysmap = dict(self.systems)
                    self._defaults()
                    self.systems = sysmap
                    self.gst_default = gst
                else:
                    self.rates[k] = n
        elif cmd == 63 and args:
            k = int(args[0])
            if not (-1 <= k < NMEA_TYPES):
                self._ack(cmd, 4)
                return
            self._ack(cmd)
            for t in (range(NMEA_TYPES) if k == -1 else (k,)):
                self._send(sentence("PAIR063,%d,%d" % (t, self.rates.get(t, 0))))
            return
        elif cmd == 66:
            want = None
            if len(args) == 6 and args[5] == "0" and all(a in ("0", "1") for a in args):
                want = tuple(int(a) for a in args[:5])
            if want is None or want not in self.search_sets:
                self._ack(cmd, 4)
                return
            self._ack(cmd, 1)
            self._ack(cmd, 0)
            if want != self.search_mask():
                for key, v in zip(TALKER_ORDER, want):
                    self.systems[key] = v == 1
                self.log("gnss emu: search %s (restart)" % ",".join(str(v) for v in want))
                if self.state == "on":
                    # the receiver restarts: no output, then a hot start
                    self.on_since = self.now()
                    self.acq_t0 = self.on_since + self.search_restart_s
                    self.fix_at = self.acq_t0 + 1.5
                    self._banner()
            return
        elif cmd == 67:
            self._ack(cmd)
            self._send(sentence("PAIR067,%s,0" % ",".join(str(v) for v in self.search_mask())))
            return
        elif cmd == 650:
            self._ack(cmd)
            self.state = "parked"
            self.fix_at = None
            self.log("gnss emu: parked ($PAIR650)")
            return
        elif cmd == 864 and len(args) >= 3:
            new_baud = int(args[2])
        else:
            self.log("gnss emu: $PAIR%03d %s (acked)" % (cmd, ",".join(args)))
        self._ack(cmd)
        if new_baud:
            self.baud = new_baud
            self.log("gnss emu: baud %d" % new_baud)

    # ---- output -----------------------------------------------------------

    def start(self):
        self._task = asyncio.get_running_loop().create_task(self._run())

    def stop(self):
        if self._task:
            self._task.cancel()

    async def _run(self):
        while True:
            step = self.interval_ms / 1000.0
            utc = self.clock.utc()
            nxt = (math.floor(utc / step) + 1) * step
            await asyncio.sleep(max(0.001, nxt - utc))
            if self.state != "on" or self.now() - (self.on_since or 0) < self.wake_delay_s:
                continue
            try:
                self.emit(nxt)
            except Exception as e:
                self.log("gnss emu: error %r" % (e,))

    def has_fix(self, s):
        """Fix timing (acquisition, loss, hot start); geometry is checked in sky()."""
        if self.fix_at is None or self.now() < self.fix_at:
            return False
        if self.signal_lost(s):
            if not self._was_lost:
                self._lost_since = self.now()
            self._was_lost = True
            return False
        if self._was_lost:
            # signal back: hot start
            self._was_lost = False
            self._lost_since = None
            self.acq_t0 = self.now()
            self.fix_at = self.now() + 1.5
            return False
        return True

    def signal_lost(self, s):
        pos = s.get("pos", 0.0)
        return (self.loss or self.in_dropout(pos) or s.get("lat") is None
                or self.condition_at(pos) == "tunnel")

    def sky(self, utc, s, timing_ok):
        """[[talker, prn, el, az, cn0_l1, cn0_l5, used]] for one epoch (el/az None
        when unknown, C/N0 None when not tracked) and the condition."""
        pos = s.get("pos", 0.0)
        cond = self.condition_at(pos)
        lost = self.signal_lost(s)
        if s.get("lat") is not None:
            self._last_pos = (s["lat"], s["lon"], s.get("alt") or 0.0)
        frame = obs_frame(*self._last_pos)
        now = self.now()
        acq = 1.0
        if not timing_ok and self.fix_at is not None and self.acq_t0 is not None:
            span = max(0.5, self.fix_at - self.acq_t0)
            acq = (now - self.acq_t0) / span
        list_lost = lost and (self._lost_since is None or now - self._lost_since < TUNNEL_LIST_S)
        axis = (s.get("heading") or 0.0) % 180.0
        rnd = self.rnd
        out = []
        for sat in SATS:
            if not self.systems.get(sat.talker, True):
                continue
            el, az = look(sat.ecef(utc), frame)
            if el < EL_MASK:
                continue
            key = (sat.talker, sat.prn)
            nz = self._cn0.get(key, 0.0) * 0.8 + rnd.gauss(0.0, 0.8)
            self._cn0[key] = nz
            cn = 27.0 + 21.0 * math.sqrt(math.sin(math.radians(el))) + sat.bias + nz
            reflected = False
            if cond == "urban" and el < 40.0:
                d = abs((az % 180.0) - axis)
                if min(d, 180.0 - d) > 25.0:
                    if (sat.prn + int(utc // 30)) % 2:
                        continue                    # behind a building: not tracked
                    cn -= 12.0
                    reflected = True
            c1 = int(max(0.0, min(55.0, cn)) + 0.5)
            c5 = None
            if self.dual_band and sat.l5:
                c5 = int(max(0.0, min(55.0, cn - 2.0 + 0.5 * nz)) + 0.5)
            if lost:
                if not list_lost:
                    continue
                c1 = c5 = None
            elif acq < 1.0:
                # acquisition: strong satellites first
                order = 0.65 * (1.0 - math.sin(math.radians(el))) + 0.35 * _frac(sat.prn * 0.618 + sat.sysid * 0.31)
                if order * 0.9 > acq:
                    c1 = c5 = None
            if c1 is not None and c1 < 10:
                c1 = None
            if c5 is not None and c5 < 10:
                c5 = None
            used = (timing_ok and c1 is not None and el >= EL_USE and c1 >= CN0_USE
                    and not reflected)
            known = timing_ok or self.almanac
            out.append([sat.talker, sat.prn + TALKERS[sat.talker][3],
                        el if known else None, az if known else None, c1, c5, used])
        return out, cond

    def emit(self, utc):
        for line in self.epoch_sentences(utc, self.player.sample()):
            self._send(line)

    def epoch_sentences(self, utc, s):
        """All sentences of one epoch at `utc` for tape sample `s` (also used by
        tests and goldens without the asyncio loop)."""
        self._epoch += 1
        self.condition_at(s.get("pos", 0.0))       # scripted cold starts happen first
        timing = self.has_fix(s)
        sats, cond = self.sky(utc, s, timing)
        used = [x for x in sats if x[6]]
        geo = dops([(x[2], x[3]) for x in used]) if len(used) >= 3 else None
        fix = timing and geo is not None
        if not fix:
            for x in sats:
                x[6] = False
            used = []
        else:
            self.had_fix = True
            self.almanac = True
            self.counts["fixes"] += 1
        tm = _time.gmtime(int(utc))
        hms = "%02d%02d%02d.%03d" % (tm.tm_hour, tm.tm_min, tm.tm_sec, int(round((utc % 1) * 1000)) % 1000)
        dmy = "%02d%02d%02d" % (tm.tm_mday, tm.tm_mon, tm.tm_year % 100)
        out = []
        pdop = hdop = vdop = None
        if fix:
            pdop, hdop, vdop = geo
            dim = 3 if len(used) >= 4 else 2
            uere = 2.5 if self.dual_band else 4.0
            if cond == "urban":
                uere *= 3.0
            sd_h = min(50.0, hdop * uere)
            sd_v = min(80.0, (vdop if dim == 3 else 5.0) * uere)
            nw = self._noise
            for i, sd in ((0, sd_h * 0.7), (1, sd_h * 0.7), (2, sd_v)):
                nw[i] = nw[i] * 0.9 + self.rnd.gauss(0, sd * 0.44)
            lat = s["lat"] + math.degrees(nw[0] / 6371008.8)
            lon = s["lon"] + math.degrees(nw[1] / (6371008.8 * math.cos(math.radians(s["lat"]))))
            alt = (s.get("alt") or 0.0) + nw[2]
            la, ns = _lat(lat)
            lo, ew = _lon(lon)
            spd = (s.get("speed") or 0.0) * KNOTS
            cog = s.get("heading") or 0.0
            if self._want(NMEA_RMC):
                out.append(sentence("GNRMC,%s,A,%s,%s,%s,%s,%.3f,%.2f,%s,,,A,V"
                                    % (hms, la, ns, lo, ew, spd, cog, dmy)))
            if self._want(NMEA_GGA):
                out.append(sentence("GNGGA,%s,%s,%s,%s,%s,1,%02d,%.2f,%.1f,M,%.1f,M,,"
                                    % (hms, la, ns, lo, ew, min(len(used), 99), hdop,
                                       alt, GEOID_SEP_M)))
            if self._want(NMEA_GSA):
                for talker in TALKER_ORDER:
                    if not self.systems.get(talker, True):
                        continue
                    sysid, _l1, _l5, _off = TALKERS[talker]
                    prns = [x[1] for x in used if x[0] == talker]
                    for k in range(0, max(1, len(prns)), 12):
                        part = prns[k:k + 12]
                        fields = ["%02d" % p for p in part] + [""] * (12 - len(part))
                        out.append(sentence("GNGSA,A,%d,%s,%.2f,%.2f,%.2f,%d"
                                            % (dim, ",".join(fields), pdop, hdop,
                                               vdop if dim == 3 else 99.99, sysid)))
            if self._want(NMEA_GLL):
                out.append(sentence("GNGLL,%s,%s,%s,%s,%s,A,A" % (la, ns, lo, ew, hms)))
            if self._want(NMEA_VTG):
                out.append(sentence("GNVTG,%.2f,T,,M,%.3f,N,%.3f,K,A" % (cog, spd, spd * 1.852)))
            if self._want(NMEA_GST):
                rms = uere * (1.0 + 0.1 * abs(nw[0]))
                out.append(sentence("GNGST,%s,%.1f,%.1f,%.1f,%.1f,%.1f,%.1f,%.1f"
                                    % (hms, rms, sd_h * 0.8, sd_h * 0.6, cog % 180.0,
                                       sd_h * 0.7, sd_h * 0.7, sd_v)))
        else:
            if self._want(NMEA_RMC):
                out.append(sentence("GNRMC,%s,V,,,,,,,%s,,,N,V" % (hms, dmy)))
            if self._want(NMEA_GGA):
                out.append(sentence("GNGGA,%s,,,,,0,00,,,M,,M,," % hms))
            if self._want(NMEA_GLL):
                out.append(sentence("GNGLL,,,,,%s,V,N" % hms))
            if self._want(NMEA_VTG):
                out.append(sentence("GNVTG,,T,,M,,N,,K,N"))
            if self._want(NMEA_GSA):
                for talker in TALKER_ORDER:
                    if self.systems.get(talker, True):
                        out.append(sentence("GNGSA,A,1,,,,,,,,,,,,,,,,%d" % TALKERS[talker][0]))
        if self._want(NMEA_GSV):
            for talker in TALKER_ORDER:
                if not self.systems.get(talker, True):
                    continue
                group = sorted((x for x in sats if x[0] == talker), key=lambda x: x[1])
                _sys, l1, l5, _off = TALKERS[talker]
                if not group:
                    # nothing in view: an empty GSV (assumed, as other receivers do)
                    out.append(sentence("%sGSV,1,1,00,%X" % (talker, l1)))
                    continue
                out += self._gsv(talker, group, l1, 4)
                if l5 is not None and self.dual_band:
                    g5 = [x for x in group if x[5] is not None]
                    if g5:
                        out += self._gsv(talker, g5, l5, 5)
        if self._want(NMEA_ZDA):
            out.append(sentence("GNZDA,%s,%02d,%02d,%04d,," % (hms, tm.tm_mday, tm.tm_mon,
                                                              tm.tm_year)))
        if self.systems.get("GA", True):
            # Galileo return link message: no $PAIR062 type turns it off
            out.append(sentence("GARLM,000000000000000,%s,F,0000" % hms))
        self.last = {"fix": fix, "condition": cond, "sats_used": len(used),
                     "sats_view": len({(x[0], x[1]) for x in sats}),
                     "hdop": hdop, "pdop": pdop, "vdop": vdop}
        return out

    def _gsv(self, talker, group, sig, snr_idx):
        out = []
        total = (len(group) + 3) // 4
        for k in range(total):
            part = group[4 * k:4 * k + 4]
            f = []
            for x in part:
                el = "" if x[2] is None else "%02d" % int(round(x[2]))
                az = "" if x[3] is None else "%03d" % (int(round(x[3])) % 360)
                snr = "" if x[snr_idx] is None else "%02d" % x[snr_idx]
                f.append("%02d,%s,%s,%s" % (x[1], el, az, snr))
            out.append(sentence("%sGSV,%d,%d,%02d,%s,%X"
                                % (talker, total, k + 1, len(group), ",".join(f), sig)))
        return out

    def _want(self, kind):
        r = self.rates.get(kind, 1)
        return r > 0 and self._epoch % r == 0

    def status(self):
        s = self.player.sample()
        return {"state": self.state, "fix": self.has_fix_peek(s), "baud": self.baud,
                "loss": self.loss, "condition": self._cond_peek(s.get("pos", 0.0)),
                "sky": dict(self.last), "counts": dict(self.counts)}

    def has_fix_peek(self, s):
        if self.fix_at is None or self.now() < self.fix_at:
            return False
        pos = s.get("pos", 0.0)
        return not (self.loss or self.in_dropout(pos) or s.get("lat") is None
                    or self._cond_peek(pos) == "tunnel")

    def _cond_peek(self, pos):
        if self.condition:
            return self.condition
        for start, dur, kind in self.conditions:
            if kind != "cold" and start <= pos < start + dur:
                return kind
        return None
