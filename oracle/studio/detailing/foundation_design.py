"""Oracle Studio — Foundation Design

Purpose:
    Chooses and designs the building's foundations from the STAAD.Pro support reactions and the allowable bearing
    pressure, in the office's order of preference:
      1. square pad footings under the columns, with strip footings under the ground-floor walls (no plinth beams
         unless something needs them);
      2. a combined footing (square or rectangular, whichever is smaller) where pads would overlap or come within
         300 mm of each other;
      3. a raft, where the footings would cover more than half the building's footprint;
      4. piles with pile caps, where even a raft would press the ground harder than it can take.
    The engineer can fix the system instead (pads, raft or piles). Everything is to BS 8110-1: pads and combined
    footings cl 3.11.2–3.11.3 with punching cl 3.7.7; the raft as an inverted flat slab (cl 3.7, Tables 3.12 and
    3.18); pile caps cl 3.11.4 (the truss method, shear with the av enhancement).

Role in Oracle:
    The foundation design on the Design step and the source of the foundation drawing (S-101); every column's base
    (what it stands on and how deep) sets the column starters on S-301.

Dependencies:
    oracle.studio.bs8110, oracle.studio.detailing.slab (bar spacing). Standard library.

Consumers:
    oracle.studio.detailing.foundation, run, column; oracle.studio.design; tests.

Status:
    Oracle Studio (detailing).

Migration/Notes:
    The column bases are pinned in the STAAD model, so footings carry vertical load (and a little shear), no moment.
    Pile capacities come from the site investigation: the design basis carries the working load of one pile.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

from ..bs8110 import area, flexure, vc_table38

PAD_MIN = 1000                        # mm, the smallest footing
PAD_STEP = 50                         # footings grow in 50 mm steps
PAD_DEPTHS = (300, 350, 400, 450, 500)
PAD_BARS = (10, 12)
PAD_SPACINGS = (200, 175, 150, 125)
BIG_BARS = (12, 16, 20, 25)           # combined footings, rafts and pile caps
CLOSE = 300.0                         # footings closer than this are combined
PROJECTION = 300.0                    # a combined footing reaches at least this beyond its columns' faces
STRIP_MIN = 675.0                     # the office's strip (and thickening) width
STRIP_DEPTH = 225                     # and its depth
WALL_THICK = 225.0
RAFT_RATIO = 0.5                      # footings over more than half the footprint: a raft
RAFT_EDGE = 500.0                     # the raft beyond the outer columns' faces
RAFT_DEPTHS = tuple(range(300, 1550, 50))
CAP_EDGE = 150.0                      # a pile cap beyond its piles' faces

SYSTEMS = {
    "auto": "Studio chooses: pads and strips, combined footings where needed, else a raft, else piles",
    "pads": "Pads and strips (combined footings where pads would touch)",
    "raft": "A raft under the whole building",
    "piles": "Piles with pile caps",
}


def _ceil50(v: float) -> int:
    return int(math.ceil(v / PAD_STEP - 1e-9) * PAD_STEP)


def _mesh(as_req: float, dias=BIG_BARS, spacings=PAD_SPACINGS) -> tuple:
    """(dia, spacing, As per m): the lightest bar at the widest spacing that gives As (mm² per m)."""
    for dia in dias:
        for s in spacings:
            prov = 1000.0 * area(dia) / s
            if prov + 1e-6 >= as_req:
                return dia, s, prov
    dia, s = dias[-1], spacings[-1]
    return dia, s, 1000.0 * area(dia) / s


# --- pads -----------------------------------------------------------------------------------------------------------------

@dataclass
class Pad:
    ref: str
    x: float
    y: float
    col: tuple                  # column b x h, mm
    col_bars: tuple             # (n, dia) of the ground-storey column
    gk: float
    qk: float
    nu: float
    B: int = 0
    h: int = 0
    d: float = 0.0
    dia: int = 12
    n: int = 0
    spacing: int = 0
    p_serv: float = 0.0
    p_ult: float = 0.0
    calc: list = field(default_factory=list)
    ok: bool = True
    problems: list = field(default_factory=list)
    type: str = ""
    kind: str = "pad"           # what the column stands on: "pad" | "combined" | "raft" | "pile cap"
    on: str = ""                # the name of that footing ("CF1", "RAFT", "PC2")


def design_pad(pad: Pad, basis) -> Pad:
    """A square pad: the smallest B (from 1000 mm, in 50 mm steps) the soil carries, then the first depth of
    300, 350, 400, 450, 500 mm at which bending, shear, punching and the column face all pass with Y10 or Y12
    at 200, 175, 150 or 125 mm each way."""
    fcu, fy, c_ = basis.fcu, basis.fy, basis.cover_foundation
    q = basis.bearing
    n_serv = pad.gk + pad.qk
    area_req = 1.1 * n_serv / q
    B = max(PAD_MIN, _ceil50(math.sqrt(area_req) * 1000))
    pad.B = B
    Bm = B / 1000
    pad.p_serv = round(1.1 * n_serv / Bm ** 2, 1)
    pad.p_ult = p = pad.nu / Bm ** 2                                   # kN/m², net upward at ultimate
    cb, ch = pad.col
    cmin = min(cb, ch)
    a = (B - cmin) / 2
    pad.calc += [f"Service load N = Gk + Qk = {pad.gk:.0f} + {pad.qk:.0f} = {n_serv:.0f} kN; with 10% for the footing, "
                 f"area = 1.1N / {q:g} = {area_req:.2f} m² → B = {B} mm square (from {PAD_MIN}, in {PAD_STEP} mm steps)",
                 f"Bearing pressure under service load {pad.p_serv:.0f} kN/m² ≤ {q:g} kN/m²; ultimate pressure p = {p:.0f} kN/m²"]
    span = B - 2 * c_
    for h in PAD_DEPTHS:
        best = None
        for dia in PAD_BARS:
            d = h - c_ - dia
            M = p * Bm * (a / 1000) ** 2 / 2                            # kNm across the full width
            f = flexure(M, B, d, fcu, fy)
            if f["doubly"]:
                continue
            As = max(f["As"], 0.0013 * B * h)
            for s in PAD_SPACINGS:
                n = int((span - dia) // s) + 1
                if n * area(dia) + 1e-6 >= As:
                    best = (dia, d, M, f, As, n, s)
                    break
            if best:
                break
        if best is None:
            pad.calc.append(f"h = {h} mm: Y12 at 125 is not enough for the bending")
            continue
        dia, d, M, f, As, n, s = best
        As_prov = n * area(dia)
        vc = vc_table38(As_prov, B, d, fcu)
        V = p * Bm * max(a - d, 0) / 1000
        v = V * 1e3 / (B * d)
        crit = 3 * d
        if cb + crit < B and ch + crit < B:
            u = 2 * (cb + ch) + 4 * crit
            Vp = pad.nu - p * (cb + crit) * (ch + crit) / 1e6
            vp = Vp * 1e3 / (u * d)
        else:
            u, Vp, vp = 0, 0.0, 0.0
        vface = pad.nu * 1e3 / (2 * (cb + ch) * d)
        vmax = min(0.8 * math.sqrt(fcu), 5.0)
        if v <= vc and vp <= vc and vface <= vmax:
            pad.h, pad.d, pad.dia, pad.n, pad.spacing = h, d, dia, n, s
            pad.calc += [
                f"Try h = {h} mm, d = h − cover − φ = {d:.0f} mm",
                f"Bending at the column face (cl 3.11.2.2): a = {a:.0f} mm, M = pBa²/2 = {M:.1f} kNm, K = {f['K']:.3f}, "
                f"z = {f['z']:.0f} mm, As = {f['As']:.0f} mm² (min 0.13% bh = {0.0013 * B * h:.0f}) → {n}Y{dia} at {s} "
                f"({As_prov:.0f} mm²) each way",
                f"Shear at d from the face (cl 3.11.3.3): V = {V:.0f} kN, v = {v:.2f} N/mm² ≤ vc = {vc:.2f} N/mm²",
                (f"Punching at 1.5d (cl 3.7.7): u = {u:.0f} mm, V = {Vp:.0f} kN, v = {vp:.2f} N/mm² ≤ vc = {vc:.2f} N/mm²"
                 if u else "Punching: the critical perimeter at 1.5d lies outside the footing, no check needed"),
                f"Column face (cl 3.7.7.2): v = N/(u₀d) = {vface:.2f} N/mm² ≤ {vmax:.2f} N/mm²",
            ]
            return pad
        pad.calc.append(f"h = {h} mm: shear {v:.2f}, punching {vp:.2f} against vc = {vc:.2f} N/mm², column face "
                        f"{vface:.2f} against {vmax:.2f}: not enough")
    pad.ok = False
    pad.problems.append(f"The footing at {pad.ref} does not pass at {PAD_DEPTHS[-1]} mm deep with Y12 at 125: check the "
                        "loads and the bearing pressure, or design it by hand (a deeper or reinforced-for-shear base).")
    h = PAD_DEPTHS[-1]
    pad.h, pad.d = h, h - c_ - 12
    n = int((span - 12) // 125) + 1
    pad.dia, pad.n, pad.spacing = 12, n, 125
    return pad


# --- combined footings ------------------------------------------------------------------------------------------------------

@dataclass
class Combined:
    name: str
    pads: list                  # the Pad of each column on it
    x0: float = 0.0             # plan rectangle
    y0: float = 0.0
    x1: float = 0.0
    y1: float = 0.0
    shape: str = "rectangular"  # "square" | "rectangular"
    axis: str = "x"             # its long axis
    h: int = 0
    d: float = 0.0
    bottom: tuple = ()          # (dia, spacing) along the long axis, bottom
    top: tuple = ()             # along the long axis, top (between the columns)
    trans: tuple = ()           # across, bottom
    p_serv: float = 0.0
    calc: list = field(default_factory=list)
    ok: bool = True
    problems: list = field(default_factory=list)

    @property
    def Lx(self) -> float:
        return self.x1 - self.x0

    @property
    def Ly(self) -> float:
        return self.y1 - self.y0


def design_combined(cf: Combined, basis) -> Combined:
    """Two or more columns on one footing, centred under their resultant so the ground pressure is uniform: the
    square or the rectangle that covers them (300 mm beyond their faces) and the area the soil needs, whichever is
    smaller. Designed as a beam along its length under the columns' loads and the ground's pressure (BS 8110 cl
    3.11.2), as a cantilever across it, for shear at d from the columns' faces (cl 3.11.3.3) and for punching
    (cl 3.7.7)."""
    fcu, fy, c_ = basis.fcu, basis.fy, basis.cover_foundation
    q = basis.bearing
    cols = cf.pads
    N = sum(p.gk + p.qk for p in cols)
    Nu = sum(p.nu for p in cols)
    xr = sum((p.gk + p.qk) * p.x for p in cols) / max(N, 1e-6)
    yr = sum((p.gk + p.qk) * p.y for p in cols) / max(N, 1e-6)
    need = 1.1 * N / q * 1e6
    lx = max(2 * max(abs(p.x - xr) + p.col[0] / 2 for p in cols) + 2 * PROJECTION, PAD_MIN)   # no narrower than a pad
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
    # along the long axis: a beam of the footing's width
    L, W = (Lx, Ly) if cf.axis == "x" else (Ly, Lx)
    pos = [((p_.x - cf.x0) if cf.axis == "x" else (p_.y - cf.y0), p_.nu, (p_.col[0] if cf.axis == "x" else p_.col[1]),
            (p_.col[1] if cf.axis == "x" else p_.col[0])) for p_ in cols]
    w = p * W / 1000                                               # kN per m along
    steps = 400
    Ms, Vs = [], []
    for i in range(steps + 1):
        x = L * i / steps
        m = w * (x / 1000) ** 2 / 2 - sum(nu * (x - xi) / 1000 for xi, nu, _c, _t in pos if xi < x)
        vv = w * x / 1000 - sum(nu for xi, nu, _c, _t in pos if xi < x)
        Ms.append((x, m))
        Vs.append((x, vv))
    m_bot = max(m for _x, m in Ms)                                  # ground pressure: tension at the bottom
    m_top = -min(m for _x, m in Ms)                                 # between the columns: tension at the top
    cmin = min(t for _xi, _nu, _c, t in pos)
    a_t = (W - cmin) / 2
    m_tr = p * (L / 1000) * (a_t / 1000) ** 2 / 2                   # across, over the whole length
    for h in range(300, 1550, 50):
        d = h - c_ - 16
        fb = flexure(m_bot, W, d, fcu, fy)
        ft = flexure(max(m_top, 0.0), W, d - 16, fcu, fy)
        ftr = flexure(m_tr, L, d - 16, fcu, fy)
        if fb["doubly"] or ft["doubly"] or ftr["doubly"]:
            continue
        bottom = _mesh(max(fb["As"], 0.0013 * W * h) / (W / 1000))
        top = _mesh(max(ft["As"], 0.0013 * W * h * (1 if m_top > 0 else 0.0)) / (W / 1000)) if m_top > 0 else ()
        trans = _mesh(max(ftr["As"], 0.0013 * L * h) / (L / 1000))
        vc = vc_table38(bottom[2] * W / 1000, W, d, fcu)
        vmax_beam = 0.0
        for xi, _nu, c_len, _t in pos:
            for xs in (xi - c_len / 2 - d, xi + c_len / 2 + d):
                if 0 < xs < L:
                    vmax_beam = max(vmax_beam, abs(min(Vs, key=lambda q_: abs(q_[0] - xs))[1]))
        v = vmax_beam * 1e3 / (W * d)
        vp_worst, vface_worst = 0.0, 0.0
        for p_ in cols:
            cb, ch = p_.col
            crit = 3 * d
            u = 2 * (cb + ch) + 4 * crit
            Vp = p_.nu - p * (cb + crit) * (ch + crit) / 1e6
            vp_worst = max(vp_worst, Vp * 1e3 / (u * d))
            vface_worst = max(vface_worst, p_.nu * 1e3 / (2 * (cb + ch) * d))
        vmax = min(0.8 * math.sqrt(fcu), 5.0)
        if v <= vc and vp_worst <= vc and vface_worst <= vmax:
            cf.h, cf.d, cf.bottom, cf.top, cf.trans = h, d, bottom[:2], (top[:2] if top else ()), trans[:2]
            cf.calc += [
                f"h = {h} mm, d = {d:.0f} mm",
                f"Along its length, as a beam {W:.0f} wide (w = pB = {w:.0f} kN/m up, the columns' loads down): "
                f"sagging (tension at the bottom) {m_bot:.0f} kNm → Y{bottom[0]} at {bottom[1]} bottom"
                + (f"; hogging between the columns (tension at the top) {m_top:.0f} kNm → Y{top[0]} at {top[1]} top" if top else ""),
                f"Across, as a cantilever from the columns: M = {m_tr:.0f} kNm over {L:.0f} mm → Y{trans[0]} at {trans[1]} bottom",
                f"Shear at d from the columns' faces (cl 3.11.3.3): v = {v:.2f} ≤ vc = {vc:.2f} N/mm²; punching at 1.5d "
                f"(cl 3.7.7): v = {vp_worst:.2f} ≤ {vc:.2f}; column face {vface_worst:.2f} ≤ {vmax:.2f} N/mm²",
            ]
            return cf
    cf.ok = False
    cf.problems.append(f"The combined footing under {refs} does not pass at 1500 mm deep: design it by hand, or use a raft.")
    cf.h, cf.d = 1500, 1500 - c_ - 16
    cf.bottom, cf.trans = (25, 125), (25, 125)
    return cf


# --- strip footings ---------------------------------------------------------------------------------------------------------

@dataclass
class Strip:
    name: str
    a: tuple                    # its ends on the wall's line
    b: tuple
    axis: str                   # "x" | "y": the way it runs
    load: float = 0.0           # kN/m, service, the wall
    B: int = 0
    h: int = STRIP_DEPTH
    long: tuple = ()            # (n, dia) along
    trans: tuple = ()           # (dia, spacing) across
    p_serv: float = 0.0
    calc: list = field(default_factory=list)
    type: str = ""

    @property
    def length(self) -> float:
        return math.hypot(self.b[0] - self.a[0], self.b[1] - self.a[1])


def design_strip(s: Strip, basis) -> Strip:
    """A strip under a wall: the office's 675 × 225, wider if the soil needs it; bent across as a cantilever from
    the wall's faces, with at least 0.13% bh each way (BS 8110 Table 3.25)."""
    fcu, fy, c_ = basis.fcu, basis.fy, basis.cover_foundation
    q = basis.bearing
    sw = basis.concrete_density * STRIP_DEPTH / 1000 * STRIP_MIN / 1000
    B = max(int(STRIP_MIN), _ceil50((s.load + sw) / q * 1000))
    s.B, s.h = B, max(STRIP_DEPTH, _ceil50((B - WALL_THICK) / 2) if B > 900 else STRIP_DEPTH)
    s.p_serv = round((s.load + basis.concrete_density * s.h / 1000 * B / 1000) / (B / 1000), 1)
    n_u = 1.4 * s.load / (B / 1000)
    a = (B - WALL_THICK) / 2
    M = n_u * (a / 1000) ** 2 / 2
    d = s.h - c_ - 12
    f = flexure(M, 1000.0, d, fcu, fy)
    tr = _mesh(max(f["As"], 0.0013 * 1000 * s.h), (10, 12), (300, 250, 200, 150))
    n_long = max(3, int(math.ceil(0.0013 * B * s.h / area(12))))
    s.trans, s.long = tr[:2], (n_long, 12)
    s.calc += [f"Wall {s.load:.1f} kN/m (service) → width {B} mm (the office's {STRIP_MIN:.0f} at least), "
               f"{s.h} mm deep: {s.p_serv:.0f} kN/m² ≤ {q:g}",
               f"Across, from the wall's face: M = {M:.2f} kNm/m → Y{tr[0]} at {tr[1]}; along, {n_long}Y12 (0.13% bh)"]
    return s


