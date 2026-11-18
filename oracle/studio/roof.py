"""Oracle Studio — Roof Framing

Purpose:
    Frames the roof the economical way: the roof is carried on the walls, and only the walls (and beams)
    perpendicular to the flow of water matter, because the roof spans between them.

      1. External perimeter beams all round the roof, and the perimeter columns of the floor below
         extended up to carry them.
      2. The direction the water flows, read from the architect's roof plan (by Claude), zone by zone:
         a hipped or multi-pitched roof has several zones, each with its own direction.
      3. The supports of each zone are the lines perpendicular to that flow: the walls of the top storey
         along those lines, and the perimeter beams.
      4. Wherever two supports are more than 6 m apart, a beam goes in between (on a grid line in the gap,
         or on a new intermediate grid line when there is none), with columns to carry it.

    Also gives STAAD the roof's load path: each support line carries the roof over half the gap to its
    neighbours; a beam line carries it directly, a wall line passes it down to the floor beam under it.

Role in Oracle:
    Oracle Studio's roof rules. Claude reads the flow; this module places every member, so the roof is framed
    the same, checkable way every time.

Dependencies:
    oracle.studio.grid, ga.

Consumers:
    oracle.studio.project, ai, staad, server, tests.

Status:
    Oracle Studio.
"""

from __future__ import annotations

import math
from typing import Optional

from .ga import LevelGA, seg_key

MAX_GAP_MM = 6000.0
COLUMN_SPACING_MM = 7500.0  # columns under an intermediate roof beam (it carries the roof only): at most this far apart
WALL_COVER = 0.6
STAIRWELL_M2 = 40.0          # a hole in the floor smaller than this is covered by the roof (a stairwell); larger is a courtyard
FLOWS = ("left-right", "up-down")


def roof_level(project):
    """The level the roof framing belongs to (the top framing level), or None."""
    if not project.levels or project.mode == "ga":
        return None
    lv = project.levels[-1]
    return lv if lv.ga.is_roof else None


# --- where the roof is -------------------------------------------------------------------------------------------

def footprint(project) -> set:
    """Grid bays under the roof: the floor below's slab, plus the small holes in it (stairwells); large holes
    (courtyards) stay open. With no floor below, every bay the top storey's walls enclose."""
    g = project.grid
    nv, nh = len(g.v) - 1, len(g.h) - 1
    k = len(project.levels) - 1
    cells: set = set()
    if k > 0:
        res = project.analysis()[k - 1]
        cells = {tuple(c) for s in res["slabs"] for c in s["bays"]}
    if not cells:
        return {(i, j) for i in range(nv) for j in range(nh)}
    seen: set = set()
    for start in ((i, j) for i in range(nv) for j in range(nh)):
        if start in cells or start in seen:
            continue
        region, stack, edge = [], [start], False
        seen.add(start)
        while stack:
            i, j = stack.pop()
            region.append((i, j))
            for n in ((i + 1, j), (i - 1, j), (i, j + 1), (i, j - 1)):
                if not (0 <= n[0] < nv and 0 <= n[1] < nh):
                    edge = True
                    continue
                if n not in cells and n not in seen:
                    seen.add(n)
                    stack.append(n)
        area = sum((g.v[i + 1].pos - g.v[i].pos) * (g.h[j + 1].pos - g.h[j].pos) for i, j in region) / 1e6
        if not edge and area < STAIRWELL_M2:
            cells |= set(region)
    return cells


def perimeter_segments(g, cells: set) -> list:
    """Grid segments ((i, j), (i2, j2)) between a roofed bay and an open one (or the outside)."""
    out = []
    for i, j in cells:
        for n, (a, b) in (((i, j - 1), ((i, j), (i + 1, j))), ((i, j + 1), ((i, j + 1), (i + 1, j + 1))),
                          ((i - 1, j), ((i, j), (i, j + 1))), ((i + 1, j), ((i + 1, j), (i + 1, j + 1)))):
            if n not in cells:
                out.append((a, b))
    return out


# --- zones and their supports ---------------------------------------------------------------------------------

def zone_box(g, zone: dict) -> Optional[tuple]:
    a, b = g.parse(zone["from"]), g.parse(zone["to"])
    if a is None or b is None:
        return None
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))


