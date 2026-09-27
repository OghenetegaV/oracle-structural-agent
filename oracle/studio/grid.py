"""Oracle Studio — Structural Grid

Purpose:
    Reads the structural grid of one plan: the grid lines the architect drew and the labels in their
    bubbles. A drawing with no grid gets one derived from its main wall lines (labelled 1, 2, 3...
    left to right and A, B, C... top to bottom, and marked as derived). Also measures, for every grid
    segment between two neighbouring intersections, how much of it has a wall along it, and finds the
    stair zones: the facts a framing decision rests on.

Role in Oracle:
    Everything Studio places is snapped to this grid: columns sit on intersections, beams run along
    grid segments, slabs fill grid bays. That is what keeps an AI-proposed GA geometrically exact.

Dependencies:
    oracle.studio.sheet. Standard library.

Consumers:
    oracle.studio.project, oracle.studio.ga, oracle.studio.ai, oracle.studio.raster, tests.

Status:
    Oracle Studio.

Migration/Notes:
    Orthogonal grids only (a skewed or radial grid is reported and falls back to a derived grid).
    Positions are plan-local millimetres.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Optional

from .sheet import PlanView, Sheet

MERGE_MM = 30.0
MIN_AXIS_MM = 2000.0
WALL_OFFSET_MM = 320.0          # a wall face this close to a grid line counts as a wall along it


@dataclass
class Axis:
    label: str
    orient: str                     # "V": vertical line at x = pos; "H": horizontal line at y = pos
    pos: float
    lo: float
    hi: float

    def to_dict(self) -> dict:
        return {"label": self.label, "orient": self.orient, "pos": round(self.pos, 1), "lo": round(self.lo), "hi": round(self.hi)}


@dataclass
class Grid:
    v: list                         # Axis, left to right
    h: list                         # Axis, bottom to top
    source: str                     # "drawn" | "derived"
    alpha_first: str = "H"          # which orientation's label comes first in a reference ("B/3")
    notes: list = field(default_factory=list)

    # --- references ----------------------------------------------------------------------------------------

    def ref(self, i: int, j: int) -> str:
        """The name of the intersection of vertical axis i and horizontal axis j."""
        a, b = self.v[i].label, self.h[j].label
        return f"{b}/{a}" if self.alpha_first == "H" else f"{a}/{b}"

    def parse(self, ref: str) -> Optional[tuple]:
        for i in range(len(self.v)):
            for j in range(len(self.h)):
                if self.ref(i, j) == ref:
                    return (i, j)
        return None

    def node(self, i: int, j: int) -> tuple:
        return (self.v[i].pos, self.h[j].pos)

    def all_refs(self) -> list:
        return [self.ref(i, j) for j in range(len(self.h) - 1, -1, -1) for i in range(len(self.v))]

    def bay_name(self, i: int, j: int) -> str:
        """The bay between vertical axes i, i+1 and horizontal axes j, j+1."""
        return f"{self.h[j + 1].label}-{self.h[j].label}/{self.v[i].label}-{self.v[i + 1].label}"

    def locate(self, x: float, y: float) -> Optional[tuple]:
        """The bay (i, j) containing a point, or None when it is outside the grid."""
        i = next((k for k in range(len(self.v) - 1) if self.v[k].pos <= x <= self.v[k + 1].pos), None)
        j = next((k for k in range(len(self.h) - 1) if self.h[k].pos <= y <= self.h[k + 1].pos), None)
        return None if i is None or j is None else (i, j)

    def insert(self, orient: str, pos: float, label: Optional[str] = None) -> int:
        """Add a grid line (e.g. an intermediate line "1a" for a beam where the drawing has none). Returns its
        index. References to existing intersections do not change; the caller remaps anything stored by bay or
        by segment across the new line."""
        axes = self.v if orient == "V" else self.h
        k = next((n for n, a in enumerate(axes) if a.pos > pos), len(axes))
        if label is None:
            base = axes[k - 1].label if k > 0 else axes[0].label
            taken = {a.label for a in self.v + self.h}
            label = next(f"{base}{s}" for s in "abcdefghjkmnpqrstuvwxyz" if f"{base}{s}" not in taken)
        lo, hi = min(a.lo for a in axes), max(a.hi for a in axes)
        axes.insert(k, Axis(label, orient, round(pos, 1), lo, hi))
        return k

    def to_dict(self) -> dict:
        return {"v": [a.to_dict() for a in self.v], "h": [a.to_dict() for a in self.h], "source": self.source,
                "alpha_first": self.alpha_first, "notes": self.notes}

    @classmethod
    def from_dict(cls, d: dict) -> "Grid":
        return cls([Axis(**a) for a in d["v"]], [Axis(**a) for a in d["h"]], d["source"], d.get("alpha_first", "H"),
                   list(d.get("notes", [])))


# --- extraction ------------------------------------------------------------------------------------------------

def _segments(sheet: Sheet, plan: PlanView, classes: set) -> list:
    """Straight segments ((x1, y1), (x2, y2)) in plan-local mm from LINE and polyline entities."""
    out = []
    for e in sheet.entities_in(plan, classes):
        if e.kind not in ("LINE", "LWPOLYLINE", "POLYLINE") or len(e.points) < 2:
            continue
        pts = [sheet.to_local(plan, p[0], p[1]) for p in e.points]
        if e.closed and len(pts) > 2:
            pts.append(pts[0])
        out.extend(zip(pts, pts[1:]))
    return out


def _orthogonal(segments: list, min_len: float) -> tuple:
    """(vertical, horizontal) as (pos, lo, hi, length) for segments within ~0.3 degrees of the axes."""
    vert, hor = [], []
    for (x1, y1), (x2, y2) in segments:
        dx, dy = abs(x2 - x1), abs(y2 - y1)
        length = (dx * dx + dy * dy) ** 0.5
        if length < min_len:
            continue
        if dx <= 0.005 * length:
            vert.append(((x1 + x2) / 2, min(y1, y2), max(y1, y2), length))
        elif dy <= 0.005 * length:
            hor.append(((y1 + y2) / 2, min(x1, x2), max(x1, x2), length))
    return vert, hor


def _merge(lines: list, tol: float) -> list:
    """Collinear lines at (nearly) one position become one (pos, lo, hi)."""
    out = []
    for pos, lo, hi, _len in sorted(lines):
        if out and abs(pos - out[-1][0]) <= tol:
            p, l, h = out[-1]
            out[-1] = (p, min(l, lo), max(h, hi))
        else:
            out.append((pos, lo, hi))
    return out


def _label_texts(sheet: Sheet, plan: PlanView) -> list:
    """Short texts (grid-bubble sized) inside the plan, plan-local: (x, y, text, height). Texts on grid
    layers only, when there are any; otherwise every short text (and the labelling is looser)."""
    on_grid, other = [], []
    for layer, x, y, text, height, _rot in sheet.linework.texts:
        t = text.strip()
        if not t or len(t) > 4 or not sheet._inside(plan, (x, y, x, y), margin=0.04):
            continue
        lx, ly = sheet.to_local(plan, x, y)
        item = (lx, ly, t, height * sheet.factor)
        cls = sheet.layer_class.get(layer)
        if cls in ("grid", "grid_label"):
            on_grid.append(item)
        elif cls not in ("dimension",) and len(t) <= 3 and not re.fullmatch(r"\d{3,}", t):
            other.append(item)
    if on_grid:
        return on_grid
    has_heads = any(e.kind in ("INSERT", "CIRCLE") for e in sheet.entities_in(plan, {"grid_label"}))
    return [] if has_heads else other


def _labels_for(axes: list, orient: str, texts: list) -> list:
    """The bubble label of each axis: the short text just beyond one of its ends and nearly on its line."""
    labels = []
    for pos, lo, hi in axes:
        votes: Counter = Counter()
        best: dict = {}
        for tx, ty, t, th in texts:
            across, along = (tx, ty) if orient == "V" else (ty, tx)
            reach = max(1500.0, 4 * th)
            off = abs(across + (th * 0.3 if orient == "V" else th * 0.5) - pos)
            if off > max(900.0, 2.5 * th):
                continue
            beyond = along - hi if along > hi else lo - along if along < lo else -1.0
            if beyond < -th * 2 or beyond > reach:
                continue
            d = off + max(beyond, 0.0) * 0.2
            votes[t] += 1
            best[t] = min(best.get(t, 1e18), d)
        if votes:
            labels.append(min(votes, key=lambda t: (-votes[t], best[t])))
        else:
            labels.append(None)
    return labels


def _drop_stray(axes: list, labels: list) -> tuple:
    """Lines within 600 mm of each other are one axis: an unlabelled one next to a labelled one is a
    construction or duplicate line and goes; two unlabelled ones become one line between them."""
    items = [[a, lab] for a, lab in zip(axes, labels)]
    keep = []
    for a, lab in items:
        if keep and a[0] - keep[-1][0][0] < 600.0 and (lab is None or keep[-1][1] is None):
            prev = keep[-1]
            if prev[1] is None and lab is None:
                prev[0] = ((prev[0][0] + a[0]) / 2, min(prev[0][1], a[1]), max(prev[0][2], a[2]))
            elif prev[1] is None:
                keep[-1] = [a, lab]
            continue
        keep.append([a, lab])
    return [k[0] for k in keep], [k[1] for k in keep]


def _alpha(label: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z]+'*", label or ""))


def _fill_labels(labels: list, orient: str) -> tuple:
    """(labels, how many were made up). With no readable label at all, the conventional names:
    1, 2, 3... left to right and A, B, C... top to bottom."""
    if not any(labels):
        n = len(labels)
        return ([str(k + 1) for k in range(n)] if orient == "V" else list(reversed(_letters(n)))), n
    seen: Counter = Counter()
    out, made = [], 0
    for k, lab in enumerate(labels, start=1):
        if not lab:
            lab, made = f"{orient}{k}", made + 1
        seen[lab] += 1
        out.append(lab if seen[lab] == 1 else lab + "'" * (seen[lab] - 1))
    return out, made


def extract_grid(sheet: Sheet, plan: PlanView) -> Grid:
    segs = _segments(sheet, plan, {"grid"})
    vert, hor = _orthogonal(segs, MIN_AXIS_MM)
    skewed = sum(1 for (x1, y1), (x2, y2) in segs if ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5 >= MIN_AXIS_MM) - len(vert) - len(hor)
    v, h = _merge(vert, MERGE_MM), _merge(hor, MERGE_MM)
    if len(v) >= 2 and len(h) >= 2:
        texts = _label_texts(sheet, plan)
        v, vraw = _drop_stray(v, _labels_for(v, "V", texts))
        h, hraw = _drop_stray(h, _labels_for(h, "H", texts))
        vl, vmade = _fill_labels(vraw, "V")
        hl, hmade = _fill_labels(hraw, "H")
        grid = Grid([Axis(l, "V", p, lo, hi) for (p, lo, hi), l in zip(v, vl)],
                    [Axis(l, "H", p, lo, hi) for (p, lo, hi), l in zip(h, hl)], "drawn")
        grid.alpha_first = "H" if (sum(map(_alpha, hl)) >= sum(map(_alpha, vl))) else "V"
        if skewed > 2:
            grid.notes.append(f"{skewed} grid line(s) are not horizontal or vertical and were ignored.")
        if vmade == len(vl) and hmade == len(hl):
            grid.notes.append("The grid bubbles have no readable labels, so the grid was named 1, 2, 3... and A, B, C...")
        elif vmade + hmade:
            grid.notes.append(f"{vmade + hmade} grid line(s) had no readable bubble label and were given a temporary name.")
        return grid
    grid = derive_grid(sheet, plan)
    if segs:
        grid.notes.insert(0, "The drawn grid could not be read as an orthogonal grid, so one was derived from the walls.")
    return grid


def derive_grid(sheet: Sheet, plan: PlanView) -> Grid:
    """A grid on the main wall lines: wall faces a wall-thickness apart become one centre line."""
    vert, hor = _orthogonal(_segments(sheet, plan, {"wall", "wall_external", "wall_internal"}), 900.0)

    def cluster(lines: list) -> list:
        out, cur = [], []
        for line in sorted(lines):
            if cur and line[0] - cur[-1][0] > 350.0:
                out.append(cur)
                cur = []
            cur.append(line)
        if cur:
            out.append(cur)
        axes = []
        for c in out:
            total = sum(l[3] for l in c)
            if total < 3000.0:
                continue
            pos = sum(l[0] * l[3] for l in c) / total
            axes.append((pos, min(l[1] for l in c), max(l[2] for l in c), total))
        # neighbours closer than 1.2 m are one line of structure: keep the stronger
        kept = []
        for a in axes:
            if kept and a[0] - kept[-1][0] < 1200.0:
                if a[3] > kept[-1][3]:
                    kept[-1] = a
            else:
                kept.append(a)
        return kept

    v, h = cluster(vert), cluster(hor)
    if len(v) < 2 or len(h) < 2:
        w, d = sheet.local_size(plan)
        v = [(0.0, 0.0, d, 0), (w, 0.0, d, 0)]
        h = [(0.0, 0.0, w, 0), (d, 0.0, w, 0)]
        note = "No usable grid or wall lines were found; a boundary grid was used. Draw or check the grid."
    else:
        note = "The drawing has no structural grid, so one was derived from the main wall lines. Check it."
    xlo, xhi = min(a[0] for a in v), max(a[0] for a in v)
    ylo, yhi = min(a[0] for a in h), max(a[0] for a in h)
    letters = _letters(len(h))
    return Grid([Axis(str(k + 1), "V", a[0], ylo, yhi) for k, a in enumerate(v)],
                [Axis(letters[len(h) - 1 - k], "H", a[0], xlo, xhi) for k, a in enumerate(h)],
                "derived", "H", [note])


def _letters(n: int) -> list:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ"          # I and O are skipped, as on drawings
    out = []
    for k in range(n):
        out.append(alphabet[k % len(alphabet)] + ("'" * (k // len(alphabet))))
    return out


# --- what lies along the grid ----------------------------------------------------------------------------------

@dataclass
class PlanFacts:
    """Wall coverage of every grid segment, stair zones and room names, for one plan on one grid."""
    wall_v: dict                    # (i, j) -> fraction of the segment on vertical axis i between h[j], h[j+1]
    wall_h: dict                    # (i, j) -> fraction of the segment on horizontal axis j between v[i], v[i+1]
    walls: list                     # wall segments, plan-local mm
    stairs: list                    # (x1, y1, x2, y2) zones
    rooms: list                     # (x, y, text)


def _covered(intervals: list, lo: float, hi: float) -> float:
    if hi <= lo:
        return 0.0
    total, cur_lo, cur_hi = 0.0, None, None
    for a, b in sorted((max(a, lo), min(b, hi)) for a, b in intervals if b > lo and a < hi):
        if cur_hi is None or a > cur_hi:
            if cur_hi is not None:
                total += cur_hi - cur_lo
            cur_lo, cur_hi = a, b
        else:
            cur_hi = max(cur_hi, b)
    if cur_hi is not None:
        total += cur_hi - cur_lo
    return total / (hi - lo)


def plan_facts(sheet: Sheet, plan: PlanView, grid: Grid, shift: tuple = (0.0, 0.0)) -> PlanFacts:
    """`shift` moves this plan's coordinates onto the grid's (for a plan read on another level's grid)."""
    sx, sy = shift
    walls = [((a[0] + sx, a[1] + sy), (b[0] + sx, b[1] + sy))
             for a, b in _segments(sheet, plan, {"wall", "wall_external", "wall_internal"})]
    vert, hor = _orthogonal(walls, 150.0)
    wall_v, wall_h = {}, {}
    for i, ax in enumerate(grid.v):
        near = [(lo, hi) for pos, lo, hi, _ in vert if abs(pos - ax.pos) <= WALL_OFFSET_MM]
        for j in range(len(grid.h) - 1):
            wall_v[(i, j)] = round(_covered(near, grid.h[j].pos, grid.h[j + 1].pos), 2)
    for j, ax in enumerate(grid.h):
        near = [(lo, hi) for pos, lo, hi, _ in hor if abs(pos - ax.pos) <= WALL_OFFSET_MM]
        for i in range(len(grid.v) - 1):
            wall_h[(i, j)] = round(_covered(near, grid.v[i].pos, grid.v[i + 1].pos), 2)
    boxes = []
    for e in sheet.entities_in(plan, {"stair", "lift", "ramp"}):
        (x1, y1), (x2, y2) = sheet.to_local(plan, e.box[0], e.box[1]), sheet.to_local(plan, e.box[2], e.box[3])
        boxes.append([x1 + sx, y1 + sy, x2 + sx, y2 + sy])
    stairs = _union_boxes(boxes, 300.0)
    stairs = [b for b in stairs if (b[2] - b[0]) > 1500 and (b[3] - b[1]) > 1500]
    rooms = []
    for _layer, x, y, text, _h, _r in sheet.linework.texts:
        t = " ".join(text.split())
        if len(t) < 4 or sum(ch.isalpha() for ch in t) < 4 or not sheet._inside(plan, (x, y, x, y), margin=0.0):
            continue
        lx, ly = sheet.to_local(plan, x, y)
        rooms.append((lx + sx, ly + sy, t[:40]))
    return PlanFacts(wall_v, wall_h, walls, stairs, rooms)


def _union_boxes(boxes: list, grow: float) -> list:
    boxes = [list(b) for b in boxes]
    merged = True
    while merged:
        merged = False
        out = []
        for b in boxes:
            for o in out:
                if b[0] - grow <= o[2] and o[0] - grow <= b[2] and b[1] - grow <= o[3] and o[1] - grow <= b[3]:
                    o[0], o[1], o[2], o[3] = min(o[0], b[0]), min(o[1], b[1]), max(o[2], b[2]), max(o[3], b[3])
                    merged = True
                    break
            else:
                out.append(b)
        boxes = out
    return [tuple(round(v) for v in b) for b in boxes]


def align_to(grid: Grid, other: Grid, tol: float = 60.0) -> Optional[tuple]:
    """The shift that moves `other`'s coordinates onto `grid`'s: from the axes they share by label when
    the labels were read from the drawing, otherwise the offset that lands the most axes on each other."""
    if grid.source == "drawn" and other.source == "drawn" and not _made_up(grid) and not _made_up(other):
        dx = sorted(a.pos - b.pos for a in grid.v for b in other.v if a.label == b.label)
        dy = sorted(a.pos - b.pos for a in grid.h for b in other.h if a.label == b.label)
        if len(dx) >= 2 and len(dy) >= 2:
            return (dx[len(dx) // 2], dy[len(dy) // 2])

    def best(mine: list, theirs: list) -> Optional[float]:
        scored = []
        for a in mine:
            for b in theirs:
                d = a.pos - b.pos
                hits = sum(1 for t in theirs if any(abs(t.pos + d - m.pos) <= tol for m in mine))
                scored.append((-hits, abs(d), d))
        if not scored:
            return None
        scored.sort()
        return scored[0][2] if -scored[0][0] >= min(2, len(theirs)) else None

    dx, dy = best(grid.v, other.v), best(grid.h, other.h)
    return None if dx is None or dy is None else (dx, dy)


def _made_up(grid: Grid) -> bool:
    return any("no readable labels" in n for n in grid.notes)
