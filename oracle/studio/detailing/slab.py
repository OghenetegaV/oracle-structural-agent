"""Oracle Studio — Slab Design and Details

Purpose:
    Designs every suspended slab panel of the GA to BS 8110-1 (Table 3.14 for two-way restrained panels, the
    Table 3.12 coefficients for one-way panels), and draws the slab details: a bottom and a top reinforcement
    plan for each level, the typical support details, the panel schedule and the bar bending schedule. The
    rules are those of the slab-detailing skill (oracle/studio/skills/slab-detailing/SKILL.md).

Role in Oracle:
    One of Studio's five detail drawings. The panels come from the GA analysis (oracle.studio.ga); the beam
    widths from the BS 8110 beam design (oracle.studio.design).

Dependencies:
    oracle.studio.detailing.rules, sheet, bbs; oracle.studio.bs8110; ezdxf (through sheet).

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

from ..bs8110 import _interp, area, edge_coefficients, flexure, panel_case, vc_table38
from .. import loads as loads_mod
from ..ga import seg_key
from .bbs import write_csv
from .rules import MAX_BAR, Register, detailing_code, lap, lapped_lengths, up25
from .sheet import A1, PAPER, Drawing, general_notes
from .style import COLOUR, SIZE, UNIT_WEIGHT

DIAS = (10, 12)                         # the office's slab bars
SPACINGS = (200, 175, 150, 125)         # and their spacings, widest first
MAX_SPACING = float(max(SPACINGS))
MAX_MESH = 1000.0 * math.pi * 12 ** 2 / 4 / 125      # Y12 at 125, the most a slab mat gives (mm²/m)
MAX_THICKNESS = 300
SIDES = ("S", "N", "W", "E")
OPPOSITE = {"S": "N", "N": "S", "W": "E", "E": "W"}

# BS 8110-1 Table 3.14: bending moment coefficients for rectangular panels supported on four sides with
# provision for torsion at corners. ly/lx = 1.0, 1.1, 1.2, 1.3, 1.4, 1.5, 1.75, 2.0. βsy does not vary.
TABLE_314 = {
    1: {"sx_neg": (.031, .037, .042, .046, .050, .053, .059, .063), "sx_pos": (.024, .028, .032, .035, .037, .040, .044, .048),
        "sy_neg": .032, "sy_pos": .024},
    2: {"sx_neg": (.039, .044, .048, .052, .055, .058, .063, .067), "sx_pos": (.029, .033, .036, .039, .041, .043, .047, .050),
        "sy_neg": .037, "sy_pos": .028},
    3: {"sx_neg": (.039, .049, .056, .062, .068, .073, .082, .089), "sx_pos": (.030, .036, .042, .047, .051, .055, .062, .067),
        "sy_neg": .037, "sy_pos": .028},
    4: {"sx_neg": (.047, .056, .063, .069, .074, .078, .087, .093), "sx_pos": (.036, .042, .047, .051, .055, .059, .065, .070),
        "sy_neg": .045, "sy_pos": .034},
    5: {"sx_neg": (.046, .050, .054, .057, .060, .062, .067, .070), "sx_pos": (.034, .038, .040, .043, .045, .047, .050, .053),
        "sy_neg": None, "sy_pos": .034},
    6: {"sx_neg": None, "sx_pos": (.034, .046, .056, .065, .072, .078, .091, .100), "sy_neg": .045, "sy_pos": .034},
    7: {"sx_neg": (.057, .065, .071, .076, .081, .084, .092, .098), "sx_pos": (.043, .048, .053, .057, .060, .063, .069, .074),
        "sy_neg": None, "sy_pos": .044},
    8: {"sx_neg": None, "sx_pos": (.042, .054, .063, .071, .078, .084, .096, .105), "sy_neg": .058, "sy_pos": .044},
    9: {"sx_neg": None, "sx_pos": (.055, .065, .074, .081, .087, .092, .103, .111), "sy_neg": None, "sy_pos": .056},
}


@dataclass
class Panel:
    id: str
    level: str
    cells: list
    x0: float
    x1: float
    y0: float
    y1: float
    h_ga: int
    roof: bool = False
    edges: dict = field(default_factory=dict)       # side -> "continuous" | "discontinuous" | "free"
    bw: dict = field(default_factory=dict)          # side -> width of the beam under that edge (0 where none)
    # the design
    h: int = 0
    n: float = 0.0
    case: int = 0
    one_way: bool = False
    moments: dict = field(default_factory=dict)     # "sx_pos", "sx_neg", "sy_pos", "sy_neg" (kNm/m)
    bottom: dict = field(default_factory=dict)      # "x" / "y" -> (dia, spacing, As_req, layer)
    top: dict = field(default_factory=dict)         # side -> As_req over that edge, per metre (continuous edges)
    deflection: tuple = (0.0, 0.0)                  # (actual span/d, allowed)
    shear: tuple = (0.0, 0.0)                       # (v, vc) N/mm²
    ok: bool = True
    use: str = "default"                            # what the floor is used for (oracle.studio.loads)
    qk: float = 0.0                                 # its imposed load, kN/m² (BS 6399-1 Table 1)
    plate: Optional[dict] = None                    # STAAD's plate moments (design.slab_moments), when analysed
    uneven: str = ""                                # why the Table 3.14 / 3.12 coefficients do not apply, if so
    method: str = "coefficients"                    # "coefficients" or "plates"
    notes: list = field(default_factory=list)
    calc: list = field(default_factory=list)

    @property
    def w(self) -> float:
        return self.x1 - self.x0

    @property
    def d_y(self) -> float:
        return self.y1 - self.y0

    @property
    def lx(self) -> float:
        return min(self.w, self.d_y)

    @property
    def ly(self) -> float:
        return max(self.w, self.d_y)

    @property
    def short(self) -> str:
        """The direction the short-span bars run: "x" when the panel is narrower in x."""
        return "x" if self.w <= self.d_y else "y"

    def long_edges(self) -> tuple:
        """The edges of length ly: across them the short-span bars run."""
        return ("W", "E") if self.short == "x" else ("S", "N")

    def short_edges(self) -> tuple:
        return ("S", "N") if self.short == "x" else ("W", "E")


# --- panels from the GA -------------------------------------------------------------------------------------------

def _beam_widths(project, level_result: Optional[dict]) -> dict:
    """seg key -> beam width, for every grid segment under a designed beam."""
    g = project.grid
    out: dict = {}
    for bm in (level_result or {}).get("beams", []):
        a, b = g.parse(bm["from"]), g.parse(bm["to"])
        if a is None or b is None:
            continue
        width = float(bm["section"][0])
        if a[0] == b[0]:
            for j in range(min(a[1], b[1]), max(a[1], b[1])):
                out[seg_key(g, (a[0], j), (a[0], j + 1))] = width
        else:
            for i in range(min(a[0], b[0]), max(a[0], b[0])):
                out[seg_key(g, (i, a[1]), (i + 1, a[1]))] = width
    return out


def level_panels(project, k: int, analysis: Optional[list] = None, level_result: Optional[dict] = None) -> list:
    """The slab panels of framing level k, with every edge classified and the beam width under it."""
    g = project.grid
    analysis = analysis if analysis is not None else project.analysis()
    lv = project.levels[k].ga
    res = analysis[k]
    cells_all = {tuple(c) for s in res["slabs"] for c in s["bays"]}
    widths = _beam_widths(project, level_result)
    plates = {x["id"]: x.get("plate") for x in (level_result or {}).get("slabs", []) if x.get("plate")}
    beams = set(lv.beams)
    panels = []
    for s in res["slabs"]:
        cells = [tuple(c) for c in s["bays"]]
        i0, i1 = min(c[0] for c in cells), max(c[0] for c in cells)
        j0, j1 = min(c[1] for c in cells), max(c[1] for c in cells)
        p = Panel(s["id"], lv.name, cells, g.v[i0].pos, g.v[i1 + 1].pos, g.h[j0].pos, g.h[j1 + 1].pos,
                  int(s.get("thickness") or 150), roof=lv.is_roof or s.get("use") == "roof")
        p.use = s.get("use") or ("roof" if p.roof else "default")
        p.plate = plates.get(s["id"])
        runs = {"S": [((i, j0), (i + 1, j0), (i, j0 - 1)) for i in range(i0, i1 + 1)],
                "N": [((i, j1 + 1), (i + 1, j1 + 1), (i, j1 + 1)) for i in range(i0, i1 + 1)],
                "W": [((i0, j), (i0, j + 1), (i0 - 1, j)) for j in range(j0, j1 + 1)],
                "E": [((i1 + 1, j), (i1 + 1, j + 1), (i1 + 1, j)) for j in range(j0, j1 + 1)]}
        for side, segs in runs.items():
            across = [c for _, _, c in segs if c in cells_all]
            keys = [seg_key(g, a, b) for a, b, _ in segs]
            if across:
                p.edges[side] = "continuous"
            elif all(key in beams for key in keys):
                p.edges[side] = "discontinuous"
            else:
                p.edges[side] = "free"
            p.bw[side] = max((widths.get(key, 225.0 if key in beams else 0.0) for key in keys), default=0.0)
        panels.append(p)
    return panels


# --- design ----------------------------------------------------------------------------------------------------------

def _loads(p: Panel, h: float, basis) -> tuple:
    self_wt = basis.concrete_density * h / 1000.0
    qk = p.qk or loads_mod.qk(p.use, basis)
    if p.roof:
        gk, qk = self_wt + basis.finishes, max(qk, 0.75)
    else:
        gk = self_wt + basis.finishes + basis.partitions
    return gk, qk, 1.4 * gk + 1.6 * qk


def choose_mesh(as_req: float, d: float, h: float) -> tuple:
    """(dia, spacing, As provided per m) for a required area per metre (at least 0.13% bh): Y10 or Y12 at 200,
    175, 150 or 125 mm, Y10 before Y12 and the widest spacing that is enough. Where even Y12 at 125 is short, it
    is returned and the caller makes the slab thicker."""
    need = max(as_req, 0.0013 * 1000.0 * h)
    for dia in DIAS:
        for s in SPACINGS:
            if s > 3.0 * d:
                continue
            prov = 1000.0 * area(dia) / s
            if prov + 1e-6 >= need:
                return dia, s, prov
    return DIAS[-1], SPACINGS[-1], MAX_MESH


def _as(M: float, d: float, basis) -> tuple:
    """Area per metre for M kNm/m; (As, K)."""
    if M <= 0:
        return 0.0, 0.0
    f = flexure(M, 1000.0, d, basis.fcu, basis.fy)
    return f["As"], f["K"]


def design_panel(p: Panel, basis) -> Panel:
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
        p.calc.append(f"h = {h} mm; gk = {gk:.2f}, qk = {qk:.2f} kN/m²; n = 1.4gk + 1.6qk = {n:.2f} kN/m²")
        if p.one_way:
            p.case = 0
            nc = sum(long_cont)
            coef = {0: (0.125, 0.0), 1: (0.086, 0.086), 2: (0.063, 0.063)}[nc]
            p.moments = {"sx_pos": coef[0] * n * lx_m ** 2, "sx_neg": coef[1] * n * lx_m ** 2, "sy_pos": 0.0, "sy_neg": 0.0}
            p.calc.append(f"One-way (ly/lx = {ratio:.2f} > 2), {nc} continuous long edge(s): "
                          f"M = {coef[0]:.3f}·n·lx² = {p.moments['sx_pos']:.1f} kNm/m at midspan (Table 3.12)")
        else:
            p.case = panel_case(long_cont, short_cont)
            t = TABLE_314[p.case]
            b = {k: (_interp(v, ratio) if isinstance(v, tuple) else (v or 0.0)) for k, v in t.items()}
            p.moments = {k: b[k] * n * lx_m ** 2 for k in b}
            p.calc.append(f"Two-way, case {p.case} (Table 3.14), ly/lx = {ratio:.2f}: βsx = {b['sx_pos']:.3f} / "
                          f"{b['sx_neg']:.3f} (mid / support), βsy = {b['sy_pos']:.3f} / {b['sy_neg']:.3f}")
        # where the coefficients' conditions fail, the plate moments of STAAD's pattern-loaded analysis govern;
        # they were found at the GA thickness, so they are scaled with the load for a thicker slab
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
            as1, k1 = _as(p.moments["sx_pos"], d1, basis)
            mesh1 = choose_mesh(as1, d1, h)
            if mesh1[0] == dia1:
                break
            dia1 = mesh1[0]
        d2 = h - c - mesh1[0] - 10 / 2
        as2, k2 = _as(p.moments["sy_pos"], d2, basis)
        mesh2 = choose_mesh(as2, d2, h)
        sx, sy = p.short, ("y" if p.short == "x" else "x")
        p.bottom = {sx: (mesh1[0], mesh1[1], as1, "B1"), sy: (mesh2[0], mesh2[1], as2, "B2")}
        p.calc.append(f"B1 (short span): d = {d1:.0f}, M = {p.moments['sx_pos']:.1f} kNm/m, As,req = {as1:.0f} mm²/m "
                      f"-> Y{mesh1[0]} at {mesh1[1]} ({mesh1[2]:.0f} mm²/m)")
        p.calc.append(f"B2 (long span): d = {d2:.0f}, M = {p.moments['sy_pos']:.1f} kNm/m, As,req = {as2:.0f} mm²/m "
                      f"-> Y{mesh2[0]} at {mesh2[1]} ({mesh2[2]:.0f} mm²/m)")
        # top over each continuous edge (the panel's own need; the edge takes the larger of its two panels)
        p.top = {}
        worst_k = max(k1, k2)
        for side in SIDES:
            if p.edges[side] != "continuous":
                continue
            across_long = side in p.long_edges()
            M = plate_top[side] if plate_top else p.moments["sx_neg"] if across_long else p.moments["sy_neg"]
            d = h - c - 10 / 2 - (0 if across_long else 10)
            As, k = _as(M, d, basis)
            worst_k = max(worst_k, k)
            p.top[side] = As
        # deflection on the short span; where it fails, more bottom steel (a lower service stress) is tried
        # before a thicker slab, as that is the cheaper cure
        simply = (p.one_way and not any(long_cont)) or (not p.one_way and p.case == 9)
        basic = 20.0 if simply else 26.0
        m_bd2 = p.moments["sx_pos"] * 1e6 / (1000.0 * d1 * d1)
        actual = p.lx / d1

        def allowed_for(as_prov):
            fs_ = 2.0 / 3.0 * basis.fy * max(as1, 1.0) / as_prov
            return fs_, basic * min(2.0, 0.55 + (477.0 - fs_) / (120.0 * (0.9 + m_bd2)))
        fs, allowed = allowed_for(mesh1[2])
        if actual > allowed:
            cap = 1.5 * max(as1, 0.0013 * 1000.0 * h)       # beyond this a thicker slab is the cheaper cure
            for dia, sp in sorted(((dd, ss) for dd in DIAS for ss in SPACINGS),
                                  key=lambda t: 1000.0 * area(t[0]) / t[1]):
                prov = 1000.0 * area(dia) / sp
                if prov <= mesh1[2] or prov > cap or sp > min(3.0 * d1, MAX_SPACING):
                    continue
                fs_, al = allowed_for(prov)
                if actual <= al:
                    mesh1 = (dia, sp, prov)
                    fs, allowed = fs_, al
                    p.bottom[sx] = (dia, sp, as1, "B1")
                    p.calc.append(f"B1 increased to Y{dia} at {sp} ({prov:.0f} mm²/m) to lower the service stress for deflection")
                    break
        mf = allowed / basic
        p.deflection = (round(actual, 1), round(allowed, 1))
        p.calc.append(f"Deflection: basic {basic:g}, fs = {fs:.0f} N/mm², M/bd² = {m_bd2:.2f}, factor {mf:.2f}; "
                      f"lx/d = {actual:.1f} against {allowed:.1f}")
        # shear
        if p.one_way:
            beta = 0.6 if any(long_cont) else 0.5
        else:
            co = edge_coefficients(p.lx, p.ly, long_cont, short_cont)
            beta = max(list(co["long"]) + list(co["short"]))
        V = beta * n * lx_m
        v = V * 1e3 / (1000.0 * d1)
        vc = vc_table38(mesh1[2], 1000.0, d1, basis.fcu)
        p.shear = (round(v, 2), round(vc, 2))
        p.calc.append(f"Shear: V = {beta:.2f}·n·lx = {V:.1f} kN/m, v = {v:.2f} against vc = {vc:.2f} N/mm²")
        # every mat must be one the office uses: nothing heavier than Y12 at 125
        short = [n_ for n_, a_ in (("B1", as1), ("B2", as2)) + tuple((f"top {sd}", a_) for sd, a_ in p.top.items())
                 if max(a_, 0.0013 * 1000.0 * h) > MAX_MESH + 1e-6]
        if short:
            p.calc.append(f"{', '.join(short)} need more than Y12 at 125 ({MAX_MESH:.0f} mm²/m): thicker slab")
        passes = actual <= allowed and worst_k <= 0.156 and v <= vc and not short
        if passes or h >= MAX_THICKNESS:
            break
        h += 25
    p.ok = passes
    if h > p.h_ga and passes:
        p.notes.append(f"Slab {p.id} ({p.level}) needs {h} mm; the GA shows {p.h_ga} mm. Detailed at {h} mm: update the GA.")
    if not passes:
        p.notes.append(f"Slab {p.id} ({p.level}) does not pass at {MAX_THICKNESS} mm: add a beam across it to shorten the span.")
    for side in SIDES:
        if p.edges[side] == "free" and not any(n.startswith(f"Free edge {side}") for n in p.notes):
            p.notes.insert(0, f"Free edge {side} of slab {p.id} ({p.level}) has no beam under it: the bottom bars are bent "
                              "up and returned along the top (the cantilever return); check it, or add the beam in the GA.")
    return p


UNEVEN_RATIO = 2.0            # neighbouring imposed loads further apart than this break Table 3.14's assumption


def design_slabs(project, results: Optional[dict] = None, basis=None, analysis: Optional[list] = None) -> list:
    """[(level index, [Panel, ...]), ...] for every level with slabs, designed. Each panel carries its own use's
    imposed load; where a neighbour's is more than twice as heavy (or light), the coefficients' assumption of
    similar neighbouring loads fails and the panel is designed from STAAD's plates."""
    analysis = analysis if analysis is not None else project.analysis()
    out = []
    for k in range(len(project.levels)):
        lvr = results["levels"][k] if results and k < len(results.get("levels", [])) else None
        panels = level_panels(project, k, analysis, lvr)
        for p in panels:
            p.qk = loads_mod.qk(p.use, basis)
        for a, _side, b, _lo, _hi in shared_edges(panels):
            if max(a.qk, b.qk) > UNEVEN_RATIO * min(a.qk, b.qk):
                for x, y in ((a, b), (b, a)):
                    x.uneven = x.uneven or (f"its neighbour {y.id} carries {y.qk:g} kN/m² against its {x.qk:g}")
        from ..codes import code_of
        if code_of(basis) == "ec2":
            from ..ec2_slab import design_panel as design_ec2
            panels = [design_ec2(p, basis) for p in panels]
        elif code_of(basis) == "aci318":
            from ..aci_slab import design_panel as design_aci
            panels = [design_aci(p, basis) for p in panels]
        else:
            panels = [design_panel(p, basis) for p in panels]
        if panels:
            out.append((k, panels))
    return out


