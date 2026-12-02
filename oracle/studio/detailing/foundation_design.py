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
PAD_DEPTHS = (300, 350, 400, 450, 500, 550, 600, 650, 700, 750)
PAD_BARS = (10, 12, 16)
PAD_SPACINGS = (200, 175, 150, 125)
PAD_RATIO = 2.0                       # a rectangular pad no longer than twice its width
GB_WIDTH = 225                        # ground beams (straps and ties), the office's blockwall width
GB_DEPTHS = (450, 525, 600, 675, 750, 900, 1050, 1200)
PILE_TOLERANCE = 75.0                 # mm, a pile out of position (the piling specification's tolerance)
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


def _ec2(basis) -> bool:
    """A Eurocode 2 project: its footings are designed by oracle.studio.ec2_foundation (same methods, its checks)."""
    from ..codes import code_of
    return code_of(basis) == "ec2"


def _aci(basis) -> bool:
    """An ACI 318 project: its footings are designed by oracle.studio.aci_foundation (same methods, its checks)."""
    from ..codes import code_of
    return code_of(basis) == "aci318"


def _gamma_g(basis) -> float:
    """The ultimate factor on permanent load (walls, own weight): the project's code's (oracle.studio.codes); under ACI
    318 dead load alone takes 1.4D (Table 5.3.1)."""
    from ..codes import code_of, info
    if code_of(basis) == "aci318":
        return 1.4
    return info(code_of(basis))["gamma_g"]


def _ceil50(v: float) -> int:
    return int(math.ceil(v / PAD_STEP - 1e-9) * PAD_STEP)


def _mesh(as_req: float, dias=BIG_BARS, spacings=PAD_SPACINGS) -> tuple:
    """(dia, spacing, As per m): the lightest bar at the widest spacing that gives As (mm² per m); None when even the
    largest bar at the closest spacing does not (the section is then too shallow)."""
    for dia in dias:
        for s in spacings:
            prov = 1000.0 * area(dia) / s
            if prov + 1e-6 >= as_req:
                return dia, s, prov
    return None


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
    Ly: int = 0                 # the pad's side along y (B is its side along x); a square pad has Ly = B
    ex: float = 0.0             # the pad's centre off the column's centre (eccentric pads, strap footings)
    ey: float = 0.0
    n_y: int = 0                # bars running along y (n is the bars running along x)
    shape: str = "square"       # "square" | "rectangular" | "eccentric" | "strap"
    ij: tuple = ()              # the column's grid node
    straps: list = field(default_factory=list)      # (axis, l, e): the straps that balance an eccentric pad

    @property
    def cx(self) -> float:
        """The pad's centre on plan."""
        return self.x + self.ex

    @property
    def cy(self) -> float:
        return self.y + self.ey


def pad_bars(side: float, s: float, cover: float) -> int:
    """The office's count of bars across a side: (side − 2 covers) / spacing, rounded up, plus one."""
    return int(math.ceil((side - 2 * cover) / s - 1e-9)) + 1


def _punching_perimeter(Lx, Ly, xc, yc, cb, ch, r) -> tuple:
    """The rectangular perimeter r beyond the column's faces, clipped to the footing: (u, area inside, whole)."""
    x0, x1 = max(xc - cb / 2 - r, 0.0), min(xc + cb / 2 + r, Lx)
    y0, y1 = max(yc - ch / 2 - r, 0.0), min(yc + ch / 2 + r, Ly)
    wx, wy = x1 - x0, y1 - y0
    u = (wx if y0 > 0 else 0) + (wx if y1 < Ly else 0) + (wy if x0 > 0 else 0) + (wy if x1 < Lx else 0)
    return u, wx * wy, u == 0


