"""Oracle Studio — General Arrangement

Purpose:
    The GA itself, and everything that follows from it. A GA is stored per framing level as three sets
    on the structural grid: columns (grid intersections), beams (grid segments between neighbouring
    intersections) and slabs (grid bays). From those, `analyse` works out the real structure: beam
    members between supports and their spans, slab panels and their spans and span type, the sections
    (the standard initial sizes until the design changes them), column tributary loads, element numbering,
    and the engineering checks
    (unsupported beam ends, long spans, columns standing in rooms or stairs, columns with nothing below,
    walls above with no beam under them, free slab edges).

Role in Oracle:
    Oracle Studio's engineering core. The AI (oracle.studio.ai) and the engineer (clicks in the UI) both
    only ever edit the three sets; the numbers are always recomputed here, the same way, so they are
    consistent and explainable whoever made the change.

Dependencies:
    oracle.studio.grid. Standard library.

Consumers:
    oracle.studio.project, oracle.studio.ai, oracle.studio.export, tests.

Status:
    Oracle Studio.

Migration/Notes:
    Every member starts at the office's standard initial size (columns 225 x 225, beams 225 x 450, roof
    beams 225 x 300, slabs 150 mm). Those go into STAAD.Pro; the BS 8110 design then confirms them or
    enlarges them (oracle.studio.design), and every size says who set it: "initial", "design" or "engineer".
    Off-grid members, cantilevers and transfer structures are reported, not modelled.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

from . import loads as loads_mod
from .grid import Grid, PlanFacts

FLOOR_LOAD_KPA = 12.0          # factored load per suspended floor, slab + finishes + partitions + imposed (preliminary)
ROOF_LOAD_KPA = 3.0            # factored roof load (sheeting on trusses) where a level has no slab
INITIAL_COLUMN = (225, 225)
INITIAL_BEAM = (225, 450)
INITIAL_ROOF_BEAM = (225, 300)
INITIAL_SLAB = 150
SPAN_WARN_MM = 7500.0
SPAN_LIMIT_MM = 10000.0
CANTILEVER_MAX_MM = 3000.0          # longer than this, a beam with a free end is not taken for a cantilever
SLAB_SPAN_WARN_MM = 6000.0
WALL_NEAR_MM = 300.0
WALL_THICKNESS = 225.0         # blockwork walls the columns sit in; a column's faces are kept flush with them


def initial_beam(level: "LevelGA") -> tuple:
    return INITIAL_ROOF_BEAM if level.is_roof else INITIAL_BEAM


# --- storage ---------------------------------------------------------------------------------------------------

def seg_key(grid: Grid, a: tuple, b: tuple) -> str:
    ra, rb = grid.ref(*a), grid.ref(*b)
    return "~".join(sorted((ra, rb)))


@dataclass
class LevelGA:
    plan_id: str
    name: str                           # "First floor", "Roof"
    prefix: str                         # element-number prefix: "1", "2", "R"
    columns: dict = field(default_factory=dict)     # ref -> {"reason", "source"}
    beams: dict = field(default_factory=dict)       # "A/1~A/2" -> {"reason", "source"}
    slabs: dict = field(default_factory=dict)       # bay name -> {"reason", "source"}
    sizes: dict = field(default_factory=dict)       # element key -> [b, h], replacing the initial size
    sized_by: dict = field(default_factory=dict)    # element key -> "design" | "engineer" (who set sizes[key])
    notes: str = ""
    openings: dict = field(default_factory=dict)    # bay name -> {"kind": "void" | "stair", "reason", "source"}: no slab

    @property
    def is_roof(self) -> bool:
        return self.prefix == "R"

    def set_size(self, key: str, section, by: str) -> None:
        if section:
            self.sizes[key] = [int(v) for v in section]
            self.sized_by[key] = by
        else:
            self.sizes.pop(key, None)
            self.sized_by.pop(key, None)

    def sized(self, key: str) -> str:
        return self.sized_by.get(key, "engineer") if key in self.sizes else "initial"

    def to_dict(self) -> dict:
        return {"plan_id": self.plan_id, "name": self.name, "prefix": self.prefix, "columns": self.columns,
                "beams": self.beams, "slabs": self.slabs, "sizes": self.sizes, "sized_by": self.sized_by, "notes": self.notes,
                "openings": self.openings}

    @classmethod
    def from_dict(cls, d: dict) -> "LevelGA":
        return cls(d["plan_id"], d["name"], d["prefix"], dict(d.get("columns", {})), dict(d.get("beams", {})),
                   dict(d.get("slabs", {})), dict(d.get("sizes", {})), dict(d.get("sized_by", {})), d.get("notes", ""),
                   dict(d.get("openings", {})))

    def set_opening(self, grid: Grid, bay: str, kind: Optional[str]) -> None:
        """Mark a bay as a void or a stair (it then has no slab), or clear the mark (kind None)."""
        if bay not in _bays(grid):
            raise ValueError(f"{bay} is not a grid bay.")
        if kind is None:
            self.openings.pop(bay, None)
            return
        if kind not in ("void", "stair"):
            raise ValueError("An opening is a void or a stair.")
        self.slabs.pop(bay, None)
        self.openings[bay] = {"kind": kind, "reason": "Marked by the engineer.", "source": "engineer"}

    # --- edits, all on the grid ------------------------------------------------------------------------------

    def toggle_column(self, grid: Grid, ref: str, source: str = "engineer") -> bool:
        if grid.parse(ref) is None:
            raise ValueError(f"{ref} is not a grid intersection.")
        if ref in self.columns:
            del self.columns[ref]
            return False
        self.columns[ref] = {"reason": "Placed by the engineer." if source == "engineer" else "", "source": source}
        return True

    def run(self, grid: Grid, ref_a: str, ref_b: str) -> list:
        """The grid segment keys from one intersection to another along one grid line."""
        a, b = grid.parse(ref_a), grid.parse(ref_b)
        if a is None or b is None:
            raise ValueError(f"{ref_a} or {ref_b} is not a grid intersection.")
        if a == b:
            raise ValueError("A beam needs two different intersections.")
        if a[0] == b[0]:
            i, (j0, j1) = a[0], sorted((a[1], b[1]))
            return [seg_key(grid, (i, j), (i, j + 1)) for j in range(j0, j1)]
        if a[1] == b[1]:
            j, (i0, i1) = a[1], sorted((a[0], b[0]))
            return [seg_key(grid, (i, j), (i + 1, j)) for i in range(i0, i1)]
        raise ValueError(f"{ref_a} and {ref_b} are not on the same grid line; Studio beams run along grid lines.")

    def set_beam(self, grid: Grid, ref_a: str, ref_b: str, on: Optional[bool] = None, reason: str = "",
                 source: str = "engineer") -> bool:
        keys = self.run(grid, ref_a, ref_b)
        if on is None:
            on = not all(k in self.beams for k in keys)
        for k in keys:
            if on:
                self.beams.setdefault(k, {"reason": reason or "Placed by the engineer.", "source": source})
            else:
                self.beams.pop(k, None)
        return on

    def set_slab(self, grid: Grid, bay: str, on: Optional[bool] = None, reason: str = "", source: str = "engineer") -> bool:
        if bay not in _bays(grid):
            raise ValueError(f"{bay} is not a grid bay.")
        if on is None:
            on = bay not in self.slabs
        if on:
            self.slabs[bay] = {"reason": reason or "Placed by the engineer.", "source": source}
            self.openings.pop(bay, None)
        else:
            self.slabs.pop(bay, None)
        return on

    def fill_slabs(self, grid: Grid, ref_a: str, ref_b: str, reason: str = "", source: str = "engineer") -> int:
        a, b = grid.parse(ref_a), grid.parse(ref_b)
        if a is None or b is None:
            raise ValueError(f"{ref_a} or {ref_b} is not a grid intersection.")
        (i0, i1), (j0, j1) = sorted((a[0], b[0])), sorted((a[1], b[1]))
        n = 0
        for i in range(i0, i1):
            for j in range(j0, j1):
                self.slabs[grid.bay_name(i, j)] = {"reason": reason, "source": source}
                self.openings.pop(grid.bay_name(i, j), None)
                n += 1
        return n


def node_sides(grid: Grid, i: int, j: int, beam_segs: set, slab_cells: set, facts: Optional[PlanFacts]) -> dict:
    """What leaves a node on each side ("-x", "+x", "-y", "+y"): a wall along the grid line (walls), a beam
    (beams), or slab touching it (slab). Tells a column which way to lie and where it may stand off the grid."""
    nv, nh = len(grid.v), len(grid.h)
    wall_h = facts.wall_h if facts else {}
    wall_v = facts.wall_v if facts else {}

    def seg(a, b):
        return seg_key(grid, a, b)
    out = {}
    for side, (di, dj) in (("-x", (-1, 0)), ("+x", (1, 0)), ("-y", (0, -1)), ("+y", (0, 1))):
        i2, j2 = i + di, j + dj
        inside = 0 <= i2 < nv and 0 <= j2 < nh
        if di:
            wall = inside and wall_h.get((min(i, i2), j), 0.0) >= 0.6
            bays = [(min(i, i2), j - 1), (min(i, i2), j)]
        else:
            wall = inside and wall_v.get((i, min(j, j2)), 0.0) >= 0.6
            bays = [(i - 1, min(j, j2)), (i, min(j, j2))]
        beam = inside and seg((i, j), (i2, j2)) in beam_segs
        out[side] = {"wall": bool(wall), "beam": bool(beam), "slab": any(c in slab_cells for c in bays)}
    return out


def column_long_axis(sides: dict) -> Optional[str]:
    """The direction a rectangular column should lie in: along its walls (else its beams)."""
    def score(axis, what):
        return sum(sides[f"{sg}{axis}"][what] for sg in "-+")
    for what in ("wall", "beam"):
        x, y = score("x", what), score("y", what)
        if x != y:
            return "x" if x > y else "y"
    return None


def column_offset(section, sides: dict) -> tuple:
    """(dx, dy) of a column's centre from its grid node, so that a column longer or wider than the wall stays
    inside the walls: where something leaves the node on one side only, the column moves that way until its
    other face is flush with the face of the wall on the grid line (an eccentric column)."""
    out = []
    for dim, axis in zip(section, "xy"):
        extra = (float(dim) - WALL_THICKNESS) / 2.0
        if extra <= 0:
            out.append(0.0)
            continue
        neg = any(sides[f"-{axis}"].values())
        pos = any(sides[f"+{axis}"].values())
        out.append(extra if pos and not neg else -extra if neg and not pos else 0.0)
    return round(out[0], 1), round(out[1], 1)


def _panel_use(level: "LevelGA", grid: Grid, cells, above: Optional[PlanFacts]) -> tuple:
    """(use, where it came from, [(use, room name) found]) of a slab panel: the engineer's choice on any of its
    bays, else the room names and stairs of the floor it carries (the plan above this framing level), else the
    roof or the default. A panel of several uses takes the heaviest."""
    chosen = [level.slabs.get(grid.bay_name(i, j), {}).get("use") for i, j in cells]
    chosen = [u for u in chosen if u in loads_mod.USES]
    if chosen:
        return loads_mod.heaviest(chosen), "engineer", []
    found = []
    if above is not None:
        for i, j in cells:
            x0, x1, y0, y1 = grid.v[i].pos, grid.v[i + 1].pos, grid.h[j].pos, grid.h[j + 1].pos
            for x, y, text in above.rooms:
                if x0 <= x <= x1 and y0 <= y <= y1:
                    use = loads_mod.classify(text)
                    if use:
                        found.append((use, text))
            for sx0, sy0, sx1, sy1 in above.stairs:
                ov = max(0.0, min(x1, sx1) - max(x0, sx0)) * max(0.0, min(y1, sy1) - max(y0, sy0))
                if ov > 0.25 * (x1 - x0) * (y1 - y0):
                    found.append(("circulation", "stair"))
    found = list(dict.fromkeys(found))
    if found:
        return loads_mod.heaviest([u for u, _ in found]), "plan", found
    # a room's name is written once, in one of its bays: the others take the nearest name in sight (no wall
    # between them on the plan)
    if above is not None:
        near = [_room_in_sight(above, ((grid.v[i].pos + grid.v[i + 1].pos) / 2, (grid.h[j].pos + grid.h[j + 1].pos) / 2))
                for i, j in cells]
        near = list(dict.fromkeys(n for n in near if n))
        if near:
            return loads_mod.heaviest([u for u, _ in near]), "nearby", near
    if above is None and level.is_roof:
        return "roof", "roof", []
    return "default", "default", []


ROOM_SIGHT_MM = 12000.0


def _crosses(p, q, a, b) -> bool:
    """Whether segments p-q and a-b properly cross."""
    def orient(u, v, w):
        return (v[0] - u[0]) * (w[1] - u[1]) - (v[1] - u[1]) * (w[0] - u[0])
    d1, d2 = orient(a, b, p), orient(a, b, q)
    d3, d4 = orient(p, q, a), orient(p, q, b)
    return d1 * d2 < 0 and d3 * d4 < 0


def _room_in_sight(facts: PlanFacts, at) -> Optional[tuple]:
    """(use, room name) of the nearest classified room name that can be seen from `at` without crossing a wall,
    cached on the plan's facts."""
    cache = facts.__dict__.setdefault("_sight", {})
    key = (round(at[0]), round(at[1]))
    if key in cache:
        return cache[key]
    best = None
    for x, y, text in facts.rooms:
        use = loads_mod.classify(text)
        if not use:
            continue
        dist = math.hypot(x - at[0], y - at[1])
        if dist > ROOM_SIGHT_MM or (best is not None and dist >= best[0]):
            continue
        lo_x, hi_x, lo_y, hi_y = min(x, at[0]), max(x, at[0]), min(y, at[1]), max(y, at[1])
        blocked = False
        for a, b in facts.walls:
            if max(a[0], b[0]) < lo_x or min(a[0], b[0]) > hi_x or max(a[1], b[1]) < lo_y or min(a[1], b[1]) > hi_y:
                continue
            if _crosses(at, (x, y), a, b):
                blocked = True
                break
        if not blocked:
            best = (dist, use, text)
    cache[key] = (best[1], best[2]) if best else None
    return cache[key]


