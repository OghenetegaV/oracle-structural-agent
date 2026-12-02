"""Oracle Studio — the Reinforcement in 3D

Purpose:
    Every bar on the detail drawings placed in the building in 3D: the beams', columns', slabs', staircases' and
    foundations' bars, each set of identical bars with its centre line (bends at the BS 8666 minimum radius), the
    positions of every bar of the set, and what the drawing's bar schedule says of it (mark, size, shape code,
    dimensions, cutting length, number). Nothing here designs or details: every bar comes from the same calculation
    that drew the detail drawings, at the moment they were drawn, so the 3D bars, the drawings and the schedules agree
    bar for bar.

Role in Oracle:
    Called by each detail drawing (detailing.beam, column, slab, stair, foundation) with the bars it has just placed
    and scheduled; detailing.run saves the lot beside the drawings (rebar3d.json); the 3D model step shows it.

Dependencies:
    oracle.studio.detailing.rules.

Consumers:
    oracle.studio.detailing.*, oracle.studio.model3d, tests.

Status:
    Oracle Studio (detailing).

Migration/Notes:
    Coordinates as the 3D model: plan millimetres (x right, y up the sheet), z in mm with the ground floor's top at 0.
    A set is {"el", "level", "owners", "member", "drawing", "mark", "label", "dia", "kind", "shape", "dims",
    "length", "layer", "path": [[x, y, z], ...], "at": [[dx, dy, dz], ...]}: `path` is the first bar's centre line,
    `at` the offset of every bar of the set from it (the first is [0, 0, 0]). `owners` names the concrete members the
    bars belong to ("<level>|<GA key>"), so the 3D view can show one member's bars alone.
"""

from __future__ import annotations

import math
from typing import Optional

from .rules import bend_radius, link_kind

ROUND = 1                  # mm decimals kept


def _r(v: float) -> float:
    return round(float(v), ROUND)


# --- geometry -----------------------------------------------------------------------------------------------------

def fillet(pts: list, r_of: float, seg_per_90: int = 4) -> list:
    """A bar's centre line with every corner bent round the given centre-line radius (the former's radius plus half
    the bar), as the bar is actually bent; corners too tight for the radius keep what fits."""
    pts = [tuple(float(c) for c in p) for p in pts]
    clean = [pts[0]]
    for p in pts[1:]:
        if math.dist(p, clean[-1]) > 0.5:
            clean.append(p)
    if len(clean) < 3 or r_of <= 0:
        return [list(map(_r, p)) for p in clean]
    out = [clean[0]]
    for i in range(1, len(clean) - 1):
        a, b, c = clean[i - 1], clean[i], clean[i + 1]
        u = [b[k] - a[k] for k in range(3)]
        v = [c[k] - b[k] for k in range(3)]
        lu, lv = math.sqrt(sum(x * x for x in u)), math.sqrt(sum(x * x for x in v))
        if lu < 1e-6 or lv < 1e-6:
            continue
        u = [x / lu for x in u]
        v = [x / lv for x in v]
        cosang = max(-1.0, min(1.0, sum(u[k] * v[k] for k in range(3))))
        turn = math.acos(cosang)                         # the angle the bar turns through
        if turn < 1e-3:
            out.append(b)
            continue
        t = r_of * math.tan(turn / 2)
        t = min(t, 0.49 * lu if i > 1 else 0.98 * lu, 0.49 * lv if i < len(clean) - 2 else 0.98 * lv)
        rr = t / math.tan(turn / 2)
        p1 = [b[k] - u[k] * t for k in range(3)]
        p2 = [b[k] + v[k] * t for k in range(3)]
        # the arc's centre: from p1 along the bisector-normal
        w = [v[k] - u[k] for k in range(3)]
        lw = math.sqrt(sum(x * x for x in w)) or 1.0
        w = [x / lw for x in w]
        centre = [b[k] + w[k] * (rr / math.cos(turn / 2)) for k in range(3)]
        n = max(2, int(math.ceil(seg_per_90 * turn / (math.pi / 2))))
        r1 = [p1[k] - centre[k] for k in range(3)]
        r2 = [p2[k] - centre[k] for k in range(3)]
        for j in range(n + 1):
            f = j / n
            # spherical interpolation between r1 and r2 (both of length rr)
            s1 = math.sin((1 - f) * turn) / math.sin(turn) if turn < math.pi - 1e-3 else 1 - f
            s2 = math.sin(f * turn) / math.sin(turn) if turn < math.pi - 1e-3 else f
            out.append(tuple(centre[k] + s1 * r1[k] + s2 * r2[k] for k in range(3)))
    out.append(clean[-1])
    return [list(map(_r, p)) for p in out]


def radius(dia: float, kind: str = "Y") -> float:
    """The centre-line radius of a standard bend (BS 8666 Table 2 former radius plus half the bar)."""
    return bend_radius(dia, kind) + dia / 2


def corner_inset(c: float, ld: float, db: float) -> float:
    """From the concrete face to the centre of a bar in the corner of a link: a link bent round the BS 8666 minimum
    radius (2 x its size for R10) cannot bring a smaller bar out to its straight legs; the bar sits in the bend, on
    its diagonal. Never less than cover + link + half the bar."""
    br = bend_radius(ld, "R")
    return max(c + ld + db / 2, c + ld + br - max(br - db / 2, 0.0) / math.sqrt(2))


def bar_set(el: str, level: int, owners, member: str, drawing: str, bar, label: str, layer: str, pts: list,
            at: Optional[list] = None, dia: Optional[int] = None, kind: Optional[str] = None) -> dict:
    """One set of identical bars: the first bar's centre line (bent) and every bar's offset from it."""
    dia = int(dia or bar.dia)
    kind = kind or getattr(bar, "kind", "Y") or "Y"
    path = fillet(pts, radius(dia, kind))
    return {"el": el, "level": level, "owners": sorted(set(owners)), "member": member, "drawing": drawing,
            "mark": getattr(bar, "mark", "") or "", "label": label, "dia": dia, "kind": kind,
            "shape": getattr(bar, "shape", ""), "dims": dict(getattr(bar, "dims", {}) or {}),
            "length": int(getattr(bar, "length", 0) or 0), "layer": layer, "path": path,
            "at": [[_r(a), _r(b), _r(c)] for a, b, c in (at or [(0.0, 0.0, 0.0)])]}


