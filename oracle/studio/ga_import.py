"""Oracle Studio — Using an Existing GA

Purpose:
    Recognises a drawing that is already a structural General Arrangement (views titled "General
    Arrangement" or "Framing Plan", column and beam layers, and little or no architecture), so Studio can
    ask the engineer whether to use it or to create a new GA from the architecture. When they choose to
    use it, reads it into Studio's GA model: each GA view becomes a framing level; columns snap to grid
    intersections, beams to the grid segments they run along, and bays with beams on all four sides
    become slab (unless the bay is marked as a void). Everything read is tagged as coming from the drawing.

Role in Oracle:
    The second way into Studio's GA (the first is Claude laying one out from the architecture). What comes
    in is then checked, analysed in STAAD.Pro and designed exactly like any other GA.

Dependencies:
    oracle.studio.sheet, grid, ga.

Consumers:
    oracle.studio.project, oracle.studio.server, tests.

Status:
    Oracle Studio.

Migration/Notes:
    Sizes drawn on the GA are not taken over: every member starts at the standard initial size, as the
    engineer asked, and the design sets the real ones. Off-grid columns and beams are reported, not
    imported.
"""

from __future__ import annotations

import re
from typing import Optional

from .ga import LevelGA

GA_TITLE = re.compile(r"GENERAL\s+ARRANGEMENT|\bG\.?\s?A\.?\b|FRAMING|STRUCTURAL\s+(LAYOUT|PLAN)|BEAM\s+LAYOUT|SLAB\s+LAYOUT", re.I)
ARCH_CLASSES = {"wall", "wall_external", "wall_internal", "door", "window", "furniture", "sanitary", "casework"}
SNAP_COLUMN_MM = 600.0
SNAP_BEAM_MM = 450.0


def detect_ga(sheet) -> Optional[dict]:
    """A description of why this drawing looks like a GA already, or None."""
    counts: dict = {}
    for e in sheet.document.entities:
        cls = sheet.layer_class.get(e.layer, "")
        counts[cls] = counts.get(cls, 0) + 1
    columns, beams = counts.get("column", 0), counts.get("beam", 0)
    arch = sum(counts.get(c, 0) for c in ARCH_CLASSES)
    titled = [v.title for v in sheet.views if GA_TITLE.search(v.title or "")]
    structural = columns + beams
    reasons = []
    if titled:
        reasons.append(f"{len(titled)} view{'s are' if len(titled) != 1 else ' is'} titled as a GA ({', '.join(titled[:3])})")
    if beams >= 5 and columns >= 4:
        reasons.append(f"it has {columns} column and {beams} beam drawing elements on structural layers")
    if arch < max(structural, 1) * 0.5:
        reasons.append("it has almost no walls, doors or windows" if arch else "it has no walls, doors or windows")
    score = (2 if titled else 0) + (2 if beams >= 5 and columns >= 4 else 0) + (1 if arch < max(structural, 1) * 0.5 else 0)
    if score < 3 or beams < 3:
        return None
    return {"reasons": reasons, "views": titled, "columns": columns, "beams": beams, "architecture": arch}


def ga_views(sheet) -> list:
    """The views to read as framing levels: those titled as GAs, else every plan."""
    titled = [v for v in sheet.views if GA_TITLE.search(v.title or "") and v.kind in ("floor", "roof", "other_plan")]
    return titled or [v for v in sheet.views if v.kind in ("floor", "roof", "other_plan")]


