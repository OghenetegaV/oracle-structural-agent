"""Oracle — Preliminary GA Generation (Phase 4B)

Purpose:
    Proposes a PRELIMINARY structural framing scheme -- columns, beams, slab panels -- from the engineer-approved architecture, where the base
    structural-intent engine (generate.py) has nothing to read: generate.py only turns a DRAWN symbol into a candidate, so a plan with no column
    layer at all gets no column candidates. This module SYNTHESISES a framing scheme instead, from wall intersections and the structural grid, and
    always as TWO genuinely different, explicitly-labelled options (or one, honestly, when the geometry cannot support two). Nothing here is more
    certain than the base engine's readings; if anything it is less certain, because it is not read from a drawn symbol at all -- every candidate
    says so in its reason and carries a lower confidence for exactly that reason.

Role in Oracle:
    Phase 4B. A GA candidate is a StructuralCandidate exactly like any other: PROPOSED, Oracle-origin, typed evidence, and it moves only through
    decide_candidate() under an engineer decision (see oracle.core.structural_ops). What is new here is `proposed_attributes` -- Oracle's SUGGESTED
    preliminary size (225x225 mm columns, 225x450/225x300 mm beams, 150 mm slabs; see DEFAULT_*), which is never `attributes` and never reaches the
    BuildingModel by itself: only Accept/Modify with the engineer's own `attributes` does that, exactly as for every other candidate -- and
    `ga_group`, which preliminary framing option ("GA-A", "GA-B", ...) a proposal belongs to. This module never re-proposes a column the base
    engine already read from a drawn symbol; it only adds what is missing to complete a framing, and says how many of each in every option's summary.

    Slab panels are generated once per level (not once per option): the panel GRID comes from the structural axes, not from which particular column
    layout an engineer eventually picks, so panels are shared. Each panel's edges are read mechanically (an edge is CONTINUOUS when another panel, or
    a genuine overhang, continues past it; DISCONTINUOUS when nothing does) into the nine two-way cases (see oracle.core.structural.LOAD_TRANSFER_CASES),
    a one-way direction when the panel's aspect ratio is 2:1 or more, or a cantilever strip beyond the outermost grid line. Oracle never invents a
    live load or an extra dead load: the drawing cannot say what a room is used for, so those are left for the engineer to state (see PHASE_4B doc).

Dependencies:
    oracle.core (the approved projection and the structural records); oracle.structural_intent.generate (the grid/wall readers: _axes_of, _walls_of,
    _where_point, _wall_score, _stacked, _segment_distance -- reused rather than duplicated). No ezdxf, no oracle.ingestion, no oracle.interpretation.

Consumers:
    oracle.application.session (generate_preliminary_ga), oracle.structural_intent.proposal_provider, tests.

Status:
    Phase 4B.

Migration/Notes:
    Column/beam/slab defaults are PINNED CONSTANTS (DEFAULT_COLUMN_SECTION etc.), reviewable in one place. Re-running is idempotent the same way
    generate.py is: a signature of (kind, role, ga_group, evidence refs) already proposed is not proposed again.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

from oracle.core import CandidateKind, ElementCondition, EvidenceRef, RelationKind, StructuralCandidate, StructuralRelationship

from .generate import MATCH_TOL_MM, PLAN, _axes_of, _exactness, _stacked, _wall_score, _walls_of, _where_point

DEFAULT_COLUMN_SECTION = {"shape": "rectangular", "width_mm": 225.0, "depth_mm": 225.0}
DEFAULT_BEAM_SECTION = {"shape": "rectangular", "width_mm": 225.0, "depth_mm": 450.0}
DEFAULT_ROOF_BEAM_SECTION = {"shape": "rectangular", "width_mm": 225.0, "depth_mm": 300.0}
DEFAULT_SLAB_THICKNESS_MM = 150.0

GA_CONFIDENCE = 0.35            # a SYNTHESISED member (not read from a drawn symbol) is always less certain than an observed one (0.4-0.9 elsewhere)
MIN_INTERIOR_SPAN_MM = 6000.0   # Option B (fewer columns) keeps an interior point only if it is at least this far from another already kept
PERIMETER_BAND_MM = 600.0       # how close to the footprint edge counts as "on the perimeter" (always kept, in both options)
INTERSECTION_TOL_MM = 300.0     # how close a wall's centre line must pass a point to count as meeting it there
DEDUP_TOL_MM = 350.0            # two candidate points this close are read as the same point
PANEL_ONE_WAY_RATIO = 2.0       # a panel this much longer one way than the other is read as one-way, spanning the short way
CANTILEVER_MIN_MM = 300.0       # the footprint must extend at least this far past the outermost grid line to read as a cantilever strip


@dataclass
class GAOption:
    """One preliminary framing scheme: a self-contained set of proposals sharing a `ga_group`. Never a recommendation -- the engineer chooses
    what to investigate, or rejects both."""

    group_id: str
    label: str
    strategy: str                          # one paragraph: the framing strategy in plain words
    candidates: list = field(default_factory=list)
    relationships: list = field(default_factory=list)
    assumptions: list = field(default_factory=list)
    notes: list = field(default_factory=list)          # things this option could NOT conclude
    sites: dict = field(default_factory=dict, repr=False)   # level_key -> [_Site]; internal, for cross-level continuity only, not persisted


@dataclass
class GAResult:
    options: list = field(default_factory=list)        # 1 or 2 GAOption; never 0 when anything could be proposed
    panels: list = field(default_factory=list)          # slab panel StructuralCandidates, level-wide, not tied to one option
    panel_relationships: list = field(default_factory=list)
    notes: list = field(default_factory=list)          # top-level: why only one option, why no panels, why a level was skipped


# ---------------------------------------------------------------- reading the plan into candidate column sites

@dataclass
class _Site:
    xy: tuple
    evidence: tuple
    basis: str                              # "observed" (a drawn column symbol) | "wall_intersection" | "grid_crossing"
    candidate_id: Optional[str] = None      # set once a StructuralCandidate exists for it (a pre-existing one, or one this function creates)


def _footprint(observations) -> Optional[tuple]:
    walls = [o for o in observations if o.kind in ("wall_external", "wall", "wall_segment") and o.geometry_mm]
    if not walls:
        return None
    pts = [p for o in walls for p in o.geometry_mm]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def _exclusion_zones(observations) -> list:
    return [(min(p[0] for p in o.geometry_mm), min(p[1] for p in o.geometry_mm), max(p[0] for p in o.geometry_mm), max(p[1] for p in o.geometry_mm))
            for o in observations if o.kind in ("void", "shaft", "stair", "lift") and o.geometry_mm]


def _excluded(pt: tuple, zones: list, margin: float = 300.0) -> bool:
    x, y = pt
    return any(bx0 - margin <= x <= bx1 + margin and by0 - margin <= y <= by1 + margin for bx0, by0, bx1, by1 in zones)


def _axis_lookup(observations) -> dict:
    """('h'|'v', rounded position) -> the grid_axis observation there, so a synthesised point can cite the real evidence it rests on."""
    out = {}
    for o in observations:
        if o.kind != "grid_axis" or not o.label or not o.geometry_mm or len(o.geometry_mm) < 2:
            continue
        (x1, y1), (x2, y2) = o.geometry_mm[0], o.geometry_mm[-1]
        if abs(x1 - x2) <= abs(y1 - y2) * 0.02:
            out[("v", round((x1 + x2) / 2.0, -2))] = o
        elif abs(y1 - y2) <= abs(x1 - x2) * 0.02:
            out[("h", round((y1 + y2) / 2.0, -2))] = o
    return out


def _nearest_axis(lookup: dict, direction: str, position: float, tol: float = 250.0):
    best = min(((abs(p - position), o) for (d, p), o in lookup.items() if d == direction), default=(None, None), key=lambda t: t[0])
    return best[1] if best[0] is not None and best[0] <= tol else None


def _wall_intersections(walls: list, tol: float = INTERSECTION_TOL_MM) -> list:
    """Points where a wall Oracle reads as likely structural crosses another: candidate column sites, cited to both walls' own evidence."""
    sites = []
    hs = [w for w in walls if w.axis == "h"]
    vs = [w for w in walls if w.axis == "v"]
    for h in hs:
        hy = h.centre[1]
        for v in vs:
            vx = v.centre[0]
            if h.box[0] - tol <= vx <= h.box[2] + tol and v.box[1] - tol <= hy <= v.box[3] + tol:
                sites.append(_Site((vx, hy), (EvidenceRef("observation", h.obs.id, _exactness(h.obs)), EvidenceRef("observation", v.obs.id, _exactness(v.obs))),
                                   "wall_intersection"))
    return sites


