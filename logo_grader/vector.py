"""Vector comparison of drawings.

Both drawings are reduced to what is *visible* at the end, as geometry:

  regions  colour -> filled area (from regions.replay: fills, BITBLOCK, later
           fills painting over earlier ones, erasing)
  lines    colour -> visible lines, after
             1. lines painted over by later fills / erased are removed (replay),
             2. a line in the same colour as the filled area it lies in or borders
                is dropped - it is indistinguishable from that area,
             3. a line in the background colour only counts where it crosses
                a coloured area (white on white is invisible).

Lines are then compared per colour with a distance tolerance: the length of the
reference's lines that are not within `eps` of the submission's lines (missing)
and the other way round (extra) must stay within a small length budget. Filled
areas are compared by `compare.compare_fills`."""

from __future__ import annotations

from dataclasses import dataclass, field

from shapely.geometry import MultiLineString
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from .regions import TooSlow, replay
from .scene import Background, Color, Scene

# A line within this distance of an area of its own colour counts as that area's
# edge. Fill areas are reconstructed with a 0.5-unit gap tolerance, so their
# corners can sit a little inside the outline that bounds them.
EDGE = 1.0
EMPTY = MultiLineString()


@dataclass
class Visible:
    regions: dict[Color, BaseGeometry]
    lines: dict[Color, BaseGeometry]
    background: Color
    exact: bool = True                      # False: reverse-pen drawing, not modelled

    def bounds(self):
        geoms = [g for g in list(self.regions.values()) + list(self.lines.values()) if not g.is_empty]
        return unary_union(geoms).bounds if geoms else None


def _not_modelled(scene: Scene) -> Visible:
    """Placeholder when the drawing can't be modelled (in time): the pixel check decides."""
    bg = scene.background
    for op in scene.ops:
        if isinstance(op, Background):
            bg = op.color
    return Visible({}, {}, bg, exact=False)


# ------------------------------------------------------------------ hard time limit
# Single geometry operations can't be interrupted, and some drawings make one of
# them take minutes. visible_limited() runs the work in a worker process and kills
# it after `seconds`, so no drawing can ever stall grading.

HARD_LIMIT = 5.0
_pool = None
_pool_lock = None


def _visible_job(scene: Scene) -> Visible:
    return visible(scene)


def visible_limited(scene: Scene, seconds: float = HARD_LIMIT) -> Visible:
    global _pool, _pool_lock
    import multiprocessing as mp
    import threading
    if _pool_lock is None:
        _pool_lock = threading.Lock()
    with _pool_lock:
        if _pool is None:
            _pool = mp.get_context("spawn").Pool(processes=2, maxtasksperchild=200)
        pool = _pool
    job = pool.apply_async(_visible_job, (scene,))
    try:
        return job.get(timeout=seconds)
    except mp.TimeoutError:
        with _pool_lock:              # the stuck worker can't be stopped alone: restart the pool
            if _pool is pool:
                pool.terminate()
                _pool = None
        return _not_modelled(scene)
    except Exception:
        return _not_modelled(scene)


COVER = 0.5   # a later line hides an earlier one where they share pixels


def _overdrawn_removed(lines: list[tuple[BaseGeometry, Color]]) -> list[tuple[BaseGeometry, Color]]:
    """Drop the parts of lines that a later line of another colour is drawn over
    (e.g. a red circle redrawn in black: only the black one is on screen).
    `lines` is in drawing order."""
    from shapely.strtree import STRtree
    geoms = [g for g, _ in lines]
    if len(geoms) < 2:
        return lines
    tree = STRtree(geoms)
    out = []
    for i, (g, c) in enumerate(lines):
        if g.is_empty:
            continue
        later = [j for j in tree.query(g.buffer(COVER)) if j > i and lines[j][1] != c]
        if later:
            g = g.difference(unary_union([geoms[j] for j in later]).buffer(COVER))
            if g.is_empty:
                continue
        out.append((g, c))
    return out


