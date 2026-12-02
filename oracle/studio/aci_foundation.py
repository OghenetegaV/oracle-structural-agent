"""Oracle Studio — ACI 318-19 Foundation Design (SI units)

Purpose:
    Every footing of an ACI 318 project, designed with the same methods and geometry as Studio's BS 8110 and
    Eurocode 2 foundations (oracle.studio.detailing.foundation_design: the office's order, the plan sizes from the
    allowable bearing pressure, strap footings on the boundary, combined footings, strips, the raft and its
    thickenings, pile caps), and the same records (Pad, GroundBeam, Combined, Strip, Raft, PileCap), so the
    foundation drawing, the 3D model and the Design step take them as they are. The ACI parts (Chapter 13 with
    Chapters 22 and 14):

    - bending at the face of the column or wall (cl 13.2.7.1), tension-controlled (φ = 0.90), with the minimum steel
      0.0018Ag (cl 7.6.1.1, cl 24.4.3.2) and the office's 0.13% bh;
    - one-way shear at d from the face, φVc with Vc = 0.66 λs λ ρw^(1/3) √f'c bw d (Table 22.5.5.1, no stirrups);
    - two-way (punching) shear on the critical perimeter d/2 from the column (cl 22.6.4), vu ≤ φvc with vc the least
      of the three expressions of cl 22.6.5.2, the ground pressure inside the perimeter deducted;
    - bearing of the column on the footing, φ0.85f'c A1 √(A2/A1) with √(A2/A1) ≤ 2 (cl 22.8.3.2);
    - ground beams as ACI beams with Grade 420 stirrups (cl 9.6.3, cl 9.7.6, cl 22.5);
    - plain strips to Chapter 14 (φ = 0.60, Mn = 0.42λ√f'c Sm, Vn = 0.11λ√f'c bw h, the thickness for strength
      50 mm less than cast), as well as the office's 45° spread, the stricter governing;
    - the raft as an inverted flat plate, its moments distributed as the direct design method does (cl 8.10) and
      punching at d/2 inside and beyond the thickenings, with the flat-plate minimum thickness ln/30 (Table 8.3.1.1);
    - pile caps by the same truss (strut-and-tie ties, φ = 0.75, Chapter 23) and bending theory, the pile reactions
      producing shear as cl 13.4.2.5 counts them (none from a pile whose centre is dpile/2 inside the section).

Role in Oracle:
    Called by oracle.studio.detailing.foundation_design for an ACI 318 project (each design function hands over at
    its start); other projects never reach it.

Dependencies:
    oracle.studio.aci318, detailing.foundation_design (records, constants, geometry helpers), bs8110 (bar areas).

Consumers:
    oracle.studio.detailing.foundation_design.

Status:
    Oracle Studio (design codes, ACI 318-19: foundations).

Migration/Notes:
    Clause, table and equation numbers are written from knowledge of ACI 318-19 (SI) and are to be checked against
    the office's copy. The ground is still sized from the allowable bearing pressure of the design basis, under
    service loads, as ACI 318 cl 13.3.1.1 has it. Walls and the footings' own weight are dead load alone, so 1.4D
    governs for them (Table 5.3.1). The minimum cover for concrete cast against and permanently in contact with the
    ground is 75 mm (Table 20.5.1.3.1); the design basis's foundation cover is used as the engineer sets it.
"""

from __future__ import annotations

import math

from . import aci318
from .bs8110 import area

GAMMA_G = 1.4                       # walls and the footings' own weight: dead load alone, U = 1.4D
PHI_V = aci318.PHI_SHEAR
PHI_PLAIN = 0.60                    # plain concrete, Table 21.2.1
PHI_BEARING = 0.65
PHI_TIE = 0.75                      # strut-and-tie ties, Table 21.2.1


def materials(basis) -> aci318.Materials:
    return aci318.Materials(basis.fck, basis.fyk, basis.fywk, basis.cover_beam, basis.cover_column, basis.cover_slab)


def _flex(M, b, d, m):
    return aci318.flexure(max(M, 0.0), b, d, m)


def _as_min(b, d, h, m) -> float:
    """ACI's minimum for footings and slabs (0.0018Ag) and the office's 0.13% bh, whichever is more."""
    return max(aci318.as_min_slab(b, h, m), 0.0013 * b * h)


def _phi_vc_stress(As, b, d, m) -> float:
    """φvc (MPa) in one-way shear, no stirrups (Table 22.5.5.1)."""
    return PHI_V * aci318.vc(max(As, 1.0), b, d, m)[0] * 1e3 / (b * d)


def punching(Ru, p, cb, ch, d, m, edges=None, beta=1.0, alpha_s=40.0) -> tuple:
    """A column on a footing: the critical perimeter d/2 from the column faces (cl 22.6.4.1), bo = 2(c1 + c2) + 4d;
    Vu = β Ru − p (c1 + d)(c2 + d); vu = Vu/(bo d) ≤ φvc (cl 22.6.5.2). `edges`: the clear distances from the column
    faces to the footing's edges (a perimeter reaching past an edge is not checked; one-way shear governs there).
    Returns (utilisation, bo, vu, φvc), or (0, None, 0, 0) when the perimeter does not fit inside the footing."""
    if edges and min(edges) < d / 2 - 1e-6:
        return 0.0, None, 0.0, 0.0
    bo = 2 * (cb + ch) + 4 * d
    V = max(beta * Ru - p * (cb + d) * (ch + d) / 1e6, 0.0)
    vu = V * 1e3 / (bo * d)
    col_beta = max(cb, ch) / max(min(cb, ch), 1.0)
    phi_vc = PHI_V * aci318.punching_vc(m, d, bo, col_beta, alpha_s)
    return vu / phi_vc, bo, vu, phi_vc


