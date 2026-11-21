"""Oracle Studio — Eurocode 2 Slab Design (EN 1992-1-1:2004 with the UK National Annex)

Purpose:
    Each slab panel of a Eurocode 2 project designed panel by panel, as Studio designs a BS 8110 panel and with the
    same panel model (oracle.studio.detailing.slab.Panel), so the slab drawing, the 3D model and the Design step
    take it as they are. The Eurocode parts: the ultimate load 1.35gk + 1.5qk; moments for regular panels from the
    bending moment coefficients UK Eurocode practice uses (the same as BS 8110 Tables 3.12 and 3.14, given for
    Eurocode 2 design in The Concrete Centre's Concise Eurocode 2), or from STAAD's pattern-loaded plates where their
    conditions fail; bending by the rectangular stress block; minimum steel to cl 9.3.1.1; deflection by the
    span/effective depth expressions 7.16 with K for the support conditions (Table 7.4N) and the As,prov/As,req
    modification; shear resistance without links to cl 6.2.2. Where deflection fails, more bottom steel is tried
    before a thicker slab; the office's mats (Y10 or Y12 at 200 to 125) are kept.

Role in Oracle:
    Called by oracle.studio.detailing.slab.design_slabs for a Eurocode 2 project.

Dependencies:
    oracle.studio.ec2, detailing.slab (the panel model, the coefficients, the mats), bs8110 (edge shear coefficients).

Consumers:
    oracle.studio.detailing.slab.

Status:
    Oracle Studio (design codes, Eurocode 2 phase 2: slabs).

Migration/Notes:
    Clause, table and expression numbers and the UK National Annex values are written from knowledge of
    EN 1992-1-1:2004 and its UK NA, to be checked against the office's copies. The coefficient tables are not part of
    EN 1992-1-1 itself; their use for Eurocode 2 design is UK practice, and each panel's calculation says so.
"""

from __future__ import annotations

from . import ec2
from .bs8110 import _interp, area, edge_coefficients, panel_case
from . import loads as loads_mod

GAMMA_G, GAMMA_Q = 1.35, 1.5


def _materials(basis) -> ec2.Materials:
    return ec2.Materials(basis.fck, basis.fyk, basis.fywk, basis.cover_beam, basis.cover_column, basis.cover_slab)


def _loads(p, h: float, basis) -> tuple:
    self_wt = basis.concrete_density * h / 1000.0
    qk = p.qk or loads_mod.qk(p.use, basis)
    if p.roof:
        gk, qk = self_wt + basis.finishes, max(qk, 0.75)
    else:
        gk = self_wt + basis.finishes + basis.partitions
    return gk, qk, GAMMA_G * gk + GAMMA_Q * qk


def _as(M: float, d: float, m: ec2.Materials) -> tuple:
    """Area per metre for M kNm/m (at least the minimum): (As, K)."""
    if M <= 0:
        return 0.0, 0.0
    f = ec2.flexure(M, 1000.0, d, m)
    return f["As"], f["K"]


def _k_factor(p, long_cont: tuple) -> tuple:
    """K of Table 7.4N for the panel's short span, and what it stands for."""
    n = sum(long_cont)
    if p.one_way:
        return {0: (1.0, "simply supported"), 1: (1.3, "end span"), 2: (1.5, "interior span")}[n]
    if p.case == 1:
        return 1.5, "interior panel, continuous all round"
    if p.case == 9:
        return 1.0, "simply supported on four sides"
    return 1.3, "end or corner panel"


