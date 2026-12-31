# SPDX-License-Identifier: GPL-3.0-or-later
"""Text that fits (c706.ui.text.fit_text, Fonts.fit, Fonts.fit_wrap): smaller
sizes before an ellipsis, legibility floors, the cache, and golden images of
long sensor names before (one size, ellipsis) and after (fitted)."""

import tracemalloc

import pytest

import test_ui_helpers as H
from c706.ui import text as T

pytestmark = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built: %s" % H.GFX_ERROR)


def fonts():
    return T.Fonts()


def test_short_text_keeps_the_role_font():
    f = fonts()
    font, shown, w = f.fit("body", "Speed", 200)
    assert font is f.body and shown == "Speed" and w == f.body.measure("Speed")


def test_steps_down_before_ellipsis():
    f = fonts()
    s = "Threshold heart rate"
    full = f.body.measure(s)
    # a width between the 21 px and the 24 px rendering: 21 px, whole text
    w21 = f.ladders["body"][1].measure(s)
    font, shown, w = f.fit("body", s, (w21 + full) // 2)
    assert font is f.ladders["body"][1] and shown == s and w == w21
    # narrower than the floor: floor font with an ellipsis, nothing smaller
    floor = f.ladders["body"][-1]
    font, shown, w = f.fit("body", s, floor.measure(s) - 10)
    assert font is floor and shown.endswith(T.ELLIPSIS) and w <= floor.measure(s) - 10


def test_floors_per_role():
    from c706 import fonts as F
    f = fonts()
    sizes = F.SIZES
    for role in T.FIT:
        names = T.FIT[role]
        assert names[0] == T.ROLES.get(role, names[0])
        for a, b in zip(names, names[1:]):
            assert sizes[a] > sizes[b]          # strictly smaller steps
        assert sizes[names[-1]] >= 16           # never the 14 px font
        lad = f.ladders[role]
        font, shown, _ = f.fit(role, "x" * 200, 100)
        assert font is lad[-1] and shown.endswith(T.ELLIPSIS)


def test_cache_returns_the_same_result_without_allocating():
    f = fonts()
    s = "QUARQ DZero 1A2B power meter"
    r1 = f.fit("title", s, 210)
    assert f.fit("title", s, 210) is r1
    assert f.fit("title", s, 180) is not r1        # per width
    tracemalloc.start()
    try:
        cur0 = tracemalloc.get_traced_memory()[0]
        for _ in range(100):
            f.fit("title", s, 210)
        assert tracemalloc.get_traced_memory()[0] - cur0 <= 0
    finally:
        tracemalloc.stop()


def test_cache_is_bounded():
    f = fonts()
    for i in range(T.FIT_CACHE_MAX * 3):
        f.fit("small", "row %d" % i, 150)
    assert f._fit_n <= T.FIT_CACHE_MAX


def test_fit_wrap_steps_down_then_ellipsizes():
    f = fonts()
    s = "Running ten minutes late, start without me and I will catch up."
    font, lines = f.fit_wrap("small", s, 288, 2)
    assert len(lines) <= 2
    joined = " ".join(lines)
    if joined == s:
        assert font in f.ladders["small"]
    else:
        assert font is f.ladders["small"][-1] and lines[-1].endswith(T.ELLIPSIS)
    for ln in lines:
        assert font.measure(ln) <= 288
    # one line: the remainder is not dropped silently
    font, lines = f.fit_wrap("big", "Bohemian Rhapsody (Remastered 2011)", 288, 1)
    assert len(lines) == 1 and lines[0].endswith(T.ELLIPSIS)
    font, lines = f.fit_wrap("big", "Bicycle Race", 288, 2)
    assert font is f.big and lines == ["Bicycle Race"]


def test_field_caption_fits_beside_the_unit(tmp_path):
    from c706.ui import layouts
    srcs = ("power_avg_nz", "hr_pct_lthr", "power_zone_time", "hr_zone_time", "cadence_avg0",
            "daylight_left", "temp_avg", "distance_lap", "shift_batteries", "time_to_go")
    pages = {"version": 1, "pages": [{"type": "data", "layout": "10",
                                      "fields": [{"src": s} for s in srcs]}]}
    app = H.make_app(tmp_path, pages=pages)
    H.ride(app, 120)
    H.settle(app)
    f = app.fonts
    for c in app.page.cells:
        if c.src is None:
            continue
        sw = f.cap.measure(c.suffix) + 8 if c.suffix else 0
        font, shown, w = f.fit("cap", c.caption, c.w - 2 * 6 - sw)
        assert w <= c.w - 12 - sw
        assert c.y >= layouts.CONTENT_Y
    H.check_golden("textfit_captions", app.hal.display.surface)


# ---------------------------------------------------------------- goldens

LONG = (("power", "c7:06:b1:e0:00:12", "Favero Assioma DUO-Shi 1A2B3C", "connected", 71),
        ("hr", "c7:06:b1:e0:00:11", "Garmin HRM-Pro Plus 4E21AB", "connected", 87),
        ("csc", "c7:06:b1:e0:00:13", "Wahoo RPM Speed and Cadence 2B3C", "lost", None))


def sensors_app(tmp_path):
    from c706.ble import adv
    from c706.sensors import manager as M
    app = H.make_app(tmp_path)
    sm = M.SensorManager(app.tel, str(tmp_path), app.clock, app.profile)
    for kind, addr, name, state, bat in LONG:
        s = M.Sensor("ble", kind, "ble:" + addr)
        s.addr = adv.addr_bytes(addr)
        s.addr_type = 1
        s.default_name = name
        s.state = state
        s.battery = bat
        s.rssi = -60
        s.info = {"manufacturer": name.split()[0], "model": name.split()[1]}
        sm.ble_sensors.append(s)
    sm.scan = lambda on=True: True
    app.sensors = sm
    H.settle(app)
    return app


def one_size(app):
    """The look before fitting: every role's own font only, then an ellipsis."""
    f = app.fonts
    for role in f.ladders:
        f.ladders[role] = f.ladders[role][:1]
    f._fit.clear()
    f._wrap.clear()
    f._fit_n = 0


def shoot(app, name):
    H.settle(app)
    H.check_golden(name, app.hal.display.surface)


@pytest.mark.parametrize("variant", ["before", "after"])
def test_golden_long_sensor_names(tmp_path, variant):
    from c706.ui import sensors_menu as SM
    app = sensors_app(tmp_path)
    if variant == "before":
        one_size(app)
    app.push(SM.sensors_menu(app))
    shoot(app, "textfit_sensors_%s" % variant)
    app.push(SM.DetailMenu(app, "ble:c7:06:b1:e0:00:12"))
    shoot(app, "textfit_detail_%s" % variant)
    if variant == "after":
        # the long title shows more of the name than one size did, left-aligned
        # after the back arrow
        from c706.ui.menu import TITLE_X
        name = "Favero Assioma DUO-Shi 1A2B3C"
        font, shown, _ = app.fonts.fit("title", name, 320 - TITLE_X - 8)
        before = T.fit_text([app.fonts.title], name, 320 - 110)[1]
        assert font is app.fonts.ladders["title"][-1] and len(shown) > len(before) + 4


def test_golden_notification_banner_long(tmp_path):
    app = H.make_app(tmp_path)
    H.ride(app, 60)
    app.notify("Message from the Saturday club ride group",
               "Meeting at the cafe at nine, then the long loop over the hills; "
               "bring lights, it gets dark early.")
    shoot(app, "textfit_banner_long")
