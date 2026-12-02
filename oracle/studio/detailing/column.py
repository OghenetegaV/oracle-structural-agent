"""Oracle Studio — Column Details

Purpose:
    The column detail drawing, in the office's house style (its sample "column-reinforcement-detail-and-BBS"):
    every column position followed up through the building (a stack), identical stacks grouped into column
    types C1, C2 ..., and on one 1:50 sheet (drawn full size): the "COLUMN DETAILS" title, the COLUMNS bar
    schedule, and for each type an elevation from the footing (on its blinding) to the top of the stack, with
    kickers, floors and beam stubs, levels, the cranked main bars and their laps, the starters, the link zones as
    dimension lines, section marks, and the sections of each storey under it. The rules are those of the
    column-detailing skill (oracle/studio/skills/column-detailing/SKILL.md).

Role in Oracle:
    One of Studio's five detail drawings. Reads the BS 8110 column design, and the footings from the foundation
    design; the column starters (and their links in the footing) are scheduled here.

Dependencies:
    oracle.studio.detailing.rules, sheet, bbs, style, foundation.

Consumers:
    oracle.studio.detailing.run, tests.

Status:
    Oracle Studio (detailing).
"""

from __future__ import annotations

import math
from types import SimpleNamespace

from ezdxf.enums import TextEntityAlignment

from .bbs import write_csv
from .foundation import BLINDING, KICKER
from .rules import Register, lap, link_kind, up25
from .sheet import Drawing, general_notes
from .style import COLUMN_SIZE, UNIT_WEIGHT

STARTER_FOOT = 200          # the starter's foot on the footing mat, as the office draws it
TIE_PITCH = 150             # a bar further than this from a restrained bar is tied (BS 8110 cl 3.12.7.2)


def column_stacks(project, results: dict) -> list:
    """[(refs as one list later), storeys]: each stack is a list of (level index, designed column) going up."""
    levels = results.get("levels", [])
    by_ref: dict = {}
    for k, lv in enumerate(levels):
        for c in lv["columns"]:
            by_ref.setdefault(c["ref"], {})[k] = c
    stacks = []
    for ref, per in by_ref.items():
        ks = sorted(per)
        run = []
        for k in ks:
            if run and k != run[-1][0] + 1:
                stacks.append((ref, run))
                run = []
            run.append((k, per[k]))
        if run:
            stacks.append((ref, run))
    return stacks


def column_types(project, results: dict) -> dict:
    """{grid ref: type name ("C1", ...)}, numbered as on the column drawing (by section, storey by storey, in
    grid order), so every drawing marks a column with the same type."""
    types: dict = {}
    for ref, run in column_stacks(project, results):
        sig = (run[0][0],) + tuple((k, tuple(c["section"])) for k, c in run)
        types.setdefault(sig, []).append(ref)
    g = project.grid

    def order(refs):
        n = g.parse(refs[0])
        return (-g.h[n[1]].pos, g.v[n[0]].pos) if n else (0, 0)
    out = {}
    for n_type, refs in enumerate(sorted(types.values(), key=order), start=1):
        for r in refs:
            out.setdefault(r, f"C{n_type}")
    return out


def _ec2(basis) -> bool:
    from ..codes import code_of
    return code_of(basis) == "ec2"


def _aci(basis) -> bool:
    from ..codes import code_of
    return code_of(basis) == "aci318"


def _beam_depth(level_result: dict, ref: str) -> float:
    return max((b["section"][1] for b in level_result["beams"] if ref in (b["from"], b["to"])), default=450)


def _layout(n: int) -> tuple:
    """Bars on the faces along b (top and bottom of the section) and along h (the sides), corners included."""
    if n % 4 == 0:
        p = n // 4 + 1
        return p, p
    return n // 4 + 2, n // 4 + 1


def _faces(n: int, sx: float, sy: float) -> tuple:
    """(bars on each face along x, bars on each face along y), corners included: more along the longer side."""
    a, b = _layout(n)                                    # a >= b
    return (a, b) if sx >= sy else (b, a)


def _ties(n_face: int, length: float, c: float) -> int:
    """Single-leg ties a face of `n_face` bars needs: the middle bars, when they sit more than 150 mm from a
    restrained bar (the corners are held by the link)."""
    if n_face <= 2:
        return 0
    pitch = (length - 2 * c) / (n_face - 1)
    return 0 if pitch <= TIE_PITCH else n_face - 2


