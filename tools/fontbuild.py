#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Render TTF/OTF fonts into .c7f bitmap fonts and frozen Python modules.

    tools/fontbuild.py all                 regenerate the firmware's font set
                                           (src/c706/fonts/*.py, __init__.py, and
                                           build/fonts/*.c7f)
    tools/fontbuild.py one --ttf F --size 40 --chars digits --name num40 [--weight 700]
                       [--metrics tight|font] [--halo] [--out-dir DIR] [--c7f FILE]

The .c7f format is in docs/design/architecture.md ("Font file .c7f"); glyph
placement is in docs/design/gfx.md. Needs Pillow with FreeType.

Metrics: "font" uses the font's ascender/descender (stable line spacing for UI
text); "tight" uses the ink extents of the character set (the digit fonts, so
a number can be centred in its cell by its visible height).

Map label fonts (docs/design/map-labels.md): "halo" twins of label fonts,
every glyph's coverage dilated by one pixel all round (3 x 3 maximum; the
bitmap grows by 2 px, xoff - 1, yoff + 1, same advance), so a label is the
halo text in the map's background colour and then the text over it; and
"icons", the POI and waypoint symbols drawn here (ICONS) at private-use code
points, white on a coloured disc on the device.
"""

import argparse
import os
import struct
import sys

from PIL import Image, ImageDraw, ImageFont

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NOTO = os.path.join(REPO, "assets", "fonts", "noto-sans", "NotoSans-VF.ttf")
# Noto Sans with a width axis: the condensed digit fonts (decision 26)
NOTO_WDTH = os.path.join(REPO, "assets", "fonts", "noto-sans-wdth", "NotoSans-wdth-wght.ttf")
ADWAITA = os.path.join(REPO, "assets", "fonts", "adwaita-sans", "AdwaitaSans-VF.ttf")
DIGIT_WIDTH = 62.5     # wdth axis of the digit fonts (ExtraCondensed)
NOTICE = ("Generated from Noto Sans (Copyright 2022 The Noto Project Authors) and, for "
          "symbols, Adwaita Sans (Copyright The Inter Project Authors and others); "
          "SIL Open Font License 1.1 (assets/fonts/*/OFL.txt)")

DIGITS = "0123456789:.-+%/ "
_UI_EXTRA = (
    "\u2013\u2014\u2018\u2019\u201c\u201d\u2022\u2026\u2032\u2033\u20ac\u2122\u2212"
    "\u2190\u2191\u2192\u2193\u2194\u2195\u21bb\u25b2\u25b6\u25bc\u25c0\u25cf\u2713"
)
UI = "".join(chr(c) for c in range(0x20, 0x7F)) + "".join(chr(c) for c in range(0xA0, 0x100)) + _UI_EXTRA

CHARSETS = {"digits": DIGITS, "ui": UI}

# The firmware's font set: name -> (size px, weight, charset, metrics)
# Digit fonts: condensed Noto Sans Bold (NOTO_WDTH at DIGIT_WIDTH), a ladder of
# about 15 % steps so a step down costs little (decision 26).
FONT_SET = [
    ("num200", 200, 700, "digits", "tight"),
    ("num160", 160, 700, "digits", "tight"),
    ("num138", 138, 700, "digits", "tight"),
    ("num120", 120, 700, "digits", "tight"),
    ("num104", 104, 700, "digits", "tight"),
    ("num90", 90, 700, "digits", "tight"),
    ("num78", 78, 700, "digits", "tight"),
    ("num66", 66, 700, "digits", "tight"),
    ("num56", 56, 700, "digits", "tight"),
    ("num48", 48, 700, "digits", "tight"),
    ("num40", 40, 700, "digits", "tight"),
    ("num34", 34, 700, "digits", "tight"),
    ("ui14", 14, 400, "ui", "font"),
    ("ui18", 18, 400, "ui", "font"),
    ("ui24", 24, 400, "ui", "font"),
    ("ui18b", 18, 700, "ui", "font"),
    ("ui28b", 28, 700, "ui", "font"),
    ("ui38b", 38, 700, "ui", "font"),
    # intermediate sizes for fitting text (c706.ui.text.fit_text, decision 20)
    ("ui16", 16, 400, "ui", "font"),
    ("ui16b", 16, 700, "ui", "font"),
    ("ui21", 21, 400, "ui", "font"),
    ("ui21b", 21, 700, "ui", "font"),
    ("ui24b", 24, 700, "ui", "font"),
    ("ui32b", 32, 700, "ui", "font"),
]


