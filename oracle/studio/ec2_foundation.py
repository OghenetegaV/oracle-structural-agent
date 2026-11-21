"""Oracle Studio — Eurocode 2 Foundation Design (EN 1992-1-1:2004 with the UK National Annex)

Purpose:
    Every footing of a Eurocode 2 project, designed with the same methods and geometry as Studio's BS 8110
    foundations (oracle.studio.detailing.foundation_design: the office's order, the plan sizes from the allowable
    bearing pressure, strap footings on the boundary, combined footings, strips, the raft and its thickenings, pile
    caps), and the same records (Pad, GroundBeam, Combined, Strip, Raft, PileCap), so the foundation drawing, the
    3D model and the Design step take them as they are. The Eurocode parts:

    - bending by the rectangular stress block (K ≤ 0.167), with the office's 0.13% bh kept as a floor beside the
      minimum steel of cl 9.2.1.1 / 9.3.1.1;
    - shear in footings without links, VRd,c (cl 6.2.2), and near supports the 2d/av enhancement (cl 6.2.2(6));
    - punching of a column base (cl 6.4.4(2)): every control perimeter out to 2d from the column, rounded at the
      corners, with the ground pressure inside it deducted and vRd,c enhanced by 2d/a; at the column face
      vEd ≤ vRd,max = 0.5 ν fcd (cl 6.4.5(3));
    - ground beams as Eurocode 2 beams, shear by the variable strut method with B500 links;
    - plain strips to cl 12.9.3 (expression 12.13) as well as the office's 45° spread, the stricter governing;
    - the raft as an inverted flat slab, punching at 2d inside and beyond the thickenings, span/depth by
      expression 7.16 with K = 1.2 (flat slab);
    - pile caps by the same truss (tie forces) and bending theory, As = T / fyd.

Role in Oracle:
    Called by oracle.studio.detailing.foundation_design for a Eurocode 2 project (each design function hands over
    at its start); BS 8110 projects never reach it.

Dependencies:
    oracle.studio.ec2, detailing.foundation_design (records, constants, geometry helpers), bs8110 (bar areas).

Consumers:
    oracle.studio.detailing.foundation_design.

Status:
    Oracle Studio (design codes, Eurocode 2 phase 3: foundations).

Migration/Notes:
    Clause and expression numbers and the UK National Annex values (αcc 0.85, 1.0 in shear; γc 1.5, γs 1.15;
    αct,pl 0.6 for plain concrete) are written from knowledge of EN 1992-1-1:2004 and its UK NA, to be checked
    against the office's copies. The ground is still sized from the allowable bearing pressure of the design
    basis (presumed bearing values); an EN 1997 geotechnical design is the geotechnical engineer's.
"""

from __future__ import annotations

import math

from . import ec2
from .bs8110 import area

GAMMA_G = 1.35                      # walls and the footings' own weight at the ultimate limit state
ALPHA_CT_PL = 0.6                   # plain concrete in tension, UK NA


def materials(basis) -> ec2.Materials:
    return ec2.Materials(basis.fck, basis.fyk, basis.fywk, basis.cover_beam, basis.cover_column, basis.cover_slab)


def _flex(M, b, d, m):
    return ec2.flexure(max(M, 0.0), b, d, m)


def _as_min(b, d, h, m) -> float:
    """Eurocode 2's minimum (cl 9.2.1.1, 9.3.1.1) and the office's 0.13% bh, whichever is more."""
    return max(ec2.as_min_beam(b, d, m), 0.0013 * b * h)


def _vrdc_stress(As, b, d, m) -> float:
    """vRd,c (MPa), cl 6.2.2, no shear reinforcement."""
    return ec2.vrd_c(max(As, 1.0), b, d, m)[0] * 1e3 / (b * d)


def _vrd_max_face(m) -> float:
    """At the column face: 0.5 ν fcd, ν = 0.6(1 − fck/250), fcd = fck/γc (cl 6.4.5(3))."""
    return 0.5 * 0.6 * (1 - m.fck / 250.0) * m.fck / ec2.GAMMA_C


