"""Oracle Studio — the 3D Structural Model

Purpose:
    The whole structure as solids, for the 3D view: every column, beam and slab of every framing level at its true
    size and level, the walls the frame carries, the staircases (each flight's steps and waist, the landings) and
    the foundations Studio designed (pads, combined footings, strips, strap and ground beams, the raft with its
    thickenings, pile caps and piles), with the ground floor slab on its hardcore. Each solid carries what it is
    (its GA key, so the 3D view can change it through the ordinary GA edits) and, once the design has run, its
    BS 8110 result.

Role in Oracle:
    Served by oracle.studio.server at /api/model3d, drawn by oracle/studio/web/model3d.js.

Dependencies:
    oracle.studio.project, staad (DesignBasis, levels), design (saved results), detailing.stair, detailing.foundation_design.

Consumers:
    oracle.studio.server, tests.

Status:
    Oracle Studio.

Migration/Notes:
    Plan millimetres (x right, y up the sheet), z in mm with the ground floor's top at 0, as the drawings set out
    levels: a framing level's slab top at its elevation (the storey heights of the design basis), beams hanging
    below it, columns from the level below's slab top (the ground storey's from the top of its footing), the top of
    the footings at the foundation depth below the ground floor slab's underside (the office's section A-A), the
    strips founded 300 mm below the top of the pads. The geometry is the GA's and the design's own numbers; nothing
    is drawn by eye. Piles are drawn to an indicative length: their length comes from the site investigation.
"""

from __future__ import annotations

import math
from typing import Optional

GROUND_SLAB = 150.0          # the ground floor slab (the office's section A-A)
HARDCORE = 150.0
WALL = 225.0                 # sandcrete blockwall
STRIP_DROP = 300.0           # the strips are founded this much below the top of the pads (foundation.py)
PILE_SHOWN = 6000.0          # indicative: the pile length is the site investigation's
DEFAULT_WAIST = 150.0


def _r(v) -> float:
    return round(float(v), 1)