def detail_columns(project, results: dict, basis, out_dir, pads=None, number: str = "S-301") -> dict:
    levels = results.get("levels", [])
    elev = [lv["elevation"] for lv in levels]
    base = -basis.foundation_depth
    footing = {p.ref: p for p in (pads or [])}
    stacks = column_stacks(project, results)
    # one type per set of sections, storey by storey; each storey of a type gets the heaviest bars and the closest
    # links any of its columns needs
    types: dict = {}
    for ref, run in stacks:
        sig = (run[0][0],) + tuple((k, tuple(c["section"])) for k, c in run)
        types.setdefault(sig, []).append((ref, run))
    governing: dict = {}
    for sig, members in types.items():
        storeys = []
        for n_st in range(len(members[0][1])):
            cols = [run[n_st][1] for _, run in members]
            bars = max((c.get("bars") or {"n": 4, "dia": 16} for c in cols), key=lambda b: (b["n"] * b["dia"] ** 2, b["n"]))
            links = min((c.get("links") or {"dia": 10, "spacing": 175} for c in cols), key=lambda l: (l["spacing"], -l["dia"]))
            k = members[0][1][n_st][0]
            storeys.append((k, {**cols[0], "bars": bars, "links": links}))
        governing[sig] = storeys
    g = project.grid

    def order(refs):
        n = g.parse(refs[0])
        return (-g.h[n[1]].pos, g.v[n[0]].pos) if n else (0, 0)

    dwg = Drawing("Column details", project.sheet.source.stem, number, info=getattr(project, "info", None), scale=50,
                  notes=general_notes(basis, [
                      f"Column bars lap above a {KICKER} mm kicker at every floor; laps to "
                      + ("EN 1992-1-1 cl 8.7 " if _ec2(basis) else "ACI 318-19 cl 25.5 " if _aci(basis)
                         else "BS 8110 Table 3.27 ") +
                      "(compression). The bars of the storey below are cranked at the lap.",
                      "Links: closed links, with single-leg ties to the middle bars where a bar is more than 150 mm from "
                      "a restrained bar (" + ("EN 1992-1-1 cl 9.5.3(6)" if _ec2(basis) else "ACI 318-19 cl 25.7.2.3"
                                             if _aci(basis) else "cl 3.12.7.2")
                      + "); continued through the beam-column joints; first link 50 mm above "
                      "the kicker.",
                      f"Column starters stand on the footing mat with a {STARTER_FOOT} mm foot and lap the ground "
                      "storey's bars above the ground floor slab (DPC); they are scheduled here.",
                      "Levels are from natural ground (NGL +0.00).",
                      ("Bar labels: number, T (high yield, B500: links too), size, mark, e.g. 6T1605 = 6 T16 bars, "
                       "mark 05. Link zones: 17T10-01-175 = 17 T10 links, mark 01, at 175. Marks start at 01 in "
                       if _ec2(basis) else
                       "Bar labels: number, T (high yield, Grade 420: ties too), size, mark, e.g. 6T1605 = 6 T16 bars, "
                       "mark 05. Link zones: 17T10-01-175 = 17 T10 ties, mark 01, at 175. Marks start at 01 in "
                       if _aci(basis) else
                       "Bar labels: number, T (high yield) or R (mild steel), size, mark, e.g. 6T1605 = 6 T16 bars, "
                       "mark 05. Link zones: 17R10-01-175 = 17 R10 links, mark 01, at 175. Marks start at 01 in ")
                      + "each column type.",
                  ]))
    plans = []
    for n_type, (sig, members) in enumerate(sorted(types.items(), key=lambda kv: order([m[0] for m in kv[1]])), start=1):
        refs = [m[0] for m in members]
        run = governing[sig]
        pad = None
        if run[0][0] == 0:                               # on a footing: the deepest of its footings (or a stand-in)
            pad = max((footing[r] for r in refs if r in footing), key=lambda p: (p.h, p.B), default=None) or                 SimpleNamespace(h=300, B=1000, dia=12)
        plans.append(_plan_type(n_type, refs, run, levels, elev, base, pad, basis))
    # the title; the schedule on the left, then the elevations in a row with their sections under them
    rebar = _rebar(project, plans, basis, number)
    _sheet_title(dwg, "COLUMN DETAILS")
    dwg.break_row()
    column_schedule(dwg, plans)
    for plan in plans:
        _draw_type(dwg, plan, basis)
    reg = Register()
    mass: dict = {}
    for plan in plans:
        for b in plan["reg"].bars:
            bar = reg.add(f"C{plan['n']} {b.member}", b.dia, b.shape, b.dims, b.n_members, b.n_each, kind=b.kind)
            bar.mark = f"C{plan['n']}-{b.mark}"
        for d, kg in plan["reg"].total_mass().items():
            mass[d] = round(mass.get(d, 0.0) + kg, 1)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{number} Column details.dxf"
    dwg.finish(path)
    csv = write_csv(reg, out_dir / f"{number} Column bar schedule.csv")
    return {"dxf": path, "csv": csv, "sheets": len(dwg.sheets), "bars": len(reg.bars), "mass": dict(sorted(mass.items())),
            "types": [{"type": f"C{p['n']}", "refs": p["refs"], "storeys": len(p["run"])} for p in plans], "notes": [],
            "rebar": rebar}


def _rebar(project, plans, basis, number) -> list:
    """Every column's bars in 3D (detailing.rebar3d), each type's at each of its columns."""
    from .rebar3d import column_sets
    centres: dict = {}
    for k, lv in enumerate(project.analysis()):
        for c in lv["columns"]:
            dx, dy = c.get("offset") or (0, 0)
            centres.setdefault(c["ref"], {})[k] = (c["x"] + dx, c["y"] + dy)
    out = []
    for plan in plans:
        out += column_sets(plan, centres, basis, number, plan["dpc"], KICKER, STARTER_FOOT, _faces, _ties)
    return out


def _sheet_title(dwg, text: str) -> None:
    """The sheet's title in large green bold capitals across the top, as the office heads its detail sheets."""
    s = dwg.scale
    h = COLUMN_SIZE["sheet_title"]
    x0, _y0, x1, _y1 = dwg._area
    v = dwg.place(x1 - x0 - 1, h * 1.3 * s, dwg.scale)
    v.text(text, (x1 - x0) / 2, h * 0.15 * s, h, TextEntityAlignment.BOTTOM_CENTER, "G-ANNO-TEXT", style="Arial_B",
           colour=3)


def _label(n: int, bar) -> str:
    """The office's bar label: count, T or R, size, two-figure mark: "6T1605"."""
    kind = "R" if bar.kind == "R" else "T"
    return f"{n}{kind}{bar.dia}{bar.mark}"


# --- one column type: its segments, bars, links and ties, before any drawing ---------------------------------------------

GROUND_SLAB = 150           # the ground floor slab at the DPC, mm
FIRST_LINK = 50             # first link above a footing, last link below a floor's soffit
CRANK = 2.0                 # the crank of a lapped bar, in bar diameters (drawn)


