"""Oracle Studio — STAAD.Pro Model, Run and Results

Purpose:
    Turns a Studio project's GA into a complete STAAD.Pro input file (.std): a 3D frame of every column and
    beam on every framing level, pinned at foundation level, with rectangular concrete sections, the slabs
    as plates meshed to the beams, beams pinned at their discontinuous ends, columns offset to line up with
    the walls, and loads (self-weight; finishes, partitions and imposed load on the plates; walls of the
    storey above on the beams under them; the roof). Runs STAAD's own analysis
    engine without the STAAD interface (SProStaad.exe, headless), waits for the output report, and reads
    the member forces along every member and the support reactions back out of the .ANL report.

Role in Oracle:
    The analysis half of Studio's design phase. STAAD.Pro V8i SS6 will not run BS 8110 concrete design in
    batch mode (it needs its interactive RC Designer), so Oracle does the design itself from these results
    (oracle.studio.design), which also gives the bar choices the detail drawings need.

Dependencies:
    STAAD.Pro (SProStaad.exe) at run time only; oracle.studio.project, bs8110.

Consumers:
    oracle.studio.design, oracle.studio.server, tests.

Status:
    Oracle Studio (design phase 1).

Migration/Notes:
    The .std is plain STAAD command language, written directly (the legacy integration found the
    OpenSTAAD COM calls for supports and loads unreliable). Load combination: 1.4Gk + 1.6Qk (BS 8110
    cl 2.4.3); no wind and no pattern loading yet. Coordinates: STAAD X = plan x, Z = plan y, Y up, metres.
"""

from __future__ import annotations

import glob
import math
import os
import re
import subprocess
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

from .bs8110 import Materials, edge_coefficients
from . import loads as loads_mod
from .roof import load_lines, roof_level


@dataclass
class DesignBasis:
    design_code: str = "bs8110"             # oracle.studio.codes: "bs8110" | "ec2" | "aci318"
    fcu: float = 25.0
    fy: float = 460.0
    fyv: float = 250.0
    cover_slab: float = 20.0
    cover_beam: float = 25.0
    cover_column: float = 40.0
    cover_foundation: float = 50.0
    storey_height: float = 3.0              # m, floor to floor, every storey unless overridden
    storey_heights: list = field(default_factory=list)
    foundation_depth: float = 1.2           # m below the ground floor
    ground_above_ngl: float = 0.6           # m, the ground floor (DPC) above natural ground (drawn levels)
    concrete_density: float = 24.0          # kN/m³
    finishes: float = 1.2                   # kN/m²
    partitions: float = 1.0
    imposed: float = 1.5
    roof_dead: float = 0.5
    roof_imposed: float = 0.75
    wall_load: float = 3.0                  # kN per m² of wall face (225 sandcrete block, plastered)
    bearing: float = 150.0                  # kN/m², allowable, for foundations
    pile_dia: float = 450.0                 # mm, bored piles (if the foundation needs them)
    pile_capacity: float = 600.0            # kN, the working load of one pile, from the site investigation
    fck: float = 25.0                       # MPa, characteristic cylinder strength (Eurocode 2: C25/30; ACI: f'c)
    fyk: float = 500.0                      # MPa, main bars (Eurocode 2 B500; ACI Grade 420 is 420)
    fywk: float = 500.0                     # MPa, links

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Optional[dict]) -> "DesignBasis":
        known = {k: v for k, v in (d or {}).items() if k in cls.__dataclass_fields__}
        return cls(**known)

    def materials(self):
        """The design materials of the project's code (oracle.studio.codes)."""
        from .codes import materials
        return materials(self)

    def height(self, k: int) -> float:
        return float(self.storey_heights[k]) if k < len(self.storey_heights) and self.storey_heights[k] else self.storey_height


class ModelError(Exception):
    """The GA cannot be analysed as it stands (e.g. a column with nothing under it)."""


# --- building the model -------------------------------------------------------------------------------------------

def _seg_nodes(key: str, grid) -> tuple:
    a, b = key.split("~")
    return grid.parse(a), grid.parse(b)


MESH_MM = 1000.0           # the largest plate the slabs are meshed into


def _mesh_lines(axes) -> list:
    """The grid positions, with each gap divided into equal parts no longer than MESH_MM."""
    out = []
    for a, b in zip(axes, axes[1:]):
        n = max(1, math.ceil((b.pos - a.pos) / MESH_MM - 1e-6))
        out += [a.pos + (b.pos - a.pos) * t / n for t in range(n)]
    out.append(axes[-1].pos)
    return [round(x, 1) for x in out]


