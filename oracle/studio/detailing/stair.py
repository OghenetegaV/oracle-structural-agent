"""Oracle Studio — Staircase Design and Details

Purpose:
    Lays out a dog-leg staircase in every stair zone of the architectural plans (two flights side by side and a
    half landing), designs the flights to BS 8110-1 section 3.10 (each flight spanning longitudinally with its
    half landing between a landing beam and a floor beam), and draws the staircase details: a plan and a section
    through each flight for every stair type, the design summary and the bar bending schedule. The rules are
    those of the staircase-detailing skill (oracle/studio/skills/staircase-detailing/SKILL.md).

Role in Oracle:
    One of Studio's five detail drawings.

Dependencies:
    oracle.studio.detailing.rules, sheet, bbs, slab (bar spacing); oracle.studio.bs8110; ezdxf (through sheet).

Consumers:
    oracle.studio.detailing.run, tests.

Status:
    Oracle Studio (detailing).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

from ezdxf.enums import TextEntityAlignment

from ..bs8110 import area, flexure, vc_table38
from .bbs import draw_schedule, write_csv
from .rules import Register, anchorage, callout, up25
from .sheet import Drawing, general_notes
from .slab import choose_mesh

MAX_RISER = 175.0
GOING = (250.0, 300.0)
GAP = 100.0                     # between the two flights
MIN_FLIGHT = 900.0
MIN_LANDING = 1000.0
STAIR_IMPOSED = 3.0             # kN/m², BS 6399-1: stairs in residential and communal buildings
BEAM = (225.0, 450.0)           # landing and floor beams, as drawn
WAISTS = (150, 175, 200)        # the waist is tried at these, in order
MAX_WAIST = WAISTS[-1]
MAIN_BARS = (12, 16, 20)        # the office's stair main bars
MAIN_SPACINGS = (200, 175, 150)  # and their spacings, widest first (never more than 200)


def main_mesh(as_req: float, w: float) -> tuple:
    """(dia, spacing, As per m): Y12, Y16 or Y20 at 200, 175 or 150 mm, the lightest bar and widest spacing that
    give at least As,req and 0.13% bh. Where even Y20 at 150 is short, that is returned and the waist grows."""
    need = max(as_req, 0.0013 * 1000.0 * w)
    for dia in MAIN_BARS:
        for sp in MAIN_SPACINGS:
            prov = 1000.0 * area(dia) / sp
            if prov + 1e-6 >= need:
                return dia, sp, prov
    dia, sp = MAIN_BARS[-1], MAIN_SPACINGS[-1]
    return dia, sp, 1000.0 * area(dia) / sp


@dataclass
class Stair:
    name: str
    H: float                                # floor to floor, mm
    long: float
    short: float
    zones: list = field(default_factory=list)       # (level name, box, grid location text)
    lower_level: float = 0.0                # m
    # layout
    n: int = 0
    n1: int = 0
    n2: int = 0
    R: float = 0.0
    G: float = 0.0
    wf: float = 0.0
    landing: float = 0.0
    run: float = 0.0
    floor_landing: float = 0.0
    pitch: float = 0.0
    # design
    waist: int = 0
    L: float = 0.0
    loads: dict = field(default_factory=dict)
    M: float = 0.0
    V: float = 0.0
    main: tuple = ()
    top: tuple = ()
    dist: tuple = ()
    deflection: tuple = (0.0, 0.0)
    shear: tuple = (0.0, 0.0)
    ok: bool = True
    notes: list = field(default_factory=list)
    calc: list = field(default_factory=list)

    @property
    def theta(self) -> float:
        return math.atan2(self.R, self.G)


def layout(st: Stair) -> Stair:
    st.wf = (st.short - GAP) / 2.0
    st.n = int(math.ceil(st.H / MAX_RISER - 1e-9))
    st.R = st.H / st.n
    st.n1 = int(math.ceil(st.n / 2))
    st.n2 = st.n - st.n1
    st.landing = max(st.wf, MIN_LANDING)
    avail = (st.long - st.landing) / max(st.n1 - 1, 1)
    st.G = float(min(GOING[1], max(GOING[0], math.floor(avail / 5.0) * 5.0)))
    st.run = (st.n1 - 1) * st.G
    st.floor_landing = st.long - st.landing - st.run
    st.pitch = math.degrees(st.theta)
    st.calc.append(f"H = {st.H:.0f} mm: {st.n} risers of {st.R:.1f} mm ({st.n1} + {st.n2}), going {st.G:.0f} mm, "
                   f"pitch {st.pitch:.1f}°, 2R + G = {2 * st.R + st.G:.0f} mm")
    st.calc.append(f"Flights {st.wf:.0f} mm wide with a {GAP:.0f} mm gap; half landing {st.landing:.0f} mm; "
                   f"run {st.run:.0f} mm; floor landing {st.floor_landing:.0f} mm")
    if st.wf < MIN_FLIGHT:
        st.ok = False
        st.notes.append(f"Stair {st.name}: the zone is {st.short:.0f} mm wide, too narrow for two {MIN_FLIGHT:.0f} mm "
                        "flights. Lay this stair out by hand.")
    if st.floor_landing < 0:
        st.notes.append(f"Stair {st.name}: at a {st.G:.0f} mm going the stair is {-st.floor_landing:.0f} mm longer "
                        "than its zone on the plan. Check the architectural layout.")
    if not 550 <= 2 * st.R + st.G <= 700:
        st.notes.append(f"Stair {st.name}: 2R + G = {2 * st.R + st.G:.0f} mm is outside 550–700 mm.")
    if st.pitch > 42.0:
        st.notes.append(f"Stair {st.name}: the pitch of {st.pitch:.1f}° is steeper than 42°.")
    return st


def _moment(st: Stair, n_flight: float, n_land: float) -> tuple:
    """Largest moment (kNm/m) and reaction (kN/m) of the flight and landing, simply supported over L,
    the flight's load over the run and the landing's over the rest."""
    L = st.L / 1000.0
    run = min(st.run / 1000.0, L)
    W1, x1 = n_flight * run, run / 2
    W2, x2 = n_land * (L - run), run + (L - run) / 2
    RB = (W1 * x1 + W2 * x2) / L
    RA = W1 + W2 - RB
    best = 0.0
    steps = 200
    for i in range(steps + 1):
        x = L * i / steps
        m = RA * x
        if x <= run:
            m -= n_flight * x * x / 2
        else:
            m -= W1 * (x - x1) + n_land * (x - run) ** 2 / 2
        best = max(best, m)
    return best, max(RA, RB)


def design(st: Stair, basis) -> Stair:
    c = basis.cover_slab
    th = st.theta
    st.L = st.landing + st.run + BEAM[0]
    waists = list(WAISTS)
    w = waists.pop(0)
    while True:
        st.waist = w
        calc = []
        gk_f = basis.concrete_density * (w / math.cos(th) + st.R / 2) / 1000.0 + basis.finishes
        gk_l = basis.concrete_density * w / 1000.0 + basis.finishes
        qk = STAIR_IMPOSED
        nf, nl = 1.4 * gk_f + 1.6 * qk, 1.4 * gk_l + 1.6 * qk
        st.loads = {"gk_flight": gk_f, "gk_landing": gk_l, "qk": qk, "n_flight": nf, "n_landing": nl}
        st.M, st.V = _moment(st, nf, nl)
        calc.append(f"Waist {w} mm: flight gk = {gk_f:.2f}, landing gk = {gk_l:.2f}, qk = {qk:.1f} kN/m²; "
                    f"n = {nf:.2f} / {nl:.2f} kN/m²")
        calc.append(f"L = {st.L:.0f} mm (half landing + run + beam), simply supported: M = {st.M:.1f} kNm/m, "
                    f"V = {st.V:.1f} kN/m")
        dia = 12
        d = w - c - dia / 2
        f = flexure(st.M, 1000.0, d, basis.fcu, basis.fy)
        as_req = f["As"]
        mesh = main_mesh(as_req, w)
        if mesh[0] != dia:
            d = w - c - mesh[0] / 2
            f = flexure(st.M, 1000.0, d, basis.fcu, basis.fy)
            as_req = f["As"]
            mesh = main_mesh(as_req, w)
        calc.append(f"d = {d:.0f} mm, K = {f['K']:.3f}, As,req = {as_req:.0f} mm²/m -> Y{mesh[0]} at {mesh[1]} "
                    f"({mesh[2]:.0f} mm²/m)")
        # deflection, cl 3.10.2.2: +15% where the flight is at least 60% of the span
        factor = 1.15 if st.run >= 0.6 * st.L else 1.0
        basic = 20.0 * factor
        m_bd2 = st.M * 1e6 / (1000.0 * d * d)
        actual = st.L / d

        def allowed_for(prov):
            fs = 2.0 / 3.0 * basis.fy * max(as_req, 1.0) / prov
            return basic * min(2.0, 0.55 + (477.0 - fs) / (120.0 * (0.9 + m_bd2)))
        allowed = allowed_for(mesh[2])
        if actual > allowed:
            # more steel lowers the service stress; up to 1.5 x the area needed, beyond that a thicker waist is cheaper
            cap = 1.5 * max(as_req, 0.0013 * 1000.0 * w)
            for dd, sp in sorted(((a, b) for a in MAIN_BARS for b in MAIN_SPACINGS),
                                 key=lambda t: 1000.0 * area(t[0]) / t[1]):
                prov = 1000.0 * area(dd) / sp
                d_try = w - c - dd / 2
                if prov <= mesh[2] or prov > cap:
                    continue
                if st.L / d_try <= allowed_for(prov):
                    mesh, d = (dd, sp, prov), d_try
                    actual, allowed = st.L / d_try, allowed_for(prov)
                    calc.append(f"Main bars increased to Y{dd} at {sp} to lower the service stress for deflection")
                    break
        st.deflection = (round(actual, 1), round(allowed, 1))
        calc.append(f"Deflection: basic 20{' × 1.15' if factor > 1 else ''}, L/d = {actual:.1f} against {allowed:.1f}")
        v = st.V * 1e3 / (1000.0 * d)
        vc = vc_table38(mesh[2], 1000.0, d, basis.fcu)
        st.shear = (round(v, 2), round(vc, 2))
        calc.append(f"Shear: v = {v:.2f} against vc = {vc:.2f} N/mm²")
        st.main = mesh
        passes = f["K"] <= 0.156 and actual <= allowed and v <= vc and mesh[2] + 1e-6 >= max(as_req, 0.0013 * 1000.0 * w)
        if passes or not waists:
            break
        st.calc.append(f"Waist {w} mm does not pass; try {waists[0]} mm")
        w = waists.pop(0)
    half = main_mesh(0.5 * st.main[2], w)
    st.top = half
    st.dist = choose_mesh(0.0, d - st.main[0], w)
    calc.append(f"Top bars at the supports: half the main steel -> Y{half[0]} at {half[1]}; "
                f"distribution Y{st.dist[0]} at {st.dist[1]}")
    st.calc += calc
    if not passes:
        st.ok = False
        st.notes.append(f"Stair {st.name}: the flight does not pass at a {MAX_WAIST} mm waist. Support the half "
                        "landing on a beam at its near edge as well to shorten the span.")
    return st


def _where(g, box) -> str:
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2

    def span(axes, v):
        for a, b in zip(axes, axes[1:]):
            if a.pos <= v <= b.pos:
                return f"{a.label}–{b.label}"
        return "?"
    return f"{span(g.v, cx)} / {span(g.h, cy)}"


def find_stairs(project, results: Optional[dict], basis, analysis: Optional[list] = None) -> list:
    """Every stair type: the zones on the plan under each level with a floor slab, grouped by size and height."""
    analysis = analysis if analysis is not None else project.analysis()
    elev = []
    for k in range(len(project.levels)):
        if results and k < len(results.get("levels", [])) and results["levels"][k].get("elevation") is not None:
            elev.append(float(results["levels"][k]["elevation"]))
        else:
            elev.append((basis.storey_heights[k] if k < len(basis.storey_heights) else basis.storey_height) + (elev[-1] if elev else 0.0))
    types: dict = {}
    for k, lv in enumerate(project.levels):
        if not analysis[k]["slabs"]:
            continue
        lower = elev[k - 1] if k > 0 else 0.0
        H = round((elev[k] - lower) * 1000.0)
        for box in project.facts(lv.plan).stairs:
            wx, wy = box[2] - box[0], box[3] - box[1]
            long, short = max(wx, wy), min(wx, wy)
            key = (round(long / 50.0) * 50, round(short / 50.0) * 50, H)
            if key not in types:
                types[key] = Stair(f"ST{len(types) + 1}", float(H), float(key[0]), float(key[1]), lower_level=lower)
            types[key].zones.append((lv.ga.name, box, _where(project.grid, box)))
    out = []
    for st in types.values():
        layout(st)
        if st.wf >= MIN_FLIGHT:
            design(st, basis)
        out.append(st)
    return out


# --- the drawing -------------------------------------------------------------------------------------------------------

def detail_stairs(project, results: dict, basis, out_dir, stairs: Optional[list] = None, number: str = "S-501") -> dict:
    stairs = stairs if stairs is not None else find_stairs(project, results, basis)
    dwg = Drawing("Staircase details", project.sheet.source.stem, number, info=getattr(project, "info", None), scale=50, notes=general_notes(basis, [
        "Staircases designed to BS 8110-1 section 3.10: each flight spans with its half landing between the landing "
        "beam and the floor beam. Imposed load 3.0 kN/m² (BS 6399-1).",
        "Plans are drawn with the direction of travel left to right; the stair's position and orientation are as the "
        "architectural plan.",
        "At re-entrant corners the bars cross and are anchored a full tension anchorage; they do not follow the corner.",
        "Bars of shape 99 are bent to the pitch of the stair: see the dimensions on the sections and the schedule.",
        "Stair plans at 1:50, sections at 1:25.",
    ]), scale_text="1:50 (SECTIONS 1:25) AT A1")
    reg = Register()
    notes = []
    for st in stairs:
        notes.extend(st.notes)
        if st.wf < MIN_FLIGHT or not st.main:
            continue
        _plan(dwg, st)
        _section_flight1(dwg, st, reg, basis)
        _section_flight2(dwg, st, reg, basis)
        _summary(dwg, st)
        dwg.break_row()
    draw_schedule(dwg, reg)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{number} Staircase details.dxf"
    dwg.finish(path)
    csv = write_csv(reg, out_dir / f"{number} Staircase bar schedule.csv")
    return {"dxf": path, "csv": csv, "sheets": len(dwg.sheets), "bars": len(reg.bars), "mass": reg.total_mass(),
            "notes": notes, "stairs": [{"type": s.name, "count": len(s.zones), "waist": s.waist, "ok": s.ok,
                                        "at": [z[2] for z in s.zones]} for s in stairs]}


def _plan(dwg, st: Stair) -> None:
    Wl, Hl = st.long + 2600.0, st.short + 2200.0
    v = dwg.place(Wl, Hl, 50)
    ox, oy = 1300.0, 1100.0
    X = lambda x: ox + x                  # noqa: E731
    Y = lambda y: oy + y                  # noqa: E731
    fl, run, land, wf = max(st.floor_landing, 0.0), st.run, st.landing, st.wf
    total = fl + run + land
    bw = BEAM[0]
    v.rect(X(0), Y(0), X(total), Y(st.short))
    # flights: flight 1 along the bottom, left to right; flight 2 along the top, right to left
    v.rect(X(fl), Y(0), X(fl + run), Y(wf))
    for k in range(1, st.n1):
        v.line((X(fl + k * st.G), Y(0)), (X(fl + k * st.G), Y(wf)))
    x2_end = fl + run - (st.n2 - 1) * st.G
    v.rect(X(x2_end), Y(wf + GAP), X(fl + run), Y(st.short))
    for k in range(1, st.n2):
        v.line((X(fl + run - k * st.G), Y(wf + GAP)), (X(fl + run - k * st.G), Y(st.short)))
    # riser numbers
    for k in range(st.n1):
        v.text(str(k + 1), X(fl + k * st.G + st.G / 2) if k < st.n1 - 1 else X(fl + run + 150), Y(wf * 0.22), 1.6)
    for k in range(st.n2):
        v.text(str(st.n1 + k + 1), X(fl + run - k * st.G - st.G / 2), Y(wf + GAP + wf * 0.78), 1.6)
    # the line of travel with the arrow
    ym1, ym2 = wf / 2, wf + GAP + wf / 2
    xa = fl + run + land / 2
    v.pline([(X(fl + 120), Y(ym1)), (X(xa), Y(ym1)), (X(xa), Y(ym2)), (X(x2_end - 150), Y(ym2))], "S-DETL-LABEL")
    v.pline([(X(x2_end - 150 + 260), Y(ym2 + 90)), (X(x2_end - 150), Y(ym2)), (X(x2_end - 150 + 260), Y(ym2 - 90))],
            "S-DETL-LABEL")
    v.circle((X(fl + 120), Y(ym1)), 45, "S-DETL-LABEL")
    v.text("UP", X(fl + run * 0.35), Y(ym1) + 110, 2.2, TextEntityAlignment.BOTTOM_CENTER)
    # beams under: the landing beam across the far end, the floor beams at the foot of flight 1 and the head of flight 2
    for x0_ in (total - bw,):
        v.rect(X(x0_), Y(0), X(x0_ + bw), Y(st.short), "S-DETL-CONC-HIDN")
    v.rect(X(fl - bw), Y(0), X(fl), Y(wf), "S-DETL-CONC-HIDN")
    v.rect(X(x2_end - bw), Y(wf + GAP), X(x2_end), Y(st.short), "S-DETL-CONC-HIDN")
    v.text("LANDING BEAM", X(total - bw / 2) + 60, Y(st.short / 2), 1.8, TextEntityAlignment.MIDDLE_CENTER, rot=90)
    upper = st.lower_level + st.H / 1000.0
    half = st.lower_level + st.n1 * st.R / 1000.0
    v.text(f"HALF LANDING {half:+.3f}", X(fl + run + land * 0.78 - bw / 2), Y(st.short / 2), 2.0,
           TextEntityAlignment.MIDDLE_CENTER, rot=90)
    if fl > 400:
        v.text(f"FLOOR {st.lower_level:+.3f} / {upper:+.3f}", X(fl / 2), Y(st.short / 2), 1.8,
               TextEntityAlignment.MIDDLE_CENTER, rot=90)
    # dimensions
    v.dim((X(0), Y(0)), (X(fl), Y(0)), -400) if fl > 1 else None
    v.dim((X(fl), Y(0)), (X(fl + run), Y(0)), -400, text=f"{st.n1 - 1} GOINGS @ {st.G:.0f} = {run:.0f}")
    v.dim((X(fl + run), Y(0)), (X(total), Y(0)), -400)
    v.dim((X(0), Y(0)), (X(total), Y(0)), -800)
    v.dim((X(total), Y(0)), (X(total), Y(wf)), 400, vertical=True)
    v.dim((X(total), Y(wf)), (X(total), Y(wf + GAP)), 400, vertical=True)
    v.dim((X(total), Y(wf + GAP)), (X(total), Y(st.short)), 400, vertical=True)
    # section marks along each flight
    for label, y in (("A", ym1 - wf * 0.25), ("B", ym2 + wf * 0.25)):
        v.line((X(-500), Y(y)), (X(-150), Y(y)), "S-DETL-SECT")
        v.line((X(total + 150), Y(y)), (X(total + 500), Y(y)), "S-DETL-SECT")
        for xe in (-500, total + 500):
            v.text(label, X(xe) + (-180 if xe < 0 else 180), Y(y), 3.0)
    where = "; ".join(f"{z[2]} ({z[0].lower()})" for z in st.zones)
    v.title(f"STAIR {st.name} ({len(st.zones)} NO.): PLAN", f"SCALE 1:50   AT GRIDS {where}", Wl)


def _stepped(G, R, x0, y0, n):
    """The top profile of a flight: n risers from (x0, y0)."""
    pts = [(x0, y0)]
    for k in range(n):
        x = x0 + k * G
        pts.append((x, y0 + (k + 1) * R))
        if k < n - 1:
            pts.append((x + G, y0 + (k + 1) * R))
    return pts


def _dots(v, a, b, spacing, off):
    """Distribution bars in section: dots at `spacing` along the segment a-b, `off` to its left."""
    L = math.hypot(b[0] - a[0], b[1] - a[1])
    if L <= 0:
        return 0
    ux, uy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
    nx, ny = -uy, ux
    n = int(L // spacing)
    for i in range(n + 1):
        t = min(50 + i * spacing, L)
        v.circle((a[0] + ux * t + nx * off, a[1] + uy * t + ny * off), 6)
    return n + 1


def _levels(v, x, y, text, right=True):
    v.pline([(x - 60, y + 100), (x, y), (x + 60, y + 100), (x - 60, y + 100)], "S-DETL-LABEL")
    v.text(text, x + (80 if right else -80), y + 60, 2.0,
           TextEntityAlignment.BOTTOM_LEFT if right else TextEntityAlignment.BOTTOM_RIGHT)


def _section_flight1(dwg, st: Stair, reg, basis) -> None:
    """Section A–A: from the floor beam at the foot up to the half landing and the landing beam."""
    c = basis.cover_slab
    w, t = st.waist, st.waist
    th = st.theta
    tn, cs = math.tan(th), math.cos(th)
    bw, bd = BEAM
    Hl = st.n1 * st.R
    run, x_end = st.run, st.run + st.landing - bw
    Wl = x_end + bw + 2400.0
    Hh = Hl + bd + 1800.0
    v = dwg.place(Wl, Hh, 25)
    ox, oy = 1300.0, bd + 700.0
    P = lambda x, y: (ox + x, oy + y)     # noqa: E731
    # concrete
    x_k = (Hl - t + w / cs) / tn
    top = _stepped(st.G, st.R, 0.0, 0.0, st.n1)
    outline = top + [(x_end, Hl), (x_end, Hl - t), (x_k, Hl - t), (0.0, -w / cs)]
    v.pline([P(*q) for q in outline], closed=True)
    v.rect(*P(-bw, -bd), *P(0, 0))
    v.rect(*P(x_end, Hl - bd), *P(x_end + bw, Hl))
    v.pline([P(-bw - 700, 0), P(-bw, 0)])
    v.pline([P(-bw - 700, -150), P(-bw, -150)])
    xe = -bw - 700
    v.pline([P(xe, 60), P(xe, -55), P(xe + 40, -75), P(xe - 40, -95), P(xe, -115), P(xe, -210)])
    # main bottom bars (01): up the soffit, past the re-entrant kink to the top of the landing, then along the top
    dm = st.main[0]
    la = anchorage(dm, basis.fcu)
    off = (w - c - dm / 2) / cs
    x_s = -bw + c
    y_s = x_s * tn - off
    x_t = (Hl - c - dm / 2 + off) / tn
    x_c = (Hl - t + off) / tn
    beyond = (x_t - x_c) / cs
    rest = max(la - beyond, 12 * dm)
    A1 = (x_t - x_s) / cs
    count = int((st.wf - 2 * c) // st.main[1]) + 1
    n_st = len(st.zones)
    b1 = reg.add(f"{st.name} flight 1", dm, "99", {"A": up25(A1), "B": up25(rest)}, n_st, count)
    v.pline([P(x_s, y_s), P(x_t, Hl - c - dm / 2), P(x_t + rest, Hl - c - dm / 2)], "S-DETL-REIN")
    # landing bottom bars (02): past the kink into the flight's top layer, then down it a full anchorage
    y_lb = Hl - t + c + dm / 2
    top_off = (c + dm / 2) / cs
    x_i = (y_lb + top_off) / tn
    A2 = (x_end + bw - c) - x_i
    b2 = reg.add(f"{st.name} flight 1", dm, "99", {"A": up25(A2), "B": up25(la)}, n_st, count)
    x_j = x_i - la * cs
    v.pline([P(x_end + bw - c, y_lb), P(x_i, y_lb), P(x_j, x_j * tn - top_off)], "S-DETL-REIN")
    # top bars at the foot (03): down into the floor beam, along its top, then up the flight 0.15L
    dt, sp_t = st.top[0], st.top[1]
    x_f = (-(c + dt / 2) + (c + dt / 2) / cs) / tn
    up = 0.15 * st.L / cs
    leg = max(12 * dt, 150)
    b3 = reg.add(f"{st.name} flight 1", dt, "99", {"A": up25(leg), "B": up25(x_f - x_s), "C": up25(up)}, n_st,
                 int((st.wf - 2 * c) // sp_t) + 1)
    y_top = -(c + dt / 2)
    x_u = x_f + up * cs
    v.pline([P(x_s, y_top - leg), P(x_s, y_top), P(x_f, y_top), P(x_u, x_u * tn - top_off)], "S-DETL-REIN")
    # top bars at the landing beam (04): L-bars turned down into the beam
    A4 = bw - c + 0.15 * st.L
    B4 = max(12 * dt, 200)
    b4 = reg.add(f"{st.name} flight 1", dt, "11", {"A": up25(A4), "B": up25(B4)}, n_st, int((st.wf - 2 * c) // sp_t) + 1)
    yt = Hl - c - dt / 2
    v.pline([P(x_end + bw - c - A4, yt), P(x_end + bw - c, yt), P(x_end + bw - c, yt - B4)], "S-DETL-REIN")
    # distribution bars (05)
    dd, sd = st.dist[0], st.dist[1]
    nb = _dots(v, P(x_s, y_s), P(x_t, Hl - c - dm / 2), sd, dm / 2 + dd / 2)
    nb += _dots(v, P(x_c, y_lb), P(x_end + bw - c, y_lb), sd, dd)
    nt = _dots(v, P(x_f, y_top), P(x_u, x_u * tn - top_off), sd, -(dt / 2 + dd / 2))
    nt += _dots(v, P(x_end + bw - c - A4, yt), P(x_end + bw - c, yt), sd, -(dt / 2 + dd / 2))
    b5 = reg.add(f"{st.name} flight 1", dd, "00", {"A": up25(st.wf - 2 * c)}, n_st, nb + nt)
    # callouts
    mid = run * 0.45
    v.leader(P(mid, mid * tn - off), P(mid + 500, mid * tn - off - 700), callout(count, b1, st.main[1], "B"))
    v.leader(P(x_end - 250, y_lb), P(x_end - 150, Hl - t - 650), callout(count, b2, st.main[1], "B"))
    v.leader(P(x_f + 0.5 * up * cs, (x_f + 0.5 * up * cs) * tn - top_off), P(x_f + 250, Hl * 0.62),
             callout(b3.n_each, b3, sp_t, "T"))
    v.leader(P(x_end + bw - c - A4 * 0.5, yt), P(x_end - 700, Hl + 600), callout(b4.n_each, b4, sp_t, "T"))
    v.leader(P(run * 0.7, run * 0.7 * tn - off + dm / 2 + dd / 2), P(run * 0.7 + 700, run * 0.7 * tn - off - 250),
             callout(nb + nt, b5, sd, "DIST"))
    # dimensions and levels
    v.dim(P(0, Hl), P(run, Hl), 350 + (Hl - Hl), text=f"{st.n1 - 1} G @ {st.G:.0f} = {run:.0f}")
    v.dim(P(run, Hl), P(x_end + bw, Hl), 350)
    v.dim(P(-bw, -bd), P(x_end + bw, -bd), -350, text=f"L = {st.L:.0f}")
    v.dim(P(-bw - 350, 0), P(-bw - 350, Hl), -150, vertical=True, text=f"{st.n1} R @ {st.R:.1f} = {Hl:.0f}")
    xw = run * 0.25
    v.leader(P(xw, xw * tn - w / cs / 2), P(xw + 250, xw * tn - w / cs - 380), f"WAIST {w}")
    _levels(v, *P(-bw - 350, 0), f"{st.lower_level:+.3f}", right=False)
    _levels(v, *P(x_end + bw + 150, Hl), f"{st.lower_level + Hl / 1000:+.3f} HALF LANDING")
    v.text("FLOOR BEAM", *P(-bw / 2, -bd - 120), 1.8, TextEntityAlignment.TOP_CENTER)
    v.text("LANDING BEAM", *P(x_end + bw / 2, Hl - bd - 120), 1.8, TextEntityAlignment.TOP_CENTER)
    v.title(f"STAIR {st.name}: SECTION A-A (FLIGHT 1)", "SCALE 1:25", Wl)


def _section_flight2(dwg, st: Stair, reg, basis) -> None:
    """Section B–B: from the landing beam across the half landing and up the flight to the floor beam."""
    c = basis.cover_slab
    w, t = st.waist, st.waist
    th = st.theta
    tn, cs = math.tan(th), math.cos(th)
    bw, bd = BEAM
    land = st.landing - bw
    Hf = st.n2 * st.R
    x_h = land + (st.n2 - 1) * st.G
    Wl = x_h + bw + 700 + 2400.0
    Hh = Hf + bd + 1800.0
    v = dwg.place(Wl, Hh, 25)
    ox, oy = 1300.0, 700.0 + t
    P = lambda x, y: (ox + x, oy + y)     # noqa: E731
    x_c = land + (w / cs - t) / tn
    y_s = (st.n2 - 1) * st.R - w / cs
    top = _stepped(st.G, st.R, land, 0.0, st.n2)
    outline = [(0.0, 0.0)] + top + [(x_h, y_s), (x_c, -t), (0.0, -t)]
    v.pline([P(*q) for q in outline], closed=True)
    v.rect(*P(-bw, -bd), *P(0, 0))
    v.rect(*P(x_h, Hf - bd), *P(x_h + bw, Hf))
    v.pline([P(x_h + bw, Hf), P(x_h + bw + 700, Hf)])
    v.pline([P(x_h + bw, Hf - 150), P(x_h + bw + 700, Hf - 150)])
    xe = x_h + bw + 700
    v.pline([P(xe, Hf + 60), P(xe, Hf - 55), P(xe + 40, Hf - 75), P(xe - 40, Hf - 95), P(xe, Hf - 115), P(xe, Hf - 210)])
    # main bottom bars (01): along the landing soffit and up the flight soffit (the kink is not re-entrant)
    dm = st.main[0]
    off = (w - c - dm / 2) / cs
    y_b = -t + c + dm / 2
    x_s = -bw + c
    x_k = land + (y_b + off) / tn
    x_e = x_h + bw - c
    y_e = (x_e - land) * tn - off
    count = int((st.wf - 2 * c) // st.main[1]) + 1
    n_st = len(st.zones)
    b1 = reg.add(f"{st.name} flight 2", dm, "99", {"A": up25(x_k - x_s), "B": up25((x_e - x_k) / cs)}, n_st, count)
    v.pline([P(x_s, y_b), P(x_k, y_b), P(x_e, y_e)], "S-DETL-REIN")
    # top bars at the landing beam (02): L-bars into the beam
    dt, sp_t = st.top[0], st.top[1]
    A2 = bw - c + 0.15 * st.L
    B2 = max(12 * dt, 200)
    n_top = int((st.wf - 2 * c) // sp_t) + 1
    b2 = reg.add(f"{st.name} flight 2", dt, "11", {"A": up25(A2), "B": up25(B2)}, n_st, n_top)
    yt = -c - dt / 2
    v.pline([P(x_s, yt - B2), P(x_s, yt), P(x_s + A2, yt)], "S-DETL-REIN")
    # top bars at the floor beam (03): down the flight 0.15L, bent to run into the floor slab
    la = anchorage(dt, basis.fcu)
    top_off = (c + dt / 2) / cs
    y_fl = Hf - c - dt / 2
    x_m = land + (y_fl + top_off) / tn
    down = 0.15 * st.L / cs
    x_d = x_m - down * cs
    x_far = x_h + bw + la
    b3 = reg.add(f"{st.name} flight 2", dt, "99", {"A": up25(down), "B": up25(x_far - x_m)}, n_st, n_top)
    v.pline([P(x_d, (x_d - land) * tn - top_off), P(x_m, y_fl), P(x_far, y_fl)], "S-DETL-REIN")
    # distribution bars (04)
    dd, sd = st.dist[0], st.dist[1]
    nb = _dots(v, P(x_s, y_b), P(x_k, y_b), sd, dd)
    nb += _dots(v, P(x_k, y_b), P(x_e, y_e), sd, dm / 2 + dd / 2)
    nt = _dots(v, P(x_s, yt), P(x_s + A2, yt), sd, -(dt / 2 + dd / 2))
    nt += _dots(v, P(x_d, (x_d - land) * tn - top_off), P(x_m, y_fl), sd, -(dt / 2 + dd / 2))
    b4 = reg.add(f"{st.name} flight 2", dd, "00", {"A": up25(st.wf - 2 * c)}, n_st, nb + nt)
    # callouts
    xm = land + (st.n2 - 1) * st.G * 0.45
    v.leader(P(xm, (xm - land) * tn - off), P(xm + 500, (xm - land) * tn - off - 800), callout(count, b1, st.main[1], "B"))
    v.leader(P(x_s + A2 * 0.6, yt), P(x_s + A2 * 0.6 + 200, Hf * 0.45), callout(n_top, b2, sp_t, "T"))
    xq = x_m - down * cs * 0.5
    v.leader(P(xq, (xq - land) * tn - top_off), P(xq - 900, Hf + 400), callout(n_top, b3, sp_t, "T"))
    v.leader(P(land * 0.5, y_b + dd), P(land * 0.62, -t - 380), callout(nb + nt, b4, sd, "DIST"))
    # dimensions and levels
    v.dim(P(land, 0), P(x_h, 0), -t - 300 - bd + t, text=f"{st.n2 - 1} G @ {st.G:.0f} = {x_h - land:.0f}")
    v.dim(P(-bw, -bd), P(land, -bd), 0 - 350 + 0)
    v.dim(P(x_h + bw + 350, 0), P(x_h + bw + 350, Hf), 150, vertical=True, text=f"{st.n2} R @ {st.R:.1f} = {Hf:.0f}")
    half = st.lower_level + st.n1 * st.R / 1000.0
    _levels(v, *P(-bw - 300, 0), f"{half:+.3f} HALF LANDING", right=False)
    _levels(v, *P(x_h + bw + 700, Hf), f"{st.lower_level + st.H / 1000:+.3f}")
    v.text("LANDING BEAM", *P(-bw / 2, -bd - 120), 1.8, TextEntityAlignment.TOP_CENTER)
    v.text("FLOOR BEAM", *P(x_h + bw / 2, Hf - bd - 120), 1.8, TextEntityAlignment.TOP_CENTER)
    v.title(f"STAIR {st.name}: SECTION B-B (FLIGHT 2)", "SCALE 1:25", Wl)


def _summary(dwg, st: Stair) -> None:
    lines = [f"STAIR {st.name}: DESIGN SUMMARY"]
    lines += [
        f"Storey height {st.H:.0f} mm; {st.n} risers {st.R:.1f} mm; going {st.G:.0f} mm; pitch {st.pitch:.1f}°",
        f"Flights {st.wf:.0f} mm wide; half landing {st.landing:.0f} mm; span L = {st.L:.0f} mm",
        f"Loads: flight gk {st.loads['gk_flight']:.2f}, landing gk {st.loads['gk_landing']:.2f}, qk {st.loads['qk']:.1f} kN/m²",
        f"M = {st.M:.1f} kNm/m, V = {st.V:.1f} kN/m; waist {st.waist} mm",
        f"Main Y{st.main[0]} at {st.main[1]}; top Y{st.top[0]} at {st.top[1]}; distribution Y{st.dist[0]} at {st.dist[1]}",
        f"Deflection L/d {st.deflection[0]:.1f} (allowed {st.deflection[1]:.1f}); shear v {st.shear[0]:.2f} (vc {st.shear[1]:.2f})",
        "RESULT: " + ("PASSES" if st.ok else "DOES NOT PASS - SEE NOTES"),
    ]
    s = dwg.scale
    W, H = 150 * s, (len(lines) * 5 + 6) * s
    v = dwg.place(W, H, dwg.scale)
    y = H - 4 * s
    for i, line in enumerate(lines):
        v.text(line, 0, y, 3.0 if i == 0 else 2.2, TextEntityAlignment.MIDDLE_LEFT)
        y -= 5 * s
    v.rect(-2 * s, 0, W, H, "S-DETL-TTLB-THIN")
