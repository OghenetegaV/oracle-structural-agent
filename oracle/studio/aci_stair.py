"""Oracle Studio — ACI 318-19 Staircase Design (SI units)

Purpose:
    Every staircase of an ACI 318 project designed in the scheme the engineer chose, as Studio designs a BS 8110 or
    Eurocode 2 stair and on the same model (oracle.studio.detailing.stair: the flights read from the plan, their
    landings, winders and supports, one waist for the stair from 150 mm), so the staircase drawing, the 3D model and
    the Design step take it as they are. Each flight and landing is a one-way slab to ACI 318-19:

    - the factored load U = 1.2D + 1.6L, not less than 1.4D (Table 5.3.1), winders formed on a landing included;
    - bending tension-controlled (φ = 0.90), at least the minimum steel 0.0018Ag (cl 7.6.1.1) and the office's
      0.13% bh;
    - deflection by the minimum thickness of Table 7.3.1.1 (l/20 simply supported, l/10 cantilever), and where the
      waist is thinner, by computed deflections (cl 24.2) against l/240, more steel being tried before a thicker waist;
    - one-way shear without shear reinforcement, φVc (Table 22.5.5.1);
    - distribution bars as shrinkage and temperature reinforcement, 0.0018Ag (cl 24.4.3.2);
    - a flight spanning across its width on the clear width plus the waist's depth, not more than the centres of the
      supports (cl 6.2.3, taken as min(h/2, t/2) at each support, as for the other codes).

Role in Oracle:
    Called by oracle.studio.detailing.stair.design for an ACI 318 project; other projects never reach it.

Dependencies:
    oracle.studio.aci318, detailing.stair (the stair model and its scheme logic), detailing.slab (the mats).

Consumers:
    oracle.studio.detailing.stair.

Status:
    Oracle Studio (design codes, ACI 318-19: staircases).

Migration/Notes:
    Clause, table and equation numbers are written from knowledge of ACI 318-19 (SI) and are to be checked against
    the office's copy. The imposed load on stairs is the value Studio uses for the other codes (3.0 kN/m²); ASCE 7
    gives 4.79 kN/m² (100 psf) for stairs and exits in most occupancies, so the engineer confirms it for the building.
"""

from __future__ import annotations

import math

from . import aci318
from .aci_slab import equivalent_span_depth
from .bs8110 import area

GAMMA_G, GAMMA_Q = 1.2, 1.6
PHI_V = aci318.PHI_SHEAR


def _m(basis) -> aci318.Materials:
    return aci318.Materials(basis.fck, basis.fyk, basis.fywk, basis.cover_beam, basis.cover_column, basis.cover_slab)


def _u(gk: float, qk: float) -> float:
    return max(GAMMA_G * gk + GAMMA_Q * qk, 1.4 * gk)


def _loads(st, basis, w: float) -> dict:
    from .detailing.stair import STAIR_IMPOSED
    th = st.theta
    gk_f = basis.concrete_density * (w / math.cos(th) + st.R / 2) / 1000.0 + basis.finishes
    gk_l = basis.concrete_density * w / 1000.0 + basis.finishes
    qk = STAIR_IMPOSED
    return {"gk_flight": gk_f, "gk_landing": gk_l, "qk": qk, "n_flight": _u(gk_f, qk), "n_landing": _u(gk_l, qk)}


def _end_part(e, nl: float, st, basis) -> tuple:
    from .detailing.stair import BEAM, LANDING_SPAN_MAX, WALL
    if e.kind != "landing":
        return BEAM[0] / 2, nl
    steps = basis.concrete_density * (e.steps * st.R / 2) / 1000.0 * GAMMA_G if e.steps else 0.0
    if e.support == "landing":
        return min(e.length / 2, LANDING_SPAN_MAX), (nl + steps) * e.share
    half = (WALL if e.support == "wall" else BEAM[0]) / 2
    return max(e.length - half, 0.0), (nl + steps) * e.share


def _distribution(mesh: tuple, d: float, w: float, m) -> tuple:
    """Distribution bars: shrinkage and temperature steel, 0.0018Ag (cl 24.4.3.2), spacing ≤ 5h and 450 mm."""
    from .detailing.slab import choose_mesh
    return choose_mesh(aci318.as_min_slab(1000.0, w, m), d - mesh[0], w)


