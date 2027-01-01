# SPDX-License-Identifier: GPL-3.0-or-later
"""GNSS receiver (Airoha AG3352Q on UART0, TX 1 / RX 0): NMEA and $PAIR.

Ported from c606-oss main/gps.c (GPL-3.0-or-later, c606-oss authors),
modified for the C706 MicroPython firmware.

- Baud probing: BAUDS in order (115200 first on the C706), rotating every
  2 s until a sentence with a valid checksum arrives; then the rate stays.
- Sentences: RMC, GGA, GSA, GSV, GST, VTG from any talker (GN, GP, GL, GA,
  GB, BD, GQ, GI ...), checksum required; $PAIR001,<cmd>,<result> acks.
  GLL and ZDA are only noted (the output check); GARLM is ignored.
- Output (decision 261231-198): with `trim` (the app) GLL, VTG and ZDA are
  turned off ($PAIR062,<type>,0: nothing reads them; VTG only stood in for a
  missing RMC); GSV comes every fix while a sky view shows, every gsv_slow
  fixes while the in-view count is on screen (want_view()), and not at all
  otherwise (gsv_idle = 0). `output_defaults` (the self-test rig) sends
  $PAIR062,-1,0 once: the receiver's own full output.
- Output check (decision 261231-199): the driver watches what the receiver
  sends against what it was told (a trimmed sentence back, GSV more or less
  often than set, GST missing, a constellation that is off, a $PAIR021
  restart banner) and sends the whole configuration again, at most
  GUARD_CAP times an hour with GUARD_GAP_MS between corrections, one log
  line each. Receiver restarts of any cause show up this way.
- Telemetry (base units): lat, lon (degrees), gnss_alt (m, MSL), gnss_speed
  (m/s), heading (degrees true), fix (0 none, 2 2D, 3 3D), sats (used),
  sats_view (in view: per talker the largest GSV count over its signals,
  summed over talkers), hdop, pdop, vdop, fix_type (FIX_* code below),
  gnss_acc (estimated horizontal accuracy, m), ttff (s), utc (Unix s, an int).
  The UTC clock (hal.clock.set_gnss) is set from RMC date + time, in whole
  seconds (the fraction of the RMC time is dropped).
- Sky table (`.sky`, class Sky): a fixed-size satellite table filled from
  GSV (per signal / band, NMEA 4.11 signal ids) and GSA (used in fix), aged
  per GSV cycle. API in Sky's docstring and docs/design/gnss-view.md.
- Accuracy (`.est_acc`, `.acc_method`): GST's sqrt(lat_err^2 + lon_err^2)
  (1-sigma horizontal) while a GST is under 3 s old, else HDOP x UERE_M.
- TTFF (`.ttff_s`): from the first sentence after power-up (or wake(),
  hard_reset(), a PAIR004..007 restart) to the first fix.
- Wake: the vendor parks the receiver in RTC mode ($PAIR650,0); the nRF GPS
  power-on command (sent by NrfLink with every handshake retry) wakes it.
  The first NMEA can take about a minute after that.
- vendor_init(): the vendor's Airoha command flow $PAIR867,0,0 ->
  $PAIR866,0,0,0 -> $PAIR490,1 -> $PAIR491. It only tunes EPO/A-GNSS
  behaviour; c606-oss does not send it and its receiver works without it, so
  nothing calls it by default (untested).
- assist_time() / upload_epo(): PAIR590 reference time and PAIR471 host EPO,
  one command at a time, each waiting for $PAIR001,<cmd>,0 (4 s timeout).
- assist_from_file(): with epo_path set (gnss_aid.epo_path(root), i.e.
  <root>/c706/gnss/epo.bin, the vendor A-GNSS archive), run() starts it as
  its own task after the baud lock: it waits up to EPO_WAIT_S for a time,
  picks the GPS set valid now and sends PAIR590 (only with GNSS or network
  time) and the 32 PAIR471 records. Skipped once the receiver has a fix;
  never raises; .epo_state says what happened. Untested on the C706.
- park(): $PAIR650,0 before power-off; request_power_mode("normal" | "save"):
  $PAIR732 adaptive low power, sent by run() after the baud lock (untested;
  docs/design/power.md). The PAIR set documented for the AG3352-based LC76G
  has no L1/L5 band selection ($PAIR158, BDS B1C on/off, is its only band
  switch) and lists those modules as L1-only; whether the C706's receiver
  tracks L5 is open (battery review O3), so nothing here touches bands.

Float precision: MicroPython on the ESP32-S3 uses 32-bit floats, so lat/lon
are good to about 4e-6 degrees (~0.4 m); .lat_e7 / .lon_e7 keep the integer
value at 1e-7 degrees.
"""

import asyncio
import gc
import math
import os
from array import array

from c706 import compat
from c706.compat import const, ticks_diff, ticks_us
from c706.devices import gnss_aid, timeutil

BAUDS = (115200, 921600, 460800, 230400, 9600)
PROBE_MS = const(2000)
READ_RETRY_MS = const(100)    # pause after a read that raised, before the next one
FAULT_LOGS = const(3)         # reader errors of one kind logged in full (then every 100th)
ACK_TIMEOUT_MS = const(4000)
LINE_MAX = const(256)
MAX_FIELDS = const(40)
KNOT = 0.514444

_POW10 = (1.0, 10.0, 100.0, 1000.0, 10000.0, 100000.0, 1e6, 1e7, 1e8, 1e9)
_DOLLAR = const(0x24)
_STAR = const(0x2A)
_COMMA = const(0x2C)

# ---- satellite table -------------------------------------------------------

MAX_SV = const(64)            # satellites kept at once (a multi-GNSS sky has 30..50)
AGE_CYCLES = const(1)         # dropped when not listed for more than this many GSV cycles
GST_MAX_AGE_MS = const(3000)
GGA_MAX_AGE_MS = const(2500)  # a GGA quality older than this says nothing about a void RMC
NO_GSV_EPOCHS = const(10)     # epochs without any GSV after which the table ages anyway (> GSV_SLOW)
UERE_M = 3.0                  # user equivalent range error for HDOP x UERE (assumed)

# constellations: NMEA 4.11 system ids 1..6, plus 7 for SBAS (ours)
SYS_GPS = const(1)
SYS_GLONASS = const(2)
SYS_GALILEO = const(3)
SYS_BEIDOU = const(4)
SYS_QZSS = const(5)
SYS_NAVIC = const(6)
SYS_SBAS = const(7)
SYS_NAMES = ("", "GPS", "GLONASS", "Galileo", "BeiDou", "QZSS", "NavIC", "SBAS")
SYS_LETTERS = ("?", "G", "R", "E", "C", "J", "I", "S")

# bands of the SNR columns: 0 = L1 / E1 / B1 / G1, 1 = L5 / E5a / B2a
BAND_NAMES = ("L1", "L5")
# NMEA 4.11 signal id (index, 0..15) -> band, per system; -1 = other band (not kept)
_BAND = (
    b"\x00" * 16,                                                   # unknown system
    b"\x00\x00\x00\x00\xff\xff\xff\x01\x01" + b"\xff" * 7,          # GPS: 1-3 L1, 7-8 L5
    b"\x00\x00\x00\xff\xff" + b"\xff" * 11,                         # GLONASS: 1-2 G1
    b"\x00\x01\xff\xff\xff\xff\x00\x00" + b"\xff" * 8,              # Galileo: 1 E5a, 6-7 E1
    b"\x00\x00\x00\x00\x00\x01" + b"\xff" * 10,                     # BeiDou: 1-4 B1, 5 B2a
    b"\x00\x00\x00\x00\x00\xff\xff\x01\x01" + b"\xff" * 7,          # QZSS: 1-4 L1, 7-8 L5
    b"\x01\x01\xff\x01\xff\x00" + b"\xff" * 10,                     # NavIC: 1, 3 L5, 5 L1
    b"\x00\x00" + b"\xff" * 14,                                     # SBAS: L1
)

# fix types (telemetry channel fix_type)
FIX_NONE = const(0)
FIX_2D = const(2)
FIX_3D = const(3)
FIX_DGPS = const(4)
FIX_RTK_FLOAT = const(5)
FIX_RTK = const(6)
FIX_DR = const(7)
FIX_LABELS = ("No fix", "No fix", "2D", "3D", "DGPS", "RTK float", "RTK", "DR")

_NO_EL = const(255)
_NO_AZ = const(0xFFFF)
NO_EL = 255                   # public copies for the view
NO_AZ = 0xFFFF

# $PAIR062 sentence types (Quectel LC29H&LC79H Series GNSS Protocol
# Specification V1.1, 2.3.13; each acknowledged by the C706's receiver,
# verified on hardware 2026-12-31). -1 resets every type to its default.
NMEA_GGA = const(0)
NMEA_GLL = const(1)
NMEA_GSA = const(2)
NMEA_GSV = const(3)
NMEA_RMC = const(4)
NMEA_VTG = const(5)
NMEA_ZDA = const(6)
NMEA_GST = const(8)
NMEA_DEFAULTS = const(-1)
# turned off with `trim` (decision 261231-198): nothing in the firmware reads
# GLL or ZDA, and VTG only stands in for a missing RMC
TRIM_TYPES = (NMEA_GLL, NMEA_VTG, NMEA_ZDA)
TRIM_NAMES = {NMEA_GLL: "GLL", NMEA_VTG: "VTG", NMEA_ZDA: "ZDA"}

# GSV output rate ($PAIR062,3,<n>, decisions 261230-110 and 261231-198): every
# fix while a sky view polled within SKY_HOLD_MS (want_sky()), every GSV_SLOW
# fixes while the in-view count was read within SKY_HOLD_MS (want_view()),
# else gsv_idle (the app: 0, off; None: GSV_SLOW as before)
GSV_SLOW = const(5)
SKY_HOLD_MS = const(3000)
RATE_TRIES = const(3)         # $PAIR062 sends without an ack before giving up (until it changes)