def punching(Ru, p, cb, ch, d, vrdc, edges=None, beta=1.0) -> tuple:
    """A column base (cl 6.4.4(2)): every control perimeter a = d/4 … 2d from the column faces, rounded at the
    corners; VEd,red = β Ru − p × (the area inside it); vEd = VEd,red/(u d) ≤ vRd,c × 2d/a. `edges`: the clear
    distances from the column faces to the footing's edges (a perimeter reaching past an edge is not a closed
    perimeter, and is not checked). Returns (worst utilisation, the a it occurs at, vEd there, the resistance there),
    or (0, None, 0, 0) when no control perimeter fits inside the footing."""
    worst = (0.0, None, 0.0, 0.0)
    lim = min(edges) if edges else float("inf")
    for k in range(1, 9):
        a = d * k / 4.0
        if a > lim + 1e-6:
            break
        u = 2 * (cb + ch) + 2 * math.pi * a
        inside = cb * ch + 2 * a * (cb + ch) + math.pi * a * a
        V = max(beta * Ru - p * inside / 1e6, 0.0)
        v = V * 1e3 / (u * d)
        res = vrdc * 2 * d / a
        if v / res > worst[0]:
            worst = (v / res, a, v, res)
    return worst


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
    lines.insert(0, f"Service load N = Gk + Qk = {pad.gk:.0f} + {pad.qk:.0f} = {N:.0f} kN; with 10% for the footing, "
                    f"area = 1.1N / {q:g} = {1.1 * R / q:.2f} m²{' (of R)' if strapped else ''} → {shape}"
                    + (f" (from {PAD_MIN}, in {PAD_STEP} mm steps)" if size is None else ""))
    lines.append(f"Bearing pressure under service load {pad.p_serv:.0f} kN/m² {'≤' if pad.p_serv <= q + 0.5 else '>'} "
                 f"{q:g} kN/m² (allowable, presumed bearing value); ultimate pressure p = NEd/A = {p:.0f} kN/m²")
    pad.calc += lines
    xc, yc = Lx / 2 - ex, Ly / 2 - ey
    along = {ax for ax, _l, _e in strapped}
    ax_ = 0.0 if "x" in along else max(xc - cb / 2, Lx - xc - cb / 2)
    ay_ = 0.0 if "y" in along else max(yc - ch / 2, Ly - yc - ch / 2)
    Mx = p * Ly / 1000 * (ax_ / 1000) ** 2 / 2
    My = p * Lx / 1000 * (ay_ / 1000) ** 2 / 2
    vface_max = _vrd_max_face(m)
    beta = 1.0 if not (ex or ey or strapped) else 1.15
    u0 = (cb if 0 < yc - ch / 2 else 0) + (cb if yc + ch / 2 < Ly else 0) + (ch if 0 < xc - cb / 2 else 0) + \
         (ch if xc + cb / 2 < Lx else 0)
    u0 = max(u0, cb + ch)
    edges = [xc - cb / 2, Lx - xc - cb / 2, yc - ch / 2, Ly - yc - ch / 2]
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
        vcx = _vrdc_stress(nx * area(dia), Ly, d, m)
        vcy = _vrdc_stress(ny * area(dia), Lx, d, m)
        vx = p * Ly / 1000 * max(ax_ - d, 0) / 1000 * 1e3 / (Ly * d)
        vy = p * Lx / 1000 * max(ay_ - d, 0) / 1000 * 1e3 / (Lx * d)
        rho = math.sqrt((nx * area(dia) / (Ly * d)) * (ny * area(dia) / (Lx * d)))
        vrdc_p = _vrdc_stress(rho * 1000 * d, 1000.0, d, m)
        util, a_, vp, res = punching(Ru, p, cb, ch, d, vrdc_p, edges, beta)
        vface = beta * Ru * 1e3 / (u0 * d)
        if vx <= vcx and vy <= vcy and util <= 1.0 and vface <= vface_max:
            pad.h, pad.d, pad.dia, pad.n, pad.n_y, pad.spacing = h, d, dia, nx, ny, s
            nominal = " (nominal: the strap carries this way)"
            pad.calc += [
                f"Try h = {h} mm, d = h − cover − φ = {d:.0f} mm; fck = {m.fck:g} MPa, fyd = {m.fyd:.0f} MPa",
                f"Bending at the {'strap or ' if strapped else ''}column face: along x, a = {ax_:.0f} mm, "
                f"M = pLy·a²/2 = {Mx:.1f} kNm{nominal if 'x' in along else ''}; along y, a = {ay_:.0f} mm, M = {My:.1f} kNm"
                f"{nominal if 'y' in along else ''}; K = M/(b d² fck) = {max(fx_['K'], fy_['K']):.3f} ≤ 0.167; "
                f"As,min = max(0.26 fctm/fyk b d, 0.13% bh) (cl 9.2.1.1)",
                (f"→ {nx}Y{dia} at {s} along x and {ny}Y{dia} at {s} along y" if nx != ny else
                 f"→ {nx}Y{dia} at {s} ({nx * area(dia):.0f} mm²) each way") + ", U-bars turned up the sides",
                f"Shear at d from the face: v = {max(vx, vy):.2f} MPa ≤ vRd,c = {min(vcx, vcy):.2f} MPa (cl 6.2.2)",
                (f"Punching (cl 6.4.4(2)): control perimeters a = d/4 … 2d with the ground pressure inside deducted, "
                 f"β = {beta:g}; worst at a = {a_:.0f} mm: vEd = {vp:.2f} ≤ vRd,c × 2d/a = {res:.2f} MPa"
                 if a_ else "Punching: no control perimeter closes inside the footing, so the column face governs"),
                f"Column face (cl 6.4.5(3)): vEd = β NEd/(u0 d) = {vface:.2f} ≤ vRd,max = 0.5 ν fcd = {vface_max:.2f} MPa",
            ]
            return pad
        pad.calc.append(f"h = {h} mm: shear {max(vx, vy):.2f} against {min(vcx, vcy):.2f} MPa, punching at "
                        f"{util:.2f} of its resistance, column face {vface:.2f} against {vface_max:.2f} MPa: not enough")
    pad.ok = False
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
    asw = 2 * area(10)
    if reversible:
        gb.M = gb.Ms = max(gb.M, gb.Ms)
    nu = 0.6 * (1 - m.fck / 250.0)
    fcd_v = m.fck / ec2.GAMMA_C
    for h in GB_DEPTHS:
        d = h - c_ - 10 - 8
        z = 0.9 * d
        ft, fb = _flex(gb.M, b, d, m), _flex(gb.Ms, b, d, m)
        vrd_max = b * z * nu * fcd_v / (2.5 + 1 / 2.5) / 1e3                 # cot θ = 2.5
        if ft["doubly"] or fb["doubly"] or gb.V > b * z * nu * fcd_v / 2.0 / 1e3:
            continue
        top = _bars_for(max(ft["As"], _as_min(b, d, h, m)), b, c_)
        bottom = _bars_for(max(fb["As"], _as_min(b, d, h, m)), b, c_)
        vrdc = ec2.vrd_c(min(top[0] * area(top[1]), bottom[0] * area(bottom[1])), b, d, m)[0]
        if gb.V <= vrd_max:
            cot = 2.5
        else:
            cot = 1 / math.tan(0.5 * math.asin(min(2 * gb.V * 1e3 / (b * z * nu * fcd_v), 1.0)))
        rho_w_min = 0.08 * math.sqrt(m.fck) / m.fywk
        need = max(gb.V * 1e3 / (z * m.fywd * cot) if gb.V > vrdc else 0.0, rho_w_min * b)      # Asw/s, mm²/mm
        sv = int(min(0.75 * d, asw / need, 300) // 25 * 25)
        gb.h, gb.d, gb.links, gb.top, gb.bottom = h, d, (10, sv), top, bottom
        gb.calc += [f"{gb.width} × {h} mm, d = {d:.0f} mm: hogging {gb.M:.0f} kNm → {top[0]}Y{top[1]} top; sagging "
                    f"{gb.Ms:.0f} kNm → {bottom[0]}Y{bottom[1]} bottom (As,min = max(0.26 fctm/fyk b d, 0.13% bh) = "
                    f"{_as_min(b, d, h, m):.0f} mm²)",
                    f"Shear VEd = {gb.V:.0f} kN, VRd,c = {vrdc:.0f} kN (cl 6.2.2); Asw/s = VEd/(z fywd cot θ), cot θ = "
                    f"{cot:.2f}, ρw,min = 0.08√fck/fywk (cl 9.2.2) → 10 mm links at {sv} (≤ 0.75d, cl 6.2.3)"]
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
                f"Service load N = {N:.0f} kN, resultant at ({xr:.0f}, {yr:.0f}); area needed 1.1N / {q:g} = {need / 1e6:.2f} m²",
                f"Square {square[0]} × {square[1]} or rectangle {rect[0]} × {rect[1]} mm: the {cf.shape} one is smaller "
                f"→ {Lx:.0f} × {Ly:.0f} mm, centred on the resultant (uniform pressure)",
                f"Service pressure {cf.p_serv:.0f} kN/m² ≤ {q:g}; ultimate p = {p:.0f} kN/m²"]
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
    vface_max = _vrd_max_face(m)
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
        vc = _vrdc_stress(bottom[2] * W / 1000, W, d, m)
        vmax_beam = 0.0
        for xi, _nu, c_len, _t in pos:
            for xs in (xi - c_len / 2 - d, xi + c_len / 2 + d):
                if 0 < xs < L:
                    vmax_beam = max(vmax_beam, abs(min(Vs, key=lambda q_: abs(q_[0] - xs))[1]))
        v = vmax_beam * 1e3 / (W * d)
        worst_p, worst_face = 0.0, 0.0
        for p_ in cols:
            cb, ch = p_.col
            util, _a, _v, _r = punching(p_.nu, p, cb, ch, d, vc)
            worst_p = max(worst_p, util)
            worst_face = max(worst_face, p_.nu * 1e3 / (2 * (cb + ch) * d))
        if v <= vc and worst_p <= 1.0 and worst_face <= vface_max:
            cf.h, cf.d, cf.bottom, cf.top, cf.trans = h, d, bottom[:2], (top[:2] if top else ()), trans[:2]
            cf.calc += [
                f"h = {h} mm, d = {d:.0f} mm",
                f"Along its length, as a beam {W:.0f} wide (w = pB = {w:.0f} kN/m up, the columns' loads down): "
                f"sagging (tension at the bottom) {m_bot:.0f} kNm → Y{bottom[0]} at {bottom[1]} bottom"
                + (f"; hogging between the columns (tension at the top) {m_top:.0f} kNm → Y{top[0]} at {top[1]} top" if top else ""),
                f"Across, as a cantilever from the columns: M = {m_tr:.0f} kNm over {L:.0f} mm → Y{trans[0]} at {trans[1]} bottom",
                f"Shear at d from the columns' faces: v = {v:.2f} ≤ vRd,c = {vc:.2f} MPa (cl 6.2.2); punching "
                f"(cl 6.4.4(2), perimeters to 2d): {worst_p:.2f} of the resistance; column face {worst_face:.2f} ≤ "
                f"vRd,max = {vface_max:.2f} MPa (cl 6.4.5(3))",
            ]
            return cf
    cf.ok = False
    cf.problems.append(f"The combined footing under {refs} does not pass at 1500 mm deep: design it by hand, or use a raft.")
    cf.h, cf.d = 1500, 1500 - c_ - 16
    cf.bottom, cf.trans = (25, 125), (25, 125)
    return cf