def spread(lo: float, hi: float, n: int) -> list:
    """n positions evenly from lo to hi (the middle for one)."""
    if n <= 1:
        return [(lo + hi) / 2]
    return [lo + (hi - lo) * i / (n - 1) for i in range(n)]


def link_loop(w: float, h: float, dia: float, hook: Optional[float] = None) -> list:
    """A closed link (shape 51) as it is bent: its centre line in its own plane (u across, z up, centred), w × h between
    the centre lines of its legs, with a third figure, the distance along the member. Both ends are hooked 135° round
    the top left corner bar, on the one bend centre: the first end runs out of the core, round the bend and down the
    left leg; the bar goes round, along the top, round the bend again and back into the core on the bend's far side,
    one link's thickness along the member (the two ends lie side by side). Straight ends `hook` long (10 dia, 75 min)."""
    hook = hook if hook is not None else max(10 * dia, 75.0)
    rr = radius(dia, "R")
    x0, x1, z0, z1 = -w / 2, w / 2, -h / 2, h / 2
    cx, cz = x0 + rr, z1 - rr                              # the bend's centre, round the corner bar
    s2 = math.sqrt(0.5)
    t1 = (cx + rr * s2, cz + rr * s2)                       # where the first end leaves the bend into the core
    t2 = (cx - rr * s2, cz - rr * s2)                       # and the second
    d = (s2, -s2)                                           # into the core, down and across
    v1 = (x0, z1 + math.sqrt(2) * rr)                       # the tangents' corners (the bends round them at rr)
    v2 = (x0 - math.sqrt(2) * rr, z1)
    e1 = (t1[0] + d[0] * hook, t1[1] + d[1] * hook)
    e2 = (t2[0] + d[0] * hook, t2[1] + d[1] * hook)
    a = dia
    return [(e1[0], e1[1], 0.0), (v1[0], v1[1], 0.0), (x0, z0, 0.0), (x1, z0, 0.0), (x1, z1, a / 2), (v2[0], v2[1], a),
            (e2[0], e2[1], a)]


# --- beams --------------------------------------------------------------------------------------------------------

def beam_sets(project, k: int, z_top: float, plan: dict, orient: str, part, drawing: str, c: float) -> list:
    """The bars of one beam run (a plan from detailing.beam._plan_elevation, its bars already given their marks)."""
    g = project.grid
    start = (g.v[part[0].a[0]].pos if orient == "H" else g.h[part[0].a[1]].pos)
    line = (g.h[part[0].a[1]].pos if orient == "H" else g.v[part[0].a[0]].pos)

    def world(s, w, z):
        return (start + s, line + w, z) if orient == "H" else (line + w, start + s, z)

    def offset(w):
        return (0.0, w, 0.0) if orient == "H" else (w, 0.0, 0.0)
    owners = [f"{k}|{s.beam['key']}" for s in part]
    ld = plan["link"]
    b_w = plan["b_w"]
    out = []
    for bar in plan["bars"]:
        reg = bar.get("bar")
        if reg is None:
            continue
        dia = bar["dia"]
        if bar["face"] == "L":
            continue                                     # the links are placed zone by zone, below
        top = bar["face"] == "T"
        h = bar.get("h") or plan["h_max"]
        ci = corner_inset(c, ld, dia)                    # the corner bars sit in the links' bends
        z = z_top - ci if top else z_top - h + ci
        inner = b_w - 2 * ci
        shrink = 0.0
        if top and bar.get("row") == 1:                  # the corner bars of the span, lapped beside the support bars
            shrink = 2 * dia
        if not top and bar.get("row") == 1:              # alternate spans' bottom bars, beside the neighbours' at laps
            shrink = 2 * dia
        if bar.get("lap_row"):
            shrink += 2 * dia
        ws = spread(-(inner - shrink) / 2, (inner - shrink) / 2, int(bar["n"]))
        pts = []
        legs = dict(bar.get("legs") or ())
        if "a" in legs:
            pts.append(world(bar["xa"], ws[0], z + legs["a"]))
        pts += [world(bar["xa"], ws[0], z), world(bar["xb"], ws[0], z)]
        if "b" in legs:
            pts.append(world(bar["xb"], ws[0], z + legs["b"]))
        at = [tuple(offset(w - ws[0])) for w in ws]
        face = "T" if top else "B"
        label = f"{bar['n']}Y{dia}-{reg.mark}-{face}"
        out.append(bar_set("beam", k, owners, reg.member, drawing, reg, label, face, pts, at))
    for zone in plan["zones"]:
        reg = zone["bar"].get("bar")
        if reg is None:
            continue
        dia = zone["bar"]["dia"]
        A, B = zone["bar"]["dims"]["A"], zone["bar"]["dims"]["B"]
        loop = link_loop(A - dia, B - dia, dia)
        zc = z_top - c - B / 2
        x0 = zone["first"]
        pts = [world(x0 + aa, u, zc + zz) for u, zz, aa in loop]
        xs = spread(zone["first"], zone["last"], zone["n"])
        at = [tuple(_along(orient, x - x0)) for x in xs]
        label = f"{zone['n']}{reg.kind}{dia}-{reg.mark}-{zone['s']}"
        out.append(bar_set("beam", k, owners, reg.member, drawing, reg, label, "L", pts, at, kind=reg.kind))
    return out


def _along(orient: str, d: float) -> tuple:
    return (d, 0.0, 0.0) if orient == "H" else (0.0, d, 0.0)


def transfer_marks(ref_plan: dict, plan: dict) -> None:
    """Marks for a beam drawn as "N NO. THUS": the identical beam's bars take the marks of the one drawn, matched by
    face, size, shape and dimensions, and by position along the run (either way round)."""
    L = ref_plan["xs"][-1] if ref_plan.get("xs") else 0.0
    refs = [b for b in ref_plan["bars"] if b.get("bar") is not None]
    for bar in plan["bars"]:
        key = (bar["face"], bar["dia"], bar["shape"], tuple(sorted(bar["dims"].items())))
        mid = (bar["xa"] + bar["xb"]) / 2
        best, dist = None, None
        for r in refs:
            if (r["face"], r["dia"], r["shape"], tuple(sorted(r["dims"].items()))) != key:
                continue
            rm = (r["xa"] + r["xb"]) / 2
            d = min(abs(rm - mid), abs((L - rm) - mid))
            if dist is None or d < dist:
                best, dist = r, d
        if best is not None:
            bar["bar"] = best["bar"]
    by_link = {(b["dia"], tuple(sorted(b["dims"].items()))): b for b in refs if b["face"] == "L"}
    for zone in plan["zones"]:
        lb = zone["bar"]
        ref = by_link.get((lb["dia"], tuple(sorted(lb["dims"].items()))))
        if ref is not None:
            lb["bar"] = ref["bar"]


