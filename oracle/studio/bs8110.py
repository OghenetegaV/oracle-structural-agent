"""Oracle Studio — BS 8110-1:1997 Design

Purpose:
    The reinforced-concrete design Oracle does from STAAD.Pro's analysis results, to BS 8110-1:1997
    (with Amendment 3, 2005: steel partial factor 1.15, so 0.87 fy). Beams: flexure (singly or doubly
    reinforced, cl 3.4.4.4), shear links (cl 3.4.5, Table 3.8), span/effective-depth deflection check
    (cl 3.4.6, Tables 3.9 and 3.10), bar selection that fits the width. Columns: short or slender
    (cl 3.8.1.3, 3.8.3), minimum eccentricity (cl 3.8.2.4), biaxial bending by the enhanced-moment method
    (cl 3.8.4.5, Table 3.22), and the section solved by strain compatibility (cl 3.8.2.1 with the
    rectangular stress block of cl 3.4.4.4). Slabs: the load each supporting beam takes from a two-way
    panel (Table 3.15).

    Every result carries its calculation as plain lines ("K = M / (fcu b d²) = 0.114 < 0.156, singly
    reinforced"), so an engineer can check each step.

Role in Oracle:
    Oracle Studio's design engine. It has no knowledge of STAAD, the GA or the interface: numbers in,
    numbers and bars out.

Dependencies:
    Standard library.

Consumers:
    oracle.studio.design, oracle.studio.staad_model (slab loads), tests.

Status:
    Oracle Studio (design phase 1: beams and columns).

Migration/Notes:
    Rectangular beam sections only (a flanged T or L section would need less steel; rectangular is
    conservative). Pattern loading is not modelled, only 1.4Gk + 1.6Qk on all spans.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

BARS = (10, 12, 16, 20, 25, 32)
LINKS = (8, 10, 12)
# the office's bar choices
BEAM_BARS = (16, 20, 25)            # beam longitudinal bars
COLUMN_BARS = (16, 20, 25)          # column longitudinal bars
LINK_DIA = 10                       # links in beams and columns
LINK_MIN_SPACING = 175              # never closer: a section that needs closer links is made bigger
LINK_EXCEPTION_SPACING = 150        # allowed only where the engineer agrees, beam by beam
STEEL_MARGIN = 100.0                # mm²: beam steel provided exceeds the steel required by at least this much
ES = 200000.0
ECU = 0.0035


def area(dia: float) -> float:
    return math.pi * dia * dia / 4.0


@dataclass
class Materials:
    fcu: float = 25.0           # N/mm²
    fy: float = 460.0           # main bars
    fyv: float = 250.0          # links: the office's R10 (mild steel)
    cover_beam: float = 25.0    # nominal cover to links, mm
    cover_column: float = 40.0
    cover_slab: float = 20.0
    agg: float = 20.0           # maximum aggregate size, mm


@dataclass
class Result:
    ok: bool = True
    calc: list = field(default_factory=list)
    problems: list = field(default_factory=list)

    def line(self, text: str) -> None:
        self.calc.append(text)

    def fail(self, text: str) -> None:
        self.ok = False
        self.problems.append(text)


# --- bars -------------------------------------------------------------------------------------------------------

def fits(n: int, dia: float, width: float, m: Materials, link: float) -> bool:
    """n bars of one diameter in one layer across `width`, with clear spacing of at least the bar size
    and aggregate + 5 mm (cl 3.12.11.1)."""
    gap = max(dia, m.agg + 5.0)
    clear = width - 2 * (m.cover_beam + link)
    return n * dia + (n - 1) * gap <= clear + 1e-6


def beam_bars(as_req: float, width: float, m: Materials, link: float = LINK_DIA, n_min: int = 2) -> Optional[tuple]:
    """Beam longitudinal bars: Y16, Y20 or Y25 only, in one layer, providing at least STEEL_MARGIN mm² more
    than required (an extra margin of safety the office asks for)."""
    return choose_bars(as_req + STEEL_MARGIN, width, m, link, n_min=n_min, dias=BEAM_BARS)


def choose_bars(as_req: float, width: float, m: Materials, link: float, n_min: int = 2, n_max: int = 8,
                dias=BARS[1:]) -> Optional[tuple]:
    """(n, dia, area): the least steel area that is at least `as_req` and fits one layer. Ties go to fewer
    bars."""
    best = None
    for dia in dias:
        for n in range(n_min, n_max + 1):
            a = n * area(dia)
            if a + 1e-6 < as_req or not fits(n, dia, width, m, link):
                continue
            key = (a, n)
            if best is None or key < best[0]:
                best = (key, (n, dia, a))
            break
    return best[1] if best else None


def bars_text(n: int, dia: float) -> str:
    return f"{n}Y{int(dia)}"


# --- beams ------------------------------------------------------------------------------------------------------

def flexure(M: float, b: float, d: float, fcu: float, fy: float, d2: float = 50.0) -> dict:
    """Rectangular section, cl 3.4.4.4 (redistribution not more than 10%, so K' = 0.156).
    M in kNm; returns areas in mm²."""
    Mn = M * 1e6
    K = Mn / (fcu * b * d * d)
    Kp = 0.156
    if K <= Kp:
        z = min(d * (0.5 + math.sqrt(max(0.25 - K / 0.9, 0.0))), 0.95 * d)
        As = Mn / (0.87 * fy * z)
        return {"K": K, "z": z, "As": As, "As2": 0.0, "doubly": False}
    z = d * (0.5 + math.sqrt(0.25 - Kp / 0.9))
    x = (d - z) / 0.45
    As2 = (K - Kp) * fcu * b * d * d / (0.87 * fy * (d - d2)) if d2 / x <= 0.37 else \
        (K - Kp) * fcu * b * d * d / (0.87 * fy * (1 - d2 / x) * 1.0 * (d - d2) / 0.63)
    As = Kp * fcu * b * d * d / (0.87 * fy * z) + As2
    return {"K": K, "z": z, "As": As, "As2": As2, "doubly": True}


def vc_table38(As: float, b: float, d: float, fcu: float, links: bool = True) -> float:
    """Design concrete shear stress, Table 3.8 (γm = 1.25), fcu capped at 40. The depth factor (400/d)^¼ is taken
    as not less than 1 in members with links, and not less than 0.67 in members without (footings, rafts, caps)."""
    p = min(100.0 * As / (b * d), 3.0)
    depth = max(400.0 / d, 1.0) ** 0.25 if links else max((400.0 / d) ** 0.25, 0.67)
    return 0.79 * p ** (1 / 3) * depth / 1.25 * (min(fcu, 40.0) / 25.0) ** (1 / 3)


@dataclass
class BeamDesign(Result):
    b: float = 0
    h: float = 0
    d: float = 0
    top_start: tuple = ()       # (n, dia, area)
    top_end: tuple = ()
    bottom: tuple = ()
    links: tuple = ()           # (dia, spacing, legs)
    as_req: dict = field(default_factory=dict)
    ratio: float = 0.0          # governing demand / capacity, for colouring
    suggest: Optional[tuple] = None


def design_beam(span: float, b: float, h: float, m_start: float, m_span: float, m_end: float, v_max: float,
                m: Materials, continuous: bool, cantilever: bool = False, suggest: bool = True,
                link_min: float = LINK_MIN_SPACING) -> BeamDesign:
    """span in mm; moments in kNm (hogging at the ends, sagging in the span, all as positive numbers);
    v_max in kN."""
    r = BeamDesign(b=b, h=h)
    link = float(LINK_DIA)
    main = 20.0
    d = h - m.cover_beam - link - main / 2
    r.d = d
    r.line(f"Section {int(b)} × {int(h)} mm, cover {m.cover_beam:g} mm, d = h − cover − link − φ/2 = {d:.0f} mm")
    as_min = 0.0013 * b * h
    as_max = 0.04 * b * h
    r.line(f"As,min = 0.13% bh = {as_min:.0f} mm² (Table 3.25); As,max = 4% bh = {as_max:.0f} mm² (cl 3.12.6.1)")
    worst = 0.0
    picks = {}
    for where, M in (("start", m_start), ("span", m_span), ("end", m_end)):
        M = max(M, 0.0)
        f = flexure(M, b, d, m.fcu, m.fy)
        need = max(f["As"], as_min)
        r.as_req[where] = round(need)
        label = {"start": "Support (start), top", "span": "Span, bottom", "end": "Support (end), top"}[where]
        if M <= 0.01:
            r.line(f"{label}: no moment; minimum steel {as_min:.0f} mm²")
        else:
            r.line(f"{label}: M = {M:.1f} kNm, K = M/(fcu b d²) = {f['K']:.3f} "
                   f"{'≤' if not f['doubly'] else '>'} 0.156, z = {f['z']:.0f} mm, As = M/(0.87 fy z) = {f['As']:.0f} mm²"
                   + (f", compression steel As' = {f['As2']:.0f} mm²" if f["doubly"] else ""))
        if f["doubly"]:
            r.fail(f"{label}: K = {f['K']:.3f} exceeds 0.156 (needs compression steel). Make the beam deeper.")
        worst = max(worst, f["K"] / 0.156)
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

    # shear, cl 3.4.5
    v = v_max * 1e3 / (b * d)
    vmax = min(0.8 * math.sqrt(m.fcu), 5.0)
    As_t = max(r.top_start[2], r.top_end[2], 1.0)
    vc = vc_table38(As_t, b, d, m.fcu)
    r.line(f"Shear: V = {v_max:.1f} kN, v = V/(bd) = {v:.2f} N/mm², vc = {vc:.2f} N/mm² (Table 3.8), "
           f"limit {vmax:.2f} N/mm²")
    if v > vmax:
        r.fail(f"Shear stress {v:.2f} N/mm² exceeds {vmax:.2f} N/mm²: the section is too small.")
    legs = 2
    sv_max = min(0.75 * d, 300.0)
    dia = LINK_DIA
    asv = legs * area(dia)
    if v < 0.5 * vc:
        sv = min(sv_max, asv * 0.87 * m.fyv / (0.4 * b))
        why = "v < 0.5vc: nominal links"
    elif v < vc + 0.4:
        sv = asv * 0.87 * m.fyv / (0.4 * b)
        why = "0.5vc ≤ v < vc + 0.4: minimum links, Asv/sv = 0.4b/(0.87 fyv)"
    else:
        sv = asv * 0.87 * m.fyv / (b * (v - vc))
        why = "v ≥ vc + 0.4: Asv/sv = b(v − vc)/(0.87 fyv)"
    sv = math.floor(min(sv, sv_max) / 25.0) * 25.0
    if sv < link_min:
        r.fail(f"Shear needs R{dia} links closer than {int(link_min)} mm ({max(sv, 0):.0f} mm): deepen or widen the beam.")
        sv = float(link_min)
    elif link_min < LINK_MIN_SPACING:
        sv = max(sv, float(link_min))
        if sv < LINK_MIN_SPACING:
            r.line(f"    R{dia} at {int(sv)} mm: closer than the usual {LINK_MIN_SPACING} mm, as the engineer allowed for this beam")
    chosen = (dia, sv, legs, why)
    r.links = chosen[:3]
    r.line(f"    {chosen[3]}; provide R{int(chosen[0])} links at {int(chosen[1])} mm ({legs} legs), "
           f"spacing ≤ 0.75d = {0.75 * d:.0f} mm")
    worst = max(worst, v / vmax)

    # deflection, cl 3.4.6
    basic = 7.0 if cantilever else 26.0 if continuous else 20.0
    Msag = max(m_span, 0.0)
    As_req, As_prov = r.as_req["span"], r.bottom[2]
    if As_prov <= 0:
        r.line("Deflection: not checked, because the span bars do not fit yet.")
        r.ratio = round(max(worst, 1.01), 2)
        if not r.ok:
            r.suggest = suggest_beam(span, b, h, m_start, m_span, m_end, v_max, m, continuous, cantilever, link_min) if suggest else None
        return r
    fs = 2.0 / 3.0 * m.fy * As_req / As_prov
    mf = min(2.0, 0.55 + (477.0 - fs) / (120.0 * (0.9 + Msag * 1e6 / (b * d * d))))
    allowed = basic * mf * (10000.0 / span if span > 10000 else 1.0)
    actual = span / d
    r.line(f"Deflection: basic span/d {basic:g} ({'cantilever' if cantilever else 'continuous' if continuous else 'simply supported'}),"
           f" fs = {fs:.0f} N/mm², modification factor {mf:.2f} (Table 3.10), allowed {allowed:.1f}, actual L/d = {actual:.1f}")
    if actual > allowed:
        r.fail(f"Deflection: span/d = {actual:.1f} exceeds {allowed:.1f}. Make the beam deeper.")
    worst = max(worst, actual / allowed)
    r.ratio = round(worst, 2)
    if not r.ok:
        r.suggest = suggest_beam(span, b, h, m_start, m_span, m_end, v_max, m, continuous, cantilever, link_min) if suggest else None
    return r


BEAM_DEPTHS = (300, 450, 600, 750)          # the office's beam depths
BEAM_DEPTH_LAST = 900                       # only where nothing shallower works
BEAM_WIDTHS = (225, 250, 300, 350)          # widened only when no depth up to 750 works


def beam_sizes(b: float, h: float) -> list:
    """Every standard beam section at least as big as b × h, in the order to try: deeper first at the same
    width, wider only when no depth up to 750 mm will do, and 900 mm deep last of all."""
    widths = [w for w in BEAM_WIDTHS if w >= b] or [int(b)]
    depths = [d for d in BEAM_DEPTHS if d >= h]
    out = [(w, d) for w in widths for d in depths]
    out += [(w, BEAM_DEPTH_LAST) for w in widths if BEAM_DEPTH_LAST >= h]
    return out


def suggest_beam(span, b, h, m_start, m_span, m_end, v_max, m, continuous, cantilever,
                 link_min: float = LINK_MIN_SPACING) -> Optional[tuple]:
    """The first standard section after b × h (see beam_sizes) that passes, or None."""
    for bb, hh in beam_sizes(b, h):
        if (bb, hh) == (b, h):
            continue
        trial = design_beam(span, bb, hh, m_start, m_span, m_end, v_max, m, continuous, cantilever, suggest=False,
                            link_min=link_min)
        if trial.ok:
            return (int(bb), int(hh))
    return None


# --- columns ----------------------------------------------------------------------------------------------------

def _section_forces(x: float, b: float, h: float, d2: float, As_face: float, fcu: float, fy: float) -> tuple:
    """(N, M) resisted about the centre for a neutral axis depth x, with equal steel in the two faces
    (cl 3.4.4.4 stress block 0.45 fcu over 0.9x; steel elastic-plastic, 0.87 fy)."""
    d = h - d2
    s = min(0.9 * x, h)
    Fc = 0.45 * fcu * b * s
    eps1 = ECU * (x - d2) / x
    eps2 = ECU * (x - d) / x
    f1 = max(min(ES * eps1, 0.87 * fy), -0.87 * fy)
    f2 = max(min(ES * eps2, 0.87 * fy), -0.87 * fy)
    N = Fc + As_face * f1 + As_face * f2
    M = Fc * (h / 2 - s / 2) + As_face * f1 * (h / 2 - d2) - As_face * f2 * (d - h / 2)
    return N, M


def column_moment_capacity(N: float, b: float, h: float, d2: float, As_face: float, fcu: float, fy: float) -> float:
    """Moment (Nmm) the section carries together with axial load N (N), or −1 if N exceeds the squash load."""
    squash = 0.45 * fcu * b * h + 2 * As_face * 0.87 * fy
    if N > squash:
        return -1.0
    lo, hi = 1.0, 20.0 * h
    for _ in range(80):
        mid = (lo + hi) / 2
        if _section_forces(mid, b, h, d2, As_face, fcu, fy)[0] < N:
            lo = mid
        else:
            hi = mid
    return _section_forces(hi, b, h, d2, As_face, fcu, fy)[1]


BETA_322 = ((0.0, 0.88), (0.1, 0.77), (0.2, 0.65), (0.3, 0.53), (0.4, 0.42), (0.5, 0.30), (0.6, 0.30))


def beta_biaxial(n_ratio: float) -> float:
    for (a, ba), (c, bc) in zip(BETA_322, BETA_322[1:]):
        if n_ratio <= c:
            return ba + (bc - ba) * (max(n_ratio, a) - a) / (c - a)
    return 0.30


@dataclass
class ColumnDesign(Result):
    b: float = 0
    h: float = 0
    bars: tuple = ()            # (n, dia, area)
    links: tuple = ()           # (dia, spacing)
    as_req: float = 0.0
    ratio: float = 0.0
    slender: bool = False
    suggest: Optional[tuple] = None


def design_column(N: float, Mx: float, My: float, b: float, h: float, lo: float, m: Materials,
                  beta_eff: float = 0.85, suggest: bool = True) -> ColumnDesign:
    """N in kN (compression positive); Mx about the h dimension, My about the b dimension, kNm (the larger
    end moments); lo = clear height, mm. Braced frame."""
    r = ColumnDesign(b=b, h=h)
    Mx0, My0 = Mx, My                      # the analysis moments, before the minimum and additional moments
    fcu, fy = m.fcu, m.fy
    link = float(LINK_DIA)
    d2 = m.cover_column + link + 10.0
    r.line(f"Section {int(b)} × {int(h)} mm, cover {m.cover_column:g} mm; N = {N:.0f} kN, Mx = {Mx:.1f} kNm, My = {My:.1f} kNm")
    le = beta_eff * lo
    lam = max(le / h, le / b)
    r.slender = bool(lam > 15.0)
    r.line(f"Effective height le = β lo = {beta_eff} × {lo:.0f} = {le:.0f} mm (braced, Table 3.19{', pinned foot' if beta_eff >= 0.95 else ''}); le/h = {lam:.1f} "
           f"{'> 15: slender' if r.slender else '≤ 15: short'} (cl 3.8.1.3)")
    Nn = N * 1e3
    emin_x, emin_y = min(0.05 * h, 20.0), min(0.05 * b, 20.0)
    Mx = max(Mx, N * emin_x / 1e3)
    My = max(My, N * emin_y / 1e3)
    r.line(f"Minimum eccentricity 0.05h ≤ 20 mm (cl 3.8.2.4): design moments at least N·emin → Mx = {Mx:.1f}, My = {My:.1f} kNm")
    if r.slender:
        for axis, dim in (("x", h), ("y", b)):
            ba = (le / dim) ** 2 / 2000.0
            madd = N * ba * dim / 1e3
            if axis == "x":
                Mx += madd
            else:
                My += madd
            r.line(f"Additional moment about {axis} (cl 3.8.3.1, K = 1): N·βa·h = {madd:.1f} kNm")
    hp, bp = h - d2, b - d2
    n_ratio = Nn / (b * h * fcu)
    beta = beta_biaxial(n_ratio)
    if Mx / hp >= My / bp:
        Md, D, W = Mx + beta * hp / bp * My, h, b
        r.line(f"Biaxial (cl 3.8.4.5): Mx/h' ≥ My/b', N/(bh fcu) = {n_ratio:.2f}, β = {beta:.2f} (Table 3.22), "
               f"Mx' = Mx + β(h'/b')My = {Md:.1f} kNm")
    else:
        Md, D, W = My + beta * bp / hp * Mx, b, h
        r.line(f"Biaxial (cl 3.8.4.5): My/b' > Mx/h', N/(bh fcu) = {n_ratio:.2f}, β = {beta:.2f} (Table 3.22), "
               f"My' = My + β(b'/h')Mx = {Md:.1f} kNm")
    Mn = Md * 1e6
    as_min, as_max = 0.004 * b * h, 0.06 * b * h
    lo_a, hi_a = 0.0, as_max / 2
    if column_moment_capacity(Nn, W, D, d2, hi_a, fcu, fy) < Mn:
        r.fail(f"Even 6% steel cannot carry N = {N:.0f} kN with M = {Md:.1f} kNm: enlarge the column.")
        need = as_max
    else:
        for _ in range(60):
            mid = (lo_a + hi_a) / 2
            if column_moment_capacity(Nn, W, D, d2, mid, fcu, fy) >= Mn:
                hi_a = mid
            else:
                lo_a = mid
        need = 2 * hi_a
    need_total = max(need, as_min)
    r.as_req = round(need_total)
    r.line(f"Strain compatibility (cl 3.8.2.1): Asc required = {need:.0f} mm²; minimum 0.4% bh = {as_min:.0f} mm² "
           f"(cl 3.12.5.3) → design {need_total:.0f} mm²")
    best = None
    for dia in COLUMN_BARS:
        for n in (4, 6, 8, 10, 12):
            a = n * area(dia)
            if a < need_total:
                continue
            per_side = n // 4 + 1
            clear = min(b, h) - 2 * (m.cover_column + link)
            if per_side * dia + (per_side - 1) * max(dia, m.agg + 5) > clear:
                continue
            if best is None or a < best[2]:
                best = (n, dia, a)
            break
    if best is None:
        r.fail(f"{need_total:.0f} mm² of bars do not fit the section.")
        best = (0, 0, 0.0)
    r.bars = best
    if best[2] > 0.04 * b * h:
        r.fail(f"{100 * best[2] / (b * h):.1f}% steel is congested (more than 4%, leaving no room for laps within the 6% "
               "limit of cl 3.12.6.2): enlarge the column.")
    link_dia = float(LINK_DIA)
    sv = max(math.floor(min(12 * best[1] if best[1] else 192, min(b, h), 300) / 25.0) * 25.0, LINK_MIN_SPACING)
    r.links = (link_dia, sv)
    r.line(f"    provide {bars_text(best[0], best[1])} ({best[2]:.0f} mm², {100 * best[2] / (b * h):.1f}%), "
           f"R{int(link_dia)} links at {int(sv)} mm (≥ φ/4, ≤ 12φ, cl 3.12.7)")
    cap = column_moment_capacity(Nn, W, D, d2, max(best[2], 1) / 2, fcu, fy)
    r.ratio = round(Mn / cap, 2) if cap > 0 else 9.99
    if not r.ok and suggest:
        # the next standard section (column_sizes) that carries the same forces, as (short side, long side); the
        # caller turns it to lie along the walls
        cur = (min(b, h), max(b, h))
        for sb, sh in column_sizes():
            if sb < cur[0] or sh < cur[1] or (sb, sh) == cur:
                continue
            bb, hh = (sb, sh) if h >= b else (sh, sb)
            if design_column(N, Mx0, My0, bb, hh, lo, m, beta_eff, suggest=False).ok:
                r.suggest = (int(sb), int(sh))
                break
    return r


COLUMN_FIRST = ((225, 225), (225, 300), (225, 350), (225, 450))   # the office's column sizes, in order
COLUMN_MAX_WIDTH = 900


def column_sizes() -> list:
    """Column sections (short side, long side) in the order to try: 225 × 225, 225 × 300, 225 × 350,
    225 × 450, then wider (250, 300, 350, ...) with the long side growing in 50 mm steps. The long side never
    exceeds four times the short side: beyond that the member is a wall, not a column (BS 8110 cl 1.2.4.1)."""
    out = list(COLUMN_FIRST)
    for sb in range(250, COLUMN_MAX_WIDTH + 1, 50):
        out += [(sb, sh) for sh in range(sb, 4 * sb + 1, 50)]
    return out


def is_column(b: float, h: float) -> bool:
    return max(b, h) <= 4 * min(b, h)


# --- slabs: load on the supporting beams --------------------------------------------------------------------------

_RATIOS = (1.0, 1.1, 1.2, 1.3, 1.4, 1.5, 1.75, 2.0)
# Table 3.15: shear force coefficients for uniformly loaded rectangular panels, simply supported on four sides
# with provision for torsion at corners. Keys: case -> {"vx_cont", "vx_disc", "vy_cont", "vy_disc"} (None = n/a)
TABLE_315 = {
    1: {"vx_cont": (.33, .36, .39, .41, .43, .45, .48, .50), "vx_disc": None, "vy_cont": .33, "vy_disc": None},
    2: {"vx_cont": (.36, .39, .42, .44, .45, .47, .50, .52), "vx_disc": None, "vy_cont": .36, "vy_disc": .24},
    3: {"vx_cont": (.36, .40, .44, .47, .49, .51, .55, .59), "vx_disc": (.24, .27, .29, .31, .32, .34, .36, .38), "vy_cont": .36, "vy_disc": None},
    4: {"vx_cont": (.40, .44, .47, .50, .52, .54, .57, .60), "vx_disc": (.26, .29, .31, .33, .34, .35, .38, .40), "vy_cont": .40, "vy_disc": .26},
    5: {"vx_cont": (.40, .43, .45, .47, .48, .49, .52, .54), "vx_disc": None, "vy_cont": None, "vy_disc": .26},
    6: {"vx_cont": None, "vx_disc": (.26, .30, .33, .36, .38, .40, .44, .47), "vy_cont": .40, "vy_disc": None},
    7: {"vx_cont": (.45, .48, .51, .53, .55, .57, .60, .63), "vx_disc": (.30, .32, .34, .35, .36, .37, .39, .41), "vy_cont": None, "vy_disc": .29},
    8: {"vx_cont": None, "vx_disc": (.29, .33, .36, .38, .40, .42, .45, .48), "vy_cont": .45, "vy_disc": .30},
    9: {"vx_cont": None, "vx_disc": (.33, .36, .39, .41, .43, .45, .48, .50), "vy_cont": None, "vy_disc": .33},
}


def _interp(values, ratio: float) -> float:
    ratio = min(max(ratio, 1.0), 2.0)
    for (r0, v0), (r1, v1) in zip(zip(_RATIOS, values), zip(_RATIOS[1:], values[1:])):
        if ratio <= r1:
            return v0 + (v1 - v0) * (ratio - r0) / (r1 - r0)
    return values[-1]


def panel_case(long_cont: tuple, short_cont: tuple) -> int:
    """Table 3.14/3.15 case from which edges are continuous. long_cont / short_cont: (edge1, edge2) booleans."""
    nl, ns = sum(long_cont), sum(short_cont)
    if nl == 2 and ns == 2:
        return 1
    if nl == 2 and ns == 1:
        return 2
    if nl == 1 and ns == 2:
        return 3
    if nl == 1 and ns == 1:
        return 4
    if nl == 2 and ns == 0:
        return 5
    if nl == 0 and ns == 2:
        return 6
    if nl == 1 and ns == 0:
        return 7
    if nl == 0 and ns == 1:
        return 8
    return 9


def edge_coefficients(lx: float, ly: float, long_cont: tuple, short_cont: tuple) -> dict:
    """β for each edge of a panel, so that the load on that edge's beam is β·n·lx (kN/m).
    Returns {"long": (β1, β2), "short": (β1, β2), "case": n, "one_way": bool}. Long edges are the ones of
    length ly (they span in the lx direction)."""
    ratio = ly / lx
    if ratio > 2.0:                                   # one-way: all load to the long edges
        c1, c2 = long_cont
        if c1 == c2:
            b1 = b2 = 0.5
        else:
            b1, b2 = (0.6, 0.4) if c1 else (0.4, 0.6)
        return {"long": (b1, b2), "short": (0.0, 0.0), "case": 0, "one_way": True}
    case = panel_case(long_cont, short_cont)
    t = TABLE_315[case]

    def pick(cont: bool, kind: str):
        key = f"{kind}_{'cont' if cont else 'disc'}"
        v = t[key]
        if v is None:                                   # the table's other entry for this edge type
            other = t[f"{kind}_{'disc' if cont else 'cont'}"]
            v = other
        return _interp(v, ratio) if isinstance(v, tuple) else v

    return {"long": tuple(pick(c, "vx") for c in long_cont), "short": tuple(pick(c, "vy") for c in short_cont),
            "case": case, "one_way": False}
