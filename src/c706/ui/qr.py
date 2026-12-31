# SPDX-License-Identifier: GPL-3.0-or-later
"""QR codes (ISO/IEC 18004): byte mode, versions 1..10, error correction
L, M, Q or H. Small and pure Python, for the Wi-Fi hotspot screen (a "join
this network" code and the page address; docs/design/wifi-admin.md).

    q = encode(b"WIFI:T:WPA;S:C706-1A2B;P:secret;;", "M")
    q.size, q.version, q.mask, q.dark(x, y)
    draw(surf, q, x, y, scale, dark, light, quiet=4)   # -> side in px

The smallest version that holds the data is used unless one is given; the
mask is the one with the lowest penalty (rules N1..N4) unless one is given.
Encoding allocates (a few kB for version 10) and runs once per code, never
per frame.
"""

# per version 1..10 and level: (EC codewords per block, blocks in group 1,
# data codewords per group-1 block, blocks in group 2, data codewords per
# group-2 block); group 2 blocks hold one more codeword
_EC = {
    "L": ((7, 1, 19, 0, 0), (10, 1, 34, 0, 0), (15, 1, 55, 0, 0), (20, 1, 80, 0, 0),
          (26, 1, 108, 0, 0), (18, 2, 68, 0, 0), (20, 2, 78, 0, 0), (24, 2, 97, 0, 0),
          (30, 2, 116, 0, 0), (18, 2, 68, 2, 69)),
    "M": ((10, 1, 16, 0, 0), (16, 1, 28, 0, 0), (26, 1, 44, 0, 0), (18, 2, 32, 0, 0),
          (24, 2, 43, 0, 0), (16, 4, 27, 0, 0), (18, 4, 31, 0, 0), (22, 2, 38, 2, 39),
          (22, 3, 36, 2, 37), (26, 4, 43, 1, 44)),
    "Q": ((13, 1, 13, 0, 0), (22, 1, 22, 0, 0), (18, 2, 17, 0, 0), (26, 2, 24, 0, 0),
          (18, 2, 15, 2, 16), (24, 4, 19, 0, 0), (18, 2, 14, 4, 15), (22, 4, 18, 2, 19),
          (20, 4, 16, 4, 17), (24, 6, 19, 2, 20)),
    "H": ((17, 1, 9, 0, 0), (28, 1, 16, 0, 0), (22, 2, 13, 0, 0), (16, 4, 9, 0, 0),
          (22, 2, 11, 2, 12), (28, 4, 15, 0, 0), (26, 4, 13, 1, 14), (26, 4, 14, 2, 15),
          (24, 4, 12, 4, 13), (28, 6, 15, 2, 16)),
}
_FORMAT_ECL = {"L": 1, "M": 0, "Q": 3, "H": 2}
_ALIGN = ((), (6, 18), (6, 22), (6, 26), (6, 30), (6, 34), (6, 22, 38), (6, 24, 42),
          (6, 26, 46), (6, 28, 50))
MAX_VERSION = 10


class QRError(ValueError):
    pass


# ---- Reed-Solomon over GF(256), polynomial 0x11D --------------------------------

_EXP = bytearray(512)
_LOG = bytearray(256)


def _init_gf():
    x = 1
    for i in range(255):
        _EXP[i] = x
        _LOG[x] = i
        x <<= 1
        if x & 0x100:
            x ^= 0x11D
    for i in range(255, 512):
        _EXP[i] = _EXP[i - 255]


_init_gf()


def _gen_poly(n):
    """Generator polynomial of degree n, coefficients highest first (leading 1 dropped)."""
    g = bytearray([1])
    for i in range(n):
        out = bytearray(len(g) + 1)
        for j in range(len(g)):
            out[j] ^= g[j]
            if g[j]:
                out[j + 1] ^= _EXP[_LOG[g[j]] + i]
        g = out
    return g[1:]


def rs_remainder(data, n):
    """The n error-correction codewords of `data`."""
    gen = _gen_poly(n)
    rem = bytearray(n)
    for b in data:
        f = b ^ rem[0]
        for i in range(n - 1):
            rem[i] = rem[i + 1]
        rem[n - 1] = 0
        if f:
            lf = _LOG[f]
            for i in range(n):
                if gen[i]:
                    rem[i] ^= _EXP[_LOG[gen[i]] + lf]
    return rem


# ---- capacity and data codewords ------------------------------------------------


def data_codewords(version, ecl):
    e = _EC[ecl][version - 1]
    return e[1] * e[2] + e[3] * e[4]


def capacity(version, ecl):
    """Bytes of byte-mode data a version holds at a level."""
    bits = data_codewords(version, ecl) * 8 - 4 - (8 if version < 10 else 16)
    return bits // 8