# --- shared edges -------------------------------------------------------------------------------------------------------

def _span_of(p: Panel, side: str) -> tuple:
    return (p.x0, p.x1) if side in ("S", "N") else (p.y0, p.y1)


def _line_of(p: Panel, side: str) -> float:
    return {"S": p.y0, "N": p.y1, "W": p.x0, "E": p.x1}[side]


def shared_edges(panels: list) -> list:
    """[(P, side, Q, a, b)]: panel P's `side` meets panel Q along a..b (each pair once)."""
    out = []
    for i, p in enumerate(panels):
        for side in ("N", "E"):
            for q in panels:
                if q is p or abs(_line_of(q, OPPOSITE[side]) - _line_of(p, side)) > 1.0:
                    continue
                a0, a1 = _span_of(p, side)
                b0, b1 = _span_of(q, OPPOSITE[side])
                a, b = max(a0, b0), min(a1, b1)
                if b - a > 1.0:
                    out.append((p, side, q, a, b))
    return out


def _uncovered(p: Panel, side: str, shared: list) -> list:
    """The parts of an edge with no panel across it."""
    lo, hi = _span_of(p, side)
    cuts = sorted((a, b) for (pp, s, q, a, b) in shared if (pp is p and s == side) or (q is p and OPPOSITE[s] == side))
    out, at = [], lo
    for a, b in cuts:
        if a - at > 1.0:
            out.append((at, a))
        at = max(at, b)
    if hi - at > 1.0:
        out.append((at, hi))
    return out


# --- the drawing ---------------------------------------------------------------------------------------------------------