# --- the raft ---------------------------------------------------------------------------------------------------------------

@dataclass
class Raft:
    x0: float
    y0: float
    x1: float
    y1: float
    h: int = 0
    d: float = 0.0
    bottom: tuple = ()          # (dia, spacing) each way: under the columns (tension at the bottom)
    top: tuple = ()             # each way: in the spans (tension at the top)
    p_serv: float = 0.0
    p_ult: float = 0.0
    calc: list = field(default_factory=list)
    ok: bool = True
    problems: list = field(default_factory=list)


def design_raft(raft: Raft, pads: list, walls: float, spans: tuple, basis) -> Raft:
    """A flat raft under the whole building, designed as a flat slab upside down (BS 8110 cl 3.7): the net upward
    pressure on the spans between the columns; the Table 3.12 moments shared between column and middle strips by
    Table 3.18 (the column strips take 75% of the moment over the columns and 55% of the span moment), so a mesh
    in the bottom (tension under the columns) and one in the top (tension in the spans); punching at the heaviest
    column (cl 3.7.7); span/d against 26 × 0.9 for a flat slab without drops (cl 3.7.8)."""
    fcu, fy, c_ = basis.fcu, basis.fy, basis.cover_foundation
    A = (raft.x1 - raft.x0) * (raft.y1 - raft.y0) / 1e6
    Ns = sum(p.gk + p.qk for p in pads) + walls
    Nu = sum(p.nu for p in pads) + 1.4 * walls
    l = max(spans) if spans else 5000.0
    raft.p_ult = Nu / A
    m = 0.086 * raft.p_ult * (l / 1000) ** 2                      # per m, the end span (Table 3.12)
    m_bot, m_top = 1.5 * m, 1.1 * m                               # column strips: 75% over half the width, 55%
    heavy = max(pads, key=lambda p: p.nu)
    for h in RAFT_DEPTHS:
        raft.p_serv = round((Ns + basis.concrete_density * h / 1000 * A) / A, 1)
        d = h - c_ - 20
        fb = flexure(m_bot, 1000.0, d, fcu, fy)
        ft = flexure(m_top, 1000.0, d - 20, fcu, fy)
        if fb["doubly"] or ft["doubly"]:
            continue
        bottom = _mesh(max(fb["As"], 0.0013 * 1000 * h))
        top = _mesh(max(ft["As"], 0.0013 * 1000 * h))
        vc = vc_table38(bottom[2], 1000.0, d, fcu)
        cb, ch = heavy.col
        crit = 3 * d
        u = 2 * (cb + ch) + 4 * crit
        Vp = heavy.nu - raft.p_ult * (cb + crit) * (ch + crit) / 1e6
        vp = Vp * 1e3 / (u * d)
        defl = l / d
        allowed = 26 * 0.9
        if vp <= vc and defl <= allowed * 1.2:
            raft.h, raft.d, raft.bottom, raft.top = h, d, bottom[:2], top[:2]
            raft.calc += [
                f"Raft {raft.x1 - raft.x0:.0f} × {raft.y1 - raft.y0:.0f} mm ({A:.1f} m²), {RAFT_EDGE:.0f} mm beyond the outer "
                f"columns: service load {Ns:.0f} kN with its own weight → {raft.p_serv:.0f} kN/m² ≤ {basis.bearing:g}",
                f"Net ultimate pressure p = ΣNu / A = {raft.p_ult:.1f} kN/m²; longest span l = {l:.0f} mm; "
                f"Table 3.12: 0.086pl² = {m:.1f} kNm/m",
                f"h = {h} mm, d = {d:.0f} mm. Under the columns, column strips 75% (×1.5 per m): {m_bot:.1f} kNm/m → "
                f"Y{bottom[0]} at {bottom[1]} bottom each way; spans 55% (×1.1): {m_top:.1f} kNm/m → Y{top[0]} at {top[1]} top",
                f"Punching at {heavy.ref} ({heavy.nu:.0f} kN) at 1.5d: v = {vp:.2f} ≤ vc = {vc:.2f} N/mm²; span/d = "
                f"{defl:.1f} (26 × 0.9 = {allowed:.1f} basic, with the Table 3.10 factor)",
            ]
            return raft
    raft.ok = False
    raft.problems.append("The raft does not pass at 1500 mm: thicken it under the columns (drops) or use piles.")
    raft.h, raft.d, raft.bottom, raft.top = 1500, 1500 - c_ - 20, (25, 125), (25, 125)
    return raft


