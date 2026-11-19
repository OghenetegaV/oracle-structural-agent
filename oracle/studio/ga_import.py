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
    """A diagonal across the area marks it as open: one lying within the area (drafters often draw the X inside
    the slab outline, a little in from the beams) and spanning at least half of it each way."""
    x0 = min(g.v[i].pos for i, _ in region)
    x1 = max(g.v[i + 1].pos for i, _ in region)
    y0 = min(g.h[j].pos for _, j in region)
    y1 = max(g.h[j + 1].pos for _, j in region)
    tol = max(450.0, 0.1 * min(x1 - x0, y1 - y0))
    for a, b in crosses:
        lx0, lx1 = sorted((a[0], b[0]))
        ly0, ly1 = sorted((a[1], b[1]))
        if lx0 >= x0 - tol and lx1 <= x1 + tol and ly0 >= y0 - tol and ly1 <= y1 + tol \
                and lx1 - lx0 >= 0.5 * (x1 - x0) and ly1 - ly0 >= 0.5 * (y1 - y0):
            return True
    return False


def _labelled(region: list, g, labels: list) -> bool:
    x0 = min(g.v[i].pos for i, _ in region)
    x1 = max(g.v[i + 1].pos for i, _ in region)
    y0 = min(g.h[j].pos for _, j in region)
    y1 = max(g.h[j + 1].pos for _, j in region)
    cells = set(region)
    return any(x0 < x < x1 and y0 < y < y1 and g.locate(x, y) in cells for x, y in labels)


def _enclosed_bays(g, ga: LevelGA, voids: list, crosses: list = (), labels: Optional[list] = None) -> int:
    """Slab wherever beams close an area: bays are joined across every edge that has no beam; an area that
    reaches the edge of the grid that way is outside the building, and one marked as a void or stair (by its
    text, (x, y, "void" | "stair") in `voids`, or an X across it) is recorded in ga.openings instead (on a
    roof, an X means no slab, the roof covering on its trusses, and is not recorded). When the GA labels its
    panels (`labels`: the points of its "PANEL n" texts), an area is slab only if it holds a label. Returns the
    number of enclosed areas left open for want of a label."""
    nv, nh = len(g.v) - 1, len(g.h) - 1
    seen: set = set()
    count = 0
    unlabelled = 0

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
        marks = [kind for vx, vy, kind in voids for i, j in region
                 if g.v[i].pos < vx < g.v[i + 1].pos and g.h[j].pos < vy < g.h[j + 1].pos]
        if marks or _crossed(region, g, crosses):
            if ga.is_roof and "stair" not in marks:
                continue                                    # an X on a roof: no slab there, not a void in a floor
            kind = "stair" if "stair" in marks else "void"
            why = ("Marked as a stair" if kind == "stair" else "Marked as a void" if marks else "Crossed through (an opening)")
            for i, j in region:
                ga.openings[g.bay_name(i, j)] = {"kind": kind, "reason": f"{why} on the existing GA.", "source": "drawing"}
            continue
        if labels is not None and not _labelled(region, g, labels):
            unlabelled += 1                                 # enclosed, but the GA gives it no panel: not slab
            continue
        for i, j in region:
            ga.slabs[g.bay_name(i, j)] = {"reason": "A labelled slab panel on the existing GA." if labels is not None
                                          else "Enclosed by beams on the existing GA.", "source": "drawing"}
        count += len(region)
    return unlabelled


def _off_grid_beams(stray: list, g) -> list:
    """The beams drawn off the grid, described in grid terms, from the straight runs on beam layers that missed
    it: a beam's two edge lines are one beam; a row of short, equal, closely spaced lines is a railing or a
    hatch, not beams; a run under 1.2 m is the jog of a stepped beam. [(orient, pos, lo, hi, text)]"""
    out = []
    for orient in ("V", "H"):
        runs = sorted((pos, lo, hi) for o, pos, lo, hi in stray if o == orient)
        # a row of short equal lines at a close, even pitch (balusters, a hatch)
        pattern: set = set()
        for n, (pos, lo, hi) in enumerate(runs):
            row = [m for m, (p2, l2, h2) in enumerate(runs)
                   if abs(p2 - pos) < 2000 and abs((h2 - l2) - (hi - lo)) < 0.1 * (hi - lo) and abs(l2 - lo) < 300]
            if len(row) >= 5:
                pattern.update(row)
        merged: list = []
        for n, (pos, lo, hi) in enumerate(runs):
            if n in pattern:
                continue
            for m in merged:                            # the other edge line of the same beam
                if abs(m[0] - pos) <= 350 and lo < m[2] + 200 and hi > m[1] - 200:
                    m[0], m[1], m[2], m[3] = (m[0] * m[3] + pos) / (m[3] + 1), min(m[1], lo), max(m[2], hi), m[3] + 1
                    break
            else:
                merged.append([pos, lo, hi, 1])
        axes, across = (g.v, g.h) if orient == "V" else (g.h, g.v)
        for pos, lo, hi, _n in merged:
            if hi - lo < 1200:
                continue
            near = min(axes, key=lambda a: abs(a.pos - pos))
            d = pos - near.pos
            side = ("right of" if d > 0 else "left of") if orient == "V" else ("above" if d > 0 else "below")
            a = min(across, key=lambda x: abs(x.pos - lo))
            b = min(across, key=lambda x: abs(x.pos - hi))
            where = f"{abs(d):.0f} mm {side} grid {near.label}, from {a.label} to {b.label}" if a.label != b.label \
                else f"{abs(d):.0f} mm {side} grid {near.label}, near {a.label}"
            out.append((orient, round(pos), round(lo), round(hi), f"a {(hi - lo) / 1000:.1f} m beam {where}"))
    return out