def build(project, basis, results: Optional[dict] = None) -> dict:
    """The model for the 3D view (see the module notes for the conventions)."""
    g = project.grid
    out = {"grid": None, "levels": [], "walls": [], "stairs": [], "foundation": None, "ground": None, "notes": [],
           "designed": bool(results)}
    if g is None or not project.levels:
        out["notes"].append("There is no GA yet.")
        return out
    out["grid"] = {"v": [{"label": a.label, "pos": _r(a.pos)} for a in g.v],
                   "h": [{"label": a.label, "pos": _r(a.pos)} for a in g.h]}
    analysis = project.analysis()
    elev = _elevations(project, basis, results)
    top_ftg = -basis.foundation_depth * 1000.0           # below the ground floor, as the column drawing and STAAD
    from .detailing.foundation_design import SYSTEMS
    from .detailing.stair import SCHEMES
    out["schemes"] = [{"key": k, "label": v} for k, v in SCHEMES.items()]
    out["systems"] = [{"key": k, "label": v} for k, v in SYSTEMS.items()]
    out["foundation_choice"] = (getattr(project, "decisions", None) or {}).get("foundation_system", "auto")
    out["no_wall"] = list((getattr(project, "decisions", None) or {}).get("no_wall") or [])
    out["levels_z"] = {"ground": 0.0, "top_of_footings": _r(top_ftg), "ngl": _r(-basis.ground_above_ngl * 1000.0)}
    designed = _design_index(results)

    for k, (lv, r) in enumerate(zip(project.levels, analysis)):
        z = elev[k]
        z_below = elev[k - 1] if k > 0 else top_ftg
        level = {"k": k, "name": lv.ga.name, "plan_id": lv.ga.plan_id, "z": _r(z), "roof": lv.ga.is_roof,
                 "columns": [], "beams": [], "slabs": [], "openings": []}
        for c in r["columns"]:
            dx, dy = c.get("offset") or (0, 0)
            bottom = z_below
            d = _current(designed.get((k, c["key"]), {}), c["section"])
            level["columns"].append({
                "id": c["id"], "key": c["key"], "ref": c["ref"], "x": _r(c["x"] + dx), "y": _r(c["y"] + dy),
                "node": [c["x"], c["y"]], "b": c["section"][0], "h": c["section"][1], "z0": _r(bottom), "z1": _r(z),
                "sized": c.get("sized"), "stacked": c.get("stacked", True), **_result(d, "column")})
        for b in r["beams"]:
            d = _current(designed.get((k, b["key"]), {}), b["section"])
            level["beams"].append({
                "id": b["id"], "key": b["key"], "from": b["from"], "to": b["to"], "a": b["a"], "b": b["b"],
                "w": b["section"][0], "h": b["section"][1], "z1": _r(z), "span": b["span"], "sized": b.get("sized"),
                "cantilever": bool(b.get("cantilever")), **_result(d, "beam")})
        slab_design = _slab_index(results, k)
        for s in r["slabs"]:
            rects = [[_r(g.v[i].pos), _r(g.h[j].pos), _r(g.v[i + 1].pos), _r(g.h[j + 1].pos)] for i, j in s["bays"]]
            d = slab_design.get(s["id"], {})
            level["slabs"].append({"id": s["id"], "key": f"slab:{s['id']}", "bays": s["bays"], "rects": rects,
                                   "t": s["thickness"], "z1": _r(z), "lx": s["lx"], "ly": s["ly"], "type": s["type"],
                                   "use": s.get("use_label"), "ok": d.get("ok"), "summary": d.get("summary")})
        for o in r.get("openings", []):
            level["openings"].append({"kind": o["kind"], "bay": o["bay"], "rect": [_r(v) for v in o["rect"]], "z": _r(z)})
        out["levels"].append(level)

    for part, fn in (("walls", lambda: _walls(project, basis, analysis, elev, top_ftg)),
                     ("stairs", lambda: _stairs(project, basis, results, analysis, elev)),
                     ("ground", lambda: _ground_slab(project, analysis, g))):
        try:
            out[part] = fn()
        except Exception as exc:                                    # noqa: BLE001 - the frame stands without it
            out["notes"].append(f"{part.capitalize()}: {exc}")
    if results and results.get("reactions"):
        try:
            out["foundation"] = _foundation(project, basis, results, top_ftg)
        except Exception as exc:                                    # noqa: BLE001
            out["notes"].append(f"Foundations: {exc}")
    else:
        out["notes"].append("The foundations appear once the design has run (they come from STAAD's support reactions).")
    return out


# --- levels and results -----------------------------------------------------------------------------------------

def _elevations(project, basis, results) -> list:
    """Each framing level's slab top, mm above the ground floor: the design's, else the design basis's storey heights."""
    out, z = [], 0.0
    lv_res = (results or {}).get("levels") or []
    for k in range(len(project.levels)):
        if k < len(lv_res) and lv_res[k].get("elevation") is not None and len(lv_res) == len(project.levels):
            out.append(float(lv_res[k]["elevation"]) * 1000.0)
            continue
        z += basis.height(k) * 1000.0
        out.append(z if not out else max(z, out[-1] + 1.0))
        z = out[-1]
    return out


def _design_index(results) -> dict:
    idx = {}
    for k, lv in enumerate((results or {}).get("levels") or []):
        for kind in ("beams", "columns"):
            for m in lv.get(kind) or []:
                idx[(k, m["key"])] = m
    return idx


def _current(d: dict, section) -> dict:
    """The design of a member, if it was designed at the size it has now (a member resized since is not designed)."""
    if d and list(d.get("section") or []) != list(section):
        return {"stale": True}
    return d


def _slab_index(results, k) -> dict:
    out = {}
    for lv in ((results or {}).get("elements") or {}).get("slabs") or []:
        if lv.get("level") == k:
            for p in lv.get("panels") or []:
                out[p["id"]] = {"ok": p.get("ok"), "summary": f"{p.get('case', '')}, bottom {p.get('b1', '')} / {p.get('b2', '')}"}
    return out


def _bars(b) -> str:
    return (b or {}).get("text", "") if isinstance(b, dict) else ""