# --- piles and pile caps ----------------------------------------------------------------------------------------------------

@dataclass
class PileCap:
    name: str
    pads: list                  # the column(s) on it
    n: int = 0                  # piles
    piles: list = field(default_factory=list)       # (x, y) of each pile, plan
    x0: float = 0.0
    y0: float = 0.0
    x1: float = 0.0
    y1: float = 0.0
    h: int = 0
    d: float = 0.0
    bars: tuple = ()            # (dia, spacing) each way, bottom
    ties: bool = False          # needs ground beams to tie it (one or two piles)
    calc: list = field(default_factory=list)
    ok: bool = True
    problems: list = field(default_factory=list)
    type: str = ""


LAYOUTS = {                     # pile positions in units of the spacing, about the cap's centre
    1: [(0.0, 0.0)],
    2: [(-0.5, 0.0), (0.5, 0.0)],
    3: [(-0.5, -math.sqrt(3) / 6), (0.5, -math.sqrt(3) / 6), (0.0, math.sqrt(3) / 3)],
    4: [(-0.5, -0.5), (0.5, -0.5), (-0.5, 0.5), (0.5, 0.5)],
    5: [(-0.5, -0.5), (0.5, -0.5), (-0.5, 0.5), (0.5, 0.5), (0.0, 0.0)],
    6: [(-1.0, -0.5), (0.0, -0.5), (1.0, -0.5), (-1.0, 0.5), (0.0, 0.5), (1.0, 0.5)],
}


