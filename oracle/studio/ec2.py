"""Oracle Studio — Eurocode 2 Design (EN 1992-1-1:2004 with the UK National Annex)

Purpose:
    The reinforced-concrete design of beams and columns from STAAD.Pro's results to Eurocode 2, with the values of
    the UK National Annex (the annex the office adopts; Nigeria has none of its own). Beams: flexure by the
    rectangular stress block (singly reinforced, x/d ≤ 0.45), minimum and maximum steel, shear by the variable
    strut inclination method with vertical links, span/effective depth by expressions 7.16. Columns: slenderness
    against λlim, geometric imperfections and the minimum eccentricity, second-order moments by the nominal
    curvature method, biaxial bending by the interaction expression, the section solved by strain compatibility.

    Every result carries its calculation as lines, as the BS 8110 engine's do, so the Design step and the
    calculation sheets show it the same way. Same inputs, same outputs as oracle.studio.bs8110: the rest of Studio
    does not need to know which code designed a member.

Role in Oracle:
    The Eurocode 2 engine behind oracle.studio.codes.

Dependencies:
    oracle.studio.bs8110 (the shared result types, bar tables and the office's bar and section choices).

Consumers:
    oracle.studio.codes, design, tests.

Status:
    Oracle Studio (design codes, phase 1: Eurocode 2 beams and columns).

Migration/Notes:
    The clause and expression numbers, and the UK National Annex values (αcc 0.85 in flexure, 1.0 in shear; γc 1.5,
    γs 1.15; θ0 = 1/200; K' limited to x/d ≤ 0.45), are written from knowledge of EN 1992-1-1:2004 and its UK NA,
    and are to be checked against the office's copies. Rectangular sections only (a flanged section would need
    less steel; rectangular is conservative). The office's bar and section choices are kept: Y16–Y25 main bars,
    10 mm links, standard beam and column sizes, the 100 mm² margin.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

from .bs8110 import (BEAM_BARS, COLUMN_BARS, LINK_DIA, LINK_MIN_SPACING, STEEL_MARGIN, BeamDesign, ColumnDesign, area,
                     bars_text, beam_sizes, column_sizes)

CODE = "ec2"
NAME = "Eurocode 2 (EN 1992-1-1, UK NA)"
GAMMA_C, GAMMA_S = 1.5, 1.15
ALPHA_CC = 0.85                 # UK NA, flexure and axial
ALPHA_CC_SHEAR = 1.0
ES = 200000.0
ECU = 0.0035                    # εcu3, fck ≤ 50
LAMBDA, ETA = 0.8, 1.0          # rectangular stress block, fck ≤ 50
K_LIMIT = 0.167                 # x/d ≤ 0.45 (no redistribution)


@dataclass
class Materials:
    fck: float = 25.0           # MPa, characteristic cylinder strength (C25/30)
    fyk: float = 500.0          # MPa, main bars (B500)
    fywk: float = 500.0         # MPa, links (B500)
    cover_beam: float = 25.0    # nominal cover to links, mm
    cover_column: float = 35.0
    cover_slab: float = 25.0
    agg: float = 20.0

    @property
    def fcd(self) -> float:
        return ALPHA_CC * self.fck / GAMMA_C

    @property
    def fyd(self) -> float:
        return self.fyk / GAMMA_S

    @property
    def fywd(self) -> float:
        return self.fywk / GAMMA_S

    @property
    def fctm(self) -> float:
        """Mean tensile strength, Table 3.1 (fck ≤ 50)."""
        return 0.30 * self.fck ** (2.0 / 3.0)

    # what the shared bar-fitting rules read
    @property
    def fy(self) -> float:
        return self.fyk


def fits(n: int, dia: float, width: float, m: Materials, link: float) -> bool:
    """n bars in one layer across `width`: clear spacing at least max(bar, aggregate + 5, 20 mm) (cl 8.2)."""
    gap = max(dia, m.agg + 5.0, 20.0)
    clear = width - 2 * (m.cover_beam + link)
    return n * dia + (n - 1) * gap <= clear + 1e-6


def beam_bars(as_req: float, width: float, m: Materials, link: float = LINK_DIA, n_min: int = 2) -> Optional[tuple]:
    """Y16, Y20 or Y25, one layer, at least STEEL_MARGIN over what is required (the office's margin)."""
    best = None
    for dia in BEAM_BARS:
        for n in range(n_min, 9):
            a = n * area(dia)
            if a + 1e-6 < as_req + STEEL_MARGIN or not fits(n, dia, width, m, link):
                continue
            if best is None or (a, n) < best[0]:
                best = ((a, n), (n, dia, a))
            break
    return best[1] if best else None


def flexure(M: float, b: float, d: float, m: Materials) -> dict:
    """Singly reinforced rectangular section: K = M/(b d² fck) ≤ K' (x/d ≤ 0.45), z = d/2 (1 + √(1 − 3.53K)) ≤ 0.95d,
    As = M/(fyd z). (The stress block with αcc 0.85.)"""
    Mn = M * 1e6
    K = Mn / (b * d * d * m.fck)
    if K <= K_LIMIT:
        z = min(d / 2 * (1 + math.sqrt(max(1 - 3.53 * K, 0.0))), 0.95 * d)
        return {"K": K, "z": z, "As": Mn / (m.fyd * z), "doubly": False}
    z = d / 2 * (1 + math.sqrt(1 - 3.53 * K_LIMIT))
    return {"K": K, "z": z, "As": K_LIMIT * b * d * d * m.fck / (m.fyd * z), "doubly": True}


def as_min_beam(b: float, d: float, m: Materials) -> float:
    """cl 9.2.1.1: As,min = 0.26 fctm/fyk bt d, not less than 0.0013 bt d."""
    return max(0.26 * m.fctm / m.fyk * b * d, 0.0013 * b * d)


def vrd_c(As: float, b: float, d: float, m: Materials) -> tuple:
    """Shear resistance without shear reinforcement, cl 6.2.2 (6.2a, 6.2b): (VRd,c in kN, k, ρl, vmin)."""
    k = min(1 + math.sqrt(200.0 / d), 2.0)
    rho = min(As / (b * d), 0.02)
    crd = 0.18 / GAMMA_C
    vmin = 0.035 * k ** 1.5 * math.sqrt(m.fck)
    v = max(crd * k * (100 * rho * m.fck) ** (1 / 3), vmin)
    return v * b * d / 1e3, k, rho, vmin


def deflection_limit(rho_req: float, fck: float, K: float, rho_c: float = 0.0) -> float:
    """Basic span/effective depth, expressions 7.16a and 7.16b (σs = 310 MPa basis)."""
    r0 = math.sqrt(fck) * 1e-3
    rho = max(rho_req, 1e-6)
    if rho <= r0:
        return K * (11 + 1.5 * math.sqrt(fck) * r0 / rho + 3.2 * math.sqrt(fck) * (r0 / rho - 1) ** 1.5)
    return K * (11 + 1.5 * math.sqrt(fck) * r0 / (rho - rho_c) + math.sqrt(fck) / 12 * math.sqrt(rho_c / r0))


def design_beam(span: float, b: float, h: float, m_start: float, m_span: float, m_end: float, v_max: float,
                m: Materials, continuous: bool, cantilever: bool = False, suggest: bool = True,
                link_min: float = LINK_MIN_SPACING) -> BeamDesign:
    """span in mm; moments in kNm (hogging at the ends, sagging in the span, as positive numbers); v_max in kN."""
    r = BeamDesign(b=b, h=h)
    link, main = float(LINK_DIA), 20.0
    d = h - m.cover_beam - link - main / 2
    r.d = d
    r.line(f"Section {int(b)} × {int(h)} mm, cover {m.cover_beam:g} mm, d = h − cover − link − φ/2 = {d:.0f} mm")
    r.line(f"fck = {m.fck:g} MPa, fcd = αcc fck/γc = {ALPHA_CC} × {m.fck:g}/{GAMMA_C} = {m.fcd:.2f} MPa, "
           f"fyd = fyk/γs = {m.fyk:g}/{GAMMA_S} = {m.fyd:.0f} MPa (UK NA)")
    as_min = as_min_beam(b, d, m)
    as_max = 0.04 * b * h
    r.line(f"As,min = 0.26 fctm/fyk b d ≥ 0.0013 b d = {as_min:.0f} mm² (cl 9.2.1.1, fctm = {m.fctm:.2f} MPa); "
           f"As,max = 0.04 Ac = {as_max:.0f} mm²")
    worst = 0.0
    picks = {}
    for where, M in (("start", m_start), ("span", m_span), ("end", m_end)):
        M = max(M, 0.0)
        f = flexure(M, b, d, m)
        need = max(f["As"], as_min)
        r.as_req[where] = round(need)
        label = {"start": "Support (start), top", "span": "Span, bottom", "end": "Support (end), top"}[where]
        if M <= 0.01:
            r.line(f"{label}: no moment; minimum steel {as_min:.0f} mm²")
        else:
            r.line(f"{label}: M = {M:.1f} kNm, K = M/(b d² fck) = {f['K']:.3f} {'≤' if not f['doubly'] else '>'} "
                   f"{K_LIMIT}, z = {f['z']:.0f} mm, As = M/(fyd z) = {f['As']:.0f} mm²")
        if f["doubly"]:
            r.fail(f"{label}: K = {f['K']:.3f} exceeds K' = {K_LIMIT} (needs compression steel). Make the beam deeper.")
        worst = max(worst, f["K"] / K_LIMIT)
        if need > as_max:
            r.fail(f"{label}: needs {need:.0f} mm², more than 4% of the section.")
        pick = beam_bars(need, b, m, link)
        if pick is None:
            r.fail(f"{label}: {need:.0f} mm² (+{STEEL_MARGIN:.0f} mm² margin) does not fit in one layer of Y16–Y25 across "
                   f"{int(b)} mm. Deepen or widen the beam.")
            pick = (0, 0, 0.0)
        else:
            r.line(f"    provide {bars_text(pick[0], pick[1])} ({pick[2]:.0f} mm², at least {STEEL_MARGIN:.0f} mm² over "
                   f"the {need:.0f} mm² required)")
        picks[where] = pick
    r.top_start, r.bottom, r.top_end = picks["start"], picks["span"], picks["end"]

    # shear, cl 6.2.2 and 6.2.3 (vertical links, variable strut, cot θ between 1.0 and 2.5)
    z = 0.9 * d
    As_t = max(r.top_start[2], r.top_end[2], 1.0)
    vrdc, k, rho, vmin = vrd_c(As_t, b, d, m)
    nu = 0.6 * (1 - m.fck / 250.0)
    fcd_v = ALPHA_CC_SHEAR * m.fck / GAMMA_C
    vrd_max_25 = b * z * nu * fcd_v / (2.5 + 1 / 2.5) / 1e3
    vrd_max_10 = b * z * nu * fcd_v / 2.0 / 1e3
    r.line(f"Shear: VEd = {v_max:.1f} kN; VRd,c = [0.12 k (100 ρl fck)^(1/3)] b d = {vrdc:.1f} kN "
           f"(k = {k:.2f}, ρl = {rho:.4f}, cl 6.2.2)")
    legs, dia = 2, LINK_DIA
    asw = legs * area(dia)
    s_max = 0.75 * d
    rho_w_min = 0.08 * math.sqrt(m.fck) / m.fywk
    s_min_links = asw / (rho_w_min * b)
    if v_max > vrd_max_10:
        r.fail(f"Shear {v_max:.1f} kN exceeds VRd,max = {vrd_max_10:.1f} kN even at θ = 45°: the section is too small.")
        cot = 1.0
    elif v_max <= vrd_max_25:
        cot = 2.5
    else:
        # the strut angle at which VRd,max = VEd: sin 2θ = 2 VEd / (b z ν fcd)
        s2 = min(2 * v_max * 1e3 / (b * z * nu * fcd_v), 1.0)
        theta = 0.5 * math.asin(s2)
        cot = 1 / math.tan(theta)
    if v_max <= vrdc:
        sv = min(s_max, s_min_links)
        why = f"VEd ≤ VRd,c: minimum links, ρw,min = 0.08√fck/fywk = {rho_w_min:.5f} (cl 9.2.2)"
    else:
        need = v_max * 1e3 / (z * m.fywd * cot)                   # Asw/s, mm²/mm
        sv = min(asw / need, s_max, s_min_links)
        why = (f"VEd > VRd,c: Asw/s = VEd/(z fywd cot θ) = {need:.3f} mm²/mm, cot θ = {cot:.2f} "
               f"(VRd,max = {vrd_max_25 if cot >= 2.5 else v_max:.1f} kN, cl 6.2.3)")
    sv = math.floor(sv / 25.0) * 25.0
    if sv < link_min:
        r.fail(f"Shear needs {dia}mm links closer than {int(link_min)} mm ({max(sv, 0):.0f} mm): deepen or widen the beam.")
        sv = float(link_min)
    r.links = (dia, sv, legs)
    r.line(f"    {why}; provide {dia} mm links at {int(sv)} mm ({legs} legs), spacing ≤ 0.75d = {s_max:.0f} mm")
    worst = max(worst, v_max / vrd_max_10 if vrd_max_10 else 9.99)

    # deflection, cl 7.4.2
    K = 0.4 if cantilever else 1.3 if continuous else 1.0       # Table 7.4N: end span of a continuous beam (1.3)
    As_req, As_prov = r.as_req["span"], r.bottom[2]
    if As_prov <= 0:
        r.line("Deflection: not checked, because the span bars do not fit yet.")
        r.ratio = round(max(worst, 1.01), 2)
        if not r.ok:
            r.suggest = _suggest_beam(span, b, h, m_start, m_span, m_end, v_max, m, continuous, cantilever, link_min) if suggest else None
        return r
    basic = deflection_limit(As_req / (b * d), m.fck, K)
    factor = min(As_prov / As_req, 1.5)                          # 310/σs, UK NA capped at 1.5
    long_span = 7000.0 / span if span > 7000 and not cantilever else 1.0
    allowed = basic * factor * long_span
    actual = span / d
    r.line(f"Deflection: K = {K} (Table 7.4N), basic l/d = {basic:.1f} (expression 7.16), × As,prov/As,req = {factor:.2f}"
           + (f" × 7/l = {long_span:.2f}" if long_span < 1 else "") + f": allowed {allowed:.1f}, actual l/d = {actual:.1f}")
    if actual > allowed:
        r.fail(f"Deflection: span/d = {actual:.1f} exceeds {allowed:.1f}. Make the beam deeper.")
    worst = max(worst, actual / allowed)
    r.ratio = round(worst, 2)
    if not r.ok:
        r.suggest = _suggest_beam(span, b, h, m_start, m_span, m_end, v_max, m, continuous, cantilever, link_min) if suggest else None
    return r


def _suggest_beam(span, b, h, m_start, m_span, m_end, v_max, m, continuous, cantilever, link_min) -> Optional[tuple]:
    for bb, hh in beam_sizes(b, h):
        if (bb, hh) == (b, h):
            continue
        if design_beam(span, bb, hh, m_start, m_span, m_end, v_max, m, continuous, cantilever, suggest=False,
                       link_min=link_min).ok:
            return (int(bb), int(hh))
    return None


# --- columns ----------------------------------------------------------------------------------------------------

def _section_forces(x: float, b: float, h: float, d2: float, As_face: float, m: Materials) -> tuple:
    """(N, M) about the centre for neutral axis depth x: the stress block η fcd over λx, steel elastic-plastic at fyd,
    equal steel in the two faces."""
    d = h - d2
    s = min(LAMBDA * x, h)
    Fc = ETA * m.fcd * b * s
    f1 = max(min(ES * ECU * (x - d2) / x, m.fyd), -m.fyd)
    f2 = max(min(ES * ECU * (x - d) / x, m.fyd), -m.fyd)
    N = Fc + As_face * (f1 + f2)
    M = Fc * (h / 2 - s / 2) + As_face * f1 * (h / 2 - d2) - As_face * f2 * (d - h / 2)
    return N, M


def moment_capacity(N: float, b: float, h: float, d2: float, As_face: float, m: Materials) -> float:
    """MRd (Nmm) with NEd (N) acting, or −1 beyond the squash load."""
    if N > m.fcd * b * h + 2 * As_face * m.fyd:
        return -1.0
    lo, hi = 1.0, 20.0 * h
    for _ in range(80):
        mid = (lo + hi) / 2
        if _section_forces(mid, b, h, d2, As_face, m)[0] < N:
            lo = mid
        else:
            hi = mid
    return _section_forces(hi, b, h, d2, As_face, m)[1]


def _biaxial_a(n_ratio: float) -> float:
    """The exponent a of expression 5.39: 1.0 at NEd/NRd = 0.1, 1.5 at 0.7, 2.0 at 1.0, linear between."""
    if n_ratio <= 0.1:
        return 1.0
    if n_ratio <= 0.7:
        return 1.0 + 0.5 * (n_ratio - 0.1) / 0.6
    return min(1.5 + 0.5 * (n_ratio - 0.7) / 0.3, 2.0)


def design_column(N: float, Mx: float, My: float, b: float, h: float, lo: float, m: Materials,
                  beta_eff: float = 0.85, suggest: bool = True) -> ColumnDesign:
    """N in kN (compression positive); Mx about the h dimension, My about the b dimension (the larger end moments),
    kNm; lo = clear height, mm. Braced frame."""
    r = ColumnDesign(b=b, h=h)
    Mx0, My0 = Mx, My
    link = float(LINK_DIA)
    d2 = m.cover_column + link + 10.0
    Ac = b * h
    r.line(f"Section {int(b)} × {int(h)} mm, cover {m.cover_column:g} mm; NEd = {N:.0f} kN, M0Ed,x = {Mx:.1f} kNm, "
           f"M0Ed,y = {My:.1f} kNm; fcd = {m.fcd:.2f} MPa, fyd = {m.fyd:.0f} MPa")
    l0 = beta_eff * lo
    n = N * 1e3 / (Ac * m.fcd)
    lam_lim = 20 * 0.7 * 1.1 * 0.7 / math.sqrt(max(n, 1e-6))
    lam = {ax: l0 * math.sqrt(12) / dim for ax, dim in (("x", h), ("y", b))}
    r.slender = bool(max(lam.values()) > lam_lim)
    r.line(f"Effective length l0 = {beta_eff} × {lo:.0f} = {l0:.0f} mm (braced); λ = l0√12/h = {lam['x']:.1f} (x), "
           f"{lam['y']:.1f} (y); λlim = 20 A B C/√n = {lam_lim:.1f} with n = NEd/(Ac fcd) = {n:.2f} "
           f"(cl 5.8.3.1, A = 0.7, B = 1.1, C = 0.7): {'slender' if r.slender else 'short'}")
    ei = l0 / 400.0
    moments = {}
    for ax, M0, dim in (("x", Mx, h), ("y", My, b)):
        e0 = max(dim / 30.0, 20.0)
        M = max(M0 + N * ei / 1e3, N * e0 / 1e3)
        line = (f"About {ax}: imperfection ei = l0/400 = {ei:.0f} mm (θi = 1/200, cl 5.2), minimum e0 = max(h/30, 20) = "
                f"{e0:.0f} mm (cl 6.1(4)): M02 = max(M0Ed + NEd ei, NEd e0) = {M:.1f} kNm")
        if lam[ax] > lam_lim:
            dd = dim - d2
            eyd = m.fyd / ES
            beta = 0.35 + m.fck / 200.0 - lam[ax] / 150.0
            kphi = max(1 + beta * 2.0, 1.0)                      # φef taken as 2.0
            curv = kphi * eyd / (0.45 * dd)                      # Kr taken as 1.0
            e2 = curv * l0 ** 2 / 10.0
            M2 = N * e2 / 1e3
            M = M + M2
            line += (f"; nominal curvature (cl 5.8.8): 1/r = Kr Kφ εyd/(0.45d) with Kr = 1, Kφ = {kphi:.2f} (φef = 2), "
                     f"e2 = (1/r) l0²/10 = {e2:.0f} mm, M2 = NEd e2 = {M2:.1f} kNm → MEd = {M:.1f} kNm")
        r.line(line)
        moments[ax] = M
    MEx, MEy = moments["x"], moments["y"]
    as_min = max(0.10 * N * 1e3 / m.fyd, 0.002 * Ac)
    as_max = 0.04 * Ac
    lo_a, hi_a = 0.0, as_max / 2

    def check(As_face):
        Nn = N * 1e3
        mrx = moment_capacity(Nn, b, h, d2, As_face, m)
        mry = moment_capacity(Nn, h, b, d2, As_face, m)
        if mrx <= 0 or mry <= 0:
            return 99.0
        nrd = Ac * m.fcd + 4 * As_face * m.fyd / 2
        a = _biaxial_a(Nn / nrd)
        return (MEx * 1e6 / mrx) ** a + (MEy * 1e6 / mry) ** a
    if check(hi_a) > 1.0:
        r.fail(f"Even 4% steel cannot carry NEd = {N:.0f} kN with MEd = {MEx:.1f} / {MEy:.1f} kNm: enlarge the column.")
        need = as_max
    else:
        for _ in range(60):
            mid = (lo_a + hi_a) / 2
            if check(mid) <= 1.0:
                hi_a = mid
            else:
                lo_a = mid
        need = 2 * hi_a
    need_total = max(need, as_min)
    r.as_req = round(need_total)
    r.line(f"Biaxial bending (expression 5.39): (MEdx/MRdx)^a + (MEdy/MRdy)^a ≤ 1 by strain compatibility needs As = "
           f"{need:.0f} mm²; As,min = max(0.10 NEd/fyd, 0.002 Ac) = {as_min:.0f} mm² (cl 9.5.2) → design {need_total:.0f} mm²")
    best = None
    for dia in COLUMN_BARS:
        for nb in (4, 6, 8, 10, 12):
            a = nb * area(dia)
            if a < need_total:
                continue
            per_side = nb // 4 + 1
            clear = min(b, h) - 2 * (m.cover_column + link)
            if per_side * dia + (per_side - 1) * max(dia, m.agg + 5, 20) > clear:
                continue
            if best is None or a < best[2]:
                best = (nb, dia, a)
            break
    if best is None:
        r.fail(f"{need_total:.0f} mm² of bars do not fit the section.")
        best = (0, 0, 0.0)
    r.bars = best
    if best[2] > as_max:
        r.fail(f"{100 * best[2] / Ac:.1f}% steel exceeds 4% of the section (UK NA, cl 9.5.2): enlarge the column.")
    sv = max(math.floor(min(20 * best[1] if best[1] else 320, min(b, h), 400) / 25.0) * 25.0, LINK_MIN_SPACING)
    r.links = (float(LINK_DIA), sv)
    r.line(f"    provide {bars_text(best[0], best[1])} ({best[2]:.0f} mm², {100 * best[2] / Ac:.1f}%), {int(LINK_DIA)} mm links at "
           f"{int(sv)} mm (≥ φ/4, ≤ min(20φ, b, 400), cl 9.5.3)")
    r.ratio = round(check(max(best[2], 1) / 2), 2) if best[2] else 9.99
    if not r.ok and suggest:
        cur = (min(b, h), max(b, h))
        for sb, sh in column_sizes():
            if sb < cur[0] or sh < cur[1] or (sb, sh) == cur:
                continue
            bb, hh = (sb, sh) if h >= b else (sh, sb)
            if design_column(N, Mx0, My0, bb, hh, lo, m, beta_eff, suggest=False).ok:
                r.suggest = (int(sb), int(sh))
                break
    return r