def _grid_sites(axes: list, lookup: dict, footprint: tuple, margin: float = 1.0) -> list:
    hs = sorted({p for d, p, _l in axes if d == "h"})
    vs = sorted({p for d, p, _l in axes if d == "v"})
    x0, y0, x1, y1 = footprint
    sites = []
    for hy in hs:
        if not (y0 - margin <= hy <= y1 + margin):
            continue
        for vx in vs:
            if not (x0 - margin <= vx <= x1 + margin):
                continue
            h_obs, v_obs = _nearest_axis(lookup, "h", hy), _nearest_axis(lookup, "v", vx)
            evidence = tuple(EvidenceRef("observation", o.id, _exactness(o)) for o in (h_obs, v_obs) if o is not None)
            if evidence:
                sites.append(_Site((vx, hy), evidence, "grid_crossing"))
    return sites


def _merge_sites(sites: list, tol: float = DEDUP_TOL_MM) -> list:
    """Sites within `tol` of each other are the same real point: kept once, with every reason it was proposed."""
    out: list = []
    order = {"observed": 0, "wall_intersection": 1, "grid_crossing": 2}
    for s in sites:
        match = next((o for o in out if math.hypot(o.xy[0] - s.xy[0], o.xy[1] - s.xy[1]) <= tol), None)
        if match is None:
            out.append(_Site(s.xy, s.evidence, s.basis, s.candidate_id))
            continue
        match.evidence = tuple(dict.fromkeys(match.evidence + s.evidence))
        if order[s.basis] < order[match.basis]:
            match.basis = s.basis
        if match.candidate_id is None:
            match.candidate_id = s.candidate_id
    return out