def design_cap(cap: PileCap, basis) -> PileCap:
    """A pile cap: as many piles of the basis's working load as the column needs (with 10% for the cap), at 3φ
    centres in the standard layout, the cap 150 mm beyond the piles. Its depth from the truss method (BS 8110 cl
    3.11.4.2): the tie force T = N·l/(4d) for two piles, N·l/(9d) per side for three, N·l/(8d) each way for four or
    more; shear across the column's faces with vc enhanced by 2d/av (cl 3.11.4.4); the column face (cl 3.11.4.5)."""
    fcu, fy, c_ = basis.fcu, basis.fy, basis.cover_foundation
    phi = basis.pile_dia
    P = basis.pile_capacity
    p_ = cap.pads[0]
    N = sum(x.gk + x.qk for x in cap.pads)
    Nu = sum(x.nu for x in cap.pads)
    n = max(1, int(math.ceil(1.1 * N / P - 1e-9)))
    cap.n = n
    if n > 6:
        cap.ok = False
        cap.problems.append(f"{p_.ref} needs {n} piles of {P:g} kN: a group this big is better as larger piles or a "
                            "piled raft. Design it by hand.")
        n = 6
    s = 3 * phi
    xs = [(p_.x + ux * s, p_.y + uy * s) for ux, uy in LAYOUTS[n]]
    cap.piles = xs
    half = phi / 2 + CAP_EDGE
    cap.x0, cap.x1 = min(x for x, _ in xs) - half, max(x for x, _ in xs) + half
    cap.y0, cap.y1 = min(y for _, y in xs) - half, max(y for _, y in xs) + half
    cap.ties = n <= 2
    cb, ch = p_.col
    cap.calc += [f"Service load N = {N:.0f} kN; with 10% for the cap, 1.1N / {P:g} kN per pile → {n} pile{'s' if n > 1 else ''} "
                 f"of {phi:.0f} mm diameter at {s:.0f} mm centres (3φ)",
                 f"Cap {cap.x1 - cap.x0:.0f} × {cap.y1 - cap.y0:.0f} mm ({CAP_EDGE:.0f} mm beyond the piles)"]
    if n == 1:
        h = _ceil50(max(2 * phi, 600))
        cap.h, cap.d = h, h - c_ - 20
        cap.bars = _mesh(0.0013 * 1000 * h)[:2]
        cap.calc.append(f"One pile: the cap carries the column straight down; h = {h} mm with a nominal mesh "
                        f"Y{cap.bars[0]} at {cap.bars[1]} each way top and bottom (0.13% bh)")
    else:
        l = s                                                        # pile to pile
        for h in range(_ceil50(max(2 * phi + 100, 500)), 2050, 50):
            d = h - c_ - 25
            if n == 2:
                T = Nu * l / (4 * d)
            elif n == 3:
                T = Nu * l / (9 * d)
            else:
                T = Nu * l / (8 * d)
            As = T * 1e3 / (0.87 * basis.fy)
            width = (cap.y1 - cap.y0) if n == 2 else (cap.x1 - cap.x0)
            mesh = _mesh(max(As, 0.0013 * width * h) / (width / 1000))
            av = max(l / 2 - cb / 2 - phi / 2 + phi / 5, 0.1 * d)
            vc = vc_table38(mesh[2], 1000.0, d, fcu) * min(2 * d / av, 3.0)
            V = Nu / 2 if n <= 4 else Nu * 0.6
            v = V * 1e3 / (width * d)
            vface = Nu * 1e3 / (2 * (cb + ch) * d)
            vmax = min(0.8 * math.sqrt(fcu), 5.0)
            if v <= vc and vface <= vmax:
                cap.h, cap.d, cap.bars = h, d, mesh[:2]
                cap.calc += [f"h = {h} mm, d = {d:.0f} mm; truss method (cl 3.11.4.2): T = {T:.0f} kN → As = {As:.0f} mm² "
                             f"→ Y{mesh[0]} at {mesh[1]} bottom, over the piles",
                             f"Shear at the column face (cl 3.11.4.4): av = {av:.0f} mm, v = {v:.2f} ≤ vc × 2d/av = {vc:.2f} N/mm²; "
                             f"column face {vface:.2f} ≤ {vmax:.2f} N/mm²"]
                break
        else:
            cap.ok = False
            cap.problems.append(f"The pile cap under {p_.ref} does not pass at 2000 mm deep: design it by hand.")
            cap.h, cap.d, cap.bars = 2000, 2000 - c_ - 25, (25, 125)
    if cap.ties:
        cap.calc.append("One or two piles cannot hold a column upright on their own: the cap is tied to its neighbours "
                        "with ground beams (225 × 450, 2Y16 top and bottom, R10 at 200) both ways"
                        + (" ." if n == 1 else " across its piles' line."))
    return cap


