"""Oracle Studio — Foundation Details

Purpose:
    Draws the foundation drawing from the foundation design (oracle.studio.detailing.foundation_design), set out as
    the office's own foundation drawing (sample_details_dwg/pad-with-strip-foundation-drawing-including-sections-and-
    BBS.dwg):
      - "FOUNDATION DETAILS" across the top, and the FOUNDATION LAYOUT: the grid with bubbles and bay dimensions all
        round, every pad with its base type ("BT1") and its size dimensioned, the columns with their marks, the
        strips under the walls with the walls on them, the BRC mesh of the ground floor slab in each bay, the
        section marks; and, as the design needs them, combined footings, strap and ground beams, the raft (with its
        thickenings under the columns) or the pile caps with their piles;
      - SECTION A-A (B-B, ...) through each strip type: the strip on its blinding, the blockwall to the ground
        floor, the slab on its hardcore with its BRC mesh, the levels;
      - each base type in plan (one bar each way drawn, with its distribution line, "6Y10-01-200B") and in section
        under it (the U-bars, the bars cut, the column stub with its starter, "see column details for starter
        bars"), titled "BASE TYPE 1, / 6 No thus";
      - combined footings, strap and ground beams, the raft and the pile caps in the same manner;
      - the "PAD FOOTINGS QUANTITY" table: NO, SIZE, QUA, LENGTH (mm), TOTAL (m), FORM, then the length and weight of
        each size and the total weight.

Role in Oracle:
    One of Studio's detail drawings; the footing under each column (its depth) also sets the column starters.

Dependencies:
    oracle.studio.detailing.foundation_design, rules, sheet, style, bbs.

Consumers:
    oracle.studio.detailing.run, column, tests.

Status:
    Oracle Studio (detailing).
"""

from __future__ import annotations

import math

from ezdxf.enums import TextEntityAlignment

from .bbs import write_csv
from .foundation_design import (Combined, Foundations, GroundBeam, Pad, PileCap, Raft, Strip,  # noqa: F401
                                design_foundations, design_pad, pile_spec)
from .rules import Register, anchorage, lapped_lengths, link_kind, up25
from .sheet import PAPER, Drawing, general_notes
from .style import SIZE, UNIT_WEIGHT

KICKER = 50
BLINDING = 50
SLAB = 150                       # the ground floor slab, on its hardcore (the office's section A-A)
HARDCORE = 150
MESH = "A142"                    # its BRC mesh
STUB = 450                       # the column stub drawn on a footing section
DETAIL_SCALE = 25

# model sizes (mm) of the text in the details at 1:25, from the office's sample
LABEL = 62.0                     # bar labels "6Y10-01-200B"
NOTE = 70.0                      # notes "see column details for starter bars"
TITLE = 100.0                    # "BASE TYPE 1,"
DIMTXT = 2.0                     # printed


def design_all_pads(project, results, basis) -> list:
    """Every column's base (what it stands on and how deep): for the column starters."""
    return design_foundations(project, results, basis).pads


def label(n: int, bar, s: int, face: str = "B") -> str:
    """The office's foundation bar label: number, Y and size, mark, spacing, face: "6Y10-01-200B"."""
    return f"{n}Y{bar.dia}-{bar.mark}-{s}{face}" if s else f"{n}Y{bar.dia}-{bar.mark}{face}"


def _ec2(basis) -> bool:
    from ..codes import code_of
    return code_of(basis) == "ec2"


def _aci(basis) -> bool:
    from ..codes import code_of
    return code_of(basis) == "aci318"


def detail_foundations(project, results, basis, out_dir, pads=None, number: str = "S-101", fd=None) -> dict:
    fd = fd if fd is not None else design_foundations(project, results, basis)
    pads = fd.pads
    sys_notes = {
        "pads": "Pad footings under the columns and plain concrete strip footings under the ground-floor walls"
                + (", with combined footings where pads would crowd one another" if fd.combined else "")
                + (", strap footings on the site boundary" if any(b.kind == "strap" for b in fd.beams) else "") + ".",
        "raft": "A raft under the whole building, designed as an inverted flat slab ("
                + ("EN 1992-1-1, punching cl 6.4" if _ec2(basis) else "ACI 318-19, direct design method cl 8.10, "
                   "two-way shear cl 22.6" if _aci(basis) else "BS 8110 cl 3.7") + ")"
                + (", thickened under the columns" if fd.raft is not None and fd.raft.drop else "") + ".",
        "piles": "Piles with pile caps (" + ("EN 1992-1-1" if _ec2(basis) else "ACI 318-19 cl 13.4" if _aci(basis)
                                            else "BS 8110 cl 3.11.4") + "). "
                 + pile_spec(basis) + ".",
    }
    dwg = Drawing("Foundation layout and details", project.sheet.source.stem, number, info=getattr(project, "info", None),
                  scale=100, notes=general_notes(basis, [
                      sys_notes[fd.system],
                      f"Footings designed for the STAAD.Pro support reactions and an allowable bearing pressure of "
                      f"{basis.bearing:g} kN/m²; the engineer is to confirm the bearing pressure on site before concreting.",
                      f"Top of footings {basis.foundation_depth:.3f} m below the ground floor. {BLINDING} mm C15 blinding "
                      "under all footings.",
                      f"Ground floor slab {SLAB} mm thick with BRC mesh type {MESH}, on {HARDCORE} mm hardcore on well "
                      "compacted earth filling.",
                      "Column starters: see the column details (S-301) for the starter bars and their links.",
                      "Bar labels: number, Y (high yield) and size, mark, spacing, face (B bottom, T top): 6Y10-01-200B.",
                  ]), scale_text=f"AS NOTED AT A1 (DETAILS 1:{DETAIL_SCALE})")
    reg = Register()
    try:
        from .column import column_types
        ctypes = column_types(project, results)
    except Exception:                                   # noqa: BLE001 - the marks are a nicety
        ctypes = {}
    sections = _strip_sections(fd)
    _layout(dwg, project, fd, ctypes, sections)
    dwg.use_scale(DETAIL_SCALE)
    for letter, group in sections:
        _section_strip(dwg, project, letter, group, reg, basis)
    if fd.system == "pads":
        types: dict = {}
        for p in pads:
            if p.kind == "pad":
                types.setdefault(p.type, []).append(p)
        for t in sorted(types, key=lambda s: int(s[2:])):
            _base_type(dwg, t, types[t], reg, basis)
        for cf in fd.combined:
            _combined_detail(dwg, cf, reg, basis)
    elif fd.system == "raft":
        _raft_detail(dwg, fd.raft, pads, reg, basis)
    else:
        ctypes_: dict = {}
        for c in fd.caps:
            ctypes_.setdefault(c.type, []).append(c)
        for t in sorted(ctypes_, key=lambda s: int(s[2:])):
            _cap_detail(dwg, t, ctypes_[t], reg, basis)
    btypes: dict = {}
    for b in fd.beams:
        btypes.setdefault(b.type, []).append(b)
    for t in sorted(btypes):
        _beam_detail(dwg, t, btypes[t], reg, basis)
    title = {"pads": "PAD FOOTINGS QUANTITY", "raft": "RAFT QUANTITY", "piles": "PILE CAPS QUANTITY"}[fd.system]
    if reg.bars:
        quantity_table(dwg, reg, title)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{number} Foundation details.dxf"
    dwg.finish(path)
    csv = write_csv(reg, out_dir / f"{number} Foundation bar schedule.csv")
    notes = list(dict.fromkeys(fd.notes))
    from .rebar3d import foundation_sets
    return {"dxf": path, "csv": csv, "sheets": len(dwg.sheets), "bars": len(reg.bars), "mass": reg.total_mass(), "notes": notes,
            "system": fd.system, "rebar": foundation_sets(fd, reg, basis, number),
            "pads": [{"ref": p.ref, "type": p.type, "kind": p.kind, "B": p.B, "Ly": p.Ly or p.B, "h": p.h,
                      "bars": f"Y{p.dia}-{p.spacing}", "gk": round(p.gk), "qk": round(p.qk), "nu": round(p.nu),
                      "p_serv": p.p_serv, "ok": p.ok, "calc": p.calc, "problems": p.problems} for p in pads]}


