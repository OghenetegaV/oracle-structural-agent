"""Oracle Studio — ACI 318-19 Design (SI units)

Purpose:
    The reinforced-concrete design of beams and columns from STAAD.Pro's results to ACI 318-19 in SI units (MPa, mm,
    kN), with Grade 420 steel. Beams: flexure by the equivalent rectangular stress block (0.85f'c over a = β1c,
    εcu = 0.003), designed tension-controlled (φ = 0.90); minimum steel; shear by Vc + Vs with φ = 0.75, the
    section limit and the minimum and maximum spacing of stirrups; deflection by the minimum depth of Table 9.3.1.1,
    and where a member is thinner, by computed deflections (Ie, long-term multiplier) against the limit of Table
    24.2.2. Columns: slenderness of a nonsway (braced) column, moment magnification (cl 6.6.4.5) with the minimum
    moment, the section solved by strain compatibility with φ varying with the tension strain (Table 21.2.2), the
    axial limit 0.80φPo, biaxial bending by Bresler's reciprocal load method.

    Every result carries its calculation as lines, as the BS 8110 and Eurocode 2 engines' do, so the Design step and
    the calculation sheets show it the same way. Same inputs, same outputs as oracle.studio.bs8110 and ec2: the rest
    of Studio does not need to know which code designed a member.

Role in Oracle:
    The ACI 318 engine behind oracle.studio.codes.

Dependencies:
    oracle.studio.bs8110 (the shared result types, bar tables and the office's bar and section choices).

Consumers:
    oracle.studio.codes, design, aci_slab, aci_stair, aci_foundation, tests.

Status:
    Oracle Studio (design codes, ACI 318-19 SI: every element).

Migration/Notes:
    Clause, table and equation numbers are written from knowledge of ACI 318-19 (SI edition, ACI 318M-19) and are to
    be checked against the office's copy. Normalweight concrete (λ = 1.0). Rectangular sections only (a flanged
    section would need less steel; rectangular is conservative). Beams are designed tension-controlled, without
    compression steel: a beam that would need more is made deeper, as the office does under BS 8110. The office's
    bar and section choices are kept: 16–25 mm main bars, 10 mm stirrups and ties, standard beam and column sizes,
    the 100 mm² margin, 4% steel at most in a column (ACI permits 8%; 4% leaves room at the laps).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

from .bs8110 import (BEAM_BARS, COLUMN_BARS, LINK_DIA, LINK_MIN_SPACING, STEEL_MARGIN, BeamDesign, ColumnDesign, area,
                     bars_text, beam_sizes, column_sizes)

CODE = "aci318"
NAME = "ACI 318-19 (SI)"
ES = 200000.0
ECU = 0.003                     # cl 22.2.2.1
PHI_FLEX = 0.90                 # tension-controlled, Table 21.2.2
PHI_COMP = 0.65                 # compression-controlled, tied, Table 21.2.2
PHI_SHEAR = 0.75                # Table 21.2.1
LAMBDA = 1.0                    # normalweight concrete
XI = 2.0                        # time-dependent factor, sustained loads 5 years or more (cl 24.2.4.1.3)
DEFLECTION_LIMIT = 240          # l/240, Table 24.2.2 (nonstructural elements not likely to be damaged)


@dataclass
class Materials:
    """The basis fields are shared with Eurocode 2: fck holds f'c, fyk fy and fywk fyt."""
    fck: float = 25.0           # MPa, f'c, specified cylinder strength
    fyk: float = 420.0          # MPa, fy, main bars (Grade 420)
    fywk: float = 420.0         # MPa, fyt, stirrups and ties (Grade 420)
    cover_beam: float = 40.0    # clear cover to stirrups, mm
    cover_column: float = 40.0
    cover_slab: float = 20.0
    agg: float = 20.0

    @property
    def fc(self) -> float:
        return self.fck

    @property
    def fy(self) -> float:
        return self.fyk

    @property
    def fyt(self) -> float:
        """fyt for shear design, at most 420 MPa (cl 20.2.2.4)."""
        return min(self.fywk, 420.0)

    @property
    def sqrt_fc(self) -> float:
        """√f'c, at most 8.3 MPa for shear and development (cl 22.5.3.1, cl 25.4.1.4)."""
        return min(math.sqrt(self.fck), 8.3)

    @property
    def beta1(self) -> float:
        """β1, Table 22.2.2.4.3: 0.85 to 28 MPa, less 0.05 per 7 MPa, not less than 0.65."""
        return max(min(0.85 - 0.05 * (self.fck - 28.0) / 7.0, 0.85), 0.65)

    @property
    def eps_ty(self) -> float:
        return self.fy / ES

    @property
    def Ec(self) -> float:
        """Ec = 4700√f'c, normalweight concrete (cl 19.2.2.1)."""
        return 4700.0 * math.sqrt(self.fck)

    @property
    def fr(self) -> float:
        """Modulus of rupture fr = 0.62λ√f'c (cl 19.2.3.1)."""
        return 0.62 * LAMBDA * math.sqrt(self.fck)

    # what the shared code reads under another code's name
    @property
    def fyd(self) -> float:
        return self.fy

    @property
    def fctm(self) -> float:
        return self.fr


