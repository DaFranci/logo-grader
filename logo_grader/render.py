"""B4: deterministic raster renderer for a captured Scene.

Draws the vectors ourselves (no anti-aliasing, fixed pixel mapping identical to
FMSLogo's 1000x1000 surface) so FMSLogo's own rendering quirks don't matter, and
emulates FILL as a 4-connected flood fill, which is what FMSLogo does."""

from __future__ import annotations

import numpy as np
from scipy import ndimage

from .scene import Background, Block, Clear, Fill, Label, Scene, Stroke

SIZE = 1000
CENTER = SIZE // 2


def to_px(x: float, y: float) -> tuple[int, int]:
    return int(np.floor(CENTER + x + 0.5)), int(np.floor(CENTER - y + 0.5))


def _line_pixels(x0, y0, x1, y1):
    """Bresenham, inclusive of both ends (8-connected, like GDI lines)."""
    dx, dy = abs(x1 - x0), -abs(y1 - y0)
    sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
    err = dx + dy
    xs, ys = [], []
    while True:
        xs.append(x0)
        ys.append(y0)
        if x0 == x1 and y0 == y1:
            break
        e2 = 2 * err
        if e2 >= dy:
            err += dy
            x0 += sx
        if e2 <= dx:
            err += dx
            y0 += sy
        if len(xs) > 4 * SIZE * SIZE:
            break
    return np.array(xs), np.array(ys)


def _disc(radius: int):
    r = radius
    yy, xx = np.mgrid[-r:r + 1, -r:r + 1]
    m = xx * xx + yy * yy <= r * r + r
    return xx[m], yy[m]


def _plot(img, xs, ys, color, width, mode, bg):
    if width > 1:
        dx, dy = _disc((width - 1) // 2 if width % 2 else width // 2)
        xs = (xs[:, None] + dx[None, :]).ravel()
        ys = (ys[:, None] + dy[None, :]).ravel()
    keep = (xs >= 0) & (xs < SIZE) & (ys >= 0) & (ys < SIZE)
    xs, ys = xs[keep], ys[keep]
    if mode == "erase":
        img[ys, xs] = bg
    elif mode == "reverse":
        img[ys, xs] = 255 - img[ys, xs]
    else:
        img[ys, xs] = color


def _flood(img, x, y, color, border=None):
    """FMSLogo's FILL: 4-connected flood from the pixel under the turtle.

    Labelling the whole canvas for every fill is slow when a program does
    thousands of tiny fills, so the flood is found in a window around the turtle
    that grows only while the filled area touches the window's edge."""
    px, py = to_px(x, y)
    if not (0 <= px < SIZE and 0 <= py < SIZE):
        return
    seed = img[py, px].copy()
    border_c = None if border is None else np.array(border, dtype=np.uint8)
    if border_c is not None and np.array_equal(seed, border_c):
        return
    if border_c is None and np.array_equal(seed, np.asarray(color, dtype=np.uint8)):
        return   # refilling an area with its own colour changes nothing
    r = 24
    while True:
        y0, y1 = max(0, py - r), min(SIZE, py + r + 1)
        x0, x1 = max(0, px - r), min(SIZE, px + r + 1)
        win = img[y0:y1, x0:x1]
        mask = np.all(win == seed, axis=2) if border_c is None else ~np.all(win == border_c, axis=2)
        labels, _ = ndimage.label(mask)          # 4-connectivity by default
        region = labels == labels[py - y0, px - x0]
        whole = y0 == 0 and x0 == 0 and y1 == SIZE and x1 == SIZE
        touches = ((y0 > 0 and region[0].any()) or (y1 < SIZE and region[-1].any()) or
                   (x0 > 0 and region[:, 0].any()) or (x1 < SIZE and region[:, -1].any()))
        if whole or not touches:
            win[region] = color
            return
        r *= 4


def render(scene: Scene) -> np.ndarray:
    """Render to an (H, W, 3) uint8 array."""
    bg = np.array(scene.background, dtype=np.uint8)
    img = np.empty((SIZE, SIZE, 3), dtype=np.uint8)
    img[:] = bg
    for op in scene.ops:
        if isinstance(op, Clear):
            img[:] = bg
        elif isinstance(op, Background):
            # SETSCREENCOLOR repaints the whole screen (measured in FMSLogo)
            bg = np.array(op.color, dtype=np.uint8)
            img[:] = bg
        elif isinstance(op, Stroke):
            pts = [to_px(x, y) for x, y in op.points]
            col = np.array(op.color, dtype=np.uint8)
            segs_x, segs_y = [], []
            for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
                xs, ys = _line_pixels(x0, y0, x1, y1)
                segs_x.append(xs)
                segs_y.append(ys)
            if segs_x:
                xs, ys = np.concatenate(segs_x), np.concatenate(segs_y)
                if op.mode == "reverse":
                    # don't invert the shared vertex twice
                    uniq = np.unique(np.stack([xs, ys]), axis=1)
                    xs, ys = uniq[0], uniq[1]
                _plot(img, xs, ys, col, op.width, op.mode, bg)
        elif isinstance(op, Block):
            px, py = to_px(*op.point)
            w, h = int(round(op.width)), int(round(op.height))
            x0, x1 = max(0, px), min(SIZE, px + w)
            y0, y1 = max(0, py - h + 1), min(SIZE, py + 1)
            if x1 > x0 and y1 > y0:
                img[y0:y1, x0:x1] = np.array(op.color, dtype=np.uint8)
        elif isinstance(op, Fill):
            _flood(img, op.point[0], op.point[1], np.array(op.color, dtype=np.uint8),
                   border=op.pen if op.by_pen else None)
        elif isinstance(op, Label):
            pass  # text is compared separately, never rasterised
    return img