# --- small helpers ----------------------------------------------------------------------------------------------------------

def _t(v, text, x, y, h_model, align=TextEntityAlignment.BOTTOM_LEFT, layer="Concrete", style="NOTE", rot=0.0, colour=None):
    """Text sized as the office's model text (mm) whatever the sheet's scale."""
    v.text(text, x, y, h_model / v.d.scale, align, layer, rot=rot, style=style, colour=colour)


def _arrow(v, tip, ux, uy, size, layer="text"):
    """An open arrowhead at `tip` pointing along (ux, uy)."""
    bx, by = tip[0] - ux * size, tip[1] - uy * size
    w = size * 0.35
    v.line(tip, (bx - uy * w, by + ux * w), layer)
    v.line(tip, (bx + uy * w, by - ux * w), layer)


def _span_line(v, a, b, cross, colour_mark=6):
    """The distribution of a set of bars: a line from the first bar to the last, with arrows and stops at its ends,
    and a circle where it crosses the bar drawn."""
    L = math.hypot(b[0] - a[0], b[1] - a[1]) or 1.0
    ux, uy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
    v.line(a, b, "text")
    k = v.d.scale
    for tip, sgn in ((a, -1), (b, 1)):
        _arrow(v, tip, ux * sgn, uy * sgn, 1.0 * k)
        v.line((tip[0] - uy * 0.9 * k, tip[1] + ux * 0.9 * k), (tip[0] + uy * 0.9 * k, tip[1] - ux * 0.9 * k), "text")
    v.d.msp.add_circle(v.p(*cross), 0.35 * k, dxfattribs={"layer": "Rebar Label", "color": colour_mark})


def _break(v, x, y, w):
    """The break line across a column stub, with its flats either side."""
    k = v.d.scale
    v.pline([(x - w / 2 - 1.2 * k, y), (x - 0.5 * k, y), (x - 0.2 * k, y + 0.8 * k), (x + 0.2 * k, y - 0.8 * k),
             (x + 0.5 * k, y), (x + w / 2 + 1.2 * k, y)], "Break Line")


def _level(v, x, y, value, word=None):
    """A level as the office marks it on the foundation sections: an open green triangle on the level, a line, the
    figure over it (and NGL before it)."""
    k = v.d.scale
    s = 0.9 * k
    v.d.msp.add_lwpolyline([v.p(x - s, y + 1.4 * s), v.p(x + s, y + 1.4 * s), v.p(x, y), v.p(x - s, y + 1.4 * s)],
                           dxfattribs={"layer": "DIMENSION", "color": 3})
    v.d.msp.add_line(v.p(x - s, y + 1.4 * s), v.p(x + 5 * k, y + 1.4 * s), dxfattribs={"layer": "DIMENSION", "color": 3})
    _t(v, value, x - s, y + 1.6 * s, 55.0, layer="DIMENSION", style="Romans", colour=7)
    if word:
        _t(v, word, x - 1.6 * s, y + 1.6 * s, 55.0, TextEntityAlignment.BOTTOM_RIGHT, layer="DIMENSION", style="Romans", colour=7)


def _dim(v, a, b, off, vertical=False):
    v.dim(a, b, off, vertical=vertical, house=True, layer="DIMENSION")


def _lvl(value: float) -> str:
    return f"{value:+.3f}" if abs(value) > 1e-6 else "0.00"


# --- the layout -------------------------------------------------------------------------------------------------------------

def _strip_sections(fd) -> list:
    """[(letter, strips)]: a section through each strip type, A-A, B-B, ..."""
    groups: dict = {}
    for s in fd.strips:
        groups.setdefault(s.type, []).append(s)
    return [(chr(ord("A") + k), groups[t]) for k, t in enumerate(sorted(groups, key=lambda q: int(q[2:])))]


def _sheet_title(dwg, text: str) -> None:
    """The sheet's title in large green bold capitals across the top, as the office heads its detail sheets."""
    s = dwg.scale
    x0, _y0, x1, _y1 = dwg._area
    v = dwg.place(x1 - x0 - 1, 20.0 * 1.4 * s, dwg.scale)
    v.text(text, (x1 - x0) / 2, 20.0 * 0.2 * s, 20.0, TextEntityAlignment.BOTTOM_CENTER, "G-ANNO-TEXT", style="Arial_B",
           colour=3)