# GST (decision 261231-196): $PAIR062,8,1 while gst_on; the AG3335M firmware
# of the C706 acknowledged it and printed $GNGST at 1 Hz (verified on hardware
# 2026-12-31). Off by default in the receiver ($PAIR063,8 -> 0).
GST_TRIES = const(3)

# output check (decision 261231-199)
GUARD_GRACE_MS = const(3000)  # after a command: what comes is not held against the receiver
GUARD_STRIKES = const(2)      # GSV epochs out of step, in a row, before it counts
GST_MISS_EPOCHS = const(5)    # epochs with a fix but without GST while it is on
GSV_MISS_TIMES = const(3)     # GSV missing for this many of its periods (plus 2 epochs)
OWN_RESTART_MS = const(10000) # a $PAIR021 this soon after our own restart is ours
GUARD_WINDOW_MS = 3600000     # corrections are counted over the last hour
GUARD_CAP = const(6)          # at most this many corrections in it
# wait after the last correction before the n-th one in the hour (n = 1..5)
GUARD_GAP_MS = (0, 10000, 30000, 60000, 120000, 300000)
WHY_TRIM = const(1)
WHY_GSV_FAST = const(2)
WHY_GSV_SLOW = const(4)
WHY_GST = const(8)
WHY_SYS = const(16)
WHY_RESTART = const(32)
WHY_TEXT = ((WHY_RESTART, "restart banner"), (WHY_GSV_FAST, "GSV too often"),
            (WHY_GSV_SLOW, "GSV too rare"), (WHY_GST, "GST missing"),
            (WHY_SYS, "a constellation that is off"))

# constellation search mode ($PAIR066 set / $PAIR067 query, decision
# 261231-197). Fields: GPS, GLONASS, Galileo, BeiDou, QZSS, reserved (0).
# Sources: Quectel LC29H Series GNSS Protocol Specification V1.3, 2.4.15 /
# 2.4.16, and LC26G & LC76G & LC86G GNSS Protocol Specification V1.4, 2.4.16 /
# 2.4.17 (the same command on the Airoha AG3335 / AG3352 family). On the C706
# (verified on hardware 2026-12-31; the receiver reports firmware
# AG3335M_V3.1.3, dual band on): default 1,1,1,1,1,0; an accepted set is acked
# $PAIR001,066,1 then ,0, the receiver restarts and its fix is back within
# about 7 s; any other set gets result 4 and nothing changes; the set survives
# $PAIR650 parking but not the nRF hard reset (back to the default).
SEARCH_ORDER = (SYS_GPS, SYS_GLONASS, SYS_GALILEO, SYS_BEIDOU, SYS_QZSS)
SEARCH_ALL = const(0x3E)      # bits 1..5: GPS, GLONASS, Galileo, BeiDou, QZSS
_G = 1 << SYS_GPS
_R = 1 << SYS_GLONASS
_E = 1 << SYS_GALILEO
_C = 1 << SYS_BEIDOU
_J = 1 << SYS_QZSS
# the sets the C706's receiver accepted (all 16 with GPS and 4 without were
# tried, 2026-12-31): GLONASS only with Galileo and BeiDou, GPS never alone
SEARCH_SETS = (_G | _R | _E | _C | _J, _G | _R | _E | _C, _G | _E | _C | _J, _G | _E | _C,
               _G | _E | _J, _G | _E, _G | _C | _J, _G | _C, _C | _J, _C)
SYS_TRIES = const(3)          # rounds without an answer before "no answer"
SYS_SETTLE_MS = const(4000)   # after an accepted $PAIR066: the receiver restarts
SYS_REPLY_MS = const(600)     # wait for the $PAIR067 reply after its ack

# power modes ($PAIR732, c706.power setting "gnss_power")
POWER_MODES = ("normal", "save")
MODE_TRIES = const(3)         # $PAIR732 sends without any ack before giving up
MODE_RETRY_S = 10

# host EPO from a file (assist_from_file)
EPO_MAX = const(262144)       # archive size limit (the vendor's is about 168 KB)
EPO_WAIT_S = 120              # after the baud lock: give up without a time by then
EPO_RX_TIME_S = 20            # wait this long for the receiver's own time before the RTC's
EPO_READ = const(16384)       # file read piece (other tasks run between pieces)
EPO_TIME_SOURCES = ("gnss", "net")   # hal.clock sources trusted for $PAIR590


def fix_label(code):
    if code is None or code < 0 or code >= len(FIX_LABELS):
        return FIX_LABELS[0]
    return FIX_LABELS[code]


def search_body(mask):
    """$PAIR066 body for a system mask (bit SYS_*): GPS is always on."""
    mask |= 1 << SYS_GPS
    return "PAIR066,%d,%d,%d,%d,%d,0" % tuple(1 if mask & (1 << s) else 0 for s in SEARCH_ORDER)


def systems_text(mask, sep=", "):
    """"GPS, Galileo, BeiDou" for a system mask (None: "")."""
    if mask is None:
        return ""
    out = []
    for s in SEARCH_ORDER:
        if mask & (1 << s):
            out.append(SYS_NAMES[s])
    return sep.join(out)


def _hexval(c):
    if 48 <= c <= 57:
        return c - 48
    if 65 <= c <= 70:
        return c - 55
    if 97 <= c <= 102:
        return c - 87
    return -1


def _talker_sys(t0, t1):
    """System id of a talker (0 for GN / unknown: decided per PRN)."""
    if t0 == 0x47:                     # G.
        if t1 == 0x50:
            return SYS_GPS
        if t1 == 0x4C:
            return SYS_GLONASS
        if t1 == 0x41:
            return SYS_GALILEO
        if t1 == 0x42:
            return SYS_BEIDOU
        if t1 == 0x51:
            return SYS_QZSS
        if t1 == 0x49:
            return SYS_NAVIC
        return 0
    if t0 == 0x42 and t1 == 0x44:      # BD
        return SYS_BEIDOU
    if t0 == 0x51 and t1 == 0x5A:      # QZ
        return SYS_QZSS
    return 0


def norm_prn(sys, prn):
    """(system, satellite number) of a PRN as a talker reports it, packed as
    system << 8 | number, or -1 when out of range. Accepts the NMEA 4.11
    numbering (number within the system) and the older extended ranges
    (SBAS 33-64, GLONASS 65-96, QZSS 193-202, BeiDou 201-263 / 401-463,
    Galileo 301-336). SBAS keeps its PRN (120-158)."""
    if prn is None or prn <= 0:
        return -1
    if sys == 0:
        if prn <= 32:
            return 0x100 | prn
        if prn <= 64:
            return (SYS_SBAS << 8) | (prn + 87)
        if prn <= 96:
            return (SYS_GLONASS << 8) | (prn - 64)
        if 120 <= prn <= 158:
            return (SYS_SBAS << 8) | prn
        if 193 <= prn <= 200:
            return (SYS_QZSS << 8) | (prn - 192)
        if 201 <= prn <= 263:
            return (SYS_BEIDOU << 8) | (prn - 200)
        if 301 <= prn <= 336:
            return (SYS_GALILEO << 8) | (prn - 300)
        if 401 <= prn <= 463:
            return (SYS_BEIDOU << 8) | (prn - 400)
        return -1
    if sys == SYS_GPS:
        if prn <= 32:
            return 0x100 | prn
        if prn <= 64:
            return (SYS_SBAS << 8) | (prn + 87)
        if 120 <= prn <= 158:
            return (SYS_SBAS << 8) | prn
        if 193 <= prn <= 202:
            return (SYS_QZSS << 8) | (prn - 192)
        return -1
    if sys == SYS_GLONASS:
        if 65 <= prn <= 96:
            prn -= 64
        elif prn > 32:
            return -1
    elif sys == SYS_GALILEO:
        if 301 <= prn <= 336:
            prn -= 300
        elif prn > 36:
            return -1
    elif sys == SYS_BEIDOU:
        if 401 <= prn <= 463:
            prn -= 400
        elif 201 <= prn <= 263:
            prn -= 200
        elif prn > 63:
            return -1
    elif sys == SYS_QZSS:
        if 193 <= prn <= 202:
            prn -= 192
        elif prn > 10:
            return -1
    elif sys == SYS_NAVIC:
        if prn > 14:
            return -1
    else:
        return -1
    return (sys << 8) | prn


def band_of(sys, sig):
    """Band column (0 L1-class, 1 L5-class) of NMEA signal id `sig`, -1 if other."""
    if sys < 0 or sys > 7 or sig < 0 or sig > 15:
        return -1
    b = _BAND[sys][sig]
    return -1 if b == 255 else b