def _crossed(region: list, g, crosses: list) -> bool:
    """A diagonal running (near enough) corner to corner across the area's bounding box marks it as open."""
    x0 = min(g.v[i].pos for i, _ in region)
    x1 = max(g.v[i + 1].pos for i, _ in region)
    y0 = min(g.h[j].pos for _, j in region)
    y1 = max(g.h[j + 1].pos for _, j in region)
    tol = max(400.0, 0.1 * min(x1 - x0, y1 - y0))
    corners = ((x0, y0), (x1, y1), (x0, y1), (x1, y0))
    near = lambda p, c: abs(p[0] - c[0]) <= tol and abs(p[1] - c[1]) <= tol  # noqa: E731
    for a, b in crosses:
        for c1, c2 in ((corners[0], corners[1]), (corners[2], corners[3])):
            if (near(a, c1) and near(b, c2)) or (near(a, c2) and near(b, c1)):
                return True
    return False


def _enclosed_bays(g, ga: LevelGA, voids: list, crosses: list = ()) -> int:
    """Slab wherever beams close an area: bays are joined across every edge that has no beam; an area that
    reaches the edge of the grid that way is outside the building, and one with a void marked in it is open."""
    nv, nh = len(g.v) - 1, len(g.h) - 1
    seen: set = set()
    count = 0

    def beam(a, b) -> bool:
        return "~".join(sorted((g.ref(*a), g.ref(*b)))) in ga.beams

    for start in ((i, j) for i in range(nv) for j in range(nh)):
        if start in seen:
            continue
        region, stack, outside = [], [start], False
        seen.add(start)
        while stack:
            i, j = stack.pop()
            region.append((i, j))
            for (di, dj), (a, b) in (((0, -1), ((i, j), (i + 1, j))), ((0, 1), ((i, j + 1), (i + 1, j + 1))),
                                     ((-1, 0), ((i, j), (i, j + 1))), ((1, 0), ((i + 1, j), (i + 1, j + 1)))):
                if beam(a, b):
                    continue
                n = (i + di, j + dj)
                if not (0 <= n[0] < nv and 0 <= n[1] < nh):
                    outside = True
                    continue
                if n not in seen:
                    seen.add(n)
                    stack.append(n)
        if outside:
            continue
        if any(g.v[i].pos < vx < g.v[i + 1].pos and g.h[j].pos < vy < g.h[j + 1].pos for i, j in region for vx, vy in voids):
            continue
        if _crossed(region, g, crosses):
            continue
        for i, j in region:
            ga.slabs[g.bay_name(i, j)] = {"reason": "Enclosed by beams on the existing GA.", "source": "drawing"}
        count += len(region)
    return count


