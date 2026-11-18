"""Oracle Studio — General Arrangement Drawings

Purpose:
    The structural general arrangement of every framing level, in the office's house style (its sample
    "1st-floor-and-roof-general-arrangement-drawings"): one sheet per level, titled "FIRST FLOOR GENERAL
    ARRANGEMENT" in red. The grid with red bubbles at both ends of every line and its dimensions on all four
    sides; the columns (solid green where the column rises above the level, outlined where it stops) with their
    types C1 ...; the beams at their width in yellow with the beam drawing's names ("F.F BEAM 01 (225x450)"); the
    slab panels by type ("1 PANEL 3") with their span arrows and thickness in blue; the stairs; and a cross over
    every bay without a slab. Drawn full size on the office's A3 sheet.

Role in Oracle:
    The GA sheets of the drawing set (S-010), made with the detail drawings on the Details step.

Dependencies:
    oracle.studio.detailing.sheet, beam (runs and their numbers), column (types), slab (panel design), stair.

Consumers:
    oracle.studio.detailing.run, tests.

Status:
    Oracle Studio (detailing).
"""

from __future__ import annotations

from ezdxf.enums import TextEntityAlignment

from .sheet import Drawing, general_notes

GA_TITLE = 729.35           # the office's GA titles (model mm at 1:50 on A1, i.e. its 1:100 on A3)
BUBBLE_R = 240.0
GRID_TEXT = 240.3
BEAM_TEXT = 180.0
SLAB_TEXT = 252.4
COL_TEXT = 150.0


def _level_title(name: str) -> str:
    n = name.upper()
    return n if n.startswith("ROOF") else n


def detail_ga(project, results: dict, basis, out_dir, number: str = "S-010") -> dict:
    """Every framing level's GA, a sheet each."""
    from .beam import _level_prefix, beam_groups
    from .column import column_types
    from .slab import design_slabs
    from .stair import find_stairs
    mat = basis.materials()
    analysis = project.analysis()
    levels = results.get("levels", [])
    names = [lv.ga.name for lv in project.levels]
    ctypes = column_types(project, results)
    try:
        slab_design = dict(design_slabs(project, results, basis, analysis))
    except Exception:                                   # noqa: BLE001 - the panels are then drawn by their bays
        slab_design = {}
    try:
        stairs = find_stairs(project, results, basis, analysis)
    except Exception:                                   # noqa: BLE001
        stairs = []
    g = project.grid
    xs, ys = [a.pos for a in g.v], [a.pos for a in g.h]
    ext = (min(xs), max(xs), min(ys), max(ys))
    # one scale for every level: the largest at which the plan, its bubbles, dimensions and title fit a sheet
    from .sheet import PAPER, VP_BOX
    uw = (VP_BOX[2] - VP_BOX[0]) * PAPER - 16            # an empty sheet's room, in "A1 mm"
    uh = (VP_BOX[3] - VP_BOX[1]) * PAPER - 16
    band = 2400.0
    sc = 250
    for cand in (50, 75, 100, 125, 150, 200, 250):
        f = cand / 50.0
        w, h = ext[1] - ext[0] + 2 * band * f, ext[3] - ext[2] + 2 * band * f + 1800 * f
        if w / cand <= uw and h / cand <= uh:
            sc = cand
            break
    dwg = Drawing("General arrangement", project.sheet.source.stem, number, info=getattr(project, "info", None), scale=sc,
                  notes=general_notes(basis, [
                      "Columns: solid where the column rises above this level, outlined where it stops at it. Column "
                      "types (C1 ...) as on the column details.",
                      "Beams: names as on the beam details, e.g. F.F BEAM 01 (225x450) = first floor beam 01, 225 wide, "
                      "450 deep.",
                      "Slab panels by type with their span arrows and thickness; see the slab details. A crossed bay "
                      "has no slab.",
                  ]))
    dwg.sheet_titles = {}
    made = []
    all_cuts = []
    letters = iter("ABCDEFGHJKLMNPQRSTUVWXYZ")
    for k, lvr in enumerate(levels):
        if dwg.sheets[-1]["views"]:
            dwg._new_sheet(sc)
        dwg.sheet_titles[len(dwg.sheets)] = f"{_level_title(names[k])} GENERAL ARRANGEMENT"
        cols = {c["ref"]: c for c in analysis[k]["columns"]}
        above = {c["ref"] for c in analysis[k + 1]["columns"]} if k + 1 < len(analysis) else set()
        groups, order = beam_groups(project, lvr, cols, mat)
        prefix = _level_prefix(names[k])
        beam_names = []
        for n_beam, key in enumerate(order, start=1):
            for orient, label, parts in groups[key]:
                for part in parts:
                    beam_names.append((orient, part, f"{prefix} BEAM {n_beam:02d}"))
        cuts = [(next(letters),) + c for c in _cuts(project, lvr, analysis[k], slab_design.get(k, []))]
        _plan(dwg, project, analysis[k], lvr, ext, sc, band, cols, above, ctypes, beam_names,
              slab_design.get(k, []), [st for st in stairs if any(z[0] == names[k] for z in st.zones)], names[k], k,
              cuts=cuts)
        all_cuts += [(k, c) for c in cuts]
        made.append(names[k])
    # the sections through the levels, together, full size, at 1:50 on A3 (a plan's scale is too small to read them)
    if all_cuts:
        dwg._new_sheet(SECTION_SCALE)
        dwg.sheet_titles[len(dwg.sheets)] = "GENERAL ARRANGEMENT SECTIONS"
        for k, cut in all_cuts:
            _section(dwg, project, levels[k], analysis[k], slab_design.get(k, []), cut, names[k])
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{number} General arrangement.dxf"
    dwg.finish(path)
    return {"dxf": path, "csv": None, "sheets": len(dwg.sheets), "bars": 0, "mass": {}, "notes": [], "levels": made}