def _put(out, pos, val, nbits):
    """Write the low nbits of val at bit position pos (MSB first); -> new pos."""
    for i in range(nbits - 1, -1, -1):
        if (val >> i) & 1:
            out[pos >> 3] |= 0x80 >> (pos & 7)
        pos += 1
    return pos


def _data_bits(data, version, ecl):
    """Mode indicator, count, the bytes, terminator and pad codewords."""
    n = data_codewords(version, ecl)
    out = bytearray(n)
    pos = _put(out, 0, 4, 4)                    # byte mode 0100
    pos = _put(out, pos, len(data), 8 if version < 10 else 16)
    for b in data:
        pos = _put(out, pos, b, 8)
    t = n * 8 - pos
    pos += 4 if t > 4 else t                    # terminator (zeros)
    k = (pos + 7) >> 3
    pad = 0xEC
    while k < n:
        out[k] = pad
        pad ^= 0xEC ^ 0x11
        k += 1
    return out


def _codewords(data, version, ecl):
    ec, b1, d1, b2, d2 = _EC[ecl][version - 1]
    dat = _data_bits(data, version, ecl)
    blocks = []
    eccs = []
    k = 0
    for i in range(b1 + b2):
        n = d1 if i < b1 else d2
        blk = dat[k:k + n]
        k += n
        blocks.append(blk)
        eccs.append(rs_remainder(blk, ec))
    out = bytearray()
    for i in range(d2 if b2 else d1):
        for blk in blocks:
            if i < len(blk):
                out.append(blk[i])
    for i in range(ec):
        for e in eccs:
            out.append(e[i])
    return out


# ---- the symbol --------------------------------------------------------------------


