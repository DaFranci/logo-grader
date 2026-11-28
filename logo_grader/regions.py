"""B3: fills as vector regions.

FMSLogo's FILL floods the connected area that has the same colour as the pixel
under the turtle. The vector equivalent used here: the filled region is the face
(of the planar arrangement of boundaries, plus the canvas border) that contains
the turtle, where boundaries are
  * painted lines whose colour differs from the colour under the turtle, and
  * outlines of earlier filled regions whose colour differs from it.
For (FILL "TRUE) the boundaries are only things in the current pen colour.
Later fills paint over earlier ones (and over the lines inside them), giving a
final map colour -> (Multi)Polygon."""

from __future__ import annotations

from shapely.geometry import LineString, Point, box
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from .scene import HALF, Background, Block, Clear, Color, Fill, Scene, Stroke

CANVAS = box(-HALF, -HALF, HALF, HALF)


def _outline(g: BaseGeometry):
    """Outline of the polygonal part of a region (None if it has none)."""
    polys = [p for p in getattr(g, "geoms", [g]) if p.geom_type in ("Polygon", "MultiPolygon")]
    if not polys:
        return None
    return unary_union(polys).boundary


# Boundaries are thickened by this much before finding the free area around the
# turtle, so sub-pixel gaps (float noise, "repeat 360 [fd 1.745 lt 1]" not quite
# closing) don't let a fill leak - just as they don't on FMSLogo's raster.
GAP = 0.5


# Thickening walls adds rounded corners; with few corner segments plus simplifying
# every region, repeated fills (whose region outlines become walls of later fills)
# don't multiply the vertex count. SIMPLIFY is far below every tolerance.
QUAD = 2
SIMPLIFY = 0.05
# Walls only decide where a fill stops; fill areas are compared with 1.5 units of
# slack, so walls can be simplified much more (lines are compared unsimplified).
WALL_SIMPLIFY = 0.25
# Replaying fills is skipped (the pixel check decides instead) beyond this budget,
# or when a single geometry step would involve more vertices than this.
TIME_BUDGET = 3.0
MAX_VERTICES = 20000


class TooSlow(Exception):
    pass


FIRST_WINDOW = 32.0   # half-size of the first search window around the turtle


def _face(boundaries: list, point: Point, deadline: float | None = None):
    """The free area around `point`, bounded by `boundaries`.

    Only walls near the turtle are thickened: a spatial index picks the walls
    inside a window around it, and the window doubles only while the area found
    touches the window's edge (then it may continue outside). Most fills are
    small, so this avoids thickening every line of the drawing for every fill."""
    import shapely
    items = [b for b in boundaries if b is not None and not b.is_empty]
    if not items:
        return CANVAS
    tree = shapely.STRtree(items)
    w = FIRST_WINDOW
    while True:
        win = box(point.x - w, point.y - w, point.x + w, point.y + w).intersection(CANVAS)
        whole = win.equals(CANVAS) or w >= 4 * HALF
        reach = win.buffer(2 * GAP)
        near = [items[i] for i in tree.query(reach)]
        walls = unary_union(near).intersection(reach) if near else None
        if walls is not None and not walls.is_empty:
            # arcs are flattened to ~1-unit chords: simplifying makes buffering much cheaper
            walls = walls.simplify(WALL_SIMPLIFY)
            # a single buffer can't be interrupted: refuse ones that would be huge
            if shapely.get_num_coordinates(walls) > MAX_VERTICES:
                raise TooSlow()
            # buffering many overlapping pieces as one geometry is pathologically slow
            # in GEOS (16 s for 3,700 pieces); buffering each and uniting takes 0.2 s
            thick = shapely.union_all(shapely.buffer(shapely.get_parts(walls), GAP, quad_segs=1))
            free = win.difference(thick)
        else:
            free = win
        parts = getattr(free, "geoms", [free])
        hit = next((p for p in parts if p.contains(point)), None)
        if hit is None:
            close = [p for p in parts if p.distance(point) <= 2 * GAP]
            if not close:
                return None  # turtle sits on a boundary: FMSLogo would fill the line itself
            hit = min(close, key=lambda p: p.distance(point))
        if whole or not _reaches_open_edge(hit, win):
            if shapely.get_num_coordinates(hit) > MAX_VERTICES:
                raise TooSlow()
            face = hit.buffer(GAP, quad_segs=QUAD).intersection(CANVAS)
            return face.simplify(SIMPLIFY, preserve_topology=True)
        w *= 2
        import time
        if deadline is not None and time.monotonic() > deadline:
            raise TooSlow()