def _layout(dwg, project, fd: Foundations, ctypes: dict, sections: list) -> None:
    g = project.grid
    pads = fd.pads
    xs = [a.pos for a in g.v]
    ys = [a.pos for a in g.h]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    for p in pads:                                       # footings may reach past the outer grid lines
        r = (p.cx - p.B / 2, p.cy - (p.Ly or p.B) / 2, p.cx + p.B / 2, p.cy + (p.Ly or p.B) / 2)
        x0, y0, x1, y1 = min(x0, r[0]), min(y0, r[1]), max(x1, r[2]), max(y1, r[3])
    if fd.raft:
        x0, y0, x1, y1 = min(x0, fd.raft.x0), min(y0, fd.raft.y0), max(x1, fd.raft.x1), max(y1, fd.raft.y1)
    for c in fd.caps:
        x0, y0, x1, y1 = min(x0, c.x0), min(y0, c.y0), max(x1, c.x1), max(y1, c.y1)
    band = 30.0                                          # printed mm round the footings: dims, bubbles
    W0, H0 = x1 - x0, y1 - y0
    sc = dwg.fit_scale(W0 + 2 * band * 100, H0 + 2 * band * 100 + 60 * 100, (50, 100, 125, 150, 200, 250))
    dwg.use_scale(sc)
    _sheet_title(dwg, "FOUNDATION DETAILS")
    dwg.break_row()
    k = sc
    B_ = band * k
    W, H = W0 + 2 * B_, H0 + 2 * B_
    below = 16 * k
    v = dwg.place(W, H + below, sc)
    v.oy += below * v.f
    X = lambda x: x - x0 + B_                    # noqa: E731
    Y = lambda y: y - y0 + B_                    # noqa: E731
    r = SIZE["grid_bubble_r"] * k
    dim_off = 10.0 * k
    bub = 20.0 * k
    for a in g.v:
        v.line((X(a.pos), Y(y0) - bub + r), (X(a.pos), Y(y1) + bub - r), "Axis Line(Dir 1)")
        for yy in (Y(y1) + bub, Y(y0) - bub):
            v.circle((X(a.pos), yy), r, "S-GRID-IDEN", fill=False)
            v.text(a.label, X(a.pos), yy, SIZE["grid_text"], TextEntityAlignment.MIDDLE_CENTER, "S-GRID-IDEN", style="Arial_1",
                   colour=1)
    for a in g.h:
        v.line((X(x0) - bub + r, Y(a.pos)), (X(x1) + bub - r, Y(a.pos)), "Axis Line(Dir 1)")
        for xx in (X(x0) - bub, X(x1) + bub):
            v.circle((xx, Y(a.pos)), r, "S-GRID-IDEN", fill=False)
            v.text(a.label, xx, Y(a.pos), SIZE["grid_text"], TextEntityAlignment.MIDDLE_CENTER, "S-GRID-IDEN", style="Arial_1",
                   colour=1)
    for ax_, bx_ in zip(g.v, g.v[1:]):
        for yy, off in ((Y(y1), dim_off), (Y(y0), -dim_off)):
            v.dim((X(ax_.pos), yy), (X(bx_.pos), yy), off, house=True, layer="CALLOUT TEXT")
    for ay_, by_ in zip(g.h, g.h[1:]):
        for xx, off in ((X(x1), dim_off), (X(x0), -dim_off)):
            v.dim((xx, Y(ay_.pos)), (xx, Y(by_.pos)), off, vertical=True, house=True, layer="CALLOUT TEXT")
    # the ground floor slab's mesh in each bay with slab
    if project.levels and fd.system != "raft":
        from ..ga import _bays
        bays = _bays(g)
        for name in project.levels[0].ga.slabs:
            if name in bays:
                i, j = bays[name]
                if min(g.v[i + 1].pos - g.v[i].pos, g.h[j + 1].pos - g.h[j].pos) < 1500:
                    continue
                mx, my = (g.v[i].pos + g.v[i + 1].pos) / 2, (g.h[j].pos + g.h[j + 1].pos) / 2
                _mesh_mark(v, X(mx), Y(my), k)
    # strips: their edges (green) and the wall on them (yellow)
    for s in fd.strips:
        (ax, ay), (bx, by) = s.a, s.b
        hw, ww = s.B / 2, 112.5
        for off, layer, col in ((-hw, "FOOTING OUTLINE", 3), (hw, "FOOTING OUTLINE", 3), (-ww, "BLOCK WALL", 2), (ww, "BLOCK WALL", 2)):
            if s.axis == "x":
                a_, b_ = (X(ax), Y(ay) + off), (X(bx), Y(ay) + off)
            else:
                a_, b_ = (X(ax) + off, Y(ay)), (X(ax) + off, Y(by))
            v.d.msp.add_line(v.p(*a_), v.p(*b_), dxfattribs={"layer": layer, "color": col, "linetype": "CONTINUOUS"})
    # ground beams: straps and ties
    for gb in fd.beams:
        hw = gb.width / 2
        horiz = abs(gb.a[1] - gb.b[1]) < 1
        for off in (-hw, hw):
            if horiz:
                a_, b_ = (X(gb.a[0]), Y(gb.a[1]) + off), (X(gb.b[0]), Y(gb.b[1]) + off)
            else:
                a_, b_ = (X(gb.a[0]) + off, Y(gb.a[1])), (X(gb.b[0]) + off, Y(gb.b[1]))
            v.d.msp.add_line(v.p(*a_), v.p(*b_), dxfattribs={"layer": "Beams", "color": 2})
        mx, my = X((gb.a[0] + gb.b[0]) / 2), Y((gb.a[1] + gb.b[1]) / 2)
        v.text(gb.type, mx + (0 if horiz else hw + 0.8 * k), my + (hw + 0.8 * k if horiz else 0), 1.65,
               TextEntityAlignment.BOTTOM_CENTER if horiz else TextEntityAlignment.MIDDLE_LEFT, "Foundation Name", style="Column Label")
    if fd.raft is not None:
        rf = fd.raft
        v.rect(X(rf.x0), Y(rf.y0), X(rf.x1), Y(rf.y1), "Pad Base")
        v.text(f"RAFT {rf.h} THICK", X((rf.x0 + rf.x1) / 2), Y(rf.y0) + 3 * k, 2.5, TextEntityAlignment.MIDDLE_CENTER,
               "Foundation Name", style="Column Label")
        if rf.drop:
            for p in pads:
                d2 = rf.drop / 2
                v.d.msp.add_lwpolyline([v.p(X(p.x) - d2, Y(p.y) - d2), v.p(X(p.x) + d2, Y(p.y) - d2), v.p(X(p.x) + d2, Y(p.y) + d2),
                                        v.p(X(p.x) - d2, Y(p.y) + d2)], close=True,
                                       dxfattribs={"layer": "FOOTING OUTLINE", "color": 6})
            v.text(f"RAFT THICKENED TO {rf.drop_h} UNDER THE COLUMNS ({rf.drop} SQUARE)", X((rf.x0 + rf.x1) / 2),
                   Y(rf.y0) + 6 * k, 1.8, TextEntityAlignment.MIDDLE_CENTER, "Foundation Name", style="Column Label")
    for cf in fd.combined:
        v.d.msp.add_lwpolyline([v.p(X(cf.x0), Y(cf.y0)), v.p(X(cf.x1), Y(cf.y0)), v.p(X(cf.x1), Y(cf.y1)), v.p(X(cf.x0), Y(cf.y1))],
                               close=True, dxfattribs={"layer": "Pad Base", "color": 6})
        v.text(cf.name, X(cf.x1) - 0.6 * k, Y(cf.y0) + 0.6 * k, 1.65, TextEntityAlignment.BOTTOM_RIGHT, "Foundation Name",
               style="Column Label")
        _dim(v, (X(cf.x0), Y(cf.y1)), (X(cf.x1), Y(cf.y1)), 2.5 * k)
        _dim(v, (X(cf.x1), Y(cf.y0)), (X(cf.x1), Y(cf.y1)), 2.5 * k, vertical=True)
    for cp in fd.caps:
        v.d.msp.add_lwpolyline([v.p(X(cp.x0), Y(cp.y0)), v.p(X(cp.x1), Y(cp.y0)), v.p(X(cp.x1), Y(cp.y1)), v.p(X(cp.x0), Y(cp.y1))],
                               close=True, dxfattribs={"layer": "Pad Base", "color": 6})
        for px, py in cp.piles:
            v.d.msp.add_circle(v.p(X(px), Y(py)), 225.0 if cp.n > 1 else (cp.x1 - cp.x0) * 0.3,
                               dxfattribs={"layer": "FOOTING OUTLINE", "color": 6})
        v.text(cp.type, X(cp.x1) - 0.6 * k, Y(cp.y0) + 0.6 * k, 1.65, TextEntityAlignment.BOTTOM_RIGHT, "Foundation Name",
               style="Column Label")
    for p in pads:
        if p.kind == "pad":
            Ly = p.Ly or p.B
            px0, py0, px1, py1 = X(p.cx - p.B / 2), Y(p.cy - Ly / 2), X(p.cx + p.B / 2), Y(p.cy + Ly / 2)
            v.d.msp.add_lwpolyline([v.p(px0, py0), v.p(px1, py0), v.p(px1, py1), v.p(px0, py1)], close=True,
                                   dxfattribs={"layer": "Pad Base", "color": 6})
            v.text(p.type, px1 - 0.6 * k, py0 + 0.6 * k, 1.65, TextEntityAlignment.BOTTOM_RIGHT, "Foundation Name",
                   style="Column Label")
            _dim(v, (px0, py1), (px1, py1), 2.5 * k)
            _dim(v, (px1, py0), (px1, py1), 2.5 * k, vertical=True)
        cb, ch = p.col
        cx, cy = X(p.x), Y(p.y)
        pts = [(cx - cb / 2, cy - ch / 2), (cx + cb / 2, cy - ch / 2), (cx + cb / 2, cy + ch / 2), (cx - cb / 2, cy + ch / 2)]
        v.pline(pts, "Columns", closed=True)
        hatch = v.d.msp.add_hatch(color=3, dxfattribs={"layer": "Columns"})
        hatch.paths.add_polyline_path([v.p(*q) for q in pts], is_closed=True)
        mark = ctypes.get(p.ref)
        if mark:
            v.text(mark, cx + cb / 2 + 0.5 * k, cy + ch / 2 + 0.5 * k, SIZE["column_mark"], TextEntityAlignment.BOTTOM_LEFT,
                   "0", style="Times New Roman", colour=7)
    # the section marks: one across a strip of each type
    for letter, group in sections:
        s = max(group, key=lambda q: q.length)
        mx, my = (s.a[0] + s.b[0]) / 2, (s.a[1] + s.b[1]) / 2
        L = s.B / 2 + 18 * k
        if s.axis == "x":
            ends = ((X(mx), Y(my) - L, 0, -1), (X(mx), Y(my) + L, 0, 1))
        else:
            ends = ((X(mx) - L, Y(my), -1, 0), (X(mx) + L, Y(my), 1, 0))
        (ax_, ay_, _, _), (bx_, by_, _, _) = ends
        v.d.msp.add_line(v.p(ax_, ay_), v.p(bx_, by_), dxfattribs={"layer": "text", "color": 250})
        for ex, ey, ux, uy in ends:
            v.text(letter, ex + ux * 2.2 * k, ey + uy * 2.2 * k, 3.6, TextEntityAlignment.MIDDLE_CENTER, "text", style="TEXT")
    title = {"pads": "FOUNDATION LAYOUT", "raft": "RAFT FOUNDATION LAYOUT", "piles": "PILE CAP LAYOUT"}[fd.system]
    v.text(title, W / 2, -6 * k, SIZE["plan_title"], TextEntityAlignment.MIDDLE_CENTER, "G-ANNO-TEXT", style="Arial_B",
           colour=1)
    v.text(f"SCALE 1:{PAPER * sc} (A3)", W / 2, -12.5 * k, 2.5, TextEntityAlignment.MIDDLE_CENTER, "G-ANNO-TEXT",
           style="Arial_1")