def _result(d: dict, kind: str) -> dict:
    if not d or d.get("stale"):
        return {"ok": None, "stale": bool(d.get("stale")) if d else False}
    out = {"ok": bool(d.get("ok")), "ratio": d.get("ratio"), "problems": list(d.get("problems") or [])[:4],
           "suggest": d.get("suggest")}
    if kind == "beam":
        f = d.get("forces") or {}
        out["forces"] = f"M {f.get('m_start', 0):g} / {f.get('m_span', 0):g} / {f.get('m_end', 0):g} kNm, V {f.get('v', 0):g} kN"
        lk = d.get("links") or {}
        out["bars"] = ", ".join(x for x in (f"top {_bars(d.get('top_start'))}" if _bars(d.get("top_start")) else "",
                                            f"bottom {_bars(d.get('bottom'))}" if _bars(d.get("bottom")) else "",
                                            f"links R{int(lk['dia'])}-{int(lk['spacing'])}" if lk else "") if x)
    else:
        f = d.get("forces") or {}
        out["forces"] = f"N {f.get('N', 0):g} kN, Mx {f.get('Mx', 0):g}, My {f.get('My', 0):g} kNm"
        lk = d.get("links") or {}
        out["bars"] = ", ".join(x for x in (_bars(d.get("bars")), f"links R{int(lk['dia'])}-{int(lk['spacing'])}" if lk else "") if x)
    return out


# --- walls ------------------------------------------------------------------------------------------------------

def _walls(project, basis, analysis, elev, top_ftg) -> list:
    """The blockwalls on the grid lines: in the ground storey the office's (a wall under every first-floor beam
    unless marked, and the plan's walls), standing on their strips; above, the plan's walls of each storey. Each
    stops under the beam over it (else the slab)."""
    from .detailing.foundation_design import _wall_lines
    g = project.grid
    out = []
    strip_top = top_ftg - STRIP_DROP + 225.0

    def soffit(k, axis, pos, lo, hi) -> float:
        """The underside of what is over the wall at level k: the deepest beam along it, else the slab."""
        z = elev[k]
        depth = 0.0
        for b in analysis[k]["beams"]:
            (ax, ay), (bx, by) = b["a"], b["b"]
            if axis == "x" and abs(ay - pos) < 1 and abs(by - pos) < 1 and min(ax, bx) < hi - 1 and max(ax, bx) > lo + 1:
                depth = max(depth, b["section"][1])
            if axis == "y" and abs(ax - pos) < 1 and abs(bx - pos) < 1 and min(ay, by) < hi - 1 and max(ay, by) > lo + 1:
                depth = max(depth, b["section"][1])
        if not depth:
            depth = max((s["thickness"] for s in analysis[k]["slabs"]), default=150)
        return z - depth

    def add(k, lines, z0):
        seen = set()
        for axis, pos, lo, hi in _merge(lines):
            key = (axis, round(pos), round(lo), round(hi))
            if key in seen or hi - lo < 300:
                continue
            seen.add(key)
            a, b = ((lo, pos), (hi, pos)) if axis == "x" else ((pos, lo), (pos, hi))
            out.append({"storey": k, "a": [_r(a[0]), _r(a[1])], "b": [_r(b[0]), _r(b[1])], "t": WALL,
                        "z0": _r(z0), "z1": _r(soffit(k, axis, pos, lo, hi))})

    add(0, _wall_lines(project, None, basis, []), strip_top)
    if project.mode != "ga":
        for k in range(1, len(project.levels)):
            f = project.facts(project.levels[k].plan)
            lines = []
            for (i, j), cov in f.wall_v.items():
                if cov >= 0.6 and j + 1 < len(g.h):
                    lines.append(("y", g.v[i].pos, g.h[j].pos, g.h[j + 1].pos))
            for (i, j), cov in f.wall_h.items():
                if cov >= 0.6 and i + 1 < len(g.v):
                    lines.append(("x", g.h[j].pos, g.v[i].pos, g.v[i + 1].pos))
            add(k, lines, elev[k - 1])
    return out