def _plan_type(n_type, refs, run, levels, elev, base, pad, basis) -> dict:
    """What a column type's elevation shows, in mm with ±0.00 at natural ground (NGL), as the office draws it:
    the ground segment (footing to the ground floor slab, with the starters) where the column stands on a footing,
    then each storey. Marks run from 01 for each type: links, ties, starters, then the main bars from the bottom up."""
    c = basis.cover_column
    fcu = basis.fcu
    dpc = getattr(basis, "ground_above_ngl", 0.0) * 1000.0
    reg = Register()
    n_members = len(refs)
    on_footing = run[0][0] == 0
    segs = []
    for idx, (k, col) in enumerate(run):
        sx, sy = col["section"]
        bars = col.get("bars") or {"n": 4, "dia": 16}
        lk = col.get("links") or {"dia": 10, "spacing": 175}
        yb = dpc + (elev[k - 1] * 1000.0 if k > 0 else 0.0)
        yt = dpc + elev[k] * 1000.0
        segs.append({"kind": "storey", "k": k, "sx": sx, "sy": sy, "w": min(sx, sy), "d": max(sx, sy),
                     "n": int(bars["n"]), "dia": int(bars["dia"]), "ldia": int(lk["dia"]), "sp": int(lk["spacing"]),
                     "yb": yb, "yt": yt, "bd": _beam_depth(levels[k], refs[0]), "top": idx == len(run) - 1,
                     "kicker": True, "lap": lap(int(bars["dia"]), fcu, compression=True)})
    if on_footing:
        s0 = segs[0]
        segs.insert(0, {**s0, "kind": "ground", "k": -1, "yb": dpc + base * 1000.0, "yt": dpc, "bd": GROUND_SLAB,
                        "top": False, "kicker": False})
    items = []                                           # (what, segment index, entry)
    for i, sg in enumerate(segs):
        w, d, n, dia, ldia, sp = sg["w"], sg["d"], sg["n"], sg["dia"], sg["ldia"], sg["sp"]
        # links and ties over the segment: the first just above the kicker (or the footing), the last just under the
        # floor over it; drawn as those two, with the zone between dimensioned
        first = sg["yb"] + (KICKER + FIRST_LINK if sg["kicker"] else FIRST_LINK)
        last = sg["yt"] - sg["bd"] - FIRST_LINK
        count = max(math.ceil(max(last - first, 0) / sp), 0) + 1
        bx, by = _faces(n, d, w)                         # along the long side, along the short side
        tx, ty = _ties(bx, d, c), _ties(by, w, c)
        sg.update({"first": first, "last": last, "count": count, "bx": bx, "by": by, "tx": tx, "ty": ty})
        items.append(("link", i, {"dia": ldia, "shape": "51", "dims": {"A": up25(d - 2 * c), "B": up25(w - 2 * c)},
                                  "n": count, "kind": link_kind()}))
        if tx or ty:
            span = max(w if tx else 0, d if ty else 0) - 2 * c
            hook = round(3.5 * ldia)
            items.append(("tie", i, {"dia": ldia, "shape": "99", "dims": {"A": span, "B": hook, "C": hook},
                                     "n": count * (tx + ty), "zone_n": count, "kind": link_kind()}))
        # bars
        if sg["kind"] == "ground":                       # starters: on the mat with a foot, lapping at the ground floor
            vertical = pad.h - basis.cover_foundation + (sg["yt"] - sg["yb"]) + sg["lap"]
            items.append(("starter", i, {"dia": dia, "shape": "11", "dims": {"A": up25(vertical), "B": STARTER_FOOT},
                                         "n": n}))
        elif sg["top"]:                                  # the top storey's bars turned in at the top
            leg = up25(w - 2 * c)
            items.append(("main", i, {"dia": dia, "shape": "11",
                                      "dims": {"A": up25(sg["yt"] - 50 - sg["yb"] - KICKER), "B": leg}, "n": n}))
        else:                                            # up through the floor to lap the next storey's bars
            items.append(("main", i, {"dia": dia, "shape": "00", "dims": {"A": up25(sg["yt"] + sg["lap"] - sg["yb"] - KICKER)},
                                      "n": n}))
    rank = {"link": 0, "tie": 1, "starter": 2, "main": 3}
    for what, i, it in sorted(items, key=lambda t: (rank[t[0]] > 1, t[1], rank[t[0]])):
        it["bar"] = reg.add(what, it["dia"], it["shape"], it["dims"], n_members, it["n"], kind=it.get("kind", "Y"))
        segs[i]["starter" if what == "starter" else "main" if what == "main" else what] = it
    letter = 0
    for sg in segs:
        if sg["kind"] == "storey":
            sg["name"] = f"{n_type}{chr(ord('A') + letter)}"
            letter += 1
    return {"n": n_type, "refs": refs, "run": run, "segs": segs, "pad": pad, "reg": reg, "cover": c, "dpc": dpc,
            "on_footing": on_footing}


# --- drawing a type: the office's elevation and sections ------------------------------------------------------------------

BAND = 387.0                # the floors shown either side of the column
DIM_X = -639.0              # the storey dimensions, from the column's left face
LAP_X = -76.0               # the lap dimensions
CALL_X = -516.0             # where the bar labels start
LINK_X = (495.0, 735.0)     # the link zones' dimension lines, from the right face (a line per mark)
LEVEL_H = 87.5              # level figures, the storey dimensions (the office's D50)


def _mtext(v, text, x, y, h, layer, attach=5, font="TechnicLite", bold=True, colour=None):
    """Text in the office's section-mark font, written as the office writes it (MTEXT with an inline font)."""
    content = "{\\f" + f"{font}|b{1 if bold else 0}|i0|c2|p2;" + text + "}"
    attribs = {"layer": layer, "char_height": h, "attachment_point": attach, "style": "Standard"}
    if colour is not None:
        attribs["color"] = colour
    m = v.d.msp.add_mtext(content, dxfattribs=attribs)
    m.set_location(v.p(x, y))


