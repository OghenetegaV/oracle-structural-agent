"""Oracle — Structural Intent Engine: candidates from the APPROVED architecture

Purpose:
    Reads the engineer-approved architectural projection (approved_architecture()) and PROPOSES structural candidates and relationships from it:
    possible columns from column symbols, possible beams from beam symbols, possible structural walls (always beside the competing reading "architectural
    partition"), possible slab panels from the building footprint, stairs and openings, and between them possible support, continuity across levels and
    POSSIBLE TRANSFERS (an upper column with no column below). Everything it produces is PROPOSED: it has evidence, a reason, a confidence and, where
    readings compete, alternatives. It never accepts, never creates a BuildingModel element, and never invents a section, a thickness, a material or a load.

Role in Oracle:
    Phase 4's reasoning step. It is deterministic, cheap (it never rereads a drawing and imports no CAD code) and honest about limits: evidence that
    aggregates many entities is marked AGGREGATED and yields no per-member geometry; plans that are not aligned to the building frame cannot be compared,
    so no continuity is claimed; a level nobody established stays unresolved (level_id None) instead of receiving an elevation.
    Heuristic confidences are pinned constants below, so a change is visible and reviewable.

Dependencies:
    oracle.core only (the approved projection and the structural records). No ezdxf, no oracle.ingestion, no oracle.interpretation.

Consumers:
    oracle.application.session (generate_structural_intent), tests.

Status:
    Phase 4.

Migration/Notes:
    Re-running is idempotent: a proposal for evidence that already has one is not proposed again.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

from oracle.core import (
    CandidateKind, EngineeringIssue, EvidenceRef, IssueCategory, IssueSeverity, OracleProject, RelationKind, StructuralCandidate, StructuralRelationship,
    Target, ValidationError,
)
from oracle.core.structural import AGGREGATED, EXACT, MEASURED

REQUIRED_CONFIDENCE = 0.5          # a proposal at or above this is a REQUIRED structural decision; below it is only informational
MATCH_TOL_MM = 250.0               # two column symbols on consecutive levels closer than this may be the same column
SUPPORT_TOL_MM = 300.0             # a beam end this close to a column symbol may rest on it
WALL_STRUCTURAL = {"wall_external": 0.55, "wall": 0.40, "wall_internal": 0.30}    # how likely an UNMEASURED wall layer of this kind carries load, before an engineer says
WALL_BASE = 0.15                   # a measured wall starts as more likely a partition; grid, edge, stacking, thickness and shafts raise it (see _wall_score)
BLOCK_MAX_MM = 1200.0              # a measured wall block no longer than this (and squat) may be a column instead
PLAN = "floor_plan"


@dataclass
class Proposal:
    candidates: list = field(default_factory=list)
    relationships: list = field(default_factory=list)
    notes: list = field(default_factory=list)          # things the engine could NOT conclude, in words


# ---------------------------------------------------------------- reading the plan: grid, walls, neighbours

def _exactness(obs) -> str:
    if obs.count == 1:
        return EXACT
    return MEASURED if obs.kind in ("wall_segment", "grid_axis") else AGGREGATED


def _axes_of(observations) -> list:
    """Labelled grid axes of one plan as (direction, position, label): 'v' runs along y at x = position, 'h' runs along x at y = position."""
    out = []
    for o in observations:
        if o.kind != "grid_axis" or not o.label or not o.geometry_mm or len(o.geometry_mm) < 2:
            continue
        (x1, y1), (x2, y2) = o.geometry_mm[0], o.geometry_mm[-1]
        if abs(x1 - x2) <= abs(y1 - y2) * 0.02:
            out.append(("v", (x1 + x2) / 2.0, o.label))
        elif abs(y1 - y2) <= abs(x1 - x2) * 0.02:
            out.append(("h", (y1 + y2) / 2.0, o.label))
    return sorted(out)


def _bracket(axes: list, direction: str, position: float, tol: float):
    pool = sorted((p, label) for d, p, label in axes if d == direction)
    on = [label for p, label in pool if abs(p - position) <= tol]
    if on:
        return "on", on[0], on[0]
    below = [label for p, label in pool if p < position]
    above = [label for p, label in pool if p > position]
    if below and above:
        return "between", below[-1], above[0]
    return None


def _cell(b) -> Optional[str]:
    return None if b is None else (b[1] if b[0] == "on" else f"{b[1]}\u2013{b[2]}")


def _where_point(axes: list, point, tol: float = 300.0) -> Optional[str]:
    """'at grid B/3' (on both axes), 'at grid B/3\u20134' (on one, between two of the other): where a point is, in the drawing's own grid names."""
    h, v = _cell(_bracket(axes, "h", point[1], tol)), _cell(_bracket(axes, "v", point[0], tol))
    parts = [p for p in (h, v) if p]
    return "at grid " + "/".join(parts) if parts else None