def _plan(dwg, project, level_analysis, lvr, ext, sc, band, cols, above, ctypes, beam_names, panels, stairs, name, k,
          cuts=()):
    g = project.grid
    f = sc / 50.0                                        # the office's sizes are for 1:50 (A1); scaled with the sheet
    x0, x1, y0, y1 = ext
    ax0, _ay0, ax1, _ay1 = dwg._area
    plan_w = x1 - x0 + 2 * band * f
    W = max(plan_w, ax1 - ax0 - 1)                       # the whole sheet's width: the plan centred, the title under it
    H = y1 - y0 + 2 * band * f + 1800 * f
    v = dwg.place(W, H, sc)
    X = lambda x: x - x0 + band * f + (W - plan_w) / 2    # noqa: E731
    Y = lambda y: y - y0 + band * f + 1800 * f            # noqa: E731
    r = BUBBLE_R * f
    # grid: centre lines beyond the plan, red bubbles at both ends of every line, dimensions on all four sides
    ov = 1100 * f
    for a in g.v:
        v.line((X(a.pos), Y(y0) - ov), (X(a.pos), Y(y1) + ov), "Axis Line(Dir 1)")
        for yy in (Y(y1) + ov + r, Y(y0) - ov - r):
            v.circle((X(a.pos), yy), r, "S-GRID-IDEN", fill=False)
            v.text(a.label, X(a.pos), yy, GRID_TEXT * f / sc, TextEntityAlignment.MIDDLE_CENTER, "S-GRID-IDEN", style="Arial_1",
                   colour=1)
    for a in g.h:
        v.line((X(x0) - ov, Y(a.pos)), (X(x1) + ov, Y(a.pos)), "Axis Line(Dir 1)")
        for xx in (X(x0) - ov - r, X(x1) + ov + r):
            v.circle((xx, Y(a.pos)), r, "S-GRID-IDEN", fill=False)
            v.text(a.label, xx, Y(a.pos), GRID_TEXT * f / sc, TextEntityAlignment.MIDDLE_CENTER, "S-GRID-IDEN", style="Arial_1",
                   colour=1)
    d_off = 650 * f
    for ax, bx in zip(g.v, g.v[1:]):
        for yy, off in ((Y(y1), d_off), (Y(y0), -d_off)):
            v.dim((X(ax.pos), yy), (X(bx.pos), yy), off, house=True, layer="CALLOUT TEXT")
    for ay, by in zip(g.h, g.h[1:]):
        for xx, off in ((X(x1), d_off), (X(x0), -d_off)):
            v.dim((xx, Y(ay.pos)), (xx, Y(by.pos)), off, vertical=True, house=True, layer="CALLOUT TEXT")
    # bays without a slab: crossed, as the office marks them
    slab_cells = {tuple(c) for s in level_analysis.get("slabs", []) for c in s["bays"]}
    for i in range(len(g.v) - 1):
        for j in range(len(g.h) - 1):
            if (i, j) in slab_cells:
                continue
            a_, b_ = (X(g.v[i].pos), Y(g.h[j].pos)), (X(g.v[i + 1].pos), Y(g.h[j + 1].pos))
            v.line(a_, b_, "A-ROOF-PATT")
            v.line((a_[0], b_[1]), (b_[0], a_[1]), "A-ROOF-PATT")
    # beams: both edges at their width, yellow, and the beam drawing's name along each run
    for bm in lvr.get("beams", []):
        a, b = g.parse(bm["from"]), g.parse(bm["to"])
        if a is None or b is None:
            continue
        hw = bm["section"][0] / 2
        pa, pb = (g.v[a[0]].pos, g.h[a[1]].pos), (g.v[b[0]].pos, g.h[b[1]].pos)
        for s_ in (-hw, hw):
            if a[0] == b[0]:
                v.line((X(pa[0] + s_), Y(pa[1])), (X(pb[0] + s_), Y(pb[1])), "Beams")
            else:
                v.line((X(pa[0]), Y(pa[1] + s_)), (X(pb[0]), Y(pb[1] + s_)), "Beams")
    for orient, part, label in beam_names:
        first, last = part[0], part[-1]
        a, b = first.a, last.b
        b_w = max(s.beam["section"][0] for s in part)
        hs = []
        for s in part:
            if s.beam["section"][1] not in hs:
                hs.append(s.beam["section"][1])
        size = f"({b_w}x{'/'.join(str(h) for h in hs)})"
        if orient == "H":
            run = abs(g.v[b[0]].pos - g.v[a[0]].pos)
        else:
            run = abs(g.h[b[1]].pos - g.h[a[1]].pos)
        short = "B" + label.split()[-1]
        text = next((t for t in (f"{label} {size}", f"{short} {size}", short)
                     if len(t) * BEAM_TEXT * f * 0.55 <= 0.9 * run), short)
        if orient == "H":                                # along x: above the beam, at the middle of the run
            xm = (g.v[a[0]].pos + g.v[b[0]].pos) / 2
            y = g.h[a[1]].pos
            v.text(text, X(xm), Y(y) + b_w / 2 + 60 * f, BEAM_TEXT * f / sc, TextEntityAlignment.BOTTOM_CENTER, "beam name",
                   style="Beam Label")
        else:                                            # along y: to its left, reading up
            ym = (g.h[a[1]].pos + g.h[b[1]].pos) / 2
            x = g.v[a[0]].pos
            v.text(text, X(x) - b_w / 2 - 60 * f, Y(ym), BEAM_TEXT * f / sc, TextEntityAlignment.BOTTOM_CENTER, "beam name",
                   rot=90, style="Beam Label")
    # columns: solid green where the column rises above, outlined where it stops; the type beside
    for c in level_analysis.get("columns", []):
        n = g.parse(c["ref"])
        if n is None:
            continue
        cb, ch = c.get("section") or (225, 225)
        dx, dy = c.get("offset") or (0, 0)
        cx, cy = X(g.v[n[0]].pos + dx), Y(g.h[n[1]].pos + dy)
        pts = [(cx - cb / 2, cy - ch / 2), (cx + cb / 2, cy - ch / 2), (cx + cb / 2, cy + ch / 2), (cx - cb / 2, cy + ch / 2)]
        if c["ref"] in above:
            v.pline(pts, "Columns", closed=True)
            h_ = v.d.msp.add_hatch(color=3, dxfattribs={"layer": "Columns"})
            h_.paths.add_polyline_path([v.p(*q) for q in pts], is_closed=True)
        else:
            v.pline(pts, "Column Line", closed=True)
        mark = ctypes.get(c["ref"])
        if mark:
            v.text(mark, cx + cb / 2 + 40 * f, cy + ch / 2 + 50 * f, COL_TEXT * f / sc, TextEntityAlignment.BOTTOM_LEFT, "0",
                   style="Times New Roman")
    # slab panels by type: "1 PANEL 3", the span arrows (both ways for a two-way panel), the thickness
    types: dict = {}
    for p in sorted(panels, key=lambda q: (-q.y1, q.x0)):
        key = (round(p.w / 50), round(p.d_y / 50), p.h, p.one_way)
        types.setdefault(key, len(types) + 1)
        cx, cy = X((p.x0 + p.x1) / 2), Y((p.y0 + p.y1) / 2)
        th = SLAB_TEXT * f / sc
        label = f"{k + 1} PANEL {types[key]}"
        th = min(th, 0.8 * p.w / (len(label) * 0.62 * sc), 0.12 * p.d_y / sc)   # small panels: smaller labels
        arm = min(600 * f, 0.25 * min(p.w, p.d_y))
        v.text(label, cx, cy + arm + 120 * f, th, TextEntityAlignment.BOTTOM_CENTER, "Slab Label",
               style="Standard", colour=5)
        if not p.one_way or p.short == "x":
            _arrow_line(v, (cx - arm, cy), (cx + arm, cy), f)
        if not p.one_way or p.short == "y":
            _arrow_line(v, (cx, cy - arm), (cx, cy + arm), f)
        v.text(f"{p.h}mm", cx, cy - arm - 180 * f, th, TextEntityAlignment.TOP_CENTER, "Slab Label", style="Standard", colour=5)
    # stairs: the zone in orange, crossed, with its type
    for st in stairs:
        for zname, box, _where in st.zones:
            if zname != name:
                continue
            bx0, by0, bx1, by1 = box
            pts = [(X(bx0), Y(by0)), (X(bx1), Y(by0)), (X(bx1), Y(by1)), (X(bx0), Y(by1))]
            v.pline(pts, "S-STRS", closed=True)
            v.line(pts[0], pts[2], "S-STRS")
            v.line(pts[1], pts[3], "S-STRS")
            v.text(f"STAIRCASE {st.name}", X((bx0 + bx1) / 2), Y((by0 + by1) / 2) - 250 * f, 2.2, TextEntityAlignment.TOP_CENTER,
                   "S-STRS", style="Standard", colour=31)
    # where the sections are cut: a thick bar on the cut line beyond each end, the letter beside it
    for letter, along, at, s0, s1, _bays in cuts:
        for end, sgn in ((s0, -1), (s1, 1)):
            a_, b_ = end + sgn * 250 * f, end + sgn * 900 * f
            if along == "y":
                pa, pb, t_at, al = (X(at), Y(a_)), (X(at), Y(b_)), (X(at) - 150 * f, Y((a_ + b_) / 2)), TextEntityAlignment.MIDDLE_RIGHT
            else:
                pa, pb, t_at, al = (X(a_), Y(at)), (X(b_), Y(at)), (X((a_ + b_) / 2), Y(at) + 150 * f), TextEntityAlignment.BOTTOM_CENTER
            v.d.msp.add_lwpolyline([v.p(*pa), v.p(*pb)], dxfattribs={"layer": "text", "const_width": 90 * f, "color": 8})
            v.text(letter, t_at[0], t_at[1], 358 * f / sc, al, "text", style="TEXT", colour=7)
    v.text(f"{_level_title(name)} GENERAL ARRANGEMENT", W / 2, 700 * f, GA_TITLE * f / sc, TextEntityAlignment.MIDDLE_CENTER,
           "G-ANNO-TEXT", style="Arial_B", colour=1)