def build_model(project, basis: DesignBasis) -> dict:
    """Everything needed to write the .std and to read results back: nodes, members (with what they are in
    the GA), plates, sections, offsets, releases, loads. Raises ModelError when the frame is not analysable.

    The slabs are plates (shell elements, about 1 m square) meshed to the beams, loaded with their finishes,
    partitions and imposed load as pressures; their self-weight comes with the frame's. The beams are split
    at every mesh node so the plates share nodes with them. A beam end is pinned (moment released) where the
    beam is discontinuous, and continuous over its interior supports. The foundations are pinned."""
    g = project.grid
    if g is None or not project.levels:
        raise ModelError("There is no GA to analyse. Lay out the GA first.")
    res = project.analysis()
    if not any(r["columns"] for r in res):
        raise ModelError("The GA has no columns yet.")
    elev, z = [], 0.0
    for k in range(len(project.levels)):
        z += basis.height(k)
        elev.append(round(z, 4))
    base = -basis.foundation_depth
    nodes: dict = {}
    coords: list = []
    node_keys: dict = {}

    def at(level, x, y) -> int:
        key = (level, round(x), round(y))
        if key not in nodes:
            nodes[key] = len(coords) + 1
            coords.append((round(x / 1000, 4), base if level == "base" else elev[level], round(y / 1000, 4)))
        return nodes[key]

    def node(level, i, j) -> int:
        x, y = g.node(i, j)
        n = at(level, x, y)
        node_keys[f"{level}|{i}|{j}"] = n
        return n

    members, problems, plates = [], [], []
    beam_member_of: dict = {}                  # (level, grid segment key) -> [STAAD members along it]
    releases: list = []                        # (member, "START" | "END")
    for k, (lv, r) in enumerate(zip(project.levels, res)):
        slabbed = bool(r["slabs"])
        mx = _mesh_lines(g.v) if slabbed else [a.pos for a in g.v]
        my = _mesh_lines(g.h) if slabbed else [a.pos for a in g.h]
        for b in r["beams"]:
            a, e = g.parse(b["from"]), g.parse(b["to"])
            if a[0] == e[0]:
                path = [(a[0], j) for j in range(min(a[1], e[1]), max(a[1], e[1]) + 1)]
            else:
                path = [(i, a[1]) for i in range(min(a[0], e[0]), max(a[0], e[0]) + 1)]
            if path[0] != a:
                path.reverse()
            mine = []
            for p_, q in zip(path, path[1:]):
                (x1, y1), (x2, y2) = g.node(*p_), g.node(*q)
                horizontal = abs(y1 - y2) < 1
                along = mx if horizontal else my
                s0, s1 = (x1, x2) if horizontal else (y1, y2)
                cuts = sorted(t for t in along if min(s0, s1) + 1 < t < max(s0, s1) - 1)
                if s1 < s0:
                    cuts.reverse()
                pts = [node(k, *p_)] + [at(k, t, y1) if horizontal else at(k, x1, t) for t in cuts] + [node(k, *q)]
                key = "~".join(sorted((g.ref(*p_), g.ref(*q))))
                for n1, n2 in zip(pts, pts[1:]):
                    mid = len(members) + 1
                    members.append({"id": mid, "kind": "beam", "level": k, "oracle": b["id"], "n1": n1, "n2": n2,
                                    "section": b["section"], "from": g.ref(*p_), "to": g.ref(*q)})
                    beam_member_of.setdefault((k, key), []).append(mid)
                    mine.append(mid)
            if b.get("cantilever"):
                pass                                  # a cantilever is held fixed at its root (a pin would be a mechanism)
            else:
                if mine and not b.get("cont_a", True):
                    releases.append((mine[0], "START"))
                if mine and not b.get("cont_b", True):
                    releases.append((mine[-1], "END"))
        # the slab: a plate in every mesh cell of every bay that has slab
        for s_ in r["slabs"]:
            t = s_["thickness"] / 1000
            use = s_.get("use") or ("roof" if lv.ga.is_roof and lv.above is None else "default")
            q = loads_mod.qk(use, basis)
            g_extra = basis.finishes + (0.0 if use == "roof" else basis.partitions)
            for i, j in s_["bays"]:
                xs = [x for x in mx if g.v[i].pos - 1 <= x <= g.v[i + 1].pos + 1]
                ys = [y for y in my if g.h[j].pos - 1 <= y <= g.h[j + 1].pos + 1]
                for xa, xb in zip(xs, xs[1:]):
                    for ya, yb in zip(ys, ys[1:]):
                        plates.append({"level": k, "panel": s_["id"], "t": t, "bay": (i, j), "use": use,
                                       "gk": round(t * basis.concrete_density + g_extra, 3), "qk": round(q, 3),
                                       "centre": ((xa + xb) / 2, (ya + yb) / 2),
                                       "nodes": [at(k, xa, ya), at(k, xb, ya), at(k, xb, yb), at(k, xa, yb)]})
        for c in r["columns"]:
            i, j = g.parse(c["ref"])
            if k == 0:
                bottom = node("base", i, j)
            elif f"{k - 1}|{i}|{j}" in node_keys:
                bottom = node_keys[f"{k - 1}|{i}|{j}"]
            else:
                problems.append(f"{c['id']} at {c['ref']} on the {lv.ga.name.lower()} framing has no column or beam under it "
                                f"on the level below. Add a column or a beam there first.")
                continue
            dx, dy = c.get("offset") or (0.0, 0.0)
            members.append({"id": len(members) + 1, "kind": "column", "level": k, "oracle": c["id"], "ref": c["ref"],
                            "n1": bottom, "n2": node(k, i, j), "section": c["section"],
                            "offset": (round(dx / 1000, 4), round(dy / 1000, 4))})
    if problems:
        raise ModelError(" ".join(problems[:6]) + (f" (and {len(problems) - 6} more)" if len(problems) > 6 else ""))
    for n, pl in enumerate(plates, start=len(members) + 1):
        pl["id"] = n
    supports = sorted(n for key, n in node_keys.items() if key.startswith("base|"))

    # loads
    dead: dict = {}
    live: dict = {}
    plate_dead: dict = {}
    plate_live: dict = {}
    notes: list = []

    def add(target: dict, mids, w: float, why: str) -> None:
        for mid in (mids if isinstance(mids, list) else [mids]):
            target.setdefault(mid, []).append((round(w, 3), why))

    for k, (lv, r) in enumerate(zip(project.levels, res)):
        top = k == len(project.levels) - 1
        zones = (project.roof or {}).get("zones") or []
        if r["slabs"]:
            # plates: their own weight, finishes and partitions as dead pressure, and the imposed load of each
            # panel's use (BS 6399-1 Table 1) as live pressure
            mine = [pl for pl in plates if pl["level"] == k]
            for pl in mine:
                plate_dead[pl["id"]] = pl["gk"]
                plate_live[pl["id"]] = pl["qk"]
            by_use: dict = {}
            for pl in mine:
                by_use[pl["use"]] = pl["qk"]
            notes.append(f"{lv.ga.name}: slabs as {len(mine)} plates; imposed "
                         + ", ".join(f"{loads_mod.label(u).lower()} {q:g}" for u, q in sorted(by_use.items(), key=lambda x: -x[1]))
                         + " kN/m²")
        elif top and zones and roof_level(project) is lv:
            # the roof spans between the supports perpendicular to the water flow: each carries half the gap to its
            # neighbours; a roof beam takes it directly, a wall hands it to the floor beam under that wall
            missing = 0
            for level_k, key, width, kind in load_lines(project, zones):
                mids = beam_member_of.get((level_k, key))
                if not mids:
                    missing += 1
                    continue
                add(dead, mids, basis.roof_dead * width, f"roof on a {kind} line, {width:.2f} m of roof")
                add(live, mids, basis.roof_imposed * width, f"roof on a {kind} line, {width:.2f} m of roof")
            notes.append(f"{lv.ga.name}: roof load {basis.roof_dead} + {basis.roof_imposed} kN/m² along the supports "
                         "perpendicular to the water flow")
            if missing:
                notes.append(f"{lv.ga.name}: {missing} segment(s) of wall carrying the roof stand on slab with no beam under them, "
                             "so that share of the roof load is not in the model. Add beams under those walls in the "
                             f"{project.levels[k - 1].ga.name.lower()} framing." if k > 0 else
                             f"{lv.ga.name}: {missing} roof support segment(s) have no beam to carry them")
        elif top and k > 0:
            panels = res[k - 1]["slabs"]                    # the roof covers the floor below
            if panels:
                notes.append(f"{lv.ga.name}: roof load {basis.roof_dead} + {basis.roof_imposed} kN/m² over the floor-below footprint")
            for s_ in panels:
                _panel_loads(g, s_, panels, k, beam_member_of, basis.roof_dead, basis.roof_imposed, "roof", dead, live, add, notes)
        # walls of the storey above, on the beams under them
        if lv.above is not None:
            facts = project.facts(lv.above)
            wall_h = basis.height(k + 1) if k + 1 < len(project.levels) else basis.height(k)
            for (i, j), frac in facts.wall_v.items():
                if frac >= 0.6:
                    mids = beam_member_of.get((k, "~".join(sorted((g.ref(i, j), g.ref(i, j + 1))))))
                    if mids:
                        depth = members[mids[0] - 1]["section"][1] / 1000
                        add(dead, mids, basis.wall_load * max(wall_h - depth, 0.5), "wall above")
            for (i, j), frac in facts.wall_h.items():
                if frac >= 0.6:
                    mids = beam_member_of.get((k, "~".join(sorted((g.ref(i, j), g.ref(i + 1, j))))))
                    if mids:
                        depth = members[mids[0] - 1]["section"][1] / 1000
                        add(dead, mids, basis.wall_load * max(wall_h - depth, 0.5), "wall above")
    offsets = sum(1 for m in members if m.get("offset") and any(m["offset"]))
    if offsets:
        notes.append(f"{offsets} column(s) stand off their grid node to line up with the walls; STAAD carries the "
                     "eccentricity through member offsets")
    notes.append(f"{len(releases)} discontinuous beam end(s) pinned (moment released); foundations pinned")
    patterns = _patterns(plates)
    if patterns:
        from .codes import code_of, info
        c = info(code_of(basis))
        notes.append(f"Pattern loading ({c['pattern_ref']}): all bays {c['uls']}, and {len(patterns)} arrangements of "
                     f"{c['pattern_text']}; members designed for the envelope")
    return {"patterns": patterns, "nodes": coords, "node_keys": node_keys, "members": members, "plates": plates, "releases": releases,
            "supports": supports, "dead": dead, "live": live, "plate_dead": plate_dead, "plate_live": plate_live,
            "elevations": elev, "base": base, "notes": notes}