def _merge(lines) -> list:
    """Wall pieces on one grid line joined into runs."""
    runs: dict = {}
    for axis, pos, lo, hi in lines:
        runs.setdefault((axis, round(pos)), []).append((min(lo, hi), max(lo, hi)))
    out = []
    for (axis, pos), parts in sorted(runs.items()):
        parts.sort()
        cur = None
        for lo, hi in parts:
            if cur and lo <= cur[1] + 1:
                cur[1] = max(cur[1], hi)
            else:
                if cur:
                    out.append((axis, float(pos), cur[0], cur[1]))
                cur = [lo, hi]
        if cur:
            out.append((axis, float(pos), cur[0], cur[1]))
    return out


# --- the ground floor slab ----------------------------------------------------------------------------------------

def _ground_slab(project, analysis, g) -> dict:
    """The ground floor slab (150 on 150 hardcore) under the building: every bay the first framing level covers
    (its slabs and openings), else every bay inside the columns."""
    cells = set()
    r = analysis[0]
    for s in r["slabs"]:
        cells |= {tuple(b) for b in s["bays"]}
    for o in r.get("openings", []):
        cells.add(tuple(o["cell"]))
    if not cells:
        cells = {(i, j) for i in range(len(g.v) - 1) for j in range(len(g.h) - 1)}
    rects = [[_r(g.v[i].pos), _r(g.h[j].pos), _r(g.v[i + 1].pos), _r(g.h[j + 1].pos)] for i, j in sorted(cells)]
    return {"rects": rects, "z0": -GROUND_SLAB, "z1": 0.0, "hardcore": HARDCORE}


# --- staircases ---------------------------------------------------------------------------------------------------

def _stairs(project, basis, results, analysis, elev) -> list:
    """Every stair in every zone, as solids: each flight a stepped profile (treads, risers and the waist under them)
    swept across its width, each landing a slab at its level."""
    from .detailing.stair import find_stairs
    names = [lv.ga.name for lv in project.levels]
    out = []
    for st in find_stairs(project, results, basis, analysis):
        if not st.flights:
            continue
        waist = float(st.waist or DEFAULT_WAIST)
        for level_name, box, where in st.zones:
            k = names.index(level_name) if level_name in names else 0
            z0 = elev[k - 1] if k > 0 else 0.0
            x0, y0, x1, y1 = box
            along_x = (x1 - x0) >= (y1 - y0)

            def world(u, v):
                return (x0 + u, y0 + v) if along_x else (x0 + v, y0 + u)

            def unit(axis):
                """The plan direction of +u or +v."""
                return ((1, 0) if along_x else (0, 1)) if axis == "u" else ((0, 1) if along_x else (1, 0))
            flights, landings = [], []
            for f in st.flights:
                across = "v" if f.axis == "u" else "u"
                a = unit(f.axis)
                along = (a[0] * f.sign, a[1] * f.sign)
                c = unit(across)
                # the flight's local frame: s along the travel from its first riser, w across from `lo`
                u0, v0 = (f.start, f.lo) if f.axis == "u" else (f.lo, f.start)
                ox, oy = world(u0, v0)
                flights.append({"n": f.n, "origin": [_r(ox), _r(oy), _r(z0 + f.level)], "along": list(along),
                                "across": list(c), "width": _r(f.hi - f.lo),
                                "profile": _profile(f.risers, st.R, f.G, waist, st.theta),
                                "risers": f.risers, "R": round(st.R, 1), "G": f.G, "ok": f.ok,
                                "main": f"Y{f.main[0]}-{f.main[1]}" if f.main else ""})
                if f.head.kind == "floor":
                    # the floor landing at the top, across the stair to the zone's edge (the floor slab there)
                    U, V = (x1 - x0, y1 - y0) if along_x else (y1 - y0, x1 - x0)
                    lim = U if f.axis == "u" else V
                    a0, a1 = sorted((f.end, lim if f.sign > 0 else 0.0))
                    if a1 - a0 > 50:
                        span = V if f.axis == "u" else U
                        rect = (a0, 0.0, a1, span) if f.axis == "u" else (0.0, a0, span, a1)
                        landings.append(_landing(world, rect, z0 + f.level + f.risers * st.R, waist, "floor landing"))
            for t in st.turns:
                bu0, bv0, bu1, bv1 = t["box"]
                zt = _turn_level(st, t["box"])
                treads = _winders(st, t, zt) if t.get("lines") else None
                if treads:
                    for poly, z_top in treads:
                        landings.append({"poly": [[_r(c) for c in world(*q)] for q in poly], "z1": _r(z0 + z_top), "t": _r(waist),
                                         "what": "winder"})
                else:
                    landings.append(_landing(world, (bu0, bv0, bu1, bv1), z0 + zt, waist, f"landing ({t.get('angle', 0)}°)"))
            out.append({"name": st.name, "where": where, "level": level_name, "kind": st.kind, "key": st.key,
                        "scheme": st.scheme, "waist": waist, "risers": st.n, "R": round(st.R, 1), "G": st.G,
                        "pitch": round(st.pitch, 1), "ok": st.ok, "box": [_r(v) for v in box], "z0": _r(z0),
                        "z1": _r(z0 + st.H), "flights": flights, "landings": landings,
                        "main": f"Y{st.main[0]}-{st.main[1]}" if st.main else "",
                        "notes": list(st.notes)[:3]})
    return out