def design_pad(pad: Pad, basis, size: Optional[tuple] = None, ecc: tuple = (0.0, 0.0), strapped: tuple = ()) -> Pad:
    """A pad footing to BS 8110 cl 3.11.2–3.11.3 and 3.7.7.

    Square by default: the smallest side (from 1000 mm, in 50 mm steps) the soil carries. Given a `size` (Lx, Ly) it
    is rectangular; given `ecc` (the pad's centre off the column's) it is eccentric, and the ground pressure is
    trapezoidal, p = N/A (1 + 6ex/Lx + 6ey/Ly), kept inside the middle third so no part of the base lifts; `strapped`
    ((axis, l, e) for each strap beam to an inner column) balances the eccentricity, so the pressure is uniform under
    the larger reaction R = N (1 + Σ e/(l − e)).

    The depth is the first of 300 … 750 mm at which bending at the column (or strap) face, shear at d from it,
    punching at 1.5d and the column face all pass, with Y10, Y12 or Y16 at 200, 175, 150 or 125 mm, the office's
    widest spacing first. Footings have no links, so vc takes the depth factor down to 0.67 (Table 3.8)."""
    if _ec2(basis):                                                    # a Eurocode 2 project
        from ..ec2_foundation import design_pad as ec2_pad
        return ec2_pad(pad, basis, size, ecc, strapped)
    if _aci(basis):                                                    # an ACI 318 project
        from ..aci_foundation import design_pad as aci_design_pad
        return aci_design_pad(pad, basis, size, ecc, strapped)
    fcu, fy, c_ = basis.fcu, basis.fy, basis.cover_foundation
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
    pad.p_ult = p = Ru / A * f                                          # kN/m², net upward at ultimate, the most
    shape = (f"{Lx} mm square" if Lx == Ly else f"{Lx} × {Ly} mm")
    lines.insert(0, f"Service load N = Gk + Qk = {pad.gk:.0f} + {pad.qk:.0f} = {N:.0f} kN; with 10% for the footing, "
                    f"area = 1.1N / {q:g} = {1.1 * R / q:.2f} m²{' (of R)' if strapped else ''} → {shape}"
                    + (f" (from {PAD_MIN}, in {PAD_STEP} mm steps)" if size is None else ""))
    lines.append(f"Bearing pressure under service load {pad.p_serv:.0f} kN/m² {'≤' if pad.p_serv <= q + 0.5 else '>'} "
                 f"{q:g} kN/m²; ultimate pressure p = {p:.0f} kN/m²")
    pad.calc += lines
    # the column in the pad's own frame, and the cantilevers from its faces (or the strap's) each way
    xc, yc = Lx / 2 - ex, Ly / 2 - ey
    along = {ax for ax, _l, _e in strapped}
    ax_ = 0.0 if "x" in along else max(xc - cb / 2, Lx - xc - cb / 2)       # bars along x bend about y
    ay_ = 0.0 if "y" in along else max(yc - ch / 2, Ly - yc - ch / 2)
    Mx = p * Ly / 1000 * (ax_ / 1000) ** 2 / 2
    My = p * Lx / 1000 * (ay_ / 1000) ** 2 / 2
    vmax = min(0.8 * math.sqrt(fcu), 5.0)
    u0 = (cb if 0 < yc - ch / 2 else 0) + (cb if yc + ch / 2 < Ly else 0) + (ch if 0 < xc - cb / 2 else 0) + \
         (ch if xc + cb / 2 < Lx else 0)
    u0 = max(u0, cb + ch)
    for h in PAD_DEPTHS:
        best = None
        for s in PAD_SPACINGS:
            for dia in PAD_BARS:
                d = h - c_ - dia
                fx_, fy_ = flexure(Mx, Ly, d, fcu, fy), flexure(My, Lx, d, fcu, fy)
                if fx_["doubly"] or fy_["doubly"]:
                    continue
                nx, ny = pad_bars(Ly, s, c_), pad_bars(Lx, s, c_)
                if nx * area(dia) + 1e-6 >= max(fx_["As"], 0.0013 * Ly * h) and \
                        ny * area(dia) + 1e-6 >= max(fy_["As"], 0.0013 * Lx * h):
                    best = (dia, d, fx_, fy_, nx, ny, s)
                    break
            if best:
                break
        if best is None:
            pad.calc.append(f"h = {h} mm: Y16 at 125 is not enough for the bending")
            continue
        dia, d, fx_, fy_, nx, ny, s = best
        vcx = vc_table38(nx * area(dia), Ly, d, fcu, links=False)
        vcy = vc_table38(ny * area(dia), Lx, d, fcu, links=False)
        vx = p * Ly / 1000 * max(ax_ - d, 0) / 1000 * 1e3 / (Ly * d)
        vy = p * Lx / 1000 * max(ay_ - d, 0) / 1000 * 1e3 / (Lx * d)
        vc = min(vcx, vcy)
        u, inside, whole = _punching_perimeter(Lx, Ly, xc, yc, cb, ch, 1.5 * d)
        vp = 0.0 if whole else max(pad.nu * (1 + (sum(e / (l - e) for _a, l, e in strapped))) - p * inside / 1e6, 0) * 1e3 / (u * d)
        vface = Ru * 1e3 / (u0 * d)
        if vx <= vcx and vy <= vcy and vp <= vc and vface <= vmax:
            pad.h, pad.d, pad.dia, pad.n, pad.n_y, pad.spacing = h, d, dia, nx, ny, s
            nominal = " (nominal: the strap carries this way)"
            pad.calc += [
                f"Try h = {h} mm, d = h − cover − φ = {d:.0f} mm",
                f"Bending at the {'strap or ' if strapped else ''}column face (cl 3.11.2.2): along x, a = {ax_:.0f} mm, "
                f"M = pLy·a²/2 = {Mx:.1f} kNm{nominal if 'x' in along else ''}; along y, a = {ay_:.0f} mm, M = {My:.1f} kNm"
                f"{nominal if 'y' in along else ''}; min 0.13% bh",
                (f"→ {nx}Y{dia} at {s} along x and {ny}Y{dia} at {s} along y" if nx != ny else
                 f"→ {nx}Y{dia} at {s} ({nx * area(dia):.0f} mm²) each way") + ", U-bars turned up the sides",
                f"Shear at d from the face (cl 3.11.3.3): v = {max(vx, vy):.2f} N/mm² ≤ vc = {vc:.2f} N/mm² "
                f"(no links: (400/d)^¼ ≥ 0.67)",
                (f"Punching at 1.5d (cl 3.7.7): u = {u:.0f} mm, v = {vp:.2f} N/mm² ≤ vc = {vc:.2f} N/mm²"
                 if not whole else "Punching: the critical perimeter at 1.5d lies outside the footing, no check needed"),
                f"Column face (cl 3.7.7.2): v = N/(u₀d) = {vface:.2f} N/mm² ≤ {vmax:.2f} N/mm²",
            ]
            return pad
        pad.calc.append(f"h = {h} mm: shear {max(vx, vy):.2f}, punching {vp:.2f} against vc = {vc:.2f} N/mm², column "
                        f"face {vface:.2f} against {vmax:.2f}: not enough")
    pad.ok = False
    pad.problems.append(f"The footing at {pad.ref} does not pass at {PAD_DEPTHS[-1]} mm deep with Y16 at 125: check the "
                        "loads and the bearing pressure, or design it by hand.")
    h = PAD_DEPTHS[-1]
    pad.h, pad.d = h, h - c_ - 16
    pad.dia, pad.n, pad.n_y, pad.spacing = 16, pad_bars(Ly, 125, c_), pad_bars(Lx, 125, c_), 125
    return pad


def _floor50(v: float) -> int:
    return int(math.floor(v / PAD_STEP + 1e-9) * PAD_STEP)


def rectangular_pads(pads: list, basis) -> list:
    """Pads that would crowd a neighbour along one axis only are narrowed towards it and lengthened the other way
    (no longer than twice their width), where that leaves 300 mm between them: cheaper than a combined footing.
    Returns the pads changed."""
    q = basis.bearing
    changed = []
    for p in pads:
        if p.shape not in ("square", "rectangular"):
            continue
        r = _rect(p)
        lim = {"x": None, "y": None}
        for o in pads:
            if o is p or not _close(r, _rect(o)):
                continue
            ax = "x" if abs(o.x - p.x) >= abs(o.y - p.y) else "y"
            room = (abs(o.x - p.x) if ax == "x" else abs(o.y - p.y)) - CLOSE
            lim[ax] = room if lim[ax] is None else min(lim[ax], room)
        if (lim["x"] is None) == (lim["y"] is None):
            continue                                        # no neighbour, or crowded both ways: combined
        ax = "x" if lim["x"] is not None else "y"
        short = _floor50(lim[ax])
        cmin = p.col[0] if ax == "x" else p.col[1]
        if short < max(PAD_MIN, cmin + 2 * 150):
            continue
        long_ = max(short, _ceil50(1.1 * (p.gk + p.qk) / q * 1e6 / short))
        if long_ > PAD_RATIO * short:
            continue
        size = (short, long_) if ax == "x" else (long_, short)
        p.calc, p.ok, p.problems = [], True, []
        design_pad(p, basis, size=size)
        p.calc.insert(0, f"A square pad would come within {CLOSE:.0f} mm of its neighbour along {ax}: narrowed to "
                         f"{short} mm that way and lengthened to {long_} mm the other (≤ {PAD_RATIO:g}:1)")
        changed.append(p)
    return changed