PATTERNS = (("alternate bays across x (odd)", lambda i, j: i % 2 == 0), ("alternate bays across x (even)", lambda i, j: i % 2 == 1),
            ("alternate bays across y (odd)", lambda i, j: j % 2 == 0), ("alternate bays across y (even)", lambda i, j: j % 2 == 1),
            ("chequerboard", lambda i, j: (i + j) % 2 == 0), ("chequerboard, the other way", lambda i, j: (i + j) % 2 == 1))


def _patterns(plates: list) -> list:
    """BS 8110 cl 3.2.1.2.2 load arrangements for the slabs: which plates carry the imposed load in each (the
    others carry 1.0Gk only). Bays are loaded alternately across x, across y, and as a chequerboard."""
    out = []
    for name, test in PATTERNS:
        on = [pl["id"] for pl in plates if test(*pl["bay"])]
        if on and len(on) < len(plates):
            out.append({"name": name, "loaded": on})
    return out


def _panel_loads(g, s, panels, k, beam_member_of, gk, qk, what, dead, live, add, notes) -> None:
    cells = {tuple(c) for c in s["bays"]}
    others = {tuple(c) for p in panels if p is not s for c in p["bays"]}
    x0 = min(g.v[i].pos for i, _ in cells)
    x1 = max(g.v[i + 1].pos for i, _ in cells)
    y0 = min(g.h[j].pos for _, j in cells)
    y1 = max(g.h[j + 1].pos for _, j in cells)
    wx, wy = x1 - x0, y1 - y0
    lx, ly = min(wx, wy) / 1000, max(wx, wy) / 1000
    # boundary segments by side: W/E are vertical edges (length wy), S/N horizontal (length wx)
    sides = {"W": [], "E": [], "S": [], "N": []}
    for i, j in cells:
        for side, (di, dj), (a, b) in (("S", (0, -1), ((i, j), (i + 1, j))), ("N", (0, 1), ((i, j + 1), (i + 1, j + 1))),
                                       ("W", (-1, 0), ((i, j), (i, j + 1))), ("E", (1, 0), ((i + 1, j), (i + 1, j + 1)))):
            nb = (i + di, j + dj)
            if nb in cells:
                continue
            sides[side].append(("~".join(sorted((g.ref(*a), g.ref(*b)))), nb in others))
    cont = {sd: bool(v) and sum(c for _, c in v) * 2 >= len(v) for sd, v in sides.items()}
    long_sides, short_sides = (("W", "E"), ("S", "N")) if wx <= wy else (("S", "N"), ("W", "E"))
    co = edge_coefficients(lx, ly, (cont[long_sides[0]], cont[long_sides[1]]), (cont[short_sides[0]], cont[short_sides[1]]))
    betas = dict(zip(long_sides, co["long"]))
    betas.update(zip(short_sides, co["short"]))
    missing = 0
    kind = "one-way" if co["one_way"] else f"Table 3.15 case {co['case']}"
    area = sum((g.v[i + 1].pos - g.v[i].pos) * (g.h[j + 1].pos - g.h[j].pos) for i, j in cells) / 1e6
    shares = []
    for side, segs in sides.items():
        beta = betas[side]
        if beta <= 0:
            continue
        for key, _ in segs:
            mids = beam_member_of.get((k, key))
            if not mids:
                missing += 1
                continue
            a, b = (g.parse(r) for r in key.split("~"))
            length = (abs(g.v[a[0]].pos - g.v[b[0]].pos) + abs(g.h[a[1]].pos - g.h[b[1]].pos)) / 1000
            shares.append((mids, beta, length))
    # Table 3.15 is deliberately conservative for the beams (its edge loads add up to 1.3-1.5 times the panel's
    # load); only a panel whose geometry breaks the method is scaled, so it never exceeds 1.6 times its area's load
    total = sum(beta * lx * length for _, beta, length in shares)
    scale = min(1.0, 1.6 * area / total) if total > 0 else 1.0
    if scale < 0.999:
        notes.append(f"{what}: edge loads scaled by {scale:.2f} to match the panel's area")
    for mid, beta, _ in shares:
        add(dead, mid, beta * gk * lx * scale, f"{what} ({kind}), β={beta:.2f}")
        add(live, mid, beta * qk * lx * scale, f"{what}, β={beta:.2f}")
    if missing:
        notes.append(f"{what}: {missing} edge segment(s) have no beam; that share of the slab load is not in the model")