def _mesh_mark(v, x, y, k):
    """The office's mark for the ground floor slab's mesh: a red circle crossed both ways, and its type under it."""
    r = 2.4 * k
    v.d.msp.add_circle(v.p(x, y), r, dxfattribs={"layer": "REINFORCEMENT", "color": 1})
    for i in range(-3, 4):
        o = i * r / 4
        w = math.sqrt(max(r * r - o * o, 0.0))
        v.d.msp.add_line(v.p(x + o, y - w), v.p(x + o, y + w), dxfattribs={"layer": "REINFORCEMENT", "color": 1})
        v.d.msp.add_line(v.p(x - w, y + o), v.p(x + w, y + o), dxfattribs={"layer": "REINFORCEMENT", "color": 1})
    v.text(f"BRC Mesh Type {MESH}", x, y - r - 1.2 * k, 1.1, TextEntityAlignment.MIDDLE_CENTER, "text", style="Standard")


# --- section A-A: a strip under a wall --------------------------------------------------------------------------------------

def _section_strip(dwg, project, letter: str, group: list, reg, basis) -> None:
    """A section through an external wall on its strip: the strip on its blinding, the blockwall up to the ground
    floor, the ground floor slab on hardcore and filling with its mesh, the levels from natural ground."""
    s = group[0]
    k = dwg.scale
    B, h = s.B, s.h
    c = basis.cover_foundation
    ffl = basis.ground_above_ngl * 1000 - SLAB             # the slab's underside (its top is the ground floor)
    # top of the pads: the foundation depth below the ground floor (the DPC), as the column drawing, the STAAD model
    # and the general note set it
    top_ftg = ffl + SLAB - basis.foundation_depth * 1000
    found = top_ftg - 300                                  # the strip founded with the typical pad
    wall_bot = found + h
    slab_len = 2600.0
    left = 1600.0
    W = left + B + slab_len + 30 * k
    depth = ffl + SLAB + 600 - (found - BLINDING) + 14 * k
    v = dwg.place(W, depth + 12 * k, DETAIL_SCALE)
    base = -(found - BLINDING) + 12 * k                     # local y of natural ground
    Y = lambda yy: base + yy                                # noqa: E731
    ox = left                                               # the strip's left face
    xw0, xw1 = ox + B / 2 - 112.5, ox + B / 2 + 112.5
    # blinding, strip
    v.rect(ox - 50, Y(found - BLINDING), ox + B + 50, Y(found), "Concrete")
    v.rect(ox, Y(found), ox + B, Y(wall_bot), "Concrete")
    # the wall from the strip to the ground floor, the slab on it to the inside
    v.pline([(xw0, Y(wall_bot)), (xw0, Y(ffl + SLAB))], "blockwall 225")
    v.pline([(xw1, Y(wall_bot)), (xw1, Y(ffl))], "blockwall 225")
    v.line((xw0, Y(ffl + SLAB)), (xw1 + slab_len, Y(ffl + SLAB)), "Concrete")
    v.line((xw1, Y(ffl)), (xw1 + slab_len, Y(ffl)), "Concrete")
    v.line((xw1, Y(ffl - HARDCORE)), (xw1 + slab_len, Y(ffl - HARDCORE)), "LEADERS")
    v.d.msp.add_line(v.p(xw1 + 60, Y(ffl + SLAB - 30)), v.p(xw1 + slab_len, Y(ffl + SLAB - 30)),
                     dxfattribs={"layer": "REINFORCEMENT", "color": 1})
    _break_v(v, xw1 + slab_len, Y(ffl - HARDCORE), Y(ffl + SLAB))
    # natural ground outside
    v.line((ox - 1400, Y(0)), (xw0, Y(0)), "Concrete")
    # bars of a reinforced strip
    if s.trans:
        dtr, st = s.trans
        nl, dl = s.long
        length = sum(x.length for x in group)
        b_tr = reg.add(f"{s.type} strips", dtr, "21", {"A": h - 2 * c, "B": B - 2 * c, "C": h - 2 * c}, 1,
                       int(length // st) + len(group))
        b_l = None
        for run in group:                               # along each run, in stock lengths lapped a full lap
            for a, b in lapped_lengths(0.0, run.length - 2 * c, dl, basis.fcu):
                bar = reg.add(f"{s.type} strips along", dl, "00", {"A": up25(b - a)}, 1, nl)
                b_l = b_l or bar
        v.pline([(ox + c, Y(wall_bot - c)), (ox + c, Y(found + c)), (ox + B - c, Y(found + c)), (ox + B - c, Y(wall_bot - c))], "BAR")
        for i in range(nl):
            x = ox + c + dl + i * (B - 2 * c - 2 * dl) / max(nl - 1, 1)
            v.circle((x, Y(found + c + dtr + dl / 2)), max(dl / 2, 12), "BAR", fill=False)
        _t(v, f"Y{dtr}-{b_tr.mark}-{st}B", ox + B + 150, Y(found + c), LABEL)
        _t(v, f"{nl}Y{dl}-{b_l.mark} ALONG", ox + B + 150, Y(found + c + 120), LABEL)
    # dimensions
    _dim(v, (ox, Y(found - BLINDING)), (ox + B, Y(found - BLINDING)), -4 * k)
    _dim(v, (ox, Y(found - BLINDING)), (ox, Y(found)), -3 * k, vertical=True)
    _dim(v, (ox, Y(found)), (ox, Y(wall_bot)), -3 * k, vertical=True)
    _dim(v, (xw1, Y(wall_bot)), (xw1, Y(ffl)), 4 * k, vertical=True)
    # levels
    _level(v, ox - 900, Y(0), "0.00", "NGL")
    _level(v, xw1 + 300, Y(ffl + SLAB), _lvl((ffl + SLAB) / 1000))
    _level(v, ox - 300, Y(wall_bot), _lvl(wall_bot / 1000))
    # the grid line on the wall, its bubble over it
    r = SIZE["grid_bubble_r"] * k * 0.6
    gx = (xw0 + xw1) / 2
    v.line((gx, Y(found)), (gx, Y(ffl + SLAB + 500)), "Axis Line(Dir 1)")
    v.circle((gx, Y(ffl + SLAB + 500) + r), r, "S-GRID-IDEN", fill=False)
    v.text(_grid_label(project, s), gx, Y(ffl + SLAB + 500) + r, SIZE["grid_text"] * 0.6, TextEntityAlignment.MIDDLE_CENTER,
           "S-GRID-IDEN", style="Arial_1", colour=1)
    # the build-up, the mesh
    xn = xw1 + slab_len * 0.45
    for i, txt in enumerate((f"{SLAB}mm Thick Concrete Slab", f"{HARDCORE}mm Thick Hardcore", "Well compacted earth filling")):
        yy = Y(ffl - HARDCORE - 120 - i * 1.7 * NOTE)
        _t(v, txt, xn + 60, yy + 0.3 * k, NOTE)
        v.line((xn, yy), (xn + 23 * k, yy), "LEADERS")
    v.line((xn, Y(ffl - HARDCORE - 120 - 2 * 1.7 * NOTE)), (xn, Y(ffl + SLAB + 100)), "LEADERS")
    mx = xw1 + slab_len * 0.4
    v.line((mx, Y(ffl + SLAB - 30)), (mx, Y(ffl + SLAB + 3.5 * k)), "LEADERS")
    v.line((mx, Y(ffl + SLAB + 3.5 * k)), (mx + 12 * k, Y(ffl + SLAB + 3.5 * k)), "LEADERS")
    _t(v, "BRC MESH", mx + 0.4 * k, Y(ffl + SLAB + 3.5 * k) + 0.4 * k, NOTE * 1.3)
    _t(v, f"Type {MESH}", mx + 0.4 * k, Y(ffl + SLAB + 3.5 * k) - 0.5 * k, NOTE * 1.3, TextEntityAlignment.TOP_LEFT)
    _t(v, "225mm blockwall, hollows filled", xw0 - 150, Y((wall_bot + 0) / 2), NOTE, TextEntityAlignment.MIDDLE_RIGHT)
    v.text(f"SECTION {letter}-{letter}", ox + B + slab_len * 0.55, 6.5 * k, 4.2, TextEntityAlignment.MIDDLE_CENTER, "Rebar Label",
           style="Rebar Label")
    v.text(f"{s.type}: {B} x {h} {'PLAIN CONCRETE' if not s.trans else 'REINFORCED'} STRIP, {len(group)} RUNS",
           ox + B + slab_len * 0.55, 2.0 * k, 2.0, TextEntityAlignment.MIDDLE_CENTER, "Rebar Label", style="Rebar Label")


def _grid_label(project, s) -> str:
    """The grid line a strip runs on."""
    g = project.grid
    axes, pos = (g.h, s.a[1]) if s.axis == "x" else (g.v, s.a[0])
    a = min(axes, key=lambda q: abs(q.pos - pos))
    return a.label if abs(a.pos - pos) < 50 else ""


def _break_v(v, x, y0, y1):
    """A break line closing a slab drawn in part."""
    k = v.d.scale
    ym = (y0 + y1) / 2
    v.pline([(x, y0 - 0.6 * k), (x, ym - 0.4 * k), (x + 1.4 * k, ym + 0.1 * k), (x - 1.4 * k, ym - 0.1 * k), (x, ym + 0.4 * k),
             (x, y1 + 0.6 * k)], "Break Line")


# --- a footing in plan and section (base types, combined footings) ----------------------------------------------------------

def _footing(dwg, title: str, sub: str, Lx: float, Ly: float, h: float, cols: list, xbar, ybar, basis, top=None,
             strap=None) -> None:
    """A footing as the office draws a base type: the plan with one bar each way drawn (its distribution line and
    label), the column(s), the chained dimensions under and to the right; the section along x under it, with the
    U-bars, the bars across cut, the column stub with its starter and the note to see the column details; the
    title under. xbar / ybar: (bar, n, spacing) of the bars along x / y; top: (bar, n, spacing) along x at the top."""
    k = dwg.scale
    c = basis.cover_foundation
    note_w = 24 * k
    note_w = max(note_w, 0.55 * TITLE * max(len(title), len(sub)) - Lx / 2)
    W = 150 + Lx + 100 + max(14 * k, note_w - (Lx - max(x for x, _y, _b, _h in cols)))
    T = 13 * k                                          # the title under the section
    S = BLINDING + h + STUB + 2 * k
    G = 17 * k                                          # the plan's dimensions under it
    H = T + S + G + Ly + 3 * k
    v = dwg.place(W, H, DETAIL_SCALE)
    ox = 150.0
    oy = T + S + G                                      # the plan's origin
    # --- plan
    v.rect(ox, oy, ox + Lx, oy + Ly, "Concrete")
    for x, y, cb, ch in cols:
        v.rect(ox + x - cb / 2, oy + y - ch / 2, ox + x + cb / 2, oy + y + ch / 2, "Column Line(D)")
    if strap:
        for x, y, cb, ch, ax_, sgn in strap:
            hw = (ch if ax_ == "x" else cb) / 2
            for o in (-hw, hw):
                if ax_ == "x":
                    v.d.msp.add_line(v.p(ox + x, oy + y + o), v.p(ox + Lx + 4 * k if sgn > 0 else ox - 4 * k, oy + y + o),
                                     dxfattribs={"layer": "Beams", "color": 2})
                else:
                    v.d.msp.add_line(v.p(ox + x + o, oy + y), v.p(ox + x + o, oy + Ly + 4 * k if sgn > 0 else oy - 4 * k),
                                     dxfattribs={"layer": "Beams", "color": 2})
    ret = 0.09 * min(Lx, Ly) + 40
    bar, n, s = xbar
    yb = oy + max(c + 40, 0.13 * Ly)
    v.d.msp.add_lwpolyline([v.p(ox + c, yb + ret), v.p(ox + c, yb), v.p(ox + Lx - c, yb), v.p(ox + Lx - c, yb + ret)],
                           dxfattribs={"layer": "Top Rebar Line", "color": 1})
    xd = ox + 0.12 * Lx
    _span_line(v, (xd, oy + c), (xd, oy + Ly - c), (xd, yb))
    _t(v, label(n, bar, s), xd + 0.5 * k, yb + 0.5 * k, LABEL)
    bar_y, n_y, s_y = ybar
    clear = lambda x: all(abs(x - cx_) > cb_ / 2 + 2.5 * k for cx_, _y, cb_, _h in cols)   # noqa: E731
    xb = ox + next((f * Lx for f in (1 - max(c + 40, 0.16 * Lx) / Lx, 0.5, 0.62, 0.38, 0.75) if clear(f * Lx)),
                   Lx - max(c + 40, 0.16 * Lx))
    v.d.msp.add_lwpolyline([v.p(xb - ret, oy + c), v.p(xb, oy + c), v.p(xb, oy + Ly - c), v.p(xb - ret, oy + Ly - c)],
                           dxfattribs={"layer": "Top Rebar Line", "color": 1})
    yd = oy + 0.82 * Ly
    _span_line(v, (ox + c, yd), (ox + Lx - c, yd), (xb, yd))
    _t(v, label(n_y, bar_y, s_y), xb - 0.5 * k, oy + 0.3 * Ly, LABEL, TextEntityAlignment.BOTTOM_LEFT, rot=90.0)
    if top:
        tb, tn, ts = top
        yt = oy + 0.5 * Ly
        v.d.msp.add_line(v.p(ox + c, yt), v.p(ox + Lx - c, yt), dxfattribs={"layer": "Top Rebar Line", "color": 3})
        above = max(y + ch_ / 2 for _x, y, _b, ch_ in cols)          # clear of the columns, over the bar's line
        _t(v, label(tn, tb, ts, "T"), xb + 0.8 * k, oy + above + 0.4 * k, LABEL, colour=3)
        v.d.msp.add_line(v.p(xb + 1.5 * k, yt), v.p(xb + 1.5 * k, oy + above + 0.3 * k), dxfattribs={"layer": "text", "color": 3})
    # chained dimensions: the column faces, then overall
    xs_ = sorted({0.0, Lx} | {x - cb / 2 for x, _y, cb, _h in cols} | {x + cb / 2 for x, _y, cb, _h in cols})
    ys_ = sorted({0.0, Ly} | {y - ch / 2 for _x, y, _b, ch in cols} | {y + ch / 2 for _x, y, _b, ch in cols})
    xs_ = [q for q in xs_ if -1 <= q <= Lx + 1]
    ys_ = [q for q in ys_ if -1 <= q <= Ly + 1]
    for a, b in zip(xs_, xs_[1:]):
        if b - a > 1:
            _dim(v, (ox + a, oy), (ox + b, oy), -4 * k)
    _dim(v, (ox, oy), (ox + Lx, oy), -9 * k)
    for a, b in zip(ys_, ys_[1:]):
        if b - a > 1:
            _dim(v, (ox + Lx, oy + a), (ox + Lx, oy + b), 4 * k, vertical=True)
    _dim(v, (ox + Lx, oy), (ox + Lx, oy + Ly), 9 * k, vertical=True)
    # --- section along x
    ys0 = T
    bot = ys0 + BLINDING
    top_ = bot + h
    v.rect(ox - 100, ys0, ox + Lx + 100, bot, "Concrete")
    edges = sorted([(x - cb / 2, x + cb / 2) for x, _y, cb, _h in cols])
    pts = [(ox + edges[0][0], top_), (ox, top_), (ox, bot), (ox + Lx, bot), (ox + Lx, top_), (ox + edges[-1][1], top_)]
    v.pline(pts, "Concrete")
    for (a0, a1), (b0, _b1) in zip(edges, edges[1:]):
        v.line((ox + a1, top_), (ox + b0, top_), "Concrete")
    for x, _y, cb, _h in cols:
        v.line((ox + x - cb / 2, top_), (ox + x - cb / 2, top_ + STUB), "Concrete")
        v.line((ox + x + cb / 2, top_), (ox + x + cb / 2, top_ + STUB), "Concrete")
        _break(v, ox + x, top_ + STUB, cb)
        xs_bar = ox + x - cb / 2 + basis.cover_column + 18
        v.d.msp.add_lwpolyline([v.p(xs_bar, top_ + STUB - 30), v.p(xs_bar, bot + c + 2 * bar.dia + 10),
                                v.p(xs_bar - 200, bot + c + 2 * bar.dia + 10)], dxfattribs={"layer": "BAR", "color": 1})
    v.d.msp.add_lwpolyline([v.p(ox + c, top_ - c), v.p(ox + c, bot + c), v.p(ox + Lx - c, bot + c), v.p(ox + Lx - c, top_ - c)],
                           dxfattribs={"layer": "BAR", "color": 1})
    for i in range(n_y):
        x = ox + c + bar_y.dia / 2 + i * (Lx - 2 * c - bar_y.dia) / max(n_y - 1, 1)
        v.d.msp.add_circle(v.p(x, bot + c + bar.dia + bar_y.dia / 2 + 4), max(bar_y.dia / 2, 12),
                           dxfattribs={"layer": "BAR", "color": 1})
    if top:
        v.d.msp.add_line(v.p(ox + c, top_ - c), v.p(ox + Lx - c, top_ - c), dxfattribs={"layer": "BAR", "color": 3})
    xr = ox + max(x + cb / 2 for x, _y, cb, _h in cols)
    for i, txt in enumerate(("see column", "details for", "starter bars")):
        _t(v, txt, xr + 0.6 * k, top_ + STUB - 1.2 * k - i * 1.35 * NOTE, NOTE)
    _dim(v, (ox + Lx + 100, bot), (ox + Lx + 100, top_), 3 * k, vertical=True)
    _dim(v, (ox + Lx + 100, ys0), (ox + Lx + 100, bot), 3 * k, vertical=True)
    _t(v, title, ox + Lx / 2, 6.5 * k, TITLE, TextEntityAlignment.BOTTOM_CENTER, layer="text", style="Arial_1")
    _t(v, sub, ox + Lx / 2, 2.4 * k, TITLE, TextEntityAlignment.BOTTOM_CENTER, layer="text", style="Arial_1")
    return v, ox, oy


def _base_type(dwg, t: str, group: list, reg, basis) -> None:
    """A base type: its U-bars each way (the office's form: legs up the sides to the top cover), one mark for a
    square base (the same bar both ways), two for a rectangular one."""
    p = group[0]
    c = basis.cover_foundation
    Lx, Ly, h, dia, s = p.B, p.Ly or p.B, p.h, p.dia, p.spacing
    leg = h - 2 * c
    bx = reg.add(t, dia, "21", {"A": leg, "B": Lx - 2 * c, "C": leg}, len(group), p.n)
    by = reg.add(t, dia, "21", {"A": leg, "B": Ly - 2 * c, "C": leg}, len(group), p.n_y)
    cols = [(Lx / 2 - p.ex, Ly / 2 - p.ey, p.col[0], p.col[1])]
    strap = []
    for ax_, _l, _e in p.straps:
        x, y = cols[0][0], cols[0][1]
        sgn = 1 if (p.ex < 0 if ax_ == "x" else p.ey < 0) else -1
        strap.append((x, y, p.col[0], p.col[1], ax_, sgn))
    kind = {"rectangular": " (RECTANGULAR)", "eccentric": " (ECCENTRIC)", "strap": " (STRAP FOOTING)"}.get(p.shape, "")
    _footing(dwg, f"BASE TYPE {t[2:]},{kind}", f"{len(group)} No thus", Lx, Ly, h, cols, (bx, p.n, s), (by, p.n_y, s), basis,
             strap=strap)


def _combined_detail(dwg, cf, reg, basis) -> None:
    c = basis.cover_foundation
    Lx, Ly, h = cf.Lx, cf.Ly, cf.h
    leg = h - 2 * c
    db, sb = cf.bottom
    dtr, st = cf.trans
    # bottom bars along the long axis, the transverse ones across it
    if cf.axis == "x":
        (dx_, sx_), (dy_, sy_) = (db, sb), (dtr, st)
    else:
        (dx_, sx_), (dy_, sy_) = (dtr, st), (db, sb)
    nx = int(math.ceil((Ly - 2 * c) / sx_ - 1e-9)) + 1
    ny = int(math.ceil((Lx - 2 * c) / sy_ - 1e-9)) + 1
    bx = reg.add(cf.name, dx_, "21", {"A": leg, "B": Lx - 2 * c, "C": leg}, 1, nx)
    by = reg.add(cf.name, dy_, "21", {"A": leg, "B": Ly - 2 * c, "C": leg}, 1, ny)
    top = None
    if cf.top:
        dt, stp = cf.top
        L, W = (Lx, Ly) if cf.axis == "x" else (Ly, Lx)
        nt = int(math.ceil((W - 2 * c) / stp - 1e-9)) + 1
        bt = reg.add(cf.name + " T", dt, "00", {"A": up25(L - 2 * c)}, 1, nt, note="T")
        top = (bt, nt, stp)
    cols = [(p.x - cf.x0, p.y - cf.y0, p.col[0], p.col[1]) for p in cf.pads]
    _footing(dwg, f"COMBINED FOOTING {cf.name},", f"under {' and '.join(p.ref for p in cf.pads)}"
             , Lx, Ly, h, cols,
             (bx, nx, sx_), (by, ny, sy_), basis, top=top if cf.axis == "x" else None)


# --- ground beams: straps and ties ------------------------------------------------------------------------------------------

def _beam_detail(dwg, t: str, beams: list, reg, basis) -> None:
    """A ground beam type in section: the concrete on its blinding, the top and bottom bars, the link; its labels,
    and its title with the beams it covers."""
    gb = beams[0]
    k = dwg.scale
    c = basis.cover_foundation
    b, h = gb.width, gb.h
    (nt, dt), (nb, db_) = gb.top, gb.bottom
    dl, sl = gb.links
    total = sum(x.length for x in beams)
    run = max(x.length for x in beams)
    an = anchorage(max(dt, db_), basis.fcu)
    bt = reg.add(f"{t} top", dt, "00", {"A": up25(min(run + 2 * an, 11500))}, len(beams), nt, note="T")
    bb = reg.add(f"{t} bottom", db_, "00", {"A": up25(min(run + 2 * an, 11500))}, len(beams), nb)
    bl = reg.add(f"{t} links", dl, "51", {"A": b - 2 * c, "B": h - 2 * c}, 1, int(total // sl) + len(beams), kind=link_kind())
    W = b + 2400
    H = BLINDING + h + 16 * k
    v = dwg.place(W, H, DETAIL_SCALE)
    ox, oy = 600.0, 10 * k
    v.rect(ox - 75, oy, ox + b + 75, oy + BLINDING, "Concrete")
    v.rect(ox, oy + BLINDING, ox + b, oy + BLINDING + h, "Concrete")
    y0, y1 = oy + BLINDING + c, oy + BLINDING + h - c
    v.d.msp.add_lwpolyline([v.p(ox + c, y0), v.p(ox + b - c, y0), v.p(ox + b - c, y1), v.p(ox + c, y1)], close=True,
                           dxfattribs={"layer": "Link Line", "color": 3})
    for n_, d_, y_ in ((nt, dt, y1 - dl - dt / 2), (nb, db_, y0 + dl + db_ / 2)):
        for i in range(n_):
            x = ox + c + dl + d_ / 2 + i * (b - 2 * c - 2 * dl - d_) / max(n_ - 1, 1)
            v.circle((x, y_), d_ / 2, "BAR", fill=True)
    _t(v, label(nt, bt, 0, "T"), ox + b + 250, y1 - dt, LABEL)
    _t(v, label(nb, bb, 0, "B"), ox + b + 250, y0, LABEL)
    _t(v, f"{bl.kind}{dl}-{bl.mark}-{sl} LINKS", ox + b + 250, (y0 + y1) / 2, LABEL)
    _dim(v, (ox, oy + BLINDING), (ox + b, oy + BLINDING), -3 * k)
    _dim(v, (ox, oy + BLINDING), (ox, oy + BLINDING + h), -3 * k, vertical=True)
    kind = "STRAP BEAM" if gb.kind == "strap" else "GROUND BEAM"
    _t(v, f"{kind} {t},", ox + b / 2 + 500, 4.5 * k, TITLE * 0.8, TextEntityAlignment.BOTTOM_CENTER, layer="text", style="Arial_1")
    _t(v, f"{len(beams)} No thus" + (", on 50 compressible board" if gb.kind == "strap" else ""), ox + b / 2 + 500, 1.0 * k,
       TITLE * 0.65, TextEntityAlignment.BOTTOM_CENTER, layer="text", style="Arial_1")


# --- the raft ---------------------------------------------------------------------------------------------------------------

def _raft_detail(dwg, raft, pads, reg, basis) -> None:
    """A typical section through the raft at a column (thickened under it where designed so): the bottom mesh
    (tension under the columns), the top mesh (tension in the spans), the column stub."""
    k = dwg.scale
    c = basis.cover_foundation
    db, sb = raft.bottom
    dt, st = raft.top
    Lx, Ly = raft.x1 - raft.x0, raft.y1 - raft.y0
    marks = {}
    for layer, (dia, sp) in (("B", raft.bottom), ("T", raft.top)):
        for way, span, across in (("x", Lx, Ly), ("y", Ly, Lx)):
            lines = int(math.ceil((across - 2 * c) / sp - 1e-9)) + 1
            for a, b in lapped_lengths(0.0, span - 2 * c, dia, basis.fcu):    # stock lengths lapped a full lap
                bar = reg.add(f"raft {layer} along {way}", dia, "00", {"A": up25(b - a)}, 1, lines,
                              note="T" if layer == "T" else "")
                marks.setdefault(layer, bar)
    if raft.drop:
        dd, sd = raft.drop_bars
        nd = int((raft.drop - 2 * c) // sd) + 1
        marks["D"] = reg.add("raft thickenings", dd, "00", {"A": up25(raft.drop - 2 * c)}, len(pads), 2 * nd)
    h = raft.h
    hd = raft.drop_h or h
    B = 3600.0
    W = B + 4000
    H = BLINDING + hd + STUB + 16 * k
    v = dwg.place(W, H, DETAIL_SCALE)
    ox, oy = 300.0, 10 * k
    top_ = oy + BLINDING + hd
    xc = ox + B / 2
    D = min(raft.drop, B - 600) if raft.drop else 0
    bot_raft = top_ - h
    outline = [(ox, bot_raft), (xc - D / 2, bot_raft), (xc - D / 2, top_ - hd), (xc + D / 2, top_ - hd), (xc + D / 2, bot_raft),
               (ox + B, bot_raft)] if D else [(ox, bot_raft), (ox + B, bot_raft)]
    v.pline(outline, "Concrete")
    v.line((ox, top_), (ox + B, top_), "Concrete")
    v.rect(ox - 75 if not D else xc - D / 2 - 75, top_ - hd - BLINDING, ox + B + 75 if not D else xc + D / 2 + 75, top_ - hd,
           "Concrete")
    _break_v(v, ox, bot_raft, top_)
    _break_v(v, ox + B, bot_raft, top_)
    v.d.msp.add_line(v.p(ox, bot_raft + c), v.p(ox + B, bot_raft + c), dxfattribs={"layer": "BAR", "color": 1})
    v.d.msp.add_line(v.p(ox, top_ - c), v.p(ox + B, top_ - c), dxfattribs={"layer": "BAR", "color": 3})
    if D:
        v.d.msp.add_line(v.p(xc - D / 2 + c, top_ - hd + c), v.p(xc + D / 2 - c, top_ - hd + c), dxfattribs={"layer": "BAR", "color": 1})
        _t(v, f"Y{raft.drop_bars[0]}-{marks['D'].mark}-{raft.drop_bars[1]}B EACH WAY (THICKENING)", xc + D / 2 + 300,
           top_ - hd + c, LABEL)
    p = max(pads, key=lambda q: q.nu)
    cb = p.col[0]
    v.line((xc - cb / 2, top_), (xc - cb / 2, top_ + STUB), "Concrete")
    v.line((xc + cb / 2, top_), (xc + cb / 2, top_ + STUB), "Concrete")
    _break(v, xc, top_ + STUB, cb)
    _t(v, f"Y{db}-{marks['B'].mark}-{sb}B EACH WAY", ox + B + 300, bot_raft + c, LABEL)
    _t(v, f"Y{dt}-{marks['T'].mark}-{st}T EACH WAY", ox + B + 300, top_ - c, LABEL, colour=3)
    for i, txt in enumerate(("see column", "details for", "starter bars")):
        _t(v, txt, xc + cb / 2 + 0.6 * k, top_ + STUB - 1.2 * k - i * 1.35 * NOTE, NOTE)
    _dim(v, (ox + B, bot_raft), (ox + B, top_), 3 * k, vertical=True)
    if D:
        _dim(v, (xc - D / 2, top_ - hd), (xc + D / 2, top_ - hd), -3 * k)
        _dim(v, (xc + D / 2, top_ - hd), (xc + D / 2, top_), 3 * k, vertical=True)
    _t(v, f"RAFT {h} THICK{f', {hd} UNDER THE COLUMNS' if D else ''}: TYPICAL SECTION", ox + B / 2, 4.5 * k, TITLE * 0.8,
       TextEntityAlignment.BOTTOM_CENTER, layer="text", style="Arial_1")


# --- pile caps --------------------------------------------------------------------------------------------------------------

def _cap_detail(dwg, t, caps, reg, basis) -> None:
    """A pile cap type in plan (the piles, the column, the bars each way) and in section (the piles 75 mm into the
    cap, the U-bars, the column stub)."""
    cp = caps[0]
    c = basis.cover_foundation
    k = dwg.scale
    phi = basis.pile_dia
    L, W = cp.x1 - cp.x0, cp.y1 - cp.y0
    dia, s = cp.bars
    nx = int(math.ceil((W - 2 * c) / s - 1e-9)) + 1
    ny = int(math.ceil((L - 2 * c) / s - 1e-9)) + 1
    leg = cp.h - 2 * c
    b1 = reg.add(f"{t}", dia, "21", {"A": leg, "B": L - 2 * c, "C": leg}, len(caps), nx)
    b2 = reg.add(f"{t}", dia, "21", {"A": leg, "B": W - 2 * c, "C": leg}, len(caps), ny)
    p = cp.pads[0]
    cols = [(p.x - cp.x0, p.y - cp.y0, p.col[0], p.col[1])]
    v, ox, oy = _footing(dwg, f"PILE CAP {t[2:]}, {cp.n} PILE{'S' if cp.n > 1 else ''}", f"{len(caps)} No thus", L, W, cp.h,
                         cols, (b1, nx, s), (b2, ny, s), basis)
    for px, py in cp.piles:                              # the piles under it, dashed
        v.d.msp.add_circle(v.p(ox + px - cp.x0, oy + py - cp.y0), phi / 2, dxfattribs={"layer": "FOOTING OUTLINE", "color": 6})


# --- the quantity table -----------------------------------------------------------------------------------------------------

QCOLS = (("NO", 11.0), ("SIZE", 11.0), ("QUA", 11.0), ("LENGTH (mm)", 23.0), ("TOTAL", 21.0), ("FORM", 29.0))
QROW = 5.3
QHEAD = 6.0
QTITLE = 5.0


def quantity_table(dwg, reg, title: str) -> None:
    """The office's "PAD FOOTINGS QUANTITY": NO, SIZE, QUA, LENGTH (mm), TOTAL (m), FORM (the bar's shape with its
    lengths); then SIZE, UNIT WEIGHT (Kg/m), LENGTH (m), T.WEIGHT (Kg) for each size, and the total weight."""
    s = dwg.scale
    W = sum(w for _n, w in QCOLS)
    sizes = sorted({b.dia for b in reg.bars})
    rows = reg.bars
    Ht = QTITLE + 2.0 + QHEAD + QROW * len(rows) + QROW * (len(sizes) + 2)
    v = dwg.place((W + 1.2) * s, (Ht + 1.2) * s, dwg.scale)
    T = lambda y: (Ht + 0.6 - y) * s                    # noqa: E731 - y down from the top, printed mm
    L = lambda x: (x + 0.6) * s                         # noqa: E731
    tl = "Quantity Table Line"
    v.rect(0, 0, (W + 1.2) * s, (Ht + 1.2) * s, tl)
    v.rect(L(0), T(Ht), L(W), T(0), tl)

    def put(text, x, y, align=TextEntityAlignment.MIDDLE_CENTER, layer="Quantity Table Text", h=2.4, colour=7):
        v.text(text, L(x), T(y), h, align, layer, style=layer, colour=colour)
    put(title, W / 2, QTITLE / 2, layer="Quantity Table Title", h=3.2, colour=1)
    v.line((L(0), T(QTITLE)), (L(W), T(QTITLE)), tl)
    v.line((L(0), T(QTITLE + 2.0)), (L(W), T(QTITLE + 2.0)), tl)
    y = QTITLE + 2.0
    x = 0.0
    for name, w in QCOLS:
        put(name, x + w / 2, y + QHEAD / 2, layer="Quantity Table Header")
        x += w
    y += QHEAD
    v.line((L(0), T(y)), (L(W), T(y)), tl)
    totals = {d: 0.0 for d in sizes}
    for b in rows:
        mid = y + QROW / 2
        total = b.total * b.length / 1000.0
        totals[b.dia] += total
        x = 0.0
        for (name, w), val in zip(QCOLS, (str(int(b.mark)), str(b.dia), str(b.total), str(b.length), f"{total:.2f}")):
            put(val, x + w - 1.5, mid, TextEntityAlignment.MIDDLE_RIGHT)
            x += w
        _form(v, b, L(x + 2.0), L(x + QCOLS[-1][1] - 2.0), T(mid), s)
        y += QROW
        v.line((L(0), T(y)), (L(W), T(y)), tl)
    y_body = y
    x = 0.0
    for _name, w in QCOLS[:-1]:
        x += w
        v.line((L(x), T(QTITLE + 2.0)), (L(x), T(y_body)), tl)
    # the summary: SIZE | UNIT WEIGHT (Kg/m) | LENGTH (m) | T.WEIGHT (Kg)
    c1, c2, c3 = QCOLS[0][1], sum(w for _n, w in QCOLS[:4]), sum(w for _n, w in QCOLS[:5])
    put("SIZE", c1 / 2, y + QROW / 2)
    put("UNIT WEIGHT (Kg/m)", (c1 + c2) / 2, y + QROW / 2)
    put("LENGTH (m)", (c2 + c3) / 2, y + QROW / 2)
    put("T.WEIGHT (Kg)", (c3 + W) / 2, y + QROW / 2)
    y += QROW
    v.line((L(0), T(y)), (L(W), T(y)), tl)
    weight = 0.0
    for d in sizes:
        unit = UNIT_WEIGHT.get(d, round(0.00617 * d * d, 3))
        wt = totals[d] * unit
        weight += wt
        mid = y + QROW / 2
        put(f"Y{d}", c1 - 1.5, mid, TextEntityAlignment.MIDDLE_RIGHT)
        put(f"{unit:.3f}", c2 - 1.5, mid, TextEntityAlignment.MIDDLE_RIGHT)
        put(f"{totals[d]:.2f}", c3 - 1.5, mid, TextEntityAlignment.MIDDLE_RIGHT)
        put(f"{wt:.2f}", W - 1.5, mid, TextEntityAlignment.MIDDLE_RIGHT)
        y += QROW
        v.line((L(0), T(y)), (L(W), T(y)), tl)
    put("T.WEIGHT (Kg)", (c2 + c3) / 2, y + QROW / 2)
    put(f"{weight:.2f}", W - 1.5, y + QROW / 2, TextEntityAlignment.MIDDLE_RIGHT)
    y += QROW
    for xx in (c1, c2, c3):
        v.line((L(xx), T(y_body)), (L(xx), T(y)), tl)


def _form(v, b, xa, xb, ym, s) -> None:
    """The bar's shape in the FORM column with its lengths: a U (legs up) as the office draws its pad bars, a
    straight bar, or a link."""
    lay = "Quantity Table Rebar Line"
    A, B_, C = b.dims.get("A", 0), b.dims.get("B", 0), b.dims.get("C", 0)
    small = 1.3
    y = ym - 0.9 * s
    w = xb - xa
    x0, x1 = xa + 0.18 * w, xb - 0.18 * w

    def t(val, x, yy, al):
        v.text(str(val), x, yy, small, al, "Section Small Text", style="Section Small Text", colour=7)
    if b.shape == "21":
        v.pline([(x0, y + 1.2 * s), (x0, y), (x1, y), (x1, y + 1.2 * s)], lay)
        t(A, x0 - 0.5 * s, y + 0.3 * s, TextEntityAlignment.MIDDLE_RIGHT)
        t(B_, (x0 + x1) / 2, y + 0.5 * s, TextEntityAlignment.BOTTOM_CENTER)
        t(C, x1 + 0.5 * s, y + 0.3 * s, TextEntityAlignment.MIDDLE_LEFT)
    elif b.shape == "51":
        v.pline([(x0, y - 0.2 * s), (x1, y - 0.2 * s), (x1, y + 1.6 * s), (x0, y + 1.6 * s), (x0, y - 0.2 * s)], lay)
        t(A, (x0 + x1) / 2, y + 1.8 * s, TextEntityAlignment.BOTTOM_CENTER)
        t(B_, x1 + 0.5 * s, y + 0.7 * s, TextEntityAlignment.MIDDLE_LEFT)
    else:
        v.line((x0, y + 0.3 * s), (x1, y + 0.3 * s), lay)
        t(A or b.length, (x0 + x1) / 2, y + 0.7 * s, TextEntityAlignment.BOTTOM_CENTER)
    _ = C