def fits(n: int, dia: float, width: float, m: Materials, link: float) -> bool:
    """n bars in one layer across `width`: clear spacing at least max(25 mm, db, 4/3 dagg) (cl 25.2.1)."""
    gap = max(25.0, dia, 4.0 / 3.0 * m.agg)
    clear = width - 2 * (m.cover_beam + link)
    return n * dia + (n - 1) * gap <= clear + 1e-6


def beam_bars(as_req: float, width: float, m: Materials, link: float = LINK_DIA, n_min: int = 2) -> Optional[tuple]:
    """16, 20 or 25 mm bars, one layer, at least STEEL_MARGIN over what is required (the office's margin)."""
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


def c_limit(m: Materials) -> float:
    """c/dt of a tension-controlled section: εt ≥ εty + 0.003 (Table 21.2.2)."""
    return ECU / (ECU + m.eps_ty + 0.003)


def flexure(M: float, b: float, d: float, m: Materials) -> dict:
    """Singly reinforced rectangular section, tension-controlled (φ = 0.90): Rn = Mu/(φ b d²), ρ = 0.85f'c/fy
    (1 − √(1 − 2Rn/(0.85f'c))), As = ρ b d; a = As fy/(0.85 f'c b), c = a/β1, εt = 0.003(d − c)/c. "doubly" when
    the section cannot be tension-controlled without compression steel (make it deeper). "K" is c/d over its
    tension-controlled limit (≤ 1 passes), for the callers that check a ratio."""
    Mn = max(M, 0.0) * 1e6
    Rn = Mn / (PHI_FLEX * b * d * d)
    root = 1 - 2 * Rn / (0.85 * m.fc)
    lim = c_limit(m)
    if root < 0:
        c = lim * d
        a = m.beta1 * c
        As = 0.85 * m.fc * a * b / m.fy
        return {"Rn": Rn, "As": As, "a": a, "c": c, "et": ECU * (d - c) / c, "z": d - a / 2, "K": 9.99, "doubly": True}
    rho = 0.85 * m.fc / m.fy * (1 - math.sqrt(root))
    As = rho * b * d
    a = As * m.fy / (0.85 * m.fc * b)
    c = a / m.beta1
    et = ECU * (d - c) / c if c > 0 else 1.0
    ratio = (c / d) / lim
    return {"Rn": Rn, "As": As, "a": a, "c": c, "et": et, "z": d - a / 2, "K": ratio, "doubly": ratio > 1.0 + 1e-9}


def as_min_beam(b: float, d: float, m: Materials) -> float:
    """cl 9.6.1.2: As,min = max(0.25√f'c/fy, 1.4/fy) bw d."""
    return max(0.25 * math.sqrt(m.fc) / m.fy, 1.4 / m.fy) * b * d


def as_min_slab(b: float, h: float, m: Materials) -> float:
    """Slabs (cl 7.6.1.1, cl 8.6.1.1) and shrinkage and temperature steel (cl 24.4.3.2): 0.0020Ag below Grade 420, else
    the greater of 0.0018 × 420/fy Ag and 0.0014Ag."""
    if m.fy < 420:
        return 0.0020 * b * h
    return max(0.0018 * 420.0 / m.fy, 0.0014) * b * h


def lambda_s(d: float) -> float:
    """The size effect factor λs = √(2/(1 + 0.004d)) ≤ 1 (cl 22.5.5.1.3)."""
    return min(math.sqrt(2.0 / (1.0 + 0.004 * d)), 1.0)


