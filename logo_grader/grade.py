"""Task definitions, reference building and grading."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from pathlib import Path

import numpy as np
import yaml
from PIL import Image

from . import fmslogo
from .compare import (FillOptions, OutputOptions, RasterOptions, Verdict, best_shift, compare_fills,
                      compare_labels, compare_output, compare_raster)
from . import svg
from .regions import fill_regions
from .render import render
from .scene import Fill, Scene, parse
from .vector import (LineOptions, agrees_with_raster, compare_lines, compare_outlines, visible,
                     visible_limited)

STARTUP_SLACK = 5.0   # seconds allowed for FMSLogo (and wine) to start
REF_TIMEOUT = 300.0   # references are trusted: let slow official solutions finish
REF_FACTOR = 3.0      # a submission may take this many times the reference's time


@dataclass
class Test:
    index: int
    command: str
    points: float
    ref_command: str | None = None
    group: str | None = None
    expected_output: str | None = None


@dataclass
class Task:
    dir: Path
    id: str
    title: dict
    points: float
    time_limit: float
    solution: Path
    weights: dict
    raster: RasterOptions
    fills: FillOptions | None
    output: OutputOptions
    labels: bool
    tests: list[Test]
    meta: dict = field(default_factory=dict)
    lines: LineOptions | None = field(default_factory=LineOptions)
    translate: bool = True      # accept a correct drawing at another position
    rotate: bool = False        # accept a correct drawing turned by any angle (see rotation.py)
    setup: list[str] = field(default_factory=list)   # helper program texts
    status: str = "curated"
    errors_fail: bool = False   # a Logo error during a test scores 0 (contest system rule)

    @property
    def gradable_tests(self) -> list[Test]:
        return [t for t in self.tests if t.ref_command != "?"]

    @property
    def ref_dir(self) -> Path:
        return self.dir / "ref"


def load_task(path: str | Path) -> Task:
    d = Path(path)
    data = yaml.safe_load((d / "task.yaml").read_text(encoding="utf-8"))
    cmp = data.get("compare", {}) or {}
    fills = cmp.get("fills", True)
    lines = cmp.get("lines", True)
    tests = []
    for i, t in enumerate(data.get("tests") or [], 1):
        exp = t.get("expected_output")
        tests.append(Test(i, str(t["command"]), float(t.get("points") or 0), t.get("ref_command"),
                          None if t.get("group") is None else str(t["group"]),
                          None if exp is None else str(exp)))
    return Task(
        dir=d, id=data["id"], title=data.get("title", {}), points=float(data["points"]),
        time_limit=float(data.get("time_limit", 10)),
        solution=d / data.get("solution", "solution.lgo"),
        weights={"drawing": 1.0, "output": 0.0, **(data.get("weights") or {})},
        raster=RasterOptions(**(cmp.get("raster") or {})),
        fills=None if fills is False else FillOptions(**(fills if isinstance(fills, dict) else {})),
        output=OutputOptions(**(cmp.get("output") or {})),
        labels=bool(cmp.get("labels", True)),
        tests=tests,
        meta={k: v for k, v in data.items() if k in ("source", "procedure", "statement")},
        setup=[_read_source(d / s) for s in data.get("setup") or []],
        status=data.get("status", "curated"),
        lines=None if lines is False else LineOptions(**(lines if isinstance(lines, dict) else {})),
        translate=bool(cmp.get("translate", True)),
        rotate=bool(cmp.get("rotate", False)),
        errors_fail=bool(data.get("errors_fail", False)),
    )


def _read_source(path: Path) -> str:
    data = path.read_bytes()
    for enc in ("utf-8-sig", "cp1250"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            pass
    return data.decode("latin-1")


# ---------------------------------------------------------------- references

def build_refs(task: Task, workers: int = 4) -> list[str]:
    """Run the official solution for every test and store events + output."""
    task.ref_dir.mkdir(exist_ok=True)
    src = _read_source(task.solution)
    problems = []

    def one(t: Test):
        r = fmslogo.run(src, t.ref_command or t.command, setup=task.setup,
                        timeout=max(REF_TIMEOUT, task.time_limit * 10), check_lint=False)
        (task.ref_dir / f"{t.index}.events.txt").write_text(r.events, encoding="utf-8")
        (task.ref_dir / f"{t.index}.output.txt").write_text(r.output, encoding="utf-8")
        (task.ref_dir / f"{t.index}.seconds").write_text(f"{r.seconds:.2f}\n", encoding="utf-8")
        msgs = []
        if not r.finished:
            msgs.append(f"test {t.index}: reference did not finish (timeout={r.timed_out})")
        msgs += [f"test {t.index}: {e}" for e in r.errors]
        if t.expected_output is not None:
            v = compare_output(t.expected_output, r.output, task.output)
            if not v.ok:
                msgs.append(f"test {t.index}: reference output {v.detail['got']!r} "
                            f"!= expected {v.detail['expected']!r}")
        return msgs

    with ThreadPoolExecutor(workers) as ex:
        for msgs in ex.map(one, task.gradable_tests):
            problems += msgs
    return problems


def time_limit(task: Task, t: Test) -> float:
    """Wall-clock limit for a submission on test `t`: the contest limit, or
    REF_FACTOR x the official solution's measured time if that is larger
    (contest limits were set for plain FMSLogo on the organisers' machines)."""
    f = task.ref_dir / f"{t.index}.seconds"
    ref = float(f.read_text()) if f.exists() else 0.0
    return max(task.time_limit + STARTUP_SLACK, REF_FACTOR * ref)


def _ref(task: Task, t: Test) -> tuple[Scene, str]:
    ev = task.ref_dir / f"{t.index}.events.txt"
    if not ev.exists():
        raise FileNotFoundError(f"no reference for {task.id} test {t.index}; run build-refs")
    scene = _ref_scene(str(ev), ev.stat().st_mtime)
    return scene, (task.ref_dir / f"{t.index}.output.txt").read_text(encoding="utf-8")


@lru_cache(maxsize=512)
def _ref_scene(path: str, mtime: float) -> Scene:
    """References don't change between submissions: parse and reduce them once
    (the reduced, visible geometry is the expensive part)."""
    scene = parse(Path(path).read_text(encoding="utf-8"))
    scene._visible = visible_limited(scene)
    return scene


def _visible_of(scene: Scene):
    vis = getattr(scene, "_visible", None)
    return vis if vis is not None else visible_limited(scene)


def _render_of(scene: Scene):
    """Rendering of a (cached) reference scene, computed once."""
    img = getattr(scene, "_img", None)
    if img is None:
        img = render(scene)
        scene._img = img
    return img


def _agrees_of(scene: Scene, vis, img) -> bool:
    flag = getattr(scene, "_agrees", None)
    if flag is None:
        flag = agrees_with_raster(vis, scene, img)
        scene._agrees = flag
    return flag


# ---------------------------------------------------------------- grading

@dataclass
class TestResult:
    index: int
    command: str
    group: str
    points: float
    earned: float
    drawing: dict | None
    output: dict | None
    status: str                # ok | wrong | error | timeout | rejected
    messages: list[str]
    seconds: float
    printed: str = ""          # what the program printed (truncated)
    command_seconds: float | None = None   # the test command alone


PRINTED_MAX = 20000


def picture(scene: Scene) -> Image.Image:
    """The drawing as a picture cropped to what was drawn (for showing to people)."""
    img = render(scene)
    ink = np.any(img != np.array(scene.background, np.uint8), axis=2)
    if not ink.any():
        return Image.fromarray(img[:1, :1])
    ys, xs = np.where(ink)
    pad = 4
    y0, y1 = max(0, ys.min() - pad), min(img.shape[0], ys.max() + pad + 1)
    x0, x1 = max(0, xs.min() - pad), min(img.shape[1], xs.max() + pad + 1)
    return Image.fromarray(img[y0:y1, x0:x1])


def reference_pictures(task: Task, out_dir: Path) -> None:
    """test<i>_ref.png and test<i>_ref.txt (printed output) for every test."""
    out_dir.mkdir(parents=True, exist_ok=True)
    for t in task.gradable_tests:
        ref, ref_out = _ref(task, t)
        picture(ref).save(out_dir / f"test{t.index}_ref.png")
        (out_dir / f"test{t.index}_ref.txt").write_text(ref_out, encoding="utf-8")


IDENTICAL_PX = 3


def compare_scenes(task: Task, ref: Scene, ref_out: str, sub: Scene, sub_out: str,
                   report_dir: Path | None = None, index: int | None = None
                   ) -> tuple[Verdict, Verdict | None]:
    """Drawing verdict = every check passes:
      lines   vector comparison of the visible lines (vector.py)
      fills   filled areas as polygons (regions.py)
      labels  LABEL text and position
      raster  our deterministic rendering compared pixel-wise - a safety net for
              what only shows on screen (fills leaking through real gaps,
              painting-order effects, reverse pen)."""
    ref_img, sub_img = _render_of(ref), render(sub)
    shift = (0, 0)
    if task.translate:
        # a correct picture drawn elsewhere on the screen counts (as contest judges do):
        # move the submission onto the reference before comparing
        sx, sy = best_shift(ref_img, sub_img, ref.background, sub.background)
        if (sx, sy) != (0, 0):
            shift = (sx, sy)
            sub = sub.translated(sx, -sy)          # pixels: y down; turtle steps: y up
            sub_img = render(sub)
    ref_vis, sub_vis = _visible_of(ref), visible_limited(sub)
    # renderings that are pixel-for-pixel the same (up to IDENTICAL_PX stray pixels,
    # the rounding of a single line end) are the same picture, however differently they
    # were drawn; the shape model must not overrule that. Any real offset of a detail,
    # even by one step, changes dozens of pixels.
    identical = (tuple(ref.background) == tuple(sub.background)
                 and int(np.any(ref_img != sub_img, axis=2).sum()) <= IDENTICAL_PX)
    # vector checks only when the shape model reproduces both drawings' fills
    # (it can't follow some exotic FILL tricks); otherwise the pixel check decides
    vector_ok = (not identical and ref_vis.exact and sub_vis.exact
                 and _agrees_of(ref, ref_vis, ref_img)
                 and agrees_with_raster(sub_vis, sub, sub_img))
    parts: dict[str, Verdict] = {}
    line_res = None
    if vector_ok and task.lines is not None:
        line_res = compare_lines(ref_vis, sub_vis, task.lines)
        parts["lines"] = Verdict(line_res.ok, line_res.score, line_res.detail)
    if vector_ok and task.fills is not None:
        areas = compare_fills(ref_vis.regions, sub_vis.regions, task.fills)
        edges = compare_outlines(ref_vis, sub_vis)
        parts["fills"] = Verdict(areas.ok and edges.ok, min(areas.score, edges.score),
                                 {**areas.detail, "edges_ok": edges.ok,
                                  "edges_missing": edges.detail["missing"],
                                  "edges_extra": edges.detail["extra"]})
    if task.labels:
        parts["labels"] = compare_labels(ref, sub)
    raster, diff = compare_raster(ref_img, sub_img, ref.background, sub.background, task.raster)
    parts["raster"] = raster
    ok = all(v.ok for v in parts.values())
    score = min(v.score for v in parts.values())
    drawing = Verdict(ok, score, {k: {"ok": v.ok, "score": round(v.score, 4), **v.detail}
                                  for k, v in parts.items()})
    drawing.detail["mode"] = "vector" if vector_ok else ("identical" if identical else "raster")
    drawing.detail["shift"] = [shift[0], -shift[1]]   # turtle steps the submission was moved
    if report_dir is not None and index is not None:
        report_dir.mkdir(parents=True, exist_ok=True)
        frame = svg.Frame(ref_vis, sub_vis)
        (report_dir / f"test{index}_ref.svg").write_text(svg.drawing(ref_vis, frame), encoding="utf-8")
        (report_dir / f"test{index}_sub.svg").write_text(svg.drawing(sub_vis, frame), encoding="utf-8")
        if line_res is None:
            line_res = compare_lines(ref_vis, sub_vis, task.lines or LineOptions())
        (report_dir / f"test{index}_diff.svg").write_text(
            svg.difference(ref_vis, sub_vis, line_res, frame), encoding="utf-8")
        if not raster.ok:   # e.g. a fill leaking through a gap: only visible in pixels
            Image.fromarray(_crop(diff)).save(report_dir / f"test{index}_raster.png")
    output = compare_output(ref_out, sub_out, task.output) if task.weights["output"] > 0 else None
    return drawing, output


def _try_rotations(task, ref, ref_out, sub, sub_out, report_dir, index, drawing, output):
    """The drawing didn't match as drawn: try it turned by the candidate angles;
    the first that matches counts (its angle is recorded as detail["rotation"])."""
    from .rotation import candidate_angles, centre, rotatable
    if not rotatable(sub) or not rotatable(ref):
        return drawing, output
    cx, cy = centre(sub)
    for phi in candidate_angles(ref, sub):
        turned = sub.rotated(-phi, cx, cy)
        d, o = compare_scenes(task, ref, ref_out, turned, sub_out)
        if d.ok:
            if report_dir is not None:      # pictures of the rotated comparison
                d, o = compare_scenes(task, ref, ref_out, turned, sub_out, report_dir, index)
            d.detail["rotation"] = round(phi, 2)
            return d, o
    return drawing, output


def _crop_box(img: np.ndarray, pad: int = 20) -> tuple[int, int, int, int]:
    ink = np.any(img != 255, axis=2)
    if not ink.any():
        return 450, 550, 450, 550
    ys, xs = np.where(ink)
    return (max(0, ys.min() - pad), ys.max() + pad + 1, max(0, xs.min() - pad), xs.max() + pad + 1)


def _apply(img: np.ndarray, box) -> np.ndarray:
    y0, y1, x0, x1 = box
    return img[y0:y1, x0:x1]


def _crop(img: np.ndarray, pad: int = 20) -> np.ndarray:
    return _apply(img, _crop_box(img, pad))


def grade(task: Task, source: str, report_dir: Path | None = None, workers: int = 4) -> dict:
    problems = fmslogo.lint(source)
    if problems:
        results = [TestResult(t.index, t.command, t.group or str(t.index), t.points, 0.0, None,
                              None, "rejected", problems, 0.0) for t in task.gradable_tests]
        return _summary(task, results)

    def one(t: Test) -> TestResult:
        ref, ref_out = _ref(task, t)
        limit = time_limit(task, t)
        # like the contest system: no CS between loading and the test command, so a
        # drawing made while the file loads (top-level commands, no procedure) stays
        # on screen unless the test command itself starts with CS
        r = fmslogo.run(source, t.command, timeout=limit, setup=task.setup,
                        clear_after_load=False)
        grp = t.group or str(t.index)
        printed = r.output[:PRINTED_MAX]
        if report_dir is not None:     # what the program drew, also when it ran out of time
            report_dir.mkdir(parents=True, exist_ok=True)
            picture(parse(r.events)).save(report_dir / f"test{t.index}_sub.png")
        if r.timed_out:
            return TestResult(t.index, t.command, grp, t.points, 0.0, None, None, "timeout",
                              [f"time limit exceeded ({limit:.0f} s)"], r.seconds, printed)
        sub = parse(r.events)
        drawing, output = compare_scenes(task, ref, ref_out, sub, r.output, report_dir, t.index)
        if not drawing.ok and task.rotate:
            drawing, output = _try_rotations(task, ref, ref_out, sub, r.output, report_dir, t.index,
                                             drawing, output)
        w = task.weights   # relative weights, e.g. {drawing: 1, output: 2}
        earned = t.points * (w["drawing"] * drawing.ok
                             + (w["output"] * output.ok if output else 0.0)) \
            / (w["drawing"] + w["output"])
        earned = round(earned, 2)   # 28.57%/71.43% weights would otherwise give 3.9998
        if task.errors_fail and r.errors:
            earned = 0.0
        status = "ok" if earned >= t.points - 1e-9 else ("error" if r.errors else "wrong")
        return TestResult(t.index, t.command, grp, t.points, earned,
                          {"ok": drawing.ok, "score": round(drawing.score, 4), **drawing.detail},
                          None if output is None else {"ok": output.ok, **output.detail},
                          status, r.errors, round(r.seconds, 2), printed,
                          r.command_seconds)

    with ThreadPoolExecutor(workers) as ex:
        results = list(ex.map(one, task.gradable_tests))
    summary = _summary(task, results)
    if report_dir:
        report_dir.mkdir(parents=True, exist_ok=True)
        (report_dir / "result.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def _summary(task: Task, results: list[TestResult]) -> dict:
    groups: dict[str, float] = {}
    for r in results:
        groups[r.group] = max(groups.get(r.group, 0.0), r.earned)
    return {"task": task.id, "points": task.points, "score": round(sum(groups.values()), 4),
            "tests": [asdict(r) for r in results]}


# ---------------------------------------------------------------- validation

def validate(task: Task, out_dir: Path | None = None) -> list[dict]:
    """Check capture + renderer fidelity: run the official solution with BITSAVE
    and compare FMSLogo's own bitmap against our rendering of the captured events."""
    src = _read_source(task.solution)
    rows = []
    for t in task.gradable_tests:
        r = fmslogo.run(src, t.ref_command or t.command, bitmap=True, check_lint=False,
                        setup=task.setup,
                        timeout=task.time_limit + STARTUP_SLACK)
        sc = parse(r.events)
        ours = render(sc)
        fms = np.array(Image.open(r.bitmap).convert("RGB")) if r.bitmap else None
        row = {"test": t.index, "finished": r.finished, "errors": r.errors}
        if fms is not None:
            # B3 check: vector fill regions vs the fill-coloured pixels FMSLogo drew
            # (ignoring pixels within 2 px of any line, where the two legitimately differ)
            regions = fill_regions(sc)
            if regions:
                from scipy import ndimage
                from .regions import rasterize
                strokes = render(Scene([op for op in sc.ops if not isinstance(op, Fill)],
                                       sc.background))
                near_line = ndimage.binary_dilation(
                    np.any(strokes != np.array(sc.background, np.uint8), axis=2), iterations=2)
                ious = {}
                for c, g in regions.items():
                    a = rasterize(g) & ~near_line
                    b = np.all(fms == np.array(c, np.uint8), axis=2) & ~near_line
                    ious["%d,%d,%d" % c] = round(float((a & b).sum() / max(1, (a | b).sum())), 4)
                row["fill_iou"] = ious
            exact = int(np.any(ours != fms, axis=2).sum())
            v, diff = compare_raster(fms, ours, sc.background, sc.background, task.raster)
            row.update(pixels_differing=exact, ink=v.detail["ink_ref"],
                       tolerant_ok=v.ok, missing=v.detail["missing"], extra=v.detail["extra"])
            if out_dir:
                out_dir.mkdir(parents=True, exist_ok=True)
                Image.fromarray(_crop(diff)).save(out_dir / f"{task.id}_test{t.index}.png")
            r.bitmap.unlink(missing_ok=True)
        rows.append(row)
    return rows