class QR:
    def __init__(self, version):
        self.version = version
        self.size = 17 + 4 * version
        n = self.size * self.size
        self.mod = bytearray(n)       # 1 = dark
        self.fn = bytearray(n)        # 1 = function pattern (not data)
        self.mask = None
        self.ecl = None

    def dark(self, x, y):
        return self.mod[y * self.size + x] == 1

    def _set(self, x, y, v):
        i = y * self.size + x
        self.mod[i] = 1 if v else 0
        self.fn[i] = 1

    def _finder(self, cx, cy):
        s = self.size
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                x = cx + dx
                y = cy + dy
                if 0 <= x < s and 0 <= y < s:
                    d = max(abs(dx), abs(dy))
                    self._set(x, y, d != 2 and d != 4)

    def _align(self, cx, cy):
        for dy in range(-2, 3):
            for dx in range(-2, 3):
                self._set(cx + dx, cy + dy, max(abs(dx), abs(dy)) != 1)

    def _functions(self):
        s = self.size
        for i in range(s):
            self._set(6, i, i % 2 == 0)
            self._set(i, 6, i % 2 == 0)
        self._finder(3, 3)
        self._finder(s - 4, 3)
        self._finder(3, s - 4)
        al = _ALIGN[self.version - 1]
        n = len(al)
        for i in range(n):
            for j in range(n):
                if (i == 0 and j == 0) or (i == 0 and j == n - 1) or (i == n - 1 and j == 0):
                    continue
                self._align(al[i], al[j])
        self._format(0, "M")         # reserve the areas; real bits drawn later
        self._version_bits()

    def _format(self, mask, ecl):
        s = self.size
        data = (_FORMAT_ECL[ecl] << 3) | mask
        rem = data
        for _ in range(10):
            rem = (rem << 1) ^ ((rem >> 9) * 0x537)
        bits = ((data << 10) | rem) ^ 0x5412
        for i in range(6):
            self._set(8, i, (bits >> i) & 1)
        self._set(8, 7, (bits >> 6) & 1)
        self._set(8, 8, (bits >> 7) & 1)
        self._set(7, 8, (bits >> 8) & 1)
        for i in range(9, 15):
            self._set(14 - i, 8, (bits >> i) & 1)
        for i in range(8):
            self._set(s - 1 - i, 8, (bits >> i) & 1)
        for i in range(8, 15):
            self._set(8, s - 15 + i, (bits >> i) & 1)
        self._set(8, s - 8, 1)       # the dark module

    def _version_bits(self):
        v = self.version
        if v < 7:
            return
        rem = v
        for _ in range(12):
            rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
        bits = (v << 12) | rem
        s = self.size
        for i in range(18):
            b = (bits >> i) & 1
            a = s - 11 + i % 3
            c = i // 3
            self._set(a, c, b)
            self._set(c, a, b)

    def _place(self, cw):
        s = self.size
        i = 0
        nbits = len(cw) * 8
        right = s - 1
        mod = self.mod
        fn = self.fn
        while right >= 1:
            if right == 6:
                right = 5
            up = ((right + 1) & 2) == 0
            for vert in range(s):
                y = s - 1 - vert if up else vert
                for j in range(2):
                    x = right - j
                    k = y * s + x
                    if not fn[k] and i < nbits:
                        mod[k] = (cw[i >> 3] >> (7 - (i & 7))) & 1
                        i += 1
            right -= 2

    def _apply_mask(self, m):
        s = self.size
        mod = self.mod
        fn = self.fn
        for y in range(s):
            for x in range(s):
                k = y * s + x
                if fn[k]:
                    continue
                if m == 0:
                    inv = (x + y) % 2 == 0
                elif m == 1:
                    inv = y % 2 == 0
                elif m == 2:
                    inv = x % 3 == 0
                elif m == 3:
                    inv = (x + y) % 3 == 0
                elif m == 4:
                    inv = (x // 3 + y // 2) % 2 == 0
                elif m == 5:
                    inv = x * y % 2 + x * y % 3 == 0
                elif m == 6:
                    inv = (x * y % 2 + x * y % 3) % 2 == 0
                else:
                    inv = ((x + y) % 2 + x * y % 3) % 2 == 0
                if inv:
                    mod[k] ^= 1

    def penalty(self):
        s = self.size
        mod = self.mod
        p = 0
        dark = 0
        for horiz in (True, False):
            for a in range(s):
                run = 0
                last = -1
                win = 0          # last 11 modules as bits
                for b in range(s):
                    v = mod[a * s + b] if horiz else mod[b * s + a]
                    if v == last:
                        run += 1
                        if run == 5:
                            p += 3
                        elif run > 5:
                            p += 1
                    else:
                        last = v
                        run = 1
                    win = ((win << 1) | v) & 0x7FF
                    if b >= 10 and (win == 0x5D0 or win == 0x05D):
                        p += 40
                    if horiz:
                        dark += v
        for y in range(s - 1):
            for x in range(s - 1):
                k = y * s + x
                v = mod[k]
                if v == mod[k + 1] and v == mod[k + s] and v == mod[k + s + 1]:
                    p += 3
        total = s * s
        k = (abs(dark * 20 - total * 10) + total - 1) // total - 1
        if k > 0:
            p += k * 10
        return p


def choose_version(n, ecl):
    for v in range(1, MAX_VERSION + 1):
        if capacity(v, ecl) >= n:
            return v
    raise QRError("data too long for a QR code here (%d bytes)" % n)


def encode(data, ecl="M", version=None, mask=None):
    if isinstance(data, str):
        data = data.encode()
    if ecl not in _EC:
        raise QRError("bad level")
    if version is None:
        version = choose_version(len(data), ecl)
    elif not 1 <= version <= MAX_VERSION or capacity(version, ecl) < len(data):
        raise QRError("data does not fit version %d" % version)
    cw = _codewords(data, version, ecl)
    q = QR(version)
    q.ecl = ecl
    q._functions()
    q._place(cw)
    if mask is None:
        best = None
        base = bytearray(q.mod)
        for m in range(8):
            q._apply_mask(m)
            q._format(m, ecl)
            pen = q.penalty()
            if best is None or pen < best[0]:
                best = (pen, m)
            q.mod[:] = base
        mask = best[1]
    q._apply_mask(mask)
    q._format(mask, ecl)
    q.mask = mask
    q.fn = None
    return q


def draw(surf, q, x, y, scale, dark, light, quiet=4):
    """Draw q with its quiet zone at (x, y); returns the side in px."""
    s = q.size
    side = (s + 2 * quiet) * scale
    surf.fill_rect(x, y, side, side, light)
    ox = x + quiet * scale
    oy = y + quiet * scale
    mod = q.mod
    for r in range(s):
        c = 0
        base = r * s
        while c < s:
            if mod[base + c]:
                c0 = c
                while c < s and mod[base + c]:
                    c += 1
                surf.fill_rect(ox + c0 * scale, oy + r * scale, (c - c0) * scale, scale, dark)
            else:
                c += 1
    return side


def wifi_text(ssid, password):
    """The Wi-Fi join string iOS Camera and Android read: WIFI:T:WPA;S:..;P:..;;
    with \\ ; , : and " escaped."""
    return "WIFI:T:WPA;S:%s;P:%s;;" % (_esc(ssid), _esc(password))


def _esc(s):
    out = []
    for ch in s:
        if ch in '\\;,:"':
            out.append("\\")
        out.append(ch)
    return "".join(out)