class Sky:
    """Fixed-size satellite table; nothing is allocated per sentence.

    Slot i is in use when sys[i] != 0. Per slot:
      sys[i]        constellation (SYS_*), prn[i] number within it (SBAS: PRN)
      el[i]         elevation in degrees 0..90, 255 = unknown
      az[i]         azimuth in degrees 0..359, 0xFFFF = unknown
      snr[2i + b]   C/N0 in dB-Hz on band b (0 L1, 1 L5), 0 = not tracked
      bands[i]      bit b set: listed on band b in the current GSV cycle
      used[i]       1 when the last GSA lists it as used in the fix
      seen[i]       GSV cycle (0..255) when last listed by GSV or GSA
    Counters: n (slots in use), cycle (GSV cycle, mod 256), version
    (incremented whenever the table changed: redraw when it differs),
    multiband (a band-1 signal was ever reported), overflow (satellites
    dropped because the table was full), bad (unusable PRNs).
    A satellite missing from the GSV / GSA output for more than AGE_CYCLES
    cycles is removed; a band missing for as long loses its SNR.
    """

    def __init__(self):
        self.sys = bytearray(MAX_SV)
        self.prn = bytearray(MAX_SV)
        self.el = bytearray(MAX_SV)
        self.az = array("H", [0] * MAX_SV)
        self.snr = bytearray(2 * MAX_SV)
        self.bands = bytearray(MAX_SV)
        self.used = bytearray(MAX_SV)
        self.seen = bytearray(MAX_SV)
        self.bseen = bytearray(2 * MAX_SV)
        self._map = bytearray(8 * 64)       # sys * 64 + (prn & 63) -> slot + 1
        self.n = 0
        self.cycle = 0
        self.version = 0
        self.multiband = False
        self.overflow = 0
        self.bad = 0

    def clear(self):
        for i in range(MAX_SV):
            if self.sys[i]:
                self.remove(i)
        self.version += 1

    def find(self, sys, prn):
        k = self._map[sys * 64 + (prn & 63)]
        if k and self.sys[k - 1] == sys and self.prn[k - 1] == prn:
            return k - 1
        return -1

    def slot(self, sys, prn):
        """Slot of a satellite, created when new; -1 when the table is full."""
        m = sys * 64 + (prn & 63)
        k = self._map[m]
        if k and self.sys[k - 1] == sys and self.prn[k - 1] == prn:
            return k - 1
        for i in range(MAX_SV):
            if self.sys[i] == 0:
                self.sys[i] = sys
                self.prn[i] = prn
                self.el[i] = _NO_EL
                self.az[i] = _NO_AZ
                self.snr[2 * i] = 0
                self.snr[2 * i + 1] = 0
                self.bands[i] = 0
                self.used[i] = 0
                self.seen[i] = self.cycle
                self._map[m] = i + 1
                self.n += 1
                return i
        self.overflow += 1
        return -1

    def remove(self, i):
        sys = self.sys[i]
        if not sys:
            return
        m = sys * 64 + (self.prn[i] & 63)
        if self._map[m] == i + 1:
            self._map[m] = 0
        self.sys[i] = 0
        self.used[i] = 0
        self.bands[i] = 0
        self.snr[2 * i] = 0
        self.snr[2 * i + 1] = 0
        self.n -= 1

    def advance(self):
        """Start a new GSV cycle: age out what the last cycle did not list."""
        c = (self.cycle + 1) & 255
        self.cycle = c
        for i in range(MAX_SV):
            if not self.sys[i]:
                continue
            bits = self.bands[i]
            if bits & 1 and (c - self.bseen[2 * i]) & 255 > AGE_CYCLES:
                self.snr[2 * i] = 0
                bits &= 2
            if bits & 2 and (c - self.bseen[2 * i + 1]) & 255 > AGE_CYCLES:
                self.snr[2 * i + 1] = 0
                bits &= 1
            self.bands[i] = bits
            if (c - self.seen[i]) & 255 > AGE_CYCLES:
                self.remove(i)
        self.version += 1

    def clear_used(self, sys):
        """Clear the used flags of one system (0 = all)."""
        for i in range(MAX_SV):
            if self.sys[i] and (sys == 0 or self.sys[i] == sys):
                self.used[i] = 0

    def best_snr(self, i):
        a = self.snr[2 * i]
        b = self.snr[2 * i + 1]
        return a if a >= b else b

    def count_used(self):
        n = 0
        for i in range(MAX_SV):
            if self.sys[i] and self.used[i]:
                n += 1
        return n

    def count_tracked(self):
        """Satellites with a C/N0 on any band."""
        n = 0
        for i in range(MAX_SV):
            if self.sys[i] and (self.snr[2 * i] or self.snr[2 * i + 1]):
                n += 1
        return n

    def snapshot(self):
        """The table as a list of dicts sorted by system and number (allocates;
        for tests, logs and the simulator, not for drawing)."""
        out = []
        for i in range(MAX_SV):
            s = self.sys[i]
            if not s:
                continue
            el = self.el[i]
            az = self.az[i]
            out.append({
                "sys": SYS_NAMES[s], "letter": SYS_LETTERS[s], "prn": self.prn[i],
                "el": None if el == _NO_EL else el, "az": None if az == _NO_AZ else az,
                "snr": [self.snr[2 * i] or None, self.snr[2 * i + 1] or None],
                "used": bool(self.used[i]), "age": (self.cycle - self.seen[i]) & 255,
            })
        out.sort(key=lambda d: (SYS_NAMES.index(d["sys"]), d["prn"]))
        return out