def visible(scene: Scene) -> Visible:
    try:
        regions, raw_lines, bg, exact = replay(scene)
    except TooSlow:
        # too many fills to model in time: mark as not modelled, the pixel check decides
        return _not_modelled(scene)
    raw_lines = _overdrawn_removed(raw_lines)
    by_color: dict[Color, list[BaseGeometry]] = {}
    for geom, color in raw_lines:
        if not geom.is_empty:
            by_color.setdefault(color, []).append(geom)
    coloured = unary_union(list(regions.values())) if regions else None
    lines: dict[Color, BaseGeometry] = {}
    for color, geoms in by_color.items():
        g = unary_union(geoms)
        if color == bg:
            # background-coloured lines only show where they cross a coloured area
            g = g.intersection(coloured.buffer(-EDGE)) if coloured is not None else EMPTY
        elif color in regions:
            g = g.difference(regions[color].buffer(EDGE))
        g = _lines_only(g)
        if g.length > 1e-6:
            lines[color] = g
    return Visible(regions, lines, bg, exact)


def agrees_with_raster(v: Visible, scene: Scene, img=None, min_iou: float = 0.97) -> bool:
    """Does the shape model's filled areas match the pixel renderer (which
    reproduces FMSLogo's flood fill exactly)? Exotic tricks - e.g. chains of FILLs
    started on lines - can make them differ; then only the pixel check is trusted.
    Pixels within 2 of a line are ignored (lines legitimately differ there)."""
    import numpy as np
    from scipy import ndimage
    from .regions import rasterize
    from .render import render
    from .scene import Block, Fill
    if not any(isinstance(op, (Fill, Block)) for op in scene.ops):
        return True                       # no fills: nothing the shape model could get wrong
    if img is None:
        img = render(scene)
    strokes = render(Scene([op for op in scene.ops if not isinstance(op, (Fill, Block))], scene.background))
    near_line = ndimage.binary_dilation(np.any(strokes != np.array(scene.background, np.uint8), axis=2),
                                        iterations=2)
    def pack(a):   # RGB -> one int per pixel (much faster to compare/count)
        a = a.astype(np.int32)
        return (a[..., 0] << 16) | (a[..., 1] << 8) | a[..., 2]

    def key(c):
        return (int(c[0]) << 16) | (int(c[1]) << 8) | int(c[2])

    img_k = pack(img)
    for c, g in v.regions.items():
        a = rasterize(g) & ~near_line
        b = (img_k == key(c)) & ~near_line
        union = (a | b).sum()
        if union > 50 and (a & b).sum() / union < min_iou:
            return False
    # an area the renderer has but the model lost entirely
    known = {key(c) for c in v.regions} | {key(scene.background)} | set(np.unique(pack(strokes)).tolist())
    cols, counts = np.unique(img_k[~near_line], return_counts=True)
    return not any(n > 50 and int(c) not in known for c, n in zip(cols, counts))


def _lines_only(g: BaseGeometry) -> BaseGeometry:
    """Drop points left over from intersections, keep the linear parts."""
    if g.is_empty:
        return EMPTY
    if g.geom_type in ("LineString", "MultiLineString"):
        return g
    parts = [p for p in getattr(g, "geoms", [g]) if p.geom_type in ("LineString", "MultiLineString")]
    return unary_union(parts) if parts else EMPTY


@dataclass
class LineOptions:
    # A line counts as matched within this distance (turtle steps). Just under 1:
    # a figure that is 1 step off (79 instead of 80) fails, while a circle drawn as
    # `repeat 360 [fd 1.745 lt 1]` (centre ~0.87 off the exact circle) passes.
    eps: float = 0.99
    # allowed missing + extra length: max(abs_tol, rel_tol * all line length).
    # Correct drawings leave ~0 after the eps tolerance, so this can be tight:
    # a line 5 steps short (which shows on screen) must fail.
    abs_tol: float = 1.0
    rel_tol: float = 0.001


@dataclass
class LineResult:
    ok: bool
    score: float
    detail: dict
    missing: dict[Color, BaseGeometry] = field(default_factory=dict)
    extra: dict[Color, BaseGeometry] = field(default_factory=dict)


PIECE = 0.25   # lines are checked in pieces at most this long


def _segments(g: BaseGeometry, max_len: float | None = None):
    """(starts, ends) arrays of the straight segments of a (Multi)LineString."""
    import numpy as np
    import shapely
    if g.is_empty:
        return np.zeros((0, 2)), np.zeros((0, 2))
    if max_len:
        g = shapely.segmentize(g, max_len)
    coords, idx = shapely.get_coordinates(shapely.get_parts(g), return_index=True)
    same = idx[1:] == idx[:-1]
    return coords[:-1][same], coords[1:][same]


