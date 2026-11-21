"""Oracle Studio — Eurocode 2 Staircase Design (EN 1992-1-1:2004 with the UK National Annex)

Purpose:
    Every staircase of a Eurocode 2 project designed in the scheme the engineer chose, as Studio designs a BS 8110
    stair and on the same model (oracle.studio.detailing.stair: the flights read from the plan, their landings,
    winders and supports, one waist for the stair from 150 mm), so the staircase drawing, the 3D model and the
    Design step take it as they are. The Eurocode parts: the ultimate load 1.35gk + 1.5qk (winders formed on a
    landing included); bending by the rectangular stress block (K ≤ 0.167) with the minimum steel of cl 9.3.1.1
    and the office's 0.13% bh; span/effective depth by expressions 7.16 with K = 1.0 for a flight simply supported
    and 0.4 for a cantilever (Table 7.4N), and the As,prov/As,req modification (more steel tried before a thicker
    waist); shear without links, VRd,c (cl 6.2.2); a flight spanning across its width on an effective span of the
    clear width plus min(h/2, t/2) at each support (cl 5.3.2.2).

Role in Oracle:
    Called by oracle.studio.detailing.stair.design for a Eurocode 2 project; BS 8110 projects never reach it.

Dependencies:
    oracle.studio.ec2, detailing.stair (the stair model and its scheme logic), detailing.slab (the distribution mats).

Consumers:
    oracle.studio.detailing.stair.

Status:
    Oracle Studio (design codes, Eurocode 2 phase 4: staircases).

Migration/Notes:
    Clause, table and expression numbers are written from knowledge of EN 1992-1-1:2004 and its UK NA, to be
    checked against the office's copies. BS 8110's 15% increase of a flight's span/depth ratio (cl 3.10.2.2) has no
    Eurocode counterpart and is not applied. The imposed load on stairs is the value Studio uses for BS 8110
    (3.0 kN/m²); the engineer confirms it against EN 1991-1-1 and its UK NA for the building's category.
"""

from __future__ import annotations

import math

from . import ec2
from .bs8110 import area

GAMMA_G, GAMMA_Q = 1.35, 1.5


def _m(basis) -> ec2.Materials:
    return ec2.Materials(basis.fck, basis.fyk, basis.fywk, basis.cover_beam, basis.cover_column, basis.cover_slab)


def _loads(st, basis, w: float) -> dict:
    from .detailing.stair import STAIR_IMPOSED
    th = st.theta
    gk_f = basis.concrete_density * (w / math.cos(th) + st.R / 2) / 1000.0 + basis.finishes
    gk_l = basis.concrete_density * w / 1000.0 + basis.finishes
    qk = STAIR_IMPOSED
    return {"gk_flight": gk_f, "gk_landing": gk_l, "qk": qk, "n_flight": GAMMA_G * gk_f + GAMMA_Q * qk,
            "n_landing": GAMMA_G * gk_l + GAMMA_Q * qk}


def _end_part(e, nl: float, st, basis) -> tuple:
    from .detailing.stair import BEAM, LANDING_SPAN_MAX, WALL
    if e.kind != "landing":
        return BEAM[0] / 2, nl
    steps = basis.concrete_density * (e.steps * st.R / 2) / 1000.0 * GAMMA_G if e.steps else 0.0
    if e.support == "landing":
        return min(e.length / 2, LANDING_SPAN_MAX), (nl + steps) * e.share
    half = (WALL if e.support == "wall" else BEAM[0]) / 2
    return max(e.length - half, 0.0), (nl + steps) * e.share


def _distribution(mesh: tuple, d: float, w: float) -> tuple:
    """Distribution bars: at least 20% of the main steel (cl 9.3.1.1(2)) and the office's 0.13% bh."""
    from .detailing.slab import choose_mesh
    return choose_mesh(0.2 * mesh[2], d - mesh[0], w)


def _need(as_req: float, w: float, d: float, m) -> float:
    """The steel a waist needs: as required, at least Eurocode 2's minimum (cl 9.3.1.1) and the office's 0.13% bh."""
    return max(as_req, ec2.as_min_beam(1000.0, d, m), 0.0013 * 1000.0 * w)