def _column_sites(observations, existing: list, walls: list, axes: list, footprint: tuple) -> list:
    lookup = _axis_lookup(observations)
    zones = _exclusion_zones(observations)
    structural_walls = [w for w in walls if _wall_score(w, footprint, zones, _stacked(w, walls), False)[0] >= 0.5]
    raw = list(existing) + _wall_intersections(structural_walls) + _grid_sites(axes, lookup, footprint)
    merged = _merge_sites(raw)
    return [s for s in merged if not _excluded(s.xy, zones)]


def _on_perimeter(pt: tuple, footprint: tuple, band: float = PERIMETER_BAND_MM) -> bool:
    x0, y0, x1, y1 = footprint
    return min(abs(pt[0] - x0), abs(pt[0] - x1)) <= band or min(abs(pt[1] - y0), abs(pt[1] - y1)) <= band


def _thin(sites: list, footprint: tuple, min_span: float = MIN_INTERIOR_SPAN_MM) -> list:
    """Option B: every perimeter and every already-known (observed / wall-intersection) site is kept; a plain grid-crossing interior point is
    kept only if it is not within `min_span` of a point already kept -- fewer columns, longer spans, but nothing on the building edge is dropped."""
    kept, later = [], []
    for s in sorted(sites, key=lambda s: {"observed": 0, "wall_intersection": 1, "grid_crossing": 2}[s.basis]):
        if s.basis != "grid_crossing" or _on_perimeter(s.xy, footprint):
            kept.append(s)
        else:
            later.append(s)
    for s in later:
        if not any(math.hypot(s.xy[0] - k.xy[0], s.xy[1] - k.xy[1]) < min_span for k in kept):
            kept.append(s)
    return kept


