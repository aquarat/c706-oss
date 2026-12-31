# SPDX-License-Identifier: GPL-3.0-or-later
"""Tone synthesis for the sound cues: 16-bit little-endian mono PCM.

    n = samples(name, rate)                 length of a cue in samples
    for _ in steps(name, rate, buf, off):   renders into buf[off:off + 2 n],
        pass                                yielding every CHUNK samples so a
                                            caller can give the loop a turn
    pcm = render(name, rate)                the whole cue in a new bytearray

Integer-only inner loop: a 256-entry wavetable read by a 24-bit phase
accumulator, a linear envelope (4 ms attack, 12 ms release; or a decay over
the whole note for chimes) and the note's level. Peaks stay at HEADROOM of
full scale; the volume setting is applied in the codec, so a cached cue is
valid at every volume. All values stay small ints on MicroPython (below
2**30).

Runs on MicroPython 1.29 and CPython 3.11+.
"""

import math

from c706.compat import const
from c706.sound import cues as C

CHUNK = const(256)         # samples between yields (16 ms at 16 kHz)
ATTACK_MS = const(4)
RELEASE_MS = const(12)
HEADROOM = const(205)      # peak level of a 100 % note, /256 (about -2 dBFS)

_tables = {}


def table(wave):
    """The 256-entry wavetable (list of ints, peak 32767) of a wave."""
    t = _tables.get(wave)
    if t is not None:
        return t
    t = []
    for i in range(256):
        a = 2 * math.pi * i / 256
        if wave == C.BRIGHT:
            # sine plus a third harmonic at a third; the sum peaks at 2 sqrt(2) / 3
            v = (math.sin(a) + math.sin(3 * a) / 3) * 3 / math.sqrt(8)
        else:
            v = math.sin(a)
        t.append(int(v * 32767))
    _tables[wave] = t
    return t


def samples(name, rate):
    """Samples of a cue at rate (0 for an unknown cue)."""
    c = C.CUES.get(name)
    if c is None:
        return 0
    n = 0
    for note in c[4]:
        n += note[1] * rate // 1000 + note[2] * rate // 1000
    return n


def steps(name, rate, buf, off=0):
    """Render cue `name` into the writable buffer buf (bytes at off ..
    off + 2 * samples()); a generator that yields every CHUNK samples."""
    c = C.CUES[name]
    tab = table(c[3])
    o = off
    k = 0
    att0 = ATTACK_MS * rate // 1000
    rel0 = RELEASE_MS * rate // 1000
    for note in c[4]:
        hz = note[0]
        n = note[1] * rate // 1000
        lev = note[3] * HEADROOM // 100       # 0..HEADROOM
        decay = note[4]
        step = (hz << 24) // rate
        att = att0 if att0 < n // 2 else n // 2
        rel = rel0 if rel0 < n // 2 else n // 2
        rel_at = n - rel
        ph = 0
        for i in range(n):
            if hz == 0:
                s = 0
            else:
                if i < att:
                    env = i * 1024 // att
                elif decay:
                    env = (n - i) * 1024 // (n - att)
                elif i >= rel_at:
                    env = (n - i) * 1024 // rel
                else:
                    env = 1024
                s = (tab[(ph >> 16) & 255] * ((env * lev) >> 8)) >> 10
                ph = (ph + step) & 0xFFFFFF
            buf[o] = s & 255
            buf[o + 1] = (s >> 8) & 255
            o += 2
            k += 1
            if k >= CHUNK:
                k = 0
                yield
        # silence after the note
        g = note[2] * rate // 1000
        for i in range(g):
            buf[o] = 0
            buf[o + 1] = 0
            o += 2
            k += 1
            if k >= CHUNK:
                k = 0
                yield


def render(name, rate):
    """The whole cue as a new bytearray (tests, the self-test tone)."""
    buf = bytearray(2 * samples(name, rate))
    for _ in steps(name, rate, buf):
        pass
    return buf
