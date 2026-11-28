"""Vector comparison: visibility rules and line matching (no FMSLogo needed)."""

import math

from logo_grader.compare import compare_fills
from logo_grader.scene import Background, Block, Clear, Fill, Scene, Stroke, ellipse_points
from logo_grader.vector import compare_lines, visible
from logo_grader import svg

BLACK, BLUE, RED, WHITE = (0, 0, 0), (0, 0, 255), (255, 0, 0), (255, 255, 255)


def seg(a, b, color=BLACK, mode="paint"):
    return Stroke([a, b], color, 1, mode)


def square(x, y, s, color=BLACK):
    p = [(x, y), (x + s, y), (x + s, y + s), (x, y + s), (x, y)]
    return [seg(a, b, color) for a, b in zip(p, p[1:])]


def circle(cx, cy, r, color=BLACK):
    return Stroke(ellipse_points(cx, cy, 0, 360, r, r, 0), color, 1, "paint")


def same(a, b) -> bool:
    va, vb = visible(a), visible(b)
    return compare_lines(va, vb).ok and compare_fills(va.regions, vb.regions).ok


# ---------------------------------------------------------------- visibility rules

def test_plain_lines_are_kept():
    v = visible(Scene(square(0, 0, 100)))
    assert math.isclose(v.lines[BLACK].length, 400, rel_tol=1e-6)
    assert not v.regions


def test_line_in_own_coloured_area_is_invisible():
    # blue square filled blue: its outline and a blue line across it vanish
    ops = square(0, 0, 100, BLUE) + [Fill((50, 50), BLUE, BLUE, False),
                                      seg((0, 50), (100, 50), BLUE)]
    v = visible(Scene(ops))
    assert BLUE not in v.lines and math.isclose(v.regions[BLUE].area, 1e4, rel_tol=0.02)


def test_line_of_other_colour_on_area_stays():
    ops = square(0, 0, 100, BLUE) + [Fill((50, 50), BLUE, BLUE, False),
                                      seg((0, 50), (100, 50), RED)]
    v = visible(Scene(ops))
    assert math.isclose(v.lines[RED].length, 100, rel_tol=0.05)


def test_background_coloured_line_only_counts_on_colour():
    ops = [seg((-200, -200), (-100, -200), WHITE)]          # white on white: invisible
    ops += square(0, 0, 100, BLUE) + [Fill((50, 50), BLUE, BLUE, False),
                                      seg((10, 50), (90, 50), WHITE)]   # white on blue: visible
    v = visible(Scene(ops))
    assert math.isclose(v.lines[WHITE].length, 80, rel_tol=0.05)


def test_fill_over_fill_equals_direct_result():
    # disc blue, then white inside a smaller circle  ==  ring filled blue directly
    a = Scene([circle(0, 0, 100, BLUE), Fill((0, 0), BLUE, BLUE, False),
               circle(0, 0, 40, WHITE), Fill((0, 0), WHITE, WHITE, False)])
    b = Scene([circle(0, 0, 100, BLUE), circle(0, 0, 40, BLUE), Fill((0, 70), BLUE, BLUE, False)])
    assert same(a, b)


def test_later_fill_hides_lines_under_it_of_flooded_colour():
    # black line inside a square, square later filled red: the fill floods
    # around the line (FMSLogo stops at it), so the line stays visible
    ops = square(0, 0, 100) + [seg((20, 20), (80, 80)), Fill((80, 20), RED, BLACK, False)]
    v = visible(Scene(ops))
    assert v.lines[BLACK].length > 400


def test_clear_and_setsc_reset_everything():
    v = visible(Scene(square(0, 0, 100) + [Clear()] + square(0, 0, 50)))
    assert math.isclose(v.lines[BLACK].length, 200, rel_tol=1e-6)
    v = visible(Scene(square(0, 0, 100) + [Background((0, 0, 255))]))
    assert not v.lines and v.background == (0, 0, 255)


def test_erase_cuts_lines():
    v = visible(Scene([seg((0, 0), (100, 0)), seg((40, 0), (60, 0), BLACK, "erase")]))
    assert v.lines[BLACK].length < 85


def test_bitblock_is_an_area():
    v = visible(Scene([Block((0, 0), 30, 20, RED)]))
    assert math.isclose(v.regions[RED].area, 600, rel_tol=0.01)


# ---------------------------------------------------------------- line comparison

def test_identical_and_reordered_drawings_match():
    a = Scene(square(0, 0, 100))
    b = Scene(list(reversed([seg(s.points[1], s.points[0]) for s in square(0, 0, 100)])))
    assert compare_lines(visible(a), visible(b)).ok


def test_one_step_off_is_caught():
    assert not compare_lines(visible(Scene(square(0, 0, 80))), visible(Scene(square(0, 0, 79)))).ok


def test_missing_short_segment_is_caught():
    a = Scene(square(0, 0, 100) + [seg((0, 0), (0, -5))])
    assert not compare_lines(visible(a), visible(Scene(square(0, 0, 100)))).ok


def test_circle_vs_polygon_circle():
    poly = []
    x, y, h = 0.0, -100.0, 90.0           # 360 steps of 2*pi*100/360 turning left
    step = 2 * math.pi * 100 / 360
    for _ in range(360):
        nx, ny = x + step * math.sin(math.radians(h)), y + step * math.cos(math.radians(h))
        poly.append(seg((x, y), (nx, ny)))
        x, y, h = nx, ny, h - 1
    assert compare_lines(visible(Scene([circle(0, 0, 100)])), visible(Scene(poly))).ok


def test_wrong_colour_is_caught():
    assert not compare_lines(visible(Scene(square(0, 0, 100))),
                             visible(Scene(square(0, 0, 100, RED)))).ok


def test_svg_output():
    v = visible(Scene(square(0, 0, 100, BLUE) + [Fill((50, 50), BLUE, BLUE, False)] + [seg((0, 0), (100, 100), RED)]))
    f = svg.Frame(v)
    out = svg.drawing(v, f)
    assert out.startswith("<svg") and "#0000ff" in out and "#ff0000" in out
    diff = svg.difference(v, v, compare_lines(v, v), f)
    assert svg.MISSING not in diff and svg.EXTRA not in diff