def vc(As: float, b: float, d: float, m: Materials, links: bool = False) -> tuple:
    """One-way shear strength of the concrete, Vc (kN), and how it was found, Table 22.5.5.1: with at least the minimum
    shear reinforcement (a) 0.17λ√f'c bw d; without it (c) 0.66 λs λ ρw^(1/3) √f'c bw d; at most 0.42λ√f'c bw d."""
    rho = max(As, 0.0) / (b * d)
    top = 0.42 * LAMBDA * m.sqrt_fc * b * d / 1e3
    if links:
        return 0.17 * LAMBDA * m.sqrt_fc * b * d / 1e3, "0.17λ√f'c bw d"
    ls = lambda_s(d)
    v = 0.66 * ls * LAMBDA * rho ** (1 / 3) * m.sqrt_fc * b * d / 1e3
    return min(v, top), f"0.66 λs λ ρw^(1/3) √f'c bw d, λs = {ls:.2f}, ρw = {rho:.4f}"


def punching_vc(m: Materials, d: float, bo: float, beta: float = 1.0, alpha_s: float = 40.0) -> float:
    """Two-way shear stress of the concrete vc (MPa), cl 22.6.5.2: the least of 0.33 λs λ√f'c, (0.17 + 0.33/β) λs λ√f'c
    and (0.17 + 0.083 αs d/bo) λs λ√f'c; αs = 40 interior, 30 edge, 20 corner columns."""
    ls = lambda_s(d)
    k = ls * LAMBDA * m.sqrt_fc
    return min(0.33 * k, (0.17 + 0.33 / max(beta, 1.0)) * k, (0.17 + 0.083 * alpha_s * d / bo) * k)


# --- deflection -----------------------------------------------------------------------------------------------------

def min_depth_factor(m: Materials) -> float:
    """The minimum depths of Tables 7.3.1.1 and 9.3.1.1 are for fy = 420; for other fy × (0.4 + fy/700)."""
    return 0.4 + m.fy / 700.0


def beam_min_depth(span: float, continuous: bool, cantilever: bool, m: Materials, ends: Optional[int] = None) -> tuple:
    """Table 9.3.1.1 (beams not supporting or attached to partitions likely to be damaged): (h_min, divisor, what)."""
    if cantilever:
        k, what = 8.0, "cantilever"
    else:
        n = ends if ends is not None else (1 if continuous else 0)
        k, what = {0: (16.0, "simply supported"), 1: (18.5, "one end continuous"), 2: (21.0, "both ends continuous")}[n]
    return span / k * min_depth_factor(m), k, what


def slab_min_depth(span: float, ends: int, cantilever: bool, m: Materials) -> tuple:
    """Table 7.3.1.1 (one-way slabs): (h_min, divisor, what)."""
    if cantilever:
        k, what = 10.0, "cantilever"
    else:
        k, what = {0: (20.0, "simply supported"), 1: (24.0, "one end continuous"), 2: (28.0, "both ends continuous")}[ends]
    return span / k * min_depth_factor(m), k, what


def two_way_min_depth(ln_long: float, beta: float, m: Materials) -> float:
    """Table 8.3.1.2, slabs with beams between supports on all sides, αfm > 2.0: h = ln(0.8 + fy/1400)/(36 + 9β), at
    least 90 mm (ln the clear span in the long direction, β the ratio of the clear spans)."""
    return max(ln_long * (0.8 + m.fy / 1400.0) / (36.0 + 9.0 * beta), 90.0)


def cracked_inertia(b: float, h: float, d: float, As: float, m: Materials) -> tuple:
    """(Ig, Icr, Mcr in kNm): Ig = bh³/12; Icr of the cracked transformed section, n = Es/Ec; Mcr = fr Ig/yt."""
    Ig = b * h ** 3 / 12.0
    n = ES / m.Ec
    rho_n = max(As, 1e-6) / (b * d) * n
    k = math.sqrt(2 * rho_n + rho_n ** 2) - rho_n
    Icr = b * (k * d) ** 3 / 3.0 + n * As * (d - k * d) ** 2
    Mcr = m.fr * Ig / (h / 2.0) / 1e6
    return Ig, Icr, Mcr


def effective_inertia(Ig: float, Icr: float, Mcr: float, Ma: float) -> float:
    """Ie, cl 24.2.3.5: Ig where Ma ≤ (2/3)Mcr, else Icr / (1 − ((2/3)Mcr/Ma)² (1 − Icr/Ig))."""
    if Ma <= 2.0 / 3.0 * Mcr:
        return Ig
    return min(Icr / (1 - (2.0 / 3.0 * Mcr / Ma) ** 2 * (1 - Icr / Ig)), Ig)


