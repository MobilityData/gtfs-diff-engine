"""Tests for drawing lines: simplifying, encoding and far sections."""

from __future__ import annotations

from gtfs_diff.geometry import densify, encode_polyline, far_sections, simplify
from tests.helpers import decode_polyline

# About 1.1 m of latitude.
M = 0.00001


def test_encode_polyline_matches_googles_example():
    points = [(-120.2, 38.5), (-120.95, 40.7), (-126.453, 43.252)]
    assert encode_polyline(points) == "_p~iF~ps|U_ulLnnqC_mqNvxq`@"
    assert decode_polyline(encode_polyline(points)) == points


def test_simplify_keeps_what_moves_the_line_more_than_the_tolerance():
    line = [(-73.5, 45.5 + i * 100 * M) for i in range(10)]
    assert simplify(line, 4) == [line[0], line[-1]]
    a, c = (-73.5, 45.5), (-73.5, 45.502)
    assert simplify([a, (-73.5 + 10 * M, 45.501), c], 4) == [
        a,
        (-73.5 + 10 * M, 45.501),  # about 8 m off
        c,
    ]
    assert simplify([a, (-73.5 + 2 * M, 45.501), c], 4) == [a, c]  # about 1.6 m


def test_simplify_keeps_a_closed_loop():
    loop = [(-73.5, 45.5), (-73.49, 45.5), (-73.49, 45.51), (-73.5, 45.5)]
    assert simplify(loop, 4) == loop


def test_densify_cuts_long_segments():
    line = [(-73.5, 45.5), (-73.5, 45.5 + 1000 * M)]  # about 1.1 km
    points = densify(line, 20)
    assert points[0] == line[0] and points[-1] == line[-1]
    assert len(points) == 57  # 1,113 m in 56 parts


def test_far_sections_are_the_detour_only():
    """A 20 km straight line, and the same line with a 230 m detour."""
    base = [(-73.5, 45.5 + i * 1000 * M) for i in range(19)]
    new = list(base)
    for i in (8, 9, 10):
        new[i] = (-73.5 + 3000 * M, new[i][1])  # about 230 m east

    (added,) = far_sections(new, base, 50, 20)
    (removed,) = far_sections(base, new, 50, 20)

    # They start and end on the shared line, just before and after the detour.
    assert base[7][1] < added[0][1] < base[8][1]
    assert base[10][1] < added[-1][1] < base[11][1]
    assert base[7][1] < removed[0][1] < base[8][1]
    assert base[10][1] < removed[-1][1] < base[11][1]
    assert all(abs(p[0] - -73.5) < 1e-9 for p in removed)


def test_far_sections_of_lines_within_the_gap():
    base = [(-73.5, 45.5 + i * 1000 * M) for i in range(5)]
    near = [(lon + 40 * M, lat) for lon, lat in base]  # about 31 m east
    assert far_sections(near, base, 50, 20) == []