def _bays(grid: Grid) -> dict:
    return {grid.bay_name(i, j): (i, j) for i in range(len(grid.v) - 1) for j in range(len(grid.h) - 1)}


# --- analysis --------------------------------------------------------------------------------------------------

@dataclass
class Issue:
    severity: str                   # "error" | "warning" | "info"
    message: str
    at: Optional[tuple] = None      # plan-local mm, for "show me"
    element: Optional[str] = None

    def to_dict(self) -> dict:
        return {"severity": self.severity, "message": self.message, "at": [round(v) for v in self.at] if self.at else None,
                "element": self.element}


def _dist_point_seg(p, a, b) -> float:
    (px, py), (ax, ay), (bx, by) = p, a, b
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _room_at(facts: PlanFacts, x: float, y: float) -> Optional[str]:
    best = min(facts.rooms, key=lambda r: math.hypot(r[0] - x, r[1] - y), default=None)
    if best and math.hypot(best[0] - x, best[1] - y) < 4000:
        return best[2]
    return None


def analyse_level(level: LevelGA, grid: Grid, facts: Optional[PlanFacts], above: Optional[PlanFacts],
                  below_columns: Optional[set], column_loads_above: dict, numbering: dict,
                  below_beams: Optional[set] = None) -> dict:
    """Everything the UI, the export and the AI need about one framing level. `column_loads_above` maps a
    ref to the factored axial load (kN) its column carries from the levels above; `numbering` maps a
    column ref to its C-number (shared across levels)."""
    issues: list = []
    nv, nh = len(grid.v), len(grid.h)
    beam_segs = set(level.beams)
    cols = {r for r in level.columns if grid.parse(r) is not None}

    def seg(a, b):
        return seg_key(grid, a, b)

    def has_col(i, j):
        return grid.ref(i, j) in cols

    # beam members: runs along a grid line, broken at every support
    def supported(i, j, orient) -> bool:
        if has_col(i, j):
            return True
        if orient == "V":              # a vertical beam is carried by a horizontal beam passing through
            left = i > 0 and seg((i - 1, j), (i, j)) in beam_segs
            right = i < nv - 1 and seg((i, j), (i + 1, j)) in beam_segs
        else:
            left = j > 0 and seg((i, j - 1), (i, j)) in beam_segs
            right = j < nh - 1 and seg((i, j), (i, j + 1)) in beam_segs
        return left and right

    members = []
    for i in range(nv):                                  # along vertical axes
        j = 0
        while j < nh - 1:
            if seg((i, j), (i, j + 1)) not in beam_segs:
                j += 1
                continue
            start = j
            while j < nh - 1 and seg((i, j), (i, j + 1)) in beam_segs:
                j += 1
                if supported(i, j, "V") and j < nh - 1 and seg((i, j), (i, j + 1)) in beam_segs:
                    members.append(("V", i, start, j))
                    start = j
            members.append(("V", i, start, j))
    for j in range(nh):                                  # along horizontal axes
        i = 0
        while i < nv - 1:
            if seg((i, j), (i + 1, j)) not in beam_segs:
                i += 1
                continue
            start = i
            while i < nv - 1 and seg((i, j), (i + 1, j)) in beam_segs:
                i += 1
                if supported(i, j, "H") and i < nv - 1 and seg((i, j), (i + 1, j)) in beam_segs:
                    members.append(("H", j, start, i))
                    start = i
            members.append(("H", j, start, i))

    # members of one continuous line of beams share continuity
    line_counts: dict = {}
    ends_on_line: dict = {}
    for m in members:
        line_counts[(m[0], m[1])] = line_counts.get((m[0], m[1]), 0) + 1
        for n in (m[2], m[3]):
            ends_on_line[(m[0], m[1], n)] = ends_on_line.get((m[0], m[1], n), 0) + 1
    members.sort(key=lambda m: (0 if m[0] == "H" else 1, -grid.h[m[1]].pos if m[0] == "H" else grid.v[m[1]].pos, m[2]))

    def ends_of(m):
        orient, axis, s, e = m
        return ((axis, s), (axis, e)) if orient == "V" else ((s, axis), (e, axis))

    # cantilevers: a short beam with one free end, held at the other by a column or by the beam line carrying on
    # through it. Their free ends: node -> the cantilever's member index
    cantilever_tip: dict = {}
    for k, m in enumerate(members, start=1):
        a, b = ends_of(m)
        free = [n for n in (a, b) if not supported(n[0], n[1], m[0])]
        if len(free) != 1:
            continue
        held = b if free[0] == a else a
        pa, pb = grid.node(*a), grid.node(*b)
        n_held = held[1] if m[0] == "V" else held[0]
        carried_on = has_col(*held) or ends_on_line.get((m[0], m[1], n_held), 0) > 1
        if carried_on and math.hypot(pb[0] - pa[0], pb[1] - pa[1]) <= CANTILEVER_MAX_MM:
            cantilever_tip.setdefault(free[0], []).append(k)
    # beams with a free end: which meet at each free node, and whether each is held at its other end
    free_at: dict = {}
    held_elsewhere: dict = {}
    for k, m in enumerate(members, start=1):
        a, b = ends_of(m)
        for end, other in ((a, b), (b, a)):
            if not supported(end[0], end[1], m[0]):
                free_at.setdefault(end, []).append(k)
                held_elsewhere[(k, end)] = supported(other[0], other[1], m[0]) or other in cantilever_tip
    corner_told: set = set()
    beams_out = []
    for k, (orient, axis, s, e) in enumerate(members, start=1):
        if orient == "V":
            a, b = (axis, s), (axis, e)
        else:
            a, b = (s, axis), (e, axis)
        pa, pb = grid.node(*a), grid.node(*b)
        span = math.hypot(pb[0] - pa[0], pb[1] - pa[1])
        continuous = line_counts[(orient, axis)] > 1
        bid = f"{level.prefix}B{k}"
        key = f"beam:{grid.ref(*a)}-{grid.ref(*b)}"
        section = tuple(level.sizes.get(key) or initial_beam(level))
        first = seg(a, (a[0], a[1] + 1) if orient == "V" else (a[0] + 1, a[1]))
        meta = level.beams.get(first, {})
        beams_out.append({"id": bid, "key": key, "from": grid.ref(*a), "to": grid.ref(*b), "a": [round(pa[0]), round(pa[1])],
                          "b": [round(pb[0]), round(pb[1])], "span": round(span), "section": list(section),
                          "sized": level.sized(key), "continuous": continuous,
                          # an end is continuous where the next beam on the line carries on from it; otherwise it is a
                          # discontinuous (pinned) end
                          "cont_a": ends_on_line[(orient, axis, s)] > 1, "cont_b": ends_on_line[(orient, axis, e)] > 1,
                          "reason": meta.get("reason", ""), "source": meta.get("source", "")})
        mid = ((pa[0] + pb[0]) / 2, (pa[1] + pb[1]) / 2)
        if span > SPAN_LIMIT_MM:
            issues.append(Issue("error", f"{bid} spans {span / 1000:.1f} m between {grid.ref(*a)} and {grid.ref(*b)}: too long "
                                         "for an ordinary RC beam. Add a column or rethink the framing.", mid, bid))
        elif span > SPAN_WARN_MM:
            issues.append(Issue("warning", f"{bid} spans {span / 1000:.1f} m; expect the design to need a deeper beam than "
                                           f"{section[1]} mm. A column in between would help if the architecture allows it.", mid, bid))
        beams_out[-1]["cantilever"] = k in cantilever_tip.get(a, []) or k in cantilever_tip.get(b, [])
        for end in (a, b):
            if not supported(end[0], end[1], orient):
                perp = _perpendicular_beams(grid, beam_segs, end, orient)
                tips = cantilever_tip.get(end, [])
                if k in tips:
                    issues.append(Issue("info", f"{bid} cantilevers {span / 1000:.2f} m to a free end at {grid.ref(*end)}.",
                                        grid.node(*end), bid))
                elif tips:
                    issues.append(Issue("warning", f"{bid} is carried at {grid.ref(*end)} by the tip of the cantilever "
                                                   f"{level.prefix}B{tips[0]}: check that cantilever for the load.", grid.node(*end), bid))
                elif perp == 0:
                    issues.append(Issue("error", f"{bid} ends at {grid.ref(*end)} with no column and no beam to sit on.",
                                        grid.node(*end), bid))
                elif end in corner_told:
                    continue                                        # one message for the corner, not one per beam
                elif all(held_elsewhere[(m, end)] for m in free_at.get(end, [])):
                    corner_told.add(end)
                    issues.append(Issue("warning", f"Beams meet at {grid.ref(*end)} with no column: each is held at its other "
                                                   "end, so the corner hangs on them (a grillage). Check them, or add a column.",
                                        grid.node(*end), bid))
                else:
                    corner_told.add(end)
                    issues.append(Issue("error", f"Beams meet at {grid.ref(*end)} with no column under them: add a column "
                                                 f"there or continue one beam through.", grid.node(*end), bid))

    # slab panels: bays joined across edges that have no beam
    bays = _bays(grid)
    slab_cells = {bays[b] for b in level.slabs if b in bays}
    parent = {c: c for c in slab_cells}

    def find(c):
        while parent[c] != c:
            parent[c] = parent[parent[c]]
            c = parent[c]
        return c

    for (i, j) in slab_cells:
        if (i + 1, j) in slab_cells and seg((i + 1, j), (i + 1, j + 1)) not in beam_segs:
            parent[find((i, j))] = find((i + 1, j))
        if (i, j + 1) in slab_cells and seg((i, j + 1), (i + 1, j + 1)) not in beam_segs:
            parent[find((i, j))] = find((i, j + 1))
    groups: dict = {}
    for c in slab_cells:
        groups.setdefault(find(c), []).append(c)
    # a slab that is not a rectangle (an L, or a ring of corridor bays) spans as rectangles: split it into the
    # largest rectangles it contains, each a panel of its own, joined to its neighbours without a beam
    joined: set = set()                     # (cell, cell) pairs inside one slab but in different panels
    rects = []
    for cells in groups.values():
        parts = _rectangles(set(cells), grid)
        if len(parts) > 1:
            where = {c: n for n, part in enumerate(parts) for c in part}
            for c in cells:
                for d in ((1, 0), (0, 1)):
                    o = (c[0] + d[0], c[1] + d[1])
                    if o in where and where[o] != where[c]:
                        joined.add((c, o))
                        joined.add((o, c))
        rects.extend(parts)
    panels = sorted(rects, key=lambda cs: (-max(grid.h[j + 1].pos for _, j in cs), min(grid.v[i].pos for i, _ in cs)))
    panel_of = {c: n for n, cs in enumerate(panels) for c in cs}
    slabs_out = []
    bay_area_by_node: dict = {}
    for k, cells in enumerate(panels, start=1):
        sid = f"{level.prefix}S{k}"
        x0 = min(grid.v[i].pos for i, _ in cells)
        x1 = max(grid.v[i + 1].pos for i, _ in cells)
        y0 = min(grid.h[j].pos for _, j in cells)
        y1 = max(grid.h[j + 1].pos for _, j in cells)
        lx, ly = sorted((x1 - x0, y1 - y0))
        neighbours = any(((i + di, j + dj) in slab_cells and panel_of[(i + di, j + dj)] != panel_of[cells[0]])
                         for i, j in cells for di, dj in ((1, 0), (-1, 0), (0, 1), (0, -1)))
        thickness = level.sizes[f"slab:{sid}"][1] if f"slab:{sid}" in level.sizes else INITIAL_SLAB
        kind = "two-way" if ly / max(lx, 1.0) <= 2.0 else "one-way"
        free_edges = []
        for i, j in cells:
            for (di, dj), (na, nb) in (((0, -1), ((i, j), (i + 1, j))), ((0, 1), ((i, j + 1), (i + 1, j + 1))),
                                       ((-1, 0), ((i, j), (i, j + 1))), ((1, 0), ((i + 1, j), (i + 1, j + 1)))):
                if (i + di, j + dj) in cells or ((i, j), (i + di, j + dj)) in joined:
                    continue
                if seg(na, nb) not in beam_segs:
                    free_edges.append(f"{grid.ref(*na)}–{grid.ref(*nb)}")
        big = max(cells, key=lambda c: (grid.v[c[0] + 1].pos - grid.v[c[0]].pos) * (grid.h[c[1] + 1].pos - grid.h[c[1]].pos))
        label_at = ((grid.v[big[0]].pos + grid.v[big[0] + 1].pos) / 2, (grid.h[big[1]].pos + grid.h[big[1] + 1].pos) / 2)
        meta = level.slabs.get(grid.bay_name(*cells[0]), {})
        use, use_from, found = _panel_use(level, grid, cells, above)
        slabs_out.append({"id": sid, "bays": [[i, j] for i, j in sorted(cells)], "lx": round(lx), "ly": round(ly),
                          "type": kind, "thickness": thickness, "at": [round(label_at[0]), round(label_at[1])],
                          "free_edges": free_edges, "reason": meta.get("reason", ""), "source": meta.get("source", ""),
                          "use": use, "use_label": loads_mod.label(use), "use_from": use_from, "rooms": found,
                          "qk": loads_mod.USES[use][1]})
        kinds = {u for u, _ in found if loads_mod.USES[u][1] != loads_mod.USES[use][1]} if use_from == "plan" else set()
        if kinds:
            issues.append(Issue("info", f"Slab {sid} spans more than one use ({', '.join(sorted({n for _, n in found}))}); "
                                        f"it is loaded for the heaviest, {loads_mod.label(use).lower()} "
                                        f"({loads_mod.USES[use][1]} kN/m²).", label_at, sid))
        if lx > SLAB_SPAN_WARN_MM:
            issues.append(Issue("warning", f"Slab {sid} has a {lx / 1000:.1f} m short span; a beam across it would keep the "
                                           f"slab to a normal thickness.", label_at, sid))
        if free_edges:
            issues.append(Issue("warning", f"Slab {sid} has {len(free_edges)} edge(s) with no beam under them "
                                           f"({', '.join(free_edges[:3])}{'…' if len(free_edges) > 3 else ''}).", label_at, sid))
        for i, j in cells:
            area = (grid.v[i + 1].pos - grid.v[i].pos) * (grid.h[j + 1].pos - grid.h[j].pos) / 1e6
            corners = [(i, j), (i + 1, j), (i, j + 1), (i + 1, j + 1)]
            _share(bay_area_by_node, grid, cols, corners, area * FLOOR_LOAD_KPA)

    if not slab_cells:                                   # a roof level: trusses/sheeting over the framed bays
        for i in range(nv - 1):
            for j in range(nh - 1):
                edges = [seg((i, j), (i + 1, j)), seg((i, j + 1), (i + 1, j + 1)), seg((i, j), (i, j + 1)), seg((i + 1, j), (i + 1, j + 1))]
                if sum(e in beam_segs for e in edges) >= 2:
                    area = (grid.v[i + 1].pos - grid.v[i].pos) * (grid.h[j + 1].pos - grid.h[j].pos) / 1e6
                    _share(bay_area_by_node, grid, cols, [(i, j), (i + 1, j), (i, j + 1), (i + 1, j + 1)], area * ROOF_LOAD_KPA)

    # columns
    cols_out = []
    loads: dict = {}
    for ref in sorted(cols, key=lambda r: numbering.get(r, 10 ** 6)):
        i, j = grid.parse(ref)
        x, y = grid.node(i, j)
        load = bay_area_by_node.get(ref, 0.0) + column_loads_above.get(ref, 0.0)
        loads[ref] = load
        key = f"col:{ref}"
        section = tuple(level.sizes.get(key) or INITIAL_COLUMN)          # (along x, along y)
        cid = f"C{numbering.get(ref, '?')}"
        meta = level.columns[ref]
        sides = node_sides(grid, i, j, beam_segs, slab_cells, facts)
        dx, dy = column_offset(section, sides)
        cols_out.append({"id": cid, "key": key, "ref": ref, "x": round(x), "y": round(y), "section": list(section),
                         "offset": [dx, dy], "long_axis": column_long_axis(sides),
                         "sized": level.sized(key), "load_kn": round(load),
                         "stacked": below_columns is None or ref in below_columns, "reason": meta.get("reason", ""), "source": meta.get("source", "")})
        connected = any(k in beam_segs for k in _node_segs(grid, i, j))
        if not connected:
            issues.append(Issue("warning", f"{cid} at {ref} has no beam framing into it at the {level.name.lower()} level.", (x, y), cid))
        if below_columns is not None and ref not in below_columns:
            if below_beams and any(k in below_beams for k in _node_segs(grid, i, j)):
                issues.append(Issue("info", f"{cid} at {ref} stands on a beam of the floor below (a stub column); that beam "
                                            "carries it.", (x, y), cid))
            else:
                issues.append(Issue("warning", f"{cid} at {ref} has no column below it: its load needs a transfer beam.", (x, y), cid))
        if facts is not None:
            # only on a plan with walls to speak of: a GA drawing (a stray wall line or two) has none to be free of
            if len(facts.walls) >= 12 and min(_dist_point_seg((x, y), a, b) for a, b in facts.walls) > WALL_NEAR_MM:
                room = _room_at(facts, x, y)
                issues.append(Issue("warning", f"{cid} at {ref} stands free of any wall{f' (in {room})' if room else ''}: "
                                               "check it with the architect.", (x, y), cid))
            for sx0, sy0, sx1, sy1 in facts.stairs:
                if sx0 + 50 < x < sx1 - 50 and sy0 + 50 < y < sy1 - 50:
                    issues.append(Issue("warning", f"{cid} at {ref} is inside a stair.", (x, y), cid))

    # walls above that nothing carries, reported as one run per grid line
    if above is not None:
        runs = []
        for i in range(nv):
            cur = None
            for j in range(nh - 1):
                bad = above.wall_v.get((i, j), 0) >= 0.6 and seg((i, j), (i, j + 1)) not in beam_segs
                if bad and cur is None:
                    cur = [(i, j), (i, j + 1)]
                elif bad:
                    cur[1] = (i, j + 1)
                elif cur is not None:
                    runs.append(cur)
                    cur = None
            if cur is not None:
                runs.append(cur)
        for j in range(nh):
            cur = None
            for i in range(nv - 1):
                bad = above.wall_h.get((i, j), 0) >= 0.6 and seg((i, j), (i + 1, j)) not in beam_segs
                if bad and cur is None:
                    cur = [(i, j), (i + 1, j)]
                elif bad:
                    cur[1] = (i + 1, j)
                elif cur is not None:
                    runs.append(cur)
                    cur = None
            if cur is not None:
                runs.append(cur)
        for a, b in runs:
            pa, pb = grid.node(*a), grid.node(*b)
            length = math.hypot(pb[0] - pa[0], pb[1] - pa[1])
            issues.append(Issue("warning", f"The wall above along {grid.ref(*a)}–{grid.ref(*b)} ({length / 1000:.1f} m) has no beam "
                                           "under it.", ((pa[0] + pb[0]) / 2, (pa[1] + pb[1]) / 2)))

    order = {"error": 0, "warning": 1, "info": 2}
    issues.sort(key=lambda s: order[s.severity])
    bays = _bays(grid)
    openings_out = []
    for name, meta in level.openings.items():
        if name in bays:
            i, j = bays[name]
            openings_out.append({"bay": name, "cell": [i, j], "kind": meta.get("kind", "void"), "source": meta.get("source", ""),
                                 "reason": meta.get("reason", ""),
                                 "rect": [grid.v[i].pos, grid.h[j].pos, grid.v[i + 1].pos, grid.h[j + 1].pos]})
    return {"plan_id": level.plan_id, "name": level.name, "prefix": level.prefix, "columns": cols_out, "beams": beams_out,
            "slabs": slabs_out, "openings": openings_out, "issues": [s.to_dict() for s in issues], "notes": level.notes, "column_loads": loads,
            "counts": {"columns": len(cols_out), "beams": len(beams_out), "slabs": len(slabs_out),
                       "voids": sum(o["kind"] == "void" for o in openings_out), "stairs": sum(o["kind"] == "stair" for o in openings_out),
                       "errors": sum(s.severity == "error" for s in issues), "warnings": sum(s.severity == "warning" for s in issues)}}