SECTION_POINTS = ((0.1, 0.2, 0.3), (0.4, 0.5, 0.6), (0.7, 0.8, 0.9))


def _ranges(ids) -> list:
    """Consecutive ids as STAAD lists: [1, 2, 3, 7] -> ["1 TO 3", "7"]."""
    out, run = [], []
    for n in sorted(ids):
        if run and n == run[-1] + 1:
            run.append(n)
            continue
        if run:
            out.append(f"{run[0]} TO {run[-1]}" if len(run) > 1 else str(run[0]))
        run = [n]
    if run:
        out.append(f"{run[0]} TO {run[-1]}" if len(run) > 1 else str(run[0]))
    return out


def _grouped(values: dict) -> list:
    """{id: value} -> [(range text, value)], ids of equal value gathered into ranges."""
    by: dict = {}
    for n, v in values.items():
        by.setdefault(v, []).append(n)
    return [(rng, v) for v, ids in sorted(by.items()) for rng in _ranges(ids)]


def _wrap(line: str, width: int = 76) -> str:
    """A long STAAD command broken over lines with the continuation mark (INPUT WIDTH 79)."""
    words, out, cur = line.split(" "), [], ""
    for w in words:
        if cur and len(cur) + 1 + len(w) > width:
            out.append(cur + " -")
            cur = w
        else:
            cur = f"{cur} {w}" if cur else w
    out.append(cur)
    return "\n".join(out)


