"""SVG pictures of visible drawings (vector.Visible) and of their differences."""

from __future__ import annotations

from shapely.geometry.base import BaseGeometry

from .vector import LineResult, Visible

MARGIN = 12.0
GREY = "#b9bcc2"
MISSING = "#d32f2f"
EXTRA = "#1e5fd8"


def _rgb(c) -> str:
    return "#%02x%02x%02x" % tuple(int(v) for v in c)


class Frame:
    """Maps turtle coordinates (y up) to SVG coordinates (y down) for a common view."""

    def __init__(self, *visibles: Visible):
        boxes = [v.bounds() for v in visibles if v.bounds()]
        if boxes:
            x0 = min(b[0] for b in boxes); y0 = min(b[1] for b in boxes)
            x1 = max(b[2] for b in boxes); y1 = max(b[3] for b in boxes)
        else:
            x0 = y0 = -50.0; x1 = y1 = 50.0
        self.x0, self.y1 = x0 - MARGIN, y1 + MARGIN
        self.w = max(x1 - x0 + 2 * MARGIN, 40.0)
        self.h = max(y1 - y0 + 2 * MARGIN, 40.0)

    def pt(self, x, y) -> str:
        return f"{x - self.x0:.2f},{self.y1 - y:.2f}"

    def open(self, bg) -> str:
        return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.w:.2f} {self.h:.2f}" '
                f'width="{self.w:.0f}" height="{self.h:.0f}">'
                f'<rect width="100%" height="100%" fill="{_rgb(bg)}"/>')


def _path_lines(g: BaseGeometry, f: Frame) -> str:
    d = []
    for part in getattr(g, "geoms", [g]):
        if part.geom_type == "LineString" and len(part.coords) > 1:
            d.append("M" + " L".join(f.pt(x, y) for x, y in part.coords))
        elif part.geom_type == "MultiLineString":
            d.append(_path_lines(part, f))
    return " ".join(d)


def _path_area(g: BaseGeometry, f: Frame) -> str:
    d = []
    for poly in getattr(g, "geoms", [g]):
        if poly.geom_type != "Polygon" or poly.is_empty:
            continue
        for ring in [poly.exterior, *poly.interiors]:
            d.append("M" + " L".join(f.pt(x, y) for x, y in ring.coords) + " Z")
    return " ".join(d)


def _area(g, f, fill, opacity=1.0) -> str:
    d = _path_area(g, f)
    return f'<path d="{d}" fill="{fill}" fill-opacity="{opacity}" fill-rule="evenodd"/>' if d else ""


def _line(g, f, stroke, width=1.6) -> str:
    d = _path_lines(g, f)
    return (f'<path d="{d}" fill="none" stroke="{stroke}" stroke-width="{width}" '
            f'stroke-linecap="round" stroke-linejoin="round"/>') if d else ""


def drawing(v: Visible, f: Frame) -> str:
    parts = [f.open(v.background)]
    parts += [_area(g, f, _rgb(c)) for c, g in v.regions.items()]
    parts += [_line(g, f, _rgb(c)) for c, g in v.lines.items()]
    return "".join(parts) + "</svg>"


def difference(ref: Visible, sub: Visible, lines: LineResult, f: Frame) -> str:
    """Grey = matches, red = in the expected drawing only, blue = in the submission only."""
    parts = [f.open((255, 255, 255))]
    for c, g in ref.regions.items():
        parts.append(_area(g, f, GREY, 0.35))
    for c in set(ref.regions) | set(sub.regions):
        a, b = ref.regions.get(c), sub.regions.get(c)
        if a is not None and not a.is_empty:
            parts.append(_area(a if b is None else a.difference(b), f, MISSING, 0.55))
        if b is not None and not b.is_empty:
            parts.append(_area(b if a is None else b.difference(a), f, EXTRA, 0.55))
    for g in ref.lines.values():
        parts.append(_line(g, f, GREY, 1.4))
    for g in lines.missing.values():
        parts.append(_line(g, f, MISSING, 2.6))
    for g in lines.extra.values():
        parts.append(_line(g, f, EXTRA, 2.6))
    return "".join(parts) + "</svg>"
