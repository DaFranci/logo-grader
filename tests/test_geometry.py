"""Unit tests that don't need FMSLogo."""

import math

import numpy as np

from logo_grader.compare import compare_fills, compare_raster
from logo_grader.regions import fill_regions
from logo_grader.render import render
from logo_grader.scene import Fill, Scene, Stroke, ellipse_points, parse, wrap_segment


def test_wrap_segment_splits_at_edge():
    pieces = wrap_segment((0, 0), (0, 600))
    assert len(pieces) == 2
    (a0, a1), (b0, b1) = pieces
    assert a1 == (0, 500) and b0 == (0, -500)
    assert math.isclose(b1[1], -400)


def test_arc_starts_behind_turtle_and_runs_clockwise():
    # measured in FMSLogo: ARC 90 100 at heading 0 covers headings 180..270
    pts = ellipse_points(0, 0, 0, 90, 100, 100, 0)
    assert np.allclose(pts[0], (0, -100), atol=1e-9)
    assert np.allclose(pts[-1], (-100, 0), atol=1e-9)


def test_full_circle_is_closed():
    pts = ellipse_points(10, 20, 33, 360, 50, 50, 0)
    assert pts[0] == pts[-1]


def square(x, y, s, color=(0, 0, 0)):
    p = [(x, y), (x + s, y), (x + s, y + s), (x, y + s), (x, y)]
    return [Stroke([a, b], color, 1, "paint") for a, b in zip(p, p[1:])]


def test_fill_region_is_the_enclosing_face():
    sc = Scene(square(0, 0, 100) + [Fill((50, 50), (0, 0, 255), (0, 0, 0), False)])
    reg = fill_regions(sc)
    assert math.isclose(reg[(0, 0, 255)].area, 100 * 100, rel_tol=0.02)


def test_same_colour_line_does_not_block_fill():
    # blue line across a blue-filled square; a later white fill floods the whole square
    sc = Scene(square(0, 0, 100) + [Fill((50, 50), (0, 0, 255), (0, 0, 0), False),
                                     Stroke([(0, 50), (100, 50)], (0, 0, 255), 1, "paint"),
                                     Fill((50, 20), (255, 0, 0), (0, 0, 0), False)])
    reg = fill_regions(sc)
    assert (0, 0, 255) not in reg
    assert math.isclose(reg[(255, 0, 0)].area, 100 * 100, rel_tol=0.02)
    img = render(sc)
    assert tuple(img[500 - 80, 500 + 50]) == (255, 0, 0)   # raster agrees


def test_tiny_gap_does_not_leak():
    s = square(0, 0, 100)
    s[0] = Stroke([(0, 0), (99.9999, 0)], (0, 0, 0), 1, "paint")
    reg = fill_regions(Scene(s + [Fill((50, 50), (0, 0, 255), (0, 0, 0), False)]))
    assert reg[(0, 0, 255)].area < 10500


def test_raster_tolerance():
    a = render(Scene(square(0, 0, 100)))
    b = render(Scene(square(1, 0, 100)))          # shifted by one pixel: OK
    c = render(Scene(square(0, 0, 90)))           # different size: wrong
    assert compare_raster(a, b, (255,) * 3, (255,) * 3)[0].ok
    assert not compare_raster(a, c, (255,) * 3, (255,) * 3)[0].ok


def test_fill_compare():
    r1 = fill_regions(Scene(square(0, 0, 100) + [Fill((5, 5), (0, 0, 255), (0, 0, 0), False)]))
    r2 = fill_regions(Scene(square(0, 0, 100) + [Fill((95, 95), (0, 0, 255), (0, 0, 0), False)]))
    r3 = fill_regions(Scene(square(0, 0, 100) + [Fill((5, 5), (255, 0, 0), (0, 0, 0), False)]))
    assert compare_fills(r1, r2).ok
    assert not compare_fills(r1, r3).ok


def test_parse_event_log():
    sc = parse("S 255 255 255\nM wrap\nC\nL 0 0 0 100 0 100 paint 1 0 0 0\n"
               "E 0 0 0 360 10 10 0 paint 1 255 0 0\nF 0 0 0 0 255 0 0 0 false\nEND\n")
    assert sc.finished
    kinds = [type(op).__name__ for op in sc.ops]
    assert kinds == ["Clear", "Stroke", "Stroke", "Fill"]