def design_panel(p, basis):
    """The panel designed to Eurocode 2 (in place, and returned), thickened in 25 mm steps up to 300 mm until every
    check passes."""
    from .detailing.slab import (DIAS, MAX_MESH, MAX_SPACING, MAX_THICKNESS, SIDES, SPACINGS, TABLE_314, choose_mesh)
    m = _materials(basis)
    c = basis.cover_slab
    lx_m = p.lx / 1000.0
    ratio = p.ly / p.lx
    long_cont = tuple(p.edges[s] == "continuous" for s in p.long_edges())
    short_cont = tuple(p.edges[s] == "continuous" for s in p.short_edges())
    p.one_way = ratio > 2.0
    h = max(int(p.h_ga), 100)
    while True:
        p.h = h
        p.calc = []
        p.notes = [n for n in p.notes if n.startswith("Free edge")]
        gk, qk, n = _loads(p, h, basis)
        p.n = n
        p.calc.append(f"h = {h} mm; gk = {gk:.2f}, qk = {qk:.2f} kN/m²; n = 1.35gk + 1.5qk = {n:.2f} kN/m² "
                      "(EN 1990 expression 6.10, UK NA)")
        if p.one_way:
            p.case = 0
            nc = sum(long_cont)
            coef = {0: (0.125, 0.0), 1: (0.086, 0.086), 2: (0.063, 0.063)}[nc]
            p.moments = {"sx_pos": coef[0] * n * lx_m ** 2, "sx_neg": coef[1] * n * lx_m ** 2, "sy_pos": 0.0, "sy_neg": 0.0}
            p.calc.append(f"One-way (ly/lx = {ratio:.2f} > 2), {nc} continuous long edge(s): M = {coef[0]:.3f}·n·lx² = "
                          f"{p.moments['sx_pos']:.1f} kNm/m at midspan (one-way coefficients, as UK Eurocode practice "
                          "uses them)")
        else:
            p.case = panel_case(long_cont, short_cont)
            t = TABLE_314[p.case]
            b = {k: (_interp(v, ratio) if isinstance(v, tuple) else (v or 0.0)) for k, v in t.items()}
            p.moments = {k: b[k] * n * lx_m ** 2 for k in b}
            p.calc.append(f"Two-way, case {p.case}, ly/lx = {ratio:.2f}: βsx = {b['sx_pos']:.3f} / {b['sx_neg']:.3f} "
                          f"(mid / support), βsy = {b['sy_pos']:.3f} / {b['sy_neg']:.3f} (the two-way coefficients UK "
                          "Eurocode practice uses, as BS 8110 Table 3.14)")
        why = p.uneven or ("Qk > 1.25Gk" if qk > 1.25 * gk else "") or ("Qk > 5 kN/m²" if qk > 5.0 else "")
        plate_top = {}
        if p.plate:
            _, _, n_ga = _loads(p, p.h_ga, basis)
            f = n / n_ga
            sag, hog = p.plate["sag"], p.plate["hog"]
            other = "y" if p.short == "x" else "x"
            p.calc.append(f"STAAD plates (envelope of the load arrangements, Wood-Armer): sagging {sag[p.short] * f:.1f} "
                          f"(short span) / {sag[other] * f:.1f} (long span) kNm/m; hogging "
                          + ", ".join(f"{sd} {hog[sd] * f:.1f}" for sd in SIDES) + " kNm/m")
            if why:
                p.method = "plates"
                p.moments = {"sx_pos": sag[p.short] * f, "sy_pos": sag[other] * f, "sx_neg": 0.0, "sy_neg": 0.0}
                plate_top = {sd: hog[sd] * f for sd in SIDES}
                p.calc.append(f"The coefficients do not apply ({why}): designed for the plate moments")
            else:
                p.method = "coefficients"
        elif why:
            p.notes.append(f"Slab {p.id} ({p.level}): {why}, so the coefficients are approximate; run the analysis to "
                           "design it from STAAD's plates.")
        # bottom: short span outer (B1), long span inner (B2)
        dia1 = 10
        for _ in range(3):
            d1 = h - c - dia1 / 2
            as1, k1 = _as(p.moments["sx_pos"], d1, m)
            mesh1 = choose_mesh(max(as1, ec2.as_min_beam(1000.0, d1, m)), d1, h)
            if mesh1[0] == dia1:
                break
            dia1 = mesh1[0]
        d2 = h - c - mesh1[0] - 10 / 2
        as2, k2 = _as(p.moments["sy_pos"], d2, m)
        mesh2 = choose_mesh(max(as2, ec2.as_min_beam(1000.0, d2, m)), d2, h)
        a_min = ec2.as_min_beam(1000.0, d1, m)
        p.calc.append(f"As,min = 0.26 fctm/fyk b d ≥ 0.0013 b d = {a_min:.0f} mm²/m (cl 9.3.1.1, fctm = {m.fctm:.2f} MPa)")
        sx, sy = p.short, ("y" if p.short == "x" else "x")
        p.bottom = {sx: (mesh1[0], mesh1[1], as1, "B1"), sy: (mesh2[0], mesh2[1], as2, "B2")}
        p.calc.append(f"B1 (short span): d = {d1:.0f}, M = {p.moments['sx_pos']:.1f} kNm/m, K = M/(b d² fck) = {k1:.3f}, "
                      f"As,req = {as1:.0f} mm²/m -> Y{mesh1[0]} at {mesh1[1]} ({mesh1[2]:.0f} mm²/m)")
        p.calc.append(f"B2 (long span): d = {d2:.0f}, M = {p.moments['sy_pos']:.1f} kNm/m, K = {k2:.3f}, As,req = "
                      f"{as2:.0f} mm²/m -> Y{mesh2[0]} at {mesh2[1]} ({mesh2[2]:.0f} mm²/m)")
        p.top = {}
        worst_k = max(k1, k2)
        for side in SIDES:
            if p.edges[side] != "continuous":
                continue
            across_long = side in p.long_edges()
            M = plate_top[side] if plate_top else p.moments["sx_neg"] if across_long else p.moments["sy_neg"]
            d = h - c - 10 / 2 - (0 if across_long else 10)
            As, k = _as(M, d, m)
            worst_k = max(worst_k, k)
            p.top[side] = As
        # deflection on the short span, expressions 7.16; more bottom steel before a thicker slab
        K, kind = _k_factor(p, long_cont)
        actual = p.lx / d1
        as_req1 = max(as1, a_min)
        long_span = 7000.0 / p.lx if p.lx > 7000 else 1.0

        def allowed_for(as_prov):
            basic_ = ec2.deflection_limit(as_req1 / (1000.0 * d1), m.fck, K)
            factor_ = min(as_prov / as_req1, 1.5)
            return basic_, factor_, basic_ * factor_ * long_span
        basic, factor, allowed = allowed_for(mesh1[2])
        if actual > allowed:
            for dia, sp in sorted(((dd, ss) for dd in DIAS for ss in SPACINGS), key=lambda t_: 1000.0 * area(t_[0]) / t_[1]):
                prov = 1000.0 * area(dia) / sp
                if prov <= mesh1[2] or prov > 1.5 * as_req1 or sp > min(3.0 * d1, MAX_SPACING):
                    continue
                b_, f_, al = allowed_for(prov)
                if actual <= al:
                    mesh1 = (dia, sp, prov)
                    basic, factor, allowed = b_, f_, al
                    p.bottom[sx] = (dia, sp, as1, "B1")
                    p.calc.append(f"B1 increased to Y{dia} at {sp} ({prov:.0f} mm²/m) to lower the service stress for deflection")
                    break
        p.deflection = (round(actual, 1), round(allowed, 1))
        p.calc.append(f"Deflection: K = {K} ({kind}, Table 7.4N), basic l/d = {basic:.1f} (expression 7.16), "
                      f"× As,prov/As,req = {factor:.2f}" + (f" × 7/lx = {long_span:.2f}" if long_span < 1 else "")
                      + f"; lx/d = {actual:.1f} against {allowed:.1f}")
        # shear, without links
        if p.one_way:
            beta = 0.6 if any(long_cont) else 0.5
        else:
            co = edge_coefficients(p.lx, p.ly, long_cont, short_cont)
            beta = max(list(co["long"]) + list(co["short"]))
        V = beta * n * lx_m
        vrdc, k_, rho, vmin = ec2.vrd_c(mesh1[2], 1000.0, d1, m)
        p.shear = (round(V, 1), round(vrdc, 1))
        p.calc.append(f"Shear: VEd = {beta:.2f}·n·lx = {V:.1f} kN/m, VRd,c = {vrdc:.1f} kN/m (cl 6.2.2, k = {k_:.2f}, "
                      f"ρl = {rho:.4f})")
        short = [n_ for n_, a_ in (("B1", max(as1, a_min)), ("B2", as2)) + tuple((f"top {sd}", a_) for sd, a_ in p.top.items())
                 if max(a_, 0.0013 * 1000.0 * h) > MAX_MESH + 1e-6]
        if short:
            p.calc.append(f"{', '.join(short)} need more than Y12 at 125 ({MAX_MESH:.0f} mm²/m): thicker slab")
        passes = actual <= allowed and worst_k <= ec2.K_LIMIT and V <= vrdc and not short
        if passes or h >= MAX_THICKNESS:
            break
        h += 25
    p.ok = passes
    if h > p.h_ga and passes:
        p.notes.append(f"Slab {p.id} ({p.level}) needs {h} mm; the GA shows {p.h_ga} mm. Detailed at {h} mm: update the GA.")
    if not passes:
        p.notes.append(f"Slab {p.id} ({p.level}) does not pass at {MAX_THICKNESS} mm: add a beam across it to shorten the span.")
    for side in SIDES:
        if p.edges[side] == "free" and not any(n_.startswith(f"Free edge {side}") for n_ in p.notes):
            p.notes.insert(0, f"Free edge {side} of slab {p.id} ({p.level}) has no beam under it: the bottom bars are bent "
                              "up and returned along the top (the cantilever return); check it, or add the beam in the GA.")
    return p