def bearing(Pu, cb, ch, m) -> tuple:
    """Bearing of the column on the footing (cl 22.8.3.2): φBn = φ 0.85f'c A1 × min(√(A2/A1), 2), the footing round
    the column wide enough for 2. Returns (φBn kN, ok)."""
    cap = PHI_BEARING * 0.85 * m.fc * cb * ch * 2.0 / 1e3
    return cap, Pu <= cap


# --- pads -----------------------------------------------------------------------------------------------------------

def design_pad(pad, basis, size=None, ecc=(0.0, 0.0), strapped=()):
    from .detailing.foundation_design import (PAD_BARS, PAD_DEPTHS, PAD_MIN, PAD_SPACINGS, PAD_STEP, _ceil50,
                                              pad_bars)
    m = materials(basis)
    c_ = basis.cover_foundation
    q = basis.bearing
    N = pad.gk + pad.qk
    ex, ey = ecc
    if size is None:
        B = max(PAD_MIN, _ceil50(math.sqrt(1.1 * N / q) * 1000))
        Lx = Ly = B
    else:
        Lx, Ly = int(size[0]), int(size[1])
    pad.B, pad.Ly, pad.ex, pad.ey = Lx, Ly, ex, ey
    pad.straps = list(strapped)
    pad.shape = "strap" if strapped else "eccentric" if (ex or ey) else "square" if Lx == Ly else "rectangular"
    A = Lx * Ly / 1e6
    cb, ch = pad.col
    lines = []
    if strapped:
        k = sum(e / (l - e) for _ax, l, e in strapped)
        R, Ru, f = N * (1 + k), pad.nu * (1 + k), 1.0
        lines.append(f"Strap footing: the pad's centre is {', '.join(f'{e:.0f} mm' for _a, _l, e in strapped)} off the column; "
                     f"the strap beam{'s' if len(strapped) > 1 else ''} to the inner column{'s' if len(strapped) > 1 else ''} "
                     f"(l = {', '.join(f'{l:.0f}' for _a, l, _e in strapped)} mm) balance it, so the pad carries "
                     f"R = N(1 + Σe/(l − e)) = {R:.0f} kN with a uniform pressure")
    else:
        kx, ky = 6 * abs(ex) / Lx, 6 * abs(ey) / Ly
        R, Ru, f = N, pad.nu, 1 + kx + ky
        if ex or ey:
            lines.append(f"Eccentric pad: the column sits {abs(ex):.0f}, {abs(ey):.0f} mm off its centre; pressure "
                         f"p = N/A (1 + 6ex/Lx + 6ey/Ly), factor {f:.2f}"
                         + ("" if kx + ky <= 1 + 1e-9 else " — outside the middle third: part of the base would lift"))
    pad.p_serv = round(1.1 * R / A * f, 1)
    pad.p_ult = p = Ru / A * f
    shape = (f"{Lx} mm square" if Lx == Ly else f"{Lx} × {Ly} mm")
    lines.insert(0, f"Service load P = D + L = {pad.gk:.0f} + {pad.qk:.0f} = {N:.0f} kN; with 10% for the footing, "
                    f"area = 1.1P / {q:g} = {1.1 * R / q:.2f} m²{' (of R)' if strapped else ''} → {shape}"
                    + (f" (from {PAD_MIN}, in {PAD_STEP} mm steps)" if size is None else "") + " (cl 13.3.1.1)")
    lines.append(f"Bearing pressure under service load {pad.p_serv:.0f} kN/m² {'≤' if pad.p_serv <= q + 0.5 else '>'} "
                 f"{q:g} kN/m² (allowable); factored pressure qu = Pu/A = {p:.0f} kN/m²")
    pad.calc += lines
    xc, yc = Lx / 2 - ex, Ly / 2 - ey
    along = {ax for ax, _l, _e in strapped}
    ax_ = 0.0 if "x" in along else max(xc - cb / 2, Lx - xc - cb / 2)
    ay_ = 0.0 if "y" in along else max(yc - ch / 2, Ly - yc - ch / 2)
    Mx = p * Ly / 1000 * (ax_ / 1000) ** 2 / 2
    My = p * Lx / 1000 * (ay_ / 1000) ** 2 / 2
    beta = 1.0 if not (ex or ey or strapped) else 1.15
    edges = [xc - cb / 2, Lx - xc - cb / 2, yc - ch / 2, Ly - yc - ch / 2]
    bcap, bok = bearing(Ru, cb, ch, m)
    for h in PAD_DEPTHS:
        best = None
        for s in PAD_SPACINGS:
            for dia in PAD_BARS:
                d = h - c_ - dia
                fx_, fy_ = _flex(Mx, Ly, d, m), _flex(My, Lx, d, m)
                if fx_["doubly"] or fy_["doubly"]:
                    continue
                nx, ny = pad_bars(Ly, s, c_), pad_bars(Lx, s, c_)
                if nx * area(dia) + 1e-6 >= max(fx_["As"], _as_min(Ly, d, h, m)) and \
                        ny * area(dia) + 1e-6 >= max(fy_["As"], _as_min(Lx, d, h, m)):
                    best = (dia, d, fx_, fy_, nx, ny, s)
                    break
            if best:
                break
        if best is None:
            pad.calc.append(f"h = {h} mm: Y16 at 125 is not enough for the bending")
            continue
        dia, d, fx_, fy_, nx, ny, s = best
        vcx = _phi_vc_stress(nx * area(dia), Ly, d, m)
        vcy = _phi_vc_stress(ny * area(dia), Lx, d, m)
        vx = p * Ly / 1000 * max(ax_ - d, 0) / 1000 * 1e3 / (Ly * d)
        vy = p * Lx / 1000 * max(ay_ - d, 0) / 1000 * 1e3 / (Lx * d)
        util, bo, vp, res = punching(Ru, p, cb, ch, d, m, edges, beta)
        if vx <= vcx and vy <= vcy and util <= 1.0 and bok:
            pad.h, pad.d, pad.dia, pad.n, pad.n_y, pad.spacing = h, d, dia, nx, ny, s
            nominal = " (nominal: the strap carries this way)"
            pad.calc += [
                f"Try h = {h} mm, d = h − cover − db = {d:.0f} mm; f'c = {m.fc:g} MPa, fy = {m.fy:g} MPa",
                f"Bending at the {'strap or ' if strapped else ''}column face (cl 13.2.7.1): along x, a = {ax_:.0f} mm, "
                f"Mu = qu Ly a²/2 = {Mx:.1f} kNm{nominal if 'x' in along else ''}; along y, a = {ay_:.0f} mm, Mu = {My:.1f} kNm"
                f"{nominal if 'y' in along else ''}; tension-controlled, φ = 0.90; As,min = max(0.0018Ag, 0.13% bh) "
                "(cl 7.6.1.1)",
                (f"→ {nx}Y{dia} at {s} along x and {ny}Y{dia} at {s} along y" if nx != ny else
                 f"→ {nx}Y{dia} at {s} ({nx * area(dia):.0f} mm²) each way") + ", U-bars turned up the sides",
                f"One-way shear at d from the face: vu = {max(vx, vy):.2f} MPa ≤ φvc = {min(vcx, vcy):.2f} MPa "
                "(Table 22.5.5.1)",
                (f"Two-way shear at d/2 (cl 22.6.4.1): bo = 2(c1 + c2) + 4d = {bo:.0f} mm, the ground pressure inside "
                 f"deducted, β = {beta:g}: vu = {vp:.2f} ≤ φvc = {res:.2f} MPa (cl 22.6.5.2)"
                 if bo else "Two-way shear: the critical perimeter does not close inside the footing, so one-way shear governs"),
                f"Bearing of the column (cl 22.8.3.2): Pu = {Ru:.0f} kN ≤ φ0.85f'c A1 × 2 = {bcap:.0f} kN",
            ]
            return pad
        pad.calc.append(f"h = {h} mm: one-way shear {max(vx, vy):.2f} against {min(vcx, vcy):.2f} MPa, two-way shear at "
                        f"{util:.2f} of its strength: not enough")
    pad.ok = False
    if not bok:
        pad.problems.append(f"The column at {pad.ref} bears {Ru:.0f} kN on the footing, more than φ0.85f'c A1 × 2 = "
                            f"{bcap:.0f} kN (cl 22.8.3.2): enlarge the column or dowel the excess.")
    pad.problems.append(f"The footing at {pad.ref} does not pass at {PAD_DEPTHS[-1]} mm deep with Y16 at 125: check the "
                        "loads and the bearing pressure, or design it by hand.")
    h = PAD_DEPTHS[-1]
    pad.h, pad.d = h, h - c_ - 16
    pad.dia, pad.n, pad.n_y, pad.spacing = 16, pad_bars(Ly, 125, c_), pad_bars(Lx, 125, c_), 125
    return pad


