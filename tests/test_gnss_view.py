# SPDX-License-Identifier: GPL-3.0-or-later
"""GNSS diagnostic field: modes per cell size, goldens (full, half, bars, text
x day, night x good, poor, no fix), redraw rules and allocation."""

import pytest

import test_gnss_helpers as H

pytestmark = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built: %s" % H.GFX_ERROR)

from c706.ui import gnss_view as V  # noqa: E402
from c706.ui import layouts  # noqa: E402

RECTS = {
    "full": layouts.cells("1")[0],        # 320 x 448
    "half": layouts.cells("2")[0],        # 320 x 223
    "bars": layouts.cells("6")[0],        # 159 x 148
    "text": layouts.cells("10")[0],       # 159 x 88
}


def test_mode_thresholds_on_every_layout():
    want = {"1": "full", "2": "half", "3": "bars", "4": "bars", "6": "bars",
            "7": "bars", "8": "bars", "10": "text"}
    for name, m in want.items():
        for r in layouts.cells(name):
            if name == "7" and r[2] > 300:
                continue
            assert V.mode_for(r[2], r[3]) == m, (name, r)
    top, low_l, low_r = layouts.cells("3t")
    assert V.mode_for(top[2], top[3]) == "half"
    assert V.mode_for(low_l[2], low_l[3]) == "bars"
    for r in layouts.map_cells(3) + layouts.map_cells(4):
        assert V.mode_for(r[2], r[3]) == "text"
    assert V.mode_for(80, 40) is None and not V.fits(89, 100) and V.fits(90, 40)
    assert V.mode_for(279, 448) == "bars" and V.mode_for(320, 339) == "half"


@pytest.mark.parametrize("theme", ["day", "night"])
@pytest.mark.parametrize("scen", ["good", "poor", "nofix"])
def test_goldens(theme, scen):
    rig = H.scenario(scen)
    app = H.StubApp(rig, theme)
    for mode, rect in RECTS.items():
        surf, v = H.render(app, rect)
        assert v.mode == mode
        H.check_golden("%s_%s_%s" % (mode, scen, theme), surf, rect)


def test_heading_up_and_imperial_golden():
    rig = H.scenario("good")
    app = H.StubApp(rig, "day", units="imperial")
    rig.tel.put("heading", 120.0)
    surf, v = H.render(app, RECTS["full"], {"src": "gnss_sky", "orient": "heading"})
    H.check_golden("full_good_day_heading_imperial", surf, RECTS["full"])
    assert v.text == "3D"


def test_no_receiver_and_stale_data():
    app = H.StubApp(None)
    for mode, rect in RECTS.items():
        surf, v = H.render(app, rect)
        assert v.text == "No GNSS"
    rig = H.scenario("good")
    app = H.StubApp(rig)
    rig.clock.advance(V.STALE_MS + 1000)
    surf, v = H.render(app, RECTS["half"])
    assert v.text == "No data"
    H.check_golden("half_stale_day", surf, RECTS["half"])


def test_texts_of_the_scenarios():
    good = H.scenario("good")
    v = V.GnssView(H.StubApp(good), {"src": "gnss_sky"}, RECTS["full"])
    v.poll()
    fix, sats, hdop, pdop, acc, ttff = v._texts(good.dev)
    assert fix == "3D" and hdop.startswith("HDOP 0.") and acc.endswith(" m")
    assert ttff.startswith("TTFF ") and sats == "%d/%d" % (good.dev.sats_used(), good.dev.sats_view)
    nofix = H.scenario("nofix")
    v = V.GnssView(H.StubApp(nofix), {"src": "gnss_sky"}, RECTS["full"])
    v.poll()
    t = v._texts(nofix.dev)
    assert t[0] == "No fix" and t[2] == "HDOP --" and t[4] == "\u00b1-- m"
    assert t[5].startswith("Searching 0:")


def test_redraw_only_on_change_and_no_allocation_when_unchanged():
    import tracemalloc
    rig = H.scenario("good")
    app = H.StubApp(rig)
    surf, v = H.render(app, RECTS["full"])
    assert not v.poll()
    tracemalloc.start()
    a0 = tracemalloc.get_traced_memory()[0]
    for _ in range(50):
        rig.clock.advance(10)
        assert not v.poll()
    a1 = tracemalloc.get_traced_memory()[0]
    tracemalloc.stop()
    assert a1 - a0 < 512
    rig.step(1)                       # a new epoch: table changed
    assert v.poll()
    v.draw(surf)
    rig.clock.advance(100)
    rig.dev.sky.version += 1          # table-only change within MIN_REDRAW_MS: wait
    assert not v.poll()
    rig.clock.advance(V.MIN_REDRAW_MS)
    assert v.poll()