def supports(project, zone: dict, beams: set, cells: set) -> list:
    """The support lines of a zone, in order across the flow: (axis index, kind, [node ranges on it]).
    kind is "beam" (a roof beam, the perimeter included) or "wall" (a top-storey wall)."""
    g = project.grid
    box = zone_box(g, zone)
    if box is None:
        return []
    i0, j0, i1, j1 = box
    top = project.levels[-1]
    facts = project.facts(top.plan)
    out = []
    if zone["flow"] == "left-right":         # water runs along x: supports are vertical lines
        for i in range(i0, i1 + 1):
            segs = [(j, j + 1) for j in range(j0, j1) if ((i - 1, j) in cells or (i, j) in cells)]
            if not segs:
                continue
            beam = sum(seg_key(g, (i, a), (i, b)) in beams for a, b in segs)
            wall = sum(facts.wall_v.get((i, a), 0) >= WALL_COVER for a, _ in segs)
            if beam * 2 >= len(segs):
                out.append((i, "beam", segs))
            elif wall * 2 >= len(segs):
                out.append((i, "wall", segs))
    else:                                     # water runs along y: supports are horizontal lines
        for j in range(j0, j1 + 1):
            segs = [(i, i + 1) for i in range(i0, i1) if ((i, j - 1) in cells or (i, j) in cells)]
            if not segs:
                continue
            beam = sum(seg_key(g, (a, j), (b, j)) in beams for a, b in segs)
            wall = sum(facts.wall_h.get((a, j), 0) >= WALL_COVER for a, _ in segs)
            if beam * 2 >= len(segs):
                out.append((j, "beam", segs))
            elif wall * 2 >= len(segs):
                out.append((j, "wall", segs))
    return out


# --- framing ------------------------------------------------------------------------------------------------------

def frame_roof(project, zones: list) -> dict:
    """Replace the roof level's framing by the rules above. Returns a report of what was placed and why."""
    lv = roof_level(project)
    if lv is None:
        return {"ok": False, "notes": ["There is no roof framing level to frame."]}
    g = project.grid
    report = {"ok": True, "perimeter_beams": 0, "extended_columns": 0, "intermediate": [], "new_grid_lines": [], "notes": []}
    ga = LevelGA(lv.ga.plan_id, lv.ga.name, lv.ga.prefix)
    ga.sizes, ga.sized_by = dict(lv.ga.sizes), dict(lv.ga.sized_by)
    below = project.levels[-2].ga.columns if len(project.levels) > 1 else {}

    # 1. perimeter beams, and the perimeter columns of the floor below carried up
    cells = footprint(project)
    per = perimeter_segments(g, cells)
    for a, b in per:
        ga.beams[seg_key(g, a, b)] = {"reason": "Perimeter beam round the roof.", "source": "rule"}
    report["perimeter_beams"] = len(per)
    per_nodes = {n for seg in per for n in seg}
    for i, j in per_nodes:
        ref = g.ref(i, j)
        if ref in below:
            ga.columns[ref] = {"reason": "Perimeter column of the floor below, extended to carry the roof beams.", "source": "rule"}
    report["extended_columns"] = len(ga.columns)

    # 2-4. each zone: supports perpendicular to the flow; more than 6 m apart gets a beam and columns
    for zone in zones:
        box = zone_box(g, zone)
        if box is None:
            report["notes"].append(f"Zone {zone.get('from')}–{zone.get('to')} is not on the grid; skipped.")
            continue
        flows = FLOWS if zone["flow"] == "both" else (zone["flow"],)
        for flow in flows:
            z = dict(zone, flow=flow)
            _fill_gaps(project, z, ga, cells, below, report)
            cells = footprint(project) if report["new_grid_lines"] else cells     # bays renamed after a new line
    lv.ga = ga
    _support_loose_ends(project, ga, below, report)
    ga.notes = "Roof framed by the rules: perimeter beams, walls perpendicular to the flow of water, " \
               "and a beam wherever those supports are more than 6 m apart."
    return report


