"""End-to-end tests: grade sample submissions in real FMSLogo.
Skipped when FMSLogo isn't available (set FMSLOGO_CMD, e.g. "wine .../fmslogo.exe")."""

import os
import shutil
from pathlib import Path

import pytest

from logo_grader import fmslogo
from logo_grader.grade import grade, load_task

ROUND = Path(__file__).parent / "tasks"   # copies of HLL 2026/27 round 1 tasks
SUBS = Path(__file__).parent / "submissions"

exe = fmslogo.default_command()[0]
pytestmark = pytest.mark.skipif(not (Path(exe).exists() or shutil.which(exe)),
                                reason="FMSLogo not available")


def score(task, file):
    t = load_task(ROUND / task)
    src = (SUBS / file).read_text(encoding="utf-8") if not file.startswith("@") \
        else t.solution.read_text(encoding="utf-8")
    return grade(t, src)["score"], t.points


@pytest.mark.parametrize("task", ["zemlja", "drvo", "voda", "vatra", "zrak", "svjetlo"])
def test_official_solution_gets_full_marks(task):
    got, full = score(task, "@solution")
    assert got == full


@pytest.mark.parametrize("task,file,expected", [
    ("vatra", "vatra_alt.lgo", 80),        # different construction, same picture
    ("vatra", "vatra_wrong.lgo", 0),
    ("voda", "voda_alt.lgo", 50),          # different lines/fills, same picture
    ("voda", "voda_nofill.lgo", 0),
    ("zemlja", "zemlja_front.lgo", 10),    # partial-credit alternative
    ("svjetlo", "svjetlo_drawonly.lgo", 56),
    ("zrak", "zrak_cheat.lgo", 0),
])
def test_submissions(task, file, expected):
    got, _ = score(task, file)
    assert got == pytest.approx(expected)


def test_timeout():
    t = load_task(ROUND / "zrak")
    t.tests = t.tests[:1]
    t.time_limit = 1
    res = grade(t, (SUBS / "zrak_loop.lgo").read_text(encoding="utf-8"))
    assert res["tests"][0]["status"] == "timeout"


def test_redefining_primitive_is_reported():
    r = fmslogo.run("to fd :x\nend\nto t\nfd 10\nend\n", "t")
    assert any("redefines primitive fd" in e for e in r.errors)
