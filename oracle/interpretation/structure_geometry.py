"""Oracle — Wall and Grid Geometry (architectural facts read from linework)

Purpose:
    Turns the loose linework of a plan into things an engineer can look at and approve: WALL SEGMENTS (a wall drawn as two parallel lines: its
    rectangle, so its centre line, length and thickness) and GRID AXES (a long grid line with the label written at its end). Nothing here says
    a wall carries load or that a grid is structural: it is what the drawing shows, measured.

Role in Oracle:
    Stage 6 support. A layer name says "wall"; on its own it can only give one lump of linework per floor. Pairing the parallel lines gives each wall
    its own place, thickness and length, so the structural side can talk about "the 225 mm wall on grid B between 3 and 4" instead of "2,769 lines".
    Each segment keeps the identifiers of the lines it was measured from (nothing is discarded; the aggregated layer observation still exists).

    The rules are deliberately plain and stated here: two straight lines are a wall when they are parallel to a drawing axis, between 75 and 600 mm
    apart, overlap for at least 150 mm, no other line lies between them over that overlap, and each is the nearest line to the other. Touching lines on
    the same axis are joined first, so a wall drawn as several pieces is one line. A rectangle found twice (a squat block is "wall" both ways) is kept
    once. Diagonal and curved walls, and plans drawn rotated in the sheet, are not read here: they stay as the aggregated layer observation.

Dependencies:
    oracle.ingestion.drawing.DrawnEntity (attribute access only); standard library.

Consumers:
    oracle.interpretation.observations; tests.

Status:
    Interpretation (Phase 4 support).

Migration/Notes:
    All lengths in the interpreter's file units; thickness limits are given in millimetres and converted with the unit factor.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

THICKNESS_MIN_MM = 75.0
THICKNESS_MAX_MM = 600.0
OVERLAP_MIN_MM = 150.0
_TOL_MM = 1.0


@dataclass(frozen=True)
class WallSegment:
    box: tuple                    # (x0, y0, x1, y1) in file units
    axis: str                     # "h" (runs along x) or "v" (runs along y)
    thickness: float              # file units
    length: float                 # file units
    entity_ids: tuple

    def rectangle(self) -> list:
        x0, y0, x1, y1 = self.box
        return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


@dataclass(frozen=True)
class GridAxis:
    start: tuple
    end: tuple
    label: Optional[str]
    entity_ids: tuple


def _edges(entity) -> list:
    """Straight edges of a LINE or POLYLINE as ((x1, y1), (x2, y2))."""
    pts = list(entity.points)
    if entity.kind == "LINE" and len(pts) >= 2:
        return [(pts[0], pts[-1])]
    if entity.kind == "POLYLINE" and len(pts) >= 2:
        edges = [(pts[i], pts[i + 1]) for i in range(len(pts) - 1)]
        if entity.closed and len(pts) > 2:
            edges.append((pts[-1], pts[0]))
        return edges
    return []


def _axis_segments(entities, tol: float) -> tuple:
    horizontal, vertical = [], []
    for e in entities:
        for (x1, y1), (x2, y2) in _edges(e):
            if abs(y1 - y2) <= tol and abs(x1 - x2) > tol:
                horizontal.append(((y1 + y2) / 2.0, min(x1, x2), max(x1, x2), [e.id]))
            elif abs(x1 - x2) <= tol and abs(y1 - y2) > tol:
                vertical.append(((x1 + x2) / 2.0, min(y1, y2), max(y1, y2), [e.id]))
    return horizontal, vertical


def _join(segments: list, tol: float) -> list:
    """Segments on the same line (within the tolerance) that touch or overlap become one."""
    lines: list = []                                            # [[c, [segments]]]
    for seg in sorted(segments, key=lambda s: s[0]):
        if lines and abs(seg[0] - lines[-1][0]) <= tol:
            lines[-1][1].append(seg)
        else:
            lines.append([seg[0], [seg]])
    out = []
    for c, group in lines:
        current = None
        for _c, a, b, ids in sorted(group, key=lambda s: s[1]):
            if current is not None and a <= current[2] + tol:
                current = (c, current[1], max(current[2], b), current[3] + list(ids))
            else:
                if current is not None:
                    out.append(current)
                current = (c, a, b, list(ids))
        out.append(current)
    return out


def _pairs(segments: list, tol: float, t_min: float, t_max: float, overlap_min: float, axis: str) -> list:
    """Parallel segments that face each other at a wall-like distance, mutually nearest, with nothing between them."""
    segs = _join(segments, tol)
    segs.sort(key=lambda s: s[0])

    def overlap(p, q):
        return min(p[2], q[2]) - max(p[1], q[1])

    def nearest(i: int, direction: int) -> Optional[int]:
        p, best = segs[i], None
        j = i + direction
        while 0 <= j < len(segs):
            q = segs[j]
            gap = (q[0] - p[0]) * direction
            if gap > t_max + tol:
                break
            if gap > tol and overlap(p, q) >= overlap_min:
                if best is None:
                    best = j
                elif abs(q[0] - segs[best][0]) <= tol and overlap(p, q) > overlap(p, segs[best]):
                    best = j
                else:
                    break                               # a nearer line already faces it; anything further has something between
            j += direction
        return best

    found = []
    for i, p in enumerate(segs):
        j = nearest(i, +1)
        if j is None or nearest(j, -1) != i:
            continue
        q = segs[j]
        t = q[0] - p[0]
        if t_min <= t <= t_max:
            a, b = max(p[1], q[1]), min(p[2], q[2])
            box = (a, p[0], b, q[0]) if axis == "h" else (p[0], a, q[0], b)
            found.append(WallSegment(box, axis, t, b - a, tuple(dict.fromkeys(p[3] + q[3]))))
    return found


def _iou(a: tuple, b: tuple) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    inter = w * h
    return inter / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter)


def wall_segments(entities, unit_factor: float) -> list:
    """Walls drawn as two parallel lines, from the linework of the wall layers of ONE plan. Deterministic; nothing is discarded from the drawing."""
    tol = _TOL_MM / unit_factor
    horizontal, vertical = _axis_segments(entities, tol)
    kw = dict(tol=tol, t_min=THICKNESS_MIN_MM / unit_factor, t_max=THICKNESS_MAX_MM / unit_factor, overlap_min=OVERLAP_MIN_MM / unit_factor)
    found = _pairs(horizontal, axis="h", **kw) + _pairs(vertical, axis="v", **kw)
    found.sort(key=lambda s: (-s.length, s.box))
    kept: list = []
    for s in found:                                              # a squat block pairs both ways: keep the reading along its long side
        if not any(_iou(s.box, k.box) > 0.8 for k in kept):
            kept.append(s)
    return _merge_runs(sorted(kept, key=lambda s: (s.axis, s.box)), tol)


def _merge_runs(segments: list, tol: float) -> list:
    """Wall pieces that abut end to end with the same thickness and lines are one run."""
    out: list = []
    for s in segments:
        if out:
            last = out[-1]
            same = last.axis == s.axis and abs(last.thickness - s.thickness) <= tol
            if same and s.axis == "h" and abs(last.box[1] - s.box[1]) <= tol and abs(last.box[3] - s.box[3]) <= tol and s.box[0] <= last.box[2] + tol:
                out[-1] = WallSegment((last.box[0], last.box[1], max(last.box[2], s.box[2]), last.box[3]), "h", last.thickness,
                                      max(last.box[2], s.box[2]) - last.box[0], tuple(dict.fromkeys(last.entity_ids + s.entity_ids)))
                continue
            if same and s.axis == "v" and abs(last.box[0] - s.box[0]) <= tol and abs(last.box[2] - s.box[2]) <= tol and s.box[1] <= last.box[3] + tol:
                out[-1] = WallSegment((last.box[0], last.box[1], last.box[2], max(last.box[3], s.box[3])), "v", last.thickness,
                                      max(last.box[3], s.box[3]) - last.box[1], tuple(dict.fromkeys(last.entity_ids + s.entity_ids)))
                continue
        out.append(s)
    return out


def grid_axes(lines, labels, unit_factor: float) -> list:
    """Long axis-parallel grid lines with the nearest short label near an end. `lines` are drawn entities on grid layers, `labels` are text
    entities on grid layers (any of them may be missing: an axis without a label is still an axis)."""
    tol = _TOL_MM / unit_factor
    horizontal, vertical = _axis_segments(lines, tol)
    longest = max([b - a for _c, a, b, _i in horizontal + vertical], default=0.0)
    if longest <= 0:
        return []
    out = []
    for axis, segs in (("h", horizontal), ("v", vertical)):
        for c, a, b, ids in _join(segs, tol):
            if (b - a) < 0.4 * longest:
                continue                                          # a tick, a bubble stem or a short mark, not an axis
            start, end = ((a, c), (b, c)) if axis == "h" else ((c, a), (c, b))
            label = _label_near(labels, start, end, unit_factor)
            out.append(GridAxis(start, end, label[0] if label else None, tuple(dict.fromkeys(ids)) + ((label[1],) if label else ())))
    return sorted(out, key=lambda g: (g.start[1] == g.end[1], g.start, g.end))


def _label_near(labels, start, end, unit_factor: float):
    best = None
    for t in labels:
        text = (t.text or "").strip()
        if not text or len(text) > 4:
            continue
        reach = max(3000.0 / unit_factor, 3.0 * (t.height or 0.0))
        d = min(_dist(t.centre, start), _dist(t.centre, end))
        if d <= reach and (best is None or d < best[0]):
            best = (d, text, t.id)
    return (best[1], best[2]) if best else None


def _dist(p, q) -> float:
    return ((p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2) ** 0.5
