# SPDX-License-Identifier: GPL-3.0-or-later
"""First-run setup (UX review M6, decision 26).

Shown once, on the first boot with storage (settings.json `setup_done` false;
the simulator and test boards default it to true). A list of the values that
drive zones, calories, the clock and FIT times: units, time zone (by hand in
15-minute steps, or estimated from the GNSS position), max and resting heart
rate, FTP, and the sensor search. Every row is optional: A, B or "Done"
leaves, and whatever was not set keeps its default. The same screen is in
Menu > Rider profile > "First-run setup".
"""

from c706.ui.menu import ACTION, CHOICE, INFO, NUMBER, SUB, Item, ListMenu
from c706.ui import settings as S


def tz_from_lon(lon):
    """Time zone offset in minutes estimated from a longitude (15 degrees per
    hour, whole hours). Political zones differ, so it is only a starting point."""
    h = int(lon / 15.0 + (0.5 if lon >= 0 else -0.5))
    if h < -12:
        h = -12
    if h > 14:
        h = 14
    return h * 60


def setup_menu(app):
    pr = app.profile

    def num(label, key, lo, hi, step, fmt, big):
        return Item(label, NUMBER, get=lambda: getattr(pr, key),
                    put=lambda v: S._set_profile(app, key, v),
                    lo=lo, hi=hi, step=step, fmt=fmt, big_step=big)

    def tz_auto(a):
        lon = a.tel.get("lon")
        if lon is None or a.tel.get("lat") is None:
            a.notify("No GNSS position yet", "Set the time zone by hand", timeout_ms=3000)
            return
        S._set_profile(a, "tz_min", tz_from_lon(lon))

    def tz_auto_value():
        return "" if app.tel.get("lon") is not None else "needs a fix"

    def done(a):
        a.pop()

    def items():
        return [
            Item("Skipped rows keep defaults", INFO),
            Item("Units", CHOICE, get=lambda: pr.units,
                 put=lambda v: S._set_profile(app, "units", v),
                 options=[("metric", "Metric"), ("imperial", "Imperial")]),
            Item("Time zone", NUMBER, get=lambda: pr.tz_min,
                 put=lambda v: S._set_profile(app, "tz_min", int(v)),
                 lo=-720, hi=840, step=15, fmt=S._tz_fmt, big_step=60),
            Item("Time zone from GNSS", ACTION, action=tz_auto, value=tz_auto_value),
            num("Max heart rate", "max_hr", 100, 230, 1, lambda v: "%d bpm" % v, 5),
            num("Resting heart rate", "resting_hr", 30, 120, 1, lambda v: "%d bpm" % v, 5),
            num("FTP", "ftp", 50, 600, 5, lambda v: "%d W" % v, 25),
            Item("Sensors", SUB, action=S.sensors_menu),
            Item("Done", ACTION, action=done),
        ]

    return ListMenu(app, "Set up", items)
