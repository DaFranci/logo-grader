"""Turn an FMSLogo event log into a list of vector drawing operations."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

Color = tuple[int, int, int]

# FMSLogo's default drawing surface is 1000 x 1000 with (0, 0) in the middle.
HALF = 500.0


@dataclass
class Stroke:
    """A polyline drawn with one pen state."""
    points: list[tuple[float, float]]
    color: Color
    width: int
    mode: str          # paint | erase | reverse


@dataclass
class Fill:
    point: tuple[float, float]
    color: Color       # flood colour
    pen: Color         # pen colour at the time (boundary colour when by_pen)
    by_pen: bool


@dataclass
class Block:
    """BITBLOCK: axis-aligned filled rectangle, lower-left corner at `point`."""
    point: tuple[float, float]
    width: float
    height: float
    color: Color


@dataclass
class Clear:
    pass


@dataclass
class Background:
    color: Color


@dataclass
class Label:
    point: tuple[float, float]
    heading: float
    color: Color
    text: str


Op = Stroke | Fill | Block | Clear | Background | Label


@dataclass
class Scene:
    ops: list[Op] = field(default_factory=list)
    background: Color = (255, 255, 255)
    finished: bool = False
    errors: list[str] = field(default_factory=list)

    def translated(self, dx: float, dy: float) -> "Scene":
        """The same drawing moved by (dx, dy) turtle steps."""
        from dataclasses import replace
        ops: list[Op] = []
        for op in self.ops:
            if isinstance(op, Stroke):
                ops.append(replace(op, points=[(x + dx, y + dy) for x, y in op.points]))
            elif isinstance(op, (Fill, Block, Label)):
                ops.append(replace(op, point=(op.point[0] + dx, op.point[1] + dy)))
            else:
                ops.append(op)
        return Scene(ops, self.background, self.finished, list(self.errors))

    def rotated(self, degrees: float, cx: float = 0.0, cy: float = 0.0) -> "Scene":
        """The same drawing turned counter-clockwise by `degrees` around (cx, cy)."""
        from dataclasses import replace
        t = math.radians(degrees)
        c, s = math.cos(t), math.sin(t)

        def rot(p):
            x, y = p[0] - cx, p[1] - cy
            return (cx + x * c - y * s, cy + x * s + y * c)
        ops: list[Op] = []
        for op in self.ops:
            if isinstance(op, Stroke):
                ops.append(replace(op, points=[rot(p) for p in op.points]))
            elif isinstance(op, Fill):
                ops.append(replace(op, point=rot(op.point)))
            elif isinstance(op, Label):
                ops.append(replace(op, point=rot(op.point), heading=(op.heading - degrees) % 360))
            else:          # Block is axis-aligned: callers don't rotate scenes with blocks
                ops.append(op)
        return Scene(ops, self.background, self.finished, list(self.errors))

    def visible_ops(self) -> list[Op]:
        """Operations after the last clear (what is on screen at the end).
        SETSCREENCOLOR repaints the whole screen, so it clears too."""
        last = 0
        for i, op in enumerate(self.ops):
            if isinstance(op, (Clear, Background)):
                last = i + 1
        return self.ops[last:]


def _num(s: str) -> float:
    return float(s)


def _color(parts: list[str]) -> Color:
    return tuple(int(round(float(p))) for p in parts[:3])  # type: ignore[return-value]


def _wrap(v: float) -> float:
    return (v + HALF) % (2 * HALF) - HALF


def wrap_segment(a, b, max_pieces: int = 2000):
    """Split an unwrapped segment a->b into pieces as WRAP mode draws them."""
    (ax, ay), (bx, by) = a, b
    dx, dy = bx - ax, by - ay
    ts = {0.0, 1.0}
    for p0, d in ((ax, dx), (ay, dy)):
        if abs(d) < 1e-12:
            continue
        lo, hi = sorted((p0, p0 + d))
        k = math.ceil((lo - HALF) / (2 * HALF))
        while True:
            edge = HALF + k * 2 * HALF
            if edge > hi:
                break
            t = (edge - p0) / d
            if 0 < t < 1:
                ts.add(t)
            k += 1
            if len(ts) > max_pieces:
                break
    ts = sorted(ts)
    pieces = []
    for t0, t1 in zip(ts, ts[1:]):
        if t1 - t0 < 1e-12:
            continue
        mx, my = ax + dx * (t0 + t1) / 2, ay + dy * (t0 + t1) / 2
        ox, oy = _wrap(mx) - mx, _wrap(my) - my
        pieces.append(((ax + dx * t0 + ox, ay + dy * t0 + oy),
                       (ax + dx * t1 + ox, ay + dy * t1 + oy)))
    return pieces


def ellipse_points(cx, cy, heading, angle, rx, ry, start, step_px: float = 1.0):
    """Points of FMSLogo's ELLIPSEARC. The turtle is the centre; `rx` lies across
    the heading, `ry` along it; polar angle 0 is directly behind the turtle and
    the arc sweeps clockwise by `angle` degrees (measured empirically)."""
    if angle == 0:
        return []
    r_max = max(abs(rx), abs(ry), 1e-9)
    n = max(4, math.ceil(abs(angle) / 360 * 2 * math.pi * r_max / step_px))
    n = min(n, 20000)
    pts = []
    for i in range(n + 1):
        rel = 180 + start + angle * i / n            # relative to the heading
        psi = math.radians(rel)
        s, c = math.sin(psi), math.cos(psi)
        if rx == 0 or ry == 0:
            r = 0.0 if (rx == 0 and abs(s) > 1e-9) or (ry == 0 and abs(c) > 1e-9) else r_max
        else:
            r = 1.0 / math.sqrt((s / rx) ** 2 + (c / ry) ** 2)
        phi = math.radians(heading + rel)
        pts.append((cx + r * math.sin(phi), cy + r * math.cos(phi)))
    if abs(angle) >= 360:
        pts[-1] = pts[0]
    return pts


def parse(events: str) -> Scene:
    scene = Scene()
    mode = "wrap"
    lines = events.splitlines()
    i = 0
    while i < len(lines):
        raw = lines[i].lstrip("﻿").rstrip()
        i += 1
        if not raw:
            continue
        tag, *p = raw.split()
        if tag == "S":
            scene.background = _color(p)
        elif tag == "M":
            mode = p[0]
        elif tag == "L":
            a = (_num(p[0]), _num(p[1]))
            u = (_num(p[2]), _num(p[3]))
            b = (_num(p[4]), _num(p[5]))
            pen_mode, width, color = p[6], int(float(p[7])), _color(p[8:11])
            if mode == "wrap" and (abs(u[0] - b[0]) > 1e-3 or abs(u[1] - b[1]) > 1e-3):
                pieces = wrap_segment(a, u)
            else:
                # use FMSLogo's own reported position so consecutive lines
                # share exactly the same vertex
                pieces = [(a, b)]
            for s, e in pieces:
                scene.ops.append(Stroke([s, e], color, width, pen_mode))
        elif tag == "E":
            cx, cy, h, ang, rx, ry, st = map(_num, p[:7])
            pen_mode, width, color = p[7], int(float(p[8])), _color(p[9:12])
            pts = ellipse_points(cx, cy, h, ang, rx, ry, st)
            if len(pts) >= 2:
                scene.ops.append(Stroke(pts, color, width, pen_mode))
        elif tag == "F":
            scene.ops.append(Fill((_num(p[0]), _num(p[1])), _color(p[2:5]),
                                  _color(p[5:8]), p[8].lower() == "true"))
        elif tag == "R":
            scene.ops.append(Block((_num(p[0]), _num(p[1])), _num(p[2]), _num(p[3]),
                                   _color(p[4:7])))
        elif tag == "C":
            scene.ops.append(Clear())
        elif tag == "B":
            scene.ops.append(Background(_color(p)))
        elif tag == "T":
            text = ""
            if i < len(lines) and lines[i].startswith("TX"):
                text = lines[i][3:].strip()
                i += 1
            scene.ops.append(Label((_num(p[0]), _num(p[1])), _num(p[2]), _color(p[3:6]), text))
        elif tag == "X":
            scene.errors.append("error: " + " ".join(p))
        elif tag == "I":
            scene.errors.append("submission redefines primitive " + " ".join(p))
        elif tag == "END":
            scene.finished = True
    return scene