def write_std(model: dict, basis: DesignBasis, title: str) -> str:
    L = ["STAAD SPACE", "START JOB INFORMATION", f"JOB NAME {title[:60]}", "ENGINEER NAME Oracle Studio",
         "END JOB INFORMATION", "INPUT WIDTH 79", "UNIT METER KN", "JOINT COORDINATES"]
    L += [f"{n} {x:g} {y:g} {z:g};" for n, (x, y, z) in enumerate(model["nodes"], start=1)]
    L.append("MEMBER INCIDENCES")
    L += [f"{m['id']} {m['n1']} {m['n2']};" for m in model["members"]]
    plates = model.get("plates") or []
    if plates:
        L.append("ELEMENT INCIDENCES SHELL")
        L += [f"{pl['id']} {' '.join(str(n) for n in pl['nodes'])};" for pl in plates]
    E = 5700 * (basis.fcu ** 0.5) * 1000                 # kN/m², short-term modulus (BS 8110-2 Table 7.2 approx.)
    L += ["DEFINE MATERIAL START", "ISOTROPIC CONCRETE", f"E {E:.6g}", "POISSON 0.2", f"DENSITY {basis.concrete_density:g}",
          "ALPHA 1e-005", "DAMP 0.05", "END DEFINE MATERIAL", "MEMBER PROPERTY BRITISH"]
    for m in model["members"]:
        # a column's section is (along plan x, along plan y); a vertical member's local y is global X, so YD is
        # its x dimension. A beam's is (width, depth)
        a, b = m["section"][0] / 1000, m["section"][1] / 1000
        L.append(f"{m['id']} PRIS YD {a:g} ZD {b:g}" if m["kind"] == "column" else f"{m['id']} PRIS YD {b:g} ZD {a:g}")
    if plates:
        L.append("ELEMENT PROPERTY")
        L += [f"{rng} THICKNESS {t:g}" for rng, t in _grouped({pl["id"]: pl["t"] for pl in plates})]
    L += ["CONSTANTS", "MATERIAL CONCRETE ALL"]
    offs = [m for m in model["members"] if m.get("offset") and any(m["offset"])]
    if offs:
        L.append("MEMBER OFFSETS")
        for m in offs:
            dx, dz = m["offset"]
            L += [f"{m['id']} START {dx:g} 0 {dz:g}", f"{m['id']} END {dx:g} 0 {dz:g}"]
    if model.get("releases"):
        L.append("MEMBER RELEASE")
        L += [f"{mid} {end} MZ" for mid, end in model["releases"]]
    L.append("SUPPORTS")
    L += [f"{rng} PINNED" for rng in _ranges(model["supports"])]
    plate_dead, plate_live = model.get("plate_dead") or {}, model.get("plate_live") or {}
    members = [m["id"] for m in model["members"]]
    live_members = {mid: ls for mid, ls in model["live"].items()}
    # 1: dead. Members carry their own weight (SELFWEIGHT); the plates' own weight is in their pressure so that
    # the pattern cases can take it at 1.0 on the bays they leave unloaded
    L.append("LOAD 1 LOADTYPE Dead TITLE DEAD: SELF WEIGHT FINISHES PARTITIONS WALLS ROOF")
    L.append("SELFWEIGHT Y -1 LIST " + " ".join(_ranges(members)) if plates else "SELFWEIGHT Y -1")
    if plates:
        L[-1] = _wrap(L[-1])
    if model["dead"]:
        L.append("MEMBER LOAD")
        for mid, ls in sorted(model["dead"].items()):
            L.append(f"{mid} UNI GY {-sum(w for w, _ in ls):.3f}")
    if plate_dead:
        L.append("ELEMENT LOAD")
        L += [f"{rng} PR GY {-w:g}" for rng, w in _grouped(plate_dead)]
    # 2: imposed on the slabs, each panel at its use's load; 3: imposed on members (the roof)
    L.append("LOAD 2 LOADTYPE Live TITLE IMPOSED ON THE FLOORS")
    if plate_live:
        L.append("ELEMENT LOAD")
        L += [f"{rng} PR GY {-w:g}" for rng, w in _grouped(plate_live)]
    else:
        L += ["MEMBER LOAD", f"{members[0]} UNI GY 0"]
    L.append("LOAD 3 LOADTYPE Live TITLE IMPOSED ON THE ROOF")
    if live_members:
        L.append("MEMBER LOAD")
        for mid, ls in sorted(live_members.items()):
            L.append(f"{mid} UNI GY {-sum(w for w, _ in ls):.3f}")
    else:
        L += ["MEMBER LOAD", f"{members[0]} UNI GY 0"]
    # pattern loading: for arrangement p, 10 + p is the plate dead load of the bays it leaves unloaded (taken
    # back to 1.0Gk) and 20 + p the imposed load of the bays it loads
    patterns = model.get("patterns") or []
    for n, pat in enumerate(patterns, start=1):
        on = set(pat["loaded"])
        off = {pid: w for pid, w in plate_dead.items() if pid not in on}
        L.append(f"LOAD {10 + n} LOADTYPE Dead TITLE SLAB DEAD OFF PATTERN {n}")
        L.append("ELEMENT LOAD")
        L += [f"{rng} PR GY {-w:g}" for rng, w in _grouped(off)]
        L.append(f"LOAD {20 + n} LOADTYPE Live TITLE IMPOSED ON PATTERN {n}")
        L.append("ELEMENT LOAD")
        L += [f"{rng} PR GY {-w:g}" for rng, w in _grouped({pid: w for pid, w in plate_live.items() if pid in on})]
    from .codes import code_of, info
    c = info(code_of(basis))
    gg, gq, off = c["gamma_g"], c["gamma_q"], c["pattern_off"]
    L += [f"LOAD COMBINATION 100 ULS ALL BAYS {gg:g}G + {gq:g}Q ({c['uls_ref'].upper()})"[:79], f"1 {gg:g} 2 {gq:g} 3 {gq:g}"]
    for n, _pat in enumerate(patterns, start=1):
        # the bays a pattern leaves unloaded carry `off` x Gk: their plate dead load is taken back from gg to off
        back = round(off - gg, 3)
        L += [f"LOAD COMBINATION {100 + n} ULS PATTERN {n} ({c['pattern_ref'].upper()})"[:79],
              f"1 {gg:g} {10 + n} {back:g} {20 + n} {gq:g} 3 {gq:g}" if back else f"1 {gg:g} {20 + n} {gq:g} 3 {gq:g}"]
    combos = [100] + [100 + n for n in range(1, len(patterns) + 1)]
    L += ["PERFORM ANALYSIS", "LOAD LIST " + " ".join(str(c) for c in combos), "PRINT MEMBER FORCES ALL"]
    for pts in SECTION_POINTS:
        L += [f"SECTION {' '.join(f'{p:g}' for p in pts)} ALL", "PRINT SECTION FORCES ALL"]
    if plates:
        L.append(_wrap("PRINT ELEMENT STRESSES LIST " + " ".join(_ranges(pl["id"] for pl in plates))))
    L += ["PRINT SUPPORT REACTION ALL", "LOAD LIST 1 2 3", "PRINT SUPPORT REACTION ALL", "FINISH"]
    return "\n".join(L) + "\n"