class Gnss:
    def __init__(self, uart, tel=None, clock=None, utc=None, log=None, bauds=BAUDS, power=None,
                 epo_path=None):
        self.uart = uart
        self.epo_path = epo_path
        self.epo_state = None          # assist_from_file(): None = not run, else a word
        self.epo_sent = 0              # PAIR471 records accepted
        self.epo_expires = 0           # Unix s the uploaded set is valid until
        self.epo_time = None           # "clock" ($PAIR590 sent), "receiver" or "rtc"
        self._epo_task = None
        self.tel = tel
        self.clock = clock
        self.utc_clock = utc
        self.log = log
        self.bauds = bauds
        self.power = power
        self.line = bytearray(LINE_MAX)
        self.fill = 0
        self.overflow = False
        self._fs = array("H", [0] * MAX_FIELDS)
        self._fe = array("H", [0] * MAX_FIELDS)
        self.nf = 0
        self.baud = None
        self.baud_idx = 0
        self._probe_ms = None
        self.sentences = 0
        self.bad_checksum = 0
        self.valid = False
        self.fix = 0
        self.quality = 0
        self.sats = None
        self.sats_view = 0
        self.hdop = None
        self.pdop = None
        self.vdop = None
        self.gsa_fix = 0
        self._gsa_ms = None
        self._gga_ms = None            # when the last GGA came (its quality ages)
        self._rmc_ms = None
        self.lat = None
        self.lon = None
        self.lat_e7 = None
        self.lon_e7 = None
        self.alt = None
        self.speed = None
        self.course = None
        self.utc_s = None
        self.last_rx_ms = None
        self._view = {}
        self._acks = {}
        # sky table, cycles and quality
        self.sky = Sky()
        self._tod = -1                 # time field of the last RMC / GGA (digits)
        self._gsv_since = False        # a GSV arrived since the last cycle start
        self._no_gsv = 0               # epochs without any GSV
        self._gsa_mask = 0             # systems whose used flags this epoch's GSA reset
        self._grp = bytearray(8 * 16)  # GSV group (sys, signal) -> cycle mark of its message 1
        self.fix_type = FIX_NONE
        self.gsa_hdop = None
        self.gst_lat = None            # GST 1-sigma errors, m
        self.gst_lon = None
        self.gst_alt = None
        self._gst_ms = None
        self.est_acc = None            # m, or None without a fix
        self.acc_method = None         # "GST" or "HDOP"
        self._acq_ms = None            # acquisition start (first sentence, wake, restart)
        self.ttff_s = None
        self.fix_start_ms = None       # start of the current fix (None: no fix)
        self.fix_last_ms = None        # last epoch with a fix
        self.gst_smaj = None           # GST error ellipse, 1-sigma m, orientation deg from north
        self.gst_smin = None
        self.gst_orient = None
        self.last_pair = None
        self._lock = asyncio.Lock()
        self.parked = False
        self.power_mode = None         # acknowledged: "normal" | "save" | None (unknown)
        self.power_mode_want = None
        self.power_mode_result = None
        self._mode_pending = False
        self._mode_tries = 0
        self.gsv_slow = GSV_SLOW       # 0: leave the receiver's GSV rate alone
        self.sky_on_demand = False     # True (the app): GSV fills the sky table only while shown
        self.gsv_rate = None           # acknowledged $PAIR062 GSV rate (None: unknown)
        self.gsv_rate_result = None    # last $PAIR062 result (None: no ack)
        self._sky_ms = None            # want_sky(): a sky view polled then
        self._rate_want = None
        self._rate_tries = 0
        self.gst_on = False            # True (the app): ask for GST every fix
        self.gst_rate = None           # acknowledged $PAIR062,8 rate (None: unknown)
        self.gst_result = None
        self._gst_tries = 0
        # output trim (decision 261231-198)
        self.trim = False              # True (the app): GLL, VTG, ZDA off
        self.trim_rates = {}           # type -> acknowledged rate (absent: unknown)
        self.trim_result = None        # last result of a trim command
        self._trim_tries = {}
        self.gsv_idle = None           # GSV rate with nothing shown (the app: 0); None: gsv_slow
        self._view_ms = None           # want_view(): the in-view count was read then
        self.output_defaults = False   # True (the self-test rig): $PAIR062,-1,0 once
        self.defaults_result = None
        self._defaults_tries = 0
        # output check (decision 261231-199)
        self.guard = True              # watch the output and correct it
        self.corrections = 0           # configurations sent again (since start)
        self.guard_capped = 0          # corrections not made: GUARD_CAP reached
        self.guard_last = None         # text of the last correction's reasons
        self._why = 0                  # evidence since the last correction (WHY_*)
        self._why_trim = 0             # trimmed types seen (bit = type)
        self._fixes = []               # ticks of the corrections within the hour
        self._capped = False
        self._cmd_ms = None            # last command sent (grace)
        self._own_restart_ms = None    # last restart we caused ($PAIR066, 004..007)
        self._ep = 0                   # navigation epochs (new RMC / GGA times)
        self._gsv_ep = -1              # epoch of the last GSV
        self._gst_miss = 0             # epochs with a fix since the last GST (or its ack)
        self._gsv_strikes = 0
        # constellations ($PAIR066 / $PAIR067): wanted mask, what the receiver
        # reported, and how the last attempt went (systems_state: None nothing
        # asked, "pending", "ok" read back as wanted, "refused" (systems_result
        # holds the code), "no answer", "mismatch" read back otherwise,
        # "unchecked" accepted but the query got no reply)
        self.systems_want = None
        self.systems = None
        self.systems_state = None
        self.systems_result = None
        self.systems_replies = 0       # $PAIR067 replies parsed
        self.systems_restarts = 0      # accepted $PAIR066 (each restarts the receiver)
        self._sys_tries = 0
        self.sys_settle_ms = SYS_SETTLE_MS
        # run-time counters for c706.diag.perf (reset there): time reader()
        # spent in feed(), its longest call, the longest line in process()
        self.busy_us = 0
        self.busy_max_us = 0
        self.line_max_us = 0
        self.reads = 0
        self.read_bytes = 0
        # exceptions the reader survived: reading the UART, or parsing one
        # sentence (reliability review R14, external review 261230 finding 07a)
        self.read_errors = 0
        self.parse_errors = 0
        self.last_error = None         # repr of the newest of either kind

    def ticks(self):
        if self.clock is not None:
            return self.clock.ticks_ms()
        return compat.ticks_ms()

    def _log(self, msg):
        if self.log is not None:
            self.log("gnss: " + msg)

    def _put(self, ch, v):
        if self.tel is not None and v is not None:
            self.tel.put(ch, v)

    def _put_none(self, ch):
        if self.tel is not None:
            self.tel.put(ch, None)

    def _fault(self, what, n, e):
        """An exception the reader carries on from: kept for the diagnostics,
        logged for the first FAULT_LOGS of its kind and every 100th after."""
        self.last_error = "%s: %r" % (what, e)
        if n <= FAULT_LOGS or n % 100 == 0:
            self._log("%s error %d: %r" % (what, n, e))

    # ---- byte input ---------------------------------------------------------

    def feed(self, data):
        """Feed received bytes (bytes or bytearray)."""
        if not isinstance(data, bytes):
            data = bytes(data)
        line = self.line
        mv = memoryview(data)          # slices of it copy nothing
        n = len(data)
        i = 0
        while i < n:
            j = data.find(b"\n", i)
            end = n if j < 0 else j
            k = end - i
            if k:
                if self.fill + k <= LINE_MAX:
                    line[self.fill:self.fill + k] = mv[i:end]
                    self.fill += k
                else:
                    self.overflow = True
            if j < 0:
                return
            if not self.overflow and self.fill:
                t0 = ticks_us()
                try:
                    self.process(self.fill)
                except Exception as e:  # noqa: BLE001 - one sentence is lost, not the rest
                    self.parse_errors += 1
                    self._fault("sentence", self.parse_errors, e)
                d = ticks_diff(ticks_us(), t0)
                if d > self.line_max_us:
                    self.line_max_us = d
            self.fill = 0
            self.overflow = False
            i = j + 1

    def process(self, n):
        """Check and parse one line held in self.line[:n] (CR/LF optional)."""
        b = self.line
        start = -1
        star = -1
        x = 0
        nf = 0
        fs = self._fs
        fe = self._fe
        for k in range(n):
            c = b[k]
            if c == _DOLLAR:
                start = k
                star = -1
                x = 0
                nf = 1
                fs[0] = k + 1
                continue
            if start < 0 or star >= 0:
                continue
            if c == _STAR:
                star = k
                fe[nf - 1] = k
                continue
            x ^= c
            if c == _COMMA:
                if nf < MAX_FIELDS:
                    fe[nf - 1] = k
                    fs[nf] = k + 1
                    nf += 1
        if start < 0 or star < 0 or star + 2 >= n:
            return False
        h = _hexval(b[star + 1])
        lo = _hexval(b[star + 2])
        if h < 0 or lo < 0 or (h << 4 | lo) != x:
            if self.baud is not None:
                self.bad_checksum += 1
            return False
        self.nf = nf
        now = self.ticks()
        if self.baud is None:
            self.baud = self.bauds[self.baud_idx]
            self._log("NMEA at %d baud" % self.baud)
        self.sentences += 1
        self.last_rx_ms = now
        if self._acq_ms is None:
            self._acq_ms = now
        a = fs[0]
        if fe[0] - a < 5:
            return True
        if b[a] == 0x50 and b[a + 1] == 0x41 and b[a + 2] == 0x49 and b[a + 3] == 0x52:  # PAIR
            self._pair(a)
            return True
        t0 = b[a + 2]
        t1 = b[a + 3]
        t2 = b[a + 4]
        if t0 == 0x52 and t1 == 0x4D and t2 == 0x43:      # RMC
            self._epoch(self._digits(1))
            self._rmc(now)
            self._quality(now)
        elif t0 == 0x47 and t1 == 0x47 and t2 == 0x41:    # GGA
            self._epoch(self._digits(1))
            self._gga()
            self._quality(now)
        elif t0 == 0x47 and t1 == 0x53 and t2 == 0x41:    # GSA
            self._gsa(now, _talker_sys(b[a], b[a + 1]))
        elif t0 == 0x47 and t1 == 0x53 and t2 == 0x56:    # GSV
            self._gsv(b[a], b[a + 1])
        elif t0 == 0x47 and t1 == 0x53 and t2 == 0x54:    # GST
            self._gst(now)
            self._quality(now)
        elif t0 == 0x56 and t1 == 0x54 and t2 == 0x47:    # VTG
            self._trimmed(NMEA_VTG, now)
            self._vtg(now)
        elif t0 == 0x47 and t1 == 0x4C and t2 == 0x4C:    # GLL
            self._trimmed(NMEA_GLL, now)
        elif t0 == 0x5A and t1 == 0x44 and t2 == 0x41:    # ZDA
            self._trimmed(NMEA_ZDA, now)
        return True

    # ---- field access (no allocation apart from the numbers) -----------------

    def _empty(self, i):
        return i >= self.nf or self._fe[i] <= self._fs[i]

    def _char(self, i):
        if self._empty(i):
            return 0
        return self.line[self._fs[i]]

    def _int(self, i):
        if self._empty(i):
            return None
        b = self.line
        v = 0
        neg = False
        for k in range(self._fs[i], self._fe[i]):
            c = b[k]
            if c == 0x2D:
                neg = True
            elif 48 <= c <= 57:
                v = v * 10 + c - 48
            else:
                break
        return -v if neg else v

    def _digits(self, i):
        """All digits of a field as one int (hhmmss.sss -> hhmmsssss), -1 if empty."""
        if self._empty(i):
            return -1
        b = self.line
        v = 0
        n = 0
        for k in range(self._fs[i], self._fe[i]):
            c = b[k]
            if 48 <= c <= 57 and n < 9:
                v = v * 10 + c - 48
                n += 1
        return v

    def _fixed(self, i):
        """(integer of all digits, number of fraction digits, negative) or None."""
        if self._empty(i):
            return None
        b = self.line
        v = 0
        k_frac = -1
        neg = False
        for k in range(self._fs[i], self._fe[i]):
            c = b[k]
            if c == 0x2D:
                neg = True
            elif c == 0x2E:
                k_frac = 0
            elif 48 <= c <= 57:
                v = v * 10 + c - 48
                if k_frac >= 0:
                    k_frac += 1
            else:
                return None
        return v, (k_frac if k_frac > 0 else 0), neg

    def _num(self, i):
        """Decimal field -> float (allocates only the float), None if empty / bad."""
        if self._empty(i):
            return None
        b = self.line
        v = 0
        d = -1
        neg = False
        for k in range(self._fs[i], self._fe[i]):
            c = b[k]
            if 48 <= c <= 57:
                v = v * 10 + c - 48
                if d >= 0:
                    d += 1
            elif c == 0x2E:
                d = 0
            elif c == 0x2D:
                neg = True
            else:
                return None
        x = v / _POW10[d] if 0 < d < 10 else float(v)
        return -x if neg else x

    def _coord_e7(self, i, hemi):
        """ddmm.mmmm field -> degrees * 1e7 (int), sign from the hemisphere field."""
        f = self._fixed(i)
        if f is None:
            return None
        v, k, _ = f
        scale = 10 ** k
        whole = v // scale            # dddmm
        frac = v - whole * scale      # fraction of a minute, k digits
        deg = whole // 100
        minutes = whole - deg * 100
        # minutes * 1e7 / 60, with the fraction carried in integers
        e7 = deg * 10000000 + (minutes * scale + frac) * 10000000 // (60 * scale)
        h = self._char(hemi)
        if h == 0x53 or h == 0x57:    # S / W
            e7 = -e7
        return e7

    def _time(self, i):
        """hhmmss.sss -> whole seconds of day (int) or None. The fraction is
        dropped: a UTC epoch is an integer everywhere (decision
        261230-114500-119); as a float32 it would be today's date in 128 s
        steps."""
        f = self._fixed(i)
        if f is None or self._fe[i] - self._fs[i] < 6:
            return None
        whole = f[0] // (10 ** f[1])
        hh = whole // 10000
        mm = (whole // 100) % 100
        ss = whole % 100
        if hh > 23 or mm > 59 or ss > 60:
            return None
        return hh * 3600 + mm * 60 + ss

    # ---- sentences ---------------------------------------------------------------

    def _rmc(self, now):
        # 1 time, 2 status, 3 lat, 4 N/S, 5 lon, 6 E/W, 7 knots, 8 course, 9 ddmmyy
        self._rmc_ms = now
        self.valid = self._char(2) == 0x41          # 'A'
        tod = self._time(1)
        date = self._int(9)
        if tod is not None and date is not None and self._fe[9] - self._fs[9] == 6:
            dd = date // 10000
            mo = (date // 100) % 100
            yy = date % 100
            if 1 <= dd <= 31 and 1 <= mo <= 12 and 20 <= yy <= 79:
                t = timeutil.days_from_civil(2000 + yy, mo, dd) * 86400 + tod
                self.utc_s = t
                self._put("utc", t)
                f = getattr(self.utc_clock, "set_gnss", None)
                if f is not None:
                    f(t, self.valid)
        if self.valid:
            la = self._coord_e7(3, 4)
            lo = self._coord_e7(5, 6)
            if la is not None and lo is not None:
                self.lat_e7 = la
                self.lon_e7 = lo
                self.lat = la / 1e7
                self.lon = lo / 1e7
                self._put("lat", self.lat)
                self._put("lon", self.lon)
            kn = self._num(7)
            if kn is not None:
                self.speed = kn * KNOT
                self._put("gnss_speed", self.speed)
            c = self._num(8)
            if c is not None:
                self.course = c
                self._put("heading", c)
        self._put_fix(now)

    def _put_fix(self, now):
        if not self.valid:
            fix = 0
        elif self._gsa_ms is not None and ticks_diff(now, self._gsa_ms) < 3000 and self.gsa_fix >= 2:
            fix = self.gsa_fix
        else:
            fix = 3 if self.quality > 0 and self.alt is not None else 2
        self.fix = fix
        self._put("fix", fix)

    def _gga(self):
        # 6 quality, 7 sats used, 8 HDOP, 9 altitude (MSL)
        q = self._int(6)
        self.quality = q if q is not None else 0
        self._gga_ms = self.ticks()
        s = self._int(7)
        if s is not None:
            self.sats = s
            self._put("sats", s)
        h = self._num(8)
        if h is not None:
            self.hdop = h
            self._put("hdop", h)
        alt = self._num(9)
        if self.quality > 0 and alt is not None:
            self.alt = alt
            self._put("gnss_alt", alt)

    def _epoch(self, tod):
        """A new RMC / GGA time starts a navigation epoch: GSA used flags are
        rebuilt, and the sky table starts a new cycle if GSV came since."""
        if tod < 0 or tod == self._tod:
            return
        self._tod = tod
        self._gsa_mask = 0
        self._ep += 1
        if self.guard:
            self._epoch_checks()
        if self._gsv_since:
            self._gsv_since = False
            self._no_gsv = 0
            self.sky.advance()
        elif self.sky.n:
            # no GSV at all for NO_GSV_EPOCHS epochs: the receiver lists nothing
            self._no_gsv += 1
            if self._no_gsv >= NO_GSV_EPOCHS:
                self.sky.advance()

    def _gsa(self, now, tsys):
        # 1 mode, 2 fix type (1 none, 2 2D, 3 3D), 3..14 PRNs used,
        # 15 PDOP, 16 HDOP, 17 VDOP, 18 system id (NMEA 4.10+)
        ft = self._int(2)
        if ft is not None:
            self.gsa_fix = ft
            self._gsa_ms = now
        p = self._num(15)
        if p is not None:
            self.pdop = p
            self._put("pdop", p)
        h = self._num(16)
        if h is not None:
            self.gsa_hdop = h
        v = self._num(17)
        if v is not None:
            self.vdop = v
            self._put("vdop", v)
        sky = self.sky
        sid = self._int(18) if self.nf > 18 else None
        sys = sid if sid is not None and 1 <= sid <= 6 else tsys
        if ft == 1:
            sky.clear_used(0)
            self._gsa_mask = 0xFF
            sky.version += 1
            self._fix_code(now)
            return
        if sys and not self._gsa_mask & (1 << sys):
            self._gsa_mask |= 1 << sys
            sky.clear_used(sys)
        last = -1
        for f in range(3, 15):
            prn = self._int(f)
            if prn is None:
                continue
            code = norm_prn(sys, prn)
            if code < 0:
                sky.bad += 1
                continue
            s = code >> 8
            if s != last:
                last = s
                if self.guard:
                    self._system_seen(s, now)     # used in the fix: searched
            if not self._gsa_mask & (1 << s):
                self._gsa_mask |= 1 << s
                sky.clear_used(s)
            i = sky.slot(s, code & 255)
            if i >= 0:
                sky.used[i] = 1
                sky.seen[i] = sky.cycle
        sky.version += 1
        self._fix_code(now)

    def _gsv(self, t0, t1):
        # 1 messages, 2 message number, 3 satellites in view, then per
        # satellite PRN, elevation, azimuth, C/N0; optional signal id last
        total = self._int(1)
        num = self._int(2)
        if total is None or num is None or num < 1 or num > total or total > 16:
            return
        k = self.nf - 4
        sig = 0
        if k > 0 and k % 4 == 1:
            if not self._empty(self.nf - 1):
                sig = _hexval(self._char(self.nf - 1))
                if sig < 0:
                    return
            k -= 1
        elif k > 0:
            # truncated message: use the complete groups only
            k -= k % 4
        n = self._int(3)
        if n is not None:
            key = (t0 << 16) | (t1 << 8) | sig
            if self._view.get(key) != n:
                self._view[key] = n
                self._sum_view()
        tsys = _talker_sys(t0, t1)
        if self.guard:
            if self._gsv_ep != self._ep:
                self._gsv_epoch(self.ticks())
            if tsys >= SYS_GLONASS:
                self._system_seen(tsys)
        if self.sky_on_demand and not self._sky_shown():
            return                  # the in-view count only: nothing shows the table
        sky = self.sky
        g = tsys * 16 + sig
        mark = (sky.cycle & 0x7F) | 0x80
        if num == 1:
            if self._grp[g] == mark and self._tod < 0:
                # the same group again in one cycle and no RMC / GGA time ever
                # (GSV-only output): start a new cycle here. With RMC / GGA a
                # repeat is a duplicated sentence and changes nothing.
                self._gsa_mask = 0
                self._gsv_since = False
                sky.advance()
                mark = (sky.cycle & 0x7F) | 0x80
            self._grp[g] = mark
        self._gsv_since = True
        cyc = sky.cycle
        for j in range(k // 4):
            f = 4 + 4 * j
            prn = self._int(f)
            if prn is not None:
                code = norm_prn(tsys, prn)
                if code < 0:
                    sky.bad += 1
                else:
                    s = code >> 8
                    i = sky.slot(s, code & 255)
                    if i >= 0:
                        b = band_of(s, sig)
                        el = self._int(f + 1)
                        az = self._int(f + 2)
                        if el is not None and 0 <= el <= 90:
                            sky.el[i] = el
                        elif b == 0:
                            sky.el[i] = _NO_EL
                        if az is not None and 0 <= az <= 360:
                            sky.az[i] = az % 360
                        elif b == 0:
                            sky.az[i] = _NO_AZ
                        if b >= 0:
                            snr = self._int(f + 3)
                            sky.snr[2 * i + b] = snr if snr is not None and 0 < snr < 100 else 0
                            sky.bands[i] |= 1 << b
                            sky.bseen[2 * i + b] = cyc
                            if b == 1:
                                sky.multiband = True
                        sky.seen[i] = cyc
        if num == total:
            sky.version += 1

    def _sum_view(self):
        # per talker the largest count over its signals (L1 and L5 groups
        # list the same satellites), summed over talkers
        total = 0
        v = self._view
        for key in v:
            n = v[key]
            t = key >> 8
            best = True
            for k2 in v:
                if k2 != key and k2 >> 8 == t and (v[k2] > n or (v[k2] == n and k2 < key)):
                    best = False
                    break
            if best:
                total += n
        self.sats_view = total
        self._put("sats_view", total)

    def _gst(self, now):
        # 1 time, 2 RMS of ranges, 3 semi-major, 4 semi-minor, 5 orientation,
        # 6 lat error, 7 lon error, 8 alt error (1-sigma, m)
        la = self._num(6)
        lo = self._num(7)
        if la is None or lo is None:
            return
        self.gst_lat = la
        self.gst_lon = lo
        self.gst_alt = self._num(8)
        self.gst_smaj = self._num(3)
        self.gst_smin = self._num(4)
        self.gst_orient = self._num(5)
        self._gst_ms = now
        self._gst_miss = 0

    def _fix_code(self, now):
        q = self.quality
        if not self.valid and q and (self._gga_ms is None or
                                     ticks_diff(now, self._gga_ms) > GGA_MAX_AGE_MS):
            # RMC says no fix and no GGA has come since: the old GGA's quality
            # is not a fix (external review 261230 finding 22b)
            q = 0
        has = self.valid or q > 0
        if q == 6:
            code = FIX_DR
        elif not has:
            code = FIX_NONE
        elif q == 4:
            code = FIX_RTK
        elif q == 5:
            code = FIX_RTK_FLOAT
        else:
            if self._gsa_ms is not None and ticks_diff(now, self._gsa_ms) < 3000 \
                    and self.gsa_fix >= 2:
                f = 3 if self.gsa_fix >= 3 else 2
            else:
                f = 3 if q > 0 and self.alt is not None else 2
            code = FIX_DGPS if q == 2 and f == 3 else f
        if code != self.fix_type:
            self.fix_type = code
            self.sky.version += 1
        self._put("fix_type", code)
        return has

    def _quality(self, now):
        """fix_type, estimated accuracy and TTFF after RMC / GGA / GST."""
        has = self._fix_code(now)
        acc = None
        meth = None
        if has:
            if self._gst_ms is not None and ticks_diff(now, self._gst_ms) < GST_MAX_AGE_MS:
                acc = math.sqrt(self.gst_lat * self.gst_lat + self.gst_lon * self.gst_lon)
                meth = "GST"
            elif self.hdop is not None and self.hdop > 0:
                acc = self.hdop * UERE_M
                meth = "HDOP"
        self.est_acc = acc
        self.acc_method = meth
        if has:
            if self.fix_start_ms is None:
                self.fix_start_ms = now
            self.fix_last_ms = now
        else:
            self.fix_start_ms = None
        if has and self.ttff_s is None and self._acq_ms is not None:
            self.ttff_s = ticks_diff(now, self._acq_ms) / 1000.0
        tel = self.tel
        if tel is not None:
            tel.put("gnss_acc", acc)          # None clears the channel
            tel.put("ttff", self.ttff_s)

    def restart_ttff(self):
        """Start timing a new acquisition (after power-up, wake or restart)."""
        self._acq_ms = self.ticks()
        self.ttff_s = None

    def acq_s(self, now=None):
        """Seconds since the acquisition started (None before any sentence)."""
        if self._acq_ms is None:
            return None
        if now is None:
            now = self.ticks()
        return ticks_diff(now, self._acq_ms) / 1000.0

    def gst_fresh(self, now=None):
        """True while the last GST is under GST_MAX_AGE_MS old."""
        if self._gst_ms is None:
            return False
        return ticks_diff(self.ticks() if now is None else now, self._gst_ms) < GST_MAX_AGE_MS

    def fix_age_s(self, now=None):
        """(held, s): (True, seconds the current fix has lasted), (False,
        seconds since the last fix), or (False, None) without any fix yet."""
        if now is None:
            now = self.ticks()
        if self.fix_type != FIX_NONE and self.fix_start_ms is not None:
            return True, ticks_diff(now, self.fix_start_ms) / 1000.0
        if self.fix_last_ms is None:
            return False, None
        return False, ticks_diff(now, self.fix_last_ms) / 1000.0

    def sats_used(self):
        """Satellites used in the fix: the GSA flags, else GGA's count."""
        n = self.sky.count_used()
        if n == 0 and self.sats:
            return self.sats
        return n

    def snapshot(self):
        """Everything the diagnostic view shows, as plain values (allocates)."""
        now = self.ticks()
        return {
            "fix": self.fix_type, "fix_label": fix_label(self.fix_type),
            "quality": self.quality, "sats_used": self.sats_used(),
            "sats_view": self.sats_view, "sats_tracked": self.sky.count_tracked(),
            "hdop": self.hdop, "pdop": self.pdop, "vdop": self.vdop,
            "acc_m": self.est_acc, "acc_method": self.acc_method,
            "gst": None if self._gst_ms is None else (self.gst_lat, self.gst_lon, self.gst_alt),
            "ttff_s": self.ttff_s, "acq_s": self.acq_s(now),
            "multiband": self.sky.multiband, "cycle": self.sky.cycle,
            "sats": self.sky.snapshot(),
        }

    def _vtg(self, now):
        # 1 course true, 7 speed km/h; used only when no RMC arrives
        if self._rmc_ms is not None and ticks_diff(now, self._rmc_ms) < 2000:
            return
        c = self._num(1)
        v = self._num(7)
        if v is not None:
            self.speed = v / 3.6
            self._put("gnss_speed", self.speed)
        if c is not None:
            self.course = c
            self._put("heading", c)

    def _pair(self, a):
        # $PAIR001,<cmd>,<result>: 0 ok, 1 still processing, else error
        if self._fe[0] - a == 7 and self.line[a + 4] == 0x30 and self.line[a + 5] == 0x30 \
                and self.line[a + 6] == 0x31:
            cmd = self._int(1)
            res = self._int(2)
            if cmd is not None and res is not None:
                self._acks[cmd] = res
            return
        if self._fe[0] - a == 7 and self.line[a + 4] == 0x30 and self.line[a + 5] == 0x32 \
                and self.line[a + 6] == 0x31:
            # $PAIR021,<version>,...: printed when the receiver starts (we
            # never ask for it): a restart of any cause (decision 261231-199)
            if self.guard:
                self._restart_seen(self.ticks())
        elif self._fe[0] - a == 7 and self.line[a + 4] == 0x30 and self.line[a + 5] == 0x36 \
                and self.line[a + 6] == 0x37 and self.nf >= 6:
            # $PAIR067,<GPS>,<GLONASS>,<Galileo>,<BeiDou>,<QZSS>,<reserved>
            # (QZSS may be any non-zero value when on)
            m = 0
            for k in range(5):
                v = self._int(1 + k)
                if v is None:
                    m = -1
                    break
                if v:
                    m |= 1 << SEARCH_ORDER[k]
            if m >= 0:
                self.systems = m
                self.systems_replies += 1
        self.last_pair = bytes(self.line[a:self._fe[self.nf - 1]])

    # ---- tasks ---------------------------------------------------------------------

    def probe_step(self, now=None):
        """Next baud rate when no valid sentence came for PROBE_MS (call often)."""
        if now is None:
            now = self.ticks()
        if self.baud is not None:
            return False
        if self._probe_ms is None:
            self._probe_ms = now
            self.uart.set_baud(self.bauds[self.baud_idx])
            return True
        if ticks_diff(now, self._probe_ms) < PROBE_MS:
            return False
        self.baud_idx = (self.baud_idx + 1) % len(self.bauds)
        self._probe_ms = now
        self.fill = 0
        self.uart.set_baud(self.bauds[self.baud_idx])
        self._log("probing %d baud" % self.bauds[self.baud_idx])
        return True

    async def reader(self):
        """Read and parse for as long as the driver runs. An exception from
        the UART or the parser (a MemoryError is the likely one) costs the
        bytes in hand, not the task: counted, logged, and read again after
        READ_RETRY_MS. It used to end the reader for good while run() went
        on, so no position came for the rest of the ride."""
        while True:
            try:
                data = await self.uart.read(256)
                if data:
                    t0 = ticks_us()
                    self.feed(data)
                    d = ticks_diff(ticks_us(), t0)
                    self.busy_us += d
                    if d > self.busy_max_us:
                        self.busy_max_us = d
                    self.reads += 1
                    self.read_bytes += len(data)
            except Exception as e:      # noqa: BLE001 - CancelledError is not an Exception
                self.fill = 0           # the sentence in the buffer is incomplete
                self.overflow = False
                self.read_errors += 1
                self._fault("read", self.read_errors, e)
                if isinstance(e, MemoryError):
                    gc.collect()
                await asyncio.sleep(READ_RETRY_MS / 1000)

    async def prober(self):
        while self.baud is None:
            self.probe_step()
            await asyncio.sleep(0.1)

    async def run(self):
        self.probe_step()
        t = asyncio.create_task(self.reader())
        try:
            await self.prober()
            if self.epo_path and self._epo_task is None:
                self._epo_task = asyncio.create_task(self.assist_from_file())
            while True:            # power mode and GSV rate requests, after the baud lock
                if t.done():       # the reader guards itself; this is the second line
                    self.read_errors += 1
                    self._fault("reader ended", self.read_errors, None)
                    t = asyncio.create_task(self.reader())
                if self._mode_pending and self._mode_tries < MODE_TRIES:
                    await self.apply_power_mode()
                self.guard_step()
                await self.apply_defaults()
                await self.apply_systems()
                await self.apply_trim()
                await self.apply_gsv_rate()
                await self.apply_gst()
                await asyncio.sleep(MODE_RETRY_S if self._mode_pending else 1)
        finally:
            t.cancel()
            if self._epo_task is not None and self.epo_state is None:
                self._epo_task.cancel()
                self._epo_task = None      # a restarted run() tries again

    # ---- GSV rate (performance review L2, decision 261230-110) -------------------

    def want_sky(self, now=None):
        """A sky view is on screen (GnssView.poll()): GSV every fix for the
        next SKY_HOLD_MS; after that run() sets it back to every gsv_slow."""
        self._sky_ms = self.ticks() if now is None else now

    def _sky_shown(self, now=None):
        if self._sky_ms is None:
            return False
        if now is None:
            now = self.ticks()
        return ticks_diff(now, self._sky_ms) < SKY_HOLD_MS

    def want_view(self, now=None):
        """The in-view count is on screen (the "IN VIEW" field reads it,
        c706.telemetry.sources ON_READ): GSV every gsv_slow fixes for the
        next SKY_HOLD_MS, then gsv_idle (decision 261231-198)."""
        self._view_ms = self.ticks() if now is None else now

    def _count_shown(self, now=None):
        if self._view_ms is None:
            return False
        if now is None:
            now = self.ticks()
        return ticks_diff(now, self._view_ms) < SKY_HOLD_MS

    def gsv_rate_wanted(self, now=None):
        """The GSV rate the receiver should have now (None: leave it alone)."""
        if not self.gsv_slow:
            return None
        if self._sky_shown(now):
            return 1
        if self.gsv_idle is not None and not self._count_shown(now):
            return self.gsv_idle
        return self.gsv_slow

    async def apply_gsv_rate(self):
        """Send $PAIR062,3,<rate> when the wanted rate differs from the
        acknowledged one; RATE_TRIES sends without an ack, then it waits for
        the wanted rate to change. Returns the result code or None."""
        w = self.gsv_rate_wanted()
        if w is None or w == self.gsv_rate or self.baud is None or self.parked:
            return None
        if w != self._rate_want:
            self._rate_want = w
            self._rate_tries = 0
        if self._rate_tries >= RATE_TRIES:
            return None
        self._rate_tries += 1
        r = await self.set_nmea_rate(NMEA_GSV, w)
        self.gsv_rate_result = r
        if r == 0:
            self.gsv_rate = w
            self._gsv_ep = self._ep
            self._gsv_strikes = 0
            if w == 0:
                # no count until GSV comes back: none rather than an old one
                self._view.clear()
                self.sats_view = 0
                self._put_none("sats_view")
                self._log("GSV off")
            else:
                self._log("GSV every %d fix%s" % (w, "" if w == 1 else "es"))
        elif r is not None:
            self._rate_tries = RATE_TRIES          # refused: do not insist
            self._log("GSV rate %d: result %s" % (w, r))
        return r

    # ---- GST (decision 261231-196) -------------------------------------------------

    async def apply_gst(self):
        """$PAIR062,8,1 once while gst_on and the receiver has not acknowledged
        it; GST_TRIES sends without an ack, a refusal is not repeated."""
        if not self.gst_on or self.gst_rate == 1 or self.baud is None or self.parked:
            return None
        if self._gst_tries >= GST_TRIES:
            return None
        self._gst_tries += 1
        r = await self.set_nmea_rate(NMEA_GST, 1)
        self.gst_result = r
        if r == 0:
            self.gst_rate = 1
            self._gst_miss = 0
            self._log("GST every fix")
        elif r is not None:
            self._gst_tries = GST_TRIES
            self._log("GST: result %s" % r)
        return r

    # ---- output trim (decision 261231-198) ------------------------------------------

    async def apply_trim(self):
        """$PAIR062,<type>,0 for GLL, VTG and ZDA while `trim` is on and the
        receiver has not acknowledged it; RATE_TRIES sends each without an
        ack, a refusal is not repeated. Returns the last result or None."""
        if not self.trim or self.baud is None or self.parked:
            return None
        r = None
        sent = False
        for t in TRIM_TYPES:
            if self.trim_rates.get(t) == 0:
                continue
            n = self._trim_tries.get(t, 0)
            if n >= RATE_TRIES:
                continue
            self._trim_tries[t] = n + 1
            sent = True
            r = await self.set_nmea_rate(t, 0)
            self.trim_result = r
            if r == 0:
                self.trim_rates[t] = 0
            elif r is not None:
                self._trim_tries[t] = RATE_TRIES
                self._log("%s off: result %s" % (TRIM_NAMES[t], r))
        if sent and self.trimmed():
            self._log("GLL, VTG, ZDA off")
        return r

    def trimmed(self):
        """True once the receiver acknowledged every trimmed type off."""
        for t in TRIM_TYPES:
            if self.trim_rates.get(t) != 0:
                return False
        return True

    async def apply_defaults(self):
        """$PAIR062,-1,0 once while output_defaults (the self-test rig): every
        sentence at the receiver's default rate (GSV every fix, GLL, VTG, ZDA
        on, GST off; verified on hardware 2026-12-31)."""
        if not self.output_defaults or self.baud is None or self.parked:
            return None
        if self.defaults_result == 0 or self._defaults_tries >= RATE_TRIES:
            return None
        self._defaults_tries += 1
        r = await self.command("PAIR062,%d,0" % NMEA_DEFAULTS, ack=62)
        self.defaults_result = r
        if r == 0:
            self.gsv_rate = 1
            self.gst_rate = 0
            for t in TRIM_TYPES:
                self.trim_rates[t] = 1
            self._log("receiver output at its defaults")
        elif r is not None:
            self._defaults_tries = RATE_TRIES
        return r

    def _forget_output(self):
        """Every output rate unknown: run() sends them again."""
        self.gsv_rate = None
        self._rate_tries = 0
        self.gst_rate = None
        self._gst_tries = 0
        self.trim_rates = {}
        self._trim_tries = {}
        if self.output_defaults:
            self.defaults_result = None
            self._defaults_tries = 0
        self._gsv_strikes = 0

    # ---- output check (decision 261231-199) ----------------------------------------

    def _quiet(self, now):
        """True within GUARD_GRACE_MS of the last command (or before any)."""
        return self._cmd_ms is None or ticks_diff(now, self._cmd_ms) < GUARD_GRACE_MS

    def _trimmed(self, t, now):
        if self.guard and self.trim and self.trim_rates.get(t) == 0 and not self.parked \
                and not self._quiet(now):
            self._why |= WHY_TRIM
            self._why_trim |= 1 << t

    def _gsv_epoch(self, now):
        """The first GSV of an epoch: is it as often as the rate says?"""
        gap = self._ep - self._gsv_ep if self._gsv_ep >= 0 else 0
        self._gsv_ep = self._ep
        w = self.gsv_rate
        if not self.gsv_slow or w is None or self.parked or self._quiet(now):
            self._gsv_strikes = 0
            return
        if w == 0 or (w >= 3 and 0 < gap < w - 1):
            why = WHY_GSV_FAST
        elif w <= 2 and gap > 2 * w:
            why = WHY_GSV_SLOW
        else:
            self._gsv_strikes = 0
            return
        self._gsv_strikes += 1
        if self._gsv_strikes >= GUARD_STRIKES:
            self._why |= why

    def _epoch_checks(self):
        """Once per epoch: GSV or GST missing for longer than their rates allow."""
        if self.parked:
            return
        w = self.gsv_rate
        ep = self._ep
        now = None
        if self.gsv_slow and w and self._gsv_ep >= 0 and ep - self._gsv_ep > GSV_MISS_TIMES * w + 2:
            now = self.ticks()
            if not self._quiet(now):
                self._why |= WHY_GSV_SLOW
        if self.valid:                  # GST is counted only while there is a fix
            self._gst_miss += 1
        if self.gst_on and self.gst_rate == 1 and self._gst_miss > GST_MISS_EPOCHS:
            if now is None:
                now = self.ticks()
            if not self._quiet(now):
                self._why |= WHY_GST

    def _system_seen(self, sys, now=None):
        """A satellite of `sys` is listed: is that system searched?"""
        want = self.systems_want
        if want is None or self.systems_state != "ok" or sys < SYS_GLONASS or sys > SYS_QZSS:
            return
        if not want & (1 << sys) and not self.parked \
                and not self._quiet(self.ticks() if now is None else now):
            self._why |= WHY_SYS

    def _restart_seen(self, now):
        o = self._own_restart_ms
        if o is not None and ticks_diff(now, o) < OWN_RESTART_MS:
            return
        if self._quiet(now) or self.parked:
            return                  # before the first command (boot, wake) or just after one
        if self.trim or self.gsv_slow or self.gst_on or self.systems_want is not None:
            self._why |= WHY_RESTART

    def guard_reasons(self, why=None, trim=None):
        """The evidence as words: "GLL, ZDA on, GST missing"."""
        why = self._why if why is None else why
        trim = self._why_trim if trim is None else trim
        out = []
        if why & WHY_TRIM:
            names = [TRIM_NAMES[t] for t in TRIM_TYPES if trim & (1 << t)]
            out.append(", ".join(names) + " on")
        for bit, text in WHY_TEXT:
            if why & bit:
                out.append(text)
        return ", ".join(out)

    def guard_step(self, now=None):
        """Called by run() about once a second: when the receiver's output
        differs from its configuration, send all of it again (rates, and the
        constellations read back first). Rate-limited: GUARD_GAP_MS between
        corrections, at most GUARD_CAP in GUARD_WINDOW_MS; one log line per
        correction, one when the cap is reached. True when it corrected."""
        why = self._why
        if not why or not self.guard or self.parked or self.baud is None:
            return False
        if now is None:
            now = self.ticks()
        fixes = self._fixes
        while fixes and ticks_diff(now, fixes[0]) >= GUARD_WINDOW_MS:
            fixes.pop(0)
        n = len(fixes)
        if n >= GUARD_CAP:
            if not self._capped:
                self._capped = True
                self._log("receiver output differs again (%s); %d corrections in the last hour, "
                          "none until an hour after the first" % (self.guard_reasons(), n))
            self.guard_capped += 1
            self._why = 0
            self._why_trim = 0
            return False
        if n and ticks_diff(now, fixes[-1]) < GUARD_GAP_MS[n]:
            return False                         # evidence kept: corrected when the wait ends
        self._capped = False
        fixes.append(now)
        self.corrections += 1
        text = self.guard_reasons()
        self.guard_last = text
        self._log("receiver output differs (%s): configuration sent again (%d in the last hour)"
                  % (text, n + 1))
        self._why = 0
        self._why_trim = 0
        self._forget_output()
        self._recheck_systems()
        self._cmd_ms = now                       # grace until the new settings take
        return True

    # ---- constellations (decision 261231-197) --------------------------------------

    def request_systems(self, mask):
        """Search these systems (mask of 1 << SYS_*; GPS is always added).
        run() reads the receiver's set ($PAIR067) and sends $PAIR066 only when
        it differs; .systems_state says how it went."""
        mask = (mask | (1 << SYS_GPS)) & SEARCH_ALL
        if mask == self.systems_want and self.systems_state is not None:
            return
        self.systems_want = mask
        self.systems_state = "pending"
        self.systems_result = None
        self._sys_tries = 0

    def _recheck_systems(self):
        if self.systems_want is not None:
            self.systems_state = "pending"
            self._sys_tries = 0

    async def query_systems(self):
        """$PAIR067: the receiver's systems mask, or None without a reply."""
        n = self.systems_replies
        r = await self.command("PAIR067")
        if r != 0:
            return None
        waited = 0
        while self.systems_replies == n and waited < SYS_REPLY_MS:
            await asyncio.sleep(0.02)
            waited += 20
        return self.systems if self.systems_replies != n else None

    async def apply_systems(self):
        """One step towards systems_want (called by run() about once a second):
        query, $PAIR066 when the receiver's set differs, query again after its
        restart. Returns the state, or None when there is nothing to do."""
        want = self.systems_want
        if want is None or self.systems_state != "pending" or self.baud is None or self.parked:
            return None
        if self._sys_tries >= SYS_TRIES:
            self.systems_state = "no answer"
            self._log("systems: no answer")
            return self.systems_state
        self._sys_tries += 1
        have = await self.query_systems()
        if have is not None and have == want:
            self.systems_state = "ok"
            return self.systems_state
        # an accepted set restarts the receiver: its $PAIR021 line can come
        # before the ack is handled here
        self._own_restart_ms = self.ticks()
        r = await self.command(search_body(want))
        if r is None:
            return None                         # tried again on the next call
        self.systems_result = r
        if r != 0:
            self.systems_state = "refused"
            self._log("systems %s: result %s" % (systems_text(want, "+"), r))
            return self.systems_state
        # accepted: the receiver restarts and looks for the new set
        self.systems_restarts += 1
        self._own_restart_ms = self.ticks()
        self.restart_ttff()
        await asyncio.sleep(self.sys_settle_ms / 1000)
        have = await self.query_systems()
        if have is None:
            self.systems_state = "unchecked"
        elif have == want:
            self.systems_state = "ok"
        else:
            self.systems_state = "mismatch"
        self._log("systems %s: %s" % (systems_text(want, "+"), self.systems_state))
        return self.systems_state

    # ---- power (battery review H3 / M3) ------------------------------------------
    # Source: Quectel LC26G(AB)&LC76G&LC86G Series GNSS Protocol Specification
    # V1.1 (AG3352-based modules), 2.3.46 $PAIR650 and 2.3.53 $PAIR732. Untested
    # on the C706's AG3352Q.

    def park(self):
        """$PAIR650,0: backup (RTC) mode with no timer, as the vendor sends before
        power-off. The module stops taking commands and sends no ack on success;
        the nRF GPS power-on command (E2 02 07 .. 01, sent at every boot) wakes it."""
        self.uart.write(gnss_aid.pair_frame("PAIR650,0"))
        self.parked = True

    def request_power_mode(self, mode):
        """mode "normal" ($PAIR732,0) or "save" ($PAIR732,1, adaptive low power:
        1 Hz fixes, normal navigation mode and GPS+GLONASS+Galileo+BDS(+QZSS) or
        GPS+GLONASS(+QZSS); the module disables SBAS while it is on). Sent by
        run() once the baud rate is known; .power_mode is the mode the module
        acknowledged, .power_mode_result the last $PAIR001 result (None: no ack)."""
        if mode not in POWER_MODES:
            mode = "normal"
        self.power_mode_want = mode
        self._mode_pending = True
        self._mode_tries = 0

    async def apply_power_mode(self):
        mode = self.power_mode_want
        self._mode_tries += 1
        r = await self.command("PAIR732,%d" % (1 if mode == "save" else 0))
        self.power_mode_result = r
        if r is not None:
            self._mode_pending = False
            if r == 0:
                self.power_mode = mode
            self._log("power mode %s: result %s" % (mode, r))
        return r

    def wake(self):
        self._forget_output()          # the receiver may come back with its defaults
        self._recheck_systems()        # kept while parked on the C706: one query
        self.parked = False
        if self.power is not None:
            self.power(1)
        if self.fix_type == FIX_NONE:
            self.restart_ttff()

    def hard_reset(self):
        """Vendor GpsHdRst through the nRF (E2 02 07 .. 02). The receiver comes
        back with its default output rates and constellations (verified on
        hardware 2026-12-31): they are sent again."""
        self._forget_output()
        self._recheck_systems()
        self._own_restart_ms = self.ticks()
        if self.power is not None:
            self.power(2)
        self.restart_ttff()
        self.sky.clear()

    # ---- $PAIR commands ---------------------------------------------------------------

    async def command(self, body, ack=None, timeout_ms=ACK_TIMEOUT_MS, frame=None):
        """Send $<body>*CS and wait for $PAIR001,<ack>,<result>.

        Returns the result code (0 = accepted) or None on timeout / while the
        baud rate is still being probed.
        """
        if self.baud is None:
            return None
        if ack is None:
            ack = int(body[4:7])
        if 4 <= ack <= 7:              # hot / warm / cold / full cold restart
            self.restart_ttff()
            self._own_restart_ms = self.ticks()
        async with self._lock:
            if ack in self._acks:
                del self._acks[ack]
            self._cmd_ms = self.ticks()
            self.uart.write(frame if frame is not None else gnss_aid.pair_frame(body))
            waited = 0
            while waited < timeout_ms:
                r = self._acks.get(ack)
                if r is not None and r != 1:
                    return r
                await asyncio.sleep(0.02)
                waited += 20
        return None

    async def assist_time(self, utc):
        """PAIR590 with the given UTC (call right after syncing the clock)."""
        if utc is None or utc < gnss_aid.MIN_UTC:
            return None
        return await self.command(None, 590, frame=gnss_aid.time_frame(int(utc)))

    async def upload_epo(self, gps_set):
        """Send the 32 records of a GPS EPO set; returns how many were accepted."""
        accepted = 0
        mv = memoryview(gps_set)
        for i in range(gnss_aid.GPS_RECORDS):
            rec = mv[i * gnss_aid.RECORD:(i + 1) * gnss_aid.RECORD]
            frame = gnss_aid.record_frame(rec)
            if frame is None:
                break
            r = await self.command(None, 471, frame=frame)
            if r != 0:
                self._log("EPO stopped at %d/32 (%s)" % (accepted, r))
                break
            accepted += 1
        return accepted

    # ---- host EPO from a file ------------------------------------------------------

    def _epo_time_now(self, rtc_ok):
        """(utc, kind) for EPO set selection, or (None, None). kind "clock":
        hal.clock with a GNSS fix or network time ($PAIR590 is sent); "receiver":
        the receiver's own date and time from RMC without a fix (it kept time
        while parked; no $PAIR590 needed); "rtc": the nRF RTC (can be an hour
        off, so no $PAIR590), only when rtc_ok."""
        c = self.utc_clock
        t = None
        src = None
        if c is not None:
            t = c.utc()
            src = getattr(c, "source", None)
        if t is not None and t >= gnss_aid.MIN_UTC and src in EPO_TIME_SOURCES:
            return int(t), "clock"
        if self.utc_s is not None and self.utc_s >= gnss_aid.MIN_UTC and self._rmc_ms is not None \
                and ticks_diff(self.ticks(), self._rmc_ms) < 3000:
            return int(self.utc_s), "receiver"
        if rtc_ok and t is not None and t >= gnss_aid.MIN_UTC:
            return int(t), "rtc"
        return None, None

    async def _read_epo(self, path):
        try:
            size = os.stat(path)[6]
        except OSError:
            return None
        if size < 224 or size > EPO_MAX:
            return b""
        buf = bytearray(size)
        mv = memoryview(buf)
        got = 0
        with open(path, "rb") as f:
            while got < size:
                n = f.readinto(mv[got:got + EPO_READ])
                if not n:
                    break
                got += n
                await asyncio.sleep(0)
        return buf if got == size else b""

    async def assist_from_file(self, path=None, wait_s=None):
        """Load the vendor A-GNSS archive at path (default .epo_path) and send the
        GPS set valid now. Returns and sets .epo_state: "no file", "bad file",
        "expired", "fix first" (the receiver had a fix: nothing sent), "no time",
        "sent" (32/32 accepted), "partial", "error". Never raises; bounded by
        wait_s (default EPO_WAIT_S) plus about 4 s per command."""
        path = path or self.epo_path
        if wait_s is None:
            wait_s = EPO_WAIT_S
        try:
            st = await self._assist_file(path, wait_s)
        except asyncio.CancelledError:
            raise
        except Exception as e:     # never take the GNSS task down
            self._log("EPO: %r" % (e,))
            st = "error"
        self.epo_state = st
        self._log("EPO from file: %s (%d/32, until %d, time %s)" % (
            st, self.epo_sent, self.epo_expires, self.epo_time))
        return st

    async def _assist_file(self, path, wait_s):
        if not path:
            return "no file"
        try:
            os.stat(path)
        except OSError:
            return "no file"
        waited = 0
        while True:
            if self.valid:
                return "fix first"
            utc, kind = self._epo_time_now(waited >= EPO_RX_TIME_S)
            if utc is not None:
                break
            if waited >= wait_s:
                return "no time"
            await asyncio.sleep(1)
            waited += 1
        data = await self._read_epo(path)
        if data is None:
            return "no file"
        out = []
        for _ in gnss_aid.select_gps_steps(data, utc, out):
            await asyncio.sleep(0)
        data = None
        status, gps_set, expires = out[0]
        if status < 0:
            return "bad file"
        if status == 0:
            return "expired"
        self.epo_time = kind
        self.epo_expires = expires
        if kind == "clock":
            t, kind = self._epo_time_now(False)
            if kind == "clock":
                await self.assist_time(t)
        self.epo_sent = await self.upload_epo(gps_set)
        return "sent" if self.epo_sent == gnss_aid.GPS_RECORDS else "partial"

    async def set_nmea_rate(self, kind, rate):
        """$PAIR062,<kind>,<rate>: output `kind` every `rate` fixes (0 = off,
        1..20). kind: NMEA_GGA 0, NMEA_GLL 1, NMEA_GSA 2, NMEA_GSV 3,
        NMEA_RMC 4, NMEA_VTG 5, NMEA_ZDA 6, NMEA_GST 8."""
        return await self.command("PAIR062,%d,%d" % (kind, rate))

    async def vendor_init(self):
        """The vendor's Airoha command flow; returns the result codes (untested)."""
        out = []
        for body in ("PAIR867,0,0", "PAIR866,0,0,0", "PAIR490,1", "PAIR491"):
            out.append(await self.command(body))
        return out
