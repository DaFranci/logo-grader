"""Comparators: B4 (raster of our own rendering), B3 (fill regions), output text."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy import ndimage

from .scene import Label, Scene


@dataclass
class RasterOptions:
    radius: int = 2            # a pixel matches if the other image has the same colour within this distance
    abs_tol: int = 6           # allowed unmatched pixels ...
    rel_tol: float = 0.002     # ... or this fraction of all ink, whichever is larger


@dataclass
class FillOptions:
    # Area check for gross errors (missing fill, wrong colour, leak); exact edge
    # positions are checked separately, like lines (vector.compare_outlines).
    distance: float = 1.5      # boundary tolerance in turtle steps
    abs_tol: float = 15.0      # allowed unmatched area (square steps) ...
    rel_tol: float = 0.001     # ... or this fraction of the total filled area


@dataclass
class OutputOptions:
    case_sensitive: bool = False
    ignore_brackets: bool = False


@dataclass
class Verdict:
    ok: bool
    score: float               # 1.0 = identical, 0.0 = nothing in common
    detail: dict = field(default_factory=dict)


def _disk(r: int):
    yy, xx = np.mgrid[-r:r + 1, -r:r + 1]
    return xx * xx + yy * yy <= r * r


def compare_raster(ref: np.ndarray, stu: np.ndarray, bg_ref, bg_stu,
                   opt: RasterOptions = RasterOptions()) -> tuple[Verdict, np.ndarray]:
    """Per-colour comparison with a distance tolerance. Returns the verdict and
    a diff image (grey = matched, red = missing from submission, blue = extra)."""
    bg_r, bg_s = np.array(bg_ref, np.uint8), np.array(bg_stu, np.uint8)
    ink_r = ~np.all(ref == bg_r, axis=2)
    ink_s = ~np.all(stu == bg_s, axis=2)
    colors = set(map(tuple, ref[ink_r])) | set(map(tuple, stu[ink_s]))
    st = _disk(opt.radius)
    missing = np.zeros(ink_r.shape, bool)
    extra = np.zeros(ink_r.shape, bool)
    per_color = {}
    for c in colors:
        a = ink_r & np.all(ref == c, axis=2)
        b = ink_s & np.all(stu == c, axis=2)
        m = a & ~ndimage.binary_dilation(b, st)
        e = b & ~ndimage.binary_dilation(a, st)
        missing |= m
        extra |= e
        if m.any() or e.any():
            per_color["%d,%d,%d" % c] = {"missing": int(m.sum()), "extra": int(e.sum())}
    total = int(ink_r.sum() + ink_s.sum())
    bad = int(missing.sum() + extra.sum())
    if tuple(bg_r) != tuple(bg_s):
        bad += 10 ** 6
    allowed = max(opt.abs_tol, opt.rel_tol * total)
    score = 1.0 if total == 0 else max(0.0, 1 - bad / total)
    diff = np.full(ref.shape, 255, np.uint8)
    diff[ink_r | ink_s] = (205, 205, 205)
    diff[missing] = (220, 30, 30)
    diff[extra] = (30, 80, 230)
    return Verdict(bad <= allowed, score, {
        "ink_ref": int(ink_r.sum()), "ink_sub": int(ink_s.sum()),
        "missing": int(missing.sum()), "extra": int(extra.sum()),
        "allowed": allowed, "colors": per_color}), diff


def best_shift(ref: np.ndarray, stu: np.ndarray, bg_ref, bg_stu, max_shift: int = 600) -> tuple[int, int]:
    """Pixel shift (sx, sy) that best lines up the submitted drawing with the
    reference (FFT cross-correlation of where anything is drawn). Contest judges
    accept a correct picture drawn at another place on the screen. Prefers no
    shift when it is (almost) as good, so correctly placed drawings never move."""
    a = ~np.all(ref == np.array(bg_ref, np.uint8), axis=2)
    b = ~np.all(stu == np.array(bg_stu, np.uint8), axis=2)
    if not a.any() or not b.any():
        return 0, 0
    # thicken by one pixel so a 1-pixel difference in where lines fall still overlaps
    a = ndimage.binary_dilation(a).astype(np.float32)
    b = ndimage.binary_dilation(b).astype(np.float32)
    h, w = a.shape
    fa = np.fft.rfft2(a, s=(2 * h, 2 * w))
    fb = np.fft.rfft2(b, s=(2 * h, 2 * w))
    corr = np.fft.irfft2(fa * np.conj(fb), s=(2 * h, 2 * w))
    iy, ix = np.unravel_index(np.argmax(corr), corr.shape)
    sy = iy if iy < h else iy - 2 * h
    sx = ix if ix < w else ix - 2 * w
    if abs(sx) > max_shift or abs(sy) > max_shift:
        return 0, 0
    if corr[0, 0] >= 0.98 * corr[iy, ix]:
        return 0, 0
    return int(sx), int(sy)


def compare_fills(ref: dict, stu: dict, opt: FillOptions = FillOptions()) -> Verdict:
    colors = set(ref) | set(stu)
    if not colors:
        return Verdict(True, 1.0, {"note": "no fills"})
    from shapely.geometry import Polygon
    empty = Polygon()
    bad = 0.0
    total = 0.0
    per_color = {}
    for c in colors:
        a, b = ref.get(c, empty), stu.get(c, empty)
        total += a.area + b.area
        miss = a.difference(b.buffer(opt.distance)).area if not a.is_empty else 0.0
        ext = b.difference(a.buffer(opt.distance)).area if not b.is_empty else 0.0
        bad += miss + ext
        per_color["%d,%d,%d" % c] = {"ref_area": round(a.area, 1), "sub_area": round(b.area, 1),
                                      "missing": round(miss, 1), "extra": round(ext, 1)}
    allowed = max(opt.abs_tol, opt.rel_tol * total)
    score = 1.0 if total == 0 else max(0.0, 1 - bad / total)
    return Verdict(bad <= allowed, score, {"allowed": round(allowed, 1), "colors": per_color})


def compare_labels(ref: Scene, stu: Scene, tol: float = 2.0) -> Verdict:
    def labels(s):
        return [op for op in s.visible_ops() if isinstance(op, Label)]
    a, b = labels(ref), labels(stu)
    unmatched = list(b)
    missing = 0
    for la in a:
        hit = next((lb for lb in unmatched if lb.text == la.text and
                    abs(lb.point[0] - la.point[0]) <= tol and abs(lb.point[1] - la.point[1]) <= tol), None)
        if hit is None:
            missing += 1
        else:
            unmatched.remove(hit)
    ok = missing == 0 and not unmatched
    n = max(len(a), len(b))
    return Verdict(ok, 1.0 if n == 0 else 1 - (missing + len(unmatched)) / (2 * n),
                   {"missing": missing, "extra": len(unmatched)})


def _tokens(text: str, opt: OutputOptions) -> list[str]:
    t = text.lstrip("﻿")
    if opt.ignore_brackets:
        t = t.replace("[", " ").replace("]", " ")
    else:
        t = t.replace("[", " [ ").replace("]", " ] ")
    if not opt.case_sensitive:
        t = t.lower()
    return t.split()


def _same_token(x: str, y: str) -> bool:
    if x == y:
        return True
    try:  # 1e+27 vs 1e+027, 2 vs 2.0
        fx, fy = float(x), float(y)
    except ValueError:
        return False
    return abs(fx - fy) <= 1e-9 * max(1.0, abs(fx), abs(fy))


def compare_output(ref: str, stu: str, opt: OutputOptions = OutputOptions()) -> Verdict:
    a, b = _tokens(ref, opt), _tokens(stu, opt)
    ok = len(a) == len(b) and all(_same_token(x, y) for x, y in zip(a, b))
    return Verdict(ok, 1.0 if ok else 0.0, {"expected": " ".join(a)[:500], "got": " ".join(b)[:500]})