def deflection(span: float, b: float, h: float, d: float, As: float, m: Materials, m_mid: float, m_ends: tuple,
               sustained: float, cantilever: bool = False) -> dict:
    """Computed deflection (cl 24.2): the immediate deflection under the service moments, Δi = 5l²(Mm − 0.1(M1 + M2))
    /(48 Ec Ie) (l²M/(4 Ec Ie) for a cantilever), Ie from the service midspan moment; the long-term part λΔ = ξ/(1 +
    50ρ') = 2.0 on the sustained share; the total against l/240 (Table 24.2.2). Moments in kNm (service), sustained
    the share of the service load that is permanent."""
    Ig, Icr, Mcr = cracked_inertia(b, h, d, As, m)
    Ma = max(m_mid, 1e-6)
    Ie = effective_inertia(Ig, Icr, Mcr, Ma)
    if cantilever:
        di = span ** 2 * Ma * 1e6 / (4.0 * m.Ec * Ie)
    else:
        Mnet = max(Ma - 0.1 * sum(m_ends), 0.0)
        di = 5.0 * span ** 2 * Mnet * 1e6 / (48.0 * m.Ec * Ie)
    lam = XI / (1 + 50 * 0.0)
    total = di * (1 + lam * sustained)
    return {"Ig": Ig, "Icr": Icr, "Mcr": Mcr, "Ma": Ma, "Ie": Ie, "di": di, "lam": lam, "total": total,
            "limit": span / DEFLECTION_LIMIT, "ok": total <= span / DEFLECTION_LIMIT}


# --- beams ----------------------------------------------------------------------------------------------------------

SERVICE_FACTOR = 1.4            # beams: the service moment taken as Mu/1.4 for computed deflections
BEAM_SUSTAINED = 1.0            # and all of it sustained (conservative)


