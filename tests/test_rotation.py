"""Rotated solutions: angle detection (no FMSLogo needed) and end-to-end grading."""

import math
import re
import shutil
from pathlib import Path

import pytest

from logo_grader import fmslogo
from logo_grader.grade import grade, load_task
from logo_grader.rotation import candidate_angles, centre, rotatable
from logo_grader.scene import Block, Scene, Stroke

TASKS = Path(__file__).parent / "tasks"


def turtle_scene(moves, heading=0.0):
    """A scene from turtle moves [(forward, right turn), ...] starting at 0,0."""
    x = y = 0.0
    pts = [(x, y)]
    h = heading
    for fd, rt in moves:
        x += fd * math.sin(math.radians(h))
        y += fd * math.cos(math.radians(h))
        pts.append((x, y))
        h += rt
    return Scene([Stroke(pts, (0, 0, 0), 1, "paint")])


HOUSE = [(100, 90), (100, 90), (100, 30), (100, 120), (100, 120), (100, 90)]
FLAG = [(120, 90), (40, 135), (56.57, 135), (40, 0)]


@pytest.mark.parametrize("moves", [HOUSE, FLAG])
@pytest.mark.parametrize("angle", [37.5, 90, 151.25, 200, 313])
def test_detects_the_rotation_angle(moves, angle):
    ref = turtle_scene(moves)
    sub = turtle_scene(moves, heading=-angle)     # turtle turned left = drawing turned counter-clockwise
    cands = candidate_angles(ref, sub)
    assert any(abs((c - angle + 180) % 360 - 180) < 0.1 for c in cands), cands


def test_rotating_back_gives_the_reference():
    ref = turtle_scene(HOUSE)
    sub = turtle_scene(HOUSE, heading=-63.0)
    back = sub.rotated(-63.0, 0, 0)
    for (ax, ay), (bx, by) in zip(ref.ops[0].points, back.ops[0].points):
        assert abs(ax - bx) < 1e-6 and abs(ay - by) < 1e-6


def test_not_rotatable():
    assert not rotatable(Scene([Block((0, 0), 10, 10, (255, 0, 0))]))
    assert not rotatable(Scene([Stroke([(0, 0), (499.5, 0)], (0, 0, 0), 1, "paint")]))
    assert rotatable(turtle_scene(HOUSE))
    assert centre(Scene([Stroke([(0, 0), (10, 20)], (0, 0, 0), 1, "paint")])) == (5, 10)


# ------------------------------------------------------------------ end to end (FMSLogo)

exe = fmslogo.default_command()[0]
needs_fmslogo = pytest.mark.skipif(not (Path(exe).exists() or shutil.which(exe)), reason="FMSLogo not available")


def turned(source: str, proc: str, angle: float) -> str:
    """The official solution with an extra turn at the start of `proc`."""
    return re.sub(rf"(?im)^(to {proc}\b[^\n]*\n)", rf"\1rt {angle}\n", source, count=1)


def mirrored(source: str) -> str:
    return re.sub(r"(?i)\b(rt|lt)\b", lambda m: {"rt": "lt", "lt": "rt"}[m.group(1).lower()], source)


@needs_fmslogo
@pytest.mark.parametrize("name,proc,angle", [("vatra", "vatra", 37), ("voda", "voda", 120),
                                             ("drvo", "drvo", 253.5)])
def test_rotated_solution_counts_only_when_allowed(name, proc, angle):
    task = load_task(TASKS / name)
    src = turned(task.solution.read_text(encoding="utf-8"), proc, angle)
    assert grade(task, src)["score"] < task.points            # strict as before
    task.rotate = True
    res = grade(task, src)
    assert res["score"] == task.points
    ccw = (-angle) % 360            # RT turns the drawing clockwise; rotations are counter-clockwise
    assert any(abs(((t["drawing"] or {}).get("rotation", 0) - ccw + 180) % 360 - 180) < 0.5
               for t in res["tests"] if (t["drawing"] or {}).get("rotation") is not None)


@needs_fmslogo
@pytest.mark.parametrize("name", ["voda", "zemlja"])     # not mirror-symmetric (vatra and drvo are)
def test_mirrored_solution_does_not_count(name):
    task = load_task(TASKS / name)
    task.rotate = True
    src = mirrored(task.solution.read_text(encoding="utf-8"))
    assert grade(task, src)["score"] < task.points