def pile_spec(basis) -> str:
    phi = basis.pile_dia
    n = max(6, int(math.ceil(0.005 * math.pi * phi ** 2 / 4 / area(16))))
    return (f"{phi:.0f} mm bored cast-in-place piles, {basis.pile_capacity:g} kN working load each (from the site "
            f"investigation); {n}Y16 longitudinal bars (0.5%) with R10 helical links at 200, projecting 600 mm into "
            "the cap; lengths by the piling contractor to suit the site investigation")


# --- the whole foundation ---------------------------------------------------------------------------------------------------

@dataclass
class Foundations:
    system: str = "pads"        # "pads" | "raft" | "piles"
    chosen_by: str = "auto"     # "auto" | "engineer"
    pads: list = field(default_factory=list)        # one record per column: what it stands on
    combined: list = field(default_factory=list)
    strips: list = field(default_factory=list)
    raft: Optional[Raft] = None
    caps: list = field(default_factory=list)
    footprint: float = 0.0      # m²
    covered: float = 0.0        # m², pads, combined footings and strips
    calc: list = field(default_factory=list)
    notes: list = field(default_factory=list)


def _columns(project, results, basis) -> list:
    g = project.grid
    ground = {c["ref"]: c for c in results["levels"][0]["columns"]} if results.get("levels") else {}
    out = []
    for r in results.get("reactions", []):
        n = g.parse(r["ref"])
        if n is None:
            continue
        col = ground.get(r["ref"], {})
        sec = tuple(col.get("section") or (225, 225))
        bars = col.get("bars") or {"n": 4, "dia": 16}
        x, y = g.node(*n)
        dx, dy = col.get("offset") or (0, 0)                  # the footing sits centrally under the column
        out.append(Pad(r["ref"], x + dx, y + dy, sec, (bars["n"], bars["dia"]), abs((r["dead"] or {}).get("fy", 0)),
                       abs((r["imposed"] or {}).get("fy", 0)), abs((r["uls"] or {}).get("fy", 0))))
    return out