def _on_both(axes: list, point, tol: float = 300.0) -> bool:
    h, v = _bracket(axes, "h", point[1], tol), _bracket(axes, "v", point[0], tol)
    return h is not None and h[0] == "on" and v is not None and v[0] == "on"


@dataclass
class _Wall:
    obs: object
    box: tuple                    # (x0, y0, x1, y1) mm
    axis: str                     # "h": runs along x
    thickness: float
    length: float
    frame: str

    @property
    def centre(self) -> tuple:
        return ((self.box[0] + self.box[2]) / 2.0, (self.box[1] + self.box[3]) / 2.0)


def _walls_of(observations) -> list:
    out = []
    for o in observations:
        if o.kind != "wall_segment" or not o.geometry_mm or len(o.geometry_mm) < 4:
            continue
        xs, ys = [p[0] for p in o.geometry_mm], [p[1] for p in o.geometry_mm]
        box = (min(xs), min(ys), max(xs), max(ys))
        w, d = box[2] - box[0], box[3] - box[1]
        out.append(_Wall(o, box, "h" if w >= d else "v", min(w, d), max(w, d), o.frame))
    return out


def _where_wall(axes: list, wall: _Wall) -> Optional[str]:
    cx, cy = wall.centre
    along, across = ("h", "v") if wall.axis == "h" else ("v", "h")
    position = cy if wall.axis == "h" else cx
    lo, hi = (wall.box[0], wall.box[2]) if wall.axis == "h" else (wall.box[1], wall.box[3])
    on = _bracket(axes, along, position, 250.0)
    spanned = sorted((p, label) for d, p, label in axes if d == across and lo - 150.0 <= p <= hi + 150.0)
    if len(spanned) >= 2:
        span = f", from {spanned[0][1]} to {spanned[-1][1]}"
    elif len(spanned) == 1:
        span = f", at {spanned[0][1]}"
    else:
        bracket = _cell(_bracket(axes, across, (lo + hi) / 2.0, 250.0))
        span = f", within {bracket}" if bracket else ""
    if on and on[0] == "on":
        return f"along grid {on[1]}{span}"
    if on:
        return f"between grids {on[1]} and {on[2]}{span}"
    return None


def _gap(a: tuple, b: tuple) -> float:
    dx = max(a[0] - b[2], b[0] - a[2], 0.0)
    dy = max(a[1] - b[3], b[1] - a[3], 0.0)
    return math.hypot(dx, dy)


def _stacked(wall: _Wall, others: list) -> bool:
    """A wall directly above or below (same direction, centre line within 200 mm, overlapping by at least half of the shorter one)."""
    if wall.frame != "building":
        return False
    cross = 1 if wall.axis == "h" else 0
    a0, a1 = (wall.box[0], wall.box[2]) if wall.axis == "h" else (wall.box[1], wall.box[3])
    for o in others:
        if o.frame != "building" or o.axis != wall.axis or abs(o.centre[cross] - wall.centre[cross]) > 200.0:
            continue
        b0, b1 = (o.box[0], o.box[2]) if wall.axis == "h" else (o.box[1], o.box[3])
        if min(a1, b1) - max(a0, b0) >= 0.5 * min(a1 - a0, b1 - b0):
            return True
    return False


def _wall_score(wall: _Wall, perimeter: tuple, openings: list, stacked: bool, on_grid: bool) -> tuple:
    """How likely a measured wall is to carry load, before an engineer says, and the plain reasons. Each cue is weak alone; none is proof."""
    score, reasons = WALL_BASE, []
    if wall.thickness >= 200.0:
        score += 0.05
        reasons.append(f"it is {wall.thickness:.0f} mm thick")
    elif wall.thickness <= 150.0:
        score -= 0.10
        reasons.append(f"it is only {wall.thickness:.0f} mm thick")
    if on_grid:
        score += 0.25
        reasons.append("it lies on a grid line")
    x0, y0, x1, y1 = perimeter
    outer = min(abs(wall.box[1] - y0), abs(wall.box[3] - y1)) if wall.axis == "h" else min(abs(wall.box[0] - x0), abs(wall.box[2] - x1))
    if outer <= 600.0:
        score += 0.15
        reasons.append("it is on the outer edge of the plan")
    if stacked:
        score += 0.15
        reasons.append("a wall stands directly above or below it")
    if any(_gap(wall.box, o) <= 400.0 for o in openings):
        score += 0.20
        reasons.append("it encloses a stair, lift or shaft")
    return round(min(0.9, max(0.05, score)), 2), reasons