def _arrow_line(v, a, b, f):
    """A span arrow: a line with open arrowheads at both ends, in the slab labels' blue."""
    v.line(a, b, "Slab Label")
    import math
    for tip, frm in ((a, b), (b, a)):
        dx, dy = frm[0] - tip[0], frm[1] - tip[1]
        L = math.hypot(dx, dy) or 1.0
        ux, uy = dx / L, dy / L
        s = 110 * f
        for side in (-1, 1):
            v.line(tip, (tip[0] + ux * s - uy * side * s * 0.45, tip[1] + uy * s + ux * side * s * 0.45), "Slab Label")


# --- the sections through the GA ----------------------------------------------------------------------------------------

SECTION_SCALE = 25          # 1:50 on A3
SECTION_BAYS = 3


def _slab_h(g, panels, level_analysis, cell):
    """The slab's thickness in a bay (the designed thickness where the slab is designed), or 0 for no slab."""
    i, j = cell
    cx, cy = (g.v[i].pos + g.v[i + 1].pos) / 2, (g.h[j].pos + g.h[j + 1].pos) / 2
    for p in panels:
        if p.x0 <= cx <= p.x1 and p.y0 <= cy <= p.y1:
            return int(p.h)
    for s_ in level_analysis.get("slabs", []):
        if list(cell) in [list(b) for b in s_["bays"]]:
            return int(s_.get("thickness") or 150)
    return 0