# --- ground beams: straps and ties ------------------------------------------------------------------------------------------

@dataclass
class GroundBeam:
    name: str
    a: tuple                    # its ends on plan (column centres)
    b: tuple
    kind: str                   # "strap" (balances an eccentric pad) | "tie" (holds a cap on one or two piles)
    width: int = GB_WIDTH
    h: int = 0
    d: float = 0.0
    M: float = 0.0              # kNm, ultimate, hogging (tension at the top)
    Ms: float = 0.0             # kNm, ultimate, sagging (tension at the bottom): a wall standing on it
    V: float = 0.0              # kN, ultimate
    wall: float = 0.0           # kN/m, service, a wall standing on it
    top: tuple = ()             # (n, dia)
    bottom: tuple = ()
    links: tuple = ()           # (dia, spacing), R10 the office's link
    calc: list = field(default_factory=list)
    ok: bool = True
    problems: list = field(default_factory=list)
    type: str = ""

    @property
    def length(self) -> float:
        return math.hypot(self.b[0] - self.a[0], self.b[1] - self.a[1])


def _bars_for(As: float, width: float, cover: float) -> tuple:
    """(n, dia): the fewest bars, 12 to 25 mm, that give As and fit in one layer of the width."""
    for dia in (12, 16, 20, 25):
        n = max(2, int(math.ceil(As / area(dia) - 1e-9)))
        clear = (width - 2 * cover - 2 * 10 - n * dia) / max(n - 1, 1)
        if clear >= max(dia, 25):
            return n, dia
    return max(2, int(math.ceil(As / area(25)))), 25