def _reaches_open_edge(area, win) -> bool:
    """Does `area` touch an edge of the window that isn't the canvas edge?"""
    x0, y0, x1, y1 = area.bounds
    wx0, wy0, wx1, wy1 = win.bounds
    tol = 1e-6
    return ((x0 <= wx0 + tol and wx0 > -HALF + tol) or (x1 >= wx1 - tol and wx1 < HALF - tol) or
            (y0 <= wy0 + tol and wy0 > -HALF + tol) or (y1 >= wy1 - tol and wy1 < HALF - tol))


def rasterize(geom: BaseGeometry, size: int = 2 * int(HALF)):
    """Boolean mask of a (Multi)Polygon on the FMSLogo pixel grid."""
    import numpy as np
    from PIL import Image, ImageDraw
    im = Image.new("1", (size, size), 0)
    dr = ImageDraw.Draw(im)
    tr = lambda ring: [(HALF + x, HALF - y) for x, y in ring.coords]
    for poly in getattr(geom, "geoms", [geom]):
        if poly.is_empty or poly.geom_type != "Polygon":
            continue
        dr.polygon(tr(poly.exterior), fill=1)
        for hole in poly.interiors:
            dr.polygon(tr(hole), fill=0)
    return np.array(im, dtype=bool)


def fill_regions(scene: Scene) -> dict[Color, BaseGeometry]:
    return replay(scene, budget=None)[0]


def replay(scene: Scene, budget: float | None = TIME_BUDGET):
    """Replay the drawing in order.

    Returns (regions, lines, background, exact):
      regions    colour -> (Multi)Polygon of filled area visible at the end
      lines      [(geometry, colour)] painted lines that survive later fills/erasing
      background final screen colour
      exact      False if reverse-pen (XOR) drawing was used, which shapes can't model
    Raises TooSlow when replaying the fills exceeds `budget` seconds.
    """
    import time
    deadline = None if budget is None else time.monotonic() + budget
    regions: dict[Color, BaseGeometry] = {}
    lines: list[tuple[BaseGeometry, Color]] = []
    dots: list[tuple[Point, Color]] = []    # zero-length strokes: one pixel each
    bg = scene.background
    exact = True
    # nothing before the last clear (CS / CLEAN / SETSC) is visible at the end; some
    # programs fill hundreds of helper areas and then clear, so skip all of that
    start = 0
    for i, op in enumerate(scene.ops):
        if isinstance(op, Background):
            bg = op.color
        if isinstance(op, (Clear, Background)):
            start = i + 1
    for op in scene.ops[start:]:
        if isinstance(op, Clear):
            regions, lines, dots = {}, [], []
        elif isinstance(op, Background):
            bg = op.color                      # SETSCREENCOLOR repaints the whole screen
            regions, lines, dots = {}, [], []
        elif isinstance(op, Stroke):
            if not op.points:
                continue
            ls = LineString(op.points) if len(op.points) >= 2 else None
            if ls is None or ls.length == 0:
                # a dot (e.g. CIRCLE 0): too small to compare as a line, but a fill
                # started on it starts on that pixel's colour
                if op.mode == "paint":
                    dots.append((Point(op.points[0]), op.color))
                continue
            if op.mode == "erase":
                # erasing removes those bits of earlier lines and fills
                cut = ls.buffer(max(op.width, 1) / 2)
                lines = [(l.difference(cut), c) for l, c in lines]
                regions = {c: g.difference(cut) for c, g in regions.items()}
            elif op.mode == "paint":
                lines.append((ls, op.color))
            else:
                exact = False
        elif isinstance(op, (Fill, Block)):
            if deadline is not None and time.monotonic() > deadline:
                raise TooSlow()
            if isinstance(op, Block):
                (x, y), w, h = op.point, op.width, op.height
                face = box(x, y, x + w, y + h).intersection(CANVAS)
                if not face.is_empty:   # BITBLOCK covers everything under it
                    regions, lines = _paint(regions, lines, face, op.color, bg, lambda c: True)
                continue
            pt = Point(op.point)
            # colour of the pixel under the turtle when it is on a dot or line (a dot is
            # drawn exactly where the turtle is, typically just before the fill: it wins)
            on_line = next((c for d, c in reversed(dots) if d.distance(pt) <= GAP), None)
            if on_line is None:
                on_line = next((c for l, c in reversed(lines) if l.distance(pt) <= GAP), None)
            if op.by_pen:
                # (FILL "TRUE): floods everything up to the pen colour; starting on a
                # pixel of the pen colour (a line, dot or area of it) fills nothing
                if on_line == op.pen or (on_line is None and op.pen in regions
                                         and regions[op.pen].contains(pt)):
                    continue
                covers = lambda c, pen=op.pen: c != pen
            else:
                # FILL: floods only the colour under the turtle; anything else bounds it.
                # The turtle may sit on a line (the pixel under it is the line's): then
                # FMSLogo recolours that line and everything of its colour connected to it.
                if on_line is not None and on_line != bg:
                    regions, lines = _recolour_connected(regions, lines, pt, on_line, op.color, bg)
                    continue
                under = next((c for c, g in regions.items() if g.contains(pt)), bg)
                if under == op.color:
                    continue   # refilling an area with its own colour changes nothing
                covers = lambda c, under=under: c == under
            bounds = [l for l, c in lines if not covers(c)]
            bounds += [_outline(g) for c, g in regions.items() if not covers(c)]
            face = _face(bounds, pt, deadline)
            if face is None or face.is_empty:
                continue
            regions, lines = _paint(regions, lines, face, op.color, bg, covers)
            dots = [(d, c) for d, c in dots if not (covers(c) and face.contains(d))]
    regions = {c: g for c, g in regions.items() if g.area > 1e-6}
    return regions, lines, bg, exact