def _profile(risers: int, R: float, G: float, waist: float, theta: float) -> list:
    """A flight's profile in its own (s, z): s along the travel from the first riser, z above the flight's foot.
    The treads and risers on top; the waist's soffit parallel to the pitch line, `waist` below the root of the
    steps, meeting the landing (or floor) slab of the same thickness at each end."""
    n = max(int(risers), 1)
    pts = [(0.0, 0.0)]
    for i in range(n):
        s = i * G
        pts.append((s, (i + 1) * R))
        if i < n - 1:
            pts.append(((i + 1) * G, (i + 1) * R))
    top = n * R
    run = (n - 1) * G
    cos = math.cos(theta) if theta else 1.0
    slope = R / G if G else 0.0
    # the soffit: through the roots of the steps (s = i G, z = i R), waist / cos below
    c0 = -waist / cos
    if slope:
        s_head = (top - waist - c0) / slope
        s_foot = (-waist - c0) / slope
    else:
        s_head, s_foot = run, 0.0
    pts.append((run, top - waist))
    if s_head < run:
        pts.append((s_head, top - waist))
    pts.append((s_foot, -waist))
    if s_foot < 0:
        pts.append((0.0, -waist))
    clean = []
    for p in pts:
        p = (round(p[0], 1), round(p[1], 1))
        if not clean or clean[-1] != p:
            clean.append(p)
    if clean[0] == clean[-1]:
        clean.pop()
    return [list(p) for p in clean]


def _turn_level(st, box) -> float:
    """A landing's level above the stair's foot: the head of the flight arriving on it."""
    bu0, bv0, bu1, bv1 = box
    tol = 60.0
    best = None
    for f in st.flights:
        mid = (f.lo + f.hi) / 2
        u, v = (f.end, mid) if f.axis == "u" else (mid, f.end)
        if bu0 - tol <= u <= bu1 + tol and bv0 - tol <= v <= bv1 + tol and f.head.kind == "landing":
            z = f.level + f.risers * st.R
            best = z if best is None else min(best, z)
    if best is None:
        for f in st.flights:
            mid = (f.lo + f.hi) / 2
            u, v = (f.start, mid) if f.axis == "u" else (mid, f.start)
            if bu0 - tol <= u <= bu1 + tol and bv0 - tol <= v <= bv1 + tol:
                best = f.level if best is None else min(best, f.level)
    return best if best is not None else st.H / 2