def design_ground_beam(gb: GroundBeam, basis, reversible: bool = False) -> GroundBeam:
    """A ground beam to BS 8110 cl 3.4: the hogging moment M in the top bars and the sagging moment Ms in the bottom
    (both, the larger, when it can bend either way: a tie), 0.13% bh at least in each face; the shear with R10
    links to Table 3.7 (at least the minimum, at no more than 0.75d)."""
    if _ec2(basis):                                                    # a Eurocode 2 project
        from ..ec2_foundation import design_ground_beam as ec2_gb
        return ec2_gb(gb, basis, reversible)
    if _aci(basis):                                                    # an ACI 318 project
        from ..aci_foundation import design_ground_beam as aci_design_ground_beam
        return aci_design_ground_beam(gb, basis, reversible)
    fcu, fy, c_ = basis.fcu, basis.fy, basis.cover_foundation
    b = gb.width
    vmax = min(0.8 * math.sqrt(fcu), 5.0)
    asv = 2 * area(10)
    if reversible:
        gb.M = gb.Ms = max(gb.M, gb.Ms)
    for h in GB_DEPTHS:
        d = h - c_ - 10 - 8
        ft, fb = flexure(gb.M, b, d, fcu, fy), flexure(gb.Ms, b, d, fcu, fy)
        v = gb.V * 1e3 / (b * d)
        if ft["doubly"] or fb["doubly"] or v > vmax:
            continue
        top = _bars_for(max(ft["As"], 0.0013 * b * h), b, c_)
        bottom = _bars_for(max(fb["As"], 0.0013 * b * h), b, c_)
        vc = vc_table38(min(top[0] * area(top[1]), bottom[0] * area(bottom[1])), b, d, fcu)
        need = b * max(v - vc, 0.4) / (0.87 * basis.fyv)                # Asv/sv, Table 3.7 (R10 at fyv)
        sv = int(min(0.75 * d, asv / need, 300) // 25 * 25)
        gb.h, gb.d, gb.links, gb.top, gb.bottom = h, d, (10, sv), top, bottom
        gb.calc += [f"{gb.width} × {h} mm, d = {d:.0f} mm: hogging {gb.M:.0f} kNm → {top[0]}Y{top[1]} top; sagging "
                    f"{gb.Ms:.0f} kNm → {bottom[0]}Y{bottom[1]} bottom (0.13% bh at least, {0.0013 * b * h:.0f} mm²)",
                    f"Shear V = {gb.V:.0f} kN, v = {v:.2f} ≤ {vmax:.2f} N/mm²; vc = {vc:.2f} N/mm² → R10 links at {sv} "
                    f"(Table 3.7, ≤ 0.75d)"]
        return gb
    gb.ok = False
    gb.problems.append(f"Ground beam {gb.name} does not pass at {GB_DEPTHS[-1]} mm deep: widen it or design it by hand.")
    gb.h, gb.d, gb.links = GB_DEPTHS[-1], GB_DEPTHS[-1] - c_ - 18, (10, 150)
    gb.top = gb.bottom = (4, 25)
    return gb


def strap_footings(pads: list, boundary: set, grid, basis, notes: list) -> list:
    """Columns on a site boundary (grid lines the engineer names) cannot have a pad reaching past their outer face:
    the pad is set flush with it and strapped to the next column in, the strap beam balancing the eccentricity. A
    boundary column with no column to strap to gets an eccentric pad kept inside its middle third. Returns the
    strap beams."""
    if not boundary or not pads:
        return []
    q = basis.bearing
    cx = sum(p.x for p in pads) / len(pads)
    cy = sum(p.y for p in pads) / len(pads)
    beams = []
    for p in pads:
        if not p.ij:
            continue
        i, j = p.ij
        sides = []
        if grid.v[i].label in boundary:
            sides.append(("x", -1 if p.x < cx else 1))
        if grid.h[j].label in boundary:
            sides.append(("y", -1 if p.y < cy else 1))
        if not sides:
            continue
        links = []
        for ax, out in sides:
            k = 0 if ax == "x" else 1
            cands = [o for o in pads if o is not p and abs((o.y - p.y) if ax == "x" else (o.x - p.x)) < 50
                     and ((o.x - p.x) if ax == "x" else (o.y - p.y)) * out < 0]
            inner = min(cands, key=lambda o: abs(o.x - p.x) + abs(o.y - p.y)) if cands else None
            links.append((ax, out, inner, abs((inner.x - p.x) if ax == "x" else (inner.y - p.y)) if inner else 0.0, k))
        N = p.gk + p.qk
        cb, ch = p.col
        best = None
        for Lx in range(PAD_MIN, 4050, PAD_STEP):
            for Ly in range(PAD_MIN, 4050, PAD_STEP):
                if max(Lx, Ly) > 2.5 * min(Lx, Ly) or (best and Lx * Ly >= best[0]):
                    continue
                ex = ey = 0.0
                strapped = []
                for ax, out, inner, l, _k in links:
                    L, c = (Lx, cb) if ax == "x" else (Ly, ch)
                    e = L / 2 - c / 2
                    if ax == "x":
                        ex = -out * e
                    else:
                        ey = -out * e
                    if inner is not None:
                        if e >= 0.5 * l:
                            break
                        strapped.append((ax, l, e))
                else:
                    A = Lx * Ly / 1e6
                    if strapped and len(strapped) == len(links):
                        ps = 1.1 * N * (1 + sum(e / (l - e) for _a, l, e in strapped)) / A
                    else:
                        kk = 6 * abs(ex) / Lx + 6 * abs(ey) / Ly
                        if kk > 1:
                            continue
                        ps = 1.1 * N / A * (1 + kk)
                    if ps <= q:
                        best = (Lx * Ly, Lx, Ly, ex, ey, tuple(strapped))
        if best is None:
            p.ok = False
            p.problems.append(f"{p.ref} is on the boundary with no column to strap to, and no eccentric pad up to 4 m "
                              "keeps its pressure in the middle third: design it by hand (a combined or cantilever footing).")
            continue
        _a, Lx, Ly, ex, ey, strapped = best
        if len(strapped) < len(links):
            strapped = ()                                   # an eccentric pad with no strap at all
        p.calc = []
        design_pad(p, basis, size=(Lx, Ly), ecc=(ex, ey), strapped=strapped)
        for ax, l, e in strapped:
            inner = next(lk[2] for lk in links if lk[0] == ax)
            nu_extra = p.nu * e / (l - e)
            gb = GroundBeam(f"SB{len(beams) + 1}", (p.x, p.y), (inner.x, inner.y), "strap",
                            width=max(GB_WIDTH, int(p.col[1] if ax == "x" else p.col[0])), M=p.nu * e / 1000, V=nu_extra)
            gb.calc.append(f"Strap {p.ref}–{inner.ref}: the column load {p.nu:.0f} kN acts {e:.0f} mm off its pad's "
                           f"centre; M = Nu·e = {gb.M:.0f} kNm (hogging, at the pad), V = Nu·e/(l − e) = {gb.V:.0f} kN "
                           f"along the strap. Cast on 50 mm compressible board: it must not bear on the ground")
            design_ground_beam(gb, basis)
            inner.calc.append(f"Strap {gb.name} lifts {gb.V / 1.5:.0f} kN (service, about) off this footing: not "
                              "counted, which is on the safe side")
            beams.append(gb)
    if beams:
        notes.append("Columns on the site boundary stand on pads flush with their outer face, strapped to the next "
                     "column in (strap footings).")
    return beams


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
    if _ec2(basis):                                                    # a Eurocode 2 project
        from ..ec2_foundation import design_combined as ec2_cf
        return ec2_cf(cf, basis)
    if _aci(basis):                                                    # an ACI 318 project
        from ..aci_foundation import design_combined as aci_design_combined
        return aci_design_combined(cf, basis)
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
        top = _mesh(max(ft["As"], 0.0013 * W * h) / (W / 1000)) if m_top > 0 else ()
        trans = _mesh(max(ftr["As"], 0.0013 * L * h) / (L / 1000))
        if bottom is None or trans is None or top is None:
            continue
        vc = vc_table38(bottom[2] * W / 1000, W, d, fcu, links=False)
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
    ok: bool = True
    problems: list = field(default_factory=list)

    @property
    def length(self) -> float:
        return math.hypot(self.b[0] - self.a[0], self.b[1] - self.a[1])


PLAIN_MAX = 450                       # a plain strip no deeper than this; wider strips are reinforced


def design_strip(s: Strip, basis) -> Strip:
    """A strip under a wall: the office's 675 × 225 in plain concrete, wider if the soil needs it (its own weight
    counted at the depth it then needs). A plain strip keeps its projection beyond the wall no more than its depth
    (the 45° spread of BS 8004), up to 450 mm deep; wider than that it is reinforced, bent across as a cantilever
    from the wall's faces and checked for shear at d (BS 8110 cl 3.11.2–3.11.3), with 0.13% bh each way at least."""
    if _ec2(basis):                                                    # a Eurocode 2 project
        from ..ec2_foundation import design_strip as ec2_strip
        return ec2_strip(s, basis)
    if _aci(basis):                                                    # an ACI 318 project
        from ..aci_foundation import design_strip as aci_design_strip
        return aci_design_strip(s, basis)
    fcu, fy, c_ = basis.fcu, basis.fy, basis.cover_foundation
    q = basis.bearing
    rho = basis.concrete_density
    B = int(STRIP_MIN)
    while True:
        proj = (B - WALL_THICK) / 2
        plain = proj <= PLAIN_MAX
        h = max(STRIP_DEPTH, int(math.ceil(proj / 25 - 1e-9)) * 25) if plain else STRIP_DEPTH
        if not plain:                                    # reinforced: the depth bending and shear need
            n_u = 1.4 * s.load / (B / 1000)
            M = n_u * (proj / 1000) ** 2 / 2
            for h in range(STRIP_DEPTH, 925, 25):
                d = h - c_ - 12
                f = flexure(M, 1000.0, d, fcu, fy)
                if f["doubly"]:
                    continue
                tr = _mesh(max(f["As"], 0.0013 * 1000 * h), (10, 12, 16), (200, 175, 150, 125))
                if tr is None:
                    continue
                v = n_u * max(proj - d, 0) / 1000 * 1e3 / (1000 * d)
                if v <= vc_table38(tr[2], 1000.0, d, fcu, links=False):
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
        s.calc.append(f"Plain concrete: it projects {proj:.0f} mm beyond the wall, no more than its {h} mm depth, so the "
                      "load spreads at 45° and the strip is not in bending (BS 8004)")
        return s
    d = h - c_ - 12
    n_long = max(3, int(math.ceil(0.0013 * B * h / area(12))))
    s.trans, s.long = tr[:2], (n_long, 12)
    s.calc += [f"Reinforced: it projects {proj:.0f} mm beyond the wall. Across, from the wall's face: p = 1.4 × wall / B = "
               f"{n_u:.0f} kN/m², M = {M:.2f} kNm/m, d = {d:.0f} mm → Y{tr[0]} at {tr[1]} bottom; shear at d "
               f"{v:.2f} N/mm² ≤ vc; along, {n_long}Y12 (0.13% bh)"]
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
    drop: int = 0               # the thickening under each column: its side on plan, mm (0: none)
    drop_h: int = 0             # and the raft's depth there
    drop_bars: tuple = ()       # (dia, spacing) each way, the extra bottom bars in it
    calc: list = field(default_factory=list)
    ok: bool = True
    problems: list = field(default_factory=list)


def design_raft(raft: Raft, pads: list, walls: float, spans: tuple, basis) -> Raft:
    """A flat raft under the whole building, designed as a flat slab upside down (BS 8110 cl 3.7): the net upward
    pressure on the spans between the columns; the Table 3.12 moments shared between column and middle strips by
    Table 3.18 (the column strips take 75% of the moment over the columns and 55% of the span moment), so a mesh
    in the bottom (tension under the columns) and one in the top (tension in the spans); punching at the heaviest
    column (cl 3.7.7); span/d against 26 × 0.9 for a flat slab without drops (cl 3.7.8)."""
    if _ec2(basis):                                                    # a Eurocode 2 project
        from ..ec2_foundation import design_raft as ec2_raft
        return ec2_raft(raft, pads, walls, spans, basis)
    if _aci(basis):                                                    # an ACI 318 project
        from ..aci_foundation import design_raft as aci_design_raft
        return aci_design_raft(raft, pads, walls, spans, basis)
    fcu, fy, c_ = basis.fcu, basis.fy, basis.cover_foundation
    A = (raft.x1 - raft.x0) * (raft.y1 - raft.y0) / 1e6
    Ns = sum(p.gk + p.qk for p in pads) + walls
    Nu = sum(p.nu for p in pads) + 1.4 * walls
    l = max(spans) if spans else 5000.0
    raft.p_ult = Nu / A
    m = 0.086 * raft.p_ult * (l / 1000) ** 2                      # per m, the end span (Table 3.12)
    m_bot, m_top = 1.5 * m, 1.1 * m                               # column strips: 75% over half the width, 55%
    heavy = max(pads, key=lambda p: p.nu)
    cb, ch = heavy.col
    short = min(spans) if spans else l
    for h in RAFT_DEPTHS:
        raft.p_serv = round((Ns + basis.concrete_density * h / 1000 * A) / A, 1)
        d = h - c_ - 20
        fb = flexure(m_bot, 1000.0, d, fcu, fy)
        ft = flexure(m_top, 1000.0, d - 20, fcu, fy)
        if fb["doubly"] or ft["doubly"]:
            continue
        bottom = _mesh(max(fb["As"], 0.0013 * 1000 * h))
        top = _mesh(max(ft["As"], 0.0013 * 1000 * h))
        if bottom is None or top is None:
            continue
        vc = vc_table38(bottom[2], 1000.0, d, fcu, links=False)
        crit = 3 * d
        u = 2 * (cb + ch) + 4 * crit
        Vp = heavy.nu - raft.p_ult * (cb + crit) * (ch + crit) / 1e6
        vp = Vp * 1e3 / (u * d)
        defl = l / d
        allowed = 26 * 0.9
        if defl > allowed * 1.2:
            continue
        if vp > vc:
            # thicken the raft under the columns (drops, cl 3.7.1.5: at least a third of the shorter span each way)
            # before thickening all of it: punching at 1.5d inside the drop, and at 1.5d beyond the drop's edge
            D = _ceil50(max(short / 3, max(cb, ch) + 2 * 1.5 * (h + 150)))
            done = False
            for hd in range(h + 150, h + 900, 50):
                dd = hd - c_ - 20
                fdb = flexure(m_bot, 1000.0, dd, fcu, fy)
                db_ = _mesh(max(fdb["As"], 0.0013 * 1000 * hd))
                if db_ is None or fdb["doubly"]:
                    continue
                vcd = vc_table38(db_[2], 1000.0, dd, fcu, links=False)
                c1 = 3 * dd
                if max(cb, ch) + c1 > D:
                    D = _ceil50(max(cb, ch) + c1 + 100)
                u1 = 2 * (cb + ch) + 4 * c1
                v1 = (heavy.nu - raft.p_ult * (cb + c1) * (ch + c1) / 1e6) * 1e3 / (u1 * dd)
                u2 = 4 * (D + 3 * d)
                v2 = (heavy.nu - raft.p_ult * (D + 3 * d) ** 2 / 1e6) * 1e3 / (u2 * d)
                vface = heavy.nu * 1e3 / (2 * (cb + ch) * dd)
                if v1 <= vcd and v2 <= vc and vface <= min(0.8 * math.sqrt(fcu), 5.0):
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
            f"Net ultimate pressure p = ΣNu / A = {raft.p_ult:.1f} kN/m²; longest span l = {l:.0f} mm; "
            f"Table 3.12: 0.086pl² = {m:.1f} kNm/m",
            f"h = {h} mm, d = {d:.0f} mm. Under the columns, column strips 75% (×1.5 per m): {m_bot:.1f} kNm/m → "
            f"Y{bottom[0]} at {bottom[1]} bottom each way; spans 55% (×1.1): {m_top:.1f} kNm/m → Y{top[0]} at {top[1]} top",
            f"Punching at {heavy.ref} ({heavy.nu:.0f} kN) at 1.5d: v = {vp:.2f} ≤ vc = {vc:.2f} N/mm²; span/d = "
            f"{defl:.1f} (26 × 0.9 = {allowed:.1f} basic, with the Table 3.10 factor)",
        ]
        if raft.drop:
            raft.calc[-1] = raft.calc[-1].replace(f"v = {vp:.2f} ≤", f"v = {vp:.2f} >") + ", so:"
            raft.calc.append(f"Punching at {heavy.ref} through {h} mm: v = {vp:.2f} > vc = {vc:.2f} N/mm². Rather than "
                             f"thicken the whole raft, it is thickened to {raft.drop_h} mm under every column, "
                             f"{raft.drop} mm square (at least a third of the {short:.0f} mm span, cl 3.7.1.5): punching "
                             f"passes at 1.5d inside the thickening ({v1:.2f} ≤ {vcd:.2f}) and at 1.5d beyond its edge "
                             f"({max(v2, 0):.2f} ≤ {vc:.2f} N/mm²); Y{raft.drop_bars[0]} at {raft.drop_bars[1]} each way at "
                             "its bottom")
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
MAX_PILES = 25                  # beyond this, larger piles or a piled raft