def _need(as_req: float, w: float, m) -> float:
    """The steel a waist needs: as required, at least ACI's minimum (cl 7.6.1.1) and the office's 0.13% bh."""
    return max(as_req, aci318.as_min_slab(1000.0, w, m), 0.0013 * 1000.0 * w)


def _reinforce(M: float, w: float, c: float, m, calc: list, label: str) -> tuple:
    from .detailing.stair import main_mesh
    d = w - c - 12 / 2
    f = aci318.flexure(M, 1000.0, d, m)
    mesh = main_mesh(_need(f["As"], w, m), w)
    if mesh[0] != 12:
        d = w - c - mesh[0] / 2
        f = aci318.flexure(M, 1000.0, d, m)
        mesh = main_mesh(_need(f["As"], w, m), w)
    calc.append(f"{label}d = {d:.0f} mm, Rn = Mu/(φ b d²) = {f['Rn']:.2f} MPa, As,req = ρ b d = {f['As']:.0f} mm²/m "
                f"-> Y{mesh[0]} at {mesh[1]} ({mesh[2]:.0f} mm²/m)")
    return mesh, d, f


def _deflect(span: float, d: float, mesh: tuple, cantilever: bool, w: float, c: float, m, ld: dict, M_u: float,
             n_u: float, calc: list, label: str, gk: float) -> tuple:
    """The minimum thickness (Table 7.3.1.1), else computed deflections (cl 24.2) with more steel (up to twice the
    need) tried before a thicker waist. Returns (mesh, d, (span/d, allowed span/d), passes, the line)."""
    from .detailing.stair import MAIN_BARS, MAIN_SPACINGS
    hmin, k, what = aci318.slab_min_depth(span, 0, cantilever, m)
    if w >= hmin:
        line = (f"{label}deflection: minimum thickness l/{k:g} ({what}, Table 7.3.1.1) = {hmin:.0f} mm ≤ waist {w} mm")
        return mesh, d, equivalent_span_depth(span, w, d, hmin=hmin), True, line
    qk = ld["qk"]
    service = (gk + qk) / n_u
    sustained = gk / (gk + qk)

    def computed(as_prov, d_):
        return aci318.deflection(span, 1000.0, w, d_, as_prov, m, M_u * service, (), sustained, cantilever)
    f = computed(mesh[2], d)
    if not f["ok"]:
        for dd, sp in sorted(((a, b) for a in MAIN_BARS for b in MAIN_SPACINGS), key=lambda t: 1000.0 * area(t[0]) / t[1]):
            prov = 1000.0 * area(dd) / sp
            d_try = w - c - dd / 2
            if prov <= mesh[2]:
                continue
            f2 = computed(prov, d_try)
            if f2["ok"]:
                mesh, d, f = (dd, sp, prov), d_try, f2
                calc.append(f"{label}Main bars increased to Y{dd} at {sp} to stiffen the cracked section for deflection")
                break
    line = (f"{label}deflection: the waist {w} mm is less than l/{k:g} = {hmin:.0f} mm ({what}, Table 7.3.1.1), so it "
            f"is computed (cl 24.2): service Ma = {f['Ma']:.1f} kNm/m, Ie = {f['Ie'] / 1e6:.0f} × 10⁶ mm⁴/m "
            f"(cl 24.2.3.5), Δi = {f['di']:.1f} mm, λΔ = {f['lam']:.1f} on the sustained {100 * sustained:.0f}%: "
            f"Δ = {f['total']:.1f} mm against l/{aci318.DEFLECTION_LIMIT} = {f['limit']:.1f} mm (Table 24.2.2)")
    return mesh, d, equivalent_span_depth(span, w, d, computed=f), f["ok"], line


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
                f"Simply supported: Mu = {f.M:.1f} kNm/m, Vu = {f.V:.1f} kN/m")
    mesh, d, fl = _reinforce(f.M, w, c, m, calc, lab)
    mesh, d, f.deflection, defl_ok, line = _deflect(f.L, d, mesh, False, w, c, m, ld, f.M, nf, calc, lab, ld["gk_flight"])
    calc.append(line)
    vcap = PHI_V * aci318.vc(mesh[2], 1000.0, d, m)[0]
    f.shear = (round(f.V, 1), round(vcap, 1))
    calc.append(f"{lab}shear: Vu = {f.V:.1f} against φVc = {vcap:.1f} kN/m (Table 22.5.5.1)")
    f.main = mesh
    f.top = main_mesh(0.5 * mesh[2], w)
    f.dist = _distribution(mesh, d, w, m)
    calc.append(f"{lab}top bars at the supports, half the main steel: Y{f.top[0]} at {f.top[1]}; "
                f"distribution Y{f.dist[0]} at {f.dist[1]} (shrinkage and temperature steel 0.0018Ag, cl 24.4.3.2)")
    f.ok = not fl["doubly"] and defl_ok and f.V <= vcap and mesh[2] + 1e-6 >= _need(fl["As"], w, m)
    return calc