# Map label fonts: name -> base font of FONT_SET whose glyphs are dilated
HALO_SET = [("ui14h", "ui14"), ("ui16bh", "ui16b"), ("ui18bh", "ui18b")]

# POI / waypoint symbols (c706.maps.labels): code point -> name. Drawn by
# _icon() at ICON_PX (4x supersampled), white on a coloured disc on the device.
ICON_PX = 14
ICONS = [
    (0xE000, "cafe"), (0xE001, "pub"), (0xE002, "water"), (0xE003, "toilets"),
    (0xE004, "bike"), (0xE005, "repair"), (0xE006, "flag"), (0xE007, "peak"),
    (0xE008, "danger"), (0xE009, "star"),
]


def _icon(name, px=ICON_PX):
    """Alpha rows (px x px, 0..255) of one symbol, drawn at 4x and averaged."""
    s = 4 * px
    im = Image.new("L", (s, s), 0)
    d = ImageDraw.Draw(im)
    u = s / 14.0              # drawing unit: 1/14 of the box

    def R(x0, y0, x1, y1):
        return [x0 * u, y0 * u, x1 * u, y1 * u]

    if name == "cafe":
        d.rounded_rectangle(R(1.5, 5, 9.5, 12), radius=2 * u, fill=255)
        d.ellipse(R(8, 6, 12.5, 10.5), outline=255, width=int(1.4 * u))
        d.rectangle(R(0.5, 12.5, 11, 13.5), fill=255)
        for x in (3.5, 6, 8.5):
            d.line(R(x, 1, x, 3.8), fill=255, width=int(1.1 * u))
    elif name == "pub":
        d.rectangle(R(2, 3.5, 9.5, 13), fill=255)
        d.rectangle(R(9, 5.5, 12.5, 10.5), outline=255, width=int(1.4 * u))
        d.ellipse(R(1.5, 1, 5.5, 4.5), fill=255)
        d.ellipse(R(4.5, 0.5, 8.5, 4.5), fill=255)
        d.ellipse(R(7, 1.5, 10, 4.5), fill=255)
    elif name == "water":
        d.polygon([(7 * u, 0.5 * u), (2.6 * u, 8 * u), (11.4 * u, 8 * u)], fill=255)
        d.ellipse(R(2.5, 4.5, 11.5, 13.5), fill=255)
    elif name == "toilets":
        f = _load(NOTO, int(7.5 * u), 800)
        d.text((7 * u, 7.2 * u), "WC", font=f, fill=255, anchor="mm")
    elif name == "bike":
        w = int(1.3 * u)
        d.ellipse(R(0.3, 6.3, 5.7, 11.7), outline=255, width=w)
        d.ellipse(R(8.3, 6.3, 13.7, 11.7), outline=255, width=w)
        d.line([(3 * u, 9 * u), (7 * u, 9 * u), (10 * u, 4.5 * u), (5.5 * u, 4.5 * u),
                (3 * u, 9 * u)], fill=255, width=w)
        d.line([(10 * u, 4.5 * u), (11 * u, 9 * u)], fill=255, width=w)
        d.line([(5 * u, 3 * u), (6.5 * u, 3 * u), (7 * u, 9 * u)], fill=255, width=w)
        d.line([(9.3 * u, 2.6 * u), (11 * u, 2.6 * u)], fill=255, width=w)
        d.line([(10 * u, 2.6 * u), (10 * u, 4.5 * u)], fill=255, width=w)
    elif name == "repair":
        d.line([(3.5 * u, 10.5 * u), (9 * u, 5 * u)], fill=255, width=int(2.4 * u))
        d.ellipse(R(7, 1, 13, 7), fill=255)
        d.polygon([(10.5 * u, 0.5 * u), (13.5 * u, 3.5 * u), (11.5 * u, 4.6 * u),
                   (9.4 * u, 2.5 * u)], fill=0)
        d.ellipse(R(1.2, 8.6, 5.4, 12.8), fill=255)
    elif name == "flag":
        d.rectangle(R(2.5, 0.8, 4, 13.5), fill=255)
        d.polygon([(4 * u, 1 * u), (12.5 * u, 4.2 * u), (4 * u, 7.6 * u)], fill=255)
    elif name == "peak":
        d.polygon([(7 * u, 1.5 * u), (13.3 * u, 12.5 * u), (0.7 * u, 12.5 * u)], fill=255)
    elif name == "danger":
        d.rectangle(R(5.8, 0.8, 8.2, 9.2), fill=255)
        d.ellipse(R(5.6, 10.6, 8.4, 13.4), fill=255)
    elif name == "star":
        import math
        pts = []
        for i in range(10):
            r = 6.6 if i % 2 == 0 else 2.7
            a = -math.pi / 2 + i * math.pi / 5
            pts.append(((7 + r * math.cos(a)) * u, (7.4 + r * math.sin(a)) * u))
        d.polygon(pts, fill=255)
    else:
        raise ValueError("unknown icon " + name)
    im = im.resize((px, px), Image.BOX)
    data = bytes(im.tobytes())
    return [data[r * px:(r + 1) * px] for r in range(px)]