def _grid_layout(n: int) -> list:
    """More than six piles: a rectangular grid at the spacing, as near square as it goes (7 → 3 × 3 less two corners
    would be odd to set out, so the grid is filled: 7–9 → 3 × 3, 10–12 → 4 × 3, 13–16 → 4 × 4, ...)."""
    nx = int(math.ceil(math.sqrt(n)))
    ny = int(math.ceil(n / nx))
    return [((i - (nx - 1) / 2), (j - (ny - 1) / 2)) for j in range(ny) for i in range(nx)]


def design_cap(cap: PileCap, basis) -> PileCap:
    """A pile cap: as many piles of the basis's working load as the column needs (with 10% for the cap), at 3φ
    centres in the standard layout, the cap 150 mm beyond the piles. Its depth from the truss method (BS 8110 cl
    3.11.4.2): the tie force T = N·l/(4d) for two piles, N·l/(9d) per side for three, N·l/(8d) each way for four or
    more; shear across the column's faces with vc enhanced by 2d/av (cl 3.11.4.4); the column face (cl 3.11.4.5)."""
    if _ec2(basis):                                                    # a Eurocode 2 project
        from ..ec2_foundation import design_cap as ec2_cap
        return ec2_cap(cap, basis)
    if _aci(basis):                                                    # an ACI 318 project
        from ..aci_foundation import design_cap as aci_design_cap
        return aci_design_cap(cap, basis)
    fcu, fy, c_ = basis.fcu, basis.fy, basis.cover_foundation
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
    if n == 1:
        h = _ceil50(max(2 * phi, 600))
        cap.h, cap.d = h, h - c_ - 20
        cap.bars = _mesh(0.0013 * 1000 * h)[:2]
        cap.calc.append(f"One pile: the cap carries the column straight down; h = {h} mm with a nominal mesh "
                        f"Y{cap.bars[0]} at {cap.bars[1]} each way top and bottom (0.13% bh)")
    elif n > 6:
        _cap_by_bending(cap, Nu, basis)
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
            if mesh is None:
                continue
            av = max(l / 2 - cb / 2 - phi / 2 + phi / 5, 0.1 * d)
            vc = vc_table38(mesh[2], 1000.0, d, fcu, links=False) * min(2 * d / av, 3.0)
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
                        "with ground beams " + ("both ways." if n == 1 else "across its piles' line."))
    return cap


