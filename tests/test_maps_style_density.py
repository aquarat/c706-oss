# SPDX-License-Identifier: GPL-3.0-or-later
"""Overview density (decision 261230-090000-113): residential streets, tracks
and streams are not drawn at zoom 13 and below, cycleways only from 13."""

import os
import struct
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from c706.maps import style  # noqa: E402

HIDDEN_AT_13 = ("minor", "track", "stream", "path", "service", "building")
SHOWN_AT_13 = ("motorway", "trunk", "primary", "secondary", "tertiary", "cycleway",
               "railway", "river", "water", "wood", "green")


def _widths(zoom):
    names = sorted(style.SHAPES)
    t = style.table(names, zoom)
    return dict((n, struct.unpack_from("<HHBBBB", t, 8 * i)[2]) for i, n in enumerate(names))


def test_zoom_13_hides_the_fine_network():
    w = _widths(13)
    for n in HIDDEN_AT_13:
        assert w[n] == 0, n
    for n in SHOWN_AT_13:
        assert w[n] > 0, n


def test_zoom_14_draws_streets_tracks_and_streams():
    w = _widths(14)
    for n in ("minor", "track", "stream", "cycleway", "path"):
        assert w[n] > 0, n


def test_zoom_12_has_no_cycleways():
    w = _widths(12)
    assert w["cycleway"] == 0
    assert w["minor"] == 0
    assert w["tertiary"] > 0


def test_cycleways_thin_at_13():
    assert _widths(13)["cycleway"] < _widths(14)["cycleway"]