def _cuts(project, lvr, level_analysis, panels) -> list:
    """Two cuts through a level, as the office sections its GA: across the grid (along y) and along it (along x),
    each through the three neighbouring bays with the most change in slab thickness and beam depth (steps, voids,
    deep beams): [(along, at, from, to, [bays])]."""
    g = project.grid
    nx, ny = len(g.v) - 1, len(g.h) - 1
    if nx < 1 or ny < 1:
        return []
    depth: dict = {}
    for bm in lvr.get("beams", []):
        a, b = g.parse(bm["from"]), g.parse(bm["to"])
        if a is not None and b is not None:
            depth[(a, b)] = depth[(b, a)] = bm["section"][1]
    out = []
    for along in ("y", "x"):
        best = None
        for fixed in range(nx if along == "y" else ny):
            n_run = ny if along == "y" else nx
            for start in range(max(n_run - SECTION_BAYS + 1, 1)):
                cells = [(fixed, j) for j in range(start, min(start + SECTION_BAYS, n_run))] if along == "y" else \
                        [(i, fixed) for i in range(start, min(start + SECTION_BAYS, n_run))]
                hs = [_slab_h(g, panels, level_analysis, c) for c in cells]
                if not any(hs):
                    continue
                score = len(set(hs)) * 2 + sum(1 for h in hs if h)
                if best is None or score > best[0]:
                    best = (score, fixed, cells)
        if best is None:
            continue
        _score, fixed, cells = best
        if along == "y":
            at = (g.v[fixed].pos + g.v[fixed + 1].pos) / 2
            s0, s1 = g.h[cells[0][1]].pos, g.h[cells[-1][1] + 1].pos
        else:
            at = (g.h[fixed].pos + g.h[fixed + 1].pos) / 2
            s0, s1 = g.v[cells[0][0]].pos, g.v[cells[-1][0] + 1].pos
        out.append((along, at, s0, s1, cells))
    return out