def design_beam(span: float, b: float, h: float, m_start: float, m_span: float, m_end: float, v_max: float,
                m: Materials, continuous: bool, cantilever: bool = False, suggest: bool = True,
                link_min: float = LINK_MIN_SPACING) -> BeamDesign:
    """span in mm; moments in kNm (hogging at the ends, sagging in the span, as positive numbers); v_max in kN."""
    r = BeamDesign(b=b, h=h)
    link, main = float(LINK_DIA), 20.0
    d = h - m.cover_beam - link - main / 2
    r.d = d
    r.line(f"Section {int(b)} × {int(h)} mm, cover {m.cover_beam:g} mm, d = h − cover − stirrup − db/2 = {d:.0f} mm")
    r.line(f"f'c = {m.fc:g} MPa, fy = {m.fy:g} MPa, fyt = {m.fyt:g} MPa; β1 = {m.beta1:.2f} (Table 22.2.2.4.3); "
           f"tension-controlled when εt is at least εty + 0.003 = {m.eps_ty + 0.003:.4f}, so c/d at most "
           f"{c_limit(m):.3f} (Table 21.2.2), "
           f"φ = {PHI_FLEX}")
    as_min = as_min_beam(b, d, m)
    as_max = 0.04 * b * h
    r.line(f"As,min = max(0.25√f'c/fy, 1.4/fy) bw d = {as_min:.0f} mm² (cl 9.6.1.2); the office's As,max = 0.04 bh "
           f"= {as_max:.0f} mm²")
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
            r.line(f"{label}: Mu = {M:.1f} kNm, Rn = Mu/(φ b d²) = {f['Rn']:.2f} MPa, As = ρ b d = {f['As']:.0f} mm², "
                   f"c/d = {f['c'] / d:.3f} {'≤' if not f['doubly'] else '>'} {c_limit(m):.3f}")
        if f["doubly"]:
            r.fail(f"{label}: Mu = {M:.1f} kNm cannot be carried tension-controlled without compression steel. Make the "
                   "beam deeper.")
        worst = max(worst, f["K"])
        if need > as_max:
            r.fail(f"{label}: needs {need:.0f} mm², more than 4% of the section.")
        pick = beam_bars(need, b, m, link)
        if pick is None:
            r.fail(f"{label}: {need:.0f} mm² (+{STEEL_MARGIN:.0f} mm² margin) does not fit in one layer of 16–25 mm bars "
                   f"across {int(b)} mm. Deepen or widen the beam.")
            pick = (0, 0, 0.0)
        else:
            r.line(f"    provide {bars_text(pick[0], pick[1])} ({pick[2]:.0f} mm², at least {STEEL_MARGIN:.0f} mm² over "
                   f"the {need:.0f} mm² required)")
        picks[where] = pick
    r.top_start, r.bottom, r.top_end = picks["start"], picks["span"], picks["end"]

    # shear, cl 9.5, cl 22.5, cl 9.6.3, cl 9.7.6 (vertical two-leg stirrups)
    vcap, how = vc(0.0, b, d, m, links=True)
    vs_max = 0.66 * m.sqrt_fc * b * d / 1e3
    legs, dia = 2, LINK_DIA
    av = legs * area(dia)
    av_min = max(0.062 * math.sqrt(m.fc), 0.35) * b / m.fyt            # Av,min/s, mm²/mm (cl 9.6.3.4)
    r.line(f"Shear: Vu = {v_max:.1f} kN; Vc = {how} = {vcap:.1f} kN (Table 22.5.5.1, with at least the minimum "
           f"stirrups), φ = {PHI_SHEAR}")
    if v_max > PHI_SHEAR * (vcap + vs_max):
        r.fail(f"Shear {v_max:.1f} kN exceeds φ(Vc + 0.66√f'c bw d) = {PHI_SHEAR * (vcap + vs_max):.1f} kN (cl 22.5.1.2): "
               "the section is too small.")
    vs = max(v_max / PHI_SHEAR - vcap, 0.0)
    close = vs > 0.33 * m.sqrt_fc * b * d / 1e3
    s_max = min(d / 4, 300.0) if close else min(d / 2, 600.0)
    need = vs * 1e3 / (m.fyt * d)                                      # Av/s, mm²/mm (cl 22.5.8.5.3)
    if vs <= 0:
        why = f"Vu ≤ φVc: minimum stirrups, Av,min/s = max(0.062√f'c, 0.35) bw/fyt = {av_min:.3f} mm²/mm (cl 9.6.3.4)"
    else:
        why = (f"Vs = Vu/φ − Vc = {vs:.1f} kN, Av/s = Vs/(fyt d) = {need:.3f} mm²/mm (cl 22.5.8.5.3), at least "
               f"Av,min/s = {av_min:.3f}")
    s_strength = math.floor(av / max(need, av_min) / 25.0) * 25.0
    sv = math.floor(min(s_strength, s_max) / 25.0) * 25.0
    by_rule = ""
    if s_strength < link_min:
        r.fail(f"Shear needs {dia}mm stirrups closer than {int(link_min)} mm ({max(s_strength, 0):.0f} mm): deepen or "
               "widen the beam.")
        sv = float(link_min)
    elif sv < link_min:
        # the code's maximum spacing, not the shear, brings them closer than the office's usual spacing: the code governs
        by_rule = (f" (closer than the office's usual {int(link_min)} mm because the code's maximum spacing governs at "
                   "this depth, not the shear)")
    r.links = (dia, sv, legs)
    r.line(f"    {why}; provide {dia} mm stirrups at {int(sv)} mm ({legs} legs), spacing ≤ "
           f"{'d/4 and 300' if close else 'd/2 and 600'} = {s_max:.0f} mm (cl 9.7.6.2.2){by_rule}")
    worst = max(worst, v_max / (PHI_SHEAR * (vcap + vs_max)))

    # deflection, cl 9.3.1.1, else computed (cl 24.2)
    if r.bottom[2] <= 0:
        r.line("Deflection: not checked, because the span bars do not fit yet.")
        r.ratio = round(max(worst, 1.01), 2)
        if not r.ok:
            r.suggest = _suggest_beam(span, b, h, m_start, m_span, m_end, v_max, m, continuous, cantilever, link_min) if suggest else None
        return r
    ends = 0 if cantilever else (int(m_start > 0.01) + int(m_end > 0.01)) if continuous else 0
    hmin, k, what = beam_min_depth(span, continuous, cantilever, m, ends)
    fy_note = f" × (0.4 + fy/700) = {min_depth_factor(m):.2f}" if abs(m.fy - 420.0) > 1e-6 else ""
    if h >= hmin:
        r.line(f"Deflection: minimum depth l/{k:g}{fy_note} ({what}, Table 9.3.1.1) = {hmin:.0f} mm ≤ h = {h:.0f} mm")
        worst = max(worst, hmin / h)
    else:
        ms = m_span / SERVICE_FACTOR
        ends_m = (0.0, 0.0) if cantilever else (m_start / SERVICE_FACTOR, m_end / SERVICE_FACTOR)
        m_mid = max(m_start, m_end) / SERVICE_FACTOR if cantilever else ms
        f = deflection(span, b, h, d, r.bottom[2], m, m_mid, ends_m, BEAM_SUSTAINED, cantilever)
        r.line(f"Deflection: h = {h:.0f} mm is less than l/{k:g}{fy_note} = {hmin:.0f} mm ({what}, Table 9.3.1.1), so it "
               f"is computed (cl 24.2): service moment Ma = Mu/{SERVICE_FACTOR} = {f['Ma']:.1f} kNm, all sustained; "
               f"Mcr = fr Ig/yt = {f['Mcr']:.1f} kNm, Ie = {f['Ie'] / 1e6:.0f} × 10⁶ mm⁴ (cl 24.2.3.5); Δi = "
               f"{f['di']:.1f} mm, λΔ = ξ/(1 + 50ρ') = {f['lam']:.1f}: Δ = {f['total']:.1f} mm against l/{DEFLECTION_LIMIT} = "
               f"{f['limit']:.1f} mm (Table 24.2.2)")
        if not f["ok"]:
            r.fail(f"Deflection: {f['total']:.1f} mm exceeds l/{DEFLECTION_LIMIT} = {f['limit']:.1f} mm. Make the beam deeper.")
        worst = max(worst, f["total"] / f["limit"])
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

