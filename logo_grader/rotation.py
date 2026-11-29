"""Rotated solutions: find the angles by which a submission's drawing may be a
rotation of the reference drawing.

A drawing's line directions, weighted by length, form a histogram over 0-180
degrees (undirected: a line drawn backwards is the same line). Rotating the
drawing by an angle shifts the histogram by that angle, so the shifts at which
the reference and the submission histograms correlate best are the candidate
angles. They are found at 1 degree and refined to 0.05 degree; each candidate is
also tried turned by 180 degrees. The comparison itself (grade.py) decides which
candidate, if any, really matches.
"""

from __future__ import annotations

import math

import numpy as np

from .scene import Block, Scene, Stroke

COARSE = 1.0        # degrees per bin for the first search
FINE = 0.05         # degrees per bin for refining
MAX_PEAKS = 3       # candidate angles kept (each also +180)
MIN_PEAK = 0.35     # a peak must reach this fraction of the best correlation
EDGE = 499.0        # strokes reaching the screen edge may have wrapped


def rotatable(scene: Scene) -> bool:
    """Whether rotating the drawing is meaningful: no wrapped strokes (we can't
    tell where the turtle really went) and no BITBLOCK, which is always axis-aligned."""
    for op in scene.visible_ops():
        if isinstance(op, Block):
            return False
        if isinstance(op, Stroke) and any(abs(x) >= EDGE or abs(y) >= EDGE for x, y in op.points):
            return False
    return True


def _segments(scene: Scene):
    for op in scene.visible_ops():
        if isinstance(op, Stroke) and op.mode == "paint":
            for (ax, ay), (bx, by) in zip(op.points, op.points[1:]):
                length = math.hypot(bx - ax, by - ay)
                if length > 1e-6:
                    yield math.degrees(math.atan2(by - ay, bx - ax)) % 180.0, length


def _histogram(scene: Scene, bin_deg: float, sigma_bins: float) -> np.ndarray:
    n = int(round(180.0 / bin_deg))
    h = np.zeros(n)
    for angle, length in _segments(scene):
        h[int(angle / bin_deg) % n] += length
    if sigma_bins > 0 and h.any():           # circular Gaussian smoothing
        k = np.arange(-int(4 * sigma_bins) - 1, int(4 * sigma_bins) + 2)
        kernel = np.exp(-0.5 * (k / sigma_bins) ** 2)
        h = sum(w * np.roll(h, int(s)) for s, w in zip(k, kernel))
    return h


def _correlate(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """c[s] = sum_i a[i] * b[i + s] (circular), via FFT."""
    return np.real(np.fft.ifft(np.conj(np.fft.fft(a)) * np.fft.fft(b)))


def candidate_angles(ref: Scene, sub: Scene) -> list[float]:
    """Angles phi (degrees, counter-clockwise) such that the submission may be the
    reference rotated by phi; rotate the submission by -phi to compare."""
    hr, hs = _histogram(ref, COARSE, 1.0), _histogram(sub, COARSE, 1.0)
    if not hr.any() or not hs.any():
        return []
    c = _correlate(hr, hs)
    n = len(c)
    peaks = [i for i in range(n) if c[i] >= c[i - 1] and c[i] >= c[(i + 1) % n]]
    peaks.sort(key=lambda i: -c[i])
    best = c[peaks[0]] if peaks else 0
    coarse = [i * COARSE for i in peaks[:MAX_PEAKS] if c[i] >= MIN_PEAK * best]

    fr, fs = _histogram(ref, FINE, 0.6), _histogram(sub, FINE, 0.6)
    fc = _correlate(fr, fs)
    m = len(fc)
    out: list[float] = []
    for a in coarse:
        lo, hi = int((a - 1.5) / FINE), int((a + 1.5) / FINE)
        window = [(fc[j % m], j) for j in range(lo, hi + 1)]
        phi = max(window)[1] * FINE % 180.0
        for cand in (phi, (phi + 180.0) % 360.0):
            if not any(abs((cand - o + 180) % 360 - 180) < 0.2 for o in out):
                out.append(round(cand, 3))
    # the unrotated comparison has already failed: no need to try ~0 again
    return [a for a in out if abs((a + 180) % 360 - 180) > 0.2]


def centre(scene: Scene) -> tuple[float, float]:
    xs, ys = [], []
    for op in scene.visible_ops():
        if isinstance(op, Stroke):
            xs += [p[0] for p in op.points]
            ys += [p[1] for p in op.points]
    if not xs:
        return 0.0, 0.0
    return (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