# --- strips ---------------------------------------------------------------------------------------------------------

def plain_depth_ratio(sigma_gd: float, m) -> float:
    """The least hF/a of a plain footing, expression 12.13: 0.85 hF/a ≥ √(3 σgd / fctd,pl), fctd,pl =
    αct,pl fctk,0.05/γc with fctk,0.05 = 0.7 fctm (Table 3.1)."""
    fctd_pl = ALPHA_CT_PL * 0.7 * m.fctm / ec2.GAMMA_C
    return math.sqrt(3 * sigma_gd / fctd_pl) / 0.85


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
        n_u = GAMMA_G * s.load / (B / 1000)                     # kN/m², the wall at 1.35
        if plain:
            ratio = plain_depth_ratio(n_u / 1000.0, m)
            need = max(proj, ratio * proj)                       # the office's 45° and expression 12.13
            h = max(STRIP_DEPTH, int(math.ceil(need / 25 - 1e-9)) * 25)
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
                if v <= _vrdc_stress(tr[2], 1000.0, d, m):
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
        s.calc.append(f"Plain concrete (cl 12.9.3): it projects a = {proj:.0f} mm beyond the wall; σgd = 1.35 × wall / B = "
                      f"{n_u:.0f} kN/m², fctd,pl = αct,pl fctk,0.05/γc = {ALPHA_CT_PL * 0.7 * m.fctm / ec2.GAMMA_C:.2f} MPa: "
                      f"hF/a ≥ √(3σgd/fctd,pl)/0.85 = {ratio:.2f} (expression 12.13), and the office's 45° spread "
                      f"(hF ≥ a): h = {h} mm")
        return s
    d = h - c_ - 12
    n_long = max(3, int(math.ceil(0.0013 * B * h / area(12))))
    s.trans, s.long = tr[:2], (n_long, 12)
    s.calc += [f"Reinforced: it projects {proj:.0f} mm beyond the wall. Across, from the wall's face: p = 1.35 × wall / B = "
               f"{n_u:.0f} kN/m², M = {M:.2f} kNm/m, d = {d:.0f} mm → Y{tr[0]} at {tr[1]} bottom; shear at d "
               f"{v:.2f} MPa ≤ vRd,c (cl 6.2.2); along, {n_long}Y12 (0.13% bh)"]
    return s