def detail_slabs(project, results: dict, basis, out_dir, designed: Optional[list] = None, number: str = "S-401") -> dict:
    """The slab drawing in the office's house style (oracle.studio.detailing.style, from its sample slab drawing):
    one plan per floor with the bottom bars (red) and top bars (green) together, each set of bars drawn once with
    its span line, arrow ticks, dot, count and label; sections A-A and B-B; and the QUANTITY TABLE bar bending
    schedule."""
    analysis = project.analysis()
    designed = designed if designed is not None else design_slabs(project, results, basis, analysis)
    floor = project.levels[designed[0][0]].ga.name if len(designed) == 1 else ""
    dwg = Drawing(f"{floor} slab reinforcement detail".strip().capitalize(), project.sheet.source.stem, number, info=getattr(project, "info", None),
                  scale=100, notes=general_notes(basis, [
                      ("Slabs designed to ACI 318-19 (SI): two-way panels from the STAAD plate analysis under pattern "
                       "loading (cl 8.2.1), one-way panels by the approximate moments of cl 6.5, with each panel's imposed "
                       "load from its use (BS 6399-1 Table 1, to be confirmed against ASCE 7)."
                       if _aci_basis(basis) else
                       ("Slabs designed to Eurocode 2 (EN 1992-1-1, UK NA) with the moment coefficients UK practice uses "
                        "(two-way and one-way, as BS 8110 Tables 3.14 and 3.12), with each "
                        if _ec2_basis(basis) else
                        "Slabs designed to BS 8110-1 Table 3.14 (two-way restrained panels) and Table 3.12 (one-way), with each ") +
                       "panel's imposed load from its use (BS 6399-1 Table 1). Where neighbouring loads differ by more than 2:1, "
                       "or Qk > 1.25Gk, the panel is designed from the STAAD plate analysis under pattern loading."),
                      "Red: bottom bars (B1 outer, B2 inner). Green: top bars (T1 outer, T2 inner).",
                      "Each set of bars is drawn once. Its span line shows the width the bars are spread over (arrows at the "
                      "first and last bar, the first 50 mm from the beam face) and leads to its label: number, size, mark, "
                      "spacing, layer. The figure in brackets is the number of bars.",
                      "Top bars over continuous supports extend 0.3 lx beyond the beam face both sides.",
                      "At edge beams the bottom bars run to the far face of the beam, turn up and return along the top 0.1 lx "
                      "beyond the beam face.",
                      "Bar marks run in order clockwise round the plan from the top left.",
                      f"Slab thickness {_typical_h(designed)} mm unless noted.",
                      "Top bars to be supported on chairs at 1.0 m centres. Bottom cover 20 mm on spacers at 1.0 m centres.",
                  ]))
    reg = Register()
    notes: list = []
    g = project.grid
    xs, ys = [a.pos for a in g.v], [a.pos for a in g.h]
    ext = (min(xs), max(xs), min(ys), max(ys))
    try:
        from .column import column_types
        ctypes = column_types(project, results)
    except Exception:                                   # noqa: BLE001 - the marks are a nicety
        ctypes = {}
    # the whole sheet at one scale: the largest that fits the plan with its label bands
    band = _band_mm()
    x0a, y0a, x1a, y1a = dwg._area
    sc = 250
    for cand in (100, 125, 150, 200, 250):          # the largest scale at which the plan, its bands and titles fit
        w = (ext[1] - ext[0] + 2 * band * cand) * dwg.scale / cand
        h = (ext[3] - ext[2] + 2 * band * cand + (14 + TITLE_ROOM) * cand) * dwg.scale / cand
        if w <= x1a - x0a and h <= y1a - y0a:
            sc = cand
            break
    dwg.scale_text = f"1:{sc} (SECTIONS 1:50) AT A1"
    level_sets = []
    rebar: list = []
    for k, panels in designed:
        lvr = results["levels"][k] if k < len(results.get("levels", [])) else {"beams": []}
        name = project.levels[k].ga.name
        shared = shared_edges(panels)
        main = "x" if sum(p.short == "x" for p in panels) >= len(panels) / 2 else "y"
        for p in panels:
            notes.extend(p.notes)
        sets = bar_sets(panels, shared, main, basis)
        edge = _slab_edge(ext, lvr)
        cuts = _cuts(project, panels) if not level_sets else []
        half = max((bm["section"][0] for bm in lvr.get("beams", [])), default=225) / 2
        clear = half + 2.0 * sc                              # a span line and its label keep off an axis and its beam
        axes = {"x": [(a_.pos, clear) for a_ in g.v], "y": [(a_.pos, clear) for a_ in g.h]}
        place_labels(sets, edge, sc, 4.0 * sc, axes=axes, reserved=_cut_reserve(cuts, edge, sc))
        register_in_order(sets, reg, edge)
        from .rebar3d import slab_sets
        rebar += slab_sets(k, float(lvr.get("elevation") or 0.0) * 1000.0, sets, panels, number, basis.cover_slab,
                           basis.fcu, lap)
        v = _plan(dwg, project, analysis[k], lvr, panels, sets, ext, sc, name, ctypes, basis,
                  sheet_title="SLAB REINFORCEMENT DETAIL" if not level_sets else None)
        _cut_marks(v, cuts, edge, ext, sc)
        level_sets.append((k, name, panels, sets, lvr))
    quantity_table(dwg, reg, "SLAB REINFORCEMENT BAR BENDING SCHEDULE")     # beside the plan, as the office sets it out
    dwg.break_row()
    for k, name, panels, sets, lvr in level_sets[:1]:
        for cut in _cuts(project, panels):
            _section(dwg, project, lvr, panels, sets, cut, basis)
    _formulae(dwg, basis)
    dwg.break_row()
    for k, name, panels, sets, lvr in level_sets:
        _schedule(dwg, name, panels)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{number} {floor + ' ' if floor else ''}Slab details.dxf"
    dwg.finish(path)
    csv = write_csv(reg, out_dir / f"{number} {floor + ' ' if floor else ''}Slab bar schedule.csv")
    return {"dxf": path, "csv": csv, "sheets": len(dwg.sheets), "bars": len(reg.bars), "mass": reg.total_mass(),
            "notes": notes, "scale": sc, "rebar": rebar,
            "panels": [{"level": project.levels[k].ga.name, "id": p.id, "h": p.h, "ok": p.ok} for k, ps in designed for p in ps]}


FORMULAE = [
    "T1 / T2 TOP BARS OVER A CONTINUOUS SUPPORT:  L = bw + 2 x 0.3 lx",
    "    bw = width of the beam;  lx = the shorter span of the larger of the two panels (BS 8110 Fig. 3.25).",
    "    Spread along the support from 50 mm past the beam's face.",
    "RETURN (BOTTOM BARS AT AN EDGE BEAM):  A = to the far face of the beam less cover;",
    "    B (up) = h - 2c - dia, not less than 12 dia;  C (back along the top) = bw - 2c + 0.1 L",
    "    h = slab thickness;  c = cover;  L = the span the bar runs along.",
    "CANTILEVER RETURN (BOTTOM BARS AT A FREE EDGE):  A = to the free edge less cover;",
    "    B (up) = h - 2c - dia, not less than 12 dia;  C (back along the top) = k - c, then past the",
    "    support into the span behind by the greatest of 1.5k, 0.3 l and 45 dia (IStructE Detailing Manual).",
    "    k = the cantilever (free edge to support);  l = the span behind it.",
    "DISTRIBUTION UNDER THE TOP BARS AND ALONG THE RETURNS:  Y10 at 200, over the top bars' length.",
]


def _formulae(dwg, basis) -> None:
    """How the top bars, returns and cantilever returns are worked out, written on the drawing."""
    s = dwg.scale
    h = 2.0
    W = 175 * s
    H = (len(FORMULAE) + 2.5) * h * 1.8 * s
    v = dwg.place(W, H, dwg.scale, gap=10.0)
    v.text("REINFORCEMENT LENGTHS (FORMULAE USED):", 0, H - 2.2 * h * s, 2.6, TextEntityAlignment.BOTTOM_LEFT, "CALLOUT TEXT",
           style="Romans")
    y = H - 4.6 * h * s
    for line in FORMULAE:
        v.text(line, 0, y, h, TextEntityAlignment.BOTTOM_LEFT, "CALLOUT TEXT", style="Romans")
        y -= h * 1.8 * s


def _ec2_basis(basis) -> bool:
    from ..codes import code_of
    return code_of(basis) == "ec2"


def _aci_basis(basis) -> bool:
    from ..codes import code_of
    return code_of(basis) == "aci318"


def _typical_h(designed) -> int:
    hs = [p.h for _, ps in designed for p in ps]
    return max(set(hs), key=hs.count) if hs else 150


# --- the bar sets --------------------------------------------------------------------------------------------------------

@dataclass
class BarSet:
    """One set of identical bars spread at a spacing: drawn once on the plan."""
    face: str                   # "B" bottom or "T" top
    dir: str                    # "x" or "y": the way the bars run
    layer: str                  # "B1", "B2", "T1", "T2" or "T1&T2" (a corner mat, both ways)
    dia: int
    s: int
    count: int
    bar: object                 # rules.Bar (its mark)
    a: float                    # the bar's ends along `dir`, world mm
    b: float
    at: float                   # where the one bar is drawn, across `dir`
    lo: float                   # the width the bars are spread over, across `dir`
    hi: float
    legs: tuple = ()            # ((end "a" | "b", leg, return), ...): ends bent up (bottom bars) and returned along
                                # the top, drawn flat on the plan
    panel: str = ""
    laps: tuple = ()            # ((start, end), ...) of each lap where a bar longer than stock is made of lengths
    reg: dict = field(default_factory=dict)   # what goes in the bar schedule, registered once the marks are ordered
    zone: str = ""              # the edge band its label sits in ("N", "E", "S", "W") and where along it
    pos: float = 0.0
    group: list = field(default_factory=list)  # the sets sharing this one's span line (itself included)
    lead: bool = True           # the member of its group that draws the span line out to the label

    @property
    def total(self) -> int:
        """Bars named by the label: the sum of every set on the shared span line."""
        return sum(m.count for m in self.group) if self.group else self.count

    @property
    def label(self) -> str:
        return f"{self.total}Y{self.dia}-{self.bar.mark}-{self.s}-({self.layer})"

    def key(self) -> tuple:
        """Sets with the same key are the same bar (one mark) and may share a span line."""
        r = self.reg
        return (self.face, self.dir, self.layer, self.dia, self.s, r.get("shape"), tuple(sorted(r.get("dims", {}).items())))


STOCK = float(MAX_BAR)      # the office's longest bar (11.5 m); longer runs are made of lapped lengths


def stock_lengths(length: float, dia: float, fcu: float, start: float = 0.0) -> tuple:
    """(pieces, length of each, laps) for a run of bar: one piece up to 11.5 m, else equal pieces lapped a full
    tension lap (Table 3.27) at each joint. `laps` gives each lap's extent along the run from `start`."""
    if length <= STOCK:
        return 1, up25(length), ()
    lp = lap(dia, fcu)
    n = math.ceil((length - lp) / (STOCK - lp))
    piece = up25((length + (n - 1) * lp) / n)
    laps, at = [], start
    for _ in range(n - 1):
        at += piece
        laps.append((at - lp, at))
        at -= lp
    return n, piece, tuple(laps)


