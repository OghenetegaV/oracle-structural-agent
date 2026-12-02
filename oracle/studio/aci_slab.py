"""Oracle Studio — ACI 318-19 Slab Design (SI units)

Purpose:
    Each slab panel of an ACI 318 project designed panel by panel, as Studio designs a BS 8110 or Eurocode 2 panel
    and with the same panel model (oracle.studio.detailing.slab.Panel), so the slab drawing, the 3D model and the
    Design step take it as they are. The ACI parts:

    - the factored load U = 1.2D + 1.6L, not less than 1.4D (Table 5.3.1);
    - two-way panels from STAAD's elastic plate analysis under the pattern loads (cl 6.6 and 8.2.1: any procedure
      satisfying equilibrium and geometric compatibility); before the analysis has run, the moment coefficients
      Studio uses for BS 8110 (Table 3.14) as an approximate distribution, said so on the panel;
    - one-way panels by the approximate moments of cl 6.5 (wu ln²/8, /11 and /9, /16 and /11);
    - bending tension-controlled (φ = 0.90), at least the minimum steel 0.0018Ag (cl 7.6.1.1, cl 8.6.1.1, cl 24.4.3.2);
    - deflection by the minimum thickness of Table 8.3.1.2 (two-way on beams, αfm > 2) or Table 7.3.1.1 (one-way),
      and where the panel is thinner, by computed deflections (cl 24.2) against l/240, more bottom steel being tried
      before a thicker slab;
    - one-way shear without shear reinforcement, φVc with Vc = 0.66 λs λ ρw^(1/3) √f'c bw d (Table 22.5.5.1).

    The office's mats (10 or 12 mm at 200 to 125) are kept; their spacing is within 2h and 450 mm (cl 8.7.2.2).

Role in Oracle:
    Called by oracle.studio.detailing.slab.design_slabs for an ACI 318 project.

Dependencies:
    oracle.studio.aci318, detailing.slab (the panel model, the coefficients, the mats), bs8110 (edge shear
    coefficients, used as the share of the load each edge takes).

Consumers:
    oracle.studio.detailing.slab.

Status:
    Oracle Studio (design codes, ACI 318-19: slabs).

Migration/Notes:
    Clause, table and equation numbers are written from knowledge of ACI 318-19 (SI) and are to be checked against
    the office's copy. The beams round a panel are taken as stiff (αfm > 2, Table 8.3.1.2), as they are in the
    office's beam-and-slab floors; centre-line spans are used where ACI uses clear spans (conservative).
"""

from __future__ import annotations

from . import aci318
from .bs8110 import _interp, area, edge_coefficients, panel_case
from . import loads as loads_mod

GAMMA_G, GAMMA_Q = 1.2, 1.6
PHI_V = aci318.PHI_SHEAR


def _materials(basis) -> aci318.Materials:
    return aci318.Materials(basis.fck, basis.fyk, basis.fywk, basis.cover_beam, basis.cover_column, basis.cover_slab)


def _loads(p, h: float, basis) -> tuple:
    self_wt = basis.concrete_density * h / 1000.0
    qk = p.qk or loads_mod.qk(p.use, basis)
    if p.roof:
        gk, qk = self_wt + basis.finishes, max(qk, 0.75)
    else:
        gk = self_wt + basis.finishes + basis.partitions
    return gk, qk, max(GAMMA_G * gk + GAMMA_Q * qk, 1.4 * gk)


def _as(M: float, d: float, m) -> tuple:
    """Area per metre for M kNm/m: (As, the tension-controlled ratio c/d over its limit)."""
    if M <= 0:
        return 0.0, 0.0
    f = aci318.flexure(M, 1000.0, d, m)
    return f["As"], f["K"]


def equivalent_span_depth(span: float, h: float, d: float, hmin: float = None, computed: dict = None) -> tuple:
    """What the Design step and the drawings show for deflection, (span/d, allowed span/d), from ACI's checks: the
    allowed ratio is the span over the d the minimum thickness would give, or for a computed deflection the actual
    ratio scaled by limit/deflection. It passes exactly when ACI's check passes."""
    actual = span / d
    if computed is not None:
        allowed = actual * computed["limit"] / max(computed["total"], 1e-6)
    else:
        allowed = span / max(hmin - (h - d), 1.0)
    return round(actual, 1), round(min(allowed, 99.9), 1)


ONE_WAY = {0: (1 / 8, 0.0, "wu ln²/8, simply supported"),
           1: (1 / 11, 1 / 9, "end span: wu ln²/11 positive, wu ln²/9 at the first interior support"),
           2: (1 / 16, 1 / 11, "interior span: wu ln²/16 positive, wu ln²/11 at the supports")}