def _unmatched(a: BaseGeometry, b: BaseGeometry, eps: float):
    """Length (and geometry) of the parts of `a` farther than `eps` from `b`.

    `a` is cut into pieces of at most PIECE; a spatial index over `b`'s segments
    answers "is any of b within eps of this piece's midpoint?" for all pieces at
    once - much cheaper than subtracting a buffered copy of b."""
    import numpy as np
    import shapely
    s, e = _segments(a, PIECE)
    if len(s) == 0:
        return 0.0, EMPTY
    lengths = np.hypot(*(e - s).T)
    bs, be = _segments(b.simplify(0.01) if not b.is_empty else b)
    if len(bs) == 0:
        miss = np.ones(len(s), bool)
    else:
        tree = shapely.STRtree(shapely.linestrings(np.stack([bs, be], axis=1)))
        mids = shapely.points((s + e) / 2)
        hit = tree.query_nearest(mids, max_distance=eps, all_matches=False)[0]
        miss = np.ones(len(s), bool)
        miss[hit] = False
    length = float(lengths[miss].sum())
    if length <= 1e-6:
        return 0.0, EMPTY
    geom = shapely.line_merge(shapely.multilinestrings(
        shapely.linestrings(np.stack([s[miss], e[miss]], axis=1))))
    return length, geom


SEAM = 0.6   # gaps narrower than 2 * SEAM inside one colour's area are seams, not edges


@dataclass
class OutlineOptions(LineOptions):
    # fill edges are reconstructed (gap closing, corner rounding), so they carry a
    # little more noise than drawn lines: a correct 5-piece VODA leaves ~2.6 steps,
    # a hole 3 steps off ~190, a filled circle one step too big ~30
    abs_tol: float = 3.0
    rel_tol: float = 0.003


def compare_outlines(ref: Visible, sub: Visible, opt: LineOptions = OutlineOptions()) -> LineResult:
    """Edges of the filled areas, per colour, compared like lines: a hole 3 steps
    off or a filled circle one step too big moves an edge by more than eps.
    (Area comparison alone hides such errors behind its slack.)"""
    def edges(v: Visible) -> Visible:
        lines = {}
        for c, g in v.regions.items():
            if g.is_empty:
                continue
            # an area filled in several pieces leaves hairline seams where the pieces
            # meet (on screen they're the same colour): close them before taking edges
            g = g.buffer(SEAM, quad_segs=2).buffer(-SEAM, quad_segs=2)
            b = _lines_only(g.boundary) if not g.is_empty else EMPTY
            if b.length > 1e-6:
                lines[c] = b
        return Visible({}, lines, v.background, v.exact)
    return compare_lines(edges(ref), edges(sub), opt)


def compare_lines(ref: Visible, sub: Visible, opt: LineOptions = LineOptions()) -> LineResult:
    colors = set(ref.lines) | set(sub.lines)
    total = bad = 0.0
    per_color, missing, extra = {}, {}, {}
    for c in colors:
        a, b = ref.lines.get(c, EMPTY), sub.lines.get(c, EMPTY)
        miss_len, miss = _unmatched(a, b, opt.eps)
        ext_len, ext = _unmatched(b, a, opt.eps)
        total += a.length + b.length
        bad += miss_len + ext_len
        if miss_len > 1e-6:
            missing[c] = miss
        if ext_len > 1e-6:
            extra[c] = ext
        if miss_len > 1e-6 or ext_len > 1e-6:
            per_color["%d,%d,%d" % c] = {"ref_length": round(a.length, 1), "sub_length": round(b.length, 1),
                                         "missing": round(miss_len, 2), "extra": round(ext_len, 2)}
    allowed = max(opt.abs_tol, opt.rel_tol * total)
    score = 1.0 if total == 0 else max(0.0, 1 - bad / total)
    return LineResult(bad <= allowed, score, {
        "length_ref": round(sum(g.length for g in ref.lines.values()), 1),
        "length_sub": round(sum(g.length for g in sub.lines.values()), 1),
        "missing": round(sum(g.length for g in missing.values()), 2),
        "extra": round(sum(g.length for g in extra.values()), 2),
        "allowed": round(allowed, 2), "colors": per_color}, missing, extra)
