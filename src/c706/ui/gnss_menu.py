# SPDX-License-Identifier: GPL-3.0-or-later
"""Menu > GNSS: the constellations the receiver searches (decision
261231-197, docs/design/gnss-page.md).

  Satellites                the GNSS page's drawing as a screen
                            (pages.gnss.SatellitesScreen, decision
                            270101-105700-202)
  GPS                       always on
  GLONASS, Galileo,         switches (settings gnss_glonass, gnss_galileo,
  BeiDou, QZSS              gnss_beidou, gnss_qzss; saved like every setting)
  Receiver                  what the receiver did with the last change: set
                            and read back, refused (its result code), no
                            answer; under it the systems it reports
  GLONASS needs ...         which sets the receiver takes, in short
  Default                   GPS, Galileo, BeiDou (decision 261231-200)
  Fewer systems             the trade-off in one line

The receiver takes only some sets (G.SEARCH_SETS; on the C706 GLONASS only
with Galileo and BeiDou, and GPS never alone), so a switch moves the settings
to the nearest set it takes (resolve()): GLONASS on also turns Galileo and
BeiDou on, Galileo or BeiDou off also turns GLONASS off, and the last of
Galileo and BeiDou cannot be turned off (its switch is greyed). A settings
file with another set is sent as it is and shown as refused when it is.

A change goes to the receiver at once (App.set_setting ->
App.apply_gnss_systems -> Gnss.request_systems; run() sends it within a
second) and again at every boot when the receiver reports another set. A set
the receiver refuses is kept in the settings and shown as refused; the
receiver keeps the set it had. The list refreshes once a second while the
state changes.
"""

from c706 import config
from c706.devices import gnss as G
from c706.ui.menu import INFO, SUB, TOGGLE, Item
from c706.ui.sensors_menu import _Refreshing, _two

SWITCHES = (("GLONASS", "gnss_glonass"), ("Galileo", "gnss_galileo"),
            ("BeiDou", "gnss_beidou"), ("QZSS", "gnss_qzss"))
SYS_OF = {"gnss_glonass": G.SYS_GLONASS, "gnss_galileo": G.SYS_GALILEO,
          "gnss_beidou": G.SYS_BEIDOU, "gnss_qzss": G.SYS_QZSS}

STATE_TEXT = {
    None: "Not sent yet",
    "pending": "Setting",
    "ok": "Set and read back",
    "refused": "Refused this set",
    "no answer": "No answer",
    "mismatch": "Reports another set",
    "unchecked": "Set, not read back",
}

HELP = "Slower fix, little power saved"
# the settings' default set (config.SETTINGS_DEFAULTS, decision 261231-200)
DEFAULT_TEXT = "GPS, Galileo, BeiDou"


def _bits(m):
    n = 0
    while m:
        n += m & 1
        m >>= 1
    return n


def resolve(mask, sys, on, sets=None):
    """The mask after switching `sys` on or off: the flipped mask when the
    receiver takes it, else the accepted set nearest to it that keeps the
    switch as asked (fewest systems added when turning on, most kept when
    turning off); None when there is none. GPS is always in the result."""
    sets = G.SEARCH_SETS if sets is None else sets
    bit = 1 << sys
    gps = 1 << G.SYS_GPS
    want = ((mask | bit) if on else (mask & ~bit)) | gps
    best = None
    for m in sets:
        if not m & gps or bool(m & bit) != bool(on):
            continue
        if on:
            ok = m & want == want
            score = _bits(m)
        else:
            ok = m & ~want == 0
            score = -_bits(m)
        if ok and (best is None or score < best[0]):
            best = (score, m)
    return None if best is None else best[1]


def state_text(g):
    """Headline of the receiver row."""
    if g is None:
        return "No GNSS receiver"
    t = STATE_TEXT.get(g.systems_state, str(g.systems_state))
    if g.systems_state == "refused" and g.systems_result is not None:
        t += " (result %d)" % g.systems_result
    return t


def in_use_text(g):
    if g is None or g.systems is None:
        return "In use: not reported"
    return "In use: " + G.systems_text(g.systems, ", ")


def sets_text():
    """The sets with GPS the receiver takes, QZSS left out (any set may have
    it), GPS left out of the names (always on): "all, Galileo+BeiDou, ..."."""
    out = []
    q = 1 << G.SYS_QZSS
    for m in G.SEARCH_SETS:
        if not m & (1 << G.SYS_GPS) or m & q:
            continue
        out.append("all" if m | q == G.SEARCH_ALL else
                   G.systems_text(m & ~(1 << G.SYS_GPS), "+"))
    return ", ".join(out)


class GnssMenu(_Refreshing):
    def __init__(self, app):
        _Refreshing.__init__(self, app, "GNSS", self._items)

    def _switch(self, sys, on):
        app = self.app
        m = resolve(config.gnss_mask(app.settings.get), sys, bool(on))
        if m is not None:
            app.set_gnss_systems(m)
        self.refresh()

    def signature(self):
        g = getattr(self.app, "gnss", None)
        if g is None:
            return None
        return (g.systems_state, g.systems, g.systems_result)

    def _items(self):
        app = self.app
        s = app.settings
        g = getattr(app, "gnss", None)
        out = [Item("Satellites", SUB, action=_satellites, sep=True),
               Item("GPS", INFO, value=lambda: "Always on")]
        mask = config.gnss_mask(s.get)
        for label, key in SWITCHES:
            sys = SYS_OF[key]
            other = resolve(mask, sys, not (mask & (1 << sys)))
            out.append(Item(label, TOGGLE, get=(lambda k=key: bool(s.get(k))),
                            put=(lambda v, y=sys: self._switch(y, v)),
                            enabled=other is not None))
        out.append(_two("Receiver: " + state_text(g), INFO, None, lambda: in_use_text(g)))
        out.append(_two("GLONASS needs Galileo", INFO, None,
                        lambda: "and BeiDou; GPS needs one of them"))
        out.append(_two("Default", INFO, None, lambda: DEFAULT_TEXT))
        out.append(_two("Fewer systems", INFO, None, lambda: HELP))
        return out


def _satellites(app):
    from c706.ui.pages.gnss import SatellitesScreen
    return SatellitesScreen(app)


def gnss_menu(app):
    return GnssMenu(app)