# --- running STAAD ------------------------------------------------------------------------------------------------

ENGINE_PATTERNS = (
    r"C:\SProV8i*\STAAD\SProStaad\SProStaad.exe",
    r"C:\Program Files\Bentley\Engineering\STAAD.Pro*\STAAD\SProStaad\SProStaad.exe",
    r"C:\Program Files (x86)\Bentley\Engineering\STAAD.Pro*\STAAD\SProStaad\SProStaad.exe",
)
GUI_PATTERNS = (
    r"C:\SProV8i*\STAAD\Staadpro.exe",
    r"C:\Program Files\Bentley\Engineering\STAAD.Pro*\STAAD\Bentley.Staad.exe",
)


def find_engine() -> Optional[str]:
    env = os.environ.get("ORACLE_STAAD_ENGINE")
    if env and Path(env).exists():
        return env
    for pat in ENGINE_PATTERNS:
        hits = sorted(glob.glob(pat))
        if hits:
            return hits[-1]
    return None


def find_gui() -> Optional[str]:
    for pat in GUI_PATTERNS:
        hits = sorted(glob.glob(pat))
        if hits:
            return hits[-1]
    return None


class StaadError(Exception):
    """STAAD.Pro is missing, failed, or reported errors."""


def _staging_dir() -> Path:
    """A folder whose path has no spaces: STAAD's engine cannot open a file whose path contains one."""
    import tempfile
    for base in (Path(tempfile.gettempdir()), Path(os.environ.get("PUBLIC", "C:/Users/Public")), Path("C:/")):
        d = base / "OracleStaad"
        if " " not in str(d):
            try:
                d.mkdir(parents=True, exist_ok=True)
                return d
            except OSError:
                continue
    raise StaadError("Could not find a folder without spaces in its path for STAAD to work in.")