def _centroid(points) -> Optional[tuple]:
    pts = list(points or ())
    return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)) if pts else None


def _segment_distance(p, a, b) -> float:
    ax, ay, bx, by = a[0], a[1], b[0], b[1]
    dx, dy = bx - ax, by - ay
    if dx == dy == 0:
        return math.hypot(p[0] - ax, p[1] - ay)
    t = max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(p[0] - (ax + t * dx), p[1] - (ay + t * dy))


def _size_words(points) -> str:
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    w, h = (max(xs) - min(xs)) / 1000.0, (max(ys) - min(ys)) / 1000.0
    return f"about {w:.1f} m by {h:.1f} m"


def propose(approved, source_id: str, *, first_candidate: int = 1, first_relationship: int = 1, taken: frozenset = frozenset()) -> Proposal:
    """Structural proposals from an ApprovedArchitecture. `taken` holds (kind, role, evidence refs) of proposals that already exist."""
    out = Proposal()
    levels = sorted((l for l in approved.levels if l.key), key=lambda l: l.index)
    level_by_key = {l.key: l for l in levels}
    keys = [l.key for l in levels]
    views = {v.id: v for v in approved.views}
    counter = [first_candidate]

    def new_id() -> str:
        i = f"SC-{counter[0]:04d}"
        counter[0] += 1
        return i

    def level_facts(view) -> tuple:
        key = view.level_key if view else None
        level = level_by_key.get(key)
        up = keys[keys.index(key) + 1] if key in keys and keys.index(key) + 1 < len(keys) else None
        return key, up, (level.id if level else None)

    def add(kind, role, obs_list, view, reason, confidence, *, group=None, geometry=None, frame=None, to_key=True, required=None, where=None):
        refs = tuple(EvidenceRef("observation", o.id, _exactness(o)) for o in obs_list)
        signature = (kind.value, role, tuple((r.ref for r in refs)))
        if signature in taken:
            return None
        key, up, level_id = level_facts(view)
        confidence = round(min(0.95, max(0.05, confidence)), 2)
        c = StructuralCandidate(
            id=new_id(), kind=kind, source_id=source_id, role=role, condition="unknown", reason=reason, confidence=confidence, evidence=refs,
            level_key=key, level_to_key=up if to_key else None, level_id=level_id,
            geometry_mm=geometry if geometry is not None else (obs_list[0].geometry_mm or ()), frame=frame or obs_list[0].frame, grid=where,
            group_id=group, required=confidence >= REQUIRED_CONFIDENCE if required is None else required)
        out.candidates.append(c)
        return c

    plan_views = {v.id: v for v in approved.views if v.kind == PLAN and v.variant is None}
    by_view: dict = {}
    for o in sorted(approved.observations, key=lambda o: o.id):
        if o.view_id in plan_views:
            by_view.setdefault(o.view_id, []).append(o)
    columns_at: dict = {}                                    # level key -> [(candidate, centroid)]
    beams_at: dict = {}
    axes_of = {vid: _axes_of(obs) for vid, obs in by_view.items()}
    walls_of = {vid: _walls_of(obs) for vid, obs in by_view.items()}
    walls_at: dict = {}                                      # level key -> measured walls of the plan on that level
    for vid, walls in walls_of.items():
        walls_at.setdefault(plan_views[vid].level_key, []).extend(walls)
    for vid in sorted(by_view):
        view = plan_views[vid]
        where = f"on the {view.title or view.level_key or 'plan'}"
        axes, walls = axes_of[vid], walls_of[vid]
        for o in by_view[vid]:
            if walls and o.kind in WALL_STRUCTURAL:
                continue                                     # this plan has measured walls: the layer lump adds nothing to them
            if o.kind == "column_symbol":
                c = add(CandidateKind.COLUMN_CANDIDATE, "column", [o], view,
                        f"A closed symbol drawn as a column {where}: a possible column. A symbol is drawn evidence, not proof of a column; "
                        "no section is known.", min(o.confidence, 0.9), where=_where_point(axes, _centroid(o.geometry_mm)) if _centroid(o.geometry_mm) else None)
                if c is not None and c.level_key and _centroid(c.geometry_mm):
                    columns_at.setdefault(c.level_key, []).append((c, _centroid(c.geometry_mm)))
            elif o.kind == "beam_symbol":
                note = "" if o.count == 1 else f" It aggregates {o.count} entities, so individual beams cannot be located from it."
                c = add(CandidateKind.BEAM_CANDIDATE, "beam", [o], view, f"Linework drawn as beams {where}: possible beams.{note} No size is known.",
                        min(o.confidence, 0.85), to_key=False, where=_where_point(axes, _centroid(o.geometry_mm)) if o.count == 1 and _centroid(o.geometry_mm) else None)
                if c is not None and o.count == 1 and len(c.geometry_mm) >= 2:
                    beams_at.setdefault(c.level_key, []).append(c)
                elif c is not None:
                    out.notes.append(f"{c.id}: aggregated beam linework: supports and spans cannot be worked out until an engineer separates the beams.")
            elif o.kind in WALL_STRUCTURAL:
                p = WALL_STRUCTURAL[o.kind]
                what = {"wall_external": "external wall", "wall_internal": "internal wall"}.get(o.kind, "wall")
                group = f"G-{o.id}"
                add(CandidateKind.WALL_CANDIDATE, "wall", [o], view,
                    f"Linework drawn as {what}s {where}: a possible structural wall. Walls are architectural until an engineer says they carry load; "
                    "thickness alone is not proof.", p, group=group, to_key=False)
                add(CandidateKind.WALL_CANDIDATE, "non_structural", [o], view, f"The same {what} linework read as an architectural partition with no structural role.",
                    1.0 - p, group=group, to_key=False)
            elif o.kind == "stair":
                add(CandidateKind.STAIR_CANDIDATE, "stair", [o], view, f"A stair label with its enclosure {where}: a possible stair.", min(o.confidence, 0.85))
            elif o.kind in ("void", "shaft", "double_height_space", "lift"):
                add(CandidateKind.OPENING, "opening", [o], view, f"A {o.kind.replace('_', ' ')} {where}: a possible opening through the floor.", min(o.confidence, 0.6),
                    to_key=False, required=False)
        if walls:
            _propose_walls(add, view, vid, by_view[vid], walls, axes, walls_at, keys, where)
        externals = [o for o in by_view[vid] if o.kind == "wall_external" and o.geometry_mm] or [o for o in by_view[vid] if o.kind == "wall" and o.geometry_mm]
        if externals:
            pts = [p for o in externals for p in o.geometry_mm]
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            outline = ((min(xs), min(ys)), (max(xs), min(ys)), (max(xs), max(ys)), (min(xs), max(ys)))
            openings = [o for o in by_view[vid] if o.kind in ("void", "shaft", "stair", "lift") and o.geometry_mm]
            add(CandidateKind.SLAB_PANEL_CANDIDATE, "slab", externals + openings, view,
                f"The building footprint {where} ({_size_words(outline)}), bounded by the external walls, as one possible slab panel"
                + (f" with {len(openings)} possible opening(s)." if openings else ".") + (" Panels between grid lines are not proposed yet." if axes else " Panels between grid lines cannot be proposed: no grid axes are in the approved model.") + " No thickness is known.",
                0.40, geometry=outline, frame=externals[0].frame, to_key=False, required=False)
    # relationships between levels: continuity and possible transfer
    rel_counter = [first_relationship]

    def rel(relation, subject, other, reason, confidence, evidence, *, subtype=None, required=False):
        r = StructuralRelationship(f"SR-{rel_counter[0]:04d}", relation, subject.id, source_id, other.id if other else None, subtype, reason, round(confidence, 2),
                                   tuple(evidence), required)
        rel_counter[0] += 1
        out.relationships.append(r)
        return r

    for lower_key, upper_key in zip(keys, keys[1:]):
        lower, upper = columns_at.get(lower_key, []), columns_at.get(upper_key, [])
        if not lower or not upper:
            continue
        if any(c.frame != "building" for c, _ in lower + upper):
            out.notes.append(f"Columns on {lower_key} and {upper_key} cannot be compared: their plans are not aligned to the building frame.")
            continue
        free = list(lower)
        for cu, pu in sorted(upper, key=lambda t: t[0].id):
            best = min(free, key=lambda t: math.hypot(t[1][0] - pu[0], t[1][1] - pu[1]), default=None)
            d = math.hypot(best[1][0] - pu[0], best[1][1] - pu[1]) if best else None
            if best is not None and d <= MATCH_TOL_MM:
                free.remove(best)
                rel(RelationKind.CONTINUITY, best[0], cu, f"Column symbols {d:.0f} mm apart on consecutive levels: the same column may continue. The same position does "
                    "not prove the same column.", 0.9 - 0.4 * d / MATCH_TOL_MM, cu.evidence + best[0].evidence)
                continue
            beam = next((b for b in sorted(beams_at.get(upper_key, []), key=lambda b: b.id)
                         if _segment_distance(pu, b.geometry_mm[0], b.geometry_mm[-1]) <= MATCH_TOL_MM), None)
            rel(RelationKind.TRANSFER, cu, beam,
                "A column on the upper level has no column below it" + (" and a beam runs beneath it" if beam else " and no beam was found beneath it")
                + ": a possible transfer. Oracle does not repair it or call it a transfer; an engineer decides whether this is a transfer, a modelling error, "
                "a drawing ambiguity or an intentional offset.", 0.5 if beam else 0.4, cu.evidence + (beam.evidence if beam else ()), subtype="possible_transfer",
                required=True)
    for level_key, beams in sorted(beams_at.items(), key=lambda t: str(t[0])):
        for b in sorted(beams, key=lambda b: b.id):
            for end, label in ((b.geometry_mm[0], "start"), (b.geometry_mm[-1], "end")):
                near = [(math.hypot(end[0] - p[0], end[1] - p[1]), c) for c, p in columns_at.get(level_key, [])]
                near = [t for t in near if t[0] <= SUPPORT_TOL_MM]
                if near:
                    d, c = min(near, key=lambda t: (t[0], t[1].id))
                    rel(RelationKind.SUPPORT, b, c, f"The {label} of the beam lies {d:.0f} mm from a column symbol: it may be supported by it.", 0.6, b.evidence + c.evidence)
    return out