def _type_pads(pads: list) -> None:
    """One type per size: the deepest footing and the heaviest mat of the size, for all of them."""
    by_size: dict = {}
    for p in pads:
        by_size.setdefault(p.B, []).append(p)
    for k, B in enumerate(sorted(by_size), start=1):
        group = by_size[B]
        gov = max(group, key=lambda q: (q.h, q.n * area(q.dia) / max(q.B, 1)))
        for q in group:
            if (q.h, q.dia, q.n, q.spacing) != (gov.h, gov.dia, gov.n, gov.spacing):
                q.calc.append(f"Built as type F{k}, with the {gov.ref} footing's depth and bars ({gov.h} mm, "
                              f"{gov.n}Y{gov.dia} at {gov.spacing}), the heaviest of its size.")
            q.h, q.d, q.dia, q.n, q.spacing = gov.h, gov.d, gov.dia, gov.n, gov.spacing
            q.type = f"F{k}"
            q.on = q.type


def _rect(p) -> tuple:
    return (p.x - p.B / 2, p.y - p.B / 2, p.x + p.B / 2, p.y + p.B / 2)


def _close(a: tuple, b: tuple) -> bool:
    gx = max(a[0], b[0]) - min(a[2], b[2])
    gy = max(a[1], b[1]) - min(a[3], b[3])
    return gx < CLOSE and gy < CLOSE