def _reinforce(M: float, w: float, c: float, m, calc: list, label: str) -> tuple:
    from .detailing.stair import main_mesh
    d = w - c - 12 / 2
    f = ec2.flexure(M, 1000.0, d, m)
    mesh = main_mesh(_need(f["As"], w, d, m), w)
    if mesh[0] != 12:
        d = w - c - mesh[0] / 2
        f = ec2.flexure(M, 1000.0, d, m)
        mesh = main_mesh(_need(f["As"], w, d, m), w)
    calc.append(f"{label}d = {d:.0f} mm, K = M/(b d² fck) = {f['K']:.3f}, As,req = M/(fyd z) = {f['As']:.0f} mm²/m "
                f"-> Y{mesh[0]} at {mesh[1]} ({mesh[2]:.0f} mm²/m)")
    return mesh, d, f


def _deflect(span: float, d: float, as_req: float, mesh: tuple, K: float, w: float, c: float, m, calc: list,
             label: str) -> tuple:
    """l/d against expression 7.16 × As,prov/As,req (≤ 1.5); more steel (up to 1.5 × the need) before a thicker
    waist. Returns (mesh, d, actual, allowed, basic)."""
    from .detailing.stair import MAIN_BARS, MAIN_SPACINGS
    need = _need(as_req, w, d, m)
    basic = ec2.deflection_limit(need / (1000.0 * d), m.fck, K)

    def allowed_for(prov):
        return basic * min(prov / need, 1.5)
    actual, allowed = span / d, allowed_for(mesh[2])
    if actual > allowed:
        for dd, sp in sorted(((a, b) for a in MAIN_BARS for b in MAIN_SPACINGS), key=lambda t: 1000.0 * area(t[0]) / t[1]):
            prov = 1000.0 * area(dd) / sp
            d_try = w - c - dd / 2
            if prov <= mesh[2] or prov > 1.5 * need:
                continue
            if span / d_try <= allowed_for(prov):
                mesh, d = (dd, sp, prov), d_try
                actual, allowed = span / d_try, allowed_for(prov)
                calc.append(f"{label}Main bars increased to Y{dd} at {sp} to lower the service stress for deflection")
                break
    return mesh, d, actual, allowed, basic


def _design_along(st, f, basis, w: int, ld: dict) -> list:
    from .detailing.stair import _span_effects, main_mesh
    m = _m(basis)
    c = basis.cover_slab
    calc = []
    lab = f"Flight {f.n}: " if len(st.flights) > 1 else ""
    nf, nl = ld["n_flight"], ld["n_landing"]
    foot_len, foot_w = _end_part(f.foot, nl, st, basis)
    head_len, head_w = _end_part(f.head, nl, st, basis)
    f.parts = [(foot_len, "landing", foot_w), (f.run, "flight", nf), (head_len, "landing", head_w)]
    f.L = sum(p[0] for p in f.parts)
    f.M, f.V = _span_effects([(p[0], p[2]) for p in f.parts])

    def end_text(e, ln):
        if e.kind != "landing":
            return f"{ln:.0f} to the {'ground slab' if e.kind == 'ground' else 'floor beam'}"
        how = ("into the landing spanning across (½ landing, ≤ 1 m)" if e.support == "landing"
               else f"over the landing to the {'blockwall' if e.support == 'wall' else 'beam'} under its far edge")
        extra = []
        if e.share < 1:
            extra.append("½ its load: shared with the flight at right angles")
        if e.steps:
            extra.append(f"{e.steps} winders formed on it")
        return f"{ln:.0f} {how}" + (f" ({'; '.join(extra)})" if extra else "")
    calc.append(f"{lab}span L = {f.L:.0f} mm: {end_text(f.foot, foot_len)}; run {f.run:.0f}; {end_text(f.head, head_len)}. "
                f"Simply supported: M = {f.M:.1f} kNm/m, V = {f.V:.1f} kN/m")
    mesh, d, fl = _reinforce(f.M, w, c, m, calc, lab)
    as_req = fl["As"]
    mesh, d, actual, allowed, basic = _deflect(f.L, d, as_req, mesh, 1.0, w, c, m, calc, lab)
    f.deflection = (round(actual, 1), round(allowed, 1))
    calc.append(f"{lab}deflection: K = 1.0 (simply supported, Table 7.4N), basic l/d = {basic:.1f} (expression 7.16) "
                f"× As,prov/As,req: L/d = {actual:.1f} against {allowed:.1f}")
    vrdc = ec2.vrd_c(mesh[2], 1000.0, d, m)[0]
    f.shear = (round(f.V, 1), round(vrdc, 1))
    calc.append(f"{lab}shear: VEd = {f.V:.1f} against VRd,c = {vrdc:.1f} kN/m (cl 6.2.2)")
    f.main = mesh
    f.top = main_mesh(0.5 * mesh[2], w)
    f.dist = _distribution(mesh, d, w)
    calc.append(f"{lab}top bars at the supports, half the main steel: Y{f.top[0]} at {f.top[1]}; "
                f"distribution Y{f.dist[0]} at {f.dist[1]} (at least 20% of the main steel, cl 9.3.1.1)")
    f.ok = fl["K"] <= ec2.K_LIMIT and actual <= allowed and f.V <= vrdc and mesh[2] + 1e-6 >= _need(as_req, w, d, m)
    return calc