def _fill_gaps(project, zone: dict, ga: LevelGA, cells: set, below: dict, report: dict) -> None:
    g = project.grid
    flow = zone["flow"]
    guard = 0
    while guard < 20:
        guard += 1
        sup = supports(project, zone, set(ga.beams), cells)
        if len(sup) < 2:
            report["notes"].append(f"Zone {zone['from']}–{zone['to']} ({flow}): fewer than two supports found across the flow.")
            return
        axes = g.v if flow == "left-right" else g.h
        gap = next(((a, b) for a, b in zip(sup, sup[1:]) if axes[b[0]].pos - axes[a[0]].pos > MAX_GAP_MM + 1), None)
        if gap is None:
            return
        (ka, _, segs_a), (kb, _, segs_b) = gap
        span = axes[kb].pos - axes[ka].pos
        mid = (axes[ka].pos + axes[kb].pos) / 2
        inside = [k for k in range(ka + 1, kb)]
        if inside:
            k = min(inside, key=lambda k: abs(axes[k].pos - mid))
            new_line = None
        else:
            k = _insert_line(project, "V" if flow == "left-right" else "H", round(mid / 25) * 25)
            new_line = axes[k].label
            report["new_grid_lines"].append(new_line)
            cells.clear()
            cells |= footprint(project)
        # the beam: along line k wherever the roof is on either side of it
        nodes = []
        if flow == "left-right":
            runs = [(j, j + 1) for j in range(len(g.h) - 1) if ((k - 1, j) in cells or (k, j) in cells)
                    and _in_zone(g, zone, k, j, flow)]
            for a, b in runs:
                ga.beams[seg_key(g, (k, a), (k, b))] = {
                    "reason": f"Walls perpendicular to the water flow are {span / 1000:.1f} m apart (more than 6 m): intermediate roof beam.",
                    "source": "rule"}
            chains = _chains([((k, a), (k, b)) for a, b in runs])
        else:
            runs = [(i, i + 1) for i in range(len(g.v) - 1) if ((i, k - 1) in cells or (i, k) in cells)
                    and _in_zone(g, zone, i, k, flow)]
            for a, b in runs:
                ga.beams[seg_key(g, (a, k), (b, k))] = {
                    "reason": f"Walls perpendicular to the water flow are {span / 1000:.1f} m apart (more than 6 m): intermediate roof beam.",
                    "source": "rule"}
            chains = _chains([((a, k), (b, k)) for a, b in runs])
        placed = [ref for nodes in chains for ref in _support_columns(project, ga, nodes, below)]
        report["intermediate"].append({"line": axes[k].label, "span": round(span), "new_line": new_line, "columns": placed,
                                       "zone": f"{zone['from']}–{zone['to']}", "flow": flow})


def _support_loose_ends(project, ga: LevelGA, below: dict, report: dict) -> None:
    """A roof beam must not end in mid-air: where one does, and the floor below can carry a column there, add one."""
    import re
    g = project.grid
    below_beams = set(project.levels[-2].ga.beams) if len(project.levels) > 1 else set()
    for _ in range(4):
        res = project.analysis()[-1]
        loose = set()
        for it in res["issues"]:
            if it["severity"] == "error":
                m = re.search(r"(?:ends at|meet at) (\S+) with no column", it["message"])
                if m:
                    loose.add(m.group(1))
        added = 0
        for ref in sorted(loose):
            n = g.parse(ref)
            if n is None:
                continue
            i, j = n
            carried = ref in below or any(seg_key(g, n, m) in below_beams for m in ((i + 1, j), (i - 1, j), (i, j + 1), (i, j - 1))
                                          if 0 <= m[0] < len(g.v) and 0 <= m[1] < len(g.h))
            if carried and ref not in ga.columns:
                ga.columns[ref] = {"reason": "Supports the end of a roof beam.", "source": "rule"}
                report.setdefault("end_columns", []).append(ref)
                added += 1
        if not added:
            return


def _in_zone(g, zone: dict, i: int, j: int, flow: str) -> bool:
    box = zone_box(g, zone)
    if box is None:
        return False
    i0, j0, i1, j1 = box
    if flow == "left-right":
        return j0 <= j < j1
    return i0 <= i < i1


def _chains(segs: list) -> list:
    """Consecutive grid segments along one line joined into runs of nodes (a line broken by a courtyard gives two)."""
    chains, cur = [], []
    for a, b in segs:
        if cur and cur[-1] == a:
            cur.append(b)
        else:
            if cur:
                chains.append(cur)
            cur = [a, b]
    if cur:
        chains.append(cur)
    return chains


