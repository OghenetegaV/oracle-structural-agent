"""Oracle Studio — Pad Footings: Design and Details

Purpose:
    Designs an isolated pad footing under every ground-storey column from the STAAD.Pro support reactions and
    the allowable bearing pressure (BS 8110-1: bending cl 3.11.2.2, shear cl 3.11.3.3, punching cl 3.7.7),
    groups identical footings into types, and draws the foundation drawing: a layout of every footing on the
    grid, a plan and section of each type with its bars and the column starters, a schedule of types and the
    bar bending schedule. The rules are those of the foundation-detailing skill
    (oracle/studio/skills/foundation-detailing/SKILL.md).

Role in Oracle:
    One of Studio's five detail drawings; its footing thicknesses also set the column starters.

Dependencies:
    oracle.studio.bs8110, detailing.rules, sheet, bbs.

Consumers:
    oracle.studio.detailing.run, column, tests.

Status:
    Oracle Studio (detailing).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from ezdxf.enums import TextEntityAlignment

from ..bs8110 import area, flexure, vc_table38
from .bbs import draw_schedule, write_csv
from .rules import Register, callout, lap, up25
from .sheet import Drawing, general_notes

KICKER = 75
BLINDING = 50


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


PAD_MIN = 1000                        # mm, the smallest footing
PAD_STEP = 50                         # footings grow in 50 mm steps, always square
PAD_DEPTHS = (300, 350, 400, 450, 500)
PAD_BARS = (10, 12)
PAD_SPACINGS = (200, 175, 150, 125)


def design_pad(pad: Pad, basis) -> Pad:
    """A square pad: the smallest B (from 1000 mm, in 50 mm steps) the soil carries, then the first depth of
    300, 350, 400, 450, 500 mm at which bending, shear, punching and the column face all pass with Y10 or Y12
    at 200, 175, 150 or 125 mm each way."""
    fcu, fy, c_ = basis.fcu, basis.fy, basis.cover_foundation
    q = basis.bearing
    n_serv = pad.gk + pad.qk
    area_req = 1.1 * n_serv / q
    B = max(PAD_MIN, int(math.ceil(math.sqrt(area_req) * 1000 / PAD_STEP - 1e-9) * PAD_STEP))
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


def design_all_pads(project, results, basis) -> list:
    g = project.grid
    ground = {c["ref"]: c for c in results["levels"][0]["columns"]} if results.get("levels") else {}
    pads = []
    for r in results.get("reactions", []):
        n = g.parse(r["ref"])
        if n is None:
            continue
        col = ground.get(r["ref"], {})
        sec = tuple(col.get("section") or (225, 225))
        bars = col.get("bars") or {"n": 4, "dia": 16}
        x, y = g.node(*n)
        dx, dy = col.get("offset") or (0, 0)                  # the footing sits centrally under the column
        pad = Pad(r["ref"], x + dx, y + dy, sec, (bars["n"], bars["dia"]), abs((r["dead"] or {}).get("fy", 0)),
                  abs((r["imposed"] or {}).get("fy", 0)), abs((r["uls"] or {}).get("fy", 0)))
        pads.append(design_pad(pad, basis))
    # one type per size: the deepest footing and the heaviest mat of the size, for all of them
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
    # footings that would touch
    for a in range(len(pads)):
        for b in range(a + 1, len(pads)):
            pa, pb = pads[a], pads[b]
            gap_x = abs(pa.x - pb.x) - (pa.B + pb.B) / 2
            gap_y = abs(pa.y - pb.y) - (pa.B + pb.B) / 2
            if gap_x < 300 and gap_y < 300:
                msg = f"The footings at {pa.ref} and {pb.ref} overlap or come within 300 mm: design a combined footing."
                pa.problems.append(msg)
                pb.problems.append(msg)
    return pads


def detail_foundations(project, results, basis, out_dir, pads=None, number: str = "S-101") -> dict:
    pads = pads if pads is not None else design_all_pads(project, results, basis)
    c = basis.cover_foundation
    dwg = Drawing("Foundation layout and details", project.sheet.source.stem, number, info=getattr(project, "info", None), scale=50, notes=general_notes(basis, [
        f"Footings designed for the STAAD.Pro support reactions and an allowable bearing pressure of {basis.bearing:g} kN/m²; "
        "the engineer is to confirm the bearing pressure on site before concreting.",
        f"Top of footings {basis.foundation_depth:.3f} m below the ground floor. 50 mm C15 blinding under all footings.",
        f"Column starters: {KICKER} mm kicker, laps to BS 8110 Table 3.27 above the kicker; three links in the footing.",
        "Footing details at 1:25.",
    ]))
    reg = Register()
    _layout(dwg, project, pads)
    dwg.break_row()
    types: dict = {}
    for p in pads:
        types.setdefault(p.type, []).append(p)
    for t in sorted(types, key=lambda s: int(s[1:])):
        _type_detail(dwg, t, types[t], reg, basis)
    dwg.break_row()
    _type_schedule(dwg, types)
    draw_schedule(dwg, reg)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{number} Foundation details.dxf"
    dwg.finish(path)
    csv = write_csv(reg, out_dir / f"{number} Foundation bar schedule.csv")
    notes = sorted({m for p in pads for m in p.problems})
    return {"dxf": path, "csv": csv, "sheets": len(dwg.sheets), "bars": len(reg.bars), "mass": reg.total_mass(), "notes": notes,
            "pads": [{"ref": p.ref, "type": p.type, "B": p.B, "h": p.h, "bars": f"{p.n}Y{p.dia}-{p.spacing}", "gk": round(p.gk),
                      "qk": round(p.qk), "nu": round(p.nu), "p_serv": p.p_serv, "ok": p.ok, "calc": p.calc, "problems": p.problems}
                     for p in pads]}


def _layout(dwg, project, pads) -> None:
    g = project.grid
    xs = [a.pos for a in g.v]
    ys = [a.pos for a in g.h]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    pad = 3500.0
    W, H = x1 - x0 + 2 * pad, y1 - y0 + 2 * pad
    sc = dwg.fit_scale(W, H, (100, 125, 150, 200, 250))
    v = dwg.place(W, H, sc)
    X = lambda x: x - x0 + pad                    # noqa: E731
    Y = lambda y: y - y0 + pad                    # noqa: E731
    for a in g.v:
        v.line((X(a.pos), Y(y0) - 1500), (X(a.pos), Y(y1) + 1500), "S-DETL-GRID")
        v.circle((X(a.pos), Y(y1) + 2100), 500, "S-DETL-GRID", fill=False)
        v.text(a.label, X(a.pos), Y(y1) + 2100, 3.0)
    for a in g.h:
        v.line((X(x0) - 1500, Y(a.pos)), (X(x1) + 1500, Y(a.pos)), "S-DETL-GRID")
        v.circle((X(x0) - 2100, Y(a.pos)), 500, "S-DETL-GRID", fill=False)
        v.text(a.label, X(x0) - 2100, Y(a.pos), 3.0)
    for p in pads:
        half = p.B / 2
        v.rect(X(p.x) - half, Y(p.y) - half, X(p.x) + half, Y(p.y) + half)
        cb, ch = p.col
        v.rect(X(p.x) - cb / 2, Y(p.y) - ch / 2, X(p.x) + cb / 2, Y(p.y) + ch / 2, "S-DETL-SECT")
        v.text(p.type, X(p.x) + half + 80, Y(p.y) - half - 80, 2.2, TextEntityAlignment.TOP_LEFT)
    v.title("FOUNDATION LAYOUT", f"SCALE 1:{sc}", W)


def _type_detail(dwg, t: str, pads: list, reg, basis) -> None:
    p = pads[0]
    c = basis.cover_foundation
    B, h, dia, n, s = p.B, p.h, p.dia, p.n, p.spacing
    member = f"{t} ({len(pads)} no.)"
    straight = B - 2 * c
    bar1 = reg.add(member, dia, "00", {"A": straight}, len(pads), n)
    bar2 = reg.add(member + " ", dia, "00", {"A": straight}, len(pads), n)
    ncol, dcol = p.col_bars
    foot = up25(max(12 * dcol, 300))
    lp = lap(dcol, basis.fcu, compression=True)
    vertical = h - c - 2 * dia + KICKER + lp
    starter = reg.add(member, dcol, "11", {"A": vertical, "B": foot}, len(pads), ncol)
    cb, ch = p.col
    link = reg.add(member, 10, "51", {"A": cb - 2 * basis.cover_column, "B": ch - 2 * basis.cover_column}, len(pads), 3, kind="R")

    # plan
    v = dwg.place(B + 1600, B + 900, 25)
    ox, oy = 300.0, 450.0
    v.rect(ox, oy, ox + B, oy + B)
    v.rect(ox + B / 2 - cb / 2, oy + B / 2 - ch / 2, ox + B / 2 + cb / 2, oy + B / 2 + ch / 2, "S-DETL-SECT")
    for k in range(n):
        off = c + dia / 2 + k * s
        v.line((ox + c, oy + off), (ox + B - c, oy + off), "S-DETL-REIN")
        v.line((ox + off, oy + c), (ox + off, oy + B - c), "S-DETL-REIN")
    v.leader((ox + B - c - 100, oy + c + dia / 2 + s), (ox + B + 250, oy + B * 0.35), callout(n, bar1, s, "B1"))
    v.leader((ox + c + dia / 2 + s, oy + B - c - 100), (ox + B + 250, oy + B * 0.75), callout(n, bar2, s, "B2"))
    v.dim((ox, oy), (ox + B, oy), -260)
    v.dim((ox, oy), (ox, oy + B), -260, vertical=True)
    v.title(f"FOOTING TYPE {t}: PLAN", "SCALE 1:25", B + 1600)

    # section
    col_h = 1200.0
    Wd = B + 2200
    Hd = BLINDING + h + KICKER + col_h + 1000
    v = dwg.place(Wd, Hd, 25)
    ox, oy = 700.0, 450.0
    top = oy + BLINDING + h
    v.rect(ox - 100, oy, ox + B + 100, oy + BLINDING, "S-DETL-CONC-HIDN")
    outline = [(ox, oy + BLINDING), (ox + B, oy + BLINDING), (ox + B, top), (ox, top)]
    v.hatch_concrete(outline)
    v.pline(outline, closed=True)
    xc0, xc1 = ox + B / 2 - cb / 2, ox + B / 2 + cb / 2
    v.pline([(xc0, top), (xc0, top + KICKER + col_h), (xc1, top + KICKER + col_h), (xc1, top)])
    v.line((xc0, top + KICKER), (xc1, top + KICKER), "S-DETL-CONC-HIDN")
    yb = oy + BLINDING + c
    v.line((ox + c, yb + dia / 2), (ox + B - c, yb + dia / 2), "S-DETL-REIN")               # B1 in elevation
    for k in range(n):                                                                    # B2 cut, above B1
        v.circle((ox + c + dia / 2 + k * s, yb + dia * 1.5), dia / 2)
    for side in (-1, 1):
        xs_ = ox + B / 2 + side * (cb / 2 - basis.cover_column - 8 - dcol / 2)
        y_bar = yb + 2 * dia + dcol / 2
        v.pline([(xs_ - side * foot, y_bar), (xs_, y_bar), (xs_, y_bar + vertical)], "S-DETL-REIN")
    for k in range(3):
        y = top - 100 - k * max((h - 200) / 3, 80)
        v.line((xc0 + basis.cover_column, y), (xc1 - basis.cover_column, y), "S-DETL-LINK")
    gl = top + basis.foundation_depth * 1000
    v.line((ox - 500, min(gl, top + KICKER + col_h)), (ox + B + 500, min(gl, top + KICKER + col_h)), "S-DETL-CONC-HIDN")
    v.leader((ox + B * 0.3, yb + dia / 2), (ox + B + 450, oy - 250), callout(n, bar1, s, "B1"))
    v.leader((xc1 - basis.cover_column - 8 - dcol / 2, top + KICKER + lp * 0.6), (ox + B + 450, top + KICKER + col_h * 0.8),
             f"{ncol}Y{dcol}-{starter.mark} STARTERS")
    v.leader((xc1 - basis.cover_column - 40, top - 100), (ox + B + 450, top + 350), f"3R8-{link.mark} LINKS")
    v.dim((ox, oy + BLINDING), (ox + B, oy + BLINDING), -380)
    v.dim((ox, oy + BLINDING), (ox, top), -300, vertical=True)
    v.dim((xc1, top), (xc1, top + KICKER), 150, vertical=True)
    v.dim((xc1, top + KICKER), (xc1, top + KICKER + lp), 400, vertical=True, text=f"LAP {lp}")
    fl = -basis.foundation_depth - h / 1000
    v.text(f"TOP OF FOOTING -{basis.foundation_depth:.3f}", ox - 150, top + 60, 2.2, TextEntityAlignment.BOTTOM_RIGHT)
    v.text(f"FOUNDING LEVEL {fl:.3f}", ox - 150, oy + BLINDING - 30, 2.2, TextEntityAlignment.TOP_RIGHT)
    v.text(f"50 BLINDING", ox + B + 150, oy + BLINDING / 2, 2.0, TextEntityAlignment.MIDDLE_LEFT)
    v.title(f"FOOTING TYPE {t}: SECTION", "SCALE 1:25", Wd)


def _type_schedule(dwg, types: dict) -> None:
    heads = ("TYPE", "NO.", "SIZE (mm)", "DEPTH (mm)", "BOTTOM BARS EACH WAY", "UNDER COLUMNS AT", "SERVICE PRESSURE")
    widths = (16, 12, 30, 22, 44, 110, 34)
    rows = []
    for t in sorted(types, key=lambda s: int(s[1:])):
        ps = types[t]
        p = ps[0]
        refs = ", ".join(x.ref for x in ps)
        rows.append((t, len(ps), f"{p.B} x {p.B}", p.h, f"Y{p.dia} at {p.spacing}", refs[:70] + ("…" if len(refs) > 70 else ""),
                     f"{max(x.p_serv for x in ps):.0f} kN/m²"))
    s = dwg.scale
    W = sum(widths) * s
    row_h = 6 * s
    H = (len(rows) + 2) * row_h + 12 * s
    v = dwg.place(W, H, dwg.scale)
    top = H - 10 * s
    v.text("SCHEDULE OF FOOTINGS", W / 2, top + 5 * s, 4.0)
    y = top
    for k, row in enumerate([heads] + rows):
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