# --- the raft -------------------------------------------------------------------------------------------------------

def design_raft(raft, pads, walls, spans, basis):
    from .detailing.foundation_design import RAFT_DEPTHS, RAFT_EDGE, _ceil50, _mesh
    m = materials(basis)
    c_ = basis.cover_foundation
    A = (raft.x1 - raft.x0) * (raft.y1 - raft.y0) / 1e6
    Ns = sum(p.gk + p.qk for p in pads) + walls
    Nu = sum(p.nu for p in pads) + GAMMA_G * walls
    l = max(spans) if spans else 5000.0
    raft.p_ult = Nu / A
    mo = 0.086 * raft.p_ult * (l / 1000) ** 2
    m_bot, m_top = 1.5 * mo, 1.1 * mo
    heavy = max(pads, key=lambda p: p.nu)
    cb, ch = heavy.col
    short = min(spans) if spans else l
    vface_max = _vrd_max_face(m)
    for h in RAFT_DEPTHS:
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
        vc = _vrdc_stress(bottom[2], 1000.0, d, m)
        u = 2 * (cb + ch) + 2 * math.pi * 2 * d
        Vp = heavy.nu - raft.p_ult * (cb * ch + 4 * d * (cb + ch) + math.pi * 4 * d * d) / 1e6
        vp = max(Vp, 0) * 1e3 / (u * d)
        defl = l / d
        allowed = ec2.deflection_limit(max(ft["As"], _as_min(1000.0, d, h, m)) / (1000 * d), m.fck, 1.2)
        if defl > allowed * 1.2:
            continue
        v1 = vcd = v2 = 0.0
        if vp > vc:
            D = _ceil50(max(short / 3, max(cb, ch) + 2 * 2 * (h + 150)))
            done = False
            for hd in range(h + 150, h + 900, 50):
                dd = hd - c_ - 20
                fdb = _flex(m_bot, 1000.0, dd, m)
                db_ = _mesh(max(fdb["As"], _as_min(1000.0, dd, hd, m)))
                if db_ is None or fdb["doubly"]:
                    continue
                vcd = _vrdc_stress(db_[2], 1000.0, dd, m)
                if max(cb, ch) + 4 * dd > D:
                    D = _ceil50(max(cb, ch) + 4 * dd + 100)
                u1 = 2 * (cb + ch) + 2 * math.pi * 2 * dd
                v1 = max(heavy.nu - raft.p_ult * (cb * ch + 4 * dd * (cb + ch) + math.pi * 4 * dd * dd) / 1e6, 0) * 1e3 / (u1 * dd)
                u2 = 4 * D + 2 * math.pi * 2 * d                       # 2d beyond the thickening's edge (cl 6.4.2)
                v2 = max(heavy.nu - raft.p_ult * (D * D + 4 * d * 2 * D + math.pi * 4 * d * d) / 1e6, 0) * 1e3 / (u2 * d)
                vface = heavy.nu * 1e3 / (2 * (cb + ch) * dd)
                if v1 <= vcd and v2 <= vc and vface <= vface_max:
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
            f"Net ultimate pressure p = ΣNEd / A = {raft.p_ult:.1f} kN/m² (walls at 1.35); longest span l = {l:.0f} mm; "
            f"as an inverted flat slab, end span 0.086pl² = {mo:.1f} kNm/m (the coefficient UK practice uses)",
            f"h = {h} mm, d = {d:.0f} mm. Column strips 75% of the moment over the columns (×1.5 per m): {m_bot:.1f} kNm/m → "
            f"Y{bottom[0]} at {bottom[1]} bottom each way; spans 55% (×1.1): {m_top:.1f} kNm/m → Y{top[0]} at {top[1]} top "
            "(within Annex I's column-strip shares)",
            f"Punching at {heavy.ref} ({heavy.nu:.0f} kN) at 2d (cl 6.4.2): vEd = {vp:.2f} "
            f"{'≤' if not raft.drop else '>'} vRd,c = {vc:.2f} MPa; span/d = {defl:.1f} against "
            f"{allowed:.1f} (expression 7.16, K = 1.2 flat slab)",
        ]
        if raft.drop:
            raft.calc.append(f"Rather than thicken the whole raft, it is thickened to {raft.drop_h} mm under every column, "
                             f"{raft.drop} mm square: punching passes at 2d inside the thickening ({v1:.2f} ≤ {vcd:.2f}) and "
                             f"at 2d beyond its edge ({v2:.2f} ≤ {vc:.2f} MPa); Y{raft.drop_bars[0]} at {raft.drop_bars[1]} "
                             "each way at its bottom")
        return raft
    raft.ok = False
    raft.problems.append("The raft does not pass at 1500 mm: thicken it under the columns (drops) or use piles.")
    raft.h, raft.d, raft.bottom, raft.top = 1500, 1500 - c_ - 20, (25, 125), (25, 125)
    return raft


