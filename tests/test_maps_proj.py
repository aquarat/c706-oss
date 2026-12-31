# SPDX-License-Identifier: GPL-3.0-or-later
"""Projection helpers (c706.maps.proj) and overlay paths (c706.maps.overlay)."""

import math
import os
import struct
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from c706.maps import overlay, proj  # noqa: E402


def _ref(lat, lon):
    x = (lon + 180.0) / 360.0 * proj.WORLD
    s = math.sin(math.radians(lat))
    y = (0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * proj.WORLD
    return x, y


def _f32(v):
    return struct.unpack("<f", struct.pack("<f", v))[0]


@pytest.mark.parametrize("lat", [-75.3, -33.9, -0.49, 0.0, 0.5, 12.25, 51.4545, 52.6705,
                                 60.17, 69.65, 74.9])
@pytest.mark.parametrize("lon", [-179.9, -2.5879, -0.727, 0.0, 4.9, 151.2, 179.4])
def test_world_matches_double_reference(lat, lon):
    x, y = proj.world(lat, lon)
    rx, ry = _ref(lat, lon)
    assert abs(x - rx) <= 1.0
    assert abs(y - ry) <= 1.5          # < 0.12 m at the equator


def test_world_with_float32_inputs_stays_close():
    # The esp32 port uses 32-bit floats; the integer/series split keeps the
    # projection itself exact to about a unit for the (already rounded) input.
    for lat, lon in [(51.4545, -2.5879), (52.6705, -0.727), (-33.8688, 151.2093)]:
        la = _f32(lat)
        lo = _f32(lon)
        x, y = proj.world(la, lo)
        rx, ry = _ref(la, lo)
        assert abs(x - rx) <= 1.0 and abs(y - ry) <= 1.5


def test_round_trip_and_tiles():
    for lat, lon in [(51.4545, -2.5879), (0.0, 0.0), (-45.0, 170.0)]:
        x, y = proj.world(lat, lon)
        la, lo = proj.latlon(x, y)
        assert la == pytest.approx(lat, abs=1e-6)
        assert lo == pytest.approx(lon, abs=1e-6)
    x, y = proj.world(51.4545, -2.5879)
    rx, ry = _ref(51.4545, -2.5879)
    assert proj.tile_of(x, y, 15) == (int(rx) >> 14, int(ry) >> 14) == (16148, 10903)
    assert proj.scale(21) == 1.0 and proj.scale(15) == 1.0 / 64


def test_meters_per_pixel():
    assert proj.meters_per_pixel(0.0, 0) == pytest.approx(156543.03, rel=1e-6)
    assert proj.meters_per_pixel(60.0, 15) == pytest.approx(156543.03 / 2 ** 15 / 2, rel=1e-6)


def test_path_thinning_and_ranges():
    pts = [(52.0 + i * 1e-5, -0.7 + i * 1e-5) for i in range(1000)]
    p = overlay.Path(pts)
    assert len(p) == 1000
    t15 = p.thinned(15)
    t10 = p.thinned(10)
    assert 2 <= len(t10.pts) // 2 < len(t15.pts) // 2 <= 1000
    # chunk boxes cover their points
    n = len(t15.pts) // 2
    for i in range(n):
        c = min(i // overlay.CHUNK, len(t15.boxes) // 4 - 1)
        b = t15.boxes[4 * c:4 * c + 4]
        x, y = t15.pts[2 * i], t15.pts[2 * i + 1]
        if i % overlay.CHUNK == 0 and i:
            pb = t15.boxes[4 * (c - 1):4 * c]
            assert pb[0] <= x <= pb[2] and pb[1] <= y <= pb[3]
        assert b[0] <= x <= b[2] and b[1] <= y <= b[3]
    # whole-world box: one range over every point
    t, rng = p.ranges(15, 0, 0, proj.WORLD, proj.WORLD)
    assert rng == [(0, n)]
    # a box around the start only: a prefix
    x0, y0 = t15.pts[0], t15.pts[1]
    t, rng = p.ranges(15, x0 - 10, y0 - 10, x0 + 10, y0 + 10)
    assert rng and rng[0][0] == 0 and rng[0][1] < n
    # nowhere near
    assert p.ranges(15, 0, 0, 10, 10)[1] == []


def test_path_append_updates_cached_zooms():
    p = overlay.Path()
    p.append(52.0, -0.7)
    p.append(52.0001, -0.7)
    t = p.thinned(16)
    before = len(t.pts)
    for i in range(2, 200):
        p.append(52.0 + i * 1e-4, -0.7)
    assert len(p.thinned(16).pts) > before
    fresh = overlay.Path([(52.0 + i * 1e-4 if i > 1 else 52.0 + i * 1e-4, -0.7)
                          for i in range(200)])
    assert len(fresh.thinned(16).pts) == len(p.thinned(16).pts)