def _design_across(st, f, basis, w: int, ld: dict, cantilever: bool) -> list:
    from .detailing.stair import WALL, main_mesh
    m = _m(basis)
    c = basis.cover_slab
    calc = []
    lab = f"Flight {f.n}: "
    n = ld["n_flight"]
    a = min(w / 2, WALL / 2)                                  # cl 5.3.2.2: min(h/2, t/2) at each support
    f.L = f.width + (a if cantilever else 2 * a)
    span = f.L / 1000.0
    f.M = n * span ** 2 / (2 if cantilever else 8)
    f.V = n * span * (1 if cantilever else 0.5)
    f.parts = [(f.L, "flight", n)]
    calc.append(f"{lab}spans across {'as a cantilever from the wall' if cantilever else 'between walls'}: "
                f"leff = clear width + {'' if cantilever else '2 × '}min(h/2, t/2) = {f.L:.0f} mm (cl 5.3.2.2), "
                f"n = {n:.2f} kN/m² -> M = {f.M:.1f} kNm/m, V = {f.V:.1f} kN/m")
    mesh, d, fl = _reinforce(f.M, w, c, m, calc, lab)
    as_req = fl["As"]
    K = 0.4 if cantilever else 1.0
    mesh, d, actual, allowed, basic = _deflect(f.L, d, as_req, mesh, K, w, c, m, calc, lab)
    f.deflection = (round(actual, 1), round(allowed, 1))
    calc.append(f"{lab}deflection: K = {K} ({'cantilever' if cantilever else 'simply supported'}, Table 7.4N), basic "
                f"l/d = {basic:.1f} (expression 7.16): L/d = {actual:.1f} against {allowed:.1f}")
    vrdc = ec2.vrd_c(mesh[2], 1000.0, d, m)[0]
    f.shear = (round(f.V, 1), round(vrdc, 1))
    calc.append(f"{lab}shear: VEd = {f.V:.1f} against VRd,c = {vrdc:.1f} kN/m (cl 6.2.2)")
    f.main = mesh
    f.top = main_mesh(0.5 * mesh[2], w) if not cantilever else mesh
    f.dist = _distribution(mesh, d, w)
    calc.append(f"{lab}{'main bars in the top, anchored a full anchorage into the wall' if cantilever else 'main bars in the bottom; top bars half the main steel into each wall'}; "
                f"distribution along the flight Y{f.dist[0]} at {f.dist[1]}")
    f.ok = fl["K"] <= ec2.K_LIMIT and actual <= allowed and f.V <= vrdc
    return calc