# --- columns ------------------------------------------------------------------------------------------------------

def column_positions(n: int, sx: float, sy: float, inset: float, faces, corner: Optional[float] = None) -> list:
    """The main bars' centres in a column section sx × sy (x, y from its centre): `faces` (bars on each face along
    the long side, along the short side, corners included); `inset` from the faces to the face bars' centres,
    `corner` to the corner bars' (in the links' bends)."""
    corner = corner if corner is not None else inset
    bx, by = faces(n, max(sx, sy), min(sx, sy))
    long_x = sx >= sy
    cx_, cy_ = sx / 2 - corner, sy / 2 - corner           # the corner bars
    fx, fy = sx / 2 - inset, sy / 2 - inset               # the face bars
    pts = set()
    n_x, n_y = (bx, by) if long_x else (by, bx)          # bars along the faces parallel to x, to y
    for sgn in (-1, 1):
        for x_ in (-cx_, cx_):
            pts.add((round(x_, 1), round(sgn * cy_, 1)))
    for x in spread(-cx_, cx_, n_x)[1:-1]:
        pts.add((round(x, 1), round(-fy, 1)))
        pts.add((round(x, 1), round(fy, 1)))
    for y in spread(-cy_, cy_, n_y)[1:-1]:
        pts.add((round(-fx, 1), round(y, 1)))
        pts.add((round(fx, 1), round(y, 1)))
    return sorted(pts)


def column_sets(plan: dict, centres: dict, basis, drawing: str, dpc: float, kicker: float, starter_foot: float,
                faces, ties_of) -> list:
    """The bars of one column type (a plan from detailing.column._plan_type) at every column of the type:
    starters on the footing mat, each storey's main bars (cranked inward at the lap above each floor, turned in at
    the top), and the links and ties, as scheduled. `centres`: {grid ref: {level index: (x, y)}}."""
    c = plan["cover"]
    out = []
    segs = plan["segs"]
    for ref in plan["refs"]:
        per = centres.get(ref) or {}
        for i, sg in enumerate(segs):
            k = max(sg["k"], 0)
            if k not in per:
                continue
            cx, cy = per[k]
            sx, sy = sg["sx"], sg["sy"]
            ld, dia = sg["ldia"], sg["dia"]
            pos = column_positions(sg["n"], sx, sy, c + ld + dia / 2, faces, corner_inset(c, ld, dia))
            z0, z1 = sg["yb"] - dpc, sg["yt"] - dpc
            nxt = segs[i + 1] if i + 1 < len(segs) else None
            owner = [f"{k}|col:{ref}"] if sg["kind"] == "storey" else [f"-1|col:{ref}", f"0|col:{ref}"]
            name = f"C{plan['n']}" + (f" {sg.get('name', '')}" if sg["kind"] == "storey" else " starters")
            item = sg.get("starter") if sg["kind"] == "ground" else sg.get("main")
            if item is not None:
                bar = item["bar"]
                for p in pos:
                    out.append(_column_bar(sg, nxt, p, cx, cy, z0, z1, dia, kicker, starter_foot, plan, basis, sx, sy,
                                           c, ref, owner, drawing, bar, name))
            # links, all at once (one loop moved up the column), and ties
            link = sg.get("link")
            if link:
                bar = link["bar"]
                zs = [min(sg["first"] + j * sg["sp"], sg["last"]) - dpc for j in range(sg["count"])]
                zs = sorted(set(round(z, 1) for z in zs))
                w_l, h_l = sx - 2 * c - ld, sy - 2 * c - ld
                loop = link_loop(w_l, h_l, ld)
                pts = [(cx + u, cy + v, zs[0] + aa) for u, v, aa in loop]
                out.append(bar_set("column", k, owner, f"{ref} {bar.member}", drawing, bar,
                                   f"{len(zs)}{bar.kind}{ld}-C{plan['n']}-{bar.mark}-{sg['sp']}", "L", pts,
                                   [(0.0, 0.0, z - zs[0]) for z in zs], kind=bar.kind))
                tie = sg.get("tie")
                if tie:
                    out += _ties(sg, pos, cx, cy, zs, c, ld, tie["bar"], ref, owner, drawing, plan)
    return out


def _column_bar(sg, nxt, p, cx, cy, z0, z1, dia, kicker, foot, plan, basis, sx, sy, c, ref, owner, drawing, bar, name):
    px, py = p
    # the crank: inward by one bar over ten bar diameters, finishing at the floor, so the bars above stand in line
    norm = math.hypot(px, py) or 1.0
    ix, iy = -px / norm * dia, -py / norm * dia
    pts = []
    if sg["kind"] == "ground":
        pad = plan["pad"]
        mat = getattr(pad, "dia", 12)
        zb = z0 - pad.h + basis.cover_foundation + 2 * mat + dia / 2
        ox, oy = (px / norm) * foot, (py / norm) * foot           # the foot outward on the mat
        pts += [(cx + px + ox, cy + py + oy, zb), (cx + px, cy + py, zb)]
        top = z1 + sg["lap"]
    else:
        zb = z0 + kicker
        pts.append((cx + px, cy + py, zb))
        top = z1 + sg["lap"] if not sg["top"] else z1 - 50
    if sg.get("top"):
        # turned in at the top: along the short side, towards the far face
        w = min(sx, sy) - 2 * c
        if sx <= sy:
            d = (-1 if px > 0 else 1) * w
            end = (cx + px + d, cy + py, top)
        else:
            d = (-1 if py > 0 else 1) * w
            end = (cx + px, cy + py + d, top)
        pts += [(cx + px, cy + py, top), end]
    elif nxt is not None:
        pts += [(cx + px, cy + py, z1 - 10 * dia), (cx + px + ix, cy + py + iy, z1), (cx + px + ix, cy + py + iy, top)]
    else:
        pts.append((cx + px, cy + py, top))
    label = f"{sg['n']}{'R' if bar.kind == 'R' else 'T'}{bar.dia}-C{plan['n']}-{bar.mark}"
    return bar_set("column", max(sg["k"], -1), owner, f"{ref} {name}", drawing, bar, label, "M", pts)