def _wall_lines(project, results, basis, notes: list) -> list:
    """The ground-floor walls a strip goes under: (axis, position, lo, hi) along the grid. From the ground floor
    plan's walls on the grid lines; on a GA drawing (no walls drawn), under the first floor's beams, where the walls
    of a framed building stand."""
    g = project.grid
    lines = []
    if not project.levels:
        return lines
    lv0 = project.levels[0]
    if project.mode == "ga":
        for key in lv0.ga.beams:
            a, b = (g.parse(r) for r in key.split("~"))
            if a is None or b is None:
                continue
            if a[0] == b[0]:
                lines.append(("y", g.v[a[0]].pos, min(g.h[a[1]].pos, g.h[b[1]].pos), max(g.h[a[1]].pos, g.h[b[1]].pos)))
            else:
                lines.append(("x", g.h[a[1]].pos, min(g.v[a[0]].pos, g.v[b[0]].pos), max(g.v[a[0]].pos, g.v[b[0]].pos)))
        if lines:
            notes.append("No ground floor plan: the ground-floor walls are taken under the first floor's beams, and a strip "
                         "footing under each. Remove the strips where there is no wall.")
        return lines
    f = project.facts(lv0.plan)
    for (i, j), cov in f.wall_v.items():
        if cov >= 0.5 and j + 1 < len(g.h):
            lines.append(("y", g.v[i].pos, g.h[j].pos, g.h[j + 1].pos))
    for (i, j), cov in f.wall_h.items():
        if cov >= 0.5 and i + 1 < len(g.v):
            lines.append(("x", g.h[j].pos, g.v[i].pos, g.v[i + 1].pos))
    return lines


def _strips(project, results, basis, footings: list, notes: list) -> list:
    """Strips along the walls, between the footings: each run of wall on a grid line, cut where a footing is."""
    lines = _wall_lines(project, results, basis, notes)
    h_wall = basis.height(0) + basis.foundation_depth - 0.45
    load = basis.wall_load * h_wall
    runs: dict = {}
    for axis, pos, lo, hi in lines:
        runs.setdefault((axis, round(pos)), []).append((lo, hi))
    out = []
    for (axis, pos), parts in sorted(runs.items()):
        parts.sort()
        merged = []
        for lo, hi in parts:
            if merged and lo <= merged[-1][1] + 1:
                merged[-1] = (merged[-1][0], max(merged[-1][1], hi))
            else:
                merged.append((lo, hi))
        for lo, hi in merged:
            # the footings this run passes through, as gaps in it
            cuts = []
            for r in footings:
                if axis == "x" and r[1] - 1 <= pos <= r[3] + 1:
                    cuts.append((r[0], r[2]))
                elif axis == "y" and r[0] - 1 <= pos <= r[2] + 1:
                    cuts.append((r[1], r[3]))
            pieces = [(lo, hi)]
            for c0, c1 in cuts:
                nxt = []
                for a, b in pieces:
                    if c1 <= a or c0 >= b:
                        nxt.append((a, b))
                        continue
                    if c0 > a:
                        nxt.append((a, c0))
                    if c1 < b:
                        nxt.append((c1, b))
                pieces = nxt
            for a, b in pieces:
                if b - a < 300:
                    continue
                pa, pb = ((a, pos), (b, pos)) if axis == "x" else ((pos, a), (pos, b))
                out.append(design_strip(Strip(f"S{len(out) + 1}", pa, pb, axis, round(load, 1)), basis))
    types: dict = {}
    for s in out:
        types.setdefault((s.B, s.h, s.trans, s.long), []).append(s)
    for k, key in enumerate(sorted(types), start=1):
        for s in types[key]:
            s.type = f"ST{k}"
    return out


def _footprint(project, pads) -> float:
    """The building's footprint (m²): the bays with slab on the first framing level, else the columns' extent."""
    g = project.grid
    total = 0.0
    if project.levels:
        from ..ga import _bays
        bays = _bays(g)
        for name in project.levels[0].ga.slabs:
            if name in bays:
                i, j = bays[name]
                total += (g.v[i + 1].pos - g.v[i].pos) * (g.h[j + 1].pos - g.h[j].pos) / 1e6
    if total <= 0 and pads:
        xs, ys = [p.x for p in pads], [p.y for p in pads]
        total = (max(xs) - min(xs) + 1000) * (max(ys) - min(ys) + 1000) / 1e6
    return total