def _section(dwg, project, lvr, level_analysis, panels, cut, name) -> None:
    """SECTION A-A through the GA: the slab in each bay at its thickness (none over a void), the beams it crosses
    at their depth, the grid with its bubbles, broken off at both ends, titled with the level."""
    letter, along, at, s0, s1, cells = cut
    g = project.grid
    k = SECTION_SCALE
    ext = 700.0
    beams = []                                           # (position along the cut, width, depth)
    for bm in lvr.get("beams", []):
        a, b = g.parse(bm["from"]), g.parse(bm["to"])
        if a is None or b is None:
            continue
        crosses_y_cut = along == "y" and a[1] == b[1]
        crosses_x_cut = along == "x" and a[0] == b[0]
        if crosses_y_cut:
            lo, hi = sorted((g.v[a[0]].pos, g.v[b[0]].pos))
            if lo <= at <= hi:
                beams.append((g.h[a[1]].pos, bm["section"][0], bm["section"][1]))
        if crosses_x_cut:
            lo, hi = sorted((g.h[a[1]].pos, g.h[b[1]].pos))
            if lo <= at <= hi:
                beams.append((g.v[a[0]].pos, bm["section"][0], bm["section"][1]))
    beams = [bm for bm in beams if s0 - 1 <= bm[0] <= s1 + 1]
    bd_max = max([bm[2] for bm in beams] + [300])
    L = s1 - s0 + 2 * ext
    H = bd_max + 16 * k + 900
    v = dwg.place(L, H, SECTION_SCALE, gap=8.0)
    top = bd_max + 9 * k
    S = lambda x: x - s0 + ext                           # noqa: E731
    # the slab bay by bay, and the beams under it
    hs = []
    for c in cells:
        a_, b_ = ((g.h[c[1]].pos, g.h[c[1] + 1].pos) if along == "y" else (g.v[c[0]].pos, g.v[c[0] + 1].pos))
        hs.append((a_, b_, _slab_h(g, panels, level_analysis, c)))
    bw_at = {round(pos): bw for pos, bw, _bd in beams}
    for a_, b_, h in hs:
        if not h:
            continue
        xa = S(a_) + (bw_at.get(round(a_), 0) / 2) - (ext * 0.8 if a_ == s0 else 0)
        xb = S(b_) - (bw_at.get(round(b_), 0) / 2) + (ext * 0.8 if b_ == s1 else 0)
        v.line((S(a_) - (ext * 0.8 if a_ == s0 else 0), top), (S(b_) + (ext * 0.8 if b_ == s1 else 0), top), "SLAB OUTLINE")
        v.line((xa, top - h), (xb, top - h), "SLAB OUTLINE")
    for pos, bw, bd in beams:
        h_here = max([h for a_, b_, h in hs if a_ - 1 <= pos <= b_ + 1] + [0])
        v.pline([(S(pos) - bw / 2, top - h_here if h_here else top), (S(pos) - bw / 2, top - bd), (S(pos) + bw / 2, top - bd),
                 (S(pos) + bw / 2, top - h_here if h_here else top)], "SLAB OUTLINE")
        if not h_here:
            v.line((S(pos) - bw / 2, top), (S(pos) + bw / 2, top), "SLAB OUTLINE")
    for xe, h in ((S(s0) - ext * 0.8, hs[0][2]), (S(s1) + ext * 0.8, hs[-1][2])):
        if h:
            v.pline([(xe, top + 60), (xe, top - h / 2 + 20), (xe + 40, top - h / 2), (xe - 40, top - h / 2 - 10),
                     (xe, top - h / 2 - 20), (xe, top - h - 60)], "SLAB OUTLINE")
    # the grid: its lines, bubbles over them, the bays dimensioned
    axes = g.h if along == "y" else g.v
    for a_ in axes:
        if s0 - 1 <= a_.pos <= s1 + 1:
            v.line((S(a_.pos), top - bd_max - 300), (S(a_.pos), top + 5 * k), "Axis Line(Dir 1)")
            r = 4.5 * k
            v.circle((S(a_.pos), top + 5 * k + r), r, "S-GRID-IDEN", fill=False)
            v.text(a_.label, S(a_.pos), top + 5 * k + r, 3.6, TextEntityAlignment.MIDDLE_CENTER, "S-GRID-IDEN", style="Arial_1", colour=1)
    marks = [a_.pos for a_ in axes if s0 - 1 <= a_.pos <= s1 + 1]
    for a_, b_ in zip(marks, marks[1:]):
        v.dim((S(a_), top), (S(b_), top), 2.5 * k, house=True, layer="CALLOUT TEXT")
    for a_, b_, h in hs:
        if h:
            v.text(f"{h}", S((a_ + b_) / 2), top - h - 1.2 * k, 2.8, TextEntityAlignment.TOP_CENTER, "Slab Label", style="Standard",
                   colour=5)
    v.text(f"SECTION {letter}-{letter}  ({name.upper()})", L / 2, top - bd_max - 3.5 * k, 5.0, TextEntityAlignment.TOP_CENTER,
           "G-ANNO-TEXT", style="Rebar Label")