def build_icons(px=ICON_PX):
    """(c7f bytes, info) of the icon font: ascent px - 2, descent 2."""
    glyphs = []
    for cp, name in ICONS:
        rows = _icon(name, px)
        glyphs.append((cp, (px, px, 0, px - 2, px, rows)))
    return _pack_font(glyphs, px - 2, 2, px, [])


def _dilate(g):
    """A glyph's coverage grown by one pixel all round (3 x 3 maximum)."""
    w, h, xo, yo, adv, rows = g
    if not w or not h:
        return g
    W = w + 2
    H = h + 2
    out = []
    for y in range(H):
        row = bytearray(W)
        for x in range(W):
            m = 0
            for yy in (y - 2, y - 1, y):
                if 0 <= yy < h:
                    r = rows[yy]
                    for xx in (x - 2, x - 1, x):
                        if 0 <= xx < w and r[xx] > m:
                            m = r[xx]
            row[x] = m
        out.append(bytes(row))
    return W, H, xo - 1, yo + 1, adv, out


def _load(ttf, size, weight, width=None):
    f = ImageFont.truetype(ttf, size)
    try:
        axes = f.get_variation_axes()
    except (OSError, ValueError):
        return f   # not a variable font
    vals = []
    for ax in axes:
        name = ax["name"]
        if isinstance(name, bytes):
            name = name.decode("ascii", "replace")
        v = ax["default"]
        if name == "Weight" and weight is not None:
            v = weight
        elif name == "Width" and width is not None:
            v = width
        elif name == "Optical size":
            v = size
        vals.append(max(ax["minimum"], min(ax["maximum"], v)))
    f.set_variation_by_axes(vals)
    return f


def _render(font, ch):
    """(w, h, xoff, yoff, advance, alpha8 rows) cropped to the ink."""
    mask, (ox, oy) = font.getmask2(ch, mode="L", anchor="ls")
    w, h = mask.size
    data = bytes(mask)
    # Crop empty rows/columns.
    rows = [data[r * w:(r + 1) * w] for r in range(h)]
    top = 0
    while top < h and not any(rows[top]):
        top += 1
    bot = h
    while bot > top and not any(rows[bot - 1]):
        bot -= 1
    left, right = w, 0
    for r in rows[top:bot]:
        for i, v in enumerate(r):
            if v:
                left = min(left, i)
                right = max(right, i + 1)
    adv = int(round(font.getlength(ch)))
    if bot <= top or right <= left:
        return 0, 0, 0, 0, adv, []
    rows = [r[left:right] for r in rows[top:bot]]
    return right - left, bot - top, ox + left, -(oy + top), adv, rows