def _ties(sg, pos, cx, cy, zs, c, ld, bar, ref, owner, drawing, plan) -> list:
    """Single-leg ties across the section to the middle bars of the faces that need them (cl 3.12.7.2)."""
    out = []
    sx, sy = sg["sx"], sg["sy"]
    xs = sorted({p[0] for p in pos})
    ys = sorted({p[1] for p in pos})
    long_x = sx >= sy
    at = []
    pts = None
    if sg["tx"]:                                         # middle bars of the long faces: ties across the short side
        mids = xs[1:-1] if long_x else ys[1:-1]
        for m in mids:
            for z in zs:
                at.append((m, z))
        if mids:
            if long_x:
                pts = [(cx + mids[0], cy - sy / 2 + c + ld / 2, zs[0]), (cx + mids[0], cy + sy / 2 - c - ld / 2, zs[0])]
            else:
                pts = [(cx - sx / 2 + c + ld / 2, cy + mids[0], zs[0]), (cx + sx / 2 - c - ld / 2, cy + mids[0], zs[0])]
            offs = [((m - mids[0], 0.0, z - zs[0]) if long_x else (0.0, m - mids[0], z - zs[0])) for m, z in at]
            out.append(bar_set("column", max(sg["k"], -1), owner, f"{ref} ties", drawing, bar,
                               f"{len(offs)}{bar.kind}{ld}-C{plan['n']}-{bar.mark} (ties)", "L", pts, offs, kind=bar.kind))
    if sg["ty"]:
        mids = ys[1:-1] if long_x else xs[1:-1]
        if mids:
            if long_x:
                pts = [(cx - sx / 2 + c + ld / 2, cy + mids[0], zs[0]), (cx + sx / 2 - c - ld / 2, cy + mids[0], zs[0])]
            else:
                pts = [(cx + mids[0], cy - sy / 2 + c + ld / 2, zs[0]), (cx + mids[0], cy + sy / 2 - c - ld / 2, zs[0])]
            offs = [((0.0, m - mids[0], z - zs[0]) if long_x else (m - mids[0], 0.0, z - zs[0])) for m in mids for z in zs]
            out.append(bar_set("column", max(sg["k"], -1), owner, f"{ref} ties", drawing, bar,
                               f"{len(offs)}{bar.kind}{ld}-C{plan['n']}-{bar.mark} (ties)", "L", pts, offs, kind=bar.kind))
    return out


# --- slabs --------------------------------------------------------------------------------------------------------

def slab_sets(k: int, z_top: float, sets: list, panels: list, drawing: str, c: float, fcu: float, lap_of) -> list:
    """A floor's slab bars (detailing.slab bar sets, their marks given), each set at its layer: B1 on the bottom
    cover, B2 on B1, T1 under the top cover, T2 under T1; bent ends up and back along the top; runs longer than the
    stock bar in lapped lengths."""
    by_id = {p.id: p for p in panels}
    t1 = max((st.dia for st in sets if st.face == "T" and st.layer.startswith("T1")), default=10)
    out = []
    for st in sets:
        if st.bar is None:
            continue
        ids = [x for x in st.panel.replace("/", "–").split("–") if x in by_id] or [p.id for p in panels[:1]]
        ps = [by_id[x] for x in ids if x in by_id]
        h = min(p.h for p in ps) if ps else 150
        dia = st.dia
        zb = z_top - h
        if st.face == "B":
            other = "y" if st.dir == "x" else "x"
            d_b1 = ps[0].bottom[other][0] if ps and st.layer == "B2" else 0
            z = zb + c + d_b1 + dia / 2
        else:
            z = z_top - c - dia / 2 - (t1 if st.layer == "T2" else 0)
        # a bottom bar's return runs in the top layer of its own direction: B1's in T1, B2's in T2 (under T1)
        z_ret = z_top - c - dia / 2 - (t1 if st.layer == "B2" else 0)

        def P(along, across, zz):
            return (along, across, zz) if st.dir == "x" else (across, along, zz)
        across0 = st.lo
        legs = {e: (leg, ret) for e, leg, ret in (st.legs or ())}
        pieces = _pieces(st.a, st.b, st.laps)
        positions = [st.lo + i * st.s for i in range(st.count)]
        owners = [f"{k}|slab:{x}" for x in ids]
        for n_p, (pa, pb) in enumerate(pieces):
            shift = (n_p % 2) * dia * 1.05                 # lapped lengths side by side
            pts = []
            if "a" in legs and n_p == 0:
                _leg, ret = legs["a"]
                pts += [P(pa + ret, across0 + shift, z_ret), P(pa, across0 + shift, z_ret)]
            pts += [P(pa, across0 + shift, z), P(pb, across0 + shift, z)]
            if "b" in legs and n_p == len(pieces) - 1:
                _leg, ret = legs["b"]
                pts += [P(pb, across0 + shift, z_ret), P(pb - ret, across0 + shift, z_ret)]
            at = [P(0.0, q - across0, 0.0) for q in positions]
            label = f"{st.count}Y{dia}-{st.bar.mark}-{st.s}-({st.layer})"
            out.append(bar_set("slab", k, owners, st.bar.member, drawing, st.bar, label, st.layer, pts, at))
    return out


def _pieces(a: float, b: float, laps) -> list:
    """The lengths a run is made of, from its laps [(start, end), ...]."""
    if not laps:
        return [(a, b)]
    out, at = [], a
    for l0, l1 in laps:
        out.append((at, l1))
        at = l0
    out.append((at, b))
    return out


# --- staircases ---------------------------------------------------------------------------------------------------