def _rectangles(cells: set, grid: Grid) -> list:
    """Split a set of bays into rectangles, largest area first (a rectangle is a single panel as it is)."""
    left = set(cells)
    out = []
    while left:
        best, best_area = None, -1.0
        for (i0, j0) in left:
            for i1 in range(i0, max(i for i, _ in left) + 1):
                if (i1, j0) not in left:
                    break
                j1 = j0
                while all((i, j1 + 1) in left for i in range(i0, i1 + 1)):
                    j1 += 1
                a = (grid.v[i1 + 1].pos - grid.v[i0].pos) * (grid.h[j1 + 1].pos - grid.h[j0].pos)
                if a > best_area:
                    best, best_area = (i0, j0, i1, j1), a
        i0, j0, i1, j1 = best
        part = [(i, j) for i in range(i0, i1 + 1) for j in range(j0, j1 + 1)]
        out.append(part)
        left -= set(part)
    return out


def _share(acc: dict, grid: Grid, cols: set, corners: list, load: float) -> None:
    """A bay's load goes to the columns at its corners; with none, to the nearest column."""
    refs = [grid.ref(*c) for c in corners if grid.ref(*c) in cols]
    if not refs and cols:
        cx = sum(grid.node(*c)[0] for c in corners) / 4
        cy = sum(grid.node(*c)[1] for c in corners) / 4
        refs = [min(cols, key=lambda r: math.hypot(grid.node(*grid.parse(r))[0] - cx, grid.node(*grid.parse(r))[1] - cy))]
    for r in refs:
        acc[r] = acc.get(r, 0.0) + load / len(refs)


def _node_segs(grid: Grid, i: int, j: int) -> list:
    out = []
    if j > 0:
        out.append(seg_key(grid, (i, j - 1), (i, j)))
    if j < len(grid.h) - 1:
        out.append(seg_key(grid, (i, j), (i, j + 1)))
    if i > 0:
        out.append(seg_key(grid, (i - 1, j), (i, j)))
    if i < len(grid.v) - 1:
        out.append(seg_key(grid, (i, j), (i + 1, j)))
    return out


def _perpendicular_beams(grid: Grid, segs: set, node: tuple, orient: str) -> int:
    i, j = node
    if orient == "V":
        cands = [((i - 1, j), (i, j)), ((i, j), (i + 1, j))]
    else:
        cands = [((i, j - 1), (i, j)), ((i, j), (i, j + 1))]
    n = 0
    for a, b in cands:
        if 0 <= a[0] < len(grid.v) and 0 <= b[0] < len(grid.v) and 0 <= a[1] < len(grid.h) and 0 <= b[1] < len(grid.h):
            if seg_key(grid, a, b) in segs:
                n += 1
    return n