def phi_of(et: float, m: Materials) -> float:
    """φ by the net tensile strain, Table 21.2.2 (tied): 0.65 to εty, 0.90 from εty + 0.003, linear between."""
    if et <= m.eps_ty:
        return PHI_COMP
    if et >= m.eps_ty + 0.003:
        return PHI_FLEX
    return PHI_COMP + 0.25 * (et - m.eps_ty) / 0.003


def _section(c: float, b: float, h: float, d2: float, As_face: float, m: Materials) -> tuple:
    """(Pn, Mn, εt) for neutral axis depth c: 0.85f'c over a = β1c (cl 22.2.2.4.1), the steel elastic-plastic at fy,
    equal steel in the two faces, the concrete the compression steel displaces deducted."""
    d = h - d2
    a = min(m.beta1 * c, h)
    Cc = 0.85 * m.fc * b * a
    e1 = ECU * (c - d2) / c
    e2 = ECU * (c - d) / c                       # negative in tension
    f1 = max(min(ES * e1, m.fy), -m.fy)
    f2 = max(min(ES * e2, m.fy), -m.fy)
    if a > d2:
        f1 -= 0.85 * m.fc
    if a > d:
        f2 -= 0.85 * m.fc
    P = Cc + As_face * (f1 + f2)
    M = Cc * (h / 2 - a / 2) + As_face * f1 * (h / 2 - d2) - As_face * f2 * (d - h / 2)
    return P, M, -e2


def po(b: float, h: float, Ast: float, m: Materials) -> float:
    """Po = 0.85f'c(Ag − Ast) + fy Ast (cl 22.4.2.2), N."""
    return 0.85 * m.fc * (b * h - Ast) + m.fy * Ast


def moment_capacity(Pu: float, b: float, h: float, d2: float, As_face: float, m: Materials) -> float:
    """φMn (Nmm) with Pu (N) acting, φ by the tension strain at that state; −1 beyond 0.80φPo (cl 22.4.2.1)."""
    if Pu > 0.80 * PHI_COMP * po(b, h, 2 * As_face, m):
        return -1.0
    lo, hi = 1.0, 20.0 * h

    def phiP(c):
        P, M, et = _section(c, b, h, d2, As_face, m)
        return phi_of(et, m) * P
    for _ in range(80):
        mid = (lo + hi) / 2
        if phiP(mid) < Pu:
            lo = mid
        else:
            hi = mid
    P, M, et = _section(hi, b, h, d2, As_face, m)
    return phi_of(et, m) * M


def axial_at(e: float, b: float, h: float, d2: float, As_face: float, m: Materials) -> float:
    """φPn (N) of the section loaded at eccentricity e (mm) about one axis, by strain compatibility, capped at
    0.80φPo."""
    cap = 0.80 * PHI_COMP * po(b, h, 2 * As_face, m)
    if e <= 1e-6:
        return cap
    lo, hi = 1.0, 20.0 * h
    for _ in range(80):
        mid = (lo + hi) / 2
        P, M, _ = _section(mid, b, h, d2, As_face, m)
        if P <= 0 or M / P > e:
            lo = mid
        else:
            hi = mid
    P, M, et = _section(hi, b, h, d2, As_face, m)
    return min(phi_of(et, m) * max(P, 0.0), cap)