def stair_frame(box, axis: str, sign: int, start: float, lo: float):
    """A flight's frame in the plan: (origin xy, along unit, across unit) from the stair's own (u, v) (u along the
    zone's long side), as the 3D model sets the flight out."""
    x0, y0, x1, y1 = box
    along_x = (x1 - x0) >= (y1 - y0)

    def world(u, v):
        return (x0 + u, y0 + v) if along_x else (x0 + v, y0 + u)

    def unit(ax):
        return ((1, 0) if along_x else (0, 1)) if ax == "u" else ((0, 1) if along_x else (1, 0))
    a = unit(axis)
    c = unit("v" if axis == "u" else "u")
    u0, v0 = (start, lo) if axis == "u" else (lo, start)
    return world(u0, v0), (a[0] * sign, a[1] * sign), c, world


def stair_sets(st, geoms, lands, zones_z: list, drawing: str, n_type: int, c: float) -> list:
    """A stair type's bars (detailing.stair._flight_geom sections, their marks given) in every zone of the type:
    each bar of a section swept across the flight at its spacing, each distribution bar across the flight at its
    place in the section. `zones_z`: the lower floor's level (mm) of each zone, in order."""
    out = []
    for z_i, (level_name, box, where) in enumerate(st.zones):
        z0 = zones_z[z_i] if z_i < len(zones_z) else 0.0
        owner = [f"stair|{st.name}|{z_i}"]
        for g in geoms:
            f = g["f"]
            (ox, oy), al, ac, _world = stair_frame(box, f.axis, f.sign, f.start, f.lo)
            zf = z0 + f.level

            def W(s, w, z):
                return (ox + al[0] * s + ac[0] * w, oy + al[1] * s + ac[1] * w, zf + z)
            width = f.hi - f.lo
            for b in g["bars"]:
                bar = b["bar"]
                n = b["n"]
                ws = [c + bar.dia / 2 + i * b["sp"] for i in range(n)]
                ws = [w for w in ws if w <= width - c] or [width / 2]
                pts = [W(s, ws[0], z) for s, z in b["pts"]]
                at = [(ac[0] * (w - ws[0]), ac[1] * (w - ws[0]), 0.0) for w in ws]
                label = f"{len(ws)}-T{bar.dia}{bar.mark}-{b['sp']}crs. ({b['layer']})"
                out.append(bar_set("stair", -2, owner, f"{st.name} {bar.member}", drawing, bar, label, b["layer"], pts, at))
            for d in g["dots"]:
                bar = d["bar"]
                if not d["pts"]:
                    continue
                s0, z_0 = d["pts"][0]
                pts = [W(s0, c, z_0), W(s0, width - c, z_0)]
                at = [(al[0] * (s - s0), al[1] * (s - s0), z - z_0) for s, z in d["pts"]]
                label = f"{len(at)}-T{bar.dia}{bar.mark}-{d['sp']}crs. ({d['layer']})"
                out.append(bar_set("stair", -2, owner, f"{st.name} {bar.member}", drawing, bar, label, d["layer"], pts, at))
    return out


# --- foundations --------------------------------------------------------------------------------------------------

def find_bar(reg, member: str, dia: float, shape: str, dims: dict, kind: str = "Y"):
    """The bar the schedule gave a mark to, from what was scheduled (detailing.rules.Register)."""
    dims = {k: int(round(v)) for k, v in dims.items() if v}
    key = (member, kind, int(dia), shape, tuple(sorted(dims.items())))
    return reg._seen.get(key)


def u_bars(x0, y0, x1, y1, z_bot, z_top, dia, n, way: str, c: float, lift: float = 0.0, inside: float = 0.0) -> tuple:
    """A mat of U-bars (shape 21) in a footing: bars running `way` ("x" or "y"), n of them spread across the other way,
    legs up the sides to the top cover; `inside`: the outermost bars kept that far in, inside the other way's legs.
    (path, offsets)."""
    zb = z_bot + c + dia / 2 + lift
    zt = z_top - c
    e = c + dia / 2
    e_in = e + inside
    if way == "x":
        ys = spread(y0 + e_in, y1 - e_in, n)
        pts = [(x0 + e, ys[0], zt), (x0 + e, ys[0], zb), (x1 - e, ys[0], zb), (x1 - e, ys[0], zt)]
        at = [(0.0, y - ys[0], 0.0) for y in ys]
    else:
        xs = spread(x0 + e_in, x1 - e_in, n)
        pts = [(xs[0], y0 + e, zt), (xs[0], y0 + e, zb), (xs[0], y1 - e, zb), (xs[0], y1 - e, zt)]
        at = [(x - xs[0], 0.0, 0.0) for x in xs]
    return pts, at