def design_foundations(project, results, basis, system: Optional[str] = None) -> Foundations:
    """The foundation, in the office's order: pads and strips (combined footings where pads crowd), a raft where the
    footings would cover more than half the footprint, piles where the raft overstresses the ground."""
    pads = _columns(project, results, basis)
    fd = Foundations(pads=pads)
    if not pads:
        return fd
    choice = system or (getattr(project, "decisions", None) or {}).get("foundation_system", "auto")
    fd.chosen_by = "engineer" if choice in ("pads", "raft", "piles") else "auto"
    for p in pads:
        design_pad(p, basis)
    # 1. pads, combined where they crowd one another (again, as a combined footing may reach the next pad)
    combined: list = []
    singles = list(pads)
    for _round in range(6):
        groups: list = [[p] for p in singles] + [list(cf.pads) for cf in combined]
        rects = [(_rect(gr[0]) if len(gr) == 1 else (cf_rect(combined, gr))) for gr in groups]
        merged = True
        while merged:
            merged = False
            for i in range(len(groups)):
                for j in range(i + 1, len(groups)):
                    if _close(rects[i], rects[j]):
                        groups[i] += groups[j]
                        rects[i] = (min(rects[i][0], rects[j][0]), min(rects[i][1], rects[j][1]),
                                    max(rects[i][2], rects[j][2]), max(rects[i][3], rects[j][3]))
                        del groups[j], rects[j]
                        merged = True
                        break
                if merged:
                    break
        new = [gr for gr in groups if len(gr) > 1]
        singles = [gr[0] for gr in groups if len(gr) == 1]
        combined = [design_combined(Combined(f"CF{k}", gr), basis) for k, gr in enumerate(new, start=1)]
        rects_now = [_rect(p) for p in singles] + [(c.x0, c.y0, c.x1, c.y1) for c in combined]
        if not any(_close(rects_now[i], rects_now[j]) for i in range(len(rects_now)) for j in range(i + 1, len(rects_now))):
            break
    _type_pads(singles)
    for cf in combined:
        for p in cf.pads:
            p.kind, p.on, p.type, p.h = "combined", cf.name, cf.name, cf.h
    footings = [_rect(p) for p in singles] + [(c.x0, c.y0, c.x1, c.y1) for c in combined]
    strips = _strips(project, results, basis, footings, fd.notes)
    fd.footprint = _footprint(project, pads)
    # the columns' footings decide it: the strips under the walls are wanted under a raft's walls anyway
    fd.covered = (sum(p.B ** 2 for p in singles) + sum(c.Lx * c.Ly for c in combined)) / 1e6
    ratio = fd.covered / fd.footprint if fd.footprint else 0.0
    fd.calc.append(f"Pads and strips: {len(singles)} pad{'s' if len(singles) != 1 else ''}, {len(combined)} combined "
                   f"footing{'s' if len(combined) != 1 else ''}, {len(strips)} strip{'s' if len(strips) != 1 else ''}; the "
                   f"columns' footings cover {fd.covered:.1f} m² of the {fd.footprint:.1f} m² footprint ({ratio:.0%})")
    system_ = "pads"
    if choice == "auto":
        if ratio > RAFT_RATIO:
            system_ = "raft"
            fd.calc.append(f"More than {RAFT_RATIO:.0%} of the footprint: a raft is simpler and cheaper")
    elif choice in ("raft", "piles"):
        system_ = choice
    raft = None
    if system_ in ("raft", "piles"):
        xs = [p.x for p in pads]
        ys = [p.y for p in pads]
        cmax = max(max(p.col) for p in pads) / 2
        raft = Raft(min(xs) - cmax - RAFT_EDGE, min(ys) - cmax - RAFT_EDGE, max(xs) + cmax + RAFT_EDGE, max(ys) + cmax + RAFT_EDGE)
        walls = sum(s.load * s.length / 1000 for s in strips)
        g = project.grid
        spans = tuple([b.pos - a.pos for a, b in zip(g.v, g.v[1:])] + [b.pos - a.pos for a, b in zip(g.h, g.h[1:])])
        design_raft(raft, pads, walls, spans, basis)
        if system_ == "raft" and raft.p_serv > basis.bearing:
            if choice == "auto":
                system_ = "piles"
                fd.calc.append(f"The raft would press the ground at {raft.p_serv:.0f} kN/m², more than the {basis.bearing:g} "
                               "it can take: piles")
            else:
                raft.ok = False
                raft.problems.append(f"The raft presses the ground at {raft.p_serv:.0f} kN/m², more than the allowable "
                                     f"{basis.bearing:g} kN/m²: piles are needed.")
    fd.system = system_
    if system_ == "pads":
        fd.combined, fd.strips = combined, strips
    elif system_ == "raft":
        fd.raft = raft
        for p in pads:
            p.kind, p.on, p.type, p.h, p.B = "raft", "RAFT", "RAFT", raft.h, max(p.B, 1000)
    else:
        caps = []
        for p in pads:
            caps.append(design_cap(PileCap(f"PC{len(caps) + 1}", [p]), basis))
        types: dict = {}
        for cp in caps:
            types.setdefault((cp.n, cp.h, cp.bars), []).append(cp)
        for k, key in enumerate(sorted(types, key=lambda t: (t[0], t[1])), start=1):
            for cp in types[key]:
                cp.type = f"PC{k}"
                for p in cp.pads:
                    p.kind, p.on, p.type, p.h = "pile cap", cp.type, cp.type, cp.h
        fd.caps = caps
        fd.notes.append("Piles: " + pile_spec(basis) + ".")
        if any(c.ties for c in caps):
            fd.notes.append("Caps on one or two piles are tied with ground beams to their neighbours.")
    fd.calc.insert(0, f"System: {'chosen by the engineer' if fd.chosen_by == 'engineer' else 'chosen by Studio'}: "
                      + {"pads": "pads and strip footings" + (", with combined footings" if fd.combined else ""),
                         "raft": "a raft", "piles": "piles with pile caps"}[system_])
    for p in pads:
        fd.notes += p.problems
    for c in fd.combined:
        fd.notes += c.problems
    if fd.raft:
        fd.notes += fd.raft.problems
    for c in fd.caps:
        fd.notes += c.problems
    return fd


def cf_rect(combined: list, group: list) -> tuple:
    for cf in combined:
        if set(id(p) for p in cf.pads) == set(id(p) for p in group):
            return (cf.x0, cf.y0, cf.x1, cf.y1)
    return (min(p.x - p.B / 2 for p in group), min(p.y - p.B / 2 for p in group),
            max(p.x + p.B / 2 for p in group), max(p.y + p.B / 2 for p in group))