def _pack4(rows, w):
    out = bytearray()
    for r in rows:
        q = [(v * 15 + 127) // 255 for v in r]
        if w & 1:
            q.append(0)
        for i in range(0, len(q), 2):
            out.append((q[i] << 4) | q[i + 1])
    return bytes(out)


def build_font(ttf, size, chars, weight=None, metrics="font", fallbacks=(), width=None,
               halo=False):
    """Return (c7f bytes, info dict). Characters missing from ttf are taken from
    the first fallback font that has them (same pixel size and weight).
    width: value of the font's Width axis (variable fonts that have one).
    halo: dilate every glyph (the map labels' halo twin; same metrics)."""
    fonts = []
    for path in (ttf,) + tuple(fallbacks):
        f = _load(path, size, weight, width)
        fonts.append((f, _render(f, "\ue000")))  # private use: renders as .notdef
    glyphs = []
    skipped = []
    for ch in sorted(set(chars)):
        for font, missing_ref in fonts:
            g = _render(font, ch)
            if ch == " " or g != missing_ref:
                glyphs.append((ord(ch), g))
                break
        else:
            skipped.append(ch)
    font = fonts[0][0]
    if halo:
        glyphs = [(cp, _dilate(g)) for cp, g in glyphs]
    if metrics == "tight":
        ascent = max([g[3] for _, g in glyphs if g[1]] or [0])
        descent = max([g[1] - g[3] for _, g in glyphs if g[1]] or [0])
        descent = max(descent, 0)
    else:
        ascent, descent = font.getmetrics()
    return _pack_font(glyphs, ascent, descent, size, skipped)


def _pack_font(glyphs, ascent, descent, size, skipped):
    height = ascent + descent
    n = len(glyphs)
    # yoff is i8 up from the baseline; glyphs rising more than 127 px need the
    # top-relative form (flag bit1: u8 down from the top of the line).
    top_rel = any(g[1] and not -128 <= g[3] <= 127 for _, g in glyphs)
    flags = 1 | (2 if top_rel else 0)
    hdr = struct.pack("<4sHHHHHH", b"C7F1", height, ascent, descent, n, flags, 0)
    table = bytearray()
    bitmaps = bytearray()
    base = 16 + 16 * n
    for cp, (w, h, xo, yo, adv, rows) in glyphs:
        if top_rel:
            yo = ascent - yo if h else 0
            yrange = (0, 255)
        else:
            yrange = (-128, 127)
        for what, v, lo, hi in (("w", w, 0, 255), ("h", h, 0, 255), ("xoff", xo, -128, 127),
                                ("yoff", yo) + yrange, ("advance", adv, 0, 255)):
            if not lo <= v <= hi:
                raise ValueError("U+%04X %s=%d out of range at %d px" % (cp, what, v, size))
        bm = _pack4(rows, w)
        off = base + len(bitmaps) if bm else 0
        bitmaps += bm
        table += struct.pack("<IIBBbBB3x" if top_rel else "<IIBBbbB3x", cp, off, w, h, xo, yo, adv)
    data = bytes(hdr) + bytes(table) + bytes(bitmaps)
    info = {"size": size, "height": height, "ascent": ascent, "descent": descent,
            "glyphs": n, "bytes": len(data), "skipped": "".join(skipped), "top_rel": top_rel}
    return data, info


def py_module(name, data, info, src_desc):
    lines = [
        "# Generated by tools/fontbuild.py; do not edit. Regenerate: tools/fontbuild.py all",
        "# SPDX-License-Identifier: OFL-1.1",
        "# %s" % src_desc,
        "# " + NOTICE,
        "# .c7f, %d px, height %d, ascent %d, descent %d, %d glyphs, %d bytes"
        % (info["size"], info["height"], info["ascent"], info["descent"], info["glyphs"], len(data)),
        "NOTICE = %r" % NOTICE,
        "DATA = (",
    ]
    step = 48
    for i in range(0, len(data), step):
        lines.append("    %r" % data[i:i + step])
    lines.append(")")
    return "\n".join(lines) + "\n"


ICON_NOTICE = "Symbols drawn by tools/fontbuild.py (ICONS); GPL-3.0-or-later like the firmware"


def icon_module(name, data, info):
    lines = [
        "# Generated by tools/fontbuild.py; do not edit. Regenerate: tools/fontbuild.py all",
        "# SPDX-License-Identifier: GPL-3.0-or-later",
        "# Map POI and waypoint symbols at U+E000.. (tools/fontbuild.py ICONS)",
        "# " + ICON_NOTICE,
        "# .c7f, %d px, height %d, ascent %d, descent %d, %d glyphs, %d bytes"
        % (info["size"], info["height"], info["ascent"], info["descent"], info["glyphs"], len(data)),
        "NOTICE = %r" % ICON_NOTICE,
        "CODES = %r" % (dict((n, cp) for cp, n in ICONS),),
        "DATA = (",
    ]
    for i in range(0, len(data), 48):
        lines.append("    %r" % data[i:i + 48])
    lines.append(")")
    return "\n".join(lines) + "\n"


INIT_TEMPLATE = '''# Generated by tools/fontbuild.py; do not edit. Regenerate: tools/fontbuild.py all
# SPDX-License-Identifier: GPL-3.0-or-later
"""The firmware's bitmap fonts (frozen bytes; .c7f format, Noto Sans, OFL 1.1).

get(name) returns a cached gfx.Font. The DATA bytes of each font module stay in
flash when frozen; gfx.Font keeps a reference to them and does not copy.

Digit fonts (digits, ':', '.', '-', '+', '%%', '/', space; tight metrics, so
ascent is the digit height; Noto Sans ExtraCondensed Bold): %(num)s
UI text fonts (ASCII, Latin-1, arrows and a few symbols; font metrics): %(ui)s
Map label fonts (c706.maps.labels): %(map)s; the halo twins (h) have every
glyph grown by one pixel all round, "icons" the POI and waypoint symbols at
U+E000.. (icons.CODES).
"""

NUM = %(num_t)r
UI = %(ui_t)r
MAP = %(map_t)r
NAMES = NUM + UI
SIZES = %(sizes)r

_cache = {}


def get(name):
    f = _cache.get(name)
    if f is None:
        if name not in NAMES and name not in MAP:
            raise ValueError("unknown font: %%s" %% name)
        import gfx

        mod = __import__("c706.fonts." + name, None, None, ("DATA",))
        f = gfx.Font(mod.DATA)
        _cache[name] = f
    return f


def fit_num(text, w, h):
    """Largest digit font whose rendering of text fits in w x h px (or the smallest)."""
    for name in NUM:
        f = get(name)
        if f.height <= h and f.measure(text) <= w:
            return f
    return get(NUM[-1])
'''


def write_all(out_dir, c7f_dir):
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(c7f_dir, exist_ok=True)
    total = 0
    for name, size, weight, cs, metrics in FONT_SET:
        if cs == "digits":
            data, info = build_font(NOTO_WDTH, size, CHARSETS[cs], weight, metrics, (),
                                    DIGIT_WIDTH)
            desc = "Noto Sans wdth %s wght %d, %s set, %s metrics" % (DIGIT_WIDTH, weight, cs,
                                                                     metrics)
        else:
            data, info = build_font(NOTO, size, CHARSETS[cs], weight, metrics, (ADWAITA,))
            desc = "Noto Sans wght %d, %s set, %s metrics" % (weight, cs, metrics)
        with open(os.path.join(out_dir, name + ".py"), "w") as fh:
            fh.write(py_module(name, data, info, desc))
        with open(os.path.join(c7f_dir, name + ".c7f"), "wb") as fh:
            fh.write(data)
        total += len(data)
        _report(name, info)
    by_name = dict((f[0], f) for f in FONT_SET)
    for name, base in HALO_SET:
        _b, size, weight, cs, metrics = by_name[base]
        data, info = build_font(NOTO, size, CHARSETS[cs], weight, metrics, (ADWAITA,),
                                halo=True)
        desc = "Noto Sans wght %d, %s set, %s metrics, halo (glyphs grown 1 px)" % (
            weight, cs, metrics)
        with open(os.path.join(out_dir, name + ".py"), "w") as fh:
            fh.write(py_module(name, data, info, desc))
        with open(os.path.join(c7f_dir, name + ".c7f"), "wb") as fh:
            fh.write(data)
        total += len(data)
        _report(name, info)
    data, info = build_icons()
    with open(os.path.join(out_dir, "icons.py"), "w") as fh:
        fh.write(icon_module("icons", data, info))
    with open(os.path.join(c7f_dir, "icons.c7f"), "wb") as fh:
        fh.write(data)
    total += len(data)
    _report("icons", info)
    num = tuple(n for n, _, _, cs, _ in FONT_SET if cs == "digits")
    ui = tuple(n for n, _, _, cs, _ in FONT_SET if cs == "ui")
    mp = tuple(n for n, _ in HALO_SET) + ("icons",)
    sizes = dict((n, s) for n, s, _, _, _ in FONT_SET)
    for n, base in HALO_SET:
        sizes[n] = by_name[base][1]
    sizes["icons"] = ICON_PX
    with open(os.path.join(out_dir, "__init__.py"), "w") as fh:
        fh.write(INIT_TEMPLATE % {"num": ", ".join(num), "ui": ", ".join(ui),
                                  "map": ", ".join(mp), "num_t": num, "ui_t": ui,
                                  "map_t": mp, "sizes": sizes})
    sys.stdout.write("total %d bytes of font data\n" % total)
    return total


def _report(name, info):
    sys.stdout.write("%-7s %3d px h=%3d asc=%3d desc=%2d glyphs=%3d bytes=%7d%s%s\n" % (
        name, info["size"], info["height"], info["ascent"], info["descent"], info["glyphs"],
        info["bytes"], "  (top-relative yoff)" if info["top_rel"] else "",
        ("  missing: " + ascii(info["skipped"])) if info["skipped"] else ""))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("all", help="regenerate the firmware font set")
    a.add_argument("--out-dir", default=os.path.join(REPO, "src", "c706", "fonts"))
    a.add_argument("--c7f-dir", default=os.path.join(REPO, "build", "fonts"))
    o = sub.add_parser("one", help="build one font")
    o.add_argument("--ttf", default=NOTO)
    o.add_argument("--fallback", action="append", default=[], help="fallback font (repeatable)")
    o.add_argument("--size", type=int, required=True)
    o.add_argument("--weight", type=int, default=None)
    o.add_argument("--width", type=float, default=None, help="Width axis (e.g. 62.5)")
    o.add_argument("--chars", default="ui", help="'digits', 'ui' or a literal string")
    o.add_argument("--metrics", choices=("font", "tight"), default="font")
    o.add_argument("--halo", action="store_true", help="dilate the glyphs (label halo)")
    o.add_argument("--name", required=True)
    o.add_argument("--out-dir", default=None, help="write <name>.py here")
    o.add_argument("--c7f", default=None, help="write the .c7f file here")
    args = ap.parse_args(argv)
    if args.cmd == "all":
        write_all(args.out_dir, args.c7f_dir)
        return 0
    chars = CHARSETS.get(args.chars, args.chars)
    data, info = build_font(args.ttf, args.size, chars, args.weight, args.metrics,
                            tuple(args.fallback), args.width, args.halo)
    if args.c7f:
        with open(args.c7f, "wb") as fh:
            fh.write(data)
    if args.out_dir:
        desc = "%s, %s metrics" % (os.path.basename(args.ttf), args.metrics)
        with open(os.path.join(args.out_dir, args.name + ".py"), "w") as fh:
            fh.write(py_module(args.name, data, info, desc))
    sys.stdout.write("%r\n" % info)
    return 0


if __name__ == "__main__":
    sys.exit(main())