def test_heading_up_redraws_on_turn():
    rig = H.scenario("good")
    app = H.StubApp(rig)
    rig.tel.put("heading", 10.0)
    surf, v = H.render(app, RECTS["full"], {"src": "gnss_sky", "orient": "heading"})
    assert not v.poll()
    rig.tel.put("heading", 12.0)
    assert not v.poll()
    rig.tel.put("heading", 16.0)
    assert v.poll()


def test_inside_a_real_data_page(tmp_path):
    """The field works as a cell of the app's DataPage (built from pages.json)."""
    import test_ui_helpers as U
    pages = {"version": 1, "pages": [{"type": "data", "layout": "2",
                                      "fields": [{"src": V.SOURCE_ID}, {"src": "distance"}]}]}
    app = U.make_app(tmp_path, pages=pages)
    rig = H.scenario("good")
    app.gnss = rig.dev
    page = app.pages[0]
    assert isinstance(page.cells[0], V.GnssView)
    U.ride(app, 5, start=False)
    U.settle(app)
    assert page.cells[0].mode == "half" and not page.cells[0].dirty


class _Rec:
    """A surface that records text calls and passes everything on."""

    def __init__(self, surf):
        self._s = surf
        self.texts = []

    def __getattr__(self, name):
        return getattr(self._s, name)

    def text(self, font, s, x, y, c):
        self.texts.append((font, s, x, y))
        return self._s.text(font, s, x, y, c)


def test_long_header_texts_step_down_and_stay_apart():
    """A long fix label and accuracy ("RTK float", "±404 ft") make the header
    fonts step down (app.fonts.fit) instead of overlapping or clipping."""
    import gfx
    from c706.devices import gnss as G
    rig = H.scenario("good")
    app = H.StubApp(rig, "day", units="imperial")
    rig.dev.fix_type = G.FIX_RTK_FLOAT
    rig.dev.est_acc = 123.0
    f = app.fonts
    for mode, rect in RECTS.items():
        rec = _Rec(gfx.Surface(320, 480))
        v = V.GnssView(app, {"src": "gnss_sky"}, rect)
        v.poll()
        v.draw(rec)
        x0, right = rect[0] + V.PAD, rect[0] + rect[2] - V.PAD
        first = rec.texts[0]
        assert first[1] == "RTK float", mode
        row = [t for t in rec.texts if abs(t[3] + t[0].ascent - first[3] - first[0].ascent) <= 1]
        row.sort(key=lambda t: t[2])
        assert len(row) >= 2, mode
        end = x0
        for font, s, x, y in row:
            assert x >= end, (mode, s)
            end = x + font.measure(s)
        assert end <= right, (mode, end, right)
        if mode == "full":
            assert first[0] is not f.body_bold and first[0] in f.ladders["body_bold"]
            assert row[-1][1] == "\u00b1404 ft"
        if mode == "half":
            assert first[0] is f.cap and [t[1] for t in row][-1] == "\u00b1404 ft"


def test_every_cell_size_draws_inside_its_rect():
    """Nothing is drawn outside the cell, in every layout cell size."""
    import gfx
    rig = H.scenario("good")
    app = H.StubApp(rig)
    seen = set()
    for name in layouts.ORDER:
        for r in layouts.cells(name):
            if (r[2], r[3]) in seen:
                continue
            seen.add((r[2], r[3]))
            surf = gfx.Surface(320, 480)
            surf.fill(0x1234)
            v = V.GnssView(app, {"src": "gnss_sky"}, r)
            v.poll()
            v.draw(surf)
            img = H.to_image(surf)
            px = img.load()
            ref = px[0, 0] if r[0] > 0 or r[1] > 0 else px[319, 479]
            for (xx, yy) in ((r[0] - 1, r[1] + 5), (r[0] + r[2], r[1] + 5),
                             (r[0] + 5, r[1] - 1), (r[0] + 5, r[1] + r[3])):
                if 0 <= xx < 320 and 0 <= yy < 480:
                    assert px[xx, yy] == ref, (name, r, xx, yy)