# ---------------------------------------------------------------- one option: columns, beams, continuity, support

def _line_groups(sites: list, tol: float = 250.0) -> list:
    """Sites sharing an x (a 'v' line) or a y (an 'h' line), each group sorted along the line: candidate beam runs."""
    groups = []
    for axis, coord in (("v", 0), ("h", 1)):
        used = set()
        pts = sorted(sites, key=lambda s: s.xy[coord])
        for i, s in enumerate(pts):
            if id(s) in used:
                continue
            line = [s]
            for t in pts[i + 1:]:
                if abs(t.xy[coord] - s.xy[coord]) <= tol:
                    line.append(t)
            if len(line) >= 2:
                used.update(id(x) for x in line)
                other = 1 - coord
                groups.append(sorted(line, key=lambda x: x.xy[other]))
    return groups


_BASIS_WORDS = {"observed": "a column already read from a drawn symbol", "wall_intersection": "the intersection of two walls Oracle reads as likely structural",
               "grid_crossing": "a crossing of the structural grid"}


def _generate_option(group_id: str, label: str, strategy: str, view, source_id: str, sites: list, axes: list, roof: bool, level_id, level_to_key,
                     new_id, rel_counter) -> GAOption:
    """Builds one GA option's candidates (only the sites that do not already have a candidate_id -- an existing, already-proposed column is
    referenced, never re-proposed) and its beams and support proposals."""
    option = GAOption(group_id, label, strategy)
    where = f"on the {view.title or view.level_key or 'plan'}"
    added = 0
    for s in sites:
        if s.candidate_id is not None:
            continue
        place = _where_point(axes, s.xy)
        c = StructuralCandidate(
            id=new_id(), kind=CandidateKind.COLUMN_CANDIDATE, source_id=source_id, role="column", condition=ElementCondition.NEW,
            reason=f"{label}: a preliminary column proposed {where}{f' {place}' if place else ''}, at {_BASIS_WORDS[s.basis]}. This is a "
                   "synthesised framing suggestion, not read from a drawn column symbol; no section is confirmed. It is one of two ways Oracle "
                   "could frame this level -- see the other option too.",
            confidence=GA_CONFIDENCE, evidence=s.evidence, level_key=view.level_key, level_to_key=level_to_key, level_id=level_id,
            geometry_mm=(s.xy,), frame=view.frame, grid=place, ga_group=group_id, required=True, proposed_attributes={"section": dict(DEFAULT_COLUMN_SECTION)})
        s.candidate_id = c.id
        option.candidates.append(c)
        added += 1
    option.assumptions.append(f"{added} new column(s) proposed to complete the framing; {len(sites) - added} column(s) already proposed from the "
                              "drawing are reused as they stand.")
    section = DEFAULT_ROOF_BEAM_SECTION if roof else DEFAULT_BEAM_SECTION
    for line in _line_groups(sites):
        for a, b in zip(line, line[1:]):
            evidence = tuple(dict.fromkeys(a.evidence + b.evidence))
            beam = StructuralCandidate(
                id=new_id(), kind=CandidateKind.BEAM_CANDIDATE, source_id=source_id, role="beam", condition=ElementCondition.NEW,
                reason=f"{label}: a preliminary beam between two columns of this option ({a.basis.replace('_', ' ')} to {b.basis.replace('_', ' ')}), "
                       f"{math.hypot(a.xy[0] - b.xy[0], a.xy[1] - b.xy[1]) / 1000.0:.1f} m. No size is confirmed.",
                confidence=GA_CONFIDENCE, evidence=evidence, level_key=view.level_key, level_id=level_id, geometry_mm=(a.xy, b.xy), frame=view.frame,
                ga_group=group_id, required=True, proposed_attributes={"section": dict(section)})
            option.candidates.append(beam)
            for end, at in ((a, "start"), (b, "end")):
                interior = line.index(end) not in (0, len(line) - 1)
                subtype = "fixed" if interior else "pinned"
                words = "an intermediate support along this line: Oracle proposes FIXED" if interior else "the end of this run: Oracle proposes PINNED"
                sr = StructuralRelationship(
                    id=f"SR-{rel_counter[0]:04d}", relation=RelationKind.SUPPORT, subject=beam.id, source_id=source_id, other=end.candidate_id,
                    subtype=subtype, reason=f"{label}: the {at} of this beam meets a column that is {words} (preliminary; the engineer decides).",
                    confidence=GA_CONFIDENCE, evidence=beam.evidence, required=False, ga_group=group_id)
                rel_counter[0] += 1
                option.relationships.append(sr)
    return option