def _winders(st, turn, z_head):
    """The winders formed on a landing: the landing split along the winder lines drawn on the plan (lines fanning
    from one point on the landing's edge, or from the end of a spine wall), each tread one riser above the last, from the head of the flight arriving
    to the foot of the flight leaving. [(polygon in (u, v), top above the stair's foot)], or None when the lines do
    not fan from a point on the edge (the landing is then drawn flat)."""
    lines = [(tuple(p), tuple(q)) for p, q in turn["lines"]]
    u0, v0, u1, v1 = turn["box"]
    ends: dict = {}
    for p, q in lines:
        for e in (p, q):
            k = (round(e[0] / 20), round(e[1] / 20))
            ends.setdefault(k, []).append(e)
    pivot_key = max(ends, key=lambda k: len(ends[k]))
    if len(ends[pivot_key]) < 2:
        return None
    pv = ends[pivot_key][0]
    far = []
    for p, q in lines:
        e = q if (round(p[0] / 20), round(p[1] / 20)) == pivot_key else p
        far.append(e)
    W_, H_ = u1 - u0, v1 - v0
    per = 2 * (W_ + H_)

    def param(pt):
        """Distance anticlockwise round the landing's edge from its (u0, v0) corner; None off the edge."""
        x, y = pt
        tol = 60.0
        if abs(y - v0) <= tol and u0 - tol <= x <= u1 + tol:
            return min(max(x - u0, 0.0), W_)
        if abs(x - u1) <= tol and v0 - tol <= y <= v1 + tol:
            return W_ + min(max(y - v0, 0.0), H_)
        if abs(y - v1) <= tol and u0 - tol <= x <= u1 + tol:
            return W_ + H_ + min(max(u1 - x, 0.0), W_)
        if abs(x - u0) <= tol and v0 - tol <= y <= v1 + tol:
            return 2 * W_ + H_ + min(max(v1 - y, 0.0), H_)
        return None

    def point(t):
        t %= per
        if t <= W_:
            return (u0 + t, v0)
        if t <= W_ + H_:
            return (u1, v0 + t - W_)
        if t <= 2 * W_ + H_:
            return (u1 - (t - W_ - H_), v1)
        return (u0, v1 - (t - 2 * W_ - H_))
    t0 = param(pv)
    if t0 is None and u0 < pv[0] < u1 and v0 < pv[1] < v1:
        # the lines fan from inside the landing (the end of a spine wall): the wall from there to the nearest edge
        # is the first cut
        gaps = [(pv[0] - u0, (u0, pv[1])), (u1 - pv[0], (u1, pv[1])), (pv[1] - v0, (pv[0], v0)), (v1 - pv[1], (pv[0], v1))]
        t0 = param(min(gaps)[1])
    ts = [param(e) for e in far]
    if t0 is None or any(t is None for t in ts):
        return None
    rel = sorted(((t - t0) % per) for t in ts)
    if not rel or rel[0] < 1 or rel[-1] > per - 1:
        return None
    cuts = [0.0] + rel + [per]
    corners = [0.0, W_, W_ + H_, 2 * W_ + H_]
    regions = []
    for a, b in zip(cuts, cuts[1:]):
        poly = [pv, point(t0 + a)]
        for c in sorted(((c - t0) % per) for c in corners):
            if a < c < b:
                poly.append(point(t0 + c))
        poly.append(point(t0 + b))
        regions.append(poly)
    # the tread nearest the flight arriving is the lowest
    arriving = next((f for f in st.flights if f.head.kind == "landing" and abs(f.level + f.risers * st.R - z_head) < 1), None)
    if arriving is not None:
        mid = (arriving.lo + arriving.hi) / 2
        at = (arriving.end, mid) if arriving.axis == "u" else (mid, arriving.end)

        def dist(poly):
            cx = sum(q[0] for q in poly) / len(poly)
            cy = sum(q[1] for q in poly) / len(poly)
            return (cx - at[0]) ** 2 + (cy - at[1]) ** 2
        if dist(regions[-1]) < dist(regions[0]):
            regions.reverse()
    return [(poly, z_head + i * st.R) for i, poly in enumerate(regions)]


def _landing(world, rect, z_top, t, what) -> dict:
    u0, v0, u1, v1 = rect
    (ax, ay), (bx, by) = world(u0, v0), world(u1, v1)
    return {"rect": [_r(min(ax, bx)), _r(min(ay, by)), _r(max(ax, bx)), _r(max(ay, by))], "z1": _r(z_top), "t": _r(t),
            "what": what}