# --- ground beams ---------------------------------------------------------------------------------------------------

def design_ground_beam(gb, basis, reversible: bool = False):
    from .detailing.foundation_design import GB_DEPTHS, _bars_for
    m = materials(basis)
    c_ = basis.cover_foundation
    b = gb.width
    av = 2 * area(10)
    if reversible:
        gb.M = gb.Ms = max(gb.M, gb.Ms)
    av_min = max(0.062 * math.sqrt(m.fc), 0.35) * b / m.fyt
    for h in GB_DEPTHS:
        d = h - c_ - 10 - 8
        ft, fb = _flex(gb.M, b, d, m), _flex(gb.Ms, b, d, m)
        vcap = aci318.vc(0.0, b, d, m, links=True)[0]
        vs_max = 0.66 * m.sqrt_fc * b * d / 1e3
        if ft["doubly"] or fb["doubly"] or gb.V > PHI_V * (vcap + vs_max):
            continue
        need_min = max(aci318.as_min_beam(b, d, m), 0.0013 * b * h)
        top = _bars_for(max(ft["As"], need_min), b, c_)
        bottom = _bars_for(max(fb["As"], need_min), b, c_)
        vs = max(gb.V / PHI_V - vcap, 0.0)
        close = vs > 0.33 * m.sqrt_fc * b * d / 1e3
        s_max = min(d / 4, 300.0) if close else min(d / 2, 600.0)
        need = max(vs * 1e3 / (m.fyt * d), av_min)                         # Av/s, mm²/mm
        sv = int(min(s_max, av / need, 300) // 25 * 25)
        gb.h, gb.d, gb.links, gb.top, gb.bottom = h, d, (10, sv), top, bottom
        gb.calc += [f"{gb.width} × {h} mm, d = {d:.0f} mm: Mu hogging {gb.M:.0f} kNm → {top[0]}Y{top[1]} top; sagging "
                    f"{gb.Ms:.0f} kNm → {bottom[0]}Y{bottom[1]} bottom (As,min = max(0.25√f'c/fy, 1.4/fy) bw d, 0.13% bh "
                    f"= {need_min:.0f} mm², cl 9.6.1.2)",
                    f"Shear Vu = {gb.V:.0f} kN, Vc = 0.17λ√f'c bw d = {vcap:.0f} kN (Table 22.5.5.1); Vs = Vu/φ − Vc = "
                    f"{vs:.0f} kN, Av/s = Vs/(fyt d) ≥ Av,min/s (cl 9.6.3.4) → 10 mm stirrups at {sv} "
                    f"(≤ {'d/4' if close else 'd/2'}, cl 9.7.6.2.2)"]
        return gb
    gb.ok = False
    gb.problems.append(f"Ground beam {gb.name} does not pass at {GB_DEPTHS[-1]} mm deep: widen it or design it by hand.")
    gb.h, gb.d, gb.links = GB_DEPTHS[-1], GB_DEPTHS[-1] - c_ - 18, (10, 150)
    gb.top = gb.bottom = (4, 25)
    return gb


# --- combined footings ----------------------------------------------------------------------------------------------

def design_combined(cf, basis):
    from .detailing.foundation_design import CLOSE, PAD_MIN, PROJECTION, _ceil50, _mesh
    m = materials(basis)
    c_ = basis.cover_foundation
    q = basis.bearing
    cols = cf.pads
    N = sum(p.gk + p.qk for p in cols)
    Nu = sum(p.nu for p in cols)
    xr = sum((p.gk + p.qk) * p.x for p in cols) / max(N, 1e-6)
    yr = sum((p.gk + p.qk) * p.y for p in cols) / max(N, 1e-6)
    need = 1.1 * N / q * 1e6
    lx = max(2 * max(abs(p.x - xr) + p.col[0] / 2 for p in cols) + 2 * PROJECTION, PAD_MIN)
    ly = max(2 * max(abs(p.y - yr) + p.col[1] / 2 for p in cols) + 2 * PROJECTION, PAD_MIN)
    if lx >= ly:
        rect = (_ceil50(lx), _ceil50(max(ly, need / _ceil50(lx))))
    else:
        rect = (_ceil50(max(lx, need / _ceil50(ly))), _ceil50(ly))
    side = _ceil50(max(lx, ly, math.sqrt(need)))
    square = (side, side)
    Lx, Ly = square if side * side <= rect[0] * rect[1] else rect
    cf.shape = "square" if Lx == Ly else "rectangular"
    cf.axis = "x" if Lx >= Ly else "y"
    cf.x0, cf.x1, cf.y0, cf.y1 = xr - Lx / 2, xr + Lx / 2, yr - Ly / 2, yr + Ly / 2
    A = Lx * Ly / 1e6
    cf.p_serv = round(1.1 * N / A, 1)
    p = Nu / A
    refs = " and ".join(x.ref for x in cols)
    cf.calc += [f"{refs}: pads would overlap or come within {CLOSE:.0f} mm, so one footing carries them",
                f"Service load P = {N:.0f} kN, resultant at ({xr:.0f}, {yr:.0f}); area needed 1.1P / {q:g} = {need / 1e6:.2f} m²",
                f"Square {square[0]} × {square[1]} or rectangle {rect[0]} × {rect[1]} mm: the {cf.shape} one is smaller "
                f"→ {Lx:.0f} × {Ly:.0f} mm, centred on the resultant (uniform pressure)",
                f"Service pressure {cf.p_serv:.0f} kN/m² ≤ {q:g}; factored qu = {p:.0f} kN/m²"]
    L, W = (Lx, Ly) if cf.axis == "x" else (Ly, Lx)
    pos = [((p_.x - cf.x0) if cf.axis == "x" else (p_.y - cf.y0), p_.nu, (p_.col[0] if cf.axis == "x" else p_.col[1]),
            (p_.col[1] if cf.axis == "x" else p_.col[0])) for p_ in cols]
    w = p * W / 1000
    steps = 400
    Ms, Vs = [], []
    for i in range(steps + 1):
        x = L * i / steps
        mm = w * (x / 1000) ** 2 / 2 - sum(nu * (x - xi) / 1000 for xi, nu, _c, _t in pos if xi < x)
        vv = w * x / 1000 - sum(nu for xi, nu, _c, _t in pos if xi < x)
        Ms.append((x, mm))
        Vs.append((x, vv))
    m_bot = max(v for _x, v in Ms)
    m_top = -min(v for _x, v in Ms)
    cmin = min(t for _xi, _nu, _c, t in pos)
    a_t = (W - cmin) / 2
    m_tr = p * (L / 1000) * (a_t / 1000) ** 2 / 2
    bad_bearing = [p_.ref for p_ in cols if not bearing(p_.nu, p_.col[0], p_.col[1], m)[1]]
    for h in range(300, 1550, 50):
        d = h - c_ - 16
        fb = _flex(m_bot, W, d, m)
        ft = _flex(max(m_top, 0.0), W, d - 16, m)
        ftr = _flex(m_tr, L, d - 16, m)
        if fb["doubly"] or ft["doubly"] or ftr["doubly"]:
            continue
        bottom = _mesh(max(fb["As"], _as_min(W, d, h, m)) / (W / 1000))
        top = _mesh(max(ft["As"], _as_min(W, d, h, m)) / (W / 1000)) if m_top > 0 else ()
        trans = _mesh(max(ftr["As"], _as_min(L, d, h, m)) / (L / 1000))
        if bottom is None or trans is None or top is None:
            continue
        vc_ = _phi_vc_stress(bottom[2] * W / 1000, W, d, m)
        vmax_beam = 0.0
        for xi, _nu, c_len, _t in pos:
            for xs in (xi - c_len / 2 - d, xi + c_len / 2 + d):
                if 0 < xs < L:
                    vmax_beam = max(vmax_beam, abs(min(Vs, key=lambda q_: abs(q_[0] - xs))[1]))
        v = vmax_beam * 1e3 / (W * d)
        worst_p = 0.0
        for p_ in cols:
            cb, ch = p_.col
            util, _bo, _v, _r = punching(p_.nu, p, cb, ch, d, m)
            worst_p = max(worst_p, util)
        if v <= vc_ and worst_p <= 1.0 and not bad_bearing:
            cf.h, cf.d, cf.bottom, cf.top, cf.trans = h, d, bottom[:2], (top[:2] if top else ()), trans[:2]
            cf.calc += [
                f"h = {h} mm, d = {d:.0f} mm",
                f"Along its length, as a beam {W:.0f} wide (w = qu B = {w:.0f} kN/m up, the columns' loads down): "
                f"sagging (tension at the bottom) {m_bot:.0f} kNm → Y{bottom[0]} at {bottom[1]} bottom"
                + (f"; hogging between the columns (tension at the top) {m_top:.0f} kNm → Y{top[0]} at {top[1]} top" if top else ""),
                f"Across, as a cantilever from the columns: Mu = {m_tr:.0f} kNm over {L:.0f} mm → Y{trans[0]} at {trans[1]} bottom",
                f"One-way shear at d from the columns' faces: vu = {v:.2f} ≤ φvc = {vc_:.2f} MPa (Table 22.5.5.1); "
                f"two-way shear at d/2 (cl 22.6.5.2): {worst_p:.2f} of φvc; column bearing within φ0.85f'c A1 × 2 "
                "(cl 22.8.3.2)",
            ]
            return cf
    cf.ok = False
    cf.problems.append(f"The combined footing under {refs} does not pass at 1500 mm deep: design it by hand, or use a raft."
                       + (f" Column bearing exceeds φ0.85f'c A1 × 2 at {', '.join(bad_bearing)}." if bad_bearing else ""))
    cf.h, cf.d = 1500, 1500 - c_ - 16
    cf.bottom, cf.trans = (25, 125), (25, 125)
    return cf


# --- strips ---------------------------------------------------------------------------------------------------------

def plain_depth(q_u: float, proj: float, m) -> int:
    """The least depth (25 mm steps) of a plain strip projecting `proj` mm with factored pressure q_u kN/m², Chapter 14:
    φMn = φ 0.42λ√f'c Sm ≥ Mu at the wall face and φVn = φ 0.11λ√f'c bw h ≥ Vu at h from it (cl 14.5.2.1, cl 14.5.5.1),
    with the thickness for strength 50 mm less than cast (cl 14.5.1.7)."""
    for h in range(200, 1200, 25):
        he = h - 50.0
        Mu = q_u * (proj / 1000) ** 2 / 2 * 1e6                     # Nmm per m
        Mn = 0.42 * LAMBDA_ * math.sqrt(m.fc) * 1000.0 * he ** 2 / 6
        Vu = q_u * max(proj - he, 0) / 1000 * 1e3                   # N per m
        Vn = 0.11 * LAMBDA_ * math.sqrt(m.fc) * 1000.0 * he
        if Mu <= PHI_PLAIN * Mn and Vu <= PHI_PLAIN * Vn:
            return h
    return 1200


LAMBDA_ = aci318.LAMBDA


def design_strip(s, basis):
    from .detailing.foundation_design import PAD_STEP, PLAIN_MAX, STRIP_DEPTH, STRIP_MIN, WALL_THICK, _mesh
    m = materials(basis)
    c_ = basis.cover_foundation
    q = basis.bearing
    rho = basis.concrete_density
    B = int(STRIP_MIN)
    while True:
        proj = (B - WALL_THICK) / 2
        plain = proj <= PLAIN_MAX
        n_u = GAMMA_G * s.load / (B / 1000)                     # kN/m², the wall at 1.4D
        if plain:
            h_plain = plain_depth(n_u, proj, m)
            h = max(STRIP_DEPTH, h_plain, int(math.ceil(proj / 25 - 1e-9)) * 25)   # Chapter 14 and the office's 45°
        else:
            M = n_u * (proj / 1000) ** 2 / 2
            for h in range(STRIP_DEPTH, 925, 25):
                d = h - c_ - 12
                f = _flex(M, 1000.0, d, m)
                if f["doubly"]:
                    continue
                tr = _mesh(max(f["As"], _as_min(1000.0, d, h, m)), (10, 12, 16), (200, 175, 150, 125))
                if tr is None:
                    continue
                v = n_u * max(proj - d, 0) / 1000 * 1e3 / (1000 * d)
                if v <= _phi_vc_stress(tr[2], 1000.0, d, m):
                    break
        p = (s.load + rho * h / 1000 * B / 1000) / (B / 1000)
        if p <= q or B >= 4000:
            break
        B += PAD_STEP
    s.B, s.h = B, h
    s.p_serv = round(p, 1)
    s.calc.append(f"Wall {s.load:.1f} kN/m (service) and the strip's own weight → width {B} mm (the office's "
                  f"{STRIP_MIN:.0f} at least), {h} mm deep: {s.p_serv:.0f} kN/m² {'≤' if p <= q else '>'} {q:g}")
    if p > q:
        s.ok = False
        s.problems.append(f"Strip {s.name} would need to be wider than 4 m: the ground is too weak for strips.")
    if plain:
        s.trans, s.long = (), ()
        s.calc.append(f"Plain concrete (Chapter 14): it projects a = {proj:.0f} mm beyond the wall; qu = 1.4 × wall / B = "
                      f"{n_u:.0f} kN/m²; φMn = φ 0.42λ√f'c Sm ≥ Mu and φVn = φ 0.11λ√f'c bw h ≥ Vu with φ = 0.60 and the "
                      f"thickness for strength h − 50 mm (cl 14.5.2.1, cl 14.5.5.1, cl 14.5.1.7): h ≥ {h_plain} mm; and the "
                      f"office's 45° spread (h ≥ a): h = {h} mm")
        return s
    d = h - c_ - 12
    n_long = max(3, int(math.ceil(aci318.as_min_slab(B, h, m) / area(12))))
    s.trans, s.long = tr[:2], (n_long, 12)
    s.calc += [f"Reinforced: it projects {proj:.0f} mm beyond the wall. Across, from the wall's face: qu = 1.4 × wall / B = "
               f"{n_u:.0f} kN/m², Mu = {M:.2f} kNm/m, d = {d:.0f} mm → Y{tr[0]} at {tr[1]} bottom; one-way shear at d "
               f"{v:.2f} MPa ≤ φvc (Table 22.5.5.1); along, {n_long}Y12 (shrinkage and temperature 0.0018Ag, cl 24.4.3.2)"]
    return s


# --- the raft -------------------------------------------------------------------------------------------------------

# the direct design method's shares for an end span of a flat plate without edge beams (cl 8.10.4.2), with the column
# strip taking 75% of the interior negative moment and 60% of the positive (cl 8.10.5, cl 8.10.6), the column strip half
# the panel's width: per metre of column strip, as fractions of the static moment per metre M0 = qu ln²/8
RAFT_NEG = 0.70 * 0.75 / 0.5        # over the columns (tension at the bottom of the inverted plate)
RAFT_POS = 0.52 * 0.60 / 0.5        # in the spans (tension at the top)


def design_raft(raft, pads, walls, spans, basis):
    from .detailing.foundation_design import RAFT_DEPTHS, RAFT_EDGE, _ceil50, _mesh
    m = materials(basis)
    c_ = basis.cover_foundation
    A = (raft.x1 - raft.x0) * (raft.y1 - raft.y0) / 1e6
    Ns = sum(p.gk + p.qk for p in pads) + walls
    Nu = sum(p.nu for p in pads) + GAMMA_G * walls
    l = max(spans) if spans else 5000.0
    raft.p_ult = Nu / A
    mo = raft.p_ult * (l / 1000) ** 2 / 8
    m_bot, m_top = RAFT_NEG * mo, RAFT_POS * mo
    heavy = max(pads, key=lambda p: p.nu)
    cb, ch = heavy.col
    short = min(spans) if spans else l
    hmin = max(l / 30.0 * aci318.min_depth_factor(m), 125.0)
    for h in RAFT_DEPTHS:
        if h < hmin:
            continue
        raft.p_serv = round((Ns + basis.concrete_density * h / 1000 * A) / A, 1)
        d = h - c_ - 20
        fb = _flex(m_bot, 1000.0, d, m)
        ft = _flex(m_top, 1000.0, d - 20, m)
        if fb["doubly"] or ft["doubly"]:
            continue
        bottom = _mesh(max(fb["As"], _as_min(1000.0, d, h, m)))
        top = _mesh(max(ft["As"], _as_min(1000.0, d, h, m)))
        if bottom is None or top is None:
            continue
        util, bo, vp, phivc = punching(heavy.nu, raft.p_ult, cb, ch, d, m)
        u1 = u2 = 0.0
        if util > 1.0:
            D = _ceil50(max(short / 3, max(cb, ch) + 2 * 2 * (h + 150)))
            done = False
            for hd in range(h + 150, h + 900, 50):
                dd = hd - c_ - 20
                fdb = _flex(m_bot, 1000.0, dd, m)
                db_ = _mesh(max(fdb["As"], _as_min(1000.0, dd, hd, m)))
                if db_ is None or fdb["doubly"]:
                    continue
                if max(cb, ch) + 2 * dd > D:
                    D = _ceil50(max(cb, ch) + 2 * dd + 100)
                u1 = punching(heavy.nu, raft.p_ult, cb, ch, dd, m)[0]
                u2 = punching(heavy.nu, raft.p_ult, D, D, d, m)[0]             # d/2 beyond the thickening's edge
                if u1 <= 1.0 and u2 <= 1.0:
                    raft.drop, raft.drop_h, raft.drop_bars = D, hd, db_[:2]
                    done = True
                    break
            if not done:
                continue
        raft.h, raft.d, raft.bottom, raft.top = h, d, bottom[:2], top[:2]
        raft.calc += [
            f"Raft {raft.x1 - raft.x0:.0f} × {raft.y1 - raft.y0:.0f} mm ({A:.1f} m²), {RAFT_EDGE:.0f} mm beyond the outer "
            f"columns: service load {Ns:.0f} kN with its own weight → {raft.p_serv:.0f} kN/m² "
            f"{'≤' if raft.p_serv <= basis.bearing else '>'} {basis.bearing:g}",
            f"Net factored pressure qu = ΣPu / A = {raft.p_ult:.1f} kN/m² (walls at 1.4D); longest span l = {l:.0f} mm; as "
            f"an inverted flat plate, M0 = qu ln²/8 = {mo:.1f} kNm/m (cl 8.10.3.2)",
            f"h = {h} mm (≥ ln/30 = {hmin:.0f} mm, Table 8.3.1.1), d = {d:.0f} mm. End span shares (cl 8.10.4.2) in the "
            f"column strip (cl 8.10.5, cl 8.10.6): over the columns 0.70 × 75% per half-width = {m_bot:.1f} kNm/m → "
            f"Y{bottom[0]} at {bottom[1]} bottom each way; spans 0.52 × 60% = {m_top:.1f} kNm/m → Y{top[0]} at {top[1]} "
            "top",
            f"Two-way shear at {heavy.ref} ({heavy.nu:.0f} kN) at d/2 (cl 22.6.4.1): vu = {vp:.2f} "
            f"{'≤' if not raft.drop else '>'} φvc = {phivc:.2f} MPa (cl 22.6.5.2)",
        ]
        if raft.drop:
            raft.calc.append(f"Rather than thicken the whole raft, it is thickened to {raft.drop_h} mm under every column, "
                             f"{raft.drop} mm square: two-way shear passes at d/2 inside the thickening ({u1:.2f} of φvc) "
                             f"and at d/2 beyond its edge ({u2:.2f} of φvc); Y{raft.drop_bars[0]} at {raft.drop_bars[1]} "
                             "each way at its bottom")
        return raft
    raft.ok = False
    raft.problems.append("The raft does not pass at 1500 mm: thicken it under the columns (drops) or use piles.")
    raft.h, raft.d, raft.bottom, raft.top = 1500, 1500 - c_ - 20, (25, 125), (25, 125)
    return raft


# --- pile caps ------------------------------------------------------------------------------------------------------

def pile_share(x_pile: float, x_section: float, dp: float) -> float:
    """The part of a pile's reaction that produces shear on a section (cl 13.4.2.5): all of it when the pile's centre is
    dp/2 or more outside the section, none when dp/2 or more inside, in proportion between. Distances from the column
    centre, outward positive."""
    return min(max((x_pile - x_section) / dp + 0.5, 0.0), 1.0)


def design_cap(cap, basis):
    from .detailing.foundation_design import CAP_EDGE, LAYOUTS, MAX_PILES, _grid_layout, _mesh
    from .detailing.foundation_design import _ceil50
    m = materials(basis)
    c_ = basis.cover_foundation
    phi = basis.pile_dia
    P = basis.pile_capacity
    p_ = cap.pads[0]
    N = sum(x.gk + x.qk for x in cap.pads)
    Nu = sum(x.nu for x in cap.pads)
    n = max(1, int(math.ceil(1.1 * N / P - 1e-9)))
    if n > MAX_PILES:
        cap.ok = False
        cap.problems.append(f"{p_.ref} needs {n} piles of {P:g} kN: a group this big is better as larger piles or a "
                            "piled raft. Design it by hand.")
        n = MAX_PILES
    s = 3 * phi
    layout = LAYOUTS.get(n) or _grid_layout(n)
    n = len(layout)
    cap.n = n
    xs = [(p_.x + ux * s, p_.y + uy * s) for ux, uy in layout]
    cap.piles = xs
    half = phi / 2 + CAP_EDGE
    cap.x0, cap.x1 = min(x for x, _ in xs) - half, max(x for x, _ in xs) + half
    cap.y0, cap.y1 = min(y for _, y in xs) - half, max(y for _, y in xs) + half
    cap.ties = n <= 2
    cb, ch = p_.col
    cap.calc += [f"Service load P = {N:.0f} kN; with 10% for the cap, 1.1P / {P:g} kN per pile → {n} pile{'s' if n > 1 else ''} "
                 f"of {phi:.0f} mm diameter at {s:.0f} mm centres (3φ)",
                 f"Cap {cap.x1 - cap.x0:.0f} × {cap.y1 - cap.y0:.0f} mm ({CAP_EDGE:.0f} mm beyond the piles)"]
    if n == 1:
        h = _ceil50(max(2 * phi, 600))
        cap.h, cap.d = h, h - c_ - 20
        cap.bars = _mesh(max(0.0013, 0.0018) * 1000 * h)[:2]
        cap.calc.append(f"One pile: the cap carries the column straight down; h = {h} mm with a nominal mesh "
                        f"Y{cap.bars[0]} at {cap.bars[1]} each way top and bottom (0.0018Ag, cl 24.4.3.2)")
    elif n > 6:
        _cap_by_bending(cap, Nu, basis)
    else:
        l = s
        Pu = Nu / n
        for h in range(_ceil50(max(2 * phi + 100, 500)), 2050, 50):
            d = h - c_ - 25
            T = Nu * l / (4 * d) if n == 2 else Nu * l / (9 * d) if n == 3 else Nu * l / (8 * d)
            As = T * 1e3 / (PHI_TIE * m.fy)
            width = (cap.y1 - cap.y0) if n == 2 else (cap.x1 - cap.x0)
            mesh = _mesh(max(As, _as_min(width, d, h, m)) / (width / 1000))
            if mesh is None:
                continue
            # one-way shear at d from the column face, each pile counted as cl 13.4.2.5 has it
            sec = cb / 2 + d
            V = max(sum(Pu * pile_share(px - p_.x, sec, phi) for px, _ in xs if px > p_.x),
                    sum(Pu * pile_share(p_.x - px, sec, phi) for px, _ in xs if px < p_.x))
            vu = V * 1e3 / (width * d)
            phivc = _phi_vc_stress(mesh[2], 1000.0, d, m)
            # two-way at d/2 from the column: the piles whose centres are inside it carry no shear across it
            reach = (cb + d) / 2
            Vp = Nu - sum(Pu * (1 - pile_share(max(abs(px - p_.x), abs(py - p_.y)), reach, phi)) for px, py in xs)
            bo = 2 * (cb + ch) + 4 * d
            vp = max(Vp, 0.0) * 1e3 / (bo * d)
            phivp = PHI_V * aci318.punching_vc(m, d, bo, max(cb, ch) / min(cb, ch))
            bcap, bok = bearing(Nu, cb, ch, m)
            if vu <= phivc and vp <= phivp and bok:
                cap.h, cap.d, cap.bars = h, d, mesh[:2]
                cap.calc += [f"h = {h} mm, d = {d:.0f} mm; strut-and-tie (Chapter 23): tie force T = {T:.0f} kN → As = "
                             f"T/(φ fy) = {As:.0f} mm² (φ = {PHI_TIE}) → Y{mesh[0]} at {mesh[1]} bottom, over the piles",
                             f"One-way shear at d from the column face, the piles' reactions counted as cl 13.4.2.5: Vu = "
                             f"{V:.0f} kN, vu = {vu:.2f} ≤ φvc = {phivc:.2f} MPa; two-way at d/2: vu = {vp:.2f} ≤ φvc = "
                             f"{phivp:.2f} MPa (cl 22.6.5.2); column bearing {Nu:.0f} ≤ {bcap:.0f} kN (cl 22.8.3.2)"]
                break
        else:
            cap.ok = False
            cap.problems.append(f"The pile cap under {p_.ref} does not pass at 2000 mm deep: design it by hand.")
            cap.h, cap.d, cap.bars = 2000, 2000 - c_ - 25, (25, 125)
    if cap.ties:
        cap.calc.append("One or two piles cannot hold a column upright on their own: the cap is tied to its neighbours "
                        "with ground beams " + ("both ways." if n == 1 else "across its piles' line."))
    return cap


def _cap_by_bending(cap, Nu, basis) -> None:
    from .detailing.foundation_design import _ceil50, _mesh
    m = materials(basis)
    c_ = basis.cover_foundation
    phi = basis.pile_dia
    p_ = cap.pads[0]
    cb, ch = p_.col
    Pu = Nu / cap.n
    W = {"x": cap.y1 - cap.y0, "y": cap.x1 - cap.x0}
    face = {"x": cb / 2, "y": ch / 2}
    off = {"x": [px - p_.x for px, _ in cap.piles], "y": [py - p_.y for _, py in cap.piles]}
    M = {ax: max(sum(Pu * (abs(o) - face[ax]) / 1000 for o in off[ax] if o * sgn > face[ax]) for sgn in (-1, 1))
         for ax in ("x", "y")}
    for h in range(_ceil50(max(2 * phi + 100, 600)), 3050, 50):
        d = h - c_ - 25
        mesh, worst, ok = {}, 0.0, True
        for ax in ("x", "y"):
            f = _flex(M[ax], W[ax], d, m)
            if f["doubly"]:
                ok = False
                break
            mesh[ax] = _mesh(max(f["As"], _as_min(W[ax], d, h, m)) / (W[ax] / 1000))
            if mesh[ax] is None:
                ok = False
                break
            phivc = _phi_vc_stress(mesh[ax][2], 1000.0, d, m)
            for sgn in (-1, 1):
                sec = face[ax] + d
                V = sum(Pu * pile_share(o * sgn, sec, phi) for o in off[ax] if o * sgn > 0)
                vu = V * 1e3 / (W[ax] * d)
                worst = max(worst, vu / phivc)
                if vu > phivc:
                    ok = False
        reach = (max(cb, ch) + d) / 2
        Vp = Nu - sum(Pu * (1 - pile_share(max(abs(px - p_.x), abs(py - p_.y)), reach, phi)) for px, py in cap.piles)
        bo = 2 * (cb + ch) + 4 * d
        up = max(Vp, 0.0) * 1e3 / (bo * d) / (PHI_V * aci318.punching_vc(m, d, bo, max(cb, ch) / min(cb, ch)))
        if ok and up <= 1.0 and bearing(Nu, cb, ch, m)[1]:
            bars = max((mesh["x"], mesh["y"]), key=lambda mm: mm[2])
            cap.h, cap.d, cap.bars = h, d, bars[:2]
            cap.calc += [f"{cap.n} piles: bending theory, each pile Pu/n = {Pu:.0f} kN; at the column faces "
                         f"Mu = {M['x']:.0f} kNm along x, {M['y']:.0f} kNm along y (cl 13.2.7.1)",
                         f"h = {h} mm, d = {d:.0f} mm → Y{bars[0]} at {bars[1]} each way, bottom (tension-controlled, φ = 0.90)",
                         f"One-way shear at d from the column faces, the piles counted as cl 13.4.2.5: worst {worst:.2f} "
                         f"of φvc; two-way at d/2 {up:.2f} of φvc (cl 22.6.5.2)"]
            return
    cap.ok = False
    cap.problems.append(f"The {cap.n}-pile cap under {p_.ref} does not pass at 3000 mm deep: design it by hand.")
    cap.h, cap.d, cap.bars = 3000, 3000 - c_ - 25, (25, 125)