def _solid(v, pts, layer):
    h = v.d.msp.add_hatch(color=256, dxfattribs={"layer": layer})
    h.paths.add_polyline_path([v.p(*q) for q in pts], is_closed=True)


def _arrow_at(v, tip, towards, size, layer="Call out"):
    """A solid arrowhead with its tip at `tip`, its tail towards `towards`."""
    dx, dy = towards[0] - tip[0], towards[1] - tip[1]
    L = math.hypot(dx, dy) or 1.0
    ux, uy = dx / L, dy / L
    base = (tip[0] + ux * size, tip[1] + uy * size)
    w = size * 0.18
    _solid(v, [tip, (base[0] - uy * w, base[1] + ux * w), (base[0] + uy * w, base[1] - ux * w)], layer)


def _level(v, x, y, value, above=None):
    """A level as the office marks it: an open triangle standing on the level, a line over it, the figure in green
    above (and a word over that: "NGL", "DPC")."""
    v.pline([(x - 26, y + 61), (x + 27, y + 61), (x, y), (x - 26, y + 61)], "DIMENSION")
    v.line((x - 26, y + 71), (x + 220, y + 71), "DIMENSION")
    v.text(value, x - 20, y + 90, COLUMN_SIZE["level"], TextEntityAlignment.BOTTOM_LEFT, "DIMENSION", style="DIMENSION",
           colour=3)
    if above:
        v.text(above, x - 20, y + 90 + LEVEL_H * 1.35, COLUMN_SIZE["level"], TextEntityAlignment.BOTTOM_LEFT, "DIMENSION",
               style="DIMENSION", colour=3)


def _band_break(v, x, y0, y1, right):
    """The break line closing a floor band: the band's end with a pointed notch at mid-depth."""
    ym = (y0 + y1) / 2
    o = 71.0 if right else -71.0
    v.line((x, y1 + 32), (x, ym + 12), "COLUMN OUTLINE")
    v.line((x, ym - 12), (x, y0 - 67), "COLUMN OUTLINE")
    v.line((x - o, ym), (x + o, ym), "COLUMN OUTLINE")
    v.line((x + o, ym), (x, ym - 12), "COLUMN OUTLINE")
    v.line((x - o, ym), (x, ym + 12), "COLUMN OUTLINE")


def _section_mark(v, x_face, y, name, left):
    """A section mark: a shelf from the column, a solid triangle at its outer end and the section's name."""
    if left:
        x0, x1 = x_face - 273, x_face - 44
        tri = x0 + 30
        tx = tri + 60
    else:
        x0, x1 = x_face + 63, x_face + 291
        tri = x1 - 30
        tx = x0 + 10
    v.line((x0, y), (x1, y), "SECTION TEXT")
    _solid(v, [(tri - 30, y + 8), (tri + 30, y + 8), (tri, y + 70)], "SECTION TEXT")
    _mtext(v, name, tx, y + 10, 80, "SECTION TEXT", attach=7)


def _hatch(v, pts, pattern, scale, layer):
    h = v.d.msp.add_hatch(color=256, dxfattribs={"layer": layer})
    try:
        h.set_pattern_fill(pattern, scale=scale)
    except Exception:                                    # noqa: BLE001 - a pattern this ezdxf does not know
        h.set_pattern_fill("ANSI31", scale=scale)
    h.paths.add_polyline_path([v.p(*q) for q in pts], is_closed=True)