STALL_S = 90.0             # no word from the engine for this long means it has hung
ATTEMPTS = 2


class _Stalled(Exception):
    pass


def run_engine(std: Path, timeout: float = 900.0, progress=None) -> str:
    """Run STAAD's analysis engine on a .std and return the .ANL report text. The engine is run on a copy in a
    folder without spaces (it cannot open paths with spaces); the report is copied back beside the .std. The
    engine keeps a 'finished' window open when it is done, so it is closed once the report is complete.

    STAAD V8i's engine now and then hangs partway through reading a file it reads perfectly well on the next
    try, or quits at once without a report. Either is retried once: a run whose log and report stop growing
    for STALL_S seconds is stopped and started again."""
    engine = find_engine()
    if not engine:
        raise StaadError("STAAD.Pro was not found. Install STAAD.Pro, or set ORACLE_STAAD_ENGINE to SProStaad.exe.")
    start = time.time()
    for attempt in range(1, ATTEMPTS + 1):
        try:
            return _run_once(engine, std, start, timeout, progress)
        except _Stalled as why:
            if attempt == ATTEMPTS:
                raise StaadError(f"STAAD.Pro {why} twice. Check that STAAD.Pro opens and is licensed on this computer, "
                                 "then try again.")
    raise StaadError("STAAD.Pro did not run.")


def _run_once(engine: str, std: Path, start: float, timeout: float, progress) -> str:
    import shutil
    name = re.sub(r"[^A-Za-z0-9_]+", "_", std.stem)
    stage = _staging_dir() / name
    if stage.exists():
        shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True, exist_ok=True)
    work = stage / (name + ".std")
    shutil.copyfile(std, work)
    anl = work.with_suffix(".ANL")
    log = work.with_suffix(".log")
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    proc = subprocess.Popen([engine, str(work)], cwd=str(stage), creationflags=flags)
    last_size, last_change = -1, time.time()
    try:
        while True:
            time.sleep(0.5)
            if anl.exists():
                text = anl.read_text(encoding="latin-1", errors="replace")
                if "END OF THE STAAD.Pro RUN" in text and "Copyright" in text:
                    try:
                        shutil.copyfile(anl, std.with_suffix(".ANL"))
                    except PermissionError:
                        pass                        # the report beside it is open in STAAD.Pro: the run stands
                    return text
            if proc.poll() is not None and not anl.exists():
                raise _Stalled("stopped without writing an analysis report")
            size = sum(f.stat().st_size for f in (anl, log) if f.exists())
            if size != last_size:
                last_size, last_change = size, time.time()
            elif time.time() - last_change > STALL_S:
                raise _Stalled(f"stopped responding (no progress for {int(STALL_S)} s)")
            if time.time() - start > timeout:
                raise StaadError(f"STAAD.Pro did not finish within {int(timeout)} s.")
            if progress:
                progress(round(time.time() - start))
    finally:
        if proc.poll() is None:
            if os.name == "nt":
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
            else:
                proc.kill()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass


def open_in_staad(std: Path) -> bool:
    """Open the model in the STAAD.Pro interface: a copy of it (in "opened", beside it, stamped with the time), so the
    file STAAD.Pro then locks is never the one Studio writes and analyses on the next run."""
    import shutil
    gui = find_gui()
    if not gui:
        return False
    folder = std.parent / "opened"
    folder.mkdir(exist_ok=True)
    copy = folder / f"{std.stem}_{time.strftime('%Y%m%d_%H%M%S')}.std"
    shutil.copyfile(std, copy)
    subprocess.Popen([gui, str(copy)], cwd=str(folder))
    return True


# --- reading the report -------------------------------------------------------------------------------------------

_NUM = re.compile(r"^-?\d+(\.\d+)?(E[-+]?\d+)?$", re.I)


def parse_anl(text: str) -> dict:
    """Member end forces, forces at intermediate sections, and support reactions, from a STAAD .ANL."""
    errors = [ln.strip() for ln in text.splitlines() if re.search(r"\*+\s*ERROR", ln)]
    warnings = [ln.strip() for ln in text.splitlines() if "WARNING" in ln and "***" in ln]
    ends: dict = {}
    sections: dict = {}
    reactions: dict = {}
    elements: dict = {}                     # (plate, load) -> (MX, MY, MXY) kNm/m, sagging positive
    mode, cur_member, cur_load, cur_joint = None, None, None, None
    for raw in text.splitlines():
        line = raw.strip()
        if "MEMBER END FORCES" in line:
            mode = "end"
            continue
        if "MEMBER FORCES AT INTERMEDIATE SECTIONS" in line:
            mode = "sec"
            continue
        if line.startswith("SUPPORT REACTIONS"):
            mode = "reac"
            continue
        if line.startswith("ELEMENT STRESSES") and "UNITS" in line:
            mode = "elem"
            continue
        if "END OF LATEST ANALYSIS RESULT" in line:
            mode = None
            continue
        if mode is None or not line:
            continue
        tok = line.split()
        if not all(_NUM.match(t) for t in tok):
            continue
        v = [float(t) for t in tok]
        if mode == "end":
            if len(v) == 9:
                cur_member, cur_load = int(v[0]), int(v[1])
                ends.setdefault((cur_member, cur_load), []).append((int(v[2]), v[3:]))
            elif len(v) == 8 and cur_member is not None:          # the same member, the next load case
                cur_load = int(v[0])
                ends.setdefault((cur_member, cur_load), []).append((int(v[1]), v[2:]))
            elif len(v) == 7 and cur_member is not None:
                ends.setdefault((cur_member, cur_load), []).append((int(v[0]), v[1:]))
        elif mode == "sec":
            if len(v) == 8:
                cur_member, cur_load = int(v[0]), int(v[1])
                sections.setdefault((cur_member, cur_load), {})[round(v[2], 3)] = v[3:]
            elif len(v) == 7 and cur_member is not None:          # the same member, the next load case
                cur_load = int(v[0])
                sections.setdefault((cur_member, cur_load), {})[round(v[1], 3)] = v[2:]
            elif len(v) == 6 and cur_member is not None:
                sections.setdefault((cur_member, cur_load), {})[round(v[0], 3)] = v[1:]
        elif mode == "elem":
            # "ELEMENT LOAD SQX SQY MX MY MXY"; the stress lines after it have 5 and 2 numbers
            if len(v) == 7 and float(v[0]).is_integer():
                cur_member = int(v[0])
                elements[(cur_member, int(v[1]))] = (v[4], v[5], v[6])
            elif len(v) == 6 and float(v[0]).is_integer() and cur_member is not None:   # the next load case
                elements[(cur_member, int(v[0]))] = (v[3], v[4], v[5])
        elif mode == "reac":
            if len(v) == 8:
                cur_joint, load = int(v[0]), int(v[1])
                reactions.setdefault(load, {})[cur_joint] = v[2:]
            elif len(v) == 7 and cur_joint is not None:
                reactions.setdefault(int(v[0]), {})[cur_joint] = v[1:]
    return {"errors": errors, "warnings": warnings, "ends": ends, "sections": sections, "reactions": reactions,
            "elements": elements}
