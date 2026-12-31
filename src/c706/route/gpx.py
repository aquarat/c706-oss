# SPDX-License-Identifier: GPL-3.0-or-later
"""Streaming GPX reader: track points (or route points) without an XML parser.

    r = GpxReader(on_point)          # on_point(lat_e7, lon_e7, ele_m or None)
    for chunk in file: r.feed(chunk)
    r.close()
    r.name, r.kind ('trk' | 'rte' | None), r.points
    r.ended                          # True once </gpx> was read: the file is whole

Waypoints (<wpt>, e.g. a friend's cafe stop added on Strava or RWGPS) go to
on_wpt(lat_e7, lon_e7, name or "", kind) when given; kind is the FIT
course_point type wpt_kind() reads from <sym> / <type> (0 generic).

Track points (<trkpt>) win: when the file has both, route points (<rtept>)
seen before the first track point are dropped by the caller on r.reset_kind
(on_point gets None, None, None once as a marker). Coordinates are parsed
from the text exactly (geo.parse_e7). Namespace prefixes (gpx:trkpt) are
accepted; comments, CDATA and processing instructions are skipped. Memory
use is bounded by the longest tag or text between tags (an <ele> value, a
name), not by the file.
"""

from c706.route.geo import parse_e7

MAX_TEXT = 4096      # longest name / text kept; longer runs are skipped

# words in a waypoint's <sym> / <type> -> FIT course_point type (c7r WPTS)
_WPT_KINDS = (("water", 3), ("drink", 3), ("toilet", 39), ("restroom", 39), ("wc", 39),
              ("summit", 1), ("peak", 1), ("danger", 5), ("hazard", 5), ("caution", 5),
              ("first aid", 9), ("medical", 9), ("repair", 41), ("bike", 41),
              ("food", 4), ("cafe", 4), ("café", 4), ("coffee", 4), ("restaurant", 4),
              ("bar", 4), ("pub", 4), ("snack", 4), ("shop", 48), ("store", 48))


def wpt_kind(s):
    """FIT course_point type for a GPX <sym> / <type> text (0 generic)."""
    s = (s or "").lower()
    for w, k in _WPT_KINDS:
        if w in s:
            return k
    return 0


def _local(tag):
    """Tag name without a namespace prefix and attributes; '/name' for ends."""
    end = tag.startswith("/")
    if end:
        tag = tag[1:]
    i = 0
    n = len(tag)
    while i < n and tag[i] not in " \t\r\n/":
        i += 1
    name = tag[:i]
    j = name.find(":")
    if j >= 0:
        name = name[j + 1:]
    return ("/" + name) if end else name


def _attr(tag, key):
    """Value of attribute key in a start tag, or None."""
    i = 0
    n = len(tag)
    while True:
        i = tag.find(key, i)
        if i < 0:
            return None
        # whole word: preceded by space, followed by optional spaces and '='
        if i == 0 or tag[i - 1] not in " \t\r\n":
            i += len(key)
            continue
        j = i + len(key)
        while j < n and tag[j] in " \t\r\n":
            j += 1
        if j >= n or tag[j] != "=":
            i = j
            continue
        j += 1
        while j < n and tag[j] in " \t\r\n":
            j += 1
        if j >= n or tag[j] not in "\"'":
            return None
        q = tag[j]
        k = tag.find(q, j + 1)
        if k < 0:
            return None
        return tag[j + 1:k]