def merge_runs(sets: list) -> list:
    """Neighbouring sets of the same bars along the same line (top bars over one beam line, L-bars along one edge
    beam) become one set: one bar, one span line, one label, as a detailer draws them. The run takes the longest
    bar of its members, and the count is recounted over the whole run."""
    def key(st):
        return (st.face, st.dir, st.layer, st.dia, st.s, round((st.a + st.b) / 2))
    groups: dict = {}
    for st in sets:
        groups.setdefault(key(st), []).append(st)
    out = []
    for members in groups.values():
        members.sort(key=lambda st: st.lo)
        cur = None
        for st in members:
            if cur is not None and st.lo - cur.hi <= st.s + 700:
                cur.a, cur.b = min(cur.a, st.a), max(cur.b, st.b)
                cur.hi = max(cur.hi, st.hi)
                cur.panel = f"{cur.panel.split('–')[0]}–{st.panel}"
                if (st.b - st.a) > (cur.b - cur.a) * 0.999:
                    cur.at = st.at
                continue
            if cur is not None:
                out.append(cur)
            cur = BarSet(st.face, st.dir, st.layer, st.dia, st.s, st.count, None, st.a, st.b, st.at, st.lo, st.hi,
                         legs=st.legs, panel=st.panel)
        out.append(cur)
    for st in out:
        st.count = int(round((st.hi - st.lo) / st.s)) + 1
        st.hi = st.lo + (st.count - 1) * st.s
        if len(st.panel) > 40:
            st.panel = st.panel[:40]
    return out