def design_panel(p, basis):
    """The panel designed to ACI 318-19 (in place, and returned), thickened in 25 mm steps up to 300 mm until every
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
        p.calc.append(f"h = {h} mm; D = {gk:.2f}, L = {qk:.2f} kN/m²; wu = 1.2gk + 1.6qk = {n:.2f} kN/m², not "
                      f"less than 1.4D = {1.4 * gk:.2f} kN/m² (Table 5.3.1)")
        plate_top = {}
        if p.one_way:
            p.case = 0
            nc = sum(long_cont)
            pos, neg, what = ONE_WAY[nc]
            p.moments = {"sx_pos": pos * n * lx_m ** 2, "sx_neg": neg * n * lx_m ** 2, "sy_pos": 0.0, "sy_neg": 0.0}
            p.method = "coefficients"
            p.calc.append(f"One-way (ly/lx = {ratio:.2f} > 2), {nc} continuous long edge(s): {what} (cl 6.5.2), "
                          f"M = {p.moments['sx_pos']:.1f} kNm/m at midspan")
        else:
            p.case = panel_case(long_cont, short_cont)
            if p.plate:
                _, _, n_ga = _loads(p, p.h_ga, basis)
                f = n / n_ga
                sag, hog = p.plate["sag"], p.plate["hog"]
                other = "y" if p.short == "x" else "x"
                p.method = "plates"
                p.moments = {"sx_pos": sag[p.short] * f, "sy_pos": sag[other] * f, "sx_neg": 0.0, "sy_neg": 0.0}
                plate_top = {sd: hog[sd] * f for sd in SIDES}
                p.calc.append(f"Two-way, from STAAD's elastic plate analysis under the pattern loads (cl 6.6, cl 8.2.1; "
                              f"Wood-Armer): sagging {p.moments['sx_pos']:.1f} (short span) / {p.moments['sy_pos']:.1f} "
                              "(long span) kNm/m; hogging " + ", ".join(f"{sd} {plate_top[sd]:.1f}" for sd in SIDES)
                              + " kNm/m")
            else:
                t = TABLE_314[p.case]
                b = {k: (_interp(v, ratio) if isinstance(v, tuple) else (v or 0.0)) for k, v in t.items()}
                p.moments = {k: b[k] * n * lx_m ** 2 for k in b}
                p.method = "coefficients"
                p.calc.append(f"Two-way, case {p.case}, ly/lx = {ratio:.2f}: β = {b['sx_pos']:.3f} / {b['sx_neg']:.3f} "
                              f"(short span, mid / support), {b['sy_pos']:.3f} / {b['sy_neg']:.3f} (long span), as an "
                              "approximate distribution before the analysis (the coefficients Studio uses for BS 8110)")
                p.notes.append(f"Slab {p.id} ({p.level}): designed with approximate moment coefficients; run the analysis "
                               "to design it from STAAD's plates (ACI 318-19 cl 8.2.1).")
        # bottom: short span outer (B1), long span inner (B2)
        a_min = aci318.as_min_slab(1000.0, h, m)
        dia1 = 10
        for _ in range(3):
            d1 = h - c - dia1 / 2
            as1, k1 = _as(p.moments["sx_pos"], d1, m)
            mesh1 = choose_mesh(max(as1, a_min), d1, h)
            if mesh1[0] == dia1:
                break
            dia1 = mesh1[0]
        d2 = h - c - mesh1[0] - 10 / 2
        as2, k2 = _as(p.moments["sy_pos"], d2, m)
        mesh2 = choose_mesh(max(as2, a_min), d2, h)
        p.calc.append(f"As,min = 0.0018 × 420/fy Ag ≥ 0.0014Ag = {a_min:.0f} mm²/m (cl 7.6.1.1, cl 8.6.1.1); spacing ≤ 2h "
                      f"and 450 mm (cl 8.7.2.2)")
        sx, sy = p.short, ("y" if p.short == "x" else "x")
        p.bottom = {sx: (mesh1[0], mesh1[1], as1, "B1"), sy: (mesh2[0], mesh2[1], as2, "B2")}
        p.calc.append(f"B1 (short span): d = {d1:.0f}, Mu = {p.moments['sx_pos']:.1f} kNm/m, Rn = Mu/(φ b d²), "
                      f"As,req = {as1:.0f} mm²/m -> Y{mesh1[0]} at {mesh1[1]} ({mesh1[2]:.0f} mm²/m)")
        p.calc.append(f"B2 (long span): d = {d2:.0f}, Mu = {p.moments['sy_pos']:.1f} kNm/m, As,req = {as2:.0f} mm²/m "
                      f"-> Y{mesh2[0]} at {mesh2[1]} ({mesh2[2]:.0f} mm²/m)")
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
        # deflection: the minimum thickness, else computed on the short span (more bottom steel before a thicker slab)
        ends = sum(long_cont)
        if p.one_way:
            hmin, kdiv, kind = aci318.slab_min_depth(p.lx, ends, False, m)
            rule = f"l/{kdiv:g} ({kind}, Table 7.3.1.1)"
        else:
            beta = p.ly / p.lx
            hmin = aci318.two_way_min_depth(p.ly, beta, m)
            rule = f"ln(0.8 + fy/1400)/(36 + 9β), β = {beta:.2f} (Table 8.3.1.2, beams stiff: αfm > 2)"
        if h >= hmin:
            p.deflection = equivalent_span_depth(p.lx, h, d1, hmin=hmin)
            p.calc.append(f"Deflection: minimum thickness {rule} = {hmin:.0f} mm ≤ h = {h} mm")
            defl_ok = True
        else:
            service = (gk + qk) / n
            sustained = gk / (gk + qk)
            ends_m = tuple(p.moments["sx_neg"] * service for s_ in p.long_edges() if p.edges[s_] == "continuous") \
                if not plate_top else tuple(plate_top[s_] * service for s_ in p.long_edges() if p.edges[s_] == "continuous")
            m_mid = p.moments["sx_pos"] * service

            def computed(as_prov):
                return aci318.deflection(p.lx, 1000.0, h, d1, as_prov, m, m_mid, ends_m, sustained)
            f = computed(mesh1[2])
            if not f["ok"]:
                for dia, sp in sorted(((dd, ss) for dd in DIAS for ss in SPACINGS), key=lambda t_: 1000.0 * area(t_[0]) / t_[1]):
                    prov = 1000.0 * area(dia) / sp
                    if prov <= mesh1[2] or sp > min(2.0 * h, MAX_SPACING):
                        continue
                    f2 = computed(prov)
                    if f2["ok"]:
                        mesh1, f = (dia, sp, prov), f2
                        p.bottom[sx] = (dia, sp, as1, "B1")
                        p.calc.append(f"B1 increased to Y{dia} at {sp} ({prov:.0f} mm²/m) to stiffen the cracked section")
                        break
            p.deflection = equivalent_span_depth(p.lx, h, d1, computed=f)
            p.calc.append(f"Deflection: h = {h} mm is less than the minimum thickness {rule} = {hmin:.0f} mm, so it is "
                          f"computed (cl 24.2) on the short span: service Ma = {f['Ma']:.1f} kNm/m, Mcr = {f['Mcr']:.1f}, "
                          f"Ie = {f['Ie'] / 1e6:.0f} × 10⁶ mm⁴/m (cl 24.2.3.5); Δi = {f['di']:.1f} mm, long-term λΔ = "
                          f"{f['lam']:.1f} on the sustained {100 * sustained:.0f}%: Δ = {f['total']:.1f} mm against "
                          f"l/{aci318.DEFLECTION_LIMIT} = {f['limit']:.1f} mm (Table 24.2.2)")
            defl_ok = f["ok"]
        # shear, without shear reinforcement
        if p.one_way:
            beta_v = 0.6 if any(long_cont) else 0.5
        else:
            co = edge_coefficients(p.lx, p.ly, long_cont, short_cont)
            beta_v = max(list(co["long"]) + list(co["short"]))
        V = beta_v * n * lx_m
        vcap, how = aci318.vc(mesh1[2], 1000.0, d1, m)
        p.shear = (round(V, 1), round(PHI_V * vcap, 1))
        p.calc.append(f"Shear: Vu = {beta_v:.2f}·wu·lx = {V:.1f} kN/m ≤ φVc = {PHI_V * vcap:.1f} kN/m; φ = {PHI_V}, "
                      f"Vc = {how} (Table 22.5.5.1)")
        short = [n_ for n_, a_ in (("B1", max(as1, a_min)), ("B2", as2)) + tuple((f"top {sd}", a_) for sd, a_ in p.top.items())
                 if max(a_, a_min) > MAX_MESH + 1e-6]
        if short:
            p.calc.append(f"{', '.join(short)} need more than Y12 at 125 ({MAX_MESH:.0f} mm²/m): thicker slab")
        passes = defl_ok and worst_k <= 1.0 and V <= PHI_V * vcap and not short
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
