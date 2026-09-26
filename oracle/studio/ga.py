"""Oracle Studio — General Arrangement

Purpose:
    The GA itself, and everything that follows from it. A GA is stored per framing level as three sets
    on the structural grid: columns (grid intersections), beams (grid segments between neighbouring
    intersections) and slabs (grid bays). From those, `analyse` works out the real structure: beam
    members between supports and their spans, slab panels and their spans and span type, preliminary
    sizes by stated rules of thumb, column tributary loads, element numbering, and the engineering checks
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
    Sizes are PRELIMINARY (BS 8110 span/depth rules of thumb and a 12 kN/m2 per-floor column load), for
    scheming only: they are not a design and every one is labelled as such. Off-grid members, cantilevers
    and transfer structures are reported, not modelled.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

from .grid import Grid, PlanFacts

FLOOR_LOAD_KPA = 12.0          # factored load per suspended floor, slab + finishes + partitions + imposed (preliminary)
ROOF_LOAD_KPA = 3.0            # factored roof load (sheeting on trusses) where a level has no slab
COLUMN_STRESS = 11.8           # N/mm2: 0.35 fcu + 0.67 fy x 1% steel, fcu 25, fy 460 (BS 8110 short braced column)
MIN_COLUMN = 225
MIN_BEAM_DEPTH = 300
SPAN_WARN_MM = 7500.0
SPAN_LIMIT_MM = 10000.0
SLAB_SPAN_WARN_MM = 6000.0
WALL_NEAR_MM = 300.0


def _up25(v: float) -> int:
    return int(math.ceil(v / 25.0) * 25)


def beam_section(span: float, continuous: bool) -> tuple:
    depth = max(MIN_BEAM_DEPTH, _up25(span / (15.0 if continuous else 12.0)))
    return (225 if depth <= 600 else 300, depth)


def slab_thickness(lx: float, continuous: bool) -> int:
    d = lx / ((26.0 if continuous else 20.0) * 1.3)
    return max(125, _up25(d + 30.0))


def column_section(load_kn: float) -> tuple:
    side = max(MIN_COLUMN, _up25(math.sqrt(load_kn * 1000.0 / COLUMN_STRESS)))
    return (side, side)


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
    sizes: dict = field(default_factory=dict)       # element key -> [b, h] engineer overrides
    notes: str = ""

    def to_dict(self) -> dict:
        return {"plan_id": self.plan_id, "name": self.name, "prefix": self.prefix, "columns": self.columns,
                "beams": self.beams, "slabs": self.slabs, "sizes": self.sizes, "notes": self.notes}

    @classmethod
    def from_dict(cls, d: dict) -> "LevelGA":
        return cls(d["plan_id"], d["name"], d["prefix"], dict(d.get("columns", {})), dict(d.get("beams", {})),
                   dict(d.get("slabs", {})), dict(d.get("sizes", {})), d.get("notes", ""))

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
                n += 1
        return n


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
                  below_columns: Optional[set], column_loads_above: dict, numbering: dict) -> dict:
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
    for m in members:
        line_counts[(m[0], m[1])] = line_counts.get((m[0], m[1]), 0) + 1
    members.sort(key=lambda m: (0 if m[0] == "H" else 1, -grid.h[m[1]].pos if m[0] == "H" else grid.v[m[1]].pos, m[2]))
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
        section = tuple(level.sizes.get(key) or beam_section(span, continuous))
        first = seg(a, (a[0], a[1] + 1) if orient == "V" else (a[0] + 1, a[1]))
        meta = level.beams.get(first, {})
        beams_out.append({"id": bid, "key": key, "from": grid.ref(*a), "to": grid.ref(*b), "a": [round(pa[0]), round(pa[1])],
                          "b": [round(pb[0]), round(pb[1])], "span": round(span), "section": list(section),
                          "sized": "engineer" if key in level.sizes else "rule", "continuous": continuous,
                          "reason": meta.get("reason", ""), "source": meta.get("source", "")})
        mid = ((pa[0] + pb[0]) / 2, (pa[1] + pb[1]) / 2)
        if span > SPAN_LIMIT_MM:
            issues.append(Issue("error", f"{bid} spans {span / 1000:.1f} m between {grid.ref(*a)} and {grid.ref(*b)}: too long "
                                         "for an ordinary RC beam. Add a column or rethink the framing.", mid, bid))
        elif span > SPAN_WARN_MM:
            issues.append(Issue("warning", f"{bid} spans {span / 1000:.1f} m; expect a deep beam ({section[1]} mm). "
                                           "A column in between would help if the architecture allows it.", mid, bid))
        for end in (a, b):
            if not supported(end[0], end[1], orient):
                perp = _perpendicular_beams(grid, beam_segs, end, orient)
                if perp == 0:
                    issues.append(Issue("error", f"{bid} ends at {grid.ref(*end)} with no column and no beam to sit on.",
                                        grid.node(*end), bid))
                else:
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
    panels = sorted(groups.values(), key=lambda cs: (-max(grid.h[j + 1].pos for _, j in cs), min(grid.v[i].pos for i, _ in cs)))
    slabs_out = []
    bay_area_by_node: dict = {}
    for k, cells in enumerate(panels, start=1):
        sid = f"{level.prefix}S{k}"
        x0 = min(grid.v[i].pos for i, _ in cells)
        x1 = max(grid.v[i + 1].pos for i, _ in cells)
        y0 = min(grid.h[j].pos for _, j in cells)
        y1 = max(grid.h[j + 1].pos for _, j in cells)
        lx, ly = sorted((x1 - x0, y1 - y0))
        neighbours = any(((i + di, j + dj) in slab_cells and find((i + di, j + dj)) != find(cells[0]))
                         for i, j in cells for di, dj in ((1, 0), (-1, 0), (0, 1), (0, -1)))
        thickness = level.sizes.get(f"slab:{sid}", [None, None])[1] if f"slab:{sid}" in level.sizes else slab_thickness(lx, neighbours)
        kind = "two-way" if ly / max(lx, 1.0) <= 2.0 else "one-way"
        free_edges = []
        for i, j in cells:
            for (di, dj), (na, nb) in (((0, -1), ((i, j), (i + 1, j))), ((0, 1), ((i, j + 1), (i + 1, j + 1))),
                                       ((-1, 0), ((i, j), (i, j + 1))), ((1, 0), ((i + 1, j), (i + 1, j + 1)))):
                if (i + di, j + dj) in cells:
                    continue
                if seg(na, nb) not in beam_segs:
                    free_edges.append(f"{grid.ref(*na)}–{grid.ref(*nb)}")
        big = max(cells, key=lambda c: (grid.v[c[0] + 1].pos - grid.v[c[0]].pos) * (grid.h[c[1] + 1].pos - grid.h[c[1]].pos))
        label_at = ((grid.v[big[0]].pos + grid.v[big[0] + 1].pos) / 2, (grid.h[big[1]].pos + grid.h[big[1] + 1].pos) / 2)
        meta = level.slabs.get(grid.bay_name(*cells[0]), {})
        slabs_out.append({"id": sid, "bays": [[i, j] for i, j in sorted(cells)], "lx": round(lx), "ly": round(ly),
                          "type": kind, "thickness": thickness, "at": [round(label_at[0]), round(label_at[1])],
                          "free_edges": free_edges, "reason": meta.get("reason", ""), "source": meta.get("source", "")})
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
        section = tuple(level.sizes.get(key) or column_section(load))
        cid = f"C{numbering.get(ref, '?')}"
        meta = level.columns[ref]
        cols_out.append({"id": cid, "key": key, "ref": ref, "x": round(x), "y": round(y), "section": list(section),
                         "sized": "engineer" if key in level.sizes else "rule", "load_kn": round(load),
                         "stacked": below_columns is None or ref in below_columns, "reason": meta.get("reason", ""), "source": meta.get("source", "")})
        connected = any(k in beam_segs for k in _node_segs(grid, i, j))
        if not connected:
            issues.append(Issue("warning", f"{cid} at {ref} has no beam framing into it at the {level.name.lower()} level.", (x, y), cid))
        if below_columns is not None and ref not in below_columns:
            issues.append(Issue("warning", f"{cid} at {ref} has no column below it: its load needs a transfer beam.", (x, y), cid))
        if facts is not None:
            if facts.walls and min(_dist_point_seg((x, y), a, b) for a, b in facts.walls) > WALL_NEAR_MM:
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
    return {"plan_id": level.plan_id, "name": level.name, "prefix": level.prefix, "columns": cols_out, "beams": beams_out,
            "slabs": slabs_out, "issues": [s.to_dict() for s in issues], "notes": level.notes, "column_loads": loads,
            "counts": {"columns": len(cols_out), "beams": len(beams_out), "slabs": len(slabs_out),
                       "errors": sum(s.severity == "error" for s in issues), "warnings": sum(s.severity == "warning" for s in issues)}}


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