def magnifier(Pu: float, M2: float, b: float, dim: float, klu: float, m: Materials, cm: float = 1.0,
              beta_dns: float = 0.6) -> tuple:
    """Nonsway moment magnification, cl 6.6.4.5: δ = Cm/(1 − Pu/(0.75Pc)) ≥ 1, Pc = π²(EI)eff/(klu)², (EI)eff =
    0.4EcIg/(1 + βdns) (cl 6.6.4.4.4); M2,min = Pu(15 + 0.03h) (cl 6.6.4.5.4). Returns (Mc kNm, δ, Pc kN, M2,min kNm),
    δ = inf where Pu ≥ 0.75Pc."""
    Ig = b * dim ** 3 / 12.0
    ei = 0.4 * m.Ec * Ig / (1 + beta_dns)
    Pc = math.pi ** 2 * ei / klu ** 2 / 1e3
    m2min = Pu * (15.0 + 0.03 * dim) / 1e3
    if Pu >= 0.75 * Pc:
        return float("inf"), float("inf"), Pc, m2min
    delta = max(cm / (1 - Pu / (0.75 * Pc)), 1.0)
    return delta * max(M2, m2min), delta, Pc, m2min


def design_column(N: float, Mx: float, My: float, b: float, h: float, lo: float, m: Materials,
                  beta_eff: float = 0.85, suggest: bool = True, m1m2: tuple = (-1.0, -1.0)) -> ColumnDesign:
    """N in kN (compression positive); Mx about the h dimension, My about the b dimension (the larger end moments),
    kNm; lo = clear height (lu), mm. Nonsway (braced) frame: k = 1.0 (cl 6.6.4.4.3); `beta_eff` is the BS 8110 and
    Eurocode effective length factor and is not used. m1m2: M1/M2 about x and y, negative in single curvature and
    positive in double (from STAAD's end moments, oracle.studio.design); −1 (single curvature with equal end
    moments, the worst case) where they are not known."""
    r = ColumnDesign(b=b, h=h)
    Mx0, My0 = Mx, My
    link = float(LINK_DIA)
    d2 = m.cover_column + link + 10.0
    Ag = b * h
    r.line(f"Section {int(b)} × {int(h)} mm, cover {m.cover_column:g} mm; Pu = {N:.0f} kN, Mu,x = {Mx:.1f} kNm, "
           f"Mu,y = {My:.1f} kNm; f'c = {m.fc:g} MPa, fy = {m.fy:g} MPa")
    k = 1.0
    klu = k * lo
    ratio = {"x": max(min(m1m2[0], 1.0), -1.0) + 0.0, "y": max(min(m1m2[1], 1.0), -1.0) + 0.0}
    limit = {ax: min(34 + 12 * ratio[ax], 40.0) for ax in ratio}
    slr = {ax: klu / (0.3 * dim) for ax, dim in (("x", h), ("y", b))}
    r.slender = any(slr[ax] > limit[ax] for ax in slr)
    r.line(f"Slenderness (nonsway): k = 1.0 (cl 6.6.4.4.3), lu = {lo:.0f} mm, r = 0.3h (cl 6.2.5.2): klu/r = "
           f"{slr['x']:.1f} (x), {slr['y']:.1f} (y); M1/M2 = {ratio['x']:.2f}, {ratio['y']:.2f} (negative in single "
           f"curvature), so the limit 34 + 12(M1/M2), at most 40, is {limit['x']:.0f} (x), {limit['y']:.0f} (y) "
           f"(cl 6.2.5.1): {'slender' if r.slender else 'short'}")
    moments = {}
    for ax, M0, dim in (("x", Mx, h), ("y", My, b)):
        if slr[ax] > limit[ax]:
            width = b if ax == "x" else h
            cm = 0.6 - 0.4 * ratio[ax]
            Mc, delta, Pc, m2min = magnifier(N, M0, width, dim, klu, m, cm=cm)
            if math.isinf(Mc):
                r.line(f"About {ax}: Pu ≥ 0.75Pc = {0.75 * Pc:.0f} kN: the column would buckle")
                r.fail(f"Pu = {N:.0f} kN reaches 0.75Pc = {0.75 * Pc:.0f} kN about {ax} (cl 6.6.4.5): enlarge the column.")
                Mc = M0
            else:
                r.line(f"About {ax}: (EI)eff = 0.4EcIg/(1 + βdns), βdns = 0.6, Ec = 4700√f'c = {m.Ec:.0f} MPa; Pc = "
                       f"π² (EI)eff / (klu)² = {Pc:.0f} kN; Cm = 0.6 − 0.4(M1/M2) = {cm:.2f} (cl 6.6.4.5.3); δ = Cm/(1 − Pu/(0.75Pc)) = "
                       f"{delta:.2f}; M2,min = "
                       f"Pu(15 + 0.03h) = {m2min:.1f} kNm (cl 6.6.4.5.4): Mc = δM2 = {Mc:.1f} kNm")
                if Mc > 1.4 * max(M0, m2min) + 1e-6:
                    r.fail(f"About {ax}: the second-order moment {Mc:.1f} kNm exceeds 1.4 × the first-order moment "
                           f"(cl 6.2.6): enlarge the column.")
            moments[ax] = Mc
        else:
            moments[ax] = M0
    MEx, MEy = moments["x"], moments["y"]
    Pn_N = N * 1e3
    as_min = 0.01 * Ag
    as_max = 0.04 * Ag

    def check(As_face):
        Ast = 2 * As_face                           # all the bars: each axis takes them as two equal faces
        cap0 = 0.80 * PHI_COMP * po(b, h, Ast, m)
        if Pn_N > cap0:
            return 99.0
        mrx = moment_capacity(Pn_N, b, h, d2, As_face, m)
        mry = moment_capacity(Pn_N, h, b, d2, As_face, m)
        if mrx <= 0 or mry <= 0:
            return 99.0
        if MEx < 1e-6 or MEy < 1e-6 or Pn_N < 0.1 * m.fc * Ag:
            return MEx * 1e6 / mrx + MEy * 1e6 / mry
        px = axial_at(MEx * 1e6 / Pn_N, b, h, d2, As_face, m)
        py = axial_at(MEy * 1e6 / Pn_N, h, b, d2, As_face, m)
        p0 = PHI_COMP * po(b, h, Ast, m)
        if px <= 0 or py <= 0:
            return 99.0
        inv = 1 / px + 1 / py - 1 / p0
        return Pn_N * inv if inv > 0 else 99.0
    lo_a, hi_a = 0.0, as_max / 2
    if check(hi_a) > 1.0:
        r.fail(f"Even 4% steel cannot carry Pu = {N:.0f} kN with Mu = {MEx:.1f} / {MEy:.1f} kNm: enlarge the column.")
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
    r.line(f"Biaxial bending by Bresler's reciprocal load method, 1/Pn = 1/Pnx + 1/Pny − 1/Po (the linear moment "
           f"interaction below 0.1f'cAg), each by strain compatibility (0.85f'c over a = β1c, εcu = 0.003, φ by εt, "
           f"Table 21.2.2), Pu ≤ 0.80φPo (cl 22.4.2.1): needs Ast = {need:.0f} mm²; Ast,min = 0.01Ag = {as_min:.0f} mm² "
           f"(cl 10.6.1.1) → design {need_total:.0f} mm²")
    best = None
    for dia in COLUMN_BARS:
        for nb in (4, 6, 8, 10, 12):
            a = nb * area(dia)
            if a < need_total:
                continue
            per_side = nb // 4 + 1
            clear = min(b, h) - 2 * (m.cover_column + link)
            if per_side * dia + (per_side - 1) * max(40.0, 1.5 * dia, 4.0 / 3.0 * m.agg) > clear:
                continue
            if best is None or a < best[2]:
                best = (nb, dia, a)
            break
    if best is None:
        r.fail(f"{need_total:.0f} mm² of bars do not fit the section (clear spacing ≥ max(40, 1.5db), cl 25.2.3).")
        best = (0, 0, 0.0)
    r.bars = best
    if best[2] > as_max:
        r.fail(f"{100 * best[2] / Ag:.1f}% steel is more than the office's 4% (ACI permits 8%, cl 10.6.1.1; 4% leaves "
               "room at the laps): enlarge the column.")
    sv = max(math.floor(min(16 * best[1] if best[1] else 256, 48 * LINK_DIA, min(b, h)) / 25.0) * 25.0, LINK_MIN_SPACING)
    r.links = (float(LINK_DIA), sv)
    r.line(f"    provide {bars_text(best[0], best[1])} ({best[2]:.0f} mm², {100 * best[2] / Ag:.1f}%), {int(LINK_DIA)} mm ties at "
           f"{int(sv)} mm (≤ min(16db, 48 dtie, least dimension), cl 25.7.2.1)")
    r.ratio = round(check(max(best[2], 1) / 2), 2) if best[2] else 9.99
    if not r.ok and suggest:
        cur = (min(b, h), max(b, h))
        for sb, sh in column_sizes():
            if sb < cur[0] or sh < cur[1] or (sb, sh) == cur:
                continue
            bb, hh = (sb, sh) if h >= b else (sh, sb)
            if design_column(N, Mx0, My0, bb, hh, lo, m, beta_eff, suggest=False, m1m2=m1m2).ok:
                r.suggest = (int(sb), int(sh))
                break
    return r