def bar_sets(panels, shared, main, basis) -> list:
    """Every set of bars in a floor's slab: the bottom mats, and the top bars over continuous edges. At an edge beam
    the bottom bars are bent up and returned along the top (the office's detail), which also gives the top steel
    there. Nothing is registered yet: the marks are given in order round the drawing (register_in_order)."""
    c = basis.cover_slab
    out = []
    for p in panels:
        member = f"{p.level} slab bottom"              # identical bars in any panel are one mark
        for direction in ("x", "y"):
            dia, s_, _, layer = p.bottom[direction]
            if direction == "x":
                lo_side, hi_side, lo, hi = "W", "E", p.x0, p.x1
                r_lo, r_hi = p.y0 + p.bw["S"] / 2 + 50, p.y1 - p.bw["N"] / 2 - 50
                at = p.y0 + (0.38 if layer == "B1" else 0.62) * p.d_y
            else:
                lo_side, hi_side, lo, hi = "S", "N", p.y0, p.y1
                r_lo, r_hi = p.x0 + p.bw["W"] / 2 + 50, p.x1 - p.bw["E"] / 2 - 50
                at = p.x0 + (0.38 if layer == "B1" else 0.62) * p.w
            span = hi - lo

            def end(side, at_, sign):
                kind = p.edges[side]
                if kind == "continuous":
                    return at_ - sign * 12 * dia, None
                leg = up25(max(p.h - 2 * c - dia, 12 * dia))
                if kind == "discontinuous":             # to the far face of the edge beam, up, and back along the top
                    bw = p.bw[side] or 225.0
                    return at_ - sign * (bw / 2 - c), (leg, return_length(bw, span, c))
                # a free edge: to the edge less cover, up, and back along the top over the support into the span
                # behind it (the cantilever return, IStructE Detailing Manual: 1.5k or 0.3l, at least 45 dia)
                return at_ + sign * c, (leg, cantilever_return(dia, span, _back_span(p, panels, side), c))
            (a, bend_a), (b, bend_b) = end(lo_side, lo, 1), end(hi_side, hi, -1)
            count = int(max(r_hi - r_lo, 0) // s_) + 1
            legs = tuple(x for x in (("a",) + bend_a if bend_a else None, ("b",) + bend_b if bend_b else None) if x)
            pieces, piece, laps = stock_lengths(b - a, dia, basis.fcu, a)
            if legs:
                # bent ends: each length is its own bar (the first keeps the bend at a, the last the one at b)
                extra = sum(leg + ret for _e, leg, ret in legs)
                runs = lapped_lengths(a, b, dia, basis.fcu, extra=extra)
                for n_run, (ra, rb) in enumerate(runs):
                    mine = tuple(l_ for l_ in legs if (l_[0] == "a" and n_run == 0) or (l_[0] == "b" and n_run == len(runs) - 1))
                    if mine:
                        dims = {"A": up25(rb - ra)}
                        for n_, (_e, leg, ret) in enumerate(mine):
                            dims.update({("B", "D")[n_]: leg, ("C", "E")[n_]: ret})
                        reg = {"member": member, "shape": "99", "dims": dims, "n_each": count, "note": "B"}
                    else:
                        reg = {"member": member, "shape": "00", "dims": {"A": up25(rb - ra)}, "n_each": count, "note": "B"}
                    shift = (n_run % 2) * 2.5 * dia               # alternate lengths drawn a little apart at the laps
                    out.append(BarSet("B", direction, layer, dia, s_, count, None, ra, rb, at + shift, r_lo,
                                      r_lo + (count - 1) * s_, legs=mine, panel=p.id, reg=reg))
                continue
            reg = {"member": member, "shape": "00", "dims": {"A": piece}, "n_each": count * pieces, "note": "B"}
            out.append(BarSet("B", direction, layer, dia, s_, count, None, a, b, at, r_lo, r_lo + (count - 1) * s_,
                              legs=legs, panel=p.id, laps=laps, reg=reg))
    # continuous edges: one set per shared edge, for the larger need of the two panels
    top_runs: list = []
    for p, side, q, a, b in shared:
        direction = "x" if side in ("W", "E") else "y"
        layer = "T1" if direction == main else "T2"
        h = min(p.h, q.h)
        need = max(p.top.get(side, 0.0), q.top.get(OPPOSITE[side], 0.0))
        d = h - c - 10 / 2 - (0 if layer == "T1" else 10)
        dia, s_, _ = choose_mesh(need, d, h)
        bw = max(p.bw[side], q.bw[OPPOSITE[side]], 0.0)
        ext = 0.3 * max(p.lx, q.lx)
        length = up25(bw + 2 * ext)
        line = _line_of(p, side)
        lo, hi = a + 50 + bw / 2, b - 50 - bw / 2
        count = int(max(hi - lo, 0) // s_) + 1
        top_runs.append(BarSet("T", direction, layer, dia, s_, count, None, line - length / 2, line + length / 2,
                               a + 0.3 * (b - a), lo, lo + (count - 1) * s_, panel=f"{p.id}/{q.id}"))
    level_name = panels[0].level if panels else ""
    tops = merge_runs(top_runs)
    for st in tops:
        pieces, piece, laps = stock_lengths(st.b - st.a, st.dia, basis.fcu, st.a)
        st.laps = laps
        st.reg = {"member": f"{level_name} slab top", "shape": "00", "dims": {"A": piece},
                  "n_each": st.count * pieces, "note": "T"}
        out.append(st)
    out += distribution_sets(tops, [st for st in out if st.face == "B" and st.legs], panels, main, basis)
    return out


def return_length(bw: float, span: float, c: float) -> int:
    """The return of a bottom bar at an edge beam, back along the top: C = bw - 2c + 0.1 L (L the span the bar
    runs along)."""
    return up25(bw - 2 * c + 0.1 * span)


def cantilever_return(dia: float, k: float, back: float, c: float) -> int:
    """The return at a free edge (no beam under it), back along the top: from the free edge (less cover) over the
    cantilever, k, to the support, and on into the span behind it by the greater of 1.5k and 0.3l (l that span),
    and not less than 45 diameters (IStructE Manual for the detailing of reinforced concrete, cantilever slabs)."""
    return up25(k - c + max(1.5 * k, 0.3 * back, 45 * dia))


def _back_span(p, panels, side: str) -> float:
    """The span (along the bar) of the panel behind a cantilever panel: the one across its edge opposite the free
    edge `side`, overlapping it; 0 when there is none (the cantilever's support is an edge beam)."""
    tol = 1.0
    opp = {"W": "E", "E": "W", "S": "N", "N": "S"}[side]
    for q in panels:
        if q is p:
            continue
        if opp == "E" and abs(q.x0 - p.x1) < tol and q.y0 < p.y1 - tol and q.y1 > p.y0 + tol:
            return q.x1 - q.x0
        if opp == "W" and abs(q.x1 - p.x0) < tol and q.y0 < p.y1 - tol and q.y1 > p.y0 + tol:
            return q.x1 - q.x0
        if opp == "N" and abs(q.y0 - p.y1) < tol and q.x0 < p.x1 - tol and q.x1 > p.x0 + tol:
            return q.y1 - q.y0
        if opp == "S" and abs(q.y1 - p.y0) < tol and q.x0 < p.x1 - tol and q.x1 > p.x0 + tol:
            return q.y1 - q.y0
    return 0.0


DIST = (10, 200)            # distribution bars under the top bars and along the returns: the office's Y10 at 200


def distribution_sets(tops: list, returns: list, panels: list, main: str, basis) -> list:
    """The top distribution bars, as the office details them: under each run of top bars over a support, and
    along each return at an edge, bars parallel to the support tie the top bars, spread over the top bars' length.
    They lie in the other top layer (T2 under T1 bars, T1 over T2 bars)."""
    c = basis.cover_slab
    dia, s_ = DIST
    out = []
    level = panels[0].level if panels else ""

    def add(direction, a, b, lo, hi, at, panel):
        if hi - lo < s_ / 2 or b - a < 300:
            return
        count = int((hi - lo) // s_) + 1
        layer = "T1" if direction == main else "T2"
        pieces, piece, laps = stock_lengths(b - a, dia, basis.fcu, a)
        st = BarSet("T", direction, layer, dia, s_, count, None, a, b, at, lo, lo + (count - 1) * s_, panel=panel,
                    laps=laps, reg={"member": f"{level} slab top distribution", "shape": "00", "dims": {"A": piece},
                                    "n_each": count * pieces, "note": "T"})
        out.append(st)
    for st in tops:                                       # across the top bars over a support
        other = "y" if st.dir == "x" else "x"
        add(other, st.lo - 50 + c, st.hi + 50 - c, st.a + 75, st.b - 75, st.a + 0.2 * (st.b - st.a), st.panel)
    for st in returns:                                    # along each return at an edge
        other = "y" if st.dir == "x" else "x"
        for end, _leg, ret in st.legs:
            edge = st.a if end == "a" else st.b
            lo, hi = (edge + 75, edge + ret - 75) if end == "a" else (edge - ret + 75, edge - 75)
            add(other, st.lo - 50 + c, st.hi + 50 - c, lo, hi, (lo + hi) / 2, st.panel)
    return out


def register_in_order(sets: list, reg, edge) -> None:
    """Give the marks in order round the drawing, clockwise from the top left: along the top band left to right,
    down the right band, along the bottom band right to left, and up the left band. So BM 1, 2, 3 ... sit next to
    one another round the plan, and the schedule reads in the same order."""
    px0, px1, py0, py1 = edge
    W, H = px1 - px0, py1 - py0

    def t(st):
        return {"N": st.pos - px0, "E": W + (py1 - st.pos), "S": W + H + (px1 - st.pos), "W": 2 * W + H + (st.pos - py0)}[st.zone]
    for st in sorted(sets, key=t):
        r = st.reg
        st.bar = reg.add(r["member"], st.dia, r["shape"], r["dims"], 1, r["n_each"], note=r["note"])


# --- the plan --------------------------------------------------------------------------------------------------------------

def _slab_edge(ext, lvr) -> tuple:
    """The slab's outer edge: the grid's extents plus the beams' half widths."""
    x0, x1, y0, y1 = ext
    half = max((bm["section"][0] for bm in lvr.get("beams", [])), default=225) / 2
    return x0 - half, x1 + half, y0 - half, y1 + half


def group_sets(sets: list, k: float) -> list:
    """Sets of the same bar (one mark) whose bars one span line can cross together share that line, as the office
    draws them: the line runs through each set's spread (each keeps its own arrows, dot and count) and the label
    gives the sum. Two sets share a line only where their bars overlap along their length and their spreads do not."""
    groups: list = []
    by_key: dict = {}
    for st in sets:
        by_key.setdefault(st.key(), []).append(st)
    for members in by_key.values():
        members.sort(key=lambda m: m.lo)
        open_: list = []                               # [interval lo, interval hi, [sets]]
        for st in members:
            m_ = 0.06 * (st.b - st.a)
            lo, hi = st.a + m_, st.b - m_
            for gr in open_:
                ia, ib = max(gr[0], lo), min(gr[1], hi)
                if ib - ia >= 3 * k and all(st.lo > o.hi + st.s or st.hi < o.lo - st.s for o in gr[2]):
                    gr[0], gr[1] = ia, ib
                    gr[2].append(st)
                    break
            else:
                open_.append([lo, hi, [st]])
        groups.extend(open_)
    for ia, ib, members in groups:
        for st in members:
            st.group = members
            st.lead = st is members[0]
    return groups


def place_labels(sets, edge, k, gap, axes=None, reserved=None) -> None:
    """Where each shared span line runs and which edge band its label goes to. A line may run anywhere along the
    bars it crosses; it keeps clear of the grid axes and the beams on them (`axes`: {"x": [(pos, clearance)], "y":
    [...]}, the axes a line along y or along x must not run on), and of the other labels and the section marks
    (`reserved`: {band: [pos]}) in its band. The nearer band first, else the opposite one (the span line then
    crosses the plan, as the office does)."""
    px0, px1, py0, py1 = edge
    used = {"N": [], "S": [], "E": [], "W": []}
    for z, ps in (reserved or {}).items():
        used[z].extend(ps)
    axes = axes or {"x": [], "y": []}
    min_gap = (SIZE["bar_label"] + 0.6) * k
    groups = group_sets(sets, k)
    for ia, ib, members in sorted(groups, key=lambda g_: (g_[2][0].face, g_[2][0].dir, -(g_[1] - g_[0]))):
        st0 = members[0]
        lo_all, hi_all = min(m.lo for m in members), max(m.hi for m in members)
        if st0.dir == "x":                                  # bars along x: a vertical span line at x = pos
            near = "N" if (py1 - hi_all) <= (lo_all - py0) else "S"
            zones = (near, "S" if near == "N" else "N")
            blocked = axes.get("x", [])
        else:
            near = "E" if (px1 - hi_all) <= (lo_all - px0) else "W"
            zones = (near, "W" if near == "E" else "E")
            blocked = axes.get("y", [])
        span = max(ib - ia, 1.0)
        step = max(span / 48.0, 40.0)
        cands = sorted((ia + n * step for n in range(int(span / step) + 1)), key=lambda q: abs(q - (ia + ib) / 2))
        free = [q for q in cands if all(abs(q - a_) >= cl for a_, cl in blocked)]
        if not free:                                       # nowhere is fully clear: as far from the axes as it gets
            far = max(cands, key=lambda q: min((abs(q - a_) - cl for a_, cl in blocked), default=0.0))
            free = [far]
        cands = free
        pos, zone, best = None, zones[0], (-1.0, cands[0], zones[0])
        for z in zones:
            for q in cands:
                clear = min((abs(q - u) for u in used[z]), default=1e9)
                if clear >= min_gap:
                    pos, zone = q, z
                    break
                if clear > best[0]:
                    best = (clear, q, z)
            if pos is not None:
                break
        if pos is None:
            _, pos, zone = best
        used[zone].append(pos)
        for st in members:
            st.zone, st.pos = zone, pos


def _band_mm() -> float:
    """Printed depth of the band round the plan: label gap + labels + dimensions + grid bubbles."""
    return 4.0 + 26.0 + 5.0 + 8.0 + 2 * SIZE["grid_bubble_r"] + 2.0


def _sheet_title(dwg, text: str) -> None:
    s = dwg.scale
    v = dwg.place(A1[0] * 0.6 * s, SIZE["sheet_title"] * 1.6 * s, dwg.scale)
    v.text(text, 0, SIZE["sheet_title"] * 0.4 * s, SIZE["sheet_title"], TextEntityAlignment.BOTTOM_LEFT, "G-ANNO-TEXT",
           style="Arial_B", colour=COLOUR["title"])


def _text_len(text: str, h_mm: float, width: float = 0.8) -> float:
    """Printed length of a label, mm (isocp-like proportions)."""
    return len(text) * h_mm * 0.72 * width + h_mm * 0.3


TITLE_ROOM = 30.0                   # printed mm above the first plan for the sheet title


def _plan(dwg, project, level_analysis, lvr, panels, sets, ext, sc, name, ctypes, basis, sheet_title=None):
    g = project.grid
    x0, x1, y0, y1 = ext
    k = sc                                            # local mm per printed mm
    band = _band_mm() * k
    W, H = x1 - x0 + 2 * band, y1 - y0 + 2 * band
    top_room = TITLE_ROOM * k if sheet_title else 0.0
    title_w = len(sheet_title) * SIZE["sheet_title"] * 0.86 * k if sheet_title else 0.0
    below = 16 * k                                    # the plan title and its scale
    v = dwg.place(max(W, title_w), H + below + top_room, sc)
    v.oy += below * v.f
    if sheet_title:
        v.text(sheet_title, 0, H + top_room - SIZE["sheet_title"] * k, SIZE["sheet_title"], TextEntityAlignment.BOTTOM_LEFT,
               "G-ANNO-TEXT", style="Arial_B", colour=COLOUR["title"])
    X = lambda x: x - x0 + band                       # noqa: E731
    Y = lambda y: y - y0 + band                       # noqa: E731
    px0, px1, py0, py1 = _slab_edge(ext, lvr)
    gap = 4.0 * k
    lab_depth = 26.0 * k
    dim_off = gap + lab_depth + 5.0 * k               # from the slab edge to the grid dimension line
    bub = dim_off + 8.0 * k                           # to the bubble centres
    r = SIZE["grid_bubble_r"] * k
    # grid: lines, bubbles at both ends, bay dimensions top and bottom, left and right
    for a in g.v:
        v.line((X(a.pos), Y(py0 - bub + r)), (X(a.pos), Y(py1 + bub - r)), "Axis Line(Dir 1)")
        for yy in (py1 + bub, py0 - bub):
            v.circle((X(a.pos), Y(yy)), r, "S-GRID-IDEN", fill=False)
            v.text(a.label, X(a.pos), Y(yy), SIZE["grid_text"], TextEntityAlignment.MIDDLE_CENTER, "S-GRID-IDEN",
                   style="Arial_1", colour=1)
    for a in g.h:
        v.line((X(px0 - bub + r), Y(a.pos)), (X(px1 + bub - r), Y(a.pos)), "Axis Line(Dir 1)")
        for xx in (px0 - bub, px1 + bub):
            v.circle((X(xx), Y(a.pos)), r, "S-GRID-IDEN", fill=False)
            v.text(a.label, X(xx), Y(a.pos), SIZE["grid_text"], TextEntityAlignment.MIDDLE_CENTER, "S-GRID-IDEN",
                   style="Arial_1", colour=1)
    for ax, bx in zip(g.v, g.v[1:]):
        for yy, off in ((py1, dim_off), (py0, -dim_off)):
            v.dim((X(ax.pos), Y(yy)), (X(bx.pos), Y(yy)), off, house=True, layer="CALLOUT TEXT")
    for ay, by in zip(g.h, g.h[1:]):
        for xx, off in ((px1, dim_off), (px0, -dim_off)):
            v.dim((X(xx), Y(ay.pos)), (X(xx), Y(by.pos)), off, vertical=True, house=True, layer="CALLOUT TEXT")
    # beams below: dashed edges; columns: solid green with their type
    for bm in lvr.get("beams", []):
        a, b = g.parse(bm["from"]), g.parse(bm["to"])
        if a is None or b is None:
            continue
        hw = bm["section"][0] / 2
        pa, pb = (g.v[a[0]].pos, g.h[a[1]].pos), (g.v[b[0]].pos, g.h[b[1]].pos)
        for s_ in (-hw, hw):
            if a[0] == b[0]:
                v.line((X(pa[0] + s_), Y(pa[1])), (X(pb[0] + s_), Y(pb[1])), "Beam Line")
            else:
                v.line((X(pa[0]), Y(pa[1] + s_)), (X(pb[0]), Y(pb[1] + s_)), "Beam Line")
    for col in level_analysis.get("columns", []):
        n = g.parse(col["ref"])
        if n is None:
            continue
        cb, ch = col.get("section") or (225, 225)
        dx, dy = col.get("offset") or (0, 0)
        cx, cy = X(g.v[n[0]].pos + dx), Y(g.h[n[1]].pos + dy)
        pts = [(cx - cb / 2, cy - ch / 2), (cx + cb / 2, cy - ch / 2), (cx + cb / 2, cy + ch / 2), (cx - cb / 2, cy + ch / 2)]
        v.pline(pts, "Columns", closed=True)
        hatch = v.d.msp.add_hatch(color=3, dxfattribs={"layer": "Columns"})
        hatch.paths.add_polyline_path([v.p(*q) for q in pts], is_closed=True)
        mark = ctypes.get(col["ref"])
        if mark:
            v.text(mark, cx + cb / 2 + 0.6 * k, cy + ch / 2 + 0.6 * k, SIZE["column_mark"], TextEntityAlignment.BOTTOM_LEFT,
                   "Columns", style="Times New Roman", colour=7)
    # slab: free edges and panels thicker or thinner than typical
    typical = max({p.h for p in panels}, key=[p.h for p in panels].count)
    for p in panels:
        for side in SIDES:
            if p.edges[side] == "free":
                pts = {"S": ((p.x0, p.y0), (p.x1, p.y0)), "N": ((p.x0, p.y1), (p.x1, p.y1)),
                       "W": ((p.x0, p.y0), (p.x0, p.y1)), "E": ((p.x1, p.y0), (p.x1, p.y1))}[side]
                v.line((X(pts[0][0]), Y(pts[0][1])), (X(pts[1][0]), Y(pts[1][1])), "SLAB OUTLINE")
        if p.h != typical:
            v.text(f"{p.h} THK", X(p.x0 + 0.84 * p.w), Y(p.y0 + 0.88 * p.d_y), SIZE["bar_count"], TextEntityAlignment.MIDDLE_CENTER,
                   "RBarLabel_BOT", style="RBarLabel_BOT", width=0.8)
    _draw_sets(v, sets, (px0, px1, py0, py1), X, Y, k, gap)
    v.text(f"{name.upper()} SLAB DETAIL", W / 2, -6 * k, SIZE["plan_title"], TextEntityAlignment.MIDDLE_CENTER, "G-ANNO-TEXT",
           style="Arial_B", colour=COLOUR["plan_title"])
    v.text(f"SCALE 1:{PAPER * sc} (A3)", W / 2, -12.5 * k, 2.5, TextEntityAlignment.MIDDLE_CENTER, "G-ANNO-TEXT", style="Arial_1")
    return v


def _draw_sets(v, sets, edge, X, Y, k, gap) -> None:
    """Each set: the bar in its colour with bent ends laid flat, the span line from the far end of the spread out
    to the label beyond the slab edge, open arrows and stops at the first and last bar, the dot where the span
    line crosses the bar, the count in brackets, and the label. Span lines are placed along their bars so that
    no two labels in a band collide."""
    px0, px1, py0, py1 = edge
    for st in sets:
        layer = "BOTTOM BAR" if st.face == "B" else "TOP BARS"
        horiz = st.dir == "x"                               # the bar runs along x; its span line is vertical
        zone, pos = st.zone, st.pos
        # the bar, with any bent ends laid flat beside it
        if horiz:
            pts = [(X(st.a), Y(st.at)), (X(st.b), Y(st.at))]
        else:
            pts = [(X(st.at), Y(st.a)), (X(st.at), Y(st.b))]
        for end, leg, ret in st.legs:                        # up at the end, then back along the top: laid flat
            q = pts[0] if end == "a" else pts[-1]
            back = ret if end == "a" else -ret
            if horiz:
                bend = [(q[0], q[1] + leg), (q[0] + back, q[1] + leg)]
            else:
                bend = [(q[0] + leg, q[1]), (q[0] + leg, q[1] + back)]
            if end == "a":
                pts[0:0] = bend[::-1]
            else:
                pts.extend(bend)
        v.pline(pts, layer)
        for la, lb in st.laps:                              # where lengths lap: the second length drawn alongside
            off = 1.0 * k
            if horiz:
                v.line((X(la), Y(st.at) + off), (X(lb), Y(st.at) + off), layer)
            else:
                v.line((X(st.at) + off, Y(la)), (X(st.at) + off, Y(lb)), layer)
        # the span line, out to the label: drawn once for the sets sharing it, from the farthest spread
        text = st.label
        tl = _text_len(text, SIZE["bar_label"]) * k
        tick, arm = SIZE["tick_stop"] * k, SIZE["tick_arm"] * k
        grp = st.group or [st]
        if horiz:
            far = min(m.lo for m in grp) if zone == "N" else max(m.hi for m in grp)
            out_edge = py1 + gap if zone == "N" else py0 - gap
            out_end = out_edge + tl if zone == "N" else out_edge - tl
            if st.lead:
                v.line((X(pos), Y(far)), (X(pos), Y(out_end)), "RBarSpanLines")
            for yy, sgn in ((st.lo, 1), (st.hi, -1)):
                v.line((X(pos) - tick / 2, Y(yy)), (X(pos) + tick / 2, Y(yy)), "RBarSpanLines")
                for dxs in (-1, 1):
                    v.line((X(pos), Y(yy)), (X(pos) + dxs * arm * 0.34, Y(yy) + sgn * arm * 0.94), "RBarSpanLines")
            _dot(v, (X(pos), Y(st.at)), k)
            v.text(f"({st.count})", X(pos) - 0.5 * k, Y((st.lo + st.hi) / 2), SIZE["bar_count"], TextEntityAlignment.BOTTOM_CENTER,
                   "RBarLabel_BOT", rot=90, style="RBarLabel_BOT", width=0.8)
            if st.lead:
                v.text(text, X(pos) - 0.3 * k, Y(out_edge), SIZE["bar_label"],
                       TextEntityAlignment.BOTTOM_LEFT if zone == "N" else TextEntityAlignment.BOTTOM_RIGHT,
                       "RBarLabel_BOT", rot=90, style="RBarLabel_BOT", width=0.8)
        else:
            far = min(m.lo for m in grp) if zone == "E" else max(m.hi for m in grp)
            out_edge = px1 + gap if zone == "E" else px0 - gap
            out_end = out_edge + tl if zone == "E" else out_edge - tl
            if st.lead:
                v.line((X(far), Y(pos)), (X(out_end), Y(pos)), "RBarSpanLines")
            for xx, sgn in ((st.lo, 1), (st.hi, -1)):
                v.line((X(xx), Y(pos) - tick / 2), (X(xx), Y(pos) + tick / 2), "RBarSpanLines")
                for dys in (-1, 1):
                    v.line((X(xx), Y(pos)), (X(xx) + sgn * arm * 0.94, Y(pos) + dys * arm * 0.34), "RBarSpanLines")
            _dot(v, (X(st.at), Y(pos)), k)
            v.text(f"({st.count})", X((st.lo + st.hi) / 2), Y(pos) + 0.5 * k, SIZE["bar_count"], TextEntityAlignment.BOTTOM_CENTER,
                   "RBarLabel_BOT", style="RBarLabel_BOT", width=0.8)
            if st.lead:
                v.text(text, X(out_edge), Y(pos) + 0.3 * k, SIZE["bar_label"],
                       TextEntityAlignment.BOTTOM_LEFT if zone == "E" else TextEntityAlignment.BOTTOM_RIGHT,
                       "RBarLabel_BOT", style="RBarLabel_BOT", width=0.8)


def _cut_ends(cut, edge, k) -> list:
    """Where the marks of a section cut go: just beyond each end of the cut's extent, [(band or "", along, across)]:
    `along` is the position along the cut, `across` the cut's line."""
    letter, along, at, s0, s1, cells = cut
    px0, px1, py0, py1 = edge
    lo_edge, hi_edge = (py0, py1) if along == "y" else (px0, px1)
    out = []
    for end, sgn in ((s0, -1), (s1, 1)):
        at_edge = abs(end - (lo_edge if sgn < 0 else hi_edge)) < 400
        band = ("S" if sgn < 0 else "N") if along == "y" else ("W" if sgn < 0 else "E")
        pos = (lo_edge if sgn < 0 else hi_edge) if at_edge else end
        out.append((band if at_edge else "", pos, sgn))
    return out


def _cut_reserve(cuts, edge, k) -> dict:
    """The label bands' positions taken by section marks, so no label lands on one."""
    out: dict = {}
    for cut in cuts:
        for band, _pos, _sgn in _cut_ends(cut, edge, k):
            if band:
                out.setdefault(band, []).append(cut[2])
    return out


def _cut_marks(v, cuts, edge, ext, k) -> None:
    """The section cuts on the plan, as the office marks them: a short thick bar on the cut line beyond each end of
    the section, with the section's letter beside it."""
    x0, _x1, y0, _y1 = ext
    band = _band_mm() * k
    X = lambda x: x - x0 + band                          # noqa: E731  (the plan's own mapping, see _plan)
    Y = lambda y: y - y0 + band                          # noqa: E731
    stub = 4.0 * k
    for cut in cuts:
        letter, along, at, s0, s1, cells = cut
        for _band, pos, sgn in _cut_ends(cut, edge, k):
            a_, b_ = pos + sgn * 0.6 * k, pos + sgn * (0.6 * k + stub)
            if along == "y":                              # a vertical cut: marks above and below
                pa, pb = (X(at), Y(a_)), (X(at), Y(b_))
                t_at = (X(at) - 1.2 * k, Y((a_ + b_) / 2))
                align, rot = TextEntityAlignment.MIDDLE_RIGHT, 0.0
            else:
                pa, pb = (X(a_), Y(at)), (X(b_), Y(at))
                t_at = (X((a_ + b_) / 2), Y(at) + 1.2 * k)
                align, rot = TextEntityAlignment.BOTTOM_CENTER, 0.0
            v.d.msp.add_lwpolyline([v.p(*pa), v.p(*pb)], dxfattribs={"layer": "text", "const_width": 0.7 * k, "color": 8})
            v.text(letter, t_at[0], t_at[1], SIZE["section_mark"], align, "text", rot=rot, style="TEXT", colour=7)


def _dot(v, at, k) -> None:
    r = SIZE["dot_r"] * k
    h = v.d.msp.add_hatch(color=7, dxfattribs={"layer": "RBar_TOP"})
    h.paths.add_edge_path().add_arc(v.p(*at), r * v.f, 0, 360)


# --- sections ------------------------------------------------------------------------------------------------------------

SECTION_SCALE = 50
SECTION_BAYS = 3


def _cuts(project, panels) -> list:
    """Section A-A across the grid lines of x (a vertical cut) and B-B across those of y, each through the middle of
    the bay column (row) with the most slab, from its lower (left) edge, up to three bays."""
    g = project.grid
    cells = {c for p in panels for c in p.cells}
    if not cells:
        return []
    out = []
    by_i: dict = {}
    by_j: dict = {}
    for i, j in cells:
        by_i.setdefault(i, []).append(j)
        by_j.setdefault(j, []).append(i)
    i = max(by_i, key=lambda n: (len(by_i[n]), -abs(n - len(g.v) / 2)))
    js = sorted(by_i[i])[:SECTION_BAYS]
    out.append(("A", "y", (g.v[i].pos + g.v[i + 1].pos) / 2, g.h[js[0]].pos, g.h[js[-1] + 1].pos, [(i, j) for j in js]))
    j = max(by_j, key=lambda n: (len(by_j[n]), -abs(n - len(g.h) / 2)))
    is_ = sorted(by_j[j])[:SECTION_BAYS]
    out.append(("B", "x", (g.h[j].pos + g.h[j + 1].pos) / 2, g.v[is_[0]].pos, g.v[is_[-1] + 1].pos, [(i, j) for i in is_]))
    return out


def _section(dwg, project, lvr, panels, sets, cut, basis) -> None:
    """A section through the slab along the cut: the slab and beams in outline, the bars running along the cut as
    lines (red bottom, green top) with a label on a leader, the bars across it as dots with their mark, the grid
    and its dimensions."""
    letter, along, at, s0, s1, cells = cut
    g = project.grid
    c = basis.cover_slab
    pan = {cc: p for p in panels for cc in p.cells}
    beams_w = {}
    for bm in lvr.get("beams", []):
        a, b = g.parse(bm["from"]), g.parse(bm["to"])
        if a is None or b is None:
            continue
        runs_along_y = a[0] == b[0]
        if along == "y" and not runs_along_y:          # beams crossing a vertical cut run along x, on h lines
            lo_, hi_ = sorted((g.v[a[0]].pos, g.v[b[0]].pos))
            if lo_ <= at <= hi_:
                beams_w[g.h[a[1]].pos] = bm["section"]
        if along == "x" and runs_along_y:
            lo_, hi_ = sorted((g.h[a[1]].pos, g.h[b[1]].pos))
            if lo_ <= at <= hi_:
                beams_w[g.v[a[0]].pos] = bm["section"]
    axes = g.h if along == "y" else g.v
    lines = [a_ for a_ in axes if s0 - 1 <= a_.pos <= s1 + 1]
    ext = 700.0
    L = s1 - s0 + 2 * ext
    k = SECTION_SCALE                                   # local mm per printed mm
    Hh = 900.0 + 22 * k
    v = dwg.place(L, Hh + 12 * k, SECTION_SCALE)
    v.oy += 12 * k * v.f
    S = lambda s: s - s0 + ext                          # noqa: E731
    top = 700.0
    # concrete
    hs = []
    for cc in cells:
        p = pan.get(cc)
        h = p.h if p else 150
        a_, b_ = (g.h[cc[1]].pos, g.h[cc[1] + 1].pos) if along == "y" else (g.v[cc[0]].pos, g.v[cc[0] + 1].pos)
        hs.append((a_, b_, h))
    v.line((S(s0) - ext * 0.8, top), (S(s1) + ext * 0.8, top), "SLAB OUTLINE")
    h0 = hs[0][2]
    v.line((S(s0) - ext * 0.8, top - h0), (S(s0), top - h0), "SLAB OUTLINE")
    v.line((S(s1), top - hs[-1][2]), (S(s1) + ext * 0.8, top - hs[-1][2]), "SLAB OUTLINE")
    for a_, b_, h in hs:
        wa = beams_w.get(a_, (0, 0))[0] / 2
        wb = beams_w.get(b_, (0, 0))[0] / 2
        v.line((S(a_ + wa), top - h), (S(b_ - wb), top - h), "SLAB OUTLINE")
    for pos, (bw, bd) in beams_w.items():
        if s0 - 1 <= pos <= s1 + 1:
            h = max(hh for a_, b_, hh in hs if a_ - 1 <= pos <= b_ + 1)
            v.pline([(S(pos - bw / 2), top - h), (S(pos - bw / 2), top - min(bd, 600)), (S(pos + bw / 2), top - min(bd, 600)),
                     (S(pos + bw / 2), top - h)], "SLAB OUTLINE")
    for xe in (S(s0) - ext * 0.8, S(s1) + ext * 0.8):
        v.pline([(xe, top + 60), (xe, top - h0 / 2 + 20), (xe + 40, top - h0 / 2), (xe - 40, top - h0 / 2 - 10),
                 (xe, top - h0 / 2 - 20), (xe, top - h0 - 60)], "SLAB OUTLINE")
    # grid
    for a_ in lines:
        v.line((S(a_.pos), top - 900), (S(a_.pos), top + 12 * k), "Axis Line(Dir 1)")
        v.circle((S(a_.pos), top + 12 * k + SIZE["grid_bubble_r"] * k), SIZE["grid_bubble_r"] * k, "S-GRID-IDEN", fill=False)
        v.text(a_.label, S(a_.pos), top + 12 * k + SIZE["grid_bubble_r"] * k, SIZE["grid_text"], TextEntityAlignment.MIDDLE_CENTER,
               "S-GRID-IDEN", style="Arial_1", colour=1)
    for a_, b_ in zip(lines, lines[1:]):
        v.dim((S(a_.pos), top), (S(b_.pos), top), 7 * k, house=True, layer="CALLOUT TEXT")
    # bars
    n_label = 0
    shelves = {True: [], False: []}                     # labels placed above (top bars) and below (bottom bars)
    marks_at: dict = {}                                 # printed mark numbers per row, so none overlap
    for st in sets:
        z = _bar_level(st, pan, cells, c, top)
        if z is None:
            continue
        layer, colour = ("REINFORCEMENT", COLOUR["bottom"]) if st.face == "B" else ("REINFORCEMENT", COLOUR["top"])
        if st.dir == along and st.lo - 1 <= at <= st.hi + 1 and st.b > s0 - ext and st.a < s1 + ext:
            a_, b_ = max(st.a, s0 - ext * 0.7), min(st.b, s1 + ext * 0.7)
            pts = [(S(a_), z), (S(b_), z)]
            for end, leg, ret in st.legs:
                if (end == "a" and st.a >= s0 - ext * 0.7) or (end == "b" and st.b <= s1 + ext * 0.7):
                    q = pts[0] if end == "a" else pts[-1]
                    back = ret if end == "a" else -ret
                    bend = [(q[0], q[1] + leg), (q[0] + back, q[1] + leg)]
                    if end == "a":
                        pts[0:0] = bend[::-1]
                    else:
                        pts.extend(bend)
            v.d.msp.add_lwpolyline([v.p(*q) for q in pts], dxfattribs={"layer": layer, "color": colour})
            mid = S((a_ + b_) / 2) + (n_label % 3 - 1) * 0.12 * (b_ - a_)
            above = st.face == "T"
            # labels on shelves, a row further out for each one that would touch another on the same side
            tl = _text_len(st.label, SIZE["section_label"], 1.0) * k
            row = 0
            while any(r_ == row and not (mid + 6 * k + tl + k < x0_ or mid + 6 * k > x1_ + k)
                      for x0_, x1_, r_ in shelves[above]):
                row += 1
            shelves[above].append((mid + 6 * k, mid + 6 * k + tl, row))
            to = (mid + 6 * k, (top + (4 + 3 * row) * k) if above else (top - 900 + (3 - 3 * row) * k))
            v.d.msp.add_line(v.p(mid, z), v.p(*to), dxfattribs={"layer": "CALLOUT TEXT"})
            v.d.msp.add_line(v.p(*to), v.p(to[0] + _text_len(st.label, SIZE["section_label"], 1.0) * k, to[1]),
                             dxfattribs={"layer": "CALLOUT TEXT"})
            v.text(st.label, to[0] + 0.5 * k, to[1] + 0.4 * k, SIZE["section_label"], TextEntityAlignment.BOTTOM_LEFT,
                   "CALLOUT TEXT", style="PDF Stylus BT", width=0.8)
            n_label += 1
        elif st.dir != along and st.a - 1 <= at <= st.b + 1:
            lo_, hi_ = max(st.lo, s0 - ext * 0.7), min(st.hi, s1 + ext * 0.7)
            if hi_ < lo_:
                continue
            first = st.lo + math.ceil(max(lo_ - st.lo, 0) / st.s) * st.s
            row = {"T1": 2.2, "T2": 4.6, "T1&T2": 4.6, "B1": -2.2, "B2": -4.6}.get(st.layer, 2.2)
            y_text = z + row * k                            # top marks above the slab, bottom marks below, a row a layer
            printed = marks_at.setdefault(round(y_text), [])
            dots = []
            pos = first
            while pos <= hi_ + 1:
                h = v.d.msp.add_hatch(color=colour, dxfattribs={"layer": layer})
                h.paths.add_edge_path().add_arc(v.p(S(pos), z), st.dia / 2 * v.f * 2.5, 0, 360)
                dots.append(pos)
                pos += st.s
            # the set's mark once in each bay it crosses (at the bar nearest the bay's middle), not at every bar
            bays = [a_.pos for a_ in lines]
            groups: dict = {}
            for q in dots:
                n_bay = sum(1 for bl in bays if bl < q)
                groups.setdefault(n_bay, []).append(q)
            for qs in groups.values():
                q = qs[len(qs) // 2]
                if all(abs(S(q) - u) >= 3.0 * k for u in printed):
                    v.text(str(int(st.bar.mark)).zfill(2), S(q), y_text, SIZE["section_mark_no"], TextEntityAlignment.MIDDLE_CENTER,
                           "Section Small Text", style="Section Small Text")
                    printed.append(S(q))
    v.text(f" SECTION {letter}-{letter}", L / 2, -6 * k, SIZE["section_title"] * 1.6, TextEntityAlignment.MIDDLE_CENTER,
           "CALLOUT TEXT", style="Rebar Label")
    v.text(f"SCALE 1:{PAPER * SECTION_SCALE} (A3)", L / 2, -11 * k, 2.2, TextEntityAlignment.MIDDLE_CENTER, "CALLOUT TEXT", style="Arial_1")


def _bar_level(st, pan, cells, c, top) -> Optional[float]:
    """Height of a set's bars in the section: bottom layers from the soffit, top layers from the top."""
    hs = [pan[cc].h for cc in cells if cc in pan]
    h = min(hs) if hs else 150
    if st.face == "B":
        return top - h + c + st.dia / 2 + (st.dia if st.layer == "B2" else 0)
    return top - c - st.dia / 2 - (st.dia if st.layer == "T2" else 0)


# --- the QUANTITY TABLE (the office's bar bending schedule) --------------------------------------------------------------

TABLE_COLS = (("BM", 8.0), ("SIZE", 8.5), ("QTY", 9.0), ("NO\nTHUS", 8.5), ("Length (mm)", 16.5), ("FORM", 22.0))
TABLE_SIZES = (10, 12, 16, 20)
TABLE_SIZE_W = 12.5
ROW = 7.0
ROW_SHAPED = 9.5


def quantity_table(dwg, reg, title: str) -> None:
    """The office's bar bending schedule: BM, SIZE, QTY, NO THUS, Length (mm), FORM (the bar's shape with its
    lengths, red bottom / green top), and the total length (m) of each bar size; then the total length, unit
    weight and weight of each size, and the total weight. Split over columns and sheets as it needs."""
    s = dwg.scale
    sizes = sorted(set(TABLE_SIZES) | {b.dia for b in reg.bars})
    widths = [w for _, w in TABLE_COLS] + [TABLE_SIZE_W] * len(sizes)
    W = sum(widths)
    head = 6.0 + 9.0 + 7.0 + 6.0
    foot = 4 * ROW + 2
    x0_, y0_, x1_, y1_ = dwg._area
    room = (y1_ - y0_) / s - head - 8
    rows = list(reg.bars)
    chunks, cur, used = [], [], 0.0
    for b in rows:
        hgt = ROW_SHAPED if b.shape != "00" else ROW
        if cur and used + hgt > room - foot:
            chunks.append(cur)
            cur, used = [], 0.0
        cur.append(b)
        used += hgt
    chunks.append(cur)
    totals = {d: 0.0 for d in sizes}
    for b in rows:
        totals[b.dia] = totals.get(b.dia, 0.0) + b.total * b.length / 1000.0
    for n, chunk in enumerate(chunks):
        last = n == len(chunks) - 1
        body = sum(ROW_SHAPED if b.shape != "00" else ROW for b in chunk)
        Ht = head + body + (foot if last else 0)
        v = dwg.place(W * s, Ht * s, dwg.scale)
        T = lambda y: (Ht - y) * s                    # noqa: E731 - y measured down from the top, printed mm
        tl = "Quantity Table Line"
        v.rect(0, 0, W * s, Ht * s, tl)
        # titles and headers
        v.text("QUANTITY TABLE" + (" (CONTINUED)" if n else ""), W * s / 2, T(3.0), SIZE["table_title"], TextEntityAlignment.MIDDLE_CENTER,
               "Quantity Table Title", style="Quantity Table Title", colour=7)
        v.line((0, T(6.0)), (W * s, T(6.0)), tl)
        v.text(title, W * s / 2, T(10.5), SIZE["table_title"], TextEntityAlignment.MIDDLE_CENTER, "Quantity Table Title",
               style="Quantity Table Title", colour=7)
        v.line((0, T(15.0)), (W * s, T(15.0)), tl)
        x = 0.0
        size_x0 = sum(w for _, w in TABLE_COLS)
        for (name, w) in TABLE_COLS:
            parts = name.split("\n")
            for i, part in enumerate(parts):
                v.text(part, (x + w / 2) * s, T(15.0 + 13.0 / 2 + (i - (len(parts) - 1) / 2) * 2.8), SIZE["table_header"],
                       TextEntityAlignment.MIDDLE_CENTER, "Quantity Table Title", style="Quantity Table Title", colour=7)
            x += w
        v.text("TOTAL LENGTH (m)", (size_x0 + (W - size_x0) / 2) * s, T(18.5), SIZE["table_header"], TextEntityAlignment.MIDDLE_CENTER,
               "Quantity Table Title", style="Quantity Table Title", colour=7)
        v.line((size_x0 * s, T(22.0)), (W * s, T(22.0)), tl)
        for i, d in enumerate(sizes):
            v.text(f"Y{d}", (size_x0 + (i + 0.5) * TABLE_SIZE_W) * s, T(25.0), SIZE["table_header"], TextEntityAlignment.MIDDLE_CENTER,
                   "Quantity Table Title", style="Quantity Table Title", colour=7)
        v.line((0, T(head)), (W * s, T(head)), tl)
        # rows
        y = head
        for b in chunk:
            hgt = ROW_SHAPED if b.shape != "00" else ROW
            mid = y + hgt / 2 - (0.8 if b.shape == "99" else 0.0)
            vals = (str(int(b.mark)), str(b.dia), str(b.n_each), str(b.n_members), str(b.length))
            x = 0.0
            for val, (_, w) in zip(vals, TABLE_COLS):
                v.text(val, (x + w / 2) * s, T(mid), SIZE["table_text"], TextEntityAlignment.MIDDLE_CENTER, "Quantity Table Text",
                       style="Quantity Table Text", colour=COLOUR["table_value"])
                x += w
            _form(v, b, (x + 2.0) * s, (x + TABLE_COLS[-1][1] - 2.0) * s, T(mid), s)
            i = sizes.index(b.dia)
            v.text(f"{b.total * b.length / 1000.0:,.2f}", (size_x0 + (i + 0.5) * TABLE_SIZE_W) * s, T(mid), SIZE["table_text"],
                   TextEntityAlignment.MIDDLE_CENTER, "Quantity Table Text", style="Quantity Table Text", colour=COLOUR["table_value"])
            y += hgt
            v.line((0, T(y)), (W * s, T(y)), tl)
        if last:
            unit = {d: UNIT_WEIGHT.get(d, 0.00617 * d * d) for d in sizes}
            weights = {d: totals.get(d, 0.0) * unit[d] for d in sizes}
            for label, vals in (("TOTAL LENGTH (m)", {d: f"{totals.get(d, 0.0):,.2f}" for d in sizes}),
                                ("UNIT WEIGHT (Kg/m)", {d: f"{unit[d]:.3f}".rstrip("0").rstrip(".") for d in sizes}),
                                ("T. WEIGHT (kg)", {d: f"{weights[d]:,.2f}" for d in sizes}),
                                ("TOTAL WEIGHT (kg)", None)):
                mid = y + ROW / 2
                v.text(label, 3.0 * s, T(mid), SIZE["table_text"], TextEntityAlignment.MIDDLE_LEFT, "Quantity Table Header",
                       style="Quantity Table Header", colour=COLOUR["table_label"])
                if vals:
                    for i, d in enumerate(sizes):
                        v.text(vals[d], (size_x0 + (i + 0.5) * TABLE_SIZE_W) * s, T(mid), SIZE["table_text"],
                               TextEntityAlignment.MIDDLE_CENTER, "Quantity Table Text", style="Quantity Table Text",
                               colour=COLOUR["table_value"])
                else:
                    v.text(f"{sum(weights.values()):,.2f}", (W - 3.0) * s, T(mid), SIZE["table_text"] * 1.1,
                           TextEntityAlignment.MIDDLE_RIGHT, "Quantity Table Header", style="Quantity Table Header",
                           colour=COLOUR["table_label"])
                y += ROW
                v.line((0, T(y)), (W * s, T(y)), tl)
        # column lines
        x = 0.0
        for w in widths[:-1]:
            x += w
            top_y = 22.0 if x > size_x0 + 0.1 else 15.0
            bottom_y = y if (last and x >= size_x0 - 0.1) else (head + body)
            v.line((x * s, T(top_y)), (x * s, T(bottom_y)), tl)


def _form(v, b, xa, xb, ym, s) -> None:
    """The bar's shape in the FORM column, drawn to no scale with its lengths, red bottom / green top."""
    colour = COLOUR["top"] if b.note == "T" else COLOUR["bottom"]
    lay = "Quantity Table Rebar Line"
    small = SIZE["table_small"]
    A, B = b.dims.get("A", 0), b.dims.get("B", 0)
    if b.shape == "99" and B:
        leg, ret = 1.6 * s, (xb - xa) * 0.28
        pts = [(xa + ret, ym + leg / 2), (xa, ym + leg / 2), (xa, ym - leg / 2), (xb, ym - leg / 2)]
        if b.dims.get("D"):
            pts += [(xb, ym + leg / 2), (xb - ret, ym + leg / 2)]
        v.d.msp.add_lwpolyline([v.p(*q) for q in pts], dxfattribs={"layer": lay, "color": colour})
        v.text(str(A), (xa + xb) / 2, ym - leg / 2 - 0.4 * s, small, TextEntityAlignment.TOP_CENTER, lay, style="Quantity Table Text")
        v.text(str(B), xa - 0.4 * s, ym, small, TextEntityAlignment.MIDDLE_RIGHT, lay, style="Quantity Table Text")
        v.text(str(b.dims.get("C", "")), xa + ret / 2, ym + leg / 2 + 0.3 * s, small, TextEntityAlignment.BOTTOM_CENTER, lay,
               style="Quantity Table Text")
        if b.dims.get("D"):
            v.text(str(b.dims.get("D")), xb + 0.4 * s, ym, small, TextEntityAlignment.MIDDLE_LEFT, lay, style="Quantity Table Text")
            v.text(str(b.dims.get("E", "")), xb - ret / 2, ym + leg / 2 + 0.3 * s, small, TextEntityAlignment.BOTTOM_CENTER, lay,
                   style="Quantity Table Text")
    elif b.shape == "11" and B:
        leg = 2.4 * s
        pts = [(xa, ym + leg / 2), (xa, ym - leg / 2), (xb, ym - leg / 2)]
        v.d.msp.add_lwpolyline([v.p(*q) for q in pts], dxfattribs={"layer": lay, "color": colour})
        v.text(str(A), (xa + xb) / 2, ym - leg / 2 - 0.4 * s, small, TextEntityAlignment.TOP_CENTER, lay, style="Quantity Table Text")
        v.text(str(B), xa - 0.4 * s, ym, small, TextEntityAlignment.MIDDLE_RIGHT, lay, style="Quantity Table Text")
    else:
        v.d.msp.add_line(v.p(xa, ym), v.p(xb, ym), dxfattribs={"layer": lay, "color": colour})
        v.text(str(A or b.length), (xa + xb) / 2, ym - 0.5 * s, small, TextEntityAlignment.TOP_CENTER, lay,
               style="Quantity Table Text")


# --- the panel schedule (the design of every panel) ---------------------------------------------------------------------
def _schedule(dwg, level_name: str, panels: list) -> None:
    heads = ("PANEL", "USE", "qk", "lx x ly (m)", "h", "CASE", "n kN/m²", "Msx / Msy (kNm/m)", "FROM", "B1", "B2",
             "SPAN/d  (ALLOWED)", "")
    widths = (16, 30, 12, 24, 12, 14, 16, 34, 22, 22, 22, 32, 12)
    rows = []
    for p in panels:
        b1 = p.bottom[p.short]
        b2 = p.bottom["y" if p.short == "x" else "x"]
        short_use = {"default": "NOT LABELLED", "roof": "ROOF"}.get(p.use, loads_mod.label(p.use).split(" and ")[0].split(",")[0].upper()[:18])
        rows.append((p.id, short_use, f"{p.qk:g}",
                     f"{p.lx / 1000:.2f} x {p.ly / 1000:.2f}", p.h, "1-WAY" if p.one_way else p.case, f"{p.n:.1f}",
                     f"{p.moments['sx_pos']:.1f} / {p.moments['sy_pos']:.1f}",
                     "STAAD PLATES" if p.method == "plates" else ("ACI 6.5" if p.one_way else "COEFFICIENTS")
                     if detailing_code() == "aci318" else "TABLE 3.12" if p.one_way else "TABLE 3.14",
                     f"Y{b1[0]}-{b1[1]}", f"Y{b2[0]}-{b2[1]}",
                     f"{p.deflection[0]:.1f}  ({p.deflection[1]:.1f})", "OK" if p.ok else "FAIL"))
    s = dwg.scale
    for start in range(0, len(rows), 36):
        chunk = rows[start:start + 36]
        W = sum(widths) * s
        row_h = 6 * s
        H = (len(chunk) + 2) * row_h + 12 * s
        v = dwg.place(W, H, dwg.scale)
        top = H - 10 * s
        more = f" (CONTINUED)" if start else ""
        v.text(f"{level_name.upper()} SLAB PANELS{more}", W / 2, top + 5 * s, 4.0)
        y = top
        for k, row in enumerate([heads] + chunk):
            x = 0.0
            for val, w in zip(row, widths):
                v.text(str(val), x + w * s / 2, y - row_h / 2, 2.2 if k else 2.0)
                x += w * s
            v.line((0, y - row_h), (W, y - row_h), "S-DETL-TTLB-THIN")
            y -= row_h
        v.rect(0, y, W, top, "S-DETL-TTLB")
        x = 0.0
        for w in widths[:-1]:
            x += w * s
            v.line((x, y), (x, top), "S-DETL-TTLB-THIN")