def _cap_by_bending(cap: PileCap, Nu: float, basis) -> None:
    """A large pile cap by bending theory (BS 8110 cl 3.11.4.1): each pile carries Nu/n; the moment at the column's
    face each way is that of the piles beyond it; shear across the full width at each row of piles, the section 20%
    of a pile's diameter inside its face, with vc enhanced by 2d/av (cl 3.11.4.3-3.11.4.4); the column face
    (cl 3.11.4.5). Piles at 3φ need no punching check round the column."""
    if _ec2(basis):                                                    # a Eurocode 2 project
        from ..ec2_foundation import _cap_by_bending as ec2_bend
        return ec2_bend(cap, Nu, basis)
    if _aci(basis):                                                    # an ACI 318 project
        from ..aci_foundation import _cap_by_bending as aci_cap_by_bending
        return aci_cap_by_bending(cap, Nu, basis)
    fcu, fy, c_ = basis.fcu, basis.fy, basis.cover_foundation
    phi = basis.pile_dia
    p_ = cap.pads[0]
    cb, ch = p_.col
    Pu = Nu / cap.n
    W = {"x": cap.y1 - cap.y0, "y": cap.x1 - cap.x0}            # the width that resists bending in each direction
    face = {"x": cb / 2, "y": ch / 2}
    off = {"x": [px - p_.x for px, _ in cap.piles], "y": [py - p_.y for _, py in cap.piles]}
    M = {ax: max(sum(Pu * (abs(o) - face[ax]) / 1000 for o in off[ax] if o * sgn > face[ax]) for sgn in (-1, 1))
         for ax in ("x", "y")}
    vmax = min(0.8 * math.sqrt(fcu), 5.0)
    for h in range(_ceil50(max(2 * phi + 100, 600)), 3050, 50):
        d = h - c_ - 25
        mesh, worst, ok = {}, 0.0, True
        for ax in ("x", "y"):
            f = flexure(M[ax], W[ax], d, fcu, fy)
            if f["doubly"]:
                ok = False
                break
            mesh[ax] = _mesh(max(f["As"], 0.0013 * W[ax] * h) / (W[ax] / 1000))
            if mesh[ax] is None:
                ok = False
                break
            vc = vc_table38(mesh[ax][2], 1000.0, d, fcu, links=False)
            for sgn in (-1, 1):
                rows = sorted({round(abs(o)) for o in off[ax] if o * sgn > face[ax]})
                for r in rows:
                    sec = r - phi / 2 + 0.2 * phi                     # 20% of φ inside the pile's face
                    av = max(sec - face[ax], 0.0)
                    V = Pu * sum(1 for o in off[ax] if o * sgn >= r - 1)
                    enh = min(2 * d / av, 3.0) if av > 0 else 3.0
                    v = V * 1e3 / (W[ax] * d)
                    worst = max(worst, v / (vc * enh))
                    if v > vc * enh or v > vmax:
                        ok = False
        vface = Nu * 1e3 / (2 * (cb + ch) * d)
        if ok and vface <= vmax:
            bars = max((mesh["x"], mesh["y"]), key=lambda m: m[2])
            cap.h, cap.d, cap.bars = h, d, bars[:2]
            cap.calc += [f"{cap.n} piles: bending theory (cl 3.11.4.1), each pile Nu/n = {Pu:.0f} kN; at the column faces "
                         f"M = {M['x']:.0f} kNm along x, {M['y']:.0f} kNm along y",
                         f"h = {h} mm, d = {d:.0f} mm → Y{bars[0]} at {bars[1]} each way, bottom",
                         f"Shear at each row of piles (20%φ inside their faces), vc × 2d/av: worst {worst:.2f} of the "
                         f"capacity; column face {vface:.2f} ≤ {vmax:.2f} N/mm²; piles at 3φ, no punching check"]
            return
    cap.ok = False
    cap.problems.append(f"The {cap.n}-pile cap under {p_.ref} does not pass at 3000 mm deep: design it by hand.")
    cap.h, cap.d, cap.bars = 3000, 3000 - c_ - 25, (25, 125)


def _link_name(basis) -> str:
    return "Y10 (B500)" if _ec2(basis) else "Y10 (Grade 420)" if _aci(basis) else "R10"


def pile_spec(basis) -> str:
    phi = basis.pile_dia
    n = max(6, int(math.ceil(0.005 * math.pi * phi ** 2 / 4 / area(16))))
    return (f"{phi:.0f} mm bored cast-in-place piles, {basis.pile_capacity:g} kN working load each (from the site "
            f"investigation); {n}Y16 longitudinal bars (0.5%) with {_link_name(basis)} helical links at 200, projecting 600 mm into "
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
    beams: list = field(default_factory=list)       # ground beams: straps and ties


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
                       abs((r["imposed"] or {}).get("fy", 0)), abs((r["uls"] or {}).get("fy", 0)), ij=tuple(n)))
    return out