def foundation_sets(fd, reg, basis, drawing: str) -> list:
    """The foundation's bars as the foundation drawing schedules them: each pad's and combined footing's U-bar mats,
    the reinforced strips, the strap and ground beams, the raft's mats and thickenings, the pile caps' mats."""
    from .rules import anchorage, lapped_lengths, up25
    c = basis.cover_foundation
    top = -basis.foundation_depth * 1000.0
    out = []
    for p in fd.pads:
        if p.kind != "pad" or not p.n:
            continue
        Lx, Ly, h, dia = p.B, p.Ly or p.B, p.h, p.dia
        x0, y0 = p.cx - Lx / 2, p.cy - Ly / 2
        leg = h - 2 * c
        owner = [f"fdn|{p.ref}"]
        for way, n, L in (("x", p.n, Lx), ("y", p.n_y or p.n, Ly)):
            bar = find_bar(reg, p.type, dia, "21", {"A": leg, "B": L - 2 * c, "C": leg})
            if bar is None:
                continue
            pts, at = u_bars(x0, y0, x0 + Lx, y0 + Ly, top - h, top, dia, n, way, c, lift=dia if way == "y" else 0.0,
                             inside=radius(dia))
            out.append(bar_set("foundation", -1, owner, f"{p.type} under {p.ref}", drawing, bar,
                               f"{n}Y{dia}-{bar.mark}-{p.spacing}B", "B", pts, at))
    for cf in fd.combined:
        h = cf.h
        leg = h - 2 * c
        db, sb = cf.bottom
        dtr, st = cf.trans
        (dx_, sx_), (dy_, sy_) = ((db, sb), (dtr, st)) if cf.axis == "x" else ((dtr, st), (db, sb))
        nx = int(math.ceil((cf.Ly - 2 * c) / sx_ - 1e-9)) + 1
        ny = int(math.ceil((cf.Lx - 2 * c) / sy_ - 1e-9)) + 1
        owner = [f"fdn|{cf.name}"]
        for way, dia, n, s, L in (("x", dx_, nx, sx_, cf.Lx), ("y", dy_, ny, sy_, cf.Ly)):
            bar = find_bar(reg, cf.name, dia, "21", {"A": leg, "B": L - 2 * c, "C": leg})
            if bar is None:
                continue
            pts, at = u_bars(cf.x0, cf.y0, cf.x1, cf.y1, top - h, top, dia, n, way, c,
                             lift=dx_ if way == "y" else 0.0, inside=radius(dy_ if way == "x" else dx_))
            out.append(bar_set("foundation", -1, owner, cf.name, drawing, bar, f"{n}Y{dia}-{bar.mark}-{s}B", "B", pts, at))
        if cf.top:
            dt, stp = cf.top
            L, W = (cf.Lx, cf.Ly) if cf.axis == "x" else (cf.Ly, cf.Lx)
            nt = int(math.ceil((W - 2 * c) / stp - 1e-9)) + 1
            bar = find_bar(reg, cf.name + " T", dt, "00", {"A": up25(L - 2 * c)})
            if bar is not None:
                z = top - c - dt / 2
                e = c + dt / 2
                if cf.axis == "x":
                    ys = spread(cf.y0 + e, cf.y1 - e, nt)
                    pts, at = [(cf.x0 + c, ys[0], z), (cf.x1 - c, ys[0], z)], [(0.0, y - ys[0], 0.0) for y in ys]
                else:
                    xs = spread(cf.x0 + e, cf.x1 - e, nt)
                    pts, at = [(xs[0], cf.y0 + c, z), (xs[0], cf.y1 - c, z)], [(x - xs[0], 0.0, 0.0) for x in xs]
                out.append(bar_set("foundation", -1, owner, cf.name, drawing, bar, f"{nt}Y{dt}-{bar.mark}-{stp}T", "T",
                                   pts, at))
    found = top - 300.0
    for s in fd.strips:
        if not s.trans:
            continue
        dtr, stp = s.trans
        nl, dl = s.long
        B, h = s.B, s.h
        (ax, ay), (bx, by) = s.a, s.b
        L = s.length
        u = ((bx - ax) / L, (by - ay) / L) if L else (1.0, 0.0)
        v = (-u[1], u[0])
        bt = find_bar(reg, f"{s.type} strips", dtr, "21", {"A": h - 2 * c, "B": B - 2 * c, "C": h - 2 * c})
        owner = [f"fdn|{s.name}"]
        if bt is not None:
            e = c + dtr / 2
            zb, zt = found + c + dtr / 2, found + h - c
            n = int(L // stp) + 1
            p0 = (ax + u[0] * e, ay + u[1] * e)

            def Q(w, z):
                return (p0[0] + v[0] * w, p0[1] + v[1] * w, z)
            pts = [Q(-B / 2 + e, zt), Q(-B / 2 + e, zb), Q(B / 2 - e, zb), Q(B / 2 - e, zt)]
            at = [(u[0] * d, u[1] * d, 0.0) for d in spread(0.0, L - 2 * e, n)]
            out.append(bar_set("foundation", -1, owner, f"{s.type} strip", drawing, bt, f"{n}Y{dtr}-{bt.mark}-{stp}B", "B",
                               pts, at))
        zl = found + c + dtr + dl / 2
        ws = spread(-B / 2 + c + dl, B / 2 - c - dl, nl)
        for a_, b_ in lapped_lengths(0.0, L - 2 * c, dl, basis.fcu):
            bl = find_bar(reg, f"{s.type} strips along", dl, "00", {"A": up25(b_ - a_)})
            if bl is None:
                continue
            pa = (ax + u[0] * (c + a_), ay + u[1] * (c + a_))
            pts = [(pa[0] + v[0] * ws[0], pa[1] + v[1] * ws[0], zl),
                   (pa[0] + v[0] * ws[0] + u[0] * (b_ - a_), pa[1] + v[1] * ws[0] + u[1] * (b_ - a_), zl)]
            at = [(v[0] * (w - ws[0]), v[1] * (w - ws[0]), 0.0) for w in ws]
            out.append(bar_set("foundation", -1, owner, f"{s.type} strip", drawing, bl, f"{nl}Y{dl}-{bl.mark}", "B", pts, at))
    for gb in fd.beams:
        b, h = gb.width, gb.h
        (nt, dt), (nb, db_) = gb.top, gb.bottom
        dl, sl = gb.links
        beams_of_type = [x for x in fd.beams if x.type == gb.type]
        run = max(x.length for x in beams_of_type)
        an = anchorage(max(dt, db_), basis.fcu)
        L = gb.length
        u = ((gb.b[0] - gb.a[0]) / L, (gb.b[1] - gb.a[1]) / L) if L else (1.0, 0.0)
        v = (-u[1], u[0])
        owner = [f"fdn|{gb.name}"]
        length = up25(min(run + 2 * an, 11500))
        for face, n, dia, member in (("T", nt, dt, f"{gb.type} top"), ("B", nb, db_, f"{gb.type} bottom")):
            bar = find_bar(reg, member, dia, "00", {"A": length})
            if bar is None:
                continue
            z = top - c - dl - dia / 2 if face == "T" else top - h + c + dl + dia / 2
            ws = spread(-(b / 2 - c - dl - dia / 2), b / 2 - c - dl - dia / 2, n)
            sa = -(length - L) / 2                       # centred on the beam: past each column by the anchorage
            pa = (gb.a[0] + u[0] * sa + v[0] * ws[0], gb.a[1] + u[1] * sa + v[1] * ws[0])
            pts = [(pa[0], pa[1], z), (pa[0] + u[0] * length, pa[1] + u[1] * length, z)]
            at = [(v[0] * (w - ws[0]), v[1] * (w - ws[0]), 0.0) for w in ws]
            out.append(bar_set("foundation", -1, owner, f"{gb.type} {gb.name}", drawing, bar, f"{n}Y{dia}-{bar.mark}-{face}",
                               face, pts, at))
        bl = find_bar(reg, f"{gb.type} links", dl, "51", {"A": b - 2 * c, "B": h - 2 * c}, kind=link_kind())
        if bl is not None:
            loop = link_loop(b - 2 * c - dl, h - 2 * c - dl, dl)
            zc = top - h / 2
            ss = [x for x in spread(50.0, L - 50.0, int(L // sl) + 1)]
            p0 = (gb.a[0] + u[0] * ss[0], gb.a[1] + u[1] * ss[0])
            pts = [(p0[0] + v[0] * w + u[0] * aa, p0[1] + v[1] * w + u[1] * aa, zc + z) for w, z, aa in loop]
            at = [(u[0] * (s - ss[0]), u[1] * (s - ss[0]), 0.0) for s in ss]
            out.append(bar_set("foundation", -1, owner, f"{gb.type} {gb.name} links", drawing, bl,
                               f"{len(ss)}{bl.kind}{dl}-{bl.mark}-{sl}", "L", pts, at, kind=bl.kind))
    if fd.raft is not None:
        r = fd.raft
        Lx, Ly = r.x1 - r.x0, r.y1 - r.y0
        owner = ["fdn|RAFT"]
        for layer, (dia, sp) in (("B", r.bottom), ("T", r.top)):
            for n_way, (way, span, across) in enumerate((("x", Lx, Ly), ("y", Ly, Lx))):
                lines = int(math.ceil((across - 2 * c) / sp - 1e-9)) + 1
                if layer == "B":
                    z = top - r.h + c + dia / 2 + n_way * dia
                else:
                    z = top - c - dia / 2 - n_way * dia
                for n_p, (a_, b_) in enumerate(lapped_lengths(0.0, span - 2 * c, dia, basis.fcu)):
                    bar = find_bar(reg, f"raft {layer} along {way}", dia, "00", {"A": up25(b_ - a_)})
                    if bar is None:
                        continue
                    shift = (n_p % 2) * dia * 1.05
                    pos = spread(c + dia / 2, across - c - dia / 2, lines)
                    if way == "x":
                        pts = [(r.x0 + c + a_, r.y0 + pos[0] + shift, z), (r.x0 + c + b_, r.y0 + pos[0] + shift, z)]
                        at = [(0.0, q - pos[0], 0.0) for q in pos]
                    else:
                        pts = [(r.x0 + pos[0] + shift, r.y0 + c + a_, z), (r.x0 + pos[0] + shift, r.y0 + c + b_, z)]
                        at = [(q - pos[0], 0.0, 0.0) for q in pos]
                    out.append(bar_set("foundation", -1, owner, f"raft {layer} {way}", drawing, bar,
                                       f"{lines}Y{dia}-{bar.mark}-{sp}{layer}", layer, pts, at))
        if r.drop and r.drop_bars:
            dd, sd = r.drop_bars
            nd = int((r.drop - 2 * c) // sd) + 1
            bar = find_bar(reg, "raft thickenings", dd, "00", {"A": up25(r.drop - 2 * c)})
            if bar is not None:
                zd = top - (r.drop_h or r.h) + c + dd / 2
                for p in fd.pads:
                    x0, y0 = p.x - r.drop / 2, p.y - r.drop / 2
                    pos = spread(c + dd / 2, r.drop - c - dd / 2, nd)
                    for way in ("x", "y"):
                        if way == "x":
                            pts = [(x0 + c, y0 + pos[0], zd), (x0 + r.drop - c, y0 + pos[0], zd)]
                            at = [(0.0, q - pos[0], 0.0) for q in pos]
                        else:
                            pts = [(x0 + pos[0], y0 + c, zd + dd), (x0 + pos[0], y0 + r.drop - c, zd + dd)]
                            at = [(q - pos[0], 0.0, 0.0) for q in pos]
                        out.append(bar_set("foundation", -1, owner + [f"fdn|{p.ref}"], f"raft thickening {p.ref}", drawing,
                                           bar, f"{nd}Y{dd}-{bar.mark}-{sd}B", "B", pts, at))
    for cp in fd.caps:
        L, W = cp.x1 - cp.x0, cp.y1 - cp.y0
        dia, s = cp.bars
        nx = int(math.ceil((W - 2 * c) / s - 1e-9)) + 1
        ny = int(math.ceil((L - 2 * c) / s - 1e-9)) + 1
        leg = cp.h - 2 * c
        owner = [f"fdn|{cp.name}"]
        for way, n, span in (("x", nx, L), ("y", ny, W)):
            bar = find_bar(reg, cp.type, dia, "21", {"A": leg, "B": span - 2 * c, "C": leg})
            if bar is None:
                continue
            # the bottom mat sits on the piles' heads, 75 mm into the cap
            pts, at = u_bars(cp.x0, cp.y0, cp.x1, cp.y1, top - cp.h + 75, top, dia, n, way, c,
                             lift=dia if way == "y" else 0.0, inside=radius(dia))
            out.append(bar_set("foundation", -1, owner, cp.name, drawing, bar, f"{n}Y{dia}-{bar.mark}-{s}B", "B", pts, at))
    return out


# --- clashes ------------------------------------------------------------------------------------------------------

SEG = 30.0                  # bars are cut into lengths no longer than this to look for clashes, mm
CELL = 60.0                 # the search grid: anything within 60 mm of a length is in its cell or a neighbour's
OVERLAP = 0.75              # bars clash when their centre lines are closer than this share of the sum of their radii


def _segments(sets: list):
    """Every bar of every set cut into short straight lengths: (A, B, radius, bar number, set index) as arrays."""
    import numpy as np
    A, B, R, BAR, SET = [], [], [], [], []
    bar_no = 0
    for si, s in enumerate(sets):
        path = np.asarray(s["path"], dtype=float)
        if len(path) < 2:
            continue
        a, b = path[:-1], path[1:]
        ln = np.linalg.norm(b - a, axis=1)
        k = np.maximum(1, np.ceil(ln / SEG)).astype(int)
        t0 = np.concatenate([np.arange(n) / n for n in k])
        t1 = np.concatenate([np.arange(1, n + 1) / n for n in k])
        rep_a, rep_b = np.repeat(a, k, axis=0), np.repeat(b, k, axis=0)
        pa = rep_a + (rep_b - rep_a) * t0[:, None]
        pb = rep_a + (rep_b - rep_a) * t1[:, None]
        for off in s["at"]:
            o = np.asarray(off, dtype=float)
            A.append(pa + o)
            B.append(pb + o)
            R.append(np.full(len(pa), s["dia"] / 2.0))
            BAR.append(np.full(len(pa), bar_no))
            SET.append(np.full(len(pa), si))
            bar_no += 1
    if not A:
        return None
    return (np.concatenate(A), np.concatenate(B), np.concatenate(R), np.concatenate(BAR), np.concatenate(SET))


def _seg_dist(p1, q1, p2, q2):
    """Closest distance between segments p1q1 and p2q2 (arrays of them), and the midpoint of the closest points."""
    import numpy as np
    d1, d2, r = q1 - p1, q2 - p2, p1 - p2
    a = (d1 * d1).sum(1)
    e = (d2 * d2).sum(1)
    f = (d2 * r).sum(1)
    c = (d1 * r).sum(1)
    b = (d1 * d2).sum(1)
    den = a * e - b * b
    with np.errstate(divide="ignore", invalid="ignore"):
        s = np.where(den > 1e-9, np.clip((b * f - c * e) / den, 0, 1), 0.0)
        t = np.where(e > 1e-9, (b * s + f) / e, 0.0)
        t_c = np.clip(t, 0, 1)
        s = np.where(t != t_c, np.where(a > 1e-9, np.clip((b * t_c - c) / a, 0, 1), 0.0), s)
    t = t_c
    c1 = p1 + d1 * s[:, None]
    c2 = p2 + d2 * t[:, None]
    return np.linalg.norm(c1 - c2, axis=1), (c1 + c2) / 2


def clashes(sets: list, limit_each: int = 25) -> list:
    """Where bars of the drawings occupy the same space: two bars whose centre lines come closer than three quarters
    of the sum of their radii. Bars that only touch as they are meant to (a link round its main bars, lapped lengths
    side by side, the layers of a mat, a cranked lap) are not clashes. Grouped by what meets what, with the number of
    places and where the first of them are: [{"what", "count", "a": set index, "b": set index, "at": [[x, y, z], ...]}]."""
    import numpy as np
    seg = _segments(sets)
    if seg is None:
        return []
    A, B, R, BAR, SET = seg
    mid = (A + B) / 2
    cell = np.floor(mid / CELL).astype(np.int64)
    K, O = np.int64(1 << 16), np.int64(1 << 15)

    def key(cx, cy, cz):
        return ((cx + O) * K + (cy + O)) * K + (cz + O)
    keys = key(cell[:, 0], cell[:, 1], cell[:, 2])
    order = np.argsort(keys, kind="stable")
    ks = keys[order]
    I, J = [], []
    n = len(keys)
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for dz in (-1, 0, 1):
                if (dx, dy, dz) < (0, 0, 0):
                    continue                                 # each neighbouring pair of cells once
                q = key(cell[:, 0] + dx, cell[:, 1] + dy, cell[:, 2] + dz)
                lo = np.searchsorted(ks, q, "left")
                hi = np.searchsorted(ks, q, "right")
                cnt = hi - lo
                tot = int(cnt.sum())
                if not tot:
                    continue
                ii = np.repeat(np.arange(n), cnt)
                start = np.repeat(lo - (np.cumsum(cnt) - cnt), cnt)
                jj = order[start + np.arange(tot)]
                keep = BAR[ii] != BAR[jj]
                if (dx, dy, dz) == (0, 0, 0):
                    keep &= ii < jj
                I.append(ii[keep])
                J.append(jj[keep])
    if not I:
        return []
    I, J = np.concatenate(I), np.concatenate(J)
    if not len(I):
        return []
    d, where = _seg_dist(A[I], B[I], A[J], B[J])
    hit = d < OVERLAP * (R[I] + R[J])
    # lapped bars (parallel, of one kind) are laid side by side by the fixer: a lap, not a clash
    u = B - A
    u /= np.maximum(np.linalg.norm(u, axis=1), 1e-9)[:, None]
    parallel = np.abs((u[I] * u[J]).sum(1)) > 0.985
    kind = np.array([hash((s_["el"], s_["dia"], s_["kind"])) for s_ in sets], dtype=np.int64)
    hit &= ~(parallel & (kind[SET[I]] == kind[SET[J]]))
    I, J, where = I[hit], J[hit], where[hit]
    groups: dict = {}
    seen_pairs = set()
    for i, j, w in zip(I.tolist(), J.tolist(), where.tolist()):
        bi, bj = int(BAR[i]), int(BAR[j])
        pair = (min(bi, bj), max(bi, bj))
        if pair in seen_pairs:
            continue                                          # one place per pair of bars
        seen_pairs.add(pair)
        si, sj = int(SET[i]), int(SET[j])
        a, b = sets[si], sets[sj]
        ka = (a["el"], a["layer"], a["shape"])
        kb = (b["el"], b["layer"], b["shape"])
        if kb < ka:
            si, sj, ka, kb = sj, si, kb, ka
        g = groups.setdefault((ka, kb), {"a": si, "b": sj, "count": 0, "at": []})
        g["count"] += 1
        if len(g["at"]) < limit_each:
            g["at"].append([round(v, 1) for v in w])
    merged: dict = {}
    for g in groups.values():                             # one entry per kind of meeting, whatever the shapes
        a, b = sets[g["a"]], sets[g["b"]]
        what = f"{_describe(a)} meet {_describe(b)}"
        m = merged.setdefault(what, {"what": what, "a": g["a"], "b": g["b"], "count": 0, "at": []})
        m["count"] += g["count"]
        m["at"] += g["at"][: max(limit_each - len(m["at"]), 0)]
    return sorted(merged.values(), key=lambda m: -m["count"])


_LAYER_WORDS = {"B": "bottom bars", "B1": "bottom bars (B1)", "B2": "bottom bars (B2)", "T": "top bars", "T1": "top bars (T1)",
                "T2": "top bars (T2)", "L": "links", "M": "main bars", "T1&T2": "top bars"}


def _describe(s: dict) -> str:
    el = {"beam": "Beam", "column": "Column", "slab": "Slab", "stair": "Stair", "foundation": "Foundation"}[s["el"]]
    what = _LAYER_WORDS.get(s["layer"], s["layer"])
    if s["el"] == "column" and s["layer"] == "L" and "ties" in s["label"]:
        what = "ties"
    return f"{el} {what}"