# ---------------------------------------------------------------- slab panels: grid subdivision and classification

def _classify_panel(lx: float, ly: float, cont_x0: bool, cont_x1: bool, cont_y0: bool, cont_y1: bool) -> tuple:
    """The panel's case, from its own extents (lx along x, ly along y) and which of its four edges are continuous. "Short edge" here means an
    edge whose OWN LENGTH is the shorter of the panel's two edge-lengths (stated once, here, since the nine-case table is not itself in the
    approved architecture): if lx < ly, the two edges of length lx (at y0/y1) are read as the short edges. The plain geometry is always in the
    proposal's reason as well, so the case name is never the only way to check it. Returns (case, direction_deg)."""
    if min(lx, ly) <= 0:
        return "unclassified", None
    ratio = max(lx, ly) / min(lx, ly)
    if ratio >= PANEL_ONE_WAY_RATIO:
        return "one_way", (0.0 if lx < ly else 90.0)               # spans the SHORT direction: along x if x is the short span, else along y
    if lx <= ly:
        short, long_ = (cont_y0, cont_y1), (cont_x0, cont_x1)
    else:
        short, long_ = (cont_x0, cont_x1), (cont_y0, cont_y1)
    d_short, d_long = short.count(False), long_.count(False)
    case = {
        (0, 0): "interior_panel", (1, 0): "one_short_edge_discontinuous", (0, 1): "one_long_edge_discontinuous",
        (1, 1): "two_adjacent_edges_discontinuous", (2, 0): "two_short_edges_discontinuous", (0, 2): "two_long_edges_discontinuous",
        (2, 1): "one_long_edge_continuous", (1, 2): "one_short_edge_continuous", (2, 2): "four_edges_discontinuous",
    }[(d_short, d_long)]
    return case, None


def _edge_words(cont_x0, cont_x1, cont_y0, cont_y1) -> str:
    def w(name, c):
        return f"{name} {'continuous' if c else 'discontinuous'}"
    return "; ".join([w("west", cont_x0), w("east", cont_x1), w("south", cont_y0), w("north", cont_y1)])