def _propose_walls(add, view, vid, observations, walls: list, axes: list, walls_at: dict, keys: list, where: str) -> None:
    """One proposal per measured wall: competing readings (a structural wall, an architectural partition, and for a squat block a column) with the
    plain cues that make the structural reading more or less likely. A wall with no cue for a structural role is informational, not a required decision."""
    perimeter = (min(w.box[0] for w in walls), min(w.box[1] for w in walls), max(w.box[2] for w in walls), max(w.box[3] for w in walls))
    openings = [(min(p[0] for p in o.geometry_mm), min(p[1] for p in o.geometry_mm), max(p[0] for p in o.geometry_mm), max(p[1] for p in o.geometry_mm))
                for o in observations if o.kind in ("stair", "lift", "void", "shaft") and o.geometry_mm]
    level = view.level_key
    neighbours = []
    if level in keys:
        i = keys.index(level)
        for j in (i - 1, i + 1):
            if 0 <= j < len(keys):
                neighbours += walls_at.get(keys[j], [])
    for w in walls:
        o = w.obs
        place = _where_wall(axes, w)
        stacked = _stacked(w, neighbours)
        score, reasons = _wall_score(w, perimeter, openings, stacked, bool(place and place.startswith("along")))
        size = f"{w.thickness:.0f} mm thick and {w.length / 1000.0:.1f} m long"
        cues = ("Cues: " + "; ".join(reasons) + ".") if reasons else "Nothing else points to it carrying load."
        group = f"G-{o.id}"
        block = w.length <= 2.1 * w.thickness and w.length <= BLOCK_MAX_MM and w.thickness >= 200.0
        if block:
            centre = w.centre
            square = w.length <= 1.25 * w.thickness
            column = min(0.85, 0.30 + (0.30 if _on_both(axes, centre) else 0.0) + (0.10 if stacked else 0.0) + (0.10 if square else 0.0))
            wall_p = round(score * 0.6, 2)
            required = max(column, wall_p) >= REQUIRED_CONFIDENCE
            add(CandidateKind.COLUMN_CANDIDATE, "column", [o], view,
                f"A squat block {where}, {size}: it may be a column, a short wall or an architectural feature. "
                + ("It sits where two grid lines cross. " if _on_both(axes, centre) else "") + ("It is roughly square. " if square else "") + cues + " A drawn block is not proof of a column; no section is known.",
                column, group=group, to_key=True, required=required, where=_where_point(axes, centre))
            add(CandidateKind.WALL_CANDIDATE, "wall", [o], view, f"The same block read as a short structural wall, {size}. " + cues, wall_p, group=group, to_key=False,
                required=required, where=place or _where_point(axes, centre))
            add(CandidateKind.WALL_CANDIDATE, "non_structural", [o], view, "The same block read as an architectural feature with no structural role.",
                max(0.05, round(1.0 - column - wall_p, 2)), group=group, to_key=False, required=required, where=place or _where_point(axes, centre))
            continue
        required = score >= REQUIRED_CONFIDENCE
        add(CandidateKind.WALL_CANDIDATE, "wall", [o], view,
            f"A wall {where}, {size}: a possible structural wall. {cues} Walls are architectural until an engineer says they carry load; thickness and position are cues, not proof.",
            score, group=group, to_key=False, required=required, where=place)
        add(CandidateKind.WALL_CANDIDATE, "non_structural", [o], view, "The same wall read as an architectural partition with no structural role.",
            round(1.0 - score, 2), group=group, to_key=False, required=required, where=place)