def _draw_type(dwg, plan, basis) -> None:
    segs = plan["segs"]
    c = plan["cover"]
    pad = plan["pad"]
    dpc = plan["dpc"]
    w = max(sg["w"] for sg in segs)                      # the column's face in elevation (its narrow side)
    B = pad.B if pad else 0
    ft = segs[0]["yb"]                                   # the bottom of the column (footing top, or a floor)
    y_foot = ft - (pad.h if pad else 0) - (BLINDING if pad else 0)
    y_top = segs[-1]["yt"] + 400
    left = max(-DIM_X + 350, B / 2 - w / 2 + 200)
    right = max(LINK_X[1] + 350, B / 2 - w / 2 + 900)
    W = left + w + right
    sec_room = sum(sg["w"] + 400 for sg in segs if sg["kind"] == "storey") + 700
    title_room = 700
    H = (y_top - y_foot) + title_room + sec_room
    v = dwg.place(W, H, 50, gap=8.0)
    X = lambda x: left + x                               # noqa: E731  x from the column's left face
    Y = lambda y: H - (y_top - y)                        # noqa: E731  y from natural ground
    xl, xr = X(0), X(w)
    bl, br = xl - BAND, xr + BAND
    s = 50
    # the footing on its blinding
    if pad:
        xc = (xl + xr) / 2
        v.rect(xc - B / 2, Y(ft - pad.h), xc + B / 2, Y(ft), "COLUMN OUTLINE")
        blind = [(xc - B / 2 - 100, Y(ft - pad.h - BLINDING)), (xc + B / 2 + 100, Y(ft - pad.h - BLINDING)),
                 (xc + B / 2 + 100, Y(ft - pad.h)), (xc - B / 2 - 100, Y(ft - pad.h))]
        v.pline(blind, "COLUMN OUTLINE", closed=True)
        _hatch(v, blind, "AR-CONC", 1.5, "COLUMN OUTLINE")
        v.text(f"{BLINDING}mm Blinding", xc + B / 2 + 110, Y(ft - pad.h - BLINDING / 2), COLUMN_SIZE["note"],
               TextEntityAlignment.MIDDLE_LEFT, "0", style="Times New Roman")
        v.dim((X(DIM_X), Y(ft - pad.h)), (X(DIM_X), Y(ft)), 0, vertical=True, house="col", layer="0")
        _level(v, bl + 22, Y(ft), f"{ft / 1000:+.2f}")
    # the column's faces, continuous from its foot to its top
    top = segs[-1]["yt"]
    v.line((xl, Y(ft)), (xl, Y(top)), "COLUMN OUTLINE")
    v.line((xr, Y(ft)), (xr, Y(top)), "COLUMN OUTLINE")
    if not pad:                                          # standing on a floor: that floor as a band
        sg = segs[0]
        v.line((bl, Y(ft)), (br, Y(ft)), "COLUMN OUTLINE")
        v.line((bl, Y(ft - 450)), (xl, Y(ft - 450)), "COLUMN OUTLINE")
        v.line((xr, Y(ft - 450)), (br, Y(ft - 450)), "COLUMN OUTLINE")
        _band_break(v, bl, Y(ft - 450), Y(ft), False)
        _band_break(v, br, Y(ft - 450), Y(ft), True)
        _level(v, bl + 22, Y(ft), f"{ft / 1000:+.2f}")
    inset = c + segs[0]["ldia"] + segs[0]["dia"] / 2
    for i, sg in enumerate(segs):
        yb, yt, bd = sg["yb"], sg["yt"], sg["bd"]
        dia, lp = sg["dia"], sg["lap"]
        crank = CRANK * dia
        # the floor over the segment
        if sg["kind"] == "ground":                       # the ground floor slab at the DPC: closed ends, its mat
            v.line((bl, Y(yt)), (br, Y(yt)), "COLUMN OUTLINE")
            v.line((bl, Y(yt - bd)), (xl, Y(yt - bd)), "COLUMN OUTLINE")
            v.line((xr, Y(yt - bd)), (br, Y(yt - bd)), "COLUMN OUTLINE")
            v.line((bl, Y(yt - bd)), (bl, Y(yt)), "COLUMN OUTLINE")
            v.line((br, Y(yt - bd)), (br, Y(yt)), "COLUMN OUTLINE")
            v.line((bl, Y(yt - 30)), (xl, Y(yt - 30)), "REINFORCEMENT")
            v.line((xr, Y(yt - 30)), (br, Y(yt - 30)), "REINFORCEMENT")
            _level(v, bl + 22, Y(yt), f"{yt / 1000:+.2f}", above="DPC")
            if dpc > 0 and yb < 0:                       # natural ground, the fill under the slab beside the column
                v.line((bl + 13, Y(0)), (xl, Y(0)), "text")
                mid = (0 + yt - bd) / 2
                _hatch(v, [(bl + 13, Y(mid)), (xl, Y(mid)), (xl, Y(yt - bd)), (bl + 13, Y(yt - bd))], "GRAVEL", 100.0, "text")
                _hatch(v, [(bl + 13, Y(0)), (xl, Y(0)), (xl, Y(mid)), (bl + 13, Y(mid))], "EARTH", 180.0, "text")
                _level(v, bl - 205, Y(0), "+0.00", above="NGL")
            v.dim((X(DIM_X), Y(yb)), (X(DIM_X), Y(yt - bd)), 0, vertical=True, house="col", layer="0")
        else:
            v.line((bl, Y(yt)), (br, Y(yt)), "COLUMN OUTLINE")
            v.line((bl, Y(yt - bd)), (xl, Y(yt - bd)), "COLUMN OUTLINE")
            v.line((xr, Y(yt - bd)), (br, Y(yt - bd)), "COLUMN OUTLINE")
            _band_break(v, bl, Y(yt - bd), Y(yt), False)
            _band_break(v, br, Y(yt - bd), Y(yt), True)
            _level(v, bl + 22, Y(yt), f"{yt / 1000:+.2f}")
            v.dim((X(DIM_X), Y(yb)), (X(DIM_X), Y(yt)), 0, vertical=True, house="col", layer="0")
        # the kicker at the segment's foot
        if sg["kicker"]:
            kick = [(xl, Y(yb)), (xr, Y(yb)), (xr, Y(yb + KICKER)), (xl, Y(yb + KICKER))]
            v.pline(kick, "0", closed=True)
            _hatch(v, kick, "AR-CONC", 5.0, "COLUMN OUTLINE")
            v.text(f"{KICKER}mm Kicker", xr + 24, Y(yb + KICKER / 2), COLUMN_SIZE["note"], TextEntityAlignment.MIDDLE_LEFT,
                   "0", style="Times New Roman")
        # the bars: one line, near the left face; lapped bars cranked through the floor over them
        xb = xl + inset
        if sg["kind"] == "ground":
            it = sg["starter"]
            y0 = ft - pad.h + basis.cover_foundation
            pts = [(xb - STARTER_FOOT, Y(y0)), (xb, Y(y0)), (xb, Y(yt - bd)), (xb + crank, Y(yt)), (xb + crank, Y(yt + lp))]
        elif sg["top"]:
            it = sg["main"]
            pts = [(xb, Y(yb + 2 * KICKER)), (xb, Y(yt - 50)), (xr - inset, Y(yt - 50))]
        else:
            it = sg["main"]
            pts = [(xb, Y(yb + 2 * KICKER)), (xb, Y(yt - bd)), (xb + crank, Y(yt)), (xb + crank, Y(yt + lp))]
        v.pline(pts, "REINFORCEMENT")
        if not sg["top"]:                                # the lap above the floor, dimensioned beside the column
            v.dim((xl + LAP_X, Y(yt)), (xl + LAP_X, Y(yt + lp)), 0, vertical=True, house="col", layer="0")
        # the label: across the column to the bars of the far face, arrows at both
        yl = Y(yb + (yt - yb) * (0.42 if sg["kind"] == "ground" else 0.72))
        xf = xr - inset
        v.line((xf, yl - 77), (xf, yl + 78), "REINFORCEMENT")
        v.pline([(xf, yl), (xl + CALL_X, yl)], "Call out")
        _arrow_at(v, (xb, yl), (xf, yl), 60)
        _arrow_at(v, (xf, yl), (xb, yl), 60)
        v.text(_label(it["n"], it["bar"]), xl + CALL_X, yl + 20, COLUMN_SIZE["bar_label"], TextEntityAlignment.BOTTOM_LEFT,
               "CALLOUT TEXT", style="TEXT", colour=7)
        # links: the first and the last drawn, the zone dimensioned right of the column, a line per mark
        for yy in (sg["first"], sg["last"]):
            v.line((xl + 10, Y(yy)), (xr - 6, Y(yy)), "REINFORCEMENT")
        zones = [(sg["link"], sg["link"]["n"])]
        if sg.get("tie"):
            zones.append((sg["tie"], sg["tie"]["zone_n"]))
        for n_z, (it_z, count) in enumerate(zones):
            kind = "R" if it_z.get("kind") == "R" else "T"
            label = f"{count}{kind}{it_z['dia']}-{it_z['bar'].mark}-{sg['sp']}"
            xd = xr + LINK_X[min(n_z, 1)] + max(n_z - 1, 0) * 240
            v.dim((xd, Y(sg["first"])), (xd, Y(sg["last"])), 0, vertical=True, text=label, house="col", layer="0")
        if sg["kind"] == "storey":
            ym = Y((yb + yt) / 2)
            _section_mark(v, xl, ym, sg["name"], left=True)
            _section_mark(v, xr, ym, sg["name"], left=False)
            v.text(f"{int(sg['w'])} x {int(sg['d'])} mm", xr + 84, Y(yb + 260), COLUMN_SIZE["size"],
                   TextEntityAlignment.BOTTOM_LEFT, "0", rot=90, style="Times New Roman")
    # the title under the footing, then the sections, one per storey, from the lowest
    xc = (xl + xr) / 2
    yt_ = Y(y_foot) - 150
    for n_line, line in enumerate((f"Column {plan['n']}", f"{len(plan['refs'])} No Thus")):
        v.text(line, xc, yt_ - n_line * 1.25 * COLUMN_SIZE["title"] * s, COLUMN_SIZE["title"], TextEntityAlignment.TOP_CENTER,
               "0", style="Times New Roman")
    refs = plan["refs"]
    at = ", ".join(refs[:6]) + (f" +{len(refs) - 6}" if len(refs) > 6 else "")
    v.text(at, xc, yt_ - 2.6 * COLUMN_SIZE["title"] * s, COLUMN_SIZE["note"], TextEntityAlignment.TOP_CENTER, "0",
           style="Times New Roman")
    y = yt_ - title_room
    for sg in segs:
        if sg["kind"] != "storey":
            continue
        y -= sg["w"]
        _section(v, xc - sg["d"] / 2, y, sg, c)
        y -= 400