def _slab_panels(view, observations, axes: list, footprint: tuple, source_id: str, level_id, new_id) -> tuple:
    """One StructuralCandidate per grid cell (plus a cantilever strip where the footprint overhangs the outermost grid line), classified
    mechanically from edge continuity. Shared across GA options (see module docstring): the panel grid comes from the structural axes, not from
    which column layout is eventually chosen. Returns (panels, notes)."""
    hs = sorted({p for d, p, _l in axes if d == "h"})
    vs = sorted({p for d, p, _l in axes if d == "v"})
    lookup = _axis_lookup(observations)
    where = f"on the {view.title or view.level_key or 'plan'}"
    if len(hs) < 2 or len(vs) < 2:
        return [], [f"{where}: fewer than two grid lines in one direction, so panels cannot be subdivided by grid (the whole footprint is "
                    "proposed as one panel by the base structural-intent engine instead)."]
    x0, y0, x1, y1 = footprint
    panels = []
    m, n = len(hs) - 1, len(vs) - 1
    overhang = {"west": x0 <= vs[0] - CANTILEVER_MIN_MM, "east": x1 >= vs[-1] + CANTILEVER_MIN_MM,
               "south": y0 <= hs[0] - CANTILEVER_MIN_MM, "north": y1 >= hs[-1] + CANTILEVER_MIN_MM}
    for i in range(m):
        for j in range(n):
            px0, px1, py0, py1 = vs[j], vs[j + 1], hs[i], hs[i + 1]
            cont_x0 = j > 0 or overhang["west"]
            cont_x1 = j < n - 1 or overhang["east"]
            cont_y0 = i > 0 or overhang["south"]
            cont_y1 = i < m - 1 or overhang["north"]
            case, direction = _classify_panel(px1 - px0, py1 - py0, cont_x0, cont_x1, cont_y0, cont_y1)
            evidence = tuple(dict.fromkeys(EvidenceRef("observation", o.id, _exactness(o)) for o in
                                           (_nearest_axis(lookup, "v", px0), _nearest_axis(lookup, "v", px1),
                                            _nearest_axis(lookup, "h", py0), _nearest_axis(lookup, "h", py1)) if o is not None))
            if not evidence:
                continue
            attrs = {"thickness_mm": DEFAULT_SLAB_THICKNESS_MM, "load_transfer_case": case}
            if direction is not None:
                attrs["load_direction_deg"] = direction
            reason = (f"A grid panel {where}, {(px1 - px0) / 1000.0:.1f} m by {(py1 - py0) / 1000.0:.1f} m. Edges: {_edge_words(cont_x0, cont_x1, cont_y0, cont_y1)}. "
                     f"Proposed reading: {case.replace('_', ' ')}" + (f", spanning at {direction:.0f} deg" if direction is not None else "") + ". "
                     "Oracle has no way to know this room's use from the drawing, so no live load or additional dead load is proposed: state them "
                     "when you decide this panel. Thickness is an assumed preliminary value, not a design size.")
            panels.append(StructuralCandidate(
                id=new_id(), kind=CandidateKind.SLAB_PANEL_CANDIDATE, source_id=source_id, role="slab", condition=ElementCondition.NEW, reason=reason,
                confidence=GA_CONFIDENCE, evidence=evidence, level_key=view.level_key, level_id=level_id,
                geometry_mm=((px0, py0), (px1, py0), (px1, py1), (px0, py1)), frame=view.frame, required=True, proposed_attributes=attrs))
    notes = []
    for side, extends in overhang.items():
        if not extends:
            continue
        notes.append(f"{where}: the wall extends past the {side} grid line; a cantilever strip on that side is not subdivided further "
                     "(read the whole-footprint panel there, or ask Oracle once beams are decided).")
    return panels, notes


# ---------------------------------------------------------------- putting one source's levels together