def import_levels(project) -> dict:
    """Read columns, beams and slabs from the drawing into the project's (GA-mode) levels. Returns a report."""
    g = project.grid
    sheet = project.sheet
    report = {"levels": [], "off_grid_columns": 0, "off_grid_beams": 0}
    for lv in project.levels:
        plan = lv.plan
        sx, sy = project.shifts.get(plan.id, (0.0, 0.0))
        ga = LevelGA(lv.ga.plan_id, lv.ga.name, lv.ga.prefix)
        # columns: the centre of each drawn column, snapped to the nearest intersection
        off = 0
        for e in sheet.entities_in(plan, {"column"}):
            cx, cy = sheet.to_local(plan, (e.box[0] + e.box[2]) / 2, (e.box[1] + e.box[3]) / 2)
            cx, cy = cx + sx, cy + sy
            best = None
            for i, a in enumerate(g.v):
                for j, b in enumerate(g.h):
                    d = ((a.pos - cx) ** 2 + (b.pos - cy) ** 2) ** 0.5
                    if d <= SNAP_COLUMN_MM and (best is None or d < best[0]):
                        best = (d, i, j)
            if best is None:
                off += 1
                continue
            ref = g.ref(best[1], best[2])
            ga.columns.setdefault(ref, {"reason": "Drawn on the existing GA.", "source": "drawing"})
        # beams: every straight run on a beam layer, onto the grid segments it covers
        cover: dict = {}
        off_b = 0
        for e in sheet.entities_in(plan, {"beam"}):
            if e.kind not in ("LINE", "LWPOLYLINE", "POLYLINE") or len(e.points) < 2:
                continue
            pts = [sheet.to_local(plan, p[0], p[1]) for p in e.points]
            pts = [(x + sx, y + sy) for x, y in pts]
            if e.closed:
                pts.append(pts[0])
            for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
                length = ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5
                if length < 300:
                    continue
                if abs(x2 - x1) <= 0.03 * length:                    # along a vertical grid line
                    x = (x1 + x2) / 2
                    k = min(range(len(g.v)), key=lambda i: abs(g.v[i].pos - x))
                    if abs(g.v[k].pos - x) > SNAP_BEAM_MM:
                        off_b += 1
                        continue
                    lo, hi = sorted((y1, y2))
                    for j in range(len(g.h) - 1):
                        a, b = g.h[j].pos, g.h[j + 1].pos
                        key = ("V", k, j)
                        cover[key] = cover.get(key, 0.0) + max(0.0, min(hi, b) - max(lo, a)) / (b - a)
                elif abs(y2 - y1) <= 0.03 * length:                  # along a horizontal grid line
                    y = (y1 + y2) / 2
                    k = min(range(len(g.h)), key=lambda j: abs(g.h[j].pos - y))
                    if abs(g.h[k].pos - y) > SNAP_BEAM_MM:
                        off_b += 1
                        continue
                    lo, hi = sorted((x1, x2))
                    for i in range(len(g.v) - 1):
                        a, b = g.v[i].pos, g.v[i + 1].pos
                        key = ("H", k, i)
                        cover[key] = cover.get(key, 0.0) + max(0.0, min(hi, b) - max(lo, a)) / (b - a)
                else:
                    off_b += 1
        for (orient, k, n), frac in cover.items():
            if frac < 0.6:
                continue
            a, b = ((k, n), (k, n + 1)) if orient == "V" else ((n, k), (n + 1, k))
            key = "~".join(sorted((g.ref(*a), g.ref(*b))))
            ga.beams[key] = {"reason": "Drawn on the existing GA.", "source": "drawing"}
        # slabs: bays with a beam on every side, unless marked as a void
        voids = []
        for layer, x, y, text, _h, _r in sheet.linework.texts:
            if re.search(r"\bVOID\b|\bOPEN(ING)?\b|\bSTAIR", text, re.I) and sheet._inside(plan, (x, y, x, y), margin=0.0):
                lx, ly = sheet.to_local(plan, x, y)
                voids.append((lx + sx, ly + sy))
        # the drafting sign for an opening: an X of two diagonals across it
        crosses = []
        for layer, pts in sheet.linework.paths:
            if len(pts) != 2 or sheet.layer_class.get(layer) in ("grid", "grid_label", "dimension", "beam", "column"):
                continue
            (x1, y1), (x2, y2) = (sheet.to_local(plan, *pts[0]), sheet.to_local(plan, *pts[1]))
            dx, dy = abs(x2 - x1), abs(y2 - y1)
            if min(dx, dy) < 800 or not (0.25 < dy / max(dx, 1) < 4):
                continue
            if not sheet._inside(plan, (min(pts[0][0], pts[1][0]), min(pts[0][1], pts[1][1]),
                                        max(pts[0][0], pts[1][0]), max(pts[0][1], pts[1][1])), margin=0.0):
                continue
            crosses.append(((x1 + sx, y1 + sy), (x2 + sx, y2 + sy)))
        slabs = _enclosed_bays(g, ga, voids, crosses)
        if ga.is_roof and not sheet.entities_in(plan, {"slab", "slab_label"}):
            ga.slabs.clear()                    # a roof GA with no slab drawn on it: ring beams under trusses
            slabs = 0
        ga.notes = "Read from the existing GA drawing."
        lv.ga = ga
        report["levels"].append({"name": lv.ga.name, "columns": len(ga.columns), "beam_segments": len(ga.beams), "slab_bays": slabs})
        report["off_grid_columns"] += off
        report["off_grid_beams"] += off_b
    return report