def _type_pads(pads: list, basis) -> None:
    """The office's base types, BT1, BT2, ... smallest first: one type per size and shape (a rectangular pad turned
    round is the same type), built with the deepest footing and the heaviest mat of the size."""
    by_size: dict = {}
    for p in pads:
        key = (min(p.B, p.Ly) * max(p.B, p.Ly), min(p.B, p.Ly), max(p.B, p.Ly), p.shape in ("strap", "eccentric"),
               round(abs(p.ex)), round(abs(p.ey)))
        by_size.setdefault(key, []).append(p)
    for k, key in enumerate(sorted(by_size), start=1):
        group = by_size[key]
        gov = max(group, key=lambda q: (q.h, area(q.dia) / q.spacing))
        name = f"BT{k}"
        for q in group:
            if (q.h, q.dia, q.spacing) != (gov.h, gov.dia, gov.spacing):
                q.calc.append(f"Built as base type {name}, with the {gov.ref} footing's depth and bars ({gov.h} mm, "
                              f"Y{gov.dia} at {gov.spacing}), the heaviest of its size.")
            q.h, q.d, q.dia, q.spacing = gov.h, gov.d, gov.dia, gov.spacing
            q.n = pad_bars(q.Ly, q.spacing, basis.cover_foundation)
            q.n_y = pad_bars(q.B, q.spacing, basis.cover_foundation)
            q.type = name
            q.on = q.type


def _rect(p) -> tuple:
    """A pad's plan rectangle (x0, y0, x1, y1)."""
    Ly = p.Ly or p.B
    return (p.cx - p.B / 2, p.cy - Ly / 2, p.cx + p.B / 2, p.cy + Ly / 2)


def _close(a: tuple, b: tuple) -> bool:
    gx = max(a[0], b[0]) - min(a[2], b[2])
    gy = max(a[1], b[1]) - min(a[3], b[3])
    return gx < CLOSE and gy < CLOSE


def _beam_line(g, key: str):
    """A grid beam's key ("A/1~A/2") as (axis, position, lo, hi) along its grid line, else None."""
    try:
        a, b = (g.parse(r) for r in key.split("~"))
    except ValueError:
        return None
    if a is None or b is None:
        return None
    if a[0] == b[0]:
        return ("y", g.v[a[0]].pos, min(g.h[a[1]].pos, g.h[b[1]].pos), max(g.h[a[1]].pos, g.h[b[1]].pos))
    if a[1] == b[1]:
        return ("x", g.h[a[1]].pos, min(g.v[a[0]].pos, g.v[b[0]].pos), max(g.v[a[0]].pos, g.v[b[0]].pos))
    return None


def wall_beams(project) -> list:
    """The first-floor beams on the grid, each with whether a wall stands under it (the office's rule: a wall under
    every first-floor beam unless the engineer says there is none)."""
    if not project.levels or project.grid is None:
        return []
    skip = set((getattr(project, "decisions", None) or {}).get("no_wall") or [])
    out = []
    for key in project.levels[0].ga.beams:
        if _beam_line(project.grid, key) is not None:
            out.append({"key": key, "wall": key not in skip})
    return out


def _wall_lines(project, results, basis, notes: list) -> list:
    """The ground-floor walls a strip goes under: (axis, position, lo, hi) along the grid. The office's rule: a wall
    under every first-floor beam, unless the engineer marks the beam "no wall"; in architecture mode the ground floor
    plan's walls on the grid lines as well."""
    g = project.grid
    lines = []
    if not project.levels:
        return lines
    lv0 = project.levels[0]
    for wb in wall_beams(project):
        if wb["wall"]:
            lines.append(_beam_line(g, wb["key"]))
    skipped = len((getattr(project, "decisions", None) or {}).get("no_wall") or [])
    if lines:
        notes.append("A wall is taken under every first-floor beam, with a strip footing under it"
                     + (f" ({skipped} beam{'s' if skipped != 1 else ''} marked with no wall)." if skipped else
                        ": mark the beams with no wall under them on the Design step."))
    if project.mode != "ga":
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


def _combine(pads: list, basis) -> tuple:
    """Pads that still crowd one another (after the rectangular pads) share a combined footing; again until none do,
    as a combined footing may reach the next pad. Returns (singles, combined)."""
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
    return singles, combined


def _along(gb) -> tuple:
    """A ground beam's (axis, position, lo, hi) on plan."""
    if abs(gb.a[1] - gb.b[1]) < 1:
        return ("x", gb.a[1]) + tuple(sorted((gb.a[0], gb.b[0])))
    return ("y", gb.a[0]) + tuple(sorted((gb.a[1], gb.b[1])))


def _strap_walls(straps: list, lines: list, basis) -> None:
    """A wall along a strap's line stands on the strap (no strip under it there): the strap carries it as a beam
    between the footings, sagging in the span; designed again with it."""
    h_wall = basis.height(0) + basis.foundation_depth - 0.45
    w = basis.wall_load * h_wall
    for gb in straps:
        ax, pos, lo, hi = _along(gb)
        if not any(l_ and l_[0] == ax and abs(l_[1] - pos) < 1 and l_[2] < hi - 1 and l_[3] > lo + 1 for l_ in lines):
            continue
        L = (hi - lo) / 1000
        gb.wall = round(w, 1)
        gb.Ms = _gamma_g(basis) * w * L * L / 8
        gb.V += _gamma_g(basis) * w * L / 2
        gb.calc.append(f"The wall on it ({w:.1f} kN/m): sagging 1.4wl²/8 = {gb.Ms:.0f} kNm, shear 1.4wl/2 added")
        design_ground_beam(gb, basis)