def _design_landings(st, basis, w: int, ld: dict) -> list:
    from .detailing.stair import WALL, _touches
    m = _m(basis)
    c = basis.cover_slab
    calc = []
    st.landings = []
    for k, t in enumerate(st.turns, start=1):
        if t.get("floor"):
            continue
        u0, v0, u1, v1 = t["box"]
        meeting = [f for f in st.flights if (f.head.kind == "landing" and _touches(f, t["box"], f.sign))
                   or (f.foot.kind == "landing" and _touches(f, t["box"], -f.sign))]
        axis = meeting[0].axis if meeting else "u"
        depth = (u1 - u0) if axis == "u" else (v1 - v0)
        span_w = (v1 - v0) if axis == "u" else (u1 - u0)
        L = span_w + min(w, WALL)                                 # clear + min(h/2, t/2) each side (cl 5.3.2.2)
        reaction = sum(f.V for f in meeting if st.scheme == "landings_across") / max(depth / 1000.0, 0.3)
        n = ld["n_landing"] + reaction
        M = n * (L / 1000.0) ** 2 / 8
        mesh, d, fl = _reinforce(M, w, c, m, calc, f"Landing {k}: ")
        dist = _distribution(mesh, d, w)
        calc.append(f"Landing {k}: spans {L:.0f} mm across on its side walls, n = {n:.2f} kN/m²"
                    + (" (with the flights' reactions)" if reaction else "") + f": M = {M:.1f} kNm/m -> Y{mesh[0]} at {mesh[1]}")
        st.landings.append({"n": k, "box": t["box"], "axis": axis, "L": L, "M": M, "main": mesh, "dist": dist,
                            "ok": fl["K"] <= ec2.K_LIMIT})
    return calc


def design(st, basis):
    """Every flight (and landing) in the stair's scheme to Eurocode 2, one waist for the stair: 150, else 175, else 200."""
    from .detailing.stair import MAX_WAIST, SCHEMES, WAISTS, layout, scheme_check
    if not st.flights:
        layout(st)
    if st.spiral:
        return st
    why = scheme_check(st)
    if why:
        st.notes.append(f"Stair {st.name}: the scheme chosen does not suit it ({why}); designed with the flights "
                        "spanning along instead.")
        st.scheme = "along"
    for f in st.flights:
        if st.scheme == "landings_across":
            for e in (f.foot, f.head):
                if e.kind == "landing" and e.support != "beam":
                    e.support = "landing"
        f.span = {"across": "across", "cantilever": "cantilever"}.get(st.scheme, "along")
    st.calc.append(f"Scheme: {SCHEMES.get(st.scheme, st.scheme)}.")
    if st.scheme == "cantilever":
        st.notes.append(f"Stair {st.name}: the steps cantilever from the wall, which must hold their fixing moment "
                        "(a reinforced concrete wall, or masonry with enough load on it). Check the wall.")
    waists = list(WAISTS)
    while True:
        w = waists.pop(0)
        st.waist = w
        ld = _loads(st, basis, w)
        st.loads = ld
        calc = [f"Waist {w} mm: flight gk = {ld['gk_flight']:.2f}, landing gk = {ld['gk_landing']:.2f}, "
                f"qk = {ld['qk']:.1f} kN/m²; n = 1.35gk + 1.5qk = {ld['n_flight']:.2f} / {ld['n_landing']:.2f} kN/m² "
                "(EN 1990 expression 6.10, UK NA)"]
        for f in st.flights:
            if f.span == "along":
                calc += _design_along(st, f, basis, w, ld)
            else:
                calc += _design_across(st, f, basis, w, ld, f.span == "cantilever")
        if st.scheme != "along":
            calc += _design_landings(st, basis, w, ld)
        passes = all(f.ok for f in st.flights) and all(q["ok"] for q in st.landings)
        if passes or not waists:
            break
        st.calc.append(f"Waist {w} mm does not pass; try {waists[0]} mm")
    st.calc += calc
    gov = max(st.flights, key=lambda q: q.M)
    st.L, st.M, st.V = gov.L, gov.M, gov.V
    st.main, st.top, st.dist = gov.main, gov.top, gov.dist
    st.deflection, st.shear = gov.deflection, gov.shear
    if not passes:
        st.ok = False
        st.notes.append(f"Stair {st.name}: it does not pass at a {MAX_WAIST} mm waist. "
                        + ("Support the landings on a beam at their near edge as well to shorten the span."
                           if st.scheme == "along" else "Choose another scheme or add supports."))
    return st