def _rounded_path(v, pts, r, layer):
    """A bar bent round corners of radius r (local mm), as one polyline."""
    out = [(pts[0][0], pts[0][1], 0.0)]
    for a, b, q in zip(pts, pts[1:], pts[2:]):
        l1 = math.hypot(b[0] - a[0], b[1] - a[1]) or 1.0
        l2 = math.hypot(q[0] - b[0], q[1] - b[1]) or 1.0
        rr = min(r, l1 / 2, l2 / 2)
        p1 = (b[0] - (b[0] - a[0]) / l1 * rr, b[1] - (b[1] - a[1]) / l1 * rr)
        p2 = (b[0] + (q[0] - b[0]) / l2 * rr, b[1] + (q[1] - b[1]) / l2 * rr)
        cross = (b[0] - a[0]) * (q[1] - b[1]) - (b[1] - a[1]) * (q[0] - b[0])
        ang = math.acos(max(-1.0, min(1.0, ((b[0] - a[0]) * (q[0] - b[0]) + (b[1] - a[1]) * (q[1] - b[1])) / (l1 * l2))))
        bulge = math.tan(ang / 4) * (1 if cross > 0 else -1)
        out.append((p1[0], p1[1], bulge))
        out.append((p2[0], p2[1], 0.0))
    out.append((pts[-1][0], pts[-1][1], 0.0))
    v.d.msp.add_lwpolyline([(*v.p(x, y), 0, 0, bl) for x, y, bl in out], format="xyseb", dxfattribs={"layer": layer})