# --- pile caps ------------------------------------------------------------------------------------------------------

def _enh(d: float, av: float) -> float:
    """2d/av for loads close to a support (cl 6.2.2(6): VEd reduced by β = av/2d, av not less than 0.5d)."""
    return 2 * d / max(av, 0.5 * d)


def design_cap(cap, basis):
    from .detailing.foundation_design import CAP_EDGE, LAYOUTS, MAX_PILES, _ceil50, _grid_layout, _mesh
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
    cap.calc += [f"Service load N = {N:.0f} kN; with 10% for the cap, 1.1N / {P:g} kN per pile → {n} pile{'s' if n > 1 else ''} "
                 f"of {phi:.0f} mm diameter at {s:.0f} mm centres (3φ)",
                 f"Cap {cap.x1 - cap.x0:.0f} × {cap.y1 - cap.y0:.0f} mm ({CAP_EDGE:.0f} mm beyond the piles)"]
    vface_max = _vrd_max_face(m)
    if n == 1:
        h = _ceil50(max(2 * phi, 600))
        cap.h, cap.d = h, h - c_ - 20
        cap.bars = _mesh(0.0013 * 1000 * h)[:2]
        cap.calc.append(f"One pile: the cap carries the column straight down; h = {h} mm with a nominal mesh "
                        f"Y{cap.bars[0]} at {cap.bars[1]} each way top and bottom (0.13% bh)")
    elif n > 6:
        _cap_by_bending(cap, Nu, basis)
    else:
        l = s
        for h in range(_ceil50(max(2 * phi + 100, 500)), 2050, 50):
            d = h - c_ - 25
            T = Nu * l / (4 * d) if n == 2 else Nu * l / (9 * d) if n == 3 else Nu * l / (8 * d)
            As = T * 1e3 / m.fyd
            width = (cap.y1 - cap.y0) if n == 2 else (cap.x1 - cap.x0)
            mesh = _mesh(max(As, _as_min(width, d, h, m)) / (width / 1000))
            if mesh is None:
                continue
            av = max(l / 2 - cb / 2 - phi / 2 + phi / 5, 0.1 * d)
            vc = _vrdc_stress(mesh[2], 1000.0, d, m) * _enh(d, av)
            V = Nu / 2 if n <= 4 else Nu * 0.6
            v = V * 1e3 / (width * d)
            vlim = 0.5 * 0.6 * (1 - m.fck / 250.0) * m.fck / ec2.GAMMA_C
            vface = Nu * 1e3 / (2 * (cb + ch) * d)
            if v <= vc and v <= vlim and vface <= vface_max:
                cap.h, cap.d, cap.bars = h, d, mesh[:2]
                cap.calc += [f"h = {h} mm, d = {d:.0f} mm; truss (tie forces, as strut-and-tie, cl 6.5): T = {T:.0f} kN → "
                             f"As = T/fyd = {As:.0f} mm² → Y{mesh[0]} at {mesh[1]} bottom, over the piles",
                             f"Shear across the column's faces: av = {av:.0f} mm, v = {v:.2f} ≤ vRd,c × 2d/av = {vc:.2f} MPa "
                             f"(cl 6.2.2(6)) and ≤ 0.5 ν fcd = {vlim:.2f}; column face {vface:.2f} ≤ {vface_max:.2f} MPa"]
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
    vface_max = _vrd_max_face(m)
    vlim = 0.5 * 0.6 * (1 - m.fck / 250.0) * m.fck / ec2.GAMMA_C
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
            vc = _vrdc_stress(mesh[ax][2], 1000.0, d, m)
            for sgn in (-1, 1):
                rows = sorted({round(abs(o)) for o in off[ax] if o * sgn > face[ax]})
                for r in rows:
                    sec = r - phi / 2 + 0.2 * phi
                    av = max(sec - face[ax], 0.0)
                    V = Pu * sum(1 for o in off[ax] if o * sgn >= r - 1)
                    v = V * 1e3 / (W[ax] * d)
                    cap_v = vc * _enh(d, av)
                    worst = max(worst, v / cap_v)
                    if v > cap_v or v > vlim:
                        ok = False
        vface = Nu * 1e3 / (2 * (cb + ch) * d)
        if ok and vface <= vface_max:
            bars = max((mesh["x"], mesh["y"]), key=lambda mm: mm[2])
            cap.h, cap.d, cap.bars = h, d, bars[:2]
            cap.calc += [f"{cap.n} piles: bending theory, each pile NEd/n = {Pu:.0f} kN; at the column faces "
                         f"M = {M['x']:.0f} kNm along x, {M['y']:.0f} kNm along y",
                         f"h = {h} mm, d = {d:.0f} mm → Y{bars[0]} at {bars[1]} each way, bottom (As = M/(fyd z))",
                         f"Shear at each row of piles (20%φ inside their faces), vRd,c × 2d/av (cl 6.2.2(6)): worst "
                         f"{worst:.2f} of the resistance; column face {vface:.2f} ≤ {vface_max:.2f} MPa"]
            return
    cap.ok = False
    cap.problems.append(f"The {cap.n}-pile cap under {p_.ref} does not pass at 3000 mm deep: design it by hand.")
    cap.h, cap.d, cap.bars = 3000, 3000 - c_ - 25, (25, 125)