def _tie_beams(caps: list, basis) -> list:
    """Ground beams tying each cap on one or two piles to its nearest neighbour on the grid, both ways (across the
    pile line for two piles): each designed for the moment of its pile out of position, either way, with its own
    weight."""
    beams, drawn = [], set()
    rho = basis.concrete_density
    for c in caps:
        if not c.ties:
            continue
        cx, cy = c.pads[0].x, c.pads[0].y
        axes = ("x", "y") if c.n == 1 else (("y",) if abs(c.piles[0][1] - c.piles[1][1]) < 1 else ("x",))
        for axis in axes:
            others = [o for o in caps if o is not c and abs((o.pads[0].y - cy) if axis == "x" else (o.pads[0].x - cx)) < 50]
            if not others:
                continue
            o = min(others, key=lambda q: abs(q.pads[0].x - cx) + abs(q.pads[0].y - cy))
            key = tuple(sorted((id(c), id(o))))
            if key in drawn:
                continue
            drawn.add(key)
            L = math.hypot(o.pads[0].x - cx, o.pads[0].y - cy) / 1000
            M0 = max(c.pads[0].nu, o.pads[0].nu) * PILE_TOLERANCE / 1000
            sw = _gamma_g(basis) * rho * GB_WIDTH / 1000 * 0.45
            gb = GroundBeam(f"GB{len(beams) + 1}", (cx, cy), (o.pads[0].x, o.pads[0].y), "tie",
                            M=M0 + sw * L * L / 8, V=M0 / L + sw * L / 2)
            gb.calc.append(f"Tie {c.pads[0].ref}–{o.pads[0].ref} ({L:.2f} m): a pile {PILE_TOLERANCE:.0f} mm out of position "
                           f"puts Nu × {PILE_TOLERANCE:.0f} mm = {M0:.0f} kNm on it, either way; with its own weight "
                           f"M = {gb.M:.0f} kNm, V = {gb.V:.0f} kN")
            design_ground_beam(gb, basis, reversible=True)
            beams.append(gb)
    return beams


def _type_beams(beams: list) -> None:
    """Ground beams of the same section and bars are one type: SB1, SB2 (straps), GB1, GB2 (ties)."""
    types: dict = {}
    for b in beams:
        types.setdefault((b.kind, b.width, b.h, b.top, b.bottom, b.links), []).append(b)
    count = {"strap": 0, "tie": 0}
    for key in sorted(types, key=lambda t: (t[0], t[2], str(t[3]))):
        count[key[0]] += 1
        for b in types[key]:
            b.type = f"{'SB' if key[0] == 'strap' else 'GB'}{count[key[0]]}"


def design_foundations(project, results, basis, system: Optional[str] = None) -> Foundations:
    """The foundation, in the office's order: square pads and strips; rectangular pads where a square would crowd a
    neighbour one way; combined footings where pads still crowd; strap footings on the site boundary; a raft where
    the footings would cover more than half the footprint (thickened under the columns where punching needs it);
    piles where the raft overstresses the ground."""
    pads = _columns(project, results, basis)
    fd = Foundations(pads=pads)
    if not pads:
        return fd
    decisions = getattr(project, "decisions", None) or {}
    choice = system or decisions.get("foundation_system", "auto")
    fd.chosen_by = "engineer" if choice in ("pads", "raft", "piles") else "auto"
    for p in pads:
        design_pad(p, basis)
    # 1. pads: strap footings on the boundary, rectangular pads where a square crowds one neighbour, then combined
    boundary = set(decisions.get("foundation_boundary") or [])
    straps = strap_footings(pads, boundary, project.grid, basis, fd.notes)
    fixed = [p for p in pads if p.shape in ("strap", "eccentric")]
    free = [p for p in pads if p not in fixed]
    rectangular_pads(free, basis)
    singles, combined = _combine(free, basis)
    singles = fixed + singles
    _type_pads(singles, basis)
    for cf in combined:
        for p in cf.pads:
            p.kind, p.on, p.type, p.h = "combined", cf.name, cf.name, cf.h
    footings = [_rect(p) for p in singles] + [(c.x0, c.y0, c.x1, c.y1) for c in combined]
    lines = _wall_lines(project, results, basis, [])
    _strap_walls(straps, lines, basis)
    for gb in straps:                                       # a wall on a strap needs no strip under it
        ax, pos, lo, hi = _along(gb)
        footings.append((lo, pos - 1, hi, pos + 1) if ax == "x" else (pos - 1, lo, pos + 1, hi))
    strips = _strips(project, results, basis, footings, fd.notes)
    fd.footprint = _footprint(project, pads)
    # the columns' footings decide it: the strips under the walls are wanted under a raft's walls anyway
    fd.covered = (sum(p.B * (p.Ly or p.B) for p in singles) + sum(c.Lx * c.Ly for c in combined)) / 1e6
    ratio = fd.covered / fd.footprint if fd.footprint else 0.0
    n_rect = len([p for p in singles if p.shape == "rectangular"])
    kinds = [f"{len(singles)} pad{'s' if len(singles) != 1 else ''}" + (f" ({n_rect} rectangular)" if n_rect else ""),
             f"{len(combined)} combined footing{'s' if len(combined) != 1 else ''}"]
    if straps:
        kinds.append(f"{len(straps)} strap beam{'s' if len(straps) != 1 else ''}")
    kinds.append(f"{len(strips)} strip{'s' if len(strips) != 1 else ''}")
    fd.calc.append(f"Pads and strips: {', '.join(kinds)}; the columns' footings cover {fd.covered:.1f} m² of the "
                   f"{fd.footprint:.1f} m² footprint ({ratio:.0%})")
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
        fd.combined, fd.strips, fd.beams = combined, strips, straps
    elif system_ == "raft":
        fd.raft = raft
        for p in pads:
            p.kind, p.on, p.type, p.h = "raft", "RAFT", "RAFT", raft.drop_h or raft.h
            p.B, p.Ly, p.ex, p.ey, p.shape = max(p.B, 1000), max(p.Ly, 1000), 0.0, 0.0, "square"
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
                    p.kind, p.on, p.type, p.h, p.ex, p.ey = "pile cap", cp.type, cp.type, cp.h, 0.0, 0.0
        fd.caps = caps
        fd.beams = _tie_beams(caps, basis)
        fd.notes.append("Piles: " + pile_spec(basis) + ".")
        if fd.beams:
            fd.notes.append("Caps on one or two piles are tied with ground beams to their neighbours.")
    _type_beams(fd.beams)
    fd.calc.insert(0, f"System: {'chosen by the engineer' if fd.chosen_by == 'engineer' else 'chosen by Studio'}: "
                      + {"pads": "pads and strip footings" + (", with combined footings" if fd.combined else "")
                         + (", strap footings on the boundary" if fd.beams else ""),
                         "raft": "a raft" + (", thickened under the columns" if raft is not None and raft.drop else ""),
                         "piles": "piles with pile caps"}[system_])
    for group in (pads, fd.combined, fd.strips, fd.beams, fd.caps, [fd.raft] if fd.raft else []):
        for x in group:
            fd.notes += x.problems
    return fd


def cf_rect(combined: list, group: list) -> tuple:
    for cf in combined:
        if set(id(p) for p in cf.pads) == set(id(p) for p in group):
            return (cf.x0, cf.y0, cf.x1, cf.y1)
    return (min(p.x - p.B / 2 for p in group), min(p.y - p.B / 2 for p in group),
            max(p.x + p.B / 2 for p in group), max(p.y + p.B / 2 for p in group))