def _taken(project: OracleProject) -> frozenset:
    return frozenset((c.kind.value, c.role, tuple(e.ref for e in c.evidence)) for c in project.structural_candidates)


def source_disagreements(project: OracleProject) -> list:
    """Storey heights the sources give differently for the same pair of levels: exposed, never resolved."""
    heights: dict = {}
    for a in project.architectures:
        for h in a.heights:
            heights.setdefault((h.from_level, h.to_level), {}).setdefault(a.drawing.id, set()).add(round(h.height_mm))
    rows = []
    for pair, per_source in sorted(heights.items()):
        if len(per_source) > 1 and len({v for vals in per_source.values() for v in vals}) > 1:
            rows.append(f"{pair[0]} to {pair[1]}: " + "; ".join(f"{sid} says {sorted(vals)} mm" for sid, vals in sorted(per_source.items())))
    return rows


def generate_structural_intent(project: OracleProject, source_id: Optional[str] = None) -> Proposal:
    """Propose structural intent for ONE source and register the proposals. The source must be named when the project has several: it is never chosen
    for the engineer, and nothing carries over from another revision."""
    archs = project.architectures
    if not archs:
        raise ValidationError("This project has no architectural interpretation to reason about.")
    if source_id is None:
        if len(archs) > 1:
            raise ValidationError(f"This project has several drawing sources; name the one to reason about: {[a.drawing.id for a in archs]}.")
        source_id = archs[0].drawing.id
    approved = project.approved_architecture(source_id)
    if not approved.views:
        raise ValidationError("No view of this drawing has been approved yet: structural intent is proposed only from approved architecture.")
    last = lambda items, p: max((int(i.id[3:]) for i in items if i.id.startswith(p) and i.id[3:].isdigit()), default=0)   # noqa: E731
    proposal = propose(approved, source_id, first_candidate=last(project.structural_candidates, "SC-") + 1,
                       first_relationship=last(project.structural_relationships, "SR-") + 1, taken=_taken(project))
    project.add_structural_proposals(proposal.candidates, proposal.relationships)
    n = max((int(i.id[4:]) for i in project.issues if i.id.startswith("STI-") and i.id[4:].isdigit()), default=0)
    for r in proposal.relationships:
        if r.subtype == "possible_transfer":
            n += 1
            project.add_issue(EngineeringIssue(f"STI-{n:03d}", IssueSeverity.ERROR, IssueCategory.DISCONTINUOUS_COLUMN, r.reason, Target.structural(r.id),
                                               "oracle.structural_intent", related=(Target.structural(r.subject),)))
    for line in source_disagreements(project):
        message = f"The drawing sources disagree about a storey height ({line}). Oracle shows both and chooses neither."
        if not any(i.message == message for i in project.issues):
            n += 1
            project.add_issue(EngineeringIssue(f"STI-{n:03d}", IssueSeverity.ERROR, IssueCategory.AMBIGUOUS_GEOMETRY, message, Target.project(), "oracle.structural_intent"))
    return proposal
