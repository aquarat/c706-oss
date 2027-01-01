# SPDX-License-Identifier: GPL-3.0-or-later
"""Font roles and text helpers for the UI.

Fonts come from `c706.fonts.get(name)` (gfx.Font objects, Noto Sans). The
UI refers to them by role:

  cap        captions and units in field cells        ui18b
  small      hints, secondary lines                   ui18
  body       menu rows, popup text                    ui24
  body_bold  buttons, emphasised values               ui28b
  bar        status-bar text                          ui18b
  title      menu and popup titles                    ui28b
  big        large text (music title, lap banner)     ui38b
  digits     value fonts (condensed), largest first: num200 .. num34, then the
             text fonts
  words      text fonts largest first, for values with letters ("NW", music)

Digit fonts hold only digits and : . - + % / space, with tight metrics (the
ascent is the digit height), so a value with letters falls back to `words`.
`ink_box(font)` gives the rows the digits occupy relative to the y passed to
Surface.text, used to centre values optically.

Text in a fixed width (decision 20): `Fonts.fit(role, text, max_w)` steps the
font down the role's FIT ladder until the whole text fits, and shortens it with
an ellipsis only in the ladder's last font (the legibility floor of that
context). `Fonts.fit_wrap(role, text, max_w, lines)` does the same for wrapped
text. Results are cached per role, width and text, so a cached call allocates
nothing; screens that draw every frame keep the result themselves.
"""

try:
    import gfx
except ImportError:  # pragma: no cover - host tests put sim/hostmods on sys.path
    gfx = None

ROLES = {
    "cap": "ui18b",
    "small": "ui18",
    "body": "ui24",
    "body_bold": "ui28b",
    "bar": "ui18b",
    "title": "ui28b",
    "big": "ui38b",
}
# condensed digit fonts in steps of about 15 % (decision 26)
NUM = ("num200", "num160", "num138", "num120", "num104", "num90", "num78", "num66", "num56",
       "num48", "num40", "num34")
WORDS = ("ui38b", "ui28b", "ui24", "ui18b", "ui18", "ui14")
DIGIT_CHARS = "0123456789:.-+%/ "

# Fit ladders: the role's font first, then smaller sizes of the same weight;
# the last entry is the floor. On-ride text (field captions, banners, bar
# labels) stops at 16 px, still readable at arm's length on the bars; menu rows
# (read while stopped) stop at 18 px, their second lines at 16 px. ui14 is
# never used for fitted text.
FIT = {
    "title": ("ui28b", "ui24b", "ui21b", "ui18b"),
    "body": ("ui24", "ui21", "ui18"),
    "body_bold": ("ui28b", "ui24b", "ui21b", "ui18b"),
    "small": ("ui18", "ui16"),
    "cap": ("ui18b", "ui16b"),
    "bar": ("ui18b", "ui16b"),
    "big": ("ui38b", "ui32b", "ui28b", "ui24b"),
    # the music page's title, which wraps onto more lines before it is
    # shortened (decision 270101-105700-203)
    "song": ("ui38b", "ui32b", "ui28b", "ui24b", "ui21b"),
}
FIT_CACHE_MAX = 160      # entries over all roles and widths; cleared when full
ELLIPSIS = "\u2026"


def has_letters(s):
    for ch in s:
        if ch not in DIGIT_CHARS:
            return True
    return False