def _support_columns(project, ga: LevelGA, nodes: list, below: dict) -> list:
    """Columns along one run of a new roof beam: at both ends and often enough that no span passes 6 m,
    preferring points with a column or a beam under them on the floor below."""
    g = project.grid
    below_beams = set(project.levels[-2].ga.beams) if len(project.levels) > 1 else set()

    def carried(n) -> bool:
        if g.ref(*n) in below:
            return True
        i, j = n
        return any(seg_key(g, n, m) in below_beams for m in ((i + 1, j), (i - 1, j), (i, j + 1), (i, j - 1))
                   if 0 <= m[0] < len(g.v) and 0 <= m[1] < len(g.h))

    def dist(a, b) -> float:
        return math.dist(g.node(*a), g.node(*b))

    facts = project.facts(project.levels[-1].plan)

    def in_wall(n) -> bool:
        i, j = n
        return any(v >= WALL_COVER for v in (facts.wall_h.get((i - 1, j), 0), facts.wall_h.get((i, j), 0),
                                             facts.wall_v.get((i, j - 1), 0), facts.wall_v.get((i, j), 0)))

    def rank(m) -> int:
        n = nodes[m]
        return (2 if in_wall(n) else 0) + (1 if carried(n) else 0)

    # only where the floor below can carry a column; among those, in a wall if possible, at most 7.5 m apart
    ok = [m for m in range(len(nodes)) if carried(nodes[m])]
    chosen = []
    if ok:
        chosen.append(ok[0])
        while True:
            last = chosen[-1]
            ahead = [m for m in ok if m > last]
            if not ahead:
                break
            within = [m for m in ahead if dist(nodes[m], nodes[last]) <= COLUMN_SPACING_MM + 1]
            if not within:
                chosen.append(ahead[0])                    # nothing closer can carry it: the beam spans on
                continue
            if ok[-1] in within:
                chosen.append(ok[-1])
                break
            best = max(rank(m) for m in within)
            chosen.append([m for m in within if rank(m) == best][-1])
    placed = []
    for m in chosen:
        n = nodes[m]
        ref = g.ref(*n)
        if ref not in ga.columns:
            where = " It stands in a wall." if in_wall(n) else " No wall here: it stands in the room below; check with the architect."
            ga.columns[ref] = {"reason": "Supports the intermediate roof beam, on a beam or column of the floor below." + where,
                               "source": "rule"}
            placed.append(ref)
    return placed


def insert_line(project, orient: str, pos: float, label=None) -> int:
    """A new grid line, kept with the project, and every level's GA remapped across it."""
    g = project.grid
    k = g.insert(orient, pos, label)
    axis = (g.v if orient == "V" else g.h)[k]
    project.extra_axes.append({"orient": orient, "pos": axis.pos, "label": axis.label})
    if 0 < k < len(g.v if orient == "V" else g.h) - 1:
        remap_after_insert(project, orient, k)
    project._facts = {}
    return k


_insert_line = insert_line


def remove_line(project, orient: str, label: str) -> None:
    """Take a grid line away: refused under a column; beams along it are removed, and the beams and slab bays
    it split are joined across it again."""
    g = project.grid
    axes = g.v if orient == "V" else g.h
    k = next((n for n, a in enumerate(axes) if a.label == label), None)
    if k is None:
        raise ValueError(f"There is no grid line {label}.")
    for lv in project.levels:
        for ref in lv.ga.columns:
            n = g.parse(ref)
            if n is not None and (n[0] if orient == "V" else n[1]) == k:
                raise ValueError(f"A column stands on grid line {label} at {ref} ({lv.ga.name.lower()}); remove it first.")
    inner = 0 < k < len(axes) - 1
    for lv in project.levels:
        ga = lv.ga
        beams = {}
        for key, meta in ga.beams.items():
            a, b = (g.parse(r) for r in key.split("~"))
            if a is None or b is None:
                continue
            ia, ib = (a[0], b[0]) if orient == "V" else (a[1], b[1])
            along = ia == ib == k                           # a beam on the line itself
            if along:
                continue
            if k in (ia, ib):                               # half of a beam the line had split
                if not inner:
                    continue
                if orient == "V":
                    j = a[1]
                    beams[seg_key(g, (k - 1, j), (k + 1, j))] = dict(meta)
                else:
                    i = a[0]
                    beams[seg_key(g, (i, k - 1), (i, k + 1))] = dict(meta)
                continue
            beams[key] = meta
        slabs = {}
        for name, meta in ga.slabs.items():
            rows, cols = name.split("/")
            top_l, bot_l = rows.split("-", 1) if rows.count("-") == 1 else (None, None)
            left_l, right_l = cols.split("-", 1) if cols.count("-") == 1 else (None, None)
            if orient == "V" and label in (left_l, right_l):
                if inner:
                    slabs[f"{rows}/{g.v[k - 1].label}-{g.v[k + 1].label}"] = dict(meta)
            elif orient == "H" and label in (top_l, bot_l):
                if inner:
                    slabs[f"{g.h[k + 1].label}-{g.h[k - 1].label}/{cols}"] = dict(meta)
            else:
                slabs[name] = meta
        ga.slabs = slabs
        ga.beams = beams
        ga.openings = {n: m for n, m in ga.openings.items()
                       if label not in n.replace("/", "-").split("-")}   # a bay the line bounded is gone
        for key in [x for x in ga.sizes if label in x.replace("~", "-").replace("/", "-").replace(":", "-").split("-")]:
            ga.sizes.pop(key, None)
            ga.sized_by.pop(key, None)
    del axes[k]                                         # keys are by label, so they stay valid without it
    project.extra_axes = [ax for ax in project.extra_axes if ax["label"] != label]
    project._facts = {}