def _section(v, x0, y0, sg, c) -> None:
    """The office's column section, full size, the long side across: outline; the closed link with its hooks and
    the ties round the middle bars; the bars as circles with their mark over and under them; the link's mark on a
    diagonal arrow corner to corner, the tie's on an arrow to its leg; both sides dimensioned; "1A - 1A" under it."""
    d, w, ld, dia = sg["d"], sg["w"], sg["ldia"], sg["dia"]
    v.rect(x0, y0, x0 + d, y0 + w, "COLUMN OUTLINE")
    inset = c + ld + dia / 2
    lo = c + ld / 2
    xa, xb, ya, yb = x0 + lo, x0 + d - lo, y0 + lo, y0 + w - lo
    r = 2 * ld
    hook = 4.6 * ld
    # the closed link: from its hook at the bottom right, round, and back into the core with the other hook
    _rounded_path(v, [(xb - hook, ya + hook), (xb, ya), (xb, yb), (xa, yb), (xa, ya), (xb, ya), (xb - 1.2 * hook, ya + 1.2 * hook)],
                  r, "REINFORCEMENT")
    bx, by = sg["bx"], sg["by"]
    xs = [x0 + inset + (d - 2 * inset) * i / (bx - 1) for i in range(bx)]
    ys = [y0 + inset + (w - 2 * inset) * j / (by - 1) for j in range(by)]
    pos = {(round(x, 1), round(y, 1)) for x in xs for y in (ys[0], ys[-1])} | \
          {(round(x, 1), round(y, 1)) for x in (xs[0], xs[-1]) for y in ys}
    for p in sorted(pos):
        v.circle(p, dia / 2, "REINFORCEMENT", fill=False)
    # ties round the middle bars of the long faces (open to the right, hooked), and across the short faces
    tie_leg = None
    if sg["tx"]:
        rr = dia / 2 + ld / 2
        for x in xs[1:-1]:
            _rounded_path(v, [(x + hook, yb), (x - rr, yb), (x - rr, ya), (x + 0.4 * hook, ya), (x + hook, ya + 0.6 * hook)],
                          r, "REINFORCEMENT")
            tie_leg = tie_leg or (x - rr, (ya + yb) / 2)
    if sg["ty"]:
        rr = dia / 2 + ld / 2
        for y in ys[1:-1]:
            _rounded_path(v, [(xa, y + hook), (xa, y - rr), (xb, y - rr), (xb, y + 0.4 * hook)], r, "REINFORCEMENT")
            tie_leg = tie_leg or ((xa + xb) / 2, y - rr)
    small = 30.0
    mark = sg["main"]["bar"].mark
    for x in xs:
        _plain(v, mark, x, y0 + w + 25, small, "SECTION TEXT", attach=8)
        _plain(v, mark, x, y0 - 25, small, "SECTION TEXT", attach=2)
    for y in ys[1:-1]:
        _plain(v, mark, x0 - 25, y, small, "SECTION TEXT", attach=6)
    # the link's mark on a diagonal, corner to corner, arrows at both ends
    a, b = (xa + 2, ya + 2), (xb - 2, yb - 2)
    v.line(a, b, "Call out")
    _arrow_at(v, a, b, 40)
    _arrow_at(v, b, a, 40)
    ang = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
    t = 0.62
    v.text(sg["link"]["bar"].mark, a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t + 12, 0.7, TextEntityAlignment.BOTTOM_CENTER,
           "CALLOUT TEXT", rot=ang, style="Standard")
    if sg.get("tie") and tie_leg:
        tail = (tie_leg[0] - 86 if sg["tx"] else tie_leg[0], tie_leg[1] if sg["tx"] else tie_leg[1] - 86)
        v.line(tail, tie_leg, "Call out")
        _arrow_at(v, tie_leg, tail, 40)
        v.text(sg["tie"]["bar"].mark, tail[0] - 8, tail[1], 0.7, TextEntityAlignment.MIDDLE_RIGHT, "CALLOUT TEXT", style="Standard")
    v.dim((x0, y0), (x0 + d, y0), -150, house="col_small", layer="CALLOUT TEXT")
    v.dim((x0 + d, y0), (x0 + d, y0 + w), 101, vertical=True, house="col_small", layer="CALLOUT TEXT")
    _mtext(v, f"{sg['name']} - {sg['name']}", x0 + d / 2, y0 - 185, 50, "text", attach=8)


def _plain(v, text, x, y, h, layer, attach=5):
    m = v.d.msp.add_mtext(text, dxfattribs={"layer": layer, "char_height": h, "attachment_point": attach, "style": "Standard"})
    m.set_location(v.p(x, y))


# --- the office's column schedule ------------------------------------------------------------------------------------------

SCHEDULE_COLS = (("COLUMNS", 24.0), ("BM", 10.0), ("SIZE", 11.0), ("No. of\nbars", 12.0), ("No.\nThus", 12.0),
                 ("Total\nNo.", 12.0), ("Length\n(mm)", 16.0), ("FORM", 30.0))
SIZE_W = 16.0
ROW = 7.0
HEAD = 12.0
FOOT_ROW = 6.0