class Fonts:
    """Resolves font roles once (getter: name -> gfx.Font)."""

    def __init__(self, getter=None):
        if getter is None:
            from c706 import fonts as _fonts
            getter = _fonts.get
        self._getter = getter
        for role in ROLES:
            setattr(self, role, getter(ROLES[role]))
        self.words = [getter(n) for n in WORDS]
        nums = [getter(n) for n in NUM]
        self._tight = {}
        for f in nums:
            self._tight[id(f)] = True
        self.digits = nums + [f for f in self.words if f not in nums]
        self._ink = {}
        self.ladders = {}
        for role in FIT:
            self.ladders[role] = [getter(n) for n in FIT[role]]
        self._fit = {}           # role -> {max_w: {text: (font, shown, width)}}
        self._wrap = {}          # role -> {max_w * 8 + lines: {text: (font, lines)}}
        self._fit_n = 0

    def is_digits(self, font):
        return id(font) in self._tight

    def _bucket(self, store, role, key):
        if self._fit_n >= FIT_CACHE_MAX:
            self._fit.clear()
            self._wrap.clear()
            self._fit_n = 0
        by = store.get(role)
        if by is None:
            by = {}
            store[role] = by
        c = by.get(key)
        if c is None:
            c = {}
            by[key] = c
        return c

    def fit(self, role, text, max_w):
        """(font, shown, width): text in the largest font of FIT[role] that
        shows all of it within max_w px, else in the floor font shortened with
        an ellipsis. Cached; a repeated call allocates nothing."""
        by = self._fit.get(role)
        if by is not None:
            c = by.get(max_w)
            if c is not None:
                r = c.get(text)
                if r is not None:
                    return r
        r = fit_text(self.ladders[role], text, max_w)
        self._bucket(self._fit, role, max_w)[text] = r
        self._fit_n += 1
        return r

    def fit_wrap(self, role, text, max_w, max_lines=2):
        """(font, [lines]): the largest font of FIT[role] in which text wraps
        into max_lines lines of max_w px without shortening, else the floor
        font with the last line ellipsized. Cached like fit()."""
        key = max_w * 8 + max_lines
        by = self._wrap.get(role)
        if by is not None:
            c = by.get(key)
            if c is not None:
                r = c.get(text)
                if r is not None:
                    return r
        r = fit_wrap(self.ladders[role], text, max_w, max_lines)
        self._bucket(self._wrap, role, key)[text] = r
        self._fit_n += 1
        return r

    def ink_box(self, font):
        """(top, bottom) rows of digit ink relative to the text's y, cached."""
        b = self._ink.get(id(font))
        if b is None:
            if id(font) in self._tight:
                b = (0, font.ascent)
            else:
                b = measure_ink(font, "0123456789")
            self._ink[id(font)] = b
        return b


def measure_ink(font, s):
    """Render s once and find the first and last rows with ink."""
    if gfx is None:
        return (font.ascent - int(font.ascent * 0.72), font.ascent)
    w = font.measure(s) + 4
    h = font.height + 4
    surf = gfx.Surface(w, h)
    surf.fill(0)
    surf.text(font, s, 2, 2, 0xFFFF)
    buf = surf.buffer()
    row = w * 2
    top = -1
    bot = -1
    zero = bytes(row)
    for y in range(h):
        if bytes(buf[y * row:(y + 1) * row]) != zero:
            if top < 0:
                top = y
            bot = y
    if hasattr(surf, "deinit"):
        surf.deinit()
    if top < 0:
        return (0, font.height)
    return (top - 2, bot - 2 + 1)


def ellipsize(font, s, maxw):
    """s shortened with an ellipsis to fit maxw pixels (allocates; call on change).
    Prefer Fonts.fit(), which tries the smaller sizes first."""
    if font.measure(s) <= maxw:
        return s
    ell = ELLIPSIS
    lo = 0
    hi = len(s)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if font.measure(s[:mid] + ell) <= maxw:
            lo = mid
        else:
            hi = mid - 1
    return s[:lo].rstrip() + ell


def fit_text(ladder, text, max_w):
    """(font, shown, width) over a list of fonts, largest first: the first font
    in which all of text fits max_w, else the last font with text ellipsized."""
    for f in ladder:
        w = f.measure(text)
        if w <= max_w:
            return (f, text, w)
    f = ladder[-1]
    s = ellipsize(f, text, max_w)
    return (f, s, f.measure(s))


def _wrap_lines(font, s, maxw, max_lines):
    """(lines, complete): greedy wrap; complete is False when the text needed
    more lines or a line is wider than maxw (one long word)."""
    words = s.split()
    if max_lines <= 1:
        t = " ".join(words)
        return ([t] if t else []), font.measure(t) <= maxw
    lines = []
    cur = ""
    i = 0
    complete = True
    while i < len(words):
        w = words[i]
        t = w if not cur else cur + " " + w
        if font.measure(t) <= maxw or not cur:
            cur = t
            i += 1
        else:
            lines.append(cur)
            cur = ""
            if len(lines) == max_lines - 1:
                cur = " ".join(words[i:])
                break
    if cur:
        lines.append(cur)
    for ln in lines:
        if font.measure(ln) > maxw:
            complete = False
    if len(lines) > max_lines:
        complete = False
    return lines[:max_lines], complete


def wrap(font, s, maxw, max_lines=2):
    """Greedy word wrap into at most max_lines lines (the last one ellipsized)."""
    lines, _ = _wrap_lines(font, s, maxw, max_lines)
    out = []
    for ln in lines:
        out.append(ellipsize(font, ln, maxw))
    return out


def fit_wrap(ladder, text, max_w, max_lines=2):
    """(font, lines): the first font of ladder in which text wraps into
    max_lines lines without shortening, else the last font, ellipsized."""
    for f in ladder:
        lines, complete = _wrap_lines(f, text, max_w, max_lines)
        if complete:
            return (f, lines)
    f = ladder[-1]
    return (f, wrap(f, text, max_w, max_lines))