def remap_after_insert(project, orient: str, k: int) -> None:
    """Grid segments and bays that the new line k cuts in two are stored as two."""
    g = project.grid
    for lv in project.levels:
        ga = lv.ga
        beams = {}
        for key, meta in ga.beams.items():
            a, b = (g.parse(r) for r in key.split("~"))
            if a is None or b is None:
                continue
            if orient == "V" and a[1] == b[1] and min(a[0], b[0]) == k - 1 and max(a[0], b[0]) == k + 1:
                j = a[1]
                beams[seg_key(g, (k - 1, j), (k, j))] = dict(meta)
                beams[seg_key(g, (k, j), (k + 1, j))] = dict(meta)
            elif orient == "H" and a[0] == b[0] and min(a[1], b[1]) == k - 1 and max(a[1], b[1]) == k + 1:
                i = a[0]
                beams[seg_key(g, (i, k - 1), (i, k))] = dict(meta)
                beams[seg_key(g, (i, k), (i, k + 1))] = dict(meta)
            else:
                beams[key] = meta
        ga.beams = beams
        slabs = {}
        for name, meta in ga.slabs.items():
            rows, cols = name.split("/")
            top_l, bot_l = rows.split("-", 1) if rows.count("-") == 1 else (None, None)
            left_l, right_l = cols.split("-", 1) if cols.count("-") == 1 else (None, None)
            if orient == "V" and left_l == g.v[k - 1].label and right_l == g.v[k + 1].label:
                slabs[f"{rows}/{left_l}-{g.v[k].label}"] = dict(meta)
                slabs[f"{rows}/{g.v[k].label}-{right_l}"] = dict(meta)
            elif orient == "H" and bot_l == g.h[k - 1].label and top_l == g.h[k + 1].label:
                slabs[f"{g.h[k].label}-{bot_l}/{cols}"] = dict(meta)
                slabs[f"{top_l}-{g.h[k].label}/{cols}"] = dict(meta)
            else:
                slabs[name] = meta
        ga.slabs = slabs
        openings = {}
        for name, meta in ga.openings.items():
            rows, cols = name.split("/")
            top_l, bot_l = rows.split("-", 1) if rows.count("-") == 1 else (None, None)
            left_l, right_l = cols.split("-", 1) if cols.count("-") == 1 else (None, None)
            if orient == "V" and left_l == g.v[k - 1].label and right_l == g.v[k + 1].label:
                openings[f"{rows}/{left_l}-{g.v[k].label}"] = dict(meta)
                openings[f"{rows}/{g.v[k].label}-{right_l}"] = dict(meta)
            elif orient == "H" and bot_l == g.h[k - 1].label and top_l == g.h[k + 1].label:
                openings[f"{g.h[k].label}-{bot_l}/{cols}"] = dict(meta)
                openings[f"{top_l}-{g.h[k].label}/{cols}"] = dict(meta)
            else:
                openings[name] = meta
        ga.openings = openings


# --- the roof's load path, for STAAD --------------------------------------------------------------------------------

def load_lines(project, zones: list) -> list:
    """For every zone: each support line and the width of roof it carries (half the gap to each neighbour).
    Returns [(level index that carries it, grid segment key, tributary width in m, kind)] where kind "beam" is a
    roof beam and "wall" is a wall whose load goes to the floor beam under it."""
    lv = roof_level(project)
    if lv is None:
        return []
    g = project.grid
    cells = footprint(project)
    k_roof = len(project.levels) - 1
    out = []
    for zone in zones:
        flows = FLOWS if zone["flow"] == "both" else (zone["flow"],)
        for flow in flows:
            z = dict(zone, flow=flow)
            sup = supports(project, z, set(lv.ga.beams), cells)
            axes = g.v if flow == "left-right" else g.h
            share = 0.5 if zone["flow"] == "both" else 1.0          # a hipped zone sheds half its load each way
            for n, (k, kind, segs) in enumerate(sup):
                left = (axes[k].pos - axes[sup[n - 1][0]].pos) / 2 if n > 0 else 0.0
                right = (axes[sup[n + 1][0]].pos - axes[k].pos) / 2 if n + 1 < len(sup) else 0.0
                width = (left + right) / 1000 * share
                for a, b in segs:
                    key = seg_key(g, (k, a), (k, b)) if flow == "left-right" else seg_key(g, (a, k), (b, k))
                    out.append((k_roof if kind == "beam" else k_roof - 1, key, round(width, 3), kind))
    return out