# --- foundations --------------------------------------------------------------------------------------------------

def _foundation(project, basis, results, top_ftg) -> dict:
    from .detailing.foundation_design import design_foundations
    fd = design_foundations(project, results, basis)
    out = {"system": fd.system, "chosen_by": fd.chosen_by, "pads": [], "combined": [], "strips": [], "beams": [],
           "raft": None, "caps": [], "top": _r(top_ftg), "notes": list(fd.notes)[:4]}
    for p in fd.pads:
        if p.kind != "pad":
            continue
        Lx, Ly = p.B, (p.Ly or p.B)
        out["pads"].append({"ref": p.ref, "type": p.type, "x0": _r(p.cx - Lx / 2), "y0": _r(p.cy - Ly / 2),
                            "x1": _r(p.cx + Lx / 2), "y1": _r(p.cy + Ly / 2), "z0": _r(top_ftg - p.h), "z1": _r(top_ftg),
                            "B": p.B, "Ly": Ly, "h": p.h, "shape": p.shape, "ok": p.ok,
                            "bars": f"{p.n}Y{p.dia}-{p.spacing}" if p.n else "", "p": round(p.p_serv)})
    for c in fd.combined:
        out["combined"].append({"name": c.name, "x0": _r(c.x0), "y0": _r(c.y0), "x1": _r(c.x1), "y1": _r(c.y1),
                                "z0": _r(top_ftg - c.h), "z1": _r(top_ftg), "h": c.h, "ok": c.ok,
                                "under": ", ".join(p.ref for p in c.pads)})
    found = top_ftg - STRIP_DROP
    for s in fd.strips:
        (ax, ay), (bx, by) = s.a, s.b
        if s.axis == "x":
            rect = (min(ax, bx), ay - s.B / 2, max(ax, bx), ay + s.B / 2)
        else:
            rect = (ax - s.B / 2, min(ay, by), ax + s.B / 2, max(ay, by))
        out["strips"].append({"name": s.name, "type": s.type, "x0": _r(rect[0]), "y0": _r(rect[1]), "x1": _r(rect[2]),
                              "y1": _r(rect[3]), "z0": _r(found), "z1": _r(found + s.h), "B": s.B, "h": s.h, "ok": s.ok,
                              "plain": not s.trans})
    for gb in fd.beams:
        out["beams"].append({"name": gb.name, "type": gb.type, "kind": gb.kind, "a": [_r(gb.a[0]), _r(gb.a[1])],
                             "b": [_r(gb.b[0]), _r(gb.b[1])], "w": gb.width, "h": gb.h, "z1": _r(top_ftg), "ok": gb.ok})
    if fd.raft is not None:
        r = fd.raft
        drops = []
        if r.drop:
            for p in fd.pads:
                drops.append({"x0": _r(p.x - r.drop / 2), "y0": _r(p.y - r.drop / 2), "x1": _r(p.x + r.drop / 2),
                              "y1": _r(p.y + r.drop / 2), "z0": _r(top_ftg - r.drop_h)})
        out["raft"] = {"x0": _r(r.x0), "y0": _r(r.y0), "x1": _r(r.x1), "y1": _r(r.y1), "z0": _r(top_ftg - r.h),
                       "z1": _r(top_ftg), "h": r.h, "ok": r.ok, "drops": drops}
    for cap in fd.caps:
        z0 = top_ftg - cap.h
        out["caps"].append({"name": cap.name, "type": cap.type, "x0": _r(cap.x0), "y0": _r(cap.y0), "x1": _r(cap.x1),
                            "y1": _r(cap.y1), "z0": _r(z0), "z1": _r(top_ftg), "h": cap.h, "n": cap.n, "ok": cap.ok,
                            "piles": [{"x": _r(x), "y": _r(y), "d": basis.pile_dia, "z0": _r(z0 - PILE_SHOWN), "z1": _r(z0 + 75)}
                                      for x, y in cap.piles]})
    return out