def generate_ga_options(approved, source_id: str, *, first_candidate: int = 1, first_relationship: int = 1, existing_columns: Optional[dict] = None) -> GAResult:
    """Two preliminary framing options (or one, explained) for every approved plan level of ONE source, plus level-wide slab panels.
    `existing_columns`: level_key -> [(candidate_id, (x, y), evidence tuple)] of column_candidates the base engine already proposed or the
    engineer already accepted; GA never re-proposes these, only adds what completes a framing."""
    result = GAResult()
    existing_columns = existing_columns or {}
    plan_views = {v.id: v for v in approved.views if v.kind == PLAN and v.variant is None}
    by_view: dict = {}
    for o in sorted(approved.observations, key=lambda o: o.id):
        if o.view_id in plan_views:
            by_view.setdefault(o.view_id, []).append(o)
    counter = [first_candidate]

    def new_id() -> str:
        i = f"SC-{counter[0]:04d}"
        counter[0] += 1
        return i

    rel_counter = [first_relationship]
    option_a = GAOption("A", f"{source_id}: Option A", "More columns, shorter beam spans: every wall intersection and grid crossing Oracle can "
                        "confidently read is framed.")
    option_b = GAOption("B", f"{source_id}: Option B", "Fewer columns, longer beam spans: only the building's perimeter and the wall "
                        "intersections and grid points needed to keep spans reasonable are framed.")
    levels = sorted((l for l in approved.levels if l.key), key=lambda l: l.index)
    keys = [l.key for l in levels]
    level_by_key = {l.key: l.id for l in levels}
    for vid in sorted(plan_views):
        view = plan_views[vid]
        observations = by_view.get(vid, [])
        footprint = _footprint(observations)
        where = f"on the {view.title or view.level_key or 'plan'}"
        if footprint is None:
            result.notes.append(f"{where}: no external wall was read, so no footprint and no preliminary framing can be proposed.")
            continue
        axes = _axes_of(observations)
        walls = _walls_of(observations)
        existing = [_Site(xy, evidence, "observed", cid) for cid, xy, evidence in existing_columns.get(view.level_key, [])]
        sites = _column_sites(observations, existing, walls, axes, footprint)
        if len(sites) < 3:
            result.notes.append(f"{where}: too few wall intersections or grid points ({len(sites)}) to propose a framing scheme.")
        else:
            roof = bool(view.title and "roof" in view.title.lower())
            dense = sites
            sparse = _thin(sites, footprint)
            same = len(dense) == len(sparse) and {round(s.xy[0]) for s in dense} == {round(s.xy[0]) for s in sparse} and \
                {round(s.xy[1]) for s in dense} == {round(s.xy[1]) for s in sparse}
            for group_id, opt_sites in (("A", dense), ("B", None if same else sparse)):
                if opt_sites is None:
                    continue
                target = option_a if group_id == "A" else option_b
                # each option's own copy of the sites, so accepting one candidate_id does not leak into the other option
                own = [_Site(s.xy, s.evidence, s.basis, s.candidate_id) for s in opt_sites]
                level_id = level_by_key.get(view.level_key)
                idx = keys.index(view.level_key) if view.level_key in keys else -1
                level_to_key = keys[idx + 1] if 0 <= idx < len(keys) - 1 else None
                built = _generate_option(target.group_id, target.label, target.strategy, view, source_id, own, axes, roof, level_id, level_to_key,
                                         new_id, rel_counter)
                target.candidates += built.candidates
                target.relationships += built.relationships
                target.assumptions += built.assumptions
                target.sites[view.level_key] = own
            if same:
                result.notes.append(f"{where}: only one viable framing was found -- the sparser reading gives the same columns as the fuller "
                                    "one, so Option B is not offered separately here.")
        panels, panel_notes = _slab_panels(view, observations, axes, footprint, source_id, level_by_key.get(view.level_key), new_id)
        result.panels += panels
        result.notes += panel_notes
    for option in (option_a, option_b):
        if not option.candidates:
            continue
        for lower_key, upper_key in zip(keys, keys[1:]):
            lower, upper = option.sites.get(lower_key, []), option.sites.get(upper_key, [])
            if not lower or not upper:
                continue
            free = list(lower)
            for cu in sorted(upper, key=lambda s: s.candidate_id or ""):
                best = min(free, key=lambda s: math.hypot(s.xy[0] - cu.xy[0], s.xy[1] - cu.xy[1]), default=None)
                d = math.hypot(best.xy[0] - cu.xy[0], best.xy[1] - cu.xy[1]) if best else None
                if best is not None and d <= MATCH_TOL_MM:
                    free.remove(best)
                    r = StructuralRelationship(
                        id=f"SR-{rel_counter[0]:04d}", relation=RelationKind.CONTINUITY, subject=best.candidate_id, source_id=source_id,
                        other=cu.candidate_id, reason=f"{option.label}: columns {d:.0f} mm apart on consecutive levels may be the same column "
                        "continuing. The same position does not prove the same column.", confidence=0.9 - 0.4 * d / MATCH_TOL_MM,
                        evidence=tuple(dict.fromkeys(cu.evidence + best.evidence)), required=False, ga_group=option.group_id)
                else:
                    r = StructuralRelationship(
                        id=f"SR-{rel_counter[0]:04d}", relation=RelationKind.TRANSFER, subject=cu.candidate_id, source_id=source_id, other=None,
                        subtype="possible_transfer", reason=f"{option.label}: this preliminary column on the upper level has no column below it "
                        "in this option: a possible transfer. Oracle does not repair it or call it a transfer; the engineer decides.",
                        confidence=0.4, evidence=cu.evidence, required=True, ga_group=option.group_id)
                rel_counter[0] += 1
                option.relationships.append(r)
    result.options = [o for o in (option_a, option_b) if o.candidates]
    if not result.options and not result.notes:
        result.notes.append(f"No preliminary framing could be proposed for {source_id}.")
    return result