def column_schedule(dwg, plans) -> None:
    """COLUMNS | BM | SIZE | No. of bars | No. Thus | Total No. | Length (mm) | FORM | TOTAL LENGTH (m) by size,
    grouped by column type (marks from 01 in each), then the total length, unit weight and weight of each size,
    and the total weight, in the office's colours (headers red, type names blue)."""
    s = dwg.scale
    cols = SCHEDULE_COLS
    sizes = sorted({10, 16, 20, 25} | {b.dia for p in plans for b in p["reg"].bars})
    sx0 = sum(w for _, w in cols)
    W = sx0 + SIZE_W * len(sizes)
    rows = [(p, b) for p in plans for b in p["reg"].bars]
    totals = {d: sum(b.total * b.length for _, b in rows if b.dia == d) / 1000.0 for d in sizes}
    x0_, y0_, x1_, y1_ = dwg._area
    per_sheet = max(int(((y1_ - y0_) / s - HEAD - 4 * FOOT_ROW - 10) // ROW), 8)
    chunks = [rows[i:i + per_sheet] for i in range(0, len(rows), per_sheet)] or [[]]
    red, blue, value = 1, 5, 7
    txt = COLUMN_SIZE["table_text"]
    for n_chunk, chunk in enumerate(chunks):
        last = n_chunk == len(chunks) - 1
        body = ROW * len(chunk)
        Ht = HEAD + body + (4 * FOOT_ROW if last else 0.0)
        v = dwg.place(W * s, Ht * s, dwg.scale)
        T = lambda y: (Ht - y) * s                      # noqa: E731
        tl = "Quantity Table Line"

        def put(text, x, y, colour, layer="Quantity Table Text", align=TextEntityAlignment.MIDDLE_CENTER):
            v.text(text, x * s, T(y), txt, align, layer, style="Quantity Table Text", colour=colour)
        v.rect(0, 0, W * s, Ht * s, tl)
        x = 0.0
        for name, w in cols:
            parts = name.split("\n")
            for i, part in enumerate(parts):
                put(part, x + w / 2, HEAD / 2 + (i - (len(parts) - 1) / 2) * 3.0, red, "Quantity Table Header")
            x += w
        put("TOTAL LENGTH (m)", sx0 + SIZE_W * len(sizes) / 2, 3.0, red, "Quantity Table Header")
        v.line((sx0 * s, T(6.0)), (W * s, T(6.0)), tl)
        for i, d in enumerate(sizes):
            put(f"Y{d}", sx0 + (i + 0.5) * SIZE_W, 9.0, red, "Quantity Table Header")
        v.line((0, T(HEAD)), (W * s, T(HEAD)), tl)
        y = HEAD
        shown = None
        for p, b in chunk:
            mid = y + ROW / 2
            if p is not shown:
                if shown is not None:
                    v.line((0, T(y)), (cols[0][1] * s, T(y)), tl)
                put(f"COLUMN C{p['n']}", cols[0][1] / 2, mid, blue, "Quantity Table Header")
                shown = p
            vals = (b.mark, str(b.dia), str(b.n_each), str(b.n_members), str(b.total), str(b.length))
            x = cols[0][1]
            for (_name, w), val in zip(cols[1:], vals):
                put(val, x + w / 2, mid, value)
                x += w
            _form(v, b, (x + 3.0) * s, (x + cols[-1][1] - 3.0) * s, T(mid), s)
            i = sizes.index(b.dia)
            put(f"{b.total * b.length / 1000:.2f}", sx0 + (i + 0.5) * SIZE_W, mid, value)
            y += ROW
            v.line((cols[0][1] * s, T(y)), (W * s, T(y)), tl)
        v.line((0, T(y)), (W * s, T(y)), tl)
        x = cols[0][1]
        for _name, w in cols[1:]:                          # column rules through the body
            v.line((x * s, T(0)), (x * s, T(HEAD + body)), tl)
            x += w
        v.line((cols[0][1] * s, T(0)), (cols[0][1] * s, T(HEAD + body)), tl)
        v.line((sx0 * s, T(0)), (sx0 * s, T(Ht)), tl)
        for i in range(1, len(sizes)):
            xx = sx0 + i * SIZE_W
            v.line((xx * s, T(6.0)), (xx * s, T(HEAD + body + (3 * FOOT_ROW if last else 0))), tl)
        if last:
            unit = {d: UNIT_WEIGHT.get(d, round(0.00617 * d * d, 3)) for d in sizes}
            weights = {d: totals[d] * unit[d] for d in sizes}
            for label, vals in (("TOTAL LENGTH (m)", {d: f"{totals[d]:.2f}" for d in sizes}),
                                ("UNIT WEIGHT (kg/m)", {d: f"{unit[d]:g}" for d in sizes}),
                                ("WEIGHT (kg)", {d: f"{weights[d]:.2f}" for d in sizes}), ("TOTAL WEIGHT (kg)", None)):
                mid = y + FOOT_ROW / 2
                put(label, sx0 - 3.0, mid, red, "Quantity Table Header", TextEntityAlignment.MIDDLE_RIGHT)
                if vals:
                    for i, d in enumerate(sizes):
                        put(vals[d], sx0 + (i + 0.5) * SIZE_W, mid, value)
                else:
                    put(f"{sum(weights.values()):.2f}", sx0 + SIZE_W * len(sizes) / 2, mid, value)
                y += FOOT_ROW
                v.line((0 if y >= Ht - 0.01 else sx0 * s, T(y)), (W * s, T(y)), tl)


def _form(v, b, xa, xb, ym, s) -> None:
    """The bar's shape in the FORM column with its lengths: a closed link, a single-leg tie with its hooks, a
    starter with its foot, a bar turned at its top, or a straight bar."""
    lay = "Quantity Table Rebar Line"
    small = COLUMN_SIZE["table_small"]
    A, B = b.dims.get("A", 0), b.dims.get("B", 0)

    def t(val, x, y, al):
        v.text(str(val), x, y, small, al, lay, style="Section Small Text", colour=7)
    cx = (xa + xb) / 2
    if b.shape == "51":
        w, h = 9.0 * s, 3.0 * s
        v.rect(cx - w / 2, ym - h / 2, cx + w / 2, ym + h / 2, lay)
        v.line((cx - w / 2 + 0.2 * s, ym + h / 2 - 0.2 * s), (cx - w / 2 + 1.2 * s, ym + h / 2 - 1.2 * s), lay)
        v.line((cx - w / 2 + 0.6 * s, ym + h / 2), (cx - w / 2 + 1.6 * s, ym + h / 2 - 1.0 * s), lay)
        t(A, cx, ym + h / 2 + 0.3 * s, TextEntityAlignment.BOTTOM_CENTER)
        t(B, cx + w / 2 + 0.5 * s, ym, TextEntityAlignment.MIDDLE_LEFT)
        return
    if b.shape == "99":                                  # a single-leg tie with a 135° hook each end
        w = 9.0 * s
        v.pline([(cx - w / 2 + 1.0 * s, ym - 1.2 * s), (cx - w / 2, ym), (cx + w / 2, ym), (cx + w / 2 - 1.0 * s, ym + 1.2 * s)], lay)
        t(b.dims.get("A", 0), cx, ym - 0.4 * s, TextEntityAlignment.TOP_CENTER)
        return
    y = ym - 0.6 * s
    leg = 2.0 * s
    if b.shape == "11" and b.member == "starter":        # the foot at the bottom, drawn at the left
        v.pline([(xa, y + leg), (xa, y), (xb, y)], lay)
        t(B, xa + 0.4 * s, y + leg * 0.6, TextEntityAlignment.MIDDLE_LEFT)
    elif b.shape == "11":                                # turned into the beams at the top
        v.pline([(xa, y), (xb, y), (xb, y + leg)], lay)
        t(B, xb - 0.4 * s, y + leg * 0.6, TextEntityAlignment.MIDDLE_RIGHT)
    else:
        v.line((xa, y), (xb, y), lay)
    t(A, cx, y + 0.3 * s, TextEntityAlignment.BOTTOM_CENTER)