class GpxReader:
    def __init__(self, on_point, on_wpt=None):
        self.on_point = on_point
        self.on_wpt = on_wpt
        self._wpt = None          # [lat, lon, name, kind] while inside a <wpt>
        self.buf = ""
        self._carry = b""
        self.name = None
        self.kind = None          # 'trk' or 'rte' once points are seen
        self.points = 0
        self.errors = 0
        self.ended = False        # </gpx> seen (a file cut short has none)
        self._pt = None           # [lat, lon, ele] while inside a point
        self._pt_kind = None
        self._text_for = None     # 'ele' or 'name' while reading text
        self._depth_name = 0      # name inside trk / rte / metadata (not wpt)
        self._in_wpt = False

    def feed(self, data):
        """data: str, or bytes (UTF-8; a character split across chunks is kept
        for the next call; invalid bytes become '?')."""
        if not isinstance(data, str):
            b = self._carry + bytes(data)
            # keep an incomplete UTF-8 sequence at the end for the next chunk
            k = len(b)
            j = k - 1
            while j >= 0 and j > k - 4 and (b[j] & 0xC0) == 0x80:
                j -= 1
            if j >= 0 and b[j] >= 0xC0:
                need = 2 if b[j] < 0xE0 else (3 if b[j] < 0xF0 else 4)
                if k - j < need:
                    self._carry = b[j:]
                    b = b[:j]
                else:
                    self._carry = b""
            else:
                self._carry = b""
            try:
                data = b.decode("utf-8")
            except UnicodeError:
                data = "".join([chr(x) if x < 128 else "?" for x in b])
        self.buf += data
        self._scan()

    def close(self):
        self._scan()
        self.buf = ""

    def _scan(self):
        b = self.buf
        pos = 0
        n = len(b)
        while True:
            i = b.find("<", pos)
            if i < 0:
                if self._text_for is None:
                    pos = n
                break
            if self._text_for is not None:
                self._text(b[pos:i])
            if b.startswith("<!--", i):
                j = b.find("-->", i + 4)
                if j < 0:
                    pos = i
                    break
                pos = j + 3
                continue
            if b.startswith("<![CDATA[", i):
                j = b.find("]]>", i + 9)
                if j < 0:
                    pos = i
                    break
                if self._text_for is not None:
                    self._text(b[i + 9:j])
                pos = j + 3
                continue
            j = b.find(">", i + 1)
            if j < 0:
                pos = i
                break
            self._tag(b[i + 1:j])
            pos = j + 1
        rest = b[pos:]
        if len(rest) > MAX_TEXT:
            # an endless text run or a broken tag: drop it
            rest = rest[-16:] if rest.find("<") < 0 else rest[rest.rfind("<"):]
            self._text_for = None
            self.errors += 1
        self.buf = rest

    def _text(self, s):
        s = s.strip()
        if not s:
            return               # whitespace before CDATA: keep waiting
        t = self._text_for
        self._text_for = None
        if t == "ele" and self._pt is not None:
            try:
                self._pt[2] = float(s)
            except ValueError:
                self.errors += 1
        elif t == "name" and self.name is None:
            self.name = _unescape(s)
        elif t == "wname" and self._wpt is not None:
            self._wpt[2] = _unescape(s)
        elif t == "wkind" and self._wpt is not None:
            k = wpt_kind(_unescape(s))
            if k or not self._wpt[3]:
                self._wpt[3] = k

    def _tag(self, tag):
        self._text_for = None        # any tag ends the text being waited for
        if not tag or tag[0] in "?!":
            return
        name = _local(tag)
        if name == "trkpt" or name == "rtept":
            k = "trk" if name == "trkpt" else "rte"
            try:
                la = parse_e7(_attr(tag, "lat") or "")
                lo = parse_e7(_attr(tag, "lon") or "")
            except ValueError:
                self.errors += 1
                self._pt = None
                return
            if not (-900000000 <= la <= 900000000 and -1800000000 <= lo <= 1800000000):
                self.errors += 1
                self._pt = None
                return
            self._pt = [la, lo, None]
            self._pt_kind = k
            if tag.endswith("/"):
                self._emit()
            return
        if name == "/trkpt" or name == "/rtept":
            self._emit()
            return
        if name == "/gpx":
            self.ended = True
            return
        if name == "ele" and not tag.endswith("/"):
            self._text_for = "ele"
            return
        if name == "wpt":
            self._in_wpt = not tag.endswith("/")
            self._wpt = None
            if self.on_wpt is not None:
                try:
                    la = parse_e7(_attr(tag, "lat") or "")
                    lo = parse_e7(_attr(tag, "lon") or "")
                except ValueError:
                    self.errors += 1
                    return
                if -900000000 <= la <= 900000000 and -1800000000 <= lo <= 1800000000:
                    self._wpt = [la, lo, "", 0]
                    if not self._in_wpt:
                        self._emit_wpt()
            return
        if name == "/wpt":
            self._in_wpt = False
            self._emit_wpt()
            return
        if self._in_wpt and self._wpt is not None and not tag.endswith("/"):
            if name == "name":
                self._text_for = "wname"
            elif name == "sym" or name == "type":
                self._text_for = "wkind"
            return
        if name == "name" and not tag.endswith("/") and self._pt is None and not self._in_wpt:
            self._text_for = "name"

    def _emit_wpt(self):
        w = self._wpt
        self._wpt = None
        if w is not None and self.on_wpt is not None:
            self.on_wpt(w[0], w[1], w[2], w[3])

    def _emit(self):
        p = self._pt
        self._pt = None
        if p is None:
            return
        k = self._pt_kind
        if self.kind is None:
            self.kind = k
        elif self.kind != k:
            if k == "rte":
                return            # route points after track points: ignored
            # first track point after route points: the caller starts over
            self.kind = "trk"
            self.points = 0
            self.on_point(None, None, None)
        self.points += 1
        self.on_point(p[0], p[1], p[2])


_ENT = (("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"'), ("&apos;", "'"), ("&amp;", "&"))


def _unescape(s):
    if "&" not in s:
        return s
    # numeric character references (&#233; &#xE9;) first, then the named ones
    i = s.find("&#")
    while i >= 0:
        j = s.find(";", i + 2)
        if j < 0 or j - i > 10:
            break
        v = s[i + 2:j]
        try:
            c = int(v[1:], 16) if v[:1] in ("x", "X") else int(v)
            ch = chr(c) if 0 < c < 0x110000 and not 0xD800 <= c < 0xE000 else "?"
        except ValueError:
            ch = None
        if ch is not None:
            s = s[:i] + ch + s[j + 1:]
        i = s.find("&#", i + 1)
    for a, b in _ENT:
        s = s.replace(a, b)
    return s