# ---------------------------------------------------------------- registering it: the one impure entry point

def _existing_columns(project, source_id: str) -> dict:
    """level_key -> [(candidate_id, centroid, evidence)] of column candidates already standing (PROPOSED or ACCEPTED, never rejected/overridden/
    superseded) for this source: GA reuses these positions and never re-proposes them."""
    out: dict = {}
    for c in project.structural_candidates:
        if c.source_id != source_id or c.kind.value != "column_candidate" or c.role != "column" or not c.level_key or not c.geometry_mm:
            continue
        if c.status.value not in ("proposed", "accepted"):
            continue
        xs, ys = [p[0] for p in c.geometry_mm], [p[1] for p in c.geometry_mm]
        centroid = (sum(xs) / len(xs), sum(ys) / len(ys))
        out.setdefault(c.level_key, []).append((c.id, centroid, c.evidence))
    return out


def generate_preliminary_ga(project, source_id=None, *, ai=None):
    """Propose two preliminary GA options (plus slab panels) for one source and register them. Refuses if this source already has GA proposals on
    record: regeneration that could silently discard or conflict with an engineer's decision is not implemented here (see the Phase 4B doc);
    reject the existing ones first, or wait for the interactive-editing phase, which will surface the conflict instead of overwriting anything."""
    from oracle.core import ValidationError

    archs = project.architectures
    if not archs:
        raise ValidationError("This project has no architectural interpretation to reason about.")
    if source_id is None:
        if len(archs) > 1:
            raise ValidationError(f"This project has several drawing sources; name the one to reason about: {[a.drawing.id for a in archs]}.")
        source_id = archs[0].drawing.id
    if any(c.source_id == source_id and c.ga_group for c in project.structural_candidates):
        raise ValidationError(f"{source_id} already has preliminary GA proposals on record; reject them first before generating again.")
    approved = project.approved_architecture(source_id)
    if not approved.views:
        raise ValidationError("No view of this drawing has been approved yet: a preliminary GA is proposed only from approved architecture.")
    last = lambda items, p: max((int(i.id[3:]) for i in items if i.id.startswith(p) and i.id[3:].isdigit()), default=0)   # noqa: E731
    result = generate_ga_options(approved, source_id, first_candidate=last(project.structural_candidates, "SC-") + 1,
                                 first_relationship=last(project.structural_relationships, "SR-") + 1,
                                 existing_columns=_existing_columns(project, source_id))
    if ai is not None:
        extra = ai.propose(approved, source_id)
        result.options += extra.options
        result.panels += extra.panels
        result.notes += extra.notes
    all_candidates = result.panels + [c for o in result.options for c in o.candidates]
    all_relationships = [r for o in result.options for r in o.relationships] + result.panel_relationships
    project.add_structural_proposals(all_candidates, all_relationships)
    from oracle.core import EngineeringIssue, IssueCategory, IssueSeverity, Target
    n = max((int(i.id[4:]) for i in project.issues if i.id.startswith("STI-") and i.id[4:].isdigit()), default=0)
    for r in all_relationships:
        if r.subtype == "possible_transfer":
            n += 1
            project.add_issue(EngineeringIssue(f"STI-{n:03d}", IssueSeverity.ERROR, IssueCategory.DISCONTINUOUS_COLUMN, r.reason, Target.structural(r.id),
                                               "oracle.structural_intent", related=(Target.structural(r.subject),)))
    return result