def _recolour_connected(regions, lines, pt, old, new, bg):
    """FILL started on a line of colour `old`: the flood spreads through every
    `old`-coloured pixel connected to it - lines of that colour and areas of that
    colour touching them - and turns them `new`."""
    if old == new:
        return regions, lines
    parts = [l.buffer(GAP, quad_segs=QUAD) for l, c in lines if c == old]
    if old in regions:
        parts.append(regions[old].buffer(GAP, quad_segs=QUAD))
    blob = unary_union(parts)
    comp = next((p for p in getattr(blob, "geoms", [blob]) if p.distance(pt) <= GAP), None)
    if comp is None:
        return regions, lines
    out_lines = []
    for l, c in lines:
        if c == old and l.intersects(comp):
            inside, outside = l.intersection(comp), l.difference(comp)
            if not inside.is_empty:
                out_lines.append((inside, new))
            if not outside.is_empty:
                out_lines.append((outside, c))
        else:
            out_lines.append((l, c))
    regions = dict(regions)
    if old in regions:
        moved = regions[old].intersection(comp)
        regions[old] = regions[old].difference(comp)
        if new != bg and not moved.is_empty:
            regions[new] = moved.union(regions[new]) if new in regions else moved
    regions = {c: _polygonal(g).simplify(SIMPLIFY, preserve_topology=True) for c, g in regions.items()}
    return {c: g for c, g in regions.items() if not g.is_empty}, out_lines


def _paint(regions, lines, face, color, bg, covers):
    """Paint `face` with `color`. Only things whose colour the paint `covers`
    are painted over (a flood fill stops at - and keeps - everything else)."""
    keep = [g for c, g in regions.items() if not covers(c)]
    if keep:   # islands of other colours inside the face stay as they are
        face = face.difference(unary_union(keep))
    # only lines of a colour the paint covers are painted over (walls are kept)
    import shapely
    shapely.prepare(face)
    lines = [(l.difference(face) if covers(c) and face.intersects(l) else l, c) for l, c in lines]
    lines = [(l, c) for l, c in lines if not l.is_empty]
    regions = {c: (g.difference(face) if covers(c) else g) for c, g in regions.items()}
    if color != bg:
        regions[color] = face.union(regions[color]) if color in regions else face
    regions = {c: _polygonal(g).simplify(SIMPLIFY, preserve_topology=True) for c, g in regions.items()}
    return {c: g for c, g in regions.items() if not g.is_empty}, lines


def _polygonal(g: BaseGeometry) -> BaseGeometry:
    """Keep only areas (differences can leave stray lines/points behind)."""
    if g.geom_type in ("Polygon", "MultiPolygon"):
        return g
    polys = [p for p in getattr(g, "geoms", []) if p.geom_type in ("Polygon", "MultiPolygon")]
    return unary_union(polys) if polys else box(0, 0, 0, 0)