def _design_across(st, f, basis, w: int, ld: dict, cantilever: bool) -> list:
    from .detailing.stair import WALL, main_mesh
    m = _m(basis)
    c = basis.cover_slab
    calc = []
    lab = f"Flight {f.n}: "
    n = ld["n_flight"]
    a = min(w / 2, WALL / 2)
    f.L = f.width + (a if cantilever else 2 * a)
    span = f.L / 1000.0
    f.M = n * span ** 2 / (2 if cantilever else 8)
    f.V = n * span * (1 if cantilever else 0.5)
    f.parts = [(f.L, "flight", n)]
    calc.append(f"{lab}spans across {'as a cantilever from the wall' if cantilever else 'between walls'}: "
                f"l = clear width + {'' if cantilever else '2 × '}min(h/2, t/2) = {f.L:.0f} mm (cl 6.2.3), "
                f"wu = {n:.2f} kN/m² -> Mu = {f.M:.1f} kNm/m, Vu = {f.V:.1f} kN/m")
    mesh, d, fl = _reinforce(f.M, w, c, m, calc, lab)
    mesh, d, f.deflection, defl_ok, line = _deflect(f.L, d, mesh, cantilever, w, c, m, ld, f.M, n, calc, lab,
                                                    ld["gk_flight"])
    calc.append(line)
    vcap = PHI_V * aci318.vc(mesh[2], 1000.0, d, m)[0]
    f.shear = (round(f.V, 1), round(vcap, 1))
    calc.append(f"{lab}shear: Vu = {f.V:.1f} against φVc = {vcap:.1f} kN/m (Table 22.5.5.1)")
    f.main = mesh
    f.top = main_mesh(0.5 * mesh[2], w) if not cantilever else mesh
    f.dist = _distribution(mesh, d, w, m)
    calc.append(f"{lab}{'main bars in the top, anchored a full development length into the wall' if cantilever else 'main bars in the bottom; top bars half the main steel into each wall'}; "
                f"distribution along the flight Y{f.dist[0]} at {f.dist[1]}")
    f.ok = not fl["doubly"] and defl_ok and f.V <= vcap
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
        L = span_w + min(w, WALL)
        reaction = sum(f.V for f in meeting if st.scheme == "landings_across") / max(depth / 1000.0, 0.3)
        n = ld["n_landing"] + reaction
        M = n * (L / 1000.0) ** 2 / 8
        mesh, d, fl = _reinforce(M, w, c, m, calc, f"Landing {k}: ")
        dist = _distribution(mesh, d, w, m)
        calc.append(f"Landing {k}: spans {L:.0f} mm across on its side walls, wu = {n:.2f} kN/m²"
                    + (" (with the flights' reactions)" if reaction else "") + f": Mu = {M:.1f} kNm/m -> Y{mesh[0]} at {mesh[1]}")
        st.landings.append({"n": k, "box": t["box"], "axis": axis, "L": L, "M": M, "main": mesh, "dist": dist,
                            "ok": not fl["doubly"]})
    return calc


def design(st, basis):
    """Every flight (and landing) in the stair's scheme to ACI 318-19, one waist for the stair: 150, else 175, else 200."""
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
        calc = [f"Waist {w} mm: flight D = {ld['gk_flight']:.2f}, landing D = {ld['gk_landing']:.2f}, "
                f"L = {ld['qk']:.1f} kN/m²; wu = 1.2gk + 1.6qk = {ld['n_flight']:.2f} / {ld['n_landing']:.2f} kN/m², "
                "not less than 1.4D (Table 5.3.1)"]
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