def import_levels(project) -> dict:
    """Read columns, beams and slabs from the drawing into the project's (GA-mode) levels. Returns a report."""
    g = project.grid
    sheet = project.sheet
    report = {"levels": [], "off_grid_columns": 0, "off_grid_beams": 0}
    for lv in project.levels:
        lv.ga.openings = {}                     # the stairs read below are the drawing's, not an earlier import's
    project._facts = {}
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
        stray: list = []                        # straight runs off the grid: (orient, pos, lo, hi)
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
                    lo, hi = sorted((y1, y2))
                    if abs(g.v[k].pos - x) > SNAP_BEAM_MM:
                        stray.append(("V", x, lo, hi))
                        continue
                    for j in range(len(g.h) - 1):
                        a, b = g.h[j].pos, g.h[j + 1].pos
                        key = ("V", k, j)
                        cover[key] = cover.get(key, 0.0) + max(0.0, min(hi, b) - max(lo, a)) / (b - a)
                elif abs(y2 - y1) <= 0.03 * length:                  # along a horizontal grid line
                    y = (y1 + y2) / 2
                    k = min(range(len(g.h)), key=lambda j: abs(g.h[j].pos - y))
                    lo, hi = sorted((x1, x2))
                    if abs(g.h[k].pos - y) > SNAP_BEAM_MM:
                        stray.append(("H", y, lo, hi))
                        continue
                    for i in range(len(g.v) - 1):
                        a, b = g.v[i].pos, g.v[i + 1].pos
                        key = ("H", k, i)
                        cover[key] = cover.get(key, 0.0) + max(0.0, min(hi, b) - max(lo, a)) / (b - a)
                else:
                    pass                                              # a sloping line: not a beam Studio can hold
        off_beams = _off_grid_beams(stray, g)
        off_b = len(off_beams)
        for (orient, k, n), frac in cover.items():
            if frac < 0.6:
                continue
            a, b = ((k, n), (k, n + 1)) if orient == "V" else ((n, k), (n + 1, k))
            key = "~".join(sorted((g.ref(*a), g.ref(*b))))
            ga.beams[key] = {"reason": "Drawn on the existing GA.", "source": "drawing"}
        # slabs: bays with a beam on every side, unless marked as a void
        voids = []
        for layer, x, y, text, _h, _r in sheet.linework.texts:
            if re.search(r"\bVOID\b|\bOPEN(ING)?\b|\bSTAIR|\bSTRS\b", text, re.I) and sheet._inside(plan, (x, y, x, y), margin=0.0):
                lx, ly = sheet.to_local(plan, x, y)
                voids.append((lx + sx, ly + sy, "stair" if re.search(r"STAIR|STRS", text, re.I) else "void"))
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
        # the GA's panel labels ("PANEL 3", or a panel mark on a slab-label layer): where it labels its panels,
        # only a labelled area is slab (a pergola or a light well framed by beams is not)
        labels = []
        for layer, x, y, text, h, _r in sheet.linework.texts:
            t = " ".join(text.split())
            is_label = re.search(r"\bPANEL\b", t, re.I) or (
                sheet.layer_class.get(layer) == "slab_label" and re.fullmatch(r"[A-Z]{1,3}-?\d{1,3}[A-Z]?", t, re.I))
            if is_label and sheet._inside(plan, (x, y, x, y), margin=0.0):
                lx, ly = sheet.to_local(plan, x + 0.5 * h, y)    # on its baseline, by its first letter (labels
                labels.append((lx + sx, ly + sy))                  # are often written right up to a grid line)
                lx, ly = sheet.to_local(plan, x + 0.5 * h, y + 0.5 * h)
                labels.append((lx + sx, ly + sy))
        unlabelled = _enclosed_bays(g, ga, voids, crosses, labels if len(labels) >= 2 else None)
        # stairs drawn on a stair layer: the bays they fill are the stairwell, not slab
        for x0, y0, x1, y1 in project.facts(plan).stairs:
            for i in range(len(g.v) - 1):
                for j in range(len(g.h) - 1):
                    bx0, bx1, by0, by1 = g.v[i].pos, g.v[i + 1].pos, g.h[j].pos, g.h[j + 1].pos
                    over = max(0.0, min(x1, bx1) - max(x0, bx0)) * max(0.0, min(y1, by1) - max(y0, by0))
                    if over >= 0.4 * (bx1 - bx0) * (by1 - by0):
                        name = g.bay_name(i, j)
                        ga.slabs.pop(name, None)
                        ga.openings[name] = {"kind": "stair", "reason": "A staircase is drawn here on the existing GA.",
                                             "source": "drawing"}
        if ga.is_roof and not sheet.entities_in(plan, {"slab", "slab_label"}):
            ga.slabs.clear()                    # a roof GA with no slab drawn on it: ring beams under trusses
            ga.openings.clear()
        ga.notes = "Read from the existing GA drawing."
        lv.ga = ga
        kinds = [o["kind"] for o in ga.openings.values()]
        report["levels"].append({"name": lv.ga.name, "columns": len(ga.columns), "beam_segments": len(ga.beams),
                                 "slab_bays": len(ga.slabs), "void_bays": kinds.count("void"), "stair_bays": kinds.count("stair"),
                                 "unlabelled_areas": unlabelled, "off_grid": [o[4] for o in off_beams],
                                 "off_grid_lines": [o[:4] for o in off_beams]})
        report["off_grid_columns"] += off
        report["off_grid_beams"] += off_b
    project._facts = {}                         # stairs marked only by text now count as stair zones
    return report
